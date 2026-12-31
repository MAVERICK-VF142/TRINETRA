import struct
import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from test_media import FFMPEG, make_sample, rig, until  # noqa: F401

from godseye.alerts.models import Alert
from godseye.cameras.models import Camera
from godseye.cameras.sources import media_config
from godseye.core.config import get_settings
from godseye.core.db import utcnow
from godseye.footage import files, recorder
from godseye.footage.models import Export, Footage, Gone
from godseye.footage.recorder import Recorder
from godseye.incidents.models import Incident


def box(kind, body=b""):
    return struct.pack(">I4s", 8 + len(body), kind) + body


def recorded(parts=2, seconds=30.0):
    """The outline of a file as MediaMTX writes it. Without seconds, it is still being written."""
    mvhd = box(
        b"mvhd", struct.pack(">IIIII", 0, 0, 0, 1000, int((seconds or 0) * 1000)) + bytes(80)
    )
    part = box(b"moof", bytes(40)) + box(b"mdat", b"v" * 100)
    return box(b"ftyp", bytes(24)) + box(b"moov", mvhd) + part * parts


HEADER = 32 + 8 + 108
PART = 48 + 108


@pytest.fixture
def yard(world, tmp_path, monkeypatch):
    monkeypatch.setattr(get_settings(), "recordings_dir", str(tmp_path))
    monkeypatch.setattr(get_settings(), "recordings_min_free_gb", 0)
    world.camera = Camera(
        site=world.site,
        name="Yard",
        source_type="file",
        source_ref="a.mp4",
        enabled=True,
        record_mode="always",
    )
    world.db.add(world.camera)
    world.db.commit()
    world.folder = tmp_path / world.camera.media_path
    world.folder.mkdir()
    world.recorder = Recorder()
    return world


def put(world, ago, content=None, folder=None):
    start = utcnow() - ago
    name = f"{int(start.timestamp())}-{start.microsecond:06d}.mp4"
    path = (folder or world.folder) / name
    path.write_bytes(content or recorded())
    return path


def left(world):
    world.db.expire_all()
    rows = world.db.query(Footage).order_by(Footage.started_at).all()
    return {r.file: r.deleted_because for r in rows}


HOUR, DAY = timedelta(hours=1), timedelta(days=1)


# --- Reading files -----------------------------------------------------------------------


def test_reading_a_file(tmp_path):
    path = put(None, HOUR, recorded(seconds=12.5), tmp_path)
    found = files.read(path)
    assert (found.header, found.size, found.finished) == (HEADER, HEADER + 2 * PART, True)
    assert found.ended_at - found.started_at == timedelta(seconds=12.5)
    assert found.started_at == files.started(path.name)

    path.write_bytes(recorded(parts=3, seconds=None)[:-20])  # cut off in the third part
    found = files.read(path)
    assert found.size == HEADER + 2 * PART and not found.finished
    path.write_bytes(recorded(parts=0))
    assert files.read(path) is None
    path.write_bytes(b"\0" * 100)
    assert files.read(path) is None


def test_names():
    assert files.started("1798689023-266035.mp4").isoformat() == "2026-12-31T03:50:23.266035+00:00"
    for name in ("notes.txt", "../1798689023-266035.mp4", "1798689023.mp4"):
        assert files.started(name) is None


# --- Deleting ----------------------------------------------------------------------------


def test_expired_footage_is_deleted_and_shown_to_be(yard):
    old, recent = put(yard, 7 * DAY + HOUR), put(yard, 6 * DAY)
    yard.recorder.step(yard.db)
    assert not old.exists() and recent.exists()
    assert left(yard) == {old.name: "expired", recent.name: None}
    url = f"/api/v1/sites/{yard.site.id}/deleted-footage"
    [row] = yard.as_("auditor").get(url).json()
    assert (row["camera_name"], row["because"], row["files"]) == ("Yard", "expired", 1)

    keep = f"/api/v1/sites/{yard.site.id}/footage-keep"
    assert yard.as_("site_admin").put(keep, json={"days": 1}).status_code == 403
    assert yard.as_("org_admin").put(keep, json={"days": 0}).status_code == 422
    assert yard.as_("org_admin").put(keep, json={"days": 1}).status_code == 204
    yard.recorder.step(yard.db)
    assert not recent.exists()
    # After 90 days the note about it goes as well.
    yard.db.query(Footage).update({"deleted_at": utcnow() - 91 * DAY})
    yard.db.commit()
    yard.recorder.step(yard.db)
    assert left(yard) == {}


def test_a_failed_deletion_is_not_reported_as_done(yard, monkeypatch):
    path = put(yard, 8 * DAY)

    def refuse(*args, **kwargs):
        raise PermissionError

    with monkeypatch.context() as m:
        m.setattr(type(path), "unlink", refuse)
        yard.recorder.step(yard.db)
    assert left(yard) == {path.name: None} and yard.recorder.failed_deletes == 1
    yard.recorder.step(yard.db)
    assert left(yard) == {path.name: "expired"} and not path.exists()


def test_recording_around_alerts_keeps_only_that(yard):
    yard.camera.record_mode = "alerts"
    yard.db.commit()
    now = utcnow()
    first, last = now - timedelta(minutes=40), now - timedelta(minutes=30)
    alert = Alert(
        site_id=yard.site.id,
        camera_id=yard.camera.id,
        rule_name="Gate",
        kind="enter",
        severity="low",
        first_at=first,
        last_at=last,
    )
    yard.db.add(alert)
    yard.db.commit()
    minutes = {m: put(yard, timedelta(minutes=m)) for m in (50, 41, 35, 29.5, 20, 2)}
    yard.recorder.step(yard.db)
    kept = {m for m, path in minutes.items() if path.exists()}
    assert kept == {41, 35, 29.5, 2}  # the last is too new to decide
    assert set(left(yard).values()) == {None, "no_alert"}
    # Footage outlives its alert, and is not judged again.
    yard.db.delete(alert)
    yard.db.commit()
    yard.recorder.step(yard.db)
    assert {m for m, path in minutes.items() if path.exists()} == kept


def test_changing_the_mode_does_not_delete_what_was_recorded_before(yard):
    before = put(yard, HOUR)
    yard.recorder.step(yard.db)
    for mode in ("alerts", "off"):
        yard.camera.record_mode = mode
        yard.db.commit()
        Recorder().step(yard.db)
    assert before.exists() and left(yard) == {before.name: None}


def test_the_oldest_goes_first_when_the_disk_is_nearly_full(yard, monkeypatch):
    paths = [put(yard, i * HOUR) for i in (4, 3, 2, 1)]
    monkeypatch.setattr(get_settings(), "recordings_min_free_gb", 1)

    def usage(_):
        gone = sum(not p.exists() for p in paths)
        return SimpleNamespace(total=2e9, free=1e9 - 500 + 380 * gone)

    monkeypatch.setattr(recorder.shutil, "disk_usage", usage)
    yard.recorder.step(yard.db)
    assert [p.exists() for p in paths] == [False, False, True, True]
    assert list(left(yard).values()) == [Gone.SPACE, Gone.SPACE, None, None]


def test_files_removed_by_hand_and_a_disk_that_went_away(yard):
    one, two = put(yard, 2 * HOUR), put(yard, HOUR)
    yard.recorder.step(yard.db)
    away = yard.folder.rename(yard.folder.with_name("away"))
    yard.recorder.step(yard.db)
    yard.folder.mkdir()
    yard.recorder.step(yard.db)
    assert set(left(yard).values()) == {None}
    yard.folder.rmdir()
    away.rename(yard.folder)
    one.unlink()
    yard.recorder.step(yard.db)
    assert left(yard) == {one.name: "missing", two.name: None}


def test_a_file_that_is_still_growing(yard):
    path = put(yard, timedelta(seconds=10), recorded(parts=1, seconds=None))
    yard.recorder.step(yard.db)
    row = yard.db.query(Footage).one()
    assert row.writing and row.size == HEADER + PART
    camera = yard.as_("viewer").get(f"/api/v1/cameras/{yard.camera.id}").json()
    assert camera["recording"] is True
    path.write_bytes(recorded(parts=5, seconds=9))
    yard.recorder.step(yard.db)
    yard.db.refresh(row)
    assert not row.writing and row.size == HEADER + 5 * PART


# --- Watching ----------------------------------------------------------------------------


def span(start_ago, end_ago):
    now = utcnow()
    return {"start": (now - start_ago).isoformat(), "end": (now - end_ago).isoformat()}


def test_listing_and_playing(yard):
    for seconds in (300, 270, 100):
        put(yard, timedelta(seconds=seconds), recorded(seconds=30))
    yard.recorder.step(yard.db)
    operator, url = yard.as_("operator"), f"/api/v1/cameras/{yard.camera.id}/footage"
    hour = span(HOUR, timedelta(0))
    assert len(operator.get(url, params=hour).json()) == 2  # the first two follow each other
    text = operator.get(f"{url}/index.m3u8", params=hour).text
    assert text.count("#EXTINF:30.000,") == 3 and text.count("#EXT-X-DISCONTINUITY") == 2
    assert f'BYTERANGE="{HEADER}@0"' in text and f"#EXT-X-BYTERANGE:{2 * PART}@{HEADER}" in text
    file = next(line for line in text.splitlines() if line.startswith("/api/"))
    part = operator.get(file, headers={"Range": f"bytes={HEADER}-{HEADER + 7}"})
    assert part.status_code == 206 and part.content[4:] == b"moof"
    empty = operator.get(f"{url}/index.m3u8", params=span(3 * HOUR, 2 * HOUR))
    assert empty.status_code == 404
    assert operator.get(url, params=span(30 * HOUR, HOUR)).status_code == 422
    assert operator.get(url, params=span(HOUR, 2 * HOUR)).status_code == 422
    log = yard.as_("auditor").get("/api/v1/audit", params={"action": "footage.viewed"}).json()
    assert log[0]["details"]["camera"] == "Yard"

    for who, status in (("viewer", 403), ("auditor", 403), ("other_admin", 404)):
        client = yard.as_(who)
        assert client.get(url, params=hour).status_code == status
        assert client.get(f"{url}/index.m3u8", params=hour).status_code == status
        assert client.get(file).status_code == status


# --- Settings ----------------------------------------------------------------------------


def test_recording_is_set_per_camera(yard, monkeypatch):
    url = f"/api/v1/cameras/{yard.camera.id}"
    assert yard.as_("operator").patch(url, json={"record_mode": "off"}).status_code == 403
    manager = yard.as_("site_admin")
    assert manager.patch(url, json={"record_mode": "alerts"}).json()["record_mode"] == "alerts"
    yard.db.refresh(yard.camera)
    config = media_config(yard.camera)
    assert config["record"] is True and config["recordDeleteAfter"] == "192h"
    manager.patch(url, json={"record_mode": "off"})
    yard.db.refresh(yard.camera)
    assert "record" not in media_config(yard.camera)
    monkeypatch.setattr(get_settings(), "recordings_dir", "")
    refused = manager.patch(url, json={"record_mode": "always"})
    assert refused.json()["error"]["code"] == "no_recording"
    Recorder().step(yard.db)  # has nothing to do, and says so


# --- Exports -----------------------------------------------------------------------------


def ask(world, who="site_admin", **more):
    body = {
        "camera_id": str(world.camera.id),
        "reason": "Asked for by the police",
        **span(timedelta(seconds=300), timedelta(seconds=280)),
    }
    return world.as_(who).post("/api/v1/exports", json=body | more)


def test_who_may_export_what(yard):
    assert ask(yard).json()["error"]["code"] == "no_footage"
    put(yard, timedelta(seconds=300))
    yard.recorder.step(yard.db)
    assert ask(yard, "operator").status_code == 403
    assert ask(yard, "other_admin").status_code == 404
    assert ask(yard, reason="x").status_code == 422
    assert ask(yard, **span(2 * HOUR, timedelta(seconds=1))).status_code == 422
    assert ask(yard, **span(timedelta(seconds=60), -HOUR)).status_code == 422
    foreign = Incident(site_id=yard.site2.id, number=1, title="x")
    yard.db.add(foreign)
    yard.db.commit()
    assert ask(yard, incident_id=str(foreign.id)).status_code == 404
    made = ask(yard)
    assert made.status_code == 202 and made.json()["state"] == "waiting"
    url = f"/api/v1/exports/{made.json()['id']}/file"
    assert yard.as_("site_admin").get(url).status_code == 404  # not ready


def test_an_export_that_cannot_be_made_says_so(yard, monkeypatch):
    put(yard, timedelta(seconds=300))  # not really video
    yard.recorder.step(yard.db)
    monkeypatch.setattr(get_settings(), "ffmpeg_command", FFMPEG)
    ask(yard)
    yard.recorder.step(yard.db)
    [export] = yard.as_("operator").get("/api/v1/exports").json()
    assert export["state"] == "failed" and export["detail"]


def test_exports_expire_unless_an_incident_needs_them(yard):
    incident = Incident(site_id=yard.site.id, number=1, title="Break-in")
    yard.db.add(incident)
    yard.db.flush()
    folder, made = files.export_folder(), {}
    folder.mkdir()
    for name, more in (("loose", {}), ("evidence", {"incident_id": incident.id})):
        export = Export(
            id=uuid.uuid4(),
            camera_id=yard.camera.id,
            author_id=yard.users["org_admin"].id,
            starts_at=utcnow(),
            ends_at=utcnow(),
            reason="x",
            state="ready",
            created_at=utcnow() - 8 * DAY,
            **more,
        )
        yard.db.add(export)
        made[name] = folder / f"{export.id}.mp4"
        made[name].write_bytes(b"x")
    yard.db.commit()
    yard.recorder.step(yard.db)
    assert not made["loose"].exists() and made["evidence"].exists()
    yard.db.delete(incident)
    yard.db.commit()
    yard.recorder.step(yard.db)
    assert not made["evidence"].exists()


@pytest.mark.media
def test_record_play_and_export_for_real(rig, tmp_path, monkeypatch):  # noqa: F811
    """A real media server records; a real decoder reads the export."""
    import hashlib
    from datetime import datetime

    cv2 = pytest.importorskip("cv2", reason="needs the 'vision' extra")
    monkeypatch.setattr(get_settings(), "recordings_dir", str(tmp_path / "rec"))
    monkeypatch.setattr(get_settings(), "recordings_min_free_gb", 0)
    make_sample(tmp_path)
    camera = rig.add({"type": "file", "filename": "sample.mp4"})
    rig.admin.patch(f"/api/v1/cameras/{camera}", json={"record_mode": "always"})
    keeper, db = Recorder(), rig.world.db
    url = f"/api/v1/cameras/{camera}/footage"

    def spans():
        rig.tick()
        keeper.step(db)
        return rig.admin.get(url, params=span(HOUR, timedelta(0))).json()

    def long_enough():
        # A busy machine can interrupt the stream, so any of the spans will do.
        for one in spans():
            start, end = (datetime.fromisoformat(one[k]) for k in ("start", "end"))
            if end - start > timedelta(seconds=6):
                return start, end
        return None

    start, _ = until(long_enough, 30)
    assert rig.admin.get(f"/api/v1/cameras/{camera}").json()["recording"] is True
    # Turning recording off finishes the file.
    rig.admin.patch(f"/api/v1/cameras/{camera}", json={"record_mode": "off"})
    until(lambda: spans() and not db.query(Footage).filter_by(writing=True).count())

    monkeypatch.setattr(get_settings(), "ffmpeg_command", FFMPEG)
    body = {
        "camera_id": camera,
        "start": (start + timedelta(seconds=2)).isoformat(),
        "end": (start + timedelta(seconds=5)).isoformat(),
        "reason": "Testing the export",
    }
    export = rig.admin.post("/api/v1/exports", json=body).json()
    keeper.step(db)
    [ready] = rig.admin.get("/api/v1/exports").json()
    assert ready["state"] == "ready", ready["detail"]
    file = rig.admin.get(f"/api/v1/exports/{export['id']}/file")
    assert hashlib.sha256(file.content).hexdigest() == ready["sha256"]
    assert "Synthetic_" in file.headers["content-disposition"]
    (tmp_path / "out.mp4").write_bytes(file.content)
    video = cv2.VideoCapture(str(tmp_path / "out.mp4"))
    frames = 0
    while video.read()[0]:
        frames += 1
    assert 28 <= frames <= 42  # 3 seconds at 10 per second, from the key picture before
