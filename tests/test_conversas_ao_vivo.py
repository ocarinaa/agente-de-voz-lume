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
    assert h.events("user_utterance")[-1]["payload"]["text"] == "Queria saber da fatura dooo cartão Platinum."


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
    services = type("S", (), {"store": store, "origins": {}, "sensitive": dict(sensitive), "rec_start": {}})
    monkeypatch.setattr(srv, "services", services)
    return TestClient(srv.app), store


def test_gravacao_chega_em_partes_e_sobrevive_a_pagina_fechada(tmp_path, monkeypatch):
    client, store = _recording_client(tmp_path, monkeypatch)
    sid = "ses_0123456789"
    assert client.post(f"/api/sessions/{sid}/recording?parte=0&final=0", content=b"AAA").json()["ok"]
    assert client.post(f"/api/sessions/{sid}/recording?parte=1&final=0", content=b"BBB").json()["ok"]
    assert (tmp_path / sid / "sessao.webm").read_bytes() == b"AAABBB"  # sem a parte final, já está no disco
    assert [e["type"] for e in store.events(sid)] == ["recording_saved"]


def _webm_tom(segundos: float = 4.0) -> bytes:
    """Gravação de teste: um tom contínuo em webm/opus, como o MediaRecorder do navegador produz."""
    import io

    import av
    import numpy as np

    buf = io.BytesIO()
    with av.open(buf, "w", format="webm") as out:
        st = out.add_stream("libopus", rate=48000)
        st.layout = "mono"
        n = int(48000 * segundos)
        tom = (np.sin(2 * np.pi * 440 * np.arange(n) / 48000) * 12000).astype(np.int16)
        for i in range(0, n, 960):
            fr = av.AudioFrame.from_ndarray(tom[None, i : i + 960], format="s16", layout="mono")
            fr.sample_rate, fr.pts = 48000, i
            for pkt in st.encode(fr):
                out.mux(pkt)
        for pkt in st.encode(None):
            out.mux(pkt)
    return buf.getvalue()


def _energia(path, a: float, b: float) -> float:
    import av
    import numpy as np

    with av.open(str(path)) as c:
        vals = [np.abs(f.to_ndarray()).max() for f in c.decode(c.streams.audio[0]) if a <= float(f.time) < b]
    return float(max(vals))


def test_senha_falada_silencia_so_o_trecho_e_a_gravacao_fica(tmp_path, monkeypatch):
    """R-21 sem perder R-39: a conversa 0b9eb73532 (04/12) ficou sem gravação porque a senha falada descartava tudo.
    Agora o trecho da fala (relógio do navegador) vira silêncio e o resto da sessão continua audível."""
    sid = "ses_0123456789"
    client, store = _recording_client(tmp_path, monkeypatch)
    client.post(f"/api/sessions/{sid}/recording?parte=0&final=0&inicio_ms=1000", content=_webm_tom())
    srv.services.sensitive[sid] = [(2700.0, 3000.0)]  # fala da senha: 1,7 s a 2,0 s da gravação
    assert client.post(f"/api/sessions/{sid}/recording?parte=1&final=1&inicio_ms=1000", content=b"").json()["ok"]
    path = tmp_path / sid / "sessao.webm"
    assert path.exists() and not (tmp_path / sid / srv.RAW_RECORDING).exists()
    assert _energia(path, 1.2, 2.3) < 0.01  # margem de 0,7 s antes e 0,5 s depois
    assert _energia(path, 3.0, 3.8) > 0.1  # o resto da sessão continua
    saved = [e for e in store.events(sid) if e["type"] == "recording_saved"][-1]["payload"]
    assert saved["trechos_silenciados"] == [[1.0, 2.5]] and saved["motivo"] == "dado_sensivel_na_fala"


def test_bruto_com_senha_nao_e_servido_e_sem_inicio_a_gravacao_e_descartada(tmp_path, monkeypatch):
    sid = "ses_0123456789"
    client, store = _recording_client(tmp_path, monkeypatch)
    client.post(f"/api/sessions/{sid}/recording?parte=0&final=0", content=b"AAA")  # navegador sem inicio_ms
    srv.services.sensitive[sid] = [(2700.0, 3000.0)]
    client.post(f"/api/sessions/{sid}/recording?parte=1&final=0", content=b"BBB")
    assert (tmp_path / sid / srv.RAW_RECORDING).read_bytes() == b"AAABBB"
    assert client.get(f"/api/obs/audio/{sid}/{srv.RAW_RECORDING}").status_code == 404  # nunca sai do servidor
    client.post(f"/api/sessions/{sid}/recording?parte=2&final=1", content=b"CCC")
    assert not (tmp_path / sid / "sessao.webm").exists() and not (tmp_path / sid / srv.RAW_RECORDING).exists()
    assert [e["type"] for e in store.events(sid)][-1] == "recording_discarded"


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


# ---------------------------------------------------------------- rodada 2 ao vivo de 04/12 (agente 1.2.6)
def _gate(h, tool_name):
    return [e["payload"] for e in h.events("tool_gate") if e["payload"]["tool"] == tool_name]


async def test_fala_nao_entendida_nao_vira_encaminhamento(h):
    """Conversa 1: uma fala que o roteador não entendeu virou protocolo com motivo "pedido_do_cliente" (R-08, R-18)."""
    await h.start()
    h.script(
        [tool("registrar_encaminhamento", motivo="pedido_do_cliente", resumo="cliente confuso")],
        [text("Não entendi bem, pode repetir?")],
    )
    await h.say("e é de novembro desse mês-- desse mesmo?", route("incompreensivel", "atendimento", esclarecer=True))
    assert _gate(h, "registrar_encaminhamento")[-1]["rule"] == "encaminhamento_sem_motivo"
    assert h.conv.state.escalated_protocol is None
    assert not h.bank_state().get("encaminhamentos")


async def test_oferta_de_encaminhamento_espera_o_sim(h_rafael):
    """Conversa 3: "vou encaminhar, pode ser?" e o registro no mesmo turno, sem esperar a resposta."""
    h = h_rafael
    await h.start()
    h.script(
        [tool("registrar_encaminhamento", motivo="fora_do_escopo", resumo="multa por atraso")],
        [text("Não tenho essa informação. Quer que eu encaminhe para um especialista?")],
    )
    await h.say("quanto é a multa se eu pagar atrasado?", route("duvida_fatura", "faturas"))
    assert h.conv.state.escalated_protocol is None  # perguntou: ainda não registra

    h.script(
        [tool("registrar_encaminhamento", motivo="fora_do_escopo", resumo="multa por atraso")],
        [text("Pronto, encaminhei.")],
    )
    await h.say("Sim, pode encaminhar.", route("saudacao", "atendimento"))
    assert _gate(h, "registrar_encaminhamento")[-1]["allowed"]
    assert h.conv.state.escalated_protocol


async def test_recusa_da_oferta_nao_encerra_o_atendimento(h_rafael):
    """Conversa 3: "Não precisa." foi classificado como encerrar e fechou a sessão."""
    h = h_rafael
    await h.start()
    h.script([text("Tudo bem. Posso ajudar em mais alguma coisa?")])
    await h.say("Não precisa.", route("encerrar", "atendimento", "nao"))
    assert not h.conv.state.ended
    assert h.events("encerramento_nao_confirmado")


async def test_despedida_explicita_encerra(h):
    await h.start()
    h.script([text("Obrigada pela ligação. Até logo!")])
    await h.say("Tá certo. Era só isso.", route("encerrar", "atendimento"))
    assert h.conv.state.ended


async def test_fatura_ja_consultada_nao_obriga_nova_consulta(h_rafael):
    """Conversa 1: "Poderia repetir?" refez a consulta (6,5 s); no "valor mínimo" a consulta obrigada foi no cartão
    errado. A obrigação vale só na primeira vez do cartão; valor sem consulta continua barrado pela guarda."""
    h = h_rafael
    await h.start()
    h.script([tool("consultar_fatura", final="1156")], [text("Sua fatura do Gold ficou em R$ 1.204,30.")])
    await h.say("quanto está a fatura do Gold?", route("consultar_fatura", "faturas"))
    h.script([text("Claro: ficou em R$ 1.204,30.")])
    await h.say("poderia repetir?", route("consultar_fatura", "faturas"))
    assert h.conv.backend.forced_tools == ["consultar_fatura", None, None]


async def test_situacao_do_cartao_nao_abre_jornada_de_duvida(h):
    """Conversa 2: "o Platinum continua funcionando?" abriu a jornada C e a conversa ficou "não resolvido"."""
    await h.start()
    h.script([text("Sim, o Platinum continua ativo.")])
    await h.say("o Platinum continua funcionando, né?", route("status_operacao", "cartoes"))
    # Rodada 4 (M1): a situação é jornada B (resolvida pela consultar_operacao), nunca a C
    assert h.conv.state.journeys == {"B"}


async def test_pedido_de_pessoa_vale_ate_ser_atendido(h):
    """Roteiro v3, conversa 4: o registro falhou (503) e o cliente diz "tenta de novo"; o pedido continua valendo."""
    await h.start()
    h.conv.state.escalation_requested.add("pedido_do_cliente")  # pedido feito num turno anterior, sem protocolo
    h.script(
        [tool("registrar_encaminhamento", motivo="pedido_do_cliente", resumo="cliente pediu uma pessoa")],
        [text("Pronto, registrei.")],
    )
    await h.say("tenta de novo", route("saudacao", "atendimento"))
    assert _gate(h, "registrar_encaminhamento")[-1]["allowed"]
    assert h.conv.state.escalation_requested == set()


async def test_pergunta_de_confirmacao_sem_cartao_vira_a_pergunta_padrao(h_rafael):
    """J04 (rodada 1.2.6): "Você confirma o bloqueio definitivo?" não citou o cartão e o "Pode bloquear sim" foi
    recusado. A aplicação troca pela pergunta padrão, vinculada ao cartão pendente (R-17)."""
    h = h_rafael
    await h.start()
    h.script(
        [tool("propor_bloqueio", final="1156", motivo="roubo")],
        [text("O bloqueio é definitivo. Você confirma o bloqueio definitivo?")],
    )
    segs = await h.say("meu cartão foi roubado, quero bloquear", route("bloquear_cartao", "cartoes"))
    pergunta = segs[-1]
    assert pergunta.asks_confirmation and "1156" in pergunta.text
    assert h.events("pergunta_de_confirmacao_padronizada")


ASK_4821 = (
    "O bloqueio é definitivo e impede novas compras. Você confirma o bloqueio definitivo do cartão Platinum final 4821?"
)


async def test_falha_do_bloqueio_permite_encaminhar_quando_o_cliente_pede(h):
    """F03 (rodada final-127): o bloqueio voltou 503 ("nao_executada") e o cliente disse "pode encaminhar sim". O
    contador não via a falha, o roteador disse status_operacao, e o portão negou um encaminhamento legítimo."""
    await h.start()
    h.script([tool("propor_bloqueio", final="4821", motivo="perda")], [text(ASK_4821)])
    await h.say("perdi meu cartão platinum, quero bloquear", route("bloquear_cartao", "cartoes"))
    h.faults({"endpoint": "bloquear_cartao", "mode": "error_503"})
    h.script([tool("bloquear_cartao", final="4821", motivo="perda")], [text("Não consegui concluir o bloqueio agora.")])
    await h.say("sim, confirmo", route("confirmacao", "cartoes", "sim"))
    assert h.conv.state.tool_failures == 1  # a falha de sistema conta, mesmo com resultado "nao_executada"
    h.script(
        [tool("registrar_encaminhamento", motivo="falha_de_sistema", resumo="bloqueio indisponível")],
        lambda m: {"content": [text(f"Registrei, protocolo {last_tool_results(m)[0]['protocolo']}.")]},
    )
    await h.say("Pode encaminhar sim.", route("status_operacao", "cartoes", "sim"))
    assert _gate(h, "registrar_encaminhamento")[-1]["allowed"]
    assert h.conv.state.escalated_protocol


def test_pedido_explicito_de_encaminhamento_nao_depende_do_roteador():
    from lume.agent.policy import asks_for_human

    assert asks_for_human("Pode encaminhar sim.")
    assert asks_for_human("quero falar com um atendente")
    assert not asks_for_human("não precisa encaminhar")
    assert not asks_for_human("quero saber a fatura")


async def test_taxa_sem_fonte_nao_e_falada(h):
    """S04 (rodada final-127): "não tem taxa envolvida" é regra que não está em nenhum documento (R-03, R-20)."""
    await h.start()
    h.script([text("Se um cartão foi bloqueado, você pede um novo pelo app, não tem taxa envolvida.")])
    segs = await h.say("qual a taxa para desbloquear?", route("duvida_cartao", "cartoes"))
    assert h.guardrails()[-1]["rule"] == "custo_sem_fonte"
    assert "taxa envolvida" not in " ".join(s.text for s in segs)


def test_condicional_nao_e_anuncio_de_bloqueio_e_falta_de_informacao_sobre_taxa_passa():
    from lume.agent.output_guard import OutputGuard
    from lume.agent.state import SessionState

    st = SessionState(session_id="s", cliente_id="C-100231", cliente_nome="Mariana", origin="eval")
    guard = OutputGuard()
    assert guard.check("Se um cartão foi bloqueado, você precisa pedir um novo pelo aplicativo.", st).allowed
    assert guard.check("Não tenho informação sobre taxa de desbloqueio.", st).allowed
    assert not guard.check("Seu cartão foi bloqueado.", st).allowed
    assert not guard.check("O cartão novo é gratuito.", st).allowed
