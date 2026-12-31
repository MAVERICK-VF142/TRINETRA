"""Looks after recorded footage: lists it, deletes it on time, and prepares exports.

The media server writes the files. This process runs on the same machine."""

import hashlib
import logging
import shlex
import shutil
import subprocess
import time
import uuid
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, joinedload

from godseye.alerts.models import Alert
from godseye.cameras.models import Camera, RecordMode
from godseye.core.alone import run_alone
from godseye.core.config import get_settings
from godseye.core.db import new_session, utcnow
from godseye.footage import fetch, files
from godseye.footage.models import Export, ExportState, Footage, Gone
from godseye.people.review import Reviewer
from godseye.sites.models import Site
from godseye.streams.models import ServiceHeartbeat

log = logging.getLogger(__name__)

NAME = "recorder"
LOCK_ID = 0x60D5E50
INTERVAL = 5.0
BATCH = 500
# With recording around alerts only: how much before and after to keep, and how long to wait
# before deciding that nothing happened.
BEFORE, AFTER = timedelta(seconds=30), timedelta(seconds=60)
DECIDE_AFTER = timedelta(minutes=5)
ABANDONED = timedelta(minutes=5)  # an unfinished file that has not grown for this long
PROOF_KEPT = timedelta(days=90)
EXPORT_KEPT = timedelta(days=7)
BORROWED_KEPT = timedelta(hours=6)
EXPORT_WAITS = timedelta(days=1)  # for a site that is not connected
EXPORT_TIMEOUT = 600


class Recorder:
    def __init__(self) -> None:
        # Names of finished files already listed, so that they are not read again.
        self._known: dict[uuid.UUID, set[str]] = {}
        self.failed_deletes = 0

    def step(self, db: Session, now: datetime | None = None) -> None:
        now = now or utcnow()
        if not get_settings().recordings_dir:
            db.merge(ServiceHeartbeat(name=NAME, seen_at=utcnow(), detail={"configured": False}))
            db.commit()
            return
        root = Path(get_settings().recordings_dir)
        root.mkdir(parents=True, exist_ok=True)
        self.failed_deletes = 0
        self.scan(db, now)
        prepare_exports(db)
        self.decide(db, now)
        self.expire(db, now)
        self.make_space(db, now)
        sweep_exports(db, now)
        sweep_borrowed(db, now)
        db.execute(delete(Footage).where(Footage.deleted_at < now - PROOF_KEPT))
        disk = shutil.disk_usage(root)
        detail = {
            "configured": True,
            "free_gb": round(disk.free / 1e9, 1),
            "total_gb": round(disk.total / 1e9, 1),
            "low_space": disk.free < get_settings().recordings_min_free_gb * 1e9,
            "failed_deletes": self.failed_deletes,
        }
        db.merge(ServiceHeartbeat(name=NAME, seen_at=utcnow(), detail=detail))
        db.commit()

    def scan(self, db: Session, now: datetime) -> None:
        for camera in db.scalars(select(Camera)).all():
            folder = files.camera_folder(camera.media_path)
            if not folder.is_dir():
                continue
            names = {e.name for e in folder.iterdir() if files.started(e.name)}
            if camera.id not in self._known:
                listed = select(Footage.file).where(
                    Footage.camera_id == camera.id,
                    Footage.deleted_at.is_(None),
                    Footage.writing.is_(False),
                    ~Footage.at_site,
                )
                self._known[camera.id] = set(db.scalars(listed))
            known = self._known[camera.id]
            for name in sorted(names - known):
                self._list(db, camera, folder / name, now)
            # An empty folder more likely means a disk that is not connected than that
            # someone deleted everything by hand.
            if names and (missing := known - names):
                rows = select(Footage).where(
                    Footage.camera_id == camera.id,
                    Footage.file.in_(missing),
                    Footage.deleted_at.is_(None),
                )
                for row in db.scalars(rows).all():
                    row.deleted_at, row.deleted_because = now, Gone.MISSING
                known -= missing
            db.commit()

    def _list(self, db: Session, camera: Camera, path: Path, now: datetime) -> None:
        try:
            found = files.read(path)
        except OSError:
            return  # the media server may just have deleted it
        if found is None:
            return
        finished = found.finished or found.ended_at < now - ABANDONED
        query = select(Footage).where(Footage.camera_id == camera.id, Footage.file == path.name)
        row = db.scalar(query)
        if row is None:
            row = Footage(
                camera_id=camera.id,
                file=path.name,
                started_at=found.started_at,
                undecided=camera.record_mode == RecordMode.ALERTS,
            )
            db.add(row)
        # Back again after its disk was away, or after a deletion that was interrupted.
        row.deleted_at = row.deleted_because = None
        row.ended_at, row.header, row.size = found.ended_at, found.header, found.size
        row.writing = not finished
        if finished:
            self._known[camera.id].add(path.name)

    def remove(self, db: Session, rows: Iterable[Footage], why: Gone, now: datetime) -> int:
        """Delete the files, and note it only for those that are really gone."""
        done = 0
        for row in rows:
            path = files.camera_folder(row.camera.media_path) / row.file
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                self.failed_deletes += 1
                log.error("footage not deleted", extra={"reason": type(exc).__name__})
                continue
            row.deleted_at, row.deleted_because, row.writing = now, why, False
            self._known.get(row.camera_id, set()).discard(row.file)
            done += 1
        db.commit()
        if done:
            log.info("footage deleted", extra={"files": done, "reason": why})
        return done

    @staticmethod
    def _present():
        return (
            select(Footage)
            .where(Footage.deleted_at.is_(None), Footage.writing.is_(False), ~Footage.at_site)
            .options(joinedload(Footage.camera))
            .order_by(Footage.ended_at)
            .limit(BATCH)
        )

    def decide(self, db: Session, now: datetime) -> None:
        """Keep footage around alerts and delete the rest, on cameras set to that."""
        waiting = self._present().where(Footage.undecided, Footage.ended_at < now - DECIDE_AFTER)
        while rows := db.scalars(waiting).all():
            nothing = []
            for row in rows:
                alert = select(Alert.id).where(
                    Alert.camera_id == row.camera_id,
                    Alert.first_at <= row.ended_at + BEFORE,
                    Alert.last_at >= row.started_at - AFTER,
                )
                if db.scalar(alert.limit(1)):
                    row.undecided = False
                else:
                    nothing.append(row)
            db.flush()
            if nothing and not self.remove(db, nothing, Gone.NO_ALERT, now):
                break
            db.commit()

    def expire(self, db: Session, now: datetime) -> None:
        for site_id, days in db.execute(select(Site.id, Site.footage_keep_days)).all():
            old = (
                self._present()
                .join(Camera, Camera.id == Footage.camera_id)
                .where(Camera.site_id == site_id, Footage.ended_at < now - timedelta(days=days))
            )
            while rows := db.scalars(old).all():
                if not self.remove(db, rows, Gone.EXPIRED, now):
                    break

    def make_space(self, db: Session, now: datetime) -> None:
        """A full disk would stop recording everywhere, so the oldest footage goes first."""
        root = get_settings().recordings_dir
        least = get_settings().recordings_min_free_gb * 1e9
        while (short := least - shutil.disk_usage(root).free) > 0:
            chosen = []
            for row in db.scalars(self._present()).all():
                chosen.append(row)
                short -= row.size
                if short <= 0:
                    break
            if not chosen or not self.remove(db, chosen, Gone.SPACE, now):
                log.error("the disk is nearly full and there is no footage left to delete")
                return


def _run_ffmpeg(rows: list[Footage], export: Export, target: Path) -> None:
    listing = target.with_suffix(".txt")
    quoted = [str(fetch.place(r).resolve()).replace("'", "'\\''") for r in rows]
    listing.write_text("".join(f"file '{q}'\n" for q in quoted))
    skip = max((export.starts_at - rows[0].started_at).total_seconds(), 0)
    # Counted without gaps in the recording, which the joined file does not have either.
    length = sum(
        (min(r.ended_at, export.ends_at) - max(r.started_at, export.starts_at)).total_seconds()
        for r in rows
    )
    command = [
        *shlex.split(get_settings().ffmpeg_command),
        *"-nostdin -loglevel error -y -f concat -safe 0".split(),
        *("-ss", f"{skip:.3f}", "-i", str(listing), "-t", f"{length:.3f}"),
        # Copied as recorded, never re-encoded. It starts at the nearest key picture before.
        *"-map 0 -c copy -movflags +faststart".split(),
        *("-metadata", f"creation_time={export.starts_at.isoformat()}", str(target)),
    ]
    try:
        subprocess.run(command, check=True, capture_output=True, timeout=EXPORT_TIMEOUT)  # noqa: S603
    finally:
        listing.unlink(missing_ok=True)


def prepare_exports(db: Session) -> None:
    waiting = select(Export).where(Export.state == ExportState.WAITING).order_by(Export.created_at)
    for export in db.scalars(waiting.limit(3)).all():
        rows = db.scalars(
            select(Footage)
            .where(
                Footage.camera_id == export.camera_id,
                Footage.deleted_at.is_(None),
                Footage.started_at < export.ends_at,
                Footage.ended_at > export.starts_at,
            )
            .order_by(Footage.started_at)
        ).all()
        if rows and rows[-1].writing and rows[-1].ended_at < export.ends_at:
            if export.ends_at > utcnow() - timedelta(minutes=2):
                continue  # the end is still being recorded
        if not fetch.gather(db, rows) and export.created_at > utcnow() - EXPORT_WAITS:
            continue
        folder = files.export_folder()
        folder.mkdir(parents=True, exist_ok=True)
        target, partial = folder / f"{export.id}.mp4", folder / f"{export.id}.part.mp4"
        try:
            if not rows:
                raise ValueError("There is no footage for this time")
            _run_ffmpeg(list(rows), export, partial)
            with partial.open("rb") as f:
                export.sha256 = hashlib.file_digest(f, "sha256").hexdigest()
            export.size = partial.stat().st_size
            partial.rename(target)
            export.state = ExportState.READY
            if any(
                b.started_at - a.ended_at > timedelta(seconds=2)
                for a, b in zip(rows, rows[1:], strict=False)
            ):
                export.detail = "Parts of this time were not recorded, so the file has jumps"
        except ValueError as exc:
            export.state, export.detail = ExportState.FAILED, str(exc)
        except (OSError, subprocess.SubprocessError) as exc:
            log.error("export failed", extra={"reason": type(exc).__name__})
            export.state = ExportState.FAILED
            export.detail = "The footage could not be joined into one file"
            partial.unlink(missing_ok=True)
        db.commit()


def sweep_exports(db: Session, now: datetime) -> None:
    db.execute(
        delete(Export).where(Export.incident_id.is_(None), Export.created_at < now - EXPORT_KEPT)
    )
    db.commit()
    folder = files.export_folder()
    if not folder.is_dir():
        return
    wanted = {f"{i}.mp4" for i in db.scalars(select(Export.id))}
    for entry in folder.iterdir():
        if entry.name not in wanted:
            entry.unlink(missing_ok=True)


def sweep_borrowed(db: Session, now: datetime) -> None:
    folder = files.borrowed_folder()
    if not folder.is_dir():
        return
    kept = {str(i) for i in db.scalars(select(Footage.id).where(Footage.deleted_at.is_(None)))}
    for entry in folder.iterdir():
        age = now.timestamp() - entry.stat().st_mtime
        if entry.name.split(".")[0] not in kept or age > BORROWED_KEPT.total_seconds():
            entry.unlink(missing_ok=True)


def run() -> None:
    from godseye.core import logging as app_logging

    app_logging.configure(get_settings().log_level)

    def begin():
        recorder, reviewer = Recorder(), Reviewer()

        def work() -> None:
            nonlocal recorder
            try:
                with new_session() as db:
                    recorder.step(db)
            except Exception:
                log.exception("recorder pass failed")
                recorder = Recorder()  # what it remembered may not have been stored
            # Not a matter of recording, but this process has time, and the one that watches the
            # cameras has not.
            try:
                with new_session() as db:
                    reviewer.step(db)
            except Exception:
                log.exception("second look failed")
            time.sleep(INTERVAL)

        return work, lambda: None

    run_alone(NAME, LOCK_ID, begin)
