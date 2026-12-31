"""Telling a covered or turned camera from an ordinary busy day."""

import cv2
import numpy as np
import pytest

from godseye.vision import scene

rng = np.random.default_rng(4)
# A made-up place, wider than the picture, with shapes of all sizes.
PLACE = np.full((180, 500, 3), 110, np.uint8)
for _ in range(120):
    x, y = int(rng.integers(0, 500)), int(rng.integers(0, 180))
    w, h = (int(v) for v in rng.integers(4, 45, 2))
    cv2.rectangle(PLACE, (x, y), (x + w, y + h), rng.integers(0, 255, 3).tolist(), -1)

NOISE = rng.integers(0, 9, (7, 180, 320, 3), np.uint8)


def view(at, left=0):
    """The place with noise, and people who walk through."""
    image = PLACE[:, left : left + 320].copy()
    for i in range(4):
        x = int(at * 30 + i * 85) % 320
        cv2.rectangle(image, (x, 60), (x + 20, 150), (30, 30, 30 + 40 * i), -1)
    return cv2.add(image, NOISE[int(at) % len(NOISE)])


def watch(camera, picture, start, seconds):
    return [camera.update(picture(t), t) for t in np.arange(start, start + seconds, 1.0)]


@pytest.fixture
def camera():
    camera = scene.Scene()
    assert set(watch(camera, view, 1000, 60)) == {None}
    return camera


def test_people_and_light_are_no_problem(camera):
    def dusk(t):
        return (view(t) * (1 - (t - 1060) / 400)).astype(np.uint8)

    assert set(watch(camera, dusk, 1060, 200)) == {None}


@pytest.mark.parametrize(
    ("picture", "problem"),
    [
        (lambda t: view(t) // 20, "covered"),
        (lambda t: cv2.GaussianBlur(view(t), (0, 0), 12), "covered"),
        (lambda t: view(t, left=100), "moved"),
    ],
)
def test_covered_sprayed_and_turned(camera, picture, problem):
    assert watch(camera, picture, 1060, 20)[-1] == problem
    assert watch(camera, view, 1080, 20)[-1] is None  # and all is well again


def test_a_new_view_becomes_the_usual_one(camera):
    seen = watch(camera, lambda t: view(t, left=100), 1060, 700)
    assert seen[100] == "moved" and set(seen[-50:]) == {None}


def test_a_blank_wall_is_not_judged():
    camera = scene.Scene()
    wall = np.full((180, 320, 3), 200, np.uint8)
    watch(camera, lambda t: wall, 1000, 30)
    assert set(watch(camera, lambda t: wall // 4, 1030, 30)) == {None}
