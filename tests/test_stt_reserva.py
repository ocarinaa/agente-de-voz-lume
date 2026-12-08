"""O Whisper de reserva (1,6 GB) só é carregado quando o Scribe falha, e uma vez só."""

from lume.voice.stt import FallbackSTT, STTError, Transcription


def _t(texto: str, device: str) -> Transcription:
    return Transcription(text=texto, avg_logprob=-0.1, no_speech_prob=0.0, audio_ms=1000, latency_ms=10, device=device)


class _Scribe:
    device = "elevenlabs:scribe_v3"

    def __init__(self, falhas: list[STTError | None]):
        self.falhas = falhas

    def transcribe(self, pcm16, sample_rate=16000):
        erro = self.falhas.pop(0) if self.falhas else None
        if erro:
            raise erro
        return _t("scribe", self.device)


class _Whisper:
    device = "cpu"

    def transcribe(self, pcm16, sample_rate=16000):
        return _t("whisper", self.device)


def _stt(falhas):
    cargas = []

    def carregar():
        cargas.append(1)
        return _Whisper()

    return FallbackSTT(_Scribe(falhas), carregar), cargas


def test_scribe_funcionando_nao_carrega_o_whisper():
    stt, cargas = _stt([])
    assert stt.transcribe(b"\0\0").text == "scribe"
    assert stt.device == "elevenlabs:scribe_v3"
    assert cargas == []


def test_falha_do_scribe_carrega_o_whisper_uma_vez_so():
    stt, cargas = _stt([STTError("timeout"), STTError("timeout"), None])
    assert stt.transcribe(b"\0\0").text == "whisper"
    assert stt.transcribe(b"\0\0").text == "whisper"
    assert stt.transcribe(b"\0\0").text == "scribe"  # falha temporária: o Scribe volta a ser usado
    assert cargas == [1]


def test_erro_permanente_desliga_o_scribe_e_usa_o_whisper():
    stt, cargas = _stt([STTError("sem permissão", permanent=True)])
    assert stt.transcribe(b"\0\0").text == "whisper"
    assert stt.transcribe(b"\0\0").text == "whisper"
    assert stt.device == "cpu"
    assert cargas == [1]
