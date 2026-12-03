"""WER do áudio do agente (R-15): normalização justa e detecção de áudio incompleto."""

from lume.evals.wer import normalize, wer


def test_numeros_e_dinheiro_por_extenso_empatam_com_digitos():
    texto = "A fatura é de R$ 2.347,85 e vence em 10 de dezembro."
    falado = (
        "A fatura é de dois mil trezentos e quarenta e sete reais e oitenta e cinco centavos e vence em dez de dezembro"
    )
    assert wer(texto, falado) == 0.0
    assert wer(texto, "a fatura é de 2.347,85 reais e vence em 10 de dezembro") == 0.0


def test_acentos_pontuacao_e_caixa_nao_contam():
    assert normalize("Você CONFIRMA o bloqueio?") == ["voce", "confirma", "o", "bloqueio"]


def test_audio_cortado_aparece_no_wer():
    texto = "O bloqueio é definitivo e um novo cartão chega em até 7 dias úteis."
    assert wer(texto, "O bloqueio é definitivo e um novo") > 0.4


def test_referencia_vazia():
    assert wer("", "") == 0.0 and wer("", "algo") == 1.0
