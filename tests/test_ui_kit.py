"""Tests for buttons, bars and other elements made of several pictures."""

import numpy as np
import pytest

from core.frame import FrameSettings, stretch_frame
from core.project import PRESETS, create_project
from core.resize import ResizeSettings
from core.steps import (
    Steps,
    apply_set,
    apply_steps,
    output_spec,
    starting_steps,
    with_shared,
)
from core.ui_kit import (
    Identity,
    bar_fill,
    default_opening,
    draw_bar,
    find_opening,
    guess_identity,
)


@pytest.fixture
def project(tmp_path):
    return create_project(tmp_path, "Test", PRESETS[-1])


def button(shade: int, left: int = 10, width: int = 180) -> np.ndarray:
    """A plain button on a clear 200x80 canvas."""
    image = np.zeros((80, 200, 4), np.uint8)
    image[8:72, left : left + width] = (shade, shade, shade, 255)
    return image


@pytest.mark.parametrize(
    ("file_name", "expected"),
    [
        ("btn_primary_hover.png", Identity("button", "primary", "hover")),
        ("ButtonPlayDown.png", Identity("button", "play", "pressed")),
        ("btn_danger.png", Identity("button", "danger", "normal")),
        ("bar_health_fill.png", Identity("bar", "health", "fill")),
        ("bar_frame.png", Identity("bar", "bar", "frame")),
        ("panel_window_main.png", Identity("frame", "panel_window_main")),
        ("Rings.png", Identity("icon", "rings")),
        ("crowbar_hover.png", Identity("icon", "crowbar_hover")),
    ],
)
def test_file_names_say_what_a_picture_is(file_name: str, expected: Identity) -> None:
    assert guess_identity(file_name, "icon") == expected


def finish_all(project, pictures: list[np.ndarray]):
    steps = starting_steps("button", "normal", 0)
    done = apply_set([(p, steps) for p in pictures], output_spec(project, "button"))
    return [pieces[0] for pieces in done]


@pytest.mark.parametrize(
    "others",
    [
        [button(60), button(200)],  # drawn in place
        [button(60, 14, 178), button(200, 6, 183)],  # redrawn a little off
        [button(60, 10, 180), button(200, 0, 200)],  # hover has a glow around it
    ],
)
def test_button_states_always_match(project, others: list[np.ndarray]) -> None:
    pieces = finish_all(project, [button(120), *others])
    assert len({piece.pixels.shape for piece in pieces}) == 1
    assert len({piece.guides for piece in pieces}) == 1
    assert max(pieces[0].pixels.shape) <= 200  # small art is never enlarged


def test_redrawn_states_line_up_at_their_edges(project) -> None:
    for piece in finish_all(project, [button(120), button(60, 14, 178)]):
        assert (piece.pixels[..., 3] == 255).all()


def test_a_glow_keeps_the_button_in_place(project) -> None:
    normal, hover = finish_all(project, [button(120), button(200, 0, 200)])
    columns = np.flatnonzero((normal.pixels[..., 3] > 128).any(axis=0))
    assert (columns[0], columns[-1]) == (10, 189)
    assert (hover.pixels[..., 3] == 255).all()


def test_button_faces_are_not_flattened(project) -> None:
    picture = button(120)
    picture[30:50, 15:185, 0] = np.linspace(0, 255, 170).astype(np.uint8)
    (piece,) = finish_all(project, [picture])
    assert np.array_equal(piece.pixels, picture[8:72, 10:190])
    assert piece.guides == (23, 23, 23, 23)


def test_shared_settings_leave_the_background_alone() -> None:
    mine = starting_steps("frame", "", 5)
    theirs = Steps(resize=ResizeSettings(True), frame=FrameSettings(clean=False))
    mixed = with_shared(mine, theirs)
    assert mixed.background == mine.background and mixed.frame == theirs.frame
    assert mixed.resize == theirs.resize


def bar_frame(middle: int = 0) -> np.ndarray:
    frame = np.zeros((40, 200, 4), np.uint8)
    frame[:] = (90, 60, 30, 255)
    frame[8:-10, 20:-24] = (30, 30, 30, middle)
    return frame


def test_the_opening_of_a_bar_is_measured(project) -> None:
    assert find_opening(bar_frame()) == (19, 7, 23, 9)
    assert find_opening(bar_frame(middle=255)) is None
    assert default_opening(bar_frame(middle=255)) == (8, 8, 8, 8)
    spec = output_spec(project, "bar", "frame")
    steps = Steps(resize=ResizeSettings(True))
    (piece,) = apply_steps(bar_frame(), steps, spec)
    assert piece.opening == (19, 7, 23, 9) and piece.guides is not None
    by_hand = FrameSettings(fill_inset=(0.1, 0.25))
    steps = Steps(resize=ResizeSettings(True), frame=by_hand)
    (piece,) = apply_steps(bar_frame(), steps, spec)
    assert piece.opening == (20, 10, 20, 10)


def test_a_fill_only_has_guides_at_its_ends(project) -> None:
    fill = np.full((30, 200, 4), 255, np.uint8)
    steps = starting_steps("bar", "fill", 0)
    (piece,) = apply_steps(fill, steps, output_spec(project, "bar", "fill"))
    assert piece.guides == (11, 0, 11, 0) and piece.opening is None


@pytest.mark.parametrize("middle", [0, 255])
def test_a_bar_fills_from_the_left_inside_its_frame(middle: int) -> None:
    frame, opening = bar_frame(middle), (19, 7, 23, 9)
    size = (400, 60)
    wide = stretch_frame(frame, (30, 15, 30, 15), "stretch", "stretch", size)
    fill = bar_fill(None, None, opening, size)
    assert fill.shape == (44, 358, 4)
    drawn = draw_bar(wide, fill, opening, 0.5)
    red = (drawn[..., 0] == 190).any(axis=0)
    columns = np.flatnonzero(red)
    assert abs(columns[0] - 20) <= 1 and columns[-1] == 19 + 179 - 1
    assert np.array_equal(draw_bar(wide, fill, opening, 0), wide)
