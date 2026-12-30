import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from godseye.audit.models import AuditEntry
from godseye.auth.deps import Principal, require
from godseye.auth.permissions import Permission
from godseye.core.db import get_db

router = APIRouter(prefix="/api/v1/audit", tags=["audit"])


class AuditOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    at: datetime
    organization_id: uuid.UUID | None
    actor_id: uuid.UUID | None
    actor_email: str | None
    action: str
    target_type: str | None
    target_id: str | None
    ip: str | None
    request_id: str | None
    details: dict[str, Any]


@router.get("", response_model=list[AuditOut])
def list_entries(
    action: str | None = None,
    actor_id: uuid.UUID | None = None,
    target_id: str | None = None,
    before_id: int | None = Query(None, description="Return entries older than this id"),
    limit: int = Query(100, ge=1, le=500),
    principal: Principal = Depends(require(Permission.AUDIT_READ)),
    db: Session = Depends(get_db),
):
    query = select(AuditEntry).order_by(AuditEntry.id.desc()).limit(limit)
    if not principal.is_super:
        query = query.where(AuditEntry.organization_id == principal.user.organization_id)
    if action:
        query = query.where(AuditEntry.action == action)
    if actor_id:
        query = query.where(AuditEntry.actor_id == actor_id)
    if target_id:
        query = query.where(AuditEntry.target_id == target_id)
    if before_id:
        query = query.where(AuditEntry.id < before_id)
    return db.scalars(query).all()
