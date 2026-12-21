"""Tests for the coloured border around a subject."""

import numpy as np

from core.outline import OutlineSettings, add_outline
from core.resize import OutputSpec, ResizeSettings, finish_asset

RED = (200, 30, 30, 255)
BLUE = (0, 0, 255, 255)


def dot(size: int = 21, half: int = 3) -> np.ndarray:
    image = np.zeros((size, size, 4), np.uint8)
    middle = size // 2
    image[middle - half : middle + half + 1, middle - half : middle + half + 1] = RED
    return image


def test_zero_width_changes_nothing() -> None:
    image = dot()
    assert add_outline(image, OutlineSettings(), False) is image


def test_border_has_the_right_thickness_and_colour() -> None:
    for hard in (True, False):
        for width in (1, 2, 4):
            row = add_outline(dot(), OutlineSettings(width, "#0000FF"), hard)[10]
            assert (row[7:14] == RED).all()
            assert (row[7 - width : 7] == BLUE).all()
            assert (row[14 : 14 + width] == BLUE).all()
            assert not row[: 7 - width].any()


def test_pixel_art_border_is_solid_and_one_pixel_borders_are_thin() -> None:
    result = add_outline(dot(half=0), OutlineSettings(1, "#0000FF"), True)
    assert set(np.unique(result[..., 3])) == {0, 255}
    assert (result[..., 3] > 0).sum() == 5  # a plus shape, not a square


def test_soft_edges_blend_into_the_border_not_the_background() -> None:
    image = dot()
    image[10, 14] = (*RED[:3], 128)
    result = add_outline(image, OutlineSettings(2, "#0000FF"), False)
    assert result[10, 14, 3] == 255
    assert np.abs(result[10, 14, :3].astype(int) - (100, 15, 142)).max() <= 2


def test_resized_asset_leaves_room_for_the_border() -> None:
    image = np.full((100, 100, 4), RED, np.uint8)
    for spec in (OutputSpec((16, 16)), OutputSpec((16, 16), pixel_art=True)):
        outline = OutlineSettings(2, "#0000FF")
        result = finish_asset(image, ResizeSettings(True), spec, outline)
        assert result.shape == (16, 16, 4)
        assert (result[2:14, 2:14] == RED).all()
        assert (result[8, :2] == BLUE).all() and (result[8, 14:] == BLUE).all()
