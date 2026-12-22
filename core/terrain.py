"""Turning a picture of nine platform pieces into a set that builds any platform.

Gemini draws a corner, edge or middle in each cell of a 3 x 3 arrangement. A level
also needs pieces that are only one tile high or wide, which are made from halves of
the others, and inside corners, where two edges meet. That gives 47: one for each way
a tile's surroundings can matter, which is what Godot's terrain painting expects.

Large areas look less uniform with several versions of each piece, from which the game
picks at random. A version has the same edges as the first one, but other art inside,
so any version of a piece fits next to any version of another.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from hashlib import blake2b
from threading import Lock

import cv2
import numpy as np

from core.frame import Guides
from core.project import TERRAIN_SHEET
from core.resize import (
    OutputSpec,
    ResizeSettings,
    Size,
    is_pixel_art,
    make_crisp,
    output_size,
)
from core.tile import MOST_JOIN, blend, cheapest_path, finish_middle, quiet_path, split_layers

# The columns and rows of the finished set. FIRST is the left or top end of a
# platform, LAST the right or bottom end, and ONLY is both at once.
FIRST, MIDDLE, LAST, ONLY = range(4)
KINDS_PER_SIDE = 4
INSET = 4  # source pixels to drop where pieces were cut off, as those edges are soft

WORKERS = 4  # pieces to finish at the same time
MAX_VERSIONS = 6  # from each picture
MOST_LOOKS = 24  # from all pictures together
MOST_PIXELS = 16384  # the tallest picture that Godot can show
RIM = 3  # source pixels at each join that are the same in every version
RIM_FADE = 0.18  # share of a tile over which a version's own art takes over
# How to make versions from one picture: slide the art inside the repeating pieces, by
# shares of a tile, and maybe mirror it.
CHANGES = (
    (0.0, 0.0, False),
    (0.5, 0.5, False),
    (0.25, 0.3, True),
    (0.75, 0.2, False),
    (0.5, 0.75, True),
    (0.25, 0.7, False),
)
INSIDE = 0.25  # share of a tile over which an inside corner blends into it

# Which of the eight tiles around a piece are ground.
SIDES = ("top", "right", "bottom", "left")
CORNERS = {
    "top_right": ("top", "right"),
    "bottom_right": ("bottom", "right"),
    "bottom_left": ("bottom", "left"),
    "top_left": ("top", "left"),
}
Around = frozenset[str]
SHEET_COLUMNS, SHEET_ROWS = TERRAIN_SHEET

Box = tuple[int, int, int, int]
Cells = list[list[np.ndarray]]  # by row, then column
Tiles = list[np.ndarray]  # one finished version, in the order of ``LAYOUT``


class Stopped(Exception):
    """The caller no longer needs the result."""


class _Finished:
    """Remembers finished versions, so that adding a picture only makes the new ones."""

    MOST_BYTES = 200_000_000

    def __init__(self) -> None:
        self._tiles: OrderedDict[object, Tiles] = OrderedDict()
        self._bytes = 0
        self._lock = Lock()

    def get(self, key: object) -> Tiles | None:
        """The version made from exactly this, if it is still remembered."""
        with self._lock:
            if key in self._tiles:
                self._tiles.move_to_end(key)
            return self._tiles.get(key)

    def keep(self, key: object, tiles: Tiles) -> None:
        """Remember a version, and forget the ones not used for longest."""
        with self._lock:
            if key in self._tiles:
                return
            self._tiles[key] = tiles
            self._bytes += sum(tile.nbytes for tile in tiles)
            while self._bytes > self.MOST_BYTES and len(self._tiles) > 1:
                _, old = self._tiles.popitem(last=False)
                self._bytes -= sum(tile.nbytes for tile in old)


_finished = _Finished()


@dataclass(frozen=True, eq=False)
class Terrain:
    """A finished set, as one picture. Each version is 8 x 6 tiles, as in ``LAYOUT``,
    and they are below each other.
    """

    pixels: np.ndarray
    tile: Size
    # How far the solid ground starts from each open side of a tile, since blades of
    # grass and the like stick out: left, top, right, bottom.
    insets: Guides
    versions: int = 1
    unused: tuple[str, ...] = ()  # extra pictures in which no pieces were found


def has_before(kind: int) -> bool:
    """Whether a piece has a neighbour to its left, or above it."""
    return kind in (MIDDLE, LAST)


def has_after(kind: int) -> bool:
    """Whether a piece has a neighbour to its right, or below it."""
    return kind in (FIRST, MIDDLE)


def _kind(before: bool, after: bool) -> int:
    if before:
        return MIDDLE if after else LAST
    return FIRST if after else ONLY


def simplify(around: Around) -> Around:
    """Leave out corners that make no difference, as a side next to them is open."""
    return frozenset(
        place
        for place in around
        if place in SIDES or all(side in around for side in CORNERS[place])
    )


def _layout() -> dict[Around, tuple[int, int]]:
    """Where each piece is in the picture, as column and row.

    The first four columns and rows hold the pieces without inside corners, arranged
    like a platform. The ones with inside corners follow.
    """
    plain: dict[Around, tuple[int, int]] = {}
    inside: list[Around] = []
    for row in range(KINDS_PER_SIDE):
        for column in range(KINDS_PER_SIDE):
            present = {
                "top": has_before(row),
                "bottom": has_after(row),
                "left": has_before(column),
                "right": has_after(column),
            }
            sides = {side for side in SIDES if present[side]}
            corners = [c for c, needs in CORNERS.items() if set(needs) <= sides]
            plain[frozenset(sides | set(corners))] = (column, row)
            for missing in range(1, 2 ** len(corners)):
                kept = {c for i, c in enumerate(corners) if not missing >> i & 1}
                inside.append(frozenset(sides | kept))
    free = [
        (column, row)
        for row in range(SHEET_ROWS)
        for column in range(SHEET_COLUMNS)
        if column >= KINDS_PER_SIDE or row >= KINDS_PER_SIDE
    ]
    return plain | dict(zip(inside, free, strict=False))


LAYOUT: dict[Around, tuple[int, int]] = _layout()


def finish_terrain(
    rgba: np.ndarray,
    join: int,
    resize: ResizeSettings,
    spec: OutputSpec,
    versions: int = 1,
    extra: tuple[tuple[str, np.ndarray | None], ...] = (),
    stop: Callable[[], bool] = lambda: False,
    recolour: Callable[[np.ndarray], np.ndarray] = lambda pixels: pixels,
) -> Terrain | None:
    """Make the whole set from a cut-out picture, or None if it isn't nine pieces.

    ``join`` is 0-100, as for tiles. The size asked for is that of one tile.
    ``extra`` holds other cut-out pictures of the same platform by name, or None for
    a missing one. Every picture gives ``versions`` versions, up to ``most_looks`` in
    all. ``stop`` is asked now and then whether to give up. ``recolour`` changes the
    colours of the finished pieces, all together so that they keep fitting.

    Raises:
        Stopped: if ``stop`` said so.
    """
    size = output_size(resize, spec, spec.size)
    shape = size[0] / size[1]
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        cells, *others = pool.map(
            lambda art: None if art is None else make_cells(art, join, shape),
            [rgba, *(picture for _, picture in extra)],
        )
    if cells is None:
        return None
    sources, unused = [cells], []
    for (name, _), other in zip(extra, others, strict=True):
        if other is None:
            unused.append(name)
        else:
            sources.append(_like(cells, other))
    wanted = [(source, how) for how in CHANGES[:versions] for source in sources]
    wanted = wanted[: most_looks(size)]  # every picture as it is comes first
    count = len(wanted)
    # Colours are limited once for the whole set, or neighbours would differ.
    plain = replace(resize, enabled=True, size=size, pixels=False, colour_limit=0)
    free = replace(spec, colours=(), max_colours=None)
    width, height = size
    pixels = np.zeros((height * SHEET_ROWS * count, width * SHEET_COLUMNS, 4), np.uint8)

    main = _fingerprint(cells)
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:

        def run(work: Callable[[Around], np.ndarray]) -> Tiles:
            def unless_stopped(around: Around) -> np.ndarray:
                if stop():
                    raise Stopped
                return work(around)

            return list(pool.map(unless_stopped, LAYOUT))

        firsts: dict[Around, np.ndarray] = {}
        for version, (source, how) in enumerate(wanted):
            key = (main, _fingerprint(source), how, size, plain.sharpen, free)
            tiles = _finished.get(key)
            if tiles is None:
                if not firsts:
                    made = run(lambda around: _piece(cells, around))
                    firsts = dict(zip(LAYOUT, made, strict=True))
                look = None if version == 0 else _change(source, *how)

                def make(
                    around: Around,
                    look: Cells | None = look,
                    firsts: dict[Around, np.ndarray] = firsts,
                ) -> np.ndarray:
                    piece = firsts[around]
                    if look is not None:
                        piece = _with_rim(piece, _piece(look, around), around)
                    field = _surrounded(cells, around, piece)
                    return finish_middle(field, (3, 3), size, plain, free)

                tiles = run(make)
                _finished.keep(key, tiles)
            for (column, row), done in zip(LAYOUT.values(), tiles, strict=True):
                y, x = (row + version * SHEET_ROWS) * height, column * width
                pixels[y : y + height, x : x + width] = done
    pixels = recolour(pixels)
    if is_pixel_art(resize, spec):
        pixels = make_crisp(pixels, resize, spec)
    return Terrain(pixels, size, _insets(pixels, size), count, tuple(unused))


def most_looks(tile: Size) -> int:
    """How many versions fit in one picture, for tiles of this size."""
    return max(min(MOST_LOOKS, MOST_PIXELS // (tile[1] * SHEET_ROWS)), 1)


def _fingerprint(cells: Cells) -> bytes:
    """Something short that differs whenever any pixel does."""
    digest = blake2b(digest_size=16)
    for cell in (cell for row in cells for cell in row):
        digest.update(repr(cell.shape).encode())
        digest.update(np.ascontiguousarray(cell))
    return digest.digest()


def sample_ground() -> np.ndarray:
    """A small level that shows every kind of piece, as filled (1) and open (0)."""
    rows = (
        "00000000000000",
        "01111000000000",
        "00000000111100",
        "00000000011111",
        "10001110001100",
        "10000010001100",
        "11110011111111",
        "11111111111111",
    )
    return np.array([[int(tile) for tile in row] for row in rows], np.uint8)


def ground_shape(around: Around, tile: Size, insets: Guides) -> list[tuple[int, int]]:
    """The solid part of a piece, as corner points measured from its top left.

    Things to stand on or bump into stop there, not at the tips of the grass.
    """
    width, height = tile
    left, top, right, bottom = insets
    x0 = 0 if "left" in around else left
    y0 = 0 if "top" in around else top
    x1 = width if "right" in around else width - right
    y1 = height if "bottom" in around else height - bottom
    corners = (  # clockwise, with the point where an inside corner sits
        ("top_left", (x0, y0), (left, top)),
        ("top_right", (x1, y0), (width - right, top)),
        ("bottom_right", (x1, y1), (width - right, height - bottom)),
        ("bottom_left", (x0, y1), (left, height - bottom)),
    )
    points: list[tuple[int, int]] = []
    for name, (x, y), (inner_x, inner_y) in corners:
        notched = name not in around and all(side in around for side in CORNERS[name])
        if not notched or (inner_x, inner_y) == (x, y):
            points.append((x, y))
        elif name in ("top_left", "bottom_right"):
            points += [(x, inner_y), (inner_x, inner_y), (inner_x, y)]
        else:
            points += [(inner_x, y), (inner_x, inner_y), (x, inner_y)]
    return list(dict.fromkeys(points))


def build_level(terrain: Terrain, ground: np.ndarray) -> np.ndarray:
    """Draw a level as the game would. ``ground`` says which tiles are filled.

    The versions are picked at random, but the same way every time.
    """
    picks = np.random.default_rng(1).integers(0, terrain.versions, ground.shape)
    width, height = terrain.tile
    filled = np.pad(ground.astype(bool), 1)
    steps = {"top": (-1, 0), "bottom": (1, 0), "left": (0, -1), "right": (0, 1)}
    for corner, (above, beside) in CORNERS.items():
        steps[corner] = (steps[above][0], steps[beside][1])
    result = np.zeros((len(ground) * height, ground.shape[1] * width, 4), np.uint8)
    for row, column in np.argwhere(ground):
        around = simplify(
            frozenset(
                place
                for place, (down, across) in steps.items()
                if filled[row + 1 + down, column + 1 + across]
            )
        )
        c, r = LAYOUT[around]
        r += int(picks[row, column]) * SHEET_ROWS
        y, x = row * height, column * width
        result[y : y + height, x : x + width] = terrain.pixels[
            r * height : (r + 1) * height, c * width : (c + 1) * width
        ]
    return result


# --- Finding the pieces ---


def find_backdrop(rgba: np.ndarray) -> str | None:
    """The even colour all round separate pieces, or None if there isn't one."""
    border = np.concatenate([rgba[0], rgba[-1], rgba[:, 0], rgba[:, -1]])
    if (border[:, 3] < 128).mean() > 0.05:
        return None
    typical = np.median(border[:, :3], axis=0)
    if (np.abs(border[:, :3] - typical).max(axis=1) < 24).mean() < 0.95:
        return None
    red, green, blue = np.rint(typical).astype(int)
    return f"#{red:02X}{green:02X}{blue:02X}"


def shows_pieces(rgba: np.ndarray) -> bool:
    """Whether an untouched picture looks like nine platform pieces.

    A sheet of icons can have nine pictures too, but these have straight, filled edges
    wherever they would meet, and uneven ones on the outside.
    """
    solid = rgba[..., 3] >= 128
    if solid.all():
        colour = find_backdrop(rgba)
        if colour is None:
            return False
        backdrop = np.array([int(colour[i : i + 2], 16) for i in (1, 3, 5)])
        solid = np.abs(rgba[..., :3].astype(int) - backdrop).max(axis=2) >= 24
    cut = np.zeros_like(rgba)
    cut[solid] = 255
    boxes = find_pieces(cut)
    if boxes is None:
        return False
    uneven = False
    for r, row in enumerate(boxes):
        for c, (left, top, right, bottom) in enumerate(row):
            piece = solid[top:bottom, left:right]
            if min(piece.shape) < 16:
                return False
            # A little inside, as the very edge of a drawing is soft.
            sides = {
                "left": piece[INSET:-INSET, INSET],
                "right": piece[INSET:-INSET, -INSET - 1],
                "top": piece[INSET, INSET:-INSET],
                "bottom": piece[-INSET - 1, INSET:-INSET],
            }
            meets = {"left": c > 0, "right": c < 2, "top": r > 0, "bottom": r < 2}
            for side, line in sides.items():
                # Grass or stones may leave the outer end of an edge empty.
                if meets[side] and line.mean() < 0.7:
                    return False
            uneven = uneven or piece.mean() < 0.97
    centre = boxes[1][1]
    middle = solid[centre[1] : centre[3], centre[0] : centre[2]]
    return uneven and bool(middle.mean() > 0.97)


def find_pieces(cut: np.ndarray) -> list[list[Box]] | None:
    """The nine pieces by row, or None. Rows with more or fewer pieces are ignored."""
    solid = (cut[..., 3] >= 128).astype(np.uint8)
    # Close hairline gaps, so that a loose blade of grass stays with its piece.
    solid = cv2.morphologyEx(solid, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    _, _, stats, _ = cv2.connectedComponentsWithStats(solid)
    boxes = [
        (int(x), int(y), int(x + w), int(y + h))
        for x, y, w, h, area in stats[1:]
        if area >= solid.size * 0.004
    ]
    rows: list[list[Box]] = []
    for box in sorted(boxes, key=lambda b: b[1] + b[3]):
        middle = (box[1] + box[3]) / 2
        if rows and middle < max(b[3] for b in rows[-1]):
            rows[-1].append(box)
        else:
            rows.append([box])
    rows = [sorted(row) for row in rows if len(row) == 3][:3]
    if len(rows) < 3:
        return None
    for column in range(3):
        if max(r[column][0] for r in rows) >= min(r[column][2] for r in rows):
            return None  # not above each other
    return rows


def _bands(boxes: list[list[Box]], side: int) -> list[tuple[int, int]]:
    """Where the columns (``side`` 0) or rows (1) of pieces begin and end.

    Outer sides reach as far as the furthest piece, so that overhanging grass is kept.
    Inner sides stop where every piece is solid.
    """
    bands = []
    for index in range(3):
        group = [boxes[r][index] if side == 0 else boxes[index][r] for r in range(3)]
        starts, ends = [b[side] for b in group], [b[side + 2] for b in group]
        first = min(starts) if index == 0 else max(starts) + INSET
        last = max(ends) if index == 2 else min(ends) - INSET
        bands.append((first, last))
    return bands


# --- Making them fit together ---


def make_cells(cut: np.ndarray, join: int, shape: float) -> Cells | None:
    """All sixteen pieces at the picture's own size, ready to be placed together.

    Wherever two pieces can meet, both end the way the middle piece does. The middle
    repeats without a seam, so every combination joins.
    """
    boxes = find_pieces(cut)
    if boxes is None:
        return None
    columns, rows = _bands(boxes, 0), _bands(boxes, 1)
    wide, high = ([b - a for a, b in bands] for bands in (columns, rows))
    if min(wide + high) < 16:
        return None
    share = join / 100 * MOST_JOIN
    width = min(wide[1] / (1 + share), wide[0], wide[2])
    height = min(high[1] / (1 + share), high[0], high[2])
    width, height = min(width, height * shape), min(height, width / shape)
    width, height = int(width), int(height)
    over_x = min(round(width * share), wide[1] - width)
    over_y = min(round(height * share), high[1] - height)
    if min(over_x, over_y) < 8:
        over_x = over_y = 0

    def strip(band: tuple[int, int], extra: int, end: int) -> list[np.ndarray]:
        """One row of pieces, already joined sideways. ``end`` is 0, 1 or 2."""
        top, bottom = _part(band, height + extra, end)
        art = [
            cut[top:bottom, slice(*_part(c, width + (over_x if i == 1 else 0), i))]
            for i, c in enumerate(columns)
        ]
        return _join_row(art, width, over_x)

    top, bottom = strip(rows[0], 0, 0), strip(rows[2], 0, 2)
    middle = strip(rows[1], over_y, 1)
    return _join_rows(top, middle, bottom, height, over_y, over_x)


def _part(band: tuple[int, int], length: int, end: int) -> tuple[int, int]:
    """Where to take ``length`` from: the start, the middle or the end of a band."""
    first, last = band
    if end == 0:
        return first, first + length
    if end == 2:
        return last - length, last
    start = first + (last - first - length) // 2
    return start, start + length


def _join_row(art: list[np.ndarray], width: int, overlap: int) -> list[np.ndarray]:
    left, middle, right = art
    if not overlap:
        only = np.concatenate([left[:, : width // 2], right[:, width // 2 :]], axis=1)
        return [left, middle, right, only]
    start, end = slice(0, overlap), slice(width - overlap, width)
    everything = slice(None)

    def across(a: np.ndarray, a_at: slice, b: np.ndarray, b_at: slice) -> np.ndarray:
        leaving = split_layers(a, overlap).crop(everything, a_at)
        arriving = split_layers(b, overlap).crop(everything, b_at)
        return blend(leaving, arriving, quiet_path(leaving, arriving))

    centre = middle[:, :width].copy()
    centre[:, start] = across(middle, slice(width, width + overlap), middle, start)
    first = left.copy()
    first[:, end] = across(left, end, centre, end)
    last = right.copy()
    last[:, start] = across(centre, start, right, start)
    begin = (width - overlap) // 2
    inside = slice(begin, begin + overlap)
    only = np.concatenate([left[:, :begin], right[:, begin:]], axis=1)
    only[:, inside] = across(left, inside, right, inside)
    return [first, centre, last, only]


def _join_rows(
    top: list[np.ndarray],
    middle: list[np.ndarray],
    bottom: list[np.ndarray],
    height: int,
    overlap: int,
    beside: int,
) -> Cells:
    if not overlap:
        half = height // 2
        only = [
            np.concatenate([a[:half], b[half:]])
            for a, b in zip(top, bottom, strict=True)
        ]
        return [top, middle, bottom, only]
    start, end = slice(0, overlap), slice(height - overlap, height)
    centre = [cell[:height].copy() for cell in middle]
    after = slice(height, height + overlap)
    for cell, new in zip(centre, _down(middle, after, middle, start, beside), strict=True):
        cell[start] = new
    first = [cell.copy() for cell in top]
    for cell, new in zip(first, _down(top, end, centre, end, beside), strict=True):
        cell[end] = new
    last = [cell.copy() for cell in bottom]
    for cell, new in zip(last, _down(centre, start, bottom, start, beside), strict=True):
        cell[start] = new
    begin = (height - overlap) // 2
    inside = slice(begin, begin + overlap)
    only = [
        np.concatenate([a[:begin], b[begin:]]) for a, b in zip(top, bottom, strict=True)
    ]
    for cell, new in zip(only, _down(top, inside, bottom, inside, beside), strict=True):
        cell[inside] = new
    return [first, centre, last, only]


def _down(
    above: list[np.ndarray],
    above_at: slice,
    below: list[np.ndarray],
    below_at: slice,
    beside: int,
) -> list[np.ndarray]:
    """Blend one row of pieces into another, the same way at every side they share."""
    overlap = above_at.stop - above_at.start

    def layers(row: list[np.ndarray], at: slice, column: int):
        """A piece lying on its side, blurred together with its neighbours."""
        cell = row[column]
        parts, before = [cell], 0
        if has_before(column):
            parts.insert(0, row[MIDDLE][:, -beside:])
            before = beside
        if has_after(column):
            parts.append(row[MIDDLE][:, :beside])
        whole = np.concatenate(parts, axis=1).transpose(1, 0, 2)
        inside = slice(before, before + cell.shape[1])
        return split_layers(whole, overlap).crop(inside, at)

    pairs = [
        (layers(above, above_at, column), layers(below, below_at, column))
        for column in range(KINDS_PER_SIDE)
    ]
    through = quiet_path(*pairs[MIDDLE], wraps=True)
    meet = int(through[0])
    paths = {
        FIRST: quiet_path(*pairs[FIRST], last=meet),
        MIDDLE: through,
        LAST: quiet_path(*pairs[LAST], first=meet),
        ONLY: quiet_path(*pairs[ONLY]),
    }
    return [
        blend(*pair, paths[column]).transpose(1, 0, 2)
        for column, pair in enumerate(pairs)
    ]


# --- Finishing ---


def _edges(cells: Cells, around: Around) -> dict[str, np.ndarray]:
    """The piece whose look each covered side has to share with its neighbour."""

    def both(side: str, corner: str) -> bool:
        return side in around and corner in around

    edges = {}
    for side in ("top", "bottom"):
        if side in around:
            kind = _kind(both("left", f"{side}_left"), both("right", f"{side}_right"))
            edges[side] = cells[MIDDLE][kind]
    for side in ("left", "right"):
        if side in around:
            kind = _kind(both("top", f"top_{side}"), both("bottom", f"bottom_{side}"))
            edges[side] = cells[kind][MIDDLE]
    return edges


def _turn(rgba: np.ndarray, side: str) -> np.ndarray:
    """Turn a picture so that ``side`` is at the top, without copying it."""
    if side in ("left", "right"):
        rgba = rgba[:, ::-1] if side == "right" else rgba
        return rgba.transpose(1, 0, 2)
    return rgba[::-1] if side == "bottom" else rgba


def _turn_back(rgba: np.ndarray, side: str) -> np.ndarray:
    if side in ("left", "right"):
        rgba = rgba.transpose(1, 0, 2)
        return rgba[:, ::-1] if side == "right" else rgba
    return rgba[::-1] if side == "bottom" else rgba


def _piece(cells: Cells, around: Around) -> np.ndarray:
    """One of the 47 pieces, at the picture's own size."""
    row = _kind("top" in around, "bottom" in around)
    column = _kind("left" in around, "right" in around)
    base = cells[row][column]
    missing = [
        corner
        for corner, sides in CORNERS.items()
        if corner not in around and all(side in around for side in sides)
    ]
    if not missing:
        return base
    edges = _edges(cells, around)
    height, width = base.shape[:2]
    open_sides = {
        "left": _depth(cells[MIDDLE][FIRST], "left"),
        "top": _depth(cells[FIRST][MIDDLE], "top"),
        "right": _depth(cells[MIDDLE][LAST], "right"),
        "bottom": _depth(cells[LAST][MIDDLE], "bottom"),
    }
    # How deep each side's own look goes before it starts blending into the piece.
    faded, reach = {}, {}
    for side in {side for corner in missing for side in CORNERS[corner]}:
        length = height if side in ("top", "bottom") else width
        overlap = max(round(length * INSIDE), 4)
        start = min(open_sides[side] + INSET, length // 2 - overlap)
        faded[side] = _fade_in(edges[side], base, side, max(start, 0), overlap)
        reach[side] = max(start, 0) + overlap
    result = base.copy()
    for side, look in faded.items():  # first along the sides, then the corners
        _turn(result, side)[: reach[side]] = _turn(look, side)[: reach[side]]
    for corner in missing:
        above, beside = CORNERS[corner]
        down, across = reach[above], reach[beside]
        rows = slice(0, down) if above == "top" else slice(height - down, None)
        columns = slice(0, across) if beside == "left" else slice(width - across, None)
        flip = (
            slice(None, None, -1 if above == "bottom" else 1),
            slice(None, None, -1 if beside == "right" else 1),
        )
        met = _mitre(
            faded[above][rows, columns][flip], faded[beside][rows, columns][flip]
        )
        result[rows, columns] = met[flip]
    return result


def _fade_in(
    edge: np.ndarray, base: np.ndarray, side: str, start: int, overlap: int
) -> np.ndarray:
    """``base``, but looking like ``edge`` along one side."""
    outer, inner = _turn(edge, side), _turn(base, side)
    result = inner.copy()
    result[:start] = outer[:start]
    at = slice(start, start + overlap)
    # Only what is near enough to affect the blurring has to be looked at.
    first = max(start - overlap, 0)
    near = slice(first, start + 2 * overlap)
    strip = slice(start - first, start - first + overlap)
    everything = slice(None)
    leaving, arriving = (
        split_layers(art[near].transpose(1, 0, 2), overlap).crop(everything, strip)
        for art in (outer, inner)
    )
    mixed = blend(leaving, arriving, quiet_path(leaving, arriving))
    result[at] = mixed.transpose(1, 0, 2)
    return _turn_back(result, side)


def _mitre(above: np.ndarray, beside: np.ndarray) -> np.ndarray:
    """Join two looks that meet in the top left corner, along a slanting line.

    The line follows the places where they look alike. Only what is empty in both
    stays empty.
    """
    rows, columns = above.shape[:2]
    line = np.arange(rows) * columns / rows
    band = max(columns // 5, 2)
    offsets = np.arange(-band, band + 1)
    places = np.clip(np.rint(line).astype(int)[:, None] + offsets, 0, columns - 1)
    down = np.arange(rows)[:, None]
    first, second = (
        picture[..., :3].astype(np.float32) * (picture[..., 3:] / 255)
        for picture in (above, beside)
    )
    gap = ((first - second) ** 2).sum(axis=2)
    gap = cv2.GaussianBlur(gap, (0, 0), 1.0)[down, places] + 1
    gap += (offsets / band) ** 2 * gap.mean()  # rather straight than far away
    path = places[np.arange(rows), cheapest_path(gap)]
    # 1 where the look from above belongs: to the right of the line.
    share = np.clip((np.arange(columns) - path[:, None]) / 2 + 0.5, 0, 1)[..., None]
    a, b = above[..., 3:] / 255, beside[..., 3:] / 255
    # Each covers the part where the other is empty.
    weight_a, weight_b = a * (1 - b * (1 - share)), b * (1 - a * share)
    total = weight_a + weight_b
    colour = above[..., :3] * weight_a + beside[..., :3] * weight_b
    result = np.zeros_like(above)
    result[..., :3] = np.rint(colour / np.maximum(total, 1e-6))
    result[..., 3] = np.rint(np.maximum(a, b)[..., 0] * 255)
    result[result[..., 3] == 0] = 0
    return result


# --- Versions ---


def _change(cells: Cells, across: float, down: float, mirrored: bool) -> Cells:
    """The same art in other places. Only pieces that repeat can slide."""
    if mirrored:
        order = (LAST, MIDDLE, FIRST, ONLY)  # a left end becomes a right end
        cells = [[row[kind][:, ::-1] for kind in order] for row in cells]
    height, width = cells[0][0].shape[:2]
    y, x = round(down * height), round(across * width)
    return [
        [
            np.roll(cell, (y if r == MIDDLE else 0, x if c == MIDDLE else 0), (0, 1))
            for c, cell in enumerate(row)
        ]
        for r, row in enumerate(cells)
    ]


def _like(cells: Cells, other: Cells) -> Cells:
    """Another picture's pieces, in the size and overall colour of the first one's."""
    height, width = cells[0][0].shape[:2]

    def typical(cell: np.ndarray) -> np.ndarray:
        solid = cell[..., 3] >= 128
        return cell[solid, :3].mean(axis=0) if solid.any() else np.zeros(3)

    result = []
    for row, other_row in zip(cells, other, strict=True):
        fitted = []
        for cell, new in zip(row, other_row, strict=True):
            alpha = new[..., 3:].astype(np.float32)
            premultiplied = np.concatenate([new[..., :3] * (alpha / 255), alpha], axis=2)
            small = cv2.resize(
                premultiplied, (width, height), interpolation=cv2.INTER_AREA
            )
            colour = small[..., :3] / np.maximum(small[..., 3:] / 255, 1e-4)
            colour += typical(cell) - typical(new)
            made = np.concatenate([colour, small[..., 3:]], axis=2)
            made = np.clip(np.rint(made), 0, 255).astype(np.uint8)
            made[made[..., 3] == 0] = 0
            fitted.append(made)
        result.append(fitted)
    return result


def _with_rim(first: np.ndarray, version: np.ndarray, around: Around) -> np.ndarray:
    """A version that looks like the first one wherever it touches a neighbour."""
    for side in SIDES:
        if side in around:
            length = len(_turn(first, side))
            fade = max(round(length * RIM_FADE), 4)
            version = _fade_in(first, version, side, RIM, fade)
    return version


def _surrounded(cells: Cells, around: Around, piece: np.ndarray) -> np.ndarray:
    """A piece among the neighbours it will have in the game."""
    empty = np.zeros_like(piece)
    edges = _edges(cells, around)
    middle = cells[MIDDLE][MIDDLE]
    rows = [
        [
            middle if "top_left" in around else empty,
            edges.get("top", empty),
            middle if "top_right" in around else empty,
        ],
        [edges.get("left", empty), piece, edges.get("right", empty)],
        [
            middle if "bottom_left" in around else empty,
            edges.get("bottom", empty),
            middle if "bottom_right" in around else empty,
        ],
    ]
    return np.concatenate([np.concatenate(row, axis=1) for row in rows])


def _depth(rgba: np.ndarray, side: str) -> int:
    """How far in from ``side`` until three quarters of the way across is solid."""
    solid = _turn(rgba, side)[..., 3] >= 128
    enough = solid.mean(axis=1) >= 0.75
    return min(int(enough.argmax()) if enough.any() else 0, len(solid) // 2 - 1)


def _insets(pixels: np.ndarray, size: Size) -> Guides:
    """Where most of the ground is solid, seen from each open side."""
    width, height = size

    def cell(row: int, column: int) -> np.ndarray:
        part = pixels[row * height : (row + 1) * height]
        return part[:, column * width : (column + 1) * width]

    return (
        _depth(cell(MIDDLE, FIRST), "left"),
        _depth(cell(FIRST, MIDDLE), "top"),
        _depth(cell(MIDDLE, LAST), "right"),
        _depth(cell(LAST, MIDDLE), "bottom"),
    )
