import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, LargeBinary, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship

from godseye.cameras.models import Camera
from godseye.core.db import Base, IdMixin
from godseye.sites.models import Site


class Person(IdMixin, Base):
    """Someone seen at a site: a number, never a name. Deleted when their sightings expire."""

    __tablename__ = "persons"
    __table_args__ = (UniqueConstraint("site_id", "number"),)

    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sites.id", ondelete="CASCADE"))
    number: Mapped[int]
    site: Mapped[Site] = relationship()
    sightings: Mapped[list["Sighting"]] = relationship(
        back_populates="person",
        foreign_keys="Sighting.person_id",
        order_by="Sighting.started_at",
        passive_deletes="all",
    )


class Sighting(IdMixin, Base):
    """One uninterrupted appearance of one person or vehicle on one camera."""

    __tablename__ = "sightings"
    __table_args__ = (
        Index("ix_sightings_camera_started", "camera_id", "started_at"),
        Index("ix_sightings_person_id", "person_id"),
        Index("ix_sightings_ended_at", "ended_at"),
        Index("ix_sightings_plate", "plate", postgresql_where=text("plate IS NOT NULL")),
    )

    camera_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cameras.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(8), default="person")  # or "vehicle"
    # Empty when re-identification is off, or before there is enough to go on.
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("persons.id", ondelete="CASCADE")
    )
    started_at: Mapped[datetime]
    ended_at: Mapped[datetime]
    # How alike this sighting was to the person it was matched with. Empty for a new person.
    match_score: Mapped[float | None]
    # Someone who looks similar, but not enough to match without asking.
    suggested_person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("persons.id", ondelete="SET NULL")
    )
    suggested_score: Mapped[float | None]
    # An operator decided whose sighting this is.
    corrected: Mapped[bool] = mapped_column(default=False)
    # An operator said that this is not that person.
    not_person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("persons.id", ondelete="SET NULL")
    )
    # Appearance as 16-bit floats, and a small JPEG. Both only with re-identification on.
    vector: Mapped[bytes | None] = deferred(mapped_column(LargeBinary))
    picture: Mapped[bytes | None] = deferred(mapped_column(LargeBinary))
    # Only for vehicles: car, motorcycle, bus, truck or bicycle, and the number plate.
    vehicle: Mapped[str | None] = mapped_column(String(12))
    plate: Mapped[str | None] = mapped_column(String(16))
    plate_score: Mapped[float | None]
    camera: Mapped[Camera] = relationship()
    person: Mapped[Person | None] = relationship(
        back_populates="sightings", foreign_keys=[person_id]
    )


class LiveBoxes(Base):
    """Where people and vehicles are in the picture right now, for drawing over live video."""

    __tablename__ = "live_boxes"

    camera_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cameras.id", ondelete="CASCADE"), primary_key=True
    )
    at: Mapped[datetime]
    # Each has "box" (x1, y1, x2, y2 as fractions of the picture), "sighting_id" and "kind".
    boxes: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
