"""Saving finished assets, and the manifest that describes them to a game.

Manifest layout, version 1 (``output/ui_manifest.json``)::

    {
      "manifest_version": 1,
      "project": {"name", "art_style", "base_unit", "game_resolution"},
      "assets": {
        "ui_frame_wood": {
          "type": "frame",
          "file": "assets/ui_frame_wood.png",
          "width": 256,
          "height": 256,
          "frame": {                       # frames with 9-slice margins only
            "margins": {"left", "top", "right", "bottom"},   # exported pixels
            "horizontal": "stretch",       # or "tile" or "tile_fit"
            "vertical": "stretch",
            "draw_center": true
          },
          "tile": {"seamless": true}       # tiles made seamless only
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
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from core.project import Project, ProjectError

MANIFEST_FILE = "ui_manifest.json"
MANIFEST_VERSION = 1
MAX_ID_LENGTH = 64
ASSET_PREFIXES: dict[str, str] = {
    "icon": "icon_",
    "tile": "tile_",
    "frame": "ui_frame_",
    "sprite": "sprite_",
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


@dataclass(frozen=True)
class TileData:
    """How a tile repeats."""

    seamless: bool


def _snake_case(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    plain = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", plain)  # OreChunks -> Ore_Chunks
    return re.sub(r"[^a-z0-9]+", "_", plain.lower()).strip("_")


def suggest_name(file_name: str) -> str:
    """A starting asset name for an image file, such as ``ore_chunks``."""
    return _snake_case(Path(file_name).stem)


def make_asset_id(asset_type: str, name: str) -> str:
    """Turn a typed name into an asset ID, such as ``icon_copper_ore``.

    Raises:
        ProjectError: if the name has no usable letters or numbers, or is too long.
    """
    prefix = ASSET_PREFIXES[asset_type]
    cleaned = _snake_case(name).removeprefix(prefix)
    if not cleaned or cleaned == prefix.strip("_"):
        raise ProjectError("Give the asset a name, using letters A-Z or numbers.")
    asset_id = prefix + cleaned
    if len(asset_id) > MAX_ID_LENGTH:
        raise ProjectError("That name is too long. Please shorten it.")
    return asset_id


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
    except (OSError, ValueError, TypeError, KeyError) as error:
        raise ProjectError(
            f"The list of exported assets is damaged, so nothing was saved. The "
            f"file is {path}."
        ) from error
    if newer:
        raise ProjectError(
            "The exported assets were saved by a newer version of ArtSuite."
        )
    return data


def asset_path(project: Project, asset_id: str) -> Path:
    """Where an asset's PNG is saved."""
    return project.output_folder / "assets" / f"{asset_id}.png"


def asset_exists(project: Project, asset_id: str) -> bool:
    """Whether exporting this ID would replace something."""
    return (
        asset_id in load_manifest(project)["assets"]
        or asset_path(project, asset_id).exists()
    )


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
    if make_asset_id(asset_type, asset_id) != asset_id:
        raise ProjectError(f"“{asset_id}” isn't a valid name for a {asset_type}.")
    manifest = load_manifest(project)  # checked before anything is written

    path = asset_path(project, asset_id)
    height, width = rgba.shape[:2]
    entry: dict[str, Any] = {
        "type": asset_type,
        "file": f"assets/{path.name}",
        "width": width,
        "height": height,
    }
    if frame is not None:
        entry["frame"] = asdict(frame)
    if tile is not None:
        entry["tile"] = asdict(tile)
    manifest["assets"] = dict(sorted({**manifest["assets"], asset_id: entry}.items()))
    manifest["project"] = {
        "name": project.name,
        "art_style": project.art_style.value,
        "base_unit": project.base_unit,
        "game_resolution": list(project.game_resolution),
    }

    manifest_path = project.output_folder / MANIFEST_FILE
    picture_part = path.with_suffix(".png.tmp")
    manifest_part = manifest_path.with_suffix(".json.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(rgba).save(picture_part, format="PNG")
        manifest_part.write_text(
            json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        os.replace(picture_part, path)
        os.replace(manifest_part, manifest_path)
    except OSError as error:
        raise ProjectError(
            f"“{asset_id}” couldn't be saved: {error.strerror}."
        ) from error
    return path
