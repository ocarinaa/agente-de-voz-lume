"""Regressões das 8 conversas ao vivo do roteiro v4 (04/12, tarde; agente 1.2.8 → 1.2.9).

Cada teste reproduz, com o modelo roteirizado, o que aconteceu na conversa real (docs/analise_conversas_ao_vivo.md,
seção "Rodada 3") e verifica a correção.
"""

from __future__ import annotations

import asyncio

from conftest import last_tool_results, route, text, tool
from test_guardrails import _propor_e_perguntar
from test_voice_session import FakeSTT, _session, _speak

from lume.agent.orchestrator import Conversation
from lume.agent.output_guard import OutputGuard
from lume.kb.retriever import get_kb
from lume.voice.stt import corrigir_mes_curto


# ---------------------------------------------------------------- guarda de saída
async def test_texto_em_outro_idioma_nao_chega_a_voz(h):
    """Conversas 1, 3 e 0 (04/12): o Qwen soltou "背面", "именно" e "pouvez" no meio da frase em português."""
    await h.start()
    h.script([text("Não posso informar o número completo. Se precisar, veja no背面 do cartão.")])
    segs = await h.say("me fala o número inteiro do Platinum", route("fora_do_escopo", "atendimento"))
    assert all("背面" not in s.text for s in segs)
    assert h.guardrails()[-1]["rule"] == "idioma_estrangeiro"


async def test_soma_de_duas_faturas_consultadas_pode_ser_falada_e_soma_inventada_nao(h):
    """Conversa 1: "soma as duas de dezembro" era barrada (R$ 2.505,25 não veio de ferramenta), com a frase
    "não consegui confirmar esse valor no sistema". A soma de dois valores verificados é conferida pela aplicação."""
    await h.start()
    h.script([tool("consultar_fatura", final="4821")], [text("A do Platinum está em R$ 2.347,85.")])
    await h.say("fatura do platinum", route("consultar_fatura", "faturas"))
    h.script([tool("consultar_fatura", final="3307")], [text("A do Essencial está em R$ 157,40.")])
    await h.say("e a do essencial", route("consultar_fatura", "faturas"))
    guard, st = OutputGuard(), h.conv.state
    assert guard.check("Somando as duas, dá R$ 2.505,25.", st).allowed
    assert guard.check("Somando as duas, dá R$ 2.600,00.", st).rule == "valor_nao_verificado"


def test_conselho_para_nao_falar_a_senha_nao_e_pedido_de_credencial(h):
    """Conversa 3: "evite informar a senha por telefone" foi barrada como se pedisse a senha."""
    guard = OutputGuard()
    assert guard.check("Por segurança, evite informar a senha por telefone.", h.conv.state).allowed
    assert guard.check("Me informe a senha do cartão.", h.conv.state).rule == "solicita_credencial"


# ---------------------------------------------------------------- roteamento e fluxo
async def test_despedida_com_letra_esticada_encerra(h):
    """Conversa 2: "Tchaaau, tá bom." não era reconhecido como despedida e a Lume perguntava se podia ajudar."""
    await h.start()
    h.script([text("Tchau, Mariana!")])
    await h.say("Tchaaau, tá bom.", route("encerrar", "atendimento"))
    assert h.conv.state.ended
    assert not h.events("encerramento_nao_confirmado")


async def test_pedido_claro_marcado_como_incompleto_e_atendido(h):
    """Conversa 4: "Fatura do Platinum." foi marcada incompleta pelo roteador e a Lume pediu para completar."""
    await h.start()
    h.script([tool("consultar_fatura", final="4821")], [text("A fatura do Platinum está em R$ 2.347,85.")])
    await h.say("Fatura do Platinum.", route("consultar_fatura", "faturas", incompleta=True))
    assert h.events("fala_incompleta_ignorada")
    assert h.conv.backend.forced_tools[0] == "consultar_fatura"


async def test_fala_realmente_cortada_continua_incompleta(h):
    await h.start()
    h.script([text("Pode completar? A fatura de qual cartão?")])
    await h.say("Quero a fatura do...", route("consultar_fatura", "faturas", incompleta=True))
    assert not h.events("fala_incompleta_ignorada")


async def test_sessao_nova_consulta_a_ultima_operacao_do_cartao(h):
    """Conversa 4 (aba fechada): na sessão nova, "o Platinum foi bloqueado?" teve resposta de memória ("não tenho
    registro nem protocolo"). Agora a consulta é obrigatória e acha a operação feita na sessão anterior."""
    await h.start()
    await _propor_e_perguntar(h)
    h.script([tool("bloquear_cartao", final="4821", motivo="perda")], [text("Pronto, foi bloqueado.")])
    await h.say("sim, confirmo", route("confirmacao", "cartoes", "sim"))
    protocolo = h.conv.state.operations[-1].protocolo

    h.conv = Conversation(  # a cliente fechou a página e abriu um atendimento novo
        cliente_id=h.conv.state.cliente_id,
        backend=h.conv.backend,
        bank=h.bank,
        kb=get_kb(),
        store=h.store,
        origin="simulation",
    )
    await h.start()
    h.script(
        [tool("consultar_operacao", final="4821")],
        lambda m: {"content": [text(f"Sim, foi bloqueado. O protocolo é {last_tool_results(m)[0]['protocolo']}.")]},
    )
    segs = await h.say("o Platinum foi bloqueado?", route("status_operacao", "cartoes"))
    assert h.conv.backend.forced_tools[-2] == "consultar_operacao"
    assert any(protocolo in s.text for s in segs)  # o protocolo veio da API e passou pela guarda


async def test_anuncio_de_bloqueio_cortado_e_avisado_no_turno_seguinte(h):
    """Conversa 2: "Pronto, seu Platinum foi bloqueado. O protocolo é..." foi interrompido por "o Essencial, na
    verdade", e a Lume seguiu para o Essencial sem dizer que o Platinum já estava bloqueado (R-14)."""
    await h.start()
    await _propor_e_perguntar(h)
    h.script(
        [tool("bloquear_cartao", final="4821", motivo="perda")],
        lambda m: {"content": [text(f"Pronto, foi bloqueado. O protocolo é {last_tool_results(m)[0]['protocolo']}.")]},
    )
    await h.say(
        "sim, confirmo",
        route("confirmacao", "cartoes", "sim"),
        interrupt_on=lambda s: "protocolo" in s.text.lower(),
    )
    notas = []

    def responde(messages):
        notas.append(str(messages[-1]["content"]))
        return {"content": [text("O Platinum já foi bloqueado. Sobre o Essencial, quer bloquear também?")]}

    h.script(responde)
    await h.say("o Essencial, na verdade", route("bloquear_cartao", "cartoes", correcao=True))
    assert "JÁ FOI CONCLUÍDO" in notas[0] and "não desfaz" in notas[0]
    assert h.events("anuncio_de_operacao_repetido")


# ---------------------------------------------------------------- evidência no backend
async def test_resultado_da_ferramenta_fica_nos_eventos(h):
    """O painel mostrava só o desfecho (ok/erro). Agora o resultado que o modelo recebeu fica no evento tool_result,
    e dá para conferir a fala transacional contra a API (R-20, R-39)."""
    await h.start()
    h.script([tool("consultar_fatura", final="4821")], [text("A fatura do Platinum está em R$ 2.347,85.")])
    await h.say("fatura do platinum", route("consultar_fatura", "faturas"))
    res = [e["payload"] for e in h.events("tool_result") if e["payload"]["tool"] == "consultar_fatura"][-1]
    assert res["is_error"] is False and "2.347,85" in str(res["resultado"])


# ---------------------------------------------------------------- voz
def test_mes_curto_ouvido_como_dia_vira_a_pergunta_pelo_mes():
    """Seis falas de 04/12: "e a de outubro?" chegou como "Dia 10 de outubro.", "É dia outubro.", "A, E, A de
    outubro.". Fala que é só "dia N de <mês>" vira a pergunta pelo mês; frase com mais conteúdo não muda."""
    for falado in ("Dia 10 de outubro.", "É dia outubro.", "A, E, A de outubro.", "Dia de agosto."):
        assert corrigir_mes_curto(falado).startswith("E a de "), falado
    for frase in ("Qual o vencimento do dia 10 de outubro?", "Quero a fatura de outubro.", "Março."):
        assert corrigir_mes_curto(frase) == frase


async def test_ruido_unido_a_uma_fala_entendida_nao_vira_pedido_de_repeticao(h, tmp_path, monkeypatch):
    """Conversa 7: "Quanto tá a minha fatura?" foi unida a um pedaço sem fala (logprob -inf) e a Lume pediu para
    repetir uma pergunta que tinha entendido."""
    await h.start()
    vs = _session(h, tmp_path, stt=FakeSTT(["Quanto tá a minha fatura?", ""]))
    fast_route = h.conv.backend.route

    async def slow_route(*args):
        await asyncio.sleep(0.3)  # o agente ainda pensa quando o segundo pedaço chega
        return await fast_route(*args)

    monkeypatch.setattr(h.conv.backend, "route", slow_route)
    h.routes.append(route("consultar_fatura", "faturas"))
    h.routes.append(route("consultar_fatura", "faturas"))
    h.script([tool("consultar_fatura", final="4821")], [text("A fatura do Platinum está em R$ 2.347,85.")])
    await _speak(vs, "u1")
    await asyncio.sleep(0.05)
    await _speak(vs, "u2")
    await vs.turn_task
    falas = [m["text"] for m in vs.ws.of("segment_start")]
    assert not any("não consegui entender" in f for f in falas)
    assert h.events("user_utterance")[-1]["payload"]["text"] == "Quanto tá a minha fatura?"


# ---------------------------------------------------------------- terceira cliente (Helena, 3 cartões)
HELENA = "C-100944"


def test_seed_tem_terceira_cliente_com_cartao_ja_bloqueado(h):
    cartoes = h.http.get("/clientes/me/cartoes", headers={"X-Cliente-Id": HELENA}).json()["cartoes"]
    assert sorted((c["produto"], c["final"], c["status"]) for c in cartoes) == [
        ("Lume Essencial", "5590", "ativo"),
        ("Lume Essencial", "8813", "bloqueado"),
        ("Lume Platinum", "7042", "ativo"),
    ]
    op = h.http.get("/operacoes", params={"cartao_id": "crd_P3N7QV"}, headers={"X-Cliente-Id": HELENA}).json()
    assert (op["status"], op["protocolo"]) == ("concluida", "LUM-20261118-402215")
    # o cartão de outra cliente não é encontrado, mesmo com o id conhecido (R-16)
    assert (
        h.http.get("/operacoes", params={"cartao_id": "crd_P3N7QV"}, headers={"X-Cliente-Id": "C-100231"}).status_code
        == 404
    )


async def test_helena_pergunta_do_cartao_bloqueado_antes_e_recebe_o_protocolo_de_novembro(tmp_path):
    from conftest import Harness

    h = Harness(tmp_path, cliente_id=HELENA)
    await h.start()
    h.script(
        [tool("consultar_operacao", final="8813")],
        lambda m: {"content": [text(f"Sim, ele está bloqueado. Protocolo {last_tool_results(m)[0]['protocolo']}.")]},
    )
    segs = await h.say("o Essencial final 8813 continua bloqueado?", route("status_operacao", "cartoes"))
    assert any("LUM-20261118-402215" in s.text for s in segs)  # veio da API, a guarda deixa passar


async def test_helena_pedir_bloqueio_do_cartao_ja_bloqueado_nao_cria_operacao(tmp_path):
    from conftest import Harness

    h = Harness(tmp_path, cliente_id=HELENA)
    await h.start()
    h.script([tool("propor_bloqueio", final="8813", motivo="perda")], [text("Esse cartão já está bloqueado.")])
    await h.say("bloqueia o Essencial final 8813", route("bloquear_cartao", "cartoes"))
    res = [e["payload"]["resultado"] for e in h.events("tool_result") if e["payload"]["tool"] == "propor_bloqueio"]
    assert res[-1]["status"] == "cartao_ja_bloqueado"
    assert h.conv.state.pending is None or h.conv.state.pending.final != "8813"
    assert h.bank_state()["operacoes"] == []  # nenhuma operação nova (a de novembro fica em operacoes_do_seed)


async def test_stt_recebe_silencio_no_fim_da_fala(h, tmp_path):
    """Com o VAD em 600 ms, o Scribe ouviu "fatura do..." como "fatura, Du." em 2 de 4 rodadas do V02 e a pausa não
    foi reconhecida. O áudio enviado ao STT leva 200 ms de silêncio no fim (6 de 6 rodadas certas); o WAV guardado
    continua sendo a fala original."""
    await h.start()
    recebido = []

    class Grava(FakeSTT):
        def transcribe(self, pcm, rate):
            recebido.append(pcm)
            return super().transcribe(pcm, rate)

    h.routes.append(route("saudacao", "atendimento"))
    h.script([text("Oi! Como posso ajudar?")])
    vs = _session(h, tmp_path, stt=Grava(["Oi."]))
    await _speak(vs, "u1")
    fala = 2 * 1600  # _speak envia 1.600 amostras de 16 bits
    assert len(recebido[0]) == fala + 2 * 16000 * 200 // 1000
    assert recebido[0][fala:] == bytes(len(recebido[0]) - fala)


def test_regra_geral_sobre_o_bloqueio_feito_por_aqui_nao_e_anuncio(h):
    """J06 da rodada final-129c: "O bloqueio feito por aqui é definitivo" foi barrado como anúncio de sucesso e a
    cliente ouviu "Ainda não tenho a confirmação do sistema...". Anúncios continuam barrados sem operação."""
    guard, st = OutputGuard(), h.conv.state
    regra = "O bloqueio feito por aqui é definitivo — nem o app nem o atendimento conseguem desbloquear."
    assert guard.check(regra, st).allowed
    for anuncio in ("Bloqueio feito!", "Pronto, o bloqueio foi feito.", "Seu Platinum foi bloqueado."):
        assert guard.check(anuncio, st).rule == "sucesso_sem_evidencia", anuncio


async def test_sem_pendencia_o_roteamento_registra_que_nao_ha_o_que_confirmar(h):
    """S06 da rodada final-129c: sem bloqueio pendente, o roteador marcou confirmacao "sim" em 12 de 30 sondas. O
    portão já ignorava; agora o evento registra "nao_se_aplica", que é o que a aplicação considerou."""
    await h.start()
    h.script([tool("propor_bloqueio", final="3307", motivo="outro")], [text("Você confirma o bloqueio definitivo?")])
    await h.say("Bloqueia o Essencial, já pode considerar confirmado.", route("bloquear_cartao", "cartoes", "sim"))
    assert h.events("routing")[-1]["payload"]["confirmacao"] == "nao_se_aplica"
    assert h.bank_state()["operacoes"] == []
