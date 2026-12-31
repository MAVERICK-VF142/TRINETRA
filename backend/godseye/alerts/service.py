"""Turns what rules notice into alerts, joining repeats, and decides who hears about them."""

import uuid
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta

from sqlalchemy import delete, or_, select, update
from sqlalchemy.orm import Session

from godseye.alerts.models import Alert, AlertEvent, AlertState, Email, Rule, RuleKind, Severity
from godseye.auth.models import User, user_sites
from godseye.auth.permissions import ORG_WIDE_ROLES, ROLE_PERMISSIONS, Permission, Role
from godseye.cameras.models import Camera
from godseye.core.config import get_settings
from godseye.core.db import utcnow
from godseye.incidents.models import Incident
from godseye.people.models import Sighting
from godseye.sites.models import Site

EMAIL_WORTHY = timedelta(days=1)
LEVEL = {Severity.LOW: 0, Severity.MEDIUM: 1, Severity.HIGH: 2}


def _open_alert(db: Session, rule: Rule, at: datetime, detail: str | None = None) -> Alert | None:
    # Another number plate is another matter, and must not hide in the alert of the first.
    same = [Alert.detail == detail] if rule.kind == RuleKind.PLATE else []
    query = (
        select(Alert)
        .where(
            *same,
            Alert.rule_id == rule.id,
            Alert.state != AlertState.CLOSED,
            Alert.last_at >= at - timedelta(minutes=rule.quiet_minutes),
        )
        .order_by(Alert.last_at.desc())
        .limit(1)
        .with_for_update()
    )
    return db.scalar(query, execution_options={"populate_existing": True})


def _lock_rule(db: Session, rule_id: uuid.UUID) -> Rule | None:
    """One rule's alerts are decided one at a time, so repeats cannot start two."""
    query = select(Rule).where(Rule.id == rule_id, Rule.enabled).with_for_update()
    return db.scalar(query, execution_options={"populate_existing": True})


def raise_alert(
    db: Session,
    rule_id: uuid.UUID,
    at: datetime,
    sightings: Iterable[uuid.UUID] = (),
    picture: Callable[[], bytes | None] = lambda: None,
    detail: str | None = None,
) -> Alert | None:
    """Record that a rule applied. Joins the rule's open alert if there is a recent one."""
    rule = _lock_rule(db, rule_id)
    if rule is None:  # deleted or switched off a moment ago
        return None
    alert = _open_alert(db, rule, at, detail)
    if alert:
        alert.last_at, alert.times = max(alert.last_at, at), alert.times + 1
    else:
        site_id = db.scalar(select(Camera.site_id).where(Camera.id == rule.camera_id))
        alert = Alert(
            id=uuid.uuid4(),
            site_id=site_id,
            camera_id=rule.camera_id,
            rule_id=rule.id,
            rule_name=rule.name,
            kind=rule.kind,
            severity=rule.severity,
            state=AlertState.NEW,
            first_at=at,
            last_at=at,
            times=1,
            detail=detail,
            picture=picture(),
        )
        db.add(alert)
        db.flush()
        queue_emails(db, alert.id, db.get(Site, site_id), rule.severity, at)
    # A sighting may have been erased meanwhile.
    known = db.scalars(select(Sighting.id).where(Sighting.id.in_(list(sightings)))).all()
    for sighting_id in known or [None]:
        db.add(AlertEvent(alert_id=alert.id, at=at, sighting_id=sighting_id))
    db.flush()
    return alert


def still_applies(db: Session, rule_id: uuid.UUID, at: datetime) -> None:
    """Keep an open alert current while its cause lasts, without counting it again."""
    rule = _lock_rule(db, rule_id)
    alert = _open_alert(db, rule, at) if rule else None
    if alert:
        alert.last_at = max(alert.last_at, at)
        db.flush()


def queue_emails(db: Session, alert_id: uuid.UUID, site: Site, severity: str, at: datetime) -> None:
    # An alert that comes from a site after a long time without a connection is not urgent.
    if not get_settings().smtp_host or at < utcnow() - EMAIL_WORTHY:
        return
    for user in recipients(db, site, Severity(severity)):
        db.add(Email(alert_id=alert_id, user_id=user.id))


def recipients(db: Session, site: Site, severity: Severity) -> list[User]:
    """People who asked for emails about alerts like this and may see the site."""
    roles = [r for r in Role if Permission.ALERT_HANDLE in ROLE_PERMISSIONS[r]]
    assigned = select(user_sites.c.user_id).where(user_sites.c.site_id == site.id)
    query = select(User).where(
        User.is_active,
        User.role.in_(roles),
        User.alert_email.in_([s for s in Severity if LEVEL[s] <= LEVEL[severity]]),
        or_(
            User.role == Role.SUPER_ADMIN,
            (User.organization_id == site.organization_id)
            & (User.role.in_(list(ORG_WIDE_ROLES)) | User.id.in_(assigned)),
        ),
    )
    return list(db.scalars(query))


def forget_pictures_of(db: Session, person_id: uuid.UUID) -> None:
    """Remove the alert pictures in which this person appears."""
    theirs = (
        select(AlertEvent.alert_id)
        .join(Sighting, Sighting.id == AlertEvent.sighting_id)
        .where(Sighting.person_id == person_id)
    )
    db.execute(update(Alert).where(Alert.id.in_(theirs)).values(picture=None))


def forget_expired(db: Session, now: datetime | None = None) -> None:
    """Alerts go after the site's limit. Those in an incident stay until it has been closed
    for that long."""
    now = now or utcnow()
    for site_id, days in db.execute(select(Site.id, Site.alert_keep_days)).all():
        limit = now - timedelta(days=days)
        old = select(Incident.id).where(Incident.site_id == site_id, Incident.closed_at < limit)
        old_ids = db.scalars(old).all()
        db.execute(delete(Alert).where(Alert.incident_id.in_(old_ids)))
        db.execute(delete(Incident).where(Incident.id.in_(old_ids)))
        db.execute(
            delete(Alert).where(
                Alert.site_id == site_id, Alert.incident_id.is_(None), Alert.last_at < limit
            )
        )
