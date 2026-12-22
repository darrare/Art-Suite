"""Assets made of several pictures, such as buttons, bars and characters.

To add an element, add it to ``KINDS`` and to the types in ``core.project``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import cv2
import numpy as np

from core.actions import ACTIONS
from core.export import suggest_name
from core.frame import Guides, stretch_frame
from core.resize import Fit, content_box

FRAME, FILL = "frame", "fill"


@dataclass(frozen=True)
class Kind:
    """An element's pictures, the most important first.

    ``matched`` pictures replace each other on screen, so they must have the same
    size, guides and settings. ``alike`` ones only share how they are finished. With
    ``own_parts`` the user can also name a part.
    """

    parts: tuple[str, ...]
    matched: bool
    alike: bool = False
    own_parts: bool = False


KINDS: dict[str, Kind] = {
    "button": Kind(("normal", "hover", "pressed", "disabled"), matched=True),
    "bar": Kind((FRAME, FILL), matched=False),
    "character": Kind(
        tuple(action.key for action in ACTIONS), False, alike=True, own_parts=True
    ),
}
_TYPE_WORDS = {
    "btn": "button",
    "button": "button",
    "bar": "bar",
    "healthbar": "bar",
    "manabar": "bar",
    "progressbar": "bar",
    "frame": "frame",
    "panel": "frame",
    "border": "frame",
    "character": "character",
}
_OTHER_TYPES = {"icon", "tile", "terrain", "sprite"}
_PART_WORDS = {
    "button": {
        "normal": "normal",
        "idle": "normal",
        "default": "normal",
        "hover": "hover",
        "hovered": "hover",
        "pressed": "pressed",
        "down": "pressed",
        "disabled": "disabled",
    },
    "bar": {
        "frame": FRAME,
        "border": FRAME,
        "empty": FRAME,
        "fill": FILL,
        "full": FILL,
        "progress": FILL,
    },
    "character": {
        "idle": "idle",
        "stand": "idle",
        "standing": "idle",
        "breathe": "idle",
        "breathing": "idle",
        "walk": "walk",
        "walking": "walk",
        "run": "run",
        "running": "run",
        "jump": "jump",
        "jumping": "jump",
        "attack": "attack",
        "attacking": "attack",
        "swing": "attack",
        "strike": "attack",
        "cast": "cast",
        "casting": "cast",
        "hurt": "hurt",
        "hit": "hurt",
        "die": "die",
        "dying": "die",
        "death": "die",
        "dead": "die",
    },
}


@dataclass(frozen=True)
class Identity:
    """What a picture is: its type, name, and part if its type has parts."""

    asset_type: str
    name: str
    part: str = ""


def is_matched(asset_type: str) -> bool:
    """Whether the type's pictures share their settings and are saved together."""
    return asset_type in KINDS and KINDS[asset_type].matched


def shares_settings(asset_type: str) -> bool:
    """Whether the type's pictures are all resized, bordered and coloured alike."""
    return asset_type in KINDS and (KINDS[asset_type].matched or KINDS[asset_type].alike)


def is_part(asset_type: str, part: str) -> bool:
    """Whether a type can have this part. Types without parts only have an empty one."""
    kind = KINDS.get(asset_type)
    if kind is None:
        return part == ""
    own = kind.own_parts and re.fullmatch(r"[a-z0-9]+(_[a-z0-9]+)*", part)
    return part in kind.parts or bool(own)


def in_order(asset_type: str, parts: list[str]) -> list[str]:
    """Parts in their usual order, followed by the user's own."""
    usual = KINDS[asset_type].parts
    known = [part for part in usual if part in parts]
    return known + sorted(part for part in parts if part not in usual)


def guess_identity(file_name: str, usual_type: str) -> Identity:
    """Read a file name such as ``btn_primary_hover.png`` or ``MageRun.png``.

    Names that say nothing get ``usual_type``.
    """
    name = suggest_name(file_name)
    words = name.split("_")
    found = [_TYPE_WORDS[word] for word in words if word in _TYPE_WORDS]
    # "bar_frame" is a bar, so the types made of parts come first.
    asset_type = next((kind for kind in found if kind in KINDS), None)
    acts = len(words) > 1 and _part_word("character", words[-1]) is not None
    if acts and not found and not _OTHER_TYPES & set(words):
        asset_type = "character"
    asset_type = asset_type or (found[0] if found else usual_type)
    return as_type(asset_type, name)


def _part_word(asset_type: str, word: str) -> str | None:
    """The part that a word means. An action may be numbered, such as ``walk16``."""
    if asset_type == "character":
        word = word.rstrip("0123456789")
    return _PART_WORDS[asset_type].get(word)


def as_type(asset_type: str, name: str) -> Identity:
    """Split a name into the name and part that suit a type."""
    if asset_type not in KINDS:
        return Identity(asset_type, name)
    words = name.split("_")
    part = KINDS[asset_type].parts[0]
    if len(words) > 1 and (found := _part_word(asset_type, words[-1])) is not None:
        part = found
        words.pop()
    if len(words) > 1:
        words = [w for w in words if w not in ("btn", asset_type)] or words
    return Identity(asset_type, "_".join(words), part)


# --- Matching pictures that replace each other ---


def match_parts(cuts: list[np.ndarray], index: int) -> Fit | None:
    """Which area of picture ``index`` to use so that all end up lined up.

    The first picture is the one the others follow. None if one is empty.
    """
    boxes = [content_box(cut) for cut in cuts]
    if None in boxes:
        return None
    edges = np.array(boxes)
    sizes = np.stack([edges[:, 2] - edges[:, 0], edges[:, 3] - edges[:, 1]], axis=1)
    same_canvas = len({cut.shape for cut in cuts}) == 1
    longest = max(cuts[0].shape[:2])
    in_place = np.ptp(edges, axis=0).max() <= max(2, longest * 0.004)
    alike = (np.abs(sizes - sizes[0]) <= sizes[0] * 0.08).all()
    if same_canvas and (in_place or not alike):
        # Drawn in place, or one has a glow around it: use the same area of each.
        left, top = edges[:, :2].min(axis=0)
        right, bottom = edges[:, 2:].max(axis=0)
        box = (int(left), int(top), int(right), int(bottom))
        return Fit(box, (box[2] - box[0], box[3] - box[1]))
    # Drawn separately and a little off: line up their outer edges instead.
    return Fit(boxes[index], (int(sizes[0][0]), int(sizes[0][1])))


# --- Bars ---


def find_opening(rgba: np.ndarray) -> Guides | None:
    """How far a bar's fill sits from each edge of its frame, or None.

    The opening is the largest empty area enclosed by the frame. The fill reaches
    slightly under the frame, so that no gap shows.
    """
    height, width = rgba.shape[:2]
    empty = (rgba[..., 3] < 128).astype(np.uint8)
    count, areas, stats, _ = cv2.connectedComponentsWithStats(empty, connectivity=4)
    rim = set(np.concatenate([areas[0], areas[-1], areas[:, 0], areas[:, -1]]).tolist())
    inside = [i for i in range(1, count) if i not in rim]
    if not inside:
        return None
    best = max(inside, key=lambda i: stats[i, cv2.CC_STAT_AREA])
    left, top, wide, tall, area = (int(value) for value in stats[best])
    if area < width * height * 0.05:
        return None  # a gap in an ornament, not the opening
    return (
        max(left - 1, 0),
        max(top - 1, 0),
        max(width - left - wide - 1, 0),
        max(height - top - tall - 1, 0),
    )


def default_opening(rgba: np.ndarray) -> Guides:
    """A starting guess for a frame whose middle is painted."""
    inset = round(min(rgba.shape[:2]) * 0.2)
    return inset, inset, inset, inset


def draw_bar(
    frame: np.ndarray, fill: np.ndarray, opening: Guides, value: float
) -> np.ndarray:
    """Put a fill of the opening's size with a frame, ``value`` (0-1) full."""
    height, width = frame.shape[:2]
    left, top, right, bottom = opening
    if left + right >= width or top + bottom >= height:
        return frame  # too small for the fill to show
    layer = np.zeros_like(frame)
    shown = round((width - left - right) * min(max(value, 0), 1))
    layer[top : height - bottom, left : left + shown] = fill[:, :shown]
    middle = frame[top : height - bottom, left : width - right, 3]
    painted = middle.size > 0 and float(np.median(middle)) >= 128
    return _over(layer, frame) if painted else _over(frame, layer)


def bar_fill(
    fill: np.ndarray | None,
    guides: Guides | None,
    opening: Guides,
    size: tuple[int, int],
    smooth: bool = True,
) -> np.ndarray:
    """A fill stretched to the opening of a frame drawn at ``size``.

    Without a fill picture it is plain red.
    """
    room = (
        max(size[0] - opening[0] - opening[2], 1),
        max(size[1] - opening[1] - opening[3], 1),
    )
    if fill is None:
        plain = np.zeros((room[1], room[0], 4), np.uint8)
        plain[:] = (190, 40, 40, 255)
        return plain
    drawn = stretch_frame(
        fill, guides or (0, 0, 0, 0), "stretch", "stretch", room, True, smooth
    )
    return drawn[: room[1], : room[0]]


def _over(top: np.ndarray, below: np.ndarray) -> np.ndarray:
    upper = top[..., 3:].astype(np.float32) / 255
    lower = below[..., 3:].astype(np.float32) / 255 * (1 - upper)
    alpha = upper + lower
    colour = (top[..., :3] * upper + below[..., :3] * lower) / np.maximum(alpha, 1e-6)
    result = np.empty_like(top)
    result[..., :3] = np.rint(colour)
    result[..., 3:] = np.rint(alpha * 255)
    return result

