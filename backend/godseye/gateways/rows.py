"""Which rows a gateway sends to the centre, and how the centre stores them.

The gateway sends the present state of every row that changed, not the changes. Sending one
twice, or after a long time without a connection, gives the same result."""

import base64
import logging
import math
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import LargeBinary, Uuid, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DataError, IntegrityError
from sqlalchemy.orm import Session

from godseye.alerts import service as alerts
from godseye.alerts.models import Alert, AlertEvent, Rule
from godseye.cameras.models import Camera, CameraStateChange, CameraStatus
from godseye.core.db import utcnow
from godseye.footage import files
from godseye.footage.models import Footage
from godseye.gateways.models import Gateway, GatewayCommand, Outbox
from godseye.people.models import Person, Sighting
from godseye.vehicles import service as vehicles

log = logging.getLogger(__name__)

# In the order in which they must arrive: what others refer to comes first.
# What stays at the site is not listed: appearance vectors, and how alerts are handled.
KINDS: dict[str, tuple[type, tuple[str, ...]]] = {
    "persons": (Person, ("id", "site_id", "number")),
    "sightings": (
        Sighting,
        (
            "id",
            "camera_id",
            "kind",
            "person_id",
            "started_at",
            "ended_at",
            "match_score",
            "suggested_person_id",
            "suggested_score",
            "corrected",
            "vehicle",
            "plate",
            "plate_score",
        ),
    ),
    "sighting_pictures": (Sighting, ("id", "picture")),
    "alerts": (
        Alert,
        (
            "id",
            "site_id",
            "camera_id",
            "rule_id",
            "rule_name",
            "kind",
            "severity",
            "first_at",
            "last_at",
            "times",
            "detail",
        ),
    ),
    "alert_pictures": (Alert, ("id", "picture")),
    "alert_events": (AlertEvent, ("id", "alert_id", "at", "sighting_id")),
    "camera_status": (
        CameraStatus,
        (
            "camera_id",
            "state",
            "detail",
            "since",
            "checked_at",
            "last_data_at",
            "bytes_received",
            "tracks",
        ),
    ),
    "state_changes": (CameraStateChange, ("id", "camera_id", "at", "state", "detail")),
    "footage": (
        Footage,
        (
            "id",
            "camera_id",
            "file",
            "started_at",
            "ended_at",
            "header",
            "size",
            "writing",
            "undecided",
            "deleted_at",
            "deleted_because",
        ),
    ),
}
# Not sent by gateways from before 0007. The site must not lose its rows for that.
NEWER = {"sightings": {"vehicle", "plate", "plate_score"}}
ROWS = 500
BYTES = 3_000_000
PICTURE = 2_000_000


def _encode(value: Any) -> Any:
    if isinstance(value, bytes):
        return base64.b64encode(value).decode()
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value) if isinstance(value, uuid.UUID) else value


def _decode(model: type, values: dict) -> dict:
    out = {}
    for name, value in values.items():
        column = model.__table__.c[name]
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("not a number that can be shown")
        if value is not None:
            if isinstance(column.type, Uuid):
                value = uuid.UUID(value)
            elif isinstance(column.type, LargeBinary):
                value = base64.b64decode(value, validate=True)
            elif column.type.python_type is datetime:
                value = datetime.fromisoformat(value)
        out[name] = value
    return out


# --- At the gateway ----------------------------------------------------------------------


def collect(db: Session) -> tuple[list[dict], dict[tuple[str, str], int], int]:
    """What to send next, the versions it stands for, and how much waits in all.

    Needs a repeatable-read transaction: then whatever a row refers to was either sent
    before or is in the outbox too, and comes first."""
    order = select(Outbox).order_by(Outbox.gone, Outbox.rank, Outbox.version).limit(ROWS)
    items, versions, size = [], {}, 0
    for entry in db.scalars(order).all():
        if size > BYTES:
            break
        model, names = KINDS[entry.kind]
        row = None
        if not entry.gone:
            columns = [model.__table__.c[n] for n in names]
            key = columns[0]
            value = uuid.UUID(entry.row_id) if isinstance(key.type, Uuid) else int(entry.row_id)
            found = db.execute(select(*columns).where(key == value)).first()
            row = {k: _encode(v) for k, v in found._mapping.items()} if found else None
        items.append({"kind": entry.kind, "id": entry.row_id, "row": row})
        versions[entry.kind, entry.row_id] = entry.version
        size += 300 + len((row or {}).get("picture") or "")
    waiting = db.scalar(select(func.count()).select_from(Outbox))
    return items, versions, waiting


def sent(db: Session, versions: dict[tuple[str, str], int]) -> None:
    """Strike off what arrived, except rows that changed again meanwhile."""
    # Rows that the worker is writing right now are skipped and simply sent again.
    held = select(Outbox).where(Outbox.version.in_(versions.values()))
    for entry in db.scalars(held.with_for_update(skip_locked=True)).all():
        db.delete(entry)
    db.commit()


# --- At the centre -----------------------------------------------------------------------


class Refused(Exception):
    """A gateway may only write about its own site."""


class Receiver:
    def __init__(self, db: Session, gateway: Gateway, clock_offset) -> None:
        self.db, self.gateway, self.site = db, gateway, gateway.site
        self.offset = clock_offset  # add it to the gateway's times to get ours
        self.cameras = set(db.scalars(select(Camera.id).where(Camera.site_id == self.site.id)))
        waiting = db.execute(
            select(GatewayCommand.kind, GatewayCommand.body).where(
                GatewayCommand.gateway_id == gateway.id, GatewayCommand.id > gateway.last_command
            )
        ).all()
        # Erased here, but the gateway has not heard yet. It must not bring them back.
        self.erased = {uuid.UUID(b["person_id"]) for k, b in waiting if k == "erase"}
        self.nobody = not self.site.reid_enabled or any(k == "forget_site" for k, _ in waiting)
        self.no_plates = not self.site.plates_enabled or any(
            k == "forget_plates" for k, _ in waiting
        )
        self.erased_plates = {vehicles.fold(b["plate"]) for k, b in waiting if k == "forget_plate"}
        self.refused = 0

    def store(self, items: list[dict]) -> None:
        for item in items:
            try:
                with self.db.begin_nested():
                    self._store(item["kind"], item["id"], item["row"])
            except (Refused, DataError, IntegrityError, ValueError, KeyError, TypeError) as exc:
                # One bad row must not hold up all others for ever.
                self.refused += 1
                log.warning(
                    "gateway row refused",
                    extra={"kind": str(item.get("kind"))[:24], "reason": type(exc).__name__},
                )

    def _store(self, kind: str, row_id: str, row: dict | None) -> None:
        model, names = KINDS[kind]
        if row is None:
            if kind in ("persons", "sightings", "footage"):
                self._delete(model, uuid.UUID(row_id))
            return
        if set(row) - set(names) or set(names) - set(row) - NEWER.get(kind, set()):
            raise Refused
        getattr(self, f"_{kind}")(_decode(model, row))

    def _delete(self, model: type, row_id: uuid.UUID) -> None:
        ours = Person.site_id == self.site.id
        if model is not Person:
            ours = model.camera_id.in_(self.cameras)
        if model is Footage:
            ours &= Footage.at_site
        self.db.execute(delete(model).where(model.id == row_id, ours))

    def _own(self, camera_id: uuid.UUID) -> None:
        if camera_id not in self.cameras:
            raise Refused

    def _put(self, model: type, values: dict, own, only: tuple[str, ...] | None = None) -> None:
        """Insert or update. ``own`` keeps it from changing another site's row."""
        key = next(iter(values))
        statement = insert(model).values(**values)
        changes = {n: statement.excluded[n] for n in only or values if n != key}
        statement = statement.on_conflict_do_update(index_elements=[key], set_=changes, where=own)
        # Returns nothing when the row exists and is not theirs.
        if self.db.execute(statement.returning(getattr(model, key))).first() is None:
            raise Refused

    def _person_here(self, person_id: uuid.UUID | None) -> uuid.UUID | None:
        if person_id is None or self.nobody:
            return None
        here = select(Person.id).where(Person.id == person_id, Person.site_id == self.site.id)
        return self.db.scalar(here)

    def _persons(self, v: dict) -> None:
        if v["site_id"] != self.site.id:
            raise Refused
        if self.nobody or v["id"] in self.erased:
            return
        self._put(Person, v, Person.site_id == self.site.id)
        self.site.last_person_number = max(self.site.last_person_number, v["number"])

    def _sightings(self, v: dict) -> None:
        self._own(v["camera_id"])
        if v["person_id"] in self.erased:
            return
        v["person_id"] = self._person_here(v["person_id"])
        v["suggested_person_id"] = self._person_here(v["suggested_person_id"])
        if v["suggested_person_id"] is None:
            v["suggested_score"] = None
        if v["person_id"] is None:
            v["match_score"] = None
        if v.get("vehicle") not in (None, *vehicles.TYPES):
            raise Refused
        if v.get("plate") is not None:
            if v["plate"] != vehicles.tidy(v["plate"]):
                raise Refused
            if self.no_plates or vehicles.fold(v["plate"]) in self.erased_plates:
                v["plate"] = v["plate_score"] = None
        self._put(Sighting, v, Sighting.camera_id.in_(self.cameras))

    def _picture(self, picture: bytes | None) -> bytes | None:
        if picture and (len(picture) > PICTURE or not picture.startswith(b"\xff\xd8\xff")):
            raise Refused
        return picture

    def _sighting_pictures(self, v: dict) -> None:
        mine = (Sighting.id == v["id"]) & Sighting.camera_id.in_(self.cameras)
        seen = self.db.execute(select(Sighting.kind, Sighting.plate).where(mine)).first()
        if seen is None:
            return
        # A vehicle keeps its picture as long as its plate, which arrived before.
        unwanted = seen.plate is None if seen.kind == "vehicle" else self.nobody
        picture = None if unwanted else self._picture(v["picture"])
        self.db.execute(update(Sighting).where(mine).values(picture=picture))

    def _forgotten(self, detail: str | None) -> bool:
        """Whether an alert names a plate that was erased here."""
        text = vehicles.fold(detail or "")
        return self.no_plates or any(plate in text for plate in self.erased_plates)

    def _alerts(self, v: dict) -> None:
        self._own(v["camera_id"])
        if v["site_id"] != self.site.id:
            raise Refused
        if not self.db.scalar(
            select(Rule.id).where(Rule.id == v["rule_id"], Rule.camera_id == v["camera_id"])
        ):
            v["rule_id"] = None  # deleted here meanwhile
        if v["kind"] == "plate" and self._forgotten(v["detail"]):
            v["detail"] = None
        new = self.db.get(Alert, v["id"]) is None
        # Who handles it and how it ended is decided here.
        own = Alert.site_id == self.site.id
        self._put(Alert, v | {"state": "new"}, own, only=("last_at", "times"))
        if new:
            alerts.queue_emails(self.db, v["id"], self.site, v["severity"], v["first_at"])

    def _alert_pictures(self, v: dict) -> None:
        mine = (Alert.id == v["id"]) & (Alert.site_id == self.site.id)
        alert = self.db.execute(select(Alert.kind, Alert.detail).where(mine)).first()
        erased = alert and alert.kind == "plate" and alert.detail is None
        picture = None if erased else self._picture(v["picture"])
        self.db.execute(update(Alert).where(mine).values(picture=picture))

    def _alert_events(self, v: dict) -> None:
        here = select(Alert.id).where(Alert.site_id == self.site.id)
        if self.db.scalar(here.where(Alert.id == v["alert_id"])) is None:
            return  # expired here meanwhile
        if not self.db.scalar(
            select(Sighting.id).where(
                Sighting.id == v["sighting_id"], Sighting.camera_id.in_(self.cameras)
            )
        ):
            v["sighting_id"] = None
        self._put(AlertEvent, v, AlertEvent.alert_id.in_(here))

    def _camera_status(self, v: dict) -> None:
        self._own(v["camera_id"])
        # Its age matters more than the time on the gateway's clock.
        v["checked_at"] = min(v["checked_at"] + self.offset, utcnow())
        self._put(CameraStatus, v, CameraStatus.camera_id.in_(self.cameras))

    def _state_changes(self, v: dict) -> None:
        self._own(v["camera_id"])
        del v["id"]  # numbered separately on each machine
        same = [getattr(CameraStateChange, k) == v[k] for k in ("camera_id", "at", "state")]
        if self.db.scalar(select(CameraStateChange.id).where(*same).limit(1)) is None:
            self.db.add(CameraStateChange(**v))
            self.db.flush()

    def _footage(self, v: dict) -> None:
        self._own(v["camera_id"])
        if files.started(v["file"]) is None:
            raise Refused
        own = Footage.camera_id.in_(self.cameras) & Footage.at_site
        self._put(Footage, v | {"at_site": True}, own)
