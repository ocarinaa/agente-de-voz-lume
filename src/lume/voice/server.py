"""Servidor de voz: interface web + WebSocket que liga o navegador ao orquestrador.

Por sessão WebSocket:
  áudio da fala (PCM16 16 kHz, recortado pelo VAD no navegador) → STT → [espera se a fala parece incompleta]
  → Conversation.handle_turn → cada Segment aprovado pela guarda → TTS em streaming → frames binários.

Barge-in (R-10, R-14): quem para o áudio é o CLIENTE (medido lá). Ao receber `barge_in`, o servidor
cancela a geração em andamento (o turno fecha o histórico com o que foi ouvido) e avisa `cancel_response`.
Operações com efeito continuam (estão blindadas no orquestrador).
Pausas (R-12): se a transcrição termina "pendurada" (ex.: "...do", "...e"), espera HOLD_INCOMPLETE_S por
continuação. Se o VAD do navegador avisa que o cliente voltou a falar, a espera passa a durar até a próxima fala
chegar (no máximo HOLD_MAX_S): o turno não começa no meio da continuação. Se outra fala chega enquanto o agente
ainda pensa (nada tocado), as falas são unidas.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import struct
import time
import wave
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from lume.agent.bank_client import BankClient
from lume.agent.llm import LLMBackend, build_backend
from lume.agent.orchestrator import Conversation, Segment
from lume.agent.policy import _TRAILING_OFF, fala_pendurada
from lume.bank.seed import CARTOES as SEED_CARTOES
from lume.bank.seed import CLIENTES as SEED_CLIENTES
from lume.config import get_settings
from lume.kb.retriever import get_kb
from lume.observability.acoes import registrar_estado_final
from lume.observability.api import router as observability_router
from lume.observability.store import EventStore, mask_text
from lume.observability.telemetry import setup_tracing
from lume.voice.fala import para_fala, pausada
from lume.voice.gravacao import intervalos_relativos, silenciar
from lume.voice.stt import corrigir_mes_curto

STATIC = Path(__file__).resolve().parent / "static"
HOLD_INCOMPLETE_S = 2.5  # rodada 4 (04/12): com 1,5 s a Lume falava no meio de uma pausa de 4 s
HOLD_MAX_S = 10.0  # cliente voltou a falar durante a espera: aguarda a fala chegar, com limite (sem ciclo infinito)
STT_SAMPLE_RATE = 16000
# O VAD fecha a fala com 600 ms de silêncio (eram 800). Com o corte mais curto, o Scribe deixou de marcar a hesitação
# no fim ("fatura do..." virou "fatura, Du." em 2 de 4 rodadas do V02) e a pausa não era reconhecida. 200 ms de
# silêncio digital no fim do áudio enviado ao STT devolvem esse contexto sem atrasar a decisão do VAD.
STT_TAIL_SILENCE = bytes(2 * STT_SAMPLE_RATE * 200 // 1000)
STT_TIMEOUT_S = 15.0
# Sem silêncio indefinido (R-13): se nada do turno foi falado depois destes segundos, a aplicação avisa que está
# trabalhando. São mensagens de espera ("espera"): não contam como resposta útil.
# Medido em 234 turnos sem falha (1.2.8/1.2.9): a resposta fica pronta no servidor em p50 1,5 s, p95 2,3 s, p99 3,1 s.
# Com 2,5 s, a espera tocou em 7 turnos, e em 5 deles a resposta chegou menos de 1,3 s depois e ficou na fila atrás da
# frase de espera (+1 a 1,5 s na resposta útil). Com 3,5 s, ela toca em 2 turnos, com 1 colisão. Ferramenta lenta tem
# aviso próprio (FILLER_AFTER_S = 1,2 s no orquestrador), então falha e timeout continuam avisados cedo.
WAIT_MESSAGES = [(3.5, "Um instante, por favor."), (6.0, "Ainda estou verificando, só mais um momento.")]
_BACKGROUND: set[asyncio.Task] = set()  # tarefas que sobrevivem à sessão (silenciar a gravação)
RAW_RECORDING = "sessao.bruto.webm"  # gravação com fala sensível ainda não silenciada; o painel não serve


def juntar_partes(partes: list[str]) -> str:
    """Une as partes de uma fala com pausa. A marca de fala no ar ("do...", "é o--") das partes anteriores sai: a
    continuação chegou, e com as reticências no meio o roteador achava a fala incompleta (V02, rodada final-127)."""
    limpas = [_TRAILING_OFF.sub("", p).rstrip() for p in partes[:-1]] + partes[-1:]
    return " ".join(p for p in limpas if p)


# Identidade simulada (R-05): lida do seed do banco, a mesma fonte dos dados da API simulada.
CLIENTES = {
    c["id"]: {"id": c["id"], "nome": c["nome"], "cartoes": sum(k["cliente_id"] == c["id"] for k in SEED_CARTOES)}
    for c in SEED_CLIENTES
}


class Services:
    """Recursos caros compartilhados entre sessões (modelo de STT, TTS, clientes HTTP)."""

    def __init__(self) -> None:
        self.settings = get_settings()
        self.store = EventStore(self.settings.events_db)
        setup_tracing(self.store)
        self.kb = get_kb()
        self.stt: Any = None
        self.tts: Any = None
        self.tts_rate = 22050
        self.backend_factory = None
        self._backend: LLMBackend | None = None
        self.origins: dict[str, str] = {}  # session_id -> origem (live | eval ...), sem misturar populações
        # sessão -> falas em que o cliente disse um segredo, (início, fim) no relógio do navegador: esses trechos
        # são silenciados na gravação da sessão (R-21)
        self.sensitive: dict[str, list[tuple[float, float]]] = {}
        self.rec_start: dict[str, float] = {}  # sessão -> início da gravação no relógio do navegador

    async def load(self) -> None:
        from lume.voice.stt import build_stt
        from lume.voice.tts import TTS_SAMPLE_RATE, build_tts

        self.stt = await asyncio.to_thread(build_stt, self.settings)
        self.tts = await build_tts(self.settings)
        self.tts_rate = TTS_SAMPLE_RATE

    def backend(self) -> LLMBackend | None:
        """Um conector para todas as sessões: a conexão HTTP com o provedor fica aberta entre atendimentos
        (o histórico de cada conversa fica no Conversation, não no conector)."""
        if self._backend is None and self.settings.llm_api_key:
            self._backend = build_backend(self.settings)
        return self._backend


services: Services | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global services
    services = Services()
    await services.load()
    yield
    if hasattr(services.tts, "aclose"):
        await services.tts.aclose()


app = FastAPI(title="Lume — atendimento por voz", lifespan=lifespan)


# ===================================================================== API auxiliar
@app.get("/api/health")
async def health() -> dict:
    s = services
    return {
        "stt": getattr(s.stt, "device", None) if s and s.stt else None,
        "tts": getattr(s.tts, "name", None) if s and s.tts else None,
        "llm": bool(s and s.settings.llm_api_key),
        "llm_provider": s.settings.llm_provider if s else None,
    }


@app.get("/api/clientes")
async def clientes() -> list[dict]:
    return list(CLIENTES.values())


async def _bank_control(method: str, path: str, body: Any = None) -> JSONResponse:
    s = get_settings()
    async with httpx.AsyncClient(base_url=s.bank_api_url, timeout=5) as c:
        r = await c.request(method, path, json=body)
    return JSONResponse(r.json(), status_code=r.status_code)


@app.put("/api/faults")
async def set_faults(request: Request) -> JSONResponse:
    return await _bank_control("PUT", "/__control/faults", await request.json())


@app.get("/api/faults")
async def get_faults() -> JSONResponse:
    return await _bank_control("GET", "/__control/faults")


@app.delete("/api/faults")
async def clear_faults() -> JSONResponse:
    return await _bank_control("DELETE", "/__control/faults")


@app.post("/api/sessions/{session_id}/recording")
async def save_recording(
    session_id: str, request: Request, parte: int = 0, final: int = 1, inicio_ms: float | None = None
) -> dict:
    """A gravação chega em partes durante a conversa (a parte 0 cria o arquivo, as seguintes acrescentam), para
    não se perder se a página for fechada (R-39). `final=1` marca a última parte. `inicio_ms` é o instante em que
    o navegador começou a gravar (performance.now), para localizar uma fala sensível dentro da gravação.

    Se o cliente falar uma senha ou um código (R-21), as partes passam a ir para um arquivo bruto que o painel
    não serve, e na última parte a sessão é regravada com silêncio no trecho da fala (gravacao.py)."""
    if not re.fullmatch(r"ses_[0-9a-f]{10}", session_id):
        return {"ok": False}
    data = await request.body()
    folder = get_settings().audio_dir / session_id
    path, raw = folder / "sessao.webm", folder / RAW_RECORDING
    origin = services.origins.get(session_id, "live")
    if inicio_ms is not None and parte == 0:
        services.rec_start[session_id] = inicio_ms
    folder.mkdir(parents=True, exist_ok=True)
    if session_id in services.sensitive and path.exists() and not raw.exists():
        path.replace(raw)  # a gravação até aqui contém a fala sensível: sai do alcance do painel
    target = raw if session_id in services.sensitive else path
    if parte == 0:
        target.write_bytes(data)
    elif target.exists():
        with target.open("ab") as f:
            f.write(data)
    else:  # parte fora de ordem sem a primeira: o webm não teria cabeçalho
        return {"ok": False, "motivo": "parte_sem_inicio"}
    if target is raw:
        if final:
            await finalize_sensitive_recording(session_id)
        return {"ok": True, "silenciamento": "pendente" if not final else "feito"}
    if parte == 0 or final:
        services.store.add_event(
            type="recording_saved",
            session_id=session_id,
            origin=origin,
            payload={
                "bytes": path.stat().st_size,
                "arquivo": f"{session_id}/sessao.webm",
                "parte": parte,
                "final": bool(final),
                "inicio_ms": services.rec_start.get(session_id),
            },
        )
    return {"ok": True}


async def finalize_sensitive_recording(session_id: str) -> None:
    """Regrava a sessão com silêncio nas falas sensíveis e apaga o bruto. Sem o início da gravação (navegador
    antigo) não há como localizar a fala: a gravação é descartada inteira, como antes."""
    folder = get_settings().audio_dir / session_id
    raw, path = folder / RAW_RECORDING, folder / "sessao.webm"
    if not raw.exists():
        return
    origin = services.origins.get(session_id, "live")
    inicio = services.rec_start.get(session_id)
    falas = services.sensitive.get(session_id, [])
    try:
        if inicio is None or not falas:
            raise ValueError("sem o início da gravação para localizar a fala sensível")
        intervalos = intervalos_relativos(inicio, falas)
        segundos = await asyncio.to_thread(silenciar, raw, path, intervalos)
        services.store.add_event(
            type="recording_saved",
            session_id=session_id,
            origin=origin,
            payload={
                "bytes": path.stat().st_size,
                "arquivo": f"{session_id}/sessao.webm",
                "final": True,
                "inicio_ms": inicio,
                "trechos_silenciados": [[round(a, 2), round(b, 2)] for a, b in intervalos],
                "segundos_silenciados": segundos,
                "motivo": "dado_sensivel_na_fala",
            },
        )
    except Exception as e:  # sem como silenciar com segurança: nada da fala sensível fica no disco
        path.unlink(missing_ok=True)
        services.store.add_event(
            type="recording_discarded",
            session_id=session_id,
            origin=origin,
            payload={"motivo": "dado_sensivel_na_fala", "erro": type(e).__name__},
        )
    finally:
        raw.unlink(missing_ok=True)


# ===================================================================== sessão de voz
class VoiceSession:
    def __init__(
        self,
        ws: WebSocket,
        svc: Services,
        cliente_id: str,
        origin: str,
        backend: LLMBackend,
        scenario_id: str | None = None,
        run_id: str | None = None,
    ) -> None:
        self.ws, self.svc = ws, svc
        self.conv = Conversation(
            cliente_id=cliente_id,
            backend=backend,
            bank=BankClient(svc.settings),
            kb=svc.kb,
            store=svc.store,
            channel="voice",
            origin=origin,
            scenario_id=scenario_id,
            run_id=run_id,
        )
        svc.origins[self.conv.state.session_id] = origin  # para a gravação herdar a origem (R-37)
        self.audio_dir = svc.settings.audio_dir / self.conv.state.session_id
        self.audio_dir.mkdir(parents=True, exist_ok=True)
        self.seq = 0
        self.seg_by_id: dict[str, Segment] = {}
        self.last_spoken: dict[str, str] = {}  # response_id -> última frase falada (previous_text da ElevenLabs)
        self.turn_task: asyncio.Task | None = None
        self.hold_task: asyncio.Task | None = None
        self.client_speaking = False  # VAD do navegador: fala começou e o áudio dela ainda não chegou
        self.pending_header: dict | None = None
        self.pending_text: list[str] = []
        self.last_meta: dict = {}
        self.played_in_turn = False
        self.turn_text = ""  # fala que abriu o último turno
        self.turn_segments: list[str] = []  # trechos enviados no último turno
        self.discarded: set[str] = set()  # trechos que o navegador descartou sem tocar (cliente falando)
        self.send_lock = asyncio.Lock()
        self.speak_lock = asyncio.Lock()  # um segmento por vez (a mensagem de espera corre em paralelo ao turno)
        self.provisional_sent: set[str] = set()  # trechos enviados como provisórios, à espera da classificação

    # ---------- envio ----------
    async def send_json(self, obj: dict) -> None:
        async with self.send_lock:
            await self.ws.send_text(json.dumps(obj, ensure_ascii=False))

    async def send_bytes(self, data: bytes) -> None:
        async with self.send_lock:
            await self.ws.send_bytes(data)

    # ---------- ciclo de vida ----------
    async def run(self) -> None:
        greeting = await self.conv.start()
        cliente = CLIENTES.get(self.conv.state.cliente_id, {"id": self.conv.state.cliente_id, "nome": ""})
        await self.send_json(
            {
                "type": "session",
                "session_id": self.conv.state.session_id,
                "cliente": cliente,
                "sample_rate": self.svc.tts_rate,
            }
        )
        self.turn_task = asyncio.create_task(self._speak_all(greeting))
        end_reason = "desconexao"
        try:
            while True:
                msg = await self.ws.receive()
                if msg["type"] == "websocket.disconnect":
                    break
                if msg.get("text") is not None:
                    if await self._on_json(json.loads(msg["text"])):
                        end_reason = "cliente_encerrou"
                        break
                elif msg.get("bytes") is not None:
                    await self._on_audio(msg["bytes"])
                if self.conv.state.ended:
                    end_reason = "cliente_encerrou"
                    await self._wait_turn()
                    break
        except WebSocketDisconnect:
            pass
        finally:
            await self._cancel_turn()
            await self.conv.drain()  # operação em andamento termina antes do encerramento ser registrado
            await registrar_estado_final(self.conv)  # prova do resultado final no banco (R-39)
            result = await self.conv.end(end_reason)
            with contextlib.suppress(Exception):
                await self.send_json({"type": "session_ended", "resolution": result["resolution"]})
            await self.conv.bank.aclose()
            if self.conv.state.session_id in self.svc.sensitive:
                # a última parte da gravação costuma chegar junto do fim (sendBeacon); se não chegar, o bruto é
                # silenciado com o que existe, e nunca fica no disco
                task = asyncio.create_task(self._finalize_recording_later())
                _BACKGROUND.add(task)  # referência viva até terminar (o event loop só guarda referência fraca)
                task.add_done_callback(_BACKGROUND.discard)

    async def _finalize_recording_later(self, delay_s: float = 20.0) -> None:
        await asyncio.sleep(delay_s)
        await finalize_sensitive_recording(self.conv.state.session_id)

    # ---------- mensagens do cliente ----------
    def _client_event(self, type_: str, payload: dict, ts: float | None, seg: Segment | None = None) -> None:
        kw: dict = {"source": "client", "client_ts_ms": ts}
        if seg:
            kw |= {"turn_id": seg.turn_id, "response_id": seg.response_id}
        self.conv.emit(f"client_{type_}", payload, **kw)

    async def _on_json(self, m: dict) -> bool:
        t = m.get("type")
        if t == "user_audio":
            self.pending_header, self.client_speaking = m, False
        elif t == "text_input" and m.get("text", "").strip():
            await self._new_utterance(m["text"].strip(), {"input": "texto"})
        elif t == "vad":
            self._client_event("vad", m, m.get("client_ts_ms"))
            self._on_vad(m.get("event"))
        elif t == "playback":
            seg = self.seg_by_id.get(m.get("segment_id", ""))
            self._client_event("playback", m, m.get("client_ts_ms"), seg)
            if seg and m.get("event") == "start":
                self.played_in_turn = True
            if seg and m.get("event") == "end":
                self.conv.segment_delivered(seg.segment_id)
            if seg and m.get("event") == "discarded":
                self.discarded.add(seg.segment_id)
        elif t == "barge_in":
            seg = self.seg_by_id.get(m.get("segment_id", ""))
            self._client_event("barge_in", m, m.get("stop_ts_ms"), seg)
            await self._cancel_turn()
            if seg:
                self.conv.segment_interrupted(seg.segment_id)
                await self.send_json({"type": "cancel_response", "response_id": seg.response_id})
        elif t == "end_session":
            return True
        return False

    async def _on_audio(self, pcm: bytes) -> None:
        header, self.pending_header = self.pending_header or {}, None
        utt_id = str(header.get("utterance_id") or f"utt{int(time.time() * 1000)}")
        safe_id = re.sub(r"[^A-Za-z0-9_-]", "", utt_id)[:40]
        wav = self.audio_dir / f"cliente_{safe_id}.wav"
        _write_wav(wav, pcm, STT_SAMPLE_RATE)
        await self.send_json({"type": "status", "value": "thinking"})
        try:
            tr = await asyncio.wait_for(
                asyncio.to_thread(self.svc.stt.transcribe, pcm + STT_TAIL_SILENCE, STT_SAMPLE_RATE),
                timeout=STT_TIMEOUT_S,
            )
        except Exception as e:  # STT falhou: o cliente ouve um pedido para repetir; a sessão continua (R-13)
            self.conv.emit(
                "stt_error",
                {"utterance_id": utt_id, "error": type(e).__name__},
                turn_id=self.conv.next_turn_id(),
                response_id=None,
            )
            await self.send_json({"type": "transcript", "utterance_id": utt_id, "text": "", "low_confidence": True})
            await self._new_utterance("", {"utterance_id": utt_id, "low_confidence": True, "stt_error": True})
            return
        text = mask_text(tr.text)
        sensitive = text != tr.text
        stt_original = None
        if not sensitive and (fixed := corrigir_mes_curto(text)) != text:
            stt_original, text = text, fixed
        if sensitive:  # R-21: o cliente disse senha/código: o texto segue mascarado e o áudio dele é apagado
            wav.unlink(missing_ok=True)
            self.svc.sensitive.setdefault(self.conv.state.session_id, []).append(
                (float(header.get("speech_start_ms") or 0), float(header.get("speech_end_ms") or 0))
            )
            self.conv.emit(  # aparece no painel como intervenção de guardrail (antes do modelo e do log)
                "guardrail",
                {"stage": "pre_llm", "rule": "dado_sensivel_na_fala", "action": "mascarado_e_audio_silenciado"},
                turn_id=self.conv.next_turn_id(),
                response_id=None,
            )
        low = (not tr.text.strip()) or tr.no_speech_prob > 0.6 or tr.avg_logprob < -1.0
        meta = {
            "utterance_id": utt_id,
            "speech_start_ms": header.get("speech_start_ms"),
            "speech_end_ms": header.get("speech_end_ms"),  # último quadro com voz (relógio do cliente)
            "vad_decision_ms": header.get("vad_decision_ms"),  # decisão do VAD (relógio do cliente)
            "stt_ms": tr.latency_ms,
            "audio_ms": tr.audio_ms,
            "avg_logprob": round(tr.avg_logprob, 3),
            "no_speech_prob": round(tr.no_speech_prob, 3),
            "low_confidence": low,
            "audio_file": None if sensitive else f"{self.conv.state.session_id}/cliente_{safe_id}.wav",
        }
        self.conv.emit(
            "stt",
            meta
            | {
                "text": text,
                "device": tr.device,  # provedor efetivo: elevenlabs:scribe_v3 ou cuda/cpu (Whisper)
                "stt_fallback": getattr(self.svc.stt, "last_error", None),
                "audio_descartado": sensitive,
                "stt_original": stt_original,  # texto antes da correção "dia N de <mês>" (stt.corrigir_mes_curto)
            },
            turn_id=self.conv.next_turn_id(),
            response_id=None,
        )
        await self.send_json(
            {
                "type": "transcript",
                "utterance_id": utt_id,
                "text": text,
                "stt_ms": tr.latency_ms,
                "low_confidence": low,
            }
        )
        await self._new_utterance(text.strip(), meta)

    # ---------- pausas e união de falas ----------
    async def _new_utterance(self, text: str, meta: dict) -> None:
        agent_busy = self.turn_task is not None and not self.turn_task.done()
        prev = list(self.pending_text)
        if self.hold_task and not self.hold_task.done():  # continuação durante a espera
            self.hold_task.cancel()
        elif agent_busy and not self.played_in_turn and prev:
            await self._cancel_turn()  # ainda pensando na fala anterior (nada tocado): une as duas
            self.conv.emit("utterance_merged", {"partes": len(prev) + 1})
        elif not agent_busy and self._last_turn_unheard() and self.conv.retract_unheard_turn():
            # A resposta anterior foi toda descartada no navegador (o cliente continuava falando): é continuação.
            prev = [self.turn_text]
            self.conv.emit("utterance_merged", {"partes": 2, "motivo": "resposta_nao_ouvida"})
        else:
            if agent_busy:
                await self._cancel_turn()
            prev = []
        if prev and not text and meta.get("low_confidence") and not meta.get("stt_error"):
            # A parte nova não tinha fala (ruído depois da frase): a fala unida continua sendo a anterior, com a
            # confiança dela. Antes, o -inf da parte vazia fazia a Lume pedir para repetir uma frase entendida.
            meta = {**meta, "low_confidence": bool(self.last_meta.get("low_confidence")), "parte_vazia_ignorada": True}
        self.pending_text = prev + ([text] if text else [])
        self.last_meta = meta
        full = juntar_partes(self.pending_text)
        if full and fala_pendurada(full) and not meta.get("low_confidence"):
            self._hold(HOLD_MAX_S if self.client_speaking else HOLD_INCOMPLETE_S, "fala_pendurada", texto_parcial=full)
            return
        self._start_turn()

    def _hold(self, seconds: float, motivo: str, **extra: Any) -> None:
        """(Re)arma a espera: se nenhuma fala chegar em `seconds`, o turno começa com o que já foi dito."""
        if self.hold_task and not self.hold_task.done():
            self.hold_task.cancel()
        payload = {"motivo": motivo, "espera_s": seconds, **extra}
        self.conv.emit("pause_hold", payload, turn_id=self.conv.next_turn_id(), response_id=None)
        self.hold_task = asyncio.create_task(self._release_after_hold(seconds))

    def _on_vad(self, event: str | None) -> None:
        holding = self.hold_task is not None and not self.hold_task.done()
        if event in ("speech_start", "speech_real_start"):
            self.client_speaking = True
            if holding and event == "speech_start":  # voltou a falar: espera a continuação chegar
                self._hold(HOLD_MAX_S, "cliente_voltou_a_falar")
        elif event == "misfire":  # era ruído, não fala: volta à espera curta
            self.client_speaking = False
            if holding:
                self._hold(HOLD_INCOMPLETE_S, "falso_inicio_de_fala")

    async def _release_after_hold(self, seconds: float) -> None:
        await asyncio.sleep(seconds)
        self._start_turn()

    def _last_turn_unheard(self) -> bool:
        """Todos os trechos do último turno foram descartados pelo navegador, nenhum começou a tocar."""
        return bool(self.turn_segments) and not self.played_in_turn and set(self.turn_segments) <= self.discarded

    def _start_turn(self) -> None:
        text = juntar_partes(self.pending_text)
        self.turn_text, self.turn_segments = text, []
        self.played_in_turn = False
        self.turn_task = asyncio.create_task(self._run_turn(text, dict(self.last_meta)))

    async def _run_turn(self, text: str, meta: dict) -> None:
        produced = asyncio.Event()  # o agente já produziu algo para falar neste turno
        watchdog = asyncio.create_task(self._wait_messages(produced))
        try:
            async with contextlib.aclosing(self.conv.handle_turn(text, meta)) as segments:
                async for seg in segments:
                    produced.set()
                    await self._send_kind_updates()
                    await self._speak(seg)
            await self._send_kind_updates()
        finally:
            watchdog.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await watchdog
            with contextlib.suppress(Exception):
                await self.send_json({"type": "status", "value": "listening"})

    async def _wait_messages(self, produced: asyncio.Event) -> None:
        """Roteador ou modelo lentos: nunca silêncio sem explicação. Para assim que o agente tiver o que dizer."""
        t0 = time.perf_counter()
        for after_s, text in WAIT_MESSAGES:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(produced.wait(), timeout=max(0.0, after_s - (time.perf_counter() - t0)))
                return
            seg = self.conv.wait_segment(text)
            if seg is None:
                return
            await self._speak(seg)

    async def _send_kind_updates(self) -> None:
        """Trechos nascem como "espera" provisória; a classificação final (resposta/espera) chega ao navegador
        assim que o especialista a define, para a métrica de resposta útil medida no cliente."""
        for sid in list(self.provisional_sent):
            seg = self.seg_by_id.get(sid)
            if seg and not seg.provisional:
                self.provisional_sent.discard(sid)
                await self.send_json({"type": "segment_kind", "segment_id": sid, "kind": seg.kind})

    async def _speak_all(self, segs: list[Segment]) -> None:
        for s in segs:
            await self._speak(s)
        await self.send_json({"type": "status", "value": "listening"})

    async def _speak(self, seg: Segment) -> None:
        async with self.speak_lock:
            await self._speak_locked(seg)

    async def _speak_locked(self, seg: Segment) -> None:
        self.seq += 1
        seq = self.seq
        self.seg_by_id[seg.segment_id] = seg
        if seg.turn_id == self.conv.current_turn_id:
            self.turn_segments.append(seg.segment_id)
        if seg.provisional:
            self.provisional_sent.add(seg.segment_id)
        await self.send_json({"type": "status", "value": "speaking"})
        await self.send_json(
            {
                "type": "segment_start",
                "seq": seq,
                "segment_id": seg.segment_id,
                "response_id": seg.response_id,
                "turn_id": seg.turn_id,
                "text": seg.text,
                "kind": seg.kind,
                "provisional": seg.provisional,  # True: o especialista ainda vai dizer se é resposta ou espera
                # pergunta de confirmação: a tela mostra "Aguardando sua confirmação" depois que ela tocar inteira
                "asks_confirmation": seg.asks_confirmation,
            }
        )
        t0 = time.perf_counter()
        first_ms, pcm, error = None, bytearray(), None
        header = struct.pack("<I", seq)
        falado = para_fala(seg.text)  # só pronúncia; o texto já foi aprovado pela política de saída
        if self.conv.state.voz_lenta:  # o cliente pediu "mais devagar": pausas nas vírgulas
            falado = pausada(falado)
        anterior = self.last_spoken.get(seg.response_id)  # continuidade da entonação dentro da resposta
        self.last_spoken = {seg.response_id: falado}
        try:
            async for chunk in self.svc.tts.stream(falado, previous_text=anterior):
                if first_ms is None:
                    first_ms = round((time.perf_counter() - t0) * 1000, 1)
                pcm += chunk
                await self.send_bytes(header + chunk)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # TTS falhou (primário e fallback): texto aparece na tela, nunca silêncio mudo
            error = type(e).__name__
        finally:
            await self.send_json({"type": "segment_end", "seq": seq, "segment_id": seg.segment_id})
            fname = f"agente_{seg.segment_id}.wav"
            if pcm:
                _write_wav(self.audio_dir / fname, bytes(pcm), self.svc.tts_rate)
            provider = getattr(self.svc.tts, "last_provider_used", "") or getattr(self.svc.tts, "name", "?")
            self.conv.emit(
                "tts",
                {
                    "segment_id": seg.segment_id,
                    "provider": provider,
                    "fallback_reason": getattr(self.svc.tts, "last_error", None),
                    "first_chunk_ms": first_ms,
                    "total_ms": round((time.perf_counter() - t0) * 1000, 1),
                    "audio_ms": round(len(pcm) / 2 / self.svc.tts_rate * 1000, 1),
                    "chars": len(seg.text),
                    "chars_enviados": len(falado),  # o que o provedor cobra (texto depois da pronúncia)
                    "texto_falado": falado if falado != seg.text else None,
                    "error": error,
                    "audio_file": f"{self.conv.state.session_id}/{fname}" if pcm else None,
                },
                turn_id=seg.turn_id,
                response_id=seg.response_id,
            )

    # ---------- cancelamento ----------
    async def _cancel_turn(self) -> None:
        for task in (self.hold_task, self.turn_task):
            if task and not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

    async def _wait_turn(self) -> None:
        if self.turn_task and not self.turn_task.done():
            with contextlib.suppress(Exception):
                await self.turn_task


def _write_wav(path: Path, pcm: bytes, rate: int) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)


@app.websocket("/ws")
async def ws_endpoint(
    ws: WebSocket, cliente: str = "C-100231", origin: str = "live", scenario: str = "", run: str = ""
) -> None:
    """`scenario` e `run` só vêm do driver de evals: ligam a sessão à rodada de avaliação (painel e relatório).
    Nada do cenário (esperado, regras) chega ao agente: só estes identificadores, gravados nos eventos."""
    await ws.accept()
    svc = services
    backend = svc.backend() if svc else None
    if svc is None or backend is None or cliente not in CLIENTES:
        await ws.send_text(json.dumps({"type": "error", "message": "Servidor sem chave do LLM ou cliente inválido."}))
        await ws.close()
        return
    origin = origin if origin in ("live", "replay", "simulation", "eval") else "live"
    scenario_id = scenario if re.fullmatch(r"[A-Za-z0-9_-]{1,40}", scenario) else None  # cenário novo: só YAML
    run_id = run if re.fullmatch(r"run_[\w-]{1,80}", run) else None
    await VoiceSession(ws, svc, cliente, origin, backend, scenario_id=scenario_id, run_id=run_id).run()


class _RevalidatedStatic(StaticFiles):
    """Front sem build: o navegador sempre revalida (ETag), então uma alteração aparece no próximo recarregamento."""

    def file_response(self, *args, **kwargs):
        resp = super().file_response(*args, **kwargs)
        resp.headers["Cache-Control"] = "no-cache"
        return resp


app.include_router(observability_router)  # Observabilidade (R-37…R-41): /api/obs/*
app.mount("/", _RevalidatedStatic(directory=STATIC, html=True), name="static")
