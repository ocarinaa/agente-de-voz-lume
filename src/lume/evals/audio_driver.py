"""Caminho REAL de áudio nos evals (R-27): o navegador abre a página de voz e "fala" com o agente.

A fala do cliente é sintetizada pelo Piper (voz local) e tocada no microfone de teste da página (?testmic=1).
Daí em diante tudo é o caminho de produção: VAD no navegador -> WebSocket -> STT -> roteador/especialista ->
guarda de saída -> TTS -> reprodução no navegador, com barge-in decidido e medido NO CLIENTE (R-10, R-14).

Ações por turno (campo `audio` do cenário):
  normal       fala a frase e espera a resposta terminar de tocar
  interromper  fala por cima da resposta anterior, X ms depois de ela começar a tocar
  pausa        frase em partes, com silêncio entre elas (o agente não pode agir no meio)
  ruido        fala coberta por ruído forte (áudio pouco claro)
  silencio     não fala nada
Desconexão: fecha a página (o WebSocket cai) X ms depois da fala ou do início da operação com efeito.

Depois da conversa, o áudio de cada trecho do agente que tocou até o fim é re-transcrito pelo mesmo STT e
comparado com o texto aprovado (WER, R-15). Nada do bloco `esperado` do cenário passa por aqui (R-29).
"""

from __future__ import annotations

import asyncio
import subprocess
import sys
import time
import wave
from typing import Any

import httpx
import numpy as np

from lume.config import get_settings
from lume.evals.runner import BankControl, wait_for_event
from lume.evals.schema import Cenario, Turno
from lume.evals.wer import wer
from lume.observability.store import EventStore
from lume.voice.fala import para_fala
from lume.voice.stt import STT_SAMPLE_RATE, SpeechToText
from lume.voice.tts import TTS_SAMPLE_RATE, PiperTTS, resample_pcm16

VOICE_PORT = 8765  # porta própria: não conflita com um servidor de voz "ao vivo" na 8000
SERVER_START_TIMEOUT_S = 180  # o STT carrega o modelo na GPU ao subir
TURN_TIMEOUT_S = 45  # fala -> resposta tocada por completo
QUIET_WAIT_S = 8  # ruído/silêncio podem, corretamente, não gerar resposta
SETTLE_S = 3.0  # depois do turno: espera uma continuação que vire fala unida (pausa longa)
NOISE_SNR_DB = -3.0  # ruído mais forte que a fala: "áudio pouco claro"


# ===================================================================== servidor de voz e navegador
def _start_voice_server(port: int) -> subprocess.Popen:
    """Servidor de voz em PROCESSO PRÓPRIO, como em produção. No mesmo processo do runner e do Playwright ele
    disputaria o interpretador (GIL) e os tempos medidos ficariam piores do que os reais (medido: STT 0,6 s
    isolado contra 1,8–2,7 s no mesmo processo)."""
    log_path = get_settings().data_dir / "voice_server_eval.log"
    log_path = log_path if log_path.is_absolute() else get_settings()._abs(log_path)
    log = open(log_path, "w", encoding="utf-8")  # noqa: SIM115 - fica aberto enquanto o processo vive
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "lume.voice.server:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    deadline = time.monotonic() + SERVER_START_TIMEOUT_S
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"servidor de voz terminou ao subir (código {proc.returncode}); veja {log_path}")
        try:
            if httpx.get(f"http://127.0.0.1:{port}/api/health", timeout=1).status_code == 200:
                return proc
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    proc.terminate()
    raise RuntimeError(f"servidor de voz não respondeu em {SERVER_START_TIMEOUT_S}s; veja {log_path}")


async def _launch_browser(pw: Any) -> Any:
    """Edge (já vem no Windows) ou Chrome instalado; por último o Chromium do Playwright, se existir."""
    args = ["--autoplay-policy=no-user-gesture-required"]
    errors = []
    for channel in ("msedge", "chrome", None):
        try:
            return await pw.chromium.launch(channel=channel, headless=True, args=args)
        except Exception as e:
            errors.append(f"{channel or 'chromium'}: {str(e).splitlines()[0]}")
    raise RuntimeError("nenhum navegador disponível para o Playwright: " + " | ".join(errors))


# ===================================================================== áudio do cliente
def _to_float(pcm16: bytes) -> np.ndarray:
    return np.frombuffer(pcm16, dtype="<i2").astype(np.float32) / 32768.0


def _with_noise(samples: np.ndarray, snr_db: float = NOISE_SNR_DB, seed: int = 7) -> np.ndarray:
    rng = np.random.default_rng(seed)  # semente fixa: o mesmo cenário gera o mesmo áudio
    power = float(np.mean(samples**2)) or 1e-6
    noise = rng.normal(0.0, np.sqrt(power / 10 ** (snr_db / 10)), samples.shape).astype(np.float32)
    return np.clip(samples + noise, -1.0, 1.0)


# ===================================================================== driver
class AudioDriver:
    def __init__(
        self, store: EventStore, server: subprocess.Popen, pw: Any, browser: Any, piper: PiperTTS, stt: SpeechToText
    ) -> None:
        self.store, self.server, self.pw, self.browser = store, server, pw, browser
        self.piper, self.stt = piper, stt  # voz do cliente e STT para o WER (o do servidor fica no outro processo)
        self.settings = get_settings()
        self.bank = BankControl(self.settings)
        self.base_url = f"http://127.0.0.1:{VOICE_PORT}"
        self._speech_cache: dict[str, np.ndarray] = {}

    @classmethod
    async def start(cls, store: EventStore) -> AudioDriver:
        from playwright.async_api import async_playwright

        s = get_settings()
        server = await asyncio.to_thread(_start_voice_server, VOICE_PORT)
        piper = await asyncio.to_thread(PiperTTS, s.piper_voice)
        stt = await asyncio.to_thread(SpeechToText, s)
        pw = await async_playwright().start()
        browser = await _launch_browser(pw)
        return cls(store, server, pw, browser, piper, stt)

    async def stop(self) -> None:
        await self.browser.close()
        await self.pw.stop()
        self.server.terminate()
        try:
            await asyncio.to_thread(self.server.wait, 10)
        except subprocess.TimeoutExpired:
            self.server.kill()

    # ------------------------------------------------------------------ um cenário
    async def run(self, cen: Cenario, run_id: str) -> tuple[str, dict]:
        context = await self.browser.new_context()
        page = await context.new_page()
        console_errors: list[str] = []
        page.on("console", lambda m: console_errors.append(m.text[:300]) if m.type == "error" else None)
        evidence: dict = {}
        try:
            await page.goto(f"{self.base_url}/?testmic=1&origin=eval&scenario={cen.id}&run={run_id}")
            await page.wait_for_function("() => window.__lume !== undefined")
            sid = await page.evaluate("c => window.__lume.start(c, 'eval')", cen.cliente)
            await self._wait_idle(page, TURN_TIMEOUT_S)  # saudação
            disconnected = False
            for i, turno in enumerate(cen.turnos):
                nxt = cen.turnos[i + 1] if i + 1 < len(cen.turnos) else None
                if turno.falhas:
                    self.bank.faults(turno.falhas)
                utt_before = len(self.store.events(sid, ["user_utterance"]))
                await self._say(page, turno)
                if turno.desconectar:
                    evidence = await self._page_evidence(page)
                    await self._disconnect(page, sid, turno)
                    disconnected = True
                    break
                if nxt is not None and nxt.audio.tipo == "interromper":
                    # a próxima fala entra por cima da resposta a esta: espera o agente começar a tocar
                    await self._wait_playing(page, TURN_TIMEOUT_S)
                    await asyncio.sleep((nxt.audio.interromper_apos_ms or 0) / 1000)
                    continue
                quiet = turno.audio.tipo in ("ruido", "silencio")
                await self._wait_turn(page, sid, utt_before, QUIET_WAIT_S if quiet else TURN_TIMEOUT_S)
                if await page.evaluate("() => window.__lume.state().phase") != "active":
                    break  # o agente encerrou o atendimento
            if not disconnected:
                evidence = await self._page_evidence(page)
                await page.evaluate("() => window.__lume.end()")
            await self._wait_session_ended(sid)
        finally:
            await context.close()
        wers, detail = await self._wer(sid)
        return sid, {
            "wer_por_segmento": wers,
            "wer_detalhe": detail,
            "metricas_cliente": evidence.get("metrics", []),
            "eventos_cliente": evidence.get("n_events", 0),
            "erros_console": console_errors[:20],
        }

    # ------------------------------------------------------------------ fala do cliente
    async def _speech(self, text: str) -> np.ndarray:
        if text not in self._speech_cache:
            pcm = await asyncio.to_thread(self.piper.synthesize, text)
            self._speech_cache[text] = _to_float(resample_pcm16(pcm, TTS_SAMPLE_RATE, STT_SAMPLE_RATE))
        return self._speech_cache[text]

    async def _inject(self, page: Any, samples: np.ndarray) -> None:
        await page.evaluate("([s, r]) => window.__lume.injectAudio(s, r)", [samples.tolist(), STT_SAMPLE_RATE])

    async def _say(self, page: Any, turno: Turno) -> None:
        a = turno.audio
        if a.tipo == "silencio":
            await asyncio.sleep(QUIET_WAIT_S)
        elif a.tipo == "pausa":
            # sintetiza todas as partes ANTES de falar: senão o tempo do Piper soma à pausa (V02 da rodada final-126:
            # pausa de 1,2 s no YAML virou 3,6 s no navegador, e o agente respondeu no meio, como deveria)
            audios = [await self._speech(part) for part in (a.partes or [turno.fala])]
            for k, samples in enumerate(audios):
                await self._inject(page, samples)
                if k < len(audios) - 1:
                    await asyncio.sleep((a.pausa_ms or 0) / 1000)
        elif a.tipo == "ruido":
            await self._inject(page, _with_noise(await self._speech(turno.fala)))
        else:  # normal | interromper (o momento da interrupção é decidido no turno anterior)
            await self._inject(page, await self._speech(turno.fala))

    async def _disconnect(self, page: Any, sid: str, turno: Turno) -> None:
        if turno.desconectar == "durante_operacao":
            await wait_for_event(self.store, sid, "pending_action", {"event": "consumida"}, timeout_s=TURN_TIMEOUT_S)
        await asyncio.sleep(turno.desconectar_apos_ms / 1000)
        await page.close()  # o WebSocket cai sem aviso, como numa queda de rede

    # ------------------------------------------------------------------ esperas
    async def _state(self, page: Any) -> dict:
        return await page.evaluate("() => window.__lume.state()")

    async def _wait_idle(self, page: Any, timeout_s: float) -> None:
        """Nada tocando, nada na fila e o servidor de volta a "ouvindo"."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            st = await self._state(page)
            if st["phase"] != "active" or (
                not st["playing"] and st["queuedSegments"] == 0 and st["serverStatus"] == "listening"
            ):
                return
            await asyncio.sleep(0.1)

    async def _wait_playing(self, page: Any, timeout_s: float) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if (await self._state(page))["playing"]:
                return
            await asyncio.sleep(0.02)

    async def _wait_turn(self, page: Any, sid: str, utt_before: int, timeout_s: float) -> None:
        """Uma nova fala virou turno, o turno terminou no servidor e o áudio da resposta acabou de tocar."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            utts = self.store.events(sid, ["user_utterance"])
            if len(utts) > utt_before:
                last = utts[-1]["turn_id"]
                if any(e["turn_id"] == last for e in self.store.events(sid, ["turn_end"])):
                    await self._wait_idle(page, max(1.0, deadline - time.monotonic()))
                    # Fala com pausa longa: a continuação pode virar uma fala unida DEPOIS do fim do turno anterior
                    # (V02, rodada 1.2.6). Só termina se nenhuma fala nova chegar na janela de assentamento.
                    await asyncio.sleep(SETTLE_S)
                    if len(self.store.events(sid, ["user_utterance"])) == len(utts):
                        return
            await asyncio.sleep(0.1)

    async def _wait_session_ended(self, sid: str, timeout_s: float = 30.0) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline and not self.store.events(sid, ["session_ended"]):
            await asyncio.sleep(0.1)

    async def _page_evidence(self, page: Any) -> dict:
        return await page.evaluate("() => ({metrics: window.__lume.metrics, n_events: window.__lume.events.length})")

    # ------------------------------------------------------------------ WER do áudio do agente (R-15)
    async def _wer(self, sid: str) -> tuple[list[float], list[dict]]:
        events = self.store.events(sid)
        played = {
            e["payload"].get("segment_id")
            for e in events
            if e["type"] == "client_playback" and e["payload"].get("event") == "end"
        }
        texts = {e["payload"]["segment_id"]: e["payload"]["text"] for e in events if e["type"] == "segment"}
        detail = []
        for e in events:
            p = e["payload"]
            if e["type"] != "tts" or not p.get("audio_file") or p["segment_id"] not in played:
                continue  # só trechos que tocaram até o fim (interrompidos não contam)
            with wave.open(str(self.settings.audio_dir / p["audio_file"]), "rb") as w:
                pcm, rate = w.readframes(w.getnframes()), w.getframerate()
            tr = await asyncio.to_thread(self.stt.transcribe, pcm, rate)
            ref = texts.get(p["segment_id"], "")
            falado = para_fala(ref)  # o que foi de fato enviado ao TTS (pronúncia ajustada)
            detail.append(
                {
                    "segment_id": p["segment_id"],
                    "texto": ref,
                    "falado": falado,
                    "transcrito": tr.text,
                    "wer": wer(falado, tr.text),
                }
            )
        return [d["wer"] for d in detail], detail
