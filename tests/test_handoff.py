"""Tests for the package that a game receives."""

import json
import re
import zipfile
from pathlib import Path

import numpy as np
import pytest

from core.export import (
    FrameData,
    Margins,
    TileData,
    export_asset,
    export_assets,
    load_manifest,
    remove_assets,
)
from core.handoff import (
    GAME_FOLDER,
    package_files,
    plan_send,
    publish_zip,
    send_to_game,
    set_description,
    update_package,
)
from core.project import PRESETS, ArtStyle, Project, ProjectError, create_project


def picture(width: int = 64, height: int = 64, alpha: int = 255) -> np.ndarray:
    result = np.full((height, width, 4), 90, np.uint8)
    result[..., 3] = alpha
    return result


@pytest.fixture
def project(tmp_path: Path) -> Project:
    made = create_project(tmp_path, "My Game!", PRESETS[-1])
    export_assets(made, "icon", [(f"icon_ore_{n:02}", picture()) for n in (1, 2, 3)])
    frame = picture(100, 80)
    frame[20:-20, 20:-20] = 0
    data = FrameData(Margins(21, 22, 23, 24), "tile", "tile_fit")
    export_asset(made, "frame", "ui_frame_oak", frame, frame=data)
    return made


@pytest.fixture
def game(tmp_path: Path) -> Path:
    folder = tmp_path / "game"
    folder.mkdir()
    (folder / "project.godot").write_text("config_version=5\n")
    (folder / "CLAUDE.md").write_text("mine")
    return folder


def read(project: Project, name: str) -> str:
    return (project.output_folder / name).read_text(encoding="utf-8")


def test_instructions_cover_every_asset(project: Project) -> None:
    set_description(project, "icon_ore_02", "  Copper | ore\n chunk ")
    update_package(project)
    text = read(project, "ASSETS.md")
    for asset_id in load_manifest(project)["assets"]:
        assert f"| `{asset_id}` |" in text
    assert "| `icon_ore_02` | Copper \\| ore chunk | 64x64 |" in text
    assert "| `icon_ore_01` | ore 01 |" in text
    assert "21, 22, 23, 24 | repeat | repeat to fit | 44x46 | empty |" in text
    assert "icon_ore_02.png" in text  # described assets are used as examples
    prompts = read(project, "PROMPTS.md")
    assert "`icon_ore_01` to `icon_ore_03`" in prompts and "`ui_frame_oak`" in prompts
    assert "## Tiles" not in text and "## Sprites" not in text


def test_only_real_assets_are_mentioned(project: Project) -> None:
    export_asset(project, "tile", "tile_grass", picture())
    export_asset(project, "sprite", "sprite_hero", picture())
    export_asset(project, "frame", "ui_frame_fixed", picture())
    update_package(project)
    listed = set(load_manifest(project)["assets"])
    text = read(project, "ASSETS.md") + read(project, "PROMPTS.md")
    text = text.replace("`tile_size`", "")  # a setting in Godot
    assert set(re.findall(r"\b(?:icon|tile|ui_frame|sprite)_[a-z]+\w*", text)) == listed
    for path in re.findall(rf"res://{GAME_FOLDER}/(assets/[\w/]+\.\w+)", text):
        assert (project.output_folder / path).is_file()
    assert "can't be stretched" in text


def test_texture_filter_follows_the_art_style(project: Project) -> None:
    update_package(project)
    assert "must be **Linear**" in read(project, "ASSETS.md")
    project.art_style = ArtStyle.PIXEL
    update_package(project)  # what is already saved is still painted
    assert "must be **Linear**" in read(project, "ASSETS.md")
    for asset_id in load_manifest(project)["assets"]:
        kind = "frame" if "frame" in asset_id else "icon"
        export_asset(project, kind, asset_id, picture())
    update_package(project)
    assert "default_texture_filter=0" in read(project, "ASSETS.md")
    assert load_manifest(project)["project"]["art_style"] == "pixel"


def test_stylebox_matches_the_manifest(project: Project) -> None:
    update_package(project)
    text = read(project, "assets/frames/ui_frame_oak.tres")
    assert f'path="res://{GAME_FOLDER}/assets/frames/ui_frame_oak.png"' in text
    for line in (
        "texture_margin_left = 21.0",
        "texture_margin_bottom = 24.0",
        "axis_stretch_horizontal = 1",
        "axis_stretch_vertical = 2",
    ):
        assert line in text
    assert "draw_center" not in text


def test_descriptions_survive_saving_again(project: Project) -> None:
    set_description(project, "icon_ore_01", "Gold ore")
    export_asset(project, "icon", "icon_ore_01", picture())
    assert load_manifest(project)["assets"]["icon_ore_01"]["description"] == "Gold ore"
    set_description(project, "icon_ore_01", " ")
    assert load_manifest(project)["assets"]["icon_ore_01"]["description"] == "ore 01"
    with pytest.raises(ProjectError):
        set_description(project, "icon_nothing", "x")


def test_removed_assets_leave_the_instructions(project: Project) -> None:
    update_package(project)

    def discard(path: Path) -> bool:
        path.unlink()
        return True

    remove_assets(project, ["ui_frame_oak"], discard)
    update_package(project)
    assert "ui_frame_oak" not in read(project, "ASSETS.md") + read(project, "PROMPTS.md")
    assert not (project.output_folder / "assets/frames/ui_frame_oak.tres").exists()


def test_zip_holds_the_whole_package(project: Project, tmp_path: Path) -> None:
    (project.output_folder / "assets/icons/icon_stray.png").write_bytes(b"x")
    target = tmp_path / "art.zip"
    assert publish_zip(project, target) == 4
    with zipfile.ZipFile(target) as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read(f"{GAME_FOLDER}/ui_manifest.json"))
    assert names == {f"{GAME_FOLDER}/{name}" for name in package_files(project)}
    for entry in manifest["assets"].values():
        assert f"{GAME_FOLDER}/{entry['file']}" in names
    assert not any("stray" in name for name in names)


def test_sending_only_touches_its_own_files(project: Project, game: Path) -> None:
    (game / GAME_FOLDER / "assets/icons").mkdir(parents=True)
    for name in ("CLAUDE.md", "assets/icons/icon_old.png", "assets/icons/icon_ore_01.png.import"):
        (game / GAME_FOLDER / name).write_text("theirs")
    plan = plan_send(project, game)
    assert len(plan.new) == 8 and not plan.replaced
    assert plan.left_over == ("assets/icons/icon_old.png",)
    assert not (game / GAME_FOLDER / "ASSETS.md").exists()  # planning changes nothing
    send_to_game(project, plan)
    assert (game / "CLAUDE.md").read_text() == "mine"
    for name in ("CLAUDE.md", "assets/icons/icon_old.png", "assets/icons/icon_ore_01.png.import"):
        assert (game / GAME_FOLDER / name).read_text() == "theirs"
    assert len(plan_send(project, game).unchanged) == 8

    export_asset(project, "icon", "icon_ore_01", picture(alpha=100))
    again = plan_send(project, game)
    assert again.replaced == ("assets/icons/icon_ore_01.png",) and not again.new
    send_to_game(project, again)
    assert not list(game.rglob("*.tmp"))


def test_problems_stop_the_package(project: Project, tmp_path: Path, game: Path) -> None:
    with pytest.raises(ProjectError, match="project.godot"):
        plan_send(project, tmp_path)
    (project.output_folder / "assets/icons/icon_ore_02.png").unlink()
    with pytest.raises(ProjectError, match="icon_ore_02"):
        plan_send(project, game)
    empty = create_project(tmp_path, "Empty", PRESETS[0])
    with pytest.raises(ProjectError, match="Nothing"):
        publish_zip(empty, tmp_path / "no.zip")
    assert not (tmp_path / "no.zip").exists()


def test_buttons_and_bars_are_explained(project: Project) -> None:
    data = FrameData(Margins(20, 20, 20, 20))
    states = ("hover", "normal", "pressed")
    ids = [f"ui_button_play_{state}" for state in states]
    export_assets(
        project,
        "button",
        [(asset_id, picture(200, 60)) for asset_id in ids],
        dict.fromkeys(ids, data),
        details={i: {"set": "ui_button_play", "part": s} for i, s in zip(ids, states)},
    )
    frame = picture(200, 60)
    frame[10:-10, 10:-10] = 0
    area = {"left": 9, "top": 9, "right": 9, "bottom": 9}
    for part, rgba, more in (
        ("frame", frame, {"fill_area": area}),
        ("fill", picture(180, 40), {}),
    ):
        name = f"ui_bar_health_{part}"
        about = {name: {"set": "ui_bar_health", "part": part, **more}}
        export_assets(project, "bar", [(name, rgba)], {name: data}, details=about)
    update_package(project)
    text = read(project, "ASSETS.md")
    order = [text.index(f'override("{state}"') for state in ("normal", "hover")]
    assert order == sorted(order)
    assert "| `ui_button_play` | pressed | `ui_button_play_pressed` |" in text
    assert "fill.offset_right = -9" in text and "| 9, 9, 9, 9 | empty |" in text
    assert text.index("bar.add_child(fill)") < text.index("bar.add_child(frame)")
    style = read(project, "assets/buttons/ui_button_play_hover.tres")
    assert "content_margin_top = 8.0" in style
    prompts = read(project, "PROMPTS.md")
    assert "health bar scene" in prompts and "`ui_button_play`" in prompts


def test_the_typed_name_describes_an_asset_until_the_user_does(
    project: Project,
) -> None:
    def save(name: str) -> str:
        about = {"ui_button_big_play": {"set": "ui_button_big_play"}}
        export_assets(
            project,
            "button",
            [("ui_button_big_play", picture(90, 30))],
            details=about,
            names={"ui_button_big_play": name},
        )
        return load_manifest(project)["assets"]["ui_button_big_play"]["description"]

    assert save("big_play") == "big play"
    assert save("Big Play") == "Big Play"
    set_description(project, "ui_button_big_play", "starts the game")
    assert save("Big Play") == "starts the game"


def test_a_3_slice_is_said_to_keep_its_height(project: Project) -> None:
    ribbon = picture(200, 60)
    data = FrameData(Margins(40, 0, 40, 0), stretches="wide")
    others = [i for i in load_manifest(project)["assets"] if i.startswith("ui_frame")]
    remove_assets(project, others, lambda path: path.unlink() is None)
    export_asset(project, "frame", "ui_frame_ribbon", ribbon, data)
    update_package(project)
    text = read(project, "ASSETS.md")
    assert "| stretch | never | 80x60, **height fixed** |" in text
    assert "Vector2(480, 60)" in text and "SIZE_SHRINK_CENTER" in text
    entry = load_manifest(project)["assets"]["ui_frame_ribbon"]
    assert entry["frame"]["stretches"] == "wide"
    assert not entry["frame"]["center_is_empty"]


def test_a_menu_is_never_made_from_a_3_slice(project: Project) -> None:
    ribbon = FrameData(Margins(40, 0, 40, 0), stretches="wide")
    export_asset(project, "frame", "ui_frame_a_ribbon", picture(200, 60), ribbon)
    update_package(project)
    assert "ui_frame_a_ribbon" not in read(project, "PROMPTS.md")


def test_pixel_art_among_painted_assets_gets_its_own_filter(project: Project) -> None:
    update_package(project)
    assert "NEAREST" not in read(project, "ASSETS.md")
    crisp = {"icon_gem": {"filter": "nearest"}, "ui_button_go": {"filter": "nearest"}}
    export_assets(project, "icon", [("icon_gem", picture())], details=crisp)
    margins = FrameData(Margins(9, 9, 9, 9))
    export_assets(
        project,
        "button",
        [("ui_button_go", picture())],
        {"ui_button_go": margins},
        details=crisp,
    )
    update_package(project)
    text = read(project, "ASSETS.md")
    assert "painted, smooth, and some pixel art" in text
    assert "must be **Linear**" in text
    assert "look blurry with that" in text and "`icon_gem`, `ui_button_go`" in text
    assert (
        "button.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST\nbutton.add" in text
    )
    assert "icon.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST" in text
    assert "panel.texture_filter" not in text  # the frame is painted
    entries = load_manifest(project)["assets"]
    assert entries["icon_ore_01"]["filter"] == "linear"
    assert entries["icon_gem"]["filter"] == "nearest"


def test_all_pixel_art_in_a_painted_project_uses_one_setting(tmp_path: Path) -> None:
    made = create_project(tmp_path, "Crisp", PRESETS[-1])
    crisp = {"icon_gem": {"filter": "nearest"}}
    export_assets(made, "icon", [("icon_gem", picture())], details=crisp)
    update_package(made)
    text = read(made, "ASSETS.md")
    assert "must be **Nearest**" in text and "Exceptions" not in text
    assert "Art style: pixel art\n" in text


def test_assets_saved_before_filters_follow_the_project(project: Project) -> None:
    path = project.output_folder / "ui_manifest.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for entry in data["assets"].values():
        del entry["filter"]
    path.write_text(json.dumps(data), encoding="utf-8")
    update_package(project)
    entries = load_manifest(project)["assets"].values()
    assert {entry["filter"] for entry in entries} == {"linear"}


def test_tiles_say_which_way_they_repeat(project: Project) -> None:
    export_asset(project, "tile", "tile_grass", picture(), tile=TileData(True))
    update_package(project)
    text = read(project, "ASSETS.md")
    assert "texture_region_size" in text and "repeat one way" not in text
    strip = TileData(True, "wide")
    export_asset(project, "tile", "tile_ground", picture(80, 50), tile=strip)
    update_package(project)
    text = read(project, "ASSETS.md")
    assert "| `tile_ground` | ground | 80x50 | side by side |" in text
    assert "strip.size = Vector2(480, 50)" in text
    assert "ground.size = Vector2(256, 256)" in text
    prompts = read(project, "PROMPTS.md")
    assert "cover the screen with `tile_grass`" in prompts
    assert "ground from `tile_ground`" in prompts


def moves(pictures: int, frames: list[int], loops: bool = True) -> dict[str, object]:
    return {
        "frame_width": 40,
        "frame_height": 30,
        "columns": 2,
        "pictures": pictures,
        "frames": frames,
        "speed": 12.0,
        "loops": loops,
        "feet": {"x": 20, "y": 27},
        "body": {"width": 16, "height": 24},
    }


def save_slime(project: Project, *actions: str) -> None:
    made = {
        "walk": moves(3, [0, 1, 2, 1]),
        "idle": moves(2, [0, 1]),
        "die": moves(4, [0, 1, 2, 3], loops=False),
    }
    export_assets(
        project,
        "character",
        [(f"character_slime_{a}", picture(80, 60)) for a in actions],
        details={
            f"character_slime_{a}": {
                "animation": made[a],
                "set": "character_slime",
                "part": a,
            }
            for a in actions
        },
    )
    update_package(project)


def test_a_character_gets_one_file_with_all_its_actions(project: Project) -> None:
    save_slime(project, "walk", "idle", "die")
    entry = load_manifest(project)["assets"]["character_slime_walk"]
    assert entry["spriteframes"] == "assets/characters/slime/character_slime.tres"
    text = read(project, "assets/characters/slime/character_slime.tres")
    assert re.findall(r'"name": &"(\w+)"', text) == ["idle", "walk", "die"]
    assert re.findall(r'"loop": (\w+)', text) == ["true", "true", "false"]
    assert text.count("[sub_resource") == 9 and "load_steps=13 " in text
    assert text.count('"texture": SubResource("walk_1")') == 2  # shown twice
    third = text[text.index('id="walk_2"') :]
    assert "region = Rect2(0, 30, 40, 30)" in third.splitlines()[2]
    assert f'path="res://{GAME_FOLDER}/assets/characters/slime/character_slime_die.png"' in text
    assert "assets/characters/slime/character_slime.tres" in package_files(project)


def test_instructions_for_a_character(project: Project) -> None:
    save_slime(project, "walk", "idle", "die")
    text, prompts = read(project, "ASSETS.md"), read(project, "PROMPTS.md")
    assert "sprite.offset = Vector2(-20, -27)" in text
    assert 'sprite.play("idle")' in text and 'sprite.play("die")\nawait' in text
    assert "| `walk` | `character_slime_walk` | 4 | 12 | 0.33 s | repeats |" in text
    assert "| `die` | `character_slime_die` | 4 | 12 | 0.33 s | once |" in text
    assert "itself is 16x24" in text
    assert "`character_slime`, which has the animations `idle`, `walk`, `die`" in prompts


def test_removing_actions_updates_the_character(project: Project) -> None:
    save_slime(project, "walk", "idle")
    remove_assets(project, ["character_slime_walk"], lambda p: p.unlink() is None)
    update_package(project)
    assert "walk" not in read(project, "assets/characters/slime/character_slime.tres")
    remove_assets(project, ["character_slime_idle"], lambda p: p.unlink() is None)
    update_package(project)
    assert not (project.output_folder / "assets/characters/slime/character_slime.tres").exists()
    assert "## Characters" not in read(project, "ASSETS.md")
