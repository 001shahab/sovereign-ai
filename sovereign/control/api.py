"""Control API — policies, policy tester, audit log and virtual API keys."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..context import RequestContext
from ..db import get_db
from ..foundry import routing
from ..models import ApiKey, AuditLog, Policy
from ..security import generate_key, require_admin
from . import audit, guardrails, policy

router = APIRouter(prefix="/api/control", tags=["control"])

TEMPLATES: list[dict[str, Any]] = [
    {
        "name": "Block prompt injection",
        "description": "Reject requests containing common jailbreak / injection phrases.",
        "rule_type": "prompt_injection", "params": {}, "action": "deny", "stage": "pre",
    },
    {
        "name": "Redact personal data",
        "description": "Mask emails, phone numbers, cards, IBANs and national IDs before they reach any model.",
        "rule_type": "pii", "params": {"types": guardrails.DEFAULT_PII_TYPES}, "action": "redact", "stage": "pre",
    },
    {
        "name": "Personal data stays on-premise",
        "description": "If a prompt contains personal data, steer it to a private (local) model.",
        "rule_type": "pii", "params": {"types": guardrails.DEFAULT_PII_TYPES}, "action": "steer",
        "action_params": {"private_only": True}, "stage": "pre",
    },
    {
        "name": "Block secrets",
        "description": "Stop API keys, tokens and private keys from leaking to model providers.",
        "rule_type": "secrets", "params": {}, "action": "deny", "stage": "pre",
    },
    {
        "name": "Approved models only",
        "description": "Only allow an explicit list of models.",
        "rule_type": "model_allowlist", "params": {"models": ["sovereign-echo"]}, "action": "deny", "stage": "pre",
    },
    {
        "name": "EU data residency",
        "description": "Only EU-hosted or private models may process requests.",
        "rule_type": "data_residency", "params": {"allowed_regions": ["eu"]}, "action": "steer",
        "action_params": {"private_only": True}, "stage": "pre",
    },
    {
        "name": "Team monthly budget",
        "description": "When a team exceeds its monthly budget, steer it to the cheapest model.",
        "rule_type": "budget", "params": {"limit_usd": 100, "period": "month", "per": "team"}, "action": "steer",
        "action_params": {"strategy": "cheapest"}, "stage": "pre",
    },
    {
        "name": "Blocked topics",
        "description": "Deny requests mentioning specific terms.",
        "rule_type": "keyword", "params": {"keywords": ["project-x-confidential"], "patterns": []},
        "action": "deny", "stage": "pre",
    },
    {
        "name": "Limit request size",
        "description": "Reject huge prompts and cap output length.",
        "rule_type": "max_tokens", "params": {"max_input_tokens": 16000, "max_output_tokens": 2048},
        "action": "deny", "stage": "pre",
    },
    {
        "name": "Redact personal data in responses",
        "description": "Mask PII that a model includes in its answer.",
        "rule_type": "pii", "params": {"types": guardrails.DEFAULT_PII_TYPES}, "action": "redact", "stage": "post",
    },
    {
        "name": "Suspend a user",
        "description": "Deny all requests from specific users, teams, projects or agents.",
        "rule_type": "subject", "params": {"users": ["suspended-user"]}, "action": "deny", "stage": "pre",
    },
]


class PolicyIn(BaseModel):
    name: str
    description: str | None = None
    enabled: bool = True
    priority: int = 100
    stage: str = "pre"
    mode: str = "enforce"
    rule_type: str
    params: dict[str, Any] = {}
    action: str = "deny"
    action_params: dict[str, Any] = {}
    scope: dict[str, Any] = {}


def _validate(body: PolicyIn) -> None:
    if body.rule_type not in policy.MATCHERS:
        raise HTTPException(422, f"rule_type must be one of {policy.RULE_TYPES}")
    if body.action not in policy.ACTIONS:
        raise HTTPException(422, f"action must be one of {policy.ACTIONS}")
    if body.stage not in {"pre", "post"}:
        raise HTTPException(422, "stage must be 'pre' or 'post'")
    if body.mode not in {"enforce", "monitor"}:
        raise HTTPException(422, "mode must be 'enforce' or 'monitor'")
    if body.action == "redact" and body.rule_type != "pii":
        raise HTTPException(422, "The redact action is only supported for pii rules")
    if body.action == "steer" and not body.action_params:
        raise HTTPException(422, "steer needs action_params: {target} | {private_only: true} | {strategy}")


def _policy_dict(p: Policy) -> dict[str, Any]:
    return {
        "id": p.id, "name": p.name, "description": p.description, "enabled": p.enabled, "priority": p.priority,
        "stage": p.stage, "mode": p.mode, "rule_type": p.rule_type, "params": p.params, "action": p.action,
        "action_params": p.action_params, "scope": p.scope,
        "created_at": p.created_at.isoformat() if p.created_at else None,
    }


@router.get("/policies")
def list_policies(db: Session = Depends(get_db), _: str = Depends(require_admin)):
    rows = db.scalars(select(Policy).order_by(Policy.stage.desc(), Policy.priority, Policy.id)).all()
    return {
        "policies": [_policy_dict(p) for p in rows],
        "rule_types": policy.RULE_TYPES,
        "actions": policy.ACTIONS,
        "pii_types": list(guardrails.PII_DETECTORS),
    }


@router.get("/policy-templates")
def templates(_: str = Depends(require_admin)):
    return TEMPLATES


@router.post("/policies")
def create_policy(body: PolicyIn, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    _validate(body)
    row = Policy(**body.model_dump())
    db.add(row)
    db.flush()
    audit.config_change(db, actor, "created", "policy", row.id, body.model_dump())
    db.commit()
    return _policy_dict(row)


@router.put("/policies/{policy_id}")
def update_policy(policy_id: int, body: PolicyIn, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    _validate(body)
    row = db.get(Policy, policy_id)
    if row is None:
        raise HTTPException(404, "Policy not found")
    for key, value in body.model_dump().items():
        setattr(row, key, value)
    audit.config_change(db, actor, "updated", "policy", policy_id, body.model_dump())
    db.commit()
    return _policy_dict(row)


@router.delete("/policies/{policy_id}")
def delete_policy(policy_id: int, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    row = db.get(Policy, policy_id)
    if row is None:
        raise HTTPException(404, "Policy not found")
    db.delete(row)
    audit.config_change(db, actor, "deleted", "policy", policy_id, {"name": row.name})
    db.commit()
    return {"ok": True}


class TestIn(BaseModel):
    prompt: str
    model: str = "auto"
    user: str | None = None
    team: str | None = None
    project: str | None = None
    agent: str | None = None


@router.post("/policies/test")
def test_policies(body: TestIn, db: Session = Depends(get_db), _: str = Depends(require_admin)):
    """Dry-run: what would the policy engine do with this prompt? Nothing is logged."""
    ctx = RequestContext(
        requested_model=body.model, user_id=body.user, team=body.team, project=body.project, agent=body.agent
    )
    messages = [{"role": "user", "content": body.prompt}]
    try:
        route = routing.route(db, ctx, messages)
        endpoint = route.endpoint
    except routing.NoModelAvailable:
        endpoint = None
    decision = policy.evaluate(db, policy.PolicyInput(ctx, "pre", messages, endpoint=endpoint))
    sent = (decision.messages or messages)[0].get("content")
    return {
        "model": endpoint.name if endpoint else None,
        "blocked": decision.blocked,
        "block_reason": decision.block_reason,
        "steer": decision.steer,
        "redacted_prompt": sent if sent != body.prompt else None,
        "max_tokens": decision.max_tokens,
        "hits": [h.to_dict() for h in decision.hits],
    }


# --------------------------------------------------------------------------- #
# Audit log
# --------------------------------------------------------------------------- #
@router.get("/audit")
def audit_log(
    limit: int = 100,
    offset: int = 0,
    event_type: str | None = None,
    action: str | None = None,
    mode: str | None = None,
    trace_id: str | None = None,
    db: Session = Depends(get_db),
    _: str = Depends(require_admin),
):
    query = select(AuditLog)
    for column, value in (("event_type", event_type), ("action", action), ("mode", mode), ("trace_id", trace_id)):
        if value:
            query = query.where(getattr(AuditLog, column) == value)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(AuditLog.id.desc()).offset(offset).limit(min(limit, 500))).all()
    return {
        "total": total,
        "items": [
            {
                "id": a.id, "created_at": a.created_at.isoformat() if a.created_at else None,
                "event_type": a.event_type, "action": a.action, "mode": a.mode, "actor": a.actor,
                "trace_id": a.trace_id, "policy_id": a.policy_id, "policy_name": a.policy_name,
                "subject": a.subject, "details": a.details,
            }
            for a in rows
        ],
    }


# --------------------------------------------------------------------------- #
# Virtual API keys
# --------------------------------------------------------------------------- #
class KeyIn(BaseModel):
    name: str
    user_id: str | None = None
    team: str | None = None
    project: str | None = None


def _key_dict(k: ApiKey) -> dict[str, Any]:
    return {
        "id": k.id, "name": k.name, "prefix": k.prefix, "user_id": k.user_id, "team": k.team,
        "project": k.project, "enabled": k.enabled,
        "created_at": k.created_at.isoformat() if k.created_at else None,
        "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
    }


@router.get("/keys")
def list_keys(db: Session = Depends(get_db), _: str = Depends(require_admin)):
    return [_key_dict(k) for k in db.scalars(select(ApiKey).order_by(ApiKey.id.desc())).all()]


@router.post("/keys")
def create_key(body: KeyIn, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    raw, prefix, digest = generate_key()
    row = ApiKey(name=body.name, prefix=prefix, key_hash=digest, user_id=body.user_id, team=body.team, project=body.project)
    db.add(row)
    db.flush()
    audit.config_change(db, actor, "created", "api_key", row.id, {"name": body.name, "prefix": prefix})
    db.commit()
    return {**_key_dict(row), "key": raw}  # the raw key is shown exactly once


@router.delete("/keys/{key_id}")
def revoke_key(key_id: int, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    row = db.get(ApiKey, key_id)
    if row is None:
        raise HTTPException(404, "Key not found")
    row.enabled = False
    audit.config_change(db, actor, "revoked", "api_key", key_id, {"prefix": row.prefix})
    db.commit()
    return {"ok": True}
