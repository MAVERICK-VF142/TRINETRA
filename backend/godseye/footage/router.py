import re
import uuid
from datetime import date, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from godseye.audit import service as audit
from godseye.auth.deps import Principal, get_site, require
from godseye.auth.permissions import Permission
from godseye.cameras.models import Camera
from godseye.cameras.service import get_camera
from godseye.core.db import get_db, utcnow
from godseye.core.errors import ApiError, not_found
from godseye.footage import fetch, files
from godseye.footage.models import Export, ExportState, Footage, Gone
from godseye.footage.recorder import EXPORT_KEPT
from godseye.incidents.models import Incident
from godseye.sites.models import Site

router = APIRouter(prefix="/api/v1", tags=["footage"])

viewer = require(Permission.FOOTAGE_VIEW)
exporter = require(Permission.FOOTAGE_EXPORT)

JOIN = timedelta(seconds=2)  # a shorter gap between two files is not worth showing
LONGEST_EXPORT = timedelta(hours=1)


def _check_range(start: datetime, end: datetime, longest: timedelta) -> None:
    if not timedelta(0) < end - start <= longest:
        hours = longest.total_seconds() / 3600
        raise ApiError(422, "invalid_time", f"Choose a time span of up to {hours:g} hours")


def _between(camera: Camera, start: datetime, end: datetime):
    return (
        select(Footage)
        .where(
            Footage.camera_id == camera.id,
            Footage.deleted_at.is_(None),
            Footage.started_at < end,
            Footage.ended_at > start,
        )
        .order_by(Footage.started_at)
    )


class Span(BaseModel):
    start: datetime
    end: datetime


@router.get("/cameras/{camera_id}/footage", response_model=list[Span])
def list_footage(
    camera_id: uuid.UUID,
    start: AwareDatetime,
    end: AwareDatetime,
    principal: Principal = Depends(viewer),
    db: Session = Depends(get_db),
):
    """When there is footage."""
    _check_range(start, end, timedelta(hours=25))
    spans: list[Span] = []
    for row in db.scalars(_between(get_camera(db, principal, camera_id), start, end)):
        if spans and row.started_at - spans[-1].end <= JOIN:
            spans[-1].end = max(spans[-1].end, row.ended_at)
        else:
            spans.append(Span(start=row.started_at, end=row.ended_at))
    return spans


@router.get("/cameras/{camera_id}/footage/index.m3u8", response_class=Response)
def playlist(
    camera_id: uuid.UUID,
    start: AwareDatetime,
    end: AwareDatetime,
    request: Request,
    principal: Principal = Depends(viewer),
    db: Session = Depends(get_db),
):
    """The footage of a time span as an HLS playlist. Recorded in the activity log."""
    _check_range(start, end, timedelta(hours=6))
    camera = get_camera(db, principal, camera_id)
    rows = db.scalars(_between(camera, start, end)).all()
    if not rows:
        raise not_found("Footage")
    longest = max((r.ended_at - r.started_at).total_seconds() for r in rows)
    lines = [
        "#EXTM3U",
        "#EXT-X-VERSION:7",
        f"#EXT-X-TARGETDURATION:{int(longest) + 1}",
        "#EXT-X-PLAYLIST-TYPE:VOD",
        "#EXT-X-INDEPENDENT-SEGMENTS",
    ]
    for i, r in enumerate(rows):
        url = f"/api/v1/footage/{r.id}"
        if i:
            lines.append("#EXT-X-DISCONTINUITY")  # every file counts its time from zero
        lines += [
            f'#EXT-X-MAP:URI="{url}",BYTERANGE="{r.header}@0"',
            f"#EXT-X-PROGRAM-DATE-TIME:{r.started_at.isoformat(timespec='milliseconds')}",
            f"#EXTINF:{max((r.ended_at - r.started_at).total_seconds(), 0.1):.3f},",
            f"#EXT-X-BYTERANGE:{r.size - r.header}@{r.header}",
            url,
        ]
    _audit_camera(
        db,
        "footage.viewed",
        request,
        principal,
        camera,
        {"from": start.isoformat(), "to": end.isoformat()},
    )
    db.commit()
    return Response("\n".join([*lines, "#EXT-X-ENDLIST", ""]), media_type="application/x-mpegurl")


@router.get("/footage/{footage_id}", response_class=FileResponse)
def footage_file(
    footage_id: uuid.UUID, principal: Principal = Depends(viewer), db: Session = Depends(get_db)
):
    row = db.scalar(
        select(Footage)
        .join(Camera, Camera.id == Footage.camera_id)
        .join(Site, Site.id == Camera.site_id)
        .where(Footage.id == footage_id, Footage.deleted_at.is_(None), principal.site_scope())
        .options(joinedload(Footage.camera))
    )
    path = fetch.get(db, row) if row else None
    if path is None:
        raise not_found("Footage")
    db.commit()  # gives the connection back before the file is sent
    return FileResponse(path, media_type="video/mp4")


def _audit_camera(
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
        details={"camera": camera.name, **details},
    )


# --- How long, and proof of deletion -----------------------------------------------------


class KeepIn(BaseModel):
    days: int = Field(ge=1, le=365)


@router.put("/sites/{site_id}/footage-keep", status_code=204)
def set_footage_keep(
    site_id: uuid.UUID,
    body: KeepIn,
    request: Request,
    principal: Principal = Depends(require(Permission.SITE_MANAGE)),
    db: Session = Depends(get_db),
):
    """How long footage is kept. A shorter time also applies to what is already recorded."""
    site = get_site(db, principal, site_id)
    before, site.footage_keep_days = site.footage_keep_days, body.days
    audit.record(
        db,
        "site.footage_keep_changed",
        request=request,
        actor=principal.user,
        target_type="site",
        target_id=site.id,
        organization_id=site.organization_id,
        details={"site": site.name, "before": before, "after": body.days},
    )
    db.commit()


class DeletedOut(BaseModel):
    day: date
    camera_name: str
    because: Gone
    files: int
    size: int
    oldest: datetime
    newest: datetime


@router.get("/sites/{site_id}/deleted-footage", response_model=list[DeletedOut])
def deleted_footage(
    site_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.SITE_READ)),
    db: Session = Depends(get_db),
):
    """What was deleted in the last 90 days, per day and camera, the latest first."""
    site = get_site(db, principal, site_id)
    day = func.date(func.timezone(str(ZoneInfo(site.timezone)), Footage.deleted_at))
    rows = db.execute(
        select(
            day,
            Camera.name,
            Footage.deleted_because,
            func.count(),
            func.sum(Footage.size),
            func.min(Footage.started_at),
            func.max(Footage.ended_at),
        )
        .join(Camera, Camera.id == Footage.camera_id)
        .where(Camera.site_id == site.id, Footage.deleted_at.is_not(None))
        .group_by(day, Camera.name, Footage.deleted_because)
        .order_by(day.desc(), Camera.name)
        .limit(200)
    )
    return [DeletedOut(**dict(zip(DeletedOut.model_fields, r, strict=True))) for r in rows]


# --- Exports -----------------------------------------------------------------------------


class ExportIn(BaseModel):
    camera_id: uuid.UUID
    start: AwareDatetime
    end: AwareDatetime
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=5, max_length=500)]
    incident_id: uuid.UUID | None = None


class ExportOut(BaseModel):
    id: uuid.UUID
    camera_id: uuid.UUID
    camera_name: str
    incident_id: uuid.UUID | None
    author: str
    created_at: datetime
    starts_at: datetime
    ends_at: datetime
    reason: str
    state: ExportState
    detail: str | None
    sha256: str | None
    size: int | None
    # Empty for one that belongs to an incident, and is kept as long as that.
    deleted_after: datetime | None

    @classmethod
    def of(cls, export: Export) -> "ExportOut":
        own = {"camera_name", "author", "deleted_after"}
        return cls(
            **{k: getattr(export, k) for k in cls.model_fields if k not in own},
            camera_name=export.camera.name,
            author=export.author.display_name,
            deleted_after=None if export.incident_id else export.created_at + EXPORT_KEPT,
        )


def _exports(principal: Principal):
    return (
        select(Export)
        .join(Camera, Camera.id == Export.camera_id)
        .join(Site, Site.id == Camera.site_id)
        .where(principal.site_scope())
        .options(joinedload(Export.camera), joinedload(Export.author))
    )


def _get_export(db: Session, principal: Principal, export_id: uuid.UUID) -> Export:
    export = db.scalar(_exports(principal).where(Export.id == export_id))
    if export is None:
        raise not_found("Export")
    return export


@router.get("/exports", response_model=list[ExportOut])
def list_exports(
    incident_id: uuid.UUID | None = None,
    limit: int = Query(100, ge=1, le=500),
    principal: Principal = Depends(viewer),
    db: Session = Depends(get_db),
):
    query = _exports(principal).order_by(Export.created_at.desc()).limit(limit)
    if incident_id:
        query = query.where(Export.incident_id == incident_id)
    return [ExportOut.of(e) for e in db.scalars(query)]


@router.post("/exports", response_model=ExportOut, status_code=202)
def create_export(
    body: ExportIn,
    request: Request,
    principal: Principal = Depends(exporter),
    db: Session = Depends(get_db),
):
    """Ask for footage as one file. It is ready a little later."""
    _check_range(body.start, body.end, LONGEST_EXPORT)
    if body.end > utcnow():
        raise ApiError(422, "invalid_time", "The end is in the future")
    camera = get_camera(db, principal, body.camera_id)
    if db.scalar(_between(camera, body.start, body.end).limit(1)) is None:
        raise ApiError(422, "no_footage", "There is no footage for this time")
    if body.incident_id:
        incident = db.get(Incident, body.incident_id)
        if incident is None or incident.site_id != camera.site_id:
            raise not_found("Incident")
    export = Export(
        id=uuid.uuid4(),
        camera=camera,
        incident_id=body.incident_id,
        author=principal.user,
        starts_at=body.start,
        ends_at=body.end,
        reason=body.reason,
    )
    db.add(export)
    db.flush()
    details = {"from": body.start.isoformat(), "to": body.end.isoformat(), "reason": body.reason}
    _audit_camera(db, "footage.exported", request, principal, camera, details)
    db.commit()
    return ExportOut.of(export)


@router.get("/exports/{export_id}/file", response_class=FileResponse)
def download_export(
    export_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(exporter),
    db: Session = Depends(get_db),
):
    export = _get_export(db, principal, export_id)
    path = files.export_folder() / f"{export.id}.mp4"
    if export.state != ExportState.READY or not path.is_file():
        raise not_found("File")
    _audit_camera(
        db, "footage.downloaded", request, principal, export.camera, {"sha256": export.sha256}
    )
    db.commit()
    local = export.starts_at.astimezone(ZoneInfo(export.camera.site.timezone))
    camera = re.sub(r"[^A-Za-z0-9]+", "-", export.camera.name).strip("-") or "camera"
    name = f"{camera}_{local:%Y-%m-%d_%H-%M-%S}.mp4"
    return FileResponse(path, media_type="video/mp4", filename=name)


@router.delete("/exports/{export_id}", status_code=204)
def delete_export(
    export_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(exporter),
    db: Session = Depends(get_db),
):
    """The file is removed within seconds."""
    export = _get_export(db, principal, export_id)
    details = {"sha256": export.sha256, "reason": export.reason}
    _audit_camera(db, "footage.export_deleted", request, principal, export.camera, details)
    db.delete(export)
    db.commit()
