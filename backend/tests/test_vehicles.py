import time
import uuid
from datetime import timedelta

import numpy as np
import pytest
from test_vision import rows

from godseye.alerts.models import Alert, Rule
from godseye.audit.models import AuditEntry
from godseye.cameras.models import Camera
from godseye.core.db import utcnow
from godseye.people.models import LiveBoxes, Sighting
from godseye.vehicles import service
from godseye.vision.plates import Readings
from godseye.vision.worker import CameraAnalyser, Frame, RuleSpec

REASON = "Knowing which vehicles enter the yard"


@pytest.fixture
def site(world):
    world.gate, world.yard = (
        Camera(
            site=world.site, name=n, source_type="file", source_ref="a.mp4", detect_vehicles=True
        )
        for n in ("Gate", "Yard")
    )
    world.annex = Camera(site=world.site2, name="Annex", source_type="file", source_ref="a.mp4")
    world.site.plates_enabled = True
    world.db.add_all([world.gate, world.yard, world.annex])
    world.db.commit()
    return world


def seen(world, camera, plate=None, minutes_ago=0, vehicle="car"):
    start = utcnow() - timedelta(minutes=minutes_ago)
    sighting = Sighting(
        id=uuid.uuid4(),
        camera_id=camera.id,
        kind="vehicle",
        vehicle=vehicle,
        plate=plate,
        plate_score=0.9 if plate else None,
        picture=b"\xff\xd8jpeg" if plate else None,
        started_at=start,
        ended_at=start + timedelta(seconds=5),
    )
    world.db.add(sighting)
    world.db.commit()
    return sighting


def test_search_by_part_of_a_plate_and_by_type(site):
    first = seen(site, site.gate, "DL1CAB1234", 10)
    seen(site, site.yard, "MH12DE0001", 5)
    seen(site, site.yard, None, 3, "motorcycle")
    api = site.as_("operator")

    def found(**query):
        return [v["plate"] for v in api.get("/api/v1/vehicles", params=query).json()]

    assert found() == [None, "MH12DE0001", "DL1CAB1234"]
    assert found(with_plate=True) == ["MH12DE0001", "DL1CAB1234"]
    assert found(plate="cab-12") == ["DL1CAB1234"]
    assert found(plate="O001") == ["MH12DE0001"]  # an O for a zero, as cameras do
    assert found(type="motorcycle") == [None]
    for short in ("1", "%%%"):
        answer = api.get("/api/v1/vehicles", params={"plate": short})
        assert answer.json()["error"]["code"] == "plate_too_short"
    # Who searched for which plate is on record.
    actions = [
        e.details["plate"] for e in site.db.query(AuditEntry).filter_by(action="plate.searched")
    ]
    assert "CAB12" in actions
    assert api.get(f"/api/v1/vehicles/{first.id}/picture").content == b"\xff\xd8jpeg"
    # Pictures of vehicles are not to be had as pictures of people.
    assert api.get(f"/api/v1/sightings/{first.id}/picture").status_code == 404


def test_the_way_of_one_plate_between_cameras(site):
    a = seen(site, site.gate, "DL1CAB1234", 10)
    b = seen(site, site.yard, "DL1CA81234", 5)  # B read as 8
    seen(site, site.yard, "MH12DE0001", 4)
    path = site.as_("operator").get(f"/api/v1/vehicles/{b.id}").json()["path"]
    assert [(v["id"], v["camera_name"]) for v in path] == [(str(a.id), "Gate"), (str(b.id), "Yard")]


def test_who_may_see_vehicles(site):
    other = seen(site, site.annex, "DL1CAB1234")
    assert site.as_("viewer").get("/api/v1/vehicles").status_code == 403
    assert site.as_("operator").get(f"/api/v1/vehicles/{other.id}").status_code == 404
    assert site.as_("operator").get("/api/v1/vehicles").json() == []
    body = {"enabled": True, "keep_hours": 48, "reason": REASON}
    url = f"/api/v1/sites/{site.site.id}/plates"
    assert site.as_("operator").put(url, json=body).status_code == 403
    assert site.as_("org_admin").put(url, json=body).json() == {
        "enabled": True,
        "keep_hours": 48,
    }


def test_plates_are_forgotten(site):
    old = seen(site, site.gate, "DL1CAB1234", 60 * 30)
    new = seen(site, site.gate, "MH12DE0001", 60)
    other = seen(site, site.gate, "KA05MN7777", 60)
    service.forget_expired(site.db)
    site.db.commit()
    site.db.expire_all()
    assert (old.plate, old.picture, old.vehicle) == (None, None, "car")
    assert new.plate and other.plate

    admin = site.as_("org_admin")
    assert site.as_("operator").delete(f"/api/v1/vehicles/{new.id}/plate").status_code == 403
    assert admin.delete(f"/api/v1/vehicles/{new.id}/plate").status_code == 204
    site.db.expire_all()
    assert (new.plate, new.picture) == (None, None) and other.plate
    admin.put(
        f"/api/v1/sites/{site.site.id}/plates",
        json={"enabled": False, "keep_hours": 24, "reason": REASON},
    )
    site.db.expire_all()
    assert other.plate is None and other.picture is None


def test_readings_must_agree():
    readings = Readings()
    readings.add("DL1CAB1234", 0.9)
    assert readings.best is None  # once is not enough
    readings.add("DL1CAB1Z34", 0.8)
    readings.add("DL1CAB1234", 0.3)  # too unsure to count
    assert readings.best is None
    readings.add("DL1CAB1234", 0.8)
    assert readings.best == ("DL1CAB1234", pytest.approx(0.85))


def drive_past(site, says, rules=()):
    """A motorcycle, once taken for a car, whose plate reads as ``says``."""
    looks = iter([3, 2] + [3] * 50)
    said = iter(says)

    def detect(image, kinds):
        found = rows([100, 50, 260, 210, 0.9])
        return {"vehicle": np.hstack((found, [[next(looks)]])).astype(np.float32)}

    analyser = CameraAnalyser(
        site.gate.id, False, detect, None, ("vehicle",), lambda crop: next(said, None)
    )
    analyser.set_rules([RuleSpec.of(r, "UTC") for r in rules])
    start = time.time() - 30
    for i in range(20):
        analyser.process(site.db, Frame(np.zeros((240, 320, 3), np.uint8), start + i / 2))
    return analyser


def test_the_worker_stores_type_plate_and_picture_once(site):
    drive_past(site, [None, ("DL1CAB1234", 0.9), ("DL1CAB1234", 0.9), ("WRONG99", 0.99)])
    sighting = site.db.query(Sighting).one()
    assert (sighting.vehicle, sighting.plate) == ("motorcycle", "DL1CAB1234")
    assert sighting.picture.startswith(b"\xff\xd8")
    assert site.db.get(LiveBoxes, site.gate.id).boxes[0]["vehicle"] == "motorcycle"


@pytest.mark.parametrize(("mode", "raised"), [("listed", True), ("others", False)])
def test_an_alert_for_a_listed_plate(site, mode, raised):
    body = {"name": "Stolen", "kind": "plate", "plates": ["dl 1c ab-1234"], "plate_mode": mode}
    made = site.as_("org_admin").post(f"/api/v1/cameras/{site.gate.id}/rules", json=body)
    assert made.json()["plates"] == ["DL1CAB1234"]
    drive_past(site, [("DL1CAB1234", 0.9)] * 9, site.db.query(Rule).all())
    alerts = site.db.query(Alert).all()
    assert [a.detail for a in alerts] == (["Number plate DL1CAB1234"] if raised else [])


def test_a_plate_rule_needs_plates(site):
    url = f"/api/v1/cameras/{site.gate.id}/rules"
    for plates in ([], ["--"], ["AB"]):
        body = {"name": "x", "kind": "plate", "plates": plates}
        assert site.as_("org_admin").post(url, json=body).status_code == 422


def test_each_plate_gets_its_own_alert(site):
    """A listed plate must not hide in the open alert of another one."""
    rule = Rule(camera=site.gate, name="Stolen", kind="plate", severity="high", days=list(range(7)))
    rule.vehicles, rule.people, rule.quiet_minutes = True, False, 60
    rule.plates = ["DL1CAB1234", "MH12DE0001", "KA05MN7777"]
    site.db.add(rule)
    site.db.commit()
    # Two side by side in the same pictures, then a third, then the first again.
    now = time.time() - 60
    left, right = [10, 50, 130, 210, 0.9], [170, 50, 310, 210, 0.9]

    def passing(start, boxes, says):
        said = iter(says)
        analyser = CameraAnalyser(
            site.gate.id,
            False,
            lambda image, kinds: {"vehicle": rows(*boxes)},
            None,
            ("vehicle",),
            lambda crop: (next(said, "NONE0"), 0.9),
        )
        analyser.set_rules([RuleSpec.of(rule, "UTC")])
        for i in range(6):
            frame = Frame(np.zeros((240, 320, 3), np.uint8), start + i / 2)
            analyser.process(site.db, frame)

    passing(now, [left, right], ["DL1CAB1234", "MH12DE0001"] * 3)
    passing(now + 10, [left], ["KA05MN7777"] * 3)
    passing(now + 20, [left], ["DL1CAB1234"] * 3)
    raised = {a.detail.split()[-1]: a.times for a in site.db.query(Alert)}
    assert raised == {"DL1CAB1234": 2, "MH12DE0001": 1, "KA05MN7777": 1}


@pytest.mark.parametrize(
    ("plate", "incomplete"),
    [
        ("DL1CAB1234", False),
        ("KA19P8488", False),
        ("WB052302", False),  # an old one without letters
        ("WB06F597", True),
        ("HR99ABV282", True),
        ("LJ384CR", False),  # not from India
        ("22BH1234AA", False),  # the series for all of India
    ],
)
def test_incomplete_indian_plates(plate, incomplete):
    assert service.incomplete(plate) is incomplete


@pytest.mark.parametrize(("indian", "stored"), [(True, "WB06F5977"), (False, "WB06F597")])
def test_an_incomplete_reading_does_not_count_in_india(site, indian, stored):
    said = iter([("WB06F597", 1.0)] * 3 + [("WB06F5977", 0.9)] * 20)
    analyser = CameraAnalyser(
        site.gate.id,
        False,
        lambda image, kinds: {"vehicle": rows([100, 50, 260, 210, 0.9])},
        None,
        ("vehicle",),
        lambda crop: next(said),
        indian,
    )
    for i in range(10):
        frame = Frame(np.zeros((240, 320, 3), np.uint8), time.time() - 30 + i / 2)
        analyser.process(site.db, frame)
    assert site.db.query(Sighting).one().plate == stored
