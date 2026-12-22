"""Saving finished assets, and the manifest that describes them to a game.

Manifest layout, version 1 (``output/ui_manifest.json``)::

    {
      "manifest_version": 1,
      "project": {"name", "art_style", "base_unit", "game_resolution"},
      "assets": {
        "ui_frame_wood": {
          "type": "frame",
          "file": "assets/frames/ui_frame_wood.png",   # in a folder for its type
          "width": 256,
          "height": 256,
          "filter": "linear",              # or "nearest", which pixel art needs
          "description": "Oak menu border",   # the asset's name, until the user
                                           # writes something better
          "stylebox": "assets/frames/ui_frame_wood.tres",   # frames with
                                           # "frame" only
          "frame": {                       # frames with 9-slice margins only
            "margins": {"left", "top", "right", "bottom"},   # exported pixels
            "horizontal": "stretch",       # or "tile" or "tile_fit"
            "vertical": "stretch",
            "draw_center": true,
            "stretches": "both",           # 9-slice, or "wide" or "tall" for a
                                           # 3-slice that only grows that way
            "center_is_empty": false       # whether the game shows through
          },
          "tile": {                        # tiles made to repeat only
            "seamless": true,
            "repeats": "both"              # or "wide" (side by side) or "tall"
          },
          "terrain": {                     # platform pieces only
            "tile_width": 64,              # of one piece. The picture holds 47 of
            "tile_height": 64,             # them, in 8 columns and 6 rows
            "versions": 3,                 # sets of 47, below each other, from which
                                           # the game picks at random
            "surface": {"left", "top", "right", "bottom"}   # how far from each open
                                           # side of a piece the solid ground starts
          },
          "tileset": "assets/platforms/terrain_grass.tres",   # platform pieces only
          "animation": {                   # characters only: one action. The picture
            "frame_width": 384,            # holds its poses in rows, all of this size
            "frame_height": 288,           # and with the feet at the same spot
            "columns": 10,
            "pictures": 16,
            "frames": [0, 1, 2, 1],        # which picture to show when, from 0
            "speed": 16.0,                 # frames per second
            "loops": true,
            "feet": {"x": 192, "y": 280},  # the spot in a pose that is on the ground
            "body": {"width", "height"}    # of the character itself when it stands
          },
          "spriteframes": "assets/characters/slime/character_slime.tres",
                                           # characters only: one file for all the
                                           # actions. Each character has a folder
          "set": "ui_button_play",         # buttons, bars and characters: the element,
          "part": "hover",                 # and which of its pictures this is
          "fill_area": {"left", "top", "right", "bottom"}   # frames of bars only:
                                           # where the fill goes, from each edge
        }
      }
    }

Games read this file, so ask the user before changing the layout.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from core.project import STRETCHABLE, Project, ProjectError

MANIFEST_FILE = "ui_manifest.json"
MANIFEST_VERSION = 1
MAX_ID_LENGTH = 64
ASSET_PREFIXES: dict[str, str] = {
    "icon": "icon_",
    "tile": "tile_",
    "terrain": "terrain_",
    "frame": "ui_frame_",
    "button": "ui_button_",
    "bar": "ui_bar_",
    "sprite": "sprite_",
    "character": "character_",
}


# Where each type is saved, inside ``assets``. A character also has its own folder.
ASSET_FOLDERS: dict[str, str] = {
    "icon": "icons",
    "tile": "tiles",
    "terrain": "platforms",
    "frame": "frames",
    "button": "buttons",
    "bar": "bars",
    "sprite": "sprites",
    "character": "characters",
}


@dataclass(frozen=True)
class Margins:
    """9-slice margins, in pixels of the exported image."""

    left: int
    top: int
    right: int
    bottom: int


@dataclass(frozen=True)
class FrameData:
    """How a frame stretches."""

    margins: Margins
    horizontal: str = "stretch"
    vertical: str = "stretch"
    draw_center: bool = True
    stretches: str = "both"


@dataclass(frozen=True)
class TileData:
    """How a tile repeats."""

    seamless: bool
    repeats: str = "both"


@dataclass(frozen=True)
class OutputItem:
    """One asset in the output folder.

    ``size`` is None if its picture is missing. ``is_listed`` is False for a
    picture that the manifest doesn't mention. ``is_padded`` means a frame has
    invisible space around it, which would leave gaps around a menu.
    """

    asset_id: str
    path: Path
    asset_type: str | None
    size: tuple[int, int] | None
    is_listed: bool
    description: str = ""
    is_padded: bool = False
    tile: tuple[int, int] | None = None  # the size of one tile of platform pieces
    pose: tuple[int, int] | None = None  # the size of one pose of a character
    frames: int = 0  # how many a character's action has


def _snake_case(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    plain = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", plain)  # OreChunks -> Ore_Chunks
    return re.sub(r"[^a-z0-9]+", "_", plain.lower()).strip("_")


def suggest_name(file_name: str) -> str:
    """A starting asset name for an image file, such as ``ore_chunks``."""
    return _snake_case(Path(file_name).stem)


def suggest_part(text: str) -> str:
    """What the user calls a part, in the form that IDs use. May be empty."""
    return _snake_case(text)[:32].strip("_")


def make_asset_id(asset_type: str, name: str) -> str:
    """Turn a typed name into an asset ID, such as ``icon_copper_ore``.

    Raises:
        ProjectError: if the name has no usable letters or numbers, or is too long.
    """
    prefix = ASSET_PREFIXES[asset_type]
    cleaned = _snake_case(name).removeprefix(prefix)
    if asset_type == "button":
        cleaned = cleaned.removeprefix("btn_")
    if not cleaned or cleaned == prefix.strip("_"):
        raise ProjectError("Give the asset a name, using letters A-Z or numbers.")
    asset_id = prefix + cleaned
    if len(asset_id) > MAX_ID_LENGTH:
        raise ProjectError("That name is too long. Please shorten it.")
    return asset_id


def default_description(asset_id: str, entry: dict[str, Any], name: str = "") -> str:
    """What to say an asset shows until the user describes it: its name.

    ``name`` is the name as typed. Without it, the name comes from the ID. Assets
    from a sheet also get their number.
    """
    own = entry.get("set", asset_id).removeprefix(
        ASSET_PREFIXES.get(entry.get("type", ""), "")
    )
    plain, typed = own.replace("_", " "), " ".join(name.replace("_", " ").split())
    start = _snake_case(typed)
    if start and own.startswith(start):
        return typed + own[len(start) :].replace("_", " ")
    return plain


def is_only_numbered(asset_id: str, description: str) -> bool:
    """Whether a description just repeats the name and number of a sheet's cell."""
    same = asset_id.endswith("_" + _snake_case(description))
    return same and re.search(r"_\d{2,}$", asset_id) is not None


def load_manifest(project: Project) -> dict[str, Any]:
    """Read the project's manifest, or an empty one if nothing is exported yet.

    Raises:
        ProjectError: if the file is damaged or from a newer ArtSuite.
    """
    path = project.output_folder / MANIFEST_FILE
    if not path.exists():
        return {"manifest_version": MANIFEST_VERSION, "project": {}, "assets": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        newer = data["manifest_version"] > MANIFEST_VERSION
        if not isinstance(data["assets"], dict):
            raise ValueError("assets must be an object")
        for asset_id, entry in data["assets"].items():
            asset_file(asset_id, entry)  # IDs become file names, so they must be plain
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        raise ProjectError(
            f"The list of exported assets is damaged, so nothing was saved. The "
            f"file is {path}."
        ) from error
    if newer:
        raise ProjectError(
            "The exported assets were saved by a newer version of ArtSuite."
        )
    return data


def save_manifest(project: Project, manifest: dict[str, Any]) -> None:
    """Replace the project's manifest.

    Raises:
        ProjectError: if it can't be written.
    """
    target = project.output_folder / MANIFEST_FILE
    part = target.with_suffix(".json.tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        part.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        os.replace(part, target)
    except OSError as error:
        raise ProjectError(
            f"The list of assets couldn't be updated: {error.strerror}."
        ) from error


def filter_name(pixel_art: bool) -> str:
    """The texture filter that Godot needs, as the manifest records it."""
    return "nearest" if pixel_art else "linear"


def project_info(project: Project) -> dict[str, Any]:
    """The project's settings as the manifest records them."""
    return {
        "name": project.name,
        "art_style": project.art_style.value,
        "base_unit": project.base_unit,
        "game_resolution": list(project.game_resolution),
    }


def asset_folder(asset_type: str, element: str = "") -> str:
    """The folder of an asset, inside the package. ``element`` is a character's ID."""
    folder = f"assets/{ASSET_FOLDERS[asset_type]}"
    if asset_type == "character" and element:
        folder += f"/{element.removeprefix(ASSET_PREFIXES[asset_type])}"
    return folder


def asset_file(asset_id: str, entry: dict[str, Any]) -> str:
    """Where an asset's PNG belongs, inside the package.

    Raises:
        ValueError: if its ID or its set can't be part of a file name.
    """
    element = entry.get("set", "")
    if not all(re.fullmatch(r"[a-z0-9_]+", i) for i in (asset_id, element or "none")):
        raise ValueError("not an asset ID")
    return f"{asset_folder(entry['type'], element)}/{asset_id}.png"


def asset_path(project: Project, asset_id: str, entry: dict[str, Any]) -> Path:
    """Where an asset's PNG is saved. ``entry`` is what the manifest says about it."""
    return project.output_folder / asset_file(asset_id, entry)


def sort_into_folders(project: Project, entries: dict[str, dict[str, Any]]) -> None:
    """Move pictures to the folder of their type, and say so in their entries.

    They used to be all together in ``assets``.

    Raises:
        OSError: if one can't be moved.
    """
    for asset_id, entry in entries.items():
        old = project.output_folder / "assets" / f"{asset_id}.png"
        path = asset_path(project, asset_id, entry)
        if old.is_file() and not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            os.replace(old, path)
        entry["file"] = asset_file(asset_id, entry)


def _pictures(project: Project) -> list[Path]:
    """Every PNG among the saved assets, listed or not."""
    return sorted((project.output_folder / "assets").rglob("*.png"))


def asset_exists(project: Project, asset_id: str) -> bool:
    """Whether exporting this ID would replace something."""
    return asset_id in load_manifest(project)["assets"] or any(
        path.stem == asset_id for path in _pictures(project)
    )


def list_output(project: Project) -> list[OutputItem]:
    """Everything in the output, including files and entries that don't match up.

    Raises:
        ProjectError: if the manifest is damaged.
    """
    entries = load_manifest(project)["assets"]
    listed_paths = {i: asset_path(project, i, e) for i, e in entries.items()}
    strays = [p for p in _pictures(project) if p not in listed_paths.values()]
    found = [*listed_paths.items(), *((path.stem, path) for path in strays)]
    items = []
    for asset_id, path in sorted(found):
        entry = None if path in strays else entries[asset_id]
        kind = entry.get("type") if entry else None
        size, padded = None, False
        if path.exists():
            try:
                with Image.open(path) as picture:
                    size = picture.size
                    padded = kind in STRETCHABLE and _has_empty_edges(picture)
            except (OSError, ValueError, SyntaxError):
                pass  # unreadable counts as missing
        text = ""
        if entry is not None:
            text = entry.get("description") or default_description(asset_id, entry)
        tile = None
        if entry is not None and "terrain" in entry:
            tile = (entry["terrain"]["tile_width"], entry["terrain"]["tile_height"])
        pose, frames = None, 0
        if entry is not None and "animation" in entry:
            moves = entry["animation"]
            pose = (moves["frame_width"], moves["frame_height"])
            frames = len(moves["frames"])
        listed = entry is not None
        items.append(
            OutputItem(
                asset_id, path, kind, size, listed, text, padded, tile, pose, frames
            )
        )
    return items


def _has_empty_edges(picture: Image.Image) -> bool:
    box = picture.convert("RGBA").getchannel("A").getbbox()
    if box is None:
        return True
    width, height = picture.size
    gaps = (box[0], box[1], width - box[2], height - box[3])
    return max(gaps) > max(width, height) * 0.03


def remove_assets(
    project: Project, asset_ids: list[str], discard: Callable[[Path], bool]
) -> list[str]:
    """Take assets out of the output and return the IDs that were removed.

    ``discard`` gets rid of one file and says whether it worked. An asset whose
    file can't be removed keeps its manifest entry.

    Raises:
        ProjectError: if the manifest can't be read or written.
    """
    manifest = load_manifest(project)
    entries, removed = manifest["assets"], []
    every = _pictures(project)
    for asset_id in asset_ids:
        paths = {path for path in every if path.stem == asset_id}
        if all([discard(path) for path in paths]):
            removed.append(asset_id)
            entries.pop(asset_id, None)
    if removed and (project.output_folder / MANIFEST_FILE).exists():
        save_manifest(project, manifest)
    return removed


def unwanted_assets(project: Project, wanted: set[str]) -> list[str]:
    """The IDs of everything in the output that isn't in ``wanted``.

    Raises:
        ProjectError: if the manifest is damaged.
    """
    there = set(load_manifest(project)["assets"])
    there |= {path.stem for path in _pictures(project)}
    return sorted(there - wanted)


def export_asset(
    project: Project,
    asset_type: str,
    asset_id: str,
    rgba: np.ndarray,
    frame: FrameData | None = None,
    tile: TileData | None = None,
) -> Path:
    """Save an asset's PNG and its manifest entry, leaving all others alone.

    Raises:
        ProjectError: if the ID is invalid, or the files can't be read or written.
    """
    frames = None if frame is None else {asset_id: frame}
    return export_assets(project, asset_type, [(asset_id, rgba)], frames, tile)[0]


def export_assets(
    project: Project,
    asset_type: str,
    assets: list[tuple[str, np.ndarray]],
    frames: dict[str, FrameData] | None = None,
    tile: TileData | None = None,
    details: dict[str, dict[str, Any]] | None = None,
    names: dict[str, str] | None = None,
) -> list[Path]:
    """Save several assets of one type together.

    ``frames`` says how assets stretch, by ID, and ``details`` holds any other
    facts for their manifest entries. ``names`` holds the names as the user typed
    them, which describe the assets until the user does.

    Nothing is replaced until every new file has been written successfully.

    Raises:
        ProjectError: if an ID is invalid or used twice, or the files can't be
            read or written.
    """
    for asset_id, _ in assets:
        if make_asset_id(asset_type, asset_id) != asset_id:
            raise ProjectError(f"“{asset_id}” isn't a valid name for a {asset_type}.")
    if len({asset_id for asset_id, _ in assets}) != len(assets):
        raise ProjectError("Two of these assets have the same name.")
    manifest = load_manifest(project)  # checked before anything is written

    entries = dict(manifest["assets"])
    for asset_id, rgba in assets:
        description = entries.get(asset_id, {}).get("description")
        entries[asset_id] = {
            "type": asset_type,
            "file": "",  # known once ``details`` say what it is part of
            "width": rgba.shape[1],
            "height": rgba.shape[0],
            "filter": filter_name(project.is_pixel_art),  # unless in ``details``
        }
        if frames and asset_id in frames:
            entries[asset_id]["frame"] = asdict(frames[asset_id])
        if tile is not None:
            entries[asset_id]["tile"] = asdict(tile)
        entry = entries[asset_id]
        entry.update((details or {}).get(asset_id, {}))
        entry["file"] = asset_file(asset_id, entry)
        name = default_description(asset_id, entry, (names or {}).get(asset_id, ""))
        # The same words with other capitals are the name as typed before.
        if not description or _snake_case(description) == _snake_case(name):
            description = name
        entry["description"] = description
    manifest["assets"] = dict(sorted(entries.items()))
    manifest["project"] = project_info(project)

    manifest_path = project.output_folder / MANIFEST_FILE
    parts: list[tuple[Path, Path]] = []
    try:
        for asset_id, rgba in assets:
            path = asset_path(project, asset_id, entries[asset_id])
            path.parent.mkdir(parents=True, exist_ok=True)
            parts.append((path.with_suffix(".png.tmp"), path))
            Image.fromarray(rgba).save(parts[-1][0], format="PNG")
        parts.append((manifest_path.with_suffix(".json.tmp"), manifest_path))
        parts[-1][0].write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        for part, path in parts:
            os.replace(part, path)
    except OSError as error:
        for part, _ in parts:
            part.unlink(missing_ok=True)
        raise ProjectError(
            f"The assets couldn't be saved: {error.strerror}."
        ) from error
    return [path for _, path in parts[:-1]]
