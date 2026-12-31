import uuid
from datetime import datetime

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from godseye.auth.models import User
from godseye.core.db import Base, CreatedMixin, IdMixin, utcnow
from godseye.sites.models import Site


class Incident(IdMixin, CreatedMixin, Base):
    """Something a person judged to matter. Software never opens one."""

    __tablename__ = "incidents"
    __table_args__ = (UniqueConstraint("site_id", "number"),)

    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sites.id", ondelete="CASCADE"))
    number: Mapped[int]
    title: Mapped[str] = mapped_column(String(200))
    closed_at: Mapped[datetime | None]
    site: Mapped[Site] = relationship()
    entries: Mapped[list["IncidentEntry"]] = relationship(
        order_by="IncidentEntry.at", passive_deletes="all"
    )


class IncidentEntry(IdMixin, Base):
    """One line in an incident's story: a note, or something that was done."""

    __tablename__ = "incident_entries"

    incident_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("incidents.id", ondelete="CASCADE"), index=True
    )
    at: Mapped[datetime] = mapped_column(default=utcnow)
    author_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(16))  # opened, note, alert, closed or reopened
    text: Mapped[str | None] = mapped_column(String(5000))
    author: Mapped[User] = relationship()
