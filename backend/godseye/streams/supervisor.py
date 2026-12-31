"""Keeps the media server in step with the database, and records what each camera is doing."""

import hashlib
import json
import logging
import time
import uuid
from datetime import datetime, timedelta

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session, joinedload

from godseye.alerts import service as alerts
from godseye.alerts.engine import RuleSpec
from godseye.alerts.models import Alert, AlertEvent, Rule, RuleKind
from godseye.auth.deps import principal_for_session
from godseye.auth.permissions import Permission
from godseye.cameras.models import Camera, CameraState, CameraStateChange, CameraStatus
from godseye.cameras.sources import media_config
from godseye.core.config import get_settings
from godseye.core.crypto import DecryptionError
from godseye.core.db import get_engine, new_session, utcnow
from godseye.core.errors import ApiError
from godseye.gateways import service as gateway_service
from godseye.gateways.models import Gateway
from godseye.sites.models import Site
from godseye.streams.mediamtx import MediaRejected, MediaServer, MediaUnavailable
from godseye.streams.models import PlaybackSession, ServiceHeartbeat

log = logging.getLogger(__name__)

NAME = "stream-supervisor"
CONNECT_GRACE = timedelta(seconds=15)
STALL_AFTER = timedelta(seconds=15)
HISTORY_KEPT = timedelta(days=90)
LOCK_ID = 0x60D5E4E
DOWN = (CameraState.OFFLINE, CameraState.STALLED, CameraState.BLOCKED, CameraState.ERROR)


def heartbeat_limit() -> timedelta:
    return timedelta(seconds=max(15, 3 * get_settings().supervisor_interval_seconds))


def may_watch(db: Session, auth_session_id: uuid.UUID, camera: Camera | None) -> bool:
    principal = principal_for_session(db, auth_session_id)
    if principal is None or camera is None or not camera.enabled or camera.retired_at:
        return False
    in_scope = select(Site.id).where(Site.id == camera.site_id, principal.site_scope())
    return principal.can(Permission.CAMERA_VIEW_LIVE) and db.scalar(in_scope) is not None


class Supervisor:
    def __init__(self, media: MediaServer | None = None) -> None:
        self.media = media or MediaServer()
        # Hash of the settings last sent for each path, and when. Kept in memory: after a
        # restart everything is sent again, which does not interrupt unchanged streams.
        self._applied: dict[str, tuple[str, datetime]] = {}
        self.away: list[Camera] = []  # cameras that a gateway looks after
        self._pruned_at = datetime.min.replace(tzinfo=utcnow().tzinfo)

    def _record_gap(self, db: Session, cameras: list[Camera]) -> None:
        """If nobody was watching for a while, say so in the history instead of implying that
        the last known state continued."""
        last = db.get(ServiceHeartbeat, NAME, populate_existing=True)
        if last is None or utcnow() - last.seen_at <= heartbeat_limit():
            return
        for camera in cameras:
            if camera.status and camera.status.state != CameraState.UNKNOWN:
                self._change(db, camera, CameraState.UNKNOWN, "Not monitored", last.seen_at)

    def _change(
        self, db: Session, camera: Camera, state: CameraState, detail: str | None, at: datetime
    ) -> None:
        camera.status.state, camera.status.since = state, at
        db.add(CameraStateChange(camera_id=camera.id, at=at, state=state, detail=detail))
        log.info("camera state", extra={"camera_id": str(camera.id), "state": state})

    def tick(self, db: Session) -> None:
        everywhere = db.scalars(
            select(Camera)
            .where(Camera.enabled, Camera.retired_at.is_(None))
            .options(joinedload(Camera.site), joinedload(Camera.status))
            .execution_options(populate_existing=True)
        ).all()
        gateways = {
            g.site_id: g
            for g in db.scalars(select(Gateway).execution_options(populate_existing=True))
        }
        cameras = [c for c in everywhere if c.site_id not in gateways]
        self.away = [c for c in everywhere if c.site_id in gateways]
        self._record_gap(db, cameras)
        try:
            self._reconcile(db, cameras)
            self._check_viewers(db)
            self._check_rules(db, [(c, c.status) for c in cameras])
            self._check_rules(db, self._silent(gateways))
            detail = {"media_server": "ok"}
        except MediaUnavailable as exc:
            for camera in cameras:
                self._observe(db, camera, CameraState.UNKNOWN, "The media server is unreachable")
            detail = {"media_server": "unreachable", "reason": str(exc)}
        now = utcnow()
        db.merge(ServiceHeartbeat(name=NAME, seen_at=now, detail=detail))
        if now - self._pruned_at > timedelta(hours=1):
            db.execute(delete(CameraStateChange).where(CameraStateChange.at < now - HISTORY_KEPT))
            db.execute(delete(PlaybackSession).where(PlaybackSession.ended_at < now - HISTORY_KEPT))
            alerts.forget_expired(db, now)
            self._pruned_at = now
        db.commit()

    def _reconcile(self, db: Session, cameras: list[Camera]) -> None:
        configured, running = self.media.configured(), self.media.paths()
        wanted: set[str] = set()
        for camera in cameras:
            path = camera.media_path
            try:
                config = media_config(camera)
                self._apply(path, config, path in configured)
            except ApiError as exc:
                blocked = exc.code == "network_not_authorized"
                state = CameraState.BLOCKED if blocked else CameraState.ERROR
                self._observe(db, camera, state, exc.message)
            except DecryptionError:
                self._observe(db, camera, CameraState.ERROR, "Stored credentials cannot be read")
            except MediaRejected as exc:
                wanted.add(path)
                self._observe(db, camera, CameraState.ERROR, f"Media server refused it: {exc}")
            else:
                wanted.add(path)
                self._judge(db, camera, running.get(path) or {})
        for camera in self.away:
            # A gateway sends the picture when somebody wants to watch.
            wanted.add(camera.media_path)
            self._apply(camera.media_path, {"source": "publisher"}, camera.media_path in configured)
        for path in configured - wanted:
            if path.startswith("cam-"):
                self.media.remove(path)
                self._applied.pop(path, None)

    def _silent(self, gateways: dict[uuid.UUID, Gateway]) -> list[tuple[Camera, CameraStatus]]:
        """Cameras of sites that stopped reporting. Cutting a site off must not go unnoticed."""
        limit, silent = utcnow() - gateway_service.SILENT, []
        for camera in self.away:
            seen = gateways[camera.site_id].seen_at
            if seen and seen < limit:
                detail = "The site is not connected"
                down = CameraStatus(state=CameraState.OFFLINE, since=seen, detail=detail)
                silent.append((camera, down))
        return silent

    def _check_rules(self, db: Session, cameras: list[tuple[Camera, CameraStatus]]) -> None:
        """Raise an alert, once per breakdown, for cameras that give no picture."""
        now, by_id = utcnow(), {c.id: (c, status) for c, status in cameras}
        rules = select(Rule).where(
            Rule.enabled, Rule.kind == RuleKind.CAMERA_DOWN, Rule.camera_id.in_(by_id)
        )
        for rule in db.scalars(rules).all():
            camera, status = by_id[rule.camera_id]
            if (
                status is None
                or status.state not in DOWN
                or now - status.since < timedelta(seconds=rule.seconds)
                or not RuleSpec.of(rule, camera.site.timezone).active(now.timestamp())
            ):
                continue
            raised = select(AlertEvent.id).join(Alert, Alert.id == AlertEvent.alert_id)
            raised = raised.where(Alert.rule_id == rule.id, AlertEvent.at >= status.since)
            if db.scalar(raised.limit(1)):
                alerts.still_applies(db, rule.id, now)
            else:
                alerts.raise_alert(db, rule.id, now, detail=status.detail)

    def _apply(self, path: str, config: dict, exists: bool) -> None:
        digest = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
        if not exists or self._applied.get(path, ("",))[0] != digest:
            self.media.apply(path, config, exists)
            self._applied[path] = (digest, utcnow())

    def _judge(self, db: Session, camera: Camera, running: dict) -> None:
        now, status = utcnow(), camera.status
        if not running.get("ready"):
            waiting = now - self._applied[camera.media_path][1] < CONNECT_GRACE
            state = CameraState.CONNECTING if waiting else CameraState.OFFLINE
            detail = None if waiting else "No stream: check its power, network and credentials"
            return self._observe(db, camera, state, detail)
        received = running.get("bytesReceived", 0)
        fresh = status is None or received != status.bytes_received
        last_data = now if fresh else status.last_data_at
        flowing = last_data is not None and now - last_data <= STALL_AFTER
        state = CameraState.ONLINE if flowing else CameraState.STALLED
        detail = None if flowing else "Connected, but no data is arriving"
        tracks = [
            {
                "codec": t.get("codec"),
                **{k: (t.get("codecProps") or {}).get(k) for k in ("width", "height")},
            }
            for t in running.get("tracks2") or []
        ]
        self._observe(db, camera, state, detail, received, last_data, tracks)

    def _observe(
        self,
        db: Session,
        camera: Camera,
        state: CameraState,
        detail: str | None,
        received: int | None = None,
        last_data: datetime | None = None,
        tracks: list | None = None,
    ) -> None:
        now, status = utcnow(), camera.status
        if status is None:
            status = camera.status = CameraStatus(since=now, bytes_received=0, tracks=[])
        if status.state != state:
            self._change(db, camera, state, detail, now)
        status.detail, status.checked_at = detail, now
        if received is not None:
            status.bytes_received = received
            status.last_data_at = last_data
            status.tracks = tracks or []

    def _check_viewers(self, db: Session) -> None:
        """Disconnect viewers who may no longer watch. The media server asks only once, when
        they connect, so signing someone out would otherwise not stop their video."""
        connected = self.media.viewers()
        open_sessions = select(PlaybackSession).where(PlaybackSession.ended_at.is_(None))
        for viewer in db.scalars(open_sessions).all():
            session_id = str(viewer.id)
            if session_id not in connected:
                # Allow for one that has been authorized but is not listed yet.
                if utcnow() - viewer.started_at > CONNECT_GRACE:
                    viewer.ended_at = utcnow()
            elif not may_watch(db, viewer.auth_session_id, db.get(Camera, viewer.camera_id)):
                try:
                    self.media.kick(connected[session_id], session_id)
                except MediaRejected:
                    continue  # it may have just left; the next pass will tell
                viewer.ended_at = utcnow()
                log.info("viewer disconnected", extra={"playback_session": session_id})


def run() -> None:
    from godseye.core import logging as app_logging

    app_logging.configure(get_settings().log_level)
    interval = get_settings().supervisor_interval_seconds
    # One supervisor at a time. The lock is released if this process or its connection dies.
    with get_engine().connect().execution_options(isolation_level="AUTOCOMMIT") as lock:
        while not lock.scalar(text("SELECT pg_try_advisory_lock(:id)"), {"id": LOCK_ID}):
            log.warning("another supervisor is running; waiting")
            time.sleep(interval)
        supervisor = Supervisor()
        log.info("supervisor started")
        while True:
            started = time.monotonic()
            # Outside the try: losing the lock connection must stop this process.
            lock.execute(text("SELECT 1"))
            try:
                with new_session() as db:
                    supervisor.tick(db)
            except Exception:
                log.exception("supervisor pass failed")
            time.sleep(max(0.5, interval - (time.monotonic() - started)))
