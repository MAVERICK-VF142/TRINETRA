import base64
import binascii
from functools import lru_cache

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def parse_credential_keys(raw: str) -> list[tuple[str, bytes]]:
    """Parse ``id:base64key[,id:base64key...]``. The first key encrypts; all decrypt."""
    keys: list[tuple[str, bytes]] = []
    for part in raw.split(","):
        key_id, sep, encoded = part.strip().partition(":")
        try:
            key = base64.b64decode(encoded, validate=True)
        except binascii.Error as exc:
            raise ValueError("credential key is not valid base64") from exc
        if not sep or not key_id.isalnum() or len(key) != 32:
            raise ValueError("credential keys must look like 'k1:<base64 of 32 bytes>'")
        keys.append((key_id, key))
    if len({k for k, _ in keys}) != len(keys):
        raise ValueError("credential key ids must be unique")
    return keys


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GODSEYE_", env_file=".env", extra="ignore")

    database_url: SecretStr
    # Encrypts stored secrets (MFA now, camera credentials later).
    credential_keys: SecretStr

    cookie_secure: bool = True
    session_idle_minutes: int = 30
    session_absolute_hours: int = 12
    argon2_time_cost: int = 3
    argon2_memory_kib: int = 65536
    log_level: str = "INFO"

    @field_validator("credential_keys")
    @classmethod
    def _check_keys(cls, value: SecretStr) -> SecretStr:
        parse_credential_keys(value.get_secret_value())
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
