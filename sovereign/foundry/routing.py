"""Rule-based smart routing.

When a client asks for ``model="auto"`` the router:

1. infers the task (``X-Sovereign-Task`` header, ``metadata.task`` or a light
   keyword heuristic: code, summarize, translate, extract, classify, chat),
2. walks the enabled routing rules by priority and picks the first whose
   ``match`` block fits the request (task, team, project, agent, size, keywords),
3. applies the rule's *strategy* to the available candidates:

   ``fixed``         always ``params.target``
   ``cheapest``      lowest blended $/token
   ``fastest``       lowest observed median latency (last 24h)
   ``best_quality``  highest quality score (updated by evaluations)
   ``balanced``      weighted mix of quality, cost and latency

Requests that name an explicit catalog model are honoured as-is (policies may
still steer them). Every decision carries a human-readable ``reason`` that is
stored on the trace and shown in Atlas.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..context import RequestContext, all_text, estimate_tokens, last_user_text
from ..models import RoutingRule
from .catalog import Endpoint, adhoc_endpoint, default_latency, get_endpoint, list_endpoints, observed_latency

STRATEGIES = ["balanced", "cheapest", "fastest", "best_quality", "fixed"]
TASKS = ["chat", "code", "summarize", "translate", "extract", "classify", "reasoning"]

_TASK_HINTS: list[tuple[str, re.Pattern[str]]] = [
    ("code", re.compile(r"```|\bdef |\bclass |\bfunction\b|\bstack ?trace\b|\brefactor\b|\bdebug\b|\bsql\b|\bregex\b|\bpython\b|\btypescript\b|\bjavascript\b|\bbug\b", re.I)),
    ("summarize", re.compile(r"\bsummar|\btl;?dr\b|\bkey points\b|\bcondense\b", re.I)),
    ("translate", re.compile(r"\btranslat", re.I)),
    ("extract", re.compile(r"\bextract\b|\bparse\b|\bto json\b|\bstructured\b", re.I)),
    ("classify", re.compile(r"\bclassif|\bcategori[sz]e\b|\bsentiment\b|\blabel\b", re.I)),
    ("reasoning", re.compile(r"\bprove\b|\bstep[- ]by[- ]step\b|\breason\b|\bplan\b|\banaly[sz]e\b", re.I)),
]


def classify_task(messages: list[dict[str, Any]]) -> str:
    text = last_user_text(messages) or all_text(messages)
    for task, pattern in _TASK_HINTS:
        if pattern.search(text):
            return task
    return "chat"


@dataclass
class RouteConstraints:
    target: str | None = None
    private_only: bool = False
    strategy: str | None = None
    exclude: set[str] = field(default_factory=set)

    @classmethod
    def from_steer(cls, steer: dict[str, Any] | None) -> "RouteConstraints":
        steer = steer or {}
        return cls(
            target=steer.get("target"),
            private_only=bool(steer.get("private_only")),
            strategy=steer.get("strategy"),
        )


@dataclass
class RouteDecision:
    endpoint: Endpoint
    reason: str
    rule: str | None = None
    strategy: str | None = None
    fallbacks: list[Endpoint] = field(default_factory=list)
    task: str = "chat"
    candidates: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.endpoint.name,
            "provider": self.endpoint.provider,
            "is_private": self.endpoint.is_private,
            "reason": self.reason,
            "rule": self.rule,
            "strategy": self.strategy,
            "task": self.task,
            "fallbacks": [f.name for f in self.fallbacks],
            "candidates": self.candidates,
        }


class NoModelAvailable(Exception):
    pass


def _rule_matches(rule: RoutingRule, ctx: RequestContext, task: str, tokens: int, text: str) -> bool:
    m = rule.match or {}
    requested = (ctx.requested_model or "").strip()
    wanted_models = m.get("requested_models") or []
    if wanted_models:
        if requested not in wanted_models and not (ctx.wants_auto_routing and "auto" in wanted_models):
            return False
    elif not ctx.wants_auto_routing:
        return False
    for key, value in (("tasks", task), ("teams", ctx.team), ("projects", ctx.project), ("agents", ctx.agent), ("users", ctx.user_id)):
        allowed = m.get(key) or []
        if allowed and value not in allowed:
            return False
    if m.get("min_tokens") and tokens < int(m["min_tokens"]):
        return False
    if m.get("max_tokens") and tokens > int(m["max_tokens"]):
        return False
    keywords = m.get("keywords") or []
    if keywords and not any(k.lower() in text.lower() for k in keywords):
        return False
    return True


def _rank(candidates: list[Endpoint], strategy: str, latency: dict[str, float]) -> list[Endpoint]:
    def lat(e: Endpoint) -> float:
        return latency.get(e.name) or default_latency(e)

    if strategy == "cheapest":
        return sorted(candidates, key=lambda e: (e.blended_cost, -e.quality, lat(e)))
    if strategy == "fastest":
        return sorted(candidates, key=lambda e: (lat(e), e.blended_cost))
    if strategy == "best_quality":
        return sorted(candidates, key=lambda e: (-e.quality, e.blended_cost))

    # balanced: normalise cost and latency into 0..1 and blend with quality.
    max_cost = max((e.blended_cost for e in candidates), default=0) or 1.0
    max_lat = max((lat(e) for e in candidates), default=0) or 1.0

    def score(e: Endpoint) -> float:
        return 0.5 * e.quality + 0.25 * (1 - e.blended_cost / max_cost) + 0.25 * (1 - lat(e) / max_lat)

    return sorted(candidates, key=score, reverse=True)


def _filter(pool: list[Endpoint], params: dict[str, Any], c: RouteConstraints, tokens: int) -> list[Endpoint]:
    out = [e for e in pool if e.name not in c.exclude]
    if params.get("candidates"):
        out = [e for e in out if e.name in params["candidates"]]
    if params.get("private_only") or c.private_only:
        out = [e for e in out if e.is_private]
    if params.get("min_quality"):
        out = [e for e in out if e.quality >= float(params["min_quality"])]
    if params.get("require_tags"):
        out = [e for e in out if set(params["require_tags"]).issubset(e.tags)]
    fits = [e for e in out if e.context_window >= tokens]
    return fits or out


def _routable(endpoints: list[Endpoint], task: str) -> list[Endpoint]:
    """Candidates for automatic routing.

    Embedding models only serve embedding requests, and the built-in echo
    model is a last resort used only when no real model is reachable.
    """
    if task == "embedding":
        pool = [e for e in endpoints if "embedding" in e.tags]
    else:
        pool = [e for e in endpoints if "embedding" not in e.tags]
    real = [e for e in pool if e.provider != "local"]
    if real:
        return real
    return [e for e in endpoints if e.provider == "local"]


def route(
    db: Session,
    ctx: RequestContext,
    messages: list[dict[str, Any]],
    constraints: RouteConstraints | None = None,
) -> RouteDecision:
    """Resolve the endpoint for a request. Raises NoModelAvailable."""
    c = constraints or RouteConstraints()
    task = ctx.task or classify_task(messages)
    tokens = estimate_tokens(messages)
    text = all_text(messages)
    available = _routable(list_endpoints(db, only_available=True), task)
    latency = observed_latency(db)

    # 1. Policy steering to a specific target.
    if c.target:
        ep = get_endpoint(db, c.target)
        if ep and ep.available:
            return RouteDecision(ep, f"steered by policy to {ep.name}", task=task, strategy="fixed")

    # 2. Explicit model requested by the client (unless a rule targets it).
    rules = db.scalars(
        select(RoutingRule).where(RoutingRule.enabled.is_(True)).order_by(RoutingRule.priority, RoutingRule.id)
    ).all()
    rule = next((r for r in rules if _rule_matches(r, ctx, task, tokens, text)), None)

    if rule is None and not ctx.wants_auto_routing and not c.private_only and not c.strategy:
        requested = ctx.requested_model or ""
        ep = get_endpoint(db, requested)
        if ep is None:
            ep = adhoc_endpoint(requested)
            return RouteDecision(ep, "explicit model (pass-through, not in catalog)", task=task)
        if not ep.available:
            raise NoModelAvailable(
                f"Model '{requested}' is not available (disabled, unreachable or missing API key)."
            )
        fallbacks = [e for e in _rank(available, "balanced", latency) if e.name != ep.name and e.is_private == ep.is_private][:2]
        return RouteDecision(ep, "explicit model requested by client", task=task, fallbacks=fallbacks)

    params = dict(rule.params or {}) if rule else {}
    strategy = c.strategy or (rule.strategy if rule else "balanced")

    if strategy == "fixed" and params.get("target"):
        ep = get_endpoint(db, params["target"])
        if ep and ep.available and (ep.is_private or not c.private_only):
            fallbacks = [e for e in (get_endpoint(db, n) for n in params.get("fallbacks", [])) if e and e.available]
            return RouteDecision(ep, f"rule '{rule.name}': fixed target", rule=rule.name, strategy=strategy, task=task, fallbacks=fallbacks)
        strategy = "balanced"

    pool = _filter(available, params, c, tokens)
    relaxed = False
    if not pool:
        # Relax rule filters but never relax privacy constraints.
        pool = _filter(available, {"private_only": params.get("private_only")}, c, tokens)
        relaxed = True
    if not pool:
        raise NoModelAvailable(
            "No compliant model is available"
            + (" (private-only constraint)" if c.private_only or params.get("private_only") else "")
            + ". Enable a model in Foundry → Models, start Ollama, or set a provider API key."
        )

    ranked = _rank(pool, strategy, latency)
    chosen = ranked[0]
    label = f"rule '{rule.name}'" if rule else "default"
    reason = f"{label}: task={task}, strategy={strategy}"
    if c.private_only:
        reason += ", private models only"
    if relaxed:
        reason += " (rule filters relaxed: no matching candidates)"
    return RouteDecision(
        endpoint=chosen,
        reason=reason,
        rule=rule.name if rule else None,
        strategy=strategy,
        fallbacks=ranked[1:3],
        task=task,
        candidates=[e.name for e in ranked],
    )
