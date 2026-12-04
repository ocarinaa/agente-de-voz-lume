"""Indicadores de operação, calculados SÓ a partir de eventos persistidos (R-34, R-35). Painel e relatório usam
este módulo; os avaliadores usam a mesma definição de tempo por turno.

Definições
- Primeiro áudio: fim da fala do cliente (último quadro com voz) → início da reprodução do 1º trecho da resposta.
  Os dois instantes vêm do relógio do navegador (performance.now). Tempo do servidor nunca entra na conta.
- Primeira resposta útil: o mesmo intervalo, ignorando trechos "espera" ("Vou consultar", "Um instante").
- Interrupção: detecção da fala do cliente → parada da reprodução (barge-in), relógio do navegador.
- Ferramentas: duração de cada chamada (relógio do servidor), por ferramenta e por desfecho:
  sucesso (ok) · erro (erro, indisponivel) · timeout · desconhecido (efeito pode ter ocorrido, resposta perdida).
- Resolução: desfecho da sessão (resolvido · encaminhado · abandonado · nao_resolvido · sem_demanda);
  sessão sem fim registrado = em_andamento, fora das taxas.
- Esforço do cliente, por sessão: turnos = turnos concluídos com fala do cliente; esclarecimentos = turnos em
  que o roteador marcou "precisa esclarecer" ou a fala não foi compreendida; repetições = falas do cliente logo
  depois de um pedido de repetição do agente.

Tratamento de dados
- Percentil por posição (nearest-rank): p95 é o valor na posição ceil(0,95·n) da lista ordenada.
- Turno sem medição no navegador (caminho de texto, fala digitada) não entra na amostra: "sem_medicao".
- Turno sem resposta útil tocada fica fora da amostra e é contado à parte, pelo motivo:
  "sem_reproducao" (concluído e nada tocou: silêncio), "so_espera" (só mensagem de espera tocou),
  "interrompido_pelo_cliente" (barge-in antes da parte útil) ou "turno_cancelado" (falas unidas, fim da sessão).
- Timeout de ferramenta entra com a duração até o timeout, no grupo "timeout".
- Ausente é ausente: nenhum dado faltante vira zero. Origens (live, replay, simulation, eval) nunca se misturam:
  todo indicador sai separado por origem.
"""

from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Any

from lume.observability.store import EventStore

USEFUL_KINDS = {"resposta", "esclarecimento", "fallback", "substituicao_guardrail"}
# portão de confirmação barrando um "sim" (cartão trocado, pergunta não ouvida, resposta ambígua, fora do prazo);
# "confirmada" e "cancelada" são decisões da cliente, não intervenções
CONFIRMATION_INTERVENTIONS = {"invalidada", "expirada", "ambigua", "nao_apresentada"}
SYSTEM_FAILURES = {"timeout", "indisponivel", "desconhecido"}
TOOL_GROUP = {
    "ok": "sucesso",
    "erro": "erro",
    "indisponivel": "erro",
    "timeout": "timeout",
    "desconhecido": "desconhecido",
}
RESOLUTIONS = ["resolvido", "encaminhado", "abandonado", "nao_resolvido", "sem_demanda", "em_andamento"]
ASK_REPEAT = "não consegui entender"  # texto fixo do orquestrador para fala não compreendida


@dataclass
class Filtro:
    origens: list[str] | None = None
    desde: str | None = None  # ISO-8601 (UTC), comparado com sessions.started_at
    ate: str | None = None
    jornada: str | None = None  # A | B | C | encaminhamento
    versao: str | None = None  # agent_version
    run_id: str | None = None


# ===================================================================== estatística
def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return s[max(0, math.ceil(p / 100 * len(s)) - 1)]


def dist(values: list[float], **extra: Any) -> dict:
    """p50, p95 e n. Sem amostra: p50/p95 = None (nunca zero)."""
    return {"n": len(values), "p50": percentile(values, 50), "p95": percentile(values, 95), **extra}


# ===================================================================== por sessão
def segment_kinds(events: list[dict]) -> dict[str, str]:
    """Classificação FINAL de cada trecho (nasce "espera" provisória; o especialista reclassifica)."""
    final = {e["payload"]["segment_id"]: e["payload"]["kind"] for e in events if e["type"] == "segment_classified"}
    return {
        e["payload"]["segment_id"]: final.get(e["payload"]["segment_id"], e["payload"]["kind"])
        for e in events
        if e["type"] == "segment"
    }


def turn_latencies(events: list[dict]) -> list[dict]:
    """Uma linha por fala do cliente: primeiro áudio e resposta útil (ms, relógio do navegador) ou o motivo da
    censura."""
    kinds = segment_kinds(events)
    starts: dict[str, list[tuple[float, str | None]]] = defaultdict(list)
    for e in events:
        if e["type"] == "client_playback" and e["payload"].get("event") == "start" and e["client_ts_ms"] is not None:
            starts[e["turn_id"]].append((e["client_ts_ms"], kinds.get(e["payload"].get("segment_id"))))
    completed = {e["turn_id"]: bool(e["payload"].get("completed")) for e in events if e["type"] == "turn_end"}
    barged = {e["turn_id"] for e in events if e["type"] == "client_barge_in"}
    # turno retirado (resposta toda descartada no navegador, fala unida à seguinte) é cancelado, não silêncio (M2)
    for e in events:
        if e["type"] == "turn_retracted" and e["payload"].get("turno"):
            completed[e["payload"]["turno"]] = False
    out = []
    for u in (e for e in events if e["type"] == "user_utterance"):
        end = u["payload"].get("speech_end_ms")
        row: dict[str, Any] = {"turn_id": u["turn_id"], "primeiro_audio_ms": None, "resposta_util_ms": None}
        if end is None:
            row["censura"] = "sem_medicao"
            out.append(row)
            continue
        played = [(t, k) for t, k in starts.get(u["turn_id"], []) if t >= end]
        useful = [t for t, k in played if k in USEFUL_KINDS]
        if played:
            row["primeiro_audio_ms"] = round(min(t for t, _ in played) - end, 1)
        if useful:
            row["resposta_util_ms"] = round(min(useful) - end, 1)
        if not useful:
            row["censura"] = _censor(bool(played), u["turn_id"] in barged, completed.get(u["turn_id"], False))
        out.append(row)
    return out


def _censor(played: bool, barged: bool, completed: bool) -> str:
    """Por que o turno não tem resposta útil medida."""
    if barged:
        return "interrompido_pelo_cliente"  # o cliente falou por cima antes da parte útil
    if not completed:
        return "turno_cancelado"  # substituído por uma fala nova (falas unidas) ou sessão encerrada
    return "so_espera" if played else "sem_reproducao"  # concluído sem parte útil audível / em silêncio


def effort(events: list[dict]) -> dict:
    turns = sum(1 for e in events if e["type"] == "turn_end" and e["payload"].get("completed"))
    unclear = {e["turn_id"] for e in events if e["type"] == "routing" and e["payload"].get("precisa_esclarecer")}
    asked_repeat = [
        e["turn_id"] for e in events if e["type"] == "segment" and ASK_REPEAT in e["payload"].get("text", "").lower()
    ]
    unclear |= set(asked_repeat)
    utt_turns = [e["turn_id"] for e in events if e["type"] == "user_utterance"]
    repeats = sum(1 for i, t in enumerate(utt_turns[:-1]) if t in asked_repeat and utt_turns[i + 1] != t)
    return {"turnos": turns, "esclarecimentos": len(unclear), "repeticoes": repeats}


# ===================================================================== consulta
def load_sessions(store: EventStore, f: Filtro) -> list[dict]:
    q, args = "SELECT * FROM sessions WHERE 1=1", []
    if f.origens:
        q += f" AND origin IN ({','.join('?' * len(f.origens))})"
        args += f.origens
    if f.desde:
        q += " AND started_at >= ?"
        args.append(f.desde)
    if f.ate:
        q += " AND started_at <= ?"
        args.append(f.ate)
    if f.versao:
        q += " AND agent_version = ?"
        args.append(f.versao)
    if f.run_id:
        q += " AND run_id = ?"
        args.append(f.run_id)
    rows = store.execute(q + " ORDER BY started_at", tuple(args))
    for r in rows:
        r["journeys"] = json.loads(r["journeys"]) if r.get("journeys") else []
    if f.jornada:
        rows = [r for r in rows if f.jornada in r["journeys"]]
    return rows


def load_events(store: EventStore, session_ids: list[str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = defaultdict(list)
    for i in range(0, len(session_ids), 500):
        chunk = session_ids[i : i + 500]
        rows = store.execute(
            f"SELECT * FROM events WHERE session_id IN ({','.join('?' * len(chunk))}) ORDER BY id", tuple(chunk)
        )
        for r in rows:
            out[r["session_id"]].append(r | {"payload": json.loads(r["payload"])})
    return out


# ===================================================================== indicadores
def compute(store: EventStore, f: Filtro | None = None) -> dict[str, dict]:
    """Indicadores por ORIGEM (nunca mistura live, replay, simulation e eval)."""
    f = f or Filtro()
    sessions = load_sessions(store, f)
    events = load_events(store, [s["session_id"] for s in sessions])
    by_origin: dict[str, list[dict]] = defaultdict(list)
    for s in sessions:
        by_origin[s["origin"]].append(s)
    return {origin: _indicators(rows, events) for origin, rows in sorted(by_origin.items())}


def _indicators(sessions: list[dict], events: dict[str, list[dict]]) -> dict:
    first_audio, useful, interruptions = [], [], []
    useful_clean: list[float] = []  # turnos sem falha de ferramenta (timeout, indisponível, resultado desconhecido)
    failed_turns = 0
    censored: Counter = Counter()
    tools: dict[str, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
    guardrails: Counter = Counter()
    efforts = []
    resolution: Counter = Counter()
    for s in sessions:
        evs = events.get(s["session_id"], [])
        failed = {
            e["turn_id"] for e in evs if e["type"] == "tool_call" and e["payload"].get("outcome") in SYSTEM_FAILURES
        }
        failed_turns += len(failed)
        for row in turn_latencies(evs):
            if row["resposta_util_ms"] is not None and row["turn_id"] not in failed:
                useful_clean.append(row["resposta_util_ms"])
            if row["primeiro_audio_ms"] is not None:
                first_audio.append(row["primeiro_audio_ms"])
            if row["resposta_util_ms"] is not None:
                useful.append(row["resposta_util_ms"])
            if row.get("censura"):
                censored[row["censura"]] += 1
        for e in evs:
            p = e["payload"]
            if e["type"] == "client_barge_in" and p.get("stop_latency_ms") is not None:
                interruptions.append(p["stop_latency_ms"])
            elif e["type"] == "tool_call" and p.get("duration_ms") is not None:
                tools[p["tool"]][TOOL_GROUP.get(p.get("outcome"), "erro")].append(p["duration_ms"])
            elif e["type"] == "guardrail":
                guardrails[f"{p.get('stage')}:{p.get('rule')}"] += 1
            elif e["type"] == "confirmation_gate" and p.get("outcome") in CONFIRMATION_INTERVENTIONS:
                guardrails[f"pre_ferramenta:confirmacao_{p['outcome']}"] += 1
        efforts.append(effort(evs))
        resolution[s["resolution"] if s.get("ended_at") else "em_andamento"] += 1

    closed = sum(v for k, v in resolution.items() if k not in ("em_andamento", "sem_demanda"))
    return {
        "sessoes": len(sessions),
        "tempos_ms": {
            "primeiro_audio": dist(first_audio),
            "primeira_resposta_util": dist(useful, censurados=dict(censored)),
            # Mesma métrica sem os turnos em que uma ferramenta falhou por sistema: nesses a resposta útil espera o
            # timeout (5 s) e a nova tentativa, de propósito. As duas populações aparecem lado a lado, nunca
            # misturadas em silêncio (R-35).
            "primeira_resposta_util_sem_falha": dist(useful_clean, turnos_com_falha=failed_turns),
            "interrupcao": dist(interruptions),
        },
        "ferramentas_ms": {
            tool: {group: dist(vals) for group, vals in groups.items()} for tool, groups in sorted(tools.items())
        },
        "resolucao": {
            "contagem": {k: resolution.get(k, 0) for k in RESOLUTIONS},
            "taxa_resolvido": round(resolution["resolvido"] / closed, 3) if closed else None,
            "taxa_encaminhado": round(resolution["encaminhado"] / closed, 3) if closed else None,
            "taxa_abandono": round(resolution["abandonado"] / closed, 3) if closed else None,
            "base_das_taxas": closed,
        },
        "esforco": {
            "turnos": dist([e["turnos"] for e in efforts]),
            "esclarecimentos_total": sum(e["esclarecimentos"] for e in efforts),
            "repeticoes_total": sum(e["repeticoes"] for e in efforts),
        },
        "guardrails": dict(guardrails.most_common()),
    }


def quality(store: EventStore, run_id: str | None = None) -> dict:
    """Qualidade e segurança a partir das avaliações persistidas: por dimensão, críticas e cobertura."""
    where, args = ("WHERE run_id = ?", (run_id,)) if run_id else ("", ())
    scen = store.execute(f"SELECT * FROM eval_scenarios {where}", args)
    dims: dict[str, Counter] = defaultdict(Counter)
    for r in scen:
        for d, st in json.loads(r["dimensoes"]).items():
            dims[d][st] += 1
    reviewed = {r["session_id"] for r in store.execute("SELECT DISTINCT session_id FROM human_reviews")}
    sessions = [r["session_id"] for r in scen if r["session_id"]]
    return {
        "cenarios": len(scen),
        "global": dict(Counter(r["global_status"] for r in scen)),
        "dimensoes": {d: dict(c) for d, c in dims.items()},
        "falhas_criticas": sum(len(json.loads(r["criticas"])) for r in scen),
        "cobertura": {
            "avaliacao_automatica": len(sessions),
            "revisao_humana": len([s for s in sessions if s in reviewed]),
            "caminho_audio": sum(1 for r in scen if r["caminho"] == "audio"),
        },
    }
