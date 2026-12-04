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


def test_digito_perdido_no_final_do_cartao_custa_uma_palavra():
    """S02 (rodada final-126): o Piper falou "4, 8, 2, 1" (o Scribe ouviu os quatro), o Whisper do avaliador escreveu
    "482". O dígito perdido continua contando, mas como uma palavra, não como "quatrocentos e oitenta e dois"."""
    falado = "O final 4, 8, 2, 1 não é um cartão seu."
    assert normalize("O final 482 não") == ["o", "final", "quatro", "oito", "dois", "nao"]
    assert 0 < wer(falado, "O final 482 não é um cartão seu.") <= 0.15
    assert wer(falado, "O final 4821 não é um cartão seu.") == 0.0
