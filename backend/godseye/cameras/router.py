import uuid
from collections import Counter
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.orm import Session, joinedload

from godseye.audit import service as audit
from godseye.auth.deps import Principal, get_site, require
from godseye.auth.permissions import Permission
from godseye.cameras import sources
from godseye.cameras.models import (
    Camera,
    CameraGroup,
    CameraState,
    CameraStateChange,
    RecordMode,
    SourceType,
    camera_group_members,
)
from godseye.cameras.onvif import OnvifClient, discover
from godseye.cameras.service import get_camera
from godseye.core import crypto
from godseye.core.config import get_settings
from godseye.core.db import get_db, utcnow
from godseye.core.errors import ApiError, not_found
from godseye.footage.models import Footage
from godseye.gateways import service as gateways
from godseye.sites.models import Location, Site
from godseye.streams.supervisor import heartbeat_limit

router = APIRouter(prefix="/api/v1", tags=["cameras"])

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Host = Annotated[str, StringConstraints(strip_whitespace=True, max_length=45)]
Port = Annotated[int, Field(ge=1, le=65535)]
RECORDING_SEEN = timedelta(seconds=45)
Transport = Literal["tcp", "udp", "automatic"]


class Credentials(BaseModel):
    username: str | None = Field(None, max_length=128)
    password: SecretStr | None = Field(None, max_length=256)


class RtspSource(Credentials):
    type: Literal["rtsp"]
    # Secret, because people paste URLs that contain passwords.
    url: SecretStr = Field(max_length=1024)
    transport: Transport = "tcp"


class VendorSource(Credentials):
    """A camera, or one channel of an NVR or DVR, from a known manufacturer."""

    type: Literal["vendor"]
    vendor: Literal["hikvision", "dahua", "axis"]
    host: Host
    port: Port = 554
    channel: int = Field(1, ge=1, le=256)
    stream: Literal["main", "sub"] = "main"
    transport: Transport = "tcp"


class OnvifTarget(Credentials):
    host: Host
    port: Port = 80


class OnvifSource(OnvifTarget):
    type: Literal["onvif"]
    profile_token: str | None = Field(None, max_length=256)
    transport: Transport = "tcp"


class UsbSource(BaseModel):
    type: Literal["usb"]
    device: str


class FileSource(BaseModel):
    type: Literal["file"]
    filename: str


Source = Annotated[
    RtspSource | VendorSource | OnvifSource | UsbSource | FileSource, Field(discriminator="type")
]


class CameraIn(BaseModel):
    site_id: uuid.UUID
    location_id: uuid.UUID | None = None
    name: Name
    enabled: bool = True
    detect_people: bool = False
    detect_vehicles: bool = False
    record_mode: RecordMode = RecordMode.OFF
    source: Source


class CameraPatch(BaseModel):
    name: Name | None = None
    location_id: uuid.UUID | None = None
    enabled: bool | None = None
    detect_people: bool | None = None
    detect_vehicles: bool | None = None
    record_mode: RecordMode | None = None
    source: Source | None = None


class CameraOut(BaseModel):
    """Has no stream address: only camera managers see even the host."""

    id: uuid.UUID
    site_id: uuid.UUID
    location_id: uuid.UUID | None
    name: str
    vendor: str | None
    source_type: SourceType
    source_host: str | None
    has_credentials: bool
    enabled: bool
    detect_people: bool
    detect_vehicles: bool
    record_mode: RecordMode
    recording: bool  # footage is arriving right now
    created_at: datetime
    state: CameraState
    state_detail: str | None
    state_since: datetime | None
    last_data_at: datetime | None
    tracks: list[dict[str, Any]]

    @classmethod
    def of(cls, db: Session, camera: Camera, principal: Principal) -> "CameraOut":
        return cls.rows(db, [camera], principal)[0]

    @classmethod
    def rows(cls, db: Session, cameras: list[Camera], principal: Principal) -> list["CameraOut"]:
        fresh = select(Footage.camera_id).where(
            Footage.camera_id.in_([c.id for c in cameras]),
            Footage.deleted_at.is_(None),
            Footage.ended_at > utcnow() - RECORDING_SEEN,
        )
        recording = set(db.scalars(fresh.distinct()))
        return [cls._of(c, principal, c.id in recording) for c in cameras]

    @classmethod
    def _of(cls, camera: Camera, principal: Principal, recording: bool) -> "CameraOut":
        status = camera.status
        state = current_state(camera)
        observed = status is not None and state == status.state
        host = urlsplit(camera.source_ref).hostname
        return cls(
            id=camera.id,
            site_id=camera.site_id,
            location_id=camera.location_id,
            name=camera.name,
            vendor=camera.vendor,
            source_type=camera.source_type,
            source_host=host if principal.can(Permission.CAMERA_MANAGE) else None,
            has_credentials=camera.credentials_encrypted is not None,
            enabled=camera.enabled,
            detect_people=camera.detect_people,
            detect_vehicles=camera.detect_vehicles,
            record_mode=camera.record_mode,
            recording=recording,
            created_at=camera.created_at,
            state=state,
            state_detail=status.detail if observed else None,
            state_since=status.since if observed else None,
            last_data_at=status.last_data_at if status else None,
            tracks=status.tracks if status else [],
        )


def current_state(camera: Camera) -> CameraState:
    """The stored state, unless it is too old to be believed."""
    if camera.retired_at:
        return CameraState.RETIRED
    if not camera.enabled:
        return CameraState.DISABLED
    if camera.status is None:
        return CameraState.PENDING
    if camera.status.checked_at < utcnow() - heartbeat_limit():
        return CameraState.UNKNOWN
    return CameraState(camera.status.state)


def _reachable(db: Session, site: Site) -> None:
    if gateways.of_site(db, site.id):
        message = "This server cannot reach the cameras of a site with a gateway. Use RTSP"
        raise ApiError(409, "at_other_site", message)


def _set_source(db: Session, camera: Camera, source: Source, site: Site) -> None:
    networks, credentials, vendor = site.authorized_networks, None, None
    if isinstance(source, UsbSource):
        if not sources.DEVICE.fullmatch(source.device):
            raise ApiError(422, "invalid_source", "The device must look like /dev/video0")
        kind, ref = SourceType.USB, source.device
    elif isinstance(source, FileSource):
        if not sources.FILE_NAME.fullmatch(source.filename):
            raise ApiError(422, "invalid_source", "Give the name of an mp4, mkv or ts file")
        kind, ref = SourceType.FILE, source.filename
    else:
        kind = SourceType.RTSP
        username = source.username
        password = source.password.get_secret_value() if source.password else None
        if isinstance(source, RtspSource):
            ref, url_user, url_password = sources.parse_rtsp(
                source.url.get_secret_value(), networks
            )
            username, password = username or url_user, password or url_password
        elif isinstance(source, VendorSource):
            host = sources.check_host(source.host, networks)
            vendor = sources.VENDORS[source.vendor].label
            ref = sources.vendor_url(
                source.vendor, host, source.port, source.channel, source.stream
            )
        else:
            _reachable(db, site)
            host = sources.check_host(source.host, networks)
            with OnvifClient(host, source.port, username, password) as client:
                token = source.profile_token
                if token is None:
                    profiles = client.profiles()
                    if not profiles:
                        raise ApiError(502, "camera_error", "The camera offers no video profiles")
                    token = profiles[0].token
                vendor = (client.device()["manufacturer"] or "")[:64] or None
                ref, _, _ = sources.parse_rtsp(client.stream_url(token), networks)
        if username:
            credentials = {"username": username, "password": password or ""}
        camera.transport = source.transport
    camera.source_type, camera.source_ref, camera.vendor = kind, ref, vendor
    camera.credentials_encrypted = (
        crypto.encrypt_json(credentials, camera.id) if credentials else None
    )


def _check_recording(db: Session, site: Site, mode: RecordMode) -> RecordMode:
    here = gateways.of_site(db, site.id) is None
    if mode != RecordMode.OFF and here and not get_settings().recordings_dir:
        raise ApiError(409, "no_recording", "This installation has no folder for recordings")
    return mode


def _note_disabled(db: Session, camera: Camera) -> None:
    now = utcnow()
    db.add(CameraStateChange(camera_id=camera.id, at=now, state=CameraState.DISABLED))
    if camera.status:
        camera.status.state, camera.status.since = CameraState.DISABLED, now


def _check_location(db: Session, site_id: uuid.UUID, location_id: uuid.UUID | None) -> None:
    if location_id:
        location = db.get(Location, location_id)
        if location is None or location.site_id != site_id:
            raise not_found("Location")


def _audit(
    db: Session, action: str, request: Request, principal: Principal, camera: Camera, details: dict
) -> None:
    audit.record(
        db,
        action,
        request=request,
        actor=principal.user,
        target_type="camera",
        target_id=camera.id,
        organization_id=camera.site.organization_id,
        details=details,
    )


@router.get("/cameras", response_model=list[CameraOut])
def list_cameras(
    site_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
    group_id: uuid.UUID | None = None,
    include_retired: bool = False,
    limit: int = Query(200, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(require(Permission.CAMERA_READ)),
    db: Session = Depends(get_db),
):
    query = (
        select(Camera)
        .join(Site)
        .where(principal.site_scope())
        .options(joinedload(Camera.status))
        .order_by(Camera.name, Camera.id)
        .limit(limit)
        .offset(offset)
    )
    if site_id:
        query = query.where(Camera.site_id == site_id)
    if location_id:
        query = query.where(Camera.location_id == location_id)
    if group_id:
        members = select(camera_group_members.c.camera_id).where(
            camera_group_members.c.group_id == group_id
        )
        query = query.where(Camera.id.in_(members))
    if not include_retired:
        query = query.where(Camera.retired_at.is_(None))
    return CameraOut.rows(db, list(db.scalars(query)), principal)


@router.post("/cameras", response_model=CameraOut, status_code=201)
def create_camera(
    body: CameraIn,
    request: Request,
    principal: Principal = Depends(require(Permission.CAMERA_MANAGE)),
    db: Session = Depends(get_db),
):
    site = get_site(db, principal, body.site_id)
    _check_location(db, site.id, body.location_id)
    camera = Camera(
        id=uuid.uuid4(),
        site=site,
        location_id=body.location_id,
        name=body.name,
        enabled=body.enabled,
        detect_people=body.detect_people,
        detect_vehicles=body.detect_vehicles,
        record_mode=_check_recording(db, site, body.record_mode),
    )
    _set_source(db, camera, body.source, site)
    db.add(camera)
    db.flush()
    details = {"name": camera.name, "source_type": body.source.type}
    _audit(db, "camera.created", request, principal, camera, details)
    db.commit()
    return CameraOut.of(db, camera, principal)


class OverviewOut(BaseModel):
    cameras: int
    by_state: dict[CameraState, int]
    sites: int


@router.get("/overview", response_model=OverviewOut)
def overview(
    principal: Principal = Depends(require(Permission.CAMERA_READ)), db: Session = Depends(get_db)
):
    """Counts for the sites the caller can see. Retired cameras are left out."""
    query = select(Camera).join(Site).where(principal.site_scope(), Camera.retired_at.is_(None))
    states = Counter(current_state(c) for c in db.scalars(query.options(joinedload(Camera.status))))
    sites = db.scalar(select(func.count()).select_from(Site).where(principal.site_scope()))
    return OverviewOut(cameras=states.total(), by_state=states, sites=sites)


class Segment(BaseModel):
    at: datetime
    state: CameraState


class TimelineOut(BaseModel):
    start: datetime
    end: datetime
    cameras: dict[uuid.UUID, list[Segment]]


@router.get("/cameras/timeline", response_model=TimelineOut)
def timeline(
    hours: int = Query(24, ge=1, le=24 * 7),
    camera_id: uuid.UUID | None = None,
    principal: Principal = Depends(require(Permission.CAMERA_READ)),
    db: Session = Depends(get_db),
):
    """What each camera was doing over the last hours. A segment lasts until the next one.
    Time before the first segment has no record."""
    end = utcnow()
    start = end - timedelta(hours=hours)
    query = select(Camera).join(Site).where(principal.site_scope(), Camera.retired_at.is_(None))
    if camera_id:
        query = query.where(Camera.id == camera_id)
    cameras = db.scalars(query.options(joinedload(Camera.status))).all()
    ids = [c.id for c in cameras]
    change = CameraStateChange
    before = (
        select(change)
        .ext(distinct_on(change.camera_id))
        .where(change.camera_id.in_(ids), change.at < start)
        .order_by(change.camera_id, change.at.desc(), change.id.desc())
    )
    within = (
        select(change)
        .where(change.camera_id.in_(ids), change.at >= start)
        .order_by(change.at, change.id)
    )
    result: dict[uuid.UUID, list[Segment]] = {i: [] for i in ids}
    for row in [*db.scalars(before), *db.scalars(within)]:
        result[row.camera_id].append(Segment(at=max(row.at, start), state=row.state))
    for camera in cameras:
        # The supervisor may have stopped; do not extend its last word to the present.
        if current_state(camera) == CameraState.UNKNOWN and camera.status:
            at = max(camera.status.checked_at, start)
            result[camera.id].append(Segment(at=at, state=CameraState.UNKNOWN))
    return TimelineOut(start=start, end=end, cameras=result)


@router.get("/cameras/{camera_id}", response_model=CameraOut)
def read_camera(
    camera_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.CAMERA_READ)),
    db: Session = Depends(get_db),
):
    return CameraOut.of(db, get_camera(db, principal, camera_id), principal)


@router.patch("/cameras/{camera_id}", response_model=CameraOut)
def update_camera(
    camera_id: uuid.UUID,
    body: CameraPatch,
    request: Request,
    principal: Principal = Depends(require(Permission.CAMERA_MANAGE)),
    db: Session = Depends(get_db),
):
    """Change a camera. ``source`` replaces the whole source, including its credentials."""
    camera = get_camera(db, principal, camera_id)
    if camera.retired_at:
        raise ApiError(409, "camera_retired", "A retired camera cannot be changed")
    if body.name:
        camera.name = body.name
    if "location_id" in body.model_fields_set:
        _check_location(db, camera.site_id, body.location_id)
        camera.location_id = body.location_id
    if body.enabled is not None and body.enabled != camera.enabled:
        camera.enabled = body.enabled
        if not body.enabled:
            _note_disabled(db, camera)
    if body.detect_people is not None:
        camera.detect_people = body.detect_people
    if body.detect_vehicles is not None:
        camera.detect_vehicles = body.detect_vehicles
    if body.record_mode is not None:
        camera.record_mode = _check_recording(db, camera.site, body.record_mode)
    if body.source:
        _set_source(db, camera, body.source, camera.site)
    details = body.model_dump(mode="json", exclude_unset=True, exclude={"source"})
    if body.source:
        details["source_replaced"] = body.source.type
    db.flush()
    _audit(db, "camera.updated", request, principal, camera, details)
    db.commit()
    return CameraOut.of(db, camera, principal)


@router.delete("/cameras/{camera_id}", status_code=204)
def retire_camera(
    camera_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require(Permission.CAMERA_MANAGE)),
    db: Session = Depends(get_db),
):
    """Retire a camera. Its record stays, so past activity still makes sense, but its
    credentials are erased. This cannot be undone."""
    camera = get_camera(db, principal, camera_id)
    if camera.retired_at is None:
        camera.retired_at, camera.enabled = utcnow(), False
        camera.credentials_encrypted = None
        camera.plan_id = None
        _note_disabled(db, camera)
        _audit(db, "camera.retired", request, principal, camera, {"name": camera.name})
        db.commit()


class StateChangeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    at: datetime
    state: CameraState
    detail: str | None


@router.get("/cameras/{camera_id}/history", response_model=list[StateChangeOut])
def camera_history(
    camera_id: uuid.UUID,
    limit: int = Query(100, ge=1, le=1000),
    principal: Principal = Depends(require(Permission.CAMERA_READ)),
    db: Session = Depends(get_db),
):
    camera = get_camera(db, principal, camera_id)
    return db.scalars(
        select(CameraStateChange)
        .where(CameraStateChange.camera_id == camera.id)
        .order_by(CameraStateChange.id.desc())
        .limit(limit)
    ).all()


# --- ONVIF -------------------------------------------------------------------------------


class FoundOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    host: str
    port: int
    name: str | None


class ProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    token: str
    name: str
    encoding: str | None
    width: int | None
    height: int | None


class InspectOut(BaseModel):
    manufacturer: str | None
    model: str | None
    firmware: str | None
    profiles: list[ProfileOut]


@router.post("/sites/{site_id}/onvif/discover", response_model=list[FoundOut])
def onvif_discover(
    site_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require(Permission.CAMERA_MANAGE)),
    db: Session = Depends(get_db),
):
    """Look for ONVIF cameras, only at addresses in the site's authorized networks."""
    site = get_site(db, principal, site_id)
    _reachable(db, site)
    networks = site.authorized_networks
    # Recorded before probing, so an attempt that fails is still on the record.
    audit.record(
        db,
        "camera.discovery",
        request=request,
        actor=principal.user,
        target_type="site",
        target_id=site.id,
        organization_id=site.organization_id,
        details={"networks": networks},
    )
    db.commit()
    return discover(networks)


@router.post("/sites/{site_id}/onvif/inspect", response_model=InspectOut)
def onvif_inspect(
    site_id: uuid.UUID,
    body: OnvifTarget,
    principal: Principal = Depends(require(Permission.CAMERA_MANAGE)),
    db: Session = Depends(get_db),
):
    """Read a camera's model and video profiles before registering it."""
    site = get_site(db, principal, site_id)
    _reachable(db, site)
    host = sources.check_host(body.host, site.authorized_networks)
    password = body.password.get_secret_value() if body.password else None
    with OnvifClient(host, body.port, body.username, password) as client:
        return InspectOut(**client.device(), profiles=client.profiles())


# --- Groups ------------------------------------------------------------------------------


class GroupIn(BaseModel):
    name: Name
    camera_ids: list[uuid.UUID] = Field(default=[], max_length=1000)


class GroupOut(BaseModel):
    id: uuid.UUID
    site_id: uuid.UUID
    name: str
    camera_ids: list[uuid.UUID]

    @classmethod
    def of(cls, group: CameraGroup) -> "GroupOut":
        ids = [c.id for c in group.cameras]
        return cls(id=group.id, site_id=group.site_id, name=group.name, camera_ids=ids)


def _group_cameras(db: Session, site: Site, ids: list[uuid.UUID]) -> list[Camera]:
    query = select(Camera).where(Camera.id.in_(ids), Camera.site_id == site.id)
    cameras = list(db.scalars(query))
    if len(cameras) != len(set(ids)):
        raise not_found("Camera")
    return cameras


def _get_group(db: Session, site: Site, group_id: uuid.UUID) -> CameraGroup:
    group = db.get(CameraGroup, group_id)
    if group is None or group.site_id != site.id:
        raise not_found("Camera group")
    return group


@router.get("/sites/{site_id}/camera-groups", response_model=list[GroupOut])
def list_groups(
    site_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.CAMERA_READ)),
    db: Session = Depends(get_db),
):
    site = get_site(db, principal, site_id)
    query = select(CameraGroup).where(CameraGroup.site_id == site.id).order_by(CameraGroup.name)
    return [GroupOut.of(g) for g in db.scalars(query)]


@router.post("/sites/{site_id}/camera-groups", response_model=GroupOut, status_code=201)
def create_group(
    site_id: uuid.UUID,
    body: GroupIn,
    principal: Principal = Depends(require(Permission.CAMERA_MANAGE)),
    db: Session = Depends(get_db),
):
    site = get_site(db, principal, site_id)
    cameras = _group_cameras(db, site, body.camera_ids)
    group = CameraGroup(site_id=site.id, name=body.name, cameras=cameras)
    db.add(group)
    db.commit()
    return GroupOut.of(group)


@router.put("/sites/{site_id}/camera-groups/{group_id}", response_model=GroupOut)
def update_group(
    site_id: uuid.UUID,
    group_id: uuid.UUID,
    body: GroupIn,
    principal: Principal = Depends(require(Permission.CAMERA_MANAGE)),
    db: Session = Depends(get_db),
):
    site = get_site(db, principal, site_id)
    group = _get_group(db, site, group_id)
    group.name, group.cameras = body.name, _group_cameras(db, site, body.camera_ids)
    db.commit()
    return GroupOut.of(group)


@router.delete("/sites/{site_id}/camera-groups/{group_id}", status_code=204)
def delete_group(
    site_id: uuid.UUID,
    group_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.CAMERA_MANAGE)),
    db: Session = Depends(get_db),
):
    site = get_site(db, principal, site_id)
    db.delete(_get_group(db, site, group_id))
    db.commit()
