"""The centre's side of its gateways."""

import hashlib
import secrets
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from godseye.cameras.models import Camera
from godseye.core.db import utcnow
from godseye.core.errors import ApiError
from godseye.gateways import config
from godseye.gateways.models import Gateway, GatewayCommand, GatewayWish
from godseye.gateways.rows import Receiver
from godseye.streams.models import PlaybackSession

SILENT = timedelta(seconds=20)
ANSWER_WITHIN = 10.0
WISH_LASTS = timedelta(seconds=45)


# Waiting for another site takes up a worker. Enough must stay free for everything else.
_WAITING = threading.BoundedSemaphore(16)


@contextmanager
def waiting() -> Iterator[None]:
    if not _WAITING.acquire(blocking=False):
        raise ApiError(503, "busy", "Too many requests are waiting for other sites. Try again")
    try:
        yield
    finally:
        _WAITING.release()


def new_key(gateway: Gateway) -> str:
    secret = secrets.token_urlsafe(32)
    gateway.key_hash = hashlib.sha256(secret.encode()).hexdigest()
    # It may be a new machine, which counts from the start.
    gateway.last_sequence = 0
    return f"{gateway.id.hex}.{secret}"


def by_key(db: Session, key: str) -> Gateway | None:
    name, _, secret = key.partition(".")
    try:
        gateway = db.get(Gateway, uuid.UUID(name))
    except ValueError:
        return None
    given = hashlib.sha256(secret.encode()).hexdigest()
    if gateway is None or not secrets.compare_digest(gateway.key_hash, given):
        return None
    return gateway


def of_site(db: Session, site_id: uuid.UUID) -> Gateway | None:
    return db.scalar(select(Gateway).where(Gateway.site_id == site_id))


def connected(gateway: Gateway) -> bool:
    return gateway.seen_at is not None and gateway.seen_at > utcnow() - SILENT


def tell(db: Session, site_id: uuid.UUID, kind: str, **body) -> None:
    """Have the site's gateway do this as soon as it can, if the site has one."""
    if gateway := of_site(db, site_id):
        db.add(GatewayCommand(gateway_id=gateway.id, kind=kind, body=body))
        db.flush()


def ask(db: Session, gateway: Gateway, kind: str, **body) -> dict:
    """Have the gateway do this now, and wait for its answer. Commits."""
    if not connected(gateway):
        raise ApiError(409, "site_offline", "The site is not connected now. Try again later")
    with waiting():
        return _ask(db, gateway, kind, body)


def _ask(db: Session, gateway: Gateway, kind: str, body: dict) -> dict:
    command = GatewayCommand(gateway_id=gateway.id, kind=kind, body=body)
    db.add(command)
    db.commit()
    deadline = time.monotonic() + ANSWER_WITHIN
    while time.monotonic() < deadline:
        time.sleep(0.2)
        db.refresh(command)
        db.commit()
        if command.result is not None:
            if problem := command.result.get("problem"):
                raise ApiError(409, "refused_at_site", problem)
            return command.result
    raise ApiError(504, "no_answer", "The site has not answered yet. Look again in a minute")


def wish(db: Session, gateway_id: uuid.UUID, kind: str, item_id: uuid.UUID) -> None:
    now = utcnow()
    statement = insert(GatewayWish).values(
        kind=kind, item_id=item_id, gateway_id=gateway_id, asked_at=now
    )
    db.execute(
        statement.on_conflict_do_update(index_elements=["kind", "item_id"], set_={"asked_at": now})
    )
    db.commit()


def live_wanted(db: Session, gateway_id: uuid.UUID) -> list[uuid.UUID]:
    """Cameras that someone is watching, or is about to."""
    asked = select(GatewayWish.item_id).where(
        GatewayWish.gateway_id == gateway_id,
        GatewayWish.kind == "live",
        GatewayWish.asked_at > utcnow() - WISH_LASTS,
    )
    watching = (
        select(PlaybackSession.camera_id)
        .join(Camera, Camera.id == PlaybackSession.camera_id)
        .join(Gateway, Gateway.site_id == Camera.site_id)
        .where(Gateway.id == gateway_id, PlaybackSession.ended_at.is_(None))
    )
    cameras = select(Camera.id).where(
        Camera.enabled, Camera.id.in_(asked.union(watching).scalar_subquery())
    )
    return list(db.scalars(cameras))


def sync(db: Session, gateway_id: uuid.UUID, body: dict) -> dict:
    """Take in what a gateway sends, and answer with what it must do."""
    gateway = db.scalar(select(Gateway).where(Gateway.id == gateway_id).with_for_update())
    now = utcnow()
    if body["sequence"] <= gateway.last_sequence:
        raise ApiError(
            409, "old_request", "A newer request arrived before. Is the key in use twice?"
        )
    gateway.last_sequence = body["sequence"]
    gateway.last_command = max(gateway.last_command, body["last_command"])
    offset = now - datetime.fromisoformat(body["now"])
    receiver = Receiver(db, gateway, offset)
    receiver.store(body["rows"])
    for number, result in body["results"].items():
        command = db.get(GatewayCommand, int(number))
        if command and command.gateway_id == gateway.id:
            command.result = result
    gateway.seen_at = now
    gateway.report = {
        "services": body["services"],
        "waiting": body["waiting"],
        "clock_seconds": round(offset.total_seconds(), 1),
        "refused": gateway.report.get("refused", 0) + receiver.refused,
    }
    old = now - timedelta(days=1)
    db.execute(
        delete(GatewayCommand).where(
            GatewayCommand.gateway_id == gateway.id,
            GatewayCommand.id <= gateway.last_command,
            GatewayCommand.created_at < old,
        )
    )
    db.execute(delete(GatewayWish).where(GatewayWish.asked_at < now - WISH_LASTS))
    commands = db.scalars(
        select(GatewayCommand)
        .where(GatewayCommand.gateway_id == gateway.id, GatewayCommand.id > gateway.last_command)
        .order_by(GatewayCommand.id)
        .limit(100)
    ).all()
    footage = db.scalars(
        select(GatewayWish.item_id)
        .where(GatewayWish.gateway_id == gateway.id, GatewayWish.kind == "footage")
        .order_by(GatewayWish.asked_at)
    ).all()
    answer = {
        "commands": [{"id": c.id, "kind": c.kind, "body": c.body} for c in commands],
        "footage": [str(i) for i in footage],
        "live": [str(i) for i in live_wanted(db, gateway.id)],
    }
    version, settings = config.build(db, gateway.site)
    if version != body["config_version"]:
        answer |= {"config_version": version, "config": settings}
    if not body["rows"] and not body["results"]:
        # Nothing that must survive a power failure, so do not make a hard disk wait.
        db.execute(text("SET LOCAL synchronous_commit = off"))
    db.commit()
    return answer
