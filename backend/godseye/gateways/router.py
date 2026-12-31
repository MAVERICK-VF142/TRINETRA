import asyncio
import json
import shlex
import uuid
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from anyio import CapacityLimiter, to_thread
from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import AwareDatetime, BaseModel, ValidationError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from starlette.requests import ClientDisconnect

from godseye.audit import service as audit
from godseye.auth.deps import Principal, get_site, require
from godseye.auth.permissions import Permission
from godseye.cameras.models import Camera
from godseye.core.config import get_settings
from godseye.core.db import get_db, new_session
from godseye.core.errors import ApiError, not_found
from godseye.footage import files
from godseye.footage.models import Footage
from godseye.gateways import service
from godseye.gateways.models import Gateway, GatewayWish
from godseye.sites.models import Site
from godseye.streams import tokens

router = APIRouter()
manager = require(Permission.SITE_MANAGE)

LARGEST_SYNC = 16_000_000
LARGEST_FILE = 1_000_000_000


# --- For administrators ------------------------------------------------------------------


class GatewayOut(BaseModel):
    site_id: uuid.UUID
    connected: bool
    seen_at: datetime | None
    created_at: datetime
    report: dict[str, Any]


class KeyOut(BaseModel):
    key: str


def _audit(db, action: str, request: Request, principal: Principal, site: Site) -> None:
    audit.record(
        db,
        action,
        request=request,
        actor=principal.user,
        target_type="site",
        target_id=site.id,
        organization_id=site.organization_id,
        details={"site": site.name},
    )


@router.get("/api/v1/gateways", response_model=list[GatewayOut], tags=["gateways"])
def list_gateways(
    principal: Principal = Depends(require(Permission.SITE_READ)), db: Session = Depends(get_db)
):
    query = select(Gateway).join(Site).where(principal.site_scope()).order_by(Site.name)
    return [
        GatewayOut(
            site_id=g.site_id,
            connected=service.connected(g),
            seen_at=g.seen_at,
            created_at=g.created_at,
            report=g.report,
        )
        for g in db.scalars(query)
    ]


@router.post(
    "/api/v1/sites/{site_id}/gateway", response_model=KeyOut, status_code=201, tags=["gateways"]
)
def set_gateway(
    site_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(manager),
    db: Session = Depends(get_db),
):
    """Let a machine at the site look after its cameras. Shows the machine's key, once.
    For a site that has one, this makes a new key and the old one stops working."""
    site = get_site(db, principal, site_id)
    gateway = service.of_site(db, site.id)
    action = "gateway.key_replaced" if gateway else "gateway.added"
    if gateway is None:
        gateway = Gateway(id=uuid.uuid4(), site_id=site.id, report={})
        db.add(gateway)
    key = service.new_key(gateway)
    _audit(db, action, request, principal, site)
    db.commit()
    return KeyOut(key=key)


@router.delete("/api/v1/sites/{site_id}/gateway", status_code=204, tags=["gateways"])
def remove_gateway(
    site_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(manager),
    db: Session = Depends(get_db),
):
    """The machine can no longer connect. This server looks after the cameras again."""
    site = get_site(db, principal, site_id)
    gateway = service.of_site(db, site.id)
    if gateway is None:
        raise not_found("Gateway")
    # The files are on the machine at the site, out of our reach from now on.
    cameras = select(Camera.id).where(Camera.site_id == site.id)
    db.execute(delete(Footage).where(Footage.at_site, Footage.camera_id.in_(cameras)))
    db.delete(gateway)
    _audit(db, "gateway.removed", request, principal, site)
    db.commit()


# --- For gateways ------------------------------------------------------------------------


def _gateway_id(request: Request) -> uuid.UUID:
    scheme, _, key = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer":
        with new_session() as db:
            if gateway := service.by_key(db, key):
                return gateway.id
    raise ApiError(401, "unknown_gateway", "This gateway key is not valid")


@lru_cache
def _reports() -> CapacityLimiter:
    return CapacityLimiter(8)


class SyncIn(BaseModel):
    sequence: int
    last_command: int
    config_version: str
    now: AwareDatetime
    waiting: int
    rows: list[dict[str, Any]]
    results: dict[str, dict[str, Any]]
    services: dict[str, dict[str, Any]]


async def _limited(request: Request, largest: int):
    size = 0
    async for part in request.stream():
        size += len(part)
        if size > largest:
            raise ApiError(413, "too_large", "That is too much at once")
        yield part


@router.post("/gateway/v1/sync", include_in_schema=False)
async def sync(request: Request):
    # Apart from all others: requests that wait for a gateway must never keep it from reporting.
    gateway_id = await to_thread.run_sync(_gateway_id, request, limiter=_reports())
    raw = b"".join([part async for part in _limited(request, LARGEST_SYNC)])

    def work() -> dict:
        try:
            body = SyncIn.model_validate_json(raw).model_dump() | {"now": json.loads(raw)["now"]}
        except ValidationError as exc:
            raise ApiError(422, "invalid_request", "Not a report from a gateway") from exc
        with new_session() as db:
            return service.sync(db, gateway_id, body)

    return await to_thread.run_sync(work, limiter=_reports())


@router.put("/gateway/v1/footage/{footage_id}", status_code=204, include_in_schema=False)
async def receive_footage(
    footage_id: uuid.UUID, request: Request, gateway_id: uuid.UUID = Depends(_gateway_id)
):
    """A recorded file that somebody here wants to watch or save."""

    def expected() -> int:
        with new_session() as db:
            size = db.scalar(
                select(Footage.size)
                .join(Camera, Camera.id == Footage.camera_id)
                .join(Gateway, Gateway.site_id == Camera.site_id)
                .join(GatewayWish, GatewayWish.item_id == Footage.id)
                .where(
                    GatewayWish.kind == "footage",
                    Gateway.id == gateway_id,
                    Footage.id == footage_id,
                    Footage.at_site,
                    Footage.deleted_at.is_(None),
                )
            )
        if size is None or not get_settings().recordings_dir:
            raise not_found("Footage")
        files.borrowed_folder().mkdir(parents=True, exist_ok=True)
        return size

    size = await run_in_threadpool(expected)
    target: Path = files.borrowed(footage_id)
    partial = target.with_name(f"{footage_id}.{uuid.uuid4().hex}.part")
    try:
        with partial.open("wb") as f:
            async for part in _limited(request, LARGEST_FILE):
                await run_in_threadpool(f.write, part)
        if partial.stat().st_size < size:
            raise ApiError(422, "incomplete", "Part of the file is missing")
        # Tools that read it later look at its content, and a playlist could name our own files.
        with partial.open("rb") as f:
            if f.read(8)[4:] != b"ftyp":
                raise ApiError(422, "not_video", "That is not a recorded file")
        partial.rename(target)
    except ClientDisconnect:
        raise ApiError(422, "incomplete", "Part of the file is missing") from None
    finally:
        partial.unlink(missing_ok=True)


@router.put("/gateway/v1/live/{camera_id}", status_code=204, include_in_schema=False)
async def receive_live(
    camera_id: uuid.UUID, request: Request, gateway_id: uuid.UUID = Depends(_gateway_id)
):
    """A camera's stream, handed on to the media server here for as long as it lasts."""

    def wanted() -> str:
        with new_session() as db:
            if camera_id not in service.live_wanted(db, gateway_id):
                raise not_found("Camera")
            return db.get(Camera, camera_id).media_path

    path = await run_in_threadpool(wanted)
    s = get_settings()
    address = s.media_rtsp_url.removeprefix("rtsp://")
    target = f"rtsp://publisher:{tokens.publish_password(path)}@{address}/{path}"
    ffmpeg = await asyncio.create_subprocess_exec(
        *shlex.split(s.ffmpeg_command),
        # Without the limits it studies the stream for five seconds before passing it on.
        *"-nostdin -loglevel error -probesize 200000 -analyzeduration 500000".split(),
        *"-f mpegts -i pipe:0 -map 0:v:0 -c copy".split(),
        *("-f", "rtsp", "-rtsp_transport", "tcp", target),
        stdin=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async for part in request.stream():
            ffmpeg.stdin.write(part)
            await ffmpeg.stdin.drain()
    except (ClientDisconnect, ConnectionError):
        pass  # the gateway tries again while somebody watches
    finally:
        if ffmpeg.returncode is None:
            ffmpeg.kill()
        await ffmpeg.wait()
