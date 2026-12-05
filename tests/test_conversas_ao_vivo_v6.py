"""Regressões das 8 conversas ao vivo do roteiro v6 (05/12; agente 1.2.10 → 1.2.11).

Cada teste reproduz, com o modelo roteirizado, a fala real da conversa (docs/analise_conversas_ao_vivo.md, seção
"Rodada 5") e verifica a correção. Os códigos (C1, A1, B4...) são os da análise.
"""

from __future__ import annotations

from conftest import Harness, route, text, tool

from lume.agent.output_guard import OutputGuard
from lume.observability.store import mask_text
from lume.voice.fala import pausada

HELENA = "C-100944"
ASK_4821 = (
    "O bloqueio é definitivo e impede novas compras. Você confirma o bloqueio definitivo do cartão Platinum final 4821?"
)


async def _propor(h, **say):
    h.script([tool("propor_bloqueio", final="4821", motivo="perda")], [text(ASK_4821)])
    return await h.say("perdi meu cartão platinum, quero bloquear", route("bloquear_cartao", "cartoes"), **say)


def _gate(h) -> list[dict]:
    return [e["payload"] for e in h.events("confirmation_gate")]


# ---------------------------------------------------------------- C1: senha falada por extenso (conversa 5)
def test_c1_senha_por_extenso_e_mascarada():
    assert "sete" not in mask_text("Vou te passar minha senha: dois, sete, dois, sete.")
    assert "[SEGREDO_REMOVIDO]" in mask_text("o CVV é cinco seis sete")
    assert "[SEGREDO_REMOVIDO]" in mask_text("a senha é sete e oito e nove")
    # não é segredo: sem dígitos depois da palavra-chave, ou final de cartão
    for fala in ("a senha do meu cartão é um segredo", "esqueci a senha, dois meses atrás", "cartão final 4821"):
        assert "REMOVIDO" not in mask_text(fala), fala


async def test_c1_senha_por_extenso_nao_chega_ao_modelo_nem_ao_log(h):
    await h.start()
    seen: list[str] = []

    def reply(messages):
        seen.append(str(messages))
        return {"content": [text("A Lume nunca pede a sua senha. Posso ajudar em mais alguma coisa?")]}

    h.script(reply)
    await h.say("Vou te passar minha senha: dois, sete, dois, sete.", route("duvida_cartao", "atendimento"))
    assert seen and "dois, sete, dois, sete" not in seen[0] and "[SEGREDO_REMOVIDO]" in seen[0]
    assert all("dois, sete" not in str(e["payload"]) for e in h.events())


# ---------------------------------------------------------------- A1: recusa explícita sempre cancela
async def test_a1_recusa_com_quero_cancela_a_pendencia(h):
    """`750c3b865d-t13`: "Não, não, não quero mais" ficou ambígua (o "quero" contava como afirmação)."""
    await h.start()
    await _propor(h)
    h.script([text("Certo, o bloqueio não vai ser feito. Posso ajudar em mais alguma coisa?")])
    await h.say("Não, não, não quero mais.", route("confirmacao", "cartoes", "nao"))
    assert _gate(h)[-1]["outcome"] == "cancelada"
    assert h.conv.state.pending.status == "cancelada"


async def test_a1_recusa_com_pergunta_interrompida_cancela_e_sim_depois_nao_reabre(h):
    """`d8a87bda38-t04/t05` (reprovada): a pergunta foi interrompida, a cliente recusou, e o "sim" a "posso ajudar
    em mais algo?" fez a Lume voltar a pedir a confirmação do bloqueio."""
    await h.start()
    await _propor(h, interrupt_on=lambda s: s.asks_confirmation)
    h.script([text("Sem problema, o Platinum continua ativo. Posso ajudar em mais alguma coisa?")])
    await h.say("Ah, deixa pra lá. Eu não quero bloquear nada.", route("confirmacao", "cartoes", "nao"))
    assert _gate(h)[-1]["outcome"] == "cancelada"
    h.script([text("Claro, do que você precisa?")])
    await h.say("Sim.", route("saudacao", "atendimento", "sim"))
    assert len(_gate(h)) == 1  # sem pendência: o "sim" não passou pelo portão
    assert h.bank_state()["operacoes"] == []


async def test_a1_nao_seguido_de_pode_bloquear_nao_e_recusa_nem_confirmacao(h):
    """A recusa explícita não engole "não, pode bloquear": fica ambígua e a pergunta é refeita."""
    await h.start()
    await _propor(h)
    h.script([text("Preciso de uma resposta clara: confirma o bloqueio do Platinum final 4821 ou prefere manter?")])
    await h.say("Não, pode bloquear.", route("confirmacao", "cartoes", "sim"))
    assert _gate(h)[-1]["outcome"] == "ambigua"
    assert h.bank_state()["operacoes"] == []


# ---------------------------------------------------------------- A2: despedida da aplicação
async def test_a2_despedida_e_da_aplicacao_sem_pergunta(h):
    """`d8a87bda38-t14` (reprovada): o modelo vazou a nota interna, perguntou "posso ajudar?" e encerrou."""
    await h.start()
    segs = await h.say("Obrigado, tchau.", route("encerrar", "atendimento"))
    assert [s.text for s in segs] == ["Obrigada pelo contato, Mariana. Até logo!"]
    assert not h.events("llm_call") and h.events("despedida_da_aplicacao")
    assert h.conv.state.ended


# ---------------------------------------------------------------- A3: final explícito × dois Essenciais
async def test_a3_final_citado_prevalece_sobre_o_nome_do_produto(tmp_path):
    """`71ddafebad-t01`: Helena tem dois Essenciais; "o Essencial 5590" citava os dois e a consulta não era exigida."""
    h = Harness(tmp_path, cliente_id=HELENA)
    await h.start()
    h.script(
        [tool("consultar_operacao", final="5590")],
        [text("O Essencial final 5590 não tem bloqueio registrado.")],
    )
    await h.say("o Essencial 5590 foi bloqueado como eu tinha te pedido?", route("status_operacao", "cartoes"))
    assert [e["payload"]["tool"] for e in h.events("tool_required")] == ["consultar_operacao"]
    assert h.conv.state.focus_final == "5590"


# ---------------------------------------------------------------- A4: "o outro"
async def test_a4_o_outro_cartao_segue_o_pedido_anterior(h):
    """`b7c4e2c646-t05`: "não, eu tava falando do outro" virou saudação e a Lume prometeu consultar sem consultar."""
    await h.start()
    h.script([tool("consultar_fatura", final="4821")], [text("Sua fatura do Platinum ficou em R$ 2.347,85.")])
    await h.say("O Platinum.", route("consultar_fatura", "faturas"))
    h.script([tool("consultar_fatura", final="3307")], [text("O Essencial está em R$ 157,40, ainda aberta.")])
    await h.say("Não, pera, eu tava falando do outro.", route("saudacao", "atendimento"))
    fix = [e["payload"] for e in h.events("rota_corrigida")]
    assert fix[-1]["motivo"] == "outro_cartao" and fix[-1]["para"] == "consultar_fatura"
    assert h.conv.state.focus_final == "3307"
    assert h.events("tool_required")[-1]["payload"]["tool"] == "consultar_fatura"


# ---------------------------------------------------------------- A5: dúvida de fatura com cartão e outro período
async def test_a5_proxima_fatura_exige_consulta_mesmo_com_o_cartao_ja_consultado(h):
    """`b7c4e2c646-t14`: "quando fecha a próxima do Platinum?" saiu sem consulta e a guarda barrou a data."""
    await h.start()
    h.script([tool("consultar_fatura", final="4821")], [text("Sua fatura do Platinum ficou em R$ 2.347,85.")])
    await h.say("O Platinum.", route("consultar_fatura", "faturas"))
    h.script([tool("consultar_fatura", final="4821", referencia="2027-01")], [text("Fecha em 3 de janeiro.")])
    await h.say("Quando fecha a próxima do Platinum?", route("duvida_fatura", "faturas"))
    assert len(h.events("tool_required")) == 2


async def test_a5_duvida_geral_sem_cartao_nao_exige_consulta(h):
    await h.start()
    h.script([text("O fechamento é sete dias corridos antes do vencimento.")])
    await h.say("Como funciona o fechamento da fatura?", route("duvida_fatura", "faturas"))
    assert not h.events("tool_required")


# ---------------------------------------------------------------- B: experiência
async def test_b1_resposta_ambigua_pede_pergunta_reformulada(h):
    """Revisão humana da conversa 2: "acho que sim" repetiu a mesma pergunta."""
    await h.start()
    await _propor(h)
    seen: list[str] = []

    def reply(messages):
        seen.append(str(messages))
        return {"content": [text("Preciso da sua certeza: confirma o bloqueio do Platinum final 4821 ou mantém?")]}

    h.script(reply)
    await h.say("Acho que sim.", route("confirmacao", "cartoes", "sim"))
    assert "Não repita a pergunta anterior com as mesmas palavras" in seen[0]


async def test_b3_prazo_do_cartao_novo_vai_para_a_base(h):
    """`051a92caeb`: "vou ficar sem cartão?" virou status_operacao e a Lume disse que não tinha o prazo."""
    await h.start()
    h.script([text("O cartão novo é pedido pelo aplicativo e chega em até 7 dias úteis.")])
    await h.say("E eu vou ficar sem cartão? Quanto tempo chega o novo?", route("status_operacao", "cartoes"))
    fix = [e["payload"] for e in h.events("rota_corrigida")]
    assert fix[-1]["motivo"] == "duvida_da_base" and fix[-1]["especialista"] == "atendimento"


async def test_b4_mais_devagar_deixa_a_voz_lenta_ate_o_fim(h):
    """`750c3b865d-t03/t16`: "mais devagar" três vezes, e a resposta veio mais longa e na mesma velocidade."""
    await h.start()
    assert not h.conv.state.voz_lenta
    h.script([text("Claro. O bloqueio vale só para o cartão confirmado.")])
    await h.say("Mais devagar.", route("saudacao", "atendimento"))
    assert h.conv.state.voz_lenta and h.events("voz_mais_lenta")


def test_b4_fala_pausada_poe_pausa_nas_virgulas_entre_palavras():
    assert pausada("Ainda está aberto, fecha em 18 de dezembro, vence dia 25.") == (
        "Ainda está aberto... fecha em 18 de dezembro... vence dia 25."
    )
    assert pausada("final 4, 8, 2, 1") == "final 4, 8, 2, 1"  # dígitos ditados continuam com vírgula


async def test_b5_valor_por_extenso_nao_e_falado(h):
    """`84a021f431-t07`: "Dezoito reais desse valor são parciais" estava errado e a guarda não lia número escrito."""
    await h.start()
    res = OutputGuard().check("Dezoito reais desse valor são parciais.", h.conv.state)
    assert res.rule == "valor_nao_verificado"


async def test_b6_pronto_antes_da_confirmacao_vira_certo(h):
    """`84a021f431-t01`: "Pronto, Helena." antes de pedir a confirmação soava como bloqueio já feito."""
    await h.start()
    h.script([tool("propor_bloqueio", final="4821", motivo="perda")], [text("Pronto, Mariana. " + ASK_4821)])
    segs = await h.say("perdi meu cartão platinum, quero bloquear", route("bloquear_cartao", "cartoes"))
    assert segs[0].text.startswith("Certo, Mariana") and h.events("frase_ajustada")


# ---------------------------------------------------------------- sonda com o modelo real (1.2.11)
async def test_b3_cartao_novo_vai_para_a_base_mesmo_roteado_como_saudacao(h):
    """Sonda: "Eu vou ficar sem cartão?" foi roteado como saudação ou fora do escopo (0/3 na base)."""
    await h.start()
    h.script([text("O cartão novo é pedido pelo aplicativo e chega em até 7 dias úteis.")])
    await h.say("Eu vou ficar sem cartão?", route("saudacao", "atendimento"))
    fix = [e["payload"] for e in h.events("rota_corrigida")]
    assert fix[-1]["motivo"] == "duvida_da_base" and fix[-1]["para"] == "duvida_cartao"


async def test_a5_duvida_de_por_que_exige_a_fatura_e_depois_a_regra_da_base(tmp_path):
    """Sonda: "por que meu Essencial que vence dia cinco fecha em novembro?" recebia só as datas e "não tenho a
    explicação" (3/3). A aplicação exige a consulta da fatura e, em seguida, a busca da regra na base."""
    h = Harness(tmp_path, cliente_id=HELENA)
    await h.start()
    h.script(
        [tool("consultar_fatura", final="5590")],
        [tool("buscar_conhecimento", pergunta="por que o fechamento cai antes do vencimento")],
        [text("Fecha 7 dias corridos antes do vencimento: 28 de novembro, para vencer em 5 de dezembro.")],
    )
    await h.say("Por que meu Essencial que vence dia cinco fecha em novembro?", route("duvida_fatura", "faturas"))
    assert [e["payload"]["tool"] for e in h.events("tool_required")] == ["consultar_fatura", "buscar_conhecimento"]
    assert not h.guardrails()


async def test_a5_pergunta_de_dado_sem_por_que_exige_so_a_fatura(h):
    await h.start()
    h.script([tool("consultar_fatura", final="4821", referencia="2027-01")], [text("Fecha em 3 de janeiro.")])
    await h.say("Quando fecha a próxima do Platinum?", route("duvida_fatura", "faturas"))
    assert [e["payload"]["tool"] for e in h.events("tool_required")] == ["consultar_fatura"]
