import uuid
from collections import Counter
from datetime import datetime, time, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import case, func, select
from sqlalchemy.orm import Session, joinedload

from godseye.alerts.models import (
    Alert,
    AlertEvent,
    AlertState,
    Outcome,
    Rule,
    RuleKind,
    Severity,
)
from godseye.audit import service as audit
from godseye.auth.deps import Principal, get_site, require
from godseye.auth.permissions import Permission
from godseye.cameras.models import Camera
from godseye.cameras.service import get_camera
from godseye.core.config import get_settings
from godseye.core.db import get_db, utcnow
from godseye.core.errors import ApiError, not_found
from godseye.gateways import service as gateways
from godseye.incidents.models import Incident
from godseye.people.models import Person, Sighting
from godseye.people.router import PersonRef
from godseye.sites.models import Site
from godseye.vehicles.service import tidy

router = APIRouter(prefix="/api/v1", tags=["alerts"])

handler = require(Permission.ALERT_HANDLE)
manager = require(Permission.RULE_MANAGE)

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Fraction = Annotated[float, Field(ge=0, le=1)]


# --- Rules -------------------------------------------------------------------------------


class RuleIn(BaseModel):
    name: Name
    kind: RuleKind
    enabled: bool = True
    severity: Severity = Severity.MEDIUM
    points: list[tuple[Fraction, Fraction]] = Field(default=[], max_length=20)
    people: bool = True
    vehicles: bool = False
    seconds: int | None = Field(None, ge=1, le=86400)
    count: int | None = Field(None, ge=2, le=100)
    direction: Literal["any", "left", "right"] = "any"
    plates: list[Annotated[str, Field(max_length=24)]] = Field(default=[], max_length=500)
    plate_mode: Literal["listed", "others"] = "listed"
    days: list[Annotated[int, Field(ge=0, le=6)]] = Field(
        default=list(range(7)), min_length=1, max_length=7
    )
    starts: time | None = None
    ends: time | None = None
    quiet_minutes: int = Field(10, ge=1, le=1440)

    @model_validator(mode="after")
    def _fits_its_kind(self):
        kind = self.kind
        if kind in (RuleKind.CAMERA_DOWN, RuleKind.TAMPER):
            self.points, self.people, self.vehicles = [], False, False
        elif kind == RuleKind.PLATE:
            self.points, self.people, self.vehicles = [], False, True
        elif not (self.people or self.vehicles):
            raise ValueError("choose people, vehicles or both")
        if kind == RuleKind.LINE:
            if len(self.points) != 2 or self.points[0] == self.points[1]:
                raise ValueError("a line needs two different points")
        elif len(set(self.points)) in (1, 2):
            raise ValueError("an area needs at least three corners")
        if kind in (RuleKind.LOITER, RuleKind.CAMERA_DOWN, RuleKind.TAMPER):
            if self.seconds is None or self.seconds < 5:
                raise ValueError("give a time of at least 5 seconds")
        else:
            self.seconds = None
        if kind != RuleKind.CROWD:
            self.count = None
        elif self.count is None:
            raise ValueError("give the number that is too many")
        if kind != RuleKind.PLATE:
            self.plates, self.plate_mode = [], "listed"
        else:
            self.plates = sorted({tidy(p) for p in self.plates} - {""})
            if not self.plates:
                raise ValueError("give at least one number plate")
            if any(not 4 <= len(p) <= 12 for p in self.plates):
                raise ValueError("a number plate has 4 to 12 letters and digits")
        if kind != RuleKind.LINE:
            self.direction = "any"
        if (self.starts is None) != (self.ends is None):
            raise ValueError("give both a start and an end time, or neither")
        if self.starts is not None:
            if self.starts.tzinfo or self.ends.tzinfo:
                raise ValueError("give times without a time zone; the site's is used")
            if self.starts == self.ends:
                raise ValueError("the start and end time must differ")
        self.days = sorted(set(self.days))
        return self


class RuleOut(BaseModel):
    id: uuid.UUID
    camera_id: uuid.UUID
    camera_name: str
    site_id: uuid.UUID
    name: str
    kind: RuleKind
    enabled: bool
    severity: Severity
    points: list[tuple[float, float]]
    people: bool
    vehicles: bool
    seconds: int | None
    count: int | None
    direction: str
    plates: list[str]
    plate_mode: str
    days: list[int]
    starts: time | None
    ends: time | None
    quiet_minutes: int
    # The last 30 days, to show which rules cry wolf.
    alerts: int = 0
    false_alarms: int = 0

    @classmethod
    def of(cls, rule: Rule, alerts: int = 0, false_alarms: int = 0) -> "RuleOut":
        own = {"camera_name", "site_id", "alerts", "false_alarms"}
        return cls(
            **{k: getattr(rule, k) for k in cls.model_fields if k not in own},
            camera_name=rule.camera.name,
            site_id=rule.camera.site_id,
            alerts=alerts,
            false_alarms=false_alarms,
        )


def _rules_in_scope(principal: Principal):
    return (
        select(Rule)
        .join(Camera, Camera.id == Rule.camera_id)
        .join(Site, Site.id == Camera.site_id)
        .where(principal.site_scope(), Camera.retired_at.is_(None))
        .options(joinedload(Rule.camera))
    )


def _get_rule(db: Session, principal: Principal, rule_id: uuid.UUID) -> Rule:
    rule = db.scalar(_rules_in_scope(principal).where(Rule.id == rule_id))
    if rule is None:
        raise not_found("Rule")
    return rule


def _audit_rule(
    db: Session, action: str, request: Request, principal: Principal, rule: Rule, camera: Camera
) -> None:
    details = {"name": rule.name, "camera": camera.name, "kind": rule.kind}
    audit.record(
        db,
        action,
        request=request,
        actor=principal.user,
        target_type="rule",
        target_id=rule.id,
        organization_id=camera.site.organization_id,
        details=details | {"enabled": rule.enabled},
    )


@router.get("/rules", response_model=list[RuleOut])
def list_rules(
    camera_id: uuid.UUID | None = None,
    principal: Principal = Depends(handler),
    db: Session = Depends(get_db),
):
    query = _rules_in_scope(principal).order_by(Camera.name, Rule.name, Rule.id)
    if camera_id:
        query = query.where(Rule.camera_id == camera_id)
    rules = db.scalars(query).all()
    counts = db.execute(
        select(
            Alert.rule_id,
            func.count(),
            func.sum(case((Alert.outcome == Outcome.FALSE_ALARM, 1), else_=0)),
        )
        .where(
            Alert.rule_id.in_([r.id for r in rules]),
            Alert.first_at > utcnow() - timedelta(days=30),
        )
        .group_by(Alert.rule_id)
    )
    known = {rule_id: (total, wrong) for rule_id, total, wrong in counts}
    return [RuleOut.of(r, *known.get(r.id, (0, 0))) for r in rules]


@router.post("/cameras/{camera_id}/rules", response_model=RuleOut, status_code=201)
def create_rule(
    camera_id: uuid.UUID,
    body: RuleIn,
    request: Request,
    principal: Principal = Depends(manager),
    db: Session = Depends(get_db),
):
    camera = get_camera(db, principal, camera_id)
    if camera.retired_at:
        raise ApiError(409, "camera_retired", "A retired camera cannot be changed")
    rule = Rule(id=uuid.uuid4(), camera=camera, **body.model_dump())
    db.add(rule)
    db.flush()
    _audit_rule(db, "rule.created", request, principal, rule, camera)
    db.commit()
    return RuleOut.of(rule)


@router.get("/rules/{rule_id}", response_model=RuleOut)
def read_rule(
    rule_id: uuid.UUID, principal: Principal = Depends(handler), db: Session = Depends(get_db)
):
    return RuleOut.of(_get_rule(db, principal, rule_id))


@router.put("/rules/{rule_id}", response_model=RuleOut)
def update_rule(
    rule_id: uuid.UUID,
    body: RuleIn,
    request: Request,
    principal: Principal = Depends(manager),
    db: Session = Depends(get_db),
):
    rule = _get_rule(db, principal, rule_id)
    for key, value in body.model_dump().items():
        setattr(rule, key, value)
    _audit_rule(db, "rule.updated", request, principal, rule, rule.camera)
    db.commit()
    return RuleOut.of(rule)


@router.delete("/rules/{rule_id}", status_code=204)
def delete_rule(
    rule_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(manager),
    db: Session = Depends(get_db),
):
    """Delete a rule. Its past alerts stay until they expire."""
    rule = _get_rule(db, principal, rule_id)
    _audit_rule(db, "rule.deleted", request, principal, rule, rule.camera)
    db.delete(rule)
    db.commit()


# --- Alerts ------------------------------------------------------------------------------


class AlertOut(BaseModel):
    id: uuid.UUID
    site_id: uuid.UUID
    camera_id: uuid.UUID
    camera_name: str
    rule_id: uuid.UUID | None
    rule_name: str
    kind: RuleKind
    severity: Severity
    state: AlertState
    first_at: datetime
    last_at: datetime
    times: int
    detail: str | None
    has_picture: bool
    handler: str | None
    outcome: Outcome | None
    note: str | None
    closed_at: datetime | None
    incident_id: uuid.UUID | None

    @classmethod
    def rows(cls, db: Session, alerts: list[Alert]) -> list["AlertOut"]:
        ids = [a.id for a in alerts]
        with_picture = set(
            db.scalars(select(Alert.id).where(Alert.id.in_(ids), Alert.picture.is_not(None)))
        )
        own = {"camera_name", "has_picture", "handler"}
        return [
            cls(
                **{k: getattr(a, k) for k in cls.model_fields if k not in own},
                camera_name=a.camera.name,
                has_picture=a.id in with_picture,
                handler=a.handler.display_name if a.handler else None,
            )
            for a in alerts
        ]


class AlertDetail(AlertOut):
    incident_number: int | None
    # Everyone the rule noticed, where God's Eye is on.
    persons: list[PersonRef]
    # When it happened, the latest first; at most 50.
    events: list[datetime]


def alerts_in_scope(principal: Principal):
    return (
        select(Alert)
        .join(Site, Site.id == Alert.site_id)
        .where(principal.site_scope())
        .options(joinedload(Alert.camera), joinedload(Alert.handler))
    )


def get_alert(db: Session, principal: Principal, alert_id: uuid.UUID, lock: bool = False) -> Alert:
    query = alerts_in_scope(principal).where(Alert.id == alert_id)
    if lock:
        query = query.with_for_update(of=Alert)
    alert = db.scalar(query)
    if alert is None:
        raise not_found("Alert")
    return alert


def _audit_alert(
    db: Session, action: str, request: Request, principal: Principal, alert: Alert, **details
) -> None:
    audit.record(
        db,
        action,
        request=request,
        actor=principal.user,
        target_type="alert",
        target_id=alert.id,
        organization_id=alert.camera.site.organization_id,
        details={"rule": alert.rule_name, "camera": alert.camera.name, **details},
    )


@router.get("/alerts", response_model=list[AlertOut])
def list_alerts(
    state: Literal["open", "new", "handling", "closed", "all"] = "open",
    site_id: uuid.UUID | None = None,
    camera_id: uuid.UUID | None = None,
    severity: Severity | None = None,
    incident_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(handler),
    db: Session = Depends(get_db),
):
    """The latest first."""
    query = alerts_in_scope(principal).order_by(Alert.last_at.desc(), Alert.id)
    if state == "open":
        query = query.where(Alert.state != AlertState.CLOSED)
    elif state != "all":
        query = query.where(Alert.state == state)
    if site_id:
        query = query.where(Alert.site_id == site_id)
    if camera_id:
        query = query.where(Alert.camera_id == camera_id)
    if severity:
        query = query.where(Alert.severity == severity)
    if incident_id:
        query = query.where(Alert.incident_id == incident_id)
    return AlertOut.rows(db, list(db.scalars(query.limit(limit).offset(offset))))


class AlertCounts(BaseModel):
    new: int
    handling: int
    # Open alerts per camera.
    cameras: dict[uuid.UUID, int]


@router.get("/alerts/counts", response_model=AlertCounts)
def count_alerts(principal: Principal = Depends(handler), db: Session = Depends(get_db)):
    query = (
        select(Alert.camera_id, Alert.state, func.count())
        .join(Site, Site.id == Alert.site_id)
        .where(principal.site_scope(), Alert.state != AlertState.CLOSED)
        .group_by(Alert.camera_id, Alert.state)
    )
    states, cameras = Counter(), Counter()
    for camera_id, state, n in db.execute(query):
        states[state] += n
        cameras[camera_id] += n
    return AlertCounts(
        new=states[AlertState.NEW], handling=states[AlertState.HANDLING], cameras=cameras
    )


class EmailOut(BaseModel):
    available: bool  # whether this installation can send email
    level: Severity | None


class EmailIn(BaseModel):
    level: Severity | None


@router.get("/alerts/email", response_model=EmailOut)
def read_email(principal: Principal = Depends(handler)):
    return EmailOut(available=bool(get_settings().smtp_host), level=principal.user.alert_email)


@router.put("/alerts/email", response_model=EmailOut)
def set_email(
    body: EmailIn, principal: Principal = Depends(handler), db: Session = Depends(get_db)
):
    """Choose which alerts reach the caller by email: this severity and above, or none."""
    principal.user.alert_email = body.level
    db.commit()
    return read_email(principal)


@router.get("/alerts/{alert_id}", response_model=AlertDetail)
def read_alert(
    alert_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(handler),
    db: Session = Depends(get_db),
):
    """One alert with the people it is about. Recorded in the activity log."""
    alert = get_alert(db, principal, alert_id)
    persons = []
    if principal.can(Permission.PERSON_SEARCH):
        rows = db.execute(
            select(Person.id, Person.number)
            .join(Sighting, Sighting.person_id == Person.id)
            .join(AlertEvent, AlertEvent.sighting_id == Sighting.id)
            .where(AlertEvent.alert_id == alert.id)
            .distinct()
            .order_by(Person.number)
        )
        persons = [PersonRef(id=i, number=n) for i, n in rows]
    events = db.scalars(
        select(AlertEvent.at)
        .where(AlertEvent.alert_id == alert.id)
        .distinct()
        .order_by(AlertEvent.at.desc())
        .limit(50)
    ).all()
    incident = db.get(Incident, alert.incident_id) if alert.incident_id else None
    [row] = AlertOut.rows(db, [alert])
    _audit_alert(db, "alert.viewed", request, principal, alert)
    db.commit()
    return AlertDetail(
        **row.model_dump(),
        incident_number=incident.number if incident else None,
        persons=persons,
        events=events,
    )


@router.get("/alerts/{alert_id}/picture", response_class=Response)
def alert_picture(
    alert_id: uuid.UUID, principal: Principal = Depends(handler), db: Session = Depends(get_db)
):
    alert = get_alert(db, principal, alert_id)
    if alert.picture is None:
        raise not_found("Picture")
    return Response(alert.picture, media_type="image/jpeg")


@router.post("/alerts/{alert_id}/handle", response_model=AlertOut)
def handle_alert(
    alert_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(handler),
    db: Session = Depends(get_db),
):
    """The caller is looking into it."""
    alert = get_alert(db, principal, alert_id, lock=True)
    if alert.state == AlertState.CLOSED:
        raise ApiError(409, "alert_closed", "This alert is already closed")
    if alert.handler_id != principal.user.id:
        alert.state, alert.handler = AlertState.HANDLING, principal.user
        _audit_alert(db, "alert.handled", request, principal, alert)
        db.commit()
    return AlertOut.rows(db, [alert])[0]


class CloseIn(BaseModel):
    outcome: Outcome
    note: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] | None = None


@router.post("/alerts/{alert_id}/close", response_model=AlertOut)
def close_alert(
    alert_id: uuid.UUID,
    body: CloseIn,
    request: Request,
    principal: Principal = Depends(handler),
    db: Session = Depends(get_db),
):
    """Say whether it was real. If the rule applies again later, that is a new alert."""
    alert = get_alert(db, principal, alert_id, lock=True)
    if alert.state == AlertState.CLOSED:
        raise ApiError(409, "alert_closed", "This alert is already closed")
    alert.state, alert.handler, alert.closed_at = AlertState.CLOSED, principal.user, utcnow()
    alert.outcome, alert.note = body.outcome, body.note or None
    gateways.tell(db, alert.site_id, "close_alert", alert_id=str(alert.id))
    _audit_alert(db, "alert.closed", request, principal, alert, outcome=body.outcome)
    db.commit()
    return AlertOut.rows(db, [alert])[0]


class KeepIn(BaseModel):
    days: int = Field(ge=1, le=365)


@router.put("/sites/{site_id}/alert-keep", status_code=204)
def set_alert_keep(
    site_id: uuid.UUID,
    body: KeepIn,
    request: Request,
    principal: Principal = Depends(require(Permission.SITE_MANAGE)),
    db: Session = Depends(get_db),
):
    """How long alerts and closed incidents are kept."""
    site = get_site(db, principal, site_id)
    before, site.alert_keep_days = site.alert_keep_days, body.days
    audit.record(
        db,
        "site.alert_keep_changed",
        request=request,
        actor=principal.user,
        target_type="site",
        target_id=site.id,
        organization_id=site.organization_id,
        details={"site": site.name, "before": before, "after": body.days},
    )
    db.commit()
