"""Follows people within one camera, by movement alone.

The method is ByteTrack (Zhang et al., 2022): match confident detections first, then use the
doubtful ones only to keep existing tracks alive, for example while someone is half hidden.
"""

from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import linear_sum_assignment

HIGH, NEW_TRACK = 0.5, 0.6


def overlap(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Intersection over union of every box in ``a`` with every box in ``b``."""
    top = np.maximum(a[:, None, :2], b[None, :, :2])
    bottom = np.minimum(a[:, None, 2:4], b[None, :, 2:4])
    shared = (bottom - top).clip(0).prod(2)
    areas = [(x[:, 2:4] - x[:, :2]).prod(1) for x in (a, b)]
    return shared / np.maximum(areas[0][:, None] + areas[1][None] - shared, 1e-9)


@dataclass
class Track:
    id: int
    box: np.ndarray  # x1, y1, x2, y2 as last seen
    score: float
    started: float
    seen: float
    hits: int = 1
    # For detections that also have a class: how often it was which, weighed by the score.
    votes: dict[int, float] = field(default_factory=dict)
    # Kalman filter over centre, width and height, and their speed per second.
    mean: np.ndarray = field(default=None, repr=False)
    spread: np.ndarray = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self.mean = np.concatenate((_centre(self.box), np.zeros(4)))
        size = self.box[3] - self.box[1]
        self.spread = np.diag(np.r_[np.full(4, size / 10), np.full(4, size)] ** 2)

    @property
    def confirmed(self) -> bool:
        return self.hits >= 3

    def predict(self, dt: float) -> None:
        size = max(self.mean[3], 1)
        step = np.eye(8)
        step[:4, 4:] = np.eye(4) * dt
        self.mean = step @ self.mean
        noise = np.diag(np.r_[np.full(4, size / 20), np.full(4, size / 4)] ** 2) * max(dt, 1e-3)
        self.spread = step @ self.spread @ step.T + noise

    def update(self, detection: np.ndarray, at: float) -> None:
        noise = np.eye(4) * (max(self.mean[3], 1) / 20) ** 2
        gain = self.spread[:, :4] @ np.linalg.inv(self.spread[:4, :4] + noise)
        self.mean = self.mean + gain @ (_centre(detection[:4]) - self.mean[:4])
        self.spread = self.spread - gain @ self.spread[:4]
        self.box, self.score, self.seen = detection[:4].copy(), float(detection[4]), at
        self.hits += 1
        self.vote(detection)

    def vote(self, detection: np.ndarray) -> None:
        if len(detection) > 5:
            kind = int(detection[5])
            self.votes[kind] = self.votes.get(kind, 0.0) + float(detection[4])

    @property
    def expected(self) -> np.ndarray:
        centre, size = self.mean[:2], self.mean[2:4].clip(1)
        return np.concatenate((centre - size / 2, centre + size / 2))


def _centre(box: np.ndarray) -> np.ndarray:
    return np.concatenate(((box[:2] + box[2:4]) / 2, box[2:4] - box[:2]))


class Tracker:
    def __init__(self, keep_lost: float = 2.0) -> None:
        self.keep_lost = keep_lost  # seconds
        self.tracks: list[Track] = []
        self._next_id = 1
        self._at: float | None = None

    def update(self, detections: np.ndarray, at: float) -> tuple[list[Track], list[Track]]:
        """Take the detections of one frame at time ``at`` (seconds). Returns the confirmed
        tracks seen in this frame, and those that have just ended."""
        dt = 0.0 if self._at is None else max(at - self._at, 0.0)
        previous, self._at = self._at, at
        for track in self.tracks:
            track.predict(dt)
        strong = detections[detections[:, 4] >= HIGH]
        weak = detections[detections[:, 4] < HIGH]

        unmatched, strong_left = self._match(self.tracks, strong, 0.2, at)
        recent = [t for t in unmatched if t.seen == previous]
        self._match(recent, weak, 0.5, at)
        for detection in strong_left:
            if detection[4] >= NEW_TRACK:
                self.tracks.append(
                    Track(self._next_id, detection[:4].copy(), float(detection[4]), at, at)
                )
                self.tracks[-1].vote(detection)
                self._next_id += 1

        def alive(t: Track) -> bool:
            # One that was never confirmed is dropped as soon as it is missed.
            return t.seen == at or (t.confirmed and at - t.seen <= self.keep_lost)

        ended = [t for t in self.tracks if t.confirmed and not alive(t)]
        self.tracks = [t for t in self.tracks if alive(t)]
        return [t for t in self.tracks if t.confirmed and t.seen == at], ended

    @staticmethod
    def _match(
        tracks: list[Track], detections: np.ndarray, least: float, at: float
    ) -> tuple[list[Track], np.ndarray]:
        if not tracks or not len(detections):
            return list(tracks), detections
        shared = overlap(np.stack([t.expected for t in tracks]), detections)
        rows, cols = linear_sum_assignment(-shared)
        pairs = [(r, c) for r, c in zip(rows, cols, strict=True) if shared[r, c] >= least]
        for r, c in pairs:
            tracks[r].update(detections[c], at)
        used_rows, used_cols = {r for r, _ in pairs}, {c for _, c in pairs}
        left = [i for i in range(len(detections)) if i not in used_cols]
        return [t for i, t in enumerate(tracks) if i not in used_rows], detections[left]
