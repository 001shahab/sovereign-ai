"""The managed request pipeline.

    request ─► identify ─► route (Foundry) ─► pre-policies (Control) ─► [steer → re-route]
            ─► model call via LiteLLM (with fallbacks) ─► post-policies ─► trace (Atlas) ─► response

Every step is recorded as a span on the trace, and every policy hit is written
to the audit log — whether it was enforced or only monitored.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, StreamingResponse

from ..atlas.live import broadcaster
from ..atlas.tracing import TraceBuilder, save_trace
from ..context import RequestContext, estimate_tokens
from ..control import audit, policy
from ..control.policy import MODEL_GATE_TYPES, Decision, PolicyHit, PolicyInput
from ..db import session_scope
from ..foundry import routing
from ..foundry.catalog import Endpoint
from ..foundry.routing import NoModelAvailable, RouteConstraints, RouteDecision
from . import providers

log = logging.getLogger("sovereign.gateway")


@dataclass
class Plan:
    route: RouteDecision | None = None
    decision: Decision | None = None
    hits: list[PolicyHit] = field(default_factory=list)
    error: str | None = None

    @property
    def blocked(self) -> bool:
        return bool(self.decision and self.decision.blocked)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _audit_hits(db: Any, ctx: RequestContext, hits: list[PolicyHit], model: str | None) -> None:
    for hit in hits:
        audit.record(
            db=db,
            event_type="intervention",
            action=hit.action,
            mode=hit.mode,
            actor="policy-engine",
            trace_id=ctx.trace_id,
            policy_id=hit.policy_id,
            policy_name=hit.policy_name,
            subject=ctx.subject(),
            details={
                "reason": hit.reason,
                "rule_type": hit.rule_type,
                "stage": hit.stage,
                "model": model,
                "path": ctx.path,
                **hit.details,
            },
        )


def _openai_error(status: int, message: str, code: str, trace_id: str, extra: dict[str, Any] | None = None) -> JSONResponse:
    body = {"error": {"message": message, "type": code, "code": code, "trace_id": trace_id, **(extra or {})}}
    return JSONResponse(body, status_code=status, headers={"x-sovereign-trace-id": trace_id})


def _header_safe(value: str) -> str:
    # HTTP headers are latin-1; rule and model names may contain any Unicode.
    return quote(value, safe=" !#$&'()*+,-./:;=?@[]^_`{|}~")


def _headers(ctx: RequestContext, route: RouteDecision, model: str) -> dict[str, str]:
    return {
        "x-sovereign-trace-id": ctx.trace_id,
        "x-sovereign-model": _header_safe(model),
        "x-sovereign-route": _header_safe((route.rule or "explicit")[:120]),
    }


def _extract_tool_calls(message: Any) -> list[dict[str, Any]]:
    calls = getattr(message, "tool_calls", None) or []
    out = []
    for call in calls:
        fn = getattr(call, "function", None)
        out.append(
            {
                "id": getattr(call, "id", None),
                "name": getattr(fn, "name", None),
                "arguments": getattr(fn, "arguments", None),
            }
        )
    return out


def _usage(resp: Any, messages: list[dict[str, Any]], output: str) -> tuple[int, int]:
    usage = getattr(resp, "usage", None)
    prompt = getattr(usage, "prompt_tokens", None) if usage else None
    completion = getattr(usage, "completion_tokens", None) if usage else None
    return int(prompt or estimate_tokens(messages)), int(completion or estimate_tokens(output))


async def _finish(ctx: RequestContext, tb: TraceBuilder, **fields: Any) -> None:
    summary = await run_in_threadpool(
        save_trace, ctx, created_at=tb.created_at, spans=tb.spans, latency_ms=tb.elapsed_ms(), **fields
    )
    broadcaster.publish(summary)


# --------------------------------------------------------------------------- #
# Planning: routing + pre-policies (sync, runs in the threadpool)
# --------------------------------------------------------------------------- #
def plan_request(
    ctx: RequestContext, messages: list[dict[str, Any]], params: dict[str, Any], tb: TraceBuilder
) -> Plan:
    with session_scope() as db:
        try:
            with tb.span("route", "route") as attrs:
                route = routing.route(db, ctx, messages)
                attrs.update(route.to_dict())
        except NoModelAvailable as exc:
            return Plan(error=str(exc))

        with tb.span("policy.pre", "policy") as attrs:
            pre_policies = policy.load_policies(db, "pre")
            decision = policy.evaluate(
                db,
                PolicyInput(ctx, "pre", messages, endpoint=route.endpoint, requested_max_tokens=params.get("max_tokens")),
                policies=pre_policies,
            )
            hits = list(decision.hits)

            if decision.steer and not decision.blocked:
                original = route.endpoint.name
                try:
                    route = routing.route(db, ctx, decision.messages or messages, RouteConstraints.from_steer(decision.steer))
                    route.reason = f"{route.reason} — steered by policy from {original}"
                    gates = [p for p in pre_policies if p.rule_type in MODEL_GATE_TYPES]
                    recheck = policy.evaluate(
                        db, PolicyInput(ctx, "pre", decision.messages or messages, endpoint=route.endpoint), policies=gates
                    )
                    violations = [h for h in recheck.hits if h.enforced and h.action in {"deny", "steer"}]
                    if violations:
                        decision.blocked = True
                        decision.block_reason = f"No compliant model after steering: {violations[0].reason}"
                        hits.extend(violations)
                except NoModelAvailable as exc:
                    decision.blocked = True
                    decision.block_reason = f"Steering failed: {exc}"

            attrs.update(
                {
                    "hits": [h.to_dict() for h in hits],
                    "blocked": decision.blocked,
                    "steer": decision.steer,
                    "model": route.endpoint.name,
                }
            )

        _audit_hits(db, ctx, hits, route.endpoint.name)
        if decision.blocked:
            audit.record(
                db=db,
                event_type="intervention",
                action="blocked",
                mode="enforce",
                actor="policy-engine",
                trace_id=ctx.trace_id,
                subject=ctx.subject(),
                details={"reason": decision.block_reason, "stage": "pre"},
            )
        return Plan(route=route, decision=decision, hits=hits)


def post_check(ctx: RequestContext, output: str, endpoint: Endpoint, tb: TraceBuilder, streaming: bool) -> Decision:
    with session_scope() as db:
        with tb.span("policy.post", "policy") as attrs:
            decision = policy.evaluate(db, PolicyInput(ctx, "post", [], output=output, endpoint=endpoint))
            if streaming:
                # Already-streamed tokens cannot be recalled: record as monitored.
                for hit in decision.hits:
                    if hit.mode == "enforce":
                        hit.mode = "monitor"
                        hit.details["note"] = "streaming response — recorded, not enforced"
                decision.blocked = False
                decision.output = output
            attrs.update({"hits": [h.to_dict() for h in decision.hits], "blocked": decision.blocked})
        _audit_hits(db, ctx, decision.hits, endpoint.name)
        return decision


# --------------------------------------------------------------------------- #
# Chat completions
# --------------------------------------------------------------------------- #
async def chat_completion(body: dict[str, Any], ctx: RequestContext) -> Any:
    messages: list[dict[str, Any]] = body.get("messages") or []
    if not messages:
        return _openai_error(400, "`messages` is required", "invalid_request_error", ctx.trace_id)

    stream = bool(body.get("stream"))
    params = {k: v for k, v in body.items() if k in providers.PASSTHROUGH_PARAMS}
    ctx.task = ctx.task or routing.classify_task(messages)
    tb = TraceBuilder(ctx)

    plan = await run_in_threadpool(plan_request, ctx, messages, params, tb)
    base_fields = {"input": messages, "operation": "chat"}

    if plan.error:
        await _finish(ctx, tb, status="error", error=plan.error, **base_fields)
        return _openai_error(503, plan.error, "no_model_available", ctx.trace_id)

    route = plan.route
    assert route is not None and plan.decision is not None
    policy_actions = [h.to_dict() for h in plan.hits]
    route_fields = {
        "route_rule": route.rule,
        "route_reason": route.reason,
        "policy_actions": policy_actions,
        "task": route.task,
    }

    if plan.blocked:
        await _finish(
            ctx, tb, status="blocked", error=plan.decision.block_reason,
            model=route.endpoint.name, provider=route.endpoint.provider, **base_fields, **route_fields,
        )
        return _openai_error(
            403, f"Request blocked by policy — {plan.decision.block_reason}", "policy_denied", ctx.trace_id,
            {"policies": [h.policy_name for h in plan.hits if h.enforced]},
        )

    call_messages = plan.decision.messages or messages
    if plan.decision.max_tokens:
        params["max_tokens"] = plan.decision.max_tokens

    candidates = [route.endpoint, *route.fallbacks]
    errors: list[str] = []
    resp: Any = None
    used: Endpoint | None = None
    for endpoint in candidates:
        try:
            with tb.span(f"llm {endpoint.name}", "llm", model=endpoint.name, provider=endpoint.provider, stream=stream):
                resp = await providers.chat(endpoint, call_messages, params, stream=stream)
            used = endpoint
            break
        except Exception as exc:  # provider failure → try the next fallback
            errors.append(f"{endpoint.name}: {str(exc)[:300]}")
            log.warning("Model call failed for %s: %s", endpoint.name, exc)

    if used is None:
        message = "All model endpoints failed. " + " | ".join(errors)
        await _finish(ctx, tb, status="error", error=message, model=route.endpoint.name,
                      provider=route.endpoint.provider, **base_fields, **route_fields)
        return _openai_error(502, message, "upstream_error", ctx.trace_id)

    if used is not route.endpoint:
        route_fields["route_reason"] = f"{route.reason} — fell back to {used.name} ({errors[0] if errors else ''})"

    if stream:
        return StreamingResponse(
            _stream(resp, ctx, tb, used, call_messages, base_fields, route_fields),
            media_type="text/event-stream",
            headers=_headers(ctx, route, used.name),
        )

    choice = resp.choices[0]
    output = choice.message.content or ""
    tool_calls = _extract_tool_calls(choice.message)
    for call in tool_calls:
        tb.add_span(f"tool {call['name']}", "tool", arguments=call["arguments"], requested_by=used.name)

    post = await run_in_threadpool(post_check, ctx, output, used, tb, False)
    policy_actions.extend(h.to_dict() for h in post.hits)

    prompt_tokens, completion_tokens = _usage(resp, call_messages, output)
    cost = providers.response_cost(used, resp, prompt_tokens, completion_tokens)
    usage_fields = {
        "model": used.name, "provider": used.provider, "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens, "cost_usd": cost, "tool_calls": tool_calls,
    }

    if post.blocked:
        await _finish(ctx, tb, status="blocked", error=post.block_reason, output=output,
                      **base_fields, **route_fields, **usage_fields)
        return _openai_error(403, f"Response withheld by policy — {post.block_reason}", "policy_denied", ctx.trace_id)

    if post.output is not None and post.output != output:
        choice.message.content = post.output
        output = post.output

    await _finish(ctx, tb, status="success", output=output, **base_fields, **route_fields, **usage_fields)

    payload = resp.model_dump() if hasattr(resp, "model_dump") else dict(resp)
    payload["model"] = used.name
    payload["sovereign"] = {
        "trace_id": ctx.trace_id,
        "route": route_fields["route_reason"],
        "policies": [{"policy": a["policy"], "action": a["action"], "mode": a["mode"]} for a in policy_actions],
        "cost_usd": round(cost, 6),
    }
    return JSONResponse(payload, headers=_headers(ctx, route, used.name))


async def _stream(
    stream: Any,
    ctx: RequestContext,
    tb: TraceBuilder,
    endpoint: Endpoint,
    messages: list[dict[str, Any]],
    base_fields: dict[str, Any],
    route_fields: dict[str, Any],
):
    text_parts: list[str] = []
    tools: dict[int, dict[str, Any]] = {}
    usage = None
    ttft: float | None = None
    status, error = "success", None
    try:
        async for chunk in stream:
            if ttft is None:
                ttft = tb.elapsed_ms()
            data = chunk.model_dump(exclude_none=True) if hasattr(chunk, "model_dump") else dict(chunk)
            data["model"] = endpoint.name
            for choice in getattr(chunk, "choices", None) or []:
                delta = getattr(choice, "delta", None)
                if delta is None:
                    continue
                if getattr(delta, "content", None):
                    text_parts.append(delta.content)
                for call in getattr(delta, "tool_calls", None) or []:
                    slot = tools.setdefault(getattr(call, "index", 0) or 0, {"id": None, "name": None, "arguments": ""})
                    slot["id"] = getattr(call, "id", None) or slot["id"]
                    fn = getattr(call, "function", None)
                    if fn is not None:
                        slot["name"] = getattr(fn, "name", None) or slot["name"]
                        slot["arguments"] += getattr(fn, "arguments", None) or ""
            usage = getattr(chunk, "usage", None) or usage
            yield f"data: {json.dumps(data, default=str)}\n\n"
        yield "data: [DONE]\n\n"
    except Exception as exc:
        status, error = "error", str(exc)[:500]
        yield f"data: {json.dumps({'error': {'message': error, 'trace_id': ctx.trace_id}})}\n\n"
    finally:
        output = "".join(text_parts)
        tool_calls = list(tools.values())
        for call in tool_calls:
            tb.add_span(f"tool {call['name']}", "tool", arguments=call["arguments"], requested_by=endpoint.name)
        post = await run_in_threadpool(post_check, ctx, output, endpoint, tb, True)
        policy_actions = list(route_fields.get("policy_actions") or []) + [h.to_dict() for h in post.hits]
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or estimate_tokens(messages))
        completion_tokens = int(getattr(usage, "completion_tokens", 0) or estimate_tokens(output))
        await _finish(
            ctx, tb,
            **{**base_fields, **route_fields, "policy_actions": policy_actions},
            status=status, error=error, output=output, model=endpoint.name, provider=endpoint.provider,
            prompt_tokens=prompt_tokens, completion_tokens=completion_tokens, ttft_ms=ttft,
            cost_usd=endpoint.cost(prompt_tokens, completion_tokens), tool_calls=tool_calls,
        )


# --------------------------------------------------------------------------- #
# Embeddings
# --------------------------------------------------------------------------- #
async def embeddings(body: dict[str, Any], ctx: RequestContext) -> Any:
    raw = body.get("input")
    inputs = [raw] if isinstance(raw, str) else [str(x) for x in (raw or [])]
    if not inputs:
        return _openai_error(400, "`input` is required", "invalid_request_error", ctx.trace_id)
    ctx.task = "embedding"
    tb = TraceBuilder(ctx)
    messages = [{"role": "user", "content": text} for text in inputs]
    plan = await run_in_threadpool(plan_request, ctx, messages, {}, tb)
    fields = {"operation": "embedding", "input": messages[:20]}
    if plan.error or plan.blocked:
        reason = plan.error or (plan.decision.block_reason if plan.decision else "blocked")
        await _finish(ctx, tb, status="error" if plan.error else "blocked", error=reason, **fields)
        return _openai_error(503 if plan.error else 403, reason, "policy_denied" if plan.blocked else "no_model_available", ctx.trace_id)
    endpoint = plan.route.endpoint
    texts = [m["content"] for m in (plan.decision.messages or messages)]
    try:
        with tb.span(f"embed {endpoint.name}", "llm", model=endpoint.name):
            result = await providers.embed(endpoint, texts, {k: v for k, v in body.items() if k in {"dimensions", "user"}})
    except Exception as exc:
        await _finish(ctx, tb, status="error", error=str(exc)[:500], model=endpoint.name, **fields)
        return _openai_error(502, str(exc), "upstream_error", ctx.trace_id)
    tokens = int((result.get("usage") or {}).get("prompt_tokens") or estimate_tokens(" ".join(texts)))
    await _finish(
        ctx, tb, status="success", model=endpoint.name, provider=endpoint.provider, prompt_tokens=tokens,
        cost_usd=endpoint.cost(tokens, 0), route_reason=plan.route.reason, route_rule=plan.route.rule,
        policy_actions=[h.to_dict() for h in plan.hits], **fields,
    )
    result["model"] = endpoint.name
    return JSONResponse(result, headers=_headers(ctx, plan.route, endpoint.name))
