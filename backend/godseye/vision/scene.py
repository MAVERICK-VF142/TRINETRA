"""Notices when a camera is covered, or no longer shows what it usually does."""

from collections import deque

import cv2
import numpy as np

SIZE = (160, 90)
EVERY = 1.0  # seconds between looks
RECENT = 10  # looks whose middle value is judged, so that passers-by disappear
FADE = 300.0  # seconds over which the usual view follows slow changes, such as dusk
NEW_VIEW = 600.0  # seconds after which a changed view becomes the usual one
PAUSE = 60.0  # after a longer time without pictures, the view is learned again
PLAIN = 0.004  # a view with less detail, such as a white wall, cannot be judged
# Between what busy street views and turned or covered ones scored; see docs/AI_ENGINE.md.
ALIKE = 0.37
DETAIL = 0.3


def outlines(grey: np.ndarray) -> np.ndarray:
    """Where and in which direction it gets brighter. How much matters little, so that sun and
    shade do too."""
    smooth = cv2.GaussianBlur(grey, (0, 0), 1.2)
    both = np.stack([cv2.Sobel(smooth, cv2.CV_32F, 1, 0), cv2.Sobel(smooth, cv2.CV_32F, 0, 1)])
    size = np.abs(both)
    return both / (size.mean() * 2 + size + 0.01)


def detail(grey: np.ndarray) -> float:
    return float(np.abs(cv2.Laplacian(grey, cv2.CV_32F)).mean())


class Scene:
    def __init__(self) -> None:
        self.recent: deque[np.ndarray] = deque(maxlen=RECENT)
        self.usual: np.ndarray | None = None
        self.looked_at = 0.0
        self.since = 0.0
        self.problem: str | None = None

    def update(self, image: np.ndarray, at: float) -> str | None:
        """Returns "covered", "moved" or None."""
        gap = at - self.looked_at
        if 0 <= gap < EVERY:
            return self.problem
        if not 0 <= gap <= PAUSE:
            self.recent.clear()
            self.usual = self.problem = None
        self.looked_at = at
        small = cv2.resize(image, SIZE, interpolation=cv2.INTER_AREA)
        self.recent.append(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32) / 255)
        if len(self.recent) < RECENT:
            return None
        now = np.median(self.recent, axis=0).astype(np.float32)
        if self.usual is None:
            self.usual = now
            return None
        found = self._compare(now)
        if found and not self.problem:
            self.since = at
        if found and at - self.since >= NEW_VIEW:
            self.usual, found = now, None
        self.problem = found
        if not found:
            self.usual += (now - self.usual) * min(gap / FADE, 1)
        return found

    def _compare(self, now: np.ndarray) -> str | None:
        before = detail(self.usual)
        if before < PLAIN:
            return None
        if detail(now) < before * DETAIL:
            return "covered"
        a, b = outlines(now), outlines(self.usual)
        alike = (a * b).sum() / max(float(np.sqrt((a * a).sum() * (b * b).sum())), 1e-9)
        return "moved" if alike < ALIKE else None
