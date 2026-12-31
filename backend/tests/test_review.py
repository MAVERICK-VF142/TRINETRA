import numpy as np
import pytest
from sqlalchemy import update
from test_people import look, see, site  # noqa: F401

from godseye.core.db import new_session, utcnow
from godseye.people import matching, review, service
from godseye.people.models import Person, Sighting


def numbers(world, *sightings):
    world.db.expire_all()
    return [s.person.number for s in sightings]


def give(world, sighting, person):
    """As if the first look had decided this."""
    world.db.get(Sighting, sighting.id).person_id = person.id
    world.db.commit()


def again(world):
    moved = review.review(world.db, world.site.id)
    world.db.expire_all()
    return moved


def test_groups_follow_average_likeness():
    a, b = look(1), look(2)
    v = np.stack([a, look(1, 0.3, 1), b, look(2, 0.3, 2), look(1, 0.3, 3)])
    nobody, free = np.zeros((5, 5), bool), [None] * 5
    assert matching.groups(v @ v.T, nobody, free) == [0, 0, 1, 1, 0]
    apart = nobody.copy()
    apart[0, 1] = apart[1, 0] = True  # seen side by side
    found = matching.groups(v @ v.T, apart, free)
    assert found[0] != found[1] and found[2] == found[3]
    # Said to be one person, although they look nothing alike.
    found = matching.groups(v @ v.T, nobody, ["x", None, "x", None, None])
    assert found[0] == found[2]
    assert matching.groups(np.zeros((0, 0), np.float32), np.zeros((0, 0), bool), []) == []


def test_one_tracking_mistake_does_not_keep_a_person_in_two():
    v = np.stack([look(1, 0.75, i) for i in range(12)])
    alike, apart, free = v @ v.T, np.zeros((12, 12), bool), [None] * 12
    alike[:6, :6] += 0.2  # two views, each more alike in itself
    alike[6:, 6:] += 0.2
    limit = float(alike[:6, 6:].mean()) - 0.02
    apart[0, 7] = apart[7, 0] = True  # outlined twice for a moment
    assert len(set(matching.groups(alike, apart, free, limit))) == 1
    ruled_out = apart.copy()  # but what an operator says counts always
    assert len(set(matching.groups(alike, apart, free, limit, never=ruled_out))) == 2
    for i in range(6):
        apart[i, i + 6] = apart[i + 6, i] = True  # side by side every time
    assert len(set(matching.groups(alike, apart, free, limit))) == 2


def test_groups_are_the_same_as_a_plain_calculation():
    rng = np.random.default_rng(3)
    v = np.repeat(rng.normal(size=(12, 16)), 4, 0) + rng.normal(size=(48, 16)) * 0.7
    v = (v / np.linalg.norm(v, axis=1, keepdims=True)).astype(np.float32)
    apart = np.triu(rng.random((48, 48)) < 0.05, 1)
    apart |= apart.T
    alike, sets = v @ v.T, [{i} for i in range(48)]
    while True:
        best = max(
            (
                (np.mean([alike[i, j] for i in a for j in b]), x, y)
                for x, a in enumerate(sets)
                for y, b in enumerate(sets[:x])
                if not any(apart[i, j] for i in a for j in b)
            ),
            default=(-1, 0, 0),
        )
        if best[0] < 0.6:
            break
        sets[best[2]] |= sets.pop(best[1])
    found = matching.groups(alike, apart, [None] * 48, 0.6, clash=0)
    assert {frozenset(np.flatnonzero(np.array(found) == g)) for g in set(found)} == set(
        map(frozenset, sets)
    )


def test_two_numbers_of_one_person_become_one(site):  # noqa: F811
    first, person = see(site, site.gate, look(1), 30)
    second, _ = see(site, site.yard, look(2), 20)
    other = service.new_person(site.db, site.site)
    third, _ = see(site, site.yard, look(1, 0.2), 10)
    give(site, third, other)
    gone = other.id
    assert again(site) == 1
    assert numbers(site, first, second, third) == [1, 2, 1]
    assert site.db.get(Person, gone) is None
    assert third.match_score > 0.9
    assert again(site) == 0  # and it stays that way


def test_one_number_of_two_people_becomes_two(site):  # noqa: F811
    a1, person = see(site, site.gate, look(1), 30)
    a2, _ = see(site, site.yard, look(1, 0.2), 20)
    b, _ = see(site, site.yard, look(2), 10)
    give(site, b, person)
    again(site)
    one, two, three = numbers(site, a1, a2, b)
    assert one == two == 1 and three != 1


def test_two_people_in_one_picture_stay_two(site):  # noqa: F811
    left, _ = see(site, site.gate, look(1), 5, lasting=2)
    right, _ = see(site, site.gate, look(1, 0.1), 5, lasting=2)
    assert again(site) == 0
    assert len(set(numbers(site, left, right))) == 2


def test_an_operator_has_the_last_word(site):  # noqa: F811
    """Neither joined again after a split, nor split again after a merge."""
    operator = site.as_("operator")
    a, person = see(site, site.gate, look(1), 30)
    twin, _ = see(site, site.yard, look(1, 0.1), 20)
    assert numbers(site, a, twin) == [1, 1]
    operator.post(f"/api/v1/sightings/{twin.id}/split")
    assert numbers(site, a, twin) == [1, 2]
    again(site)
    assert numbers(site, a, twin) == [1, 2]

    changed, stranger = see(site, site.yard, look(5), 10)  # the same person in other clothes
    body = {"into_id": str(person.id)}
    assert operator.post(f"/api/v1/persons/{stranger.id}/merge", json=body).status_code == 200
    again(site)
    assert numbers(site, a, twin, changed) == [1, 2, 1]


def test_a_correction_during_the_calculation_wins(site, monkeypatch):  # noqa: F811
    a, person = see(site, site.gate, look(1), 30)
    b, _ = see(site, site.yard, look(2), 20)
    give(site, b, person)
    judge = review.judge

    def slow(rows):
        site.as_("operator").post(f"/api/v1/sightings/{b.id}/split")
        return judge(rows)

    monkeypatch.setattr(review, "judge", slow)
    assert again(site) == 0
    assert len(set(numbers(site, a, b))) == 2


@pytest.mark.parametrize("on", [True, False])
def test_only_where_it_is_on(site, on):  # noqa: F811
    a, person = see(site, site.gate, look(1), 30)
    b, _ = see(site, site.yard, look(2), 20)
    give(site, b, person)
    site.site.reid_enabled = on
    site.db.commit()
    review.Reviewer().step(site.db)
    assert len(set(numbers(site, a, b))) == (2 if on else 1)


def test_live_detection_is_never_kept_waiting(site, monkeypatch):  # noqa: F811
    """The process that watches the cameras holds a sighting and wants the site. The second
    look must give way; otherwise the database would have to stop one of the two."""
    a, person = see(site, site.gate, look(1), 30)
    b, _ = see(site, site.yard, look(2), 20)
    give(site, b, person)
    monkeypatch.setattr(review, "TRIES", 2)
    with new_session() as camera:
        camera.execute(update(Sighting).where(Sighting.id == b.id).values(ended_at=utcnow()))
        assert again(site) == 0
        service.lock_site(camera, site.site.id)  # free again at once
        camera.commit()
    assert again(site) == 1
    assert len(set(numbers(site, a, b))) == 2


def test_numbers_do_not_change_when_the_evidence_is_equal():
    """Two views that are just too different to join stay joined once they were."""
    v = np.stack([look(1), look(1, 0.98)])
    assert matching.JOIN - matching.KEEP < v[0] @ v[1] < matching.JOIN + 0.02
    v[1] = look(1, 1.05)
    assert matching.JOIN - matching.KEEP < v[0] @ v[1] < matching.JOIN
    apart, cameras = np.zeros((2, 2), bool), ["gate", "gate"]
    settled = np.array([True, True])
    assert matching.second_look(v, cameras, ["p", "p"], settled, apart)[0] == [0, 0]
    assert matching.second_look(v, cameras, ["p", "q"], settled, apart)[0] == [0, 1]
    assert matching.second_look(v, cameras, ["p", "p"], ~settled, apart)[0] == [0, 1]


def test_who_keeps_the_number():
    rank = {"a": 1, "b": 2, "c": 3}
    keep = matching.keep_numbers
    assert keep([0, 0, 0, 1], ["b", "b", "a", "a"], rank) == {0: "b", 1: "a"}
    assert keep([0, 0], ["b", "a"], rank) == {0: "a"}
    assert keep([0, 0, 0], ["a", "a", "c"], rank, {"c"}) == {0: "c"}
    assert keep([0, 0, 1], ["a", "a", "a"], rank) == {0: "a"}
