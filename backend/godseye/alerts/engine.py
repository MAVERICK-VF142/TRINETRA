"""Decides, picture by picture, when a camera's rules apply. Knows nothing of the database."""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, time
from zoneinfo import ZoneInfo

from godseye.alerts.models import Rule, RuleKind
from godseye.vehicles.service import fold

Point = tuple[float, float]

LEFT_FOR = 3.0  # seconds outside an area before coming back counts as a new visit
THINNED_FOR = 10.0  # the same for a crowd
FORGET = 30.0  # seconds after which someone who is gone is forgotten
CLEAR = 0.01  # how far from a line, in fractions of the picture, someone is clearly on one side


@dataclass(frozen=True)
class Subject:
    sighting_id: uuid.UUID
    kind: str  # "person" or "vehicle"
    foot: Point  # where it touches the ground, as fractions of the picture


@dataclass(frozen=True)
class RuleSpec:
    id: uuid.UUID
    kind: RuleKind
    points: tuple[Point, ...] = ()
    people: bool = True
    vehicles: bool = False
    seconds: int | None = None
    count: int | None = None
    direction: str = "any"
    plates: frozenset[str] = frozenset()  # as "fold" makes them
    plate_mode: str = "listed"
    days: tuple[int, ...] = tuple(range(7))
    starts: time | None = None
    ends: time | None = None
    timezone: str = "UTC"

    @classmethod
    def of(cls, rule: Rule, timezone: str) -> "RuleSpec":
        return cls(
            id=rule.id,
            kind=RuleKind(rule.kind),
            points=tuple((x, y) for x, y in rule.points),
            people=rule.people,
            vehicles=rule.vehicles,
            seconds=rule.seconds,
            count=rule.count,
            direction=rule.direction,
            plates=frozenset(fold(p) for p in rule.plates or ()),
            plate_mode=rule.plate_mode or "listed",
            days=tuple(rule.days),
            starts=rule.starts,
            ends=rule.ends,
            timezone=timezone,
        )

    def active(self, at: float) -> bool:
        local = datetime.fromtimestamp(at, ZoneInfo(self.timezone))
        now, today = local.time(), local.weekday()
        if self.starts is None or self.ends is None:
            return today in self.days
        if self.starts < self.ends:
            return today in self.days and self.starts <= now < self.ends
        # Over midnight: the early hours belong to the day before.
        return (now >= self.starts and today in self.days) or (
            now < self.ends and (today - 1) % 7 in self.days
        )

    def watches(self, subject: Subject) -> bool:
        return self.vehicles if subject.kind == "vehicle" else self.people


def inside(point: Point, corners: tuple[Point, ...]) -> bool:
    if not corners:
        return True
    x, y = point
    result = False
    for (x1, y1), (x2, y2) in zip(corners, corners[1:] + corners[:1], strict=True):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            result = not result
    return result


def _cross(a: Point, b: Point, p: Point) -> float:
    """Above 0 when p is on the right of someone walking from a to b, as seen on screen."""
    return (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])


@dataclass
class _Visit:
    since: float
    last: float
    fired: bool = False


@dataclass
class _Memory:
    visits: dict[uuid.UUID | None, _Visit] = field(default_factory=dict)
    # The last place where someone was clearly on one side of the line.
    clear: dict[uuid.UUID, tuple[Point, float]] = field(default_factory=dict)


@dataclass(frozen=True)
class Fired:
    rule_id: uuid.UUID
    kind: RuleKind
    subjects: tuple[Subject, ...]


class Engine:
    def __init__(self) -> None:
        self._rules: dict[uuid.UUID, RuleSpec] = {}
        self._memory: dict[uuid.UUID, _Memory] = {}

    def set_rules(self, rules: list[RuleSpec]) -> None:
        """Rules that did not change keep what they know."""
        new = {r.id: r for r in rules}
        self._memory = {i: m for i, m in self._memory.items() if new.get(i) == self._rules[i]}
        self._rules = new

    def update(
        self,
        subjects: list[Subject],
        at: float,
        spoiled: bool = False,
        plates: dict[uuid.UUID, str] | None = None,
    ) -> tuple[list[Fired], set[uuid.UUID]]:
        """Returns the rules that apply from this picture on, and those that still do.
        ``spoiled``: the camera is covered or moved. ``plates``: those read just now."""
        fired, ongoing = [], set()
        for rule in self._rules.values():
            if not rule.active(at):
                self._memory.pop(rule.id, None)
                continue
            memory = self._memory.setdefault(rule.id, _Memory())
            watched = [s for s in subjects if rule.watches(s)]
            who, hit = [], False
            if rule.kind == RuleKind.TAMPER:
                hit = self._stay(memory, None, spoiled, at, rule.seconds, LEFT_FOR)
            elif rule.kind == RuleKind.PLATE:
                for s in subjects:
                    plate = (plates or {}).get(s.sighting_id)
                    if plate and (fold(plate) in rule.plates) == (rule.plate_mode == "listed"):
                        who.append(s)
            elif rule.kind == RuleKind.LINE:
                who = [s for s in watched if self._crossed(rule, memory, s, at)]
            elif rule.kind == RuleKind.CROWD:
                there = [s for s in watched if inside(s.foot, rule.points)]
                full = len(there) >= rule.count
                hit = self._stay(memory, None, full, at, rule.seconds or 2, THINNED_FOR)
                who = there if hit else []
            else:
                # Two pictures in a row, so that one misplaced outline is not enough.
                needed = rule.seconds or 0.01
                who = [
                    s
                    for s in watched
                    if self._stay(
                        memory, s.sighting_id, inside(s.foot, rule.points), at, needed, LEFT_FOR
                    )
                ]
            if who or (hit and rule.kind == RuleKind.TAMPER):
                fired.append(Fired(rule.id, rule.kind, tuple(who)))
            if any(v.fired and v.last == at for v in memory.visits.values()):
                ongoing.add(rule.id)
            memory.visits = {k: v for k, v in memory.visits.items() if at - v.last < FORGET}
            memory.clear = {k: v for k, v in memory.clear.items() if at - v[1] < FORGET}
        return fired, ongoing

    @staticmethod
    def _stay(
        memory: _Memory,
        key: uuid.UUID | None,
        there: bool,
        at: float,
        needed: float,
        gap: float,
    ) -> bool:
        """True once per visit, when it has lasted long enough."""
        visit = memory.visits.get(key)
        if visit and at - visit.last > gap:
            del memory.visits[key]
            visit = None
        if not there:
            return False
        if visit is None:
            memory.visits[key] = _Visit(at, at)
            return False
        visit.last = at
        if visit.fired or at - visit.since < needed:
            return False
        visit.fired = True
        return True

    @staticmethod
    def _crossed(rule: RuleSpec, memory: _Memory, subject: Subject, at: float) -> bool:
        a, b = rule.points
        now = _cross(a, b, subject.foot)
        length = ((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2) ** 0.5
        previous = memory.clear.get(subject.sighting_id)
        if abs(now) / length < CLEAR:
            if previous:
                memory.clear[subject.sighting_id] = (previous[0], at)
            return False
        memory.clear[subject.sighting_id] = (subject.foot, at)
        if previous is None:
            return False
        start = previous[0]
        if (_cross(a, b, start) > 0) == (now > 0):
            return False
        # The way walked must pass between the ends of the line, not around them.
        if (_cross(start, subject.foot, a) > 0) == (_cross(start, subject.foot, b) > 0):
            return False
        return rule.direction in ("any", "right" if now > 0 else "left")
