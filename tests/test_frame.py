"""Tests for straightening and stretching frames."""

import numpy as np
import pytest

from core.frame import (
    CLEAR,
    PLAIN,
    TILE,
    TILE_FIT,
    FrameSettings,
    clamp_guides,
    guess_angle,
    guess_guides,
    guides_to_fractions,
    prepare_frame,
    smallest_size,
    stretch_frame,
    turn,
)
from core.outline import OutlineSettings
from core.resize import OutputSpec, ResizeSettings
from core.steps import Steps, apply_steps, piece_frames, piece_ids

SMOOTH = {"horizontal": "stretch", "vertical": "stretch"}


def make_frame(
    width: int = 96, height: int = 80, rail: int = 8, corner: int = 16
) -> np.ndarray:
    """Brown sides, gold corners and an empty middle."""
    frame = np.zeros((height, width, 4), np.uint8)
    frame[:] = (120, 80, 40, 255)
    frame[rail:-rail, rail:-rail] = 0
    for rows in (slice(0, corner), slice(-corner, None)):
        for columns in (slice(0, corner), slice(-corner, None)):
            frame[rows, columns] = (230, 190, 60, 255)
    return frame


def corners(image: np.ndarray, guides: tuple[int, int, int, int]) -> list[np.ndarray]:
    left, top, right, bottom = guides
    height, width = image.shape[:2]
    return [
        image[rows, columns]
        for rows in (slice(0, top), slice(height - bottom, height))
        for columns in (slice(0, left), slice(width - right, width))
    ]


@pytest.mark.parametrize("lean", [-4.0, -0.7, 0.0, 1.3, 6.0])
def test_crooked_frames_are_straightened(lean: float) -> None:
    frame = np.pad(make_frame(480, 400, 40, 80), ((60, 60), (60, 60), (0, 0)))
    crooked = turn(frame, lean, hard_edges=False)
    assert guess_angle(crooked) == pytest.approx(-lean, abs=0.1)
    assert abs(guess_angle(turn(crooked, guess_angle(crooked), False))) <= 0.1


def test_shapes_that_are_not_frames_are_left_alone() -> None:
    y, x = np.mgrid[:200, :200]
    picture = np.zeros((200, 200, 4), np.uint8)
    picture[np.hypot(x - 100, (y - 100) * 1.5 + x * 0.3) < 90] = 255
    assert guess_angle(picture) == 0
    assert guess_angle(np.zeros((50, 50, 4), np.uint8)) == 0


def test_turning_loses_nothing_and_keeps_pixel_art_hard() -> None:
    frame = make_frame()
    assert turn(frame, 0, False) is frame
    turned = turn(frame, 5, True)
    assert set(np.unique(turned[..., 3])) == {0, 255}
    assert abs(int((turned[..., 3] > 0).sum()) - int((frame[..., 3] > 0).sum())) < 60


@pytest.mark.parametrize("mode", ["stretch", TILE])
def test_guides_land_just_past_the_corners(mode: str) -> None:
    for margin in guess_guides(make_frame(), mode, mode):
        assert 16 <= margin <= 26 if mode == TILE else 16 <= margin <= 20


def test_guides_always_leave_a_middle() -> None:
    assert clamp_guides((90, -5, 90, 70), 100, 50) == (90, 0, 9, 49)
    guides = (33, 7, 21, 19)
    kept = guides_to_fractions(guides, 97, 61)
    assert prepare_frame(
        make_frame(97, 61), FrameSettings(guides=kept), False
    )[1] == guides


def test_corners_are_never_distorted() -> None:
    noise = np.random.default_rng(1).integers(0, 256, (60, 70, 4), np.uint8)
    noise[..., 3] = 255
    guides = (13, 17, 19, 11)
    for horizontal in ("stretch", TILE, TILE_FIT):
        for vertical in ("stretch", TILE, TILE_FIT):
            settings = FrameSettings(
                guides=guides_to_fractions(guides, 70, 60),
                horizontal=horizontal,
                vertical=vertical,
            )
            ready, found = prepare_frame(noise, settings, False)
            assert found == guides
            for size in (smallest_size(guides), (33, 29), (70, 60), (400, 90), (75, 300), (333, 333)):
                for smooth in (True, False):
                    drawn = stretch_frame(
                        ready, guides, horizontal, vertical, size, True, smooth
                    )
                    assert drawn.shape == (size[1], size[0], 4)
                    # Only the pixel touching a guide may blend with its neighbour.
                    for mine, original in zip(
                        corners(drawn, guides), corners(noise, guides), strict=True
                    ):
                        assert np.array_equal(mine, original)


def test_stretched_sides_have_no_smears() -> None:
    frame = make_frame()
    frame[2:5, 40:43, :3] = 0  # a crack in the top side
    ready, guides = prepare_frame(frame, FrameSettings(), False)
    side = ready[: guides[1], guides[0] : 96 - guides[2]]
    assert (side == side[:, :1]).all()
    assert not (ready[2:5, 40:43, :3] == 0).any()
    untouched, _ = prepare_frame(frame, FrameSettings(clean=False), False)
    assert np.array_equal(untouched, frame)


def test_repeated_sides_join_up() -> None:
    frame = make_frame(200, 80)
    ramp = np.linspace(40, 200, 200 - 32).astype(np.uint8)
    frame[:8, 16:-16, 0] = ramp
    settings = FrameSettings(
        guides=guides_to_fractions((16, 16, 16, 16), 200, 80), horizontal=TILE
    )
    ready, _ = prepare_frame(frame, settings, False)
    side = ready[0, 16:-16, 0].astype(int)
    assert abs(side[0] - side[-1]) <= 2 < abs(int(ramp[0]) - int(ramp[-1]))
    pixel, _ = prepare_frame(frame, settings, True)
    assert np.array_equal(pixel, frame)  # pixel art never gets mixed colours


def test_smallest_size_is_only_corners() -> None:
    assert smallest_size((48, 47, 49, 55)) == (97, 102)  # as Godot 4.8 reports
    frame = make_frame()
    drawn = stretch_frame(frame, (16, 16, 16, 16), TILE, TILE_FIT, (5, 5))
    assert drawn.shape == (32, 32, 4)


def test_middle_choices() -> None:
    frame = make_frame()
    frame[8:-8, 8:-8] = (10, 20, 30, 255)
    frame[40, 40] = (255, 255, 255, 255)
    clear, (left, top, right, bottom) = prepare_frame(
        frame, FrameSettings(centre=CLEAR), False
    )
    middle = (slice(top, 80 - bottom), slice(left, 96 - right))
    assert (clear[middle] == 0).all()
    plain, _ = prepare_frame(frame, FrameSettings(centre=PLAIN), False)
    assert (plain[middle] == (10, 20, 30, 255)).all()


def test_plain_middle_fills_right_up_to_the_frame() -> None:
    frame = np.pad(make_frame(), ((4, 4), (4, 4), (0, 0)))  # empty space outside too
    frame[12:-12, 11, 3] = 100  # a soft inner edge
    settings = FrameSettings(centre=PLAIN, centre_colour="#102030")
    filled, guides = prepare_frame(frame, settings, False)
    assert (filled[4:-4, 4:-4, 3] == 255).all()
    assert (filled[13:-13, 21:-21, :3] == (0x10, 0x20, 0x30)).all()
    assert (filled[:4] == 0).all() and (filled[:, -4:] == 0).all()
    assert np.array_equal(filled[4:12, 4:20], frame[4:12, 4:20])
    wide = stretch_frame(filled, guides, "stretch", "stretch", (300, 200))
    assert (wide[30:-30, 30:-30] == (0x10, 0x20, 0x30, 255)).all()
    # With nothing to match, it is a dark shade of the frame rather than empty.
    matched, _ = prepare_frame(frame, FrameSettings(centre=PLAIN), False)
    assert matched[44, 52, 3] == 255 and matched[44, 52, :3].max() < 80


def test_tile_positions_match_godot() -> None:
    strip = np.zeros((3, 8, 4), np.uint8)
    strip[..., 0] = np.arange(8) * 10
    strip[..., 3] = 255
    guides = (2, 1, 2, 1)
    tiled = stretch_frame(strip, guides, TILE, TILE, (14, 3), smooth=False)
    assert (tiled[0, :, 0] // 10).tolist() == [0, 1, 2, 3, 4, 5, 2, 3, 4, 5, 2, 3, 6, 7]
    fitted = stretch_frame(strip, guides, TILE_FIT, TILE, (12, 3), smooth=False)
    assert (fitted[0, :, 0] // 10).tolist() == [0, 1, 2, 3, 4, 5, 2, 3, 4, 5, 6, 7]


def test_whole_frame_pipeline() -> None:
    source = np.pad(make_frame(600, 400, 40, 90), ((100, 100), (60, 60), (0, 0)))
    source = turn(source, 2, False)
    spec = OutputSpec((256, 256), is_frame=True)
    steps = Steps(
        resize=ResizeSettings(True, margin=1), outline=OutlineSettings(2, "#FF0000")
    )
    (piece,) = apply_steps(source, steps, spec)
    height, width = piece.pixels.shape[:2]
    assert width == 256 and 165 < height < 180  # keeps its shape, no empty bands
    assert piece.angle == pytest.approx(-2, abs=0.1)
    assert all(38 <= margin <= 50 for margin in piece.guides)
    base = "ui_frame_a"
    data = piece_frames(base, [piece], steps.frame)[base]
    assert (data.margins.left, data.margins.bottom) == (piece.guides[0], piece.guides[3])
    assert piece_ids(base, [piece])[0][0] == base
    (icon,) = apply_steps(source, steps, OutputSpec((256, 256)))
    assert icon.guides is None and icon.angle == 0


@pytest.mark.parametrize("mode", ["stretch", "tile", "tile_fit"])
def test_a_3_slice_only_grows_one_way(mode: str) -> None:
    ribbon = np.zeros((40, 200, 4), np.uint8)
    ribbon[5:35] = (150, 30, 30, 255)
    ribbon[:, :30] = ribbon[:, -34:] = (200, 170, 60, 255)
    settings = FrameSettings(stretches="wide", horizontal=mode, centre="clear")
    done, guides = prepare_frame(ribbon, settings, False)
    assert guides[1] == guides[3] == 0
    assert 30 <= guides[0] <= 60 and 34 <= guides[2] <= 64
    assert np.array_equal(done[:, :30], ribbon[:, :30])
    assert (done[20, :, 3] == 255).all()  # the middle can't be cleared
    assert smallest_size(guides, "wide", (200, 40)) == (guides[0] + guides[2], 40)
    wide = stretch_frame(done, guides, mode, "stretch", (500, 40))
    assert np.array_equal(wide[:, :30], ribbon[:, :30])
    assert np.array_equal(wide[:, -34:], ribbon[:, -34:])
    assert (wide[20, 70:400] == (150, 30, 30, 255)).all()
    # The same picture on its side gives the same result.
    settings = FrameSettings(stretches="tall", vertical=mode)
    turned, sides = prepare_frame(ribbon.transpose(1, 0, 2).copy(), settings, False)
    assert np.array_equal(turned.transpose(1, 0, 2), done)
    assert sides == (0, guides[0], 0, guides[2])
