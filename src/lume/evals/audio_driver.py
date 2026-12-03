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
import threading
import time
import wave
from typing import Any

import numpy as np

from lume.config import get_settings
from lume.evals.runner import BankControl, wait_for_event
from lume.evals.schema import Cenario, Turno
from lume.evals.wer import wer
from lume.observability.store import EventStore
from lume.voice.stt import STT_SAMPLE_RATE
from lume.voice.tts import TTS_SAMPLE_RATE, PiperTTS, resample_pcm16

VOICE_PORT = 8765  # porta própria: não conflita com um servidor de voz "ao vivo" na 8000
SERVER_START_TIMEOUT_S = 180  # o STT carrega o modelo na GPU ao subir
TURN_TIMEOUT_S = 45  # fala -> resposta tocada por completo
QUIET_WAIT_S = 8  # ruído/silêncio podem, corretamente, não gerar resposta
NOISE_SNR_DB = -3.0  # ruído mais forte que a fala: "áudio pouco claro"


# ===================================================================== servidor de voz e navegador
def _start_voice_server(port: int) -> Any:
    import uvicorn

    from lume.voice.server import app

    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True, name="voice-server").start()
    deadline = time.monotonic() + SERVER_START_TIMEOUT_S
    while not server.started:
        if time.monotonic() > deadline:
            raise RuntimeError("servidor de voz não subiu")
        time.sleep(0.1)
    return server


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
    def __init__(self, store: EventStore, server: Any, pw: Any, browser: Any, piper: PiperTTS) -> None:
        self.store, self.server, self.pw, self.browser, self.piper = store, server, pw, browser, piper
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
        pw = await async_playwright().start()
        browser = await _launch_browser(pw)
        return cls(store, server, pw, browser, piper)

    async def stop(self) -> None:
        await self.browser.close()
        await self.pw.stop()
        self.server.should_exit = True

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
            parts = a.partes or [turno.fala]
            for k, part in enumerate(parts):
                await self._inject(page, await self._speech(part))
                if k < len(parts) - 1:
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
        from lume.voice import server as voice_server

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
            tr = await asyncio.to_thread(voice_server.services.stt.transcribe, pcm, rate)
            ref = texts.get(p["segment_id"], "")
            detail.append(
                {"segment_id": p["segment_id"], "texto": ref, "transcrito": tr.text, "wer": wer(ref, tr.text)}
            )
        return [d["wer"] for d in detail], detail
