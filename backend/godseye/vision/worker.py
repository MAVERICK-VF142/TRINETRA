"""Finds and follows people and vehicles in live video, and records where each was seen.

One process handles every camera that has detection switched on. It always takes the newest
picture and skips the ones it was too slow for, so overload lowers the rate, never adds delay.
"""

import logging
import os
import threading
import time
import uuid
from collections import deque
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import cv2
import numpy as np
from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from godseye.alerts import service as alerts
from godseye.alerts.engine import Engine, RuleSpec, Subject
from godseye.alerts.models import Rule, RuleKind
from godseye.cameras.models import Camera
from godseye.core.alone import run_alone
from godseye.core.config import get_settings
from godseye.core.db import new_session, utcnow
from godseye.gateways.models import Gateway
from godseye.people import service as people
from godseye.people.models import LiveBoxes, Sighting
from godseye.sites.models import Site
from godseye.streams import tokens
from godseye.streams.models import ServiceHeartbeat
from godseye.vehicles import service as vehicles
from godseye.vision.models import VEHICLES, AppearanceModel, Detector
from godseye.vision.plates import PlateReader, Readings
from godseye.vision.scene import Scene
from godseye.vision.tracker import Track, Tracker, overlap

log = logging.getLogger(__name__)

NAME = "vision-worker"
LOCK_ID = 0x60D5E4F
REFRESH = 3.0  # seconds between checks for changed settings
VIEWS_WANTED, VIEWS_NEEDED = 10, 4
ONGOING_GAP = 5.0  # seconds between notes that an alert's cause still lasts
TAMPERED = {
    "covered": "The picture lost its detail. The camera may be covered or out of focus.",
    "moved": "The picture shows another view than usual. The camera may have been moved.",
}
PLATE_TRIES = 30  # looks for the plate of one vehicle, before it is given up
VIEW_GAP = 0.4  # seconds between looks at the same person, so that the looks differ


@dataclass
class Frame:
    image: np.ndarray
    at: float  # Unix time


class Reader(threading.Thread):
    """Keeps the newest picture of one stream. Reconnects until told to stop."""

    def __init__(self, url: str, fps: float) -> None:
        super().__init__(daemon=True)
        self.url, self.gap = url, 1 / fps
        self._latest: Frame | None = None
        self._lock = threading.Lock()
        self._stopping = threading.Event()
        self.skipped = 0

    def run(self) -> None:
        while not self._stopping.is_set():
            video = cv2.VideoCapture(
                self.url,
                cv2.CAP_FFMPEG,
                [cv2.CAP_PROP_OPEN_TIMEOUT_MSEC, 10000, cv2.CAP_PROP_READ_TIMEOUT_MSEC, 10000],
            )
            due = 0.0
            while not self._stopping.is_set() and video.grab():
                now = time.time()
                if now < due:
                    continue
                ok, image = video.retrieve()
                if ok:
                    due = max(due + self.gap, now)
                    with self._lock:
                        self.skipped += self._latest is not None
                        self._latest = Frame(image, now)
            video.release()
            self._stopping.wait(2)

    def take(self) -> Frame | None:
        with self._lock:
            frame, self._latest = self._latest, None
            return frame

    def stop(self) -> None:
        self._stopping.set()


@dataclass
class Following:
    """What is known about one track."""

    sighting_id: uuid.UUID
    saved_at: float
    vectors: list[np.ndarray] = field(default_factory=list)
    looked_at: float = 0.0
    best_view: float = 0.0
    picture: bytes | None = None
    known: bool = False
    # Only for vehicles.
    readings: Readings = field(default_factory=Readings)
    tries: int = 0
    plate: tuple[str, float] | None = None


def sort_of(track: Track) -> str | None:
    """Car, motorcycle and so on: what most looks said."""
    return VEHICLES.get(max(track.votes, key=track.votes.get)) if track.votes else None


def usable_view(track: Track, boxes: np.ndarray, width: int, height: int) -> bool:
    """A whole, upright person who is not hidden behind someone else."""
    x1, y1, x2, y2 = track.box
    w, h = x2 - x1, y2 - y1
    if h < 64 or track.score < 0.6 or not 1.3 <= h / max(w, 1) <= 4.5:
        return False
    if x1 <= 1 or x2 >= width - 1:
        return False
    others = [b for b in boxes if b is not track.box]
    return not others or float(overlap(track.box[None], np.stack(others)).max()) < 0.15


def alert_picture(image: np.ndarray, boxes: list[np.ndarray]) -> bytes | None:
    """The whole view, with an outline around those the alert is about."""
    scale = min(1.0, 1280 / image.shape[1])
    small = cv2.resize(image, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    for box in boxes:
        x1, y1, x2, y2 = (box * scale).round().astype(int).tolist()
        cv2.rectangle(small, (x1, y1), (x2, y2), (243, 216, 165), 2)
    ok, jpeg = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return jpeg.tobytes() if ok else None


def _when(at: float) -> datetime:
    return datetime.fromtimestamp(at, UTC)


class CameraAnalyser:
    def __init__(
        self,
        camera_id: uuid.UUID,
        reid: bool,
        detect,
        describe,
        kinds: Iterable[str] = ("person",),
        read=None,
        indian: bool = False,
    ) -> None:
        self.camera_id, self.reid = camera_id, reid
        self.detect, self.describe, self.kinds = detect, describe, tuple(kinds)
        self.read = read  # reads number plates, if that is allowed here
        self.indian = indian  # most plates here follow the Indian format
        self.rules: list[RuleSpec] = []
        self.scene = Scene()
        self._start_over()

    def _start_over(self) -> None:
        # Parked vehicles come and go from the detector's view, so they are kept longer.
        self.trackers = {k: Tracker(10.0 if k == "vehicle" else 2.0) for k in self.kinds}
        self.following: dict[tuple[str, int], Following] = {}
        self.engine = Engine()
        self.engine.set_rules(self.rules)
        self.noted: dict[uuid.UUID, float] = {}

    def set_rules(self, rules: list[RuleSpec]) -> None:
        self.rules = rules
        self.engine.set_rules(rules)

    def process(self, db: Session, frame: Frame) -> None:
        try:
            self._process(db, frame)
        except Exception:
            # Nothing of this picture was stored. Forget it too, so that whoever is still
            # there is recorded, and raises an alert, once storing works again.
            self._start_over()
            raise

    def _process(self, db: Session, frame: Frame) -> None:
        height, width = frame.image.shape[:2]
        found = self.detect(frame.image, self.kinds) if self.kinds else {}
        live, subjects, boxes_of, plates = [], [], {}, {}
        for kind, tracker in self.trackers.items():
            seen, ended = tracker.update(found[kind], frame.at)
            boxes = [t.box for t in seen]
            for track in seen:
                state = self.following.get((kind, track.id))
                if state is None:
                    state = self._begin(db, kind, track, frame.at)
                if self.reid and kind == "person":
                    self._look(db, track, state, frame, boxes)
                if self.read and kind == "vehicle" and self._read(track, state, frame):
                    self._save(db, state, track, track.seen)
                    plates[state.sighting_id] = state.plate[0]
                if frame.at - state.saved_at >= 2:
                    self._save(db, state, track, track.seen)
                x1, y1, x2, y2 = (track.box / (width, height, width, height)).round(4).tolist()
                sighting = str(state.sighting_id)
                shown = {"box": [x1, y1, x2, y2], "sighting_id": sighting, "kind": kind}
                live.append(shown | ({"vehicle": sort_of(track)} if kind == "vehicle" else {}))
                subjects.append(Subject(state.sighting_id, kind, ((x1 + x2) / 2, y2)))
                boxes_of[state.sighting_id] = track.box
            for track in ended:
                self._finish(db, kind, track)
        raised = self._check_rules(db, frame, subjects, boxes_of, plates)
        row = {"at": _when(frame.at), "boxes": live}
        statement = insert(LiveBoxes).values(camera_id=self.camera_id, **row)
        db.execute(statement.on_conflict_do_update(index_elements=["camera_id"], set_=row))
        if not raised:
            # Waiting for a hard disk after every picture halves how many can be examined. If the
            # power fails, the last second of sightings may be lost. Alerts do wait for the disk.
            db.execute(text("SET LOCAL synchronous_commit = off"))
        db.commit()

    def _check_rules(
        self,
        db: Session,
        frame: Frame,
        subjects: list[Subject],
        boxes: dict[uuid.UUID, np.ndarray],
        plates: dict[uuid.UUID, str],
    ) -> bool:
        """Whether any rule applied just now."""
        spoiled = None
        if any(r.kind == RuleKind.TAMPER for r in self.rules):
            spoiled = self.scene.update(frame.image, frame.at)
        fired, ongoing = self.engine.update(subjects, frame.at, bool(spoiled), plates)
        # Each number plate gets an alert of its own.
        hits = [
            (hit, group)
            for hit in fired
            for group in (
                [(s,) for s in hit.subjects] if hit.kind == RuleKind.PLATE else [hit.subjects]
            )
        ]
        for hit, group in hits:
            ids = [s.sighting_id for s in group]
            detail = None if ids else TAMPERED.get(spoiled)
            if hit.kind == RuleKind.PLATE:
                detail = f"Number plate {plates[ids[0]]}"
            alert = alerts.raise_alert(
                db,
                hit.rule_id,
                _when(frame.at),
                ids,
                lambda ids=ids: alert_picture(frame.image, [boxes[i] for i in ids]),
                detail,
            )
            if alert:
                log.info("rule applied", extra={"alert_id": str(alert.id), "times": alert.times})
        for rule_id in ongoing:
            if frame.at - self.noted.get(rule_id, 0) >= ONGOING_GAP:
                alerts.still_applies(db, rule_id, _when(frame.at))
                self.noted[rule_id] = frame.at
        return bool(fired)

    def close(self, db: Session) -> None:
        for kind, tracker in self.trackers.items():
            for track in tracker.tracks:
                if (kind, track.id) in self.following:
                    self._finish(db, kind, track)
        db.query(LiveBoxes).filter_by(camera_id=self.camera_id).delete()
        db.commit()

    def _begin(self, db: Session, kind: str, track: Track, at: float) -> Following:
        sighting = Sighting(
            id=uuid.uuid4(),
            camera_id=self.camera_id,
            kind=kind,
            vehicle=sort_of(track) if kind == "vehicle" else None,
            started_at=_when(track.started),
            ended_at=_when(track.seen),
        )
        db.add(sighting)
        db.flush()
        state = self.following[kind, track.id] = Following(sighting.id, at)
        return state

    def _look(
        self, db: Session, track: Track, state: Following, frame: Frame, boxes: list[np.ndarray]
    ) -> None:
        if len(state.vectors) >= VIEWS_WANTED or frame.at - state.looked_at < VIEW_GAP:
            return
        height, width = frame.image.shape[:2]
        if not usable_view(track, boxes, width, height):
            return
        x1, y1, x2, y2 = track.box.round().astype(int)
        crop = frame.image[max(y1, 0) : y2, max(x1, 0) : x2]
        state.vectors.append(self.describe(crop))
        state.looked_at = frame.at
        if (quality := track.score * (y2 - y1)) > state.best_view:
            scale = min(1.0, 256 / crop.shape[0])
            small = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            ok, jpeg = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if ok:
                state.best_view, state.picture = quality, jpeg.tobytes()
        if not state.known and len(state.vectors) >= VIEWS_NEEDED:
            self._identify(db, state, track.seen)

    def _identify(self, db: Session, state: Following, seen: float) -> None:
        sighting = db.get(Sighting, state.sighting_id)
        if sighting is None:
            return
        if not sighting.camera.site.reid_enabled:
            return  # switched off a moment ago, and everyone was just forgotten
        sighting.ended_at, sighting.picture = _when(seen), state.picture
        db.flush()
        person = people.identify(db, sighting, self._appearance(state))
        state.known = True
        log.info(
            "person identified",
            extra={"person": person.number, "score": sighting.match_score or 0.0},
        )

    @staticmethod
    def _appearance(state: Following) -> np.ndarray:
        mean = np.mean(state.vectors, axis=0)
        return mean / np.linalg.norm(mean)

    def _read(self, track: Track, state: Following, frame: Frame) -> bool:
        """Try to read the number plate. True once, when it has become clear."""
        if state.plate or state.tries >= PLATE_TRIES or frame.at - state.looked_at < VIEW_GAP:
            return False
        height, width = frame.image.shape[:2]
        x1, y1, x2, y2 = track.box
        # A little more than the outline: plates sit at its edge.
        dx, dy = (x2 - x1) * 0.05, (y2 - y1) * 0.05
        x1, y1 = max(int(x1 - dx), 0), max(int(y1 - dy), 0)
        crop = frame.image[y1 : min(int(y2 + dy), height), x1 : min(int(x2 + dx), width)]
        if min(crop.shape[:2]) < 60:
            return False
        state.looked_at = frame.at
        state.tries += 1
        found = self.read(crop)
        if found is None or (self.indian and vehicles.incomplete(found[0])):
            return False
        state.readings.add(*found)
        state.plate = state.readings.best
        if state.plate:
            scale = min(1.0, 480 / max(crop.shape[:2]))
            small = cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
            ok, jpeg = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 85])
            state.picture = jpeg.tobytes() if ok else None
        return state.plate is not None

    def _save(self, db: Session, state: Following, track: Track, seen: float) -> None:
        values = {"ended_at": _when(seen)}
        if track.votes:
            values["vehicle"] = sort_of(track)
        if state.plate and not state.known:
            state.known = True  # once is enough, and must not undo a later erasure
            plate, score = state.plate
            values |= {"plate": plate, "plate_score": score, "picture": state.picture}
        if state.known and state.vectors:
            values |= {
                "vector": people.pack(self._appearance(state)),
                "picture": state.picture,
            }
        # Matches no row if the sighting was erased meanwhile, which is what we want.
        db.execute(update(Sighting).where(Sighting.id == state.sighting_id).values(**values))
        state.saved_at = seen

    def _finish(self, db: Session, kind: str, track: Track) -> None:
        state = self.following.pop((kind, track.id))
        if self.reid and not state.known and len(state.vectors) >= 2:
            self._identify(db, state, track.seen)
        self._save(db, state, track, track.seen)


class Worker:
    def __init__(self, detect, describe, read=None) -> None:
        self.read = read
        self.detect, self.describe = detect, describe
        self.cameras: dict[uuid.UUID, tuple[Reader, CameraAnalyser]] = {}
        # Cameras are looked at side by side: most of the time goes to waiting for the graphics
        # card and the database. On the processor the networks use every core by themselves.
        cores = os.cpu_count() or 2
        side_by_side = 2 if get_settings().vision_device == "cpu" else max(2, min(cores // 2, 6))
        self.pool = ThreadPoolExecutor(side_by_side, thread_name_prefix="camera")
        self.times: deque[float] = deque(maxlen=200)
        self.analysed = 0
        self._refreshed = self._pruned = float("-inf")
        self._reported = time.monotonic()

    def step(self) -> bool:
        """Do what is due. Returns whether there was a picture to look at."""
        now = time.monotonic()
        if now - self._refreshed >= REFRESH:
            with new_session() as db:
                self._refresh(db)
                if now - self._pruned >= 600:
                    people.forget_expired(db)
                    vehicles.forget_expired(db)
                    self._pruned = now
                self._report(db, now)
                db.commit()
            self._refreshed = now
        due = [(a, f) for r, a in self.cameras.values() if (f := r.take()) is not None]
        # All are finished before anything else happens, so a camera is never looked at twice at
        # once, and settings do not change under one.
        looks = [self.pool.submit(self._look_at, analyser, frame) for analyser, frame in due]
        wait(looks)
        for look in looks:
            if (error := look.exception()) is not None:
                raise error
            self.times.append(look.result())
            self.analysed += 1
        return bool(due)

    @staticmethod
    def _look_at(analyser: CameraAnalyser, frame: Frame) -> float:
        started = time.perf_counter()
        with new_session() as db:
            analyser.process(db, frame)
        return time.perf_counter() - started

    def _refresh(self, db: Session) -> None:
        s = get_settings()
        guarded = select(Rule.camera_id).where(Rule.enabled, Rule.kind == RuleKind.TAMPER)
        wanted = {
            camera.id: (
                camera.media_path,
                camera.site.reid_enabled,
                camera.site.plates_enabled and self.read is not None,
                camera.site.timezone in vehicles.INDIAN_ZONES,
                (("person",) if camera.detect_people else ())
                + (("vehicle",) if camera.detect_vehicles else ()),
            )
            for camera in db.scalars(
                select(Camera)
                .join(Site)
                .where(
                    Camera.enabled,
                    Camera.retired_at.is_(None),
                    Camera.detect_people | Camera.detect_vehicles | Camera.id.in_(guarded),
                    Camera.site_id.not_in(select(Gateway.site_id)),
                )
            )
        }
        known = select(Site.id).where(Site.reid_enabled)
        people.galleries.keep_only(set(db.scalars(known)))
        for camera_id, (reader, analyser) in list(self.cameras.items()):
            if camera_id not in wanted or wanted[camera_id][1:] != (
                analyser.reid,
                analyser.read is not None,
                analyser.indian,
                analyser.kinds,
            ):
                reader.stop()
                analyser.close(db)
                del self.cameras[camera_id]
        for camera_id, (path, reid, plates, indian, kinds) in wanted.items():
            if camera_id in self.cameras:
                continue
            address = s.media_rtsp_url.removeprefix("rtsp://")
            url = f"rtsp://vision:{tokens.analysis_password(path)}@{address}/{path}"
            reader = Reader(url, s.vision_fps)
            reader.start()
            self.cameras[camera_id] = (
                reader,
                CameraAnalyser(
                    camera_id,
                    reid,
                    self.detect,
                    self.describe,
                    kinds,
                    self.read if plates else None,
                    indian,
                ),
            )
        self._refresh_rules(db)

    def _refresh_rules(self, db: Session) -> None:
        rules: dict[uuid.UUID, list[RuleSpec]] = {c: [] for c in self.cameras}
        query = (
            select(Rule, Site.timezone)
            .join(Camera, Camera.id == Rule.camera_id)
            .join(Site, Site.id == Camera.site_id)
            .where(Rule.enabled, Rule.kind != RuleKind.CAMERA_DOWN, Rule.camera_id.in_(rules))
        )
        for rule, timezone in db.execute(query):
            rules[rule.camera_id].append(RuleSpec.of(rule, timezone))
        for camera_id, (_, analyser) in self.cameras.items():
            analyser.set_rules(rules[camera_id])

    def _report(self, db: Session, now: float) -> None:
        elapsed, self._reported = now - self._reported, now
        skipped = 0
        for reader, _ in self.cameras.values():
            skipped, reader.skipped = skipped + reader.skipped, 0
        detail = {
            "device": get_settings().vision_device,
            "cameras": len(self.cameras),
            "pictures_per_second": round(self.analysed / max(elapsed, 1e-3), 1),
            "skipped_per_second": round(skipped / max(elapsed, 1e-3), 1),
            "median_ms": round(float(np.median(self.times)) * 1000, 1) if self.times else None,
        }
        self.analysed = 0
        db.merge(ServiceHeartbeat(name=NAME, seen_at=utcnow(), detail=detail))

    def stop(self) -> None:
        """Without the database: only let go of the streams."""
        for reader, _ in self.cameras.values():
            reader.stop()
        self.cameras.clear()
        self.pool.shutdown(wait=False)

    def close(self) -> None:
        with new_session() as db:
            for reader, analyser in self.cameras.values():
                reader.stop()
                analyser.close(db)
        self.cameras.clear()
        self.pool.shutdown()


def load_models() -> tuple[Detector, AppearanceModel, PlateReader | None]:
    s = get_settings()
    folder = Path(s.models_dir)
    plates = folder / "plate_finder.onnx", folder / "plate_reader.onnx"
    if not all(p.exists() for p in plates):
        log.warning("number plates cannot be read: get the models with scripts/fetch_models.py")
        plates = None
    return (
        Detector(folder / f"{s.detector_model}.onnx", s.vision_device),
        AppearanceModel(folder / "youtureid.onnx", s.vision_device),
        PlateReader(*plates, s.vision_device) if plates else None,
    )


def run() -> None:
    from godseye.core import logging as app_logging

    app_logging.configure(get_settings().log_level)
    os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
    detect, describe, read = load_models()

    def begin():
        worker = Worker(detect, describe, read)

        def work() -> None:
            try:
                busy = worker.step()
            except Exception:
                log.exception("vision pass failed")
                time.sleep(1)
                return
            if not busy:
                time.sleep(0.01)

        return work, worker.stop

    run_alone(NAME, LOCK_ID, begin)
