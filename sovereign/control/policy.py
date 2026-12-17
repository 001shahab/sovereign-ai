"""Policy engine — allow, deny, steer, redact or warn before/after a model call.

How it works
------------
Policies are loaded from the database, filtered by stage (`pre` / `post`) and
scope (users / teams / projects / agents), and evaluated in priority order
(lower number first). Each policy has a *rule type* that decides whether it
**matches**, and an *action* that is applied when it does:

=================  ==========================================================
rule_type          matches when …  (params)
=================  ==========================================================
subject            the caller is in the lists  {users, teams, projects, agents}
model_allowlist    the resolved model is NOT listed  {models}
model_denylist     the resolved model IS listed  {models}
data_residency     model is not private / not in an allowed region
                   {private_only: bool, allowed_regions: [...]}
keyword            a keyword or regex is found  {keywords, patterns}
secrets            credentials / API keys are found  {}
pii                personal data is found  {types: [...]}
prompt_injection   jailbreak / injection heuristics fire  {}
max_tokens         input exceeds `max_input_tokens`; output is clamped to
                   `max_output_tokens`
budget             spend in the period reached `limit_usd`
                   {limit_usd, period: day|month, per: user|team|project|global}
=================  ==========================================================

Actions: ``allow`` (short-circuits remaining policies), ``deny``, ``steer``
(re-route: ``{"target": "model"}``, ``{"private_only": true}`` or
``{"strategy": "cheapest"}``), ``redact`` (PII only) and ``warn``.

Modes: ``enforce`` applies the action, ``monitor`` only records it. On the
observe-only path every policy is evaluated in ``observe`` mode — nothing is
ever changed, but would-be interventions are recorded.

To add a rule type, write a ``_match_<rule_type>`` function and register it in
``MATCHERS``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..context import RequestContext, all_text, estimate_tokens, message_text
from ..foundry.catalog import Endpoint
from ..models import Policy, Trace, utcnow
from . import guardrails

MODEL_GATE_TYPES = {"model_allowlist", "model_denylist", "data_residency"}


@dataclass
class PolicyHit:
    policy_id: int | None
    policy_name: str
    rule_type: str
    action: str
    mode: str  # enforce | monitor | observe
    stage: str
    reason: str
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def enforced(self) -> bool:
        return self.mode == "enforce"

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy_id": self.policy_id,
            "policy": self.policy_name,
            "rule_type": self.rule_type,
            "action": self.action,
            "mode": self.mode,
            "stage": self.stage,
            "reason": self.reason,
            "details": self.details,
        }


@dataclass
class Decision:
    blocked: bool = False
    block_reason: str | None = None
    steer: dict[str, Any] | None = None
    messages: list[dict[str, Any]] | None = None  # possibly redacted input
    output: str | None = None  # possibly redacted output (post stage)
    max_tokens: int | None = None  # clamp for the provider call
    hits: list[PolicyHit] = field(default_factory=list)


@dataclass
class PolicyInput:
    ctx: RequestContext
    stage: str
    messages: list[dict[str, Any]] = field(default_factory=list)
    output: str | None = None
    endpoint: Endpoint | None = None
    requested_max_tokens: int | None = None


@dataclass
class _Match:
    reason: str
    details: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- #
# Rule matchers: return a _Match when the rule fires, else None.
# --------------------------------------------------------------------------- #
def _text_for(inp: PolicyInput) -> str:
    if inp.stage == "post":
        return inp.output or ""
    return all_text(inp.messages)


def _match_subject(policy: Policy, inp: PolicyInput, db: Session) -> _Match | None:
    p = policy.params or {}
    ctx = inp.ctx
    checks = [("users", ctx.user_id), ("teams", ctx.team), ("projects", ctx.project), ("agents", ctx.agent)]
    for key, value in checks:
        if value and value in (p.get(key) or []):
            return _Match(f"{key[:-1]} '{value}' is listed", {key: value})
    return None


def _match_model_allowlist(policy: Policy, inp: PolicyInput, db: Session) -> _Match | None:
    allowed = (policy.params or {}).get("models") or []
    if inp.endpoint and allowed and inp.endpoint.name not in allowed:
        return _Match(f"model '{inp.endpoint.name}' is not on the allowlist", {"model": inp.endpoint.name})
    return None


def _match_model_denylist(policy: Policy, inp: PolicyInput, db: Session) -> _Match | None:
    denied = (policy.params or {}).get("models") or []
    if inp.endpoint and inp.endpoint.name in denied:
        return _Match(f"model '{inp.endpoint.name}' is denied", {"model": inp.endpoint.name})
    return None


def _match_data_residency(policy: Policy, inp: PolicyInput, db: Session) -> _Match | None:
    p = policy.params or {}
    ep = inp.endpoint
    if ep is None:
        return None
    if p.get("private_only") and not ep.is_private:
        return _Match(f"model '{ep.name}' is not private/on-premise", {"model": ep.name})
    regions = p.get("allowed_regions") or []
    if regions and (ep.region or "unknown") not in regions and not ep.is_private:
        return _Match(f"model region '{ep.region}' not in {regions}", {"model": ep.name, "region": ep.region})
    return None


def _match_keyword(policy: Policy, inp: PolicyInput, db: Session) -> _Match | None:
    p = policy.params or {}
    hits = guardrails.find_keywords(_text_for(inp), p.get("keywords"), p.get("patterns"))
    if hits:
        return _Match(f"blocked terms found ({len(hits)})", {"matches": hits[:10]})
    return None


def _match_secrets(policy: Policy, inp: PolicyInput, db: Session) -> _Match | None:
    hits = guardrails.find_keywords(_text_for(inp), None, guardrails.SECRET_PATTERNS)
    if hits:
        return _Match("credentials or secrets detected", {"patterns": len(hits)})
    return None


def _match_pii(policy: Policy, inp: PolicyInput, db: Session) -> _Match | None:
    types = (policy.params or {}).get("types") or guardrails.DEFAULT_PII_TYPES
    findings = guardrails.find_pii(_text_for(inp), types)
    if findings:
        counts = guardrails.summarize_findings(findings)
        return _Match("personal data detected: " + ", ".join(counts), {"pii": counts, "types": types})
    return None


def _match_prompt_injection(policy: Policy, inp: PolicyInput, db: Session) -> _Match | None:
    if inp.stage != "pre":
        return None
    user_text = "\n".join(message_text(m) for m in inp.messages if m.get("role") in {"user", "tool"})
    hits = guardrails.find_injection(user_text)
    if hits:
        return _Match("prompt-injection pattern detected", {"patterns": len(hits)})
    return None


def _match_max_tokens(policy: Policy, inp: PolicyInput, db: Session) -> _Match | None:
    limit = (policy.params or {}).get("max_input_tokens")
    tokens = estimate_tokens(inp.messages)
    if limit and tokens > int(limit):
        return _Match(f"input ~{tokens} tokens exceeds limit {limit}", {"tokens": tokens, "limit": limit})
    return None


def _period_start(period: str) -> datetime:
    now = utcnow()
    if period == "day":
        return now.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "week":
        return (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _match_budget(policy: Policy, inp: PolicyInput, db: Session) -> _Match | None:
    p = policy.params or {}
    limit = float(p.get("limit_usd") or 0)
    if limit <= 0:
        return None
    per = p.get("per", "team")
    period = p.get("period", "month")
    query = select(func.coalesce(func.sum(Trace.cost_usd), 0.0)).where(
        Trace.created_at >= _period_start(period)
    )
    column = {"user": Trace.user_id, "team": Trace.team, "project": Trace.project}.get(per)
    value = {"user": inp.ctx.user_id, "team": inp.ctx.team, "project": inp.ctx.project}.get(per)
    if column is not None:
        if not value:
            return None
        query = query.where(column == value)
    spent = float(db.scalar(query) or 0.0)
    if spent >= limit:
        return _Match(
            f"{per} budget reached: ${spent:.2f} of ${limit:.2f} this {period}",
            {"spent_usd": round(spent, 4), "limit_usd": limit, "per": per, "period": period},
        )
    return None


MATCHERS: dict[str, Callable[[Policy, PolicyInput, Session], _Match | None]] = {
    "subject": _match_subject,
    "model_allowlist": _match_model_allowlist,
    "model_denylist": _match_model_denylist,
    "data_residency": _match_data_residency,
    "keyword": _match_keyword,
    "secrets": _match_secrets,
    "pii": _match_pii,
    "prompt_injection": _match_prompt_injection,
    "max_tokens": _match_max_tokens,
    "budget": _match_budget,
}

RULE_TYPES = sorted(MATCHERS)
ACTIONS = ["allow", "deny", "steer", "redact", "warn"]


# --------------------------------------------------------------------------- #
# Engine
# --------------------------------------------------------------------------- #
def _in_scope(policy: Policy, ctx: RequestContext) -> bool:
    scope = policy.scope or {}
    for key, value in (("users", ctx.user_id), ("teams", ctx.team), ("projects", ctx.project), ("agents", ctx.agent)):
        allowed = scope.get(key) or []
        if allowed and value not in allowed:
            return False
    return True


def _redact_messages(messages: list[dict[str, Any]], types: list[str]) -> list[dict[str, Any]]:
    redacted: list[dict[str, Any]] = []
    for message in messages:
        msg = dict(message)
        content = msg.get("content")
        if isinstance(content, str):
            msg["content"], _ = guardrails.redact(content, types)
        elif isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "text":
                    part = {**part, "text": guardrails.redact(str(part.get("text", "")), types)[0]}
                parts.append(part)
            msg["content"] = parts
        redacted.append(msg)
    return redacted


def load_policies(db: Session, stage: str, only_types: set[str] | None = None) -> list[Policy]:
    query = select(Policy).where(Policy.enabled.is_(True), Policy.stage == stage)
    policies = db.scalars(query.order_by(Policy.priority, Policy.id)).all()
    if only_types:
        policies = [p for p in policies if p.rule_type in only_types]
    return list(policies)


def evaluate(
    db: Session,
    inp: PolicyInput,
    *,
    only_types: set[str] | None = None,
    policies: list[Policy] | None = None,
) -> Decision:
    """Evaluate all applicable policies for one stage and return a Decision."""
    decision = Decision(messages=list(inp.messages), output=inp.output)
    observe_only = inp.ctx.path == "observe"

    for policy in policies if policies is not None else load_policies(db, inp.stage, only_types):
        if not _in_scope(policy, inp.ctx):
            continue
        matcher = MATCHERS.get(policy.rule_type)
        if matcher is None:
            continue

        # max_tokens also clamps the output length even when the input is fine.
        if policy.rule_type == "max_tokens" and not observe_only and policy.mode == "enforce":
            cap = (policy.params or {}).get("max_output_tokens")
            if cap:
                current = decision.max_tokens or inp.requested_max_tokens
                decision.max_tokens = min(int(cap), int(current)) if current else int(cap)

        snapshot = PolicyInput(**{**inp.__dict__, "messages": decision.messages or [], "output": decision.output})
        match = matcher(policy, snapshot, db)
        if match is None:
            continue

        mode = "observe" if observe_only else policy.mode
        hit = PolicyHit(
            policy_id=policy.id,
            policy_name=policy.name,
            rule_type=policy.rule_type,
            action=policy.action,
            mode=mode,
            stage=inp.stage,
            reason=match.reason,
            details=match.details,
        )
        decision.hits.append(hit)

        if not hit.enforced:
            continue

        if policy.action == "allow":
            break
        if policy.action == "deny":
            decision.blocked = True
            decision.block_reason = f"{policy.name}: {match.reason}"
            break
        if policy.action == "steer":
            decision.steer = {**(decision.steer or {}), **(policy.action_params or {})}
        elif policy.action == "redact":
            types = (policy.params or {}).get("types") or guardrails.DEFAULT_PII_TYPES
            if inp.stage == "pre":
                decision.messages = _redact_messages(decision.messages or [], types)
            elif decision.output:
                decision.output, _ = guardrails.redact(decision.output, types)

    return decision
