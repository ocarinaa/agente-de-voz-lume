"""Síntese de voz (TTS): ElevenLabs (streaming HTTP) como principal e Piper (local) como fallback.

Formato de saída de todos os provedores: PCM16 mono little-endian a 22050 Hz (``TTS_SAMPLE_RATE``).
O texto que chega aqui já passou pela política de saída; este módulo só converte texto em áudio.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Protocol

import httpx
import numpy as np
from pydantic import SecretStr

from lume.config import ROOT, Settings, get_settings

log = logging.getLogger(__name__)

TTS_SAMPLE_RATE = 22050
CHUNK_SECONDS = 0.2  # tamanho dos blocos entregues pelo Piper
PIPER_DIR = ROOT / "models" / "piper"

ELEVENLABS_URL = "https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/stream"
# "Sarah": voz padrão da ElevenLabs, aceita no plano gratuito via API (testado em 03/12/2026). Vozes da biblioteca
# (ex.: "Talia", "Rachel") respondem HTTP 402 "paid_plan_required" no plano gratuito. A ElevenLabs anunciou o fim
# das vozes padrão antigas em 31/12/2026 (depois da entrega); para outra voz, defina ELEVENLABS_VOICE_ID no .env.
DEFAULT_VOICE_ID = "EXAVITQu4vr4xnSDxMaL"


class TTSError(Exception):
    """Falha conhecida do provedor de TTS (HTTP, timeout, modelo ausente...).

    `permanent=True`: tentar de novo não adianta (chave sem permissão, plano sem acesso à voz, voz inexistente).
    """

    def __init__(self, message: str, permanent: bool = False) -> None:
        super().__init__(message)
        self.permanent = permanent


# HTTP que não melhora com nova tentativa: autenticação, pagamento/plano, permissão, voz inexistente, pedido inválido
PERMANENT_HTTP = {401, 402, 403, 404, 422}


class TTSProvider(Protocol):
    name: str

    # Implementações são geradores assíncronos (`async def` + `yield`); chamar `stream()`
    # devolve direto um AsyncIterator de chunks PCM16 a 22050 Hz.
    def stream(self, text: str, previous_text: str | None = None) -> AsyncIterator[bytes]: ...


def resample_pcm16(pcm16: bytes, src_rate: int, dst_rate: int) -> bytes:
    """Reamostra PCM16 mono por FFT (limita a banda, sem aliasing). Adequado para trechos curtos."""
    if src_rate == dst_rate or not pcm16:
        return pcm16
    x = np.frombuffer(pcm16[: len(pcm16) // 2 * 2], dtype="<i2").astype(np.float64)
    n_out = round(len(x) * dst_rate / src_rate)
    spectrum = np.fft.rfft(x)
    out = np.zeros(n_out // 2 + 1, dtype=complex)
    keep = min(len(spectrum), len(out))
    out[:keep] = spectrum[:keep]
    y = np.fft.irfft(out, n=n_out) * (n_out / len(x))
    return np.clip(np.round(y), -32768, 32767).astype("<i2").tobytes()


# --------------------------------------------------------------------------- Piper (local)


class PiperTTS:
    """Voz local e offline (onnxruntime na CPU). Sintetiza frase a frase numa thread."""

    name = "piper"

    def __init__(self, voice: str = "pt_BR-faber-medium", models_dir: Path = PIPER_DIR):
        model_path = models_dir / f"{voice}.onnx"
        if not model_path.exists() or not Path(f"{model_path}.json").exists():
            raise TTSError(
                f"voz Piper não encontrada em {model_path} (baixe {voice}.onnx e .onnx.json "
                "de huggingface.co/rhasspy/piper-voices)"
            )
        from piper import PiperVoice  # import tardio: só carrega onnxruntime se o Piper for usado

        self._voice = PiperVoice.load(model_path)
        self._rate = self._voice.config.sample_rate
        self.synthesize("Olá.")  # aquecimento: inicializa espeak-ng e a sessão ONNX

    def _sentences(self, text: str):
        """Gerador síncrono: um bloco PCM16 a 22050 Hz por frase."""
        for chunk in self._voice.synthesize(text):
            yield resample_pcm16(chunk.audio_int16_bytes, self._rate, TTS_SAMPLE_RATE)

    def synthesize(self, text: str) -> bytes:
        """Texto inteiro de uma vez (útil em testes e para gerar falas de cliente)."""
        return b"".join(self._sentences(text))

    async def stream(self, text: str, previous_text: str | None = None) -> AsyncIterator[bytes]:
        sentences = self._sentences(text)  # o Piper não usa a frase anterior
        block = int(TTS_SAMPLE_RATE * CHUNK_SECONDS) * 2
        while True:
            pcm = await asyncio.to_thread(next, sentences, None)
            if pcm is None:
                return
            for start in range(0, len(pcm), block):
                yield pcm[start : start + block]


# --------------------------------------------------------------------------- ElevenLabs (nuvem)


class ElevenLabsTTS:
    """Streaming HTTP da ElevenLabs pedindo PCM 22050 Hz direto (sem decodificar MP3)."""

    name = "elevenlabs"

    def __init__(
        self,
        api_key: SecretStr,
        model_id: str = "eleven_flash_v2_5",
        voice_id: str = "",
        language_code: str = "pt",
        timeout_s: float = 10.0,
    ):
        self._api_key = api_key  # fica como SecretStr; nunca é logada
        self.model_id = model_id
        self.voice_id = voice_id or DEFAULT_VOICE_ID
        self.language_code = language_code
        self._timeout = httpx.Timeout(timeout_s, connect=3.0)
        self._client: httpx.AsyncClient | None = None  # reaproveita a conexão TLS entre frases

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _body(self, text: str, previous_text: str | None = None) -> dict:
        body = {"text": text, "model_id": self.model_id}
        # language_code força o português; a família multilingual_v2 não aceita o campo.
        if not self.model_id.startswith("eleven_multilingual"):
            body["language_code"] = self.language_code
        # Frase anterior da mesma resposta: a entonação continua de uma frase para a outra.
        if previous_text:
            body["previous_text"] = previous_text
        return body

    async def stream(self, text: str, previous_text: str | None = None) -> AsyncIterator[bytes]:
        url = ELEVENLABS_URL.format(voice_id=self.voice_id)
        headers = {"xi-api-key": self._api_key.get_secret_value()}
        carry = b""  # byte solto: um chunk HTTP pode cortar uma amostra de 16 bits ao meio
        if self._client is None:  # criado no event loop que vai usá-lo
            # conexão mantida entre turnos (o padrão do httpx fecha depois de 5 s ociosa)
            self._client = httpx.AsyncClient(timeout=self._timeout, limits=httpx.Limits(keepalive_expiry=120))
        try:
            async with self._client.stream(
                "POST",
                url,
                params={"output_format": f"pcm_{TTS_SAMPLE_RATE}"},
                headers=headers,
                json=self._body(text, previous_text),
            ) as resp:
                if resp.status_code != 200:
                    detail = (await resp.aread())[:300].decode("utf-8", "replace")
                    raise TTSError(
                        f"ElevenLabs HTTP {resp.status_code}: {detail}", permanent=resp.status_code in PERMANENT_HTTP
                    )
                async for data in resp.aiter_bytes():
                    data = carry + data
                    cut = len(data) - len(data) % 2
                    carry = data[cut:]
                    if cut:
                        yield data[:cut]
        except httpx.TimeoutException as exc:
            raise TTSError(f"ElevenLabs timeout ({type(exc).__name__})") from exc
        except httpx.HTTPError as exc:
            raise TTSError(f"ElevenLabs erro de rede ({type(exc).__name__}: {exc})") from exc


# --------------------------------------------------------------------------- fallback


class FallbackTTS:
    """Usa o primário; se ele falhar ANTES do primeiro chunk (erro ou demora), troca para o fallback.

    Depois que o primeiro chunk saiu, não há troca (o cliente já está ouvindo a voz do primário):
    um erro no meio do áudio sobe como TTSError para quem chamou tratar.

    Erro permanente do primário (ex.: HTTP 402 plano sem acesso à voz) desliga o primário até o processo
    reiniciar: sem isso, cada frase esperaria o erro de novo antes de cair no fallback (latência inútil).
    """

    def __init__(
        self,
        primary: TTSProvider,
        fallback: TTSProvider | None,
        first_chunk_timeout_s: float = 2.0,
    ):
        self.primary = primary
        self.fallback = fallback
        self.first_chunk_timeout_s = first_chunk_timeout_s
        self.name = f"{primary.name}+{fallback.name}" if fallback else primary.name
        self.last_provider_used = ""  # observabilidade: quem gerou o último áudio
        self.last_error: str | None = None  # motivo da última troca para o fallback
        self.primary_disabled: str | None = None  # motivo do desligamento por erro permanente

    async def stream(self, text: str, previous_text: str | None = None) -> AsyncIterator[bytes]:
        self.last_error = None
        if self.primary_disabled and self.fallback is not None:
            self.last_error = f"{self.primary.name} desativado: {self.primary_disabled}"
            self.last_provider_used = self.fallback.name
            async for chunk in self.fallback.stream(text):
                yield chunk
            return
        chunks = self.primary.stream(text, previous_text=previous_text)
        try:
            first = await asyncio.wait_for(anext(chunks), self.first_chunk_timeout_s)
        except StopAsyncIteration:  # texto vazio: nada a falar
            self.last_provider_used = self.primary.name
            return
        except Exception as exc:  # TTSError, TimeoutError ou erro inesperado do provedor
            if hasattr(chunks, "aclose"):
                await chunks.aclose()
            if isinstance(exc, TimeoutError):
                reason = f"sem áudio em {self.first_chunk_timeout_s:.1f}s"
            else:
                reason = f"{type(exc).__name__}: {exc}"
            self.last_error = f"{self.primary.name}: {reason}"
            if self.fallback is None:
                raise TTSError(self.last_error) from exc
            if getattr(exc, "permanent", False):
                self.primary_disabled = reason[:200]
                log.error("TTS %s desativado até reiniciar (erro permanente): %s", self.primary.name, reason[:200])
            log.warning(
                "TTS %s falhou antes do 1º chunk (%s); usando %s",
                self.primary.name,
                reason,
                self.fallback.name,
            )
            self.last_provider_used = self.fallback.name
            async for chunk in self.fallback.stream(text):
                yield chunk
            return

        self.last_provider_used = self.primary.name
        yield first
        async for chunk in chunks:
            yield chunk

    async def aclose(self) -> None:
        for p in (self.primary, self.fallback):
            if p is not None and hasattr(p, "aclose"):
                await p.aclose()


# --------------------------------------------------------------------------- montagem


def _has_elevenlabs_key(settings: Settings) -> bool:
    key = settings.elevenlabs_api_key
    return key is not None and bool(key.get_secret_value().strip())


async def _make(name: str, settings: Settings) -> TTSProvider:
    if name == "elevenlabs" and settings.elevenlabs_api_key is not None:
        return ElevenLabsTTS(
            settings.elevenlabs_api_key,
            model_id=settings.elevenlabs_model,
            voice_id=settings.elevenlabs_voice_id,
        )
    return await asyncio.to_thread(PiperTTS, settings.piper_voice)


async def build_tts(settings: Settings | None = None) -> TTSProvider:
    """Monta o TTS a partir das settings. Sem chave da ElevenLabs, usa só o Piper."""
    settings = settings or get_settings()
    has_key = _has_elevenlabs_key(settings)

    primary_name = settings.tts_provider
    if primary_name == "elevenlabs" and not has_key:
        log.warning("ELEVENLABS_API_KEY ausente: TTS usará apenas o Piper local")
        primary_name = "piper"
    primary = await _make(primary_name, settings)

    fallback_name = settings.tts_fallback_provider
    if fallback_name in ("none", primary_name) or (fallback_name == "elevenlabs" and not has_key):
        return primary
    return FallbackTTS(primary, await _make(fallback_name, settings))
