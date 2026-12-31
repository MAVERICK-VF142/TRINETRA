import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from godseye.alerts.models import Alert, AlertState, Outcome
from godseye.alerts.router import AlertOut, get_alert
from godseye.audit import service as audit
from godseye.auth.deps import Principal, get_site, require
from godseye.auth.permissions import Permission
from godseye.core.db import get_db, utcnow
from godseye.core.errors import ApiError, not_found
from godseye.incidents.models import Incident, IncidentEntry
from godseye.people.service import lock_site
from godseye.sites.models import Site

router = APIRouter(prefix="/api/v1", tags=["incidents"])

worker = require(Permission.ALERT_HANDLE)

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]


class IncidentIn(BaseModel):
    title: Title
    # One of the two: an alert that started it, or just the site.
    alert_id: uuid.UUID | None = None
    site_id: uuid.UUID | None = None
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)] | None = None


class IncidentOut(BaseModel):
    id: uuid.UUID
    site_id: uuid.UUID
    site_name: str
    number: int
    title: str
    created_at: datetime
    closed_at: datetime | None
    alerts: int


class EntryOut(BaseModel):
    at: datetime
    author: str
    kind: str
    text: str | None


class IncidentDetail(IncidentOut):
    entries: list[EntryOut]
    evidence: list[AlertOut]


def _get(db: Session, principal: Principal, incident_id: uuid.UUID, lock=False) -> Incident:
    query = (
        select(Incident)
        .join(Site, Site.id == Incident.site_id)
        .where(Incident.id == incident_id, principal.site_scope())
    )
    if lock:
        query = query.with_for_update(of=Incident)
    incident = db.scalar(query)
    if incident is None:
        raise not_found("Incident")
    return incident


def _row(incident: Incident, alerts: int) -> dict:
    return {
        "id": incident.id,
        "site_id": incident.site_id,
        "site_name": incident.site.name,
        "number": incident.number,
        "title": incident.title,
        "created_at": incident.created_at,
        "closed_at": incident.closed_at,
        "alerts": alerts,
    }


def _detail(db: Session, incident: Incident) -> IncidentDetail:
    entries = db.scalars(
        select(IncidentEntry)
        .where(IncidentEntry.incident_id == incident.id)
        .options(joinedload(IncidentEntry.author))
        .order_by(IncidentEntry.at)
    )
    alerts = db.scalars(
        select(Alert)
        .where(Alert.incident_id == incident.id)
        .options(joinedload(Alert.camera), joinedload(Alert.handler))
        .order_by(Alert.first_at)
    ).all()
    return IncidentDetail(
        **_row(incident, len(alerts)),
        entries=[
            EntryOut(at=e.at, author=e.author.display_name, kind=e.kind, text=e.text)
            for e in entries
        ],
        evidence=AlertOut.rows(db, list(alerts)),
    )


def _write(
    db: Session,
    request: Request,
    principal: Principal,
    incident: Incident,
    kind: str,
    text: str | None = None,
) -> None:
    """Add to the incident's story, and to the activity log without the text."""
    db.add(
        IncidentEntry(incident_id=incident.id, author_id=principal.user.id, kind=kind, text=text)
    )
    audit.record(
        db,
        f"incident.{kind}",
        request=request,
        actor=principal.user,
        target_type="incident",
        target_id=incident.id,
        organization_id=incident.site.organization_id,
        details={"number": incident.number, "site": incident.site.name},
    )


def _attach(principal: Principal, incident: Incident, alert: Alert) -> None:
    if alert.site_id != incident.site_id:
        raise ApiError(422, "other_site", "The alert is from another site")
    if alert.incident_id:
        raise ApiError(409, "already_attached", "The alert already belongs to an incident")
    alert.incident_id = incident.id
    if alert.state != AlertState.CLOSED:
        alert.state, alert.closed_at = AlertState.CLOSED, utcnow()
        alert.handler = principal.user
    alert.outcome = Outcome.REAL


@router.get("/incidents", response_model=list[IncidentOut])
def list_incidents(
    state: Literal["open", "closed", "all"] = "open",
    site_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(worker),
    db: Session = Depends(get_db),
):
    alerts = select(func.count()).where(Alert.incident_id == Incident.id).scalar_subquery()
    query = (
        select(Incident, alerts)
        .join(Site, Site.id == Incident.site_id)
        .where(principal.site_scope())
        .options(joinedload(Incident.site))
        .order_by(Incident.created_at.desc(), Incident.id)
        .limit(limit)
        .offset(offset)
    )
    if state != "all":
        query = query.where(Incident.closed_at.is_(None) == (state == "open"))
    if site_id:
        query = query.where(Incident.site_id == site_id)
    return [_row(incident, n) for incident, n in db.execute(query)]


@router.post("/incidents", response_model=IncidentDetail, status_code=201)
def open_incident(
    body: IncidentIn,
    request: Request,
    principal: Principal = Depends(worker),
    db: Session = Depends(get_db),
):
    if (body.alert_id is None) == (body.site_id is None):
        raise ApiError(422, "invalid_incident", "Give either an alert or a site")
    alert = get_alert(db, principal, body.alert_id) if body.alert_id else None
    # The site first, then the alert: raising an alert never needs the site's lock.
    site = lock_site(db, get_site(db, principal, alert.site_id if alert else body.site_id).id)
    site.last_incident_number += 1
    incident = Incident(
        id=uuid.uuid4(), site=site, number=site.last_incident_number, title=body.title
    )
    db.add(incident)
    db.flush()
    if alert:
        alert = get_alert(db, principal, alert.id, lock=True)
        db.refresh(alert, ["state", "incident_id"])
        _attach(principal, incident, alert)
    _write(db, request, principal, incident, "opened", body.note or None)
    db.commit()
    return _detail(db, incident)


@router.get("/incidents/{incident_id}", response_model=IncidentDetail)
def read_incident(
    incident_id: uuid.UUID, principal: Principal = Depends(worker), db: Session = Depends(get_db)
):
    return _detail(db, _get(db, principal, incident_id))


def _get_open(db: Session, principal: Principal, incident_id: uuid.UUID) -> Incident:
    incident = _get(db, principal, incident_id, lock=True)
    if incident.closed_at:
        raise ApiError(409, "incident_closed", "This incident is closed; open it again first")
    return incident


class NoteIn(BaseModel):
    text: Text


@router.post("/incidents/{incident_id}/notes", response_model=IncidentDetail)
def add_note(
    incident_id: uuid.UUID,
    body: NoteIn,
    request: Request,
    principal: Principal = Depends(worker),
    db: Session = Depends(get_db),
):
    incident = _get_open(db, principal, incident_id)
    _write(db, request, principal, incident, "note", body.text)
    db.commit()
    return _detail(db, incident)


class AttachIn(BaseModel):
    alert_id: uuid.UUID


@router.post("/incidents/{incident_id}/alerts", response_model=IncidentDetail)
def attach_alert(
    incident_id: uuid.UUID,
    body: AttachIn,
    request: Request,
    principal: Principal = Depends(worker),
    db: Session = Depends(get_db),
):
    """Add an alert to an incident. That also closes the alert as real."""
    incident = _get_open(db, principal, incident_id)
    alert = get_alert(db, principal, body.alert_id, lock=True)
    _attach(principal, incident, alert)
    text = f"{alert.rule_name}, {alert.camera.name}"
    _write(db, request, principal, incident, "alert", text)
    db.commit()
    return _detail(db, incident)


class CloseIn(BaseModel):
    summary: Text


@router.post("/incidents/{incident_id}/close", response_model=IncidentDetail)
def close_incident(
    incident_id: uuid.UUID,
    body: CloseIn,
    request: Request,
    principal: Principal = Depends(worker),
    db: Session = Depends(get_db),
):
    incident = _get_open(db, principal, incident_id)
    incident.closed_at = utcnow()
    _write(db, request, principal, incident, "closed", body.summary)
    db.commit()
    return _detail(db, incident)


@router.post("/incidents/{incident_id}/reopen", response_model=IncidentDetail)
def reopen_incident(
    incident_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(worker),
    db: Session = Depends(get_db),
):
    incident = _get(db, principal, incident_id, lock=True)
    if incident.closed_at is None:
        raise ApiError(409, "incident_open", "This incident is already open")
    incident.closed_at = None
    _write(db, request, principal, incident, "reopened")
    db.commit()
    return _detail(db, incident)
