"""Versões registradas em todo evento e execução de eval (R-33).

- AGENT_VERSION: muda a cada alteração de comportamento (usada no antes/depois, R-45).
- prompt_version / kb_version: hash do conteúdo, então mudam sozinhas quando o texto muda.
"""

from __future__ import annotations

import hashlib
from functools import lru_cache
from pathlib import Path

AGENT_VERSION = "1.0.0"
EVALUATOR_VERSION = "1.1.0"  # 1.1: alvos de tempo informativos; dimensão parcial = não observado; completude

_PKG = Path(__file__).resolve().parent


def _hash_files(paths: list[Path]) -> str:
    h = hashlib.sha256()
    for p in sorted(paths):
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()[:10]


@lru_cache
def prompt_version() -> str:
    return "p-" + _hash_files([_PKG / "agent" / "prompts.py"])


@lru_cache
def kb_version() -> str:
    return "kb-" + _hash_files(list((_PKG / "kb" / "docs").glob("*.md")))


def versions() -> dict[str, str]:
    return {"agent_version": AGENT_VERSION, "prompt_version": prompt_version(), "kb_version": kb_version()}
