"""Finds and reads the number plate of a vehicle, and settles on one reading per vehicle."""

from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

from godseye.vision.models import open_model

ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ_"
SMALLEST = (32, 9)  # pixels; nobody can read a smaller plate
FOUND = 0.4  # how sure the finder must be
CLEAR = 0.6  # how sure the reader must be of its worst character for a reading to count
MARGIN = 0.04  # added around the plate: cut too close, the reader loses the last character
AGREE = 2  # readings that must say the same


class PlateReader:
    def __init__(self, finder: Path, reader: Path, device: str = "cpu") -> None:
        self.finder, self.reader = open_model(finder, device), open_model(reader, device)
        self.size = self.finder.get_inputs()[0].shape[2]

    def __call__(self, vehicle: np.ndarray) -> tuple[str, float] | None:
        """The text and how sure it is, from a picture of one vehicle in BGR."""
        box = self.find(vehicle)
        if box is None:
            return None
        x1, y1, x2, y2 = box
        dx, dy = int((x2 - x1) * MARGIN), int((y2 - y1) * MARGIN)
        x1, y1, x2, y2 = max(x1 - dx, 0), max(y1 - dy, 0), x2 + dx, y2 + dy
        plate = cv2.cvtColor(cv2.resize(vehicle[y1:y2, x1:x2], (128, 64)), cv2.COLOR_BGR2RGB)
        name = self.reader.get_inputs()[0].name
        chances = self.reader.run(["plate"], {name: plate[None]})[0].reshape(-1, len(ALPHABET))
        best = chances.argmax(1)
        text = "".join(ALPHABET[i] for i in best).rstrip("_")
        if len(text) < 4 or "_" in text:
            return None
        return text, float(chances.max(1)[: len(text)].min())

    def find(self, image: np.ndarray) -> tuple[int, int, int, int] | None:
        height, width = image.shape[:2]
        scale = self.size / max(height, width)
        small = cv2.resize(image, (max(round(width * scale), 1), max(round(height * scale), 1)))
        h, w = small.shape[:2]
        top, left = (self.size - h) // 2, (self.size - w) // 2
        canvas = np.full((self.size, self.size, 3), 114, np.uint8)
        canvas[top : top + h, left : left + w] = small
        tensor = canvas[:, :, ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255
        # Each row: picture, x1, y1, x2, y2, class, score.
        rows = self.finder.run(None, {self.finder.get_inputs()[0].name: tensor})[0]
        rows = rows[rows[:, 6] >= FOUND]
        if not len(rows):
            return None
        x1, y1, x2, y2 = (rows[rows[:, 6].argmax(), 1:5] - [left, top, left, top]) / scale
        x1, y1 = max(int(x1), 0), max(int(y1), 0)
        x2, y2 = min(int(np.ceil(x2)), width), min(int(np.ceil(y2)), height)
        return (x1, y1, x2, y2) if x2 - x1 >= SMALLEST[0] and y2 - y1 >= SMALLEST[1] else None


class Readings:
    """What has been read on one vehicle so far."""

    def __init__(self) -> None:
        self.seen: dict[str, list[float]] = defaultdict(list)

    def add(self, text: str, score: float) -> None:
        if score >= CLEAR:
            self.seen[text].append(score)

    @property
    def best(self) -> tuple[str, float] | None:
        """The reading that most looks agree on, or None while it is not clear."""
        ranked = sorted(self.seen.items(), key=lambda item: -sum(item[1]))
        if not ranked or len(ranked[0][1]) < AGREE:
            return None
        if len(ranked) > 1 and len(ranked[1][1]) >= len(ranked[0][1]):
            return None
        return ranked[0][0], float(np.mean(ranked[0][1]))
