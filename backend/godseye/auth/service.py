import hashlib
import secrets
import threading
import time
import uuid
from datetime import timedelta
from functools import lru_cache

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session

from godseye.auth.models import AuthSession, LoginFailure, User
from godseye.core import crypto
from godseye.core.config import get_settings
from godseye.core.db import utcnow
from godseye.core.errors import ApiError

FAILURE_WINDOW = timedelta(minutes=15)
# Tight for one address against one account; looser per account, so an attacker elsewhere
# cannot trivially lock out its owner; and per address, against password spraying.
MAX_FAILURES_PAIR, MAX_FAILURES_ACCOUNT, MAX_FAILURES_IP = 5, 50, 30
# Each check takes tens of megabytes, and strangers can ask for one. More at once must wait.
_HASHING = threading.BoundedSemaphore(4)
SESSION_TOUCH_INTERVAL = timedelta(seconds=30)


@lru_cache
def _hasher() -> PasswordHasher:
    s = get_settings()
    return PasswordHasher(time_cost=s.argon2_time_cost, memory_cost=s.argon2_memory_kib)


@lru_cache
def _dummy_hash() -> str:
    return _hasher().hash(secrets.token_urlsafe(16))


def hash_password(password: str) -> str:
    with _HASHING:
        return _hasher().hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        with _HASHING:
            return _hasher().verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def hash_token(token: str) -> str:
    # Tokens carry 256 random bits, so a fast hash is enough.
    return hashlib.sha256(token.encode()).hexdigest()


def check_throttle(db: Session, email: str, ip: str) -> None:
    f = LoginFailure
    pair, account, address = db.execute(
        select(
            func.count().filter(f.email == email, f.ip == ip),
            func.count().filter(f.email == email),
            func.count().filter(f.ip == ip),
        ).where(f.at > utcnow() - FAILURE_WINDOW)
    ).one()
    if pair >= MAX_FAILURES_PAIR or account >= MAX_FAILURES_ACCOUNT or address >= MAX_FAILURES_IP:
        raise ApiError(
            429,
            "too_many_attempts",
            "Too many failed sign-ins; try again later",
            {"Retry-After": str(int(FAILURE_WINDOW.total_seconds()))},
        )


def note_failure(db: Session, email: str, ip: str) -> None:
    db.add(LoginFailure(email=email, ip=ip, at=utcnow()))


def authenticate(db: Session, email: str, password: str, code: str | None, ip: str) -> User:
    """Return the user or raise. Failures are added to ``db``; the caller commits them."""
    email = email.lower()
    check_throttle(db, email, ip)
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    # Always verify something, so timing does not reveal whether the account exists.
    valid = verify_password(user.password_hash if user else _dummy_hash(), password)
    if not (user and valid and user.is_active):
        note_failure(db, email, ip)
        raise ApiError(401, "invalid_credentials", "Incorrect email or password")
    if user.mfa_enabled:
        if not code:
            raise ApiError(401, "mfa_required", "Enter the code from your authenticator app")
        if not consume_totp(db, user, code):
            note_failure(db, email, ip)
            raise ApiError(401, "invalid_mfa_code", "Incorrect or already used code")
    db.execute(delete(LoginFailure).where(LoginFailure.email == email, LoginFailure.ip == ip))
    return user


def create_session(db: Session, user: User, ip: str) -> tuple[str, AuthSession]:
    now = utcnow()
    db.execute(delete(AuthSession).where(AuthSession.expires_at < now))
    db.execute(delete(LoginFailure).where(LoginFailure.at < now - FAILURE_WINDOW))
    token = secrets.token_urlsafe(32)
    session = AuthSession(
        user_id=user.id,
        token_hash=hash_token(token),
        last_used_at=now,
        expires_at=now + timedelta(hours=get_settings().session_absolute_hours),
        ip=ip,
    )
    db.add(session)
    db.flush()
    return token, session


def is_live(session: AuthSession | None) -> bool:
    now = utcnow()
    idle = timedelta(minutes=get_settings().session_idle_minutes)
    return bool(
        session
        and session.user.is_active
        and session.expires_at > now
        and session.last_used_at > now - idle
    )


def resolve_session(db: Session, token: str) -> AuthSession | None:
    session = db.scalar(select(AuthSession).where(AuthSession.token_hash == hash_token(token)))
    if not is_live(session):
        return None
    if utcnow() - session.last_used_at > SESSION_TOUCH_INTERVAL:
        session.last_used_at = utcnow()
        db.commit()
    return session


def revoke_sessions(db: Session, user_id: uuid.UUID, keep: uuid.UUID | None = None) -> None:
    query = delete(AuthSession).where(AuthSession.user_id == user_id)
    if keep:
        query = query.where(AuthSession.id != keep)
    db.execute(query)


def start_totp(user: User) -> str:
    secret = pyotp.random_base32()
    user.totp_secret_encrypted = crypto.encrypt_json({"secret": secret}, user.id)
    user.totp_last_step = None
    return secret


def consume_totp(db: Session, user: User, code: str) -> bool:
    """Accept a code for the current step or either neighbour, each step at most once."""
    if not user.totp_secret_encrypted:
        return False
    totp = pyotp.TOTP(crypto.decrypt_json(user.totp_secret_encrypted, user.id)["secret"])
    now_step = int(time.time()) // totp.interval
    for step in (now_step - 1, now_step, now_step + 1):
        if secrets.compare_digest(totp.at(step * totp.interval).encode(), code.encode()):
            # Conditional update: of two simultaneous uses of one code, only one wins.
            used = db.execute(
                update(User)
                .where(
                    User.id == user.id,
                    (User.totp_last_step.is_(None)) | (User.totp_last_step < step),
                )
                .values(totp_last_step=step)
            )
            return used.rowcount == 1
    return False
