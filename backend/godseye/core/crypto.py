import base64
import json
import os
import uuid

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from godseye.core.config import get_settings, parse_credential_keys


class DecryptionError(Exception):
    pass


def _keys() -> list[tuple[str, bytes]]:
    return parse_credential_keys(get_settings().credential_keys.get_secret_value())


def encrypt_json(value: dict, owner: uuid.UUID) -> str:
    """AES-256-GCM. The owner id is authenticated, so a ciphertext copied to another
    record does not decrypt there."""
    key_id, key = _keys()[0]
    nonce = os.urandom(12)
    sealed = AESGCM(key).encrypt(nonce, json.dumps(value).encode(), owner.bytes)
    return f"v1:{key_id}:{base64.b64encode(nonce + sealed).decode()}"


def decrypt_json(token: str, owner: uuid.UUID) -> dict:
    try:
        version, key_id, encoded = token.split(":")
        blob = base64.b64decode(encoded)
        if version != "v1":
            raise ValueError(version)
        return json.loads(AESGCM(dict(_keys())[key_id]).decrypt(blob[:12], blob[12:], owner.bytes))
    except (ValueError, KeyError, InvalidTag) as exc:
        raise DecryptionError("cannot decrypt: wrong or missing key, or altered data") from exc


def needs_rotation(token: str) -> bool:
    return token.split(":")[1] != _keys()[0][0]
