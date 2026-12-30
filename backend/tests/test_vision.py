import time
import uuid

import numpy as np
import pytest

pytest.importorskip("cv2", reason="needs the 'vision' extra")

from test_media import rig, until  # noqa: E402, F401

from godseye.people.models import LiveBoxes, Person, Sighting  # noqa: E402
from godseye.streams.models import ServiceHeartbeat  # noqa: E402
from godseye.vision.tracker import Tracker  # noqa: E402
from godseye.vision.worker import NAME, Worker  # noqa: E402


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

    def detect(image):
        shapes.add(image.shape)
        return rows(row(100))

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
    sighting = db.query(Sighting).one()
    assert sighting.person_id and sighting.picture[:2] == b"\xff\xd8"
    live = rig.admin.get(f"/api/v1/cameras/{camera}/detections").json()
    assert live["boxes"][0]["person"]["number"] == 1
    assert live["boxes"][0]["box"][0] == pytest.approx(100 / 320, abs=0.01)

    rig.admin.patch(f"/api/v1/cameras/{camera}", json={"detect_people": False})
    pump(lambda: not worker.cameras)
    assert db.get(LiveBoxes, uuid.UUID(camera)) is None
    time.sleep(0.1)
    worker.close()
