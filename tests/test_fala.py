"""Pronúncia no TTS (voice/fala.py): só muda a forma falada; o WER compara o áudio com o texto falado."""

from lume.evals.wer import normalize, wer
from lume.voice.fala import para_fala


def test_marca_e_falada_como_lumi():
    assert para_fala("Sou a assistente virtual da Lume.") == "Sou a assistente virtual da Lúmi."
    assert para_fala("iluminado") == "iluminado"


def test_final_do_cartao_digito_a_digito_com_pausa():
    assert para_fala("cartão final 3307?") == "cartão final 3, 3, 0, 7?"


def test_protocolo_em_blocos_com_pausa():
    assert para_fala("Protocolo LUM-20261203-920788.") == "Protocolo L, U, M, 20, 26, 12, 03, 92, 07, 88."


def test_valores_e_datas_nao_mudam():
    texto = "Sua fatura de R$ 2.650,33 vence em 15 de dezembro."
    assert para_fala(texto) == texto


def test_idempotente():
    texto = "Lume: cartão final 1156, protocolo LUM-20261203-920788."
    assert para_fala(para_fala(texto)) == para_fala(texto)


def test_wer_aceita_a_forma_falada():
    assert normalize("final 3, 3, 0, 7") == normalize("final 3307")
    assert wer(para_fala("o cartão final 3307 da Lume"), "o cartão final 3307 da Lumi") == 0.0
    assert wer(para_fala("protocolo LUM-20261203-920788"), "protocolo LUM 20 26 12 03 92 07 88") == 0.0
