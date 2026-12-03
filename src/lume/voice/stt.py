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
import sys
import time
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
