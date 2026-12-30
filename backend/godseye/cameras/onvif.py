"""A small ONVIF client: find devices, read their profiles and get a stream address.

Devices are untrusted. Replies are size-limited and parsed without entities, and we connect
only to the address the caller has already authorized, whatever addresses a device returns."""

import base64
import hashlib
import ipaddress
import os
import re
import select
import socket
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit, urlunsplit
from xml.sax.saxutils import escape

import httpx
from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from godseye.core.errors import ApiError

DISCOVERY_PORT = 3702
MAX_HOSTS = 1024
MAX_REPLY = 1_000_000

_WSSE = "http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss"
_ENVELOPE = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
    'xmlns:d="http://www.onvif.org/ver10/device/wsdl" '
    'xmlns:m="http://www.onvif.org/ver10/media/wsdl" '
    'xmlns:t="http://www.onvif.org/ver10/schema">'
    "<s:Header>{header}</s:Header><s:Body>{body}</s:Body></s:Envelope>"
)
_PROBE = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope" '
    'xmlns:a="http://schemas.xmlsoap.org/ws/2004/08/addressing" '
    'xmlns:p="http://schemas.xmlsoap.org/ws/2005/04/discovery" '
    'xmlns:n="http://www.onvif.org/ver10/network/wsdl"><s:Header>'
    "<a:MessageID>uuid:{id}</a:MessageID>"
    "<a:To>urn:schemas-xmlsoap-org:ws:2005:04:discovery</a:To>"
    "<a:Action>http://schemas.xmlsoap.org/ws/2005/04/discovery/Probe</a:Action>"
    "</s:Header><s:Body><p:Probe><p:Types>n:NetworkVideoTransmitter</p:Types></p:Probe>"
    "</s:Body></s:Envelope>"
)


class OnvifError(ApiError):
    def __init__(self, message: str):
        super().__init__(502, "camera_error", message)


@dataclass
class Profile:
    token: str
    name: str
    encoding: str | None
    width: int | None
    height: int | None


@dataclass
class Found:
    host: str
    port: int
    name: str | None


def _find(root, name: str):
    """First element with this local name. Namespaces differ between manufacturers."""
    return next((e for e in root.iter() if e.tag.rpartition("}")[2] == name), None)


def _text(root, name: str) -> str | None:
    element = _find(root, name) if root is not None else None
    return element.text.strip() if element is not None and element.text else None


def _int(value: str | None) -> int | None:
    return int(value) if value and value.isdecimal() else None


def _parse(content: bytes):
    try:
        return ElementTree.fromstring(content)
    except (ElementTree.ParseError, DefusedXmlException, ValueError) as exc:
        raise OnvifError("The camera sent an unreadable reply") from exc


class OnvifClient:
    def __init__(self, host: str, port: int, username: str | None, password: str | None):
        self.host = host
        netloc = f"[{host}]:{port}" if ":" in host else f"{host}:{port}"
        self._base = f"http://{netloc}"
        self._username, self._password = username, password or ""
        self._http = httpx.Client(timeout=5, follow_redirects=False, trust_env=False)
        self._offset = timedelta()
        self._media_path: str | None = None

    def __enter__(self):
        # Sign-in includes the time, and many cameras have a wrong clock. This call is
        # open to everyone by design of the standard.
        reply = self._call("/onvif/device_service", "<d:GetSystemDateAndTime/>", signed=False)
        utc = _find(reply, "UTCDateTime")
        if utc is not None:
            names = ("Year", "Month", "Day", "Hour", "Minute", "Second")
            try:
                camera_time = datetime(*(int(_text(utc, n) or "") for n in names), tzinfo=UTC)
                self._offset = camera_time - datetime.now(UTC)
            except ValueError:
                pass  # an unset clock; try with ours
        return self

    def __exit__(self, *_):
        self._http.close()

    def _security(self) -> str:
        if not self._username:
            return ""
        nonce = os.urandom(16)
        created = (datetime.now(UTC) + self._offset).strftime("%Y-%m-%dT%H:%M:%SZ")
        # SHA-1 is fixed by the WS-Security standard that ONVIF uses.
        digest = hashlib.sha1(nonce + created.encode() + self._password.encode())  # noqa: S324
        profile = f"{_WSSE}-username-token-profile-1.0#PasswordDigest"
        return (
            f'<w:Security xmlns:w="{_WSSE}-wssecurity-secext-1.0.xsd" '
            f'xmlns:u="{_WSSE}-wssecurity-utility-1.0.xsd"><w:UsernameToken>'
            f"<w:Username>{escape(self._username)}</w:Username>"
            f'<w:Password Type="{profile}">{base64.b64encode(digest.digest()).decode()}'
            f"</w:Password><w:Nonce>{base64.b64encode(nonce).decode()}</w:Nonce>"
            f"<u:Created>{created}</u:Created></w:UsernameToken></w:Security>"
        )

    def _call(self, path: str, body: str, signed: bool = True):
        content = _ENVELOPE.format(header=self._security() if signed else "", body=body)
        headers = {"Content-Type": "application/soap+xml; charset=utf-8"}
        try:
            url, reply = self._base + path, b""
            with self._http.stream("POST", url, content=content, headers=headers) as response:
                status = response.status_code
                for chunk in response.iter_bytes():
                    reply += chunk
                    if len(reply) > MAX_REPLY:
                        raise OnvifError("The camera's reply is too large")
        except httpx.HTTPError as exc:
            raise OnvifError("The camera did not answer") from exc
        if status == 401 or b"NotAuthorized" in reply:
            raise OnvifError("The camera refused the user name or password")
        if status != 200:
            raise OnvifError(f"The camera answered with an error (HTTP {status})")
        return _parse(reply)

    def device(self) -> dict[str, str | None]:
        reply = self._call("/onvif/device_service", "<d:GetDeviceInformation/>")
        fields = {"manufacturer": "Manufacturer", "model": "Model", "firmware": "FirmwareVersion"}
        return {key: _text(reply, name) for key, name in fields.items()}

    def _media(self, body: str):
        if self._media_path is None:
            request = "<d:GetCapabilities><d:Category>Media</d:Category></d:GetCapabilities>"
            capabilities = self._call("/onvif/device_service", request)
            address = _text(_find(capabilities, "Media"), "XAddr")
            if not address:
                raise OnvifError("The camera does not offer a media service")
            # The path only. The device does not get to choose which host we contact.
            self._media_path = urlsplit(address).path or "/"
        return self._call(self._media_path, body)

    def profiles(self) -> list[Profile]:
        result = []
        for element in self._media("<m:GetProfiles/>").iter():
            if element.tag.rpartition("}")[2] != "Profiles" or not element.get("token"):
                continue
            encoder = _find(element, "VideoEncoderConfiguration")
            result.append(
                Profile(
                    token=element.get("token"),
                    name=_text(element, "Name") or element.get("token"),
                    encoding=_text(encoder, "Encoding"),
                    width=_int(_text(encoder, "Width")),
                    height=_int(_text(encoder, "Height")),
                )
            )
        return result

    def stream_url(self, profile_token: str) -> str:
        reply = self._media(
            "<m:GetStreamUri><m:StreamSetup><t:Stream>RTP-Unicast</t:Stream>"
            "<t:Transport><t:Protocol>RTSP</t:Protocol></t:Transport></m:StreamSetup>"
            f"<m:ProfileToken>{escape(profile_token)}</m:ProfileToken></m:GetStreamUri>"
        )
        try:
            parts = urlsplit(_text(reply, "Uri") or "")
            port = parts.port or 554
        except ValueError as exc:
            raise OnvifError("The camera returned an invalid stream address") from exc
        if parts.scheme != "rtsp":
            raise OnvifError("The camera did not return an RTSP address")
        host = f"[{self.host}]" if ":" in self.host else self.host
        return urlunsplit(("rtsp", f"{host}:{port}", parts.path, parts.query, ""))


def discover(networks: list[str], wait: float = 3.0) -> list[Found]:
    """Probe every address in the given networks directly.

    Multicast discovery would also reach devices outside the authorized networks."""
    parsed = [ipaddress.ip_network(n) for n in networks]
    if any(n.version == 6 for n in parsed):
        parsed = [n for n in parsed if n.version == 4]
    if not parsed:
        raise ApiError(409, "no_networks", "Discovery needs an authorized IPv4 network")
    if sum(n.num_addresses for n in parsed) > MAX_HOSTS:
        raise ApiError(
            422, "network_too_large", f"Discovery covers at most {MAX_HOSTS} addresses at a time"
        )
    found: dict[str, Found] = {}
    probe = _PROBE.format(id=uuid.uuid4()).encode()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setblocking(False)
        for network in parsed:
            for address in network.hosts():
                try:
                    sock.sendto(probe, (str(address), DISCOVERY_PORT))
                except OSError:
                    continue  # unreachable
                time.sleep(0.0005)  # a gentle pace, to spare small switches
        deadline = time.monotonic() + wait
        while (left := deadline - time.monotonic()) > 0:
            if not select.select([sock], [], [], left)[0]:
                break
            try:
                data, (host, _) = sock.recvfrom(65535)
                addresses = (_text(_parse(data), "XAddrs") or "").split()
                scopes = _text(_parse(data), "Scopes") or ""
            except (OSError, OnvifError):
                continue
            if not addresses or not any(ipaddress.ip_address(host) in n for n in parsed):
                continue
            name = re.search(r"onvif://www\.onvif\.org/name/(\S+)", scopes)
            try:
                port = urlsplit(addresses[0]).port or 80
            except ValueError:
                port = 80
            label = name[1].replace("%20", " ")[:120] if name else None
            found[host] = Found(host=host, port=port, name=label)
    return list(found.values())
