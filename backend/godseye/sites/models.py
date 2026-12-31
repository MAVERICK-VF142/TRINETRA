import uuid
from enum import StrEnum

from sqlalchemy import CheckConstraint, ForeignKey, LargeBinary, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, deferred, mapped_column

from godseye.core.db import Base, CreatedMixin, IdMixin


class LocationKind(StrEnum):
    BUILDING = "building"
    FLOOR = "floor"
    ZONE = "zone"


class Organization(IdMixin, CreatedMixin, Base):
    __tablename__ = "organizations"

    name: Mapped[str] = mapped_column(String(120), unique=True)


class Site(IdMixin, CreatedMixin, Base):
    __tablename__ = "sites"
    __table_args__ = (
        UniqueConstraint("organization_id", "name"),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="latitude"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="longitude"),
        CheckConstraint("(latitude IS NULL) = (longitude IS NULL)", name="coordinates"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    timezone: Mapped[str] = mapped_column(String(64), default="Asia/Kolkata")
    latitude: Mapped[float | None]
    longitude: Mapped[float | None]
    # CIDRs in which cameras may be discovered and registered. Empty means none.
    authorized_networks: Mapped[list[str]] = mapped_column(ARRAY(String(43)), default=list)
    # Re-identification: recognising the same person again on this site's cameras.
    reid_enabled: Mapped[bool] = mapped_column(default=False)
    reid_keep_hours: Mapped[int] = mapped_column(default=24)
    # Reading number plates.
    plates_enabled: Mapped[bool] = mapped_column(default=False)
    plates_keep_hours: Mapped[int] = mapped_column(default=24)
    last_person_number: Mapped[int] = mapped_column(default=0)
    # Counts changes to who is who, so that what is held in memory is never out of date.
    people_version: Mapped[int] = mapped_column(default=0)
    alert_keep_days: Mapped[int] = mapped_column(default=30)
    footage_keep_days: Mapped[int] = mapped_column(default=7)
    last_incident_number: Mapped[int] = mapped_column(default=0)


class Location(IdMixin, CreatedMixin, Base):
    """A building, floor or zone. Together they form a tree within one site."""

    __tablename__ = "locations"

    site_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sites.id", ondelete="CASCADE"), index=True
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("locations.id"), index=True)
    kind: Mapped[LocationKind] = mapped_column(String(16))
    name: Mapped[str] = mapped_column(String(120))


class SitePlan(IdMixin, CreatedMixin, Base):
    """A drawing of a site or one of its floors, on which cameras are placed."""

    __tablename__ = "site_plans"
    __table_args__ = (UniqueConstraint("site_id", "name"),)

    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sites.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    media_type: Mapped[str] = mapped_column(String(20))
    image: Mapped[bytes] = deferred(mapped_column(LargeBinary, nullable=False))
