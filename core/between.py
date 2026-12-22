"""Calculating the poses between two poses of a character.

What is in both poses is followed from one to the other, and drawn along the way. That
works well for soft shapes and small movements. Thin things that move far, such as a
staff, can't be followed.
"""

from __future__ import annotations

import hashlib
from collections import OrderedDict
from threading import Lock

import cv2
import numpy as np

MOST_BETWEEN = 3
SPARE = 16  # pixels around a pose, so that its edges can move
FARTHEST_OFF = 1.5  # pixels; matches that miss each other by more are wrong
REMEMBERED = 96  # pairs of poses, so that changing the speed doesn't redo them

_known: OrderedDict[bytes, list[np.ndarray]] = OrderedDict()
_lock = Lock()


def between(first: np.ndarray, second: np.ndarray, count: int) -> list[np.ndarray]:
    """``count`` poses on the way from one picture to another of the same size."""
    if count < 1:
        return []
    key = hashlib.blake2b(np.ascontiguousarray(first))
    key.update(np.ascontiguousarray(second))
    key.update(repr((first.shape, count)).encode())
    name = key.digest()
    with _lock:
        if name in _known:
            _known.move_to_end(name)
            return [picture.copy() for picture in _known[name]]
    made = _calculate(first, second, count)
    with _lock:
        _known[name] = [picture.copy() for picture in made]
        while len(_known) > REMEMBERED:
            _known.popitem(last=False)
    return made


def _calculate(first: np.ndarray, second: np.ndarray, count: int) -> list[np.ndarray]:
    boxes = _box(first), _box(second)
    if boxes[0] is None or boxes[1] is None or np.array_equal(first, second):
        nearer = [first if i * 2 <= count + 1 else second for i in range(1, count + 1)]
        return [picture.copy() for picture in nearer]
    start, end = _premultiplied(first), _premultiplied(second)
    together = np.concatenate(
        [np.minimum(boxes[0][:2], boxes[1][:2]), np.maximum(boxes[0][2:], boxes[1][2:])]
    )
    # A soft body stretches as a whole, so there the outlines are matched first. A
    # character that moves an arm keeps its place. Use what explains the change best.
    ways = [_Way(start, end, *boxes), _Way(start, end, together, together)]
    way = min(ways, key=lambda way: way.error)
    shares = [i / (count + 1) for i in range(1, count + 1)]
    return [_straight(way.at(share)) for share in shares]


class _Way:
    """How each part of one pose moves to its place in the other."""

    def __init__(
        self, start: np.ndarray, end: np.ndarray, area: np.ndarray, other: np.ndarray
    ) -> None:
        self._areas = area.astype(np.float32), other.astype(np.float32)
        self._canvas = start.shape[1], start.shape[0]
        sides = np.maximum(area[2:] - area[:2], other[2:] - other[:2])
        self._sides = int(sides[0]), int(sides[1])
        self._start, self._end = self._cut(start, area), self._cut(end, other)
        greys = _grey(self._start), _grey(self._end)
        follow = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
        self._there = follow.calc(greys[0], greys[1], None)
        self._back = follow.calc(greys[1], greys[0], None)
        # Going there and back again should end where it began.
        self._trust = _trust(self._there, self._back), _trust(self._back, self._there)
        self.error = float(np.abs(_moved(self._end, self._there) - self._start).mean())
        self.error *= self._sides[0] * self._sides[1]

    def _cut(self, picture: np.ndarray, area: np.ndarray) -> np.ndarray:
        left, top, right, bottom = area
        part = picture[top:bottom, left:right]
        if part.shape[1::-1] != self._sides:
            part = cv2.resize(part, self._sides, interpolation=cv2.INTER_LINEAR)
        return np.pad(part, ((SPARE, SPARE), (SPARE, SPARE), (0, 0)))

    def at(self, share: float) -> np.ndarray:
        """The pose at a share of the way, on the whole canvas."""
        one = _moved(self._start, -share * self._there)
        two = _moved(self._end, -(1 - share) * self._back)
        # A blend of parts that don't belong together looks like a ghost. Those come
        # from the nearer pose alone.
        trust = np.minimum(
            _moved(self._trust[0], -share * self._there),
            _moved(self._trust[1], -(1 - share) * self._back),
        )[..., None]
        weight = trust * share + (1 - trust) * float(share > 0.5)
        mixed = one * (1 - weight) + two * weight
        area = self._areas[0] * (1 - share) + self._areas[1] * share
        across = (area[2] - area[0]) / self._sides[0]
        down = (area[3] - area[1]) / self._sides[1]
        # The middle of a pixel is half a pixel from its corner.
        place = np.array(
            [
                [across, 0, area[0] + (0.5 - SPARE) * across - 0.5],
                [0, down, area[1] + (0.5 - SPARE) * down - 0.5],
            ],
            np.float32,
        )
        return cv2.warpAffine(mixed, place, self._canvas, flags=cv2.INTER_LINEAR)


def _box(picture: np.ndarray) -> np.ndarray | None:
    """Left, top, right and bottom of what is visible."""
    seen = picture[..., 3] >= 8
    rows, columns = np.flatnonzero(seen.any(axis=1)), np.flatnonzero(seen.any(axis=0))
    if not len(rows):
        return None
    return np.array([columns[0], rows[0], columns[-1] + 1, rows[-1] + 1])


def _premultiplied(picture: np.ndarray) -> np.ndarray:
    result = picture.astype(np.float32) / 255
    result[..., :3] *= result[..., 3:]
    return result


def _straight(picture: np.ndarray) -> np.ndarray:
    alpha = np.clip(picture[..., 3:], 0, 1)
    colour = np.divide(
        picture[..., :3], alpha, out=np.zeros_like(picture[..., :3]), where=alpha > 1e-3
    )
    result = np.concatenate([np.clip(colour, 0, 1), alpha], axis=2)
    return (result * 255 + 0.5).astype(np.uint8)


def _grey(picture: np.ndarray) -> np.ndarray:
    """Light and dark, with some alpha so that a dark edge differs from no edge."""
    light = picture[..., :3].mean(axis=2) * 0.75 + picture[..., 3] * 0.25
    return np.clip(light * 255, 0, 255).astype(np.uint8)


def _moved(picture: np.ndarray, by: np.ndarray) -> np.ndarray:
    """Each pixel taken from ``by`` farther to the right and down."""
    height, width = picture.shape[:2]
    y, x = np.mgrid[:height, :width].astype(np.float32)
    return cv2.remap(picture, x + by[..., 0], y + by[..., 1], cv2.INTER_LINEAR)


def _trust(there: np.ndarray, back: np.ndarray) -> np.ndarray:
    """1 where a match is confirmed the other way around, and 0 where it isn't."""
    miss = np.linalg.norm(there + _moved(back, there), axis=2)
    right = np.clip(2 - miss / FARTHEST_OFF, 0, 1).astype(np.float32)
    right = cv2.erode(right, np.ones((5, 5), np.uint8))  # edges are easily missed
    return cv2.GaussianBlur(right, (0, 0), 1.5)
