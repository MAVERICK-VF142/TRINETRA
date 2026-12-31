"""Keeps one process of each kind at work, also after the database was away."""

import logging
import time
from collections.abc import Callable

from sqlalchemy import text
from sqlalchemy.exc import InterfaceError, OperationalError

from godseye.core.db import get_engine

log = logging.getLogger(__name__)

CHECK = 5.0


def run_alone(
    name: str, lock_id: int, begin: Callable[[], tuple[Callable[[], None], Callable[[], None]]]
) -> None:
    """Hold the lock of this kind of process and repeat its work.

    ``begin`` returns the work and what to do when it must stop. The database frees the lock
    when our connection is lost. Another process may then take over, so the work stops, and
    starts afresh once the lock is ours again."""
    while True:
        try:
            _hold(name, lock_id, begin)
        except (InterfaceError, OperationalError) as exc:
            log.warning("database lost; connecting again", extra={"reason": type(exc).__name__})
            time.sleep(2)


def _hold(name: str, lock_id: int, begin) -> None:
    with get_engine().connect().execution_options(isolation_level="AUTOCOMMIT") as lock:
        while not lock.scalar(text("SELECT pg_try_advisory_lock(:id)"), {"id": lock_id}):
            log.warning("another process is already doing this; waiting", extra={"service": name})
            time.sleep(5)
        work, end = begin()
        log.info("started", extra={"service": name})
        checked = time.monotonic()
        try:
            while True:
                if time.monotonic() - checked >= CHECK:
                    lock.execute(text("SELECT 1"))
                    checked = time.monotonic()
                work()
        finally:
            end()
