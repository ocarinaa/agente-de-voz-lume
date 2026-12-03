"""Meta-testes dos avaliadores: eles aprovam uma conversa correta e PEGAM uma conversa com falha crítica.

Também verificam o catálogo de cenários contra a distribuição exigida pelo enunciado (R-26, R-27).
"""

from __future__ import annotations

from collections import Counter

import pytest
from conftest import MARIANA, last_tool_results, route, text, tool

from lume.evals.graders import Run, grade
from lume.evals.schema import Cenario, ChamadaEsperada, Esperado, Turno, load_scenarios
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
