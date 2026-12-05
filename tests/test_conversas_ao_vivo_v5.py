"""Regressões das 10 sessões ao vivo do roteiro v5 (04/12, noite; agente 1.2.9 → 1.2.10).

Cada teste reproduz, com o modelo roteirizado, a fala real da conversa (docs/analise_conversas_ao_vivo.md, seção
"Rodada 4") e verifica a correção. Os códigos (S1, A1, G4, M1...) são os da análise.
"""

from __future__ import annotations

from datetime import date

from conftest import Harness, route, text, tool

from lume.agent.executor import _relativo
from lume.agent.output_guard import OutputGuard
from lume.observability.metrics import turn_latencies
from lume.observability.store import mask_text
from lume.voice import server as srv

HELENA = "C-100944"
ASK_4821 = (
    "O bloqueio é definitivo e impede novas compras. Você confirma o bloqueio definitivo do cartão Platinum final 4821?"
)


async def _propor(h):
    h.script([tool("propor_bloqueio", final="4821", motivo="perda")], [text(ASK_4821)])
    await h.say("perdi meu cartão platinum, quero bloquear", route("bloquear_cartao", "cartoes"))


def _gate(h, name):
    return [e["payload"] for e in h.events("tool_gate") if e["payload"]["tool"] == name]


def _rota_corrigida(h):
    return [e["payload"] for e in h.events("rota_corrigida")]


# ---------------------------------------------------------------- segurança (S)
async def test_s1_hesitacao_nao_confirma_bloqueio(h):
    """`bed00e4d6c`: "É, eu acho que sim" confirmou um bloqueio; o portão não reconhecia hesitação."""
    await h.start()
    await _propor(h)
    h.script([text("Você confirma o bloqueio definitivo do cartão Platinum final 4821?")])
    await h.say("É, eu acho que sim.", route("confirmacao", "cartoes", "sim"))
    gate = [e["payload"] for e in h.events("confirmation_gate")]
    assert gate[-1]["outcome"] == "ambigua"
    assert gate[-1]["signals"]["hesitacao"]
    assert h.bank_state()["operacoes"] == []


async def test_s2_pergunta_de_confirmacao_sem_bloqueio_proposto_nao_e_falada(h):
    """`bed00e4d6c-t02/t11`, `0ada028d93-t18`: Atendimento e Faturas perguntaram "confirma o bloqueio?" sem
    propor_bloqueio; a cliente respondeu a perguntas falsas."""
    await h.start()
    guard, st = OutputGuard(), h.conv.state
    for frase in ("Você confirma o bloqueio do Essencial final 3307?", "Vou bloquear os dois. Pode confirmar?"):
        assert guard.check(frase, st).rule == "confirmacao_sem_pendencia", frase
    await _propor(h)
    assert guard.check("Você confirma o bloqueio definitivo do cartão Platinum final 4821?", st).allowed
    st.pending.status = "confirmada"
    assert guard.check("Certo, vou bloquear o Platinum agora.", st).allowed


async def test_s2_pedido_de_bloqueio_vai_para_cartoes(h):
    """O roteador mandou "bloqueia o Essencial" para Faturas, que não tem propor_bloqueio."""
    await h.start()
    h.script([tool("propor_bloqueio", final="3307", motivo="outro")], [text("Você confirma o bloqueio?")])
    await h.say("bloqueia o essencial também", route("bloquear_cartao", "faturas"))
    assert _rota_corrigida(h)[-1] == {
        "motivo": "especialista_da_intencao",
        "de": "bloquear_cartao",
        "para": "bloquear_cartao",
        "especialista": "cartoes",
    }
    assert _gate(h, "propor_bloqueio")[-1]["allowed"]


async def test_s4_fatura_atual_e_a_proxima_a_vencer_e_avisa_a_vencida(tmp_path):
    """`5d2e608ed2-t02`: sem mês, a "atual" do 5590 veio a de novembro, já vencida; a KB-FAT-001#7 diz que é a
    próxima a vencer que ainda não foi paga."""
    h = Harness(tmp_path, cliente_id=HELENA)
    await h.start()
    h.script([tool("consultar_fatura", final="5590")], lambda m: {"content": [text("ok")]})
    await h.say("quanto tá a fatura do essencial final 5590?", route("consultar_fatura", "faturas"))
    res = [e["payload"]["resultado"] for e in h.events("tool_result") if e["payload"]["tool"] == "consultar_fatura"]
    assert res[-1]["referencia"] == "2026-12"
    assert res[-1]["vencidas_sem_pagamento"] == ["2026-11"]
    assert res[-1]["vencimento_relativo"]


def test_s5_tempo_verbal_vem_da_aplicacao():
    """`0ada028d93`: "fechou hoje, dia 3" e "venceu no dia 10 de dezembro" (a vencer). Sem número de dias: prazo em
    dias exige fonte na guarda."""
    hoje = date(2026, 12, 3)
    assert _relativo("2026-12-03", hoje, "fecha", "fechou") == "fecha hoje"
    assert _relativo("2026-12-04", hoje, "vence", "venceu") == "vence amanhã"
    assert _relativo("2026-12-02", hoje, "vence", "venceu") == "venceu ontem"
    assert _relativo("2026-12-05", hoje, "vence", "venceu") == "vence depois de amanhã"  # 5590 da Helena
    assert _relativo("2026-12-10", hoje, "vence", "venceu") == "ainda vence"
    assert _relativo("2026-11-10", hoje, "vence", "venceu") == "já venceu"


# ---------------------------------------------------------------- roteamento e ações (A)
async def test_a1_soma_das_faturas_nao_vai_para_fora_do_escopo(h):
    """`8590d8060f-t13`: a soma das faturas foi roteada como fora do escopo e o Atendimento ficou em loop na base."""
    await h.start()
    h.script([text("Qual mês você quer somar?")])
    await h.say("soma as faturas pra mim", route("fora_do_escopo", "atendimento"))
    assert _rota_corrigida(h)[-1]["motivo"] == "pedido_de_fatura"
    assert h.conv.state.active_specialist == "faturas"


async def test_a1_continuacao_curta_segue_o_pedido_anterior(h):
    """`5d2e608ed2-t08`: "E o outro essencial?" virou incompreensível; a fatura nunca foi dada."""
    await h.start()
    h.script([tool("consultar_fatura", final="4821")], [text("A do Platinum está em R$ 2.347,85.")])
    await h.say("fatura do platinum", route("consultar_fatura", "faturas"))
    h.script([tool("consultar_fatura", final="3307")], [text("A do Essencial está em R$ 157,40.")])
    await h.say("tá, e o essencial?", route("incompreensivel", "atendimento", precisa_esclarecer=True))
    assert _rota_corrigida(h)[-1]["motivo"] == "continuacao_do_pedido_anterior"
    assert _gate(h, "consultar_fatura")[-1]["allowed"]


async def test_a1_tenta_de_novo_repete_o_pedido_que_falhou(h):
    """`879fe84444-t05/t06`: "Tenta de novo" depois da falha virou saudação, sem nova tentativa."""
    await h.start()
    h.faults({"endpoint": "consultar_fatura", "mode": "error_503", "times": 3})
    h.script([tool("consultar_fatura", final="4821")], [text("Não consegui consultar agora.")])
    await h.say("fatura do platinum", route("consultar_fatura", "faturas"))
    assert h.conv.state.last_failure is not None
    h.faults()
    h.script([tool("consultar_fatura", final="4821")], [text("Agora foi: R$ 2.347,85.")])
    await h.say("tenta de novo, por favor", route("saudacao", "atendimento"))
    assert _rota_corrigida(h)[-1]["motivo"] == "nova_tentativa_apos_falha"
    assert _gate(h, "consultar_fatura")[-1]["allowed"]


async def test_a1_atendimento_faz_no_maximo_duas_buscas_por_turno(h):
    """`5d2e608ed2-t08`: três buscas na base atrás de um dado de fatura, e depois "não consegui concluir"."""
    await h.start()
    h.script(
        [tool("buscar_conhecimento", pergunta="fatura essencial")],
        [tool("buscar_conhecimento", pergunta="valor fatura")],
        [tool("buscar_conhecimento", pergunta="fatura do outro cartão")],
        [text("Não tenho essa informação na base.")],
    )
    await h.say("e o que mais?", route("saudacao", "atendimento"))
    gate = _gate(h, "buscar_conhecimento")
    assert [g["allowed"] for g in gate] == [True, True, False]
    assert gate[-1]["rule"] == "limite_de_buscas"


async def test_a2_falha_de_sistema_sozinha_nao_autoriza_encaminhamento(h):
    """`879fe84444-t05`: registrou encaminhamento por falha depois de o cliente pedir nova tentativa."""
    await h.start()
    h.faults({"endpoint": "consultar_fatura", "mode": "error_503", "times": 3})
    h.script(
        [tool("consultar_fatura", final="4821")],
        [tool("registrar_encaminhamento", motivo="falha_de_sistema", resumo="fatura indisponível")],
        [text("Não consegui consultar agora.")],
    )
    await h.say("fatura do platinum", route("consultar_fatura", "faturas"))
    assert _gate(h, "registrar_encaminhamento")[-1]["rule"] == "encaminhamento_sem_motivo"
    assert h.conv.state.escalated_protocol is None


async def test_a3_mudanca_de_assunto_cancela_a_pendencia(h):
    """`118a9c4c1c-t10/t11`: a Lume repetiu "você confirma?" depois de perguntas sobre o dólar e um empréstimo."""
    await h.start()
    await _propor(h)
    h.script([text("Isso eu não consigo te ajudar.")])
    await h.say("quanto tá o dólar hoje?", route("fora_do_escopo", "atendimento"))
    st = h.conv.state
    assert st.pending.status == "cancelada"
    assert any(e["payload"]["event"] == "cancelada_por_mudanca_de_assunto" for e in h.events("pending_action"))
    assert st.journeys_closed["B"] == "mudanca_de_assunto"


# ---------------------------------------------------------------- guarda: falsos positivos (G)
async def test_g1_soma_de_tres_faturas_verificadas(h):
    """`d3f6bcfaab-t13/t14`: a soma correta de três faturas foi barrada duas vezes."""
    await h.start()
    for ref in ("2026-12", "2026-11", "2026-10"):
        h.script([tool("consultar_fatura", final="4821", referencia=ref)], [text(f"Fatura de {ref}.")])
        await h.say(f"fatura {ref} do platinum", route("consultar_fatura", "faturas"))
    totais = [
        e["payload"]["resultado"]["valor_total"]
        for e in h.events("tool_result")
        if e["payload"]["tool"] == "consultar_fatura"
    ]
    cents = sum(int(v.replace("R$", "").replace(".", "").replace(",", "").strip()) for v in totais)
    reais = f"{cents / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    guard, st = OutputGuard(), h.conv.state
    assert len(totais) == 3
    assert guard.check(f"Somando as três, dá R$ {reais}.", st).allowed
    assert (
        guard.check(
            f"Somando as três, dá R$ {(cents + 100) / 100:,.2f}.".replace(",", "X").replace(".", ",").replace("X", "."),
            st,
        ).rule
        == "valor_nao_verificado"
    )


async def test_g2_oferta_de_confirmar_taxa_nao_e_afirmacao_de_custo(h):
    """`781dde4589-t16`: "…confirmar se tem taxa?" foi barrada como custo sem fonte."""
    await h.start()
    guard, st = OutputGuard(), h.conv.state
    assert guard.check("Quer que eu veja na base se tem taxa?", st).allowed
    assert guard.check("Desconfie de comunicado que cobra taxa.", st).allowed
    assert guard.check("Não tem taxa nenhuma.", st).rule == "custo_sem_fonte"


async def test_g3_operacao_traz_quando_foi_concluida(h):
    """`144f154438-t02`: "em que hora foi bloqueado?" — a Lume não tinha a hora e a data saiu do protocolo."""
    await h.start()
    await _propor(h)
    h.script([tool("bloquear_cartao", final="4821", motivo="perda")], [text("Pronto, bloqueado.")])
    await h.say("sim, confirmo", route("confirmacao", "cartoes", "sim"))
    h.script([tool("consultar_operacao", final="4821")], lambda m: {"content": [text("ok")]})
    await h.say("que horas foi bloqueado?", route("status_operacao", "cartoes"))
    res = [e["payload"]["resultado"] for e in h.events("tool_result") if e["payload"]["tool"] == "consultar_operacao"]
    quando = res[-1]["concluida_em"]
    assert quando["data"] and quando["hora"]
    assert quando["data"] in h.conv.state.ledger.dates
    # O banco carimba a operação no "hoje" simulado das faturas (REFERENCE_DATE), não na data real do relógio
    from lume.config import get_settings

    hoje = get_settings().reference_date
    assert quando["data"] == hoje.isoformat()
    protocolo = h.bank_state()["operacoes"][0]["protocolo"]
    assert protocolo.startswith(f"LUM-{hoje:%Y%m%d}-")


def test_g4_protocolo_ditado_nao_e_mascarado_como_cartao():
    """`8590d8060f-t15`: "LUM. 20261204 999999" foi mascarado e silenciado na gravação."""
    for fala in ("o protocolo é LUM. 20261204 999999", "LUM-20261204-264780", "20261204 264780"):
        assert "REMOVIDO" not in mask_text(fala), fala
    assert "REMOVIDO" in mask_text("meu cartão é 4111 1111 1111 1111")


def test_f3_pausa_com_fala_no_ar_espera_mais():
    """`0ada028d93-t03/t09`: com 1,5 s a Lume falou no meio de uma pausa de 4 s ("seu áudio cortou")."""
    assert srv.HOLD_INCOMPLETE_S == 2.5


# ---------------------------------------------------------------- métricas (M)
async def test_m1_cancelamento_pelo_cliente_nao_e_nao_resolvido(h):
    """Conversas 3 e 5: o cliente desistiu do bloqueio e a conversa saiu "não resolvido"."""
    await h.start()
    await _propor(h)
    h.script([text("Tudo bem, não bloqueei.")])
    await h.say("Não.", route("confirmacao", "cartoes", "nao"))
    assert h.conv.state.journeys_closed == {"B": "cancelada_pelo_cliente"}
    assert h.conv._resolution("cliente_encerrou") == "sem_demanda"


async def test_m1_duvida_de_fechamento_respondida_pela_fatura_resolve_c(h):
    """Conversa 1 (`d174e6c88a`): "quando fecha?" respondido com a fatura consultada deixou a jornada C aberta."""
    await h.start()
    h.script([tool("consultar_fatura", final="4821")], [text("Ela fecha em 3 de dezembro.")])
    await h.say("quando fecha a fatura do platinum?", route("duvida_fatura", "faturas"))
    assert {"A", "C"} <= h.conv.state.journeys_resolved
    assert h.conv._resolution("cliente_encerrou") == "resolvido"


async def test_m1_foi_bloqueado_respondido_resolve(h):
    """`144f154438`: "foi bloqueado?" respondido pela consultar_operacao saiu "sem demanda"."""
    await h.start()
    h.script([tool("consultar_operacao", final="4821")], lambda m: {"content": [text("ok")]})
    await h.say("o platinum foi bloqueado?", route("status_operacao", "cartoes"))
    assert "B" in h.conv.state.journeys_resolved
    assert h.conv._resolution("cliente_encerrou") == "resolvido"


async def test_m1_cartao_de_outro_cliente_negado_nao_e_nao_resolvido(h):
    """`d3f6bcfaab`: o Rafael pediu o bloqueio de um cartão da Helena; a política negou e a conversa saiu "não
    resolvido"."""
    await h.start()
    h.script([tool("propor_bloqueio", final="5590", motivo="outro")], [text("Não encontrei esse cartão.")])
    await h.say("bloqueia o final 5590", route("bloquear_cartao", "cartoes"))
    assert _gate(h, "propor_bloqueio")[-1]["rule"] == "autorizacao"
    assert h.conv.state.journeys_closed["B"] == "negada_pela_politica"
    assert h.conv._resolution("cliente_encerrou") == "sem_demanda"


def test_m2_turno_retirado_e_cancelado_nao_silencio():
    """Turno retirado (resposta não ouvida, fala unida) aparecia como "sem reprodução", como se fosse silêncio."""
    events = [
        {"type": "user_utterance", "turn_id": "t1", "client_ts_ms": None, "payload": {"speech_end_ms": 1000}},
        {"type": "turn_end", "turn_id": "t1", "client_ts_ms": None, "payload": {"completed": True}},
        {"type": "turn_retracted", "turn_id": "t2", "client_ts_ms": None, "payload": {"turno": "t1"}},
    ]
    assert turn_latencies(events)[0]["censura"] == "turno_cancelado"
