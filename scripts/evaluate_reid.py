"""Measure re-identification on labelled footage from EPFL, each with 4 cameras.

    python scripts/evaluate_reid.py extract FOLDER --models MODELS --device cuda
    python scripts/evaluate_reid.py report FOLDER

FOLDER holds c0.avi to c3.avi of one sequence from
https://www.epfl.ch/labs/cvlab/data/data-pom-index-php/ and its labels. The name of the folder
says which one it is:

    terrace  gt_terrace1.txt and terrace-tsai-c*.xml
    lab      gt_lab_6p.txt as gt.txt, and calibration-6p.txt as calibration.txt
    passage  gt_passageway1.txt as gt.txt, and calibration-passageway.txt as calibration.txt

EPFL allows research use only, so the footage must not be added to this repository or shipped
with the product.
"""

import argparse
import re
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parents[1] / "backend"))

EVERY, FPS = 3, 25
PERSON_HEIGHT = 1750  # millimetres
# The grid that the labels use: cells, the corner of the first one, and the size of the whole.
GRIDS = {
    "terrace": ((30, 44), (-500, -1500), (7500, 11000)),
    "lab": ((56, 56), (0, 0), (358, 360)),
    "passage": ((40, 99), (0, 38.48), (155, 381)),
}


class Tsai:
    """Maps positions on the ground, in millimetres, to the picture."""

    def __init__(self, path: Path, width: int) -> None:
        text = path.read_text()
        v = {k: float(x) for k, x in re.findall(r'(\w+)="([-+.\de]+)"', text)}
        self.v, self.scale = v, width / v["width"]
        (sx, cx), (sy, cy), (sz, cz) = ((np.sin(v[k]), np.cos(v[k])) for k in ("rx", "ry", "rz"))
        self.rotation = np.array(
            [
                [cy * cz, cz * sx * sy - cx * sz, sx * sz + cx * cz * sy],
                [cy * sz, sx * sy * sz + cx * cz, cx * sy * sz - cz * sx],
                [-sy, cy * sx, cx * cy],
            ]
        )

    def __call__(self, x: float, y: float, z: float) -> np.ndarray | None:
        v = self.v
        camera = self.rotation @ (x, y, z) + (v["tx"], v["ty"], v["tz"])
        if camera[2] <= 0:
            return None
        ideal = v["focal"] * camera[:2] / camera[2]
        seen = ideal.copy()
        for _ in range(20):  # undo "ideal = seen * (1 + k r^2)"
            seen = ideal / (1 + v["kappa1"] * (seen @ seen))
        return self.scale * np.array(
            [seen[0] * v["sx"] / v["dpx"] + v["cx"], seen[1] / v["dpy"] + v["cy"]]
        )


class Planes:
    """The same from two homographies, which map the picture to the ground and to the height of
    a head. For a camera at head height there is only the line on which all heads are."""

    def __init__(self, path: Path, camera: int, width: int, height: int, scale: float) -> None:
        self.scale, width, height = scale, width / scale, height / scale
        part = re.split(r"# Camera \d+", path.read_text())[camera + 1]
        ground, head = part.split("# Head plane")
        rows = [line.split() for line in ground.splitlines() if re.match(r"\s*[-\d]", line)]
        self.ground = np.array(rows, float).reshape(3, 3)
        rows = [line.split() for line in head.splitlines()[1:] if re.match(r"\s*[-\d]", line)]
        self.head = np.array(rows, float).reshape(3, 3) if len(rows) == 3 else None
        self.line = height * float(rows[0][0]) / 100 if self.head is None else None
        # The ground is on one side of the horizon, the side of the lower edge.
        self.below = np.sign(self.ground[2] @ (width / 2, height, 1))

    def __call__(self, x: float, y: float, z: float) -> np.ndarray | None:
        point = np.linalg.solve(self.ground, (x, y, 1))
        foot = np.array([*(point[:2] / point[2]), 1])
        if np.sign(self.ground[2] @ foot) != self.below:
            return None
        if z == 0:
            return foot[:2] * self.scale
        if self.head is None:
            return np.array([foot[0], self.line]) * self.scale
        point = np.linalg.solve(self.head, (x, y, 1))
        return point[:2] / point[2] * self.scale


def labels(folder: Path) -> list[list[int]]:
    name = "gt_terrace1.txt" if folder.name == "terrace" else "gt.txt"
    lines = (folder / name).read_text().splitlines()[2:]
    return [[int(p) for p in line.split()] for line in lines if line.strip()]


def extract(folder: Path, models: Path, device: str, detector_name: str) -> None:
    import cv2
    from godseye.vision.models import AppearanceModel, Detector
    from godseye.vision.tracker import Tracker, overlap

    detect = Detector(models / f"{detector_name}.onnx", device)
    describe = AppearanceModel(models / "youtureid.onnx", device)
    truth = labels(folder)
    grid, origin, area = GRIDS[folder.name]
    views, vectors, found, expected = [], [], 0, 0
    spent = {"detect": [], "describe": []}
    for camera in range(4):
        video = cv2.VideoCapture(str(folder / f"c{camera}.avi"))
        size = int(video.get(3)), int(video.get(4))
        if folder.name == "terrace":
            project = Tsai(folder / f"terrace-tsai-c{camera}.xml", size[0])
        else:
            # The passage was calibrated on pictures of twice the size of the published ones.
            scale = 0.5 if folder.name == "passage" else 1
            project = Planes(folder / "calibration.txt", camera, *size, scale)
        tracker, number = Tracker(), -1
        while video.grab():
            number += 1
            # -1 stands for no label in this picture.
            labelled = number < len(truth) and any(cell != -1 for cell in truth[number])
            if number % EVERY and not labelled:
                continue
            ok, frame = video.retrieve()
            if not ok:
                break
            started = time.perf_counter()
            detections = detect(frame)["person"]
            spent["detect"].append(time.perf_counter() - started)
            seen, _ = tracker.update(detections, number / FPS)
            boxes = np.array([t.box for t in seen]).reshape(-1, 4)

            who = {}
            if labelled:
                people = {}
                for person, cell in enumerate(truth[number]):
                    if cell < 0:
                        continue
                    x = (cell % grid[0] + 0.5) * area[0] / grid[0] + origin[0]
                    y = (cell // grid[0] + 0.5) * area[1] / grid[1] + origin[1]
                    foot, head = project(x, y, 0), project(x, y, PERSON_HEIGHT)
                    if foot is None or head is None:
                        continue
                    h, w = frame.shape[:2]
                    half = abs(foot[1] - head[1]) * 0.2
                    box = np.array([foot[0] - half, head[1], foot[0] + half, foot[1]])
                    if box[0] > 0 and box[2] < w and box[1] > -h * 0.1 and box[3] < h * 1.1:
                        people[person] = box
                expected += len(people)
                if people and len(boxes):
                    shared = overlap(np.stack(list(people.values())), boxes)
                    for row, person in enumerate(people):
                        best = int(shared[row].argmax())
                        # Only unambiguous pairs count: each is the other's best.
                        if shared[row, best] > 0.4 and shared[:, best].argmax() == row:
                            who[best] = person
                    found += len(who)

            for i, track in enumerate(seen):
                if track.hits % 4 and i not in who:
                    continue
                x1, y1, x2, y2 = track.box.round().astype(int)
                crop = frame[max(y1, 0) : y2, max(x1, 0) : x2]
                if crop.size == 0:
                    continue
                started = time.perf_counter()
                vectors.append(describe(crop))
                spent["describe"].append(time.perf_counter() - started)
                others = np.delete(boxes, i, 0)
                hidden = float(overlap(track.box[None], others).max()) if len(others) else 0.0
                views.append(
                    (camera, track.id, number, who.get(i, -1), *track.box, track.score, hidden)
                )
        print(f"camera {camera}: {number + 1} frames", flush=True)
    np.savez(folder / f"{detector_name}.npz", views=np.array(views), vectors=np.stack(vectors))
    for name, times in spent.items():
        ms = np.array(times[20:]) * 1000
        print(f"{name}: median {np.median(ms):.1f} ms, 95th percentile {np.percentile(ms, 95):.1f}")
    print(f"labelled people found: {found} of {expected} ({found / max(expected, 1):.0%})")


def report(folder: Path, detector_name: str) -> None:
    data = np.load(folder / f"{detector_name}.npz")
    views, vectors = data["views"], data["vectors"]
    keys = views[:, 0] * 100000 + views[:, 1]
    tracks = []
    for key in np.unique(keys):
        rows = np.flatnonzero(keys == key)
        named = views[rows, 3][views[rows, 3] >= 0].astype(int)
        if not len(named):
            continue
        counts = np.bincount(named)
        clear = rows[(views[rows, 9] < 0.15)]
        if len(clear) < 3:
            continue
        # Like the product: decide after 4 clear looks, remember up to 10.
        early, mean = vectors[clear[:4]].mean(0), vectors[clear[:10]].mean(0)
        tracks.append(
            (
                views[rows[0], 0],
                counts.argmax(),
                counts.max() / counts.sum(),
                mean,
                len(clear),
                views[rows, 2].min(),
                views[rows, 2].max(),
                early / np.linalg.norm(early),
            )
        )
    vector = np.stack([t[3] / np.linalg.norm(t[3]) for t in tracks])
    camera, person = np.array([t[0] for t in tracks]), np.array([t[1] for t in tracks])
    print(f"{len(tracks)} usable tracks of {len(set(person))} people")
    print(f"tracks that stay on one person: {np.mean([t[2] for t in tracks]):.0%}")
    alike = vector @ vector.T
    elsewhere = camera[:, None] != camera[None]
    same = person[:, None] == person[None]
    upper = np.triu(np.ones_like(same), 1).astype(bool)
    for name, mask in (("same person", same), ("different people", ~same)):
        values = alike[mask & elsewhere & upper]
        points = np.percentile(values, [5, 25, 50, 75, 95]).round(2)
        print(f"similarity, {name}: n={len(values)} percentiles 5/25/50/75/95 = {points}")
    best = np.where(elsewhere, alike, -1).argmax(1)
    print(f"closest match on another camera is right: {np.mean(person[best] == person):.0%}")
    for t in np.arange(0.3, 0.95, 0.05):
        pairs = elsewhere & upper & (alike >= t)
        right = (pairs & same).sum()
        print(
            f"  threshold {t:.2f}: precision {right / max(pairs.sum(), 1):.0%},"
            f" recall {right / (elsewhere & upper & same).sum():.0%}"
        )

    replay(tracks)


def look_again(tracks: list[tuple], vector: np.ndarray, times: int = 10) -> list[int]:
    """The second look as the product does it: again and again, while people keep coming."""
    from godseye.people.matching import keep_numbers, second_look

    begin, end = np.array([t[5] for t in tracks]), np.array([t[6] for t in tracks])
    camera = np.array([t[0] for t in tracks])
    apart = (camera[:, None] == camera) & (begin[:, None] < end) & (begin < end[:, None])
    np.fill_diagonal(apart, False)
    given: list[int] = []
    for n in np.linspace(0, len(tracks), times + 1).astype(int)[1:]:
        settled = np.arange(n) < len(given)
        fresh = max(given, default=0) + 1
        before = given + list(range(fresh, fresh + n - len(given)))
        found, _ = second_look(vector[:n], list(camera[:n]), before, settled, apart[:n, :n])
        owner = keep_numbers(found, before, {p: p for p in before})
        for group in found:
            owner.setdefault(group, max([*before, *owner.values()]) + 1)
        given = [owner[group] for group in found]
    return given


def replay(tracks: list[tuple]) -> None:
    """Hand the tracks in the order they began to the product's own matching rule."""
    from godseye.people.matching import agreement, camera_looks, without_look

    tracks = sorted(tracks, key=lambda t: t[5])
    person = np.array([t[1] for t in tracks])
    vector = np.stack([t[3] / np.linalg.norm(t[3]) for t in tracks])
    same = person[:, None] == person[None]
    pairs = np.triu(np.ones_like(same), 1).astype(bool)
    print("replay with the product's matching rule:")
    for limit in np.arange(0.4, 0.95, 0.05):
        given: list[int] = []
        for track in tracks:
            scores, ruled_out = {}, set()
            # Only what is known at this moment, as in the product.
            cameras, known = [t[0] for t in tracks[: len(given)]], vector[: len(given)]
            looks = camera_looks(known, cameras, given) if given else {}
            [wanted] = without_look(track[7][None], [track[0]], looks)
            alike = without_look(known, cameras, looks) @ wanted
            for j, number in enumerate(given):
                scores.setdefault(number, []).append(float(alike[j]))
                earlier = tracks[j]
                if earlier[0] == track[0] and earlier[6] > track[5]:
                    ruled_out.add(number)  # both in the same picture
            fits = {n: agreement(s) for n, s in scores.items() if n not in ruled_out}
            best = max(fits, key=fits.get, default=None)
            is_new = best is None or fits[best] < limit
            given.append(max(given, default=0) + 1 if is_new else best)
        second = look_again(tracks, vector)
        for name, result in ((f"limit {limit:.2f}", given), ("  second look", second)):
            numbers = np.array(result)
            joined = (numbers[:, None] == numbers[None]) & pairs
            right = (joined & same).sum()
            print(
                f"  {name}: {len(set(result)):3d} numbers for {len(set(person))} people,"
                f" joined correctly {right / max(joined.sum(), 1):.0%},"
                f" found {right / (same & pairs).sum():.0%} of what belongs together"
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=["extract", "report"])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--models", type=Path)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--detector", default="yolox_s")
    args = parser.parse_args()
    if args.step == "extract":
        extract(args.folder, args.models, args.device, args.detector)
    else:
        report(args.folder, args.detector)
