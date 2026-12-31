"""The second look. A person gets a number after a few pictures, when little is known. Once a
minute all sightings at a site are judged together, and numbers that turn out wrong are put
right: two numbers of one person become one, and one number of two people becomes two."""

import logging
import time
import uuid

import numpy as np
from psycopg.errors import LockNotAvailable
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from godseye.cameras.models import Camera
from godseye.core.db import utcnow
from godseye.people.matching import agreement, keep_numbers, second_look
from godseye.people.models import Person, Sighting
from godseye.people.service import changed, lock_site, new_person, unpack
from godseye.sites.models import Site

log = logging.getLogger(__name__)

EVERY = 60.0
SETTLED = 2 * EVERY  # by this age a sighting has been judged at least once
TRIES = 5
MOST = 2000  # latest sightings that are judged together; this many take about 2 seconds


def _sightings(site_id: uuid.UUID, *columns):
    return (
        select(*columns)
        .join(Camera, Camera.id == Sighting.camera_id)
        .where(
            Camera.site_id == site_id,
            Sighting.person_id.is_not(None),
            Sighting.vector.is_not(None),
        )
    )


def _decided(db: Session, ids: list[uuid.UUID]) -> dict | None:
    """What holds now, locked until the end of the transaction. None if somebody else is
    writing to one of them: the process that watches the cameras must never wait for us, and
    two that wait for each other would make the database stop one."""
    query = (
        select(Sighting.id, Sighting.person_id, Sighting.corrected, Sighting.not_person_id)
        .where(Sighting.id.in_(ids), Sighting.vector.is_not(None))
        .with_for_update(nowait=True)
    )
    try:
        db.execute(text("SET LOCAL lock_timeout = '100ms'"))
        return {r.id: tuple(r[1:]) for r in db.execute(query)}
    except OperationalError as error:
        if not isinstance(error.orig, LockNotAvailable):
            raise
        return None


def judge(rows) -> tuple[list[int], np.ndarray]:
    """Which rows are one person, and how alike all of them are."""
    cameras, people = [r.camera_id for r in rows], [r.person_id for r in rows]
    camera = np.unique([str(c) for c in cameras], return_inverse=True)[1]
    start = np.array([r.started_at.timestamp() for r in rows])
    end = np.array([r.ended_at.timestamp() for r in rows])
    # Two people in one picture are not the same, unless the tracker made a rare mistake.
    apart = (camera[:, None] == camera) & (start[:, None] < end) & (start < end[:, None])
    np.fill_diagonal(apart, False)
    # What an operator decided holds, whatever it looks like.
    owner = np.array([str(p) for p in people])
    corrected = np.array([r.corrected for r in rows])
    fixed = corrected[:, None] & corrected
    apart &= ~(fixed & (owner[:, None] == owner))
    never = fixed & (owner[:, None] != owner)
    for i in range(len(rows)):
        if rows[i].not_person_id is not None:
            others = owner == str(rows[i].not_person_id)
            never[i, others] = never[others, i] = True
    together = [r.person_id if r.corrected else None for r in rows]
    vectors = np.stack([unpack(r.vector) for r in rows])
    settled = start < utcnow().timestamp() - SETTLED
    return second_look(vectors, cameras, people, settled, apart, together, never)


def review(db: Session, site_id: uuid.UUID) -> int:
    """Judge the sightings at a site again. Returns how many got another number."""
    columns = (
        Sighting.id,
        Sighting.camera_id,
        Sighting.person_id,
        Sighting.started_at,
        Sighting.ended_at,
        Sighting.corrected,
        Sighting.not_person_id,
        Sighting.vector,
    )
    latest = _sightings(site_id, *columns).order_by(Sighting.started_at.desc()).limit(MOST)
    rows = db.execute(latest).all()[::-1]
    # Judging takes a while, so nobody waits for it. What it found is used only if nothing
    # that it relied on has changed meanwhile.
    db.commit()
    if len(rows) < 2:
        return 0
    found, alike = judge(rows)

    before = {r.id: (r.person_id, r.corrected, r.not_person_id) for r in rows}
    for _ in range(TRIES):
        site = lock_site(db, site_id)
        now = _decided(db, list(before))
        if now is not None:
            break
        db.rollback()
        time.sleep(0.2)
    if now != before or not site.reid_enabled:
        db.rollback()
        return 0
    known = select(Person.id, Person.number).where(Person.site_id == site_id)
    numbers = {r.id: r.number for r in db.execute(known)}
    sure = {r.person_id for r in rows if r.corrected}
    owner = keep_numbers(found, [r.person_id for r in rows], numbers, sure)
    groups = np.array(found)
    changes = []
    for i, row in enumerate(rows):
        if found[i] not in owner:
            owner[found[i]] = new_person(db, site).id
        if row.person_id != owner[found[i]]:
            inside = groups == groups[i]
            inside[i] = False
            score = agreement(alike[i, inside].tolist()) if inside.any() else None
            changes.append({"id": row.id, "person_id": owner[found[i]], "match_score": score})
    if changes:
        changed(site)
        db.flush()
        db.execute(update(Sighting), changes)
        db.execute(
            update(Sighting)
            .where(
                Sighting.id.in_([c["id"] for c in changes]),
                or_(
                    Sighting.match_score.is_not(None),
                    Sighting.suggested_person_id == Sighting.person_id,
                ),
            )
            .values(suggested_person_id=None, suggested_score=None)
            .execution_options(synchronize_session=False)
        )
        # Older sightings, or one that came meanwhile, may still belong to a person.
        left = {r.person_id for r in rows} - set(owner.values())
        used = select(Sighting.id).where(Sighting.person_id == Person.id).exists()
        db.execute(
            delete(Person)
            .where(Person.id.in_(left), ~used)
            .execution_options(synchronize_session=False)
        )
    db.commit()
    db.expire_all()
    moved = len(changes)
    if moved:
        log.info("people reviewed", extra={"sightings": len(rows), "moved": moved})
    return moved


class Reviewer:
    """Looks again at every site where somebody new was seen."""

    def __init__(self) -> None:
        self._next = 0.0
        self._seen: dict[uuid.UUID, tuple] = {}

    def step(self, db: Session) -> None:
        if time.monotonic() < self._next:
            return
        self._next = time.monotonic() + EVERY
        for site_id in db.scalars(select(Site.id).where(Site.reid_enabled)).all():
            facts = func.count(), func.max(Sighting.ended_at)
            now = tuple(db.execute(_sightings(site_id, *facts)).one())
            if self._seen.get(site_id) != now:
                review(db, site_id)
                self._seen[site_id] = now
