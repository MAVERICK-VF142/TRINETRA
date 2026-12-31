"""Decides whether someone on camera has been seen at the site before."""

import uuid
from datetime import datetime, timedelta

import numpy as np
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from godseye.cameras.models import Camera
from godseye.core.db import utcnow
from godseye.people.gallery import Galleries, Gallery, pack, unpack
from godseye.people.matching import MATCH, SUGGEST
from godseye.people.models import Person, Sighting
from godseye.sites.models import Site

ANONYMOUS_KEPT = timedelta(days=90)


# Only the process that watches the cameras identifies people, so only it fills this.
galleries = Galleries()


def lock_site(db: Session, site_id: uuid.UUID) -> Site:
    """Matching and corrections at one site happen one at a time. Rows that only refer to the
    site, such as a new alert, need not wait."""
    query = select(Site).where(Site.id == site_id).with_for_update(key_share=True)
    return db.scalars(query, execution_options={"populate_existing": True}).one()


def new_person(db: Session, site: Site) -> Person:
    site.last_person_number += 1
    person = Person(id=uuid.uuid4(), site_id=site.id, number=site.last_person_number)
    db.add(person)
    db.flush()
    return person


def changed(site: Site) -> None:
    """Tell the process that holds everybody in memory to read them again. Needed wherever
    anything but ``identify`` changes who is who, in the same transaction."""
    site.people_version += 1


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
    person = None
    for _ in range(2):
        gallery = galleries.of(db, site_id, site.people_version)
        ranked = gallery.rank([(sighting.camera_id, vector)])
        best = next(((p, s) for p, s in ranked if p not in ruled_out), None)
        if not best or best[1] < SUGGEST:
            break
        person = db.get(Person, best[0], populate_existing=True)
        if person is not None:
            break
        galleries.forget(site_id)  # something was undone after it had been noted here
    sighting.vector = pack(vector)
    if person and best[1] >= MATCH:
        sighting.match_score = best[1]
    else:
        person = new_person(db, site)
        if best and best[1] >= SUGGEST:
            sighting.suggested_person_id, sighting.suggested_score = best
    sighting.person_id = person.id
    db.flush()
    gallery.add(person.id, sighting.camera_id, vector)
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
    changed(db.get(Site, site_id))


def forget_expired(db: Session, now: datetime | None = None) -> None:
    now = now or utcnow()
    for site_id, hours in db.execute(select(Site.id, Site.reid_keep_hours)).all():
        at_site = select(Camera.id).where(Camera.site_id == site_id)
        expired = db.execute(
            delete(Sighting).where(
                Sighting.camera_id.in_(at_site),
                Sighting.person_id.is_not(None) | Sighting.vector.is_not(None),
                Sighting.ended_at < now - timedelta(hours=hours),
            )
        )
        if expired.rowcount:
            changed(db.get(Site, site_id))
    db.execute(delete(Sighting).where(Sighting.ended_at < now - ANONYMOUS_KEPT))
    forget_empty(db)


def merge(db: Session, person: Person, target: Person) -> None:
    """These two are the same: every sighting goes to ``target``."""
    changed(lock_site(db, target.site_id))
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
    changed(site)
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
    everybody = Gallery(db, person.site_id, 0)
    return everybody.rank([(c, unpack(v)) for c, v in views], person.id)[:12]


def erase(db: Session, person: Person) -> None:
    """Remove a person with every picture of them, also those with alerts."""
    from godseye.alerts.service import forget_pictures_of

    changed(lock_site(db, person.site_id))
    forget_pictures_of(db, person.id)
    db.delete(person)
    db.flush()
