"""Aggregations behind the Atlas dashboards.

Queries are written to work on both PostgreSQL and SQLite. Percentiles and
time buckets are computed in Python over a bounded window, which is plenty for
an MVP; for very large volumes move them to SQL (`percentile_cont`,
`date_trunc`) or a TimescaleDB continuous aggregate.
"""

from __future__ import annotations

import statistics
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import AuditLog, EvalRun, Trace, utcnow

RANGES = {"1h": timedelta(hours=1), "24h": timedelta(hours=24), "7d": timedelta(days=7), "30d": timedelta(days=30)}
BUCKETS = {"1h": timedelta(minutes=5), "24h": timedelta(hours=1), "7d": timedelta(hours=6), "30d": timedelta(days=1)}
MAX_ROWS = 50_000


def since(range_key: str) -> datetime:
    return utcnow() - RANGES.get(range_key, RANGES["24h"])


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, round(pct / 100 * (len(ordered) - 1))))
    return round(ordered[index], 1)


def overview(db: Session, range_key: str) -> dict[str, Any]:
    start = since(range_key)
    rows = db.execute(
        select(
            Trace.created_at, Trace.status, Trace.cost_usd, Trace.total_tokens, Trace.latency_ms,
            Trace.path, Trace.outcome,
        )
        .where(Trace.created_at >= start)
        .order_by(Trace.created_at.desc())
        .limit(MAX_ROWS)
    ).all()

    bucket = BUCKETS.get(range_key, BUCKETS["24h"])
    now = utcnow()
    n_buckets = int(RANGES.get(range_key, RANGES["24h"]) / bucket)
    series = []
    first = now - bucket * n_buckets
    for i in range(n_buckets):
        series.append({"t": (first + bucket * (i + 1)).isoformat(), "requests": 0, "cost": 0.0, "errors": 0, "blocked": 0})

    latencies, cost, tokens = [], 0.0, 0
    status_counts = {"success": 0, "error": 0, "blocked": 0}
    paths = {"managed": 0, "observe": 0}
    feedback = {"positive": 0, "negative": 0}
    for created, status, c, t, lat, path, outcome in rows:
        created = _aware(created)
        cost += c or 0
        tokens += t or 0
        status_counts[status] = status_counts.get(status, 0) + 1
        paths[path] = paths.get(path, 0) + 1
        if outcome in feedback:
            feedback[outcome] += 1
        if status == "success":
            latencies.append(lat or 0)
        idx = int((created - first) / bucket)
        if 0 <= idx < n_buckets:
            point = series[idx]
            point["requests"] += 1
            point["cost"] += c or 0
            if status == "error":
                point["errors"] += 1
            if status == "blocked":
                point["blocked"] += 1
    for point in series:
        point["cost"] = round(point["cost"], 4)

    total = len(rows)
    active = active_summary(db)
    interventions = db.scalar(
        select(func.count(AuditLog.id)).where(AuditLog.event_type == "intervention", AuditLog.created_at >= start)
    ) or 0
    rated = feedback["positive"] + feedback["negative"]

    return {
        "range": range_key,
        "totals": {
            "requests": total,
            "cost_usd": round(cost, 4),
            "tokens": tokens,
            "avg_latency_ms": round(statistics.fmean(latencies), 1) if latencies else 0.0,
            "p95_latency_ms": percentile(latencies, 95),
            "error_rate": round(status_counts.get("error", 0) / total, 4) if total else 0.0,
            "blocked": status_counts.get("blocked", 0),
            "success_rate": round(status_counts.get("success", 0) / total, 4) if total else 0.0,
            "interventions": interventions,
            "satisfaction": round(feedback["positive"] / rated, 3) if rated else None,
            "active_sessions": active["sessions"],
            "active_agents": active["agents"],
            "active_users": active["users"],
        },
        "paths": paths,
        "status": status_counts,
        "series": series,
        "top_models": usage(db, range_key, "model")[:6],
    }


def active_summary(db: Session) -> dict[str, int]:
    start = utcnow() - timedelta(minutes=settings.active_window_minutes)
    row = db.execute(
        select(
            func.count(func.distinct(Trace.session_id)),
            func.count(func.distinct(Trace.agent)),
            func.count(func.distinct(Trace.user_id)),
        ).where(Trace.created_at >= start)
    ).one()
    return {"sessions": row[0] or 0, "agents": row[1] or 0, "users": row[2] or 0}


GROUP_COLUMNS = {
    "user": Trace.user_id,
    "team": Trace.team,
    "project": Trace.project,
    "model": Trace.model,
    "agent": Trace.agent,
    "provider": Trace.provider,
    "path": Trace.path,
}


def usage(db: Session, range_key: str, group_by: str) -> list[dict[str, Any]]:
    column = GROUP_COLUMNS.get(group_by, Trace.team)
    rows = db.execute(
        select(
            column.label("key"),
            func.count(Trace.id),
            func.coalesce(func.sum(Trace.cost_usd), 0.0),
            func.coalesce(func.sum(Trace.prompt_tokens), 0),
            func.coalesce(func.sum(Trace.completion_tokens), 0),
            func.coalesce(func.avg(Trace.latency_ms), 0.0),
            func.sum(case((Trace.status == "error", 1), else_=0)),
            func.sum(case((Trace.status == "blocked", 1), else_=0)),
        )
        .where(Trace.created_at >= since(range_key))
        .group_by(column)
        .order_by(func.sum(Trace.cost_usd).desc())
    ).all()
    total_cost = sum(r[2] for r in rows) or 1.0
    return [
        {
            "key": key or "(unattributed)",
            "requests": requests,
            "cost_usd": round(cost, 4),
            "share": round(cost / total_cost, 4),
            "prompt_tokens": int(pt),
            "completion_tokens": int(ct),
            "avg_latency_ms": round(lat, 1),
            "errors": int(errors or 0),
            "blocked": int(blocked or 0),
        }
        for key, requests, cost, pt, ct, lat, errors, blocked in rows
    ]


def model_performance(db: Session, range_key: str) -> list[dict[str, Any]]:
    rows = db.execute(
        select(Trace.model, Trace.status, Trace.latency_ms, Trace.cost_usd, Trace.total_tokens, Trace.ttft_ms, Trace.outcome)
        .where(Trace.created_at >= since(range_key), Trace.model.is_not(None))
        .limit(MAX_ROWS)
    ).all()
    stats: dict[str, dict[str, Any]] = {}
    for model, status, latency, cost, tokens, ttft, outcome in rows:
        s = stats.setdefault(model, {"lat": [], "ttft": [], "n": 0, "err": 0, "blocked": 0, "cost": 0.0, "tokens": 0, "pos": 0, "neg": 0})
        s["n"] += 1
        s["cost"] += cost or 0
        s["tokens"] += tokens or 0
        if status == "success":
            s["lat"].append(latency or 0)
            if ttft:
                s["ttft"].append(ttft)
        elif status == "error":
            s["err"] += 1
        else:
            s["blocked"] += 1
        if outcome == "positive":
            s["pos"] += 1
        elif outcome == "negative":
            s["neg"] += 1

    eval_scores = latest_eval_scores(db)
    result = []
    for model, s in stats.items():
        rated = s["pos"] + s["neg"]
        result.append(
            {
                "model": model,
                "requests": s["n"],
                "p50_latency_ms": percentile(s["lat"], 50),
                "p95_latency_ms": percentile(s["lat"], 95),
                "avg_ttft_ms": round(statistics.fmean(s["ttft"]), 1) if s["ttft"] else None,
                "error_rate": round(s["err"] / s["n"], 4) if s["n"] else 0.0,
                "blocked": s["blocked"],
                "cost_usd": round(s["cost"], 4),
                "cost_per_1k_tokens": round(s["cost"] / s["tokens"] * 1000, 5) if s["tokens"] else 0.0,
                "avg_cost_per_request": round(s["cost"] / s["n"], 6) if s["n"] else 0.0,
                "satisfaction": round(s["pos"] / rated, 3) if rated else None,
                "eval_score": eval_scores.get(model),
            }
        )
    return sorted(result, key=lambda r: r["requests"], reverse=True)


def latest_eval_scores(db: Session) -> dict[str, float]:
    """Average score per model across the most recent finished evaluation runs."""
    runs = db.scalars(select(EvalRun).where(EvalRun.status == "done").order_by(EvalRun.id.desc()).limit(10)).all()
    scores: dict[str, float] = {}
    for run in runs:
        for model, summary in (run.summary or {}).items():
            if model not in scores and isinstance(summary, dict) and summary.get("overall") is not None:
                scores[model] = summary["overall"]
    return scores


def sessions(db: Session, range_key: str, active_only: bool, limit: int = 100) -> list[dict[str, Any]]:
    start = utcnow() - timedelta(minutes=settings.active_window_minutes) if active_only else since(range_key)
    rows = db.execute(
        select(
            Trace.session_id,
            func.min(Trace.created_at),
            func.max(Trace.created_at),
            func.count(Trace.id),
            func.coalesce(func.sum(Trace.cost_usd), 0.0),
            func.coalesce(func.sum(Trace.total_tokens), 0),
            func.max(Trace.user_id),
            func.max(Trace.agent),
            func.max(Trace.team),
            func.max(Trace.project),
            func.sum(case((Trace.status == "error", 1), else_=0)),
            func.sum(case((Trace.status == "blocked", 1), else_=0)),
        )
        .where(Trace.created_at >= start, Trace.session_id.is_not(None))
        .group_by(Trace.session_id)
        .order_by(func.max(Trace.created_at).desc())
        .limit(limit)
    ).all()
    active_cutoff = utcnow() - timedelta(minutes=settings.active_window_minutes)
    return [
        {
            "session_id": sid,
            "started_at": _aware(first).isoformat(),
            "last_seen": _aware(last).isoformat(),
            "active": _aware(last) >= active_cutoff,
            "requests": n,
            "cost_usd": round(cost, 4),
            "tokens": int(tokens),
            "user_id": user,
            "agent": agent,
            "team": team,
            "project": project,
            "errors": int(errors or 0),
            "blocked": int(blocked or 0),
        }
        for sid, first, last, n, cost, tokens, user, agent, team, project, errors, blocked in rows
    ]


def agents(db: Session, range_key: str) -> list[dict[str, Any]]:
    active_cutoff = utcnow() - timedelta(minutes=settings.active_window_minutes)
    rows = db.execute(
        select(
            Trace.agent,
            func.count(Trace.id),
            func.count(func.distinct(Trace.session_id)),
            func.coalesce(func.sum(Trace.cost_usd), 0.0),
            func.coalesce(func.avg(Trace.latency_ms), 0.0),
            func.max(Trace.created_at),
            func.sum(case((Trace.status == "success", 1), else_=0)),
        )
        .where(Trace.created_at >= since(range_key), Trace.agent.is_not(None))
        .group_by(Trace.agent)
        .order_by(func.max(Trace.created_at).desc())
    ).all()
    return [
        {
            "agent": agent,
            "requests": n,
            "sessions": n_sessions,
            "cost_usd": round(cost, 4),
            "avg_latency_ms": round(lat, 1),
            "last_seen": _aware(last).isoformat(),
            "active": _aware(last) >= active_cutoff,
            "success_rate": round((ok or 0) / n, 4) if n else 0.0,
        }
        for agent, n, n_sessions, cost, lat, last, ok in rows
    ]
