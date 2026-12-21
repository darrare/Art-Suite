"""Tests for trimming, resizing, sharpening and limiting colours."""

import numpy as np
import pytest

from core.background import BackgroundSettings
from core.resize import (
    OutputSpec,
    ResizeSettings,
    finish_asset,
    limit_colours,
    looks_like_sheet,
    output_size,
    sharpen,
    use_palette,
)

RED = (200, 30, 30, 255)
SMOOTH = OutputSpec((16, 16))
PIXEL = OutputSpec((16, 16), pixel_art=True)


def block(width: int, height: int, box: tuple[int, int, int, int]) -> np.ndarray:
    """A see-through image, green underneath, with a solid red box."""
    image = np.zeros((height, width, 4), np.uint8)
    image[...] = (0, 255, 0, 0)
    left, top, right, bottom = box
    image[top:bottom, left:right] = RED
    return image


def art(size: int, seed: int = 3) -> np.ndarray:
    """Random opaque pixel art in a few well separated colours."""
    colours = np.array([(20, 20, 30), (200, 40, 40), (240, 220, 90), (60, 120, 220)])
    index = np.random.default_rng(seed).integers(0, 4, (size, size))
    image = np.full((size, size, 4), 255, np.uint8)
    image[..., :3] = colours[index]
    return image


def test_off_changes_nothing() -> None:
    image = art(20)
    result = finish_asset(image, ResizeSettings(), SMOOTH)
    np.testing.assert_array_equal(result, image)
    assert result is not image


@pytest.mark.parametrize("spec", [SMOOTH, PIXEL])
def test_subject_is_trimmed_and_fills_the_size(spec: OutputSpec) -> None:
    image = block(200, 200, (50, 20, 130, 100))
    result = finish_asset(image, ResizeSettings(True), spec)
    assert result.shape == (16, 16, 4)
    assert (result == RED).all()  # and none of the hidden green leaks in


@pytest.mark.parametrize("spec", [SMOOTH, PIXEL])
def test_shape_is_kept_and_positioned(spec: OutputSpec) -> None:
    image = block(200, 200, (20, 20, 180, 100))  # twice as wide as tall
    centred = finish_asset(image, ResizeSettings(True), spec)[..., 3] == 255
    assert centred.all(axis=1).nonzero()[0].tolist() == list(range(4, 12))
    bottom = finish_asset(image, ResizeSettings(True, align="bottom"), spec)
    solid = bottom[..., 3] == 255
    assert solid.all(axis=1).nonzero()[0].tolist() == list(range(8, 16))


@pytest.mark.parametrize("spec", [SMOOTH, PIXEL])
def test_margin_stays_empty(spec: OutputSpec) -> None:
    image = block(100, 100, (10, 10, 90, 90))
    alpha = finish_asset(image, ResizeSettings(True, margin=3), spec)[..., 3]
    assert (alpha[3:13, 3:13] == 255).all()
    assert alpha.astype(int).sum() == 100 * 255
    huge = finish_asset(image, ResizeSettings(True, margin=500), spec)
    assert huge.shape == (16, 16, 4) and huge[..., 3].any()


def test_without_trim_the_position_is_kept() -> None:
    image = block(160, 160, (0, 0, 80, 80))
    alpha = finish_asset(image, ResizeSettings(True, trim=False), PIXEL)[..., 3]
    assert (alpha[:8, :8] == 255).all() and alpha.astype(int).sum() == 64 * 255


@pytest.mark.parametrize("spec", [SMOOTH, PIXEL])
def test_empty_image_gives_an_empty_asset(spec: OutputSpec) -> None:
    result = finish_asset(np.zeros((9, 9, 4), np.uint8), ResizeSettings(True), spec)
    assert result.shape == (16, 16, 4) and not result.any()


def test_custom_size_wins() -> None:
    settings = ResizeSettings(True, size=(20, 10))
    result = finish_asset(art(40), settings, SMOOTH)
    assert result.shape == (10, 20, 4)
    assert output_size(settings, SMOOTH, (40, 40)) == (20, 10)
    assert output_size(ResizeSettings(True), SMOOTH, (40, 40)) == (16, 16)
    assert output_size(ResizeSettings(), SMOOTH, (40, 40)) == (40, 40)


def test_enlarged_noisy_pixel_art_is_recovered_exactly() -> None:
    original = art(16)
    image = original.repeat(11, axis=0).repeat(11, axis=1)
    noise = np.random.default_rng(0).integers(-3, 4, (*image.shape[:2], 3))
    image[..., :3] = np.clip(image[..., :3] + noise, 0, 255)
    result = finish_asset(image, ResizeSettings(True), PIXEL)
    assert np.abs(result.astype(int) - original).max() <= 2


def test_square_size_and_shift_line_up_with_the_drawing() -> None:
    original = art(8)
    image = np.zeros((128, 128, 4), np.uint8)
    image[20:100, 20:100] = original.repeat(10, axis=0).repeat(10, axis=1)
    result = finish_asset(image, ResizeSettings(True, block=10), PIXEL)
    np.testing.assert_array_equal(result[4:12, 4:12], original)
    assert result[..., 3].astype(bool).sum() == 64

    # The top left square is half missing, so trimming starts mid-square.
    image[20:25] = 0
    image[:, 20:25] = 0
    settings = ResizeSettings(True, block=10, shift_x=50, shift_y=50)
    result = finish_asset(image, settings, PIXEL)
    np.testing.assert_array_equal(result[5:12, 5:12], original[1:, 1:])


def test_pixel_art_is_fully_solid_or_clear() -> None:
    rng = np.random.default_rng(5)
    image = rng.integers(0, 256, (100, 100, 4), dtype=np.uint8)
    settings = ResizeSettings(True, sharpen=80)
    spec = OutputSpec((16, 16), True, ("#102030", "#F0E0D0"))
    result = finish_asset(image, settings, spec)
    assert set(np.unique(result[..., 3])) <= {0, 255}
    seen = {tuple(pixel[:3]) for pixel in result[result[..., 3] > 0].tolist()}
    assert seen <= {(16, 32, 48), (240, 224, 208)}


def test_colour_limits() -> None:
    rng = np.random.default_rng(5)
    image = rng.integers(0, 256, (32, 32, 4), dtype=np.uint8)
    limited = limit_colours(image, 5)
    assert len(np.unique(limited[limited[..., 3] > 0][:, :3], axis=0)) <= 5
    np.testing.assert_array_equal(limited[..., 3], image[..., 3])
    few = art(8)
    np.testing.assert_array_equal(limit_colours(few, 4), few)


def test_own_limit_replaces_the_project_palette() -> None:
    spec = OutputSpec((16, 16), True, ("#000000",))
    result = finish_asset(art(16), ResizeSettings(True, colour_limit=2), spec)
    assert len(np.unique(result[..., :3].reshape(-1, 3), axis=0)) == 2


def test_palette_picks_the_closest_colour() -> None:
    image = np.array([[[250, 10, 5, 255], [5, 8, 240, 255], [9, 9, 9, 0]]], np.uint8)
    result = use_palette(image, ("#0000FF", "#FF0000"))
    assert result.tolist() == [[[255, 0, 0, 255], [0, 0, 255, 255], [9, 9, 9, 0]]]


def test_sharpening_adds_no_halo_beside_transparency() -> None:
    image = block(40, 40, (10, 10, 30, 30))
    np.testing.assert_array_equal(sharpen(image, 100), image)


def test_sharpening_raises_contrast_and_keeps_alpha() -> None:
    image = np.full((20, 20, 4), 255, np.uint8)
    image[:, :10, :3] = 100
    image[:, 10:, :3] = 150
    result = sharpen(image, 60)
    assert result[5, 9, 0] < 100 and result[5, 10, 0] > 150
    assert (result[..., 3] == 255).all()


def test_sheets_are_noticed() -> None:
    single = block(200, 200, (40, 40, 160, 160))
    sheet = np.tile(single, (3, 3, 1))
    row = np.tile(single, (1, 3, 1))
    assert looks_like_sheet(sheet, BackgroundSettings())
    assert not looks_like_sheet(single, BackgroundSettings())
    assert not looks_like_sheet(row, BackgroundSettings())
    assert not looks_like_sheet(art(200), BackgroundSettings())
    assert not looks_like_sheet(np.zeros((9, 9, 4), np.uint8), BackgroundSettings())


def test_sheet_on_a_fake_checkerboard_is_noticed() -> None:
    yy, xx = np.mgrid[0:600, 0:600]
    board = np.where((xx // 16 + yy // 16) % 2 == 0, 255, 204)
    image = np.full((600, 600, 4), 255, np.uint8)
    image[..., :3] = board[..., None]
    single = image.copy()
    single[100:500, 100:500] = RED
    for top in (50, 350):
        for left in (50, 350):
            image[top : top + 200, left : left + 200] = RED
    assert looks_like_sheet(image, BackgroundSettings())
    assert not looks_like_sheet(single, BackgroundSettings())
