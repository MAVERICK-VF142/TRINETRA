import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import BigInteger, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from godseye.auth.models import User
from godseye.cameras.models import Camera
from godseye.core.db import Base, CreatedMixin, IdMixin


class Gone(StrEnum):
    """Why footage was deleted."""

    EXPIRED = "expired"
    NO_ALERT = "no_alert"  # kept only around alerts, and there was none
    SPACE = "space"  # the disk was nearly full
    MISSING = "missing"  # somebody else removed the file


class Footage(IdMixin, Base):
    """One recorded file. The row outlives the file for a while, to show what was deleted."""

    __tablename__ = "footage"
    __table_args__ = (
        UniqueConstraint("camera_id", "file"),
        Index("ix_footage_camera_started", "camera_id", "started_at"),
        Index("ix_footage_ended_present", "ended_at", postgresql_where=text("deleted_at IS NULL")),
        Index("ix_footage_deleted_at", "deleted_at"),
    )

    camera_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cameras.id", ondelete="CASCADE"))
    file: Mapped[str] = mapped_column(String(64))
    started_at: Mapped[datetime]
    ended_at: Mapped[datetime]
    header: Mapped[int]  # bytes before the first part
    size: Mapped[int] = mapped_column(BigInteger)  # bytes up to the last whole part
    writing: Mapped[bool]
    # The file is at another site, on its gateway, which also decides when to delete it.
    at_site: Mapped[bool] = mapped_column(default=False)
    # Deleted unless an alert turns out to belong to it.
    undecided: Mapped[bool]
    deleted_at: Mapped[datetime | None]
    deleted_because: Mapped[Gone | None] = mapped_column(String(16))
    camera: Mapped[Camera] = relationship()


class ExportState(StrEnum):
    WAITING = "waiting"
    READY = "ready"
    FAILED = "failed"


class Export(IdMixin, CreatedMixin, Base):
    """A piece of footage saved as one file. Its hash shows whether a copy was changed."""

    __tablename__ = "exports"

    camera_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cameras.id", ondelete="CASCADE"), index=True
    )
    # Kept as long as the incident. The recorder removes the files of deleted rows.
    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), index=True
    )
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    starts_at: Mapped[datetime]
    ends_at: Mapped[datetime]
    reason: Mapped[str] = mapped_column(String(500))
    state: Mapped[ExportState] = mapped_column(String(8), default=ExportState.WAITING)
    detail: Mapped[str | None] = mapped_column(String(300))
    sha256: Mapped[str | None] = mapped_column(String(64))
    size: Mapped[int | None] = mapped_column(BigInteger)
    camera: Mapped[Camera] = relationship()
    author: Mapped[User] = relationship()
