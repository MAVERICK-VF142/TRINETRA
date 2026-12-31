"""Measures the backend with many cameras, much history and many people looking at once.

Uses a private database and server that are removed afterwards. Run from the backend folder:
    .venv/bin/python ../scripts/load_test.py [dashboards] [seconds]
"""

import base64
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import timedelta
from pathlib import Path

BACKEND = Path(__file__).parents[1] / "backend"
sys.path.insert(0, str(BACKEND))
DASHBOARDS = int(sys.argv[1]) if len(sys.argv) > 1 else 30
SECONDS = int(sys.argv[2]) if len(sys.argv) > 2 else 15
CAMERAS, SIGHTINGS, PEOPLE, ALERTS = 100, 100_000, 3_000, 10_000
PASSWORD = "load test only"

folder = tempfile.TemporaryDirectory()
os.environ |= {
    "GODSEYE_CREDENTIAL_KEYS": "k1:" + base64.b64encode(os.urandom(32)).decode(),
    "GODSEYE_SIGNING_SECRET": uuid.uuid4().hex,
    "GODSEYE_MEDIA_API_PASSWORD": uuid.uuid4().hex,
    "GODSEYE_RECORDINGS_DIR": folder.name,
    "GODSEYE_LOG_LEVEL": "WARNING",
}

import httpx  # noqa: E402
import pixeltable_pgserver as pgserver  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402


def fill() -> tuple[str, str]:
    from godseye.auth.models import User
    from godseye.auth.service import hash_password
    from godseye.cameras.models import Camera, CameraStatus
    from godseye.core.db import new_session, utcnow
    from godseye.gateways.models import Gateway
    from godseye.sites.models import Organization, Site

    now = utcnow()
    with new_session() as db:
        org = Organization(name="Load")
        db.add(org)
        db.flush()
        site, away = (Site(name=n, organization_id=org.id, reid_enabled=True) for n in "AB")
        user = User(
            email="load@example.test",
            display_name="Load",
            role="org_admin",
            organization_id=org.id,
            password_hash=hash_password(PASSWORD),
        )
        db.add_all([site, away, user])
        db.flush()
        db.add(Gateway(site_id=away.id, key_hash="x", seen_at=now + timedelta(hours=1), report={}))
        for i in range(CAMERAS):
            camera = Camera(site=site, name=f"Camera {i}", source_type="file", source_ref="a.mp4")
            camera.status = CameraStatus(state="online", since=now, checked_at=now, tracks=[])
            db.add(camera)
        remote = Camera(site=away, name="Remote", source_type="file", source_ref="a.mp4")
        db.add(remote)
        db.commit()
        about = {"site": site.id, "away": away.id, "remote": remote.id, "people": PEOPLE}
        about |= {"sightings": SIGHTINGS, "alerts": ALERTS, "cameras": CAMERAS}
        for statement in (
            "INSERT INTO persons (id, site_id, number) "
            "SELECT gen_random_uuid(), :site, n FROM generate_series(1, :people) n",
            "INSERT INTO persons (id, site_id, number) VALUES (gen_random_uuid(), :away, 1)",
            "CREATE TEMP TABLE c AS SELECT id, row_number() OVER () - 1 AS k FROM cameras "
            "WHERE site_id = :site",
            "CREATE TEMP TABLE p AS SELECT id, number - 1 AS k FROM persons WHERE site_id = :site",
            "INSERT INTO sightings (id, camera_id, kind, person_id, started_at, ended_at, "
            "corrected) SELECT gen_random_uuid(), c.id, 'person', p.id, "
            "now() - n * interval '1 second', now() - n * interval '1 second' + interval '9 s', "
            "false FROM generate_series(1, :sightings) n "
            "JOIN c ON c.k = n % :cameras JOIN p ON p.k = n % :people",
            "INSERT INTO sightings (id, camera_id, kind, person_id, started_at, ended_at, "
            "corrected) SELECT gen_random_uuid(), :remote, 'person', id, now(), now(), false "
            "FROM persons WHERE site_id = :away",
            "INSERT INTO alerts (id, site_id, camera_id, rule_name, kind, severity, state, "
            "first_at, last_at, times) SELECT gen_random_uuid(), :site, c.id, 'Load', 'enter', "
            "'low', CASE WHEN n % 50 = 0 THEN 'new' ELSE 'closed' END, "
            "now() - n * interval '1 minute', now() - n * interval '1 minute', 1 "
            "FROM generate_series(1, :alerts) n JOIN c ON c.k = n % :cameras",
            "INSERT INTO footage (id, camera_id, file, started_at, ended_at, header, size, "
            "writing, undecided, at_site) SELECT gen_random_uuid(), c.id, n || '-000000.mp4', "
            "now() - n * interval '30 s', now() - (n - 1) * interval '30 s', 900, 1000000, "
            "false, false, false FROM generate_series(1, 2880) n CROSS JOIN c",
        ):
            values = {k: v for k, v in about.items() if f":{k}" in statement}
            db.execute(text(statement), values)
        db.commit()
        db.connection(execution_options={"isolation_level": "AUTOCOMMIT"})
        db.execute(text("ANALYZE"))
        [person] = db.execute(
            text("SELECT id FROM persons WHERE site_id = :away"), {"away": away.id}
        ).one()
        return str(camera.id), str(person)


def main() -> None:
    server = pgserver.get_server(f"{folder.name}/pg", cleanup_mode="delete")
    url = make_url(server.get_uri()).set(drivername="postgresql+psycopg")
    os.environ["GODSEYE_DATABASE_URL"] = url.render_as_string(False)
    command.upgrade(Config(BACKEND / "alembic.ini"), "head")
    camera, remote_person = fill()
    with socket.create_server(("127.0.0.1", 0)) as s:
        port = s.getsockname()[1]
    api = subprocess.Popen(  # noqa: S603
        [Path(sys.executable).with_name("uvicorn"), "godseye.main:create_app", "--factory"]
        + ["--port", str(port), "--log-level", "warning"],
        cwd=BACKEND,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        for _ in range(100):
            try:
                httpx.get(f"{base}/health/live")
                break
            except httpx.HTTPError:
                time.sleep(0.2)
        login = {"email": "load@example.test", "password": PASSWORD}
        token = httpx.post(f"{base}/api/v1/auth/login", json=login).json()["token"]
        measure(base, {"Authorization": f"Bearer {token}"}, camera, remote_person)
    finally:
        api.terminate()
        api.wait()
        server.cleanup()
        folder.cleanup()


def measure(base: str, headers: dict, camera: str, remote_person: str) -> None:
    from godseye.core.db import utcnow

    end = utcnow()
    day = {"start": (end - timedelta(days=1)).isoformat(), "end": end.isoformat()}
    pages = {
        "overview": ("/overview", {}),
        "all cameras": ("/cameras", {"limit": 1000}),
        "last 24 hours": ("/cameras/timeline", {}),
        "alert counts": ("/alerts/counts", {}),
        "alerts": ("/alerts", {}),
        "people": ("/persons", {}),
        "a day of footage": (f"/cameras/{camera}/footage", day),
        "services": ("/system/services", {}),
    }

    def ask(client: httpx.Client, name: str) -> float:
        path, params = pages[name]
        started = time.perf_counter()
        client.get(f"/api/v1{path}", params=params).raise_for_status()
        return (time.perf_counter() - started) * 1000

    def client() -> httpx.Client:
        return httpx.Client(base_url=base, headers=headers, timeout=60)

    print(f"{CAMERAS} cameras, {SIGHTINGS:,} sightings, {ALERTS:,} alerts, 288,000 recorded files")
    print("\nAlone, median of 5:")
    with client() as c:
        for name in pages:
            print(f"  {name:<18}{statistics.median(ask(c, name) for _ in range(5)):7.0f} ms")

    def crowd(title: str) -> None:
        taken, failed, stop = [], [], time.monotonic() + SECONDS

        def look() -> None:
            # What an open overview page asks for, about as often.
            with client() as c:
                while time.monotonic() < stop:
                    for name in ("overview", "all cameras", "alert counts", "services"):
                        try:
                            taken.append(ask(c, name))
                        except httpx.HTTPError as exc:
                            failed.append(str(exc)[:80])
                    time.sleep(4)

        threads = [threading.Thread(target=look) for _ in range(DASHBOARDS)]
        for thread in threads:
            thread.start()
            time.sleep(4 / DASHBOARDS)
        for thread in threads:
            thread.join()
        taken.sort()
        p95 = taken[int(len(taken) * 0.95)]
        print(
            f"\n{title}: {len(taken)} answers, median {statistics.median(taken):.0f} ms, "
            f"95% under {p95:.0f} ms, slowest {taken[-1]:.0f} ms, {len(failed)} failed {failed[:1]}"
        )

    crowd(f"{DASHBOARDS} open dashboards")

    done, codes = threading.Event(), {}

    def wait_for_site() -> None:
        with client() as c:
            while not done.is_set():
                code = c.get(f"/api/v1/persons/{remote_person}/similar").status_code
                codes[code] = codes.get(code, 0) + 1
                time.sleep(1)

    waiting = [threading.Thread(target=wait_for_site) for _ in range(60)]
    for thread in waiting:
        thread.start()
    crowd("The same, while 60 others wait for a site that does not answer")
    done.set()
    for thread in waiting:
        thread.join()
    print(f"  those 60 got {codes}")


if __name__ == "__main__":
    main()
