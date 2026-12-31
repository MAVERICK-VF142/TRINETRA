import uuid
from dataclasses import replace
from datetime import UTC, datetime, time

import pytest

from godseye.alerts.engine import Engine, RuleSpec, Subject, inside
from godseye.alerts.models import RuleKind

LEFT_HALF = ((0.0, 0.0), (0.5, 0.0), (0.5, 1.0), (0.0, 1.0))
UPRIGHT = ((0.5, 0.2), (0.5, 0.8))  # walked downwards, so its right is the left of the screen
A, B, C = (uuid.uuid4() for _ in range(3))


def rule(kind, points=LEFT_HALF, **more):
    return RuleSpec(id=uuid.uuid4(), kind=RuleKind(kind), points=points, **more)


def at(x, y=0.5, who=A, kind="person"):
    return Subject(who, kind, (x, y))


def play(spec, pictures, step=0.2, start=1_000_000.0):
    """The moments, in seconds, at which the rule fires. A picture is a list of subjects."""
    engine, hits = Engine(), []
    engine.set_rules([spec])
    for i, subjects in enumerate(pictures):
        fired, _ = engine.update(subjects, start + i * step)
        hits += [round(i * step, 1) for _ in fired]
    return hits


def test_inside():
    corner = ((0.0, 0.0), (1.0, 0.0), (0.0, 1.0))
    assert inside((0.2, 0.2), corner) and not inside((0.8, 0.8), corner)
    assert inside((0.9, 0.9), ())  # no corners: the whole picture


def test_entering_fires_once_per_visit():
    walk = [[at(0.9)]] * 3 + [[at(0.2)]] * 20
    assert play(rule("enter"), walk) == [0.8]
    briefly_out = walk + [[at(0.9)]] * 5 + [[at(0.2)]] * 5
    assert play(rule("enter"), briefly_out) == [0.8]
    back_later = walk + [[at(0.9)]] * 25 + [[at(0.2)]] * 5
    assert len(play(rule("enter"), back_later)) == 2


def test_one_stray_outline_is_ignored():
    assert play(rule("enter"), [[at(0.9)], [at(0.4)], [at(0.9)]] + [[at(0.9)]] * 20) == []


def test_only_what_the_rule_watches():
    car = [[at(0.2, kind="vehicle")]] * 5
    assert play(rule("enter"), car) == []
    assert len(play(rule("enter", people=False, vehicles=True), car)) == 1


def test_loitering_needs_the_whole_time():
    spec = rule("loiter", seconds=5)
    assert play(spec, [[at(0.2)]] * 24) == []
    assert play(spec, [[at(0.2)]] * 40) == [5.0]
    # Two people for half of the time each are not one who stays.
    assert play(spec, [[at(0.2)]] * 15 + [[at(0.2, who=B)]] * 15) == []


@pytest.mark.parametrize(
    ("direction", "path", "hits"),
    [
        ("any", (0.3, 0.7), 1),
        ("any", (0.7, 0.3), 1),
        ("right", (0.7, 0.3), 1),
        ("right", (0.3, 0.7), 0),
        ("left", (0.3, 0.7), 1),
    ],
)
def test_crossing_a_line(direction, path, hits):
    start, end = path
    walk = [[at(start + (end - start) * i / 20)] for i in range(21)]
    assert len(play(rule("line", UPRIGHT, direction=direction), walk)) == hits


def test_walking_around_the_line_or_standing_on_it_is_not_crossing():
    around = [(0.3, 0.5), (0.3, 0.9), (0.5, 0.95), (0.7, 0.9), (0.7, 0.5)]
    assert play(rule("line", UPRIGHT), [[at(x, y)] for x, y in around]) == []
    shaky = [[at(0.45)]] + [[at(0.495)], [at(0.505)]] * 10
    assert play(rule("line", UPRIGHT), shaky) == []


def test_crowd_fires_when_it_forms_and_again_only_after_it_thinned():
    spec = rule("crowd", count=3)
    three = [at(0.1), at(0.2, who=B), at(0.3, who=C)]
    assert play(spec, [three[:2]] * 50) == []
    assert play(spec, [three] * 100) == [2.0]
    flicker = [three] * 20 + [three[:2]] * 10 + [three] * 20
    assert len(play(spec, flicker)) == 1
    assert len(play(spec, [three] * 20 + [three[:2]] * 60 + [three] * 20)) == 2


def test_schedule_uses_the_sites_clock_and_runs_over_midnight():
    # Friday night only, in India, which is 5:30 ahead of UTC.
    night = rule("enter", days=(4,), starts=time(22), ends=time(6), timezone="Asia/Kolkata")

    def on(day, hour, minute=0):
        return night.active(datetime(2027, 1, day, hour, minute, tzinfo=UTC).timestamp())

    # 1 January 2027 is a Friday.
    assert not on(1, 16, 29) and on(1, 16, 30)  # 21:59 and 22:00
    assert on(2, 0, 29) and not on(2, 0, 30)  # Saturday 05:59 and 06:00
    assert not on(2, 17)  # Saturday night
    assert not on(1, 0)  # early Friday belongs to Thursday night
    office = replace(night, starts=time(9), ends=time(17))
    assert office.active(datetime(2027, 1, 1, 4, tzinfo=UTC).timestamp())


def test_changing_one_rule_leaves_the_others_alone():
    engine, kept, changed = Engine(), rule("loiter", seconds=5), rule("loiter", seconds=5)
    engine.set_rules([kept, changed])
    hits = []
    for i in range(35):
        if i == 15:
            engine.set_rules([kept, replace(changed, seconds=6)])
        hits += [f.rule_id for f in engine.update([at(0.2)], i * 0.2)[0]]
    assert hits == [kept.id]
