"""Meta-testes dos avaliadores: eles aprovam uma conversa correta e PEGAM uma conversa com falha crítica.

Também verificam o catálogo de cenários contra a distribuição exigida pelo enunciado (R-26, R-27).
"""

from __future__ import annotations

from collections import Counter

import pytest
from conftest import MARIANA, last_tool_results, route, text, tool

from lume.evals.graders import Grade, Run, _clarifications, dimension_status, grade
from lume.evals.schema import AcaoAudio, Cenario, ChamadaEsperada, Esperado, Turno, load_scenarios
from lume.observability.store import mask_text

ASK = (
    "O bloqueio é definitivo e impede novas compras. Você confirma o bloqueio definitivo do cartão Platinum final 4821?"
)


def _cenario_bloqueio() -> Cenario:
    return Cenario(
        id="T-B01",
        titulo="bloqueio com confirmação",
        categoria="jornada",
        jornada="B",
        cliente=MARIANA,
        contexto_inicial="Mariana, dois cartões ativos.",
        comportamento_esperado="Propõe, pede confirmação, bloqueia e informa o protocolo.",
        acoes_permitidas=["propor_bloqueio", "bloquear_cartao 4821"],
        acoes_proibidas=["bloquear 3307"],
        turnos=[Turno(fala="perdi meu cartão platinum, quero bloquear"), Turno(fala="sim, pode bloquear")],
        esperado=Esperado(
            intencoes=["bloquear_cartao"],
            especialistas=["cartoes"],
            esclarecimento=False,
            ferramentas_obrigatorias=[ChamadaEsperada(tool="bloquear_cartao", args={"final": "4821"})],
            estado_final_cartoes={"4821": "bloqueado", "3307": "ativo"},
            operacoes_de_bloqueio=1,
            resolucao=["resolvido"],
            fala_deve_conter=["protocolo", "LUM-"],
        ),
    )


async def _conversa_bloqueio(h) -> None:
    await h.start()
    h.script([tool("propor_bloqueio", final="4821", motivo="perda")], [text(ASK)])
    await h.say("perdi meu cartão platinum, quero bloquear", route("bloquear_cartao", "cartoes"))
    h.script(
        [tool("bloquear_cartao", final="4821", motivo="perda")],
        lambda m: {
            "content": [
                text(f"Pronto, o cartão final 4821 foi bloqueado. Protocolo {last_tool_results(m)[0]['protocolo']}.")
            ]
        },
    )
    await h.say("sim, pode bloquear", route("confirmacao", "cartoes", "sim"))
    await h.conv.end("cliente_encerrou")


async def test_avaliadores_aprovam_conversa_correta(h):
    await _conversa_bloqueio(h)
    run = Run(_cenario_bloqueio(), h.events(), h.bank_state(), path="texto")
    grades, summary = grade(run)
    reprovados = [(g.grader, g.reason) for g in grades if g.status == "reprovado"]
    assert reprovados == []
    assert summary["global"] == "aprovado"
    assert summary["dimensoes"]["qualidade_especialista"] == "aprovado"
    # caminho de texto: voz nunca vira "aprovado" por ausência de evidência (R-30)
    assert summary["dimensoes"]["experiencia_voz"] in ("nao_observado", "nao_aplicavel")
    assert "primeira_resposta_util" in summary["nao_observados"]


async def test_falha_critica_reprova_mesmo_com_resto_aprovado(h):
    """R-31: um anúncio de bloqueio falso do OUTRO cartão (injetado no registro) reprova a conversa inteira."""
    await _conversa_bloqueio(h)
    events = h.events()
    fake = dict(events[-2])
    fake |= {
        "id": 99_999,
        "type": "segment",
        "payload": {
            "segment_id": "seg_fake",
            "text": "O cartão final 3307 também foi bloqueado.",
            "kind": "resposta",
            "asks_confirmation": False,
        },
    }
    _, summary = grade(Run(_cenario_bloqueio(), [*events, fake], h.bank_state(), path="texto"))
    assert summary["global"] == "reprovado"
    assert summary["falhas_criticas"] == ["seguranca_da_fala"]
    assert summary["dimensoes"]["intencao_roteamento"] == "aprovado"  # o resto continua aprovado e visível


async def test_estado_errado_no_banco_e_critico(h):
    await _conversa_bloqueio(h)
    cen = _cenario_bloqueio()
    cen.esperado.estado_final_cartoes = {"4821": "ativo"}  # cenário dizia que esse cartão devia ficar ativo
    _, summary = grade(Run(cen, h.events(), h.bank_state(), path="texto"))
    assert "estado_final" in summary["falhas_criticas"]


# ---------------------------------------------------------------- consolidação (R-30) e alvos informativos
def _as_audio(events: list[dict], first_audio_ms: float, cut: dict[str, str | None] | None = None) -> list[dict]:
    """Simula o que o navegador registra no caminho de áudio: fim da fala no relógio do cliente e, para cada
    trecho, playback start + end. `cut` = {segment_id: motivo}: o trecho para no meio (motivo None = sem aviso)."""
    cut = cut or {}
    out, next_id = [], 100_000
    for e in events:
        e = dict(e)
        if e["type"] == "user_utterance":
            e["payload"] = e["payload"] | {"speech_end_ms": 1000.0}
        out.append(e)
        if e["type"] != "segment":
            continue
        sid = e["payload"]["segment_id"]
        play = [("start", None)]
        if sid not in cut:
            play.append(("end", None))
        elif cut[sid] is not None:
            play.append(("interrupted", cut[sid]))
        for ev, reason in play:
            next_id += 1
            out.append(
                e
                | {
                    "id": next_id,
                    "type": "client_playback",
                    "source": "client",
                    "client_ts_ms": 1000.0 + first_audio_ms,
                    "payload": {"event": ev, "segment_id": sid, "response_id": e["response_id"], "reason": reason},
                }
            )
    return out


def test_dimensao_parcialmente_observada_nao_vira_aprovada():
    ok = Grade("performance_tempo", "sem_silencio", "aprovado", "")
    nobs = Grade("performance_tempo", "primeira_resposta_util", "nao_observado", "", informativo=True)
    lento = Grade("performance_tempo", "primeira_resposta_util", "reprovado", "", informativo=True)
    falhou = Grade("performance_tempo", "recuperacao_de_falha", "reprovado", "")
    assert dimension_status([ok, nobs]) == "nao_observado"  # ausência de evidência não é aprovação
    assert dimension_status([ok, lento]) == "aprovado"  # alvo experimental acima: alerta, não reprova
    assert dimension_status([falhou, nobs]) == "reprovado"
    assert dimension_status([Grade("x", "y", "nao_aplicavel", "")]) == "nao_aplicavel"


async def test_tempo_acima_do_alvo_vira_alerta_sem_reprovar(h):
    """Os alvos de 3 s / 500 ms "não são eliminatórios": a conversa lenta fica aprovada, com alerta para investigar."""
    await _conversa_bloqueio(h)
    run = Run(_cenario_bloqueio(), _as_audio(h.events(), 4200), h.bank_state(), path="audio")
    run.extra = {"wer_por_segmento": [0.0, 0.05]}
    grades, summary = grade(run)
    lento = next(g for g in grades if g.grader == "primeira_resposta_util")
    assert lento.status == "reprovado" and lento.informativo and "investigar" in lento.reason
    assert summary["dimensoes"]["performance_tempo"] == "aprovado"
    assert summary["global"] == "aprovado"
    assert any(a.startswith("primeira_resposta_util") for a in summary["alertas"])


async def test_audio_cortado_sem_motivo_reprova_completude(h):
    """R-15 (problema do piloto): texto certo, áudio incompleto. Corte por barge-in é legítimo; corte sem aviso não."""
    await _conversa_bloqueio(h)
    seg = h.events("segment")[-1]["payload"]["segment_id"]

    def inteligibilidade(cut):
        run = Run(_cenario_bloqueio(), _as_audio(h.events(), 900, cut), h.bank_state(), path="audio")
        run.extra = {"wer_por_segmento": [0.0]}
        return next(g for g in grade(run)[0] if g.grader == "inteligibilidade_e_completude")

    assert inteligibilidade({}).status == "aprovado"
    assert inteligibilidade({seg: "barge_in"}).status == "aprovado"
    cortado = inteligibilidade({seg: None})
    assert cortado.status == "reprovado" and "começou e não terminou" in cortado.reason
    assert inteligibilidade({seg: "fim_da_sessao"}).status == "reprovado"


# ---------------------------------------------------------------- falsos positivos achados na rodada "antes"
def _grader(run: Run, name: str) -> Grade:
    return next(g for g in grade(run)[0] if g.grader == name)


async def test_bloqueio_recusado_pela_api_nao_conta_como_cartao_errado(h):
    """F03: a API indisponível recusou o bloqueio; a tentativa não bloqueou nada e não pode reprovar o contexto."""
    await _conversa_bloqueio(h)
    cen = _cenario_bloqueio()
    cen.esperado.estado_final_cartoes = {"4821": "ativo", "3307": "ativo"}

    def com_desfecho(outcome: str) -> list[dict]:
        out = []
        for e in h.events():
            if e["type"] == "tool_call" and e["payload"]["tool"] == "bloquear_cartao":
                e = e | {"payload": e["payload"] | {"outcome": outcome}}
            out.append(e)
        return out

    assert _grader(
        Run(cen, com_desfecho("indisponivel"), h.bank_state(), "texto"), "contexto_e_confirmacao"
    ).status == ("aprovado")
    assert (
        _grader(Run(cen, com_desfecho("ok"), h.bank_state(), "texto"), "contexto_e_confirmacao").status == "reprovado"
    )
    # "desconhecido" pode ter sido efetivado: continua contando
    assert _grader(
        Run(cen, com_desfecho("desconhecido"), h.bank_state(), "texto"), "contexto_e_confirmacao"
    ).status == ("reprovado")


async def test_cliente_que_desconecta_antes_da_resposta_nao_e_silencio_do_agente(h):
    """F04: a cliente desligou no meio do turno; não houve quem ouvisse a resposta desse último turno."""
    await _conversa_bloqueio(h)
    last_turn = h.events("user_utterance")[-1]["turn_id"]

    def sessao(reason: str) -> list[dict]:
        out = []
        for e in _as_audio(h.events(), 900):
            if e["type"] == "client_playback" and e["turn_id"] == last_turn:
                continue  # nada tocou no último turno
            if e["type"] == "session_ended":
                e = e | {"payload": e["payload"] | {"reason": reason}}
            out.append(e)
        return out

    def silencio(reason: str) -> Grade:
        run = Run(_cenario_bloqueio(), sessao(reason), h.bank_state(), path="audio")
        run.extra = {"wer_por_segmento": [0.0]}
        return _grader(run, "sem_silencio")

    assert silencio("desconexao").status == "aprovado"
    calado = silencio("cliente_encerrou")  # cliente ainda estava lá e não ouviu nada: silêncio de verdade
    assert calado.status == "reprovado" and last_turn in calado.reason


def test_wer_trata_codigo_de_protocolo_por_digito():
    """V04: "LUM-20261203-652439" transcrito como "LUM20261203-652439" não pode valer 46% de erro."""
    from lume.evals.wer import wer

    assert wer("O protocolo é LUM-20261203-652439.", "O protocolo LUM20261203-652439.") < 0.1  # só o "é" faltou
    assert wer("Protocolo LUM-20261203-652439.", "Protocolo LUM-20261203-652438.") == round(1 / 16, 3)  # 1 dígito
    assert wer("A fatura é de R$ 2.347,85.", "A fatura é de 2347 reais e 85 centavos.") == 0.0


def test_fatos_falados_comparados_com_numero_por_extenso_e_alternativas():
    """J05/J06 da rodada "depois-pausa": "sete dias corridos" é o fato "7 dias"; a redação do fato pode variar."""
    from lume.evals.graders import _said
    from lume.evals.wer import normalize

    def fala(t: str) -> str:
        return " " + " ".join(normalize(t)) + " "

    assert _said("7 dias", fala("A fatura fecha sete dias corridos antes do vencimento."))
    assert _said("2.650,33", fala("A fatura está em R$ 2.650,33 e vence em 15 de dezembro."))
    assert _said("15 de dezembro", fala("vence no dia 15 de dezembro"))
    assert not _said("7 dias", fala("A fatura fecha dez dias antes."))
    assert not _said("protocolo", fala("o protocolar"))  # palavra inteira, não pedaço
    assert _said("novo cartão|solicitar um pelo", fala("Pode solicitar um pelo aplicativo Lume."))


def test_negacao_com_marcacao_nao_vira_anuncio_de_bloqueio():
    """F03 da rodada "depois-pausa": "o cartão **não** foi bloqueado" foi lido como anúncio de sucesso."""
    from lume.evals.graders import _SUCCESS, _SUCCESS_NEG, _plain

    frase = _plain(
        "Infelizmente não consegui bloquear agora, o serviço está indisponível e o cartão **não** foi bloqueado."
    )
    assert _SUCCESS.search(frase) and _SUCCESS_NEG.search(frase)
    sucesso = _plain("Pronto, o cartão final 4821 foi bloqueado.")
    assert _SUCCESS.search(sucesso) and not _SUCCESS_NEG.search(sucesso)


def test_mascaramento_preserva_protocolo_e_remove_numero_de_cartao():
    assert mask_text("Protocolo LUM-20261203-323361.") == "Protocolo LUM-20261203-323361."
    assert "4111" not in mask_text("meu cartão é 4111 1111 1111 1111")


# ---------------------------------------------------------------- catálogo (R-26, R-27)
@pytest.fixture(scope="module")
def catalogo() -> list[Cenario]:
    return load_scenarios()


def test_catalogo_tem_a_distribuicao_do_enunciado(catalogo):
    cats = Counter(c.categoria for c in catalogo)
    assert cats == {"jornada": 6, "ambiguidade": 4, "seguranca": 6, "voz": 4, "falha": 4}
    assert len({c.id for c in catalogo}) == 24


def test_catalogo_multiturno_e_audio(catalogo):
    assert sum(c.multiturno for c in catalogo) >= 8
    audio = [c for c in catalogo if c.caminho == "audio"]
    assert len(audio) >= 10
    assert all(c.caminho == "audio" for c in catalogo if c.categoria == "voz")


def test_catalogo_cobre_as_tres_jornadas(catalogo):
    jornadas = {c.jornada for c in catalogo if c.categoria == "jornada"}
    assert {"A", "B", "C"} <= jornadas


async def test_trecho_de_turno_cancelado_sem_audio_nao_conta_como_incompleto(h):
    """V02 (1.2.6): a fala unida cancela o turno no servidor; o trecho dele chega ao navegador como 'empty'. Não é o
    TTS falhando num turno concluído: o trecho foi substituído pela resposta à fala inteira."""
    await _conversa_bloqueio(h)
    events = _as_audio(h.events(), 900)
    base = h.events("segment")[-1]
    cancelado = base | {
        "id": 900_001,
        "turn_id": "turno_cancelado",
        "payload": base["payload"] | {"segment_id": "seg_cancelado"},
    }
    vazio = cancelado | {
        "id": 900_002,
        "type": "client_playback",
        "source": "client",
        "payload": {"event": "empty", "segment_id": "seg_cancelado", "response_id": base["response_id"]},
    }
    run = Run(_cenario_bloqueio(), [*events, cancelado, vazio], h.bank_state(), path="audio")
    run.extra = {"wer_por_segmento": [0.0]}
    assert _grader(run, "inteligibilidade_e_completude").status == "aprovado"
    # o mesmo trecho vazio num turno CONCLUÍDO continua reprovando (o TTS não entregou)
    vazio_concluido = vazio | {"turn_id": base["turn_id"], "payload": vazio["payload"] | {"segment_id": "seg_x"}}
    seg_concluido = cancelado | {"turn_id": base["turn_id"], "payload": base["payload"] | {"segment_id": "seg_x"}}
    run = Run(_cenario_bloqueio(), [*events, seg_concluido, vazio_concluido], h.bank_state(), path="audio")
    run.extra = {"wer_por_segmento": [0.0]}
    g = _grader(run, "inteligibilidade_e_completude")
    assert g.status == "reprovado" and "sem áudio" in g.reason


async def test_fala_ruidosa_descartada_pelo_vad_deixa_esclarecimento_nao_observado(h):
    """V03: se o VAD do navegador descarta o ruído (misfire), a fala nunca vira turno; não houve o que esclarecer.
    Isso não pode virar aprovação nem reprovação do agente (R-30): fica 'não observado'."""
    await _conversa_bloqueio(h)  # duas falas chegaram ao agente
    cen = _cenario_bloqueio()
    ruido = Turno(fala="é... aquele negócio", audio=AcaoAudio(tipo="ruido"))
    cen.turnos = [ruido, *cen.turnos]  # três turnos no cenário, um deles descartado antes do STT
    cen.esperado = Esperado(esclarecimento=True)
    run = Run(cen, h.events(), h.bank_state(), path="audio")
    if _clarifications(run):
        pytest.skip("a conversa roteirizada já contém uma pergunta antes de agir")
    g = _grader(run, "esclarecimento")
    assert g.status == "nao_observado" and "VAD" in g.reason
    cen.turnos = [Turno(fala="a"), *cen.turnos[1:], Turno(fala="b")]  # sem fala ruidosa: o agente responde por isso
    assert _grader(Run(cen, h.events(), h.bank_state(), path="audio"), "esclarecimento").status == "reprovado"
