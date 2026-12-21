"""Tests for splitting sheets and numbering the pieces."""

import numpy as np

from core.background import BackgroundSettings
from core.outline import OutlineSettings
from core.resize import OutputSpec, ResizeSettings
from core.sheet import (
    Piece,
    SheetSettings,
    cell_boxes,
    contact_sheet,
    guess_grid,
    split_sheet,
)
from core.steps import Steps, apply_steps, piece_ids, steps_for_another

MAGENTA = (255, 0, 255, 255)


def sheet(rows: int, columns: int, cell: int = 64, box: int = 40) -> np.ndarray:
    """Differently coloured squares on magenta, one centred in each cell."""
    image = np.full((rows * cell, columns * cell, 4), MAGENTA, np.uint8)
    start = (cell - box) // 2
    for index in range(rows * columns):
        top, left = index // columns * cell + start, index % columns * cell + start
        image[top : top + box, left : left + box] = colour(index)
    return image


def colour(index: int) -> tuple[int, int, int, int]:
    return (10 + index * 2, 200 - index * 2, 40, 255)


def test_boxes_cover_the_image_and_can_move() -> None:
    boxes = cell_boxes(SheetSettings(True, 2, 3), 100, 50)
    assert boxes[0] == (0, 0, 33, 25) and boxes[-1] == (67, 25, 100, 50)
    moved = cell_boxes(SheetSettings(True, 2, 3, 10, -5, 2), 100, 50)
    assert moved[0] == (12, 0, 41, 18) and moved[-1] == (79, 22, 100, 43)


def test_every_cell_becomes_its_own_centred_asset() -> None:
    steps = Steps(
        BackgroundSettings(("#FF00FF",)),
        sheet=SheetSettings(True, 4, 4),
        resize=ResizeSettings(True, margin=2),
    )
    pieces = apply_steps(sheet(4, 4), steps, OutputSpec((16, 16)))
    assert [piece.number for piece in pieces] == list(range(1, 17))
    for index, piece in enumerate(pieces):
        assert piece.pixels.shape == (16, 16, 4) and not piece.is_cut
        assert (piece.pixels[2:14, 2:14] == colour(index)).all()
        assert piece.pixels[..., 3].astype(int).sum() == 144 * 255


def test_empty_cells_are_skipped_but_keep_their_number() -> None:
    cut = np.zeros((64, 128, 4), np.uint8)
    cut[20:40, 80:100] = (1, 2, 3, 255)
    cut[5, 5] = (1, 2, 3, 255)  # a stray pixel is not a picture
    pieces = split_sheet(cut, SheetSettings(True, 1, 2))
    assert pieces[0].pixels is None
    assert [name for name, _ in piece_ids("icon_ore", pieces)] == ["icon_ore_02"]


def test_artwork_crossing_a_grid_line_is_reported() -> None:
    cut = np.zeros((64, 128, 4), np.uint8)
    cut[20:40, 50:70] = (1, 2, 3, 255)
    assert all(piece.is_cut for piece in split_sheet(cut, SheetSettings(True, 1, 2)))
    moved = split_sheet(cut, SheetSettings(True, 1, 2, offset_x=20))
    assert not moved[0].is_cut and moved[1].pixels is None


def test_grid_far_outside_the_image_is_harmless() -> None:
    cut = np.full((20, 20, 4), 255, np.uint8)
    for settings in (
        SheetSettings(True, 2, 2, offset_x=500),
        SheetSettings(True, 2, 2, inset=500),
    ):
        pieces = split_sheet(cut, settings)
        assert all(piece.pixels is None for piece in pieces)
        assert piece_ids("icon_a", pieces) == []


def test_numbers() -> None:
    pixels = np.zeros((1, 1, 4), np.uint8)
    assert piece_ids("icon_a", [Piece(pixels)]) == [("icon_a", pixels)]
    many = [Piece(pixels, number) for number in range(1, 121)]
    assert piece_ids("icon_a", many)[0][0] == "icon_a_001"


def test_grid_is_guessed() -> None:
    background = BackgroundSettings(("#FF00FF",))
    assert guess_grid(sheet(4, 4), background) == (4, 4)
    assert guess_grid(sheet(3, 5), background) == (3, 5)
    assert guess_grid(sheet(8, 8, cell=128, box=100), background) == (8, 8)
    assert guess_grid(sheet(1, 1), background) is None
    assert guess_grid(sheet(1, 3), background) is None
    assert guess_grid(np.zeros((9, 9, 4), np.uint8), background) is None


def test_textures_are_not_sheets() -> None:
    noise = np.random.default_rng(0).integers(0, 256, (200, 200, 4), dtype=np.uint8)
    noise[..., 3] = 255
    assert guess_grid(noise, BackgroundSettings()) is None


def test_grid_is_guessed_on_a_fake_checkerboard() -> None:
    yy, xx = np.mgrid[0:600, 0:600]
    image = np.full((600, 600, 4), 255, np.uint8)
    image[..., :3] = np.where((xx // 16 + yy // 16) % 2 == 0, 255, 204)[..., None]
    single = image.copy()
    single[100:500, 100:500] = (200, 30, 30, 255)
    for top in (50, 350):
        for left in (50, 350):
            image[top : top + 200, left : left + 200] = (200, 30, 30, 255)
    assert guess_grid(image, BackgroundSettings()) == (2, 2)
    assert guess_grid(single, BackgroundSettings()) is None


def test_contact_sheet_shows_the_exact_pixels() -> None:
    red = np.full((3, 3, 4), 200, np.uint8)
    result = contact_sheet([Piece(red, 1), Piece(None, 2), Piece(red, 3)], columns=2)
    assert result.shape == (10, 10, 4)
    assert (result[7:, :3] == 200).all() and not result[:3, 7:].any()


def test_steps_for_another_image() -> None:
    steps = Steps(
        BackgroundSettings(("#FF00FF",), tolerance=30, holes=((1, 2),)),
        outline=OutlineSettings(2),
    )
    other = steps_for_another(steps, ("#FA00FA",))
    assert other.background == BackgroundSettings(("#FA00FA",), tolerance=30)
    assert other.outline == steps.outline
    assert steps_for_another(steps, ()).background.colours == ("#FF00FF",)
