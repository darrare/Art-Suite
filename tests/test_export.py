"""Tests for saving assets and their manifest entries."""

import json
from pathlib import Path

import numpy as np
import pytest

from core.export import (
    FrameData,
    Margins,
    TileData,
    asset_exists,
    export_asset,
    export_assets,
    list_output,
    load_manifest,
    make_asset_id,
    remove_assets,
    sort_into_folders,
    unwanted_assets,
    suggest_name,
)
from core.image_io import load_image
from core.project import PRESETS, Project, ProjectError, create_project


def icon_path(project: Project, asset_id: str) -> Path:
    return project.output_folder / "assets/icons" / f"{asset_id}.png"


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return create_project(tmp_path, "Test", PRESETS[2])


def picture(seed: int, width: int = 7, height: int = 5) -> np.ndarray:
    rng = np.random.default_rng(seed)
    return rng.integers(0, 256, (height, width, 4), dtype=np.uint8)


@pytest.mark.parametrize(
    ("kind", "name", "expected"),
    [
        ("icon", "Copper Ore", "icon_copper_ore"),
        ("icon", "icon_copper_ore", "icon_copper_ore"),
        ("frame", "wood", "ui_frame_wood"),
        ("sprite", "  Goblin -- King's #2 ", "sprite_goblin_king_s_2"),
        ("tile", "Crème", "tile_creme"),
        ("icon", "OreChunks", "icon_ore_chunks"),
    ],
)
def test_asset_ids(kind: str, name: str, expected: str) -> None:
    assert make_asset_id(kind, name) == expected


@pytest.mark.parametrize("name", ["", "  ", "!!", "icon", "icon_", "x" * 80])
def test_unusable_names_are_refused(name: str) -> None:
    with pytest.raises(ProjectError):
        make_asset_id("icon", name)


def test_suggested_name() -> None:
    assert suggest_name("OreChunks.jpg") == "ore_chunks"


def test_png_matches_exactly_including_transparency(project: Project) -> None:
    pixels = picture(1)
    pixels[0, :, 3] = (0, 1, 127, 128, 254, 255, 0)
    path = export_asset(project, "icon", "icon_a", pixels)
    assert path == project.output_folder / "assets" / "icons" / "icon_a.png"
    np.testing.assert_array_equal(load_image(path), pixels)


def test_manifest_describes_the_asset(project: Project) -> None:
    export_asset(project, "icon", "icon_a", picture(1))
    data = json.loads((project.output_folder / "ui_manifest.json").read_text())
    assert data["manifest_version"] == 1
    assert data["project"]["base_unit"] == 64
    assert data["assets"]["icon_a"] == {
        "type": "icon",
        "file": "assets/icons/icon_a.png",
        "width": 7,
        "height": 5,
            "filter": "linear",
        "description": "a",
    }


def test_frame_and_tile_details_have_a_place(project: Project) -> None:
    frame = FrameData(Margins(1, 2, 3, 4), horizontal="tile", draw_center=False)
    export_asset(project, "frame", "ui_frame_a", picture(1), frame=frame)
    export_asset(project, "tile", "tile_a", picture(2), tile=TileData(True))
    assets = load_manifest(project)["assets"]
    assert assets["ui_frame_a"]["frame"] == {
        "margins": {"left": 1, "top": 2, "right": 3, "bottom": 4},
        "horizontal": "tile",
        "vertical": "stretch",
        "draw_center": False,
        "stretches": "both",
    }
    assert assets["tile_a"]["tile"] == {"seamless": True, "repeats": "both"}


def test_exporting_one_asset_leaves_the_others_alone(project: Project) -> None:
    first = export_asset(project, "icon", "icon_first", picture(1))
    extra = project.output_folder / "notes.txt"
    extra.write_text("keep me")
    bytes_before = first.read_bytes()
    entry_before = load_manifest(project)["assets"]["icon_first"]

    export_asset(project, "icon", "icon_second", picture(2))
    export_asset(project, "icon", "icon_second", picture(3, width=9))

    assert first.read_bytes() == bytes_before
    assert extra.read_text() == "keep me"
    assets = load_manifest(project)["assets"]
    assert assets["icon_first"] == entry_before
    assert assets["icon_second"]["width"] == 9
    assert sorted(p.name for p in project.output_folder.rglob("*") if p.is_file()) == [
        "icon_first.png",
        "icon_second.png",
        "notes.txt",
        "ui_manifest.json",
    ]


def test_existing_ids_are_noticed(project: Project) -> None:
    assert not asset_exists(project, "icon_a")
    export_asset(project, "icon", "icon_a", picture(1))
    assert asset_exists(project, "icon_a")
    icon_path(project, "icon_loose").write_bytes(b"x")
    assert asset_exists(project, "icon_loose")


def test_damaged_manifest_stops_the_export(project: Project) -> None:
    export_asset(project, "icon", "icon_a", picture(1))
    before = icon_path(project, "icon_a").read_bytes()
    manifest = project.output_folder / "ui_manifest.json"
    manifest.write_text("{")
    with pytest.raises(ProjectError, match="damaged"):
        export_asset(project, "icon", "icon_a", picture(2))
    assert manifest.read_text() == "{"
    assert icon_path(project, "icon_a").read_bytes() == before


def test_several_assets_save_together(project: Project) -> None:
    batch = [(f"icon_a_{n:02}", picture(n)) for n in range(1, 4)]
    paths = export_assets(project, "icon", batch)
    assert [path.name for path in paths] == [
        "icon_a_01.png",
        "icon_a_02.png",
        "icon_a_03.png",
    ]
    assert list(load_manifest(project)["assets"]) == [name for name, _ in batch]
    np.testing.assert_array_equal(load_image(paths[1]), batch[1][1])


def test_a_bad_batch_saves_nothing(project: Project) -> None:
    for batch in (
        [("icon_a", picture(1)), ("icon_a", picture(2))],
        [("icon_a", picture(1)), ("tile_b", picture(2))],
    ):
        with pytest.raises(ProjectError):
            export_assets(project, "icon", batch)
    assert not list(project.output_folder.rglob("*.png*"))


def delete(path: Path) -> bool:
    path.unlink()
    return True


def test_output_lists_mismatches(project: Project) -> None:
    assert list_output(project) == []
    export_assets(project, "icon", [("icon_a", picture(1)), ("icon_b", picture(2))])
    icon_path(project, "icon_b").rename(icon_path(project, "icon_loose"))
    found = {item.asset_id: item for item in list_output(project)}
    assert found["icon_a"].size == (7, 5) and found["icon_a"].is_listed
    assert found["icon_b"].size is None and found["icon_b"].asset_type == "icon"
    assert not found["icon_loose"].is_listed and found["icon_loose"].size == (7, 5)


def test_padded_frames_are_noticed(project: Project) -> None:
    frame = np.full((100, 100, 4), 200, np.uint8)
    export_asset(project, "frame", "ui_frame_good", frame)
    frame = np.pad(frame, ((10, 10), (0, 0), (0, 0)))
    export_asset(project, "frame", "ui_frame_gap", frame)
    export_asset(project, "icon", "icon_gap", frame)  # normal for an icon
    found = {item.asset_id: item.is_padded for item in list_output(project)}
    assert found == {"ui_frame_good": False, "ui_frame_gap": True, "icon_gap": False}


def test_removing_assets(project: Project) -> None:
    names = ("icon_a", "icon_b", "icon_c")
    export_assets(project, "icon", [(name, picture(1)) for name in names])
    assert remove_assets(project, ["icon_a"], delete) == ["icon_a"]
    assert [item.asset_id for item in list_output(project)] == ["icon_b", "icon_c"]
    assert list(load_manifest(project)["assets"]) == ["icon_b", "icon_c"]
    # A file that can't be deleted stays listed.
    assert remove_assets(project, ["icon_b"], lambda path: False) == []
    assert "icon_b" in load_manifest(project)["assets"]
    # A missing file only needs its entry removed.
    icon_path(project, "icon_c").unlink()
    assert remove_assets(project, ["icon_c"], delete) == ["icon_c"]
    assert list(load_manifest(project)["assets"]) == ["icon_b"]


def test_wrong_ids_are_refused(project: Project) -> None:
    for bad in ("copper", "ui_frame_wood", "icon_../x"):
        with pytest.raises(ProjectError):
            export_asset(project, "icon", bad, picture(1))


def test_every_type_has_its_folder(project: Project) -> None:
    export_asset(project, "frame", "ui_frame_oak", picture(1))
    export_asset(project, "terrain", "terrain_grass", picture(1))
    part = {"set": "character_slime", "part": "walk"}
    export_assets(
        project,
        "character",
        [("character_slime_walk", picture(1))],
        details={"character_slime_walk": part},
    )
    files = {i: e["file"] for i, e in load_manifest(project)["assets"].items()}
    assert files == {
        "character_slime_walk": "assets/characters/slime/character_slime_walk.png",
        "terrain_grass": "assets/platforms/terrain_grass.png",
        "ui_frame_oak": "assets/frames/ui_frame_oak.png",
    }
    assert all((project.output_folder / file).is_file() for file in files.values())


def test_older_packages_are_sorted_into_folders(project: Project) -> None:
    export_asset(project, "icon", "icon_a", picture(1))
    flat = project.output_folder / "assets/icon_a.png"
    icon_path(project, "icon_a").rename(flat)
    before = flat.read_bytes()
    entries = load_manifest(project)["assets"]
    entries["icon_a"]["file"] = "assets/icon_a.png"
    sort_into_folders(project, entries)
    assert entries["icon_a"]["file"] == "assets/icons/icon_a.png"
    assert icon_path(project, "icon_a").read_bytes() == before and not flat.exists()


def test_assets_that_nothing_belongs_to(project: Project) -> None:
    export_assets(project, "icon", [("icon_a", picture(1)), ("icon_b", picture(2))])
    (project.output_folder / "assets/icon_stray.png").write_bytes(b"x")
    assert unwanted_assets(project, {"icon_a"}) == ["icon_b", "icon_stray"]
    remove_assets(project, ["icon_b", "icon_stray"], lambda p: p.unlink() is None)
    assert unwanted_assets(project, {"icon_a"}) == []


def test_ids_in_a_manifest_cannot_lead_elsewhere(project: Project) -> None:
    export_asset(project, "icon", "icon_a", picture(1))
    manifest = project.output_folder / "ui_manifest.json"
    text = manifest.read_text(encoding="utf-8")
    manifest.write_text(text.replace('"icon_a": {', '"../../input/a": {'))
    with pytest.raises(ProjectError, match="damaged"):
        remove_assets(project, ["../../input/a"], lambda p: p.unlink() is None)
