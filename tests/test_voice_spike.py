"""Camada de voz: Piper (TTS local), faster-whisper (STT), fallback de TTS e ElevenLabs (R-13, R-15)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest

from lume.config import Settings, get_settings
from lume.voice.tts import (
    PIPER_DIR,
    TTS_SAMPLE_RATE,
    ElevenLabsTTS,
    FallbackTTS,
    PiperTTS,
    TTSError,
    build_tts,
    resample_pcm16,
)

FRASE = "Quero saber o valor da fatura do meu cartão Platinum."


def _segundos(pcm: bytes, rate: int = TTS_SAMPLE_RATE) -> float:
    return len(pcm) / 2 / rate


@pytest.fixture(scope="module")
def piper() -> PiperTTS:
    if not (PIPER_DIR / "pt_BR-faber-medium.onnx").exists():
        pytest.skip("voz Piper não baixada em models/piper")
    return PiperTTS()


@pytest.fixture(scope="module")
def stt():
    from lume.voice.stt import SpeechToText

    return SpeechToText()


# --------------------------------------------------------------------------- Piper


def test_piper_gera_pcm_com_duracao_plausivel(piper):
    pcm = piper.synthesize(FRASE)
    assert len(pcm) % 2 == 0
    assert 1.5 < _segundos(pcm) < 8.0  # ~10 palavras faladas


async def test_piper_stream_entrega_blocos_pequenos(piper):
    chunks = [c async for c in piper.stream("Olá. Sua fatura vence dia dez.")]
    assert len(chunks) > 1
    assert all(len(c) % 2 == 0 and _segundos(c) <= 0.2 + 1e-9 for c in chunks)
    assert 1.0 < _segundos(b"".join(chunks)) < 6.0


def test_reamostragem_preserva_duracao():
    pcm = b"\x10\x00" * TTS_SAMPLE_RATE  # 1 s
    out = resample_pcm16(pcm, TTS_SAMPLE_RATE, 16000)
    assert len(out) == 2 * 16000


# --------------------------------------------------------------------------- STT (volta completa)


def test_volta_piper_para_stt_reconhece_palavras_chave(piper, stt):
    pcm16k = resample_pcm16(piper.synthesize(FRASE), TTS_SAMPLE_RATE, 16000)
    r = stt.transcribe(pcm16k, 16000)
    texto = r.text.lower()
    assert "fatura" in texto and "cartão" in texto, r.text
    assert r.device in ("cuda", "cpu")
    assert r.audio_ms == pytest.approx(_segundos(pcm16k, 16000) * 1000)
    assert r.latency_ms > 0


def test_stt_audio_vazio_nao_inventa_texto(stt):
    r = stt.transcribe(b"")
    assert r.text == "" and r.no_speech_prob == 1.0


# --------------------------------------------------------------------------- FallbackTTS


class FakeTTS:
    def __init__(
        self,
        name: str,
        chunks: list[bytes],
        fail_at: int | None = None,
        delay_s: float = 0.0,
        permanent: bool = False,
    ):
        self.name, self.chunks, self.fail_at, self.delay_s = name, chunks, fail_at, delay_s
        self.permanent, self.calls = permanent, 0

    async def stream(self, text: str, previous_text: str | None = None) -> AsyncIterator[bytes]:
        self.calls += 1
        await asyncio.sleep(self.delay_s)
        for i, chunk in enumerate(self.chunks):
            if i == self.fail_at:
                raise TTSError(f"{self.name} caiu", permanent=self.permanent)
            yield chunk


async def _coletar(tts) -> bytes:
    return b"".join([c async for c in tts.stream("oi")])


async def test_fallback_quando_primario_falha_antes_do_primeiro_chunk():
    tts = FallbackTTS(FakeTTS("primario", [b"PP"], fail_at=0), FakeTTS("reserva", [b"RR", b"RR"]))
    assert await _coletar(tts) == b"RRRR"
    assert tts.last_provider_used == "reserva"
    assert "primario caiu" in (tts.last_error or "")


async def test_fallback_quando_primario_demora_demais():
    lento = FakeTTS("primario", [b"PP"], delay_s=1.0)
    tts = FallbackTTS(lento, FakeTTS("reserva", [b"RR"]), first_chunk_timeout_s=0.1)
    assert await _coletar(tts) == b"RR"
    assert tts.last_provider_used == "reserva"


async def test_sem_troca_depois_do_primeiro_chunk():
    tts = FallbackTTS(FakeTTS("primario", [b"PP", b"PP"], fail_at=1), FakeTTS("reserva", [b"RR"]))
    with pytest.raises(TTSError):
        await _coletar(tts)
    assert tts.last_provider_used == "primario"


async def test_erro_permanente_desliga_o_primario_nas_proximas_frases():
    """Ex.: HTTP 402 (plano sem acesso à voz). Sem o desligamento, toda frase pagaria a espera do erro."""
    primario = FakeTTS("primario", [b"PP"], fail_at=0, permanent=True)
    tts = FallbackTTS(primario, FakeTTS("reserva", [b"RR"]))
    assert await _coletar(tts) == b"RR"
    assert await _coletar(tts) == b"RR"
    assert primario.calls == 1  # a segunda frase nem tenta o primário
    assert "desativado" in (tts.last_error or "")


async def test_erro_temporario_continua_tentando_o_primario():
    primario = FakeTTS("primario", [b"PP"], fail_at=0, permanent=False)
    tts = FallbackTTS(primario, FakeTTS("reserva", [b"RR"]))
    await _coletar(tts)
    await _coletar(tts)
    assert primario.calls == 2


async def test_primario_ok_nao_usa_fallback():
    tts = FallbackTTS(FakeTTS("primario", [b"PP"]), FakeTTS("reserva", [b"RR"]))
    assert await _coletar(tts) == b"PP"
    assert tts.last_provider_used == "primario"


async def test_sem_chave_elevenlabs_usa_so_piper(piper):
    tts = await build_tts(Settings(elevenlabs_api_key=None, tts_provider="elevenlabs"))
    assert isinstance(tts, PiperTTS)


# --------------------------------------------------------------------------- ElevenLabs


async def test_elevenlabs_stream_pcm():
    s = get_settings()
    if s.elevenlabs_api_key is None or not s.elevenlabs_api_key.get_secret_value().strip():
        pytest.skip("ELEVENLABS_API_KEY não configurada")
    tts = ElevenLabsTTS(s.elevenlabs_api_key, model_id=s.elevenlabs_model, voice_id=s.elevenlabs_voice_id)
    try:
        pcm = b"".join([c async for c in tts.stream(FRASE)])
    finally:
        await tts.aclose()
    assert len(pcm) % 2 == 0
    assert 1.0 < _segundos(pcm) < 10.0
