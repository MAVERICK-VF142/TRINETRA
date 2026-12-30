import base64
import hashlib
import re
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from godseye.cameras import onvif

USER, PASSWORD = "admin", "p&ss<1>"


class FakeCamera(BaseHTTPRequestHandler):
    """Behaves like a camera whose clock is years off and which reports the wrong address."""

    def log_message(self, *_):
        pass

    def _signed(self, xml):
        tags = ("w:Password", "w:Nonce", "u:Created")
        found = [re.search(rf"<{t}[^>]*>([^<]+)<", xml) for t in tags]
        if not all(found) or "2019-01-01" not in xml:
            return False
        digest, nonce, created = (m[1] for m in found)
        raw = base64.b64decode(nonce) + created.encode() + PASSWORD.encode()
        return base64.b64encode(hashlib.sha1(raw).digest()).decode() == digest

    def do_POST(self):
        xml = self.rfile.read(int(self.headers["content-length"])).decode()
        status = 200
        if self.server.reply:
            reply = self.server.reply
        elif "GetSystemDateAndTime" in xml:
            reply = (
                "<UTCDateTime><Time><Hour>0</Hour><Minute>0</Minute><Second>1</Second></Time>"
                "<Date><Year>2019</Year><Month>1</Month><Day>1</Day></Date></UTCDateTime>"
            )
        elif not self._signed(xml):
            status, reply = 400, "<Fault>ter:NotAuthorized</Fault>"
        elif "GetDeviceInformation" in xml:
            reply = "<R><Manufacturer>Acme</Manufacturer><Model>C1</Model></R>"
        elif "GetCapabilities" in xml:
            reply = "<x:Media xmlns:x='u'><x:XAddr>http://10.99.99.99:81/media</x:XAddr></x:Media>"
        elif "GetProfiles" in xml:
            assert self.path == "/media"
            reply = (
                "<R><Profiles token='p1'><Name>Main</Name><VideoEncoderConfiguration>"
                "<Encoding>H264</Encoding><Resolution><Width>1920</Width><Height>1080</Height>"
                "</Resolution></VideoEncoderConfiguration></Profiles></R>"
            )
        else:
            reply = "<R><Uri>rtsp://10.99.99.99:5540/s?id=1&amp;b=2</Uri></R>"
        data = reply.encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture
def camera():
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeCamera)
    server.reply = None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def local(world):
    world.site.authorized_networks = ["127.0.0.0/30"]
    world.db.commit()
    return world


def target(camera, password=PASSWORD):
    return {"host": "127.0.0.1", "port": camera.server_port, "username": USER, "password": password}


def test_inspect_and_register(local, camera):
    from godseye.cameras.models import Camera

    client = local.as_("site_admin")
    seen = client.post(f"/api/v1/sites/{local.site.id}/onvif/inspect", json=target(camera)).json()
    assert seen["manufacturer"] == "Acme"
    assert seen["profiles"][0] == {
        "token": "p1", "name": "Main", "encoding": "H264", "width": 1920, "height": 1080
    }  # fmt: skip
    body = {
        "site_id": str(local.site.id),
        "name": "Door",
        "source": {"type": "onvif", **target(camera)},
    }
    created = client.post("/api/v1/cameras", json=body)
    assert created.status_code == 201, created.text
    row = local.db.get(Camera, created.json()["id"])
    # The camera named another host; we keep the one that was authorized.
    assert row.source_ref == "rtsp://127.0.0.1:5540/s?id=1&b=2"
    assert row.vendor == "Acme"


def test_wrong_password_is_reported(local, camera):
    url = f"/api/v1/sites/{local.site.id}/onvif/inspect"
    response = local.as_("site_admin").post(url, json=target(camera, "wrong"))
    assert response.status_code == 502
    assert "user name or password" in response.json()["error"]["message"]


@pytest.mark.parametrize(
    "reply",
    [
        "not xml",
        "<!DOCTYPE x [<!ENTITY a 'aaaa'><!ENTITY b '&a;&a;'>]><x>&b;</x>",
        "x" * (onvif.MAX_REPLY + 1),
    ],
)
def test_hostile_replies_are_contained(local, camera, reply):
    camera.reply = reply
    url = f"/api/v1/sites/{local.site.id}/onvif/inspect"
    response = local.as_("site_admin").post(url, json=target(camera))
    assert (response.status_code, response.json()["error"]["code"]) == (502, "camera_error")


def test_inspect_outside_authorized_networks(local):
    url = f"/api/v1/sites/{local.site.id}/onvif/inspect"
    response = local.as_("site_admin").post(url, json={"host": "192.168.1.5"})
    assert (response.status_code, response.json()["error"]["code"]) == (
        403,
        "network_not_authorized",
    )


def test_discovery_finds_cameras_only_where_allowed(local, monkeypatch):
    inside = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    inside.bind(("127.0.0.2", 0))
    outside = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    outside.bind(("127.0.0.9", inside.getsockname()[1]))
    monkeypatch.setattr(onvif, "DISCOVERY_PORT", inside.getsockname()[1])
    outside.settimeout(0.2)
    inside.settimeout(5)

    def answer():
        data, sender = inside.recvfrom(65535)
        assert b"NetworkVideoTransmitter" in data
        inside.sendto(
            b"<R><Scopes>onvif://www.onvif.org/name/Gate%20Cam</Scopes>"
            b"<XAddrs>http://10.0.0.1:8080/onvif/device_service</XAddrs></R>",
            sender,
        )

    thread = threading.Thread(target=answer)
    thread.start()
    url = f"/api/v1/sites/{local.site.id}/onvif/discover"
    found = local.as_("site_admin").post(url).json()
    thread.join()
    assert found == [{"host": "127.0.0.2", "port": 8080, "name": "Gate Cam"}]
    with pytest.raises(TimeoutError):
        outside.recvfrom(100)
    audit = local.as_("org_admin").get("/api/v1/audit", params={"action": "camera.discovery"})
    assert audit.json()[0]["details"]["networks"] == ["127.0.0.0/30"]
    inside.close()
    outside.close()


@pytest.mark.parametrize("networks,status", [([], 409), (["10.0.0.0/16"], 422)])
def test_discovery_limits(world, networks, status):
    world.site.authorized_networks = networks
    world.db.commit()
    url = f"/api/v1/sites/{world.site.id}/onvif/discover"
    assert world.as_("site_admin").post(url).status_code == status
