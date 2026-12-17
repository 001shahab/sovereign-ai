"""Append-only audit log.

Every policy intervention (enforced, monitored or observed) and every
configuration change made through the admin API is written here.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from ..db import session_scope
from ..models import AuditLog


def record(
    *,
    event_type: str,
    action: str,
    db: Session | None = None,
    mode: str | None = None,
    actor: str | None = None,
    trace_id: str | None = None,
    policy_id: int | None = None,
    policy_name: str | None = None,
    subject: dict[str, Any] | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    entry = AuditLog(
        event_type=event_type,
        action=action,
        mode=mode,
        actor=actor,
        trace_id=trace_id,
        policy_id=policy_id,
        policy_name=policy_name,
        subject=subject or {},
        details=details or {},
    )
    if db is not None:
        db.add(entry)
        return
    with session_scope() as scoped:
        scoped.add(entry)


def config_change(db: Session, actor: str, action: str, entity: str, entity_id: Any, data: Any = None) -> None:
    """Log an admin configuration change (created/updated/deleted …)."""
    record(
        db=db,
        event_type="config",
        action=action,
        actor=actor,
        details={"entity": entity, "id": entity_id, "data": data},
    )
