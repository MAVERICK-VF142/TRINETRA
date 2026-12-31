import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Index, Sequence, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from godseye.core.db import Base, CreatedMixin, IdMixin, utcnow
from godseye.sites.models import Site

# --- At the centre -----------------------------------------------------------------------


class Gateway(IdMixin, CreatedMixin, Base):
    """A machine that looks after the cameras of one site, and reports here."""

    __tablename__ = "gateways"

    site_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sites.id", ondelete="CASCADE"), unique=True
    )
    key_hash: Mapped[str] = mapped_column(String(64))
    seen_at: Mapped[datetime | None]
    # Requests are numbered, so that a late or copied one cannot undo a newer one.
    last_sequence: Mapped[int] = mapped_column(BigInteger, default=0)
    last_command: Mapped[int] = mapped_column(BigInteger, default=0)
    # What it said about itself: its services, how much is waiting, its clock.
    report: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    site: Mapped[Site] = relationship()


class GatewayCommand(Base):
    """Something the gateway must do. It does each once, in order."""

    __tablename__ = "gateway_commands"
    __table_args__ = (Index("ix_gateway_commands_gateway_id", "gateway_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    gateway_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("gateways.id", ondelete="CASCADE"))
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    kind: Mapped[str] = mapped_column(String(16))
    body: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class GatewayWish(Base):
    """Video that somebody here is waiting for: a recorded file, or a camera's live picture."""

    __tablename__ = "gateway_wishes"

    kind: Mapped[str] = mapped_column(String(8), primary_key=True)  # "footage" or "live"
    item_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    gateway_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("gateways.id", ondelete="CASCADE"), index=True
    )
    asked_at: Mapped[datetime] = mapped_column(default=utcnow)


# --- At the gateway ----------------------------------------------------------------------


class GatewayLink(Base):
    """One row, only in the database of a gateway: where it is with the centre."""

    __tablename__ = "gateway_link"

    gateway_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    sequence: Mapped[int] = mapped_column(BigInteger, default=0)
    last_command: Mapped[int] = mapped_column(BigInteger, default=0)
    results: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    config_version: Mapped[str] = mapped_column(String(64), default="")
    connected_at: Mapped[datetime | None]


class Outbox(Base):
    """Rows that the centre does not have yet. Filled by database triggers, in the same
    transaction as the change, so nothing can be forgotten."""

    __tablename__ = "gateway_outbox"
    __table_args__ = (
        UniqueConstraint("version"),
        Index("ix_gateway_outbox_order", "gone", "rank", "version"),
    )

    kind: Mapped[str] = mapped_column(String(24), primary_key=True)
    row_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    rank: Mapped[int]
    gone: Mapped[bool]
    version: Mapped[int] = mapped_column(BigInteger, Sequence("gateway_outbox_version"))
