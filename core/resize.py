"""Trimming, resizing, sharpening and limiting colours."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import cv2
import numpy as np
from PIL import Image

from core.background import hex_to_rgb
from core.frame import FRAME_LAYOUT
from core.outline import OutlineSettings, add_outline
from core.pixels import Grid, find_grid

Size = tuple[int, int]
Box = tuple[int, int, int, int]  # left, top, right, bottom

VISIBLE_ALPHA = 8  # fainter than this counts as empty when trimming
SAMPLES = 6  # each pixel-art block is judged from up to this many samples a side
SIMILAR = 40.0  # RGB distance within which samples count as the same colour
PIXEL_COLOURS = 24  # for pixel art made from a painting, unless told otherwise


@dataclass(frozen=True)
class ResizeSettings:
    """How to turn a cut-out image into an asset of the right size.

    Attributes:
        enabled: whether to resize at all.
        size: output width and height, or None for the project's usual size.
        trim: cut off empty space first.
        margin: empty pixels to leave on every side of the output.
        align: ``centre`` or ``bottom``.
        block: pixel art only. Source pixels per output pixel, or 0 to use the
            pixels that the image was drawn with, or fit if it has none.
        shift_x: pixel art only. Moves the grid, in hundredths of a block.
        shift_y: as ``shift_x``, downwards.
        sharpen: 0-100.
        colour_limit: pixel art only. Most colours, or 0 for the project's rule.
        pixels: make this pixel art, in a project that otherwise isn't.
    """

    enabled: bool = False
    size: Size | None = None
    trim: bool = True
    margin: int = 0
    align: str = "centre"
    block: float = 0.0
    shift_x: int = 0
    shift_y: int = 0
    sharpen: int = 0
    colour_limit: int = 0
    pixels: bool = False


@dataclass(frozen=True)
class Fit:
    """The area of an image to use, and the size to treat that area as."""

    box: tuple[int, int, int, int]  # left, top, right, bottom
    size: Size


@dataclass(frozen=True)
class OutputSpec:
    """What the project asks of the asset being made."""

    size: Size = (64, 64)
    pixel_art: bool = False
    colours: tuple[str, ...] = ()
    max_colours: int | None = None
    is_frame: bool = False  # stretchable, ending at its own edges
    layout: str = FRAME_LAYOUT  # how to place the guides of a stretchable image
    has_opening: bool = False  # a bar's frame, with a fill inside
    is_tile: bool = False  # may be made to repeat
    is_terrain: bool = False  # nine pieces that build a platform of any shape
    action: str = ""  # what a character does here, such as "walk"

    @property
    def is_character(self) -> bool:
        """Whether this is a sheet of poses. Of the size, only the height counts."""
        return bool(self.action)


def output_size(settings: ResizeSettings, spec: OutputSpec, source: Size) -> Size:
    """The width and height that the finished asset will have."""
    if not settings.enabled:
        return source
    return settings.size or spec.size


def is_pixel_art(settings: ResizeSettings, spec: OutputSpec) -> bool:
    """Whether the finished asset has only hard edges and few colours."""
    return spec.pixel_art or (settings.enabled and settings.pixels)


def drawn_grid(
    rgba: np.ndarray, settings: ResizeSettings, spec: OutputSpec
) -> Grid | None:
    """The pixels that an image was drawn with, if it is to become pixel art."""
    if not (settings.enabled and is_pixel_art(settings, spec)) or settings.block:
        return None
    box = content_box(rgba)
    if box is None:
        return None
    left, top, right, bottom = box
    return find_grid(rgba[top:bottom, left:right])


def finish_asset(
    rgba: np.ndarray,
    settings: ResizeSettings,
    spec: OutputSpec,
    outline: OutlineSettings = OutlineSettings(),
    fit: Fit | None = None,
    grid: Grid | None = None,
) -> np.ndarray:
    """Trim, resize, sharpen, outline and limit colours, in that order.

    ``fit`` replaces trimming, for images that must match others. ``grid`` is from
    ``drawn_grid``, and is kept exactly if it fits in the asset.
    """
    result, pixel = rgba, is_pixel_art(settings, spec)
    snapped, painted = None, pixel and not spec.pixel_art
    # Shrink the subject a little so that its outline fits inside the asset.
    settings = replace(settings, margin=settings.margin + outline.width)
    if settings.enabled:
        size = settings.size or spec.size
        if grid is not None and fit is None:
            snapped = _keep_pixels(rgba, settings, size, spec.is_frame, grid)
        if snapped is not None:
            result, painted = snapped, False
        elif spec.pixel_art or (pixel and settings.block):
            result = _resize_pixel_art(rgba, settings, size, spec.is_frame, fit)
            painted = False
        else:
            result = _resize_smooth(rgba, settings, size, spec.is_frame, fit)
    if snapped is None:  # nothing was lost, so there is nothing to bring back
        result = sharpen(result, settings.sharpen)
    result = add_outline(result, outline, hard_edges=pixel and not painted)
    if painted:
        # Finishing the painting first keeps its shapes smoother than shrinking it
        # square by square does.
        result = _harden(result)
    if settings.enabled and pixel:
        result = _limit(result, settings, spec)
    return result.copy() if result is rgba else result


def polish_set(
    images: list[np.ndarray],
    settings: ResizeSettings,
    spec: OutputSpec,
    outline: OutlineSettings,
) -> list[np.ndarray]:
    """Sharpen, outline and limit the colours of images that already have their size.

    They are of one height, and get one palette together.
    """
    pixel = is_pixel_art(settings, spec)
    painted = pixel and not spec.pixel_art
    done = []
    for image in images:
        image = sharpen(image, settings.sharpen)
        image = add_outline(image, outline, hard_edges=pixel and not painted)
        done.append(_harden(image) if painted else image)
    if not (settings.enabled and pixel and done):
        return done
    together = _limit(np.concatenate(done, axis=1), settings, spec)
    ends = np.cumsum([image.shape[1] for image in done])
    return np.split(together, ends[:-1], axis=1)


def draw_part(
    rgba: np.ndarray,
    corner: tuple[float, float],
    scale: float,
    size: Size,
    hard_edges: bool,
) -> np.ndarray:
    """Draw an image at an exact scale and place on a canvas of ``size``.

    ``corner`` is the point of the image, in its own pixels, that lands on the top
    left corner of the canvas. It may lie outside the image, and between pixels.
    """
    left, top = corner
    wide, tall = size[0] / scale, size[1] / scale
    if hard_edges:
        across = left + np.arange(size[0] + 1) / scale
        down = top + np.arange(size[1] + 1) / scale
        return _sample(rgba, across, down)
    height, width = rgba.shape[:2]
    before_x, before_y = max(math.ceil(-left), 0), max(math.ceil(-top), 0)
    after_x = max(math.ceil(left + wide) - width, 0)
    after_y = max(math.ceil(top + tall) - height, 0)
    room = np.pad(rgba, ((before_y, after_y), (before_x, after_x), (0, 0)))
    left, top = left + before_x, top + before_y
    box = (
        max(left, 0),
        max(top, 0),
        min(left + wide, room.shape[1]),
        min(top + tall, room.shape[0]),
    )
    return _shrink(room, size, box)


def make_crisp(
    rgba: np.ndarray, settings: ResizeSettings, spec: OutputSpec
) -> np.ndarray:
    """Turn finished art into pixel art: hard edges and few colours."""
    return _limit(_harden(rgba), settings, spec)


def _limit(
    rgba: np.ndarray, settings: ResizeSettings, spec: OutputSpec
) -> np.ndarray:
    if settings.colour_limit == 0 and spec.colours:
        return use_palette(rgba, spec.colours)
    limit = settings.colour_limit or spec.max_colours
    if not spec.pixel_art:
        limit = limit or PIXEL_COLOURS
    return limit_colours(rgba, limit) if limit else rgba


def _harden(rgba: np.ndarray) -> np.ndarray:
    """Make every pixel fully solid or clear."""
    result = rgba.copy()
    solid = rgba[..., 3] >= 128
    result[solid, 3] = 255
    result[~solid] = 0
    return result


def sharpen(rgba: np.ndarray, strength: int) -> np.ndarray:
    """Bring out detail without touching transparency.

    Only visible pixels are compared with each other, so edges next to
    transparency get no halo.
    """
    if strength <= 0:
        return rgba
    colour = rgba[..., :3].astype(np.float32)
    weight = rgba[..., 3].astype(np.float32) / 255
    light = colour @ np.array([0.299, 0.587, 0.114], np.float32)
    total = cv2.GaussianBlur(weight, (0, 0), 0.8)
    average = cv2.GaussianBlur(light * weight, (0, 0), 0.8) / np.maximum(total, 1e-6)
    detail = (light - average) * (strength / 100 * 1.5)
    result = rgba.copy()
    visible = rgba[..., 3] > 0
    changed = np.clip(np.rint(colour + detail[..., None]), 0, 255).astype(np.uint8)
    result[visible, :3] = changed[visible]
    return result


def use_palette(rgba: np.ndarray, colours: tuple[str, ...]) -> np.ndarray:
    """Replace every visible colour with the closest-looking palette colour."""
    result = rgba.copy()
    visible = rgba[..., 3] > 0
    if not colours or not visible.any():
        return result
    palette = np.array([hex_to_rgb(colour) for colour in colours], np.uint8)
    used, index = np.unique(rgba[visible][:, :3], axis=0, return_inverse=True)
    gaps = _to_lab(used)[:, None] - _to_lab(palette)[None]
    closest = np.einsum("ijk,ijk->ij", gaps, gaps).argmin(axis=1)
    result[visible, :3] = palette[closest][index.reshape(-1)]
    return result


def limit_colours(rgba: np.ndarray, most: int) -> np.ndarray:
    """Reduce an image to at most ``most`` colours chosen from its own."""
    result = rgba.copy()
    visible = rgba[..., 3] > 0
    pixels = rgba[visible][:, :3]
    if len(np.unique(pixels, axis=0)) <= most:
        return result
    strip = Image.fromarray(pixels[None])
    reduced = strip.quantize(
        most, method=Image.Quantize.MEDIANCUT, kmeans=3, dither=Image.Dither.NONE
    )
    result[visible, :3] = np.array(reduced.convert("RGB"))[0]
    return result



def _to_lab(rgb: np.ndarray) -> np.ndarray:
    scaled = rgb.astype(np.float32)[None] / 255
    return cv2.cvtColor(scaled, cv2.COLOR_RGB2LAB)[0]


def content_box(
    rgba: np.ndarray, trim: bool = True
) -> tuple[int, int, int, int] | None:
    """Left, top, right and bottom of the part to use, or None if it is empty."""
    visible = rgba[..., 3] >= VISIBLE_ALPHA
    if not visible.any():
        return None
    if not trim:
        return 0, 0, rgba.shape[1], rgba.shape[0]
    columns = np.flatnonzero(visible.any(axis=0))
    rows = np.flatnonzero(visible.any(axis=1))
    return int(columns[0]), int(rows[0]), int(columns[-1]) + 1, int(rows[-1]) + 1


def _room(size: Size, margin: int) -> tuple[int, int, int]:
    """Width and height left inside the margin, and the margin itself."""
    margin = min(margin, (min(size) - 1) // 2)
    return size[0] - 2 * margin, size[1] - 2 * margin, margin


def _place(
    part: np.ndarray, size: Size, margin: int, align: str, tight: bool
) -> np.ndarray:
    height, width = part.shape[:2]
    if tight:
        size = (width + 2 * margin, height + 2 * margin)
    left = (size[0] - width) // 2
    top = size[1] - margin - height if align == "bottom" else (size[1] - height) // 2
    canvas = np.zeros((size[1], size[0], 4), np.uint8)
    canvas[top : top + height, left : left + width] = part
    return canvas


def _resize_smooth(
    rgba: np.ndarray,
    settings: ResizeSettings,
    size: Size,
    tight: bool,
    fit: Fit | None,
) -> np.ndarray:
    box = fit.box if fit else content_box(rgba, settings.trim)
    if box is None:
        return np.zeros((size[1], size[0], 4), np.uint8)
    left, top, right, bottom = box
    room_x, room_y, margin = _room(size, settings.margin)
    width, height = fit.size if fit else (right - left, bottom - top)
    scale = min(room_x / width, room_y / height)
    if tight and settings.size is None:
        scale = min(scale, 1)  # the game stretches it, so enlarging only blurs
    target = (
        min(max(round(width * scale), 1), room_x),
        min(max(round(height * scale), 1), room_y),
    )
    result = _shrink(rgba[top:bottom, left:right], target)
    return _place(result, size, margin, settings.align, tight)


def resize_part(rgba: np.ndarray, size: Size, part: Box) -> np.ndarray:
    """What resizing all of ``rgba`` to ``size`` gives in one part of the result.

    ``part`` is the left, top, right and bottom of it, in pixels of the result.
    """
    height, width = rgba.shape[:2]
    across, down = width / size[0], height / size[1]
    box = (part[0] * across, part[1] * down, part[2] * across, part[3] * down)
    reach_x, reach_y = (int(3 * max(scale, 1)) + 2 for scale in (across, down))
    left, top = max(int(box[0]) - reach_x, 0), max(int(box[1]) - reach_y, 0)
    needed = rgba[top : int(box[3]) + reach_y + 1, left : int(box[2]) + reach_x + 1]
    inside = (
        box[0] - left,
        box[1] - top,
        min(box[2] - left, needed.shape[1]),
        min(box[3] - top, needed.shape[0]),
    )
    return _shrink(needed, (part[2] - part[0], part[3] - part[1]), inside)


def _shrink(
    rgba: np.ndarray, target: Size, box: tuple[float, float, float, float] | None = None
) -> np.ndarray:
    part = rgba.astype(np.float32)
    alpha = part[..., 3] / 255
    # Multiplying by alpha first stops hidden colours leaking into the edges.
    planes = [part[..., channel] * alpha for channel in range(3)] + [alpha]
    shrunk = [
        np.array(Image.fromarray(plane).resize(target, Image.Resampling.LANCZOS, box))
        for plane in planes
    ]
    cover = np.clip(shrunk[3], 0, 1)
    cover[cover < 3 / 255] = 0  # faint ringing outside the subject
    colour = np.stack(shrunk[:3], axis=-1) / np.maximum(cover, 1e-6)[..., None]
    result = np.zeros((target[1], target[0], 4), np.uint8)
    result[..., :3] = np.clip(np.rint(colour), 0, 255)
    result[..., 3] = np.rint(cover * 255)
    result[cover == 0] = 0
    return result


def _resize_pixel_art(
    rgba: np.ndarray,
    settings: ResizeSettings,
    size: Size,
    tight: bool,
    fit: Fit | None,
) -> np.ndarray:
    box = fit.box if fit else content_box(rgba, settings.trim)
    if box is None:
        return np.zeros((size[1], size[0], 4), np.uint8)
    left, top, right, bottom = box
    room_x, room_y, margin = _room(size, settings.margin)
    width, height = fit.size if fit else (right - left, bottom - top)
    right, bottom = left + width, top + height
    least = max(width / room_x, height / room_y)
    if tight and settings.size is None:
        least = max(least, 1)  # the game stretches it, so don't enlarge it
    block = max(settings.block, least)  # a finer grid wouldn't fit in the output

    start_x = left - (settings.shift_x / 100 % 1) * block
    start_y = top - (settings.shift_y / 100 % 1) * block
    columns = min(max(math.ceil((right - start_x) / block - 1e-6), 1), room_x)
    rows = min(max(math.ceil((bottom - start_y) / block - 1e-6), 1), room_y)

    across = start_x + np.arange(columns + 1) * block
    down = start_y + np.arange(rows + 1) * block
    return _place(_sample(rgba, across, down), size, margin, settings.align, tight)


def _keep_pixels(
    rgba: np.ndarray, settings: ResizeSettings, size: Size, tight: bool, grid: Grid
) -> np.ndarray | None:
    """Turn each square of a drawn grid into one pixel, or None if they don't fit.

    Small art is enlarged by whole multiples, so that its pixels stay equal.
    """
    left, top, right, bottom = content_box(rgba)
    room_x, room_y, margin = _room(size, settings.margin)
    columns, rows = grid.size
    times = min(room_x // columns, room_y // rows)
    if times < 1:
        return None
    if tight and settings.size is None:
        times = 1  # the game stretches it, so don't enlarge it
    if not settings.trim:
        # Leave the same share of the asset empty as in the image.
        height, width = rgba.shape[:2]
        whole_x = width * columns / (right - left)
        whole_y = height * rows / (bottom - top)
        most = round(min(room_x / whole_x, room_y / whole_y), 1)
        times = min(times, max(int(most), 1))
    solid = rgba[top:bottom, left:right, 3] >= 128
    fills = (columns * times, rows * times) == (room_x, room_y)
    if not tight and not fills and solid.all():
        return None  # a full picture, such as a tile, has to reach the asset's edges
    part = _sample(rgba, left + np.array(grid.across), top + np.array(grid.down))
    part = part.repeat(times, axis=0).repeat(times, axis=1)
    if tight or settings.trim:
        return _place(part, size, margin, settings.align, tight)
    canvas = np.zeros((size[1], size[0], 4), np.uint8)
    middle_x = (left + right) / 2 / width * room_x + margin
    middle_y = (top + bottom) / 2 / height * room_y + margin
    high, wide = part.shape[:2]
    x = min(max(round(middle_x - wide / 2), margin), margin + room_x - wide)
    y = min(max(round(middle_y - high / 2), margin), margin + room_y - high)
    canvas[y : y + high, x : x + wide] = part
    return canvas


def _sample(rgba: np.ndarray, across: np.ndarray, down: np.ndarray) -> np.ndarray:
    """One pixel for each block between the given edges."""
    widths, heights = np.diff(across), np.diff(down)
    count = min(SAMPLES, max(math.ceil(np.median(widths)), 1))
    # Stay off the block's rim, where Gemini's blurry pixels mix together.
    within = 0.1 + 0.8 * (np.arange(count) + 0.5) / count
    xs = np.floor(across[:-1, None] + within * widths[:, None]).astype(int)
    ys = np.floor(down[:-1, None] + within * heights[:, None]).astype(int)
    result = np.zeros((len(heights), len(widths), 4), np.uint8)
    for row in range(len(heights)):
        result[row] = _typical_colours(rgba, xs, ys[row])
    return result


def _typical_colours(rgba: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """The most common colour in each block of one row, fully solid or clear."""
    height, width = rgba.shape[:2]
    columns, count = xs.shape
    grid_y = np.tile(np.repeat(ys, count), (columns, 1))
    grid_x = np.tile(xs, (1, count))
    inside = (grid_x >= 0) & (grid_x < width) & (grid_y >= 0) & (grid_y < height)
    samples = rgba[np.clip(grid_y, 0, height - 1), np.clip(grid_x, 0, width - 1)]
    solid = inside & (samples[..., 3] >= 128)
    colour = samples[..., :3].astype(np.float32)

    # The sample with the most look-alikes wins, averaged with those look-alikes.
    # A plain average would invent muddy in-between colours.
    gaps = colour[:, :, None] - colour[:, None]
    alike = np.einsum("nijk,nijk->nij", gaps, gaps) <= SIMILAR**2
    alike &= solid[:, :, None] & solid[:, None]
    winner = alike.sum(axis=2).argmax(axis=1)
    group = alike[np.arange(columns), winner].astype(np.float32)
    total = np.maximum(group.sum(axis=1), 1)[:, None]
    result = np.zeros((columns, 4), np.uint8)
    result[:, :3] = np.rint(np.einsum("ni,nik->nk", group, colour) / total)
    result[:, 3] = 255
    result[solid.mean(axis=1) < 0.5] = 0
    return result
