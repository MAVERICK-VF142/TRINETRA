import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from godseye.core.db import Base, utcnow


class PlaybackSession(Base):
    """A viewer connected to the media server. Its id is the media server's session id."""

    __tablename__ = "playback_sessions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    protocol: Mapped[str] = mapped_column(String(16))
    camera_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cameras.id", ondelete="CASCADE"), index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    # Not a foreign key: the sign-in session is deleted when it is revoked.
    auth_session_id: Mapped[uuid.UUID]
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    ended_at: Mapped[datetime | None] = mapped_column(index=True)


class ServiceHeartbeat(Base):
    __tablename__ = "service_heartbeats"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    seen_at: Mapped[datetime]
    detail: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
