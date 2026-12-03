"""WER (taxa de erro de palavras) entre o texto aprovado e a re-transcrição do áudio do agente (R-15).

Responde à falha do piloto "resposta correta no texto, mas incompleta no áudio": se o TTS cortar, pular ou
trocar palavras, a re-transcrição diverge do texto aprovado pela guarda de saída.

Normalização igual nos dois lados, para não punir só formatação: minúsculas, sem acento, sem pontuação e números
por extenso ("R$ 2.347,85" e "dois mil trezentos e quarenta e sete reais e oitenta e cinco centavos" empatam).
Códigos (protocolo, 5+ dígitos seguidos) viram um token por dígito e letras coladas em dígitos são separadas:
"LUM-20261203-652439" e "LUM20261203 652439" empatam, e um dígito trocado custa uma palavra, não dez.
"""

from __future__ import annotations

import re
import unicodedata

from num2words import num2words

_NUMBER = r"\d{1,3}(?:\.\d{3})+|\d+"
_MONEY_PREFIX = re.compile(rf"r\$\s*({_NUMBER})(?:,(\d{{1,2}}))?")  # R$ 2.347,85
_MONEY_SUFFIX = re.compile(rf"\b({_NUMBER}),(\d{{2}})\s+reais\b")  # 2.347,85 reais
_DECIMAL = re.compile(rf"\b({_NUMBER}),(\d+)\b")
_INTEGER = re.compile(rf"\b({_NUMBER})\b")
_LETTER_DIGIT = re.compile(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])")
# protocolos e outros códigos: grupos de dígitos separados por espaço, ponto ou hífen, com 5+ dígitos no total
# ("20261203-600677", "2026 1203", "600.677", "2 0 2 6") viram um token por dígito, como quer que o STT agrupe
_CODE = re.compile(r"\d+(?:[\s.\-]+\d+)*")
_DIGITS = ("zero", "um", "dois", "tres", "quatro", "cinco", "seis", "sete", "oito", "nove")


def _code(m: re.Match) -> str:
    digits = re.sub(r"\D", "", m.group())
    return m.group() if len(digits) < 5 else " " + " ".join(_DIGITS[int(d)] for d in digits) + " "


def _spell(number: str) -> str:
    return num2words(int(number.replace(".", "")), lang="pt_BR")


def _money(units: str, cents: str | None) -> str:
    out = f" {_spell(units)} reais "
    if cents and int(cents):
        out += f" e {_spell(cents)} centavos "
    return out


def normalize(text: str) -> list[str]:
    t = _LETTER_DIGIT.sub(" ", text.lower())
    t = _MONEY_PREFIX.sub(lambda m: _money(m.group(1), m.group(2)), t)  # valores antes: "R$ 12.345,67" não é código
    t = _MONEY_SUFFIX.sub(lambda m: _money(m.group(1), m.group(2)), t)
    t = _CODE.sub(_code, t)
    t = _DECIMAL.sub(lambda m: f" {_spell(m.group(1))} virgula {_spell(m.group(2))} ", t)
    t = _INTEGER.sub(lambda m: f" {_spell(m.group(1))} ", t)
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))
    return re.sub(r"[^a-z\s]", " ", t).split()


def wer(reference: str, hypothesis: str) -> float:
    """Distância de edição por palavras (substituição, inserção, remoção) / nº de palavras da referência."""
    ref, hyp = normalize(reference), normalize(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i] + [0] * len(hyp)
        for j, h in enumerate(hyp, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h))
        prev = cur
    return round(prev[-1] / len(ref), 3)
