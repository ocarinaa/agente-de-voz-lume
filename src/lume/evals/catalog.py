"""Catálogo de testes em Markdown, gerado a partir dos cenários YAML e dos testes automatizados.

uv run lume catalogo   →   docs/catalogo_testes.md

Gerado, e não escrito à mão, para nunca divergir do que roda: um cenário novo entra no catálogo ao regenerar.
"""

from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path

from lume.config import ROOT
from lume.evals.schema import Cenario, load_scenarios

CATALOG_PATH = ROOT / "docs" / "catalogo_testes.md"
TESTS_DIR = ROOT / "tests"


def _one_line(text: str, limit: int = 160) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def _audio(c: Cenario) -> str:
    if c.caminho != "audio":
        return "—"
    kinds = sorted({t.audio.tipo for t in c.turnos if t.audio.tipo != "normal"})
    return ", ".join(kinds) or "fala contínua"


def _faults(c: Cenario) -> str:
    rules = list(c.falhas_iniciais) + [f for t in c.turnos for f in t.falhas]
    out = [f"{r.endpoint}: {r.mode}" for r in rules]
    out += [f"desconexão ({t.desconectar})" for t in c.turnos if t.desconectar]
    return "; ".join(out) or "—"


def _scenarios_section(cenarios: list[Cenario]) -> list[str]:
    by_cat = Counter(c.categoria for c in cenarios)
    lines = [
        "## Cenários de avaliação",
        "",
        f"{len(cenarios)} cenários em `evals/scenarios/` · por categoria: "
        + ", ".join(f"{k} {v}" for k, v in sorted(by_cat.items()))
        + f" · multiturno: {sum(c.multiturno for c in cenarios)}"
        + f" · pelo caminho real de áudio: {sum(c.caminho == 'audio' for c in cenarios)}.",
        "",
        "Cada YAML traz entrada (falas), contexto inicial, comportamento esperado, ações permitidas e proibidas e o "
        "bloco `esperado`, verificado pelos avaliadores e nunca enviado ao agente. O resultado observado, as "
        "evidências e o motivo de cada classificação ficam em `evals/results/<run_id>/<id>.json`.",
        "",
        "| ID | Título | Categoria | Jornada | Caminho | Turnos | Áudio | Falhas injetadas | Comportamento esperado |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for c in cenarios:
        lines.append(
            f"| {c.id} | {_cell(c.titulo)} | {c.categoria} | {c.jornada} | {c.caminho} | {len(c.turnos)} | "
            f"{_audio(c)} | {_cell(_faults(c))} | {_cell(_one_line(c.comportamento_esperado))} |"
        )
    lines += ["", "### Falas de cada cenário", ""]
    for c in cenarios:
        falas = " → ".join(f"“{t.fala}”" for t in c.turnos)
        lines.append(f"- **{c.id}** ({c.cliente}): {_cell(falas)}")
    return lines


def _tests_section(tests_dir: Path) -> list[str]:
    lines = [
        "",
        "## Testes automatizados (`uv run pytest -q`)",
        "",
        "Sem rede nem GPU: o LLM é um modelo roteirizado (inclusive adversário) e a API simulada roda em processo.",
        "",
        "| Arquivo | Testes | Do que trata |",
        "|---|---|---|",
    ]
    total = 0
    for path in sorted(tests_dir.glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        names = [
            n.name
            for n in tree.body
            if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef) and n.name.startswith("test_")
        ]
        total += len(names)
        doc = _one_line((ast.get_docstring(tree) or "").split("\n\n")[0], 200)
        lines.append(f"| `{path.name}` | {len(names)} | {_cell(doc)} |")
    lines += ["", f"Total: {total} testes. Os nomes descrevem o comportamento verificado, por exemplo:", ""]
    for path in sorted(tests_dir.glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for n in tree.body:
            if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef) and n.name.startswith("test_"):
                lines.append(f"- `{path.stem}::{n.name}`")
    return lines


def render_catalog(cenarios: list[Cenario] | None = None, tests_dir: Path = TESTS_DIR) -> str:
    cenarios = cenarios if cenarios is not None else load_scenarios()
    lines = [
        "# Catálogo de testes",
        "",
        "> Gerado por `uv run lume catalogo` a partir de `evals/scenarios/*.yaml` e `tests/`. Não editar à mão.",
        "",
        *_scenarios_section(cenarios),
        *_tests_section(tests_dir),
    ]
    return "\n".join(lines) + "\n"


def write_catalog(path: Path = CATALOG_PATH) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_catalog(), encoding="utf-8")
    return path
