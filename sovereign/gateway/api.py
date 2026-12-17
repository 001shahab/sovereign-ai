"""OpenAI-compatible gateway routes.

Managed path  (policies enforced, routing applied)
    POST /v1/chat/completions
    POST /v1/embeddings
    GET  /v1/models

Observe-only path  (nothing is changed; policies run in shadow mode)
    GET  /v1/observe/connectors
    POST /v1/observe/{connector}

Identity can be supplied with a virtual API key (`Authorization: Bearer sk-sov-…`),
with headers (`X-Sovereign-User`, `-Team`, `-Project`, `-Session`, `-Agent`, `-Task`)
or via `metadata` / `user` in the request body.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select

from ..atlas.live import broadcaster
from ..atlas.tracing import save_trace
from ..config import settings
from ..connectors import CONNECTORS, ObservedTrace
from ..context import RequestContext, estimate_tokens
from ..control import audit, policy
from ..control.policy import PolicyInput
from ..db import session_scope
from ..foundry.catalog import adhoc_endpoint, get_endpoint, list_endpoints
from ..models import ApiKey, utcnow
from ..security import bearer_token, hash_key
from . import pipeline

router = APIRouter(prefix="/v1", tags=["gateway"])


def _lookup_key(raw: str | None) -> ApiKey | None:
    if not raw:
        return None
    with session_scope() as db:
        key = db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_key(raw), ApiKey.enabled.is_(True)))
        if key is not None:
            key.last_used_at = utcnow()
        return key


async def build_context(request: Request, body: dict[str, Any], path: str, source: str) -> RequestContext:
    raw_key = bearer_token(request) or request.headers.get("x-sovereign-key")
    key = await run_in_threadpool(_lookup_key, raw_key)
    if settings.require_api_key and key is None:
        raise HTTPException(401, "A valid Sovereign API key is required (Authorization: Bearer sk-sov-…)")

    h = request.headers
    meta = body.get("metadata") if isinstance(body.get("metadata"), dict) else {}
    ctx = RequestContext(
        path=path,
        source=source,
        user_id=h.get("x-sovereign-user") or meta.get("user_id") or body.get("user"),
        team=h.get("x-sovereign-team") or meta.get("team"),
        project=h.get("x-sovereign-project") or meta.get("project"),
        session_id=h.get("x-sovereign-session") or meta.get("session_id"),
        agent=h.get("x-sovereign-agent") or meta.get("agent"),
        task=h.get("x-sovereign-task") or meta.get("task"),
        requested_model=body.get("model"),
        metadata={k: v for k, v in meta.items() if k not in {"user_id", "team", "project", "session_id", "agent", "task"}},
    )
    if key is not None:
        # The key's identity is authoritative and cannot be spoofed by headers.
        ctx.api_key_id = key.id
        ctx.user_id = key.user_id or ctx.user_id
        ctx.team = key.team or ctx.team
        ctx.project = key.project or ctx.project
        ctx.metadata["api_key"] = key.prefix
    return ctx


async def _json(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        raise HTTPException(400, "Request body must be valid JSON")
    if not isinstance(body, dict):
        raise HTTPException(400, "Request body must be a JSON object")
    return body


@router.post("/chat/completions")
async def chat_completions(request: Request):
    body = await _json(request)
    ctx = await build_context(request, body, "managed", "gateway")
    return await pipeline.chat_completion(body, ctx)


@router.post("/embeddings")
async def embeddings(request: Request):
    body = await _json(request)
    ctx = await build_context(request, body, "managed", "gateway")
    return await pipeline.embeddings(body, ctx)


@router.get("/models")
def models():
    with session_scope() as db:
        endpoints = list_endpoints(db, only_available=True)
    data = [{"id": "auto", "object": "model", "owned_by": "sovereign", "description": "Smart routing"}]
    data += [
        {"id": e.name, "object": "model", "owned_by": e.provider, "private": e.is_private, "region": e.region}
        for e in endpoints
    ]
    return {"object": "list", "data": data}


# --------------------------------------------------------------------------- #
# Observe-only ingestion
# --------------------------------------------------------------------------- #
@router.get("/observe/connectors")
def connectors():
    return [
        {"name": c.name, "description": c.description, "endpoint": f"/v1/observe/{c.name}", "example": c.example}
        for c in CONNECTORS.values()
    ]


def _ingest(ctx: RequestContext, item: ObservedTrace) -> dict[str, Any]:
    with session_scope() as db:
        endpoint = get_endpoint(db, item.model) if item.model else None
        endpoint = endpoint or (adhoc_endpoint(item.model) if item.model else None)
        prompt = item.prompt_tokens if item.prompt_tokens is not None else estimate_tokens(item.input)
        completion = item.completion_tokens if item.completion_tokens is not None else estimate_tokens(item.output or "")
        cost = item.cost_usd if item.cost_usd is not None else (endpoint.cost(prompt, completion) if endpoint else 0.0)

        # Shadow policy evaluation: record, never enforce.
        hits = []
        for stage, kwargs in (("pre", {"messages": item.input}), ("post", {"output": item.output or ""})):
            decision = policy.evaluate(db, PolicyInput(ctx, stage, endpoint=endpoint, **kwargs))
            hits.extend(decision.hits)
        for hit in hits:
            audit.record(
                db=db, event_type="intervention", action=hit.action, mode="observe", actor="policy-engine",
                trace_id=ctx.trace_id, policy_id=hit.policy_id, policy_name=hit.policy_name, subject=ctx.subject(),
                details={"reason": hit.reason, "rule_type": hit.rule_type, "stage": hit.stage, "path": "observe", **hit.details},
            )

    return save_trace(
        ctx,
        created_at=item.created_at or utcnow(),
        spans=item.spans,
        operation=item.operation,
        model=item.model,
        provider=item.provider or (endpoint.provider if endpoint else None),
        input=item.input,
        output=item.output,
        tool_calls=item.tool_calls,
        prompt_tokens=prompt,
        completion_tokens=completion,
        cost_usd=cost,
        latency_ms=item.latency_ms,
        status=item.status,
        error=item.error,
        route_reason="observe-only: not routed by Sovereign",
        policy_actions=[h.to_dict() for h in hits],
    )


@router.post("/observe/{connector_name}")
async def observe(connector_name: str, request: Request):
    connector = CONNECTORS.get(connector_name)
    if connector is None:
        raise HTTPException(404, f"Unknown connector '{connector_name}'. Available: {sorted(CONNECTORS)}")
    body = await _json(request)
    try:
        items = connector.parse(body)
    except Exception as exc:
        raise HTTPException(422, f"Could not parse payload for '{connector_name}': {exc}")

    trace_ids = []
    for item in items:
        ctx = await build_context(request, {"model": item.model, "metadata": {}}, "observe", f"connector:{connector_name}")
        ctx.user_id = ctx.user_id or item.user_id
        ctx.team = ctx.team or item.team
        ctx.project = ctx.project or item.project
        ctx.session_id = ctx.session_id or item.session_id
        ctx.agent = ctx.agent or item.agent
        ctx.task = ctx.task or item.task
        ctx.metadata.update(item.metadata or {})
        summary = await run_in_threadpool(_ingest, ctx, item)
        broadcaster.publish(summary)
        trace_ids.append(ctx.trace_id)
    return {"accepted": len(trace_ids), "trace_ids": trace_ids, "path": "observe"}
