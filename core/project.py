"""Settings and folders for one game project."""

from __future__ import annotations

import filecmp
import json
import os
import re
import shutil
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from core.creatures import POSE_GRIDS
from core.prompts import BACKGROUND_CHOICES, BACKGROUND_COLOURS, PromptType, Wording

PROJECT_FILE = "project.json"
FILE_VERSION = 1
MAX_SIZE = 4096
ASSET_TYPES: tuple[str, ...] = (
    "icon",
    "tile",
    "terrain",
    "frame",
    "button",
    "bar",
    "sprite",
    "character",
)
TERRAIN_SHEET = (8, 6)  # each version of the platform pieces fills 8 x 6 tiles
STRETCHABLE = ("frame", "button", "bar")  # drawn at any size by the game
Size = tuple[int, int]

_RESERVED_NAMES = {"con", "prn", "aux", "nul"} | {
    f"{port}{number}" for port in ("com", "lpt") for number in range(1, 10)
}


class ProjectError(Exception):
    """A project problem. The message is safe to show to the user."""


class ArtStyle(Enum):
    """The two ways of drawing, which decide how images are resized."""

    PIXEL = "pixel"
    SMOOTH = "smooth"


@dataclass(frozen=True)
class Preset:
    """A starting point for a new project."""

    name: str
    art_style: ArtStyle
    base_unit: int


PRESETS: tuple[Preset, ...] = (
    Preset("Pixel 16", ArtStyle.PIXEL, 16),
    Preset("Pixel 32", ArtStyle.PIXEL, 32),
    Preset("Painted 64", ArtStyle.SMOOTH, 64),
)


def default_asset_sizes(base_unit: int) -> dict[str, Size]:
    """Suggested output size for each asset type, in multiples of the base unit."""
    multiples = {
        "icon": (1, 1),
        "tile": (1, 1),
        "terrain": (1, 1),
        "frame": (4, 4),
        "button": (4, 1.5),
        "bar": (4, 1),
        "sprite": (2, 2),
        "character": (2, 2),  # only the height counts, that of a standing character
    }
    return {
        kind: (round(base_unit * wide), round(base_unit * tall))
        for kind, (wide, tall) in multiples.items()
    }


def is_usual_size(asset_type: str, size: Size, usual: Size) -> bool:
    """Whether an asset has its project's size for its type.

    Stretchable types keep their own proportions, so they only have to fit in it.
    For platform pieces both sizes are those of one tile. A character's poses are
    larger than the character, so their size says nothing.
    """
    if asset_type == "character":
        return True
    if asset_type not in STRETCHABLE:
        return size == usual
    return size[0] <= usual[0] and size[1] <= usual[1]


@dataclass
class Palette:
    """Optional colour rules: a limit, or a fixed list of ``#RRGGBB`` colours."""

    max_colours: int | None = None
    colours: list[str] = field(default_factory=list)


@dataclass
class PromptSettings:
    """Everything saved about a project's Gemini prompts."""

    mood: str = ""
    background: str = "magenta"
    creature_poses: int = 16  # on each sheet of a creature, except for Idle
    style: Wording = field(default_factory=Wording)
    asset_types: dict[str, Wording] = field(
        default_factory=lambda: {kind.value: Wording() for kind in PromptType}
    )


@dataclass
class Project:
    """Settings for one game, stored in ``<folder>/project.json``."""

    folder: Path
    name: str
    art_style: ArtStyle = ArtStyle.SMOOTH
    base_unit: int = 64
    asset_sizes: dict[str, Size] = field(
        default_factory=lambda: default_asset_sizes(64)
    )
    game_resolution: Size = (1920, 1080)
    palette: Palette = field(default_factory=Palette)
    godot_folder: str | None = None
    prompts: PromptSettings = field(default_factory=PromptSettings)

    @property
    def is_pixel_art(self) -> bool:
        """Whether the project uses pixel art rather than smooth art."""
        return self.art_style is ArtStyle.PIXEL

    @property
    def input_folder(self) -> Path:
        """Where untouched source images are kept."""
        return self.folder / "input"

    @property
    def output_folder(self) -> Path:
        """Where the handoff package is written."""
        return self.folder / "output"


def parse_colours(text: str) -> list[str]:
    """Read colours such as ``#a1b2c3, ffffff`` into ``#RRGGBB`` form.

    Raises:
        ProjectError: if any entry isn't a six-digit colour code.
    """
    colours: list[str] = []
    for entry in re.split(r"[\s,;]+", text.strip()):
        if not entry:
            continue
        if not re.fullmatch(r"#?[0-9a-fA-F]{6}", entry):
            raise ProjectError(
                f"“{entry}” isn't a colour code. Colours look like #A1B2C3."
            )
        colour = "#" + entry.lstrip("#").upper()
        if colour not in colours:
            colours.append(colour)
    return colours


def _folder_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    if not cleaned:
        raise ProjectError("Please give the project a name.")
    if cleaned.split(".")[0].strip().lower() in _RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return cleaned[:80].strip(" .")


def is_safe_file_name(name: str) -> bool:
    """Whether a file name from elsewhere is a plain name that Windows can use."""
    if not name or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name[-1] in " .":
        return False
    return name.split(".")[0].strip().lower() not in _RESERVED_NAMES and name != ".."


def free_project_name(root: Path, name: str) -> tuple[str, str]:
    """A project name that isn't taken yet, and the name of its folder.

    Raises:
        ProjectError: if the name can't be used.
    """
    name = " ".join(name.split())[:70]
    free, number = name, 2
    while (root / _folder_name(free)).exists():
        free, number = f"{name} {number}", number + 1
    return free, _folder_name(free)


def create_project(root: Path, name: str, preset: Preset) -> Project:
    """Create a project folder under ``root`` and save its first settings.

    Raises:
        ProjectError: if the name is empty or already taken, or can't be saved.
    """
    name = name.strip()
    folder = root / _folder_name(name)
    if folder.exists():
        raise ProjectError(f"There is already a project folder named “{folder.name}”.")
    project = Project(
        folder=folder,
        name=name,
        art_style=preset.art_style,
        base_unit=preset.base_unit,
        asset_sizes=default_asset_sizes(preset.base_unit),
    )
    save_project(project)
    return project


def list_projects(root: Path) -> list[Path]:
    """Folders under ``root`` that contain a project, sorted by name."""
    if not root.is_dir():
        return []
    return sorted(
        (entry for entry in root.iterdir() if (entry / PROJECT_FILE).is_file()),
        key=lambda entry: entry.name.lower(),
    )


def project_text(project: Project) -> str:
    """The settings as they are written to the project's file."""
    return json.dumps(_to_dict(project), indent=2, ensure_ascii=False) + "\n"


def save_project(project: Project) -> None:
    """Write the settings, replacing the old file only once the new one is complete.

    Raises:
        ProjectError: if the folder or file can't be written.
    """
    text = project_text(project)
    target = project.folder / PROJECT_FILE
    temporary = target.with_suffix(".json.tmp")
    try:
        project.input_folder.mkdir(parents=True, exist_ok=True)
        project.output_folder.mkdir(exist_ok=True)
        temporary.write_text(text, encoding="utf-8")
        os.replace(temporary, target)
    except OSError as error:
        raise ProjectError(
            f"The settings for “{project.name}” couldn't be saved: {error.strerror}."
        ) from error


def load_project(folder: Path) -> Project:
    """Read a project's settings.

    Raises:
        ProjectError: if the file is missing, damaged or from a newer ArtSuite.
    """
    path = folder / PROJECT_FILE
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("version", 1) > FILE_VERSION:
            raise ProjectError(
                f"“{folder.name}” was saved by a newer version of ArtSuite."
            )
        return _from_dict(folder, data)
    except OSError as error:
        raise ProjectError(f"“{folder.name}” couldn't be opened.") from error
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        raise ProjectError(
            f"The settings file for “{folder.name}” is damaged, so it wasn't "
            f"opened. Nothing was changed. The file is {path}."
        ) from error


def picture_file_name(text: str) -> str:
    """A file name for a picture that has none yet, from what the user calls it."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", text)
    name = " ".join(name.split()).strip(". ")[:80].strip()
    if not name or name.split(".")[0].lower() in _RESERVED_NAMES:
        name = f"picture {name}".strip()
    return f"{name}.png"


def import_image(project: Project, source: Path) -> Path:
    """Copy an image into the project's input folder and return the copy's path.

    The original is never changed and nothing in the folder is overwritten: an
    identical file is reused, and a different one with the same name gets a
    number added.

    Raises:
        ProjectError: if the copy can't be made.
    """
    folder = project.input_folder
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if source.resolve().parent == folder.resolve():
            return source
        target = folder / source.name
        number = 2
        while target.exists():
            if filecmp.cmp(source, target, shallow=False):
                return target
            target = folder / f"{source.stem}_{number}{source.suffix}"
            number += 1
        shutil.copy2(source, target)
        return target
    except OSError as error:
        raise ProjectError(
            f"“{source.name}” couldn't be copied into the project: {error.strerror}."
        ) from error


def _to_dict(project: Project) -> dict[str, Any]:
    def wording(value: Wording) -> dict[str, str | None]:
        return {"custom": value.custom, "based_on": value.based_on}

    prompts = project.prompts
    return {
        "version": FILE_VERSION,
        "name": project.name,
        "art_style": project.art_style.value,
        "base_unit": project.base_unit,
        "asset_sizes": {kind: list(size) for kind, size in project.asset_sizes.items()},
        "game_resolution": list(project.game_resolution),
        "palette": {
            "max_colours": project.palette.max_colours,
            "colours": project.palette.colours,
        },
        "godot_project_folder": project.godot_folder,
        "prompts": {
            "mood": prompts.mood,
            "background": prompts.background,
            "creature_poses": prompts.creature_poses,
            "background_colour": BACKGROUND_COLOURS.get(prompts.background),
            "style": wording(prompts.style),
            "asset_types": {
                kind: wording(value) for kind, value in prompts.asset_types.items()
            },
        },
    }


def _from_dict(folder: Path, data: dict[str, Any]) -> Project:
    def size(value: Any) -> Size:
        width, height = (_whole_number(part) for part in value)
        return width, height

    def wording(value: dict[str, Any]) -> Wording:
        custom, based_on = value.get("custom"), value.get("based_on")
        if not all(part is None or isinstance(part, str) for part in (custom, based_on)):
            raise ValueError("wording must be text")
        return Wording(custom, based_on)

    base_unit = _whole_number(data["base_unit"])
    sizes = default_asset_sizes(base_unit)
    saved_sizes = data.get("asset_sizes", {})
    sizes.update({kind: size(saved_sizes[kind]) for kind in sizes if kind in saved_sizes})
    if "character" not in saved_sizes:  # written when characters were sprites
        sizes["character"] = (sizes["sprite"][1], sizes["sprite"][1])

    palette = data.get("palette", {})
    limit = palette.get("max_colours")
    prompts = data.get("prompts", {})
    background = prompts.get("background", "magenta")
    if background not in BACKGROUND_CHOICES:
        raise ValueError("unknown background colour")
    creature_poses = prompts.get("creature_poses", 16)
    if creature_poses not in POSE_GRIDS:
        raise ValueError("unknown number of poses")
    saved_types = prompts.get("asset_types", {})
    return Project(
        folder=folder,
        name=str(data["name"]),
        art_style=ArtStyle(data["art_style"]),
        base_unit=base_unit,
        asset_sizes=sizes,
        game_resolution=size(data.get("game_resolution", (1920, 1080))),
        palette=Palette(
            None if limit is None else _whole_number(limit),
            [str(colour) for colour in palette.get("colours", [])],
        ),
        godot_folder=data.get("godot_project_folder"),
        prompts=PromptSettings(
            mood=str(prompts.get("mood", "")),
            background=background,
            creature_poses=int(creature_poses),
            style=wording(prompts.get("style", {})),
            asset_types={
                kind.value: wording(saved_types.get(kind.value, {}))
                for kind in PromptType
            },
        ),
    )


def _whole_number(value: Any) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError(f"expected a whole number above zero, got {value!r}")
    return value
