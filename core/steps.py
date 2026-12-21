"""The saved steps for each image: every tool's settings, never its pixels."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from core.background import BackgroundSettings, remove_background
from core.project import ASSET_TYPES, Project, ProjectError, parse_colours

STEPS_FILE = "steps.json"
FILE_VERSION = 1


@dataclass(frozen=True)
class Steps:
    """Everything done to one source image. Later tools add a field here."""

    background: BackgroundSettings = field(default_factory=BackgroundSettings)


@dataclass(frozen=True)
class ImageRecord:
    """What is remembered about one image in the input folder."""

    steps: Steps = field(default_factory=Steps)
    asset_type: str = "icon"
    asset_name: str = ""
    exported_id: str | None = None  # the asset last saved from this image


def apply_steps(rgba: np.ndarray, steps: Steps) -> np.ndarray:
    """Run every tool, in the fixed order, on an untouched source image."""
    return remove_background(rgba, steps.background)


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
        steps=Steps(background=_background(saved.get("background", {}))),
        asset_type=asset_type,
        asset_name=str(asset.get("name", "")),
        exported_id=None if exported_id is None else str(exported_id),
    )


def _background(saved: dict[str, Any]) -> BackgroundSettings:
    defaults = BackgroundSettings()

    def percent(key: str) -> int:
        value = saved.get(key, getattr(defaults, key))
        if not isinstance(value, int) or not 0 <= value <= 100:
            raise ValueError(f"{key} must be 0-100")
        return value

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
