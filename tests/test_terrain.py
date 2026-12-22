"""Tests for building platforms of any shape from nine drawn pieces."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

import core.terrain as terrain_module
from core.colour import ColourSettings
from core.export import export_assets, load_manifest, save_manifest
from core.handoff import package_files, update_package
from core.project import PRESETS, Project, ProjectError, create_project
from core.prompts import another_version_text
from core.resize import OutputSpec, ResizeSettings, resize_part
from core.steps import (
    ImageRecord,
    Shared,
    Steps,
    Work,
    apply_steps,
    fit_terrain,
    load_work,
    output_spec,
    piece_ids,
    save_work,
    steps_for_another,
    terrain_details,
    usual_from,
)
from core.terrain import (
    CORNERS,
    LAYOUT,
    SIDES,
    Stopped,
    Terrain,
    build_level,
    find_pieces,
    finish_terrain,
    ground_shape,
    most_looks,
    sample_ground,
    shows_pieces,
    simplify,
)
from core.tile import TileSettings

SPEC = OutputSpec((32, 32), is_terrain=True)
ON = ResizeSettings(True)
SKY, STONE = 10, 6  # empty pixels above and beside the ground, but for grass blades
DRAWN = 100


def drawing(noise: int = 12, extra: bool = True) -> np.ndarray:
    """Nine pieces with grass on top and stone at the sides, and two spare platforms."""
    rng = np.random.default_rng(3)
    picture = np.zeros((520, 420, 4), np.uint8)
    for row in range(3):
        for column in range(3):
            piece = np.zeros((DRAWN, DRAWN, 4), np.uint8)
            piece[...] = (120, 80, 40, 255)
            if column == 0:
                piece[:, :20] = (90, 90, 90, 255)
                piece[:, :STONE] = 0
            if column == 2:
                piece[:, -20:] = (90, 90, 90, 255)
                piece[:, -STONE:] = 0
            if row == 0:
                piece[SKY : SKY + 20] = (40, 160, 40, 255)  # hangs over the sides
                piece[:SKY] = 0
                piece[:SKY, 30:70:10] = piece[:SKY, 31:71:10] = (40, 160, 40, 255)
            if row == 2:
                piece[-8:, :30] = piece[-8:, 60:] = 0  # one stone hangs lower
            speck = rng.integers(-noise, noise + 1, (DRAWN, DRAWN, 1))
            solid = piece[..., 3] > 0
            piece[..., :3] = np.where(
                solid[..., None], np.clip(piece[..., :3] + speck, 0, 255), 0
            )
            y, x = 10 + row * 130, 10 + column * 130
            picture[y : y + DRAWN, x : x + DRAWN] = piece
    if extra:
        picture[420:480, 20:120] = picture[420:480, 200:400] = (120, 80, 40, 255)
    return picture


@pytest.fixture(scope="module")
def terrain() -> Terrain:
    made = finish_terrain(drawing(), 50, ON, SPEC)
    assert made is not None
    return made


def cell(terrain: Terrain, around: set[str]) -> np.ndarray:
    column, row = LAYOUT[frozenset(around)]
    width, height = terrain.tile
    part = terrain.pixels[row * height : (row + 1) * height]
    return part[:, column * width : (column + 1) * width]


def test_layout_has_one_place_for_each_surrounding() -> None:
    assert len(LAYOUT) == 47 == len(set(LAYOUT.values()))
    everything = [*SIDES, *CORNERS]
    for number in range(256):
        around = frozenset(p for i, p in enumerate(everything) if number >> i & 1)
        assert simplify(around) in LAYOUT


def test_finds_nine_pieces_and_ignores_spare_ones() -> None:
    boxes = find_pieces(drawing())
    assert boxes is not None
    assert [len(row) for row in boxes] == [3, 3, 3]
    assert boxes[1][1] == (140, 140, 240, 240)
    assert boxes[0][0] == (10, 10, 110, 110)


def test_other_pictures_are_refused() -> None:
    assert finish_terrain(np.zeros((200, 200, 4), np.uint8), 50, ON, SPEC) is None
    whole = np.full((200, 200, 4), 255, np.uint8)
    assert finish_terrain(whole, 50, ON, SPEC) is None
    missing = drawing(extra=False)
    missing[140:240, 140:240] = 0
    assert finish_terrain(missing, 50, ON, SPEC) is None


def test_background_of_any_even_colour_is_found() -> None:
    picture = np.full((520, 420, 4), 255, np.uint8)
    drawn = drawing()
    solid = drawn[..., 3] > 0
    picture[solid] = drawn[solid]
    steps = fit_terrain(Steps(resize=ON), picture)
    assert steps.background.colours == ("#FFFFFF",)
    (piece,) = apply_steps(picture, steps, SPEC)
    assert piece.terrain is not None
    noisy = np.random.default_rng(0).integers(0, 256, (90, 90, 4), np.uint8)
    noisy[..., 3] = 255
    assert fit_terrain(Steps(), noisy) == Steps()


def test_platform_pieces_are_recognised() -> None:
    drawn = drawing()
    assert shows_pieces(drawn)
    on_white = np.full_like(drawn, 255)
    on_white[drawn[..., 3] > 0] = drawn[drawn[..., 3] > 0]
    assert shows_pieces(on_white)


def test_nine_icons_are_not_platform_pieces() -> None:
    y, x = np.mgrid[0:420, 0:420]
    apart = np.hypot(x % 140 - 70, y % 140 - 70)
    for solid in (apart < 50, np.maximum(abs(x % 140 - 70), abs(y % 140 - 70)) < 50):
        picture = np.zeros((420, 420, 4), np.uint8)
        picture[solid] = (150, 60, 60, 255)  # round ones, then plain squares
        assert not shows_pieces(picture)
    assert not shows_pieces(np.zeros((200, 200, 4), np.uint8))


def test_size_and_surface(terrain: Terrain) -> None:
    assert terrain.pixels.shape == (6 * 32, 8 * 32, 4)
    left, top, right, bottom = terrain.insets
    assert 2 <= top <= 5
    assert 1 <= left <= 3 and 1 <= right <= 3
    assert 1 <= bottom <= 4


def test_inside_corner_is_open_only_at_its_corner(terrain: Terrain) -> None:
    around = {*SIDES, *CORNERS} - {"top_right"}
    alpha = cell(terrain, around)[..., 3]
    assert alpha[0, -1] < 10
    assert alpha[:, :24].min() >= 240
    assert alpha[8:].min() >= 240


@pytest.mark.parametrize("join", [0, 50, 100])
def test_neighbours_always_have_matching_outlines(join: int) -> None:
    made = finish_terrain(drawing(), join, ON, SPEC)
    assert made is not None
    rng = np.random.default_rng(1)
    ground = rng.random((14, 14)) < 0.6
    level = build_level(made, ground)[..., 3].astype(int)
    size = 32
    for row, column in np.argwhere(ground):
        y, x = row * size, column * size
        if column + 1 < 14 and ground[row, column + 1]:
            edge = level[y : y + size, x + size - 1 : x + size + 1]
            assert np.abs(edge[:, 0] - edge[:, 1]).max() <= 60
        if row + 1 < 14 and ground[row + 1, column]:
            edge = level[y + size - 1 : y + size + 1, x : x + size]
            assert np.abs(edge[0] - edge[1]).max() <= 60


def test_level_is_solid_inside(terrain: Terrain) -> None:
    level = build_level(terrain, np.ones((3, 3)))
    assert level[8:-6, 5:-5, 3].min() >= 240
    assert (level[0, :, 3] == 0).any()
    assert build_level(terrain, np.zeros((2, 2))).max() == 0


def test_pixel_art_has_hard_edges_and_few_colours() -> None:
    made = finish_terrain(
        drawing(), 50, ResizeSettings(True, pixels=True, colour_limit=8), SPEC
    )
    assert made is not None
    assert set(np.unique(made.pixels[..., 3])) == {0, 255}
    solid = made.pixels[made.pixels[..., 3] > 0]
    assert len(np.unique(solid, axis=0)) <= 8


def test_is_repeatable(terrain: Terrain) -> None:
    again = finish_terrain(drawing(), 50, ON, SPEC)
    assert again is not None
    assert np.array_equal(again.pixels, terrain.pixels)


@pytest.fixture(scope="module")
def varied() -> Terrain:
    other = drawing(noise=30)
    made = finish_terrain(
        drawing(), 50, ON, SPEC, 2, (("b.png", other), ("gone.png", None))
    )
    assert made is not None
    return made


@pytest.mark.slow
def test_versions_have_the_same_edges_and_other_insides(
    varied: Terrain, terrain: Terrain
) -> None:
    assert varied.versions == 4
    assert varied.unused == ("gone.png",)
    assert varied.pixels.shape == (4 * 6 * 32, 8 * 32, 4)
    sets = varied.pixels.reshape(4, 6 * 32, 8 * 32, 4).astype(int)
    assert np.array_equal(sets[0], terrain.pixels)
    column, row = LAYOUT[frozenset({*SIDES, *CORNERS})]
    first, *others = sets[:, row * 32 : row * 32 + 32, column * 32 : column * 32 + 32]
    for other in others:
        gap = np.abs(other - first).max(axis=2)
        assert max(gap[0].max(), gap[-1].max(), gap[:, 0].max(), gap[:, -1].max()) <= 6
        assert gap[10:22, 10:22].mean() > 2


@pytest.mark.slow
def test_versions_fit_together_in_any_order(varied: Terrain) -> None:
    ground = np.random.default_rng(4).random((14, 14)) < 0.6
    level = build_level(varied, ground)[..., 3].astype(int)
    for row, column in np.argwhere(ground):
        y, x = row * 32, column * 32
        if column + 1 < 14 and ground[row, column + 1]:
            edge = level[y : y + 32, x + 31 : x + 33]
            assert np.abs(edge[:, 0] - edge[:, 1]).max() <= 60
        if row + 1 < 14 and ground[row + 1, column]:
            edge = level[y + 31 : y + 33, x : x + 32]
            assert np.abs(edge[0] - edge[1]).max() <= 60


@pytest.mark.slow
@pytest.mark.parametrize(("versions", "total"), [(1, 3), (2, 6), (3, 9)])
def test_every_picture_gives_as_many_versions(versions: int, total: int) -> None:
    extra = (("b", drawing(20)), ("c", drawing(25)))
    made = finish_terrain(drawing(), 50, ON, SPEC, versions, extra)
    assert made is not None and made.versions == total


@pytest.mark.slow
def test_versions_stop_at_what_godot_can_show() -> None:
    assert most_looks((64, 64)) == 24
    assert most_looks((256, 256)) * 256 * 6 <= 16384
    assert most_looks((4000, 4000)) == 1
    extra = tuple((str(i), drawing(15 + i)) for i in range(5))
    made = finish_terrain(drawing(), 50, ON, SPEC, 6, extra)
    assert made is not None and made.versions == 24


@pytest.mark.slow
def test_remembered_versions_are_the_same_as_new_ones(varied: Terrain) -> None:
    terrain_module._finished = terrain_module._Finished()
    extra = (("b.png", drawing(noise=30)),)
    made = finish_terrain(drawing(), 50, ON, SPEC, 2, extra)
    assert made is not None and np.array_equal(made.pixels, varied.pixels)
    other = finish_terrain(drawing(), 51, ON, SPEC, 2, extra)
    assert other is not None and not np.array_equal(other.pixels, made.pixels)


def test_resizing_one_part_matches_resizing_everything() -> None:
    picture = np.random.default_rng(2).integers(0, 256, (150, 170, 4), np.uint8)
    whole = resize_part(picture, (60, 48), (0, 0, 60, 48))
    part = resize_part(picture, (60, 48), (20, 9, 41, 30))
    solid = whole[9:30, 20:41, 3] > 60
    gap = np.abs(whole[9:30, 20:41].astype(int) - part)
    assert gap[solid].max() <= 2


def test_can_be_stopped() -> None:
    with pytest.raises(Stopped):
        finish_terrain(drawing(noise=9), 50, ON, SPEC, stop=lambda: True)


def test_prompt_for_another_picture_suits_any_platform() -> None:
    text = another_version_text().lower()
    assert not {"stone", "crack", "plant", "grass"} & set(re.findall(r"[a-z]+", text))


def test_extra_pictures_are_remembered_but_not_passed_on(tmp_path: Path) -> None:
    project = create_project(tmp_path, "Test", PRESETS[-1])
    steps = Steps(tile=TileSettings(versions=5, extra=("b.png",)))
    save_work(project, Work({"a.png": ImageRecord(steps, "terrain", "a")}))
    assert load_work(project).images["a.png"].steps == steps
    assert usual_from(steps).tile == TileSettings(versions=5)
    assert steps_for_another(steps, ()).tile.extra == ()


def test_unusable_extra_picture_stops_saving() -> None:
    steps = Steps(resize=ON)
    shared = Shared(extra=(("bad.png", np.zeros((50, 50, 4), np.uint8)),))
    (piece,) = apply_steps(drawing(), steps, SPEC, shared)
    with pytest.raises(ProjectError, match="bad.png"):
        terrain_details(piece)


def test_ground_shape() -> None:
    full = frozenset({*SIDES, *CORNERS})
    insets = (3, 5, 4, 1)
    assert ground_shape(full, (32, 32), insets) == [(0, 0), (32, 0), (32, 32), (0, 32)]
    alone = ground_shape(frozenset(), (32, 32), insets)
    assert alone == [(3, 5), (28, 5), (28, 31), (3, 31)]
    notched = ground_shape(full - {"top_right"}, (32, 32), insets)
    assert notched == [(0, 0), (28, 0), (28, 5), (32, 5), (32, 32), (0, 32)]


def saved(tmp_path: Path) -> Project:
    project = create_project(tmp_path, "Test", PRESETS[-1])
    spec = output_spec(project, "terrain")
    pieces = apply_steps(drawing(), Steps(resize=ON), spec)
    ids = piece_ids("terrain_grass", pieces)
    details = {"terrain_grass": terrain_details(pieces[0])}
    export_assets(project, "terrain", ids, details=details)
    return project


def test_export_and_tile_set(tmp_path: Path) -> None:
    project = saved(tmp_path)
    files = package_files(project)
    assert "assets/platforms/terrain_grass.tres" in files
    entry = load_manifest(project)["assets"]["terrain_grass"]
    assert (entry["width"], entry["height"]) == (512, 3 * 384)
    assert entry["terrain"]["versions"] == 3
    assert entry["terrain"]["tile_width"] == entry["terrain"]["tile_height"] == 64
    text = files["assets/platforms/terrain_grass.tres"].read_text(encoding="utf-8")
    assert len(re.findall(r"^\d:\d+/0 = 0$", text, re.M)) == 3 * 47
    assert text.count("physics_layer_0/polygon_0/points") == 3 * 47
    assert text.count("terrains_peering_bit/top_side = 0") == 3 * sum(
        "top" in around for around in LAYOUT
    )
    guide = (project.output_folder / "ASSETS.md").read_text(encoding="utf-8")
    assert "## Platforms" in guide and "terrain_grass.tres" in guide
    prompts = (project.output_folder / "PROMPTS.md").read_text(encoding="utf-8")
    assert "Build a platform level" in prompts


def test_tile_set_goes_when_its_asset_does(tmp_path: Path) -> None:
    project = saved(tmp_path)
    update_package(project)
    manifest = load_manifest(project)
    manifest["assets"].clear()
    save_manifest(project, manifest)
    update_package(project)
    assert not (project.output_folder / "assets/platforms/terrain_grass.tres").exists()


def test_saving_other_pictures_is_refused(tmp_path: Path) -> None:
    project = create_project(tmp_path, "Test", PRESETS[-1])
    plain = np.full((64, 64, 4), 200, np.uint8)
    (piece,) = apply_steps(plain, Steps(resize=ON), output_spec(project, "terrain"))
    with pytest.raises(ProjectError, match="nine pieces"):
        terrain_details(piece)


def test_sample_level_shows_inside_corners() -> None:
    ground = sample_ground()
    assert ground.shape == (8, 14)
    assert ground.max() == 1


@pytest.mark.slow
def test_every_version_changes_colour_alike() -> None:
    other = drawing()
    other[..., 0] = np.where(other[..., 3] > 0, 200, 0)  # much redder
    shared = Shared(extra=(("other.png", other),))
    steps = Steps(resize=ON, tile=TileSettings(versions=2))
    (plain,) = apply_steps(drawing(), steps, SPEC, shared)
    grey = replace(steps, colour=ColourSettings(strength=-100))
    (made,) = apply_steps(drawing(), grey, SPEC, shared)
    assert made.terrain is not None and made.terrain.versions == 4
    assert np.array_equal(made.pixels[..., 3], plain.pixels[..., 3])
    visible = made.pixels[made.pixels[..., 3] > 0][:, :3].astype(int)
    assert (visible.max(axis=1) - visible.min(axis=1)).max() <= 1
