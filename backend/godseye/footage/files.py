"""Reads the files that the media server records.

Each is a fragmented MP4: a header, then parts of about a second that can be played alone.
Its name is the moment it starts, in seconds since 1970."""

import os
import re
import struct
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from godseye.core.config import get_settings

NAME = re.compile(r"(\d{9,11})-(\d{6})\.mp4")


def camera_folder(media_path: str) -> Path:
    return Path(get_settings().recordings_dir) / media_path


def export_folder() -> Path:
    return Path(get_settings().recordings_dir) / "exports"


def borrowed_folder() -> Path:
    """Files fetched from other sites, for a few hours."""
    return Path(get_settings().recordings_dir) / "borrowed"


def borrowed(footage_id: uuid.UUID) -> Path:
    return borrowed_folder() / f"{footage_id}.mp4"


@dataclass(frozen=True)
class Recorded:
    started_at: datetime
    ended_at: datetime
    header: int
    size: int
    finished: bool


def started(name: str) -> datetime | None:
    match = NAME.fullmatch(name)
    if match is None:
        return None
    seconds = datetime.fromtimestamp(int(match[1]), UTC)
    return seconds + timedelta(microseconds=int(match[2]))


def read(path: Path) -> Recorded | None:
    """None if there is nothing playable in it yet."""
    start = started(path.name)
    if start is None:
        return None
    with path.open("rb") as f:
        length = os.fstat(f.fileno()).st_size
        changed = datetime.fromtimestamp(os.fstat(f.fileno()).st_mtime, UTC)
        at = header = whole = 0
        duration = 0.0
        while at + 8 <= length:
            f.seek(at)
            size, kind = struct.unpack(">I4s", f.read(8))
            if size == 1:
                size = struct.unpack(">Q", f.read(8))[0]
            if size < 8 or at + size > length:
                break  # still being written, or cut off by a crash
            if kind == b"moov":
                duration = _duration(f.read(size - 8))
            if kind == b"moof" and not header:
                header = at
            at += size
            if kind == b"mdat":
                whole = at
    if not header or not whole:
        return None
    # The media server fills in the duration when it finishes the file.
    end = start + timedelta(seconds=duration) if duration else max(changed, start)
    return Recorded(start, end, header, whole, duration > 0)


def _duration(moov: bytes) -> float:
    at = moov.find(b"mvhd")
    if at < 0 or len(moov) < at + 36:
        return 0.0
    if moov[at + 4] == 1:
        scale, duration = struct.unpack(">IQ", moov[at + 24 : at + 36])
    else:
        scale, duration = struct.unpack(">II", moov[at + 16 : at + 24])
    return duration / scale if scale else 0.0
