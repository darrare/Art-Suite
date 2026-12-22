"""The saved steps for each image: every tool's settings, never its pixels."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

import numpy as np

from core.background import BackgroundSettings, remove_background
from core.character import (
    BETWEEN_CHOICES,
    FARTHEST,
    FASTEST,
    LARGEST_SIZE,
    MOST_POSES,
    SMALLEST_SIZE,
    ActionSheet,
    AnimationSettings,
    Character,
    PoseSheet,
    film_strip,
    find_pose_grid,
    find_poses,
    make_character,
    standing_size,
    strip_layout,
)
from core.colour import MOST, ColourSettings, Look, adjust_colours, measure_look
from core.export import FrameData, Margins, TileData, make_asset_id
from core.frame import (
    BOTH,
    BUTTON_LAYOUT,
    CENTRES,
    CLEAR,
    DIRECTIONS,
    FILL_LAYOUT,
    FRAME_LAYOUT,
    MAX_ANGLE,
    SIDE_MODES,
    WIDE,
    FrameSettings,
    Guides,
    as_used,
    for_another,
    guess_angle,
    prepare_frame,
    turn,
)
from core.keep import Keep
from core.outline import MAX_WIDTH, OutlineSettings
from core.project import (
    ASSET_TYPES,
    MAX_SIZE,
    STRETCHABLE,
    Project,
    ProjectError,
    parse_colours,
)
from core.resize import (
    Fit,
    OutputSpec,
    ResizeSettings,
    drawn_grid,
    finish_asset,
    is_pixel_art,
)
from core.sheet import MAX_CELLS, Piece, SheetSettings, split_sheet
from core.terrain import MAX_VERSIONS, find_backdrop, finish_terrain
from core.tile import TileSettings, find_sky, finish_tile
from core.ui_kit import (
    FILL,
    FRAME,
    default_opening,
    find_opening,
    in_order,
    is_part,
    match_parts,
)

STEPS_FILE = "steps.json"
FILE_VERSION = 1


@dataclass(frozen=True)
class Steps:
    """Everything done to one source image. Later tools add a field here."""

    background: BackgroundSettings = field(default_factory=BackgroundSettings)
    sheet: SheetSettings = field(default_factory=SheetSettings)
    resize: ResizeSettings = field(default_factory=ResizeSettings)
    outline: OutlineSettings = field(default_factory=OutlineSettings)
    frame: FrameSettings = field(default_factory=FrameSettings)
    tile: TileSettings = field(default_factory=TileSettings)
    colour: ColourSettings = field(default_factory=ColourSettings)
    animation: AnimationSettings = field(default_factory=AnimationSettings)


@dataclass(frozen=True)
class ImageRecord:
    """What is remembered about one image in the input folder."""

    steps: Steps = field(default_factory=Steps)
    asset_type: str = "icon"
    asset_name: str = ""
    exported_ids: tuple[str, ...] = ()  # the assets last saved from this image
    touched: bool = False  # False while it only has automatic starting steps
    part: str = ""  # such as "hover", for types made of several pictures
    saved_steps: Steps | None = None  # the steps those assets were saved with
    chosen: bool = False  # whether the user picked the type, and not ArtSuite

    def asset_id(self) -> str:
        """The ID this image is saved under. Cells of a sheet add their number.

        Raises:
            ProjectError: if the name can't be used.
        """
        element = make_asset_id(self.asset_type, self.asset_name)
        return f"{element}_{self.part}" if self.part else element

    def changed_since_saving(self) -> bool:
        """Whether saving again would give the game something different."""
        if not self.exported_ids:
            return False
        if self.saved_steps not in (None, self.steps):
            return True
        try:
            wanted = re.escape(self.asset_id())
        except ProjectError:
            return True
        return not all(re.fullmatch(rf"{wanted}(_\d+)?", i) for i in self.exported_ids)


@dataclass
class Work:
    """Everything remembered about a project's images.

    ``usual`` holds the steps last used to save each asset type. New images start
    from them.
    """

    images: dict[str, ImageRecord] = field(default_factory=dict)
    usual: dict[str, Steps] = field(default_factory=dict)
    last_type: str = "icon"


@dataclass(frozen=True)
class Shared:
    """What an image takes from the set it belongs to."""

    angle: float = 0.0
    fit: Fit | None = None
    look: Look | None = None  # the colours that the whole set starts from
    # Platform pieces: other pictures by name, cut out, or None for a missing one.
    extra: tuple[tuple[str, np.ndarray | None], ...] = ()
    # Characters: the poses of this picture, and the other actions.
    poses: PoseSheet | None = None
    cast: tuple[ActionSheet, ...] = ()


def output_spec(project: Project, asset_type: str, part: str = "") -> OutputSpec:
    """What the project's settings ask of one type of asset."""
    return OutputSpec(
        size=project.asset_sizes[asset_type],
        pixel_art=project.is_pixel_art,
        colours=tuple(project.palette.colours),
        max_colours=project.palette.max_colours,
        is_frame=asset_type in STRETCHABLE,
        layout=(
            BUTTON_LAYOUT
            if asset_type == "button"
            else FILL_LAYOUT
            if part == FILL
            else FRAME_LAYOUT
        ),
        has_opening=asset_type == "bar" and part == FRAME,
        is_tile=asset_type == "tile",
        is_terrain=asset_type == "terrain",
        action=part if asset_type == "character" else "",
    )


def starting_steps(asset_type: str, part: str, sharpen: int) -> Steps:
    """Steps that suit one kind of asset, before anything is known of the image."""
    hollow = asset_type == "frame" or part == FRAME
    return Steps(
        # A frame's empty middle is background too, though it is enclosed.
        background=BackgroundSettings(connected_only=not hollow),
        resize=ResizeSettings(True, sharpen=sharpen),
        # Cleaning up would flatten strips of a filled face.
        frame=FrameSettings(clean=hollow or asset_type not in STRETCHABLE),
    )


def cut_out(rgba: np.ndarray, steps: Steps) -> np.ndarray:
    """Run the tools that work at the source image's full size."""
    return remove_background(rgba, steps.background)


def share_layout(
    cuts: list[np.ndarray], index: int, steps: Steps, spec: OutputSpec
) -> Shared:
    """Line picture ``index`` up with the rest of its set, all already cut out."""
    angle = steps.frame.angle
    if angle is None:
        angle = guess_angle(cuts[0])
    # Changed all alike, or a button would no longer light up under the mouse.
    look = None if steps.colour.changes_nothing else measure_look(cuts[0])
    if not (steps.resize.enabled and steps.resize.trim):
        return Shared(angle, look=look)
    turned = [turn(cut, angle, spec.pixel_art) for cut in cuts]
    return Shared(angle, match_parts(turned, index), look)


def apply_set(
    images: list[tuple[np.ndarray, Steps]], spec: OutputSpec
) -> list[list[Piece]]:
    """Run every tool on all pictures of a matched set. The first one leads."""
    cuts = [cut_out(rgba, steps) for rgba, steps in images]
    return [
        finish(cuts[i], steps, spec, share_layout(cuts, i, steps, spec))
        for i, (_, steps) in enumerate(images)
    ]


def with_shared(steps: Steps, others: Steps) -> Steps:
    """Take the settings that a matched set has in common from ``others``."""
    return replace(
        steps,
        resize=others.resize,
        outline=others.outline,
        frame=others.frame,
        colour=others.colour,
    )


def finish(
    cut: np.ndarray,
    steps: Steps,
    spec: OutputSpec,
    shared: Shared | None = None,
    stop: Callable[[], bool] = lambda: False,
    keep: Keep | None = None,
) -> list[Piece]:
    """Run the remaining tools on the result of ``cut_out``.

    Gives one piece, or one per cell if the image is a sheet to split. Platform
    pieces come as one picture. If they weren't found, it is the cut-out image and
    has no ``terrain``. They can take a while, so ``stop`` is asked whether to give
    up, which raises ``Stopped``. ``keep`` remembers finished characters, which are the
    same whichever of their actions is open.
    """
    if spec.is_terrain:
        look = None if steps.colour.changes_nothing else measure_look(cut)
        terrain = finish_terrain(
            cut,
            steps.tile.join,
            steps.resize,
            spec,
            steps.tile.versions,
            shared.extra if shared else (),
            stop,
            lambda pixels: adjust_colours(pixels, steps.colour, look),
        )
        return [Piece(terrain.pixels if terrain else cut, terrain=terrain)]
    if spec.is_character:
        character = _finish_character(cut, steps, spec, shared or Shared(), stop, keep)
        mine = character.animation(spec.action) if character else None
        if mine is None:
            return [Piece(cut)]
        return [Piece(film_strip(mine), character=character)]
    cut = adjust_colours(cut, steps.colour, shared.look if shared else None)
    pieces = split_sheet(cut, steps.sheet) if steps.sheet.enabled else [Piece(cut)]
    return [
        piece if piece.pixels is None else _finish_piece(piece, steps, spec, shared)
        for piece in pieces
    ]


def _finish_character(
    cut: np.ndarray,
    steps: Steps,
    spec: OutputSpec,
    shared: Shared,
    stop: Callable[[], bool],
    keep: Keep | None,
) -> Character | None:
    poses = shared.poses or find_poses(cut, steps.sheet.rows, steps.sheet.columns)
    sheets = {sheet.action: sheet for sheet in shared.cast}
    sheets[spec.action] = ActionSheet(spec.action, poses, steps.animation)
    ordered = [sheets[part] for part in in_order("character", list(sheets))]
    used = tuple((s.action, id(s.sheet), s.settings) for s in ordered)
    looks = (steps.resize, steps.outline, steps.colour, replace(spec, action=""))
    key = ("character", used, *looks)
    if keep is not None and (known := keep.get(key)) is not None:
        return known[0]
    look = None
    if not steps.colour.changes_nothing:  # all alike, whichever action is open
        first = next((s.sheet.poses[0] for s in ordered if s.sheet.poses), None)
        look = measure_look(first.pixels) if first else None
    character = make_character(
        ordered,
        steps.resize,
        spec,
        steps.outline,
        stop,
        lambda pixels: adjust_colours(pixels, steps.colour, look),
    )
    if keep is not None:
        keep.put(key, (character, ordered))
    return character


def _finish_piece(
    piece: Piece, steps: Steps, spec: OutputSpec, shared: Shared | None
) -> Piece:
    pixels, angle, guides, opening = piece.pixels, 0.0, None, None
    if spec.is_tile and steps.tile.enabled:
        done = finish_tile(pixels, steps.tile, steps.resize, spec)
        return replace(piece, pixels=done)
    if piece.number is not None:
        shared = None  # the cells of a sheet have nothing to line up with
    if spec.is_frame:
        angle = shared.angle if shared else steps.frame.angle
        if angle is None:
            angle = guess_angle(pixels)
        pixels = turn(pixels, angle, spec.pixel_art)
    fit = shared.fit if shared else None
    # Each picture of a set may show other edges, so their grids wouldn't match.
    grid = drawn_grid(pixels, steps.resize, spec) if fit is None else None
    pixels = finish_asset(pixels, steps.resize, spec, steps.outline, fit, grid)
    if spec.has_opening:
        opening = _opening(pixels, steps.frame)
    if spec.is_frame and steps.frame.enabled:
        # Last, because the game's margins count pixels of the finished image.
        pixels, guides = prepare_frame(
            pixels, steps.frame, is_pixel_art(steps.resize, spec), spec.layout
        )
    return replace(
        piece,
        pixels=pixels,
        angle=angle,
        guides=guides,
        opening=opening,
        drawn=grid.size if grid else None,
    )


def _opening(pixels: np.ndarray, settings: FrameSettings) -> Guides:
    height, width = pixels.shape[:2]
    if settings.fill_inset is not None:
        across = min(round(settings.fill_inset[0] * width), (width - 1) // 2)
        down = min(round(settings.fill_inset[1] * height), (height - 1) // 2)
        return across, down, across, down
    return find_opening(pixels) or default_opening(pixels)


def apply_steps(
    rgba: np.ndarray, steps: Steps, spec: OutputSpec, shared: Shared | None = None
) -> list[Piece]:
    """Run every tool, in the fixed order, on an untouched source image."""
    return finish(cut_out(rgba, steps), steps, spec, shared)


def steps_for_another(steps: Steps, colours: tuple[str, ...]) -> Steps:
    """Adapt one image's steps for a different image.

    ``colours`` are that image's own background colours, if they were found.
    Clicked holes are dropped, since they belong to positions in the first image.
    """
    background = replace(
        steps.background, colours=colours or steps.background.colours, holes=()
    )
    return replace(
        steps,
        background=background,
        frame=for_another(steps.frame),
        tile=replace(steps.tile, region=None, extra=()),
        animation=AnimationSettings(),
    )


def piece_ids(asset_id: str, pieces: list[Piece]) -> list[tuple[str, np.ndarray]]:
    """Pair every image to save with its ID, numbering the cells of a sheet.

    Cells keep their number when others are empty: ``icon_ore_01``, ``icon_ore_03``.
    """
    return [
        (_piece_id(asset_id, piece, len(pieces)), piece.pixels)
        for piece in pieces
        if piece.pixels is not None
    ]


def piece_frames(
    asset_id: str, pieces: list[Piece], settings: FrameSettings
) -> dict[str, FrameData]:
    """What the game needs to stretch each frame, by the IDs of ``piece_ids``."""
    settings = as_used(settings)
    return {
        _piece_id(asset_id, piece, len(pieces)): FrameData(
            Margins(*piece.guides),
            settings.horizontal,
            settings.vertical,
            draw_center=settings.centre != CLEAR,
            stretches=settings.stretches,
        )
        for piece in pieces
        if piece.guides is not None
    }


def _piece_id(asset_id: str, piece: Piece, count: int) -> str:
    if piece.number is None:
        return asset_id
    return f"{asset_id}_{piece.number:0{max(len(str(count)), 2)}}"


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


def usual_from(steps: Steps) -> Steps:
    """The part of one image's steps worth reusing on others.

    Leaves out what belongs to that one image: its colours and changes to them,
    clicked holes, and how its grids line up.
    """
    return Steps(
        background=replace(steps.background, colours=(), holes=()),
        sheet=replace(steps.sheet, offset_x=0, offset_y=0),
        resize=replace(steps.resize, block=0.0, shift_x=0, shift_y=0),
        outline=steps.outline,
        frame=for_another(steps.frame),
        tile=replace(steps.tile, region=None, repeats=BOTH, extra=()),
    )


def fit_tile(steps: Steps, rgba: np.ndarray) -> Steps:
    """Adapt a new tile's steps to whether the picture shows ground from the side."""
    sky = find_sky(rgba)
    if sky is None:
        return steps
    background = steps.background
    if sky and not background.colours:
        background = replace(background, colours=(sky,), connected_only=True)
    return replace(steps, background=background, tile=replace(steps.tile, repeats=WIDE))


def fit_character(steps: Steps, rgba: np.ndarray, rows: int, columns: int) -> Steps:
    """Adapt a new sheet of poses to how many it shows.

    ``rows`` and ``columns`` are used if that can't be told from the picture.
    """
    if not steps.background.colours:
        colour = find_backdrop(rgba)
        if colour:
            background = replace(steps.background, colours=(colour,))
            steps = replace(steps, background=background)
    grid = find_pose_grid(cut_out(rgba, steps)) or (rows, columns)
    return replace(steps, sheet=SheetSettings(True, *grid))


def as_character(steps: Steps, start: Steps) -> Steps:
    """Turn another kind of asset into poses, keeping a background that was chosen."""
    background = steps.background if steps.background.colours else start.background
    return replace(start, background=background, colour=steps.colour)


def fit_terrain(steps: Steps, rgba: np.ndarray) -> Steps:
    """Adapt a new picture of platform pieces, whatever colour is behind them."""
    colour = None if steps.background.colours else find_backdrop(rgba)
    if colour is None:
        return steps
    return replace(steps, background=replace(steps.background, colours=(colour,)))


def extra_background(
    rgba: np.ndarray, own: BackgroundSettings | None, main: BackgroundSettings
) -> BackgroundSettings:
    """How to cut out an extra picture of platform pieces.

    ``own`` is what the user chose for that picture, if anything. Otherwise it is
    treated like the ``main`` picture, whatever colour is behind it.
    """
    if own is not None and own.colours:
        return own
    colour = find_backdrop(rgba)
    colours = (colour,) if colour else main.colours
    return replace(main, colours=colours, holes=())


def as_tile(steps: Steps, start: Steps) -> Steps:
    """Turn another kind of asset into a tile, keeping a background that was chosen."""
    background = steps.background if steps.background.colours else start.background
    return replace(
        steps,
        background=background,
        sheet=start.sheet,
        resize=start.resize,
        tile=start.tile,
    )


def terrain_details(piece: Piece) -> dict[str, Any]:
    """What the game needs to know about platform pieces, for their manifest entry.

    Raises:
        ProjectError: if the nine pieces weren't found.
    """
    if piece.terrain is None:
        raise ProjectError(
            "ArtSuite couldn't find the nine pieces of a platform in this picture. "
            "The Tile tab says what it needs."
        )
    if piece.terrain.unused:
        raise ProjectError(
            "ArtSuite couldn't use the pieces from this extra picture: "
            f"{', '.join(piece.terrain.unused)}. Untick it in the Tile tab, or open it "
            "and check that its background is gone."
        )
    sides = ("left", "top", "right", "bottom")
    return {
        "terrain": {
            "tile_width": piece.terrain.tile[0],
            "tile_height": piece.terrain.tile[1],
            "versions": piece.terrain.versions,
            "surface": dict(zip(sides, piece.terrain.insets, strict=True)),
        }
    }


def animation_details(character: Character, action: str) -> dict[str, Any]:
    """What the game needs to play one action, for its manifest entry.

    Raises:
        ProjectError: if there are no poses for it.
    """
    animation = character.animation(action)
    if animation is None:
        raise ProjectError(
            f"No poses were found for “{action.replace('_', ' ')}”. Open its picture "
            "and check the background and the Animate tab."
        )
    pictures, columns = strip_layout(animation)
    body = standing_size(character)
    return {
        "animation": {
            "frame_width": character.size[0],
            "frame_height": character.size[1],
            "columns": columns,
            "pictures": len(pictures),
            "frames": [pictures.index(frame) for frame in animation.played],
            "speed": animation.frame_rate,
            "loops": animation.loops,
            "feet": {"x": character.feet[0], "y": character.feet[1]},
            "body": {"width": body[0], "height": body[1]},
        }
    }


def tile_data(spec: OutputSpec, settings: TileSettings) -> TileData | None:
    """What the game needs to repeat a tile, or None if it wasn't made to."""
    if not (spec.is_tile and settings.enabled):
        return None
    return TileData(settings.join > 0, settings.repeats)


def start_from(
    usual: Steps, colours: tuple[str, ...], grid: tuple[int, int] | None
) -> Steps:
    """Starting steps for a new image, given what was found in it."""
    if grid is None:
        sheet = replace(usual.sheet, enabled=False)
    else:
        sheet = replace(usual.sheet, enabled=True, rows=grid[0], columns=grid[1])
    background = replace(usual.background, colours=colours, holes=())
    return replace(usual, background=background, sheet=sheet)


def save_work(project: Project, work: Work) -> None:
    """Write everything remembered about a project's images.

    Raises:
        ProjectError: if the file can't be written.
    """
    data = {
        "version": FILE_VERSION,
        "last_type": work.last_type,
        "usual": {kind: asdict(steps) for kind, steps in sorted(work.usual.items())},
        "images": {
            name: {
                **asdict(record.steps),
                "touched": record.touched,
                "asset": {
                    "type": record.asset_type,
                    "name": record.asset_name,
                    "part": record.part,
                    "chosen": record.chosen,
                    "exported_ids": list(record.exported_ids),
                },
                **(
                    {"saved_steps": asdict(record.saved_steps)}
                    if record.saved_steps is not None
                    else {}
                ),
            }
            for name, record in sorted(work.images.items())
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


def load_work(project: Project) -> Work:
    """Read everything remembered about a project's images.

    Raises:
        ProjectError: if the file is damaged or from a newer ArtSuite.
    """
    path = project.folder / STEPS_FILE
    if not path.exists():
        return Work()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["version"] > FILE_VERSION:
            raise ProjectError(
                f"“{project.name}” was saved by a newer version of ArtSuite."
            )
        work = Work(
            images={name: _record(saved) for name, saved in data["images"].items()},
            last_type=_asset_type(data.get("last_type", "icon")),
        )
        if "usual" in data:
            work.usual = {
                _asset_type(kind): _steps(saved)
                for kind, saved in data["usual"].items()
            }
        else:  # written before this was remembered, so learn from what was saved
            for record in work.images.values():
                if record.exported_ids and record.steps.resize.enabled:
                    work.usual[record.asset_type] = usual_from(record.steps)
        return work
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        raise ProjectError(
            f"The saved tool settings for “{project.name}” are damaged, so it "
            f"wasn't opened. Nothing was changed. The file is {path}."
        ) from error


def _asset_type(value: Any) -> str:
    if value not in ASSET_TYPES:
        raise ValueError("unknown asset type")
    return value


def _record(saved: dict[str, Any]) -> ImageRecord:
    asset = saved.get("asset", {})
    asset_type = _asset_type(asset.get("type", "icon"))
    part = asset.get("part", "")
    if not is_part(asset_type, part):
        raise ValueError("unknown part")
    exported = asset.get("exported_ids", [])
    if asset.get("exported_id"):  # written before sheets could be split
        exported = [asset["exported_id"]]
    steps, as_saved = _steps(saved), None
    if exported:  # without a note of the steps, assume nothing changed since
        as_saved = _steps(saved["saved_steps"]) if "saved_steps" in saved else steps
    return ImageRecord(
        steps=steps,
        asset_type=asset_type,
        asset_name=str(asset.get("name", "")),
        part=part,
        exported_ids=tuple(str(asset_id) for asset_id in exported),
        touched=bool(saved.get("touched", True)),
        saved_steps=as_saved,
        chosen=bool(asset.get("chosen", False)),
    )


def _steps(saved: dict[str, Any]) -> Steps:
    return Steps(
        background=_background(saved.get("background", {})),
        sheet=_sheet(saved.get("sheet", {})),
        resize=_resize(saved.get("resize", {})),
        outline=_outline(saved.get("outline", {})),
        frame=_frame(saved.get("frame", {})),
        tile=_tile(saved.get("tile", {})),
        colour=_colour(saved.get("colour", {})),
        animation=_animation(saved.get("animation", {})),
    )


def _number(
    saved: dict[str, Any],
    key: str,
    default: float,
    most: int,
    least: int = 0,
    whole: bool = True,
) -> Any:
    value = saved.get(key, default)
    kind = int if whole else (int, float)
    if not isinstance(value, kind) or not least <= value <= most:
        raise ValueError(f"{key} must be a number from {least} to {most}")
    return value


def _colour(saved: dict[str, Any]) -> ColourSettings:
    match = saved.get("match")
    if match is not None:
        light, a, b = (float(match[key]) for key in ("light", "a", "b"))
        if not (0 <= light <= 100 and max(abs(a), abs(b)) <= 128):
            raise ValueError("colours to match are out of range")
        match = Look(light, a, b)
    sliders = ("brightness", "contrast", "warmth", "strength")
    return ColourSettings(
        **{key: _number(saved, key, 0, MOST, least=-MOST) for key in sliders},
        match=match,
        match_name=str(saved.get("match_name", "")),
        amount=_number(saved, "amount", MOST, MOST),
    )


def _sheet(saved: dict[str, Any]) -> SheetSettings:
    return SheetSettings(
        enabled=bool(saved.get("enabled", False)),
        rows=_number(saved, "rows", 4, MAX_CELLS, least=1),
        columns=_number(saved, "columns", 4, MAX_CELLS, least=1),
        offset_x=_number(saved, "offset_x", 0, MAX_SIZE, least=-MAX_SIZE),
        offset_y=_number(saved, "offset_y", 0, MAX_SIZE, least=-MAX_SIZE),
        inset=_number(saved, "inset", 0, MAX_SIZE),
    )


def _animation(saved: dict[str, Any]) -> AnimationSettings:
    def optional(key: str, most: int, least: int) -> int | None:
        if saved.get(key) is None:
            return None
        return _number(saved, key, least, most, least=least)

    order = saved.get("order")
    if order is not None:
        order = tuple(order)
        if len(order) > MOST_POSES or not all(isinstance(n, int) for n in order):
            raise ValueError("unknown poses")
    nudges = tuple((int(n), float(x), float(y)) for n, x, y in saved.get("nudges", ()))
    if not all(max(abs(x), abs(y)) <= FARTHEST for _, x, y in nudges):
        raise ValueError("a pose was moved too far")
    loops = saved.get("loops")
    between = saved.get("between", 0)
    if between not in BETWEEN_CHOICES:
        raise ValueError("unknown number of poses in between")
    return AnimationSettings(
        size=optional("size", LARGEST_SIZE, SMALLEST_SIZE),
        grounded=bool(saved.get("grounded", True)),
        order=order,
        nudges=nudges,
        speed=optional("speed", FASTEST, 1),
        loops=None if loops is None else bool(loops),
        between=int(between),
    )


def _outline(saved: dict[str, Any]) -> OutlineSettings:
    try:
        (colour,) = parse_colours(saved.get("colour", "#000000"))
    except ProjectError as error:
        raise ValueError("bad colour") from error
    return OutlineSettings(_number(saved, "width", 0, MAX_WIDTH), colour)


def _frame(saved: dict[str, Any]) -> FrameSettings:
    defaults = FrameSettings()
    angle, guides = saved.get("angle"), saved.get("guides")
    if angle is not None:
        most = int(MAX_ANGLE)
        angle = float(_number(saved, "angle", 0.0, most, least=-most, whole=False))
    if guides is not None:
        left, top, right, bottom = (float(share) for share in guides)
        guides = (left, top, right, bottom)
        if not all(0 <= share <= 1 for share in guides):
            raise ValueError("guides are out of range")
    inset = saved.get("fill_inset")
    if inset is not None:
        across, down = (float(share) for share in inset)
        inset = (across, down)
        if not all(0 <= share <= 0.5 for share in inset):
            raise ValueError("fill inset is out of range")
    horizontal = saved.get("horizontal", defaults.horizontal)
    vertical = saved.get("vertical", defaults.vertical)
    centre = saved.get("centre", defaults.centre)
    if {horizontal, vertical} - set(SIDE_MODES) or centre not in CENTRES:
        raise ValueError("unknown frame setting")
    stretches = saved.get("stretches", defaults.stretches)
    if stretches not in DIRECTIONS:
        raise ValueError("unknown frame setting")
    colour = saved.get("centre_colour")
    if colour is not None:
        try:
            (colour,) = parse_colours(colour)
        except ProjectError as error:
            raise ValueError("bad colour") from error
    return FrameSettings(
        enabled=bool(saved.get("enabled", defaults.enabled)),
        angle=angle,
        guides=guides,
        horizontal=horizontal,
        vertical=vertical,
        clean=bool(saved.get("clean", defaults.clean)),
        centre=centre,
        centre_colour=colour,
        fill_inset=inset,
        stretches=stretches,
    )


def _tile(saved: dict[str, Any]) -> TileSettings:
    repeats, region = saved.get("repeats", BOTH), saved.get("region")
    if repeats not in DIRECTIONS:
        raise ValueError("unknown tile setting")
    if region is not None:
        left, top, right, bottom = (float(share) for share in region)
        region = (left, top, right, bottom)
        if not all(0 <= share <= 1 for share in region):
            raise ValueError("region is out of range")
    extra = tuple(saved.get("extra", ()))
    if not all(isinstance(name, str) and Path(name).name == name for name in extra):
        raise ValueError("extra pictures must be file names")
    return TileSettings(
        enabled=bool(saved.get("enabled", True)),
        repeats=repeats,
        join=_number(saved, "join", 50, 100),
        region=region,
        versions=_number(saved, "versions", 3, MAX_VERSIONS, least=1),
        extra=extra,
    )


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
        pixels=bool(saved.get("pixels", False)),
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
