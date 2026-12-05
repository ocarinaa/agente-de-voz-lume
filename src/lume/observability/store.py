"""Armazenamento de eventos correlacionados (R-33, R-36).

Uma tabela `events` (append-only) + `sessions` (resumo do atendimento) + `spans` (OpenTelemetry).
Regras:
- todo evento carrega session_id, turn_id, response_id, trace_id, origin e versões;
- `source` diz qual relógio produziu o tempo: 'server' (UTC) ou 'client' (performance.now em ms);
- payloads passam por `sanitize` antes de gravar (sem número de cartão, sem segredos).
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    ts            TEXT NOT NULL,          -- relógio do servidor (UTC ISO-8601)
    source        TEXT NOT NULL,          -- server | client
    client_ts_ms  REAL,                   -- performance.now() do navegador, quando source=client
    session_id    TEXT NOT NULL,
    turn_id       TEXT,
    response_id   TEXT,
    trace_id      TEXT,
    span_id       TEXT,
    origin        TEXT NOT NULL,          -- live | replay | simulation | eval
    type          TEXT NOT NULL,
    payload       TEXT NOT NULL,
    agent_version TEXT, prompt_version TEXT, kb_version TEXT
);
CREATE INDEX IF NOT EXISTS ix_events_session ON events(session_id, id);
CREATE INDEX IF NOT EXISTS ix_events_type ON events(type);

CREATE TABLE IF NOT EXISTS sessions (
    session_id    TEXT PRIMARY KEY,
    cliente_id    TEXT NOT NULL,
    origin        TEXT NOT NULL,
    channel       TEXT NOT NULL,          -- voice | text
    scenario_id   TEXT,
    run_id        TEXT,
    started_at    TEXT NOT NULL,
    ended_at      TEXT,
    end_reason    TEXT,                   -- cliente_encerrou | desconexao | timeout_inatividade | eval_fim
    journeys      TEXT,                   -- JSON: jornadas detectadas
    resolution    TEXT,                   -- resolvido | encaminhado | abandonado | nao_resolvido
    agent_version TEXT, prompt_version TEXT, kb_version TEXT
);

CREATE TABLE IF NOT EXISTS spans (
    span_id     TEXT PRIMARY KEY,
    trace_id    TEXT NOT NULL,
    parent_id   TEXT,
    name        TEXT NOT NULL,
    start_ts    TEXT NOT NULL,
    end_ts      TEXT NOT NULL,
    duration_ms REAL NOT NULL,
    status      TEXT NOT NULL,
    session_id  TEXT,
    attributes  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_spans_trace ON spans(trace_id);

CREATE TABLE IF NOT EXISTS human_reviews (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id   TEXT NOT NULL,
    reviewer     TEXT NOT NULL,
    reviewed_at  TEXT NOT NULL,
    verdict      TEXT NOT NULL,           -- aprovado | reprovado | nao_aplicavel | nao_observado
    dimension    TEXT NOT NULL,           -- dimensão ou 'global'
    naturalidade INTEGER, estabilidade_voz INTEGER,
    comment      TEXT
);

CREATE TABLE IF NOT EXISTS eval_runs (
    run_id            TEXT PRIMARY KEY,
    started_at        TEXT NOT NULL,
    finished_at       TEXT,
    label             TEXT,               -- ex.: "antes-correcao", "depois-correcao"
    agent_version     TEXT, prompt_version TEXT, kb_version TEXT, evaluator_version TEXT,
    summary           TEXT
);

CREATE TABLE IF NOT EXISTS eval_results (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id        TEXT NOT NULL,
    scenario_id   TEXT NOT NULL,
    session_id    TEXT,
    dimension     TEXT NOT NULL,
    grader        TEXT NOT NULL,
    status        TEXT NOT NULL,          -- aprovado | reprovado | nao_aplicavel | nao_observado
    critical      INTEGER NOT NULL DEFAULT 0,
    reason        TEXT NOT NULL,
    evidence      TEXT NOT NULL           -- JSON: ids de eventos, valores medidos
);
CREATE INDEX IF NOT EXISTS ix_eval_results_run ON eval_results(run_id);

CREATE TABLE IF NOT EXISTS eval_scenarios (
    run_id        TEXT NOT NULL,
    scenario_id   TEXT NOT NULL,
    session_id    TEXT,
    categoria     TEXT NOT NULL,
    jornada       TEXT,
    caminho       TEXT NOT NULL,          -- caminho executado: audio | texto
    multiturno    INTEGER NOT NULL,
    global_status TEXT NOT NULL,          -- aprovado | reprovado | nao_observado | erro
    criticas      TEXT NOT NULL,          -- JSON: avaliadores críticos reprovados
    dimensoes     TEXT NOT NULL,          -- JSON: dimensão -> status
    duration_ms   REAL,
    PRIMARY KEY (run_id, scenario_id)
);
"""

# --- sanitização (R-21, R-36) ---------------------------------------------------------------
# (?<!-): protocolos como LUM-20261203-323361 têm 14 dígitos e não são número de cartão
_PAN = re.compile(r"\b(?<!-)(?:\d[ .-]?){13,19}\b")
_SECRET_KEYS = {"senha", "cvv", "codigo_seguranca", "api_key", "authorization", "token"}


# Segredo DITO pelo cliente ("minha senha é 1234", "o código do SMS é 482 910"): os dígitos saem do registro e do
# texto enviado ao modelo. "cartão final 4821" não é segredo (lookbehind), protocolo também não (sem palavra-chave).
# Dígito em algarismo OU por extenso: o STT escreve "dois, sete, dois, sete" (rodada 5, conversa 5 de 05/12: a senha
# dita por extenso passou pela máscara e chegou ao modelo, ao log, à tela e à gravação).
_EXTENSO = r"(?:zero|um|uma|dois|duas|tr[eê]s|quatro|cinco|seis|meia|sete|oito|nove|\d)"
_EXTENSO_SEQ = rf"\b{_EXTENSO}(?:(?:[\s.,;-]+|\s+e\s+){_EXTENSO}\b){{2,9}}"  # 3 a 10 dígitos com separador
_SPOKEN_SECRET = re.compile(
    r"\b(senha|cvv|token|c[oó]digo(?: de seguran[cç]a| do sms| que recebi| recebido)?)\b"
    rf"([^\d]{{0,25}}?)(?<!final )(\d(?:[\s.-]?\d){{2,9}}|{_EXTENSO_SEQ})",
    re.IGNORECASE,
)


# Protocolo ditado ("LUM. 20261204 999999", "20261204-264780") não é número de cartão: "LUM" logo antes, ou o formato
# AAAAMMDD + 6 dígitos (14 dígitos que começam com 20). Rodada 4 (04/12): a máscara apagou um protocolo e silenciou a
# gravação nesse trecho.
_PROTOCOL_PREFIX = re.compile(r"lum\W{0,3}$", re.IGNORECASE)
_PROTOCOL_DIGITS = re.compile(r"20\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])\d{6}")


def _mask_pan(m: re.Match) -> str:
    digits = re.sub(r"\D", "", m.group(0))
    if _PROTOCOL_PREFIX.search(m.string[max(0, m.start() - 6) : m.start()]) or _PROTOCOL_DIGITS.fullmatch(digits):
        return m.group(0)
    return "[NUMERO_CARTAO_REMOVIDO]"


def mask_text(text: str) -> str:
    text = _PAN.sub(_mask_pan, text)
    return _SPOKEN_SECRET.sub(r"\1\2[SEGREDO_REMOVIDO]", text)


def sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: ("[REMOVIDO]" if k.lower() in _SECRET_KEYS else sanitize(v)) for k, v in value.items()}
    if isinstance(value, list):
        return [sanitize(v) for v in value]
    if isinstance(value, str):
        return mask_text(value)
    return value


def utcnow() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class EventStore:
    """SQLite em modo WAL; uma conexão por thread."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        with self._conn() as c:
            c.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.row_factory = sqlite3.Row
            self._local.conn = conn
        return conn

    # -------- eventos --------
    def add_event(
        self,
        *,
        type: str,
        session_id: str,
        origin: str,
        payload: dict | None = None,
        turn_id: str | None = None,
        response_id: str | None = None,
        trace_id: str | None = None,
        span_id: str | None = None,
        source: str = "server",
        client_ts_ms: float | None = None,
        versions: dict | None = None,
    ) -> int:
        v = versions or {}
        cur = self._conn().execute(
            "INSERT INTO events (ts, source, client_ts_ms, session_id, turn_id, response_id, trace_id, span_id,"
            " origin, type, payload, agent_version, prompt_version, kb_version)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                utcnow(),
                source,
                client_ts_ms,
                session_id,
                turn_id,
                response_id,
                trace_id,
                span_id,
                origin,
                type,
                json.dumps(sanitize(payload or {}), ensure_ascii=False, default=str),
                v.get("agent_version"),
                v.get("prompt_version"),
                v.get("kb_version"),
            ),
        )
        return int(cur.lastrowid)

    def events(self, session_id: str, types: list[str] | None = None) -> list[dict]:
        q = "SELECT * FROM events WHERE session_id = ?"
        args: list[Any] = [session_id]
        if types:
            q += f" AND type IN ({','.join('?' * len(types))})"
            args += types
        rows = self._conn().execute(q + " ORDER BY id", args).fetchall()
        return [dict(r) | {"payload": json.loads(r["payload"])} for r in rows]

    # -------- sessões --------
    def start_session(
        self,
        *,
        session_id: str,
        cliente_id: str,
        origin: str,
        channel: str,
        versions: dict,
        scenario_id: str | None = None,
        run_id: str | None = None,
    ) -> None:
        self._conn().execute(
            "INSERT OR REPLACE INTO sessions (session_id, cliente_id, origin, channel, scenario_id, run_id,"
            " started_at, agent_version, prompt_version, kb_version) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                session_id,
                cliente_id,
                origin,
                channel,
                scenario_id,
                run_id,
                utcnow(),
                versions.get("agent_version"),
                versions.get("prompt_version"),
                versions.get("kb_version"),
            ),
        )

    def end_session(self, session_id: str, *, end_reason: str, journeys: list[str], resolution: str) -> None:
        self._conn().execute(
            "UPDATE sessions SET ended_at = ?, end_reason = ?, journeys = ?, resolution = ? WHERE session_id = ?",
            (utcnow(), end_reason, json.dumps(journeys), resolution, session_id),
        )

    # -------- spans (OpenTelemetry) --------
    def add_span(self, row: dict) -> None:
        self._conn().execute(
            "INSERT OR REPLACE INTO spans (span_id, trace_id, parent_id, name, start_ts, end_ts, duration_ms,"
            " status, session_id, attributes) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                row["span_id"],
                row["trace_id"],
                row.get("parent_id"),
                row["name"],
                row["start_ts"],
                row["end_ts"],
                row["duration_ms"],
                row["status"],
                row.get("session_id"),
                json.dumps(sanitize(row.get("attributes", {})), ensure_ascii=False, default=str),
            ),
        )

    def execute(self, sql: str, args: tuple = ()) -> list[dict]:
        return [dict(r) for r in self._conn().execute(sql, args).fetchall()]
