import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from godseye.audit import service as audit
from godseye.auth.deps import Principal, get_site, require
from godseye.auth.permissions import Permission
from godseye.cameras.models import Camera
from godseye.core.db import get_db
from godseye.core.errors import ApiError, not_found
from godseye.gateways import service as gateways
from godseye.people.models import Sighting
from godseye.sites.models import Site
from godseye.vehicles import service

router = APIRouter(prefix="/api/v1", tags=["vehicles"])

searcher = require(Permission.VEHICLE_SEARCH)
VehicleType = Literal[service.TYPES]


class VehicleOut(BaseModel):
    id: uuid.UUID  # of this sighting: only a plate connects a vehicle's sightings
    site_id: uuid.UUID
    camera_id: uuid.UUID
    camera_name: str
    type: str | None
    started_at: datetime
    ended_at: datetime
    plate: str | None
    plate_score: float | None
    has_picture: bool


class VehicleDetail(VehicleOut):
    # Everywhere at this site where the same plate was read, oldest first.
    path: list[VehicleOut]


def _in_scope(principal: Principal):
    has_picture = Sighting.picture.is_not(None)
    return (
        select(Sighting, has_picture)
        .join(Camera, Camera.id == Sighting.camera_id)
        .join(Site, Site.id == Camera.site_id)
        .where(Sighting.kind == "vehicle", principal.site_scope())
        .options(joinedload(Sighting.camera))
    )


def _out(row) -> dict:
    sighting, has_picture = row
    return {
        "id": sighting.id,
        "site_id": sighting.camera.site_id,
        "camera_id": sighting.camera_id,
        "camera_name": sighting.camera.name,
        "type": sighting.vehicle,
        "started_at": sighting.started_at,
        "ended_at": sighting.ended_at,
        "plate": sighting.plate,
        "plate_score": sighting.plate_score,
        "has_picture": has_picture,
    }


def _get(db: Session, principal: Principal, sighting_id: uuid.UUID):
    row = db.execute(_in_scope(principal).where(Sighting.id == sighting_id)).one_or_none()
    if row is None:
        raise not_found("Vehicle")
    return row


def _audit(db: Session, action: str, request: Request, principal: Principal, **more) -> None:
    more = {"target_type": "vehicle", "organization_id": principal.user.organization_id} | more
    audit.record(db, action, request=request, actor=principal.user, **more)


@router.get("/vehicles", response_model=list[VehicleOut])
def list_vehicles(
    request: Request,
    site_id: uuid.UUID | None = None,
    camera_id: uuid.UUID | None = None,
    type: VehicleType | None = None,
    plate: str | None = Query(None, max_length=20, description="All of a plate, or a part"),
    with_plate: bool = False,
    start: AwareDatetime | None = None,
    end: AwareDatetime | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=100_000),
    principal: Principal = Depends(searcher),
    db: Session = Depends(get_db),
):
    """Vehicles, the latest first."""
    query = _in_scope(principal)
    if site_id:
        query = query.where(Camera.site_id == site_id)
    if camera_id:
        query = query.where(Sighting.camera_id == camera_id)
    if type:
        query = query.where(Sighting.vehicle == type)
    if with_plate:
        query = query.where(Sighting.plate.is_not(None))
    if start:
        query = query.where(Sighting.ended_at >= start)
    if end:
        query = query.where(Sighting.started_at <= end)
    if plate:
        wanted = service.fold(plate)
        if len(wanted) < 2:
            raise ApiError(422, "plate_too_short", "Give at least two letters or digits")
        query = query.where(service.folded(Sighting.plate).contains(wanted))
        _audit(db, "plate.searched", request, principal, details={"plate": service.tidy(plate)})
        db.commit()
    order = (Sighting.started_at.desc(), Sighting.id)
    rows = db.execute(query.order_by(*order).limit(limit).offset(offset))
    return [VehicleOut(**_out(row)) for row in rows]


@router.get("/vehicles/{sighting_id}", response_model=VehicleDetail)
def read_vehicle(
    sighting_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(searcher),
    db: Session = Depends(get_db),
):
    row = _get(db, principal, sighting_id)
    sighting, path = row[0], [row]
    if sighting.plate:
        same = service.folded(Sighting.plate) == service.fold(sighting.plate)
        here = Camera.site_id == sighting.camera.site_id
        query = _in_scope(principal).where(same, here).order_by(Sighting.started_at.desc())
        path = db.execute(query.limit(500)).all()[::-1]
        _audit(
            db,
            "plate.viewed",
            request,
            principal,
            target_id=sighting.id,
            organization_id=sighting.camera.site.organization_id,
            details={"plate": sighting.plate},
        )
        db.commit()
    return VehicleDetail(**_out(row), path=[VehicleOut(**_out(r)) for r in path])


@router.get("/vehicles/{sighting_id}/picture", response_class=Response)
def vehicle_picture(
    sighting_id: uuid.UUID,
    principal: Principal = Depends(searcher),
    db: Session = Depends(get_db),
):
    sighting = _get(db, principal, sighting_id)[0]
    if sighting.picture is None:
        raise not_found("Picture")
    return Response(sighting.picture, media_type="image/jpeg")


@router.delete("/vehicles/{sighting_id}/plate", status_code=204)
def forget_plate(
    sighting_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require(Permission.REID_MANAGE)),
    db: Session = Depends(get_db),
):
    """Erase this plate and its pictures everywhere at the site, for example on request."""
    sighting = _get(db, principal, sighting_id)[0]
    if sighting.plate is None:
        raise not_found("Plate")
    site, plate = sighting.camera.site, sighting.plate
    # The plate itself is not noted: that would keep what was to be erased.
    _audit(
        db,
        "plate.erased",
        request,
        principal,
        target_id=sighting.id,
        organization_id=site.organization_id,
    )
    gateways.tell(db, site.id, "forget_plate", plate=plate)
    service.forget_plate(db, site.id, plate)
    db.commit()


class PlatesIn(BaseModel):
    enabled: bool
    keep_hours: int = Field(24, ge=1, le=720)
    reason: str = Field(min_length=10, max_length=500)


class PlatesOut(BaseModel):
    enabled: bool
    keep_hours: int


@router.put("/sites/{site_id}/plates", response_model=PlatesOut)
def set_plates(
    site_id: uuid.UUID,
    body: PlatesIn,
    request: Request,
    principal: Principal = Depends(require(Permission.REID_MANAGE)),
    db: Session = Depends(get_db),
):
    """Switch reading number plates on or off. Off erases every plate at the site."""
    site = get_site(db, principal, site_id)
    site.plates_enabled, site.plates_keep_hours = body.enabled, body.keep_hours
    if not body.enabled:
        service.forget_site(db, site.id)
        gateways.tell(db, site.id, "forget_plates")
    audit.record(
        db,
        "site.plates_changed",
        request=request,
        actor=principal.user,
        target_type="site",
        target_id=site.id,
        organization_id=site.organization_id,
        details=body.model_dump(),
    )
    db.commit()
    return PlatesOut(enabled=site.plates_enabled, keep_hours=site.plates_keep_hours)
