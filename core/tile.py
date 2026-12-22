"""Making a texture repeat without visible joins."""

from __future__ import annotations

from dataclasses import dataclass, replace

import cv2
import numpy as np

from core.frame import BOTH, TALL, WIDE
from core.resize import (
    Fit,
    OutputSpec,
    ResizeSettings,
    Size,
    content_box,
    finish_asset,
    is_pixel_art,
    output_size,
    resize_part,
    sharpen,
)

Region = tuple[float, float, float, float]

MOST_JOIN = 0.4  # share of the picture used for blending at full strength
LEAST_SIDE = 32  # pixels of the source that a tile needs at least
NEAR = 8  # finished pixels around a tile that affect how it is sharpened
FEATHER = 3.0  # pixels over which details change from one side of a cut to the other
SHORTEST = 0.4  # share of the picture that a pattern found inside it must cover
MUCH_BETTER = 0.6  # how closely a shorter repeat must match to be worth using


@dataclass(frozen=True)
class TileSettings:
    """How a texture repeats.

    Attributes:
        enabled: whether to make it repeat at all.
        repeats: ``both``, ``wide`` (side by side only) or ``tall`` (stacked only).
        join: 0-100, how much of the picture is used to blend the joins. 0 is off.
        region: the part of the picture to use, as left, top, right and bottom
            distances from its edges in shares of its size, or None for all of it.
        versions: for platform pieces, how many versions of each piece to make from
            each picture.
        extra: for platform pieces, file names of other pictures of the same
            platform, for versions with new details.
    """

    enabled: bool = True
    repeats: str = BOTH
    join: int = 50
    region: Region | None = None
    versions: int = 3
    extra: tuple[str, ...] = ()


def find_sky(rgba: np.ndarray) -> str | None:
    """The colour above a strip of ground seen from the side, or None if there is none.

    It is empty if that area is already see-through. Such a picture only repeats
    side by side.
    """
    deep = max(len(rgba) // 100, 2)
    above, below = rgba[:deep].reshape(-1, 4), rgba[-deep:].reshape(-1, 4)
    if (below[:, 3] < 128).mean() > 0.2:
        return None
    if (above[:, 3] < 128).mean() > 0.95:
        return ""
    typical = np.median(above[:, :3], axis=0)

    def alike(pixels: np.ndarray) -> float:
        gaps = np.abs(pixels[:, :3] - typical).max(axis=1)
        return float((gaps < 24).mean())

    if alike(above) < 0.95 or alike(below) > 0.2:
        return None
    red, green, blue = np.rint(typical).astype(int)
    return f"#{red:02X}{green:02X}{blue:02X}"


def finish_tile(
    rgba: np.ndarray, tile: TileSettings, resize: ResizeSettings, spec: OutputSpec
) -> np.ndarray:
    """Make a cut-out texture seamless, then resize, sharpen and limit colours.

    A tile that only repeats one way keeps its shape, so its other side follows
    from the picture. Borders and margins don't apply, since they would show at
    every join.
    """
    size = output_size(resize, spec, (rgba.shape[1], rgba.shape[0]))
    seamless = make_seamless(rgba, tile, size[0] / size[1])
    if seamless is None:
        return np.zeros((size[1], size[0], 4), np.uint8)
    if not resize.enabled:
        return seamless
    height, width = seamless.shape[:2]
    if tile.repeats == WIDE:
        size = (size[0], max(round(height * size[0] / width), 1))
    elif tile.repeats == TALL:
        size = (max(round(width * size[1] / height), 1), size[1])
    across = 1 if tile.repeats == TALL else 3
    down = 1 if tile.repeats == WIDE else 3
    return finish_middle(
        np.tile(seamless, (down, across, 1)), (across, down), size, resize, spec
    )


def finish_middle(
    field: np.ndarray,
    copies: tuple[int, int],
    size: Size,
    resize: ResizeSettings,
    spec: OutputSpec,
) -> np.ndarray:
    """Finish the middle one of a field of tiles, ``copies`` wide and high.

    Resizing and sharpening look at neighbouring pixels. This way a tile's edges get
    the neighbours they will have in the game.
    """
    across, down = copies
    whole = (size[0] * across, size[1] * down)
    left, top = size[0] * (across // 2), size[1] * (down // 2)
    if resize.enabled and not is_pixel_art(resize, spec):
        # Nothing further away than this has any influence.
        first_x, first_y = max(left - NEAR, 0), max(top - NEAR, 0)
        last_x = min(left + size[0] + NEAR, whole[0])
        last_y = min(top + size[1] + NEAR, whole[1])
        near = resize_part(field, whole, (first_x, first_y, last_x, last_y))
        near = sharpen(near, resize.sharpen)
        x, y = left - first_x, top - first_y
        return near[y : y + size[1], x : x + size[0]].copy()
    fit = Fit((0, 0, field.shape[1], field.shape[0]), whole)
    settings = replace(resize, size=whole, trim=False, margin=0, block=0.0)
    done = finish_asset(
        field,
        replace(settings, shift_x=0, shift_y=0),
        replace(spec, is_frame=False),
        fit=None if spec.pixel_art else fit,
    )
    return done[top : top + size[1], left : left + size[0]].copy()


def make_seamless(
    rgba: np.ndarray, tile: TileSettings, shape: float = 1.0
) -> np.ndarray | None:
    """The part of a picture that repeats, at full size, or None if it is empty.

    ``shape`` is the width divided by the height wanted of a tile that repeats both
    ways. The result is somewhat smaller than the picture, because the rest is used
    up in the joins.
    """
    part = _region(rgba, tile.region)
    box = content_box(part)
    if box is None:
        return None
    left, top, right, bottom = box
    part = part[top:bottom, left:right]
    if tile.repeats == TALL:
        turned = _join(part.transpose(1, 0, 2), tile.join, None)
        return turned.transpose(1, 0, 2).copy()
    if tile.repeats == WIDE:
        return _join(part, tile.join, None)
    height, width = part.shape[:2]
    if width > height * shape:
        spare = width - max(round(height * shape), 1)
        part = part[:, spare // 2 : width - (spare - spare // 2)]
    else:
        spare = height - max(round(width / shape), 1)
        part = part[spare // 2 : height - (spare - spare // 2)]
    return _join(part, tile.join, shape)


def _region(rgba: np.ndarray, region: Region | None) -> np.ndarray:
    if region is None:
        return rgba
    height, width = rgba.shape[:2]
    left, top = round(region[0] * width), round(region[1] * height)
    right, bottom = width - round(region[2] * width), height - round(region[3] * height)
    if right - left < LEAST_SIDE or bottom - top < LEAST_SIDE:
        return rgba
    return rgba[top:bottom, left:right]


def _join(part: np.ndarray, strength: int, shape: float | None) -> np.ndarray:
    """Make a picture repeat sideways, and also downwards if it has a ``shape``."""
    height, width = part.shape[:2]
    overlap = round(width * strength / 100 * MOST_JOIN)
    if overlap < 4 or min(width, height) < LEAST_SIDE:
        return part.copy()
    solid = part.astype(np.float32)
    solid[..., :3] *= solid[..., 3:] / 255
    period = _best_period(solid, overlap, shape)
    result = _join_sides(part, period, overlap, wraps=False)
    if shape is None:
        return result
    down = max(round(period / shape), 1)
    overlap = min(max(round(overlap / shape), 4), height - down)
    turned = result.transpose(1, 0, 2)
    return _join_sides(turned, down, overlap, wraps=True).transpose(1, 0, 2).copy()


def _best_period(solid: np.ndarray, overlap: int, shape: float | None) -> int:
    """The distance after which the picture matches itself best.

    Normally that uses as much of the picture as it can. If the picture already
    repeats inside itself, as Gemini's textures often do, one copy joins far better
    and loses nothing.
    """
    height, width = solid.shape[:2]
    scale = 4 if width >= 256 else 1
    small = cv2.resize(
        solid, None, fx=1 / scale, fy=1 / scale, interpolation=cv2.INTER_AREA
    )

    def mismatch(image: np.ndarray, period: int, band: int) -> float:
        gap = np.abs(image[:, :band] - image[:, period : period + band]).mean()
        if shape is not None:
            down, deep = round(period / shape), max(round(band / shape), 1)
            deep = min(deep, image.shape[0] - down)
            gap += np.abs(image[:deep] - image[down : down + deep]).mean()
        return float(gap)

    band = max(overlap // scale, 1)
    longest = small.shape[1] - band
    usual = range(max(longest - band // 2, 1), longest + 1)
    best_cost, best = min((mismatch(small, p, band), p) for p in usual)
    shorter = range(round(small.shape[1] * SHORTEST), usual.start)
    if shorter:
        cost, period = min((mismatch(small, p, band), p) for p in shorter)
        if cost < best_cost * MUCH_BETTER:
            best = period
    near = range(max(best - 1, 1) * scale, min((best + 1) * scale, width - overlap) + 1)
    if shape is not None:  # leave enough height for the join downwards too
        near = [p for p in near if round(p / shape) <= height - 4] or [near[0]]
    return min(near, key=lambda p: mismatch(solid, p, overlap))


def _join_sides(part: np.ndarray, period: int, overlap: int, wraps: bool) -> np.ndarray:
    """Blend what follows after ``period`` columns into the first ones.

    If ``wraps``, the picture already repeats downwards, and so will the join.
    """
    pad = min(overlap, len(part)) if wraps else 0
    whole = np.concatenate([part[-pad:], part, part[:pad]]) if pad else part
    layers = split_layers(whole, overlap)
    if pad:
        layers = layers.crop(slice(pad, -pad), slice(None))
    leaving = layers.crop(slice(None), slice(period, period + overlap))
    arriving = layers.crop(slice(None), slice(0, overlap))
    result = part[:, :period].copy()
    result[:, :overlap] = blend(leaving, arriving, quiet_path(leaving, arriving, wraps))
    return result


@dataclass(frozen=True, eq=False)
class Layers:
    """A picture taken apart into its cover, its colours and its broad colours."""

    alpha: np.ndarray
    colour: np.ndarray
    broad: np.ndarray

    def crop(self, rows: slice, columns: slice) -> Layers:
        """The same part of every layer."""
        return Layers(
            self.alpha[rows, columns],
            self.colour[rows, columns],
            self.broad[rows, columns],
        )


def split_layers(rgba: np.ndarray, overlap: int) -> Layers:
    """Prepare a picture for blending over ``overlap`` pixels."""
    alpha = rgba[..., 3:].astype(np.float32) / 255
    colour = rgba[..., :3].astype(np.float32)
    spread, border = max(overlap / 8, 1.0), cv2.BORDER_REFLECT_101
    cover = cv2.GaussianBlur(alpha, (0, 0), spread, borderType=border)[..., None]
    broad = cv2.GaussianBlur(colour * alpha, (0, 0), spread, borderType=border)
    return Layers(alpha, colour, broad / np.maximum(cover, 1e-4))


def blend(leaving: Layers, arriving: Layers, path: np.ndarray) -> np.ndarray:
    """Go from one picture to another of the same size, from left to right.

    Broad colours change gradually over the whole width. Details change along the
    path, so nothing is doubled.
    """
    width = leaving.alpha.shape[1]
    places = np.arange(width)
    cut = np.clip((places - path[:, None]) / FEATHER + 0.5, 0, 1)[..., None]
    share = (places + 0.5) / width
    fade = (share * share * (3 - 2 * share))[None, :, None].astype(np.float32)
    # A side that is see-through here has no colour to offer.
    new = np.where(arriving.alpha > 0, 1, 1e-3) * fade
    old = np.where(leaving.alpha > 0, 1, 1e-3) * (1 - fade)
    mixed = (arriving.broad * new + leaving.broad * old) / (new + old)
    mixed += (arriving.colour - arriving.broad) * cut
    mixed += (leaving.colour - leaving.broad) * (1 - cut)
    cover = arriving.alpha * cut + leaving.alpha * (1 - cut)
    result = np.zeros((*mixed.shape[:2], 4), np.uint8)
    result[..., :3] = np.clip(np.rint(mixed), 0, 255)
    result[..., 3] = np.rint(cover[..., 0] * 255)
    result[result[..., 3] == 0] = 0
    return result


def quiet_path(
    leaving: Layers,
    arriving: Layers,
    wraps: bool = False,
    first: int | None = None,
    last: int | None = None,
) -> np.ndarray:
    """The column at each row where two pictures differ least, moving gradually.

    ``wraps`` makes it end where it starts. ``first`` and ``last`` say where it has
    to start and end, to meet the path of a neighbour.
    """
    gap = leaving.colour * leaving.alpha - arriving.colour * arriving.alpha
    gap = (gap**2).sum(axis=2) + ((leaving.alpha - arriving.alpha)[..., 0] * 255) ** 2
    gap = cv2.GaussianBlur(gap, (0, 0), 1.5) + 1
    rim = min(int(FEATHER) + 1, gap.shape[1] // 3)
    gap[:, :rim] = gap[:, -rim:] = 1e9  # each picture must be itself at its own end
    if wraps:
        # Going round three times settles on where a path that closes should start.
        first = last = int(cheapest_path(np.tile(gap, (3, 1)))[len(gap)])
    for row, place in ((0, first), (-1, last)):
        if place is not None:
            gap[row] = 1e9
            gap[row, place] = 1
    return cheapest_path(gap)


def cheapest_path(gap: np.ndarray) -> np.ndarray:
    """The column at each row that adds up to the least, moving one at a time."""
    # An endless cost on either side saves looking out for the edges.
    padded = np.full((gap.shape[0], gap.shape[1] + 2), np.inf)
    padded[:, 1:-1] = gap
    total = padded[:, 1:-1]
    for row in range(1, len(total)):
        above = padded[row - 1]
        total[row] += np.minimum(np.minimum(above[:-2], above[1:-1]), above[2:])
    place = int(total[-1].argmin())
    path = [place]
    for row in range(len(total) - 2, -1, -1):
        first = max(place - 1, 0)
        place = first + int(total[row, first : place + 2].argmin())
        path.append(place)
    return np.array(path[::-1])
