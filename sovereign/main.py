"""FastAPI application: wires the gateway, Atlas, Foundry and Control together
and serves the React dashboard from ``frontend/dist``.
"""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, seed
from .atlas.api import router as atlas_router
from .atlas.exporters import init_exporter
from .atlas.live import broadcaster
from .atlas.tracing import purge_expired
from .config import FRONTEND_DIST, STATIC_DIR, settings
from .control import audit
from .control.api import router as control_router
from .db import backend_name, init_db
from .foundry.api import router as foundry_router
from .foundry.catalog import discover_private_models, provider_health
from .gateway.api import router as gateway_router
from .security import require_admin

logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s — %(message)s")
for noisy in ("LiteLLM", "httpx"):
    logging.getLogger(noisy).setLevel(logging.WARNING)
log = logging.getLogger("sovereign")


async def _periodic(interval: float, fn, *, is_async: bool) -> None:
    while True:
        await asyncio.sleep(interval)
        try:
            if is_async:
                await fn()
            else:
                await asyncio.to_thread(fn)
        except Exception:
            log.debug("Periodic task %s failed", getattr(fn, "__name__", fn), exc_info=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    seed.seed_defaults()
    discovery = await discover_private_models()
    if settings.seed_demo:
        seed.seed_demo_traffic()
    init_exporter()
    removed = purge_expired()
    if removed:
        log.info("Retention: removed %d expired traces", removed)
    log.info(
        "Sovereign AI %s ready — db=%s, ollama=%s (%d models)",
        __version__, backend_name(), discovery["health"].get("ollama"), len(discovery["ollama"]),
    )
    tasks = [
        asyncio.create_task(_periodic(60, discover_private_models, is_async=True)),
        asyncio.create_task(_periodic(3600, purge_expired, is_async=False)),
    ]
    yield
    for task in tasks:
        task.cancel()


app = FastAPI(
    title="Sovereign AI",
    version=__version__,
    description="Self-hosted visibility, optimization and control for AI usage.",
    lifespan=lifespan,
)

if settings.cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["x-sovereign-trace-id", "x-sovereign-model", "x-sovereign-route"],
    )

app.include_router(gateway_router)
app.include_router(atlas_router)
app.include_router(foundry_router)
app.include_router(control_router)


# --------------------------------------------------------------------------- #
# System endpoints
# --------------------------------------------------------------------------- #
@app.get("/api/health", tags=["system"])
def health():
    return {
        "status": "ok",
        "version": __version__,
        "database": backend_name(),
        "providers": provider_health(),
        "live_subscribers": broadcaster.subscriber_count,
        "auth_required": bool(settings.admin_token),
    }


@app.get("/api/config", tags=["system"], dependencies=[Depends(require_admin)])
def config():
    """Read-only view of the effective privacy / residency configuration."""
    return {
        "data_region": settings.data_region,
        "capture_content": settings.capture_content,
        "redact_pii_in_traces": settings.redact_pii_in_traces,
        "retention_days": settings.retention_days,
        "require_api_key": settings.require_api_key,
        "admin_auth": bool(settings.admin_token),
        "otlp_export": bool(settings.otlp_endpoint),
        "litellm_callbacks": settings.litellm_callbacks,
        "bind_host": settings.host,
        "database": backend_name(),
        "ollama_base_url": settings.ollama_base_url,
        "vllm_base_url": settings.vllm_base_url or None,
    }


@app.delete("/api/admin/demo-data", tags=["system"])
def clear_demo(actor: str = Depends(require_admin)):
    removed = seed.clear_demo_data()
    audit.record(event_type="config", action="deleted", actor=actor, details={"entity": "demo_data", **removed})
    return removed


@app.post("/api/admin/demo-data", tags=["system"])
def reseed_demo(actor: str = Depends(require_admin)):
    created = seed.seed_demo_traffic(force=True)
    audit.record(event_type="config", action="created", actor=actor, details={"entity": "demo_data", "traces": created})
    return {"traces": created}


# --------------------------------------------------------------------------- #
# Dashboard (React build) + brand assets
# --------------------------------------------------------------------------- #
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

if (FRONTEND_DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

_FALLBACK = """<!doctype html><html><head><meta charset="utf-8"><title>Sovereign AI</title></head>
<body style="font-family:-apple-system,system-ui,sans-serif;background:#F5F5F7;color:#2D2330;
display:grid;place-items:center;height:100vh;margin:0"><div style="text-align:center">
<img src="/static/img/logo-3s.png" width="96" alt="3S"><h1 style="font-weight:600">Sovereign AI is running</h1>
<p>The dashboard has not been built yet. Install Node.js 18+ and restart with <code>python app.py</code>.</p>
<p>API docs: <a href="/docs">/docs</a></p></div></body></html>"""


@app.get("/{full_path:path}", include_in_schema=False)
def spa(full_path: str):
    if full_path.startswith(("api/", "v1/")):
        raise HTTPException(404, "Not found")
    index = FRONTEND_DIST / "index.html"
    if full_path:
        candidate = (FRONTEND_DIST / full_path).resolve()
        if candidate.is_file() and FRONTEND_DIST.resolve() in candidate.parents:
            return FileResponse(candidate)
    if index.exists():
        return FileResponse(index)
    return HTMLResponse(_FALLBACK)
