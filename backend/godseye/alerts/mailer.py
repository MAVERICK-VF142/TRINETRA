"""Sends alerts by email. A mail server that is slow or down must not hold up anything else,
so this is a process of its own, and messages wait in the database until they are sent."""

import logging
import smtplib
import ssl
import time
from datetime import timedelta
from email.message import EmailMessage
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from godseye.alerts.models import Alert, Email, Severity
from godseye.alerts.service import recipients
from godseye.core.config import get_settings
from godseye.core.db import new_session, utcnow
from godseye.sites.models import Site
from godseye.streams.models import ServiceHeartbeat

log = logging.getLogger(__name__)

NAME = "mailer"
ATTEMPTS = 8  # with doubling waits, a little over two hours


def compose(alert: Alert, site: Site, to: str) -> EmailMessage:
    """Says where and when, but has no picture: email is not a private channel."""
    s = get_settings()
    message = EmailMessage()
    # Names may hold line breaks, which headers must not.
    title = " ".join(f"{alert.rule_name}: {alert.camera.name}, {site.name}".split())
    message["Subject"] = f"[{Severity(alert.severity).value}] {title}"
    message["From"], message["To"] = s.mail_from, to
    when = alert.first_at.astimezone(ZoneInfo(site.timezone)).strftime("%d %b %Y, %H:%M:%S %Z")
    message.set_content(
        f"{title}\n{when}\n\n"
        f"See it: {s.public_url.rstrip('/')}/alerts/view/?id={alert.id}\n\n"
        "Software raised this alert. Look at the picture before acting on it.\n"
        "To stop these emails, open your account in TRINETRA.\n"
    )
    return message


def connect() -> smtplib.SMTP:
    s = get_settings()
    context = ssl.create_default_context()
    if s.smtp_security == "tls":
        server = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=20, context=context)
    else:
        server = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20)
        if s.smtp_security == "starttls":
            server.starttls(context=context)
    if s.smtp_username:
        server.login(s.smtp_username, s.smtp_password.get_secret_value())
    return server


def _send(db: Session, server: smtplib.SMTP, email: Email) -> None:
    site = db.get(Site, email.alert.site_id)
    # They may have lost access, or changed their mind, since the alert was raised.
    if email.user_id in {u.id for u in recipients(db, site, Severity(email.alert.severity))}:
        server.send_message(compose(email.alert, site, email.user.email))


def send_due(db: Session) -> int:
    """Send what is waiting. Returns how many were dealt with."""
    due = db.scalars(
        select(Email)
        .where(Email.due_at <= utcnow())
        .order_by(Email.due_at)
        .limit(50)
        .with_for_update(skip_locked=True)
    ).all()
    if not due:
        db.rollback()
        return 0
    done = 0
    server = None
    try:
        for email in due:
            try:
                server = server or connect()
                _send(db, server, email)
            except (OSError, smtplib.SMTPException) as exc:
                email.attempts += 1
                email.due_at = utcnow() + timedelta(minutes=2 ** (email.attempts - 1))
                log.warning("email not sent", extra={"reason": type(exc).__name__})
                if email.attempts >= ATTEMPTS:
                    log.error("giving up on an email", extra={"alert_id": str(email.alert_id)})
                    db.delete(email)
                if server:
                    server.close()
                server = None
            else:
                db.delete(email)
                done += 1
        db.commit()
    finally:
        if server:
            server.close()
    return done


def run() -> None:
    from godseye.core import logging as app_logging

    app_logging.configure(get_settings().log_level)
    s = get_settings()
    if s.smtp_host and not s.mail_from:
        raise SystemExit("Set GODSEYE_MAIL_FROM to the address that emails come from")
    log.info("mailer started" if s.smtp_host else "no mail server is set; nothing will be sent")
    while True:
        try:
            with new_session() as db:
                if s.smtp_host:
                    send_due(db)
                detail = {"configured": bool(s.smtp_host)}
                db.merge(ServiceHeartbeat(name=NAME, seen_at=utcnow(), detail=detail))
                db.commit()
        except Exception:
            log.exception("mailer pass failed")
        time.sleep(5)
