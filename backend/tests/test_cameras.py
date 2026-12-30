import json

import pytest

from godseye.cameras.models import Camera
from godseye.core import crypto

CAMERAS = "/api/v1/cameras"
SECRET = "hunter2$!/@"


@pytest.fixture
def lan(world):
    world.site.authorized_networks = ["192.168.1.0/24"]
    world.site2.authorized_networks = ["192.168.2.0/24"]
    world.db.commit()
    return world


def body(world, **source):
    source = {"type": "rtsp", "url": "rtsp://192.168.1.20:554/live", **source}
    return {"site_id": str(world.site.id), "name": "Gate", "source": source}


def create(world, role="site_admin", **source):
    response = world.as_(role).post(CAMERAS, json=body(world, **source))
    assert response.status_code == 201, response.text
    return response.json()


def stored(world, camera):
    world.db.expire_all()
    return world.db.get(Camera, camera["id"])


@pytest.mark.parametrize("separate", [True, False])
def test_credentials_are_encrypted_and_never_returned(lan, separate):
    if separate:
        source = {"username": "admin", "password": SECRET}
    else:
        source = {"url": "rtsp://admin:hunter2%24%21%2F%40@192.168.1.20:554/live"}
    created = create(lan, **source)
    row = stored(lan, created)
    assert row.source_ref == "rtsp://192.168.1.20:554/live"
    assert crypto.decrypt_json(row.credentials_encrypted, row.id) == {
        "username": "admin",
        "password": SECRET,
    }
    client = lan.as_("org_admin")
    seen = [client.get(CAMERAS).text, client.get("/api/v1/audit").text, json.dumps(created)]
    assert not any("hunter2" in text or "rtsp://" in text for text in seen)
    assert created["has_credentials"] and created["state"] == "pending"


def test_only_managers_see_the_host(lan):
    url = f"{CAMERAS}/{create(lan)['id']}"
    assert lan.as_("site_admin").get(url).json()["source_host"] == "192.168.1.20"
    for role in ("operator", "auditor", "viewer"):
        response = lan.as_(role).get(url)
        assert response.json()["source_host"] is None and "192.168" not in response.text


@pytest.mark.parametrize(
    "url,status",
    [
        ("rtsp://192.168.2.20/live", 403),  # authorized for another site only
        ("rtsp://8.8.8.8/live", 403),
        ("rtsp://169.254.169.254/x", 403),
        ("rtsp://[::ffff:127.0.0.1]/x", 403),
        ("rtsp://127.0.0.1:9997/x", 403),
        ("rtsp://camera.local/live", 422),
        ("http://192.168.1.20/live", 422),
        ("file:///etc/passwd", 422),
        ("rtsp://192.168.1.20/a b", 422),
        ("rtsp://192.168.1.20:99999/", 422),
        ("rtsp://192.168.1.20\\@8.8.8.8/", 422),
    ],
)
def test_unsafe_sources_are_refused(lan, url, status):
    response = lan.as_("site_admin").post(CAMERAS, json=body(lan, url=url))
    assert response.status_code == status, response.text
    assert url not in response.text


@pytest.mark.parametrize(
    "source",
    [
        {"type": "usb", "device": "/dev/video0; rm -rf /"},
        {"type": "usb", "device": "/dev/sda"},
        {"type": "file", "filename": "../secret.mp4"},
        {"type": "file", "filename": "-i.mp4"},
        {"type": "file", "filename": "a b.mp4"},
    ],
)
def test_local_sources_cannot_inject_commands(lan, source):
    request = {"site_id": str(lan.site.id), "name": "X", "source": source}
    assert lan.as_("site_admin").post(CAMERAS, json=request).status_code == 422


def test_media_config_escapes_credentials_and_variables(lan):
    from godseye.cameras.sources import media_config

    camera = create(
        lan, url="rtsp://192.168.1.20/$MTX_QUERY?a=$G1", username="a@b", password=SECRET
    )
    config = media_config(stored(lan, camera))
    assert config["source"] == (
        "rtsp://a%40b:hunter2%24%21%2F%40@192.168.1.20/%24MTX_QUERY?a=%24G1"
    )


@pytest.mark.parametrize(
    "vendor,stream,path",
    [
        ("hikvision", "main", "/Streaming/Channels/301"),
        ("hikvision", "sub", "/Streaming/Channels/302"),
        ("dahua", "sub", "/cam/realmonitor?channel=3&subtype=1"),
        ("axis", "main", "/axis-media/media.amp?camera=3"),
    ],
)
def test_vendor_urls(lan, vendor, stream, path):
    source = {
        "type": "vendor", "vendor": vendor, "host": "192.168.1.9", "channel": 3, "stream": stream
    }  # fmt: skip
    request = {"site_id": str(lan.site.id), "name": "NVR 3", "source": source}
    created = lan.as_("site_admin").post(CAMERAS, json=request).json()
    assert stored(lan, created).source_ref == f"rtsp://192.168.1.9:554{path}"


@pytest.mark.parametrize("role", ["operator", "auditor", "viewer"])
def test_other_roles_cannot_manage(lan, role):
    camera = create(lan)
    client = lan.as_(role)
    url = f"{CAMERAS}/{camera['id']}"
    site = f"/api/v1/sites/{lan.site.id}"
    assert client.post(CAMERAS, json=body(lan)).status_code == 403
    assert client.patch(url, json={"name": "X"}).status_code == 403
    assert client.delete(url).status_code == 403
    assert client.post(f"{site}/onvif/discover").status_code == 403
    assert client.post(f"{site}/onvif/inspect", json={"host": "192.168.1.2"}).status_code == 403
    assert client.post(f"{site}/camera-groups", json={"name": "G"}).status_code == 403


def test_cameras_outside_scope_look_missing(lan):
    request = body(lan, url="rtsp://192.168.2.5/live") | {"site_id": str(lan.site2.id)}
    camera = lan.as_("org_admin").post(CAMERAS, json=request).json()
    url = f"{CAMERAS}/{camera['id']}"
    for role in ("site_admin", "viewer", "other_admin"):
        client = lan.as_(role)
        assert client.get(url).status_code == 404
        assert client.get(f"{url}/history").status_code == 404
        assert client.get(CAMERAS).json() == []
        if role != "viewer":
            assert client.patch(url, json={"name": "X"}).status_code == 404
            assert client.delete(url).status_code == 404
        assert client.post(f"{url}/playback").status_code == 404
    assert lan.as_("site_admin").post(CAMERAS, json=request).status_code == 404


def test_auditor_cannot_watch(lan):
    url = f"{CAMERAS}/{create(lan)['id']}/playback"
    assert lan.as_("auditor").post(url).status_code == 403


def test_update_and_retire(lan):
    camera = create(lan, username="admin", password=SECRET)
    client = lan.as_("site_admin")
    url = f"{CAMERAS}/{camera['id']}"
    disabled = client.patch(url, json={"enabled": False, "name": "Back gate"}).json()
    assert (disabled["name"], disabled["state"]) == ("Back gate", "disabled")
    assert client.post(f"{url}/playback").status_code == 409
    assert client.delete(url).status_code == 204
    assert stored(lan, camera).credentials_encrypted is None
    assert client.get(CAMERAS).json() == []
    assert client.get(CAMERAS, params={"include_retired": True}).json()[0]["state"] == "retired"
    assert client.patch(url, json={"enabled": True}).status_code == 409
    create(lan)
    assert client.patch(url, json={"name": "Gate"}).status_code == 409


def test_names_are_unique_within_a_site_until_retired(lan):
    client, camera = lan.as_("site_admin"), create(lan)
    assert client.post(CAMERAS, json=body(lan)).status_code == 409
    client.delete(f"{CAMERAS}/{camera['id']}")
    assert client.post(CAMERAS, json=body(lan)).status_code == 201


def test_groups(lan):
    client, camera = lan.as_("site_admin"), create(lan)
    url = f"/api/v1/sites/{lan.site.id}/camera-groups"
    group = client.post(url, json={"name": "Perimeter", "camera_ids": [camera["id"]]}).json()
    assert len(client.get(CAMERAS, params={"group_id": group["id"]}).json()) == 1
    client.put(f"{url}/{group['id']}", json={"name": "Perimeter", "camera_ids": []})
    assert client.get(CAMERAS, params={"group_id": group["id"]}).json() == []
    foreign = {"name": "X", "camera_ids": [str(lan.site2.id)]}
    assert client.post(url, json=foreign).status_code == 404
    other = f"/api/v1/sites/{lan.site2.id}/camera-groups/{group['id']}"
    assert lan.as_("org_admin").delete(other).status_code == 404
    assert client.delete(f"{url}/{group['id']}").status_code == 204


def test_timeline_and_overview(lan):
    from datetime import timedelta

    from godseye.cameras.models import CameraState, CameraStateChange, CameraStatus
    from godseye.core.db import utcnow

    camera, now = create(lan), utcnow()

    def change(hours, state):
        at = now - timedelta(hours=hours)
        lan.db.add(CameraStateChange(camera_id=camera["id"], at=at, state=state))

    change(50, CameraState.OFFLINE)
    change(30, CameraState.ONLINE)
    change(2, CameraState.OFFLINE)
    status = {"since": now, "last_data_at": None, "bytes_received": 0, "tracks": []}
    checked = now - timedelta(hours=1)
    lan.db.add(CameraStatus(camera_id=camera["id"], state="offline", checked_at=checked, **status))
    lan.db.commit()
    client = lan.as_("viewer")
    result = client.get(f"{CAMERAS}/timeline").json()
    segments = result["cameras"][camera["id"]]
    # Starts with what was true a day ago, and does not claim to know the last hour.
    assert [s["state"] for s in segments] == ["online", "offline", "unknown"]
    assert segments[0]["at"] == result["start"]
    assert client.get("/api/v1/overview").json() == {
        "cameras": 1, "by_state": {"unknown": 1}, "sites": 1
    }  # fmt: skip
    other = lan.as_("other_admin")
    assert other.get(f"{CAMERAS}/timeline").json()["cameras"] == {}
    assert other.get("/api/v1/overview").json()["cameras"] == 0
