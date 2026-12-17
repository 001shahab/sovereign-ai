"""Authentication for the admin API and the gateway.

* Admin API (`/api/*`): protected by `SOVEREIGN_ADMIN_TOKEN` when it is set.
  Accepted as `Authorization: Bearer <token>`, `X-Admin-Token`, or `?token=`
  (the latter for browser EventSource streams that cannot set headers).
* Gateway (`/v1/*`): virtual API keys (`sk-sov-…`) bind requests to an
  identity. Required only when `SOVEREIGN_REQUIRE_API_KEY=true`.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

from fastapi import HTTPException, Request, status

from .config import settings

KEY_PREFIX = "sk-sov-"


def hash_key(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def generate_key() -> tuple[str, str, str]:
    """Return (raw_key, prefix_for_display, sha256_hash)."""
    raw = KEY_PREFIX + secrets.token_urlsafe(32)
    return raw, raw[:12], hash_key(raw)


def bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip() or None
    return None


def require_admin(request: Request) -> str:
    """FastAPI dependency for the admin/dashboard API. Returns the actor name."""
    if not settings.admin_token:
        return "admin"
    supplied = (
        bearer_token(request)
        or request.headers.get("x-admin-token")
        or request.query_params.get("token")
        or ""
    )
    if not hmac.compare_digest(supplied, settings.admin_token):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Admin token required")
    return "admin"
