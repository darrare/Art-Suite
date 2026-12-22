"""Tests for making textures repeat without visible joins."""

from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np
import pytest

from core.background import BackgroundSettings
from core.project import PRESETS, create_project
from core.resize import OutputSpec, ResizeSettings
from core.steps import (
    ImageRecord,
    Steps,
    Work,
    apply_steps,
    fit_tile,
    load_work,
    output_spec,
    save_work,
    tile_data,
    usual_from,
)
from core.tile import TileSettings, find_sky, finish_tile, make_seamless

SPEC = OutputSpec((64, 64), is_tile=True)
ON = ResizeSettings(True)


def texture(width: int = 400, height: int = 400, seed: int = 1) -> np.ndarray:
    """Soft blobs on a base that gets lighter to one side, so its ends don't match."""
    rng = np.random.default_rng(seed)
    noise = rng.random((height, width, 3)).astype(np.float32)
    noise = cv2.GaussianBlur(noise, (0, 0), 6)
    noise = (noise - noise.min()) / (noise.max() - noise.min()) * 120
    slope = np.linspace(20, 110, width)[None, :, None]
    slope = slope + np.linspace(0, 40, height)[:, None, None]
    result = np.full((height, width, 4), 255, np.uint8)
    result[..., :3] = np.clip(noise + slope, 0, 255)
    return result


def ground() -> np.ndarray:
    """Ground from the side, below a white sky, with an uneven top."""
    image = texture(400, 300)
    tops = 90 + (20 * np.sin(np.arange(400) / 23)).astype(int)
    image[np.arange(300)[:, None] < tops] = (255, 255, 255, 255)
    return image


def joins(tile: np.ndarray, axis: int) -> tuple[float, float]:
    """The average colour jump at a tile's join, and at the worst place inside it."""
    turned = tile if axis == 1 else tile.transpose(1, 0, 2)
    beside = np.roll(turned, 1, axis=1)
    both = (turned[..., 3] == 255) & (beside[..., 3] == 255)
    jumps = np.abs(turned[..., :3].astype(float) - beside[..., :3]).mean(axis=2)
    average = (jumps * both).sum(axis=0) / both.sum(axis=0)
    return float(average[0]), float(average[1:].max())


@pytest.mark.parametrize("size", [(64, 64), (96, 48), (50, 71)])
def test_joins_look_like_the_rest_of_the_tile(size: tuple[int, int]) -> None:
    resize = replace(ON, size=size, sharpen=60)
    plain = finish_tile(texture(), TileSettings(join=0), resize, SPEC)
    tile = finish_tile(texture(), TileSettings(), resize, SPEC)
    assert tile.shape == plain.shape == (size[1], size[0], 4)
    assert (tile[..., 3] == 255).all()
    for axis in (0, 1):
        before, _ = joins(plain, axis)
        after, worst = joins(tile, axis)
        assert after <= worst < before


def test_a_pattern_inside_the_picture_is_found() -> None:
    once = make_seamless(texture(200, 200), TileSettings())
    side = once.shape[0]
    picture = np.tile(once, (3, 3, 1))[: side * 2 + 40, : side * 2 + 40]
    found = make_seamless(picture, TileSettings(join=20))
    assert found.shape[0] % side == 0 and found.shape[1] % side == 0
    want = np.tile(once, (2, 2, 1))[: len(found), : len(found)]
    assert np.abs(found.astype(int) - want).mean() < 2


def test_most_of_an_ordinary_picture_is_used() -> None:
    seamless = make_seamless(texture(), TileSettings())
    assert min(seamless.shape[:2]) >= 400 * 0.68
    assert np.array_equal(seamless, make_seamless(texture(), TileSettings()))


def test_strips_keep_their_shape_and_their_see_through_sky() -> None:
    picture = ground()
    assert find_sky(picture) == "#FFFFFF"
    steps = fit_tile(Steps(resize=ON), picture)
    assert steps.tile.repeats == "wide"
    (piece,) = apply_steps(picture, steps, SPEC)
    tile = piece.pixels
    assert tile.shape[1] == 64 and 40 < tile.shape[0] < 64
    assert tile[0, :, 3].min() == 0 and (tile[-1, :, 3] == 255).all()
    after, worst = joins(tile, 1)
    assert after <= worst
    # The outline of the ground joins up too.
    tops = (tile[..., 3] >= 128).argmax(axis=0)
    assert abs(int(tops[0]) - int(tops[-1])) <= max(np.abs(np.diff(tops)).max(), 1)

    turned = finish_tile(
        picture.transpose(1, 0, 2), TileSettings(repeats="tall"), ON, SPEC
    )
    assert turned.shape[0] == 64


def test_sky_is_only_seen_where_there_is_one() -> None:
    assert find_sky(texture()) is None
    assert find_sky(np.full((50, 50, 4), 255, np.uint8)) is None
    clear = ground()
    clear[(clear[..., :3] == 255).all(axis=2)] = 0
    assert find_sky(clear) == ""
    kept = Steps(BackgroundSettings(("#112233",)))
    assert fit_tile(kept, ground()).background == kept.background
    assert fit_tile(kept, texture()) == kept


def test_only_the_chosen_part_is_used() -> None:
    picture = texture()
    picture[:, 200:] = (255, 0, 0, 255)
    tile = TileSettings(region=(0.05, 0.1, 0.55, 0.1))
    red = finish_tile(picture, tile, ON, SPEC)
    assert not ((red[..., 0] > 240) & (red[..., 1] < 10)).any()
    tiny = TileSettings(region=(0.5, 0.5, 0.49, 0.49))  # too small, so ignored
    assert make_seamless(picture, tiny).shape[0] > 200


def test_pixel_art_tiles_only_use_palette_colours() -> None:
    colours = ("#141E28", "#5A6E3C", "#A0B45A", "#DCE696")
    spec = replace(SPEC, pixel_art=True, colours=colours)
    tile = finish_tile(texture(), TileSettings(), ON, spec)
    assert tile.shape == (64, 64, 4) and (tile[..., 3] == 255).all()
    used = {"#%02X%02X%02X" % tuple(c) for c in tile.reshape(-1, 4)[:, :3].tolist()}
    assert used <= set(colours) and len(used) > 1
    crisp = finish_tile(texture(), TileSettings(), replace(ON, pixels=True), SPEC)
    assert len(np.unique(crisp.reshape(-1, 4), axis=0)) <= 24
    after, worst = joins(crisp, 1)
    assert after <= worst * 1.1


def test_settings_that_would_show_at_the_joins_are_ignored() -> None:
    plain = finish_tile(texture(), TileSettings(), ON, SPEC)
    odd = ResizeSettings(True, margin=9, align="bottom", trim=False, block=7, shift_x=5)
    assert np.array_equal(finish_tile(texture(), TileSettings(), odd, SPEC), plain)
    empty = finish_tile(np.zeros((90, 90, 4), np.uint8), TileSettings(), ON, SPEC)
    assert empty.shape == (64, 64, 4) and not empty.any()


def test_tile_settings_are_saved_and_reused(tmp_path: Path) -> None:
    project = create_project(tmp_path, "Tiles", PRESETS[-1])
    tile = TileSettings(True, "wide", 70, (0.1, 0.2, 0.3, 0.4))
    steps = Steps(resize=ON, tile=tile)
    save_work(project, Work({"grass.png": ImageRecord(steps, "tile", "grass")}))
    assert load_work(project).images["grass.png"].steps == steps
    assert usual_from(steps).tile == TileSettings(True, "both", 70)
    data = tile_data(output_spec(project, "tile"), tile)
    assert data.seamless and data.repeats == "wide"
    assert not tile_data(SPEC, replace(tile, join=0)).seamless
    assert tile_data(SPEC, replace(tile, enabled=False)) is None
    assert tile_data(output_spec(project, "icon"), tile) is None
