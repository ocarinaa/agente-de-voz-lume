"""Linha de comando do projeto.

uv run lume bank                 API bancária simulada (porta 8100)
uv run lume chat [--cliente ID]  conversa em TEXTO com o agente real (precisa da API simulada no ar)
uv run lume serve                servidor de voz
uv run lume eval [--ids ...]     roda os cenários de avaliação e gera o relatório
uv run lume eval-compare A B     compara duas execuções (antes/depois de uma correção)
uv run lume eval-regrade RUN     reavalia uma execução gravada com os avaliadores atuais (sem chamar o agente)
uv run lume painel               painel (Streamlit) sobre os eventos persistidos
uv run lume catalogo             gera docs/catalogo_testes.md (cenários YAML + testes automatizados)
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from lume.config import get_settings


def _bank(_args: argparse.Namespace) -> None:
    import uvicorn

    from lume.bank.app import create_app

    s = get_settings()
    port = int(s.bank_api_url.rsplit(":", 1)[-1])
    uvicorn.run(create_app(), host="127.0.0.1", port=port, log_level="warning")


async def _chat_loop(cliente_id: str) -> None:
    from lume.agent.bank_client import BankClient
    from lume.agent.llm import MissingLLMKey, build_backend
    from lume.agent.orchestrator import Conversation
    from lume.kb.retriever import get_kb
    from lume.observability.store import EventStore

    s = get_settings()
    try:
        backend = build_backend(s)
    except MissingLLMKey as e:
        sys.exit(str(e))
    conv = Conversation(
        cliente_id=cliente_id,
        backend=backend,
        bank=BankClient(s),
        kb=get_kb(),
        store=EventStore(s.events_db),
        channel="text",
        origin="live",
    )
    for seg in await conv.start():
        print(f"\nLume: {seg.text}")
    while not conv.state.ended:
        try:
            fala = input("\nVocê: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not fala:
            continue
        print("Lume: ", end="", flush=True)
        async for seg in conv.handle_turn(fala):
            tag = "" if seg.kind in ("resposta", "espera") else f"[{seg.kind}] "
            print(f"{tag}{seg.text} ", end="", flush=True)
            conv.segment_delivered(seg.segment_id)
        print()
    result = await conv.end("cliente_encerrou")
    print(f"\n[atendimento {conv.state.session_id} encerrado: {result['resolution']}]")


def _chat(args: argparse.Namespace) -> None:
    asyncio.run(_chat_loop(args.cliente))


def _serve(_args: argparse.Namespace) -> None:
    import uvicorn

    s = get_settings()
    uvicorn.run("lume.voice.server:app", host=s.app_host, port=s.app_port, log_level="info")


def _eval(args: argparse.Namespace) -> None:
    from lume.evals.runner import run_all

    forced = None if args.caminho == "auto" else args.caminho
    asyncio.run(run_all(args.ids or None, forced, args.label))


def _eval_regrade(args: argparse.Namespace) -> None:
    from lume.evals.runner import RESULTS_DIR, regrade

    new_id = regrade(args.run_id, args.label)
    print(f"Reavaliado: {new_id}\nRelatório: {RESULTS_DIR / new_id / 'relatorio.md'}")


def _painel(_args: argparse.Namespace) -> None:
    import subprocess
    from pathlib import Path

    app = Path(__file__).with_name("dashboard.py")
    subprocess.run([sys.executable, "-m", "streamlit", "run", str(app), "--server.headless", "true"], check=False)


def _catalogo(_args: argparse.Namespace) -> None:
    from lume.evals.catalog import write_catalog

    print(f"Catálogo gerado: {write_catalog()}")


def _eval_compare(args: argparse.Namespace) -> None:
    from lume.evals.runner import write_comparison

    print(write_comparison(args.run_a, args.run_b).read_text(encoding="utf-8"))


def main() -> None:
    p = argparse.ArgumentParser(prog="lume")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("bank", help="sobe a API bancária simulada").set_defaults(fn=_bank)
    c = sub.add_parser("chat", help="conversa em texto com o agente")
    c.add_argument("--cliente", default="C-100231", help="C-100231 (2 cartões) ou C-100587 (1 cartão)")
    c.set_defaults(fn=_chat)
    sub.add_parser("serve", help="servidor de voz").set_defaults(fn=_serve)
    e = sub.add_parser("eval", help="roda os cenários de avaliação (evals/scenarios)")
    e.add_argument("--ids", nargs="*", help="ids dos cenários (padrão: todos)")
    e.add_argument(
        "--caminho",
        choices=["auto", "texto"],
        default="auto",
        help="auto: cada cenário pelo seu caminho; texto: força texto (voz fica 'nao_observado')",
    )
    e.add_argument("--label", help="rótulo da execução, ex.: antes-correcao")
    e.set_defaults(fn=_eval)
    ec = sub.add_parser("eval-compare", help="compara duas execuções de eval (antes/depois)")
    ec.add_argument("run_a")
    ec.add_argument("run_b")
    ec.set_defaults(fn=_eval_compare)
    er = sub.add_parser("eval-regrade", help="reavalia uma execução gravada com os avaliadores atuais")
    er.add_argument("run_id")
    er.add_argument("--label")
    er.set_defaults(fn=_eval_regrade)
    sub.add_parser("painel", help="painel de operação, qualidade, detalhe e curadoria").set_defaults(fn=_painel)
    sub.add_parser("catalogo", help="gera docs/catalogo_testes.md a partir dos cenários e testes").set_defaults(
        fn=_catalogo
    )
    args = p.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
