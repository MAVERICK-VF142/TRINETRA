"""What a gateway must know about its site. The centre decides it; the gateway only copies."""

import json
import uuid
from datetime import datetime, time

from sqlalchemy import select
from sqlalchemy.orm import Session

from godseye.alerts.models import Rule
from godseye.cameras.models import Camera, CameraState
from godseye.core import crypto
from godseye.core.crypto import DecryptionError
from godseye.sites.models import Organization, Site
from godseye.streams import tokens

SITE = (
    "name",
    "timezone",
    "authorized_networks",
    "reid_enabled",
    "reid_keep_hours",
    "plates_enabled",
    "plates_keep_hours",
    "alert_keep_days",
    "footage_keep_days",
)
CAMERA = (
    "name",
    "vendor",
    "source_type",
    "source_ref",
    "transport",
    "enabled",
    "detect_people",
    "detect_vehicles",
    "record_mode",
    "retired_at",
)
RULE = (
    "camera_id",
    "name",
    "kind",
    "enabled",
    "severity",
    "points",
    "people",
    "vehicles",
    "seconds",
    "count",
    "direction",
    "plates",
    "plate_mode",
    "days",
    "starts",
    "ends",
    "quiet_minutes",
)


def _fields(row, names) -> dict:
    return {"id": str(row.id)} | {n: getattr(row, n) for n in names}


def _plain(value):
    return value.isoformat() if isinstance(value, datetime | time) else str(value)


def _credentials(camera: Camera) -> dict | None:
    if not camera.credentials_encrypted:
        return None
    try:
        return crypto.decrypt_json(camera.credentials_encrypted, camera.id)
    except DecryptionError:
        return None  # the camera will refuse the connection, and be shown as offline


def build(db: Session, site: Site) -> tuple[str, dict]:
    """The settings and a version that changes with them. Contains secrets: do not log."""
    cameras = db.scalars(select(Camera).where(Camera.site_id == site.id).order_by(Camera.id)).all()
    rules = select(Rule).where(Rule.camera_id.in_([c.id for c in cameras])).order_by(Rule.id)
    org = db.get(Organization, site.organization_id)
    config = {
        "organization": {"id": str(org.id), "name": org.name},
        "site": _fields(site, SITE),
        "cameras": [_fields(c, CAMERA) | {"credentials": _credentials(c)} for c in cameras],
        "rules": [_fields(r, RULE) for r in db.scalars(rules)],
    }
    text = json.dumps(config, sort_keys=True, default=_plain)
    config = json.loads(text)
    # Not part of the version: the gateway itself moves it on.
    config["site"]["last_person_number"] = site.last_person_number
    return tokens.config_version(text), config


def apply(db: Session, config: dict) -> None:
    """Make the gateway's copy the same."""

    def put(model, values: dict, **more):
        row_id = uuid.UUID(values["id"])
        row = db.get(model, row_id)
        if row is None:
            row = model(id=row_id)
            db.add(row)
        for name, value in (values | more).items():
            if name != "id":
                setattr(row, name, value)
        return row

    put(Organization, config["organization"])
    db.flush()
    known = db.get(Site, uuid.UUID(config["site"]["id"]))
    number = max(config["site"].pop("last_person_number"), known.last_person_number if known else 0)
    site = put(
        Site,
        config["site"],
        organization_id=uuid.UUID(config["organization"]["id"]),
        last_person_number=number,
    )
    db.flush()
    # First out of each other's way, in case two cameras swapped names.
    for camera in db.scalars(select(Camera)):
        camera.name = str(camera.id)
    db.flush()
    for values in config["cameras"]:
        credentials = values.pop("credentials")
        if values["retired_at"]:
            values["retired_at"] = datetime.fromisoformat(values["retired_at"])
        camera = put(Camera, values, site_id=site.id)
        db.flush()
        old = None
        if camera.credentials_encrypted:
            try:
                old = crypto.decrypt_json(camera.credentials_encrypted, camera.id)
            except DecryptionError:
                old = {}
        if credentials != old:
            sealed = crypto.encrypt_json(credentials, camera.id) if credentials else None
            camera.credentials_encrypted = sealed
        # Then switching it on again counts as a change. The centre notes switching off.
        if not camera.enabled and camera.status:
            camera.status.state = CameraState.DISABLED
    wanted = {r["id"] for r in config["rules"]}
    for rule in db.scalars(select(Rule)).all():
        if str(rule.id) not in wanted:
            db.delete(rule)
    for values in config["rules"]:
        for name in ("starts", "ends"):
            values[name] = time.fromisoformat(values[name]) if values[name] else None
        put(Rule, values | {"camera_id": uuid.UUID(values["camera_id"])})
    db.flush()
