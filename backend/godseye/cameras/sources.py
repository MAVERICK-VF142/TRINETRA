"""Where a camera's video comes from, and what the server may connect to."""

import ipaddress
import re
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from godseye.cameras.models import Camera, RecordMode, SourceType
from godseye.core import crypto
from godseye.core.config import get_settings
from godseye.core.errors import ApiError
from godseye.streams.tokens import publish_password

DEVICE = re.compile(r"/dev/video\d{1,2}")
FILE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,120}\.(mp4|mkv|ts)")


@dataclass(frozen=True)
class Vendor:
    label: str
    main: str
    sub: str


# Published URL patterns. NVRs and DVRs from these makers use the channel number.
VENDORS = {
    "hikvision": Vendor(
        "Hikvision", "/Streaming/Channels/{channel}01", "/Streaming/Channels/{channel}02"
    ),
    "dahua": Vendor(
        "Dahua",
        "/cam/realmonitor?channel={channel}&subtype=0",
        "/cam/realmonitor?channel={channel}&subtype=1",
    ),
    "axis": Vendor(
        "Axis",
        "/axis-media/media.amp?camera={channel}",
        "/axis-media/media.amp?camera={channel}&resolution=640x360",
    ),
}


def _invalid(message: str) -> ApiError:
    return ApiError(422, "invalid_source", message)


def check_host(host: str, networks: list[str]) -> str:
    """Return the normalized address, or refuse one outside the authorized networks.

    Only literal addresses are accepted. A name could resolve to an allowed address now and
    to something else when the media server connects."""
    try:
        address = ipaddress.ip_address(host)
    except ValueError as exc:
        raise _invalid("Give the camera's IP address, not a host name") from exc
    if mapped := getattr(address, "ipv4_mapped", None):
        address = mapped
    allowed = any(address in ipaddress.ip_network(n) for n in networks)
    if address.is_loopback:
        allowed = allowed and get_settings().allow_loopback_sources
    elif address.is_link_local or address.is_multicast or address.is_unspecified:
        allowed = False
    if not allowed:
        raise ApiError(
            403,
            "network_not_authorized",
            "This address is not in a network authorized for the site",
        )
    return str(address)


def _netloc(host: str, port: int | None) -> str:
    host = f"[{host}]" if ":" in host else host
    return f"{host}:{port}" if port else host


def parse_rtsp(url: str, networks: list[str]) -> tuple[str, str | None, str | None]:
    """Validate an RTSP URL and split out its credentials."""
    if re.search(r"[\s\x00-\x1f\\]", url):
        raise _invalid("The URL contains characters that are not allowed")
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError as exc:
        raise _invalid("The URL is not valid") from exc
    if parts.scheme not in ("rtsp", "rtsps") or not host:
        raise _invalid("The URL must start with rtsp:// or rtsps:// and include an address")
    host = check_host(host, networks)
    # The media server expands $VARIABLES in source URLs.
    path, query = parts.path.replace("$", "%24"), parts.query.replace("$", "%24")
    clean = urlunsplit((parts.scheme, _netloc(host, port), path, query, ""))
    username = unquote(parts.username) if parts.username else None
    return clean, username, unquote(parts.password) if parts.password else None


def vendor_url(vendor: str, host: str, port: int, channel: int, stream: str) -> str:
    template = getattr(VENDORS[vendor], stream)
    return f"rtsp://{_netloc(host, port)}{template.format(channel=channel)}"


def with_credentials(url: str, credentials: dict | None) -> str:
    if not credentials or not credentials.get("username"):
        return url
    parts = urlsplit(url)
    user = quote(credentials["username"], safe="")
    password = quote(credentials.get("password") or "", safe="")
    return urlunsplit(parts._replace(netloc=f"{user}:{password}@{parts.netloc}"))


def media_config(camera: Camera) -> dict:
    """The media server path settings for a camera. Contains secrets: do not log."""
    return _source_config(camera) | _record_config(camera)


def _record_config(camera: Camera) -> dict:
    folder = get_settings().recordings_dir
    if camera.record_mode == RecordMode.OFF or not folder:
        return {}
    return {
        "record": True,
        "recordFormat": "fmp4",
        # Names are the time in seconds, so changing clocks and time zones cannot confuse them.
        "recordPath": f"{folder}/%path/%s-%f",
        "recordPartDuration": "1s",
        "recordSegmentDuration": "30s",
        # The recorder deletes footage on time. This is in case the recorder is not running.
        "recordDeleteAfter": f"{(camera.site.footage_keep_days + 1) * 24}h",
    }


def _source_config(camera: Camera) -> dict:
    if camera.source_type == SourceType.RTSP:
        # Checked again here, so withdrawing a network also stops its cameras.
        check_host(urlsplit(camera.source_ref).hostname or "", camera.site.authorized_networks)
        credentials = None
        if camera.credentials_encrypted:
            credentials = crypto.decrypt_json(camera.credentials_encrypted, camera.id)
        return {
            "source": with_credentials(camera.source_ref, credentials),
            "rtspTransport": camera.transport,
        }
    settings = get_settings()
    if camera.source_type == SourceType.USB:
        if not DEVICE.fullmatch(camera.source_ref):
            raise _invalid("Not a video device")
        source = (
            f"-f v4l2 -i {camera.source_ref} -c:v libx264 -preset veryfast "
            "-tune zerolatency -pix_fmt yuv420p -g 30"
        )
    else:
        if not FILE_NAME.fullmatch(camera.source_ref):
            raise _invalid("Not a video file name")
        source = f"-re -stream_loop -1 -i {settings.media_files_dir}/{camera.source_ref} -c copy"
    password = publish_password(camera.media_path)
    return {
        "source": "publisher",
        "runOnInit": (
            f"{settings.ffmpeg_command} -nostdin -loglevel error {source} -an -f rtsp "
            f"-rtsp_transport tcp rtsp://publisher:{password}@127.0.0.1:$RTSP_PORT/$MTX_PATH"
        ),
        "runOnInitRestart": True,
    }
