import uuid
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from godseye.alerts.service import forget_pictures_of
from godseye.audit import service as audit
from godseye.auth.deps import Principal, get_site, require
from godseye.auth.permissions import Permission
from godseye.cameras.models import Camera
from godseye.cameras.service import get_camera
from godseye.core.db import get_db, utcnow
from godseye.core.errors import ApiError, not_found
from godseye.people import service
from godseye.people.models import LiveBoxes, Person, Sighting
from godseye.sites.models import Site

router = APIRouter(prefix="/api/v1", tags=["people"])

searcher = require(Permission.PERSON_SEARCH)


class PersonOut(BaseModel):
    id: uuid.UUID
    site_id: uuid.UUID
    number: int
    first_seen: datetime
    last_seen: datetime
    sightings: int
    cameras: int
    # Sighting whose picture best represents this person.
    picture_of: uuid.UUID | None


class SightingOut(BaseModel):
    id: uuid.UUID
    camera_id: uuid.UUID
    camera_name: str
    started_at: datetime
    ended_at: datetime
    match_score: float | None
    suggested_person: "PersonRef | None"
    suggested_score: float | None
    corrected: bool


class PersonRef(BaseModel):
    id: uuid.UUID
    number: int


class PersonDetail(PersonOut):
    path: list[SightingOut]


class SimilarOut(PersonOut):
    score: float


def _get_person(db: Session, principal: Principal, person_id: uuid.UUID) -> Person:
    query = select(Person).join(Site).where(Person.id == person_id, principal.site_scope())
    person = db.scalar(query)
    if person is None:
        raise not_found("Person")
    return person


def _get_sighting(db: Session, principal: Principal, sighting_id: uuid.UUID) -> Sighting:
    query = (
        select(Sighting)
        .join(Camera, Camera.id == Sighting.camera_id)
        .join(Site, Site.id == Camera.site_id)
        .where(Sighting.id == sighting_id, principal.site_scope())
    )
    sighting = db.scalar(query)
    if sighting is None:
        raise not_found("Sighting")
    return sighting


def _summary(person: Person) -> dict:
    path = person.sightings
    longest = max(path, key=lambda s: s.ended_at - s.started_at, default=None)
    return {
        "id": person.id,
        "site_id": person.site_id,
        "number": person.number,
        "first_seen": path[0].started_at,
        "last_seen": max(s.ended_at for s in path),
        "sightings": len(path),
        "cameras": len({s.camera_id for s in path}),
        "picture_of": longest.id,
    }


def _audit(
    db: Session, action: str, request: Request, principal: Principal, person: Person, **details
) -> None:
    audit.record(
        db,
        action,
        request=request,
        actor=principal.user,
        target_type="person",
        target_id=person.id,
        organization_id=person.site.organization_id,
        details={"number": person.number, **details},
    )


@router.get("/persons", response_model=list[PersonOut])
def list_persons(
    site_id: uuid.UUID | None = None,
    camera_id: uuid.UUID | None = None,
    hours: int = Query(24, ge=1, le=720),
    limit: int = Query(60, ge=1, le=200),
    offset: int = Query(0, ge=0),
    principal: Principal = Depends(searcher),
    db: Session = Depends(get_db),
):
    """People seen recently, the latest first."""
    last = func.max(Sighting.ended_at)
    query = (
        select(Person)
        .join(Site, Site.id == Person.site_id)
        .join(Sighting, Sighting.person_id == Person.id)
        .where(principal.site_scope(), Sighting.ended_at > utcnow() - timedelta(hours=hours))
        .group_by(Person.id)
        .order_by(last.desc(), Person.id)
        .limit(limit)
        .offset(offset)
        .options(selectinload(Person.sightings))
    )
    if site_id:
        query = query.where(Person.site_id == site_id)
    if camera_id:
        query = query.where(Sighting.camera_id == camera_id)
    return [_summary(p) for p in db.scalars(query)]


@router.get("/persons/{person_id}", response_model=PersonDetail)
def read_person(
    person_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(searcher),
    db: Session = Depends(get_db),
):
    """Where one person was seen, in order. Recorded in the activity log."""
    person = _get_person(db, principal, person_id)
    path = db.scalars(
        select(Sighting)
        .where(Sighting.person_id == person.id)
        .options(joinedload(Sighting.camera))
        .order_by(Sighting.started_at)
    ).all()
    if not path:
        raise not_found("Person")
    ids = {s.suggested_person_id for s in path if s.suggested_person_id}
    suggested = {
        p.id: PersonRef(id=p.id, number=p.number)
        for p in db.scalars(select(Person).where(Person.id.in_(ids)))
    }
    out = PersonDetail(
        **_summary(person),
        path=[
            SightingOut(
                id=s.id,
                camera_id=s.camera_id,
                camera_name=s.camera.name,
                started_at=s.started_at,
                ended_at=s.ended_at,
                match_score=s.match_score,
                suggested_person=suggested.get(s.suggested_person_id),
                suggested_score=s.suggested_score,
                corrected=s.corrected,
            )
            for s in path
        ],
    )
    _audit(db, "person.viewed", request, principal, person)
    db.commit()
    return out


@router.get("/persons/{person_id}/similar", response_model=list[SimilarOut])
def similar_persons(
    person_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(searcher),
    db: Session = Depends(get_db),
):
    """The people at the same site who look most alike, whatever the score."""
    person = _get_person(db, principal, person_id)
    vectors = db.scalars(
        select(Sighting.vector).where(Sighting.person_id == person.id, Sighting.vector.is_not(None))
    ).all()
    _audit(db, "person.searched", request, principal, person)
    db.commit()
    if not vectors:
        return []
    mean = sum(service.unpack(v) for v in vectors)
    ranked = service.rank(db, person.site_id, mean / (mean @ mean) ** 0.5, person.id)[:12]
    found = {
        p.id: p
        for p in db.scalars(
            select(Person)
            .where(Person.id.in_([p for p, _ in ranked]))
            .options(selectinload(Person.sightings))
        )
    }
    return [SimilarOut(**_summary(found[p]), score=score) for p, score in ranked]


@router.get("/sightings/{sighting_id}/picture", response_class=Response)
def sighting_picture(
    sighting_id: uuid.UUID,
    principal: Principal = Depends(searcher),
    db: Session = Depends(get_db),
):
    sighting = _get_sighting(db, principal, sighting_id)
    if sighting.picture is None:
        raise not_found("Picture")
    return Response(sighting.picture, media_type="image/jpeg")


class MergeIn(BaseModel):
    into_id: uuid.UUID


@router.post("/persons/{person_id}/merge", response_model=PersonOut)
def merge_person(
    person_id: uuid.UUID,
    body: MergeIn,
    request: Request,
    principal: Principal = Depends(searcher),
    db: Session = Depends(get_db),
):
    """These two are the same person: move every sighting to ``into_id``."""
    person = _get_person(db, principal, person_id)
    target = _get_person(db, principal, body.into_id)
    if person.id == target.id or person.site_id != target.site_id:
        raise ApiError(422, "invalid_merge", "Choose two different people at the same site")
    service.lock_site(db, person.site_id)
    for sighting in db.scalars(select(Sighting).where(Sighting.person_id == person.id)):
        sighting.person_id, sighting.corrected = target.id, True
        sighting.suggested_person_id = sighting.suggested_score = None
    db.flush()
    _audit(db, "person.merged", request, principal, target, merged_number=person.number)
    db.expire(person)
    db.delete(person)
    db.commit()
    db.expire(target)
    return _summary(target)


@router.post("/sightings/{sighting_id}/split", response_model=PersonOut)
def split_sighting(
    sighting_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(searcher),
    db: Session = Depends(get_db),
):
    """This was someone else: give the sighting a person of its own."""
    sighting = _get_sighting(db, principal, sighting_id)
    if sighting.person_id is None:
        raise ApiError(409, "not_identified", "This sighting has no person yet")
    site = service.lock_site(db, sighting.camera.site_id)
    previous = db.get(Person, sighting.person_id)
    others = select(func.count()).where(
        Sighting.person_id == previous.id, Sighting.id != sighting.id
    )
    if not db.scalar(others):
        raise ApiError(409, "only_sighting", "This is the person's only sighting")
    person = service.new_person(db, site)
    sighting.person_id, sighting.corrected, sighting.match_score = person.id, True, None
    db.flush()
    _audit(db, "person.split", request, principal, person, from_number=previous.number)
    db.commit()
    db.expire(person)
    return _summary(person)


@router.delete("/persons/{person_id}", status_code=204)
def erase_person(
    person_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(require(Permission.REID_MANAGE)),
    db: Session = Depends(get_db),
):
    """Erase a person with their pictures, for example when they ask for it."""
    person = _get_person(db, principal, person_id)
    service.lock_site(db, person.site_id)
    _audit(db, "person.erased", request, principal, person)
    forget_pictures_of(db, person.id)
    db.delete(person)
    db.commit()


class ReidIn(BaseModel):
    enabled: bool
    keep_hours: int = Field(24, ge=1, le=720)
    reason: str = Field(min_length=10, max_length=500)


class ReidOut(BaseModel):
    enabled: bool
    keep_hours: int


@router.put("/sites/{site_id}/reidentification", response_model=ReidOut)
def set_reidentification(
    site_id: uuid.UUID,
    body: ReidIn,
    request: Request,
    principal: Principal = Depends(require(Permission.REID_MANAGE)),
    db: Session = Depends(get_db),
):
    """Switch following people between cameras on or off. Off erases everyone at the site."""
    site = service.lock_site(db, get_site(db, principal, site_id).id)
    site.reid_enabled, site.reid_keep_hours = body.enabled, body.keep_hours
    if not body.enabled:
        service.forget_site(db, site.id)
    audit.record(
        db,
        "site.reidentification_changed",
        request=request,
        actor=principal.user,
        target_type="site",
        target_id=site.id,
        organization_id=site.organization_id,
        details=body.model_dump(),
    )
    db.commit()
    return ReidOut(enabled=site.reid_enabled, keep_hours=site.reid_keep_hours)


class Box(BaseModel):
    box: tuple[float, float, float, float]
    sighting_id: uuid.UUID
    kind: str = "person"  # or "vehicle"
    # Only for those who may search people.
    person: PersonRef | None = None


class DetectionsOut(BaseModel):
    at: datetime | None
    boxes: list[Box]


@router.get("/cameras/{camera_id}/detections", response_model=DetectionsOut)
def live_detections(
    camera_id: uuid.UUID,
    principal: Principal = Depends(require(Permission.CAMERA_VIEW_LIVE)),
    db: Session = Depends(get_db),
):
    """Where people and vehicles are in the picture now. Empty if the worker is not looking."""
    camera = get_camera(db, principal, camera_id)
    live = db.get(LiveBoxes, camera.id)
    looking = camera.detect_people or camera.detect_vehicles
    if live is None or not looking or live.at < utcnow() - timedelta(seconds=5):
        return DetectionsOut(at=None, boxes=[])
    people = {}
    if principal.can(Permission.PERSON_SEARCH):
        ids = [uuid.UUID(b["sighting_id"]) for b in live.boxes]
        rows = db.execute(
            select(Sighting.id, Person.id, Person.number)
            .join(Person, Person.id == Sighting.person_id)
            .where(Sighting.id.in_(ids))
        )
        people = {str(s): PersonRef(id=p, number=n) for s, p, n in rows}
    return DetectionsOut(
        at=live.at, boxes=[Box(**b, person=people.get(b["sighting_id"])) for b in live.boxes]
    )
