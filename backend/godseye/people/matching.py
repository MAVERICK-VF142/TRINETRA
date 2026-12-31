"""Compares how people look. Only numbers here, so that scripts/evaluate_reid.py measures the
same rules that the product uses."""

from collections import Counter, defaultdict

import numpy as np

# Chosen with scripts/evaluate_reid.py; see docs/AI_ENGINE.md.
MATCH = 0.65
SUGGEST = 0.55
# How many people a camera must have seen before half of its own look is taken away.
PEOPLE_FOR_HALF = 8
# How alike two groups of sightings must be, on average, for the second look to join them.
JOIN = 0.70
# Two groups are different people when more than this share of the smaller one was in a picture
# together with the other. Not a single time: the tracker sometimes outlines somebody twice.
CLASH = 0.2
# Sightings that already share a number count as this much more alike, so that numbers do not
# change back and forth when the evidence is about equal.
KEEP = 0.05


def agreement(scores: list[float]) -> float:
    """How well a new sighting fits a person, from its likeness to each earlier sighting.
    Uses the best three, so that one bad picture cannot decide alone."""
    return float(np.mean(sorted(scores)[-3:]))


def best_agreement(scores: np.ndarray, owner: np.ndarray, people: int) -> np.ndarray:
    """``agreement`` for everybody at once. ``owner`` says whose each score is."""
    order = np.lexsort((-scores, owner))
    owner = owner[order]
    place = np.arange(len(owner)) - np.searchsorted(owner, owner)
    top = place < 3
    total = np.bincount(owner[top], scores[order][top], minlength=people)
    return total / np.maximum(np.bincount(owner[top], minlength=people), 1)


def camera_looks(vectors: np.ndarray, cameras: list, people: list) -> dict:
    """What each camera adds to everybody it shows, through its light, colours and angle.

    That is how the average person on it differs from the average person at the site. Everyone
    counts once per camera, and little is taken away until a camera has seen many people:
    otherwise the look of somebody who is always there would be taken for the camera's own."""
    rows: dict = defaultdict(lambda: defaultdict(list))
    for i, (camera, person) in enumerate(zip(cameras, people, strict=True)):
        rows[camera][person].append(i)
    if len(rows) < 2:
        return {}
    average = {
        camera: np.mean([vectors[i].mean(0) for i in seen.values()], axis=0)
        for camera, seen in rows.items()
    }
    site = np.mean(list(average.values()), axis=0)
    return {
        camera: (average[camera] - site) * len(seen) / (len(seen) + PEOPLE_FOR_HALF)
        for camera, seen in rows.items()
    }


def without_look(vectors: np.ndarray, cameras: list, looks: dict) -> np.ndarray:
    if not looks:
        return vectors
    nothing = np.zeros(vectors.shape[1], np.float32)
    rest = vectors - np.stack([looks.get(c, nothing) for c in cameras])
    return rest / np.maximum(np.linalg.norm(rest, axis=1, keepdims=True), 1e-12)


def groups(
    alike: np.ndarray,
    apart: np.ndarray,
    together: list,
    limit: float = JOIN,
    never: np.ndarray | None = None,
    clash: float = CLASH,
) -> list[int]:
    """The second look: which sightings are one person, judging all of them at once.

    The two groups that are most alike on average are joined, again and again. ``apart`` marks
    pairs that were in one picture; groups with many such pairs do not join. Groups holding a
    pair marked in ``never`` do not join at all. Sightings with the same value in
    ``together``, other than None, are one person whatever else holds.
    Returns a group number for each sighting."""
    n = len(alike)
    out = -9.0
    label = np.arange(n)
    first: dict = {}
    for i, value in enumerate(together):
        if value is not None:
            label[i] = first.setdefault(value, i)
    # Sums over pairs, so that joining two groups is adding two rows.
    heads = np.unique(label)
    member = (label[None, :] == heads[:, None]).astype(np.float32)
    total = member @ alike.astype(np.float32) @ member.T
    # Whatever was ruled out counts as if everybody had clashed.
    clashes = apart.astype(np.float32) + (0 if never is None else never.astype(np.float32) * n)
    clashes = member @ clashes @ member.T
    size = member.sum(1)
    label = np.searchsorted(heads, label)
    mean = total / (size[:, None] * size[None, :])
    mean[clashes > clash * np.minimum(size[:, None], size)] = out
    np.fill_diagonal(mean, out)
    gone = np.zeros(len(heads), bool)
    nearest = mean.argmax(1) if len(heads) else np.zeros(0, int)
    best = mean[np.arange(len(heads)), nearest]
    while len(heads) > 1:
        i = int(best.argmax())
        if best[i] < limit:
            break
        j = int(nearest[i])
        total[i] += total[j]
        total[:, i] += total[:, j]
        clashes[i] += clashes[j]
        clashes[:, i] += clashes[:, j]
        size[i] += size[j]
        label[label == j] = i
        gone[j] = True
        mean[j] = mean[:, j] = out
        row = total[i] / (size[i] * size)
        row[gone | (clashes[i] > clash * np.minimum(size[i], size))] = out
        row[i] = out
        mean[i] = mean[:, i] = row
        best[j] = out
        # Only rows whose nearest was one of the two must look again.
        for k in np.flatnonzero((nearest == i) | (nearest == j) | (np.arange(len(size)) == i)):
            if k != j:
                nearest[k] = mean[k].argmax()
                best[k] = mean[k, nearest[k]]
        better = row > best
        nearest[better], best[better] = i, row[better]
    return np.unique(label, return_inverse=True)[1].tolist()


def second_look(
    vectors: np.ndarray,
    cameras: list,
    people: list,
    settled: np.ndarray,
    apart: np.ndarray,
    together: list | None = None,
    never: np.ndarray | None = None,
) -> tuple[list[int], np.ndarray]:
    """Groups the sightings, and tells how alike all of them are. ``settled`` marks those whose
    number comes from an earlier second look; the others are judged as if they had none."""
    known = [p if s else (i,) for i, (p, s) in enumerate(zip(people, settled, strict=True))]
    rest = without_look(vectors, cameras, camera_looks(vectors, cameras, known))
    alike = rest @ rest.T
    code: dict = {}
    number = np.array([code.setdefault(k, len(code)) for k in known])
    kept = alike + KEEP * (number[:, None] == number)
    return groups(kept, apart, together or [None] * len(people), never=never), alike


def keep_numbers(found: list[int], people: list, rank: dict, sure: set | frozenset = frozenset()):
    """Which person each group stays: the one most of it was, those in ``sure`` before all
    others, and the lowest ``rank`` if equal. Groups that are left out need a new number."""
    count = Counter(zip(found, people, strict=True))
    claims = sorted(count, key=lambda c: (c[1] not in sure, -count[c], rank[c[1]], c[0]))
    owner: dict = {}
    taken = set()
    for group, person in claims:
        if group not in owner and person not in taken:
            owner[group] = person
            taken.add(person)
    return owner
