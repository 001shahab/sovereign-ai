"""Foundry API — model catalog, routing rules, simulator, datasets and evaluations."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..context import RequestContext
from ..control import audit
from ..db import get_db
from ..models import Dataset, DatasetItem, EvalResult, EvalRun, ModelEndpoint, RoutingRule, Trace
from ..security import require_admin
from . import evaluation, routing
from .catalog import discover_private_models, list_endpoints, provider_health, to_endpoint

router = APIRouter(prefix="/api/foundry", tags=["foundry"])


# --------------------------------------------------------------------------- #
# Model catalog
# --------------------------------------------------------------------------- #
class ModelIn(BaseModel):
    name: str
    litellm_model: str
    provider: str
    api_base: str | None = None
    api_key_env: str | None = None
    is_private: bool = False
    region: str | None = None
    input_cost_per_mtok: float = 0.0
    output_cost_per_mtok: float = 0.0
    quality: float = Field(0.5, ge=0, le=1)
    context_window: int = 8192
    tags: list[str] = []
    enabled: bool = True


@router.get("/models")
def list_models(db: Session = Depends(get_db), _: str = Depends(require_admin)):
    return {"models": [e.to_dict() for e in list_endpoints(db)], "health": provider_health()}


@router.post("/models")
def create_model(body: ModelIn, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    if db.scalar(select(ModelEndpoint).where(ModelEndpoint.name == body.name)):
        raise HTTPException(409, "A model with this name already exists")
    row = ModelEndpoint(**body.model_dump())
    db.add(row)
    db.flush()
    audit.config_change(db, actor, "created", "model", row.id, body.model_dump())
    db.commit()
    return to_endpoint(row).to_dict()


@router.put("/models/{model_id}")
def update_model(model_id: int, body: ModelIn, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    row = db.get(ModelEndpoint, model_id)
    if row is None:
        raise HTTPException(404, "Model not found")
    for key, value in body.model_dump().items():
        setattr(row, key, value)
    audit.config_change(db, actor, "updated", "model", model_id, body.model_dump())
    db.commit()
    return to_endpoint(row).to_dict()


@router.delete("/models/{model_id}")
def delete_model(model_id: int, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    row = db.get(ModelEndpoint, model_id)
    if row is None:
        raise HTTPException(404, "Model not found")
    db.delete(row)
    audit.config_change(db, actor, "deleted", "model", model_id, {"name": row.name})
    db.commit()
    return {"ok": True}


@router.post("/models/discover")
async def discover(_: str = Depends(require_admin)):
    """Probe Ollama / vLLM and register newly found private models."""
    return await discover_private_models()


# --------------------------------------------------------------------------- #
# Routing rules
# --------------------------------------------------------------------------- #
class RuleIn(BaseModel):
    name: str
    description: str | None = None
    priority: int = 100
    enabled: bool = True
    match: dict[str, Any] = {}
    strategy: str = "balanced"
    params: dict[str, Any] = {}


def _rule_dict(r: RoutingRule) -> dict[str, Any]:
    return {
        "id": r.id, "name": r.name, "description": r.description, "priority": r.priority,
        "enabled": r.enabled, "match": r.match, "strategy": r.strategy, "params": r.params,
    }


@router.get("/routes")
def list_routes(db: Session = Depends(get_db), _: str = Depends(require_admin)):
    rules = db.scalars(select(RoutingRule).order_by(RoutingRule.priority, RoutingRule.id)).all()
    return {"rules": [_rule_dict(r) for r in rules], "strategies": routing.STRATEGIES, "tasks": routing.TASKS}


@router.post("/routes")
def create_route(body: RuleIn, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    if body.strategy not in routing.STRATEGIES:
        raise HTTPException(422, f"strategy must be one of {routing.STRATEGIES}")
    row = RoutingRule(**body.model_dump())
    db.add(row)
    db.flush()
    audit.config_change(db, actor, "created", "routing_rule", row.id, body.model_dump())
    db.commit()
    return _rule_dict(row)


@router.put("/routes/{rule_id}")
def update_route(rule_id: int, body: RuleIn, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    row = db.get(RoutingRule, rule_id)
    if row is None:
        raise HTTPException(404, "Rule not found")
    for key, value in body.model_dump().items():
        setattr(row, key, value)
    audit.config_change(db, actor, "updated", "routing_rule", rule_id, body.model_dump())
    db.commit()
    return _rule_dict(row)


@router.delete("/routes/{rule_id}")
def delete_route(rule_id: int, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    row = db.get(RoutingRule, rule_id)
    if row is None:
        raise HTTPException(404, "Rule not found")
    db.delete(row)
    audit.config_change(db, actor, "deleted", "routing_rule", rule_id, {"name": row.name})
    db.commit()
    return {"ok": True}


class SimulateIn(BaseModel):
    prompt: str
    model: str = "auto"
    task: str | None = None
    user: str | None = None
    team: str | None = None
    project: str | None = None
    agent: str | None = None


@router.post("/routes/simulate")
def simulate(body: SimulateIn, db: Session = Depends(get_db), _: str = Depends(require_admin)):
    """Dry-run the router: which model would this request go to, and why?"""
    ctx = RequestContext(
        requested_model=body.model, task=body.task or None, user_id=body.user, team=body.team,
        project=body.project, agent=body.agent,
    )
    messages = [{"role": "user", "content": body.prompt}]
    try:
        decision = routing.route(db, ctx, messages)
    except routing.NoModelAvailable as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, **decision.to_dict()}


# --------------------------------------------------------------------------- #
# Datasets
# --------------------------------------------------------------------------- #
class ItemIn(BaseModel):
    input: list[dict[str, Any]] | str
    expected: str | None = None


class DatasetIn(BaseModel):
    name: str
    description: str | None = None
    items: list[ItemIn] = []
    jsonl: str | None = None  # optional JSONL: {"input": "...", "expected": "..."} per line


class FromTracesIn(BaseModel):
    name: str
    trace_ids: list[str] = []
    model: str | None = None
    project: str | None = None
    limit: int = 25
    use_output_as_expected: bool = True


def _messages(value: list[dict[str, Any]] | str) -> list[dict[str, Any]]:
    return [{"role": "user", "content": value}] if isinstance(value, str) else value


def _dataset_dict(d: Dataset, count: int | None = None) -> dict[str, Any]:
    return {
        "id": d.id, "name": d.name, "description": d.description,
        "created_at": d.created_at.isoformat() if d.created_at else None,
        "items": count if count is not None else len(d.items),
    }


@router.get("/datasets")
def list_datasets(db: Session = Depends(get_db), _: str = Depends(require_admin)):
    rows = db.execute(
        select(Dataset, func.count(DatasetItem.id))
        .outerjoin(DatasetItem, DatasetItem.dataset_id == Dataset.id)
        .group_by(Dataset.id)
        .order_by(Dataset.id.desc())
    ).all()
    return [_dataset_dict(d, n) for d, n in rows]


@router.post("/datasets")
def create_dataset(body: DatasetIn, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    dataset = Dataset(name=body.name, description=body.description)
    for item in body.items:
        dataset.items.append(DatasetItem(input=_messages(item.input), expected=item.expected))
    for line in (body.jsonl or "").splitlines():
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            raise HTTPException(422, f"Invalid JSONL line: {line[:80]}")
        dataset.items.append(DatasetItem(input=_messages(obj.get("input", "")), expected=obj.get("expected")))
    db.add(dataset)
    db.flush()
    audit.config_change(db, actor, "created", "dataset", dataset.id, {"name": body.name, "items": len(dataset.items)})
    db.commit()
    return _dataset_dict(dataset)


@router.post("/datasets/from-traces")
def dataset_from_traces(body: FromTracesIn, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    """Turn captured production traffic into an evaluation dataset."""
    query = select(Trace).where(Trace.status == "success", Trace.operation == "chat")
    if body.trace_ids:
        query = query.where(Trace.id.in_(body.trace_ids))
    if body.model:
        query = query.where(Trace.model == body.model)
    if body.project:
        query = query.where(Trace.project == body.project)
    traces = db.scalars(query.order_by(Trace.created_at.desc()).limit(min(body.limit, 500))).all()
    traces = [t for t in traces if t.input]
    if not traces:
        raise HTTPException(422, "No matching traces with captured content")
    dataset = Dataset(name=body.name, description=f"Sampled from {len(traces)} production traces")
    for t in traces:
        dataset.items.append(
            DatasetItem(
                input=t.input,
                expected=t.output if body.use_output_as_expected else None,
                source_trace_id=t.id,
                metadata_={"model": t.model},
            )
        )
    db.add(dataset)
    db.flush()
    audit.config_change(db, actor, "created", "dataset", dataset.id, {"name": body.name, "from_traces": len(traces)})
    db.commit()
    return _dataset_dict(dataset)


@router.get("/datasets/{dataset_id}")
def get_dataset(dataset_id: int, db: Session = Depends(get_db), _: str = Depends(require_admin)):
    d = db.get(Dataset, dataset_id)
    if d is None:
        raise HTTPException(404, "Dataset not found")
    return {
        **_dataset_dict(d),
        "rows": [{"id": i.id, "input": i.input, "expected": i.expected, "source_trace_id": i.source_trace_id} for i in d.items],
    }


@router.delete("/datasets/{dataset_id}")
def delete_dataset(dataset_id: int, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    d = db.get(Dataset, dataset_id)
    if d is None:
        raise HTTPException(404, "Dataset not found")
    db.delete(d)
    audit.config_change(db, actor, "deleted", "dataset", dataset_id, {"name": d.name})
    db.commit()
    return {"ok": True}


# --------------------------------------------------------------------------- #
# Evaluations
# --------------------------------------------------------------------------- #
class EvalIn(BaseModel):
    name: str
    dataset_id: int
    models: list[str]
    scorers: list[str] = ["similarity", "contains"]
    judge_model: str | None = None


def _run_dict(r: EvalRun) -> dict[str, Any]:
    return {
        "id": r.id, "name": r.name, "dataset_id": r.dataset_id, "models": r.models, "scorers": r.scorers,
        "judge_model": r.judge_model, "status": r.status, "progress": r.progress, "summary": r.summary,
        "error": r.error, "created_at": r.created_at.isoformat() if r.created_at else None,
        "finished_at": r.finished_at.isoformat() if r.finished_at else None,
    }


@router.get("/scorers")
def scorers(_: str = Depends(require_admin)):
    return [{"name": k, "description": v} for k, v in evaluation.SCORER_INFO.items()]


@router.get("/evals")
def list_evals(db: Session = Depends(get_db), _: str = Depends(require_admin)):
    return [_run_dict(r) for r in db.scalars(select(EvalRun).order_by(EvalRun.id.desc()).limit(100)).all()]


@router.post("/evals")
async def create_eval(body: EvalIn, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    if not db.get(Dataset, body.dataset_id):
        raise HTTPException(404, "Dataset not found")
    if not body.models:
        raise HTTPException(422, "Pick at least one model")
    unknown = [s for s in body.scorers if s not in evaluation.SCORERS]
    if unknown:
        raise HTTPException(422, f"Unknown scorers: {unknown}")
    run = EvalRun(**body.model_dump())
    db.add(run)
    db.flush()
    audit.config_change(db, actor, "started", "eval_run", run.id, body.model_dump())
    db.commit()
    evaluation.start_run(run.id)
    return _run_dict(run)


@router.get("/evals/{run_id}")
def get_eval(run_id: int, db: Session = Depends(get_db), _: str = Depends(require_admin)):
    run = db.get(EvalRun, run_id)
    if run is None:
        raise HTTPException(404, "Run not found")
    results = db.scalars(select(EvalResult).where(EvalResult.run_id == run_id).order_by(EvalResult.item_id)).all()
    return {
        **_run_dict(run),
        "results": [
            {"item_id": r.item_id, "model": r.model, "output": r.output, "scores": r.scores,
             "latency_ms": r.latency_ms, "cost_usd": r.cost_usd, "error": r.error}
            for r in results
        ],
    }


@router.post("/evals/{run_id}/apply")
def apply_eval(run_id: int, db: Session = Depends(get_db), actor: str = Depends(require_admin)):
    applied = evaluation.apply_to_catalog(run_id)
    if not applied:
        raise HTTPException(422, "Run is not finished or produced no scores")
    audit.config_change(db, actor, "applied", "eval_run", run_id, {"quality": applied})
    db.commit()
    return {"applied": applied}
