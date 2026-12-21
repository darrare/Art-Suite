"""Tests for background removal, on images whose right answer is known."""

import numpy as np
import pytest

from core.background import (
    BackgroundSettings,
    can_remove_at,
    remove_background,
    sample_colour,
    suggest_colours,
)

GREEN = (0, 200, 0)
GREY = (128, 128, 128)
RED = (180, 30, 30)


def hex_of(colour: tuple[int, int, int]) -> str:
    return "#{:02X}{:02X}{:02X}".format(*colour)


def square_with_detail(background: tuple[int, int, int]) -> np.ndarray:
    """A red square, containing a small square in the background's colour."""
    image = np.full((60, 60, 4), 255, np.uint8)
    image[..., :3] = background
    image[10:50, 10:50, :3] = RED
    image[25:35, 25:35, :3] = background
    return image


@pytest.mark.parametrize("background", [GREEN, GREY])
def test_matching_detail_inside_survives(background: tuple[int, int, int]) -> None:
    image = square_with_detail(background)
    before = image.copy()
    result = remove_background(image, BackgroundSettings((hex_of(background),)))
    assert (result[:10] == 0).all()
    np.testing.assert_array_equal(result[10:50, 10:50], image[10:50, 10:50])
    np.testing.assert_array_equal(image, before)  # the source is untouched


def test_everywhere_and_holes_clear_the_inside() -> None:
    image = square_with_detail(GREEN)
    colours = (hex_of(GREEN),)
    for settings in (
        BackgroundSettings(colours, connected_only=False),
        BackgroundSettings(colours, holes=((30, 30),)),
    ):
        result = remove_background(image, settings)
        assert (result[25:35, 25:35, 3] == 0).all()
        assert (result[12:23, 12:48, 3] == 255).all()


def test_mixed_edges_get_true_transparency_and_colour() -> None:
    image = np.full((40, 40, 4), 255, np.uint8)
    image[..., :3] = GREEN
    image[:, 20:, :3] = RED
    image[:, 19, :3] = np.rint(np.add(GREEN, RED) / 2)  # half of each
    result = remove_background(image, BackgroundSettings((hex_of(GREEN),)))
    assert np.abs(result[:, 19, 3].astype(int) - 128).max() <= 3
    assert np.abs(result[:, 19, :3].astype(int) - RED).max() <= 3
    assert (result[:, 20:, 3] == 255).all()


def test_tint_is_kept_when_spill_is_off() -> None:
    image = np.full((40, 40, 4), 255, np.uint8)
    image[..., :3] = GREEN
    image[:, 20:, :3] = RED
    image[:, 19, :3] = (90, 115, 15)
    result = remove_background(image, BackgroundSettings((hex_of(GREEN),), spill=0))
    assert (result[:, 19, :3] == (90, 115, 15)).all()


def test_softness_extremes() -> None:
    image = np.full((60, 60, 4), 255, np.uint8)
    image[..., :3] = GREEN
    image[:, 30:, :3] = RED
    image[:, 29, :3] = (108, 98, 18)  # 60% red
    colours = (hex_of(GREEN),)
    hard = remove_background(image, BackgroundSettings(colours, softness=0))
    assert set(np.unique(hard[..., 3])) == {0, 255}
    soft = remove_background(image, BackgroundSettings(colours, softness=100))
    row = soft[30, 29:, 3].astype(int)
    assert row[0] < row[2] < row[5] <= row[-1] == 255
    assert (np.diff(row) >= 0).all()


def test_checkerboard_with_blended_seams() -> None:
    light, dark = 255.0, 204.0
    yy, xx = np.mgrid[0:80, 0:80]
    board = np.where((xx // 8 + yy // 8) % 2 == 0, light, dark)
    board[:, 8::8] = (light + dark) / 2  # soft seams between squares
    image = np.full((80, 80, 4), 255, np.uint8)
    image[..., :3] = board[..., None]
    image[20:60, 20:60, :3] = RED
    settings = BackgroundSettings(("#FFFFFF", "#CCCCCC"), tolerance=3)
    result = remove_background(image, settings)
    expected = np.zeros((80, 80), np.uint8)
    expected[20:60, 20:60] = 255
    np.testing.assert_array_equal(result[..., 3], expected)


def test_noisy_background_is_removed() -> None:
    rng = np.random.default_rng(1)
    image = square_with_detail(GREEN)
    noise = rng.integers(-12, 13, (60, 60, 3))
    image[..., :3] = np.clip(image[..., :3].astype(int) + noise, 0, 255)
    result = remove_background(image, BackgroundSettings((hex_of(GREEN),)))
    assert (result[:10, :, 3] == 0).all()
    assert (result[15:22, 15:45, 3] == 255).all()


def test_existing_transparency_is_kept() -> None:
    image = np.zeros((40, 40, 4), np.uint8)
    image[10:30, 10:30] = (*RED, 255)
    image[10, 10:30, 3] = 100
    np.testing.assert_array_equal(
        remove_background(image, BackgroundSettings()), image
    )
    result = remove_background(image, BackgroundSettings(("#00FF00",)))
    np.testing.assert_array_equal(result, image)


def test_whole_image_can_match() -> None:
    image = np.full((8, 8, 4), 255, np.uint8)
    assert (remove_background(image, BackgroundSettings(("#FFFFFF",))) == 0).all()


def test_result_is_repeatable() -> None:
    image = square_with_detail(GREY)
    settings = BackgroundSettings((hex_of(GREY),), softness=70)
    np.testing.assert_array_equal(
        remove_background(image, settings), remove_background(image, settings)
    )


def test_suggestion_uses_the_real_border_colour() -> None:
    image = square_with_detail((250, 5, 248))
    assert suggest_colours(image, "#FF00FF") == ("#FA05F8",)
    assert suggest_colours(image, "#00FF00") == ()
    assert suggest_colours(image, None) == ()
    image[..., 3] = 0
    assert suggest_colours(image, "#FF00FF") == ()


def test_sampling() -> None:
    image = square_with_detail(GREEN)
    assert sample_colour(image, 0, 0) == hex_of(GREEN)
    assert sample_colour(image, 59, 59) == hex_of(GREEN)
    image[..., 3] = 0
    assert sample_colour(image, 5, 5) is None


def test_can_remove_at() -> None:
    image = square_with_detail(GREEN)
    settings = BackgroundSettings((hex_of(GREEN),))
    assert can_remove_at(image, settings, 30, 30)
    assert not can_remove_at(image, settings, 15, 15)
    assert not can_remove_at(image, BackgroundSettings(), 30, 30)
