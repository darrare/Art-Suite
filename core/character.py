"""Turning sheets of poses into a character that keeps its size and its place.

All of a character's sheets are finished together, because they share one size, one
canvas and one palette. That is what keeps it from jumping between two actions.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from weakref import WeakKeyDictionary, ref

import cv2
import numpy as np

from core.actions import find_action
from core.between import between
from core.outline import OutlineSettings
from core.resize import (
    VISIBLE_ALPHA,
    OutputSpec,
    ResizeSettings,
    draw_part,
    is_pixel_art,
    polish_set,
)
from core.terrain import Stopped

SMALLEST_SIZE, LARGEST_SIZE = 25, 400  # percent; 16 poses on a sheet are drawn small
FASTEST = 60  # poses per second
MOST_POSES = 64  # that one action can play
MOST_ROWS, MOST_COLUMNS = 6, 10
FARTHEST = 1.0  # that a pose can be moved by hand, in heights of the character
BETWEEN_CHOICES = (0, 1, 3)  # calculated poses between two of Gemini's
WIDEST = 4096  # pixels of a saved picture, which every graphics card can show

GROUND_REACH = 0.05  # feet this close to the ground, in heights, stand on it
SAME_PIECE = 0.7  # of a shape inside one cell means that all of it belongs there
HEAD = 0.32  # of the character's height, from the top
SAME_HEAD = 0.12  # match score; turned heads get 0.14 or more, other ones over 0.3
LEGS = 0.2  # of the character's height, from the ground
SAME_FEET = 0.1  # match score; planted feet get under 0.09, other steps over 0.11
SAME_STANCE = 0.02  # heights; a slime's underside looks like feet, but gets wider
LONGEST_SLIP = 0.06  # heights; feet that moved farther took a step
AGREE = 0.07  # how much the sizes found in the poses of one sheet may differ
SAME_SIZE = 0.04  # sheets that differ less than this were drawn at the same size


@dataclass(frozen=True)
class AnimationSettings:
    """How one sheet of poses becomes an action.

    Attributes:
        size: percent of the size it was drawn at, or None to match the character's
            other sheets.
        grounded: put the feet of every pose at the same height, and hold them still
            while they are planted.
        order: the cells to play, counted from 1, or None for all of them.
        nudges: cell, distance to the right and distance up, for poses that were
            moved by hand. Distances are in heights of the character.
        speed: poses per second, or None for the action's usual speed.
        loops: whether it plays over and over, or None for what the action does.
        between: how many poses to calculate between each two. The action takes as
            long as before.
    """

    size: int | None = None
    grounded: bool = True
    order: tuple[int, ...] | None = None
    nudges: tuple[tuple[int, float, float], ...] = ()
    speed: int | None = None
    loops: bool | None = None
    between: int = 0

    def nudge(self, number: int) -> tuple[float, float]:
        """How far a cell's pose was moved to the right and up."""
        return next(((x, y) for n, x, y in self.nudges if n == number), (0.0, 0.0))

    def nudged(self, number: int, right: float, up: float) -> tuple:
        """The nudges to use after moving one pose."""
        others = [nudge for nudge in self.nudges if nudge[0] != number]
        if right or up:
            others.append((number, right, up))
        return tuple(sorted(others))


@dataclass(frozen=True, eq=False)
class Pose:
    """One pose cut out of a sheet, in the sheet's own pixels.

    Attributes:
        number: its cell, counted from 1.
        pixels: only the pose, without empty space around it.
        left: from the middle of its cell to its left edge.
        top: from the top of its cell to its top edge.
        middle: from the middle of its cell to the middle of what is visible.
        foot: from the top of its cell to its lowest solid pixel.
        height: of its solid pixels.
        is_cut: part of it is probably missing.
    """

    number: int
    pixels: np.ndarray
    left: float
    top: float
    middle: float
    foot: float
    height: int
    is_cut: bool


@dataclass(frozen=True, eq=False)
class PoseSheet:
    """The poses that were found on a sheet. Empty cells have none."""

    rows: int
    columns: int
    row_height: float
    poses: tuple[Pose, ...]

    def pose(self, number: int) -> Pose:
        """The pose of one cell."""
        return next(pose for pose in self.poses if pose.number == number)


@dataclass(frozen=True, eq=False)
class ActionSheet:
    """One action of a character, before it is finished."""

    action: str
    sheet: PoseSheet
    settings: AnimationSettings


# A cell, or the cells on both sides of a calculated pose and its number between them.
Frame = int | tuple[int, int, int]


@dataclass(frozen=True, eq=False)
class Animation:
    """One finished action.

    Attributes:
        action: such as ``walk``.
        sheet: the poses it was made from.
        frames: the finished poses in use, by cell, and the calculated ones.
        order: the cells in the order they are played.
        speed: cells per second, not counting calculated poses.
        loops: whether it plays over and over.
        size: percent of the size it was drawn at.
        compared: whether its size could be compared with the other sheets.
        between: how many poses were calculated between each two.
        played: every frame in the order it is played. Each cell of ``order`` has
            ``between + 1`` of them, starting with its own.
    """

    action: str
    sheet: PoseSheet
    frames: dict[Frame, np.ndarray]
    order: tuple[int, ...]
    speed: int
    loops: bool
    size: int
    compared: bool
    between: int
    played: tuple[Frame, ...]

    @property
    def frame_rate(self) -> int:
        """Frames per second, with the calculated ones."""
        return self.speed * (self.between + 1)


@dataclass(frozen=True, eq=False)
class Character:
    """Every action of a character, on canvases of one size.

    Attributes:
        size: width and height of every pose. The character's middle is in the middle,
            so mirroring a pose doesn't move it.
        feet: the point of a pose that belongs on the ground.
        height: how tall the character is when it stands.
        animations: its actions, in their usual order.
    """

    size: tuple[int, int]
    feet: tuple[int, int]
    height: int
    animations: tuple[Animation, ...]

    def animation(self, action: str) -> Animation | None:
        """One action, or None if the character doesn't have it."""
        return next((a for a in self.animations if a.action == action), None)


# --- Finding the poses ---


def find_pose_grid(cut: np.ndarray) -> tuple[int, int] | None:
    """Rows and columns of a sheet whose background is clear, or None if unsure.

    Looks for the arrangement that has one large shape near the middle of each cell.
    A sword that pokes into the next cell doesn't matter.
    """
    height, width = cut.shape[:2]
    _, _, stats, _ = cv2.connectedComponentsWithStats(_seen(cut))
    areas = stats[1:, cv2.CC_STAT_AREA]
    if not len(areas) or areas.max() < cut[..., 0].size * 0.002:
        return None
    large = stats[1:][areas >= areas.max() * 0.3]
    middle_x = (large[:, 0] + large[:, 2] / 2) / width
    middle_y = (large[:, 1] + large[:, 3] / 2) / height
    best, found = 0.35, None
    for rows in range(1, MOST_ROWS + 1):
        for columns in range(1, MOST_COLUMNS + 1):
            empty = rows * columns - len(large)
            if not 0 <= empty < columns:
                continue
            x, y = middle_x * columns, middle_y * rows
            cells = {(int(b), int(a)) for a, b in zip(x, y, strict=True)}
            if len(cells) < len(large):
                continue
            off = np.hypot(x % 1 - 0.5, y % 1 - 0.5).mean() + empty * 0.1
            if off < best - 1e-9:
                best, found = off, (rows, columns)
    return found


def find_poses(cut: np.ndarray, rows: int, columns: int) -> PoseSheet:
    """Cut the poses out of a sheet whose background is clear.

    Every shape belongs to the cell that holds most of it, so a sword that crosses
    the line stays whole and a dropped one stays with its owner. Poses that touch
    each other are cut along the line.
    """
    height, width = cut.shape[:2]
    across = np.minimum(np.arange(width) * columns // width, columns - 1)
    down = np.minimum(np.arange(height) * rows // height, rows - 1)
    cells = down[:, None] * columns + across
    count, shapes = cv2.connectedComponents(_seen(cut))
    total = rows * columns
    shares = np.bincount((shapes * total + cells).ravel(), minlength=count * total)
    shares = shares.reshape(count, total)
    areas = shares.sum(axis=1)
    together = shares.max(axis=1) >= areas * SAME_PIECE
    owner = np.where(together[shapes], shares.argmax(axis=1)[shapes], cells)
    # Single stray pixels are leftovers.
    counts = areas >= max(height * width / total * 0.0001, 4)
    counts[0] = False
    owner[~counts[shapes]] = -1
    split = np.zeros((height, width), bool)
    split[~together[shapes] & counts[shapes]] = True

    poses = []
    for index in range(total):
        mine = owner == index
        if mine.sum() < height * width / total * 0.002:
            continue
        xs, ys = np.flatnonzero(mine.any(axis=0)), np.flatnonzero(mine.any(axis=1))
        left, right, top, bottom = xs[0], xs[-1] + 1, ys[0], ys[-1] + 1
        inside = mine[top:bottom, left:right]
        pixels = cut[top:bottom, left:right].copy()
        pixels[~inside] = 0
        cell_x = (index % columns + 0.5) * width / columns
        cell_y = (index // columns) * height / rows
        weight = pixels[..., 3].sum(axis=0, dtype=np.float64)
        middle = (weight * (np.arange(len(weight)) + 0.5)).sum() / weight.sum()
        solid = np.flatnonzero((pixels[..., 3] >= 128).any(axis=1))
        if not len(solid):
            continue  # only a faint haze
        at_edge = left == 0 or top == 0 or right == width or bottom == height
        poses.append(
            Pose(
                number=index + 1,
                pixels=pixels,
                left=float(left - cell_x),
                top=float(top - cell_y),
                middle=float(left + middle - cell_x),
                foot=float(top + solid[-1] + 1 - cell_y),
                height=int(solid[-1] - solid[0] + 1),
                is_cut=bool(at_edge or split[top:bottom, left:right][inside].any()),
            )
        )
    return PoseSheet(rows, columns, height / rows, tuple(poses))


def _seen(cut: np.ndarray) -> np.ndarray:
    return (cut[..., 3] >= VISIBLE_ALPHA).astype(np.uint8)


# --- One size, and one place to stand ---


def begins_standing(action: str) -> bool:
    """Whether the first pose of an action shows the character standing."""
    known = find_action(action)
    return known is None or not known.loops or known.key == "idle"


def _standing_height(sheet: ActionSheet) -> float:
    if begins_standing(sheet.action):
        return sheet.sheet.poses[0].height
    return float(np.median([pose.height for pose in sheet.sheet.poses]))


_slips: WeakKeyDictionary[PoseSheet, dict[int, float]] = WeakKeyDictionary()


def _slip_of(sheet: ActionSheet) -> dict[int, float]:
    """How far to move each pose to the right, so that planted feet don't slide.

    Gemini draws the same stance a little to the left or right. A pose is lined up
    with the first one, or else the one before it, if it stands in the same way.
    """
    poses = sheet.sheet.poses
    if not sheet.settings.grounded:
        return dict.fromkeys((pose.number for pose in poses), 0.0)
    if sheet.sheet not in _slips:
        found = {poses[0].number: 0.0}
        for before, pose in zip(poses, poses[1:], strict=False):
            found[pose.number] = 0.0
            for other in (poses[0], before):
                slid = _slid(other, pose)
                if slid is not None:
                    found[pose.number] = found[other.number] - slid
                    break
        _slips[sheet.sheet] = found
    return _slips[sheet.sheet]


def _slid(first: Pose, other: Pose) -> float | None:
    """How far planted feet moved to the right, or None if they stand differently."""
    reach = math.ceil(first.height * LONGEST_SLIP)

    def legs(pose: Pose) -> tuple[np.ndarray, np.ndarray]:
        lowest = round(pose.foot - pose.top)
        part = pose.pixels[max(lowest - round(first.height * LEGS), 0) : lowest]
        return part, np.flatnonzero((part[..., 3] >= 128).any(axis=0))

    (feet, seen), (_, seen_there) = legs(first), legs(other)
    if not len(seen) or not len(seen_there) or feet.shape[0] < 4:
        return None
    if abs(np.ptp(seen) - np.ptp(seen_there)) > first.height * SAME_STANCE:
        return None
    feet = feet[:, seen[0] : seen[-1] + 1]
    # Look around the place where these feet would be if they hadn't moved. The spare
    # room on every side keeps that inside the picture.
    spare = max(first.pixels.shape[:2]) + reach + 2
    room = np.pad(other.pixels, ((spare, spare), (spare, spare), (0, 0)))
    start = round(first.left + seen[0] - other.left)
    top = max(round(other.foot - other.top) - feet.shape[0] - 2, -spare) + spare
    left = max(start - reach, -spare) + spare
    area = room[
        top : top + feet.shape[0] + 4, left : left + feet.shape[1] + 2 * reach
    ]
    if area.shape[0] < feet.shape[0] or area.shape[1] < feet.shape[1]:
        return None  # nowhere near each other
    scores = cv2.matchTemplate(
        _with_alpha(area), _with_alpha(feet), cv2.TM_SQDIFF_NORMED
    )
    best, _, (x, _), _ = cv2.minMaxLoc(scores)
    if best > SAME_FEET:
        return None
    return float(other.left + left - spare + x - first.left - seen[0])


def _anchor(sheet: ActionSheet) -> float:
    """Where the character's middle is, from the middle of a cell.

    Within a sheet the cells keep the poses in place. Between sheets they don't, as
    Gemini may draw a whole sheet off to one side.
    """
    if begins_standing(sheet.action):
        return sheet.sheet.poses[0].middle
    slips = _slip_of(sheet)
    return float(np.mean([p.middle + slips[p.number] for p in sheet.sheet.poses]))


def _grounds(sheet: ActionSheet, height: float) -> dict[int, float]:
    """The height in its cell at which the ground is, for each pose.

    That is under its own feet, unless it is clearly in the air or holds something
    that hangs below them. Such a pose stays where it was drawn in its row.
    """
    poses, reach = sheet.sheet.poses, height * GROUND_REACH
    feet = [pose.foot for pose in poses]
    # A long hop has most of its poses in the air, so the middle one won't do.
    usual = feet[0] if begins_standing(sheet.action) else float(np.percentile(feet, 75))
    grounds = {}
    for row in range(sheet.sheet.rows):
        mine = [p for p in poses if (p.number - 1) // sheet.sheet.columns == row]
        near = [pose.foot for pose in mine if abs(pose.foot - usual) <= reach]
        line = float(np.median(near)) if near else usual
        for pose in mine:
            stands = sheet.settings.grounded and abs(pose.foot - line) <= reach
            grounds[pose.number] = pose.foot if stands else line
    return grounds


def compare_sizes(first: PoseSheet, other: PoseSheet) -> float | None:
    """How many times larger the character is on another sheet, or None if unsure.

    The head is compared, because it hardly changes from pose to pose. The height
    does, when the character leans forward or lifts its sword. A creature without a
    real head, such as a slime that squashes, seems to have another size in every pose.
    Then its area is compared, which stays the same when it gets lower and wider.
    """
    lead = first.poses[0]
    head = lead.pixels[: max(round(lead.height * HEAD), 1)]
    seen = np.flatnonzero((head[..., 3] >= 128).any(axis=0))
    if not len(seen):
        return None
    head = _with_alpha(head[:, seen[0] : seen[-1] + 1])
    shrink = min(48 / head.shape[0], 1)
    head = cv2.resize(head, None, fx=shrink, fy=shrink, interpolation=cv2.INTER_AREA)
    usual = other.row_height / first.row_height
    poses = [_with_alpha(np.pad(p.pixels, ((8, 8), (8, 8), (0, 0)))) for p in other.poses]

    def score(pose: np.ndarray, times: float) -> float:
        scale = shrink / times
        small = cv2.resize(pose, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
        if small.shape[0] < head.shape[0] or small.shape[1] < head.shape[1]:
            return 1.0
        return float(cv2.matchTemplate(small, head, cv2.TM_SQDIFF_NORMED).min())

    tried = usual * np.arange(0.7, 1.46, 0.03)
    found = [min((score(pose, times), times) for times in tried) for pose in poses]
    sizes = [times for match, times in found if match <= SAME_HEAD]
    if not sizes:
        return None
    if max(sizes) - min(sizes) > AGREE * usual:
        return _middle_area(other) / _middle_area(first)
    _, rough, best = min((*match, i) for i, match in enumerate(found))
    if rough in (tried[0], tried[-1]):
        return None  # it might fit even better farther away
    near = rough * np.arange(0.97, 1.035, 0.01)
    return float(min(near, key=lambda times: score(poses[best], times)))


def _middle_area(sheet: PoseSheet) -> float:
    """The side of a square as large as the character is in its middle pose."""
    areas = [np.count_nonzero(pose.pixels[..., 3] >= 128) for pose in sheet.poses]
    return float(np.sqrt(np.median(areas)))


def _with_alpha(rgba: np.ndarray) -> np.ndarray:
    """Colours multiplied by alpha, since see-through pixels hide other colours."""
    pixels = rgba.astype(np.float32)
    pixels[..., :3] *= pixels[..., 3:] / 255
    return pixels


def _own_sizes(sheets: Sequence[ActionSheet], lead: ActionSheet) -> list[tuple[int, bool]]:
    """The size to use for each sheet in percent, and whether it was compared."""
    with ThreadPoolExecutor() as pool:  # the comparisons are slow
        compared = pool.map(
            lambda sheet: 1.0 if sheet is lead else _compared(lead.sheet, sheet.sheet),
            sheets,
        )
    sizes = []
    for sheet, times in zip(sheets, compared, strict=True):
        if times is None:  # assume that Gemini filled the rows alike
            size = 100 * lead.sheet.row_height / sheet.sheet.row_height
        else:
            size = 100 if abs(times - 1) <= SAME_SIZE else 100 / times
        size = min(max(round(size), SMALLEST_SIZE), LARGEST_SIZE)
        sizes.append((sheet.settings.size or size, times is not None))
    return sizes


_comparisons: WeakKeyDictionary[PoseSheet, tuple[ref, float | None]] = (
    WeakKeyDictionary()
)


def _compared(first: PoseSheet, other: PoseSheet) -> float | None:
    """``compare_sizes``, remembered for as long as the same sheets are in use."""
    known = _comparisons.get(other)
    if known is None or known[0]() is not first:
        known = _comparisons[other] = (ref(first), compare_sizes(first, other))
    return known[1]


# --- Making the character ---


def make_character(
    sheets: Sequence[ActionSheet],
    resize: ResizeSettings,
    spec: OutputSpec,
    outline: OutlineSettings = OutlineSettings(),
    stop: Callable[[], bool] = lambda: False,
    recolour: Callable[[np.ndarray], np.ndarray] = lambda pixels: pixels,
) -> Character | None:
    """Finish every action of a character together. None if no poses were found.

    ``recolour`` changes the colours of one pose. ``stop`` is asked now and then whether to give up, which raises ``Stopped``.
    """
    sheets = [sheet for sheet in sheets if sheet.sheet.poses]
    if not sheets:
        return None
    lead = next((s for s in sheets if begins_standing(s.action)), sheets[0])
    drawn = _standing_height(lead)
    height = round(drawn)
    if resize.enabled:
        height = (resize.size or spec.size)[1]
    border = outline.width
    scale = max(height - 2 * border, 1) / drawn  # the border is part of the height

    # Where each pose goes, in pixels from the character's feet.
    sizes = _own_sizes(sheets, lead)
    orders = [_played(sheet) for sheet in sheets]
    places: list[dict[int, tuple[float, float, float]]] = []
    for sheet, (size, _), order in zip(sheets, sizes, orders, strict=True):
        times = scale * size / 100
        anchor, grounds = _anchor(sheet), _grounds(sheet, drawn * 100 / size)
        slips = _slip_of(sheet)
        found = {}
        for number in sorted(set(order)):
            pose = sheet.sheet.pose(number)
            right, up = sheet.settings.nudge(number)
            x = (pose.left + slips[number] - anchor) * times + right * height
            y = (pose.top - grounds[number]) * times - up * height - border
            found[number] = (x, y, times)
        places.append(found)

    reach, above, below = 1, 1, 0
    for sheet, found in zip(sheets, places, strict=True):
        for number, (x, y, times) in found.items():
            tall, wide = sheet.sheet.pose(number).pixels.shape[:2]
            reach = max(reach, -x, x + wide * times)
            above, below = max(above, -y), max(below, y + tall * times)
    # Room for the border, and an empty pixel so that neighbours can't show through.
    half = math.ceil(reach - 1e-6) + border + 1
    above = math.ceil(above - 1e-6) + border + 1
    below = max(math.ceil(below + border - 1e-6), 0) + 1
    size = (2 * half, above + below)

    hard = is_pixel_art(resize, spec) and spec.pixel_art
    drawings: list[np.ndarray] = []
    owners: list[tuple[int, Frame]] = []
    counts, played = [], []
    for index, (sheet, found) in enumerate(zip(sheets, places, strict=True)):
        for number, (x, y, times) in found.items():
            if stop():
                raise Stopped
            pixels = recolour(sheet.sheet.pose(number).pixels)
            corner = (-(half + x) / times, -(above + y) / times)
            drawings.append(draw_part(pixels, corner, times, size, hard))
            owners.append((index, number))
        # Pixel art can't move by less than a pixel, or have edges that fade.
        count = 0 if hard else sheet.settings.between
        loops = usual_playing(sheet.action, sheet.settings, 0)[1]
        counts.append(count)
        played.append(_in_full(orders[index], loops, count))
        keys = {n: d for (i, n), d in zip(owners, drawings, strict=True) if i == index}
        for start, end in _pairs(played[-1]):
            if stop():
                raise Stopped
            for step, made in enumerate(between(keys[start], keys[end], count), 1):
                drawings.append(made)
                owners.append((index, (start, end, step)))
    finished = polish_set(drawings, resize, spec, outline)
    frames: list[dict[Frame, np.ndarray]] = [{} for _ in sheets]
    for (index, number), picture in zip(owners, finished, strict=True):
        # Shrinking leaves a faint haze around a shape, also in this empty rim.
        picture[[0, -1]] = 0
        picture[:, [0, -1]] = 0
        frames[index][number] = picture

    animations = []
    for index, sheet in enumerate(sheets):
        speed, loops = usual_playing(
            sheet.action, sheet.settings, len(sheet.sheet.poses)
        )
        animations.append(
            Animation(
                sheet.action,
                sheet.sheet,
                frames[index],
                orders[index],
                speed,
                loops,
                *sizes[index],
                counts[index],
                played[index],
            )
        )
    return Character(size, (half, above), height, tuple(animations))


def usual_playing(
    action: str, settings: AnimationSettings, poses: int
) -> tuple[int, bool]:
    """Poses per second, and whether it plays over and over.

    A sheet with more poses than usual plays faster, so it takes as long.
    """
    known = find_action(action)
    speed, loops = (known.speed, known.loops) if known else (10, False)
    usual = len(known.poses) if known else 6
    speed = min(round(speed * max(poses / usual, 1)), FASTEST)
    return settings.speed or speed, loops if settings.loops is None else settings.loops


def _played(sheet: ActionSheet) -> tuple[int, ...]:
    """The cells to play. Ones that turned out to be empty are skipped."""
    there = [pose.number for pose in sheet.sheet.poses]
    chosen = sheet.settings.order or ()
    return tuple(number for number in chosen if number in there) or tuple(there)


def _in_full(order: tuple[int, ...], loops: bool, count: int) -> tuple[Frame, ...]:
    """Every frame of an action, with ``count`` calculated ones between two cells."""
    frames: list[Frame] = []
    for place, number in enumerate(order):
        following = order[(place + 1) % len(order)]
        if following == number or (place == len(order) - 1 and not loops):
            frames += [number] * (count + 1)  # rests on it for as long
        else:
            frames += [number, *((number, following, i + 1) for i in range(count))]
    return tuple(frames)


def _pairs(frames: tuple[Frame, ...]) -> list[tuple[int, int]]:
    """The cells that need calculated frames between them."""
    return list(dict.fromkeys(f[:2] for f in frames if isinstance(f, tuple)))


def pose_pictures(animation: Animation) -> dict[int, np.ndarray]:
    """A picture of every pose of a sheet, all of one size and with one ground line.

    Poses in use look as they do in the game. Ones that were left out aren't finished,
    so those are only brought to about the right size and place.
    """
    used = {n: animation.frames[n] for n in animation.order if n in animation.frames}
    if not used:
        return {pose.number: pose.pixels for pose in animation.sheet.poses}
    seen = np.any([frame[..., 3] > 0 for frame in used.values()], axis=0)
    rows, columns = np.flatnonzero(seen.any(axis=1)), np.flatnonzero(seen.any(axis=0))
    if not len(rows):
        return used
    area = slice(rows[0], rows[-1] + 1), slice(columns[0], columns[-1] + 1)
    pictures = {number: frame[area] for number, frame in used.items()}
    height, width = seen[area].shape
    number, frame = next(iter(used.items()))
    tall = np.count_nonzero((frame[..., 3] >= 128).any(axis=1))
    times = tall / max(animation.sheet.pose(number).height, 1)
    for pose in animation.sheet.poses:
        if pose.number in pictures:
            continue
        own_height, own_width = pose.pixels.shape[:2]
        scale = min(times, width / own_width, height / own_height)
        corner = (own_width / 2 - width / 2 / scale, own_height - height / scale)
        pictures[pose.number] = draw_part(
            pose.pixels, corner, scale, (width, height), False
        )
    return pictures


def strip_layout(animation: Animation) -> tuple[list[Frame], int]:
    """The poses of a film strip in order, and how many fit side by side."""
    numbers = list(dict.fromkeys(animation.played))
    width = animation.frames[numbers[0]].shape[1]
    return numbers, min(len(numbers), max(WIDEST // width, 1))


def standing_size(character: Character) -> tuple[int, int]:
    """How wide and tall the character itself is in its first pose."""
    first = character.animations[0]
    solid = first.frames[first.order[0]][..., 3] >= 128
    rows, columns = np.flatnonzero(solid.any(axis=1)), np.flatnonzero(solid.any(axis=0))
    if not len(rows):
        return character.size
    return int(columns[-1] - columns[0] + 1), int(rows[-1] - rows[0] + 1)


def film_strip(animation: Animation) -> np.ndarray:
    """All poses in use side by side, as one picture. Repeated ones appear once."""
    numbers, columns = strip_layout(animation)
    height, width = animation.frames[numbers[0]].shape[:2]
    rows = -(-len(numbers) // columns)
    strip = np.zeros((rows * height, columns * width, 4), np.uint8)
    for index, number in enumerate(numbers):
        top, left = index // columns * height, index % columns * width
        strip[top : top + height, left : left + width] = animation.frames[number]
    return strip
