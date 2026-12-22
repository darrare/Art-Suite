"""Straightening frames and preparing them to stretch (9-slice and 3-slice).

A 9-slice frame is cut by four guides into corners, sides and a middle. The game
never resizes the corners. It stretches or repeats the sides and the middle.

A 3-slice frame only grows in one direction, so it has two ends and a middle. To
Godot it is a 9-slice whose other two margins are 0.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import cv2
import numpy as np
from scipy.spatial.distance import cdist

from core.background import hex_to_rgb

STRETCH, TILE, TILE_FIT = "stretch", "tile", "tile_fit"  # names used by the manifest
SIDE_MODES = (STRETCH, TILE, TILE_FIT)
KEEP, PLAIN, CLEAR = "keep", "plain", "clear"
CENTRES = (KEEP, PLAIN, CLEAR)
FRAME_LAYOUT, BUTTON_LAYOUT, FILL_LAYOUT = "frame", "button", "fill"
BOTH, WIDE, TALL = "both", "wide", "tall"  # the ways a frame may grow
DIRECTIONS = (BOTH, WIDE, TALL)
MAX_ANGLE = 10.0
Guides = tuple[int, int, int, int]  # left, top, right, bottom margins in pixels


@dataclass(frozen=True)
class FrameSettings:
    """How a frame stretches. Only used for assets of the frame type.

    Attributes:
        enabled: whether the game may stretch it at all.
        angle: degrees to turn it clockwise, or None to straighten it
            automatically.
        guides: left, top, right and bottom margins as fractions of the finished
            asset, so they survive a change of size. None places them
            automatically.
        horizontal: what happens to the top and bottom sides and the middle as the
            frame gets wider: ``stretch``, ``tile`` or ``tile_fit``.
        vertical: the same for the left and right sides as it gets taller.
        clean: make the sides stretch or repeat without smears or seams.
        centre: ``keep`` the middle, make it one ``plain`` colour, or ``clear`` it.
        centre_colour: the plain colour as ``#RRGGBB``, or None to match the frame.
        stretches: ``both`` ways (9-slice), or only ``wide`` or ``tall`` (3-slice).
        fill_inset: frames of bars only. How far in the fill starts from the sides
            and from the top and bottom, as fractions. None measures it.
    """

    enabled: bool = True
    angle: float | None = None
    guides: tuple[float, float, float, float] | None = None
    horizontal: str = STRETCH
    vertical: str = STRETCH
    clean: bool = True
    centre: str = KEEP
    centre_colour: str | None = None
    fill_inset: tuple[float, float] | None = None
    stretches: str = BOTH


def for_another(settings: FrameSettings) -> FrameSettings:
    """The settings worth reusing on a different frame."""
    return replace(settings, angle=None, guides=None, fill_inset=None)


def as_used(settings: FrameSettings) -> FrameSettings:
    """The settings without those that a 3-slice frame ignores.

    Its middle runs from edge to edge, so it can't be cleared or filled on its own.
    """
    if settings.stretches == WIDE:
        return replace(settings, vertical=STRETCH, centre=KEEP)
    if settings.stretches == TALL:
        return replace(settings, horizontal=STRETCH, centre=KEEP)
    return settings


def _only_ends(guides: Guides, stretches: str) -> Guides:
    """Drop the guides that a 3-slice frame doesn't have."""
    left, top, right, bottom = guides
    if stretches == WIDE:
        return left, 0, right, 0
    if stretches == TALL:
        return 0, top, 0, bottom
    return guides


def guides_to_fractions(
    guides: Guides, width: int, height: int
) -> tuple[float, float, float, float]:
    """Turn margins in pixels into the form kept in ``FrameSettings``."""
    left, top, right, bottom = guides
    return left / width, top / height, right / width, bottom / height


def clamp_guides(guides: Guides, width: int, height: int) -> Guides:
    """Keep guides inside the image, with at least one pixel between them."""
    left = min(max(guides[0], 0), width - 1)
    top = min(max(guides[1], 0), height - 1)
    right = min(max(guides[2], 0), width - 1 - left)
    bottom = min(max(guides[3], 0), height - 1 - top)
    return left, top, right, bottom


# --- Straightening ---


def guess_angle(rgba: np.ndarray) -> float:
    """Degrees to turn a cut-out frame clockwise so that its sides are level.

    Judged from the four outer edges. Returns 0 if they don't agree, which means
    the image isn't a simple frame.
    """
    solid = rgba[..., 3] >= 128
    rows, columns = np.flatnonzero(solid.any(1)), np.flatnonzero(solid.any(0))
    if len(rows) < 32 or len(columns) < 32:
        return 0.0
    solid = solid[rows[0] : rows[-1] + 1, columns[0] : columns[-1] + 1]
    slopes = [
        _edge_slope(solid),
        _edge_slope(solid[::-1]),
        _edge_slope(solid.T),
        _edge_slope(solid.T[::-1]),
    ]
    # Leaning clockwise, the top slopes down to the right and the left side
    # slopes left going down. The flipped views reverse their signs.
    leans = np.degrees(np.arctan([slopes[0], -slopes[1], -slopes[2], slopes[3]]))
    lean = float(np.median(leans))
    if np.sort(np.abs(leans - lean))[2] > 1.0:  # three of the four must agree
        return 0.0
    if not 0.2 <= abs(lean) <= MAX_ANGLE:
        return 0.0  # too little to see, or not a crooked frame at all
    return round(-lean, 2)


def _edge_slope(solid: np.ndarray) -> float:
    """Slope of the first solid pixel in each column, ignoring the corners."""
    width = solid.shape[1]
    xs = np.arange(round(width * 0.2), round(width * 0.8))
    xs = xs[solid[:, xs].any(axis=0)]
    if len(xs) < 8:
        return 0.0
    ys = solid[:, xs].argmax(axis=0).astype(float)
    use = np.ones(len(xs), bool)
    slope = 0.0
    for _ in range(4):  # drop nicks and ornaments, then fit again
        slope, start = np.polyfit(xs[use], ys[use], 1)
        gaps = np.abs(ys - (slope * xs + start))
        closer = gaps <= max(float(np.median(gaps[use])) * 2.5, 0.75)
        if closer.sum() < 8:
            break
        use = closer
    return float(slope)


def turn(rgba: np.ndarray, angle: float, hard_edges: bool) -> np.ndarray:
    """Rotate clockwise by a few degrees, growing the image so nothing is lost."""
    if angle == 0:
        return rgba
    height, width = rgba.shape[:2]
    sine, cosine = abs(math.sin(math.radians(angle))), math.cos(math.radians(angle))
    new_width = math.ceil(width * cosine + height * sine)
    new_height = math.ceil(height * cosine + width * sine)
    matrix = cv2.getRotationMatrix2D(((width - 1) / 2, (height - 1) / 2), -angle, 1)
    matrix[:, 2] += (new_width - width) / 2, (new_height - height) / 2
    size = (new_width, new_height)
    if hard_edges:
        return cv2.warpAffine(rgba, matrix, size, flags=cv2.INTER_NEAREST)
    # Multiplying by alpha first stops hidden colours leaking into the edges.
    planes = rgba.astype(np.float32)
    planes[..., :3] *= planes[..., 3:] / 255
    turned = cv2.warpAffine(planes, matrix, size, flags=cv2.INTER_CUBIC)
    alpha = np.clip(turned[..., 3:], 0, 255)
    alpha[alpha < 3] = 0
    result = np.zeros((new_height, new_width, 4), np.uint8)
    colour = turned[..., :3] * 255 / np.maximum(alpha, 1)
    result[..., :3] = np.clip(np.rint(colour), 0, 255)
    result[..., 3:] = np.rint(alpha)
    result[result[..., 3] == 0] = 0
    return result


# --- Guides ---


def guess_guides(
    rgba: np.ndarray, horizontal: str, vertical: str, stretches: str = BOTH
) -> Guides:
    """Place the guides just past the corners of a finished frame.

    A repeating side also gets guides at two places that look alike, so that its
    copies join up.
    """
    height, width = rgba.shape[:2]
    planes = _multiplied(rgba)
    left, right = _plain_stretch(planes)
    top, bottom = _plain_stretch(planes.transpose(1, 0, 2))
    if stretches == WIDE:
        if horizontal != STRETCH:
            left, right = _matching_ends(planes, left, right)
        return clamp_guides((left, 0, right, 0), width, height)
    if stretches == TALL:
        if vertical != STRETCH:
            top, bottom = _matching_ends(planes.transpose(1, 0, 2), top, bottom)
        return clamp_guides((0, top, 0, bottom), width, height)
    if horizontal != STRETCH:
        rails = np.concatenate([planes[:top], planes[height - bottom :]])
        left, right = _matching_ends(rails, left, right)
    if vertical != STRETCH:
        rails = np.concatenate([planes[:, :left], planes[:, width - right :]], axis=1)
        top, bottom = _matching_ends(rails.transpose(1, 0, 2), top, bottom)
    return clamp_guides((left, top, right, bottom), width, height)


def _multiplied(rgba: np.ndarray) -> np.ndarray:
    planes = rgba.astype(np.float32)
    planes[..., :3] *= planes[..., 3:] / 255
    return planes


def _plain_stretch(planes: np.ndarray) -> tuple[int, int]:
    """Margins around the run of columns that all look like the middle ones."""
    width = planes.shape[1]
    if width < 8:
        third = width // 3
        return third, third
    first, last = round(width * 0.4), round(width * 0.6)
    usual = np.median(planes[:, first:last], axis=1)
    # Squaring makes a small ornament count for more than faint wood grain.
    gaps = np.sqrt(((planes - usual[:, None]) ** 2).mean(axis=(0, 2)))
    span = max(width // 64, 1) * 2 + 1
    smooth = np.convolve(np.pad(gaps, span // 2, mode="edge"), np.ones(span) / span)
    smooth = smooth[span - 1 : span - 1 + width]
    limit = float(smooth[first:last].max()) * 1.5 + 2
    different = np.flatnonzero(smooth > limit)
    before = different[different < width // 2]
    after = different[different >= width // 2]
    step = max(width // 128, 1)  # a little beyond the last different column
    left = int(before[-1]) + 1 + step if len(before) else step
    right = width - int(after[0]) + step if len(after) else step
    most = round(width * 0.45)
    return min(left, most), min(right, most)


def _matching_ends(rails: np.ndarray, left: int, right: int) -> tuple[int, int]:
    """Move two guides inwards to the pair of places that look most alike."""
    width = rails.shape[1]
    room = (width - left - right) // 4
    if room < 2 or rails.shape[0] == 0:
        return left, right
    starts = np.arange(max(left, 1), left + room)
    ends = np.arange(width - right - room, width - right)
    if len(starts) == 0:
        return left, right
    # The last repeated column is followed by the first one again, so compare each
    # column and the one before it.
    columns = rails.transpose(1, 0, 2).reshape(width, -1)
    pairs = np.concatenate([columns[:-1], columns[1:]], axis=1)  # row i: i and i + 1
    score = cdist(pairs[starts - 1], pairs[ends - 1], "cityblock") / pairs.shape[1]
    # Prefer a longer piece when two joints are about as good.
    score += 2 * (1 - (ends[None] - starts[:, None]) / width)
    first, last = np.unravel_index(int(score.argmin()), score.shape)
    return int(starts[first]), int(width - ends[last])


# --- Sides and middle ---


def prepare_frame(
    rgba: np.ndarray,
    settings: FrameSettings,
    hard_edges: bool,
    layout: str = FRAME_LAYOUT,
) -> tuple[np.ndarray, Guides]:
    """Clean up a finished frame's sides and middle, and find its guides.

    The corners' artwork is never changed, though a plain middle also fills the
    empty space around their inner edges. ``hard_edges`` avoids mixing colours, for
    pixel art.
    """
    settings = as_used(settings)
    height, width = rgba.shape[:2]
    if settings.guides is None and layout != FRAME_LAYOUT:
        # A filled face has no clear corners to find. Going by the size alone also
        # gives every state of a button the same guides.
        corner = round(min(width, height) * 0.36)
        above = corner if layout == BUTTON_LAYOUT else 0
        guides = clamp_guides((corner, above, corner, above), width, height)
    elif settings.guides is None:
        guides = guess_guides(
            rgba, settings.horizontal, settings.vertical, settings.stretches
        )
    else:
        left, top, right, bottom = settings.guides
        guides = clamp_guides(
            (
                round(left * width),
                round(top * height),
                round(right * width),
                round(bottom * height),
            ),
            width,
            height,
        )
    guides = _only_ends(guides, settings.stretches)
    left, top, right, bottom = guides
    result = rgba.copy()
    if settings.stretches != BOTH:
        if settings.clean and settings.stretches == WIDE:
            everything = slice(0, height)
            _clean_side(
                result, everything, left, width - right, settings.horizontal, hard_edges
            )
        elif settings.clean:
            everything = slice(0, width)
            sideways = result.transpose(1, 0, 2)
            _clean_side(
                sideways, everything, top, height - bottom, settings.vertical, hard_edges
            )
        return result, guides
    across, down = slice(left, width - right), slice(top, height - bottom)
    if settings.clean:
        for rows in (slice(0, top), slice(height - bottom, height)):
            _clean_side(
                result, rows, left, width - right, settings.horizontal, hard_edges
            )
        sideways = result.transpose(1, 0, 2)  # a view, so this edits ``result``
        for columns in (slice(0, left), slice(width - right, width)):
            _clean_side(
                sideways, columns, top, height - bottom, settings.vertical, hard_edges
            )
    middle = result[down, across]
    if settings.centre == CLEAR:
        middle[:] = 0
    elif settings.centre == PLAIN:
        _fill_middle(result, middle, settings.centre_colour)
    elif settings.clean and not hard_edges:
        if settings.horizontal != STRETCH:
            _blend_ends(middle)
        if settings.vertical != STRETCH:
            _blend_ends(middle.transpose(1, 0, 2))
    return result, guides


def _clean_side(
    image: np.ndarray, rows: slice, start: int, end: int, mode: str, hard_edges: bool
) -> None:
    """Tidy one side that runs left to right between two guides, in place."""
    side = image[rows, start:end]
    if side.size == 0:
        return
    if mode == STRETCH:
        # One slice along the whole side: grain stretches into straight lines.
        planes = _multiplied(side)
        usual = np.median(planes, axis=1)
        gaps = np.abs(planes - usual[:, None]).mean(axis=(0, 2))
        for x in (start - 1, end):  # meet the corners as smoothly as possible
            if 0 <= x < image.shape[1]:
                corner = _multiplied(image[rows, x : x + 1])
                gaps += np.abs(planes - corner).mean(axis=(0, 2)) / 2
        side[:] = side[:, int(gaps.argmin())][:, None].copy()
    elif not hard_edges:
        _blend_ends(side)


def _blend_ends(part: np.ndarray) -> None:
    """Fade the two ends into each other so that copies join up, in place."""
    reach = min(part.shape[1] // 4, 12)
    if reach < 1:
        return
    planes = _multiplied(part)
    weight = 0.5 * (1 - np.arange(reach, dtype=np.float32) / reach)[None, :, None]
    first, last = planes[:, :reach].copy(), planes[:, ::-1][:, :reach].copy()
    for target, own, other in (
        (part[:, :reach], first, last),
        (part[:, ::-1][:, :reach], last, first),
    ):
        mixed = own * (1 - weight) + other * weight
        alpha = mixed[..., 3:]
        target[..., :3] = np.clip(
            np.rint(mixed[..., :3] * 255 / np.maximum(alpha, 1)), 0, 255
        )
        target[..., 3:] = np.rint(alpha)


def _fill_middle(image: np.ndarray, middle: np.ndarray, colour: str | None) -> None:
    """Fill the middle, and any empty space between it and the frame, in place."""
    if colour is not None:
        fill = np.array([*hex_to_rgb(colour), 255], np.uint8)
    else:
        fill = _typical_pixel(middle)
        if fill[3] < 128:  # nothing there to match, so use a dark shade of the frame
            solid = image[image[..., 3] >= 128]
            if len(solid) == 0:
                return
            fill = np.append(np.median(solid[:, :3], axis=0) * 0.35, 255)
            fill = fill.astype(np.uint8)
    # Empty areas that can't be reached from the outside are inside the frame.
    count, areas = cv2.connectedComponents((image[..., 3] < 128).astype(np.uint8))
    rim = np.concatenate([areas[0], areas[-1], areas[:, 0], areas[:, -1]])
    inside = np.isin(areas, np.setdiff1d(np.arange(1, count), rim))
    # Reach under the frame's soft inner edge, so that no light gap shows.
    inside = cv2.dilate(inside.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    middle[:] = fill
    cover = image[inside][:, 3:].astype(np.float32) / 255
    mixed = image[inside][:, :3] * cover + fill[:3] * (1 - cover)
    image[inside] = np.append(
        np.rint(mixed), np.full((len(mixed), 1), 255), axis=1
    ).astype(np.uint8)


def _typical_pixel(part: np.ndarray) -> np.ndarray:
    """The pixel closest to the middle colour, so no new colour is invented."""
    pixels = part.reshape(-1, 4)
    gaps = np.abs(pixels - np.median(pixels, axis=0)).sum(axis=1)
    return pixels[int(gaps.argmin())].copy()


# --- Preview ---


def trial_sizes(width: int, height: int) -> dict[str, tuple[int, int]]:
    """Sizes worth trying for a frame, by name."""
    return {
        "Wide": (round(width * 3.5), height),
        "Tall": (width, round(height * 2.5)),
        "Square": (width * 2, width * 2),
    }


def smallest_size(
    guides: Guides, stretches: str = BOTH, picture: tuple[int, int] = (1, 1)
) -> tuple[int, int]:
    """The smallest a game can draw a frame: its corners side by side.

    A 3-slice frame keeps the size of its ``picture`` in the other direction.
    """
    left, top, right, bottom = guides
    width, height = max(left + right, 1), max(top + bottom, 1)
    if stretches == WIDE:
        height = picture[1]
    elif stretches == TALL:
        width = picture[0]
    return width, height


def stretch_frame(
    rgba: np.ndarray,
    guides: Guides,
    horizontal: str,
    vertical: str,
    size: tuple[int, int],
    draw_centre: bool = True,
    smooth: bool = True,
) -> np.ndarray:
    """Draw a frame at another size exactly as Godot's NinePatchRect does.

    ``smooth`` matches Godot's Linear texture filter, and otherwise Nearest.
    Sizes too small for the corners are enlarged until they fit.
    """
    height, width = rgba.shape[:2]
    left, top, right, bottom = guides
    least = smallest_size(guides)
    new_width, new_height = max(size[0], least[0]), max(size[1], least[1])
    xs = _source_positions(new_width, width, left, right, horizontal)
    ys = _source_positions(new_height, height, top, bottom, vertical)
    if smooth:
        planes = _multiplied(rgba)
        planes = _sample(_sample(planes, ys, 0), xs, 1)
        alpha = planes[..., 3:]
        result = np.empty((new_height, new_width, 4), np.uint8)
        result[..., :3] = np.clip(
            np.rint(planes[..., :3] * 255 / np.maximum(alpha, 1e-3)), 0, 255
        )
        result[..., 3:] = np.rint(alpha)
    else:
        rows = np.clip(np.floor(ys).astype(int), 0, height - 1)
        columns = np.clip(np.floor(xs).astype(int), 0, width - 1)
        result = rgba[rows][:, columns]
    if not draw_centre:
        result[top : new_height - bottom, left : new_width - right] = 0
    return result


def _source_positions(
    drawn: int, source: int, before: int, after: int, mode: str
) -> np.ndarray:
    """Where each drawn pixel's centre falls on the source, along one axis."""
    pixel = np.arange(drawn) + 0.5
    room = max(drawn - before - after, 1)  # at the smallest size there is no middle
    length = source - before - after
    offset = pixel - before
    if mode == STRETCH:
        middle = offset / room * length
    elif mode == TILE:
        middle = np.mod(offset, length)
    else:
        copies = max(1.0, math.floor(room / length + 0.5))
        middle = np.mod(offset / room * copies, 1.0) * length
    result = before + middle
    result = np.where(pixel < before, pixel, result)
    return np.where(pixel >= drawn - after, source - (drawn - pixel), result)


def _sample(planes: np.ndarray, positions: np.ndarray, axis: int) -> np.ndarray:
    """Blend the two nearest rows or columns, as a graphics card does."""
    count = planes.shape[axis]
    low = np.floor(positions - 0.5)
    share = (positions - 0.5 - low).astype(np.float32)
    shape = (-1, 1, 1) if axis == 0 else (1, -1, 1)
    first = planes.take(np.clip(low, 0, count - 1).astype(int), axis)
    second = planes.take(np.clip(low + 1, 0, count - 1).astype(int), axis)
    share = share.reshape(shape)
    return first * (1 - share) + second * share
