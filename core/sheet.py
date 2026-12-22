"""Splitting one sheet into separate images with a grid."""

from __future__ import annotations

from dataclasses import dataclass, replace

import cv2
import numpy as np

from core.background import BackgroundSettings, remove_background
from core.character import Character
from core.frame import Guides
from core.terrain import Terrain

MAX_CELLS = 16  # rows or columns
GAP = 4  # pixels between images in the combined preview
Box = tuple[int, int, int, int]


@dataclass(frozen=True)
class SheetSettings:
    """How to cut a sheet up.

    Attributes:
        enabled: whether to split the image at all.
        rows: number of rows.
        columns: number of columns.
        offset_x: pixels to move the grid right, or left if negative.
        offset_y: pixels to move the grid down, or up if negative.
        inset: pixels to ignore around the inside of each cell.
    """

    enabled: bool = False
    rows: int = 4
    columns: int = 4
    offset_x: int = 0
    offset_y: int = 0
    inset: int = 0


@dataclass(frozen=True)
class Piece:
    """One image to save. ``number`` counts cells from 1, or is None if unsplit.

    ``pixels`` is None for an empty cell. ``is_cut`` means the artwork runs into
    the edge of its cell, so part of it is probably missing. Frames also carry the
    ``guides`` they stretch by and the ``angle`` they were turned, and a bar's frame
    the ``opening`` its fill goes in, as distances from its edges. ``drawn`` is the
    size in pixels that pixel art turned out to be drawn at. Platform pieces carry
    the finished ``terrain``, and poses the whole ``character``.
    """

    pixels: np.ndarray | None
    number: int | None = None
    is_cut: bool = False
    guides: Guides | None = None
    angle: float = 0.0
    opening: Guides | None = None
    drawn: tuple[int, int] | None = None
    terrain: Terrain | None = None
    character: Character | None = None


def cell_boxes(settings: SheetSettings, width: int, height: int) -> list[Box]:
    """Left, top, right and bottom of every cell, row by row."""

    def edges(count: int, length: int, offset: int) -> list[int]:
        return [round(i * length / count) + offset for i in range(count + 1)]

    across = edges(settings.columns, width, settings.offset_x)
    down = edges(settings.rows, height, settings.offset_y)
    boxes = []
    for row in range(settings.rows):
        for column in range(settings.columns):
            left = min(max(across[column] + settings.inset, 0), width)
            top = min(max(down[row] + settings.inset, 0), height)
            right = min(max(across[column + 1] - settings.inset, left), width)
            bottom = min(max(down[row + 1] - settings.inset, top), height)
            boxes.append((left, top, right, bottom))
    return boxes


def split_sheet(cut: np.ndarray, settings: SheetSettings) -> list[Piece]:
    """Cut a sheet, whose background is already clear, into its cells."""
    height, width = cut.shape[:2]
    pieces = []
    for number, box in enumerate(cell_boxes(settings, width, height), start=1):
        left, top, right, bottom = box
        cell = cut[top:bottom, left:right]
        solid = cell[..., 3] >= 128
        # A few stray pixels are leftovers, not a picture.
        if solid.sum() < max(solid.size * 0.002, 4):
            pieces.append(Piece(None, number))
            continue
        rim = (solid[0], solid[-1], solid[:, 0], solid[:, -1])
        pieces.append(Piece(cell, number, any(side.any() for side in rim)))
    return pieces


def guess_grid(
    rgba: np.ndarray, background: BackgroundSettings
) -> tuple[int, int] | None:
    """Rows and columns if an image looks like a sheet, otherwise None.

    It is a sheet if empty gaps run right across it, both between rows and
    between columns. If no background colour is known yet, it is guessed from the
    image's border.
    """
    if not background.colours:
        background = replace(background, colours=_border_colours(rgba))
    height, width = rgba.shape[:2]
    scale = min(256 / max(width, height), 1)
    small = cv2.resize(rgba, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    solid = remove_background(small, background)[..., 3] > 128
    rows, columns = (_count_runs(solid.any(axis=axis)) for axis in (1, 0))
    if not (2 <= rows <= MAX_CELLS and 2 <= columns <= MAX_CELLS):
        return None
    return rows, columns


def contact_sheet(pieces: list[Piece], columns: int) -> np.ndarray:
    """All finished pieces in one picture, laid out as they were on the sheet."""
    sizes = [piece.pixels.shape for piece in pieces if piece.pixels is not None]
    height = max((size[0] for size in sizes), default=1)
    width = max((size[1] for size in sizes), default=1)
    rows = -(-len(pieces) // columns)
    result = np.zeros(
        (rows * (height + GAP) - GAP, columns * (width + GAP) - GAP, 4), np.uint8
    )
    for index, piece in enumerate(pieces):
        if piece.pixels is not None:
            top = index // columns * (height + GAP)
            left = index % columns * (width + GAP)
            tall, wide = piece.pixels.shape[:2]
            result[top : top + tall, left : left + wide] = piece.pixels
    return result


def _border_colours(rgba: np.ndarray) -> tuple[str, ...]:
    """The one or two colours that make up most of the border, if any do."""
    border = np.concatenate([rgba[0], rgba[-1], rgba[:, 0], rgba[:, -1]])
    border = border[border[:, 3] == 255][:, :3]
    if len(border) == 0:
        return ()
    groups, index, counts = np.unique(
        border // 16, axis=0, return_inverse=True, return_counts=True
    )
    top = np.argsort(-counts, kind="stable")[:2]
    if counts[top].sum() < 0.6 * len(border):
        return ()  # a texture or a scene, not a plain background
    middles = [np.median(border[index.reshape(-1) == i], axis=0) for i in top]
    return tuple("#{:02X}{:02X}{:02X}".format(*m.astype(int)) for m in middles)


def _count_runs(line: np.ndarray, shortest: int = 5) -> int:
    edges = np.flatnonzero(np.diff(np.concatenate([[0], line.astype(np.int8), [0]])))
    return int(((edges[1::2] - edges[::2]) >= shortest).sum())
