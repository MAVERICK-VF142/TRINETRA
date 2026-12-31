"""Runs the neural networks: one finds people and vehicles, the other describes how people look."""

from collections.abc import Iterable
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

# Class indexes in COCO, the dataset the detector was trained on. Vehicles are cars, motorcycles,
# buses and trucks, taken together because it often confuses them.
CLASSES = {"person": [0], "vehicle": [1, 2, 3, 5, 7]}
VEHICLES = {1: "bicycle", 2: "car", 3: "motorcycle", 5: "bus", 7: "truck"}


def open_model(path: Path, device: str) -> ort.InferenceSession:
    """``device`` is "cuda" or "cpu". Asking for the graphics card and silently getting the
    processor would hide a broken setup, so that is an error."""
    if device == "cuda":
        ort.preload_dlls()
    wanted = {"cuda": "CUDAExecutionProvider", "cpu": "CPUExecutionProvider"}[device]
    session = ort.InferenceSession(str(path), providers=[wanted])
    if session.get_providers()[0] != wanted:
        raise RuntimeError(f"{path.name} cannot run on {device}")
    return session


class Detector:
    """YOLOX, exported without its final decoding step."""

    def __init__(self, path: Path, device: str = "cpu") -> None:
        self.session = open_model(path, device)
        model_input = self.session.get_inputs()[0]
        self.input_name = model_input.name
        self.size = model_input.shape[2]
        cells, strides = [], []
        for stride in (8, 16, 32):
            n = self.size // stride
            ys, xs = np.mgrid[:n, :n]
            cells.append(np.stack((xs, ys), 2).reshape(-1, 2))
            strides.append(np.full((n * n, 1), stride))
        self.cells = np.concatenate(cells).astype(np.float32)
        self.strides = np.concatenate(strides).astype(np.float32)

    def __call__(
        self, frame: np.ndarray, kinds: Iterable[str] = ("person",), floor: float = 0.1
    ) -> dict[str, np.ndarray]:
        """For each kind, rows of x1, y1, x2, y2, score, class. ``frame`` is BGR."""
        height, width = frame.shape[:2]
        scale = min(self.size / height, self.size / width)
        resized = cv2.resize(frame, (round(width * scale), round(height * scale)))
        canvas = np.full((self.size, self.size, 3), 114, np.uint8)
        canvas[: resized.shape[0], : resized.shape[1]] = resized
        tensor = canvas.transpose(2, 0, 1)[None].astype(np.float32)
        out = self.session.run(None, {self.input_name: tensor})[0][0]

        return {
            kind: self._boxes(out, np.array(CLASSES[kind]), scale, frame, floor) for kind in kinds
        }

    def _boxes(
        self, out: np.ndarray, wanted: np.ndarray, scale: float, frame: np.ndarray, floor: float
    ) -> np.ndarray:
        height, width = frame.shape[:2]
        chances = out[:, 5 + wanted]
        scores, classes = out[:, 4] * chances.max(1), wanted[chances.argmax(1)]
        keep = scores >= floor
        out, scores, classes = out[keep], scores[keep], classes[keep]
        centre = (out[:, :2] + self.cells[keep]) * self.strides[keep] / scale
        size = np.exp(out[:, 2:4]) * self.strides[keep] / scale
        corner = centre - size / 2
        chosen = cv2.dnn.NMSBoxes(np.hstack((corner, size)).tolist(), scores.tolist(), floor, 0.6)
        chosen = np.asarray(chosen, dtype=int).reshape(-1)
        boxes = np.hstack((corner, corner + size))[chosen]
        boxes[:, 0::2] = boxes[:, 0::2].clip(0, width)
        boxes[:, 1::2] = boxes[:, 1::2].clip(0, height)
        rows = np.hstack((boxes, scores[chosen, None], classes[chosen, None]))
        return rows.astype(np.float32)


class AppearanceModel:
    """Turns a picture of a person into a unit vector. Similar looks give similar vectors."""

    MEAN = np.array([0.485, 0.456, 0.406], np.float32)
    STD = np.array([0.229, 0.224, 0.225], np.float32)

    def __init__(self, path: Path, device: str = "cpu") -> None:
        self.session = open_model(path, device)
        self.input_name = self.session.get_inputs()[0].name

    def __call__(self, crop: np.ndarray) -> np.ndarray:
        rgb = cv2.cvtColor(cv2.resize(crop, (128, 256)), cv2.COLOR_BGR2RGB)
        tensor = ((rgb.astype(np.float32) / 255 - self.MEAN) / self.STD).transpose(2, 0, 1)[None]
        vector = self.session.run(None, {self.input_name: tensor})[0].reshape(-1)
        return vector / max(float(np.linalg.norm(vector)), 1e-12)
