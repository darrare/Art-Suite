"""The saved steps for each image: every tool's settings, never its pixels."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from core.background import BackgroundSettings, remove_background
from core.project import ASSET_TYPES, MAX_SIZE, Project, ProjectError, parse_colours
from core.resize import OutputSpec, ResizeSettings, finish_asset

STEPS_FILE = "steps.json"
FILE_VERSION = 1


@dataclass(frozen=True)
class Steps:
    """Everything done to one source image. Later tools add a field here."""

    background: BackgroundSettings = field(default_factory=BackgroundSettings)
    resize: ResizeSettings = field(default_factory=ResizeSettings)


@dataclass(frozen=True)
class ImageRecord:
    """What is remembered about one image in the input folder."""

    steps: Steps = field(default_factory=Steps)
    asset_type: str = "icon"
    asset_name: str = ""
    exported_id: str | None = None  # the asset last saved from this image


def output_spec(project: Project, asset_type: str) -> OutputSpec:
    """What the project's settings ask of one type of asset."""
    return OutputSpec(
        size=project.asset_sizes[asset_type],
        pixel_art=project.is_pixel_art,
        colours=tuple(project.palette.colours),
        max_colours=project.palette.max_colours,
    )


def cut_out(rgba: np.ndarray, steps: Steps) -> np.ndarray:
    """Run the tools that work at the source image's full size."""
    return remove_background(rgba, steps.background)


def finish(cut: np.ndarray, steps: Steps, spec: OutputSpec) -> np.ndarray:
    """Run the remaining tools on the result of ``cut_out``."""
    return finish_asset(cut, steps.resize, spec)


def apply_steps(rgba: np.ndarray, steps: Steps, spec: OutputSpec) -> np.ndarray:
    """Run every tool, in the fixed order, on an untouched source image."""
    return finish(cut_out(rgba, steps), steps, spec)


class History:
    """Undo and redo for steps. Dragging one slider counts as one change."""

    def __init__(self, steps: Steps) -> None:
        self._states = [steps]
        self._position = 0
        self._merge_key: str | None = None

    @property
    def current(self) -> Steps:
        """The steps in use."""
        return self._states[self._position]

    @property
    def can_undo(self) -> bool:
        """Whether there is an earlier state."""
        return self._position > 0

    @property
    def can_redo(self) -> bool:
        """Whether an undone state can be brought back."""
        return self._position < len(self._states) - 1

    def push(self, steps: Steps, merge_key: str | None = None) -> None:
        """Record a change. Consecutive changes sharing a key become one."""
        if steps == self.current:
            return
        merge = merge_key is not None and merge_key == self._merge_key
        del self._states[self._position + 1 :]
        if merge:
            self._states[self._position] = steps
        else:
            self._states.append(steps)
            self._position += 1
        self._merge_key = merge_key

    def end_merge(self) -> None:
        """Make the next change a separate one, such as after a slider drag."""
        self._merge_key = None

    def undo(self) -> None:
        """Step back, if possible."""
        self._position = max(self._position - 1, 0)
        self._merge_key = None

    def redo(self) -> None:
        """Step forward again, if possible."""
        self._position = min(self._position + 1, len(self._states) - 1)
        self._merge_key = None


def save_records(project: Project, images: dict[str, ImageRecord]) -> None:
    """Write what is remembered about a project's images, keyed by input file name.

    Raises:
        ProjectError: if the file can't be written.
    """
    data = {
        "version": FILE_VERSION,
        "images": {
            name: {
                **asdict(record.steps),
                "asset": {
                    "type": record.asset_type,
                    "name": record.asset_name,
                    "exported_id": record.exported_id,
                },
            }
            for name, record in sorted(images.items())
        },
    }
    target = project.folder / STEPS_FILE
    temporary = target.with_suffix(".json.tmp")
    try:
        temporary.write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        os.replace(temporary, target)
    except OSError as error:
        raise ProjectError(
            f"The tool settings for “{project.name}” couldn't be saved: "
            f"{error.strerror}."
        ) from error


def load_records(project: Project) -> dict[str, ImageRecord]:
    """Read what is remembered about a project's images.

    Raises:
        ProjectError: if the file is damaged or from a newer ArtSuite.
    """
    path = project.folder / STEPS_FILE
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["version"] > FILE_VERSION:
            raise ProjectError(
                f"“{project.name}” was saved by a newer version of ArtSuite."
            )
        return {
            name: _record(saved)
            for name, saved in data["images"].items()
        }
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        raise ProjectError(
            f"The saved tool settings for “{project.name}” are damaged, so it "
            f"wasn't opened. Nothing was changed. The file is {Path(path)}."
        ) from error


def _record(saved: dict[str, Any]) -> ImageRecord:
    asset = saved.get("asset", {})
    asset_type = asset.get("type", "icon")
    if asset_type not in ASSET_TYPES:
        raise ValueError("unknown asset type")
    exported_id = asset.get("exported_id")
    return ImageRecord(
        steps=Steps(
            background=_background(saved.get("background", {})),
            resize=_resize(saved.get("resize", {})),
        ),
        asset_type=asset_type,
        asset_name=str(asset.get("name", "")),
        exported_id=None if exported_id is None else str(exported_id),
    )


def _number(
    saved: dict[str, Any], key: str, default: float, most: int, whole: bool = True
) -> Any:
    value = saved.get(key, default)
    if not isinstance(value, int if whole else (int, float)) or not 0 <= value <= most:
        raise ValueError(f"{key} must be a number from 0 to {most}")
    return value


def _resize(saved: dict[str, Any]) -> ResizeSettings:
    size = saved.get("size")
    if size is not None:
        width, height = size
        for side in (width, height):
            if not isinstance(side, int) or not 1 <= side <= MAX_SIZE:
                raise ValueError("size is out of range")
        size = (width, height)
    align = saved.get("align", "centre")
    if align not in ("centre", "bottom"):
        raise ValueError("unknown alignment")
    return ResizeSettings(
        enabled=bool(saved.get("enabled", False)),
        size=size,
        trim=bool(saved.get("trim", True)),
        margin=_number(saved, "margin", 0, MAX_SIZE),
        align=align,
        block=float(_number(saved, "block", 0.0, 256, whole=False)),
        shift_x=_number(saved, "shift_x", 0, 100),
        shift_y=_number(saved, "shift_y", 0, 100),
        sharpen=_number(saved, "sharpen", 0, 100),
        colour_limit=_number(saved, "colour_limit", 0, 256),
    )


def _background(saved: dict[str, Any]) -> BackgroundSettings:
    defaults = BackgroundSettings()

    def percent(key: str) -> int:
        return _number(saved, key, getattr(defaults, key), 100)

    try:
        colours = tuple(parse_colours(" ".join(saved.get("colours", ()))))
    except ProjectError as error:
        raise ValueError("bad colour") from error
    return BackgroundSettings(
        colours=colours,
        tolerance=percent("tolerance"),
        softness=percent("softness"),
        spill=percent("spill"),
        connected_only=bool(saved.get("connected_only", True)),
        holes=tuple((int(x), int(y)) for x, y in saved.get("holes", ())),
    )
