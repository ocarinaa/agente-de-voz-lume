"""Observabilidade no app web (R-37…R-41): API somente leitura sobre os eventos persistidos e gravação da
curadoria humana (R-40).

Regras:
- Todo número vem de `metrics.py` e do SQLite, a mesma fonte do relatório dos evals. Nada é fixo no código.
- Uma origem por vez (ao vivo, replay, simulação ou eval): as populações nunca se misturam.
- Ausente é ausente: sem amostra o valor sai `null` e a tela mostra "—", nunca zero.
- Prevenção (controles antes do áudio) e detecção posterior (avaliadores) aparecem separadas.
- A revisão humana é gravada em `human_reviews` e nunca altera a avaliação automática.
- Acesso: o app escuta só em 127.0.0.1. Com DASHBOARD_PASSWORD no .env, pede senha (HTTP Basic).
"""

from __future__ import annotations

import base64
import hmac
import json
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator

from lume.agent.state import CLIENT_NAMES
from lume.config import get_settings
from lume.evals.graders import FIRST_USEFUL_TARGET_MS, INTERRUPTION_TARGET_MS
from lume.evals.schema import DIMENSOES
from lume.observability import consumo as consumo_mod
from lume.observability.acoes import COM_EFEITO, acoes_da_sessao, conferir_sessao, contagem, estado_final
from lume.observability.metrics import (
    CONFIRMATION_INTERVENTIONS,
    TOOL_GROUP,
    Filtro,
    compute,
    effort,
    load_events,
    load_sessions,
    quality,
    segment_kinds,
    turn_latencies,
)
from lume.observability.store import EventStore, mask_text, utcnow

ORIGENS = {"live": "Ao vivo", "replay": "Replay", "simulation": "Simulação", "eval": "Eval (cenários)"}
PERIODOS = {"24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30), "tudo": None}
JORNADAS = {"A": "Fatura", "B": "Bloqueio", "C": "Dúvidas", "encaminhamento": "Encaminhamento"}
STATUSES = ["aprovado", "reprovado", "nao_aplicavel", "nao_observado"]
# Etapas dos guardrails da aplicação. Todas atuam ANTES de o áudio tocar (prevenção).
PREVENCAO = {
    "pre_llm": "Antes do modelo",
    "pre_ferramenta": "Antes da ferramenta",
    "pos_ferramenta": "Resultado da ferramenta",
    "pre_tts": "Antes do áudio",
}
META_HUMANA = 6  # o enunciado pede escutar e revisar seis conversas


def require_password(request: Request) -> None:
    """Com DASHBOARD_PASSWORD, exige a senha (HTTP Basic; o navegador pede e guarda para a sessão)."""
    expected = get_settings().dashboard_password
    if not expected:
        return
    typed = ""
    header = request.headers.get("authorization", "")
    if header.lower().startswith("basic "):
        try:
            typed = base64.b64decode(header[6:]).decode("utf-8").partition(":")[2]
        except ValueError:
            typed = ""
    if not hmac.compare_digest(typed.encode(), expected.encode()):
        raise HTTPException(401, "senha do painel", headers={"WWW-Authenticate": 'Basic realm="Lume"'})


router = APIRouter(prefix="/api/obs", dependencies=[Depends(require_password)])


@lru_cache
def _store() -> EventStore:
    return EventStore(get_settings().events_db)


# ===================================================================== filtros
def _origem_padrao(store: EventStore) -> str | None:
    rows = store.execute("SELECT origin FROM sessions ORDER BY started_at DESC LIMIT 1")
    return rows[0]["origin"] if rows else None


def _filtro(origem: str | None, periodo: str, jornada: str, versao: str) -> Filtro:
    span = PERIODOS.get(periodo)
    since = (datetime.now(UTC) - span).isoformat(timespec="milliseconds") if span else None
    return Filtro(origens=[origem or "(nenhuma)"], desde=since, jornada=jornada or None, versao=versao or None)


@router.get("/filtros")
def filtros() -> dict:
    store = _store()
    origins = store.execute("SELECT origin, COUNT(*) AS n FROM sessions GROUP BY origin ORDER BY origin")
    versions = store.execute("SELECT DISTINCT agent_version FROM sessions WHERE agent_version IS NOT NULL ORDER BY 1")
    runs = store.execute(
        "SELECT run_id, label, started_at, agent_version, evaluator_version FROM eval_runs ORDER BY started_at DESC"
    )
    return {
        "origens": [
            {"id": r["origin"], "rotulo": ORIGENS.get(r["origin"], r["origin"]), "sessoes": r["n"]} for r in origins
        ],
        "origem_padrao": _origem_padrao(store),
        "periodos": list(PERIODOS),
        "jornadas": [{"id": k, "rotulo": v} for k, v in JORNADAS.items()],
        "versoes": [r["agent_version"] for r in versions],
        "execucoes": runs,
        "metas_ms": {"primeira_resposta_util_p95": FIRST_USEFUL_TARGET_MS, "interrupcao_p95": INTERRUPTION_TARGET_MS},
    }


# ===================================================================== apoio
def _latest_evals(store: EventStore, session_ids: list[str]) -> dict[str, dict]:
    """Avaliação automática mais recente de cada conversa (uma reavaliação substitui a anterior na visão geral)."""
    out: dict[str, dict] = {}
    for i in range(0, len(session_ids), 500):
        chunk = session_ids[i : i + 500]
        rows = store.execute(
            "SELECT s.*, r.started_at AS run_started, r.evaluator_version FROM eval_scenarios s"
            f" JOIN eval_runs r USING (run_id) WHERE s.session_id IN ({','.join('?' * len(chunk))})",
            tuple(chunk),
        )
        for r in rows:
            if r["session_id"] not in out or r["run_started"] > out[r["session_id"]]["run_started"]:
                out[r["session_id"]] = r
    return out


def _volume(sessions: list[dict], periodo: str, tz_min: int) -> dict:
    """Atendimentos por hora (24 h) ou por dia, no fuso do navegador. Hora sem atendimento = 0 (contagem real)."""
    hourly = periodo == "24h"
    step = timedelta(hours=1) if hourly else timedelta(days=1)
    offset = timedelta(minutes=-tz_min)  # getTimezoneOffset() do navegador: minutos de UTC até o local

    def bucket(ts: datetime) -> datetime:
        local = ts + offset
        return (
            local.replace(minute=0, second=0, microsecond=0)
            if hourly
            else local.replace(hour=0, minute=0, second=0, microsecond=0)
        )

    counts = Counter(bucket(datetime.fromisoformat(s["started_at"])) for s in sessions)
    now = bucket(datetime.now(UTC))
    span = PERIODOS[periodo]
    # janela fixa (24 h, 7 d, 30 d) ou, em "tudo", do primeiro atendimento até agora
    first = bucket(datetime.now(UTC) - span) + step if span else min(counts, default=now)
    serie, t = [], first
    while t <= now:
        serie.append({"inicio": t.replace(tzinfo=None).isoformat(timespec="minutes"), "atendimentos": counts.get(t, 0)})
        t += step
    return {"granularidade": "hora" if hourly else "dia", "serie": serie}


def _tool_totals(events: dict[str, list[dict]]) -> dict:
    groups: Counter = Counter()
    for evs in events.values():
        for e in evs:
            if e["type"] == "tool_call" and e["payload"].get("duration_ms") is not None:
                groups[TOOL_GROUP.get(e["payload"].get("outcome"), "erro")] += 1
    total = sum(groups.values())
    return {
        "chamadas": total,
        "por_desfecho": {g: groups.get(g, 0) for g in ("sucesso", "erro", "timeout", "desconhecido")},
        "taxa_sucesso": round(groups["sucesso"] / total, 3) if total else None,
    }


def _guardrails(events: dict[str, list[dict]]) -> dict:
    """Intervenções da aplicação, por etapa (todas antes do áudio) e por regra."""
    by_stage: Counter = Counter()
    by_rule: Counter = Counter()
    for evs in events.values():
        for e in evs:
            p = e["payload"]
            if e["type"] == "guardrail":
                by_stage[p.get("stage")] += 1
                by_rule[f"{p.get('stage')}:{p.get('rule')}"] += 1
            elif e["type"] == "confirmation_gate" and p.get("outcome") in CONFIRMATION_INTERVENTIONS:
                by_stage["pre_ferramenta"] += 1
                by_rule[f"pre_ferramenta:confirmacao_{p['outcome']}"] += 1
    return {
        "total": sum(by_stage.values()),
        "por_etapa": [{"etapa": k, "rotulo": v, "intervencoes": by_stage.get(k, 0)} for k, v in PREVENCAO.items()],
        "por_regra": [{"regra": k, "intervencoes": v} for k, v in by_rule.most_common()],
    }


def _recording(evs: list[dict]) -> dict | None:
    """Último registro da gravação da sessão: o arquivo salvo (talvez com trechos sensíveis silenciados) ou None
    se o último evento foi o descarte (R-21)."""
    last = next((e for e in reversed(evs) if e["type"] in ("recording_saved", "recording_discarded")), None)
    return last["payload"] if last and last["type"] == "recording_saved" else None


def _session_row(s: dict, evs: list[dict], ev: dict | None) -> dict:
    rec = (_recording(evs) or {}).get("arquivo")
    duration = None
    if s.get("ended_at"):  # mesmo relógio (servidor) nas duas pontas
        duration = round(
            (datetime.fromisoformat(s["ended_at"]) - datetime.fromisoformat(s["started_at"])).total_seconds(), 1
        )
    return {
        "session_id": s["session_id"],
        "inicio": s["started_at"],
        "origem": s["origin"],
        "canal": s["channel"],
        "cenario": s.get("scenario_id"),
        "jornadas": s["journeys"],
        "resultado": s["resolution"] if s.get("ended_at") else "em_andamento",
        "duracao_s": duration,
        "turnos": effort(evs)["turnos"],
        "avaliacao": ev["global_status"] if ev else None,
        "critica": bool(ev and json.loads(ev["criticas"] or "[]")),
        "gravacao": f"/api/obs/audio/{rec}" if rec else None,
        "versao": s.get("agent_version"),
    }


def _slice(origem: str | None, periodo: str, jornada: str, versao: str) -> tuple[str | None, Filtro, list, dict]:
    store = _store()
    origem = origem or _origem_padrao(store)
    f = _filtro(origem, periodo, jornada, versao)
    sessions = load_sessions(store, f)
    return origem, f, sessions, load_events(store, [s["session_id"] for s in sessions])


def _echo(origem: str | None, periodo: str, jornada: str, versao: str) -> dict:
    return {
        "origem": origem,
        "origem_rotulo": ORIGENS.get(origem or "", origem),
        "periodo": periodo,
        "jornada": jornada or None,
        "versao": versao or None,
    }


# ===================================================================== A. visão geral (operação)
@router.get("/visao-geral")
def visao_geral(origem: str | None = None, periodo: str = "7d", jornada: str = "", versao: str = "", tz: int = 0):
    origem, f, sessions, events = _slice(origem, periodo, jornada, versao)
    store = _store()
    ind = compute(store, f).get(origem or "")
    evals = _latest_evals(store, [s["session_id"] for s in sessions])
    graded = list(evals.values())
    approved = sum(1 for r in graded if r["global_status"] == "aprovado")
    recent = sorted(sessions, key=lambda s: s["started_at"], reverse=True)[:8]
    return {
        "filtro": _echo(origem, periodo, jornada, versao),
        "indicadores": ind,
        "volume": _volume(sessions, periodo if periodo in PERIODOS else "tudo", tz),
        "qualidade": {
            "avaliadas": len(graded),
            "aprovadas": approved,
            "taxa_aprovacao": round(approved / len(graded), 3) if graded else None,
            "falhas_criticas": sum(len(json.loads(r["criticas"] or "[]")) for r in graded),
        },
        "guardrails": _guardrails(events),
        "ferramentas": _tool_totals(events),
        "conversas": [_session_row(s, events.get(s["session_id"], []), evals.get(s["session_id"])) for s in recent],
    }


# ===================================================================== performance
@router.get("/performance")
def performance(origem: str | None = None, periodo: str = "7d", jornada: str = "", versao: str = ""):
    origem, f, sessions, events = _slice(origem, periodo, jornada, versao)
    ind = compute(_store(), f).get(origem or "")
    turns, barge = [], []
    for s in sessions:
        evs = events.get(s["session_id"], [])
        for row in turn_latencies(evs):
            turns.append(row | {"session_id": s["session_id"], "cenario": s.get("scenario_id")})
        for e in evs:
            if e["type"] == "client_barge_in" and e["payload"].get("stop_latency_ms") is not None:
                barge.append(
                    {
                        "session_id": s["session_id"],
                        "cenario": s.get("scenario_id"),
                        "turn_id": e["turn_id"],
                        "parada_ms": e["payload"]["stop_latency_ms"],
                    }
                )
    return {
        "filtro": _echo(origem, periodo, jornada, versao),
        "indicadores": ind,
        "turnos": turns,
        "interrupcoes": barge,
        "consumo": consumo_mod.resumo(sessions, events, consumo_mod.Precos.de(get_settings())),
        "metas_ms": {"primeira_resposta_util_p95": FIRST_USEFUL_TARGET_MS, "interrupcao_p95": INTERRUPTION_TARGET_MS},
    }


# ===================================================================== B. qualidade e segurança
@router.get("/qualidade")
def qualidade(run_id: str | None = None):
    store = _store()
    runs = store.execute("SELECT * FROM eval_runs ORDER BY started_at DESC")
    if not runs:
        return {"execucao": None, "execucoes": []}
    run = next((r for r in runs if r["run_id"] == run_id), runs[0])
    rid = run["run_id"]
    qa = quality(store, rid)
    scen = store.execute("SELECT * FROM eval_scenarios WHERE run_id = ? ORDER BY scenario_id", (rid,))
    res = store.execute("SELECT * FROM eval_results WHERE run_id = ?", (rid,))
    for r in res:
        r["informativo"] = bool(json.loads(r["evidence"] or "{}").get("informativo"))

    def reasons(sid: str) -> list[str]:
        return [
            f"{r['grader']}: {r['reason']}"
            for r in res
            if r["scenario_id"] == sid and r["status"] == "reprovado" and not r["informativo"]
        ]

    rank = {"reprovado": 1, "erro": 1, "nao_observado": 2}
    queue = sorted(
        (s for s in scen if s["global_status"] != "aprovado" or json.loads(s["criticas"])),
        key=lambda s: (0 if json.loads(s["criticas"]) else rank.get(s["global_status"], 3), s["scenario_id"]),
    )
    fails: dict[tuple[str, str], list[str]] = defaultdict(list)
    for r in res:
        if r["status"] == "reprovado" and not r["informativo"]:
            fails[(r["dimension"], r["grader"])].append(r["scenario_id"])
    sessions = [s["session_id"] for s in scen if s["session_id"]]
    events = load_events(store, sessions)
    reviewed = {
        r["session_id"]
        for r in store.execute("SELECT DISTINCT session_id FROM human_reviews WHERE naturalidade IS NOT NULL")
    }
    return {
        "execucao": {k: run[k] for k in ("run_id", "label", "started_at", "agent_version", "evaluator_version")},
        "execucoes": [{k: r[k] for k in ("run_id", "label", "started_at", "evaluator_version")} for r in runs],
        "resumo": qa,
        "dimensoes": [
            {"dimensao": d, **{s: qa["dimensoes"].get(d, {}).get(s, 0) for s in STATUSES}} for d in DIMENSOES
        ],
        "fila": [
            {
                "cenario": s["scenario_id"],
                "session_id": s["session_id"],
                "status": s["global_status"],
                "criticas": json.loads(s["criticas"]),
                "motivos": reasons(s["scenario_id"]) or ["indicadores não observados"],
            }
            for s in queue
        ],
        "motivos": [{"dimensao": d, "avaliador": g, "cenarios": sorted(c)} for (d, g), c in sorted(fails.items())],
        "alertas_tempo": [
            {
                "cenario": r["scenario_id"],
                "session_id": r["session_id"],
                "avaliador": r["grader"],
                "medicao": r["reason"],
            }
            for r in res
            if r["informativo"] and r["status"] == "reprovado"
        ],
        "prevencao": _guardrails(events),
        "deteccao_posterior": [
            {
                "cenario": r["scenario_id"],
                "session_id": r["session_id"],
                "avaliador": r["grader"],
                "motivo": r["reason"],
            }
            for r in res
            if r["critical"] and r["status"] == "reprovado"
        ],
        "revisao_humana": {
            "meta": META_HUMANA,
            "revisadas": len(reviewed),
            "nesta_execucao": len(set(sessions) & reviewed),
        },
    }


@router.get("/comparar")
def comparar(a: str, b: str) -> dict:
    from lume.evals.runner import compare  # import tardio: o runner puxa o Playwright

    return {"markdown": compare(a, b, _store())}


# ===================================================================== C. conversas e detalhe
@router.get("/conversas")
def conversas(
    origem: str | None = None,
    periodo: str = "7d",
    jornada: str = "",
    versao: str = "",
    status: str = "",
    limite: int = 100,
):
    origem, _, sessions, events = _slice(origem, periodo, jornada, versao)
    evals = _latest_evals(_store(), [s["session_id"] for s in sessions])
    rows = [
        _session_row(s, events.get(s["session_id"], []), evals.get(s["session_id"]))
        for s in sorted(sessions, key=lambda s: s["started_at"], reverse=True)
    ]
    if status == "critica":
        rows = [r for r in rows if r["critica"]]
    elif status:
        rows = [r for r in rows if r["avaliacao"] == status]
    return {"filtro": _echo(origem, periodo, jornada, versao), "total": len(rows), "conversas": rows[: max(1, limite)]}


def _turns(events: list[dict]) -> list[dict]:
    precos = consumo_mod.Precos.de(get_settings())
    kinds = segment_kinds(events)
    audio_by_seg = {e["payload"]["segment_id"]: e["payload"].get("audio_file") for e in events if e["type"] == "tts"}
    playback: dict[str, str] = {}
    for e in events:
        if e["type"] == "client_playback" and e["payload"].get("segment_id"):
            playback[e["payload"]["segment_id"]] = e["payload"].get("event")  # último estado do trecho no navegador
    lat = {t["turn_id"]: t for t in turn_latencies(events)}
    out = []
    for turn in dict.fromkeys(e["turn_id"] for e in events if e["turn_id"]):
        tevs = [e for e in events if e["turn_id"] == turn]
        spoken = any(x["type"] == "stt" for x in tevs)
        items: list[dict[str, Any]] = []
        routing, server = None, None
        for e in tevs:
            p, t = e["payload"], e["type"]
            if t == "routing":
                routing = {k: p.get(k) for k in ("intencao", "especialista", "confirmacao", "precisa_esclarecer")}
                routing["latencia_ms"] = p.get("latency_ms")
            elif t == "stt":
                items.append(
                    {
                        "tipo": "cliente",
                        "fonte": "voz",
                        "texto": p.get("text"),
                        "stt_ms": p.get("stt_ms"),
                        "baixa_confianca": p.get("low_confidence"),
                        "stt_original": p.get("stt_original"),  # antes da correção "dia N de <mês>"
                        "audio": f"/api/obs/audio/{p['audio_file']}" if p.get("audio_file") else None,
                        "ts": e["ts"],
                    }
                )
            elif t == "user_utterance" and not spoken:
                items.append({"tipo": "cliente", "fonte": "texto", "texto": p.get("text"), "ts": e["ts"]})
            elif t == "segment":
                sid = p["segment_id"]
                items.append(
                    {
                        "tipo": "agente",
                        "texto": p.get("text"),
                        "classe": kinds.get(sid, p.get("kind")),
                        "reproducao": playback.get(sid),
                        "audio": f"/api/obs/audio/{audio_by_seg[sid]}" if audio_by_seg.get(sid) else None,
                        "ts": e["ts"],
                    }
                )
            elif t == "tool_call":
                items.append(
                    {
                        "tipo": "ferramenta",
                        "ferramenta": p.get("tool"),
                        "argumentos": p.get("args", {}),
                        "desfecho": p.get("outcome"),
                        "duracao_ms": p.get("duration_ms"),
                        "ts": e["ts"],
                    }
                )
            elif t == "tool_result":  # resultado sanitizado que o modelo recebeu, junto da chamada
                call = next(
                    (i for i in reversed(items) if i["tipo"] == "ferramenta" and i["ferramenta"] == p.get("tool")),
                    None,
                )
                if call is not None and "resultado" not in call:
                    call["resultado"] = p.get("resultado")
            elif t == "kb_retrieval":
                items.append({"tipo": "fontes", "fontes": p.get("fontes", []), "bloqueados": p.get("bloqueados")})
            elif t == "guardrail":
                items.append(
                    {
                        "tipo": "guardrail",
                        "etapa": p.get("stage"),
                        "regra": p.get("rule"),
                        "acao": p.get("action"),
                        "detalhe": p.get("detail"),
                    }
                )
            elif t == "confirmation_gate":
                items.append({"tipo": "confirmacao", "desfecho": p.get("outcome"), "cartao": p.get("final")})
            elif t == "turn_end":
                server = {k: p.get(k) for k in ("router_ms", "first_segment_ms", "total_ms", "completed")}
        browser = lat.get(turn)
        out.append(
            {
                "turn_id": turn,
                "consumo": consumo_mod.da_sessao(tevs, precos),
                "roteamento": routing,
                "itens": items,
                "tempos": {
                    "navegador": browser
                    and {k: browser.get(k) for k in ("primeiro_audio_ms", "resposta_util_ms", "censura")},
                    "servidor": server,
                },
            }
        )
    return out


@router.get("/conversas/{session_id}")
def conversa(session_id: str) -> dict:
    store = _store()
    rows = store.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,))
    if not rows:
        raise HTTPException(404, "atendimento não encontrado")
    s = rows[0]
    s["journeys"] = json.loads(s["journeys"]) if s.get("journeys") else []
    events = load_events(store, [session_id]).get(session_id, [])
    rec = _recording(events)
    auto = store.execute(
        "SELECT s.run_id, s.global_status, s.criticas, s.dimensoes, r.label, r.evaluator_version, r.started_at"
        " FROM eval_scenarios s JOIN eval_runs r USING (run_id) WHERE s.session_id = ? ORDER BY r.started_at DESC",
        (session_id,),
    )
    results = store.execute(
        "SELECT run_id, dimension, grader, status, critical, reason, evidence FROM eval_results WHERE session_id = ?",
        (session_id,),
    )
    latest = auto[0]["run_id"] if auto else None
    return {
        "sessao": _session_row(s, events, auto[0] if auto else None)
        | {
            "cliente_id": s["cliente_id"],
            "fim": s.get("end_reason"),
            "run_id": s.get("run_id"),
            "versoes": {k: s.get(k) for k in ("agent_version", "prompt_version", "kb_version")},
        },
        "gravacao": {
            "url": f"/api/obs/audio/{rec['arquivo']}" if rec and rec.get("arquivo") else None,
            "descartada": rec is None and any(e["type"] == "recording_discarded" for e in events),
            "trechos_silenciados": (rec or {}).get("trechos_silenciados"),
        },
        "turnos": _turns(events),
        "consumo": consumo_mod.da_sessao(events, consumo_mod.Precos.de(get_settings()))
        | {"precos": consumo_mod.Precos.de(get_settings()).publico()},
        "avaliacao_automatica": {
            "execucoes": [
                {
                    "run_id": a["run_id"],
                    "rotulo": a["label"],
                    "avaliador": a["evaluator_version"],
                    "global": a["global_status"],
                    "criticas": json.loads(a["criticas"] or "[]"),
                    "dimensoes": json.loads(a["dimensoes"] or "{}"),
                }
                for a in auto
            ],
            "resultados": [
                {
                    "dimensao": r["dimension"],
                    "avaliador": r["grader"],
                    "status": r["status"],
                    "critica": bool(r["critical"]),
                    "informativo": bool(json.loads(r["evidence"] or "{}").get("informativo")),
                    "motivo": r["reason"],
                }
                for r in results
                if r["run_id"] == latest
            ],
        },
        "revisoes_humanas": _reviews(store, session_id, auto[0] if auto else None),
        "acoes": _acoes_conferidas(events),
        "estado_final_banco": estado_final(events),
        "linha_do_tempo": [
            {
                "id": e["id"],
                "ts": e["ts"],
                "relogio": e["source"],
                "t_cliente_ms": e["client_ts_ms"],
                "tipo": e["type"],
                "turn_id": e["turn_id"],
                "response_id": e["response_id"],
                "trace_id": e["trace_id"],
                "payload": e["payload"],
            }
            for e in events
        ],
    }


# ===================================================================== D. curadoria humana
def _reviews(store: EventStore, session_id: str, auto: dict | None) -> list[dict]:
    dims = (json.loads(auto["dimensoes"] or "{}") | {"global": auto["global_status"]}) if auto else {}
    out = []
    for r in store.execute("SELECT * FROM human_reviews WHERE session_id = ? ORDER BY reviewed_at", (session_id,)):
        automatic = dims.get(r["dimension"])
        out.append(r | {"automatico": automatic, "diverge": automatic is not None and automatic != r["verdict"]})
    return out


class Revisao(BaseModel):
    reviewer: str = Field(min_length=1, max_length=80)
    dimension: str
    verdict: Literal["aprovado", "reprovado", "nao_aplicavel", "nao_observado"]
    naturalidade: int = Field(ge=1, le=5)
    estabilidade_voz: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=2000)

    @field_validator("dimension")
    @classmethod
    def _dimension(cls, v: str) -> str:
        if v not in ("global", *DIMENSOES):
            raise ValueError("dimensão desconhecida")
        return v


@router.post("/conversas/{session_id}/revisoes")
def revisar(session_id: str, rev: Revisao) -> dict:
    """Grava a revisão humana. A avaliação automática não é tocada: as duas ficam lado a lado."""
    store = _store()
    if not store.execute("SELECT 1 FROM sessions WHERE session_id = ?", (session_id,)):
        raise HTTPException(404, "atendimento não encontrado")
    store.execute(
        "INSERT INTO human_reviews (session_id, reviewer, reviewed_at, verdict, dimension, naturalidade,"
        " estabilidade_voz, comment) VALUES (?,?,?,?,?,?,?,?)",
        (
            session_id,
            rev.reviewer.strip(),
            utcnow(),
            rev.verdict,
            rev.dimension,
            rev.naturalidade,
            rev.estabilidade_voz,
            mask_text(rev.comment.strip()),  # comentário também passa pela máscara de dados sensíveis
        ),
    )
    auto = store.execute(
        "SELECT s.global_status, s.dimensoes FROM eval_scenarios s JOIN eval_runs r USING (run_id)"
        " WHERE s.session_id = ? ORDER BY r.started_at DESC LIMIT 1",
        (session_id,),
    )
    return {"revisoes_humanas": _reviews(store, session_id, auto[0] if auto else None)}


@router.get("/curadoria")
def curadoria() -> dict:
    rows = _store().execute(
        "SELECT session_id, COUNT(*) AS n, MAX(reviewed_at) AS ultima FROM human_reviews"
        " WHERE naturalidade IS NOT NULL GROUP BY session_id ORDER BY ultima DESC"
    )
    return {"meta": META_HUMANA, "revisadas": len(rows), "conversas": rows}


# ===================================================================== E. banco simulado e ações do agente
def _banco_agora() -> dict | None:
    """Estado do banco simulado agora (o mesmo /__control/state que os evals leem) + falhas injetadas ativas."""
    try:
        with httpx.Client(base_url=get_settings().bank_api_url, timeout=3) as c:
            r = c.get("/__control/state")
            r.raise_for_status()
            estado = r.json()
            estado["falhas_ativas"] = c.get("/__control/faults").json().get("faults", [])
    except (httpx.HTTPError, ValueError):
        return None
    return estado


def _quem_fez(protocolos: set[str]) -> dict[str, dict]:
    """Atendimento cujo agente recebeu cada protocolo (procura nos resultados de ferramenta gravados)."""
    out: dict[str, dict] = {}
    for proto in protocolos:
        rows = _store().execute(
            "SELECT session_id, origin, ts FROM events WHERE type = 'tool_result'"
            " AND json_extract(payload, '$.resultado.protocolo') = ? ORDER BY id DESC LIMIT 1",
            (proto,),
        )
        if rows:
            out[proto] = {"session_id": rows[0]["session_id"], "origem": rows[0]["origin"], "ts": rows[0]["ts"]}
    return out


def _acoes_conferidas(events: list[dict], banco: dict | None = None) -> list[dict]:
    acoes = acoes_da_sessao(events)
    precisa_banco = estado_final(events) is None and any(
        a["tipo"] == "ferramenta" and a.get("ferramenta") in COM_EFEITO for a in acoes
    )
    if precisa_banco and banco is None:
        banco = _banco_agora()
    return conferir_sessao(acoes, events, banco)


@router.get("/banco")
def banco() -> dict:
    estado = _banco_agora()
    if estado is None:
        return {"disponivel": False, "url": get_settings().bank_api_url}
    autores = _quem_fez(
        {o["protocolo"] for o in estado["operacoes"]} | {e["protocolo"] for e in estado["encaminhamentos"]}
    )
    nome = lambda cid: CLIENT_NAMES.get(cid, cid)  # noqa: E731
    return {
        "disponivel": True,
        "lido_em": utcnow(),
        "cartoes": [
            {
                "cliente_id": c["cliente_id"],
                "cliente": nome(c["cliente_id"]),
                "produto": c["produto"],
                "final": c["final"],
                "status": c["status"],
                "status_inicial": c.get("status_inicial", "ativo"),
                "alterado": c["status"] != c.get("status_inicial", "ativo"),
            }
            for c in estado["cartoes"]
        ],
        "operacoes": [
            {k: o.get(k) for k in ("tipo", "final", "status", "protocolo", "motivo", "criada_em", "concluida_em")}
            | {"cliente": nome(o.get("cliente_id")), "feita_por": autores.get(o["protocolo"])}
            for o in estado["operacoes"]
        ],
        "operacoes_do_seed": [
            {k: o.get(k) for k in ("tipo", "final", "status", "protocolo", "criada_em")}
            | {"cliente": nome(o.get("cliente_id"))}
            for o in estado.get("operacoes_do_seed", [])
        ],
        "encaminhamentos": [
            {k: e.get(k) for k in ("protocolo", "motivo", "criado_em")}
            | {"cliente": nome(e.get("cliente_id")), "feito_por": autores.get(e["protocolo"])}
            for e in estado["encaminhamentos"]
        ],
        "falhas_ativas": estado.get("falhas_ativas", []),
    }


@router.post("/banco/zerar")
def zerar_banco() -> dict:
    """Volta o banco simulado ao seed (cartões, operações, encaminhamentos e falhas). Os eventos não mudam."""
    try:
        with httpx.Client(base_url=get_settings().bank_api_url, timeout=5) as c:
            c.post("/__control/reset").raise_for_status()
    except httpx.HTTPError as e:
        raise HTTPException(502, f"banco simulado indisponível: {type(e).__name__}") from e
    return banco()


TIPOS_ACAO = {"", "ferramentas", "efeito", "negadas"}


@router.get("/acoes")
def acoes(
    origem: str | None = None,
    periodo: str = "7d",
    jornada: str = "",
    versao: str = "",
    tipo: str = "",
    limite: int = 300,
) -> dict:
    """O que o agente fez em cada atendimento da população filtrada, conferido com o banco."""
    if tipo not in TIPOS_ACAO:
        raise HTTPException(422, "tipo desconhecido")
    origem, _, sessions, events = _slice(origem, periodo, jornada, versao)
    banco_agora = _banco_agora()
    linhas: list[dict] = []
    for s in sessions:
        evs = events.get(s["session_id"], [])
        for a in conferir_sessao(acoes_da_sessao(evs), evs, banco_agora):
            linhas.append(a | {"cliente": CLIENT_NAMES.get(s.get("cliente_id"), s.get("cliente_id"))})
    totais = contagem(linhas)
    if tipo == "ferramentas":
        linhas = [a for a in linhas if a["tipo"] == "ferramenta"]
    elif tipo == "efeito":
        linhas = [a for a in linhas if a["tipo"] == "ferramenta" and a.get("ferramenta") in COM_EFEITO]
    elif tipo == "negadas":
        linhas = [a for a in linhas if a["tipo"] == "guardrail" or (a["tipo"] == "ferramenta" and not a["permitida"])]
    linhas.sort(key=lambda a: (a["ts"], a["id"]), reverse=True)
    return {
        "filtro": _echo(origem, periodo, jornada, versao),
        "atendimentos": len(sessions),
        "totais": totais,
        "total": len(linhas),
        "acoes": linhas[: max(1, limite)],
        "banco_disponivel": banco_agora is not None,
    }


# ===================================================================== áudio
@router.get("/audio/{rel:path}")
def audio(rel: str) -> FileResponse:
    """Áudios gravados pela aplicação (fala do cliente, trechos do agente, gravação da sessão). Só dentro da pasta."""
    base = get_settings().audio_dir.resolve()
    path = (base / rel).resolve()
    # a gravação bruta com fala sensível ainda não silenciada nunca sai do servidor (R-21)
    if not path.is_relative_to(base) or not path.is_file() or path.name.endswith(".bruto.webm"):
        raise HTTPException(404, "áudio não encontrado")
    return FileResponse(path)
