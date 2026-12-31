"""Two databases and the real protocol: a centre, and a gateway whose line can be cut."""

import random
import uuid
from datetime import timedelta

import httpx
import numpy as np
import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import sessionmaker

from godseye.alerts import service as alerts
from godseye.alerts.models import Alert, AlertEvent, Rule
from godseye.cameras.models import Camera, CameraState, CameraStateChange, CameraStatus
from godseye.core import crypto
from godseye.core.config import get_settings
from godseye.core.db import Base, get_engine, utcnow
from godseye.footage.models import Footage
from godseye.gateways import service
from godseye.gateways.agent import Agent
from godseye.gateways.models import Gateway, GatewayLink, Outbox
from godseye.people import service as people
from godseye.people.models import Person, Sighting
from godseye.sites.models import Site

JPEG = b"\xff\xd8\xff" + b"p" * 500


class Line:
    """The connection. Can be cut before a request arrives, or before its answer does."""

    def __init__(self, world, key):
        self.client = world.client()
        self.client.headers["Authorization"] = f"Bearer {key}"
        self.up, self.lose_answers = True, False

    def post(self, *args, **kwargs):
        if not self.up:
            raise httpx.ConnectError("cut")
        response = self.client.post(*args, **kwargs)
        if self.lose_answers:
            raise httpx.ReadTimeout("cut")
        return response


class Place:
    def __init__(self, world, engine):
        self.world, self.db = world, world.db
        tables = ", ".join(t.name for t in Base.metadata.sorted_tables)
        with engine.begin() as conn:
            conn.execute(text(f"TRUNCATE {tables} CASCADE"))
        self.sessions = sessionmaker(engine, expire_on_commit=False)
        self.camera = Camera(
            site=world.site,
            name="Gate",
            source_type="rtsp",
            source_ref="rtsp://10.1.1.5/one",
            detect_people=True,
        )
        world.site.reid_enabled = True
        world.site.authorized_networks = ["10.1.1.0/24"]
        self.db.add(self.camera)
        self.db.flush()
        self.camera.credentials_encrypted = crypto.encrypt_json(
            {"username": "u", "password": "secret"}, self.camera.id
        )
        self.rule = Rule(
            camera=self.camera, name="Night", kind="enter", severity="high", days=list(range(7))
        )
        self.db.add(self.rule)
        self.db.commit()
        url = f"/api/v1/sites/{world.site.id}/gateway"
        self.key = world.as_("org_admin").post(url).json()["key"]
        self.line = Line(world, self.key)
        self.agent = Agent(self.line, uuid.UUID(self.key.partition(".")[0]), self.sessions)
        self.agent.prepare()

    def step(self):
        """Until nothing waits, or the line fails."""
        try:
            while self.agent.step():
                pass
            return True
        except httpx.HTTPError:
            return False

    def seen(self, vector=None, picture=JPEG, ago=0):
        """Someone walks past, as the worker would store it."""
        now = utcnow() - timedelta(seconds=ago)
        with self.sessions() as db:
            sighting = Sighting(
                id=uuid.uuid4(),
                camera_id=self.camera.id,
                started_at=now,
                ended_at=now + timedelta(seconds=1),
                picture=picture,
            )
            db.add(sighting)
            db.flush()
            person = people.identify(db, sighting, look() if vector is None else vector)
            db.commit()
            return sighting.id, person.id

    def alert(self, sighting=None, at=None):
        with self.sessions() as db:
            alert = alerts.raise_alert(
                db, self.rule.id, at or utcnow(), [sighting] if sighting else [], lambda: JPEG
            )
            db.commit()
            return alert.id

    def both(self, model, *columns):
        """The same columns of every row, at the centre and at the site."""
        self.db.rollback()
        query = select(*columns).order_by(model.id)
        with self.sessions() as db:
            return self.db.execute(query).all(), db.execute(query).all()


def look():
    v = np.random.default_rng().normal(size=64).astype(np.float32)
    return v / np.linalg.norm(v)


@pytest.fixture
def place(site_engine, world):
    return Place(world, site_engine)


def assert_same(place, alerts=True):
    for model, names in (
        (Person, ("id", "number")),
        (Sighting, ("id", "person_id", "started_at", "ended_at", "corrected", "picture")),
        (Alert, ("id", "times", "first_at", "last_at", "picture")),
        (AlertEvent, ("id", "alert_id", "at", "sighting_id")),
    ):
        centre, site = place.both(model, *(getattr(model, n) for n in names))
        assert centre == site, model.__name__
        assert centre or not alerts


def test_settings_reach_the_gateway(place):
    assert place.step()
    with place.sessions() as db:
        camera = db.get(Camera, place.camera.id)
        assert camera.name == "Gate" and camera.site.reid_enabled
        assert crypto.decrypt_json(camera.credentials_encrypted, camera.id)["password"] == "secret"
        assert db.get(Rule, place.rule.id).name == "Night"
        version = db.scalar(select(GatewayLink.config_version))
    second = Camera(site=place.world.site, name="Yard", source_type="file", source_ref="a.mp4")
    place.db.add(second)
    place.db.commit()
    assert place.step()
    # Names that change places, a rule that goes, a camera that is switched off.
    place.camera.name = "x"
    place.db.flush()
    second.name = "Gate"
    place.db.flush()
    place.camera.name, place.camera.enabled = "Yard", False
    place.db.delete(place.rule)
    place.db.commit()
    assert place.step()
    with place.sessions() as db:
        assert db.get(Camera, second.id).name == "Gate"
        assert db.get(Camera, place.camera.id).name == "Yard"
        assert not db.get(Camera, place.camera.id).enabled
        assert db.scalar(select(Rule)) is None
        assert db.scalar(select(GatewayLink.config_version)) != version


def test_a_site_that_is_cut_off_loses_nothing_and_repeats_nothing(place):
    """The exit check of Phase 8."""
    place.step()
    chance = random.Random(8)
    looks = [look() for _ in range(6)]
    for round_ in range(40):
        # Down for a long while in the middle, and unreliable around it.
        place.line.up = not 10 <= round_ < 25 and chance.random() > 0.3
        place.line.lose_answers = chance.random() < 0.4
        for _ in range(chance.randint(0, 3)):
            sighting, _ = place.seen(chance.choice(looks), ago=chance.randint(0, 50))
            if chance.random() < 0.6:
                place.alert(sighting)
        if chance.random() < 0.3:
            with place.sessions() as db:  # the next alert will be a new one
                db.execute(text("UPDATE alerts SET last_at = last_at - interval '1 hour'"))
                db.commit()
        place.step()
    place.line.up, place.line.lose_answers = True, False
    assert place.step()
    assert_same(place)
    with place.sessions() as db:
        assert db.scalar(select(Outbox).limit(1)) is None
        count = db.query(AlertEvent).count()
    assert count > 15 and place.db.query(AlertEvent).count() == count
    assert place.db.query(Alert).count() > 2
    # Looks stay at the site.
    assert place.db.scalar(select(Sighting.id).where(Sighting.vector.is_not(None))) is None


def test_a_backlog_goes_in_parts(place, monkeypatch):
    from godseye.gateways import rows

    monkeypatch.setattr(rows, "ROWS", 7)
    place.step()
    for _ in range(12):
        place.alert(place.seen()[0])
    assert place.agent.step() is True
    place.step()
    assert_same(place)


def test_an_old_request_cannot_undo_a_newer_one(place):
    place.step()
    bodies, post = [], place.line.post

    def spy(url, json):
        bodies.append(json)
        return post(url, json=json)

    place.line.post = spy
    sighting, person = place.seen()
    place.step()
    with place.sessions() as db:
        people.erase(db, db.get(Person, person))
        db.commit()
    place.step()
    assert place.db.get(Person, person) is None
    late = post("/gateway/v1/sync", json=bodies[0])
    assert late.status_code == 409 and late.json()["error"]["code"] == "old_request"
    place.db.rollback()
    assert place.db.query(Person).count() == 0


def test_erased_while_the_site_was_away(place):
    """Erasing works at once, and the site cannot bring the person back."""
    place.step()
    v = look()
    sighting, person = place.seen(v, ago=60)
    alert = place.alert(sighting)
    place.step()
    place.line.up = False
    place.seen(v)
    place.seen()
    client = place.world.as_("org_admin")
    assert client.delete(f"/api/v1/persons/{person}").status_code == 204
    place.line.up = True
    place.agent.step()
    place.db.rollback()
    assert place.db.get(Person, person) is None
    place.step()
    place.step()
    with place.sessions() as db:
        assert db.get(Person, person) is None
        assert db.get(Alert, alert).picture is None
    place.db.expire_all()
    assert place.db.query(Person).count() == 1
    assert place.db.get(Alert, alert).picture is None


def test_switching_gods_eye_off_while_the_site_was_away(place):
    place.step()
    place.seen()
    place.step()
    place.line.up = False
    place.seen()
    url = f"/api/v1/sites/{place.world.site.id}/reidentification"
    body = {"enabled": False, "reason": "No longer needed here"}
    assert place.world.as_("org_admin").put(url, json=body).status_code == 200
    place.line.up = True
    place.step()
    place.step()
    place.db.rollback()
    assert place.db.query(Person).count() == 0
    assert {(s.person_id, s.picture) for s in place.db.query(Sighting)} == {(None, None)}
    with place.sessions() as db:
        assert db.query(Person).count() == 0
        assert db.scalar(select(Sighting.id).where(Sighting.vector.is_not(None))) is None
        assert db.scalar(select(Site.reid_enabled)) is False


def drove_past(place, plate, alert=True):
    """A vehicle whose plate was read at the site, and the alert about it."""
    with place.sessions() as db:
        now = utcnow()
        sighting = Sighting(
            camera_id=place.camera.id,
            kind="vehicle",
            vehicle="car",
            plate=plate,
            plate_score=0.9,
            picture=JPEG,
            started_at=now,
            ended_at=now,
        )
        db.add(sighting)
        db.flush()
        if alert:
            ids, detail = [sighting.id], f"Number plate {plate}"
            alerts.raise_alert(db, place.rule.id, now, ids, lambda: JPEG, detail)
        db.commit()
        return sighting.id


@pytest.fixture
def plates(place):
    place.world.site.plates_enabled = True
    place.rule.kind, place.rule.plates = "plate", ["DL1CAB1234"]
    place.rule.quiet_minutes = 0
    place.db.commit()
    place.step()
    return place


def test_plates_reach_the_centre_also_without_gods_eye(plates):
    plates.world.site.reid_enabled = False
    plates.db.commit()
    plates.step()
    with plates.sessions() as db:
        assert db.scalar(select(Site.plates_enabled)) is True
        assert db.scalar(select(Rule.plates)) == ["DL1CAB1234"]
    drove_past(plates, "DL1CAB1234")
    plates.step()
    names = ("vehicle", "plate", "plate_score", "picture")
    centre, site = plates.both(Sighting, *(getattr(Sighting, n) for n in names))
    assert centre == site == [("car", "DL1CAB1234", 0.9, JPEG)]


@pytest.mark.parametrize("everything", [False, True])
def test_plates_erased_while_the_site_was_away(plates, everything):
    first = drove_past(plates, "DL1CAB1234")
    plates.step()
    plates.line.up = False
    drove_past(plates, "DL1CA81234")  # the same plate, misread
    other = drove_past(plates, "MH12DE0001", alert=False)
    admin = plates.world.as_("org_admin")
    if everything:
        url = f"/api/v1/sites/{plates.world.site.id}/plates"
        body = {"enabled": False, "reason": "No longer needed here"}
        assert admin.put(url, json=body).status_code == 200
    else:
        assert admin.delete(f"/api/v1/vehicles/{first}/plate").status_code == 204
    plates.line.up = True
    plates.agent.step()  # what waited arrives before the site has heard of it
    for _ in range(3):
        left = {} if everything else {other: "MH12DE0001"}
        for rows in plates.both(Sighting, Sighting.id, Sighting.plate, Sighting.picture)[:1]:
            assert {r.id: r.plate for r in rows if r.plate or r.picture} == left
        assert {(a.detail, a.picture) for a in plates.db.query(Alert)} == {(None, None)}
        plates.step()
    centre, site = plates.both(Sighting, Sighting.id, Sighting.plate, Sighting.picture)
    assert centre == site


def test_corrections_are_made_at_the_site(place, monkeypatch):
    """The centre asks, and the answer comes with the next exchange."""
    place.step()
    monkeypatch.setattr(service.time, "sleep", lambda _: place.agent.step())
    v = look()
    first, one = place.seen(v, ago=60)
    second, same = place.seen(v, ago=30)
    _, other = place.seen(ago=10)
    assert one == same
    place.step()
    client = place.world.as_("operator")
    split = client.post(f"/api/v1/sightings/{second}/split")
    assert split.status_code == 200, split.text
    assert_same(place, alerts=False)
    again = client.post(f"/api/v1/sightings/{second}/split")
    assert again.status_code == 409 and "only sighting" in again.json()["error"]["message"]
    merged = client.post(f"/api/v1/persons/{split.json()['id']}/merge", json={"into_id": str(one)})
    assert merged.json()["sightings"] == 2
    assert_same(place, alerts=False)
    [similar] = client.get(f"/api/v1/persons/{one}/similar").json()
    assert similar["id"] == str(other)
    place.db.query(Gateway).update({"seen_at": utcnow() - timedelta(minutes=5)})
    place.db.commit()
    away = client.post(f"/api/v1/sightings/{second}/split")
    assert away.json()["error"]["code"] == "site_offline"


def test_closing_an_alert_at_the_centre(place):
    place.step()
    alert = place.alert()
    place.step()
    client = place.world.as_("operator")
    closed = client.post(f"/api/v1/alerts/{alert}/close", json={"outcome": "real"})
    assert closed.status_code == 200
    place.step()
    place.step()
    new = place.alert()
    assert new != alert
    place.step()
    place.db.expire_all()
    assert place.db.get(Alert, alert).state == "closed"
    assert place.db.get(Alert, new).state == "new"


def test_what_a_gateway_may_not_do(place):
    """A stolen gateway must not reach other sites."""
    place.step()
    world = place.world
    elsewhere = Camera(site=world.site2, name="Other", source_type="file", source_ref="a.mp4")
    world.db.add(elsewhere)
    world.db.flush()
    person = Person(site_id=world.site2.id, number=1)
    world.db.add(person)
    world.db.flush()
    now = utcnow()
    theirs = Sighting(camera_id=elsewhere.id, person_id=person.id, started_at=now, ended_at=now)
    world.db.add(theirs)
    world.db.commit()
    at = now.isoformat()

    def sighting(row_id, camera, who):
        row = {"id": str(row_id), "camera_id": str(camera), "kind": "person"}
        row |= {"person_id": str(who), "started_at": at, "ended_at": at, "match_score": None}
        row |= {"suggested_person_id": None, "suggested_score": None, "corrected": False}
        return {"kind": "sightings", "id": str(row_id), "row": row}

    mine = uuid.uuid4()
    rows = [
        sighting(theirs.id, place.camera.id, person.id),  # take over
        sighting(uuid.uuid4(), elsewhere.id, person.id),  # invent
        sighting(mine, place.camera.id, person.id),  # link to their person
        {"kind": "sightings", "id": str(theirs.id), "row": None},  # delete
        {"kind": "persons", "id": str(person.id), "row": None},
        {"kind": "users", "id": str(uuid.uuid4()), "row": None},
        {"kind": "sighting_pictures", "id": str(mine), "row": {"id": str(mine), "picture": "eA=="}},
    ]
    sequence = place.db.query(Gateway).one().last_sequence + 1
    body = {
        "sequence": sequence,
        "last_command": 0,
        "config_version": "",
        "now": at,
        "waiting": 0,
        "rows": rows,
        "results": {},
        "services": {},
    }
    assert place.line.post("/gateway/v1/sync", json=body).status_code == 200
    world.db.expire_all()
    assert world.db.get(Sighting, theirs.id).camera_id == elsewhere.id
    assert world.db.query(Sighting).count() == 2
    assert world.db.get(Sighting, mine).person_id is None
    assert world.db.get(Person, person.id) is not None
    assert world.db.query(Gateway).one().report["refused"] == 4


def test_keys(place):
    place.step()
    world, url = place.world, f"/api/v1/sites/{place.world.site.id}/gateway"
    for who, status in (("operator", 403), ("site_admin", 403), ("other_admin", 404)):
        assert world.as_(who).post(url).status_code == status
        assert world.as_(who).delete(url).status_code == status
    assert world.client().post("/gateway/v1/sync", content=b"{}").status_code == 401
    [shown] = world.as_("viewer").get("/api/v1/gateways").json()
    assert shown["connected"] and place.key not in str(shown)
    assert world.as_("other_admin").get("/api/v1/gateways").json() == []
    admin = world.as_("org_admin")
    place.line.client.headers["Authorization"] = f"Bearer {admin.post(url).json()['key']}"
    assert place.step()
    place.line.client.headers["Authorization"] = f"Bearer {place.key}"
    assert not place.step()  # the first key no longer works
    assert admin.delete(url).status_code == 204
    assert admin.get("/api/v1/gateways").json() == []


def test_history_and_state_of_cameras(place, monkeypatch):
    from godseye.streams import supervisor

    place.step()
    now = utcnow()
    with place.sessions() as db:
        status = CameraStatus(state="online", since=now, checked_at=now, tracks=[])
        db.get(Camera, place.camera.id).status = status
        db.add(CameraStateChange(camera_id=place.camera.id, at=now, state="online"))
        db.commit()
    place.line.lose_answers = True
    place.step()
    place.line.lose_answers = False
    place.step()
    place.db.rollback()
    assert place.db.query(CameraStateChange).count() == 1
    client = place.world.as_("viewer")
    assert client.get(f"/api/v1/cameras/{place.camera.id}").json()["state"] == "online"

    # The site goes silent: its rule about broken cameras applies at the centre.
    class Media:
        def configured(self):
            return set()

        def paths(self):
            return {}

        def viewers(self):
            return {}

        def apply(self, *args):
            applied.append(args)

    applied = []
    rule = {"name": "Broken", "kind": "camera_down", "severity": "high", "seconds": 60}
    place.world.as_("site_admin").post(f"/api/v1/cameras/{place.camera.id}/rules", json=rule)
    watcher = supervisor.Supervisor(Media())
    watcher.tick(place.db)
    assert place.db.query(Alert).count() == 0
    assert applied[0][1] == {"source": "publisher"}
    place.db.query(Gateway).update({"seen_at": utcnow() - timedelta(minutes=5)})
    place.db.commit()
    watcher.tick(place.db)
    watcher.tick(place.db)
    alert = place.db.query(Alert).one()
    assert alert.detail == "The site is not connected" and alert.times == 1
    assert place.camera.status.state == CameraState.ONLINE  # what the site last said


def test_local_dashboard_is_read_only(place, monkeypatch):
    from fastapi.testclient import TestClient

    from godseye.main import create_app

    monkeypatch.setattr(get_settings(), "central_url", "https://centre.test")
    client = TestClient(create_app(), base_url="https://test")
    refused = client.post("/api/v1/cameras", json={})
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "gateway"
    assert client.get("/api/v1/cameras").status_code == 401


def test_central_recorder_leaves_footage_at_the_site_alone(place, tmp_path, monkeypatch):
    from godseye.footage import files
    from godseye.footage.recorder import Recorder

    monkeypatch.setattr(get_settings(), "recordings_dir", str(tmp_path))
    monkeypatch.setattr(get_settings(), "recordings_min_free_gb", 0)
    place.step()
    old = utcnow() - timedelta(days=30)
    with place.sessions() as db:
        row = Footage(
            camera_id=place.camera.id,
            file=f"{int(old.timestamp())}-000000.mp4",
            started_at=old,
            ended_at=old,
            header=10,
            size=100,
            writing=False,
            undecided=False,
        )
        db.add(row)
        db.commit()
    place.step()
    files.borrowed_folder().mkdir()
    files.borrowed(row.id).write_bytes(b"x" * 100)
    Recorder().step(place.db)
    place.db.expire_all()
    here = place.db.get(Footage, row.id)
    assert here.at_site and here.deleted_at is None and files.borrowed(row.id).exists()
    # Deleted at the site: the copy goes too.
    with place.sessions() as db:
        there = db.get(Footage, row.id)
        there.deleted_at, there.deleted_because = utcnow(), "expired"
        db.commit()
    place.step()
    Recorder().step(place.db)
    place.db.expire_all()
    assert place.db.get(Footage, row.id).deleted_because == "expired"
    assert not files.borrowed(row.id).exists()


def test_engine_is_the_centre():
    assert get_engine().url.database == "godseye_test"
