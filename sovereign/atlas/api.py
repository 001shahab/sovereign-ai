"""Atlas API — live view, sessions, traces, usage and model performance."""

from __future__ import annotations

import asyncio
import json
from datetime import timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Trace
from ..security import require_admin
from . import analytics
from .live import broadcaster

router = APIRouter(prefix="/api/atlas", tags=["atlas"], dependencies=[Depends(require_admin)])


def _iso(dt) -> str | None:
    if dt is None:
        return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).isoformat()


def trace_row(t: Trace) -> dict[str, Any]:
    return {
        "id": t.id,
        "created_at": _iso(t.created_at),
        "path": t.path,
        "source": t.source,
        "operation": t.operation,
        "session_id": t.session_id,
        "user_id": t.user_id,
        "team": t.team,
        "project": t.project,
        "agent": t.agent,
        "task": t.task,
        "requested_model": t.requested_model,
        "model": t.model,
        "provider": t.provider,
        "status": t.status,
        "outcome": t.outcome,
        "prompt_tokens": t.prompt_tokens,
        "completion_tokens": t.completion_tokens,
        "total_tokens": t.total_tokens,
        "cost_usd": t.cost_usd,
        "latency_ms": t.latency_ms,
        "route_rule": t.route_rule,
        "policy_count": len(t.policy_actions or []),
        "tool_count": len(t.tool_calls or []),
    }


def trace_detail(t: Trace) -> dict[str, Any]:
    return {
        **trace_row(t),
        "error": t.error,
        "score": t.score,
        "ttft_ms": t.ttft_ms,
        "route_reason": t.route_reason,
        "input": t.input,
        "output": t.output,
        "tool_calls": t.tool_calls,
        "policy_actions": t.policy_actions,
        "metadata": t.metadata_,
        "spans": [
            {
                "id": s.id,
                "name": s.name,
                "kind": s.kind,
                "start_time": _iso(s.start_time),
                "duration_ms": s.duration_ms,
                "status": s.status,
                "attributes": s.attributes,
            }
            for s in t.spans
        ],
    }


@router.get("/overview")
def overview(range: str = "24h", db: Session = Depends(get_db)):
    return analytics.overview(db, range)


@router.get("/live")
async def live(request: Request):
    """Server-Sent Events stream of new traces as they are recorded."""

    async def events():
        yield "retry: 3000\n\n"
        subscription = broadcaster.subscribe()
        next_event = asyncio.ensure_future(subscription.__anext__())
        try:
            while not await request.is_disconnected():
                done, _ = await asyncio.wait({next_event}, timeout=15)
                if done:
                    yield f"data: {json.dumps(next_event.result(), default=str)}\n\n"
                    next_event = asyncio.ensure_future(subscription.__anext__())
                else:
                    yield ": keep-alive\n\n"
        finally:
            next_event.cancel()
            await subscription.aclose()

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.get("/sessions")
def sessions(range: str = "24h", active_only: bool = False, db: Session = Depends(get_db)):
    return analytics.sessions(db, range, active_only)


@router.get("/sessions/{session_id}")
def session_detail(session_id: str, db: Session = Depends(get_db)):
    traces = db.scalars(select(Trace).where(Trace.session_id == session_id).order_by(Trace.created_at)).all()
    if not traces:
        raise HTTPException(404, "Session not found")
    return {
        "session_id": session_id,
        "requests": len(traces),
        "cost_usd": round(sum(t.cost_usd or 0 for t in traces), 4),
        "tokens": sum(t.total_tokens or 0 for t in traces),
        "traces": [trace_row(t) for t in traces],
    }


@router.get("/agents")
def agents(range: str = "24h", db: Session = Depends(get_db)):
    return analytics.agents(db, range)


@router.get("/traces")
def traces(
    limit: int = 50,
    offset: int = 0,
    status: str | None = None,
    model: str | None = None,
    path: str | None = None,
    user: str | None = None,
    team: str | None = None,
    project: str | None = None,
    agent: str | None = None,
    q: str | None = None,
    db: Session = Depends(get_db),
):
    query = select(Trace)
    filters = {"status": status, "model": model, "path": path, "user_id": user, "team": team, "project": project, "agent": agent}
    for column, value in filters.items():
        if value:
            query = query.where(getattr(Trace, column) == value)
    if q:
        like = f"%{q}%"
        query = query.where(
            or_(Trace.id.like(like), Trace.output.ilike(like), Trace.user_id.ilike(like), Trace.session_id.ilike(like))
        )
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(Trace.created_at.desc()).offset(offset).limit(min(limit, 500))).all()
    return {"total": total, "items": [trace_row(t) for t in rows]}


@router.get("/traces/{trace_id}")
def trace(trace_id: str, db: Session = Depends(get_db)):
    t = db.get(Trace, trace_id)
    if t is None:
        raise HTTPException(404, "Trace not found")
    return trace_detail(t)


class Feedback(BaseModel):
    outcome: str  # positive | negative
    score: float | None = None


@router.post("/traces/{trace_id}/feedback")
def feedback(trace_id: str, body: Feedback, db: Session = Depends(get_db)):
    t = db.get(Trace, trace_id)
    if t is None:
        raise HTTPException(404, "Trace not found")
    if body.outcome not in {"positive", "negative"}:
        raise HTTPException(422, "outcome must be 'positive' or 'negative'")
    t.outcome = body.outcome
    t.score = body.score
    db.commit()
    return {"ok": True}


@router.get("/usage")
def usage(range: str = "7d", group_by: str = "team", db: Session = Depends(get_db)):
    return analytics.usage(db, range, group_by)


@router.get("/models")
def models(range: str = "7d", db: Session = Depends(get_db)):
    return analytics.model_performance(db, range)


@router.get("/filters")
def filters(db: Session = Depends(get_db)):
    """Distinct values for dashboard filter dropdowns."""

    def distinct(column):
        return sorted(v for (v,) in db.execute(select(column).distinct().limit(200)).all() if v)

    return {
        "models": distinct(Trace.model),
        "users": distinct(Trace.user_id),
        "teams": distinct(Trace.team),
        "projects": distinct(Trace.project),
        "agents": distinct(Trace.agent),
    }
