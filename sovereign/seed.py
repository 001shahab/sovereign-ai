"""First-run defaults: model catalog, routing rules, policies and demo traffic.

Defaults are inserted once (tracked in ``kv_store``). Demo traffic is tagged
``source="demo"`` and can be removed from Settings → Demo data at any time.
"""

from __future__ import annotations

import logging
import random
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, select

from .control.guardrails import DEFAULT_PII_TYPES
from .db import session_scope
from .models import (
    AuditLog, Dataset, DatasetItem, KeyValue, ModelEndpoint, Policy, RoutingRule, Span, Trace, new_id, utcnow,
)

log = logging.getLogger("sovereign.seed")

DEMO_SOURCE = "demo"
DEMO_ACTOR = "demo-seed"

# Prices are USD per 1M tokens — edit them in Foundry → Models to match your contracts.
DEFAULT_MODELS: list[dict[str, Any]] = [
    dict(name="sovereign-echo", litellm_model="sovereign/echo", provider="local", is_private=True, region="on-prem",
         quality=0.2, context_window=128000, tags=["offline", "fast", "private"]),
    dict(name="gpt-4o-mini", litellm_model="openai/gpt-4o-mini", provider="openai", api_key_env="OPENAI_API_KEY",
         region="us", input_cost_per_mtok=0.15, output_cost_per_mtok=0.60, quality=0.72, context_window=128000,
         tags=["fast", "cheap"]),
    dict(name="gpt-4o", litellm_model="openai/gpt-4o", provider="openai", api_key_env="OPENAI_API_KEY",
         region="us", input_cost_per_mtok=2.50, output_cost_per_mtok=10.0, quality=0.86, context_window=128000,
         tags=["code", "reasoning"]),
    dict(name="claude-3-5-haiku", litellm_model="anthropic/claude-3-5-haiku-latest", provider="anthropic",
         api_key_env="ANTHROPIC_API_KEY", region="us", input_cost_per_mtok=0.80, output_cost_per_mtok=4.0,
         quality=0.75, context_window=200000, tags=["fast"]),
    dict(name="claude-sonnet-4", litellm_model="anthropic/claude-sonnet-4-20250514", provider="anthropic",
         api_key_env="ANTHROPIC_API_KEY", region="us", input_cost_per_mtok=3.0, output_cost_per_mtok=15.0,
         quality=0.9, context_window=200000, tags=["code", "reasoning", "long-context"]),
    dict(name="gemini-2.0-flash", litellm_model="gemini/gemini-2.0-flash", provider="gemini",
         api_key_env="GEMINI_API_KEY", region="us", input_cost_per_mtok=0.10, output_cost_per_mtok=0.40,
         quality=0.74, context_window=1000000, tags=["fast", "cheap", "long-context"]),
    dict(name="mistral-small", litellm_model="mistral/mistral-small-latest", provider="mistral",
         api_key_env="MISTRAL_API_KEY", region="eu", input_cost_per_mtok=0.20, output_cost_per_mtok=0.60,
         quality=0.68, context_window=32000, tags=["eu", "cheap"]),
    dict(name="mistral-large", litellm_model="mistral/mistral-large-latest", provider="mistral",
         api_key_env="MISTRAL_API_KEY", region="eu", input_cost_per_mtok=2.0, output_cost_per_mtok=6.0,
         quality=0.82, context_window=128000, tags=["eu", "reasoning"]),
]

DEFAULT_RULES: list[dict[str, Any]] = [
    dict(name="Code → best quality", priority=10, strategy="best_quality",
         description="Coding tasks go to the highest-quality available model.",
         match={"tasks": ["code"]}, params={"min_quality": 0.7}),
    dict(name="Bulk text → cheapest", priority=20, strategy="cheapest",
         description="Summaries, extraction and classification go to the cheapest capable model.",
         match={"tasks": ["summarize", "extract", "classify", "translate"]}, params={"min_quality": 0.6}),
    dict(name="Interactive chat → fastest", priority=30, strategy="fastest",
         description="Short conversational turns go to the lowest-latency model.",
         match={"tasks": ["chat"], "max_tokens": 2000}, params={}),
    dict(name="Default → balanced", priority=1000, strategy="balanced",
         description="Everything else: best blend of quality, cost and latency.", match={}, params={}),
]

DEFAULT_POLICIES: list[dict[str, Any]] = [
    dict(name="Block prompt injection", priority=10, stage="pre", rule_type="prompt_injection", action="deny",
         description="Reject common jailbreak / injection attempts."),
    dict(name="Block secrets", priority=15, stage="pre", rule_type="secrets", action="deny",
         description="Stop API keys, tokens and private keys from leaving the organisation."),
    dict(name="Redact personal data", priority=20, stage="pre", rule_type="pii", action="redact",
         params={"types": DEFAULT_PII_TYPES},
         description="Mask emails, phones, cards, IBANs and national IDs before any model sees them."),
    dict(name="Confidential project stays on-premise", priority=30, stage="pre", rule_type="data_residency",
         action="steer", params={"private_only": True}, action_params={"private_only": True},
         scope={"projects": ["confidential"]},
         description="Requests from the 'confidential' project may only use private models."),
    dict(name="Team monthly budget", priority=40, stage="pre", rule_type="budget", action="steer", mode="monitor",
         params={"limit_usd": 250, "period": "month", "per": "team"}, action_params={"strategy": "cheapest"},
         description="Monitor teams above $250/month; switch to enforce to steer them to the cheapest model."),
    dict(name="Limit request size", priority=50, stage="pre", rule_type="max_tokens", action="deny",
         params={"max_input_tokens": 32000, "max_output_tokens": 4096},
         description="Reject very large prompts and cap response length."),
    dict(name="Redact personal data in responses", priority=10, stage="post", rule_type="pii", action="redact",
         params={"types": DEFAULT_PII_TYPES}, description="Mask PII a model includes in its answer."),
    dict(name="Approved models only", priority=5, stage="pre", rule_type="model_allowlist", action="deny",
         enabled=False, params={"models": ["sovereign-echo", "gpt-4o-mini", "mistral-small"]},
         description="Example allowlist (disabled). Enable to restrict which models may be used."),
]


def _flag(db, key: str) -> bool:
    return db.get(KeyValue, key) is not None


def _set_flag(db, key: str) -> None:
    db.merge(KeyValue(key=key, value={"at": utcnow().isoformat()}))


def seed_defaults() -> None:
    with session_scope() as db:
        if _flag(db, "defaults_seeded"):
            return
        existing = {m.name for m in db.scalars(select(ModelEndpoint)).all()}
        db.add_all(ModelEndpoint(**m) for m in DEFAULT_MODELS if m["name"] not in existing)
        db.add_all(RoutingRule(**r) for r in DEFAULT_RULES)
        db.add_all(Policy(**p) for p in DEFAULT_POLICIES)
        _set_flag(db, "defaults_seeded")
        log.info("Seeded default models, routing rules and policies")


# --------------------------------------------------------------------------- #
# Demo traffic
# --------------------------------------------------------------------------- #
PEOPLE = {
    "alice": ("research", ["analytics", "confidential"], "research-assistant"),
    "grace": ("research", ["analytics"], "research-assistant"),
    "bob": ("engineering", ["copilot"], "code-reviewer"),
    "eve": ("engineering", ["copilot"], None),
    "carol": ("support", ["helpdesk-bot"], "support-agent"),
    "frank": ("support", ["helpdesk-bot"], "support-agent"),
    "dan": ("marketing", ["content-studio"], None),
}

PROMPTS = {
    "code": ["Refactor this Python function to be async and add type hints.", "Why does this SQL query time out on large tables?",
             "Write a regex that validates Estonian personal ID codes.", "Review this TypeScript React hook for bugs."],
    "summarize": ["Summarize this customer call transcript in 5 bullet points.", "TL;DR of the attached quarterly report.",
                  "Summarize the key points of the EU AI Act for our product team."],
    "chat": ["What's our refund policy for annual plans?", "Draft a friendly reply to a customer asking about delivery times.",
             "Explain vector databases to a non-technical manager."],
    "extract": ["Extract invoice number, date and total as JSON.", "Parse these support tickets into structured fields."],
    "classify": ["Classify the sentiment of these 20 reviews.", "Categorize this ticket: billing, technical or account?"],
    "reasoning": ["Plan a step-by-step migration from MySQL to PostgreSQL.", "Analyze the trade-offs of on-prem vs cloud LLM hosting."],
}

TASK_BY_TEAM = {
    "engineering": ["code", "code", "code", "reasoning", "chat"],
    "support": ["chat", "chat", "summarize", "classify", "extract"],
    "research": ["summarize", "reasoning", "extract", "chat"],
    "marketing": ["chat", "summarize", "classify"],
}

MODEL_BY_TASK = {
    "code": ["claude-sonnet-4", "gpt-4o", "gpt-4o"],
    "reasoning": ["claude-sonnet-4", "gpt-4o", "mistral-large"],
    "summarize": ["gpt-4o-mini", "gemini-2.0-flash", "mistral-small"],
    "extract": ["gpt-4o-mini", "gemini-2.0-flash"],
    "classify": ["gpt-4o-mini", "gemini-2.0-flash", "claude-3-5-haiku"],
    "chat": ["gpt-4o-mini", "claude-3-5-haiku", "gpt-4o-mini"],
}

LATENCY = {
    "sovereign-echo": (20, 80), "gpt-4o-mini": (550, 1400), "gpt-4o": (1200, 3400), "claude-3-5-haiku": (500, 1300),
    "claude-sonnet-4": (1500, 4200), "gemini-2.0-flash": (350, 950), "mistral-small": (450, 1200),
    "mistral-large": (1100, 2800),
}

TOOLS = {
    "support-agent": ["search_knowledge_base", "lookup_order", "create_ticket"],
    "code-reviewer": ["read_file", "run_tests", "post_review_comment"],
    "research-assistant": ["web_search", "fetch_url", "query_warehouse"],
}


def seed_demo_traffic(force: bool = False) -> int:
    with session_scope() as db:
        if not force and _flag(db, "demo_seeded"):
            return 0
        prices = {m.name: m for m in db.scalars(select(ModelEndpoint)).all()}
        policies = {p.name: p for p in db.scalars(select(Policy)).all()}
        rng = random.Random(7)
        now = utcnow()
        created = 0

        def make_session(start, user: str, live: bool = False) -> None:
            nonlocal created
            team, projects, agent = PEOPLE[user]
            project = rng.choice(projects)
            session_id = f"sess-{new_id()[:10]}"
            turns = rng.randint(2, 4) if live else rng.randint(1, 7)
            t = start
            for _ in range(turns):
                if t > now:
                    break
                task = rng.choice(TASK_BY_TEAM[team])
                model = "mistral-large" if project == "confidential" else rng.choice(MODEL_BY_TASK[task])
                if rng.random() < 0.04:
                    model = "sovereign-echo"
                prompt = rng.choice(PROMPTS[task])
                pt = rng.randint(150, 900) + (rng.randint(500, 3500) if task in {"summarize", "code"} else 0)
                ct = rng.randint(40, 700)
                lo, hi = LATENCY[model]
                latency = rng.uniform(lo, hi) * (1 + ct / 1500)
                status, error, actions = "success", None, []
                roll = rng.random()
                if roll < 0.025:
                    status, error, ct = "error", "Upstream timeout after 60s", 0
                elif roll < 0.045:
                    pol = rng.choice(["Block prompt injection", "Block secrets"])
                    status, error, ct, latency = "blocked", f"{pol}: policy violation", 0, rng.uniform(3, 12)
                    actions.append({"policy": pol, "action": "deny", "mode": "enforce", "stage": "pre",
                                    "reason": "pattern detected", "rule_type": policies[pol].rule_type if pol in policies else ""})
                elif roll < 0.12:
                    actions.append({"policy": "Redact personal data", "action": "redact", "mode": "enforce",
                                    "stage": "pre", "reason": "personal data detected: email", "rule_type": "pii"})
                if project == "confidential" and status == "success" and rng.random() < 0.5:
                    actions.append({"policy": "Confidential project stays on-premise", "action": "steer",
                                    "mode": "enforce", "stage": "pre", "reason": "model is not private", "rule_type": "data_residency"})
                ep = prices.get(model)
                cost = (pt * ep.input_cost_per_mtok + ct * ep.output_cost_per_mtok) / 1e6 if ep else 0.0
                trace_id = new_id()
                tool_calls = []
                if agent and status == "success" and rng.random() < 0.6:
                    tool_calls = [{"id": f"call_{new_id()[:8]}", "name": rng.choice(TOOLS[agent]), "arguments": "{}"}
                                  for _ in range(rng.randint(1, 3))]
                outcome = None
                if status == "success" and rng.random() < 0.3:
                    outcome = "positive" if rng.random() < 0.82 else "negative"
                trace = Trace(
                    id=trace_id, created_at=t, path="managed" if rng.random() < 0.85 else "observe",
                    source=DEMO_SOURCE, session_id=session_id, user_id=user, team=team, project=project,
                    agent=agent, task=task, requested_model="auto" if rng.random() < 0.7 else model, model=model,
                    provider=ep.provider if ep else None, status=status, error=error, outcome=outcome,
                    prompt_tokens=pt, completion_tokens=ct, total_tokens=pt + ct, cost_usd=round(cost, 6),
                    latency_ms=round(latency, 1), input=[{"role": "user", "content": prompt}],
                    output=None if status != "success" else f"[demo response from {model}]",
                    tool_calls=tool_calls, policy_actions=actions, route_rule=None,
                    route_reason=f"demo: task={task}", metadata_={"demo": True},
                )
                db.add(trace)
                offset = 0.0
                for name, kind, dur in (("route", "route", rng.uniform(0.3, 2)), ("policy.pre", "policy", rng.uniform(0.5, 4))):
                    db.add(Span(trace_id=trace_id, name=name, kind=kind, start_time=t + timedelta(milliseconds=offset), duration_ms=round(dur, 2)))
                    offset += dur
                if status != "blocked":
                    db.add(Span(trace_id=trace_id, name=f"llm {model}", kind="llm", start_time=t + timedelta(milliseconds=offset),
                                duration_ms=round(latency - offset, 1), status="error" if status == "error" else "ok"))
                for call in tool_calls:
                    db.add(Span(trace_id=trace_id, name=f"tool {call['name']}", kind="tool",
                                start_time=t + timedelta(milliseconds=latency), duration_ms=round(rng.uniform(40, 900), 1)))
                for action in actions:
                    pol = policies.get(action["policy"])
                    db.add(AuditLog(created_at=t, event_type="intervention", action=action["action"], mode=action["mode"],
                                    actor=DEMO_ACTOR, trace_id=trace_id, policy_id=pol.id if pol else None,
                                    policy_name=action["policy"], subject={"user": user, "team": team, "project": project},
                                    details={"reason": action["reason"], "stage": "pre", "model": model, "demo": True}))
                created += 1
                t += timedelta(seconds=rng.randint(20, 240) if live else rng.randint(30, 900))

        # A week of history, weighted towards working hours.
        for day in range(7, 0, -1):
            for _ in range(rng.randint(14, 24)):
                hour = rng.choice([8, 9, 10, 10, 11, 13, 14, 14, 15, 16, 17, 19])
                start = (now - timedelta(days=day)).replace(hour=hour, minute=rng.randint(0, 59), second=rng.randint(0, 59))
                make_session(start, rng.choice(list(PEOPLE)))
        # Today so far + a few live sessions in the active window.
        for _ in range(12):
            make_session(now - timedelta(minutes=rng.randint(30, 600)), rng.choice(list(PEOPLE)))
        for user in ["carol", "bob", "alice", "frank"]:
            make_session(now - timedelta(minutes=rng.randint(2, 10)), user, live=True)

        dataset = Dataset(name="Support FAQ (demo)", description="Demo dataset")
        for question, answer in [
            ("How long do refunds take?", "Refunds are processed within 5 business days."),
            ("Can I change my plan mid-cycle?", "Yes, plan changes are prorated."),
            ("Where is your data stored?", "All data is stored in the EU."),
            ("Do you offer an on-premise version?", "Yes, Sovereign AI can be fully self-hosted."),
            ("How do I reset my password?", "Use the 'Forgot password' link on the sign-in page."),
            ("Is there an API?", "Yes, an OpenAI-compatible API is available."),
        ]:
            dataset.items.append(DatasetItem(input=[{"role": "user", "content": question}], expected=answer))
        db.add(dataset)
        _set_flag(db, "demo_seeded")
        log.info("Seeded %d demo traces", created)
        return created


def clear_demo_data() -> dict[str, int]:
    with session_scope() as db:
        ids = [i for (i,) in db.execute(select(Trace.id).where(Trace.source == DEMO_SOURCE)).all()]
        spans = traces = 0
        for chunk in range(0, len(ids), 500):
            batch = ids[chunk:chunk + 500]
            spans += db.execute(delete(Span).where(Span.trace_id.in_(batch))).rowcount or 0
            traces += db.execute(delete(Trace).where(Trace.id.in_(batch))).rowcount or 0
        audits = db.execute(delete(AuditLog).where(AuditLog.actor == DEMO_ACTOR)).rowcount or 0
        datasets = db.scalars(select(Dataset).where(Dataset.description == "Demo dataset")).all()
        for d in datasets:
            db.delete(d)
        return {"traces": traces, "spans": spans, "audit_entries": audits, "datasets": len(datasets)}
