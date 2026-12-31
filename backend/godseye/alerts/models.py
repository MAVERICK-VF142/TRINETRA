import uuid
from datetime import datetime, time
from enum import StrEnum

from sqlalchemy import ForeignKey, Index, LargeBinary, SmallInteger, String
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, deferred, mapped_column, relationship

from godseye.auth.models import User
from godseye.cameras.models import Camera
from godseye.core.db import Base, CreatedMixin, IdMixin, utcnow


class RuleKind(StrEnum):
    ENTER = "enter"  # someone is in an area
    LINE = "line"  # someone crosses a line
    LOITER = "loiter"  # someone stays in an area
    CROWD = "crowd"  # many are in an area at once
    CAMERA_DOWN = "camera_down"  # the camera gives no picture
    TAMPER = "tamper"  # the camera is covered, or shows another view than usual
    PLATE = "plate"  # a vehicle with a certain number plate


class Severity(StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class AlertState(StrEnum):
    NEW = "new"
    HANDLING = "handling"
    CLOSED = "closed"


class Outcome(StrEnum):
    REAL = "real"
    FALSE_ALARM = "false_alarm"


class Rule(IdMixin, CreatedMixin, Base):
    """When software should ask a person to look at a camera."""

    __tablename__ = "rules"

    camera_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cameras.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[RuleKind] = mapped_column(String(16))
    enabled: Mapped[bool] = mapped_column(default=True)
    severity: Mapped[Severity] = mapped_column(String(8))
    # Corners of an area, or the two ends of a line, as fractions of the picture.
    # No points: the whole picture.
    points: Mapped[list[list[float]]] = mapped_column(JSONB, default=list)
    people: Mapped[bool] = mapped_column(default=True)
    vehicles: Mapped[bool] = mapped_column(default=False)
    seconds: Mapped[int | None]
    count: Mapped[int | None]
    # Which side of the line someone must arrive on, walking from its first point to the second.
    direction: Mapped[str] = mapped_column(String(8), default="any")
    # Number plates, and whether the rule is about those "listed" or all "others".
    plates: Mapped[list[str]] = mapped_column(ARRAY(String(16)), default=list)
    plate_mode: Mapped[str] = mapped_column(String(8), default="listed")
    # Monday is 0. Times are in the site's time zone; without them the rule works all day.
    days: Mapped[list[int]] = mapped_column(ARRAY(SmallInteger))
    starts: Mapped[time | None]
    ends: Mapped[time | None]
    # What happens again within this time joins the same alert.
    quiet_minutes: Mapped[int] = mapped_column(default=10)
    camera: Mapped[Camera] = relationship()


class Alert(IdMixin, Base):
    """A rule decided that someone should look. Says nothing about whether it matters."""

    __tablename__ = "alerts"
    __table_args__ = (
        Index("ix_alerts_site_last", "site_id", "last_at"),
        Index("ix_alerts_rule_last", "rule_id", "last_at"),
        Index("ix_alerts_camera_id", "camera_id"),
        Index("ix_alerts_incident_id", "incident_id"),
    )

    site_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("sites.id", ondelete="CASCADE"))
    camera_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("cameras.id", ondelete="CASCADE"))
    rule_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("rules.id", ondelete="SET NULL"))
    # Copied, so that changing or deleting the rule does not rewrite the past.
    rule_name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[RuleKind] = mapped_column(String(16))
    severity: Mapped[Severity] = mapped_column(String(8))
    state: Mapped[AlertState] = mapped_column(String(8), default=AlertState.NEW)
    first_at: Mapped[datetime]
    last_at: Mapped[datetime]
    times: Mapped[int] = mapped_column(default=1)
    detail: Mapped[str | None] = mapped_column(String(300))
    picture: Mapped[bytes | None] = deferred(mapped_column(LargeBinary))
    handler_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    outcome: Mapped[Outcome | None] = mapped_column(String(16))
    note: Mapped[str | None] = mapped_column(String(2000))
    closed_at: Mapped[datetime | None]
    incident_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("incidents.id", ondelete="SET NULL")
    )
    camera: Mapped[Camera] = relationship()
    handler: Mapped[User | None] = relationship()


class AlertEvent(IdMixin, Base):
    """One time that a rule applied. Several can belong to one alert."""

    __tablename__ = "alert_events"
    __table_args__ = (
        Index("ix_alert_events_alert_at", "alert_id", "at"),
        Index("ix_alert_events_sighting_id", "sighting_id"),
    )

    alert_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("alerts.id", ondelete="CASCADE"))
    at: Mapped[datetime]
    sighting_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("sightings.id", ondelete="SET NULL")
    )


class Email(IdMixin, Base):
    """An alert waiting to be sent to one person. Deleted once it is sent."""

    __tablename__ = "alert_emails"
    __table_args__ = (Index("ix_alert_emails_due_at", "due_at"),)

    alert_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("alerts.id", ondelete="CASCADE"))
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    due_at: Mapped[datetime] = mapped_column(default=utcnow)
    attempts: Mapped[int] = mapped_column(default=0)
    alert: Mapped[Alert] = relationship()
    user: Mapped[User] = relationship()
