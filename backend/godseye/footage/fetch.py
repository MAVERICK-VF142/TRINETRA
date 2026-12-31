"""Finds the file of a piece of footage, and gets it from another site when it is there."""

import time
from collections.abc import Iterable
from pathlib import Path

from sqlalchemy.orm import Session

from godseye.core.config import get_settings
from godseye.core.errors import ApiError
from godseye.footage import files
from godseye.footage.models import Footage
from godseye.gateways import service as gateways

WAIT = 8.0  # the player asks again, so a slow line does not keep a request open for long
AT_ONCE = 4


def place(row: Footage) -> Path:
    if row.at_site:
        return files.borrowed(row.id)
    return files.camera_folder(row.camera.media_path) / row.file


def _here(row: Footage) -> bool:
    try:
        # A file that was still being written when it was fetched has grown since.
        return place(row).stat().st_size >= row.size
    except OSError:
        return False


def gather(db: Session, rows: Iterable[Footage]) -> bool:
    """Whether all files are here. Asks for the first ones that are not."""
    away = [r for r in rows if r.at_site and not _here(r)]
    for row in away[:AT_ONCE]:
        if gateway := gateways.of_site(db, row.camera.site_id):
            gateways.wish(db, gateway.id, "footage", row.id)
    return not away


def get(db: Session, row: Footage) -> Path | None:
    if not row.at_site:
        path = place(row)
        return path if path.is_file() else None
    if not get_settings().recordings_dir:
        raise ApiError(409, "no_recording", "This installation has no folder for recordings")
    if _here(row):
        return place(row)
    with gateways.waiting():
        return _wait(db, row)


def _wait(db: Session, row: Footage) -> Path | None:
    deadline = time.monotonic() + WAIT
    while not _here(row):
        gateway = gateways.of_site(db, row.camera.site_id)
        if gateway is None:
            return None
        if not gateways.connected(gateway):
            raise ApiError(409, "site_offline", "The site is not connected now. Try again later")
        gateways.wish(db, gateway.id, "footage", row.id)
        if time.monotonic() > deadline:
            raise ApiError(503, "on_its_way", "The footage is still on its way from the site")
        time.sleep(0.3)
        db.refresh(row)
        db.commit()
        if row.deleted_at:
            return None
    return place(row)
