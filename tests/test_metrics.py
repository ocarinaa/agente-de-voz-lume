"""Indicadores calculados a partir de eventos persistidos (R-34, R-35): definições, censura e populações."""

from __future__ import annotations

from conftest import route, text, tool

from lume.observability.metrics import Filtro, compute, dist, effort, percentile, turn_latencies


def test_percentil_por_posicao_e_amostra_vazia_nao_vira_zero():
    vals = [100.0, 200.0, 300.0, 400.0, 500.0, 600.0, 700.0, 800.0, 900.0, 1000.0]
    assert percentile(vals, 50) == 500.0
    assert percentile(vals, 95) == 1000.0  # posição ceil(0,95 × 10) = 10
    assert dist([]) == {"n": 0, "p50": None, "p95": None}


def _ev(type_, turn, payload, client_ts=None):
    return {"type": type_, "turn_id": turn, "payload": payload, "client_ts_ms": client_ts}


def test_resposta_util_ignora_espera_e_censura_turno_sem_audio():
    events = [
        _ev("user_utterance", "t1", {"speech_end_ms": 1000.0}),
        _ev("segment", "t1", {"segment_id": "s1", "kind": "espera"}),
        _ev("segment", "t1", {"segment_id": "s2", "kind": "espera"}),
        _ev("segment_classified", "t1", {"segment_id": "s2", "kind": "resposta"}),
        _ev("client_playback", "t1", {"event": "start", "segment_id": "s1"}, 1800.0),
        _ev("client_playback", "t1", {"event": "start", "segment_id": "s2"}, 3500.0),
        _ev("turn_end", "t1", {"completed": True}),
        _ev("user_utterance", "t2", {"speech_end_ms": 9000.0}),
        _ev("turn_end", "t2", {"completed": True}),  # concluído e nada tocou: silêncio
        _ev("user_utterance", "t3", {}),  # caminho de texto: sem medição no navegador
        _ev("user_utterance", "t4", {"speech_end_ms": 20000.0}),
        _ev("segment", "t4", {"segment_id": "s4", "kind": "espera"}),
        _ev("client_playback", "t4", {"event": "start", "segment_id": "s4"}, 20900.0),
        _ev("client_barge_in", "t4", {"stop_latency_ms": 180.0}),  # cliente falou por cima da espera
        _ev("turn_end", "t4", {"completed": True}),
    ]
    rows = {r["turn_id"]: r for r in turn_latencies(events)}
    assert rows["t1"]["primeiro_audio_ms"] == 800.0 and rows["t1"]["resposta_util_ms"] == 2500.0
    assert rows["t2"]["censura"] == "sem_reproducao" and rows["t2"]["resposta_util_ms"] is None
    assert rows["t3"]["censura"] == "sem_medicao"
    assert rows["t4"]["censura"] == "interrompido_pelo_cliente" and rows["t4"]["primeiro_audio_ms"] == 900.0


def test_esforco_conta_esclarecimento_e_repeticao():
    events = [
        _ev("user_utterance", "t1", {}),
        _ev("segment", "t1", {"segment_id": "s1", "text": "Desculpe, não consegui entender. Pode repetir, por favor?"}),
        _ev("turn_end", "t1", {"completed": True}),
        _ev("user_utterance", "t2", {}),
        _ev("routing", "t2", {"precisa_esclarecer": False}),
        _ev("turn_end", "t2", {"completed": True}),
    ]
    assert effort(events) == {"turnos": 2, "esclarecimentos": 1, "repeticoes": 1}


async def test_indicadores_saem_por_origem_e_ferramentas_por_desfecho(h):
    await h.start()
    h.script([tool("consultar_fatura", final="4821")], [text("A fatura do Platinum está em R$ 2.347,85.")])
    await h.say("quanto está a fatura do platinum?", route("consultar_fatura", "faturas"))
    await h.conv.end("cliente_encerrou")

    m = compute(h.store)
    assert list(m) == ["simulation"]  # a única origem presente; nada misturado
    sim = m["simulation"]
    assert sim["sessoes"] == 1
    assert sim["ferramentas_ms"]["consultar_fatura"]["sucesso"]["n"] == 1
    assert sim["resolucao"]["contagem"]["resolvido"] == 1
    # caminho de texto: nenhum tempo de áudio inventado
    assert sim["tempos_ms"]["primeira_resposta_util"]["n"] == 0
    assert sim["tempos_ms"]["primeira_resposta_util"]["censurados"] == {"sem_medicao": 1}
    assert compute(h.store, Filtro(origens=["live"])) == {}
