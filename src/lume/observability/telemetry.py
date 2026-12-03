"""OpenTelemetry com convenções semânticas GenAI + exportador para SQLite (R-33).

Um trace = um turno do cliente (da fala até a resposta). Spans filhos: stt, roteador (gen_ai),
especialista (gen_ai), cada ferramenta (execute_tool), guardrails, tts.
O exportador grava em `spans`; se OTEL_EXPORTER_OTLP_ENDPOINT existir, dá para somar um exportador OTLP.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult

from lume.observability.store import EventStore

_provider: TracerProvider | None = None


class SQLiteSpanExporter(SpanExporter):
    def __init__(self, store: EventStore) -> None:
        self.store = store

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        for s in spans:
            ctx = s.get_span_context()
            attrs = dict(s.attributes or {})
            self.store.add_span(
                {
                    "span_id": f"{ctx.span_id:016x}",
                    "trace_id": f"{ctx.trace_id:032x}",
                    "parent_id": f"{s.parent.span_id:016x}" if s.parent else None,
                    "name": s.name,
                    "start_ts": datetime.fromtimestamp(s.start_time / 1e9, UTC).isoformat(timespec="milliseconds"),
                    "end_ts": datetime.fromtimestamp(s.end_time / 1e9, UTC).isoformat(timespec="milliseconds"),
                    "duration_ms": (s.end_time - s.start_time) / 1e6,
                    "status": s.status.status_code.name,
                    "session_id": attrs.get("session.id"),
                    "attributes": attrs,
                }
            )
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:  # pragma: no cover
        pass


_exporter: SQLiteSpanExporter | None = None


def setup_tracing(store: EventStore, service_name: str = "lume-voz") -> TracerProvider:
    """Idempotente. O provedor OTel é global; o destino (store) pode ser trocado (ex.: um banco por teste)."""
    global _provider, _exporter
    if _provider is None:
        _exporter = SQLiteSpanExporter(store)
        _provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
        _provider.add_span_processor(SimpleSpanProcessor(_exporter))
        trace.set_tracer_provider(_provider)
    elif _exporter is not None:
        _exporter.store = store
    return _provider


def tracer() -> trace.Tracer:
    return trace.get_tracer("lume")


def current_ids() -> tuple[str | None, str | None]:
    ctx = trace.get_current_span().get_span_context()
    if not ctx.is_valid:
        return None, None
    return f"{ctx.trace_id:032x}", f"{ctx.span_id:016x}"
