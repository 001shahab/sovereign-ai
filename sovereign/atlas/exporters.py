"""Optional export of traces to an OpenTelemetry backend.

Set ``OTEL_EXPORTER_OTLP_ENDPOINT`` (and ``OTEL_EXPORTER_OTLP_HEADERS`` for
auth) to stream every trace, using the GenAI semantic conventions, to:

* **Langfuse v3**  ``http://<langfuse>/api/public/otel``
  (headers: ``Authorization=Basic <base64(pk:sk)>``)
* **OpenLIT**      ``http://<openlit>:4318``
* Jaeger, Grafana Tempo, Honeycomb, Datadog … any OTLP/HTTP collector.

Atlas (PostgreSQL) stays the source of truth; exporting is additive.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from ..config import settings

log = logging.getLogger("sovereign.export")

_tracer = None


def init_exporter() -> bool:
    global _tracer
    if not settings.otlp_endpoint:
        return False
    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:
        log.warning("OpenTelemetry packages missing; OTLP export disabled.")
        return False

    endpoint = settings.otlp_endpoint.rstrip("/")
    if not endpoint.endswith("/v1/traces"):
        endpoint += "/v1/traces"
    provider = TracerProvider(resource=Resource.create({"service.name": "sovereign-ai"}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
    trace.set_tracer_provider(provider)
    _tracer = trace.get_tracer("sovereign.atlas")
    log.info("OTLP trace export enabled → %s", endpoint)
    return True


def _ns(dt: datetime) -> int:
    return int(dt.timestamp() * 1e9)


def export_trace(record: dict[str, Any], spans: list[dict[str, Any]]) -> None:
    """Emit one OTel span per Sovereign trace (plus child spans)."""
    if _tracer is None:
        return
    try:
        start: datetime = record["created_at"]
        end_ns = _ns(start) + int((record.get("latency_ms") or 0) * 1e6)
        root = _tracer.start_span(f"{record.get('operation', 'chat')} {record.get('model') or ''}".strip(), start_time=_ns(start))
        attributes = {
            "gen_ai.system": record.get("provider") or "unknown",
            "gen_ai.request.model": record.get("requested_model") or "",
            "gen_ai.response.model": record.get("model") or "",
            "gen_ai.usage.input_tokens": record.get("prompt_tokens") or 0,
            "gen_ai.usage.output_tokens": record.get("completion_tokens") or 0,
            "gen_ai.usage.cost": record.get("cost_usd") or 0.0,
            "sovereign.trace_id": record.get("id") or "",
            "sovereign.path": record.get("path") or "",
            "sovereign.status": record.get("status") or "",
            "session.id": record.get("session_id") or "",
            "user.id": record.get("user_id") or "",
            "sovereign.team": record.get("team") or "",
            "sovereign.project": record.get("project") or "",
            "sovereign.agent": record.get("agent") or "",
        }
        for key, value in attributes.items():
            root.set_attribute(key, value)
        from opentelemetry import trace as otel_trace

        ctx = otel_trace.set_span_in_context(root)
        for span in spans:
            s_start = span.get("start_time") or start
            child = _tracer.start_span(span["name"], context=ctx, start_time=_ns(s_start))
            child.set_attribute("sovereign.kind", span.get("kind", "internal"))
            child.end(end_time=_ns(s_start) + int((span.get("duration_ms") or 0) * 1e6))
        root.end(end_time=end_ns)
    except Exception:  # export must never break the gateway
        log.debug("OTLP export failed", exc_info=True)
