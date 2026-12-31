"""Decides whether someone on camera has been seen at the site before."""

import uuid
from collections import defaultdict
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from godseye.cameras.models import Camera
from godseye.core.db import utcnow
from godseye.people.matching import MATCH, SUGGEST, agreement, camera_looks, without_look
from godseye.people.models import Person, Sighting
from godseye.sites.models import Site

ANONYMOUS_KEPT = timedelta(days=90)


def pack(vector: np.ndarray) -> bytes:
    return vector.astype("<f2").tobytes()


def unpack(data: bytes) -> np.ndarray:
    return np.frombuffer(data, "<f2").astype(np.float32)


def lock_site(db: Session, site_id: uuid.UUID) -> Site:
    """Matching and corrections at one site happen one at a time."""
    query = select(Site).where(Site.id == site_id).with_for_update()
    return db.scalars(query, execution_options={"populate_existing": True}).one()


def new_person(db: Session, site: Site) -> Person:
    site.last_person_number += 1
    person = Person(id=uuid.uuid4(), site_id=site.id, number=site.last_person_number)
    db.add(person)
    db.flush()
    return person


def rank(
    db: Session,
    site_id: uuid.UUID,
    views: list[tuple[uuid.UUID, np.ndarray]],
    leave_out: uuid.UUID | None = None,
) -> list[tuple[uuid.UUID, float]]:
    """People at the site, most similar first, with their scores. ``views`` holds the cameras
    and vectors of the one to compare with."""
    # Reads every vector still kept at the site. With 16-bit vectors that is 1.5 MB per 1,000
    # sightings; move to pgvector when a site keeps many tens of thousands.
    rows = db.execute(
        select(Sighting.person_id, Sighting.camera_id, Sighting.vector)
        .join(Person, Person.id == Sighting.person_id)
        .where(Person.site_id == site_id, Sighting.vector.is_not(None))
    ).all()
    if not rows:
        return []
    cameras = [r.camera_id for r in rows]
    known = np.stack([unpack(r.vector) for r in rows])
    looks = camera_looks(known, cameras, [r.person_id for r in rows])
    known = without_look(known, cameras, looks)
    wanted = without_look(np.stack([v for _, v in views]), [c for c, _ in views], looks).mean(0)
    alike = known @ (wanted / max(float(np.linalg.norm(wanted)), 1e-12))
    by_person: dict[uuid.UUID, list[float]] = defaultdict(list)
    for row, score in zip(rows, alike, strict=True):
        if row.person_id != leave_out:
            by_person[row.person_id].append(float(score))
    scores = {p: agreement(s) for p, s in by_person.items()}
    return sorted(scores.items(), key=lambda item: -item[1])


def _elsewhere_in_view(db: Session, sighting: Sighting) -> set[uuid.UUID]:
    """People this cannot be, because the same camera showed them at the same time."""
    return set(
        db.scalars(
            select(Sighting.person_id).where(
                Sighting.camera_id == sighting.camera_id,
                Sighting.id != sighting.id,
                Sighting.person_id.is_not(None),
                Sighting.started_at < sighting.ended_at,
                Sighting.ended_at > sighting.started_at,
            )
        )
    )


def identify(db: Session, sighting: Sighting, vector: np.ndarray) -> Person:
    """Match a sighting with someone seen before, or give it a new person."""
    site_id = db.scalar(select(Camera.site_id).where(Camera.id == sighting.camera_id))
    site = lock_site(db, site_id)
    ruled_out = _elsewhere_in_view(db, sighting)
    ranked = rank(db, site_id, [(sighting.camera_id, vector)])
    best = next(((p, s) for p, s in ranked if p not in ruled_out), None)
    sighting.vector = pack(vector)
    if best and best[1] >= MATCH:
        person = db.get(Person, best[0])
        sighting.match_score = best[1]
    else:
        person = new_person(db, site)
        if best and best[1] >= SUGGEST:
            sighting.suggested_person_id, sighting.suggested_score = best
    sighting.person_id = person.id
    db.flush()
    return person


def forget_empty(db: Session) -> None:
    has_sightings = select(Sighting.id).where(Sighting.person_id == Person.id).exists()
    db.execute(delete(Person).where(~has_sightings))


def forget_site(db: Session, site_id: uuid.UUID) -> None:
    """Remove every person at a site, keeping only that someone was seen."""
    at_site = select(Camera.id).where(Camera.site_id == site_id)
    db.execute(
        update(Sighting)
        .where(Sighting.camera_id.in_(at_site), Sighting.kind == "person")
        .values(
            person_id=None,
            suggested_person_id=None,
            suggested_score=None,
            match_score=None,
            corrected=False,
            not_person_id=None,
            vector=None,
            picture=None,
        )
    )
    db.execute(delete(Person).where(Person.site_id == site_id))


def forget_expired(db: Session, now: datetime | None = None) -> None:
    now = now or utcnow()
    for site_id, hours in db.execute(select(Site.id, Site.reid_keep_hours)).all():
        at_site = select(Camera.id).where(Camera.site_id == site_id)
        db.execute(
            delete(Sighting).where(
                Sighting.camera_id.in_(at_site),
                Sighting.person_id.is_not(None) | Sighting.vector.is_not(None),
                Sighting.ended_at < now - timedelta(hours=hours),
            )
        )
    db.execute(delete(Sighting).where(Sighting.ended_at < now - ANONYMOUS_KEPT))
    forget_empty(db)


def merge(db: Session, person: Person, target: Person) -> None:
    """These two are the same: every sighting goes to ``target``."""
    lock_site(db, target.site_id)
    both = Sighting.person_id.in_([person.id, target.id])
    for sighting in db.scalars(select(Sighting).where(both)):
        sighting.person_id, sighting.corrected = target.id, True
        if sighting.not_person_id in (person.id, target.id):
            sighting.not_person_id = None  # the operator thinks better of it
        sighting.suggested_person_id = sighting.suggested_score = None
    db.flush()
    db.expire(person)
    db.delete(person)
    db.flush()


def split(db: Session, sighting: Sighting) -> Person | None:
    """This was someone else: a person of its own. None if there is nothing to split."""
    site = lock_site(db, sighting.camera.site_id)
    db.refresh(sighting)
    others = select(Sighting.id).where(
        Sighting.person_id == sighting.person_id, Sighting.id != sighting.id
    )
    if sighting.person_id is None or db.scalar(others.limit(1)) is None:
        return None
    person = new_person(db, site)
    sighting.not_person_id = sighting.person_id
    sighting.person_id, sighting.corrected, sighting.match_score = person.id, True, None
    db.flush()
    return person


def similar(db: Session, person: Person) -> list[tuple[uuid.UUID, float]]:
    """Those who look most like this person, whatever the score."""
    views = db.execute(
        select(Sighting.camera_id, Sighting.vector).where(
            Sighting.person_id == person.id, Sighting.vector.is_not(None)
        )
    ).all()
    if not views:
        return []
    return rank(db, person.site_id, [(c, unpack(v)) for c, v in views], person.id)[:12]


def erase(db: Session, person: Person) -> None:
    """Remove a person with every picture of them, also those with alerts."""
    from godseye.alerts.service import forget_pictures_of

    lock_site(db, person.site_id)
    forget_pictures_of(db, person.id)
    db.delete(person)
    db.flush()
