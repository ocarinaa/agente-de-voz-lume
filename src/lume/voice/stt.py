"""Reconhecimento de fala (STT) com faster-whisper: GPU (CUDA) quando possível, CPU como fallback.

No Windows o CTranslate2 precisa de cuBLAS 12 e cuDNN 9. Eles vêm dos pacotes pip
``nvidia-cublas-cu12`` e ``nvidia-cudnn-cu12``; antes de carregar o modelo registramos as pastas
``bin`` desses pacotes no caminho de busca de DLLs. Se algo faltar, o modelo roda na CPU (int8)
e o motivo fica em ``SpeechToText.fallback_reason`` e no log.
"""

from __future__ import annotations

import ctypes
import functools
import importlib.util
import logging
import os
import re
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
from pydantic import BaseModel

from lume.config import ROOT, Settings, get_settings
from lume.voice.tts import resample_pcm16

log = logging.getLogger(__name__)

STT_SAMPLE_RATE = 16000
WHISPER_DIR = ROOT / "models" / "whisper"
# Vocabulário do domínio: ajuda o Whisper a grafar nomes de produto e termos de fatura.
DOMAIN_PROMPT = "Lume, fatura, cartão Platinum, Essencial, Gold, bloqueio, vencimento, fechamento, final 4821."
# DLLs que o CTranslate2 abre sob demanda na GPU (cuBLAS 12 + sub-bibliotecas do cuDNN 9).
CUDA_DLLS = (
    "cublasLt64_12.dll",
    "cublas64_12.dll",
    "cudnn_graph64_9.dll",
    "cudnn_ops64_9.dll",
    "cudnn_cnn64_9.dll",
)


class Transcription(BaseModel):
    text: str
    avg_logprob: float  # média dos segmentos (-inf quando não há segmento)
    no_speech_prob: float  # máximo dos segmentos
    audio_ms: float  # duração do áudio de entrada
    latency_ms: float  # tempo de transcrição
    device: str  # "cuda" ou "cpu" efetivamente usado


@functools.cache
def register_nvidia_dlls() -> tuple[Path, ...]:
    """Windows: expõe as pastas nvidia/*/bin (pacotes pip) ao carregador de DLLs. Roda uma vez."""
    if sys.platform != "win32":
        return ()
    spec = importlib.util.find_spec("nvidia")
    if spec is None or not spec.submodule_search_locations:
        return ()
    bins = tuple(b for root in spec.submodule_search_locations for b in Path(root).glob("*/bin") if b.is_dir())
    for b in bins:
        os.add_dll_directory(str(b))  # buscas com LOAD_LIBRARY_SEARCH_DEFAULT_DIRS
    # LoadLibrary "simples" (usado pelo cuDNN para abrir as sub-bibliotecas) só olha o PATH.
    os.environ["PATH"] = os.pathsep.join([*map(str, bins), os.environ.get("PATH", "")])
    return bins


def cuda_problem() -> str | None:
    """Diz por que a GPU não pode ser usada, ou None se estiver tudo certo.

    Pré-carrega as DLLs pelo nome: se uma faltar, o erro aparece aqui como exceção Python,
    em vez de derrubar o processo no meio da primeira transcrição.
    """
    register_nvidia_dlls()
    import ctranslate2

    if ctranslate2.get_cuda_device_count() == 0:
        return "nenhuma GPU CUDA visível para o CTranslate2"
    if sys.platform == "win32":
        for dll in CUDA_DLLS:
            try:
                ctypes.WinDLL(dll)
            except OSError as exc:
                return f"{dll} não carregou ({exc}); instale nvidia-cublas-cu12 e nvidia-cudnn-cu12 9.x"
    return None


def whisper_model_path(model: str) -> str:
    """Pasta do modelo em models/whisper; baixa do Hugging Face só se ainda não existir."""
    # o protocolo Xet do HF travou nesta máquina; o download HTTP simples é rápido e estável
    os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
    from faster_whisper.utils import download_model
    from huggingface_hub.errors import LocalEntryNotFoundError

    try:
        return download_model(model, cache_dir=str(WHISPER_DIR), local_files_only=True)
    except LocalEntryNotFoundError:
        log.info("Baixando o modelo Whisper %s para %s (só na 1ª vez)", model, WHISPER_DIR)
        return download_model(model, cache_dir=str(WHISPER_DIR))


class SpeechToText:
    """Carrega o Whisper uma vez (com aquecimento) e transcreve PCM16 mono."""

    def __init__(self, settings: Settings | None = None):
        register_nvidia_dlls()  # antes de importar faster_whisper/ctranslate2
        self.settings = settings or get_settings()
        self.fallback_reason: str | None = None
        # resolve/baixa o modelo fora do try da GPU: erro de rede não vira "erro de CUDA"
        self.model_path = whisper_model_path(self.settings.stt_model)
        t0 = time.perf_counter()
        if self.settings.stt_device == "cuda":
            self.fallback_reason = cuda_problem()
            if self.fallback_reason is None:
                try:
                    self._load("cuda", self.settings.stt_compute_type)
                except Exception as exc:  # erro do CTranslate2 ao alocar/rodar na GPU
                    self.fallback_reason = f"{type(exc).__name__}: {exc}"
            if self.fallback_reason:
                log.warning("STT na GPU indisponível (%s); usando CPU int8", self.fallback_reason)
        if self.fallback_reason or self.settings.stt_device == "cpu":
            self._load("cpu", "int8")
        self.load_ms = (time.perf_counter() - t0) * 1000
        log.info(
            "STT %s pronto em %s (%s) em %.0f ms",
            self.settings.stt_model,
            self.device,
            self.compute_type,
            self.load_ms,
        )

    def _load(self, device: str, compute_type: str) -> None:
        from faster_whisper import WhisperModel

        self._model = WhisperModel(self.model_path, device=device, compute_type=compute_type)
        self.device, self.compute_type = device, compute_type
        self._run(np.zeros(STT_SAMPLE_RATE, dtype=np.float32))  # aquecimento (aloca kernels/cuDNN)

    def _run(self, audio: np.ndarray) -> list:
        segments, _info = self._model.transcribe(
            audio,
            language=self.settings.stt_language,
            beam_size=1,  # latência: decodificação gulosa
            temperature=0.0,  # sem re-decodificar; áudio ruim vira pedido de esclarecimento
            vad_filter=False,  # o VAD roda no navegador
            condition_on_previous_text=False,
            initial_prompt=DOMAIN_PROMPT,
            no_speech_threshold=None,  # não descarta segmentos: quem decide é o chamador
            without_timestamps=True,
        )
        return list(segments)  # a decodificação acontece ao consumir o gerador

    def transcribe(self, pcm16: bytes, sample_rate: int = STT_SAMPLE_RATE) -> Transcription:
        """Transcreve PCM16 mono little-endian. Síncrono: no servidor, chamar via asyncio.to_thread."""
        t0 = time.perf_counter()
        audio_ms = len(pcm16) // 2 / sample_rate * 1000
        pcm16 = resample_pcm16(pcm16, sample_rate, STT_SAMPLE_RATE)
        audio = np.frombuffer(pcm16[: len(pcm16) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
        segments = self._run(audio) if audio.size else []
        return Transcription(
            text=" ".join(s.text.strip() for s in segments).strip(),
            avg_logprob=float(np.mean([s.avg_logprob for s in segments])) if segments else float("-inf"),
            no_speech_prob=max((s.no_speech_prob for s in segments), default=1.0),
            audio_ms=audio_ms,
            latency_ms=(time.perf_counter() - t0) * 1000,
            device=self.device,
        )


# --------------------------------------------------------------------------- ElevenLabs Scribe

ELEVENLABS_STT_URL = "https://api.elevenlabs.io/v1/speech-to-text"
# Termos que o Scribe deve favorecer (substitui o initial_prompt do Whisper, que alucinava "Lume, Lume." em falas
# curtas). Só nomes próprios (marca e produtos), que o STT não teria como conhecer. Nunca palavras de confirmação
# nem de ação: o STT não pode "ouvir" um sim nem um pedido. Medido em 04/12: com "bloqueio" e "cartão" na lista,
# o ruído do cenário V03 virou "bloqueio do cartão." com boa confiança, e a Lume perguntou qual cartão bloquear
# (docs/analise_conversas_ao_vivo.md).
KEYTERMS = ("Lume", "Platinum", "Essencial", "Gold")

# "E a de outubro?" (pergunta curta pela fatura de outro mês) foi transcrita pelo Scribe como "Dia 10 de outubro.",
# "Dia 5 de setembro.", "Dia de agosto.", "É dia outubro." em 6 falas das conversas de 04/12: "e a de" soa como
# "dia de", e o Scribe ainda inventou o número do dia. A Lume pedia para completar ou repetia uma data que o cliente
# não disse, e três dessas falas viraram um encaminhamento. Nenhuma jornada pede um dia como entrada, então a fala
# que é SÓ "dia [N] de <mês>" vira a pergunta pelo mês, e o texto original fica no evento stt (stt_original).
_MESES = "janeiro|fevereiro|marco|março|abril|maio|junho|julho|agosto|setembro|outubro|novembro|dezembro"
_DIA_DE_MES = re.compile(
    rf"^\s*(?:(?:e|é|a|e a)[,.]?\s+)*dia\s+(?:\d{{1,2}}\s+)?(?:de\s+)?({_MESES})\s*[.?!]*\s*$", re.IGNORECASE
)
_LETRA_SOLTA = re.compile(r"^\s*(?:[aeé][,.]?\s+)+(?:a\s+)?de\s+(" + _MESES + r")\s*[.?!]*\s*$", re.IGNORECASE)


def corrigir_mes_curto(texto: str) -> str:
    """'Dia 10 de outubro.' / 'É dia outubro.' / 'A, E, A de outubro.' -> 'E a de outubro?'. Outras falas: iguais."""
    m = _DIA_DE_MES.match(texto) or _LETRA_SOLTA.match(texto)
    return f"E a de {m.group(1).lower()}?" if m else texto


PERMANENT_HTTP = {401, 402, 403, 404, 422}


class STTError(Exception):
    def __init__(self, message: str, permanent: bool = False):
        super().__init__(message)
        self.permanent = permanent


class ElevenLabsSTT:
    """Scribe (lote): envia a fala inteira em PCM16 16 kHz e recebe o texto com logprob por palavra."""

    device = "elevenlabs"

    def __init__(self, settings: Settings, timeout_s: float = 4.0):
        import httpx

        self.settings = settings
        self.model = settings.elevenlabs_stt_model
        # keepalive_expiry: o padrão do httpx (5 s) fecha a conexão entre uma fala e outra, e cada fala pagava de
        # novo o TCP + TLS até a ElevenLabs (~200 a 400 ms). 120 s mantém a conexão entre os turnos.
        self._client = httpx.Client(
            timeout=httpx.Timeout(timeout_s, connect=2.0), limits=httpx.Limits(keepalive_expiry=120)
        )

    def transcribe(self, pcm16: bytes, sample_rate: int = STT_SAMPLE_RATE) -> Transcription:
        import httpx

        t0 = time.perf_counter()
        audio_ms = len(pcm16) // 2 / sample_rate * 1000
        pcm16 = resample_pcm16(pcm16, sample_rate, STT_SAMPLE_RATE)
        data = {
            "model_id": self.model,
            "language_code": self.settings.stt_language,
            "tag_audio_events": "false",
            "file_format": "pcm_s16le_16",
            "keyterms": list(KEYTERMS),
        }
        try:
            resp = self._client.post(
                ELEVENLABS_STT_URL,
                headers={"xi-api-key": self.settings.elevenlabs_api_key.get_secret_value()},
                # enable_logging=false (retenção zero) só existe no plano Enterprise: o áudio segue a política
                # de retenção padrão da ElevenLabs (limitação declarada em docs/decisoes.md)
                data=data,
                files={"file": ("fala.pcm", pcm16, "application/octet-stream")},
            )
        except httpx.HTTPError as exc:
            raise STTError(f"ElevenLabs STT {type(exc).__name__}") from exc
        if resp.status_code != 200:
            raise STTError(
                f"ElevenLabs STT HTTP {resp.status_code}: {resp.text[:200]}",
                permanent=resp.status_code in PERMANENT_HTTP,
            )
        body = resp.json()
        words = [w for w in body.get("words", []) if w.get("type") == "word"]
        logprobs = [w["logprob"] for w in words if w.get("logprob") is not None]
        return Transcription(
            text=(body.get("text") or "").strip(),
            avg_logprob=float(np.mean(logprobs)) if logprobs else (0.0 if words else float("-inf")),
            no_speech_prob=0.0 if words else 1.0,
            audio_ms=audio_ms,
            latency_ms=(time.perf_counter() - t0) * 1000,
            device=f"elevenlabs:{self.model}",
        )


class FallbackSTT:
    """Scribe primeiro; se falhar, o Whisper local transcreve a mesma fala (o cliente nunca fica sem resposta).

    Erro permanente (ex.: chave sem a permissão speech_to_text) desliga o Scribe até reiniciar.
    O Whisper só é carregado na primeira falha do Scribe: são 1,6 GB de modelo (download e RAM no pico) que
    ficavam ocupados à toa enquanto o Scribe funciona. Se a carga falhar, a exceção sobe e o servidor pede
    para o cliente repetir (o mesmo caminho de qualquer falha do STT).
    """

    def __init__(self, primary: ElevenLabsSTT, make_fallback: Callable[[], SpeechToText]):
        self.primary, self._make_fallback = primary, make_fallback
        self._fallback: SpeechToText | None = None
        self._lock = threading.Lock()
        self.primary_disabled: str | None = None
        self.last_error: str | None = None

    @property
    def fallback(self) -> SpeechToText:
        with self._lock:  # duas falas falhando ao mesmo tempo carregam o modelo uma vez só
            if self._fallback is None:
                log.info("Carregando o Whisper local de reserva (primeira falha do Scribe)")
                self._fallback = self._make_fallback()
            return self._fallback

    @property
    def device(self) -> str:
        return self.fallback.device if self.primary_disabled else self.primary.device

    def transcribe(self, pcm16: bytes, sample_rate: int = STT_SAMPLE_RATE) -> Transcription:
        self.last_error = None
        if not self.primary_disabled:
            try:
                return self.primary.transcribe(pcm16, sample_rate)
            except STTError as exc:
                self.last_error = str(exc)[:200]
                if exc.permanent:
                    self.primary_disabled = self.last_error
                    log.error("STT ElevenLabs desativado até reiniciar: %s", self.last_error)
                else:
                    log.warning("STT ElevenLabs falhou (%s); usando Whisper", self.last_error)
        return self.fallback.transcribe(pcm16, sample_rate)


def build_stt(settings: Settings) -> SpeechToText | FallbackSTT:
    """Scribe na frente se configurado, com o Whisper carregado só se precisar; sem chave, só o Whisper."""
    if settings.stt_provider == "elevenlabs" and settings.elevenlabs_api_key:
        return FallbackSTT(ElevenLabsSTT(settings), lambda: SpeechToText(settings))
    return SpeechToText(settings)
