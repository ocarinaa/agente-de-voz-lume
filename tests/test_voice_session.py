"""Sessão de voz no servidor, sem rede nem GPU: WebSocket, STT e TTS falsos; agente roteirizado (R-13).

Verifica a robustez do canal: falha do STT não derruba a sessão, demora do modelo não vira silêncio sem
explicação, e o navegador recebe a classificação final de cada trecho (resposta ou espera).
"""

from __future__ import annotations

import asyncio
import json
import types

from conftest import route, text, tool

from lume.voice import server as srv


class FakeWS:
    def __init__(self) -> None:
        self.msgs: list[dict] = []

    async def send_text(self, data: str) -> None:
        self.msgs.append(json.loads(data))

    async def send_bytes(self, data: bytes) -> None:
        pass

    def of(self, type_: str) -> list[dict]:
        return [m for m in self.msgs if m["type"] == type_]


class FakeTTS:
    name = "fake"

    async def stream(self, text: str):
        yield b"\x00\x00" * 200


class BrokenSTT:
    def transcribe(self, pcm: bytes, rate: int):
        raise RuntimeError("STT indisponível")


def _session(h, tmp_path, stt=None) -> srv.VoiceSession:
    settings = h.conv.s.model_copy(update={"audio_dir": tmp_path})
    svc = types.SimpleNamespace(
        settings=settings,
        store=h.store,
        kb=h.conv.kb,
        stt=stt,
        tts=FakeTTS(),
        tts_rate=22050,
        origins={},
        sensitive=set(),
    )
    vs = srv.VoiceSession(FakeWS(), svc, h.conv.state.cliente_id, "simulation", h.conv.backend)
    vs.conv, vs.audio_dir = h.conv, tmp_path  # a conversa do harness usa a API simulada em processo
    return vs


async def test_falha_do_stt_vira_pedido_para_repetir_e_a_sessao_continua(h, tmp_path):
    await h.start()
    vs = _session(h, tmp_path, stt=BrokenSTT())
    await vs._on_audio(b"\x00\x00" * 1600)
    await vs.turn_task
    assert h.events("stt_error")
    falas = [m["text"] for m in vs.ws.of("segment_start")]
    assert falas and "repetir" in falas[-1]
    assert not h.conv.state.ended


async def test_modelo_lento_gera_mensagem_de_espera_e_classificacao_chega_ao_navegador(h, tmp_path, monkeypatch):
    await h.start()
    monkeypatch.setattr(srv, "WAIT_MESSAGES", [(0.05, "Um instante, por favor.")])
    vs = _session(h, tmp_path)
    fast_route = h.conv.backend.route

    async def slow_route(*args):
        await asyncio.sleep(0.3)
        return await fast_route(*args)

    monkeypatch.setattr(h.conv.backend, "route", slow_route)
    h.routes.append(route("consultar_fatura", "faturas"))
    h.script(
        [text("Vou consultar."), tool("consultar_fatura", final="4821")],
        [text("A fatura do Platinum está em R$ 2.347,85.")],
    )
    await vs._new_utterance("quanto está a fatura do platinum?", {})
    await vs.turn_task

    starts = vs.ws.of("segment_start")
    assert [s["text"] for s in starts] == [
        "Um instante, por favor.",
        "Vou consultar.",
        "A fatura do Platinum está em R$ 2.347,85.",
    ]
    assert starts[0]["kind"] == "espera" and not starts[0]["provisional"]
    assert starts[1]["provisional"] and starts[2]["provisional"]
    kinds = {m["segment_id"]: m["kind"] for m in vs.ws.of("segment_kind")}
    assert kinds == {starts[1]["segment_id"]: "espera", starts[2]["segment_id"]: "resposta"}

    # a mensagem de espera pertence ao turno: mesmo turn_id e trace_id do roteamento
    wait_ev = next(e for e in h.events("segment") if e["payload"]["segment_id"] == starts[0]["segment_id"])
    routing = h.events("routing")[-1]
    assert (wait_ev["turn_id"], wait_ev["trace_id"]) == (routing["turn_id"], routing["trace_id"])
    assert h.conv.wait_segment("fora de turno") is None
