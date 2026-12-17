"""Model catalog: which models exist, what they cost, and whether they are reachable.

A model is *available* when it is enabled and its provider can be used:
cloud models need their API key env var to be set, Ollama models need a
reachable Ollama server, and the built-in `sovereign-echo` model always works.
"""

from __future__ import annotations

import logging
import math
import os
import re
import statistics
import time
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..db import session_scope
from ..models import ModelEndpoint, Trace, utcnow

log = logging.getLogger("sovereign.catalog")

LOCAL_PROVIDERS = {"local", "ollama", "vllm"}

_provider_health: dict[str, bool] = {"local": True, "ollama": False, "vllm": False}


@dataclass
class Endpoint:
    """Immutable snapshot of a catalog entry used on the hot path."""

    name: str
    litellm_model: str
    provider: str
    api_base: str | None = None
    api_key_env: str | None = None
    is_private: bool = False
    region: str | None = None
    input_cost_per_mtok: float = 0.0
    output_cost_per_mtok: float = 0.0
    quality: float = 0.5
    context_window: int = 8192
    tags: list[str] = field(default_factory=list)
    enabled: bool = True
    available: bool = True
    id: int | None = None

    def cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        return (
            prompt_tokens * self.input_cost_per_mtok + completion_tokens * self.output_cost_per_mtok
        ) / 1_000_000

    @property
    def blended_cost(self) -> float:
        # Typical chat traffic: ~3 input tokens per output token.
        return (3 * self.input_cost_per_mtok + self.output_cost_per_mtok) / 4

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "litellm_model": self.litellm_model,
            "provider": self.provider,
            "api_base": self.api_base,
            "api_key_env": self.api_key_env,
            "is_private": self.is_private,
            "region": self.region,
            "input_cost_per_mtok": self.input_cost_per_mtok,
            "output_cost_per_mtok": self.output_cost_per_mtok,
            "quality": self.quality,
            "context_window": self.context_window,
            "tags": self.tags,
            "enabled": self.enabled,
            "available": self.available,
        }


def is_available(row: ModelEndpoint) -> bool:
    if not row.enabled:
        return False
    if row.provider in _provider_health and not _provider_health[row.provider]:
        return False
    if row.api_key_env and not os.getenv(row.api_key_env):
        return False
    return True


def to_endpoint(row: ModelEndpoint) -> Endpoint:
    return Endpoint(
        id=row.id,
        name=row.name,
        litellm_model=row.litellm_model,
        provider=row.provider,
        api_base=row.api_base,
        api_key_env=row.api_key_env,
        is_private=row.is_private,
        region=row.region,
        input_cost_per_mtok=row.input_cost_per_mtok or 0.0,
        output_cost_per_mtok=row.output_cost_per_mtok or 0.0,
        quality=row.quality if row.quality is not None else 0.5,
        context_window=row.context_window or 8192,
        tags=list(row.tags or []),
        enabled=row.enabled,
        available=is_available(row),
    )


def list_endpoints(db: Session, only_available: bool = False) -> list[Endpoint]:
    rows = db.scalars(select(ModelEndpoint).order_by(ModelEndpoint.name)).all()
    endpoints = [to_endpoint(r) for r in rows]
    return [e for e in endpoints if e.available] if only_available else endpoints


def get_endpoint(db: Session, name: str) -> Endpoint | None:
    row = db.scalar(select(ModelEndpoint).where(ModelEndpoint.name == name))
    if row is None:
        row = db.scalar(select(ModelEndpoint).where(ModelEndpoint.litellm_model == name))
    return to_endpoint(row) if row else None


def adhoc_endpoint(model: str) -> Endpoint:
    """Pass-through for a LiteLLM model string that is not in the catalog."""
    provider = model.split("/", 1)[0] if "/" in model else "openai"
    return Endpoint(
        name=model,
        litellm_model=model,
        provider=provider,
        is_private=provider in LOCAL_PROVIDERS,
        tags=["passthrough"],
    )


# --------------------------------------------------------------------------- #
# Observed performance (feeds the "fastest" / "balanced" routing strategies)
# --------------------------------------------------------------------------- #
_latency_cache: tuple[float, dict[str, float]] = (0.0, {})


def observed_latency(db: Session, ttl: float = 30.0) -> dict[str, float]:
    """Median latency (ms) per model over the last 24h of successful traffic."""
    global _latency_cache
    now = time.monotonic()
    if now - _latency_cache[0] < ttl:
        return _latency_cache[1]
    since = utcnow() - timedelta(hours=24)
    rows = db.execute(
        select(Trace.model, Trace.latency_ms)
        .where(Trace.created_at >= since, Trace.status == "success", Trace.model.is_not(None))
        .limit(20000)
    ).all()
    buckets: dict[str, list[float]] = {}
    for model, latency in rows:
        buckets.setdefault(model, []).append(latency or 0.0)
    result = {model: statistics.median(values) for model, values in buckets.items() if values}
    _latency_cache = (now, result)
    return result


def default_latency(endpoint: Endpoint) -> float:
    if endpoint.provider == "local":
        return 60.0
    if "fast" in endpoint.tags:
        return 700.0
    if endpoint.provider in {"ollama", "vllm"}:
        return 1500.0
    return 1800.0


# --------------------------------------------------------------------------- #
# Private model discovery (Ollama / vLLM)
# --------------------------------------------------------------------------- #
async def discover_private_models() -> dict[str, Any]:
    """Probe Ollama / vLLM and register any models found in the catalog."""
    found: dict[str, Any] = {"ollama": [], "vllm": []}

    async with httpx.AsyncClient(timeout=2.5) as client:
        try:
            resp = await client.get(f"{settings.ollama_base_url.rstrip('/')}/api/tags")
            resp.raise_for_status()
            found["ollama"] = [m["name"] for m in resp.json().get("models", [])]
            _provider_health["ollama"] = True
        except Exception:
            _provider_health["ollama"] = False

        if settings.vllm_base_url:
            try:
                resp = await client.get(f"{settings.vllm_base_url.rstrip('/')}/models")
                resp.raise_for_status()
                found["vllm"] = [m["id"] for m in resp.json().get("data", [])]
                _provider_health["vllm"] = True
            except Exception:
                _provider_health["vllm"] = False

    with session_scope() as db:
        existing = {row.name for row in db.scalars(select(ModelEndpoint)).all()}
        for model in found["ollama"]:
            name = f"local/{model}"
            if name in existing:
                continue
            quality, tags = _profile_local_model(model)
            db.add(
                ModelEndpoint(
                    name=name,
                    litellm_model=f"ollama/{model}" if "embedding" in tags else f"ollama_chat/{model}",
                    provider="ollama",
                    api_base=settings.ollama_base_url,
                    is_private=True,
                    region="on-prem",
                    quality=quality,
                    context_window=32768,
                    tags=["private", "ollama", *tags],
                )
            )
            log.info("Registered Ollama model %s", name)
        for model in found["vllm"]:
            name = f"vllm/{model}"
            if name in existing:
                continue
            db.add(
                ModelEndpoint(
                    name=name,
                    litellm_model=f"hosted_vllm/{model}",
                    provider="vllm",
                    api_base=settings.vllm_base_url,
                    is_private=True,
                    region="on-prem",
                    quality=0.65,
                    context_window=32768,
                    tags=["private", "vllm"],
                )
            )
            log.info("Registered vLLM model %s", name)

    return {"health": dict(_provider_health), **found}


def _profile_local_model(model: str) -> tuple[float, list[str]]:
    """Starting quality and tags for a discovered model, inferred from its name.

    Parameter count is read from tags like ``e4b``, ``26b`` or ``16x17b``.
    Evaluations replace this estimate with a measured score.
    """
    lowered = model.lower()
    if "embed" in lowered:
        return 0.5, ["embedding"]
    tags: list[str] = []
    if "coder" in lowered or "code" in lowered:
        tags.append("code")
    match = re.search(r"(?:(\d+)x)?e?(\d+(?:\.\d+)?)b\b", lowered)
    if not match:
        return 0.6, tags
    params_b = float(match.group(2)) * (int(match.group(1)) if match.group(1) else 1)
    if params_b <= 9:
        tags.append("fast")
    quality = 0.5 + 0.05 * math.log2(max(params_b, 1.0))
    return round(min(0.85, quality), 2), tags


def provider_health() -> dict[str, bool]:
    return dict(_provider_health)
