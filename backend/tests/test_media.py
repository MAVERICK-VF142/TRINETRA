"""End to end: a synthetic camera, a real MediaMTX, the API over HTTP and the supervisor."""

import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import httpx
import imageio_ffmpeg
import pytest
import uvicorn

from godseye.core.config import get_settings
from godseye.streams.supervisor import Supervisor

ROOT = Path(__file__).parents[2]
MEDIAMTX = shutil.which("mediamtx") or ROOT / ".tools" / "mediamtx"
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

# Skipped only when asked for by name: a missing tool must not look like a pass.
pytestmark = [
    pytest.mark.media,
    pytest.mark.skipif("GODSEYE_SKIP_MEDIA_TESTS" in os.environ, reason="skipped on request"),
]

CAMERA_YML = """
rtspAddress: 127.0.0.1:{port}
rtspTransports: [tcp]
rtmp: false
hls: false
webrtc: false
srt: false
moq: false
authInternalUsers:
  - {{user: any, pass: "", permissions: [{{action: publish}}]}}
  - {{user: cam, pass: "p@ss#1", permissions: [{{action: read}}]}}
paths:
  all_others:
"""


def free_ports(count):
    sockets = [socket.create_server(("127.0.0.1", 0)) for _ in range(count)]
    ports = [s.getsockname()[1] for s in sockets]
    for s in sockets:
        s.close()
    return ports


def until(check, seconds=15, step=0.2):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if value := check():
            return value
        time.sleep(step)
    raise AssertionError("condition not met in time")


def listening(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


class Processes:
    def __init__(self):
        self.running = []

    def start(self, *args, **kwargs):
        process = subprocess.Popen([str(a) for a in args], **kwargs)
        self.running.append(process)
        return process

    def stop(self, process):
        process.terminate()
        process.wait(10)
        self.running.remove(process)


class Rig:
    def __init__(self, world, tmp_path, processes):
        self.world, self.processes = world, processes
        self.camera_port, self.api, self.media_api, rtsp, self.hls, self.webrtc, ice = free_ports(7)
        self.camera_yml = tmp_path / "camera.yml"
        self.camera_yml.write_text(CAMERA_YML.format(port=self.camera_port))
        self.log = (tmp_path / "media.log").open("w")
        self.media_env = os.environ | {
            "MTX_AUTHHTTPADDRESS": f"http://127.0.0.1:{self.api}/internal/media/auth",
            "MTX_APIADDRESS": f"127.0.0.1:{self.media_api}",
            "MTX_RTSPADDRESS": f"127.0.0.1:{rtsp}",
            "MTX_HLSADDRESS": f"127.0.0.1:{self.hls}",
            "MTX_WEBRTCADDRESS": f"127.0.0.1:{self.webrtc}",
            "MTX_WEBRTCLOCALUDPADDRESS": f"127.0.0.1:{ice}",
            "MTX_WEBRTCLOCALTCPADDRESS": f"127.0.0.1:{ice}",
            "MTX_WEBRTCALLOWORIGINS": f"http://127.0.0.1:{self.api}",
            "MTX_HLSALLOWORIGINS": f"http://127.0.0.1:{self.api}",
        }

    def start_media(self):
        config = ROOT / "deploy" / "mediamtx.yml"
        self.media = self.processes.start(MEDIAMTX, config, env=self.media_env, stdout=self.log)
        until(lambda: listening(self.media_api))

    def start_camera(self):
        self.camera = self.processes.start(MEDIAMTX, self.camera_yml, stdout=self.log)
        until(lambda: listening(self.camera_port))
        self.feed = self.processes.start(
            *f"{FFMPEG} -nostdin -loglevel error -re -f lavfi -i testsrc2=size=320x240:rate=10 "
            "-c:v libx264 -preset ultrafast -tune zerolatency -g 10 -pix_fmt yuv420p "
            f"-f rtsp -rtsp_transport tcp rtsp://127.0.0.1:{self.camera_port}/one".split()
        )

    def stop_camera(self):
        self.processes.stop(self.feed)
        self.processes.stop(self.camera)

    def add_camera(self, password="p@ss#1"):
        source = {
            "type": "rtsp",
            "url": f"rtsp://127.0.0.1:{self.camera_port}/one",
            "username": "cam",
            "password": password,
        }
        return self.add(source)

    def add(self, source):
        body = {"site_id": str(self.world.site.id), "name": "Synthetic", "source": source}
        response = self.admin.post("/api/v1/cameras", json=body)
        assert response.status_code == 201, response.text
        return response.json()["id"]

    def tick(self):
        self.world.db.expire_all()
        self.supervisor.tick(self.world.db)

    def state(self, camera):
        self.tick()
        return self.admin.get(f"/api/v1/cameras/{camera}").json()["state"]

    def wait_for(self, camera, state, seconds=20):
        until(lambda: self.state(camera) == state, seconds)

    def fetch(self, client, playback):
        token = playback["token"]
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return client.get(playback["hls_url"], headers=headers, follow_redirects=True)


@pytest.fixture
def rig(world, tmp_path, monkeypatch):
    from godseye.main import create_app

    assert Path(MEDIAMTX).exists(), "MediaMTX is missing: run scripts/fetch_mediamtx.py"
    processes = Processes()
    rig = Rig(world, tmp_path, processes)
    monkeypatch.setenv("GODSEYE_MEDIA_API_URL", f"http://127.0.0.1:{rig.media_api}")
    monkeypatch.setenv("GODSEYE_HLS_PUBLIC_URL", f"http://127.0.0.1:{rig.hls}")
    monkeypatch.setenv("GODSEYE_WEBRTC_PUBLIC_URL", f"http://127.0.0.1:{rig.webrtc}")
    monkeypatch.setenv("GODSEYE_WEB_DIR", str(ROOT / "web" / "out"))
    monkeypatch.setenv("GODSEYE_MEDIA_FILES_DIR", str(tmp_path))
    monkeypatch.setenv("GODSEYE_FFMPEG_COMMAND", FFMPEG)
    get_settings.cache_clear()
    world.site.authorized_networks = ["127.0.0.0/30"]
    world.db.commit()
    (ROOT / "web" / "out").mkdir(parents=True, exist_ok=True)
    server = uvicorn.Server(uvicorn.Config(create_app(), port=rig.api, log_config=None))
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        until(lambda: server.started)
        rig.start_media()
        rig.admin = world.as_("site_admin")
        rig.supervisor = Supervisor()
        yield rig
    finally:
        for process in processes.running:
            process.terminate()
        for process in processes.running:
            process.wait(10)
        server.should_exit = True
        thread.join()
        rig.log.close()
        monkeypatch.undo()
        get_settings.cache_clear()


def test_watch_unplug_and_recover(rig):
    rig.start_camera()
    camera = rig.add_camera()
    rig.wait_for(camera, "online")
    tracks = rig.admin.get(f"/api/v1/cameras/{camera}").json()["tracks"]
    assert tracks == [{"codec": "H264", "width": 320, "height": 240}]

    playback = rig.world.as_("viewer").post(f"/api/v1/cameras/{camera}/playback").json()
    with httpx.Client() as viewer:
        until(lambda: rig.fetch(viewer, playback).status_code == 200)
        assert "#EXTM3U" in rig.fetch(viewer, playback).text
    viewed = rig.world.as_("org_admin").get("/api/v1/audit", params={"action": "camera.viewed"})
    assert viewed.json()[0]["actor_email"] == "viewer@example.test"

    rig.stop_camera()
    until(lambda: rig.state(camera) in ("connecting", "offline"))
    rig.start_camera()
    rig.wait_for(camera, "online")


def test_access_control(rig):
    rig.start_camera()
    camera = rig.add_camera()
    rig.wait_for(camera, "online")
    viewer = rig.world.as_("viewer")
    playback = viewer.post(f"/api/v1/cameras/{camera}/playback").json()

    for token in ("", "nonsense", playback["token"][:-1] + "x", "a.b"):
        with httpx.Client() as stranger:
            refused = rig.fetch(stranger, playback | {"token": token})
            assert refused.status_code == 401, token
    # The control API is closed to anyone without the backend's password.
    paths = f"http://127.0.0.1:{rig.media_api}/v3/config/paths/list"
    assert httpx.get(paths).status_code == 401
    assert httpx.get(paths, auth=("backend", "wrong")).status_code == 401

    # Signing out ends video that is already playing, not just new requests.
    with httpx.Client() as watching:
        until(lambda: rig.fetch(watching, playback).status_code == 200)
        assert len(rig.supervisor.media.viewers()) >= 1
        viewer.post("/api/v1/auth/logout")
        rig.tick()
        assert rig.supervisor.media.viewers() == {}
        assert rig.fetch(watching, playback).status_code == 401


def test_wrong_camera_password_never_comes_online(rig, monkeypatch):
    from datetime import timedelta

    from godseye.streams import supervisor

    monkeypatch.setattr(supervisor, "CONNECT_GRACE", timedelta(seconds=2))
    rig.start_camera()
    camera = rig.add_camera(password="wrong")
    rig.wait_for(camera, "offline")


def make_sample(folder):
    subprocess.run(
        f"{FFMPEG} -loglevel error -f lavfi -i testsrc2=size=320x240:rate=10 -t 3 -g 10 "
        f"-c:v libx264 -preset ultrafast -bf 0 -pix_fmt yuv420p {folder}/sample.mp4".split(),
        check=True,
    )


def test_file_source_and_media_server_restart(rig, tmp_path):
    make_sample(tmp_path)
    camera = rig.add({"type": "file", "filename": "sample.mp4"})
    rig.wait_for(camera, "online")
    rig.processes.stop(rig.media)
    assert rig.state(camera) == "unknown"
    rig.start_media()
    rig.wait_for(camera, "online")
