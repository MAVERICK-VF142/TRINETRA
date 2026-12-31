import numpy as np
from sqlalchemy import event
from test_people import look, see, site  # noqa: F401

from godseye.people import gallery, matching, service
from godseye.people.models import Person, Sighting


def test_scores_for_everybody_at_once_are_the_same_as_one_by_one():
    rng = np.random.default_rng(0)
    owner, scores = rng.integers(0, 40, 300), rng.random(300)
    owner[owner == 7] = 8  # somebody without any score
    together = matching.best_agreement(scores, owner, 40)
    for person in set(owner):
        assert np.isclose(together[person], matching.agreement(list(scores[owner == person])))
    assert together[7] == 0


def test_known_people_are_read_only_once(site):  # noqa: F811
    see(site, site.gate, look(1), 30)
    asked = []

    def note(conn, cursor, statement, *_):
        if "row_number" in statement:
            asked.append(statement)

    engine = site.db.get_bind()
    event.listen(engine, "before_cursor_execute", note)
    try:
        for i in range(5):
            _, person = see(site, site.yard, look(1, 0.2, i), 20 - i)
            assert person.number == 1
        assert not asked
        _, other = see(site, site.gate, look(2), 5)
        site.as_("operator").post(
            f"/api/v1/persons/{other.id}/merge", json={"into_id": str(person.id)}
        )
        gone = other.id
        _, same = see(site, site.yard, look(1, 0.1), 2)
        _, someone = see(site, site.yard, look(2, 0.1), 1)
        assert same.id == person.id and someone.id != gone
        assert len(asked) == 1  # for the merge, and not again
    finally:
        event.remove(engine, "before_cursor_execute", note)


def test_erased_people_are_not_recognised_from_memory(site):  # noqa: F811
    _, person = see(site, site.gate, look(1), 30)
    gone = person.id
    service.erase(site.db, person)
    site.db.commit()
    _, again = see(site, site.yard, look(1, 0.1), 5)
    assert again.id != gone and again.number == 2


def test_what_was_undone_is_not_matched(site):  # noqa: F811
    """The memory noted somebody, and then the database did not keep them."""
    see(site, site.gate, look(1), 30)
    ghost = service.galleries.of(site.db, site.site.id, site.site.people_version)
    ghost.add(site.org.id, site.gate.id, look(2))  # an id that belongs to nobody
    _, person = see(site, site.yard, look(2, 0.1), 5)
    assert person.number == 2


def test_only_the_latest_looks_are_kept(site, monkeypatch):  # noqa: F811
    monkeypatch.setattr(gallery, "LOOKS_KEPT", 3)
    for i in range(6):
        see(site, site.gate, look(1, 0.1, i), 30 - i)
    see(site, site.yard, look(1, 0.1, 9), 5)
    assert len(gallery.Gallery(site.db, site.site.id, 0)) == 4
    assert site.db.query(Sighting).count() == 7 and site.db.query(Person).count() == 1


def test_switching_off_empties_the_memory(site):  # noqa: F811
    see(site, site.gate, look(1), 30)
    held = service.galleries
    assert site.site.id in held._sites
    held.keep_only(set())
    assert not held._sites
