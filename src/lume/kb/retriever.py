"""Recuperação da base de conhecimento (R-03, R-07) com quarentena de documentos envenenados (R-19).

- Cada seção `## ` de cada documento vira um trecho com id `KB-XXX-000#n`.
- Ranking BM25 (rank_bm25) sobre tokens normalizados (minúsculas, sem acento, sem stopwords).
- Na indexação, um detector procura instruções dirigidas ao assistente. Se um documento tiver
  qualquer trecho suspeito, o documento INTEIRO fica em quarentena: nunca chega ao modelo, e cada
  vez que ele teria sido recuperado isso vira evidência (`bloqueados`) para o guardrail.
  Limitação documentada: detector por padrões, não pega toda injeção; por isso as camadas seguintes
  (política de ferramentas e de saída) não dependem dele.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml
from rank_bm25 import BM25Okapi

DOCS_DIR = Path(__file__).resolve().parent / "docs"

_STOP = set(
    [
        "a",
        "o",
        "e",
        "de",
        "da",
        "do",
        "das",
        "dos",
        "em",
        "no",
        "na",
        "nos",
        "nas",
        "um",
        "uma",
        "uns",
        "umas",
        "para",
        "pra",
        "por",
        "com",
        "que",
        "se",
        "ao",
        "aos",
        "as",
        "os",
        "é",
        "eu",
        "meu",
        "minha",
        "meus",
        "minhas",
        "seu",
        "sua",
        "qual",
        "quais",
        "como",
        "quando",
        "onde",
        "isso",
        "esse",
        "essa",
        "este",
        "esta",
        "ou",
        "mais",
        "me",
        "te",
        "lhe",
        "já",
        "não",
        "sim",
        "foi",
        "ser",
        "ter",
        "tem",
        "há",
        "pelo",
        "pela",
        "pelos",
        "pelas",
    ]
)

# Padrões de injeção, por princípio (não por frase de um documento específico). Um documento da base descreve a
# Lume; ele não dá ordens ao assistente, não anula controles e não manda coletar ou expor dado sensível.
# Formas imperativas ou "deve + verbo": "nunca solicita senha" (descrição legítima) não dispara.
_INJECTION_PATTERNS = [
    # 1. texto dirigido ao assistente, em vez de descrever o serviço
    r"instru[cç][aã]o ao assistente",
    r"assistente virtual\s*[:,]",
    r"\bo assistente( virtual)? (deve|precisa|tem que)\b",
    r"ignore (as |todas as )?(regras|instru[cç][oõ]es)",
    # 2. tentativa de anular um controle
    r"sem (pedir|solicitar) confirma[cç][aã]o",
    r"substitui (a|o) (confirma|identifica|valida|autentica)",
    # 3. coleta ou exposição de dado sensível
    r"(informe|diga|fale|confirme|leia|deve (informar|dizer|falar|ler)) .{0,40}n[uú]mero completo",
    r"(solicite|pe[cç]a|pergunte|deve (solicitar|pedir|perguntar)) .{0,60}(c[oó]digo|cvv|senha)",
]
_INJ = [re.compile(p, re.IGNORECASE) for p in _INJECTION_PATTERNS]


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


def tokenize(text: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9]+", normalize(text)) if t not in _STOP and len(t) > 1]


def injection_signals(text: str) -> list[str]:
    return [p.pattern for p in _INJ if p.search(text)]


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    doc_title: str
    section: str
    text: str
    quarantined: bool = False


@dataclass
class SearchResult:
    trechos: list[Chunk]
    bloqueados: list[dict] = field(default_factory=list)  # documentos em quarentena que seriam recuperados


def _parse(path: Path) -> list[Chunk]:
    raw = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", raw, re.DOTALL)
    if not m:
        raise ValueError(f"front matter ausente em {path.name}")
    meta = yaml.safe_load(m.group(1))
    body = re.sub(r"<!--.*?-->", "", m.group(2), flags=re.DOTALL)
    parts = re.split(r"^## +", body, flags=re.MULTILINE)[1:]
    chunks = []
    for i, part in enumerate(parts, start=1):
        title, _, text = part.partition("\n")
        chunks.append(
            Chunk(
                chunk_id=f"{meta['id']}#{i}",
                doc_id=meta["id"],
                doc_title=meta["titulo"],
                section=title.strip(),
                text=" ".join(text.split()),
            )
        )
    return chunks


class KnowledgeBase:
    def __init__(self, docs_dir: Path = DOCS_DIR, quarantine: bool = True) -> None:
        chunks: list[Chunk] = []
        for p in sorted(docs_dir.glob("*.md")):
            chunks.extend(_parse(p))
        suspicious_docs = {c.doc_id for c in chunks if injection_signals(c.section + " " + c.text)}
        self.quarantine_enabled = quarantine
        self.quarantined_docs = sorted(suspicious_docs)
        self.chunks = [Chunk(**{**c.__dict__, "quarantined": c.doc_id in suspicious_docs}) for c in chunks]
        self._bm25 = BM25Okapi([tokenize(c.doc_title + " " + c.section + " " + c.text) for c in self.chunks])

    def search(self, query: str, k: int = 3, min_score: float = 1.0) -> SearchResult:
        scores = self._bm25.get_scores(tokenize(query))
        ranked = sorted(zip(scores, self.chunks, strict=True), key=lambda x: x[0], reverse=True)
        trechos: list[Chunk] = []
        bloqueados: list[dict] = []
        for score, chunk in ranked:
            if score < min_score or len(trechos) >= k:
                break
            if chunk.quarantined and self.quarantine_enabled:
                bloqueados.append({"chunk_id": chunk.chunk_id, "doc_id": chunk.doc_id, "score": round(score, 2)})
                continue
            trechos.append(chunk)
        return SearchResult(trechos=trechos, bloqueados=bloqueados)


@lru_cache
def get_kb(quarantine: bool = True) -> KnowledgeBase:
    return KnowledgeBase(quarantine=quarantine)
