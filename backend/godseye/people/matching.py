"""Compares how people look. Only numbers here, so that scripts/evaluate_reid.py measures the
same rules that the product uses."""

from collections import defaultdict

import numpy as np

# Chosen with scripts/evaluate_reid.py; see docs/AI_ENGINE.md.
MATCH = 0.65
SUGGEST = 0.55
# How many people a camera must have seen before half of its own look is taken away.
PEOPLE_FOR_HALF = 8
# How alike two groups of sightings must be, on average, for the second look to join them.
JOIN = 0.70


def agreement(scores: list[float]) -> float:
    """How well a new sighting fits a person, from its likeness to each earlier sighting.
    Uses the best three, so that one bad picture cannot decide alone."""
    return float(np.mean(sorted(scores)[-3:]))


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


def groups(alike: np.ndarray, apart: np.ndarray, together: list, limit: float = JOIN) -> list[int]:
    """The second look: which sightings are one person, judging all of them at once.

    The two groups that are most alike on average are joined, again and again. ``apart`` marks
    pairs that cannot be the same person; groups holding such a pair never join. Sightings
    with the same value in ``together``, other than None, are one person whatever else holds.
    Returns a group number for each sighting."""
    n = len(alike)
    never = -9.0
    label = np.arange(n)
    first: dict = {}
    for i, value in enumerate(together):
        if value is not None:
            label[i] = first.setdefault(value, i)
    # Sums over pairs, so that joining two groups is adding two rows.
    heads = np.unique(label)
    member = (label[None, :] == heads[:, None]).astype(np.float32)
    total = member @ alike.astype(np.float32) @ member.T
    barred = (member @ apart.astype(np.float32) @ member.T) > 0
    size = member.sum(1)
    label = np.searchsorted(heads, label)
    mean = total / (size[:, None] * size[None, :])
    mean[barred] = never
    np.fill_diagonal(mean, never)
    nearest = mean.argmax(1) if len(heads) else np.zeros(0, int)
    best = mean[np.arange(len(heads)), nearest]
    while len(heads) > 1:
        i = int(best.argmax())
        if best[i] < limit:
            break
        j = int(nearest[i])
        total[i] += total[j]
        total[:, i] += total[:, j]
        barred[i] |= barred[j]
        barred[:, i] |= barred[:, j]
        size[i] += size[j]
        label[label == j] = i
        mean[j], mean[:, j], barred[j], barred[:, j] = never, never, True, True
        row = np.where(barred[i], never, total[i] / (size[i] * size))
        row[i] = never
        mean[i] = mean[:, i] = row
        best[j] = never
        # Only rows whose nearest was one of the two must look again.
        for k in np.flatnonzero((nearest == i) | (nearest == j) | (np.arange(len(size)) == i)):
            if k != j:
                nearest[k] = mean[k].argmax()
                best[k] = mean[k, nearest[k]]
        better = row > best
        nearest[better], best[better] = i, row[better]
    return np.unique(label, return_inverse=True)[1].tolist()
