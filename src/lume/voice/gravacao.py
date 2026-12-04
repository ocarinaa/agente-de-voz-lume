"""Gravação da sessão com o trecho sensível silenciado (R-21 sem perder a evidência de R-39).

Quando o cliente fala uma senha ou um código, o texto já chega mascarado ao modelo e ao log, e o áudio daquela
fala é apagado. A gravação completa da sessão (voz da Lume + microfone, gravada no navegador) também contém a
fala: antes ela era descartada inteira, e a conversa ficava sem áudio no painel. Agora o servidor guarda as partes
num arquivo bruto que o painel nunca serve e, no fim, regrava a sessão com silêncio no intervalo da fala sensível.

Os intervalos usam o relógio do navegador (performance.now): o início da gravação e o início/fim de cada fala
vêm do mesmo relógio, então a subtração é válida (R-35).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

# Folga em volta da fala detectada pelo VAD: o áudio enviado inclui um pedaço antes do início (pré-roll) e a
# voz pode terminar depois do último quadro marcado como fala.
MARGEM_ANTES_MS = 700
MARGEM_DEPOIS_MS = 500


def intervalos_relativos(inicio_gravacao_ms: float, falas: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """(início, fim) de cada fala sensível em segundos desde o começo da gravação, com a margem."""
    out = []
    for ini, fim in falas:
        a = max(0.0, (ini - inicio_gravacao_ms - MARGEM_ANTES_MS) / 1000)
        b = max(a, (fim - inicio_gravacao_ms + MARGEM_DEPOIS_MS) / 1000)
        out.append((a, b))
    return out


def silenciar(origem: Path, destino: Path, intervalos_s: list[tuple[float, float]]) -> float:
    """Decodifica o webm/opus, zera as amostras dentro dos intervalos e regrava em webm/opus.

    Retorna quantos segundos foram silenciados. Sem intervalo, copia o áudio sem alteração de conteúdo.
    """
    import av

    silenciado = 0.0
    with av.open(str(origem)) as src, av.open(str(destino), "w", format="webm") as dst:
        ent = src.streams.audio[0]
        sai = dst.add_stream("libopus", rate=48000)
        sai.layout = "mono"
        resampler = av.AudioResampler(format="s16", layout="mono", rate=48000)
        for frame in src.decode(ent):
            for f in resampler.resample(frame):
                pcm = f.to_ndarray().copy()  # (1, n) int16
                t0 = float(f.pts * f.time_base) if f.pts is not None else 0.0
                n = pcm.shape[-1]
                tempos = t0 + np.arange(n) / f.sample_rate
                mudo = np.zeros(n, dtype=bool)
                for a, b in intervalos_s:
                    mudo |= (tempos >= a) & (tempos <= b)
                if mudo.any():
                    pcm[..., mudo] = 0
                    silenciado += mudo.sum() / f.sample_rate
                novo = av.AudioFrame.from_ndarray(pcm, format="s16", layout="mono")
                novo.sample_rate = f.sample_rate
                novo.pts = f.pts
                novo.time_base = f.time_base
                for pkt in sai.encode(novo):
                    dst.mux(pkt)
        for f in resampler.resample(None):
            for pkt in sai.encode(f):
                dst.mux(pkt)
        for pkt in sai.encode(None):
            dst.mux(pkt)
    return round(silenciado, 2)
