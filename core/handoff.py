"""The package a game receives: its instructions, and ways to deliver it.

``ASSETS.md`` and ``PROMPTS.md`` are written entirely from the manifest, so they
can't disagree with it. The reader knows nothing about ArtSuite.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from core.export import (
    MANIFEST_FILE,
    asset_folder,
    default_description,
    filter_name,
    load_manifest,
    project_info,
    save_manifest,
    sort_into_folders,
)
from core.frame import BOTH, TALL, TILE, TILE_FIT, WIDE, smallest_size
from core.project import ASSET_TYPES, TERRAIN_SHEET, Project, ProjectError
from core.terrain import LAYOUT, ground_shape
from core.ui_kit import in_order

GAME_FOLDER = "artsuite"  # the package's folder inside a Godot project
GAME_PATH = f"res://{GAME_FOLDER}"
ASSETS_FILE, PROMPTS_FILE = "ASSETS.md", "PROMPTS.md"
NO_DESCRIPTION = "*(no description, look at the picture)*"
MAX_DESCRIPTION = 200
_STRETCH_NUMBERS = {TILE: 1, TILE_FIT: 2}  # Godot's names for these; stretch is 0
_STATES = ("normal", "hover", "pressed", "disabled")
_STYLES = {True: "pixel art", False: "painted, smooth"}
_FILTERS = {
    True: "CanvasItem.TEXTURE_FILTER_NEAREST",
    False: "CanvasItem.TEXTURE_FILTER_LINEAR",
}
_SIDE_WORDS = {TILE: "repeat", TILE_FIT: "repeat to fit"}
# What Godot calls the neighbours of a tile, clockwise from the right.
_PEERS = {
    "right": "right_side",
    "bottom_right": "bottom_right_corner",
    "bottom": "bottom_side",
    "bottom_left": "bottom_left_corner",
    "left": "left_side",
    "top_left": "top_left_corner",
    "top": "top_side",
    "top_right": "top_right_corner",
}
Entries = dict[str, dict[str, Any]]


# --- Keeping the package up to date ---


def update_package(project: Project) -> None:
    """Bring everything that is generated in line with the saved assets.

    Raises:
        ProjectError: if the manifest is damaged or a file can't be written.
    """
    manifest = load_manifest(project)
    manifest["project"] = project_info(project)
    entries: Entries = manifest["assets"]
    texts: dict[Path, str] = {}
    folder = project.output_folder / "assets"
    try:
        sort_into_folders(project, entries)
    except OSError as error:
        raise ProjectError(
            f"The saved pictures couldn't be sorted into folders: {error.strerror}."
        ) from error
    for asset_id, entry in entries.items():
        beside = entry["file"].removesuffix(".png") + ".tres"
        if not entry.get("description"):
            entry["description"] = default_description(asset_id, entry)
        # Saved before single images could be pixel art, so it follows the project.
        entry.setdefault("filter", filter_name(project.is_pixel_art))
        if "frame" in entry:
            entry["frame"]["center_is_empty"] = _center_is_empty(
                project.output_folder / entry["file"], entry
            )
            entry["stylebox"] = beside
            texts[project.output_folder / beside] = stylebox_text(asset_id, entry)
        else:
            entry.pop("stylebox", None)
        if "terrain" in entry:
            entry["tileset"] = beside
            texts[project.output_folder / beside] = tileset_text(asset_id, entry)
        else:
            entry.pop("tileset", None)
    for name, actions in _characters(entries).items():
        file = f"{asset_folder('character', name)}/{name}.tres"
        for entry in actions.values():
            entries[entry["id"]]["spriteframes"] = file
        texts[project.output_folder / file] = spriteframes_text(actions)
    texts[project.output_folder / ASSETS_FILE] = assets_text(manifest)
    texts[project.output_folder / PROMPTS_FILE] = prompts_text(manifest)
    save_manifest(project, manifest)
    try:
        for path, text in texts.items():
            _write(path, text)
        for pattern in ("ui_*.tres", "terrain_*.tres", "character_*.tres"):
            for old in list(folder.rglob(pattern)):  # generated for a removed asset
                if old not in texts:
                    old.unlink()
        for old in sorted(folder.rglob("*"), reverse=True):  # the deepest first
            if old.is_dir() and not any(old.iterdir()):
                old.rmdir()
    except OSError as error:
        raise ProjectError(
            f"The instructions for the game couldn't be written: {error.strerror}."
        ) from error


def set_description(project: Project, asset_id: str, text: str) -> str:
    """Remember what an asset shows, and return it. Empty goes back to its name.

    Raises:
        ProjectError: if the asset isn't in the manifest or it can't be saved.
    """
    manifest = load_manifest(project)
    if asset_id not in manifest["assets"]:
        raise ProjectError(f"There is no asset called {asset_id}.")
    text = " ".join(text.split())[:MAX_DESCRIPTION]
    entry = manifest["assets"][asset_id]
    entry["description"] = text or default_description(asset_id, entry)
    save_manifest(project, manifest)
    return entry["description"]


def _write(path: Path, text: str) -> None:
    if path.exists() and path.read_bytes() == text.encode("utf-8"):
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".tmp")
    part.write_bytes(text.encode("utf-8"))
    os.replace(part, path)


def _center_is_empty(path: Path, entry: dict[str, Any]) -> bool:
    if not entry["frame"]["draw_center"]:
        return True
    try:
        with Image.open(path) as picture:
            alpha = np.array(picture.convert("RGBA"))[..., 3]
    except (OSError, ValueError, SyntaxError):
        return False  # a missing picture is reported when the package is sent
    margins = entry["frame"]["margins"]
    height, width = alpha.shape
    if "fill_area" in entry:
        margins = entry["fill_area"]  # what matters is where the fill goes
    elif _direction(entry) == WIDE:  # its margins include the top and bottom edges
        margins = {**margins, "top": height * 2 // 5, "bottom": height * 2 // 5}
    elif _direction(entry) == TALL:
        margins = {**margins, "left": width * 2 // 5, "right": width * 2 // 5}
    middle = alpha[
        margins["top"] : height - margins["bottom"],
        margins["left"] : width - margins["right"],
    ]
    return middle.size == 0 or float(np.median(middle)) < 128


def _direction(entry: dict[str, Any]) -> str:
    return entry["frame"].get("stretches", BOTH)


def _least(entry: dict[str, Any]) -> tuple[int, int]:
    """The smallest size a stretchable asset can be drawn at."""
    guides = tuple(entry["frame"]["margins"].values())
    return smallest_size(guides, _direction(entry), (entry["width"], entry["height"]))


def _least_text(entry: dict[str, Any]) -> str:
    fixed = {WIDE: ", **height fixed**", TALL: ", **width fixed**"}
    return "x".join(map(str, _least(entry))) + fixed.get(_direction(entry), "")


def _sample_size(entry: dict[str, Any], width: int, height: int) -> tuple[int, int]:
    """A size for sample code, near the one given, that suits the asset."""
    least, direction = _least(entry), _direction(entry)
    return (
        least[0] if direction == TALL else max(width, least[0] * 2),
        least[1] if direction == WIDE else max(height, least[1]),
    )


def _fixed_rule(entries: Entries) -> list[str]:
    """How to use 3-slice assets, if there are any."""
    if all(_direction(e) == BOTH for e in entries.values() if "frame" in e):
        return []
    return [
        "**Height fixed** or **width fixed** in the table means that it only grows the "
        "other way (3-slice). Keep it at exactly that height or width, or its ends "
        "distort. Containers stretch their children, so inside one also set "
        "`size_flags_vertical = Control.SIZE_SHRINK_CENTER` for a fixed height, or "
        "`size_flags_horizontal` for a fixed width. Its text or contents must fit "
        "inside, because they would push it larger."
    ]


def stylebox_text(asset_id: str, entry: dict[str, Any]) -> str:
    """A Godot ``StyleBoxTexture`` resource with a frame's exact settings."""
    frame = entry["frame"]
    lines = [
        '[gd_resource type="StyleBoxTexture" load_steps=2 format=3]',
        "",
        f'[ext_resource type="Texture2D" path="{GAME_PATH}/{entry["file"]}" id="1"]',
        "",
        "[resource]",
        'texture = ExtResource("1")',
    ]
    for side in ("left", "top", "right", "bottom"):
        lines.append(f"texture_margin_{side} = {float(frame['margins'][side])}")
    for axis in ("horizontal", "vertical"):
        number = _STRETCH_NUMBERS.get(frame[axis], 0)
        if number:
            lines.append(f"axis_stretch_{axis} = {number}")
    if not frame["draw_center"]:
        lines.append("draw_center = false")
    if entry["type"] == "button":  # room for text, which may overlap the corners
        for side in ("top", "bottom"):
            lines.append(
                f"content_margin_{side} = {float(round(frame['margins'][side] * 0.4))}"
            )
    return "\n".join(lines) + "\n"


# --- ASSETS.md ---


def tileset_text(asset_id: str, entry: dict[str, Any]) -> str:
    """A Godot TileSet that picks the right platform piece by itself."""
    terrain = entry["terrain"]
    size = (terrain["tile_width"], terrain["tile_height"])
    surface = terrain["surface"]
    insets = (surface["left"], surface["top"], surface["right"], surface["bottom"])
    name = json.dumps(entry.get("description") or asset_id, ensure_ascii=False)
    pieces = []
    places = [
        (around, column, row + version * TERRAIN_SHEET[1])
        for version in range(terrain.get("versions", 1))
        for around, (column, row) in LAYOUT.items()
    ]
    for around, column, row in places:
        at = f"{column}:{row}/0"
        points = ", ".join(
            f"{x - size[0] / 2:g}, {y - size[1] / 2:g}"
            for x, y in ground_shape(around, size, insets)
        )
        pieces += [
            f"{at} = 0",
            f"{at}/terrain_set = 0",
            f"{at}/terrain = 0",
            *(
                f"{at}/terrains_peering_bit/{peer} = 0"
                for place, peer in _PEERS.items()
                if place in around
            ),
            f"{at}/physics_layer_0/polygon_0/points = PackedVector2Array({points})",
        ]
    vector = f"Vector2i({size[0]}, {size[1]})"
    return (
        '[gd_resource type="TileSet" load_steps=3 format=3]\n\n'
        f'[ext_resource type="Texture2D" path="{GAME_PATH}/{entry["file"]}" id="1"]\n\n'
        '[sub_resource type="TileSetAtlasSource" id="1"]\n'
        'texture = ExtResource("1")\n'
        f"texture_region_size = {vector}\n" + "\n".join(pieces) + "\n\n"
        "[resource]\n"
        f"tile_size = {vector}\n"
        "physics_layer_0/collision_layer = 1\n"
        "terrain_set_0/mode = 0\n"
        f"terrain_set_0/terrain_0/name = {name}\n"
        "terrain_set_0/terrain_0/color = Color(0.4, 0.75, 0.3, 1)\n"
        'sources/0 = SubResource("1")\n'
    )


def _characters(entries: Entries) -> dict[str, Entries]:
    """The actions of each character by name, in their usual order."""
    moving = {i: e for i, e in entries.items() if "animation" in e}
    return {
        name: {part: parts[part] for part in in_order("character", list(parts))}
        for name, parts in _sets(moving).items()
    }


def spriteframes_text(actions: Entries) -> str:
    """A Godot ``SpriteFrames`` resource with every action of a character."""
    pictures, regions, animations = [], [], []
    for number, (action, entry) in enumerate(actions.items(), start=1):
        moves = entry["animation"]
        wide, tall = moves["frame_width"], moves["frame_height"]
        pictures.append(
            f'[ext_resource type="Texture2D" path="{GAME_PATH}/{entry["file"]}" '
            f'id="{number}"]'
        )
        for index in range(moves["pictures"]):
            row, column = divmod(index, moves["columns"])
            regions.append(
                f'[sub_resource type="AtlasTexture" id="{action}_{index}"]\n'
                f'atlas = ExtResource("{number}")\n'
                f"region = Rect2({column * wide}, {row * tall}, {wide}, {tall})"
            )
        frames = ", ".join(
            f'{{\n"duration": 1.0,\n"texture": SubResource("{action}_{index}")\n}}'
            for index in moves["frames"]
        )
        animations.append(
            f'{{\n"frames": [{frames}],\n"loop": {json.dumps(moves["loops"])},\n'
            f'"name": &"{action}",\n"speed": {float(moves["speed"])}\n}}'
        )
    steps = len(pictures) + len(regions) + 1
    return (
        f'[gd_resource type="SpriteFrames" load_steps={steps} format=3]\n\n'
        + "\n".join(pictures)
        + "\n\n"
        + "\n\n".join(regions)
        + f"\n\n[resource]\nanimations = [{', '.join(animations)}]\n"
    )


def assets_text(manifest: dict[str, Any]) -> str:
    """Instructions for using the assets, for a reader who has only the package."""
    info, entries = manifest["project"], manifest["assets"]
    styles = {_is_pixel(entry) for entry in entries.values()}
    pixel = styles.pop() if len(styles) == 1 else info["art_style"] == "pixel"
    others = [i for i, entry in entries.items() if _is_pixel(entry) != pixel]
    width, height = info["game_resolution"]
    parts = [
        f"# {info['name']}: 2D art for Godot 4.8",
        "This folder holds finished art for the game. Read this file before using "
        "any of it. It was generated by ArtSuite, the tool the game's owner uses to "
        "prepare art, and **everything in this folder is replaced on the next "
        "export**, so never edit or add files here.",
        "- `assets/`: the pictures, in a folder for each type, plus a `.tres` file for each stretchable frame "
        "(a style), each set of platform pieces (a `TileSet`) and each character (its "
        "animations)\n"
        f"- `{MANIFEST_FILE}`: the same facts as below, as exact data\n"
        f"- `{PROMPTS_FILE}`: example requests for the owner to paste to you",
        "## Before you start",
        f"1. This folder must be at `{GAME_PATH}/`, next to `project.godot`. If it is "
        "anywhere else, move the whole folder, or the `.tres` files won't find their "
        "pictures.\n"
        "2. Godot must import new pictures before `load()` works. Open the project in "
        "the editor once, or run `godot --headless --import` in the project folder. "
        "Do this again whenever the art is updated.\n"
        "3. Check the settings below.",
        "## Style and settings",
        f"- Art style: {_STYLES[pixel]}"
        + (f", and some {_STYLES[not pixel]}" if others else "")
        + "\n"
        f"- Base unit: {info['base_unit']} pixels. Lay things out in multiples of it.\n"
        f"- Made for a {width}x{height} game, where one picture pixel covers one "
        "screen pixel. If the game's viewport is a different size, tell the owner "
        "instead of changing it.",
        _filter_text(pixel),
        *_other_filter_text(others, pixel),
        "## Rules",
        "- Use the pictures exactly as they are. Don't recolour, crop or redraw them.\n"
        "- Show them at their own size. "
        + (
            "If they must be larger, use whole multiples only (2x, 3x).\n"
            if pixel and not others
            else "If pixel art must be larger, use whole multiples only (2x, 3x). "
            "Enlarging painted art makes it blurry.\n"
            if others
            else "Enlarging makes them blurry.\n"
        )
        + "- If you need art that isn't here, or another size, ask the owner to "
        "export it from ArtSuite. Don't invent file names or draw a replacement.\n"
        "- If a description is missing or doesn't say much, open the PNG and look "
        "before using it.",
    ]
    for kind in ASSET_TYPES:
        chosen = {i: e for i, e in entries.items() if e["type"] == kind}
        if chosen:
            parts += _SECTIONS[kind](chosen, pixel)
    if not entries:
        parts.append("Nothing has been exported yet.")
    return "\n\n".join(parts) + "\n"


def _filter_text(pixel: bool) -> str:
    if not pixel:
        return (
            "Texture filtering must be **Linear**, which is Godot's default. If the "
            "project uses Nearest, set `texture_filter = "
            "CanvasItem.TEXTURE_FILTER_LINEAR` on the nodes that show this art."
        )
    return (
        "Texture filtering must be **Nearest**, or the art looks blurry. Put this in "
        "`project.godot`:\n\n"
        "```ini\n[rendering]\n\ntextures/canvas_textures/default_texture_filter=0\n"
        "```\n\n"
        "If other art in the game needs smooth filtering, instead set "
        "`texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST` on each node that shows "
        "this art. Keep positions on whole pixels."
    )


def _is_pixel(entry: dict[str, Any]) -> bool:
    return entry["filter"] == "nearest"


def _other_filter_text(others: list[str], pixel: bool) -> list[str]:
    """How to show the assets that need the other texture filter, if any."""
    if not others:
        return []
    names = ", ".join(f"`{asset_id}`" for asset_id in others)
    look = "blurry" if not pixel else "rough"
    return [
        f"**Exceptions.** These are {_STYLES[not pixel]}, and look {look} with that "
        f"setting: {names}. On each node that shows one, set `texture_filter = "
        f"{_FILTERS[not pixel]}`. The samples below include this where it applies. A "
        "node's children use its filter too, so on a child that shows the other kind "
        f"of art, set `{_FILTERS[pixel]}`. The manifest gives every asset's `filter`."
    ]


def _filter_line(node: str, entry: dict[str, Any], pixel: bool) -> str:
    """The extra line of sample code for an asset that needs the other filter."""
    if _is_pixel(entry) == pixel:
        return ""
    return f"\n{node}.texture_filter = {_FILTERS[not pixel]}"


def _cell(entry: dict[str, Any]) -> str:
    text = entry.get("description", "").replace("\\", "\\\\").replace("|", "\\|")
    return text or NO_DESCRIPTION


def _place(entries: Entries) -> str:
    """Where to find the assets of one type."""
    kind = next(iter(entries.values()))["type"]
    return f"{GAME_PATH}/{asset_folder(kind)}/<ID>"


def _table(entries: Entries) -> str:
    rows = ["| ID | What it shows | Size |", "|---|---|---|"]
    rows += [
        f"| `{asset_id}` | {_cell(entry)} | {entry['width']}x{entry['height']} |"
        for asset_id, entry in entries.items()
    ]
    return "\n".join(rows) + f"\n\nEach one is `{_place(entries)}.png`."


def _example(entries: Entries) -> tuple[str, dict[str, Any]]:
    """The asset to use in sample code: one the user has described if possible."""
    described = [
        i
        for i, entry in entries.items()
        if entry.get("description", "").lower() not in ("", default_description(i, entry))
    ]
    asset_id = (described or list(entries))[0]
    return asset_id, entries[asset_id]


def _both_ways(entries: Entries) -> Entries:
    """The stretchable assets that can be a menu's border, growing both ways."""
    return {
        i: e for i, e in entries.items() if "frame" in e and _direction(e) == BOTH
    }


def _icons(entries: Entries, pixel: bool) -> list[str]:
    _, entry = _example(entries)
    extra = _filter_line("icon", entry, pixel)
    return [
        "## Icons",
        "For inventory slots, skills and buttons. Show one with a `TextureRect`, or "
        "set it as a `Button`'s `icon`.",
        f"""```gdscript
var icon := TextureRect.new()
icon.texture = load("{GAME_PATH}/{entry['file']}"){extra}
icon.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
icon.custom_minimum_size = Vector2({entry['width']}, {entry['height']})
add_child(icon)
```""",
        "Numbered icons came from one sheet. The numbers only show their order, so "
        "go by the description. If that only repeats the number, look at the picture.",
        _table(entries),
    ]


def _seams(entries: Entries) -> str:
    seamless = [i for i, e in entries.items() if e.get("tile", {}).get("seamless")]
    if len(seamless) == len(entries):
        return "All of them repeat without visible seams."
    if not seamless:
        return "They haven't been made seamless, so joins may show when repeated."
    names = ", ".join(f"`{asset_id}`" for asset_id in seamless)
    return f"Only these repeat without visible seams: {names}."


def _repeats(entry: dict[str, Any]) -> str:
    return entry.get("tile", {}).get("repeats", BOTH)


def _tiles(entries: Entries, pixel: bool) -> list[str]:
    fields = {i: e for i, e in entries.items() if _repeats(e) == BOTH}
    strips = {i: e for i, e in entries.items() if _repeats(e) != BOTH}
    parts = ["## Tiles"]
    if fields:
        _, entry = _example(fields)
        extra = _filter_line("ground", entry, pixel)
        parts += [
            "Surfaces such as ground and walls. For a map, add the picture to a "
            "`TileSet` as an atlas source, set both the tile set's `tile_size` and the "
            "source's `texture_region_size` to the picture's size, and use a "
            "`TileMapLayer`. To fill one area, use a `TextureRect`:",
            f"""```gdscript
var ground := TextureRect.new()
ground.texture = load("{GAME_PATH}/{entry['file']}"){extra}
ground.stretch_mode = TextureRect.STRETCH_TILE
ground.size = Vector2({entry['width'] * 4}, {entry['height'] * 4})
add_child(ground)
```""",
            _seams(fields),
            _table(fields),
        ]
    if strips:
        parts += ["### Strips that repeat one way", *_strips(strips, pixel)]
    return parts


def _terrains(entries: Entries, pixel: bool) -> list[str]:
    _, entry = _example(entries)
    extra = _filter_line("ground", entry, pixel)
    rows = ["| ID | What it shows | Size of one tile | Versions |", "|---|---|---|---|"]
    rows += [
        f"| `{i}` | {_cell(e)} | {e['terrain']['tile_width']}x"
        f"{e['terrain']['tile_height']} | {e['terrain'].get('versions', 1)} |"
        for i, e in entries.items()
    ]
    return [
        "## Platforms",
        "Ground for side-view levels, in **any shape**: floors, ledges, walls, pillars "
        "and single blocks. Each picture holds 47 kinds of piece, and the ready-made "
        "`TileSet` "
        "next to it knows which piece goes where and which part is solid. Never pick "
        "pieces by hand; say which cells are ground and let Godot's terrain matching "
        "choose:",
        f"""```gdscript
var ground := TileMapLayer.new()
ground.tile_set = load("{GAME_PATH}/{entry['tileset']}"){extra}
add_child(ground)
var cells: Array[Vector2i] = []
for x in 12:
	for y in 3:
		cells.append(Vector2i(x, y + 6))
ground.set_cells_terrain_connect(cells, 0, 0)
```""",
        "To remove ground, use `ground.set_cells_terrain_connect(cells, 0, -1)`, which "
        "also corrects the pieces around the hole. The owner can paint levels too: "
        "select the `TileMapLayer`, open the **TileMap** panel, choose **Terrains**, "
        "pick the terrain and draw.",
        *_versions_text(entries),
        "The solid part is on physics layer 1. It starts a little below the tips of "
        "the grass, so characters stand in it and not on top of it. The drawn edge "
        "sits inside its tile for the same reason. To change physics or add things "
        "like one-way platforms, `duplicate()` the tile set, since this file is "
        "replaced on the next export.",
        "Different sets don't blend into each other. Use one `TileMapLayer` per set.",
        "\n".join(rows)
        + f"\n\nEach one is `{_place(entries)}.png`, with its tile set in "
        f"`{_place(entries)}.tres`.",
    ]


def _versions_text(entries: Entries) -> list[str]:
    """What to know about pieces that come in several versions, if any do."""
    if all(e["terrain"].get("versions", 1) == 1 for e in entries.values()):
        return []
    return [
        "Where the table lists several versions, every piece exists that many times "
        "with different details, and Godot picks one at random, so large areas don't "
        "look uniform. All versions fit together. For a level built by code that must "
        "look the same every time, call `seed()` with a fixed number first. If a later "
        "export has fewer versions, saved levels lose the tiles that used the missing "
        "ones. To repair a level, run `set_cells_terrain_connect()` again on its "
        "`get_used_cells()`."
    ]


def _strips(entries: Entries, pixel: bool) -> list[str]:
    _, entry = _example(entries)
    extra = _filter_line("strip", entry, pixel)
    wide = _repeats(entry) == WIDE
    size = (
        (entry["width"] * 6, entry["height"])
        if wide
        else (entry["width"], entry["height"] * 6)
    )
    rows = ["| ID | What it shows | Size | Repeats |", "|---|---|---|---|"]
    for asset_id, one in entries.items():
        way = "side by side" if _repeats(one) == WIDE else "stacked"
        rows.append(
            f"| `{asset_id}` | {_cell(one)} | {one['width']}x{one['height']} | {way} |"
        )
    return [
        "Such as ground seen from the side, or a pillar. They only repeat the way the "
        "table says, so **keep the other size exactly as it is**:",
        f"""```gdscript
var strip := TextureRect.new()
strip.texture = load("{GAME_PATH}/{entry['file']}"){extra}
strip.stretch_mode = TextureRect.STRETCH_TILE
strip.size = Vector2({size[0]}, {size[1]})
add_child(strip)
```""",
        "It is only a picture. For ground to stand on, add a `StaticBody2D` with a "
        "`RectangleShape2D`. Blades of grass and the like reach above the real "
        "surface, so look at the picture and put the shape's top edge a little below "
        "the picture's.",
        _seams(entries),
        "\n".join(rows) + f"\n\nEach one is `{_place(entries)}.png`.",
    ]


def _frames(entries: Entries, pixel: bool) -> list[str]:
    stretchy = {i: e for i, e in entries.items() if "frame" in e}
    fixed = {i: e for i, e in entries.items() if "frame" not in e}
    parts = ["## Frames"]
    if stretchy:
        _, entry = _example(_both_ways(stretchy) or stretchy)
        frame = entry["frame"]
        margins = frame["margins"]
        for_panel = _filter_line("panel", entry, pixel)
        for_frame = _filter_line("frame", entry, pixel)
        size = _sample_size(entry, 480, max(320, _least(entry)[1] * 2))
        parts += [
            "Borders for menus, panels and buttons that can be **any size**, unless the "
            "table says otherwise. The corners never change; the sides and middle grow "
            "to fit (9-slice).",
            *_fixed_rule(stretchy),
            "**For a menu or panel**, use a `PanelContainer` with the ready-made "
            "style. Its children are kept clear of the corners automatically:",
            f"""```gdscript
var panel := PanelContainer.new()
panel.add_theme_stylebox_override("panel", load("{GAME_PATH}/{entry['stylebox']}")){for_panel}
panel.custom_minimum_size = Vector2({size[0]}, {size[1]})
add_child(panel)
```""",
            "The same style works for a `Button`'s `normal`, `hover` and `pressed` "
            "styles. If the contents sit too far in, set the `content_margin_*` "
            "values on a `duplicate()` of the style.",
            "**For decoration only**, use a `NinePatchRect` with the values from the "
            "table:",
            f"""```gdscript
var frame := NinePatchRect.new()
frame.texture = load("{GAME_PATH}/{entry['file']}"){for_frame}
frame.patch_margin_left = {margins['left']}
frame.patch_margin_top = {margins['top']}
frame.patch_margin_right = {margins['right']}
frame.patch_margin_bottom = {margins['bottom']}
frame.axis_stretch_horizontal = {_mode_constant(frame['horizontal'])}
frame.axis_stretch_vertical = {_mode_constant(frame['vertical'])}
frame.draw_center = {str(frame['draw_center']).lower()}
frame.size = Vector2({size[0]}, {size[1]})
add_child(frame)
```""",
            "- **Keep each frame's margins and side modes exactly as listed.** The "
            "picture was prepared for them, so other values smear or show joins. For "
            "a different look, ask the owner to save the frame again from ArtSuite.\n"
            "- Resize with `size` or `custom_minimum_size`, never `scale`, which would "
            "distort the corners.\n"
            "- A frame can't be smaller than its corners. Below the smallest size "
            "listed, ask for a smaller export.\n"
            "- Where the middle is empty, whatever is behind shows through. Put a "
            "`ColorRect` or panel behind it if text would be hard to read.",
            "| ID | What it shows | Picture | Margins: left, top, right, bottom | "
            "When wider | When taller | Smallest size | Middle |\n"
            "|---|---|---|---|---|---|---|---|\n"
            + "\n".join(_frame_row(i, e) for i, e in stretchy.items())
            + f"\n\nEach one is `{_place(entries)}.png`, with its style in "
            "`<ID>.tres`.",
        ]
    if fixed:
        parts += [
            "These frames **can't be stretched**. Show them with a `TextureRect` at "
            "their own size.",
            _table(fixed),
        ]
    return parts


def _sets(entries: Entries) -> dict[str, dict[str, dict[str, Any]]]:
    """Entries grouped by the element they belong to, then by part."""
    sets: dict[str, dict[str, dict[str, Any]]] = {}
    for asset_id, entry in entries.items():
        name, part = entry.get("set", asset_id), entry.get("part", "")
        sets.setdefault(name, {})[part] = {"id": asset_id, **entry}
    return sets


def _buttons(entries: Entries, pixel: bool) -> list[str]:
    sets = _sets(entries)
    # The fullest set makes the best example.
    name = max(sets, key=lambda n: sum("stylebox" in e for e in sets[n].values()))
    parts = {part: e for part, e in sets[name].items() if "stylebox" in e}
    text = [
        "## Buttons",
        "Blank buttons that can be **any size**, unless the table says otherwise. Godot "
        "adds the text. Each has one picture per state, all lined up, so nothing moves "
        "when the state changes.",
        *_fixed_rule(entries),
    ]
    if parts:
        first = next(iter(parts.values()))
        extra = _filter_line("button", first, pixel)
        size = _sample_size(first, 200, 48)
        styles = "\n".join(
            f'button.add_theme_stylebox_override("{part or "normal"}", '
            f'load("{GAME_PATH}/{e["stylebox"]}"))'
            for part, e in sorted(
                parts.items(), key=lambda pair: _STATES.index(pair[0] or "normal")
            )
        )
        text += [
            f"""```gdscript
var button := Button.new()
button.text = "Play"{extra}
{styles}
button.add_theme_stylebox_override("focus", StyleBoxEmpty.new())
button.custom_minimum_size = Vector2({size[0]}, {size[1]})
add_child(button)
```""",
            "- To use one look everywhere, put these styles in a `Theme` instead of on "
            "each button.\n"
            "- If a state has no picture, use the `normal` style for it. Don't leave it "
            "out, or Godot's grey default appears.\n"
            "- The game needs some way to show keyboard or controller focus. The empty "
            "`focus` style above hides Godot's outline, so only use it in a mouse or "
            "touch game.\n"
            "- Always set a `custom_minimum_size` at least as big as the smallest size "
            "listed, and never use `scale`. Smaller buttons would distort.\n"
            "- Keep the margins and side modes in the `.tres` files as they are.",
        ]
    rows = [
        "| Button | State | ID | What it shows | Picture | Smallest size |",
        "|---|---|---|---|---|---|",
    ]
    for set_name, states in sets.items():
        for part, entry in states.items():
            least = "can't be stretched"
            if "frame" in entry:
                least = _least_text(entry)
            rows.append(
                f"| `{set_name}` | {part or 'normal'} | `{entry['id']}` | "
                f"{_cell(entry)} | {entry['width']}x{entry['height']} | {least} |"
            )
    text.append(
        "\n".join(rows) + f"\n\nEach one is `{_place(entries)}.png`, with its "
        "style in `<ID>.tres`."
    )
    return text


def _bars(entries: Entries, pixel: bool) -> list[str]:
    frames = {i: e for i, e in entries.items() if e.get("part") == "frame"}
    fills = {i: e for i, e in entries.items() if e.get("part") == "fill"}
    text = [
        "## Bars",
        "For health, mana, progress and so on. A bar is a **frame** with a **fill** "
        "inside. Any fill works with any frame, so one frame can serve several bars.",
        *_fixed_rule(frames),
    ]
    ready = {i: e for i, e in frames.items() if "frame" in e and "fill_area" in e}
    if ready:
        frame_id, frame = _example(ready)
        same_set = [i for i, e in fills.items() if e["set"] == frame["set"]]
        fill = fills[(same_set or list(fills))[0]] if fills else None
        text += [_bar_code(frame, fill, pixel)]
        text.append(
            "- Change `fill.value` to fill the bar, from 0 to 100.\n"
            "- The four `offset` values are the frame's fill area from the table. They "
            "stay the same at every size.\n"
            "- To resize, change `custom_minimum_size` of the outer `Control`. Never "
            "use `scale`.\n"
            "- If a fill is missing, ask the owner for one. Until then, use a "
            "`ColorRect` in its place and change its width."
        )
    rows = [
        "| ID | Part | What it shows | Picture | Margins: left, top, right, bottom | "
        "Fill area: left, top, right, bottom | Middle | Smallest size |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for asset_id, entry in (frames | fills).items():
        margins = area = middle = least = "-"
        if "frame" in entry:
            margins = ", ".join(map(str, entry["frame"]["margins"].values()))
        if "fill_area" in entry:
            area = ", ".join(map(str, entry["fill_area"].values()))
            if "frame" in entry:
                middle = "empty" if entry["frame"]["center_is_empty"] else "filled"
                least = _least_text(entry)
        rows.append(
            f"| `{asset_id}` | {entry['part']} | {_cell(entry)} | "
            f"{entry['width']}x{entry['height']} | {margins} | {area} | {middle} | "
            f"{least} |"
        )
    text.append("\n".join(rows) + f"\n\nEach one is `{_place(entries)}.png`.")
    return text


def _bar_code(
    frame: dict[str, Any], fill: dict[str, Any] | None, pixel: bool
) -> str:
    """Sample code for a bar, with its layers in the right order."""
    area, edge = frame["fill_area"], frame["frame"]
    margins = edge["margins"]
    size = _sample_size(frame, frame["width"], frame["height"])
    lines = [
        "```gdscript",
        "var bar := Control.new()",
        f"bar.custom_minimum_size = Vector2({size[0]}, {size[1]})",
        "bar.size = bar.custom_minimum_size",
        "add_child(bar)",
    ]
    inner = []
    if fill is not None:
        inner = [
            "",
            "var fill := TextureProgressBar.new()",
            f'fill.texture_progress = load("{GAME_PATH}/{fill["file"]}")',
            "fill.nine_patch_stretch = true",
            *filter(None, [_filter_line("fill", fill, pixel).strip()]),
        ]
        if "frame" in fill:
            inner += [
                f"fill.stretch_margin_{side} = {value}"
                for side, value in fill["frame"]["margins"].items()
            ]
        inner += [
            "fill.value = 65",
            "bar.add_child(fill)",
            "fill.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)",
            f"fill.offset_left = {area['left']}",
            f"fill.offset_top = {area['top']}",
            f"fill.offset_right = {-area['right']}",
            f"fill.offset_bottom = {-area['bottom']}",
        ]
    outer = [
        "",
        "var frame := NinePatchRect.new()",
        f'frame.texture = load("{GAME_PATH}/{frame["file"]}")',
        *filter(None, [_filter_line("frame", frame, pixel).strip()]),
        *(f"frame.patch_margin_{side} = {value}" for side, value in margins.items()),
        f"frame.axis_stretch_horizontal = {_mode_constant(edge['horizontal'])}",
        f"frame.axis_stretch_vertical = {_mode_constant(edge['vertical'])}",
        f"frame.draw_center = {str(edge['draw_center']).lower()}",
        "bar.add_child(frame)",
        "frame.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)",
    ]
    # An empty frame covers the fill's edges. A painted one would hide the fill.
    lines += inner + outer if edge["center_is_empty"] else outer + inner
    order = (
        "The frame is added last, so it covers the edges of the fill."
        if edge["center_is_empty"]
        else "This frame's middle is painted, so the fill is added after it, on top."
    )
    return "\n".join([*lines, "```"]) + f"\n\n{order}"


def _mode_constant(mode: str) -> str:
    name = {TILE: "TILE", TILE_FIT: "TILE_FIT"}.get(mode, "STRETCH")
    return f"NinePatchRect.AXIS_STRETCH_MODE_{name}"


def _frame_row(asset_id: str, entry: dict[str, Any]) -> str:
    frame = entry["frame"]
    margins = tuple(frame["margins"].values())
    wider = _SIDE_WORDS.get(frame["horizontal"], "stretch")
    taller = _SIDE_WORDS.get(frame["vertical"], "stretch")
    if _direction(entry) == WIDE:
        taller = "never"
    elif _direction(entry) == TALL:
        wider = "never"
    return (
        f"| `{asset_id}` | {_cell(entry)} | {entry['width']}x{entry['height']} | "
        f"{', '.join(map(str, margins))} | "
        f"{wider} | {taller} | {_least_text(entry)} | "
        f"{'empty' if frame['center_is_empty'] else 'filled'} |"
    )


def _sprites(entries: Entries, pixel: bool) -> list[str]:
    _, entry = _example(entries)
    extra = _filter_line("sprite", entry, pixel)
    return [
        "## Sprites",
        "Objects in the world, and characters that don't move. Each is a single still "
        "picture, not an animation. Show one with a `Sprite2D`:",
        f"""```gdscript
var sprite := Sprite2D.new()
sprite.texture = load("{GAME_PATH}/{entry['file']}"){extra}
sprite.position = Vector2({entry['width'] * 2}, {entry['height'] * 2})
add_child(sprite)
```""",
        "A `Sprite2D` is placed by its centre. To place something by its feet, set "
        "`offset.y` to minus half its height.",
        _table(entries),
    ]


def _moving(entries: Entries, pixel: bool) -> list[str]:
    characters = _characters(entries)
    name, actions = next(iter(characters.items()))
    first, entry = next(iter(actions.items()))
    feet = entry["animation"]["feet"]
    extra = _filter_line("sprite", entry, pixel)
    ending = [a for a, e in actions.items() if not e["animation"]["loops"]]
    parts = [
        "## Characters",
        "Characters that move. Each has **one ready-made `SpriteFrames` file** with all "
        "its animations, including their speed and whether they repeat. Show it with an "
        "`AnimatedSprite2D`:",
        f"""```gdscript
var sprite := AnimatedSprite2D.new()
sprite.sprite_frames = load("{GAME_PATH}/{entry['spriteframes']}"){extra}
sprite.centered = false
sprite.offset = Vector2({-feet['x']}, {-feet['y']})
add_child(sprite)
sprite.play("{first}")
```""",
        "- **Always set `centered` and `offset` like this**, with the character's own "
        "offset from its table. The node's position is then the spot on the ground "
        "between its feet, in every animation. For a `CharacterBody2D`, keep the sprite "
        "at `Vector2.ZERO` and put the bottom of the collision shape at `y = 0`.\n"
        "- They face **right**. To face left, set `sprite.flip_h = true`. Nothing else "
        "has to change.\n"
        "- The animations play on the spot, so the game's code moves the character. "
        "Match its speed to the steps or hops, or it seems to slide.\n"
        "- Base the collision shape on the size of the character itself, given with its "
        "table. The frames are larger, to leave room for the widest pose.\n"
        "- To change the pace, set `sprite.speed_scale`. Don't edit the `.tres` file, "
        "which is replaced on the next export.\n"
        "- Frames count from 0. To do something at a certain moment, such as when an "
        "attack lands, open the PNG to find the pose, then check `sprite.frame` in the "
        "`frame_changed` signal. The PNG holds the poses in rows, from left to right, "
        "and `frames` in the manifest says which of them each frame shows.",
    ]
    if ending:
        one = next((action for action in ending if action != "die"), ending[0])
        parts += [
            "Animations that play **once** stop on their last frame, and then "
            "`animation_finished` is emitted. Use it to go on, or to remove a character "
            "that died:",
            f"""```gdscript
sprite.play("{one}")
await sprite.animation_finished
sprite.play("{first}")
```""",
        ]
    for name, actions in characters.items():
        first = next(iter(actions.values()))
        moves = first["animation"]
        body, feet = moves["body"], moves["feet"]
        rows = [
            "| Animation | Picture | Frames | Per second | Lasts | Plays |",
            "|---|---|---|---|---|---|",
        ]
        for action, one in actions.items():
            data = one["animation"]
            count, speed = len(data["frames"]), data["speed"]
            rows.append(
                f"| `{action}` | `{one['id']}` | {count} | {speed:g} | "
                f"{count / speed:.2f} s | {'repeats' if data['loops'] else 'once'} |"
            )
        parts += [
            f"### `{name}`",
            f"{_cell(first)}. Animations: `{GAME_PATH}/{first['spriteframes']}`. Offset: "
            f"`Vector2({-feet['x']}, {-feet['y']})`. The pictures are next to that file. "
            "When it stands, the character "
            f"itself is {body['width']}x{body['height']}. Each frame is "
            f"{moves['frame_width']}x{moves['frame_height']}.",
            "\n".join(rows),
        ]
    return parts


_SECTIONS: dict[str, Callable[[Entries, bool], list[str]]] = {
    "icon": _icons,
    "tile": _tiles,
    "terrain": _terrains,
    "frame": _frames,
    "button": _buttons,
    "bar": _bars,
    "sprite": _sprites,
    "character": _moving,
}


# --- PROMPTS.md ---


def prompts_text(manifest: dict[str, Any]) -> str:
    """Example prompts for the owner to paste to the Claude working on the game."""
    entries: Entries = manifest["assets"]
    by_type = {
        kind: {i: e for i, e in entries.items() if e["type"] == kind}
        for kind in ASSET_TYPES
    }
    start = f"Read {GAME_FOLDER}/{ASSETS_FILE} first."
    prompts = [
        (
            "Set up, once per game",
            f"Read {GAME_FOLDER}/{ASSETS_FILE}. Check that this Godot project meets "
            "what it asks for, import the pictures, and tell me about any setting you "
            f"want to change before changing it. Then add a line to this project's "
            f"CLAUDE.md saying to read {GAME_FOLDER}/{ASSETS_FILE} before working on "
            f"anything visual, and to never edit files inside {GAME_FOLDER}/.",
        )
    ]
    frames = _both_ways(by_type["frame"])
    icons = by_type["icon"]
    if icons:
        prompts.append(
            (
                "Show an icon",
                f"{start} Make a small test scene that shows {_named(icons)} in the "
                "middle of the screen at its own size, then run it.",
            )
        )
    if frames:
        prompts.append(
            (
                "Make a menu",
                f"{start} Make a pause menu scene using the frame {_named(frames)}, "
                "with the title \"Paused\" and Resume and Quit buttons inside it. Keep "
                "it centred when the window changes size.",
            )
        )
    if frames and icons:
        some = list(icons)[:16]
        which = f"`{some[0]}`" if len(some) == 1 else f"`{some[0]}` to `{some[-1]}`"
        prompts.append(
            (
                "Make an inventory",
                f"{start} Make an inventory window with the frame "
                f"`{_example(frames)[0]}` as its border and a grid of slots, 4 across. "
                f"Fill the slots with {which}, and show an item's name when the "
                "mouse is over it. Take the names from the descriptions.",
            )
        )
    if by_type["button"]:
        names = ", ".join(f"`{name}`" for name in _sets(by_type["button"]))
        prompts.append(
            (
                "Style the buttons",
                f"{start} Make a Theme that gives every Button in the game the look of "
                f"one of these: {names}. Show me each one with its states first, so I "
                "can choose.",
            )
        )
    if by_type["bar"]:
        names = ", ".join(f"`{asset_id}`" for asset_id in by_type["bar"])
        prompts.append(
            (
                "Add a health bar",
                f"{start} Make a reusable health bar scene from {names}, with a "
                "function that sets the current and highest health. Put one in the top "
                "left corner of my main scene.",
            )
        )
    if by_type["sprite"]:
        prompts.append(
            (
                "Put something in the world",
                f"{start} Add {_named(by_type['sprite'])} to my main scene as its own "
                "reusable scene, standing on the ground.",
            )
        )
    for name, actions in _characters(by_type["character"]).items():
        names = ", ".join(f"`{action}`" for action in actions)
        prompts.append(
            (
                f"Add {name.removeprefix('character_').replace('_', ' ')}",
                f"{start} Make a reusable scene for the character `{name}`, which has "
                f"the animations {names}. Then make a test scene with a floor where I "
                "can try it: the arrow keys move it and turn it around, and a key for "
                "each other animation plays that one. Its feet should stay on the "
                "floor.",
            )
        )
    fields = {i: e for i, e in by_type["tile"].items() if _repeats(e) == BOTH}
    ground = {i: e for i, e in by_type["tile"].items() if _repeats(e) == WIDE}
    if fields:
        prompts.append(
            (
                "Cover the ground",
                f"{start} Make a test scene with a TileMapLayer, and cover the screen "
                f"with {_named(fields)}.",
            )
        )
    if ground:
        prompts.append(
            (
                "Make ground to walk on",
                f"{start} Make a side-view test scene with a long piece of ground from "
                f"{_named(ground)}, three screens wide, that a simple character can "
                "walk and jump on. The character's feet should touch the surface, not "
                "float above it.",
            )
        )
    if by_type["terrain"]:
        prompts.append(
            (
                "Build a platform level",
                f"{start} Make a side-view test level from "
                f"{_named(by_type['terrain'])}, two screens wide, with a floor, a few "
                "floating ledges, steps and a pillar. Add a simple character that can "
                "walk and jump on it, and a camera that follows.",
            )
        )
    prompts.append(
        (
            "After sending new or changed art",
            f"I updated the art in {GAME_FOLDER}/. Read {GAME_FOLDER}/{ASSETS_FILE} "
            "again and import the new files. Then check that every asset the game "
            "uses is still listed there, at the same path. If one has moved to another "
            "folder, use the new path. Tell me about any that aren't listed any more, "
            f"and about pictures in {GAME_FOLDER}/assets/ that aren't listed, so that I "
            "can delete them.",
        )
    )
    parts = [
        f"# Prompts for {manifest['project']['name']}'s Claude",
        "Open Claude in the game's own folder, then copy one of these and change the "
        "details to suit.",
    ]
    for title, prompt in prompts:
        parts += [f"## {title}", f"```text\n{prompt}\n```"]
    return "\n\n".join(parts) + "\n"


def _named(entries: Entries) -> str:
    asset_id, entry = _example(entries)
    text = entry.get("description", "").replace("`", "'")
    return f"`{asset_id}` ({text})" if text else f"`{asset_id}`"


# --- Delivery ---


@dataclass(frozen=True)
class SendPlan:
    """What sending the package would do to a game, as paths inside the package."""

    target: Path
    new: tuple[str, ...]
    replaced: tuple[str, ...]
    unchanged: tuple[str, ...]
    left_over: tuple[str, ...]  # sent before, but no longer in the package


def package_files(project: Project) -> dict[str, Path]:
    """Every file to deliver, by its path inside the package, freshly updated.

    Raises:
        ProjectError: if there is nothing to send, or a picture is missing.
    """
    update_package(project)
    entries = load_manifest(project)["assets"]
    if not entries:
        raise ProjectError("Nothing has been saved yet, so there is nothing to send.")
    names = [MANIFEST_FILE, ASSETS_FILE, PROMPTS_FILE]
    for entry in entries.values():
        names += [entry[key] for key in ("file", "stylebox", "tileset", "spriteframes") if key in entry]
    files = {name: project.output_folder / name for name in names}
    missing = [Path(name).stem for name, path in files.items() if not path.is_file()]
    if missing:
        raise ProjectError(
            f"The picture is missing for: {', '.join(missing)}. Save it again, or "
            "delete it from the output."
        )
    return files


def publish_zip(
    project: Project,
    target: Path,
    beside: Callable[[], dict[str, bytes]] = dict,
) -> int:
    """Zip the package and return how many assets it holds.

    ``beside`` makes other files to put next to the package's folder, by name.

    Raises:
        ProjectError: if the package isn't complete or the zip can't be written.
    """
    files, others = package_files(project), beside()
    part = target.with_name(target.name + ".tmp")
    try:
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, path in files.items():
                archive.write(path, f"{GAME_FOLDER}/{name}")
            for name, data in others.items():
                archive.writestr(name, data)
        os.replace(part, target)
    except OSError as error:
        part.unlink(missing_ok=True)
        raise ProjectError(
            f"The zip file couldn't be saved: {error.strerror}."
        ) from error
    return len(load_manifest(project)["assets"])


def zip_name(project: Project) -> str:
    """A file name to suggest for the zip."""
    name = re.sub(r"[^A-Za-z0-9]+", "_", project.name).strip("_") or "game"
    return f"{name}_art.zip"


def plan_send(project: Project, game: Path) -> SendPlan:
    """Work out what sending would change, without changing anything there.

    Raises:
        ProjectError: if it isn't a Godot project or the package isn't complete.
    """
    if not (game / "project.godot").is_file():
        raise ProjectError(f"{game} doesn't contain a project.godot file.")
    target = game / GAME_FOLDER
    new, replaced, unchanged = [], [], []
    files = package_files(project)
    try:
        for name, path in files.items():
            there = target / name
            if not there.exists():
                new.append(name)
            elif there.is_file() and there.read_bytes() == path.read_bytes():
                unchanged.append(name)
            else:
                replaced.append(name)
        found = [
            path.relative_to(target).as_posix()
            for path in sorted((target / "assets").rglob("*"))
            if path.suffix in (".png", ".tres")
        ]
    except OSError as error:
        raise ProjectError(f"The game couldn't be read: {error.strerror}.") from error
    left_over = tuple(name for name in found if name not in files)
    return SendPlan(target, tuple(new), tuple(replaced), tuple(unchanged), left_over)


def send_to_game(project: Project, plan: SendPlan) -> None:
    """Copy the new and changed files of a plan. Nothing else is touched.

    Raises:
        ProjectError: if a file can't be copied. Trying again is safe.
    """
    try:
        # The instructions go last, so they never describe files not yet there.
        names = (*plan.new, *plan.replaced)
        for name in sorted(names, key=lambda n: not n.startswith("assets/")):
            there = plan.target / name
            there.parent.mkdir(parents=True, exist_ok=True)
            part = there.with_name(there.name + ".tmp")
            shutil.copyfile(project.output_folder / name, part)
            os.replace(part, there)
    except OSError as error:
        raise ProjectError(
            f"Some files couldn't be copied to the game: {error.strerror}. If Godot is "
            "using them, close it and send again."
        ) from error
