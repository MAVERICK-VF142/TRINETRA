import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import BigInteger, Column, ForeignKey, Index, String, Table, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from godseye.core.db import Base, CreatedMixin, IdMixin, utcnow
from godseye.sites.models import Site


class SourceType(StrEnum):
    RTSP = "rtsp"
    USB = "usb"
    FILE = "file"


class RecordMode(StrEnum):
    OFF = "off"
    ALERTS = "alerts"  # recorded all the time, but only what surrounds an alert is kept
    ALWAYS = "always"


class CameraState(StrEnum):
    PENDING = "pending"  # registered, not yet seen by the supervisor
    CONNECTING = "connecting"
    ONLINE = "online"
    STALLED = "stalled"  # connected, but no data is arriving
    OFFLINE = "offline"
    BLOCKED = "blocked"  # its address is no longer in an authorized network
    ERROR = "error"
    UNKNOWN = "unknown"  # nothing recent to go on
    DISABLED = "disabled"
    RETIRED = "retired"


camera_group_members = Table(
    "camera_group_members",
    Base.metadata,
    Column("group_id", ForeignKey("camera_groups.id", ondelete="CASCADE"), primary_key=True),
    Column("camera_id", ForeignKey("cameras.id", ondelete="CASCADE"), primary_key=True),
)


class Camera(IdMixin, CreatedMixin, Base):
    __tablename__ = "cameras"
    __table_args__ = (
        # A retired camera's name can be used again.
        Index(
            "uq_cameras_site_name_active",
            "site_id",
            "name",
            unique=True,
            postgresql_where=text("retired_at IS NULL"),
        ),
    )

    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sites.id"), index=True)
    location_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("locations.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    vendor: Mapped[str | None] = mapped_column(String(64))
    source_type: Mapped[SourceType] = mapped_column(String(8))
    # RTSP URL without credentials, a device path or a file name. Never sent to clients.
    source_ref: Mapped[str] = mapped_column(String(2048))
    transport: Mapped[str] = mapped_column(String(10), default="tcp")
    credentials_encrypted: Mapped[str | None]
    enabled: Mapped[bool] = mapped_column(default=True)
    detect_people: Mapped[bool] = mapped_column(default=False)
    detect_vehicles: Mapped[bool] = mapped_column(default=False)
    record_mode: Mapped[RecordMode] = mapped_column(String(8), default=RecordMode.OFF)
    # Where it stands on a site plan, as fractions of the drawing.
    plan_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("site_plans.id", ondelete="SET NULL"), index=True
    )
    plan_x: Mapped[float | None]
    plan_y: Mapped[float | None]
    retired_at: Mapped[datetime | None]
    site: Mapped[Site] = relationship()
    status: Mapped["CameraStatus | None"] = relationship(uselist=False)

    @property
    def media_path(self) -> str:
        return f"cam-{self.id}"


class CameraStatus(Base):
    """Latest observation, written by the stream supervisor."""

    __tablename__ = "camera_status"

    camera_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cameras.id", ondelete="CASCADE"), primary_key=True
    )
    state: Mapped[CameraState] = mapped_column(String(16))
    detail: Mapped[str | None] = mapped_column(String(300))
    since: Mapped[datetime]
    checked_at: Mapped[datetime]
    last_data_at: Mapped[datetime | None]
    bytes_received: Mapped[int] = mapped_column(BigInteger, default=0)
    tracks: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)


class CameraStateChange(Base):
    __tablename__ = "camera_state_changes"
    __table_args__ = (Index("ix_camera_state_changes_camera_at", "camera_id", "at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    camera_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cameras.id", ondelete="CASCADE"))
    at: Mapped[datetime] = mapped_column(default=utcnow)
    state: Mapped[CameraState] = mapped_column(String(16))
    detail: Mapped[str | None] = mapped_column(String(300))


class CameraGroup(IdMixin, CreatedMixin, Base):
    __tablename__ = "camera_groups"
    __table_args__ = (UniqueConstraint("site_id", "name"),)

    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sites.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    cameras: Mapped[list[Camera]] = relationship(secondary=camera_group_members)
