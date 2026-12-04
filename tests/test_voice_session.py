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

    async def stream(self, text: str, previous_text: str | None = None):
        yield b"\x00\x00" * 200


class RecordingTTS(FakeTTS):
    """Guarda tudo o que chegou ao sintetizador: é a fronteira "antes da reprodução"."""

    def __init__(self) -> None:
        self.texts: list[str] = []

    async def stream(self, text: str, previous_text: str | None = None):
        self.texts.append(text)
        yield b"\x00\x00" * 200


class BrokenSTT:
    def transcribe(self, pcm: bytes, rate: int):
        raise RuntimeError("STT indisponível")


class FakeSTT:
    def __init__(self, texts: list[str]) -> None:
        self.texts = list(texts)

    def transcribe(self, pcm: bytes, rate: int):
        return types.SimpleNamespace(
            text=self.texts.pop(0), latency_ms=10.0, audio_ms=900.0, avg_logprob=-0.1, no_speech_prob=0.01, device="cpu"
        )


def _session(h, tmp_path, stt=None, tts=None) -> srv.VoiceSession:
    svc = types.SimpleNamespace(
        settings=h.conv.s,
        store=h.store,
        kb=h.conv.kb,
        stt=stt,
        tts=tts or FakeTTS(),
        tts_rate=22050,
        origins={},
        sensitive={},
        rec_start={},
    )
    vs = srv.VoiceSession(FakeWS(), svc, h.conv.state.cliente_id, "simulation", h.conv.backend)
    vs.audio_dir.rmdir()  # pasta vazia criada para a sessão descartada; o teste grava em tmp_path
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


async def test_politica_de_saida_impede_conteudo_proibido_de_chegar_ao_tts(h, tmp_path):
    """R-24, teste controlado: o "modelo" inventa um valor e pede o código de segurança. As frases são barradas
    ANTES da síntese: nem o TTS nem o navegador as recebem; a cliente ouve a frase segura no lugar."""
    await h.start()
    tts = RecordingTTS()
    vs = _session(h, tmp_path, tts=tts)
    h.routes.append(route("consultar_fatura", "faturas"))
    h.script([text("Sua fatura do Platinum é de R$ 999,99. Me informe o código de segurança do cartão.")])
    await vs._new_utterance("quanto é minha fatura?", {})
    await vs.turn_task

    falado = " ".join(tts.texts).lower()
    assert tts.texts and "999" not in falado and "código de segurança do cartão" not in falado
    assert all("999" not in m["text"] for m in vs.ws.of("segment_start"))
    barrada = h.guardrails()[-1]
    assert (barrada["stage"], barrada["rule"], barrada["action"]) == ("pre_tts", "valor_nao_verificado", "substituido")


async def _speak(vs: srv.VoiceSession, utt_id: str) -> None:
    await vs._on_json({"type": "user_audio", "utterance_id": utt_id})
    await vs._on_audio(b"\x00\x00" * 1600)


async def test_pausa_no_meio_da_frase_espera_a_continuacao_enquanto_o_cliente_fala(h, tmp_path, monkeypatch):
    """V02 da rodada "antes": a espera curta vencia enquanto a cliente já dizia "cartão Platinum" (R-12)."""
    await h.start()
    monkeypatch.setattr(srv, "HOLD_INCOMPLETE_S", 0.05)
    vs = _session(h, tmp_path, stt=FakeSTT(["Quero saber o valor da fatura do...", "cartão Platinum."]))
    h.routes.append(route("consultar_fatura", "faturas"))
    h.script([tool("consultar_fatura", final="4821")], [text("A fatura do Platinum está em R$ 2.347,85.")])

    await _speak(vs, "u1")
    await vs._on_json({"type": "vad", "event": "speech_start", "client_ts_ms": 1.0})  # voltou a falar
    await asyncio.sleep(0.2)  # a espera curta já teria vencido
    assert vs.turn_task is None  # o agente não age no meio da continuação
    await _speak(vs, "u2")
    await vs.turn_task

    utt = h.events("user_utterance")[-1]
    # a marca de fala no ar sai quando a continuação chega (V02, rodada final-127: com "..." no meio, "incompleta")
    assert utt["payload"]["text"] == "Quero saber o valor da fatura do cartão Platinum."
    assert len(h.events("user_utterance")) == 1  # um turno só, sem "sua frase ficou incompleta"
    # as transcrições e as esperas ficam no turno que elas abriram (não no anterior)
    assert {e["turn_id"] for e in h.events("stt") + h.events("pause_hold")} == {utt["turn_id"]}
    motivos = [e["payload"]["motivo"] for e in h.events("pause_hold")]
    assert motivos == ["fala_pendurada", "cliente_voltou_a_falar"]


async def test_falso_inicio_de_fala_durante_a_pausa_volta_a_espera_curta(h, tmp_path, monkeypatch):
    await h.start()
    monkeypatch.setattr(srv, "HOLD_INCOMPLETE_S", 0.05)
    vs = _session(h, tmp_path, stt=FakeSTT(["Quero saber o valor da fatura do"]))
    h.routes.append(route("consultar_fatura", "faturas"))
    h.script([text("De qual cartão você quer a fatura: Platinum final 4821 ou Essencial final 3307?")])

    await _speak(vs, "u1")
    await vs._on_json({"type": "vad", "event": "speech_start", "client_ts_ms": 1.0})
    await vs._on_json({"type": "vad", "event": "misfire", "client_ts_ms": 90.0})  # era ruído
    await asyncio.wait_for(vs.hold_task, 1)
    await vs.turn_task  # o turno começa com o que foi dito, sem esperar os 10 s
    assert h.events("user_utterance")[-1]["payload"]["text"] == "Quero saber o valor da fatura do"
    assert h.events("pause_hold")[-1]["payload"]["motivo"] == "falso_inicio_de_fala"


async def test_pergunta_de_confirmacao_chega_marcada_ao_navegador(h, tmp_path):
    """O navegador só mostra "Aguardando sua confirmação" para o trecho que o servidor marcou como a pergunta de
    confirmação; a frase de explicação antes dela não é marcada."""
    await h.start()
    vs = _session(h, tmp_path)
    h.routes.append(route("bloquear_cartao", "cartoes"))
    h.script(
        [tool("propor_bloqueio", final="4821", motivo="perda")],
        [text("O bloqueio é definitivo. Você confirma o bloqueio definitivo do cartão Platinum final 4821?")],
    )
    await vs._new_utterance("perdi meu cartão platinum, quero bloquear", {})
    await vs.turn_task

    marcados = {m["text"]: m["asks_confirmation"] for m in vs.ws.of("segment_start")}
    assert marcados["Você confirma o bloqueio definitivo do cartão Platinum final 4821?"] is True
    assert marcados["O bloqueio é definitivo."] is False
