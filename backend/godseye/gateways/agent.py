"""Runs at a site. Sends what happened there to the centre, and does what the centre asks.

Everything else at the site works without it: cameras, detection, alerts and recording only
use the site's own database. So a broken connection delays reports and loses nothing."""

import logging
import shlex
import ssl
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from urllib.parse import urlsplit

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from godseye.alerts.models import Alert, AlertState
from godseye.core.alone import run_alone
from godseye.core.config import get_settings
from godseye.core.db import new_session, utcnow
from godseye.footage import files
from godseye.footage.models import Footage
from godseye.gateways import config, rows
from godseye.gateways.models import GatewayLink
from godseye.people import service as people
from godseye.people.models import Person, Sighting
from godseye.sites.models import Site
from godseye.streams import tokens
from godseye.streams.models import ServiceHeartbeat
from godseye.vehicles import service as vehicles

log = logging.getLogger(__name__)

NAME = "gateway"
LOCK_ID = 0x60D5E51
INTERVAL = 1.0
LONGEST_WAIT = 30.0


class CannotDo(Exception):
    """Told to whoever asked for it."""


def http_client() -> httpx.Client:
    s = get_settings()
    parts = urlsplit(s.central_url)
    local = parts.hostname in ("127.0.0.1", "::1", "localhost")
    if parts.scheme != "https" and not (parts.scheme == "http" and local):
        raise SystemExit("GODSEYE_CENTRAL_URL must start with https://")
    verify = ssl.create_default_context(cafile=s.central_ca_file) if s.central_ca_file else True
    return httpx.Client(
        base_url=s.central_url,
        headers={"Authorization": f"Bearer {s.gateway_key.get_secret_value()}"},
        timeout=httpx.Timeout(30, connect=10),
        verify=verify,
        trust_env=False,
    )


# --- What the centre can ask for ---------------------------------------------------------


def _person(db: Session, person_id: str) -> Person:
    person = db.get(Person, uuid.UUID(person_id))
    if person is None:
        raise CannotDo("The site no longer knows this person")
    return person


def _merge(db: Session, body: dict) -> dict:
    people.merge(db, _person(db, body["person_id"]), _person(db, body["into_id"]))
    return {}


def _split(db: Session, body: dict) -> dict:
    sighting = db.get(Sighting, uuid.UUID(body["sighting_id"]))
    if sighting is None:
        raise CannotDo("The site no longer has this sighting")
    person = people.split(db, sighting)
    if person is None:
        raise CannotDo("This is the person's only sighting")
    return {"person_id": str(person.id)}


def _similar(db: Session, body: dict) -> dict:
    ranked = people.similar(db, _person(db, body["person_id"]))
    return {"ranked": [[str(p), score] for p, score in ranked]}


def _erase(db: Session, body: dict) -> dict:
    if person := db.get(Person, uuid.UUID(body["person_id"])):
        people.erase(db, person)
    return {}


def _forget_site(db: Session, body: dict) -> dict:
    for site_id in db.scalars(select(Site.id)).all():
        people.lock_site(db, site_id)
        people.forget_site(db, site_id)
    return {}


def _forget_plate(db: Session, body: dict) -> dict:
    for site_id in db.scalars(select(Site.id)).all():
        vehicles.forget_plate(db, site_id, body["plate"])
    return {}


def _forget_plates(db: Session, body: dict) -> dict:
    for site_id in db.scalars(select(Site.id)).all():
        vehicles.forget_site(db, site_id)
    return {}


def _close_alert(db: Session, body: dict) -> dict:
    # So that the next time the rule applies starts a new alert here too.
    if alert := db.get(Alert, uuid.UUID(body["alert_id"]), with_for_update=True):
        alert.state, alert.closed_at = AlertState.CLOSED, utcnow()
    return {}


COMMANDS = {
    "merge": _merge,
    "split": _split,
    "similar": _similar,
    "erase": _erase,
    "forget_site": _forget_site,
    "forget_plate": _forget_plate,
    "forget_plates": _forget_plates,
    "close_alert": _close_alert,
}


class Agent:
    def __init__(
        self, http: httpx.Client, gateway_id: uuid.UUID, sessions: Callable[[], Session]
    ) -> None:
        self.http, self.gateway_id, self.sessions = http, gateway_id, sessions
        self.live: set[uuid.UUID] = set()
        self.footage: list[uuid.UUID] = []

    def prepare(self) -> None:
        with self.sessions() as db:
            link = db.scalar(select(GatewayLink))
            if link is None:
                if db.scalar(select(func.count()).select_from(Site)):
                    raise SystemExit("A gateway needs an empty database of its own")
                db.add(GatewayLink(gateway_id=self.gateway_id, results={}))
                db.commit()
            elif link.gateway_id != self.gateway_id:
                raise SystemExit("This database belongs to a gateway with another key")

    def step(self) -> bool:
        """One exchange with the centre. Returns whether more is waiting to be sent."""
        with self.sessions() as db:
            # Stored first: a number must never be used for two different requests.
            link = db.get(GatewayLink, self.gateway_id, with_for_update=True)
            link.sequence += 1
            db.commit()
        with self.sessions() as db:
            db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            link = db.get(GatewayLink, self.gateway_id)
            items, versions, waiting = rows.collect(db)
            everything = len(items) == waiting
            body = {
                "sequence": link.sequence,
                "last_command": link.last_command,
                "config_version": link.config_version,
                # An answer may be about rows, so it goes no earlier than they do.
                "results": link.results if everything else {},
                "now": utcnow().isoformat(),
                "rows": items,
                "waiting": waiting - len(items),
                "services": {
                    h.name: {
                        "seconds_ago": round((utcnow() - h.seen_at).total_seconds()),
                        "detail": h.detail,
                    }
                    for h in db.scalars(select(ServiceHeartbeat))
                },
            }
        response = self.http.post("/gateway/v1/sync", json=body)
        response.raise_for_status()
        answer = response.json()
        with self.sessions() as db:
            rows.sent(db, versions)
            link = db.get(GatewayLink, self.gateway_id, with_for_update=True)
            link.results = {k: v for k, v in link.results.items() if k not in body["results"]}
            link.connected_at = utcnow()
            if "config" in answer:
                config.apply(db, answer["config"])
                link.config_version = answer["config_version"]
                log.info("settings received")
            db.commit()
        for command in answer["commands"]:
            self._do(command)
        self.live = {uuid.UUID(i) for i in answer["live"]}
        self.footage = [uuid.UUID(i) for i in answer["footage"]]
        return not everything

    def _do(self, command: dict) -> None:
        with self.sessions() as db:
            link = db.get(GatewayLink, self.gateway_id, with_for_update=True)
            if command["id"] <= link.last_command:
                return
            try:
                with db.begin_nested():
                    result = COMMANDS[command["kind"]](db, command["body"])
            except CannotDo as exc:
                result = {"problem": str(exc)}
            except Exception:
                # Tell the one who asked, and do not try for ever.
                log.exception("command failed", extra={"kind": command["kind"]})
                result = {"problem": "The site could not do this"}
            # In the same transaction, so that it is done once and always answered.
            link.last_command = command["id"]
            link.results = {**link.results, str(command["id"]): result}
            db.commit()

    # --- Video, only when somebody asked for it ------------------------------------------

    def send_footage(self, footage_id: uuid.UUID) -> bool:
        with self.sessions() as db:
            row = db.get(Footage, footage_id)
            if row is None or row.deleted_at:
                return False
            path, size = files.camera_folder(row.camera.media_path) / row.file, row.size
        if not path.is_file():
            return False

        def parts() -> Iterator[bytes]:
            left = size
            with path.open("rb") as f:
                while left and (data := f.read(min(left, 1 << 18))):
                    left -= len(data)
                    yield data

        self.http.put(f"/gateway/v1/footage/{footage_id}", content=parts()).raise_for_status()
        return True

    def send_live(self, camera_id: uuid.UUID) -> None:
        """Pass on a camera's stream, unchanged, until nobody watches any more."""
        s, path = get_settings(), f"cam-{camera_id}"
        address = s.media_rtsp_url.removeprefix("rtsp://")
        source = f"rtsp://relay:{tokens.relay_password(path)}@{address}/{path}"
        command = [
            *shlex.split(s.ffmpeg_command),
            *"-nostdin -loglevel error -analyzeduration 500000 -rtsp_transport tcp".split(),
            *("-i", source),
            *"-map 0:v:0 -c copy -f mpegts -flush_packets 1 -".split(),
        ]
        ffmpeg = subprocess.Popen(  # noqa: S603
            command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )

        def parts() -> Iterator[bytes]:
            while camera_id in self.live and (data := ffmpeg.stdout.read1(1 << 16)):
                yield data

        try:
            self.http.put(f"/gateway/v1/live/{camera_id}", content=parts(), timeout=20)
        finally:
            ffmpeg.kill()
            ffmpeg.wait()


class Senders:
    """Keeps slow uploads out of the way of reports."""

    def __init__(self, agent: Agent) -> None:
        self.agent = agent
        self.busy: dict[uuid.UUID, threading.Thread] = {}
        self.done: dict[uuid.UUID, float] = {}

    def update(self) -> None:
        self.busy = {i: t for i, t in self.busy.items() if t.is_alive()}
        now = time.monotonic()
        self.done = {i: at for i, at in self.done.items() if now - at < 10}
        for camera_id in self.agent.live:
            self._start(camera_id, self.agent.send_live)
        files_going = sum(t.name == "footage" for t in self.busy.values())
        for footage_id in self.agent.footage:
            if files_going >= 2:
                break
            files_going += self._start(footage_id, self.agent.send_footage)

    def _start(self, item: uuid.UUID, send: Callable) -> bool:
        if item in self.busy or item in self.done:
            return False

        def work() -> None:
            try:
                send(item)
            except httpx.HTTPError as exc:
                log.warning("sending video failed", extra={"reason": type(exc).__name__})
            except Exception:
                log.exception("sending video failed")
            finally:
                if send == self.agent.send_footage:
                    self.done[item] = time.monotonic()

        name = "footage" if send == self.agent.send_footage else "live"
        self.busy[item] = thread = threading.Thread(target=work, daemon=True, name=name)
        thread.start()
        return True


def run() -> None:
    from godseye.core import logging as app_logging

    s = get_settings()
    app_logging.configure(s.log_level)
    try:
        gateway_id = uuid.UUID(s.gateway_key.get_secret_value().partition(".")[0])
    except ValueError:
        raise SystemExit("Set GODSEYE_GATEWAY_KEY to the key shown at the centre") from None
    http = http_client()

    def begin():
        agent = Agent(http, gateway_id, new_session)
        agent.prepare()
        senders, wait = Senders(agent), INTERVAL

        def work() -> None:
            nonlocal wait
            detail = {"connected": True}
            try:
                more = agent.step()
                wait = 0.0 if more else INTERVAL
            except httpx.HTTPStatusError as exc:
                detail = {"connected": False, "reason": f"HTTP {exc.response.status_code}"}
            except httpx.HTTPError as exc:
                detail = {"connected": False, "reason": type(exc).__name__}
            except Exception as exc:
                log.exception("gateway pass failed")
                detail = {"connected": False, "reason": type(exc).__name__}
            if not detail["connected"]:
                log.warning("the centre cannot be reached", extra=detail)
                agent.live, agent.footage = set(), []
                wait = min(LONGEST_WAIT, max(wait, INTERVAL) * 2)
            senders.update()
            with new_session() as db:
                db.merge(ServiceHeartbeat(name=NAME, seen_at=utcnow(), detail=detail))
                db.execute(text("SET LOCAL synchronous_commit = off"))
                db.commit()
            time.sleep(wait)

        def end() -> None:
            agent.live, agent.footage = set(), []

        return work, end

    run_alone(NAME, LOCK_ID, begin)
