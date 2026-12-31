"""Attacks and failures found in the Phase 9 review. Each failed before its fix."""

import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy.exc import OperationalError
from test_gateways import place  # noqa: F401

from godseye.auth import service as auth
from godseye.core.config import get_settings
from godseye.core.db import get_db, utcnow
from godseye.footage import files
from godseye.footage.models import Footage
from godseye.gateways import service as gateways
from godseye.gateways.models import Gateway


def test_password_checks_cannot_fill_the_memory(monkeypatch):
    """Each takes 64 MB, and anybody can ask for one."""
    running, most, guard = 0, 0, threading.Lock()

    class Slow:
        def verify(self, *_):
            nonlocal running, most
            with guard:
                running += 1
                most = max(most, running)
            time.sleep(0.02)
            with guard:
                running -= 1
            return True

    monkeypatch.setattr(auth, "_hasher", lambda: Slow())
    with ThreadPoolExecutor(24) as pool:
        list(pool.map(lambda _: auth.verify_password("h", "p"), range(48)))
    assert most <= 4


def test_large_requests_are_refused_before_they_are_read(world):
    body = b'{"email": "' + b"a" * 3_000_000 + b'"}'
    known = world.client().post("/api/v1/auth/login", content=body)
    assert known.status_code == 413

    def parts():  # says nothing about its length
        for _ in range(30):
            yield b"a" * 100_000

    assert world.client().post("/api/v1/auth/login", content=parts()).status_code == 413


@pytest.mark.parametrize("name", ["a\x00b", "\ud800"])
def test_text_that_the_database_cannot_hold(world, name):
    raw = json.dumps({"name": name, "timezone": "UTC"})
    headers = {"Content-Type": "application/json"}
    response = world.as_("org_admin").post("/api/v1/sites", content=raw, headers=headers)
    assert response.status_code == 422


def test_a_database_that_is_away(world):
    def away():
        raise OperationalError("SELECT 1", {}, Exception("gone"))
        yield

    world.app.dependency_overrides[get_db] = away
    try:
        response = world.client().get("/api/v1/auth/me", headers={"Authorization": "Bearer x"})
    finally:
        world.app.dependency_overrides.clear()
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "database_unavailable"


def test_interactive_documentation_is_off_unless_asked_for(world):
    """It loads scripts from another company's server."""
    assert world.client().get("/docs").status_code == 404
    assert world.client().get("/openapi.json").status_code == 404


@pytest.fixture
def there(place, tmp_path, monkeypatch):  # noqa: F811
    """A piece of footage that is at the site."""
    monkeypatch.setattr(get_settings(), "recordings_dir", str(tmp_path))
    place.step()
    place.footage = Footage(
        id=uuid.uuid4(),
        camera_id=place.camera.id,
        file="1798689023-000000.mp4",
        started_at=utcnow(),
        ended_at=utcnow(),
        header=10,
        size=40,
        writing=False,
        undecided=False,
        at_site=True,
    )
    place.db.add(place.footage)
    place.db.commit()
    return place


def test_a_gateway_cannot_send_something_else_as_video(there):
    """ffmpeg looks at the content, and a playlist can name files of this server."""
    gateway = there.db.query(Gateway).one()
    gateways.wish(there.db, gateway.id, "footage", there.footage.id)
    url = f"/gateway/v1/footage/{there.footage.id}"
    playlist = b"#EXTM3U\n#EXTINF:1,\nfile:///etc/passwd\n#EXT-X-ENDLIST\n"
    assert there.line.client.put(url, content=playlist).status_code == 422
    assert not list(files.borrowed_folder().iterdir())
    video = b"\0\0\0\x20ftyp" + b"v" * 60
    assert there.line.client.put(url, content=video).status_code == 204
    assert files.borrowed(there.footage.id).read_bytes() == video


def test_a_gateway_cannot_fill_the_disk_unasked(there):
    video = b"\0\0\0\x20ftyp" + b"v" * 60
    url = f"/gateway/v1/footage/{there.footage.id}"
    assert there.line.client.put(url, content=video).status_code == 404


def test_a_gateway_cannot_store_numbers_that_break_pages(there):
    now = utcnow().isoformat()
    row = {"id": str(uuid.uuid4()), "camera_id": str(there.camera.id), "kind": "person"}
    row |= {"person_id": None, "started_at": now, "ended_at": now, "match_score": None}
    row |= {"suggested_person_id": None, "suggested_score": None, "corrected": False}
    good = {"kind": "sightings", "id": row["id"], "row": row}
    bad_id = str(uuid.uuid4())
    bad = {"kind": "sightings", "id": bad_id, "row": row | {"id": bad_id, "match_score": 1e999}}
    gateway = there.db.query(Gateway).one()
    there.db.refresh(gateway)
    body = {"sequence": gateway.last_sequence + 1, "last_command": 0, "config_version": ""}
    body |= {"now": now, "waiting": 0, "rows": [good, bad], "results": {}, "services": {}}
    raw = json.dumps(body)
    assert "Infinity" in raw
    assert there.line.client.post("/gateway/v1/sync", content=raw).status_code == 200
    there.db.refresh(gateway)
    assert gateway.report["refused"] == 1


def test_waiting_for_a_slow_site_does_not_block_everyone(there, monkeypatch):
    """Requests that wait for a gateway are limited, so that others still get an answer."""
    monkeypatch.setattr(gateways, "ANSWER_WITHIN", 1.5)
    there.db.query(Gateway).update({"seen_at": utcnow()})
    there.db.commit()
    _, person = there.seen()
    there.step()
    client = there.world.as_("operator")
    url = f"/api/v1/persons/{person}/similar"
    with ThreadPoolExecutor(60) as pool:
        waiting = [pool.submit(client.get, url) for _ in range(60)]
        codes = {w.result().status_code for w in waiting}
    assert codes == {503, 504}  # how quick others stay is measured by scripts/load_test.py


def test_a_process_goes_on_after_the_database_was_away(db, monkeypatch):
    """Without this, a restart of the database ended monitoring and deletion for good."""
    from sqlalchemy import text

    from godseye.core import alone

    monkeypatch.setattr(alone, "CHECK", 0)
    monkeypatch.setattr(alone.time, "sleep", lambda _: None)
    events = []

    class Enough(Exception):
        pass

    def begin():
        events.append("begin")

        def work():
            events.append("work")
            if events.count("begin") == 2:
                raise Enough
            held = "SELECT pg_terminate_backend(pid) FROM pg_locks WHERE locktype = 'advisory'"
            db.execute(text(held))
            db.commit()

        return work, lambda: events.append("end")

    with pytest.raises(Enough):
        alone.run_alone("test", 12345, begin)
    assert events == ["begin", "work", "end", "begin", "work", "end"]


def test_no_more_requests_are_let_in_than_can_be_handled():
    import asyncio

    from godseye.core import gate

    running = most = 0

    async def app(scope, receive, send):
        nonlocal running, most
        running += 1
        most = max(most, running)
        assert (await receive())["body"] == b"x"
        await asyncio.sleep(0.005)
        running -= 1

    async def crowd():
        door = gate.Gate(app)
        scope = {"type": "http", "path": "/api/v1/x", "headers": []}

        async def receive():
            return {"type": "http.request", "body": b"x"}

        await asyncio.gather(*(door(scope, receive, None) for _ in range(200)))

    asyncio.run(crowd())
    assert most == gate.AT_ONCE
