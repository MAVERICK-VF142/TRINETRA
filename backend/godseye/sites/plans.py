"""Site plans: drawings that administrators upload, with the cameras placed on them.

There are no maps from an outside service, because it would learn where the sites are."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.orm import Session

from godseye.audit import service as audit
from godseye.auth.deps import Principal, get_site, require
from godseye.auth.permissions import Permission
from godseye.cameras.models import Camera
from godseye.cameras.service import get_camera
from godseye.core.db import get_db
from godseye.core.errors import ApiError, not_found
from godseye.sites.models import Site, SitePlan

router = APIRouter(prefix="/api/v1", tags=["site plans"])

MAX_BYTES = 8 * 1024 * 1024
Fraction = Annotated[float, Field(ge=0, le=1)]


class PlacedCamera(BaseModel):
    camera_id: uuid.UUID
    x: float
    y: float


class PlanOut(BaseModel):
    id: uuid.UUID
    site_id: uuid.UUID
    name: str
    cameras: list[PlacedCamera]


def _out(db: Session, plans: list[SitePlan]) -> list[PlanOut]:
    placed: dict[uuid.UUID, list[PlacedCamera]] = {p.id: [] for p in plans}
    query = select(Camera).where(Camera.plan_id.in_(placed), Camera.retired_at.is_(None))
    for c in db.scalars(query.order_by(Camera.name)):
        placed[c.plan_id].append(PlacedCamera(camera_id=c.id, x=c.plan_x, y=c.plan_y))
    return [PlanOut(id=p.id, site_id=p.site_id, name=p.name, cameras=placed[p.id]) for p in plans]


def _get_plan(db: Session, principal: Principal, plan_id: uuid.UUID) -> SitePlan:
    query = select(SitePlan).join(Site).where(SitePlan.id == plan_id, principal.site_scope())
    plan = db.scalar(query)
    if plan is None:
        raise not_found("Plan")
    return plan


def _picture_type(data: bytes) -> str:
    """Told from the content, not from what the sender claims. SVG can carry scripts, so no."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    raise ApiError(422, "invalid_picture", "Choose a PNG, JPEG or WebP picture")


async def _body(request: Request) -> bytes:
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BYTES:
            raise ApiError(413, "too_large", "The picture must be smaller than 8 MB")
    return bytes(data)


def _audit(
    db: Session, action: str, request: Request, principal: Principal, site: Site, details: dict
) -> None:
    audit.record(
        db,
        action,
        request=request,
        actor=principal.user,
        target_type="site",
        target_id=site.id,
        organization_id=site.organization_id,
        details={"site": site.name, **details},
    )


@router.get("/plans", response_model=list[PlanOut])
def list_plans(
    principal: Principal = Depends(require(Permission.CAMERA_READ)), db: Session = Depends(get_db)
):
    query = select(SitePlan).join(Site).where(principal.site_scope())
    return _out(db, list(db.scalars(query.order_by(Site.name, SitePlan.created_at))))


# The permission is checked before the body is read, because it is the first dependency.
@router.post("/sites/{site_id}/plans", response_model=PlanOut, status_code=201)
def add_plan(
    site_id: uuid.UUID,
    request: Request,
    name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120), Query()
    ],
    principal: Principal = Depends(require(Permission.SITE_MANAGE)),
    image: bytes = Depends(_body),
    db: Session = Depends(get_db),
):
    """Send the picture itself as the request body."""
    site = get_site(db, principal, site_id)
    plan = SitePlan(site_id=site.id, name=name, media_type=_picture_type(image), image=image)
    db.add(plan)
    db.flush()
    _audit(db, "plan.created", request, principal, site, {"name": name})
    db.commit()
    return _out(db, [plan])[0]


@router.get("/plans/{plan_id}/image", response_class=Response)
def plan_image(
    plan_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.CAMERA_READ)),
    db: Session = Depends(get_db),
):
    plan = _get_plan(db, principal, plan_id)
    return Response(plan.image, media_type=plan.media_type)


@router.delete("/plans/{plan_id}", status_code=204)
def delete_plan(
    plan_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require(Permission.SITE_MANAGE)),
    db: Session = Depends(get_db),
):
    plan = _get_plan(db, principal, plan_id)
    _audit(db, "plan.deleted", request, principal, db.get(Site, plan.site_id), {"name": plan.name})
    db.delete(plan)
    db.commit()


class PositionIn(BaseModel):
    plan_id: uuid.UUID | None  # none: take it off the plan
    x: Fraction = 0
    y: Fraction = 0


@router.put("/cameras/{camera_id}/position", status_code=204)
def place_camera(
    camera_id: uuid.UUID,
    body: PositionIn,
    request: Request,
    principal: Principal = Depends(require(Permission.CAMERA_MANAGE)),
    db: Session = Depends(get_db),
):
    camera = get_camera(db, principal, camera_id)
    if body.plan_id:
        plan = _get_plan(db, principal, body.plan_id)
        if plan.site_id != camera.site_id:
            raise ApiError(422, "other_site", "The plan belongs to another site")
    camera.plan_id, camera.plan_x, camera.plan_y = body.plan_id, body.x, body.y
    _audit(db, "camera.placed", request, principal, camera.site, {"camera": camera.name})
    db.commit()
