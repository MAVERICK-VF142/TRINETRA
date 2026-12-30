"""Supervisor decisions, with a scripted media server. test_media.py uses a real one."""

import uuid
from datetime import timedelta

import pytest

from godseye.cameras.models import Camera, CameraStatus
from godseye.core.db import utcnow
from godseye.streams import supervisor as module
from godseye.streams.mediamtx import MediaRejected, MediaUnavailable
from godseye.streams.supervisor import Supervisor


class FakeMedia:
    def __init__(self):
        self.config, self.running, self.calls = {}, {}, []
        self.down, self.reject = False, set()

    def configured(self):
        if self.down:
            raise MediaUnavailable("down")
        return set(self.config)

    def paths(self):
        return self.running

    def apply(self, name, config, exists):
        self.calls.append(name)
        if name in self.reject:
            raise MediaRejected("HTTP 400")
        assert exists == (name in self.config)
        self.config[name] = config

    def remove(self, name):
        del self.config[name]

    def viewers(self):
        return {}


@pytest.fixture
def rig(world):
    world.site.authorized_networks = ["192.168.1.0/24"]
    world.db.commit()

    class Rig:
        media = FakeMedia()
        supervisor = Supervisor(media)
        client = world.as_("site_admin")
        db = world.db

        def add(self, name="Gate", host="192.168.1.20"):
            source = {"type": "rtsp", "url": f"rtsp://{host}/live"}
            body = {"site_id": str(world.site.id), "name": name, "source": source}
            return self.client.post("/api/v1/cameras", json=body).json()["id"]

        def tick(self):
            world.db.expire_all()
            self.supervisor.tick(world.db)

        def run(self, camera_id, received):
            self.media.running[f"cam-{camera_id}"] = {
                "ready": True,
                "bytesReceived": received,
                "tracks2": [{"codec": "H264", "codecProps": {"width": 64, "height": 48}}],
            }

        def get(self, camera_id):
            return self.client.get(f"/api/v1/cameras/{camera_id}").json()

    return Rig()


def test_connecting_then_offline(rig, monkeypatch):
    camera = rig.add()
    rig.tick()
    assert rig.get(camera)["state"] == "connecting"
    monkeypatch.setattr(module, "CONNECT_GRACE", timedelta(0))
    rig.tick()
    assert rig.get(camera)["state"] == "offline"


def test_online_then_stalled_then_recovered(rig, monkeypatch):
    camera = rig.add()
    rig.run(camera, 100)
    rig.tick()
    seen = rig.get(camera)
    assert seen["state"] == "online"
    assert seen["tracks"] == [{"codec": "H264", "width": 64, "height": 48}]
    monkeypatch.setattr(module, "STALL_AFTER", timedelta(0))
    rig.tick()
    assert rig.get(camera)["state"] == "stalled"
    monkeypatch.undo()
    rig.run(camera, 200)
    rig.tick()
    assert rig.get(camera)["state"] == "online"
    history = rig.client.get(f"/api/v1/cameras/{camera}/history").json()
    assert [h["state"] for h in history] == ["online", "stalled", "online"]


def test_settings_are_sent_only_when_they_change(rig):
    camera = rig.add()
    rig.tick()
    rig.tick()
    assert len(rig.media.calls) == 1
    source = {"type": "rtsp", "url": "rtsp://192.168.1.20/live", "username": "u", "password": "new"}
    rig.client.patch(f"/api/v1/cameras/{camera}", json={"source": source})
    rig.tick()
    assert len(rig.media.calls) == 2


def test_media_server_restart_restores_paths(rig):
    camera = rig.add()
    rig.tick()
    rig.media.config.clear()
    rig.tick()
    assert f"cam-{camera}" in rig.media.config


def test_disabled_cameras_are_removed_and_foreign_paths_kept(rig):
    camera = rig.add()
    rig.media.config["someone-else"] = {}
    rig.media.config[f"cam-{uuid.uuid4()}"] = {}  # left from a deleted database
    rig.tick()
    rig.client.patch(f"/api/v1/cameras/{camera}", json={"enabled": False})
    rig.tick()
    assert set(rig.media.config) == {"someone-else"}


def test_withdrawing_a_network_stops_its_cameras(rig, world):
    camera = rig.add()
    rig.tick()
    body = {"networks": [], "justification": "No longer authorized"}
    url = f"/api/v1/sites/{world.site.id}/authorized-networks"
    assert world.as_("org_admin").put(url, json=body).status_code == 200
    rig.tick()
    assert rig.media.config == {}
    assert rig.get(camera)["state"] == "blocked"


def test_one_bad_camera_does_not_affect_others(rig):
    bad, broken, good = rig.add("A"), rig.add("B"), rig.add("C")
    rig.media.reject.add(f"cam-{bad}")
    rig.db.get(Camera, broken).credentials_encrypted = "v1:gone:AAAA"
    rig.db.commit()
    rig.run(good, 1)
    rig.tick()
    assert [rig.get(c)["state"] for c in (bad, broken, good)] == ["error", "error", "online"]


def test_media_server_down_means_unknown(rig):
    camera = rig.add()
    rig.run(camera, 1)
    rig.tick()
    rig.media.down = True
    rig.tick()
    assert rig.get(camera)["state"] == "unknown"
    service = rig.client.get("/api/v1/system/services").json()[0]
    assert service["alive"] and service["detail"]["media_server"] == "unreachable"


def test_old_observations_are_not_shown_as_current(rig):
    camera = rig.add()
    rig.run(camera, 1)
    rig.tick()
    rig.db.get(CameraStatus, camera).checked_at = utcnow() - timedelta(minutes=5)
    rig.db.commit()
    assert rig.get(camera)["state"] == "unknown"


def test_time_without_supervision_is_recorded_as_unknown(rig):
    from godseye.streams.models import ServiceHeartbeat

    camera = rig.add()
    rig.run(camera, 1)
    rig.tick()
    gap = utcnow() - timedelta(hours=1)
    rig.db.get(ServiceHeartbeat, "stream-supervisor").seen_at = gap
    rig.db.commit()
    rig.run(camera, 2)
    rig.tick()
    history = rig.client.get(f"/api/v1/cameras/{camera}/history").json()
    assert [h["state"] for h in history] == ["online", "unknown", "online"]
    assert history[1]["detail"] == "Not monitored"
