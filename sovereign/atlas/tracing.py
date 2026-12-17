"""Trace capture: build traces/spans during a request and persist them.

Privacy is applied here, at write time, so nothing sensitive reaches disk:

* ``SOVEREIGN_CAPTURE_CONTENT=false``  stores metadata only (no prompts/responses)
* ``SOVEREIGN_REDACT_PII=true``        (default) masks PII in stored content
"""

from __future__ import annotations

import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any, Iterator

from ..config import settings
from ..context import RequestContext
from ..control import guardrails
from ..db import session_scope
from ..models import Span, Trace, new_id, utcnow
from .exporters import export_trace


class TraceBuilder:
    """Collects timing and spans for one request."""

    def __init__(self, ctx: RequestContext) -> None:
        self.ctx = ctx
        self.created_at = utcnow()
        self._t0 = time.perf_counter()
        self.spans: list[dict[str, Any]] = []

    def elapsed_ms(self) -> float:
        return round((time.perf_counter() - self._t0) * 1000, 2)

    @contextmanager
    def span(self, name: str, kind: str = "internal", **attributes: Any) -> Iterator[dict[str, Any]]:
        start_wall = utcnow()
        t0 = time.perf_counter()
        attrs: dict[str, Any] = dict(attributes)
        status = "ok"
        try:
            yield attrs
        except Exception as exc:
            status = "error"
            attrs["error"] = str(exc)[:500]
            raise
        finally:
            self.spans.append(
                {
                    "id": new_id(),
                    "name": name,
                    "kind": kind,
                    "start_time": start_wall,
                    "duration_ms": round((time.perf_counter() - t0) * 1000, 2),
                    "status": attrs.pop("_status", status),
                    "attributes": attrs,
                }
            )

    def add_span(self, name: str, kind: str, duration_ms: float = 0.0, status: str = "ok", **attributes: Any) -> None:
        self.spans.append(
            {
                "id": new_id(),
                "name": name,
                "kind": kind,
                "start_time": utcnow(),
                "duration_ms": duration_ms,
                "status": status,
                "attributes": attributes,
            }
        )


def _scrub_text(text: str | None) -> str | None:
    if text is None:
        return None
    if settings.redact_pii_in_traces:
        text, _ = guardrails.redact(text)
    return text


def _scrub_messages(messages: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if not settings.capture_content:
        return []
    scrubbed = []
    for message in messages or []:
        msg = dict(message)
        content = msg.get("content")
        if isinstance(content, str):
            msg["content"] = _scrub_text(content)
        elif isinstance(content, list):
            msg["content"] = [
                {**p, "text": _scrub_text(str(p.get("text", "")))} if isinstance(p, dict) and p.get("type") == "text" else p
                for p in content
            ]
        scrubbed.append(msg)
    return scrubbed


def save_trace(
    ctx: RequestContext,
    *,
    created_at: datetime | None = None,
    spans: list[dict[str, Any]] | None = None,
    **fields: Any,
) -> dict[str, Any]:
    """Persist a trace (+ spans) and return the summary used by the live feed."""
    record: dict[str, Any] = {
        "id": ctx.trace_id,
        "created_at": created_at or utcnow(),
        "path": ctx.path,
        "source": ctx.source,
        "session_id": ctx.session_id,
        "user_id": ctx.user_id,
        "team": ctx.team,
        "project": ctx.project,
        "agent": ctx.agent,
        "task": ctx.task,
        "requested_model": ctx.requested_model,
        "metadata_": ctx.metadata or {},
    }
    record.update(fields)
    record["input"] = _scrub_messages(record.get("input"))
    record["output"] = _scrub_text(record.get("output")) if settings.capture_content else None
    if not settings.capture_content:
        record["tool_calls"] = [{"name": t.get("name")} for t in record.get("tool_calls") or []]
    record["total_tokens"] = record.get("total_tokens") or (
        (record.get("prompt_tokens") or 0) + (record.get("completion_tokens") or 0)
    )

    with session_scope() as db:
        trace = Trace(**{k: v for k, v in record.items() if hasattr(Trace, k)})
        db.add(trace)
        for span in spans or []:
            db.add(
                Span(
                    id=span.get("id") or new_id(),
                    trace_id=ctx.trace_id,
                    parent_id=span.get("parent_id"),
                    name=span["name"][:128],
                    kind=span.get("kind", "internal"),
                    start_time=span.get("start_time") or record["created_at"],
                    duration_ms=span.get("duration_ms") or 0.0,
                    status=span.get("status", "ok"),
                    attributes=span.get("attributes") or {},
                )
            )

    export_trace(record, spans or [])
    return live_summary(record)


def live_summary(record: dict[str, Any]) -> dict[str, Any]:
    created = record.get("created_at")
    return {
        "type": "trace",
        "id": record.get("id"),
        "created_at": created.isoformat() if isinstance(created, datetime) else created,
        "path": record.get("path"),
        "source": record.get("source"),
        "user_id": record.get("user_id"),
        "team": record.get("team"),
        "project": record.get("project"),
        "agent": record.get("agent"),
        "session_id": record.get("session_id"),
        "model": record.get("model"),
        "status": record.get("status"),
        "latency_ms": record.get("latency_ms"),
        "cost_usd": record.get("cost_usd"),
        "total_tokens": record.get("total_tokens"),
        "policy_actions": [
            {"policy": a.get("policy"), "action": a.get("action"), "mode": a.get("mode")}
            for a in record.get("policy_actions") or []
        ],
    }


def purge_expired() -> int:
    """Delete traces older than the retention window. Returns rows removed."""
    if settings.retention_days <= 0:
        return 0
    cutoff = utcnow() - timedelta(days=settings.retention_days)
    with session_scope() as db:
        old = db.query(Trace).filter(Trace.created_at < cutoff)
        ids = [t.id for t in old.with_entities(Trace.id).limit(5000)]
        if not ids:
            return 0
        db.query(Span).filter(Span.trace_id.in_(ids)).delete(synchronize_session=False)
        db.query(Trace).filter(Trace.id.in_(ids)).delete(synchronize_session=False)
        return len(ids)
