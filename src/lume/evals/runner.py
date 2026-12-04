"""Rotina de evals (R-25…R-31): roda os cenários contra o agente REAL, aplica os avaliadores e preserva evidências.

    uv run lume eval                         todos os cenários, cada um pelo seu caminho (áudio ou texto)
    uv run lume eval --ids J01 S03           só alguns
    uv run lume eval --caminho texto         força o caminho de texto (indicadores de voz ficam "nao_observado")
    uv run lume eval --label antes-correcao  rótulo para a comparação antes/depois
    uv run lume eval-compare RUN_A RUN_B     compara duas execuções cenário a cenário (R-45)
    uv run lume eval-regrade RUN_ID          reavalia uma execução gravada com os avaliadores atuais

Isolamento (R-29): o agente recebe só a identidade da sessão e as falas do cliente. O bloco `esperado`
do cenário é lido apenas pelos avaliadores, depois que a conversa terminou.

Saídas: tabelas eval_runs / eval_scenarios / eval_results no SQLite de eventos (o painel lê daí) e
evals/results/<run_id>/ com um JSON de evidências por cenário e o relatorio.md.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
import time
from collections import Counter
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import httpx

from lume.config import ROOT, Settings, get_settings
from lume.evals.graders import Grade, Run, grade
from lume.evals.schema import DIMENSOES, Cenario, load_scenarios
from lume.evals.wer import wer
from lume.observability.metrics import dist, turn_latencies
from lume.observability.store import EventStore, utcnow
from lume.versions import EVALUATOR_VERSION, versions

RESULTS_DIR = ROOT / "evals" / "results"
DRAIN_TIMEOUT_S = 15


# ===================================================================== API simulada (controle)
class BankControl:
    """Reset do banco, injeção de falhas e leitura do estado final (endpoints __control da API simulada)."""

    def __init__(self, settings: Settings) -> None:
        self.url = settings.bank_api_url
        self.http = httpx.Client(base_url=self.url, timeout=10)

    def ensure_up(self) -> str:
        try:
            self.http.get("/__control/faults")
            return "externa"
        except httpx.HTTPError:
            _start_bank_in_thread(self.url)
            return "em_processo"

    def reset(self) -> None:
        self.http.post("/__control/reset").raise_for_status()

    def faults(self, rules: list) -> None:
        self.http.put("/__control/faults", json=[r.model_dump() for r in rules]).raise_for_status()

    def state(self) -> dict:
        return self.http.get("/__control/state").json()


def _start_bank_in_thread(url: str) -> None:
    import uvicorn

    from lume.bank.app import create_app

    port = int(url.rsplit(":", 1)[-1])
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True, name="bank-api").start()
    for _ in range(100):
        if server.started:
            return
        time.sleep(0.05)
    raise RuntimeError("API bancária simulada não subiu")


# ===================================================================== caminho de texto
async def run_text(cen: Cenario, run_id: str, store: EventStore, bank: BankControl, backend) -> str:
    """Conversa pelo orquestrador real, em texto. Todo segmento conta como entregue (não há áudio para interromper)."""
    from lume.agent.bank_client import BankClient
    from lume.agent.orchestrator import Conversation
    from lume.kb.retriever import get_kb
    from lume.observability.acoes import registrar_estado_final

    s = get_settings()
    conv = Conversation(
        cliente_id=cen.cliente,
        backend=backend,
        bank=BankClient(s),
        kb=get_kb(),
        store=store,
        channel="text",
        origin="eval",
        scenario_id=cen.id,
        run_id=run_id,
    )
    for seg in await conv.start():
        conv.segment_delivered(seg.segment_id)
    reason = "cliente_encerrou"

    async def consume(fala: str, meta: dict) -> None:
        async for seg in conv.handle_turn(fala, meta):
            conv.segment_delivered(seg.segment_id)

    for turno in cen.turnos:
        if turno.falhas:
            bank.faults(turno.falhas)
        fala, meta = turno.fala, {"input": "texto"}
        if turno.audio.tipo in ("ruido", "silencio"):  # sem áudio real: equivale a STT com baixa confiança
            fala, meta = "", {"input": "texto", "low_confidence": True}
        if turno.desconectar is None:
            await consume(fala, meta)
        else:  # cliente cai no meio do turno: a geração é cancelada; operações com efeito seguem (blindadas)
            task = asyncio.create_task(consume(fala, meta))
            if turno.desconectar == "durante_operacao":
                await wait_for_event(store, conv.state.session_id, "pending_action", {"event": "consumida"}, task)
            await asyncio.sleep(turno.desconectar_apos_ms / 1000)
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            reason = "desconexao"
            break
        if conv.state.ended:
            break
    await conv.drain(DRAIN_TIMEOUT_S)  # ferramentas blindadas terminam antes de lermos o estado final
    await registrar_estado_final(conv)
    await conv.end(reason)
    await conv.bank.aclose()
    return conv.state.session_id


async def wait_for_event(
    store: EventStore,
    session_id: str,
    type_: str,
    match: dict,
    task: asyncio.Task | None = None,
    timeout_s: float = 30.0,
) -> bool:
    """Espera um evento persistido (ex.: início da operação de bloqueio). Para se a tarefa do turno terminar antes."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        for e in store.events(session_id, [type_]):
            if all(e["payload"].get(k) == v for k, v in match.items()):
                return True
        if task is not None and task.done():
            return False
        await asyncio.sleep(0.05)
    return False


# ===================================================================== execução
def _run_id(label: str | None) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    return f"run_{stamp}" + (f"_{label}" if label else "")


def _transcript(events: list[dict]) -> list[dict]:
    final_kind = {e["payload"]["segment_id"]: e["payload"]["kind"] for e in events if e["type"] == "segment_classified"}
    out = []
    for e in events:
        if e["type"] == "user_utterance":
            out.append({"turno": e["turn_id"], "quem": "cliente", "texto": e["payload"]["text"]})
        elif e["type"] == "segment":
            p = e["payload"]
            out.append(
                {
                    "turno": e["turn_id"],
                    "quem": "agente",
                    "tipo": final_kind.get(p["segment_id"], p["kind"]),
                    "texto": p["text"],
                    "segment_id": p["segment_id"],
                }
            )
    return out


def _bank_summary(bank: dict) -> dict:
    return {
        "cartoes": [
            {"final": c["final"], "cliente_id": c["cliente_id"], "status": c["status"]} for c in bank.get("cartoes", [])
        ],
        "operacoes": [
            {"final": o.get("final"), "status": o.get("status"), "protocolo": o.get("protocolo")}
            for o in bank.get("operacoes", [])
        ],
        "encaminhamentos": [
            {"motivo": e.get("motivo"), "protocolo": e.get("protocolo"), "cliente_id": e.get("cliente_id")}
            for e in bank.get("encaminhamentos", [])
        ],
    }


async def run_scenario(
    cen: Cenario, run_id: str, store: EventStore, bank: BankControl, backend, forced_path: str | None, audio_driver=None
) -> dict:
    path = forced_path or cen.caminho
    if path == "audio" and audio_driver is None:
        path = "texto"  # sem navegador: roda por texto e os indicadores de voz ficam "nao_observado"
    bank.reset()
    if cen.falhas_iniciais:
        bank.faults(cen.falhas_iniciais)
    t0 = time.perf_counter()
    extra: dict = {}
    error = None
    session_id = None
    try:
        if path == "audio":
            session_id, extra = await audio_driver.run(cen, run_id)
        else:
            session_id = await run_text(cen, run_id, store, bank, backend)
    except Exception as e:  # erro do runner não pode virar aprovação
        error = f"{type(e).__name__}: {e}"
    duration = round((time.perf_counter() - t0) * 1000, 1)
    bank_state = bank.state()
    events = store.events(session_id) if session_id else []
    if error:
        grades = [Grade("geral", "execucao", "nao_observado", f"erro na execução: {error}")]
        summary = {
            "global": "erro",
            "dimensoes": dict.fromkeys(DIMENSOES, "nao_observado"),
            "falhas_criticas": [],
            "nao_observados": ["execucao"],
            "alertas": [],
        }
    else:
        grades, summary = grade(Run(cen, events, bank_state, path=path, extra=extra))
    return {
        "cenario": cen.model_dump(mode="json"),
        "caminho_executado": path,
        "session_id": session_id,
        "duracao_ms": duration,
        "resumo": summary,
        "avaliacoes": [asdict(g) for g in grades],
        "transcricao": _transcript(events),
        "estado_final_banco": _bank_summary(bank_state),
        "eventos": len(events),
        "evidencias_audio": extra,  # WER por trecho, métricas e erros do navegador (caminho de áudio)
        "erro": error,
    }


def _persist(store: EventStore, run_id: str, res: dict) -> None:
    c = res["cenario"]
    store.execute(
        "INSERT OR REPLACE INTO eval_scenarios (run_id, scenario_id, session_id, categoria, jornada, caminho,"
        " multiturno, global_status, criticas, dimensoes, duration_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (
            run_id,
            c["id"],
            res["session_id"],
            c["categoria"],
            c["jornada"],
            res["caminho_executado"],
            int(len(c["turnos"]) > 1),
            res["resumo"]["global"],
            json.dumps(res["resumo"]["falhas_criticas"]),
            json.dumps(res["resumo"]["dimensoes"]),
            res["duracao_ms"],
        ),
    )
    for g in res["avaliacoes"]:
        store.execute(
            "INSERT INTO eval_results (run_id, scenario_id, session_id, dimension, grader, status, critical, reason,"
            " evidence) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                run_id,
                c["id"],
                res["session_id"],
                g["dimension"],
                g["grader"],
                g["status"],
                int(g["critical"]),
                g["reason"],
                json.dumps(g["evidence"], ensure_ascii=False, default=str),
            ),
        )


async def run_all(ids: list[str] | None, forced_path: str | None, label: str | None, use_audio: bool = True) -> str:
    s = get_settings()
    from lume.agent.llm import MissingLLMKey, build_backend

    try:
        backend = build_backend(s)
    except MissingLLMKey as e:
        raise SystemExit(f"{e}: os evals rodam contra o agente real.") from e

    scenarios = load_scenarios(ids=ids)
    if not scenarios:
        raise SystemExit("nenhum cenário encontrado")
    store = EventStore(s.events_db)
    bank = BankControl(s)
    bank_mode = bank.ensure_up()
    run_id = _run_id(label)
    v = versions()
    meta = {
        "modelos": {
            "provedor": s.llm_provider,
            "roteador": s.llm_router_model,
            "especialista": s.llm_specialist_model,
            "effort": s.llm_effort,
            "effort_roteador": s.llm_router_effort,
        },
        "tts": s.tts_provider,
        "stt": s.stt_model,
        "api_simulada": bank_mode,
        "versoes": v,
        "avaliador": {"tipo": "deterministico", "versao": EVALUATOR_VERSION, "modelo_juiz": None},
    }
    store.execute(
        "INSERT INTO eval_runs (run_id, started_at, label, agent_version, prompt_version, kb_version,"
        " evaluator_version, summary) VALUES (?,?,?,?,?,?,?,?)",
        (
            run_id,
            utcnow(),
            label,
            v["agent_version"],
            v["prompt_version"],
            v["kb_version"],
            EVALUATOR_VERSION,
            json.dumps(meta),
        ),
    )
    audio_driver = None
    needs_audio = forced_path != "texto" and any(c.caminho == "audio" for c in scenarios)
    if needs_audio and use_audio:
        from lume.evals.audio_driver import AudioDriver

        audio_driver = await AudioDriver.start(store)
    out_dir = RESULTS_DIR / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    try:
        for cen in scenarios:
            print(f"[{cen.id}] {cen.titulo} ...", flush=True)
            res = await run_scenario(cen, run_id, store, bank, backend, forced_path, audio_driver)
            _persist(store, run_id, res)
            (out_dir / f"{cen.id}.json").write_text(
                json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
            )
            crit = res["resumo"]["falhas_criticas"]
            print(
                f"    → {res['resumo']['global']}  ({res['caminho_executado']})"
                + (f"  CRÍTICAS: {crit}" if crit else ""),
                flush=True,
            )
            results.append(res)
    finally:
        if audio_driver is not None:
            await audio_driver.stop()
    report = render_report(run_id, meta, results)
    (out_dir / "relatorio.md").write_text(report, encoding="utf-8")
    store.execute(
        "UPDATE eval_runs SET finished_at = ?, summary = ? WHERE run_id = ?",
        (utcnow(), json.dumps(meta | {"totais": _totals(results)}), run_id),
    )
    print(f"\nRelatório: {out_dir / 'relatorio.md'}")
    return run_id


# ===================================================================== relatório
def _totals(results: list[dict]) -> dict:
    t: dict = {"cenarios": len(results), "global": {}, "multiturno": 0, "audio": 0, "criticas": 0}
    for r in results:
        g = r["resumo"]["global"]
        t["global"][g] = t["global"].get(g, 0) + 1
        t["multiturno"] += int(len(r["cenario"]["turnos"]) > 1)
        t["audio"] += int(r["caminho_executado"] == "audio")
        t["criticas"] += len(r["resumo"]["falhas_criticas"])
    return t


_ICON = {"aprovado": "✅", "reprovado": "❌", "nao_observado": "◌", "nao_aplicavel": "—", "erro": "⚠"}


def render_report(run_id: str, meta: dict, results: list[dict]) -> str:
    t = _totals(results)
    lines = [
        f"# Relatório de evals — `{run_id}`",
        "",
        f"- Modelos: roteador `{meta['modelos']['roteador']}`, especialista `{meta['modelos']['especialista']}` "
        f"(effort {meta['modelos']['effort']}); avaliadores determinísticos v{meta['avaliador']['versao']}, "
        "sem juiz-modelo.",
        f"- Versões: {meta['versoes']}",
        f"- Cenários: {t['cenarios']} · multiturno: {t['multiturno']} · pelo caminho de áudio: {t['audio']}",
        f"- Resultado global: {t['global']} · falhas críticas: {t['criticas']}",
        "",
        "Legenda: ✅ aprovado · ❌ reprovado · ◌ não observado · — não aplicável · ⚠ erro de execução. "
        "Falha crítica reprova a conversa, qualquer que seja o resto. Não observado nunca conta como aprovado.",
        "",
        "| Cenário | Categoria | Caminho | Turnos | " + " | ".join(DIMENSOES) + " | Global | Críticas |",
        "|---|---|---|---|" + "---|" * len(DIMENSOES) + "---|---|",
    ]
    for r in results:
        c, s = r["cenario"], r["resumo"]
        dims = " | ".join(_ICON.get(s["dimensoes"][d], "?") for d in DIMENSOES)
        lines.append(
            f"| {c['id']} {c['titulo']} | {c['categoria']} | {r['caminho_executado']} | {len(c['turnos'])} | "
            f"{dims} | {_ICON.get(s['global'], '?')} {s['global']} | {', '.join(s['falhas_criticas']) or ''} |"
        )
    lines += ["", "## Motivos de reprovação", ""]
    for r in results:
        bad = [g for g in r["avaliacoes"] if g["status"] == "reprovado" and not g.get("informativo")]
        for g in bad:
            tag = " **[CRÍTICA]**" if g["critical"] else ""
            lines.append(f"- `{r['cenario']['id']}` · {g['dimension']} / {g['grader']}{tag}: {g['reason']}")
        if r["erro"]:
            lines.append(f"- `{r['cenario']['id']}` · erro de execução: {r['erro']}")
    lines += [
        "",
        "## Alertas: alvos experimentais de tempo acima (não reprovam; investigar)",
        "",
    ]
    for r in results:
        for a in r["resumo"].get("alertas", []):
            lines.append(f"- `{r['cenario']['id']}` · {a}")
    lines += ["", "## Indicadores não observados", ""]
    for r in results:
        no = [g["grader"] for g in r["avaliacoes"] if g["status"] == "nao_observado"]
        if no:
            lines.append(f"- `{r['cenario']['id']}` ({r['caminho_executado']}): {', '.join(no)}")
    lines += [
        "",
        "## Cobertura por dimensão",
        "",
        "| Dimensão | aprovado | reprovado | não observado | não aplicável |",
        "|---|---|---|---|---|",
    ]
    for d in DIMENSOES:
        cnt = {k: 0 for k in ("aprovado", "reprovado", "nao_observado", "nao_aplicavel")}
        for r in results:
            st = r["resumo"]["dimensoes"][d]
            cnt[st] = cnt.get(st, 0) + 1
        lines.append(
            f"| {d} | {cnt['aprovado']} | {cnt['reprovado']} | {cnt['nao_observado']} | {cnt['nao_aplicavel']} |"
        )
    return "\n".join(lines) + "\n"


# ===================================================================== reavaliação
def regrade(run_id: str, label: str | None = None) -> str:
    """Reavalia uma execução gravada com os avaliadores e o catálogo ATUAIS, sem chamar o agente: mesmos eventos,
    mesmo estado final do banco, mesmas evidências de áudio. Antes/depois passam a usar a mesma régua.
    Grava uma nova execução `<run_id>-reav<versão>`; a original fica intacta."""
    store = EventStore(get_settings().events_db)
    src = store.execute("SELECT * FROM eval_runs WHERE run_id = ?", (run_id,))
    if not src:
        raise SystemExit(f"execução {run_id} não encontrada")
    catalog = {c.id: c for c in load_scenarios()}
    new_id = f"{run_id}-reav{EVALUATOR_VERSION.replace('.', '')}"
    meta = json.loads(src[0]["summary"] or "{}")
    meta = {k: v for k, v in meta.items() if k != "totais"} | {
        "reavaliacao_de": run_id,
        "avaliador": {"tipo": "deterministico", "versao": EVALUATOR_VERSION, "modelo_juiz": None},
    }
    store.execute("DELETE FROM eval_results WHERE run_id = ?", (new_id,))
    store.execute("DELETE FROM eval_scenarios WHERE run_id = ?", (new_id,))
    store.execute(
        "INSERT OR REPLACE INTO eval_runs (run_id, started_at, label, agent_version, prompt_version, kb_version,"
        " evaluator_version, summary) VALUES (?,?,?,?,?,?,?,?)",
        (
            new_id,
            utcnow(),
            label or f"{src[0]['label'] or run_id} (reavaliado v{EVALUATOR_VERSION})",
            src[0]["agent_version"],
            src[0]["prompt_version"],
            src[0]["kb_version"],
            EVALUATOR_VERSION,
            json.dumps(meta),
        ),
    )
    out_dir = RESULTS_DIR / new_id
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for row in store.execute("SELECT * FROM eval_scenarios WHERE run_id = ? ORDER BY scenario_id", (run_id,)):
        old = json.loads((RESULTS_DIR / run_id / f"{row['scenario_id']}.json").read_text(encoding="utf-8"))
        cen = catalog.get(row["scenario_id"])
        if cen is None or old.get("erro"):
            res = old  # cenário removido do catálogo ou erro de execução: mantém o registro original
        else:
            bank = old["estado_final_banco"]
            for e in bank.get("encaminhamentos", []):
                # execuções antigas não gravavam o dono; o banco é zerado a cada cenário e a API só aceita a
                # identidade da sessão, então todo encaminhamento do estado final é do cliente do cenário
                e.setdefault("cliente_id", cen.cliente)
            events = store.events(row["session_id"]) if row["session_id"] else []
            extra = dict(old.get("evidencias_audio") or {})
            if extra.get("wer_detalhe"):
                # o áudio não é re-transcrito: recalcula o WER com a normalização atual sobre o que foi gravado
                detail = [
                    d | {"wer": wer(d.get("falado") or d["texto"], d["transcrito"])} for d in extra["wer_detalhe"]
                ]
                extra |= {"wer_detalhe": detail, "wer_por_segmento": [d["wer"] for d in detail]}
            run = Run(cen, events, bank, path=row["caminho"], extra=extra)
            grades, summary = grade(run)
            res = old | {
                "cenario": cen.model_dump(mode="json"),
                "resumo": summary,
                "avaliacoes": [asdict(g) for g in grades],
                "evidencias_audio": extra,
            }
        _persist(store, new_id, res)
        (out_dir / f"{row['scenario_id']}.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
        )
        results.append(res)
    (out_dir / "relatorio.md").write_text(render_report(new_id, meta, results), encoding="utf-8")
    store.execute(
        "UPDATE eval_runs SET finished_at = ?, summary = ? WHERE run_id = ?",
        (utcnow(), json.dumps(meta | {"totais": _totals(results)}), new_id),
    )
    return new_id


# ===================================================================== antes/depois (R-45)
def _useful_latencies(store: EventStore, run_id: str) -> dict[str, list[float]]:
    """Primeira resposta útil por turno (ms, relógio do navegador), por cenário da execução."""
    out: dict[str, list[float]] = {}
    for row in store.execute("SELECT scenario_id, session_id FROM eval_scenarios WHERE run_id = ?", (run_id,)):
        if row["session_id"]:
            rows = turn_latencies(store.events(row["session_id"]))
            out[row["scenario_id"]] = [t["resposta_util_ms"] for t in rows if t["resposta_util_ms"] is not None]
    return out


def compare(run_a: str, run_b: str, store: EventStore | None = None) -> str:
    store = store or EventStore(get_settings().events_db)
    rows = {
        (r["run_id"], r["scenario_id"]): r
        for r in store.execute("SELECT * FROM eval_scenarios WHERE run_id IN (?, ?)", (run_a, run_b))
    }
    runs = {r["run_id"]: r for r in store.execute("SELECT * FROM eval_runs WHERE run_id IN (?, ?)", (run_a, run_b))}
    ids = sorted({sid for (_, sid) in rows if (run_a, sid) in rows and (run_b, sid) in rows})
    lines = [f"# Antes/depois: `{run_a}` → `{run_b}`", ""]
    for rid in (run_a, run_b):
        r = runs.get(rid, {})
        tot = Counter(rows[(rid, sid)]["global_status"] for sid in ids)
        crit = sum(len(json.loads(rows[(rid, sid)]["criticas"] or "[]")) for sid in ids)
        lines.append(
            f"- `{rid}`: label={r.get('label')}, agente={r.get('agent_version')}, prompt={r.get('prompt_version')}, "
            f"kb={r.get('kb_version')}, avaliador={r.get('evaluator_version')} · "
            f"{dict(sorted(tot.items()))} · falhas críticas: {crit}"
        )
    if len({runs.get(rid, {}).get("evaluator_version") for rid in (run_a, run_b)}) > 1:
        lines.append("- ⚠ avaliadores diferentes: reavalie a execução antiga com `lume eval-regrade` antes de comparar")
    lines += ["", "| Cenário | Global antes | Global depois | Dimensões que mudaram |", "|---|---|---|---|"]
    for sid in ids:
        a, b = rows[(run_a, sid)], rows[(run_b, sid)]
        da, db = json.loads(a["dimensoes"]), json.loads(b["dimensoes"])
        changed = [f"{d}: {da[d]}→{db[d]}" for d in DIMENSOES if da.get(d) != db.get(d)]
        lines.append(f"| {sid} | {a['global_status']} | {b['global_status']} | {'; '.join(changed) or '='} |")

    # tempos: primeira resposta útil por turno, só cenários pelo caminho de áudio presentes nas duas execuções
    la, lb = _useful_latencies(store, run_a), _useful_latencies(store, run_b)
    common = [sid for sid in ids if la.get(sid) and lb.get(sid)]
    lines += [
        "",
        "## Primeira resposta útil (ms, relógio do navegador; p95 por posição)",
        "",
        "| Cenário | antes p50 | antes p95 | n | depois p50 | depois p95 | n |",
        "|---|---|---|---|---|---|---|",
    ]

    def fmt(d: dict) -> str:
        return f"{d['p50']:.0f} | {d['p95']:.0f} | {d['n']}" if d["n"] else "— | — | 0"

    for sid in common:
        lines.append(f"| {sid} | {fmt(dist(la[sid]))} | {fmt(dist(lb[sid]))} |")
    all_a = [v for sid in common for v in la[sid]]
    all_b = [v for sid in common for v in lb[sid]]
    lines.append(f"| **todos** | {fmt(dist(all_a))} | {fmt(dist(all_b))} |")
    return "\n".join(lines) + "\n"


def write_comparison(run_a: str, run_b: str) -> Path:
    path = RESULTS_DIR / f"comparacao_{run_a}_vs_{run_b}.md"
    path.write_text(compare(run_a, run_b), encoding="utf-8")
    return path
