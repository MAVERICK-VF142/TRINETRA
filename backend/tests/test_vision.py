import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

import numpy as np
import pytest

pytest.importorskip("cv2", reason="needs the 'vision' extra")

from test_media import rig, until  # noqa: E402, F401
from test_people import look, site  # noqa: E402, F401

from godseye.alerts.models import Alert  # noqa: E402
from godseye.cameras.models import Camera  # noqa: E402
from godseye.core.db import new_session, utcnow  # noqa: E402
from godseye.people import service as people  # noqa: E402
from godseye.people.models import LiveBoxes, Person, Sighting  # noqa: E402
from godseye.streams.models import ServiceHeartbeat  # noqa: E402
from godseye.vision.tracker import Tracker  # noqa: E402
from godseye.vision.worker import NAME, CameraAnalyser, Frame, Worker  # noqa: E402


def row(x, y=50, score=0.9, w=40, h=120):
    return [x, y, x + w, y + h, score]


def rows(*items):
    return np.array(items, np.float32).reshape(-1, 5)


def test_track_survives_a_gap_and_ends_after_it():
    tracker, ids = Tracker(keep_lost=1.0), set()
    for i in range(20):
        hidden = 8 <= i < 11
        seen, ended = tracker.update(rows() if hidden else rows(row(10 + i * 8)), i / 5)
        ids |= {t.id for t in seen}
        assert not ended
    assert ids == {1}
    _, ended = tracker.update(rows(), 20 / 5 + 1.5)
    assert [t.id for t in ended] == [1] and not tracker.tracks


def test_people_who_cross_keep_their_numbers():
    tracker, where = Tracker(), {}
    for i in range(30):
        # One walks right, the other left on a slightly different line.
        seen, _ = tracker.update(rows(row(10 + i * 10, 40), row(310 - i * 10, 90)), i / 10)
        for t in seen:
            where.setdefault(t.id, []).append(t.box[0])
    assert len(where) == 2
    first, second = where.values()
    assert first[-1] - first[0] > 200 and second[0] - second[-1] > 200


def test_doubtful_detections_continue_tracks_but_never_start_them():
    tracker = Tracker()
    for i in range(5):
        seen, _ = tracker.update(rows(row(10), row(200, score=0.3)), i / 5)
    assert len(tracker.tracks) == 1
    seen, _ = tracker.update(rows(row(10, score=0.2)), 1.0)
    assert [t.id for t in seen] == [1]


def test_one_off_detections_are_not_reported():
    tracker = Tracker()
    seen, _ = tracker.update(rows(row(10)), 0.0)
    assert not seen
    seen, ended = tracker.update(rows(), 0.2)
    assert not seen and not ended and not tracker.tracks


@pytest.mark.media
def test_worker_records_people_from_a_live_stream(rig, monkeypatch):  # noqa: F811
    """Everything but the neural networks is real: stream, access check, tracking, storage."""
    from godseye.core.config import get_settings

    monkeypatch.setenv("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
    monkeypatch.setattr(
        get_settings(), "media_rtsp_url", f"rtsp://{rig.media_env['MTX_RTSPADDRESS']}"
    )
    db = rig.world.db
    rig.world.site.reid_enabled = True
    db.commit()
    rig.start_camera()
    camera = rig.add_camera()
    until(lambda: rig.state(camera) == "online")

    shapes = set()

    def detect(image, kinds):
        shapes.add(image.shape)
        return {"person": rows(row(100)), "vehicle": rows(row(200))}

    worker = Worker(detect, lambda crop: np.eye(1, 768, dtype=np.float32)[0])

    def pump(done, seconds=20):
        def check():
            worker.step()
            db.expire_all()
            db.rollback()
            return done()

        return until(check, seconds, 0.02)

    # Detection is off, so the worker must neither look nor be let in.
    pump(lambda: db.get(ServiceHeartbeat, NAME))
    assert not worker.cameras
    rig.admin.patch(f"/api/v1/cameras/{camera}", json={"detect_people": True})
    pump(lambda: db.query(Person).count() == 1)
    assert shapes == {(240, 320, 3)}
    sighting = db.query(Sighting).one()  # nobody asked for vehicles
    assert sighting.person_id and sighting.picture[:2] == b"\xff\xd8"
    live = rig.admin.get(f"/api/v1/cameras/{camera}/detections").json()
    assert live["boxes"][0]["person"]["number"] == 1
    assert live["boxes"][0]["box"][0] == pytest.approx(100 / 320, abs=0.01)

    # A rule made while the worker runs takes effect, and its alert shows who and where.
    rule = {"name": "Yard at night", "kind": "enter", "severity": "high"}
    rig.admin.post(f"/api/v1/cameras/{camera}/rules", json=rule).raise_for_status()
    pump(lambda: db.query(Alert).count() == 1)
    [alert] = rig.admin.get("/api/v1/alerts").json()
    detail = rig.admin.get(f"/api/v1/alerts/{alert['id']}").json()
    assert detail["persons"][0]["number"] == 1 and detail["times"] == 1
    picture = rig.admin.get(f"/api/v1/alerts/{alert['id']}/picture").content
    assert picture[:2] == b"\xff\xd8"

    both = {"detect_vehicles": True}
    rig.admin.patch(f"/api/v1/cameras/{camera}", json=both).raise_for_status()
    pump(lambda: db.query(Sighting).filter_by(kind="vehicle").count() == 1)
    vehicle = db.query(Sighting).filter_by(kind="vehicle").one()
    assert vehicle.person_id is None and vehicle.picture is None

    off = {"detect_people": False, "detect_vehicles": False}
    rig.admin.patch(f"/api/v1/cameras/{camera}", json=off)
    pump(lambda: not worker.cameras)
    assert db.get(LiveBoxes, uuid.UUID(camera)) is None
    time.sleep(0.1)
    worker.close()


def test_a_picture_that_could_not_be_stored_is_not_forgotten(world, monkeypatch):
    """The database fails just as the alert is raised; the alert comes once it works again."""
    from godseye.alerts import service
    from godseye.alerts.engine import RuleSpec
    from godseye.alerts.models import Rule

    db = world.db
    camera = Camera(site=world.site, name="Gate", source_type="file", source_ref="a.mp4")
    rule = Rule(camera=camera, name="Gate", kind="enter", severity="low", days=list(range(7)))
    db.add_all([camera, rule])
    db.commit()
    found = {"person": rows(row(100))}
    analyser = CameraAnalyser(camera.id, False, lambda image, kinds: found, None)
    analyser.set_rules([RuleSpec.of(rule, "UTC")])
    start = time.time()

    def look(i):
        analyser.process(db, Frame(np.zeros((240, 320, 3), np.uint8), start + i / 5))

    def broken(*args):
        raise RuntimeError("database went away")

    for i in range(3):
        look(i)
    with monkeypatch.context() as m:
        m.setattr(service, "raise_alert", broken)
        with pytest.raises(RuntimeError):
            look(3)
    db.rollback()
    for i in range(4, 9):
        look(i)
    assert db.query(Alert).one().times == 1


def test_only_alerts_wait_for_the_disk(world, monkeypatch):
    from sqlalchemy import text

    from godseye.alerts.engine import RuleSpec
    from godseye.alerts.models import Rule

    db = world.db
    camera = Camera(site=world.site, name="Gate", source_type="file", source_ref="a.mp4")
    rule = Rule(camera=camera, name="Gate", kind="enter", severity="low", days=list(range(7)))
    db.add_all([camera, rule])
    db.commit()
    analyser = CameraAnalyser(
        camera.id, False, lambda image, kinds: {"person": rows(row(100))}, None
    )
    analyser.set_rules([RuleSpec.of(rule, "UTC")])
    start, commit, waited, alerts = time.time(), db.commit, [], []

    def watched():
        waited.append(db.scalar(text("SHOW synchronous_commit")) == "on")
        alerts.append(db.query(Alert).count())
        commit()

    monkeypatch.setattr(db, "commit", watched)
    for i in range(6):
        analyser.process(db, Frame(np.zeros((240, 320, 3), np.uint8), start + i / 5))
    first = alerts.index(1)
    assert waited == [i == first for i in range(6)]
    assert db.scalar(text("SHOW synchronous_commit")) == "on"  # not for the whole connection


def test_a_covered_camera_raises_an_alert_without_any_detection(world):
    """The camera looks for nobody, so the detector must not even be asked."""
    from test_scene import view

    from godseye.alerts.models import Alert, Rule

    camera = Camera(site=world.site, name="Gate", source_type="file", source_ref="a.mp4")
    rule = Rule(camera=camera, name="Hands off", kind="tamper", severity="high", seconds=10)
    rule.days, rule.people = list(range(7)), False
    world.db.add_all([camera, rule])
    world.db.commit()
    worker = Worker(None, None)
    with mock.patch("godseye.vision.worker.Reader"):
        worker._refresh(world.db)
    [(_, analyser)] = worker.cameras.values()
    assert analyser.kinds == ()

    start = time.time() - 100
    for i in range(80):
        image = view(1000 + i)
        analyser.process(world.db, Frame(image if i < 40 else image // 20, start + i))
    [alert] = world.db.query(Alert).all()
    assert (alert.kind, alert.times) == ("tamper", 1)
    assert "covered" in alert.detail and alert.picture


def cameras_with(*analysers):
    """A worker whose cameras each have one picture waiting."""
    worker = Worker(None, None)
    worker._refreshed = time.monotonic()  # settings are not looked up again
    picture = Frame(np.zeros((100, 100, 3), np.uint8), time.time())
    for analyser in analysers:
        reader = mock.Mock()
        reader.take.side_effect = [picture, None]
        worker.cameras[uuid.uuid4()] = reader, analyser
    return worker


def test_cameras_are_looked_at_side_by_side(world):
    both = threading.Barrier(2, timeout=10)
    analyser = mock.Mock()
    analyser.process.side_effect = lambda db, frame: both.wait()  # fails if one waits for the other
    worker = cameras_with(analyser, analyser)
    assert worker.step() is True and worker.analysed == 2
    assert worker.step() is False


def test_one_broken_camera_does_not_keep_the_others_from_being_seen(world):
    broken, fine = mock.Mock(), mock.Mock()
    broken.process.side_effect = RuntimeError("no such picture")
    with pytest.raises(RuntimeError, match="no such picture"):
        cameras_with(broken, fine).step()
    fine.process.assert_called_once()


def test_two_cameras_that_see_a_new_person_at_once_agree(site):  # noqa: F811
    """Both write their own sighting first and then need the site, as in real work."""
    ready = threading.Barrier(2, timeout=10)

    def one(camera_id, noise):
        with new_session() as db:
            sighting = Sighting(
                id=uuid.uuid4(), camera_id=camera_id, started_at=utcnow(), ended_at=utcnow()
            )
            db.add(sighting)
            db.flush()
            ready.wait()
            number = people.identify(db, sighting, look(1, noise)).number
            db.commit()
            return number

    with ThreadPoolExecutor(2) as pool:
        for _ in range(5):
            cameras = (site.gate.id, 0.1), (site.yard.id, 0.2)
            assert list(pool.map(lambda c: one(*c), cameras)) == [1, 1]
