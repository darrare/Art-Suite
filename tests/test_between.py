"""Tests for calculating poses between two others."""

import numpy as np
import pytest

from core.between import between

GREEN, DARK = (90, 200, 70), (20, 60, 20)


def blob(wide: int, tall: int, middle: float = 100, ground: int = 150) -> np.ndarray:
    """A soft shape with an eye, standing on the ground."""
    picture = np.zeros((180, 200, 4), np.uint8)
    y, x = np.mgrid[:180, :200] + 0.5
    away = np.hypot((x - middle) / wide * 2, (y - ground + tall / 2) / tall * 2)
    edge = np.clip((1 - away) * min(wide, tall) / 2 + 0.5, 0, 1)
    picture[edge > 0, :3] = GREEN
    picture[(away > 0.88) & (edge > 0), :3] = DARK
    eye = np.hypot(x - middle - wide * 0.15, y - ground + tall * 0.6) < 6
    picture[eye, :3] = DARK
    picture[..., 3] = (edge * 255).round()
    return picture


def sides(picture: np.ndarray) -> tuple[int, int, int, int]:
    seen = picture[..., 3] >= 128
    rows, columns = np.flatnonzero(seen.any(1)), np.flatnonzero(seen.any(0))
    return columns[0], rows[0], columns[-1] + 1, rows[-1] + 1


def test_a_squashing_shape_changes_evenly_and_stays_on_the_ground() -> None:
    first, second = blob(80, 100), blob(120, 60)
    made = between(first, second, 3)
    assert len(made) == 3
    for share, picture in zip((0.25, 0.5, 0.75), made, strict=True):
        left, top, right, bottom = sides(picture)
        assert bottom == 150
        assert right - left == pytest.approx(80 + 40 * share, abs=2)
        assert bottom - top == pytest.approx(100 - 40 * share, abs=2)
        assert picture.dtype == np.uint8 and picture.shape == first.shape


def test_no_ghosts_or_stray_colours() -> None:
    first, second = blob(80, 80, 80), blob(80, 80, 104)
    (middle,) = between(first, second, 1)
    left, _, right, _ = sides(middle)
    assert (left + right) / 2 == pytest.approx(92, abs=1)
    # Solid inside, clear outside: a ghost would leave half of each.
    faint = (middle[..., 3] > 25) & (middle[..., 3] < 230)
    assert faint.sum() < 3 * ((first[..., 3] > 25) & (first[..., 3] < 230)).sum()
    colours = middle[middle[..., 3] > 200][:, :3].astype(int)
    assert (colours[:, 1] >= colours[:, 0] - 3).all() and colours.max() <= 205


def test_same_input_gives_the_same_poses() -> None:
    first, second = blob(80, 100), blob(110, 70)
    once = between(first, second, 3)
    once[0][:] = 0  # what a caller does with its copy changes nothing
    again, fresh = between(first, second, 3), between(first.copy(), second.copy(), 3)
    for one, two in zip(again, fresh, strict=True):
        np.testing.assert_array_equal(one, two)
    assert again[0].any()


def test_nothing_to_calculate() -> None:
    first, empty = blob(80, 100), np.zeros((180, 200, 4), np.uint8)
    assert between(first, empty, 0) == []
    for picture in between(first, first.copy(), 3):
        np.testing.assert_array_equal(picture, first)
    made = between(first, empty, 3)
    assert made[0].any() and not made[2].any()
