"""Everybody known at a site, held in memory so that recognising one more person does not read
them all from the database again."""

import uuid

import numpy as np
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from godseye.people.matching import best_agreement, camera_looks, without_look
from godseye.people.models import Person, Sighting

# The latest looks of a person on one camera. More add time but hardly anything new.
LOOKS_KEPT = 10
# Bounds the memory: about 4.5 kB each.
MOST = 50_000


def pack(vector: np.ndarray) -> bytes:
    return vector.astype("<f2").tobytes()


def unpack(data: bytes) -> np.ndarray:
    return np.frombuffer(data, "<f2").astype(np.float32)


class Gallery:
    def __init__(self, db: Session, site_id: uuid.UUID, version: int) -> None:
        self.version = version
        place = func.row_number().over(
            partition_by=(Sighting.person_id, Sighting.camera_id),
            order_by=Sighting.started_at.desc(),
        )
        recent = (
            select(Sighting.id, Sighting.started_at, place.label("place"))
            .join(Person, Person.id == Sighting.person_id)
            .where(Person.site_id == site_id, Sighting.vector.is_not(None))
            .subquery()
        )
        kept = (
            select(recent.c.id)
            .where(recent.c.place <= LOOKS_KEPT)
            .order_by(recent.c.started_at.desc())
            .limit(MOST)
        )
        rows = db.execute(
            select(Sighting.person_id, Sighting.camera_id, Sighting.vector).where(
                Sighting.id.in_(kept)
            )
        ).all()
        self.people: list[uuid.UUID] = []
        self._codes: dict[uuid.UUID, int] = {}
        self._owner: list[int] = []
        self._cameras: list[uuid.UUID] = []
        self._raw = np.zeros((0, 0), np.float16)
        self._clean = np.zeros((0, 0), np.float32)
        self._looks: dict = {}
        self._judged = 0  # how many there were when the looks were worked out
        if rows:
            self._reserve(len(rows), len(rows[0].vector) // 2)
            for i, row in enumerate(rows):
                self._raw[i] = np.frombuffer(row.vector, "<f2")
                self._note(row.person_id, row.camera_id)
        self._loaded = len(rows)

    def __len__(self) -> int:
        return len(self._owner)

    @property
    def outgrown(self) -> bool:
        """So much was added that only the latest should be read again."""
        return len(self) > 2 * self._loaded + 2000

    def _reserve(self, room: int, width: int) -> None:
        raw, clean = np.zeros((room, width), np.float16), np.zeros((room, width), np.float32)
        n = len(self)
        if n:
            raw[:n], clean[:n] = self._raw[:n], self._clean[:n]
        self._raw, self._clean = raw, clean

    def _note(self, person_id: uuid.UUID, camera_id: uuid.UUID) -> None:
        if person_id not in self._codes:
            self._codes[person_id] = len(self.people)
            self.people.append(person_id)
        self._owner.append(self._codes[person_id])
        self._cameras.append(camera_id)

    def add(self, person_id: uuid.UUID, camera_id: uuid.UUID, vector: np.ndarray) -> None:
        n = len(self)
        if n == len(self._raw):
            self._reserve(max(2 * n, 64), len(vector))
        self._raw[n] = vector
        self._clean[n] = without_look(vector[None], [camera_id], self._looks)[0]
        self._note(person_id, camera_id)

    def _judge(self) -> None:
        """Works out the look of each camera. Again only after some growth: it is an average
        over everybody, which a few more people hardly change."""
        n = len(self)
        if self._judged and n - self._judged <= self._judged // 20:
            return
        known = self._raw[:n].astype(np.float32)
        self._looks = camera_looks(known, self._cameras, self._owner)
        self._clean[:n] = without_look(known, self._cameras, self._looks)
        self._judged = n

    def rank(
        self, views: list[tuple[uuid.UUID, np.ndarray]], leave_out: uuid.UUID | None = None
    ) -> list[tuple[uuid.UUID, float]]:
        """People at the site, most similar first, with their scores. ``views`` holds the
        cameras and vectors of the one to compare with."""
        n = len(self)
        if not n:
            return []
        self._judge()
        vectors, cameras = np.stack([v for _, v in views]), [c for c, _ in views]
        wanted = without_look(vectors, cameras, self._looks).mean(0)
        alike = self._clean[:n] @ (wanted / max(float(np.linalg.norm(wanted)), 1e-12))
        scores = best_agreement(alike, np.array(self._owner), len(self.people))
        order = np.argsort(-scores, kind="stable")
        ranked = [(self.people[i], float(scores[i])) for i in order]
        return [r for r in ranked if r[0] != leave_out]


class Galleries:
    """One for each site, renewed when somebody else changed who is who."""

    def __init__(self) -> None:
        self._sites: dict[uuid.UUID, Gallery] = {}

    def of(self, db: Session, site_id: uuid.UUID, version: int) -> Gallery:
        known = self._sites.get(site_id)
        if known is None or known.version != version or known.outgrown:
            known = self._sites[site_id] = Gallery(db, site_id, version)
        return known

    def forget(self, site_id: uuid.UUID) -> None:
        self._sites.pop(site_id, None)

    def keep_only(self, site_ids: set[uuid.UUID]) -> None:
        for site_id in set(self._sites) - site_ids:
            del self._sites[site_id]
