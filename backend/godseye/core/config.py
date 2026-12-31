import base64
import binascii
from functools import lru_cache
from typing import Literal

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
    # Signs playback tokens and the per-camera publishing passwords.
    signing_secret: SecretStr
    # The backend's own password for the media server's control API.
    media_api_password: SecretStr

    media_api_url: str = "http://127.0.0.1:9997"
    # Addresses at which browsers reach the media server.
    webrtc_public_url: str = "http://127.0.0.1:8889"
    hls_public_url: str = "http://127.0.0.1:8888"
    # Test footage folder and ffmpeg command, as the media server sees them.
    media_files_dir: str = "/media-files"
    ffmpeg_command: str = "ffmpeg"
    playback_token_seconds: int = 60
    supervisor_interval_seconds: float = 5.0
    # Loopback addresses reach services on the media host. Tests and local demos only.
    allow_loopback_sources: bool = False

    # Finding people in the video. The worker reads streams from the media server.
    media_rtsp_url: str = "rtsp://127.0.0.1:8554"
    models_dir: str = "models"
    detector_model: str = "yolox_s"
    vision_device: Literal["cpu", "cuda"] = "cpu"
    vision_fps: float = 5.0  # pictures examined per second and camera

    # Where the media server writes footage. The recorder and the backend need the same folder.
    # Empty: recording is not available.
    recordings_dir: str = ""
    # When less than this is free, the oldest footage is deleted early.
    recordings_min_free_gb: float = 10.0

    # Only on a gateway: the address of the centre, and the key it gave out for this site.
    central_url: str = ""
    gateway_key: SecretStr = SecretStr("")
    # Certificate authority of the centre, if it is not a public one.
    central_ca_file: str = ""

    # Emails about alerts. Without a mail server, alerts appear in the dashboard only.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_security: Literal["starttls", "tls", "none"] = "starttls"
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    mail_from: str = ""
    # Address of the dashboard, for links in emails.
    public_url: str = "http://127.0.0.1:8000"

    # Interactive API pages at /docs. They load scripts from an outside server.
    api_docs: bool = False
    # Folder with the built dashboard. Empty: serve the API only.
    web_dir: str = ""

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

    @field_validator("signing_secret", "media_api_password")
    @classmethod
    def _check_secret(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < 32:
            raise ValueError("must be at least 32 characters; run 'godseye generate-secrets'")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
