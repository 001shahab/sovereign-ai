"""Bundled connectors: generic, openai, agent-events."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from .base import Connector, ObservedTrace, register


def _dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _identity(payload: dict[str, Any]) -> dict[str, Any]:
    meta = payload.get("metadata") or {}
    return {
        "user_id": payload.get("user_id") or payload.get("user") or meta.get("user_id"),
        "team": payload.get("team") or meta.get("team"),
        "project": payload.get("project") or meta.get("project"),
        "session_id": payload.get("session_id") or meta.get("session_id"),
        "agent": payload.get("agent") or meta.get("agent"),
        "task": payload.get("task") or meta.get("task"),
    }


@register
class GenericConnector(Connector):
    """Native schema — one trace or ``{"traces": [...]}``."""

    name = "generic"
    description = "Native Sovereign trace schema. Send one trace or a batch under `traces`."
    example = {
        "model": "gpt-4o-mini",
        "input": [{"role": "user", "content": "Hello"}],
        "output": "Hi there!",
        "prompt_tokens": 8,
        "completion_tokens": 4,
        "latency_ms": 420,
        "user_id": "alice",
        "team": "support",
        "project": "helpdesk",
        "session_id": "s-123",
        "agent": "support-agent",
    }

    def parse(self, payload: dict[str, Any]) -> list[ObservedTrace]:
        items = payload.get("traces") if isinstance(payload.get("traces"), list) else [payload]
        traces = []
        for item in items:
            traces.append(
                ObservedTrace(
                    model=item.get("model"),
                    provider=item.get("provider"),
                    input=item.get("input") or [],
                    output=item.get("output"),
                    tool_calls=item.get("tool_calls") or [],
                    prompt_tokens=item.get("prompt_tokens"),
                    completion_tokens=item.get("completion_tokens"),
                    cost_usd=item.get("cost_usd"),
                    latency_ms=float(item.get("latency_ms") or 0),
                    status=item.get("status") or "success",
                    error=item.get("error"),
                    created_at=_dt(item.get("timestamp") or item.get("created_at")),
                    operation=item.get("operation") or "chat",
                    spans=item.get("spans") or [],
                    metadata=item.get("metadata") or {},
                    **_identity(item),
                )
            )
        return traces


@register
class OpenAIConnector(Connector):
    """An OpenAI-format request/response pair captured by your own app."""

    name = "openai"
    description = "Log an OpenAI-compatible request + response pair made outside the gateway."
    example = {
        "request": {"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "Hi"}]},
        "response": {
            "choices": [{"message": {"role": "assistant", "content": "Hello!"}}],
            "usage": {"prompt_tokens": 8, "completion_tokens": 3},
        },
        "latency_ms": 380,
        "user_id": "bob",
        "project": "copilot",
    }

    def parse(self, payload: dict[str, Any]) -> list[ObservedTrace]:
        request = payload.get("request") or {}
        response = payload.get("response") or {}
        choices = response.get("choices") or [{}]
        message = choices[0].get("message") or {}
        usage = response.get("usage") or {}
        tool_calls = [
            {"id": c.get("id"), "name": (c.get("function") or {}).get("name"), "arguments": (c.get("function") or {}).get("arguments")}
            for c in message.get("tool_calls") or []
        ]
        identity = _identity(payload)
        identity["user_id"] = identity["user_id"] or request.get("user")
        return [
            ObservedTrace(
                model=response.get("model") or request.get("model"),
                input=request.get("messages") or [],
                output=message.get("content"),
                tool_calls=tool_calls,
                prompt_tokens=usage.get("prompt_tokens"),
                completion_tokens=usage.get("completion_tokens"),
                latency_ms=float(payload.get("latency_ms") or 0),
                status="error" if payload.get("error") else "success",
                error=payload.get("error"),
                created_at=_dt(payload.get("timestamp")),
                metadata=payload.get("metadata") or {},
                **identity,
            )
        ]


@register
class AgentEventsConnector(Connector):
    """A run of an agent framework expressed as a list of steps."""

    name = "agent-events"
    description = "Agent run as ordered events (llm / tool / retrieval / step). Becomes one trace with spans."
    example = {
        "agent": "research-assistant",
        "session_id": "run-42",
        "user_id": "carol",
        "input": "Find the latest EU AI Act obligations",
        "output": "Here is a summary…",
        "events": [
            {"type": "llm", "name": "plan", "model": "gpt-4o", "duration_ms": 900, "prompt_tokens": 300, "completion_tokens": 80},
            {"type": "tool", "name": "web_search", "duration_ms": 1200, "input": {"q": "EU AI Act"}},
            {"type": "llm", "name": "answer", "model": "gpt-4o", "duration_ms": 1500, "prompt_tokens": 1200, "completion_tokens": 400},
        ],
    }

    def parse(self, payload: dict[str, Any]) -> list[ObservedTrace]:
        events = payload.get("events") or []
        start = _dt(payload.get("timestamp")) or datetime.now(timezone.utc)
        cursor = start
        spans, tool_calls, models = [], [], []
        prompt = completion = 0
        total_ms = 0.0
        for event in events:
            duration = float(event.get("duration_ms") or 0)
            kind = event.get("type", "step")
            spans.append(
                {
                    "name": f"{kind} {event.get('name', '')}".strip(),
                    "kind": kind if kind in {"llm", "tool", "retrieval", "agent"} else "agent",
                    "start_time": cursor,
                    "duration_ms": duration,
                    "status": event.get("status", "ok"),
                    "attributes": {k: v for k, v in event.items() if k not in {"type", "duration_ms"}},
                }
            )
            cursor += timedelta(milliseconds=duration)
            total_ms += duration
            if kind == "tool":
                tool_calls.append({"name": event.get("name"), "arguments": event.get("input")})
            if kind == "llm":
                prompt += int(event.get("prompt_tokens") or 0)
                completion += int(event.get("completion_tokens") or 0)
                if event.get("model"):
                    models.append(event["model"])
        user_input = payload.get("input")
        return [
            ObservedTrace(
                model=payload.get("model") or (models[-1] if models else None),
                input=[{"role": "user", "content": user_input}] if isinstance(user_input, str) else (user_input or []),
                output=payload.get("output"),
                tool_calls=tool_calls,
                prompt_tokens=prompt or None,
                completion_tokens=completion or None,
                latency_ms=float(payload.get("latency_ms") or total_ms),
                status=payload.get("status") or "success",
                error=payload.get("error"),
                created_at=start,
                operation="agent_run",
                spans=spans,
                metadata=payload.get("metadata") or {},
                **_identity(payload),
            )
        ]
