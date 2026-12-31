import hmac
import time
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from godseye.audit import service as audit
from godseye.auth.deps import Principal, principal_for_session, require
from godseye.auth.permissions import Permission
from godseye.cameras.models import Camera, SourceType
from godseye.cameras.service import get_camera
from godseye.core.config import get_settings
from godseye.core.db import get_db, utcnow
from godseye.core.errors import ApiError
from godseye.gateways import service as gateways
from godseye.gateways.models import Gateway
from godseye.streams import tokens
from godseye.streams.mediamtx import MediaServer, MediaUnavailable
from godseye.streams.models import PlaybackSession, ServiceHeartbeat
from godseye.streams.supervisor import heartbeat_limit, may_watch

router = APIRouter()
LIVE_WITHIN = 10.0


class PlaybackOut(BaseModel):
    token: str
    expires_at: datetime
    webrtc_url: str
    hls_url: str


@router.post("/api/v1/cameras/{camera_id}/playback", response_model=PlaybackOut, tags=["cameras"])
def start_playback(
    camera_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.CAMERA_VIEW_LIVE)),
    db: Session = Depends(get_db),
):
    """Issue a short-lived token. Send it to the media server as ``Authorization: Bearer``."""
    camera = get_camera(db, principal, camera_id)
    if camera.retired_at or not camera.enabled:
        raise ApiError(409, "camera_disabled", "This camera is not enabled")
    if gateway := gateways.of_site(db, camera.site_id):
        with gateways.waiting():
            _bring_live(db, gateway, camera)
    token, expires = tokens.issue_playback(camera.media_path, principal.session.id)
    s = get_settings()
    return PlaybackOut(
        token=token,
        expires_at=expires,
        webrtc_url=f"{s.webrtc_public_url}/{camera.media_path}/whep",
        hls_url=f"{s.hls_public_url}/{camera.media_path}/index.m3u8",
    )


def _bring_live(db: Session, gateway: Gateway, camera: Camera) -> None:
    """Have the site send this camera's picture, and wait a moment for it to arrive."""
    if not gateways.connected(gateway):
        raise ApiError(503, "site_offline", "The site is not connected now")
    media, deadline = MediaServer(), time.monotonic() + LIVE_WITHIN
    while True:
        gateways.wish(db, gateway.id, "live", camera.id)
        try:
            if media.paths().get(camera.media_path, {}).get("ready"):
                return
        except MediaUnavailable as exc:
            raise ApiError(503, "media_unavailable", "The media server is unreachable") from exc
        if time.monotonic() > deadline:
            raise ApiError(503, "on_its_way", "The site has not sent a picture yet")
        time.sleep(0.4)


class ServiceOut(BaseModel):
    name: str
    alive: bool
    seen_at: datetime
    detail: dict[str, Any]


@router.get("/api/v1/system/services", response_model=list[ServiceOut], tags=["system"])
def list_services(
    principal: Principal = Depends(require(Permission.CAMERA_READ)), db: Session = Depends(get_db)
):
    limit = utcnow() - heartbeat_limit()
    return [
        ServiceOut(name=h.name, alive=h.seen_at > limit, seen_at=h.seen_at, detail=h.detail)
        for h in db.scalars(select(ServiceHeartbeat).order_by(ServiceHeartbeat.name))
    ]


class MediaAuthIn(BaseModel):
    user: str = ""
    password: str = ""
    token: str = ""
    ip: str = ""
    action: str
    path: str = ""
    protocol: str = ""
    id: uuid.UUID | None = None


DENIED = ApiError(401, "media_denied", "Not allowed")


def _matches(given: str, expected: str) -> bool:
    return hmac.compare_digest(given.encode(), expected.encode())


def _camera_for_path(db: Session, path: str) -> Camera | None:
    try:
        return db.get(Camera, uuid.UUID(path.removeprefix("cam-")))
    except ValueError:
        return None


@router.post("/internal/media/auth", status_code=204, include_in_schema=False)
def media_auth(body: MediaAuthIn, request: Request, db: Session = Depends(get_db)):
    """The media server asks here before every action. Anything not recognized is refused."""
    if body.action == "api":
        expected = get_settings().media_api_password.get_secret_value()
        if body.user == "backend" and _matches(body.password, expected):
            return
        raise DENIED
    camera = _camera_for_path(db, body.path)
    if camera is None:
        raise DENIED
    if body.action == "publish":
        if (
            (camera.source_type != SourceType.RTSP or gateways.of_site(db, camera.site_id))
            and camera.enabled
            and body.user == "publisher"
            and _matches(body.password, tokens.publish_password(body.path))
        ):
            return
        raise DENIED
    if body.action == "read" and body.protocol == "rtsp" and body.user == "relay":
        if camera.enabled and _matches(body.password, tokens.relay_password(body.path)):
            return
        raise DENIED
    if body.action == "read" and body.protocol == "rtsp":
        if (
            camera.enabled
            and (camera.detect_people or camera.detect_vehicles)
            and body.user == "vision"
            and _matches(body.password, tokens.analysis_password(body.path))
        ):
            return
        raise DENIED
    if body.action != "read" or body.protocol not in ("webrtc", "hls") or body.id is None:
        raise DENIED
    session_id = tokens.verify_playback(body.token, body.path)
    if session_id is None or not may_watch(db, session_id, camera):
        raise DENIED
    user = principal_for_session(db, session_id).user
    added = db.execute(
        insert(PlaybackSession)
        .values(
            id=body.id,
            protocol=body.protocol,
            camera_id=camera.id,
            user_id=user.id,
            auth_session_id=session_id,
            started_at=utcnow(),
        )
        .on_conflict_do_nothing()
    )
    if added.rowcount:
        audit.record(
            db,
            "camera.viewed",
            request=request,
            actor=user,
            target_type="camera",
            target_id=camera.id,
            organization_id=camera.site.organization_id,
            details={"protocol": body.protocol, "viewer_ip": body.ip},
        )
    db.commit()
