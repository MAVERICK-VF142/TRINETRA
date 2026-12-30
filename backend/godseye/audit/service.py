import uuid
from typing import Any

from fastapi import Request
from sqlalchemy.orm import Session

from godseye.audit.models import AuditEntry
from godseye.auth.models import User


def record(
    db: Session,
    action: str,
    *,
    request: Request | None = None,
    actor: User | None = None,
    target_type: str | None = None,
    target_id: object | None = None,
    organization_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Add an entry to the caller's transaction, so a change and its record commit together."""
    db.add(
        AuditEntry(
            action=action,
            actor_id=actor.id if actor else None,
            actor_email=actor.email if actor else None,
            organization_id=organization_id or (actor.organization_id if actor else None),
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            ip=request.client.host if request and request.client else None,
            request_id=getattr(request.state, "request_id", None) if request else None,
            details=details or {},
        )
    )
