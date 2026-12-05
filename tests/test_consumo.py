"""Consumo e custo estimado: soma certa, provedor local não custa, dado ausente não vira zero."""

from lume.observability.consumo import Precos, consumo, custo, resumo

P = Precos(llm_entrada_mtok=1.0, llm_cache_mtok=0.5, llm_saida_mtok=2.0, tts_mil_caracteres=0.05, stt_hora=0.36)


def ev(type_, payload, turn="t1"):
    return {"type": type_, "payload": payload, "turn_id": turn}


def _conversa(router_usage=True):
    usage_cerebras = {"prompt_tokens": 1000, "completion_tokens": 100, "prompt_tokens_details": {"cached_tokens": 400}}
    return [
        ev("stt", {"audio_ms": 10_000, "device": "elevenlabs:scribe_v3"}),
        ev("stt", {"audio_ms": 5_000, "device": "cuda"}),
        ev(
            "routing",
            {"source": "llm", "usage": {"prompt_tokens": 500, "completion_tokens": 20} if router_usage else None},
        ),
        ev("routing", {"source": "fallback_regras"}),  # regras: não chama o modelo
        ev("llm_call", {"usage": usage_cerebras}),
        ev("tts", {"provider": "elevenlabs", "chars": 10, "chars_enviados": 20}),
        ev("tts", {"provider": "elevenlabs", "chars": 8, "texto_falado": "doze letras"}),  # evento antigo
        ev("tts", {"provider": "piper", "chars": 30}),
        ev("turn_end", {"completed": True}),
    ]


def test_soma_tokens_caracteres_e_segundos_por_provedor():
    c = consumo(_conversa())
    assert c["especialistas"] == {"chamadas": 1, "entrada": 1000, "cache": 400, "saida": 100}
    assert c["roteador"]["chamadas"] == 1 and c["roteador"]["entrada"] == 500 and c["roteador"]["sem_registro"] == 0
    # cobrado: o que foi enviado (texto falado); evento antigo usa texto_falado; Piper é local
    assert c["tts"] == {"caracteres": 31, "trechos": 2, "caracteres_locais": 30}
    assert c["stt"]["segundos"] == 10.0 and c["stt"]["segundos_locais"] == 5.0


def test_custo_por_item_com_cache_mais_barato():
    k = custo(consumo(_conversa()), P)
    # especialistas: 600 × 1 + 400 × 0,5 + 100 × 2 por milhão = 0,001; roteador: 500 + 20 × 2 = 0,00054
    assert k["especialistas"] == 0.001 and k["roteador"] == 0.00054
    assert k["voz"] == round(31 / 1000 * 0.05, 6) and k["transcricao"] == round(10 / 3600 * 0.36, 6)
    assert k["completo"] and k["total"] == round(0.001 + 0.00054 + k["voz"] + k["transcricao"], 6)


def test_roteador_sem_registro_nao_vira_zero_e_custo_vira_piso():
    k = custo(consumo(_conversa(router_usage=False)), P)
    assert not k["completo"] and k["roteador"] is None and k["total"] is None
    assert k["piso"] == round(0.001 + k["voz"] + k["transcricao"], 6)


def test_preco_ausente_deixa_o_item_e_o_total_ausentes():
    sem_voz = Precos(1.0, 0.5, 2.0, None, 0.36)
    k = custo(consumo(_conversa()), sem_voz)
    assert k["voz"] is None and k["total"] is None and k["especialistas"] is not None


def test_resumo_separa_populacoes_e_ignora_sessao_sem_conversa():
    sessions = [{"session_id": s} for s in ("a", "b", "c")]
    events = {
        "a": _conversa(),
        "b": _conversa(router_usage=False),
        "c": [ev("tts", {"provider": "elevenlabs", "chars": 80})],  # só a saudação
    }
    r = resumo(sessions, events, P)
    assert r["atendimentos"] == 2 and r["sem_conversa"] == 1
    assert r["custo_total_usd"]["n"] == 1 and r["custo_piso_usd"]["n"] == 1
    assert r["composicao"]["populacao"] == "completos"
    assert [x["session_id"] for x in r["mais_caros"]] == ["a", "b"]
