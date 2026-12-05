"""Texto falado: ajustes de pronúncia aplicados DEPOIS da política de saída e só no caminho do TTS.

A guarda de saída aprova o texto escrito (valores, protocolos e cartões conferidos com as ferramentas). Aqui o
texto aprovado só muda de forma para soar natural; nenhuma informação é acrescentada ou removida:

- "Lume" → "Lúmi": a voz lia "Lum" (o "e" final mudo do inglês); em português a marca soa "LÚ-mi".
- Final do cartão dígito a dígito, com pausa: "final 3307" → "final 3, 3, 0, 7" (antes: "três mil trezentos e
  sete", dito de uma vez).
- Protocolo em blocos curtos com pausa: "LUM-20261203-920788" → "L, U, M, 20, 26, 12, 03, 92, 07, 88".

A transcrição e os eventos continuam com o texto aprovado; o evento `tts` registra também o texto falado, e o
WER (R-15) compara o áudio com o texto que foi de fato enviado ao TTS.
"""

from __future__ import annotations

import re

_LUME = re.compile(r"\bLume\b")
_FINAL = re.compile(r"\b(final\s+)(\d{4})\b", re.IGNORECASE)
_PROTOCOLO = re.compile(r"\b([A-Z]{2,5})-(\d{4,})(?:-(\d{4,}))?\b")


def _pares(digitos: str) -> str:
    return ", ".join(digitos[i : i + 2] for i in range(0, len(digitos), 2))


def _protocolo(m: re.Match) -> str:
    letras = ", ".join(m.group(1))
    blocos = [_pares(g) for g in m.groups()[1:] if g]
    return ", ".join([letras, *blocos])


def para_fala(texto: str) -> str:
    """Forma falada do texto aprovado (idempotente: aplicar duas vezes dá o mesmo resultado)."""
    t = _PROTOCOLO.sub(_protocolo, texto)
    t = _FINAL.sub(lambda m: m.group(1) + ", ".join(m.group(2)), t)
    return _LUME.sub("Lúmi", t)


# Fala pausada: depois de "mais devagar" (rodada 5, conversa 8), cada vírgula entre palavras vira reticências, que a
# voz lê como pausa (~13% mais tempo numa frase de fatura, medido com a ElevenLabs v4 turbo). O parâmetro de
# velocidade da ElevenLabs foi testado e é ignorado por esse modelo. Vírgula entre dígitos (final, protocolo) fica.
_VIRGULA_ENTRE_PALAVRAS = re.compile(r",\s+(?=[^\W\d])")


def pausada(texto: str) -> str:
    return _VIRGULA_ENTRE_PALAVRAS.sub("... ", texto)
