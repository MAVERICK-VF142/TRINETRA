"""A whole second machine, as separate processes: its own database, media server and API."""

import signal
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text
from test_media import FFMPEG, MEDIAMTX, ROOT, free_ports, listening, rig, until  # noqa: F401

from godseye.core.config import get_settings
from godseye.core.db import Base, new_session

pytestmark = pytest.mark.media
GODSEYE = str(Path(sys.executable).with_name("godseye"))


class SiteMachine:
    def __init__(self, rig, engine, key, folder):  # noqa: F811
        self.processes, self.log = rig.processes, (folder / "site.log").open("w")
        api, media_api, rtsp, hls, webrtc, ice = free_ports(6)
        self.media_api, self.api = media_api, api
        self.env = {k: v for k, v in rig.media_env.items() if not k.startswith("MTX_")} | {
            "GODSEYE_DATABASE_URL": engine.url.render_as_string(False),
            "GODSEYE_SIGNING_SECRET": "o" * 32,  # it shares no secret with the centre
            "GODSEYE_MEDIA_API_PASSWORD": "q" * 32,
            "GODSEYE_CREDENTIAL_KEYS": "k9:" + "b" * 43 + "=",
            "GODSEYE_MEDIA_API_URL": f"http://127.0.0.1:{media_api}",
            "GODSEYE_MEDIA_RTSP_URL": f"rtsp://127.0.0.1:{rtsp}",
            "GODSEYE_RECORDINGS_DIR": str(folder / "site-recordings"),
            "GODSEYE_RECORDINGS_MIN_FREE_GB": "0",
            "GODSEYE_FFMPEG_COMMAND": FFMPEG,
            "GODSEYE_CENTRAL_URL": f"http://127.0.0.1:{rig.api}",
            "GODSEYE_GATEWAY_KEY": key,
            "GODSEYE_WEB_DIR": "",
            "GODSEYE_SUPERVISOR_INTERVAL_SECONDS": "1",
            "MTX_AUTHHTTPADDRESS": f"http://127.0.0.1:{api}/internal/media/auth",
            "MTX_APIADDRESS": f"127.0.0.1:{media_api}",
            "MTX_RTSPADDRESS": f"127.0.0.1:{rtsp}",
            "MTX_HLSADDRESS": f"127.0.0.1:{hls}",
            "MTX_WEBRTCADDRESS": f"127.0.0.1:{webrtc}",
            "MTX_WEBRTCLOCALUDPADDRESS": f"127.0.0.1:{ice}",
            "MTX_WEBRTCLOCALTCPADDRESS": f"127.0.0.1:{ice}",
        }

    def run(self, *command):
        return self.processes.start(*command, env=self.env, stdout=self.log, stderr=self.log)

    def start(self):
        uvicorn = Path(sys.executable).with_name("uvicorn")
        app = ("godseye.main:create_app", "--factory", "--port", self.api)
        self.run(uvicorn, *app)
        until(lambda: listening(self.api), 30)
        self.run(MEDIAMTX, ROOT / "deploy" / "mediamtx.yml")
        until(lambda: listening(self.media_api))
        self.run(GODSEYE, "supervisor")
        self.run(GODSEYE, "recorder")
        self.gateway = self.run(GODSEYE, "gateway")

    def crash(self):
        self.gateway.send_signal(signal.SIGKILL)
        self.gateway.wait(10)
        self.processes.running.remove(self.gateway)


@pytest.fixture
def machine(site_engine, rig, tmp_path, monkeypatch):  # noqa: F811
    s = get_settings()
    monkeypatch.setattr(s, "media_rtsp_url", f"rtsp://{rig.media_env['MTX_RTSPADDRESS']}")
    monkeypatch.setattr(s, "recordings_dir", str(tmp_path / "centre-recordings"))
    monkeypatch.setattr(s, "recordings_min_free_gb", 0)
    with site_engine.begin() as conn:
        tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
        conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    halt = threading.Event()

    def supervise():
        while not halt.wait(0.5):
            with new_session() as db:
                rig.supervisor.tick(db)

    thread = threading.Thread(target=supervise)
    thread.start()
    key = rig.world.as_("org_admin").post(f"/api/v1/sites/{rig.world.site.id}/gateway").json()
    machine = SiteMachine(rig, site_engine, key["key"], tmp_path)
    try:
        machine.start()
        yield machine
    finally:
        halt.set()
        thread.join()


def test_a_real_gateway(rig, machine, tmp_path):  # noqa: F811
    from godseye.footage import files
    from godseye.footage.recorder import Recorder

    rig.start_camera()
    camera = rig.add_camera()
    url = f"/api/v1/cameras/{camera}"
    rig.admin.patch(url, json={"record_mode": "always"}).raise_for_status()
    state = lambda: rig.admin.get(url).json()  # noqa: E731
    until(lambda: state()["state"] == "online" and state()["recording"], 40)

    # Live: nothing is sent until somebody watches, and it stops when nobody does.
    media = rig.supervisor.media
    path = f"cam-{camera}"
    assert not media.paths().get(path, {}).get("ready")
    viewer = rig.world.as_("viewer")
    started = time.monotonic()
    response = viewer.post(f"{url}/playback")
    assert response.status_code == 200, response.text
    print("live after", round(time.monotonic() - started, 1), "s")
    with httpx.Client() as watching:
        until(lambda: rig.fetch(watching, response.json()).status_code == 200)

    # The gateway dies without warning, and comes back.
    machine.crash()
    time.sleep(2)
    machine.gateway = machine.run(GODSEYE, "gateway")

    # Recorded footage stays at the site until somebody asks for it.
    now = datetime.now(UTC)
    span = {"start": (now - timedelta(hours=1)).isoformat(), "end": now.isoformat()}

    def spans():
        found = rig.admin.get(f"{url}/footage", params=span | {"end": _now()}).json()
        for one in found:
            start, end = (datetime.fromisoformat(one[k]) for k in ("start", "end"))
            if end - start > timedelta(seconds=8):
                return start, end
        return None

    start, _ = until(spans, 40)
    assert not list(files.borrowed_folder().glob("*.mp4"))
    text_ = rig.admin.get(f"{url}/footage/index.m3u8", params=span | {"end": _now()}).text
    file = next(line for line in text_.splitlines() if line.startswith("/api/"))
    got = rig.admin.get(file)
    assert got.status_code == 200 and got.content[4:8] == b"ftyp"

    body = {
        "camera_id": camera,
        "start": (start + timedelta(seconds=2)).isoformat(),
        "end": (start + timedelta(seconds=5)).isoformat(),
        "reason": "Testing the gateway",
    }
    export = rig.admin.post("/api/v1/exports", json=body).json()
    recorder = Recorder()

    def ready():
        rig.world.db.expire_all()
        recorder.step(rig.world.db)
        [one] = rig.admin.get("/api/v1/exports").json()
        return one["state"] != "waiting" and one

    done = until(ready, 30)
    assert done["state"] == "ready", done["detail"]
    saved = rig.admin.get(f"/api/v1/exports/{export['id']}/file").content
    assert saved[4:8] == b"ftyp" and len(saved) > 10000

    until(lambda: not media.paths().get(path, {}).get("ready"), 75)


def _now():
    return datetime.now(UTC).isoformat()
