"""ORM models — the single source of truth for every module.

Atlas      Trace, Span
Foundry    ModelEndpoint, RoutingRule, Dataset, DatasetItem, EvalRun, EvalResult
Control    Policy, AuditLog, ApiKey
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id() -> str:
    return uuid.uuid4().hex


# --------------------------------------------------------------------------- #
# Atlas — tracing
# --------------------------------------------------------------------------- #
class Trace(Base):
    """One LLM / agent interaction (a gateway request or an ingested event)."""

    __tablename__ = "traces"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)

    # "managed" = went through the gateway, "observe" = reported by a connector.
    path: Mapped[str] = mapped_column(String(16), default="managed", index=True)
    source: Mapped[str] = mapped_column(String(64), default="gateway")
    operation: Mapped[str] = mapped_column(String(32), default="chat")

    # Who / what
    session_id: Mapped[str | None] = mapped_column(String(128), index=True)
    user_id: Mapped[str | None] = mapped_column(String(128), index=True)
    team: Mapped[str | None] = mapped_column(String(128), index=True)
    project: Mapped[str | None] = mapped_column(String(128), index=True)
    agent: Mapped[str | None] = mapped_column(String(128), index=True)
    task: Mapped[str | None] = mapped_column(String(64))

    # Model resolution
    requested_model: Mapped[str | None] = mapped_column(String(128))
    model: Mapped[str | None] = mapped_column(String(128), index=True)
    provider: Mapped[str | None] = mapped_column(String(64))
    route_rule: Mapped[str | None] = mapped_column(String(128))
    route_reason: Mapped[str | None] = mapped_column(Text)

    # Outcome
    status: Mapped[str] = mapped_column(String(16), default="success", index=True)  # success|error|blocked
    error: Mapped[str | None] = mapped_column(Text)
    outcome: Mapped[str | None] = mapped_column(String(16))  # user feedback: positive|negative
    score: Mapped[float | None] = mapped_column(Float)

    # Usage
    prompt_tokens: Mapped[int] = mapped_column(Integer, default=0)
    completion_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0)
    ttft_ms: Mapped[float | None] = mapped_column(Float)

    # Content (subject to privacy settings)
    input: Mapped[Any] = mapped_column(JSON, default=list)
    output: Mapped[str | None] = mapped_column(Text)
    tool_calls: Mapped[Any] = mapped_column(JSON, default=list)
    policy_actions: Mapped[Any] = mapped_column(JSON, default=list)
    metadata_: Mapped[Any] = mapped_column("metadata", JSON, default=dict)

    spans: Mapped[list["Span"]] = relationship(
        back_populates="trace", cascade="all, delete-orphan", order_by="Span.start_time"
    )

    __table_args__ = (Index("ix_traces_created_model", "created_at", "model"),)


class Span(Base):
    """A step inside a trace: policy check, routing, LLM call, tool call, agent step…"""

    __tablename__ = "spans"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)
    trace_id: Mapped[str] = mapped_column(ForeignKey("traces.id", ondelete="CASCADE"), index=True)
    parent_id: Mapped[str | None] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(128))
    kind: Mapped[str] = mapped_column(String(32), default="internal")  # llm|tool|agent|policy|route|retrieval
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[str] = mapped_column(String(16), default="ok")
    attributes: Mapped[Any] = mapped_column(JSON, default=dict)

    trace: Mapped[Trace] = relationship(back_populates="spans")


# --------------------------------------------------------------------------- #
# Foundry — model catalog, routing, evaluation
# --------------------------------------------------------------------------- #
class ModelEndpoint(Base):
    """A model that the gateway can route to (cloud, Ollama, vLLM or built-in)."""

    __tablename__ = "model_endpoints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)  # public alias clients use
    litellm_model: Mapped[str] = mapped_column(String(256))  # e.g. "openai/gpt-4o-mini"
    provider: Mapped[str] = mapped_column(String(64))  # openai|anthropic|ollama|vllm|local|…
    api_base: Mapped[str | None] = mapped_column(String(256))
    api_key_env: Mapped[str | None] = mapped_column(String(64))  # env var holding the key
    is_private: Mapped[bool] = mapped_column(Boolean, default=False)  # data never leaves your infra
    region: Mapped[str | None] = mapped_column(String(32))
    input_cost_per_mtok: Mapped[float] = mapped_column(Float, default=0.0)
    output_cost_per_mtok: Mapped[float] = mapped_column(Float, default=0.0)
    quality: Mapped[float] = mapped_column(Float, default=0.5)  # 0..1, updated by evaluations
    context_window: Mapped[int] = mapped_column(Integer, default=8192)
    tags: Mapped[Any] = mapped_column(JSON, default=list)  # e.g. ["code", "fast", "long-context"]
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class RoutingRule(Base):
    """Rule-based routing: first enabled rule (by priority) whose match succeeds wins."""

    __tablename__ = "routing_rules"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[int] = mapped_column(Integer, default=100)  # lower runs first
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # match: {"tasks": [...], "teams": [...], "projects": [...], "agents": [...],
    #         "requested_models": [...], "min_tokens": int, "max_tokens": int,
    #         "keywords": [...]}
    match: Mapped[Any] = mapped_column(JSON, default=dict)
    # strategy: fixed | cheapest | fastest | best_quality | balanced
    strategy: Mapped[str] = mapped_column(String(32), default="balanced")
    # params: {"target": "model", "candidates": [...], "min_quality": 0.6,
    #          "private_only": bool, "fallbacks": [...]}
    params: Mapped[Any] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Dataset(Base):
    __tablename__ = "datasets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    items: Mapped[list["DatasetItem"]] = relationship(
        back_populates="dataset", cascade="all, delete-orphan"
    )


class DatasetItem(Base):
    __tablename__ = "dataset_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"), index=True)
    input: Mapped[Any] = mapped_column(JSON)  # list of chat messages
    expected: Mapped[str | None] = mapped_column(Text)
    source_trace_id: Mapped[str | None] = mapped_column(String(32))
    metadata_: Mapped[Any] = mapped_column("metadata", JSON, default=dict)

    dataset: Mapped[Dataset] = relationship(back_populates="items")


class EvalRun(Base):
    __tablename__ = "eval_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    dataset_id: Mapped[int] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"))
    models: Mapped[Any] = mapped_column(JSON)  # list of model names
    scorers: Mapped[Any] = mapped_column(JSON)  # list of scorer names
    judge_model: Mapped[str | None] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), default="queued")  # queued|running|done|failed
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    summary: Mapped[Any] = mapped_column(JSON, default=dict)  # {model: {scorer: avg, latency, cost}}
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    results: Mapped[list["EvalResult"]] = relationship(
        back_populates="run", cascade="all, delete-orphan"
    )


class EvalResult(Base):
    __tablename__ = "eval_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("eval_runs.id", ondelete="CASCADE"), index=True)
    item_id: Mapped[int] = mapped_column(Integer)
    model: Mapped[str] = mapped_column(String(128))
    output: Mapped[str | None] = mapped_column(Text)
    scores: Mapped[Any] = mapped_column(JSON, default=dict)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    error: Mapped[str | None] = mapped_column(Text)

    run: Mapped[EvalRun] = relationship(back_populates="results")


# --------------------------------------------------------------------------- #
# Control — policies, audit, keys
# --------------------------------------------------------------------------- #
class Policy(Base):
    """A guardrail evaluated before (stage=pre) or after (stage=post) the model call."""

    __tablename__ = "policies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    description: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    priority: Mapped[int] = mapped_column(Integer, default=100)
    stage: Mapped[str] = mapped_column(String(8), default="pre")  # pre|post
    # enforce = apply the action; monitor = only record what would have happened
    mode: Mapped[str] = mapped_column(String(16), default="enforce")
    # See control/policy.py for the list of rule types and their params.
    rule_type: Mapped[str] = mapped_column(String(32))
    params: Mapped[Any] = mapped_column(JSON, default=dict)
    # allow | deny | steer | redact | warn
    action: Mapped[str] = mapped_column(String(16), default="deny")
    action_params: Mapped[Any] = mapped_column(JSON, default=dict)
    # scope: {"users": [], "teams": [], "projects": [], "agents": []}; empty = everyone
    scope: Mapped[Any] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditLog(Base):
    """Append-only record of every intervention and every configuration change."""

    __tablename__ = "audit_log"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    event_type: Mapped[str] = mapped_column(String(32), index=True)  # intervention|config|access
    action: Mapped[str] = mapped_column(String(32))
    mode: Mapped[str | None] = mapped_column(String(16))  # enforce|monitor|observe
    actor: Mapped[str | None] = mapped_column(String(128))
    trace_id: Mapped[str | None] = mapped_column(String(32), index=True)
    policy_id: Mapped[int | None] = mapped_column(Integer)
    policy_name: Mapped[str | None] = mapped_column(String(128))
    subject: Mapped[Any] = mapped_column(JSON, default=dict)
    details: Mapped[Any] = mapped_column(JSON, default=dict)


class KeyValue(Base):
    """Small internal state store (e.g. one-time seeding flags)."""

    __tablename__ = "kv_store"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON, default=dict)


class ApiKey(Base):
    """Virtual API key. Binds requests to a user/team/project identity."""

    __tablename__ = "api_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    prefix: Mapped[str] = mapped_column(String(16))
    key_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[str | None] = mapped_column(String(128))
    team: Mapped[str | None] = mapped_column(String(128))
    project: Mapped[str | None] = mapped_column(String(128))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
