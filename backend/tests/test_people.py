import uuid
from datetime import timedelta

import numpy as np
import pytest

from godseye.cameras.models import Camera
from godseye.core.db import utcnow
from godseye.people import service
from godseye.people.models import LiveBoxes, Person, Sighting

REASON = "Following intruders between the two gates"


def look(seed, noise=0.0, other=0):
    """A made-up appearance. The same seed gives a similar vector; noise makes it differ."""
    base = np.random.default_rng(seed).normal(size=768)
    base /= np.linalg.norm(base)
    extra = np.random.default_rng(1000 + other).normal(size=768)
    mixed = base + noise * extra / np.linalg.norm(extra)
    return (mixed / np.linalg.norm(mixed)).astype(np.float32)


@pytest.fixture
def site(world):
    world.site.reid_enabled = True
    world.gate, world.yard = (
        Camera(site=world.site, name=name, source_type="file", source_ref="a.mp4", enabled=True)
        for name in ("Gate", "Yard")
    )
    world.annex = Camera(site=world.site2, name="Annex", source_type="file", source_ref="a.mp4")
    world.db.add_all([world.gate, world.yard, world.annex])
    world.db.commit()
    return world


def see(world, camera, vector, minutes_ago=0.0, lasting=0.5):
    start = utcnow() - timedelta(minutes=minutes_ago)
    sighting = Sighting(
        id=uuid.uuid4(),
        camera_id=camera.id,
        started_at=start,
        ended_at=start + timedelta(minutes=lasting),
        picture=b"\xff\xd8jpeg",
    )
    world.db.add(sighting)
    world.db.flush()
    person = service.identify(world.db, sighting, vector)
    world.db.commit()
    return sighting, person


def test_same_look_on_another_camera_is_the_same_person(site):
    _, first = see(site, site.gate, look(1), 10)
    again, second = see(site, site.yard, look(1, 0.3), 5)
    _, stranger = see(site, site.yard, look(2), 3)
    assert first.id == second.id and again.match_score > service.MATCH
    assert (first.number, stranger.number) == (1, 2)


def test_unclear_match_is_only_suggested(site):
    _, first = see(site, site.gate, look(1), 10)
    # Halfway between the two limits.
    aim = (service.MATCH + service.SUGGEST) / 2
    sighting, person = see(site, site.yard, look(1, (1 / aim**2 - 1) ** 0.5), 5)
    assert person.id != first.id
    assert sighting.suggested_person_id == first.id
    assert service.SUGGEST <= sighting.suggested_score < service.MATCH


def test_the_look_of_a_camera_is_taken_away(site):
    """One camera with a strong colour of its own, which everybody on it seems to share."""

    def tinted(seed):
        mixed = look(seed) + 1.2 * look(999)
        return mixed / np.linalg.norm(mixed)

    for i in range(20):
        see(site, site.gate, look(i), 100 - i)
        _, person = see(site, site.yard, tinted(100 + i), 50 - i)
    assert person.number == 40  # nobody was taken for another because of the tint
    again, same = see(site, site.yard, tinted(5), 1)
    assert same.number == 11 and again.match_score > service.MATCH


def test_somebody_who_is_always_there_is_not_taken_for_the_look_of_a_camera(site):
    _, owner = see(site, site.gate, look(1), 60)
    for i in range(10):
        _, person = see(site, site.gate, look(1, 0.3, other=i), 50 - i)
        assert person.id == owner.id
    _, person = see(site, site.yard, look(1, 0.3), 5)
    assert person.id == owner.id


def test_two_people_in_one_picture_are_never_the_same(site):
    _, first = see(site, site.gate, look(1), 5)
    _, twin = see(site, site.gate, look(1), 5)
    assert first.id != twin.id


def test_people_are_not_matched_between_sites(site):
    _, here = see(site, site.gate, look(1), 10)
    _, there = see(site, site.annex, look(1), 5)
    assert here.id != there.id and there.number == 1


def test_operator_follows_and_corrects(site):
    sighting, person = see(site, site.gate, look(1), 10)
    wrong, _ = see(site, site.yard, look(1, 0.2), 5)
    operator = site.as_("operator")

    [listed] = operator.get("/api/v1/persons").json()
    assert (listed["sightings"], listed["cameras"]) == (2, 2)
    detail = operator.get(f"/api/v1/persons/{person.id}").json()
    assert [s["camera_name"] for s in detail["path"]] == ["Gate", "Yard"]
    assert "vector" not in str(detail)
    picture = operator.get(f"/api/v1/sightings/{sighting.id}/picture")
    assert picture.content == b"\xff\xd8jpeg"

    split = operator.post(f"/api/v1/sightings/{wrong.id}/split").json()
    assert split["number"] == 2
    only = operator.post(f"/api/v1/sightings/{wrong.id}/split")
    assert only.json()["error"]["code"] == "only_sighting"
    [similar] = operator.get(f"/api/v1/persons/{person.id}/similar").json()
    assert similar["number"] == 2 and similar["score"] > 0.9

    merged = operator.post(
        f"/api/v1/persons/{split['id']}/merge", json={"into_id": str(person.id)}
    ).json()
    assert (merged["number"], merged["sightings"]) == (1, 2)
    assert operator.get(f"/api/v1/persons/{split['id']}").status_code == 404

    actions = {e["action"] for e in site.as_("auditor").get("/api/v1/audit").json()}
    assert {"person.viewed", "person.searched", "person.split", "person.merged"} <= actions


@pytest.mark.parametrize(
    ("who", "status"), [("viewer", 403), ("auditor", 403), ("other_admin", 404)]
)
def test_who_may_look_people_up(site, who, status):
    sighting, person = see(site, site.gate, look(1), 5)
    client = site.as_(who)
    assert client.get(f"/api/v1/persons/{person.id}").status_code == status
    assert client.get(f"/api/v1/persons/{person.id}/similar").status_code == status
    assert client.get(f"/api/v1/sightings/{sighting.id}/picture").status_code == status
    assert client.post(f"/api/v1/sightings/{sighting.id}/split").status_code == status
    assert client.delete(f"/api/v1/persons/{person.id}").status_code in (403, 404)


def test_merge_stays_within_a_site(site):
    _, here = see(site, site.gate, look(1), 10)
    _, there = see(site, site.annex, look(1), 5)
    admin = site.as_("org_admin")
    response = admin.post(f"/api/v1/persons/{here.id}/merge", json={"into_id": str(there.id)})
    assert response.status_code == 422


def test_switching_off_erases_everyone(site):
    sighting, _ = see(site, site.gate, look(1), 5)
    see(site, site.annex, look(1), 5)
    url = f"/api/v1/sites/{site.site.id}/reidentification"
    body = {"enabled": False, "reason": REASON}
    assert site.as_("site_admin").put(url, json=body).status_code == 403
    assert site.as_("org_admin").put(url, json=body).status_code == 200
    site.db.expire_all()
    assert site.db.query(Person).filter_by(site_id=site.site.id).count() == 0
    kept = site.db.get(Sighting, sighting.id)
    assert (kept.person_id, kept.vector, kept.picture) == (None, None, None)
    assert site.db.query(Person).count() == 1  # the other site is untouched


def test_erasing_and_expiry(site):
    _, old = see(site, site.gate, look(1), 60 * 25)
    recent_sighting, recent = see(site, site.gate, look(2), 60)
    _, erased = see(site, site.gate, look(3), 30)
    erased_id, old_id = erased.id, old.id
    assert site.as_("operator").delete(f"/api/v1/persons/{erased_id}").status_code == 403
    assert site.as_("org_admin").delete(f"/api/v1/persons/{erased_id}").status_code == 204
    service.forget_expired(site.db)
    site.db.commit()
    site.db.expire_all()
    assert site.db.get(Person, old_id) is None and site.db.get(Person, erased_id) is None
    assert site.db.query(Sighting).one().id == recent_sighting.id
    assert site.db.get(Person, recent.id)


def test_live_boxes_name_people_only_to_those_allowed(site):
    sighting, person = see(site, site.gate, look(1))
    site.gate.detect_people = True
    boxes = [{"box": [0.1, 0.2, 0.3, 0.9], "sighting_id": str(sighting.id)}]
    site.db.add(LiveBoxes(camera_id=site.gate.id, at=utcnow(), boxes=boxes))
    site.db.commit()
    url = f"/api/v1/cameras/{site.gate.id}/detections"
    assert site.as_("operator").get(url).json()["boxes"][0]["person"]["number"] == person.number
    assert site.as_("viewer").get(url).json()["boxes"][0]["person"] is None
    assert site.as_("auditor").get(url).status_code == 403
    site.db.query(LiveBoxes).update({"at": utcnow() - timedelta(minutes=1)})
    site.db.commit()
    assert site.as_("viewer").get(url).json() == {"at": None, "boxes": []}


def test_detection_is_off_until_a_manager_turns_it_on(site):
    url = f"/api/v1/cameras/{site.gate.id}"
    assert site.as_("viewer").get(url).json()["detect_people"] is False
    assert site.as_("operator").patch(url, json={"detect_people": True}).status_code == 403
    changed = site.as_("site_admin").patch(url, json={"detect_people": True})
    assert changed.json()["detect_people"] is True
