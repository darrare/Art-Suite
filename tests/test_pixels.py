"""Tests for finding the pixels that an image was drawn with."""

import cv2
import numpy as np
import pytest

from core.outline import OutlineSettings
from core.pixels import find_grid
from core.resize import (
    PIXEL_COLOURS,
    OutputSpec,
    ResizeSettings,
    drawn_grid,
    finish_asset,
)

PALETTE = np.array(
    [(34, 32, 52), (172, 50, 50), (217, 160, 102), (106, 190, 48), (91, 110, 225)]
)
PAINTED = OutputSpec((64, 64))


def sprite(size: int, seed: int = 1) -> np.ndarray:
    """A round blob of pixel art that touches all four sides."""
    noise = np.random.default_rng(seed).random((size, size)).astype(np.float32)
    noise = cv2.GaussianBlur(noise, (0, 0), 1.1)
    index = np.digitize(noise, np.quantile(noise, [0.2, 0.4, 0.6, 0.8]))
    across = np.arange(size) - (size - 1) / 2
    art = np.zeros((size, size, 4), np.uint8)
    inside = np.hypot(across, across[:, None]) <= size / 2
    art[inside, :3] = PALETTE[index][inside]
    art[inside, 3] = 255
    return art


def draw_badly(art: np.ndarray, total: int = 900, seed: int = 2) -> np.ndarray:
    """Enlarge art as Gemini would: uneven, drifting, blurry and noisy."""
    rng, count = np.random.default_rng(seed), len(art)

    def widths() -> np.ndarray:
        wave = 0.15 * np.sin(np.linspace(0, 2 * np.pi, count))
        ends = np.cumsum(1 + rng.uniform(-0.15, 0.15, count) + wave)
        places = np.rint(np.concatenate([[0], ends / ends[-1] * total]))
        return np.diff(places).astype(int)

    big = art.repeat(widths(), axis=0).repeat(widths(), axis=1)
    colour = big[..., :3].astype(np.float32)
    colour[big[..., 3] == 0] = 128
    colour = cv2.GaussianBlur(colour, (0, 0), 1.2) + rng.normal(0, 4, colour.shape)
    big[..., :3] = np.clip(colour, 0, 255)
    return big


def painting(size: int = 600) -> np.ndarray:
    """A smooth, shaded ball with soft edges."""
    across = np.linspace(-1, 1, size)
    far = np.hypot(across, across[:, None])
    result = np.zeros((size, size, 4), np.uint8)
    light = np.clip(1 - np.hypot(across + 0.3, across[:, None] + 0.3), 0, 1)
    result[..., :3] = (light[..., None] * (255, 160, 60)).astype(np.uint8)
    result[..., 3] = np.clip((0.97 - far) * size / 4, 0, 1) * 255
    return result


@pytest.mark.parametrize("size", [16, 32, 45, 64])
def test_uneven_drifting_pixels_come_back_exactly(size: int) -> None:
    art = sprite(size)
    image = np.pad(draw_badly(art), ((30, 50), (70, 10), (0, 0)))
    settings = ResizeSettings(True, pixels=True, sharpen=50)
    grid = drawn_grid(image, settings, PAINTED)
    assert grid is not None and grid.size == (size, size)
    result = finish_asset(image, settings, PAINTED, grid=grid)
    times, gap = 64 // size, (64 - size * (64 // size)) // 2
    part = result[gap : gap + size * times, gap : gap + size * times][::times, ::times]
    assert np.array_equal(part[..., 3], art[..., 3])
    off = np.abs(part[..., :3].astype(int) - art[..., :3]).max(axis=2)
    assert off[art[..., 3] == 255].max() < 30
    equal = part.repeat(times, axis=0).repeat(times, axis=1)
    whole = slice(gap, gap + size * times)
    assert np.array_equal(equal, result[whole, whole])  # enlarged pixels are square


def test_paintings_and_tiny_or_plain_images_have_no_grid() -> None:
    assert find_grid(painting()) is None
    assert find_grid(np.zeros((400, 400, 4), np.uint8)) is None
    assert find_grid(np.full((400, 400, 4), 255, np.uint8)) is None
    assert find_grid(sprite(16)) is None
    noise = np.random.default_rng(5).integers(0, 255, (300, 300, 4), np.uint8)
    assert find_grid(noise) is None


def test_grid_is_only_looked_for_when_it_is_wanted() -> None:
    image = draw_badly(sprite(32))
    assert drawn_grid(image, ResizeSettings(True), PAINTED) is None
    assert drawn_grid(image, ResizeSettings(False, pixels=True), PAINTED) is None
    by_hand = ResizeSettings(True, pixels=True, block=9)
    assert drawn_grid(image, by_hand, PAINTED) is None
    pixel = OutputSpec((64, 64), pixel_art=True)
    assert drawn_grid(image, ResizeSettings(True), pixel) is not None


def test_pixels_that_do_not_fit_are_shrunk_as_usual() -> None:
    image, spec = draw_badly(sprite(45)), OutputSpec((32, 32), pixel_art=True)
    grid = drawn_grid(image, ResizeSettings(True), spec)
    plain = finish_asset(image, ResizeSettings(True), spec)
    tried = finish_asset(image, ResizeSettings(True), spec, grid=grid)
    assert grid is not None and np.array_equal(tried, plain)


def test_full_pictures_reach_the_edges() -> None:
    tile = sprite(45)
    tile[tile[..., 3] == 0] = (34, 32, 52, 255)
    image, settings = draw_badly(tile), ResizeSettings(True, pixels=True)
    result = finish_asset(
        image, settings, PAINTED, grid=drawn_grid(image, settings, PAINTED)
    )
    assert (result[..., 3] == 255).all()


def test_position_is_kept_when_not_trimming() -> None:
    image = np.zeros((1024, 1024, 4), np.uint8)
    image[600:984, 40:424] = draw_badly(sprite(24), 384)
    settings = ResizeSettings(True, pixels=True, trim=False)
    grid = drawn_grid(image, settings, PAINTED)
    alpha = finish_asset(image, settings, PAINTED, grid=grid)[..., 3] > 0
    columns, rows = np.flatnonzero(alpha.any(axis=0)), np.flatnonzero(alpha.any(axis=1))
    assert len(columns) == len(rows) == 24
    assert abs(columns[0] - 40 / 16) <= 1 and abs(rows[0] - 600 / 16) <= 1


def test_a_painting_with_its_border_becomes_crisp() -> None:
    outline = OutlineSettings(2, "#FF0000")
    soft = finish_asset(painting(), ResizeSettings(True), PAINTED, outline)
    crisp = finish_asset(
        painting(), ResizeSettings(True, pixels=True), PAINTED, outline
    )
    assert len(np.unique(soft[..., 3])) > 2
    assert set(np.unique(crisp[..., 3])) == {0, 255}
    # The same shape in the same place, border included.
    assert np.array_equal(crisp[..., 3] == 255, soft[..., 3] >= 128)
    row = crisp[32]
    assert tuple(row[row[:, 3] == 255][0][:3])[0] > 200
    colours = np.unique(crisp[crisp[..., 3] == 255][:, :3], axis=0)
    assert 2 < len(colours) <= PIXEL_COLOURS
    fewer = ResizeSettings(True, pixels=True, colour_limit=4)
    few = finish_asset(painting(), fewer, PAINTED, outline)
    assert len(np.unique(few[few[..., 3] == 255][:, :3], axis=0)) <= 4
