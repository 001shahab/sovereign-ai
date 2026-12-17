"""Evaluation runner.

Runs every item of a dataset against one or more models, scores the outputs
and stores per-item results plus a per-model summary. Datasets can be built by
hand, uploaded as JSONL, or sampled from captured Atlas traces.

Scorers
-------
exact_match   normalised output == expected
contains      expected text appears in the output
similarity    fuzzy string similarity (difflib ratio, 0..1)
regex         expected is a regex that must match the output
json_valid    output parses as JSON
llm_judge     a judge model grades the answer 1-10 (normalised to 0..1)

Add a scorer by writing ``async def _score_<name>(output, expected, item, run)``
and registering it in ``SCORERS``.

Applying a finished run writes each model's overall score into the catalog's
``quality`` field — which the router then uses for ``best_quality`` and
``balanced`` strategies. Evaluation feeds routing.
"""

from __future__ import annotations

import asyncio
import difflib
import json
import logging
import re
import time
from typing import Any, Awaitable, Callable

from sqlalchemy import select

from ..context import estimate_tokens, last_user_text
from ..db import session_scope
from ..gateway import providers
from ..models import DatasetItem, EvalResult, EvalRun, ModelEndpoint, utcnow
from .catalog import get_endpoint

log = logging.getLogger("sovereign.eval")


def _norm(text: str | None) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower())


async def _score_exact_match(output: str, expected: str | None, item: DatasetItem, run: EvalRun) -> float | None:
    return None if expected is None else float(_norm(output) == _norm(expected))


async def _score_contains(output: str, expected: str | None, item: DatasetItem, run: EvalRun) -> float | None:
    return None if expected is None else float(_norm(expected) in _norm(output))


async def _score_similarity(output: str, expected: str | None, item: DatasetItem, run: EvalRun) -> float | None:
    if expected is None:
        return None
    return round(difflib.SequenceMatcher(None, _norm(output), _norm(expected)).ratio(), 4)


async def _score_regex(output: str, expected: str | None, item: DatasetItem, run: EvalRun) -> float | None:
    if not expected:
        return None
    try:
        return float(re.search(expected, output or "", re.I | re.S) is not None)
    except re.error:
        return None


async def _score_json_valid(output: str, expected: str | None, item: DatasetItem, run: EvalRun) -> float | None:
    text = (output or "").strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        text = fenced.group(1)
    try:
        json.loads(text)
        return 1.0
    except ValueError:
        return 0.0


JUDGE_PROMPT = """You are a strict evaluator. Grade the ASSISTANT ANSWER to the USER QUESTION.
{reference}
Score from 1 (useless or wrong) to 10 (complete, correct and concise).
Reply with only the number.

USER QUESTION:
{question}

ASSISTANT ANSWER:
{answer}
"""


async def _score_llm_judge(output: str, expected: str | None, item: DatasetItem, run: EvalRun) -> float | None:
    if not run.judge_model:
        return None
    with session_scope() as db:
        judge = get_endpoint(db, run.judge_model)
    if judge is None or not judge.available:
        return None
    prompt = JUDGE_PROMPT.format(
        reference=f"REFERENCE ANSWER (ground truth):\n{expected}\n" if expected else "",
        question=last_user_text(item.input or []),
        answer=output,
    )
    resp = await providers.chat(judge, [{"role": "user", "content": prompt}], {"temperature": 0, "max_tokens": 5})
    match = re.search(r"\d+(?:\.\d+)?", resp.choices[0].message.content or "")
    if not match:
        return None
    return round(min(10.0, max(1.0, float(match.group()))) / 10, 3)


Scorer = Callable[[str, "str | None", DatasetItem, EvalRun], Awaitable["float | None"]]

SCORERS: dict[str, Scorer] = {
    "exact_match": _score_exact_match,
    "contains": _score_contains,
    "similarity": _score_similarity,
    "regex": _score_regex,
    "json_valid": _score_json_valid,
    "llm_judge": _score_llm_judge,
}

SCORER_INFO = {
    "exact_match": "Normalised output equals the expected answer",
    "contains": "Expected answer appears in the output",
    "similarity": "Fuzzy text similarity to the expected answer (0–1)",
    "regex": "Expected value is a regex that must match",
    "json_valid": "Output is valid JSON",
    "llm_judge": "A judge model grades the answer 1–10",
}

_running: set[asyncio.Task] = set()


def start_run(run_id: int) -> None:
    """Schedule a run in the background on the current event loop."""
    task = asyncio.get_running_loop().create_task(execute_run(run_id))
    _running.add(task)
    task.add_done_callback(_running.discard)


async def execute_run(run_id: int, concurrency: int = 4) -> None:
    with session_scope() as db:
        run = db.get(EvalRun, run_id)
        if run is None:
            return
        run.status = "running"
        items = db.scalars(select(DatasetItem).where(DatasetItem.dataset_id == run.dataset_id)).all()
        endpoints = {name: get_endpoint(db, name) for name in run.models}
        run_snapshot = EvalRun(id=run.id, judge_model=run.judge_model, scorers=list(run.scorers), models=list(run.models))

    total = max(1, len(items) * len(endpoints))
    done = 0
    semaphore = asyncio.Semaphore(concurrency)
    results: list[EvalResult] = []

    async def one(item: DatasetItem, model_name: str) -> None:
        nonlocal done
        endpoint = endpoints.get(model_name)
        async with semaphore:
            result = EvalResult(run_id=run_id, item_id=item.id, model=model_name, scores={})
            if endpoint is None or not endpoint.available:
                result.error = "model unavailable"
            else:
                t0 = time.perf_counter()
                try:
                    resp = await providers.chat(endpoint, item.input or [], {"temperature": 0})
                    output = resp.choices[0].message.content or ""
                    result.latency_ms = round((time.perf_counter() - t0) * 1000, 1)
                    usage = getattr(resp, "usage", None)
                    pt = int(getattr(usage, "prompt_tokens", 0) or estimate_tokens(item.input))
                    ct = int(getattr(usage, "completion_tokens", 0) or estimate_tokens(output))
                    result.cost_usd = providers.response_cost(endpoint, resp, pt, ct)
                    result.output = output
                    for name in run_snapshot.scorers:
                        scorer = SCORERS.get(name)
                        if scorer is None:
                            continue
                        try:
                            score = await scorer(output, item.expected, item, run_snapshot)
                        except Exception as exc:  # a broken scorer must not kill the run
                            log.warning("Scorer %s failed: %s", name, exc)
                            score = None
                        if score is not None:
                            result.scores[name] = score
                except Exception as exc:
                    result.error = str(exc)[:500]
            results.append(result)
            done += 1
            if done % 5 == 0 or done == total:
                with session_scope() as db:
                    row = db.get(EvalRun, run_id)
                    if row is not None:
                        row.progress = round(done / total, 3)

    try:
        await asyncio.gather(*(one(item, m) for item in items for m in run_snapshot.models))
        summary = summarize(results, run_snapshot.models)
        with session_scope() as db:
            db.add_all(results)
            row = db.get(EvalRun, run_id)
            row.status = "done"
            row.progress = 1.0
            row.summary = summary
            row.finished_at = utcnow()
    except Exception as exc:
        log.exception("Evaluation run %s failed", run_id)
        with session_scope() as db:
            row = db.get(EvalRun, run_id)
            if row is not None:
                row.status = "failed"
                row.error = str(exc)[:1000]
                row.finished_at = utcnow()


def summarize(results: list[EvalResult], models: list[str]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for model in models:
        rows = [r for r in results if r.model == model]
        ok = [r for r in rows if not r.error]
        per_scorer: dict[str, list[float]] = {}
        for r in ok:
            for name, value in (r.scores or {}).items():
                per_scorer.setdefault(name, []).append(value)
        scorer_avgs = {name: round(sum(v) / len(v), 4) for name, v in per_scorer.items() if v}
        summary[model] = {
            "items": len(rows),
            "errors": len(rows) - len(ok),
            "scores": scorer_avgs,
            "overall": round(sum(scorer_avgs.values()) / len(scorer_avgs), 4) if scorer_avgs else None,
            "avg_latency_ms": round(sum(r.latency_ms for r in ok) / len(ok), 1) if ok else None,
            "total_cost_usd": round(sum(r.cost_usd for r in ok), 6),
        }
    return summary


def apply_to_catalog(run_id: int) -> dict[str, float]:
    """Write each model's overall score into the catalog quality field."""
    applied: dict[str, float] = {}
    with session_scope() as db:
        run = db.get(EvalRun, run_id)
        if run is None or run.status != "done":
            return applied
        for model, s in (run.summary or {}).items():
            overall = s.get("overall") if isinstance(s, dict) else None
            row = db.scalar(select(ModelEndpoint).where(ModelEndpoint.name == model))
            if row is not None and overall is not None:
                row.quality = overall
                applied[model] = overall
    return applied
