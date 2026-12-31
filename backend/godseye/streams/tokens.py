import base64
import hashlib
import hmac
import json
import time
import uuid
from datetime import UTC, datetime

from godseye.core.config import get_settings


def _sign(purpose: str, data: str) -> str:
    key = get_settings().signing_secret.get_secret_value().encode()
    return hmac.new(key, f"{purpose}:{data}".encode(), hashlib.sha256).hexdigest()


def publish_password(path: str) -> str:
    """Password with which the media host's own ffmpeg may publish to one path."""
    return _sign("publish", path)


def analysis_password(path: str) -> str:
    """Password with which the vision worker may read one path."""
    return _sign("analyse", path)


def relay_password(path: str) -> str:
    """Password with which a gateway may read one path to pass it on."""
    return _sign("relay", path)


def config_version(text: str) -> str:
    """Changes with the settings. Signed, because they contain passwords that a plain hash
    would let someone guess."""
    return _sign("config", text)


def issue_playback(path: str, session_id: uuid.UUID) -> tuple[str, datetime]:
    expires = int(time.time()) + get_settings().playback_token_seconds
    payload = json.dumps({"p": path, "s": str(session_id), "e": expires}).encode()
    body = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    return f"{body}.{_sign('play', body)}", datetime.fromtimestamp(expires, UTC)


def verify_playback(token: str, path: str) -> uuid.UUID | None:
    """Return the sign-in session id if the token is genuine, current and for this path."""
    body, _, signature = token.partition(".")
    if not hmac.compare_digest(signature.encode(), _sign("play", body).encode()):
        return None
    payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    if payload["p"] != path or payload["e"] < time.time():
        return None
    return uuid.UUID(payload["s"])
