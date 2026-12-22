"""Tests for project settings and folders."""

import json
from pathlib import Path

import pytest

from core.project import (
    PRESETS,
    ArtStyle,
    Palette,
    Project,
    ProjectError,
    create_project,
    default_asset_sizes,
    import_image,
    picture_file_name,
    list_projects,
    load_project,
    parse_colours,
    save_project,
)

PAINTED = PRESETS[2]


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return create_project(tmp_path, "Test Game", PAINTED)


def test_preset_fills_in_settings(project: Project) -> None:
    assert project.art_style is ArtStyle.SMOOTH
    assert project.base_unit == 64
    assert project.asset_sizes["icon"] == (64, 64)
    assert project.game_resolution == (1920, 1080)
    assert project.input_folder.is_dir()
    assert project.output_folder.is_dir()


def test_all_settings_survive_save_and_load(project: Project) -> None:
    project.name = "Renamed é"
    project.art_style = ArtStyle.PIXEL
    project.base_unit = 16
    project.asset_sizes = default_asset_sizes(16) | {"sprite": (16, 24)}
    project.game_resolution = (1280, 720)
    project.palette = Palette(12, ["#112233"])
    project.godot_folder = "D:/games/test"
    project.prompts.mood = "gloomy"
    project.prompts.background = "green"
    project.prompts.style.edit("my style", "suggested")
    project.prompts.asset_types["tile"].edit("my tile", "suggested tile")

    save_project(project)

    assert load_project(project.folder) == project


def test_transparent_background_choice_is_saved(project: Project) -> None:
    project.prompts.background = "transparent"
    save_project(project)
    assert load_project(project.folder) == project


def test_missing_optional_settings_get_defaults(project: Project) -> None:
    path = project.folder / "project.json"
    path.write_text('{"name": "Old", "art_style": "pixel", "base_unit": 32}')
    loaded = load_project(project.folder)
    assert loaded.asset_sizes == default_asset_sizes(32)
    assert not loaded.prompts.style.is_edited


@pytest.mark.parametrize(
    "content",
    ["{", "[]", '{"name": "x"}', '{"name": "x", "art_style": "pixel", "base_unit": 0}'],
)
def test_damaged_settings_are_reported_and_kept(
    project: Project, content: str
) -> None:
    path = project.folder / "project.json"
    path.write_text(content)
    with pytest.raises(ProjectError, match="damaged"):
        load_project(project.folder)
    assert path.read_text() == content


def test_newer_file_version_is_refused(project: Project) -> None:
    path = project.folder / "project.json"
    path.write_text(json.dumps(json.loads(path.read_text()) | {"version": 99}))
    with pytest.raises(ProjectError, match="newer version"):
        load_project(project.folder)


def test_duplicate_and_empty_names_are_refused(tmp_path: Path) -> None:
    create_project(tmp_path, "Game", PAINTED)
    with pytest.raises(ProjectError, match="already"):
        create_project(tmp_path, "Game", PAINTED)
    for name in ("", "  ", "..."):
        with pytest.raises(ProjectError, match="name"):
            create_project(tmp_path, name, PAINTED)


def test_awkward_names_stay_inside_the_root(tmp_path: Path) -> None:
    for name in ("../escape", "a:b?", "CON"):
        created = create_project(tmp_path, name, PAINTED)
        assert created.folder.parent == tmp_path
        assert created.name == name
    assert len(list_projects(tmp_path)) == 3


def test_parse_colours() -> None:
    assert parse_colours("#a1b2c3, FFFFFF\n#A1B2C3") == ["#A1B2C3", "#FFFFFF"]
    assert parse_colours("  ") == []
    with pytest.raises(ProjectError, match="red"):
        parse_colours("red")


def test_import_never_overwrites(project: Project, tmp_path: Path) -> None:
    source = tmp_path / "ore.png"
    source.write_bytes(b"first")
    first = import_image(project, source)
    assert first == project.input_folder / "ore.png"
    assert import_image(project, source) == first  # same content is reused
    assert import_image(project, first) == first  # already in the project

    source.write_bytes(b"other")
    second = import_image(project, source)
    assert second.name == "ore_2.png"
    assert first.read_bytes() == b"first"
    assert second.read_bytes() == b"other"
    assert source.read_bytes() == b"other"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("copper ore", "copper ore.png"),
        ('  a/b: "c"?  ', "a b c.png"),
        ("..", "picture.png"),
        ("", "picture.png"),
        ("con", "picture con.png"),
    ],
)
def test_pasted_pictures_get_a_usable_file_name(text: str, expected: str) -> None:
    assert picture_file_name(text) == expected
