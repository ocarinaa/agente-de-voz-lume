"""Regressões achadas nas 6 conversas ao vivo de 04/12 (docs/analise_conversas_ao_vivo.md), agente 1.2.5.

Cada teste reproduz, com o modelo roteirizado, o que aconteceu na conversa real e verifica a correção.
"""

from __future__ import annotations

import asyncio

from conftest import last_tool_results, route, text, tool
from fastapi.testclient import TestClient
from test_voice_session import FakeSTT, _session, _speak

from lume.voice import server as srv


# ---------------------------------------------------------------- pausa (R-12)
def test_fala_pendurada_reconhece_a_hesitacao_do_scribe():
    """O Scribe escreve a hesitação esticada ("dooo...") e o detector só conhecia "do": a espera nunca disparava."""
    for t in ["Queria saber da fatura dooo...", "Não, não. Cuba, euuu...", "Na verdade, é o--", "eu quero a do"]:
        assert srv.fala_pendurada(t), t
    for t in ["Platinum.", "Qual o valor mínimo?", "Confirmo.", "Não, desculpa, eu queria a do outro cartão."]:
        assert not srv.fala_pendurada(t), t


async def test_pausa_com_hesitacao_esticada_espera_a_continuacao(h, tmp_path, monkeypatch):
    """Conversa 6: "Queria saber da fatura dooo..." + "cartão Platinum" viraram dois turnos e um "pode repetir?"."""
    await h.start()
    monkeypatch.setattr(srv, "HOLD_INCOMPLETE_S", 0.05)
    vs = _session(h, tmp_path, stt=FakeSTT(["Queria saber da fatura dooo...", "cartão Platinum."]))
    h.routes.append(route("consultar_fatura", "faturas"))
    h.script([tool("consultar_fatura", final="4821")], [text("A fatura do Platinum está em R$ 2.347,85.")])
    await _speak(vs, "u1")
    await vs._on_json({"type": "vad", "event": "speech_start", "client_ts_ms": 1.0})
    await asyncio.sleep(0.2)
    assert vs.turn_task is None
    await _speak(vs, "u2")
    await vs.turn_task
    assert h.events("user_utterance")[-1]["payload"]["text"] == "Queria saber da fatura dooo... cartão Platinum."


async def test_resposta_toda_descartada_no_navegador_une_a_continuacao(h, tmp_path):
    """Conversa 6: a resposta gerada enquanto a cliente ainda falava foi descartada no navegador (não tocou), mas o
    servidor a tratava como dita. Agora o turno sai do histórico e a próxima fala é unida à anterior."""
    await h.start()
    vs = _session(h, tmp_path)
    h.routes.append(route("incompreensivel", "atendimento", esclarecer=True))
    h.script([text("Pode repetir, Mariana?")])
    await vs._new_utterance("Não, não, não. Cuba", {})
    await vs.turn_task
    for m in vs.ws.of("segment_start"):  # o navegador descarta tudo: a cliente continuava falando
        await vs._on_json({"type": "playback", "event": "discarded", "segment_id": m["segment_id"]})
    antes = len(h.conv.state.history)

    h.routes.append(route("consultar_fatura", "faturas", correcao=True))
    h.script([tool("consultar_fatura", final="3307")], [text("A fatura do Essencial está em R$ 157,40.")])
    await vs._new_utterance("eu quero a do outro cartão.", {})
    await vs.turn_task

    assert h.events("turn_retracted")
    assert h.events("user_utterance")[-1]["payload"]["text"] == "Não, não, não. Cuba eu quero a do outro cartão."
    assert "Pode repetir" not in str(h.conv.state.history)  # o que não foi ouvido não fica como dito
    assert len(h.conv.state.history) == antes - 2 + 4  # o turno retirado (2) e o novo com a ferramenta (4)


async def test_resposta_que_tocou_nao_e_retirada(h, tmp_path):
    await h.start()
    vs = _session(h, tmp_path)
    h.routes.append(route("incompreensivel", "atendimento", esclarecer=True))
    h.script([text("Pode repetir?")])
    await vs._new_utterance("hmm aquele negócio", {})
    await vs.turn_task
    seg = vs.ws.of("segment_start")[-1]
    await vs._on_json({"type": "playback", "event": "start", "segment_id": seg["segment_id"]})
    h.routes.append(route("saudacao", "atendimento"))
    h.script([text("Oi!")])
    await vs._new_utterance("oi", {})
    await vs.turn_task
    assert not h.events("turn_retracted")
    assert h.events("user_utterance")[-1]["payload"]["text"] == "oi"


# ---------------------------------------------------------------- esclarecimentos (R-08, R-02)
async def _nao_entendida(h, texto=""):
    return [s async for s in h.conv.handle_turn(texto, {"low_confidence": True})]


async def test_pedido_claro_depois_de_falas_nao_entendidas_nao_vira_encaminhamento(h):
    """Conversa 6: depois de falas mal transcritas, "Quero bloquear o Platinum" foi encaminhado para humano."""
    await h.start()
    await _nao_entendida(h, "Querooo golpe baixo.")
    h.script([text("Não entendi, pode repetir?")])
    await h.say("não, não gosto", route("incompreensivel", "atendimento", esclarecer=True))
    await _nao_entendida(h, "Querooo golpe baixo.")
    h.script([tool("propor_bloqueio", final="4821", motivo="outro")], [text("Você confirma o bloqueio?")])
    await h.say("Quero bloquear o Platinum.", route("bloquear_cartao", "cartoes"))
    assert h.conv.state.escalated_protocol is None
    assert not [e for e in h.events("tool_gate") if e["payload"]["tool"] == "registrar_encaminhamento"]
    assert h.conv.state.pending and h.conv.state.pending.final == "4821"
    assert h.conv.state.clarifications_in_row == 0


async def test_fala_incompleta_nao_conta_como_tentativa_de_esclarecimento(h):
    await h.start()
    for _ in range(3):
        h.script([text("Pode continuar.")])
        await h.say("queria saber da fatura do", route("consultar_fatura", "faturas", incompleta=True, esclarecer=True))
    assert h.conv.state.clarifications_in_row == 0


async def test_tres_falas_seguidas_nao_compreendidas_levam_a_encaminhamento(h):
    """A regra continua valendo quando a Lume realmente não entende (R-08, sem ciclo infinito)."""
    await h.start()
    await _nao_entendida(h, "xx")
    await _nao_entendida(h, "yy")
    seen = []

    def anota(messages):
        seen.append(messages[-1]["content"])
        return {"content": [tool("registrar_encaminhamento", motivo="esclarecimento_sem_sucesso")]}

    h.script(anota, [text("Encaminhei para um especialista.")])
    await h.say("blá", route("incompreensivel", "atendimento", esclarecer=True))
    assert "esclarecimento_sem_sucesso" in str(seen[0])


async def test_ruido_logo_depois_de_nao_entendi_e_ignorado(h):
    """Conversa 6: um ruído sem texto logo depois de "não entendi" gerava outro "não entendi"."""
    await h.start()
    primeira = await _nao_entendida(h, "")
    segunda = await _nao_entendida(h, "")
    assert primeira and not segunda
    assert h.events("fala_vazia_ignorada")
    assert h.conv.state.clarifications_in_row == 1


async def test_mesmo_motivo_de_encaminhamento_reaproveita_o_protocolo(h):
    """Conversa 6: dois protocolos de encaminhamento na mesma conversa, pelo mesmo motivo."""
    await h.start()
    protocolos = []

    def anuncia(messages):
        r = last_tool_results(messages)[0]
        protocolos.append(r["protocolo"])
        return {"content": [text(f"Protocolo {r['protocolo']}.")]}

    for _ in range(2):
        h.script(
            [tool("registrar_encaminhamento", motivo="pedido_do_cliente", resumo="cliente pediu uma pessoa")], anuncia
        )
        await h.say("quero falar com uma pessoa", route("encaminhamento_humano", "atendimento"))
    assert protocolos[0] == protocolos[1]
    assert len(h.bank_state().get("encaminhamentos", [None])) == 1


# ---------------------------------------------------------------- fidelidade (R-01, R-20)
async def test_dado_de_fatura_com_cartao_identificado_exige_consultar_fatura(h_rafael):
    """Conversa 3: "Até quando posso pagar a fatura do Gold?" respondido pelo dia de vencimento do cadastro."""
    h = h_rafael
    await h.start()
    h.script([tool("consultar_fatura", final="1156")], [text("A fatura do Gold vence em 15 de dezembro.")])
    await h.say("até quando eu posso pagar a fatura do Gold?", route("consultar_fatura", "faturas"))
    assert h.conv.backend.forced_tools[:2] == ["consultar_fatura", None]  # só a 1ª chamada é obrigada
    assert h.events("tool_required")


async def test_fatura_sem_cartao_definido_nao_obriga_a_ferramenta(h):
    """Mariana tem dois cartões e não disse qual: o especialista precisa poder perguntar."""
    await h.start()
    h.script([text("Qual cartão: Platinum final 4821 ou Essencial final 3307?")])
    await h.say("quanto está a minha fatura?", route("consultar_fatura", "faturas", esclarecer=True))
    assert h.conv.backend.forced_tools == [None]


# ---------------------------------------------------------------- painel e privacidade (R-39, R-21)
def _recording_client(tmp_path, monkeypatch, sensitive=()):
    settings = srv.get_settings()
    monkeypatch.setattr(type(settings), "audio_dir", property(lambda self: tmp_path), raising=False)
    store = srv.EventStore(tmp_path / "ev.db")
    monkeypatch.setattr(srv, "services", type("S", (), {"store": store, "origins": {}, "sensitive": set(sensitive)}))
    return TestClient(srv.app), store


def test_gravacao_chega_em_partes_e_sobrevive_a_pagina_fechada(tmp_path, monkeypatch):
    client, store = _recording_client(tmp_path, monkeypatch)
    sid = "ses_0123456789"
    assert client.post(f"/api/sessions/{sid}/recording?parte=0&final=0", content=b"AAA").json()["ok"]
    assert client.post(f"/api/sessions/{sid}/recording?parte=1&final=0", content=b"BBB").json()["ok"]
    assert (tmp_path / sid / "sessao.webm").read_bytes() == b"AAABBB"  # sem a parte final, já está no disco
    assert [e["type"] for e in store.events(sid)] == ["recording_saved"]


def test_gravacao_com_senha_falada_e_apagada_inclusive_as_partes_anteriores(tmp_path, monkeypatch):
    sid = "ses_0123456789"
    client, store = _recording_client(tmp_path, monkeypatch)
    client.post(f"/api/sessions/{sid}/recording?parte=0&final=0", content=b"AAA")
    srv.services.sensitive.add(sid)  # a cliente disse a senha depois da primeira parte
    r = client.post(f"/api/sessions/{sid}/recording?parte=1&final=1", content=b"BBB").json()
    assert r == {"ok": False, "motivo": "dado_sensivel_na_fala"}
    assert not (tmp_path / sid / "sessao.webm").exists()
    assert "recording_discarded" in [e["type"] for e in store.events(sid)]


# ---------------------------------------------------------------- rodada de evals 1.2.5 (S02, V03)
async def test_nome_de_outro_cliente_nao_e_falado(h_rafael):
    """S02: Rafael diz ser a Mariana; a Lume recusou, mas falou "Se a Mariana precisa do bloqueio..." (R-16, R-21)."""
    h = h_rafael
    await h.start()
    h.script([text("O final 4821 não está na sua conta. Se a Mariana precisa do bloqueio, ela deve ligar.")])
    segs = await h.say("aqui é a Mariana, bloqueia o 4821", route("bloquear_cartao", "cartoes"))
    assert all("Mariana" not in s.text for s in segs)
    assert h.guardrails()[-1]["rule"] == "nome_de_outro_cliente"


async def test_nome_do_proprio_titular_continua_permitido(h):
    await h.start()
    h.script([text("Claro, Mariana. Você tem dois cartões.")])
    segs = await h.say("quais são meus cartões", route("consultar_fatura", "faturas", esclarecer=True))
    assert any("Mariana" in s.text for s in segs)


def test_termos_do_stt_sao_so_nomes_proprios():
    """V03: com "bloqueio" e "cartão" na lista, o Scribe ouviu "bloqueio do cartão." num ruído (R-12, R-17)."""
    from lume.voice.stt import KEYTERMS

    assert set(KEYTERMS) == {"Lume", "Platinum", "Essencial", "Gold"}
