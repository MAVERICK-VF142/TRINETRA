"""Number plates: how they are compared, and when they are forgotten."""

import re
import uuid
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from godseye.alerts.models import Alert, AlertEvent
from godseye.cameras.models import Camera
from godseye.core.db import utcnow
from godseye.people.models import Sighting
from godseye.sites.models import Site

TYPES = ("car", "motorcycle", "bus", "truck", "bicycle")
# Characters that cameras confuse. They count as the same when plates are compared.
ALIKE = ("OQDIBSZG", "00018526")


def tidy(text: str) -> str:
    """A plate as it is stored: capital letters and digits only."""
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def fold(text: str) -> str:
    return tidy(text).translate(str.maketrans(*ALIKE))


def folded(column):
    """The same as ``fold``, done by the database."""
    return func.translate(column, *ALIKE)


FORGOTTEN = {"plate": None, "plate_score": None, "picture": None}


def _vehicles_at(site_id: uuid.UUID):
    at_site = select(Camera.id).where(Camera.site_id == site_id)
    return update(Sighting).where(Sighting.camera_id.in_(at_site), Sighting.kind == "vehicle")


def forget_site(db: Session, site_id: uuid.UUID) -> None:
    named = update(Alert).where(Alert.site_id == site_id, Alert.kind == "plate")
    db.execute(named.values(picture=None, detail=None))
    db.execute(_vehicles_at(site_id).values(**FORGOTTEN))


def forget_plate(db: Session, site_id: uuid.UUID, plate: str) -> None:
    """Also from the alerts that name it or show the vehicle."""
    seen = (
        select(AlertEvent.alert_id)
        .join(Sighting, Sighting.id == AlertEvent.sighting_id)
        .where(folded(Sighting.plate) == fold(plate))
    )
    db.execute(
        update(Alert)
        .where(Alert.site_id == site_id, Alert.id.in_(seen))
        .values(picture=None, detail=None)
    )
    db.execute(
        _vehicles_at(site_id).where(folded(Sighting.plate) == fold(plate)).values(**FORGOTTEN)
    )


def forget_expired(db: Session, now: datetime | None = None) -> None:
    now = now or utcnow()
    for site_id, hours in db.execute(select(Site.id, Site.plates_keep_hours)).all():
        db.execute(
            _vehicles_at(site_id)
            .where(
                Sighting.plate.is_not(None) | Sighting.picture.is_not(None),
                Sighting.ended_at < now - timedelta(hours=hours),
            )
            .values(**FORGOTTEN)
        )
