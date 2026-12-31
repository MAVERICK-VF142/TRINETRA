"""Compares how people look. Only numbers here, so that scripts/evaluate_reid.py measures the
same rules that the product uses."""

from collections import defaultdict

import numpy as np

# Chosen with scripts/evaluate_reid.py; see docs/AI_ENGINE.md.
MATCH = 0.65
SUGGEST = 0.55
# How many people a camera must have seen before half of its own look is taken away.
PEOPLE_FOR_HALF = 8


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
