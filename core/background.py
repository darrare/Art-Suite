"""Removing flat, near-flat or painted-checkerboard backgrounds."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

# RGB distance covered by one step of the 0-100 tolerance setting.
TOLERANCE_STEP = 4.41
# How far from the background an edge pixel can still contain some of it.
# Measured on real Gemini art: 3 loses more of thin and grey parts than it gains.
EDGE_WIDTH = 2
# JPEG files smear colour, but not brightness, about this far past the edge.
TINT_WIDTH = 6
TINT_STRENGTH = 1.0
TINT_FLOOR = 0.0  # stop at neutral, so yellow parts don't turn green
# Background colours closer than this, such as the two greys of a checkerboard,
# also match the blends between them.
BLEND_DISTANCE = 150.0


@dataclass(frozen=True)
class BackgroundSettings:
    """How to remove the background.

    Attributes:
        colours: background colours as ``#RRGGBB``. Empty means leave it alone.
        tolerance: 0-100, how far a pixel may be from those colours.
        softness: 0-100. 0 is a hard edge, 50 keeps the drawn edge, and higher
            values fade inwards.
        spill: 0-100, how much background tint to take out of the edges.
        connected_only: only remove matching areas that touch the image border.
        holes: ``(x, y)`` points inside enclosed areas to remove as well.
    """

    colours: tuple[str, ...] = ()
    tolerance: int = 15
    softness: int = 50
    spill: int = 100
    connected_only: bool = True
    holes: tuple[tuple[int, int], ...] = ()


def hex_to_rgb(colour: str) -> tuple[int, int, int]:
    """Convert ``#RRGGBB`` to three numbers."""
    return int(colour[1:3], 16), int(colour[3:5], 16), int(colour[5:7], 16)


def sample_colour(rgba: np.ndarray, x: int, y: int) -> str | None:
    """Typical colour around a point, or None if it is already see-through."""
    patch = rgba[max(y - 2, 0) : y + 3, max(x - 2, 0) : x + 3].reshape(-1, 4)
    return _typical_colour(patch[patch[:, 3] > 0, :3])


def suggest_colours(rgba: np.ndarray, requested: str | None) -> tuple[str, ...]:
    """Starting background colours for a newly opened image.

    If most of the image's border is close to the colour the prompt asked for,
    this is the border's actual colour. Otherwise it is empty, so that images
    without that background are left alone.
    """
    if requested is None:
        return ()
    border = np.concatenate([rgba[0], rgba[-1], rgba[:, 0], rgba[:, -1]])
    difference = border[:, :3].astype(np.float32) - hex_to_rgb(requested)
    close = (np.linalg.norm(difference, axis=1) < 100) & (border[:, 3] == 255)
    if close.mean() < 0.6:
        return ()
    colour = _typical_colour(border[close, :3])
    return (colour,) if colour else ()


def can_remove_at(
    rgba: np.ndarray, settings: BackgroundSettings, x: int, y: int
) -> bool:
    """Whether the spot matches the background, so it can be used as a hole."""
    if not settings.colours:
        return False
    patch = rgba[max(y - 2, 0) : y + 3, max(x - 2, 0) : x + 3]
    return bool(_matches(patch, settings).any())


def remove_background(rgba: np.ndarray, settings: BackgroundSettings) -> np.ndarray:
    """Return a copy of an RGBA image with its background made transparent.

    Edge pixels are a mix of subject and background. Each one is split back into
    the two, which gives its transparency and its colour without the tint.
    Transparency already in the image is kept.
    """
    result = rgba.copy()
    if not settings.colours:
        return result
    opaque = rgba[..., 3] > 0
    candidates = _matches(rgba, settings) | ~opaque
    if settings.connected_only:
        candidates = _connected_areas(candidates, settings.holes)
    removed = candidates & opaque
    if not removed.any():
        return result

    alpha = np.where(removed, 0.0, 1.0).astype(np.float32)
    band = _grow(removed, EDGE_WIDTH) & ~removed & opaque
    if band.any():
        share, clean = _split_edge(rgba, removed, band, opaque)
        alpha[band] = share
        original = rgba[..., :3].astype(np.float32)
        cleaned = original.copy()
        cleaned[band] = clean
        cleaned = _remove_smeared_tint(cleaned, original, removed, opaque)
        mixed = original + (cleaned - original) * (settings.spill / 100)
        kept = opaque & ~removed
        result[kept, :3] = np.clip(np.rint(mixed[kept]), 0, 255).astype(np.uint8)

    alpha = _apply_softness(alpha, settings.softness)
    final = np.rint(alpha * rgba[..., 3]).astype(np.uint8)
    result[..., 3] = final
    result[(final == 0) & opaque] = 0
    return result


def _typical_colour(pixels: np.ndarray) -> str | None:
    if len(pixels) == 0:
        return None
    red, green, blue = np.rint(np.median(pixels, axis=0)).astype(int)
    return f"#{red:02X}{green:02X}{blue:02X}"


def _matches(rgba: np.ndarray, settings: BackgroundSettings) -> np.ndarray:
    """Pixels within tolerance of a background colour, or of a blend of two."""
    rgb = rgba[..., :3].astype(np.float32)
    colours = [np.array(hex_to_rgb(c), np.float32) for c in settings.colours]
    limit = (settings.tolerance * TOLERANCE_STEP) ** 2
    result = np.zeros(rgb.shape[:2], dtype=bool)
    for index, colour in enumerate(colours):
        offset = rgb - colour
        result |= np.einsum("...i,...i", offset, offset) <= limit
        for other in colours[index + 1 :]:
            line = other - colour
            length = float(line @ line)
            if not 0 < length <= BLEND_DISTANCE**2:
                continue
            position = np.clip(offset @ line / length, 0, 1)
            gap = offset - position[..., None] * line
            result |= np.einsum("...i,...i", gap, gap) <= limit
    return result


def _connected_areas(
    mask: np.ndarray, holes: tuple[tuple[int, int], ...]
) -> np.ndarray:
    """Keep the parts of a mask that touch the border or contain a hole point."""
    count, labels = cv2.connectedComponents(mask.astype(np.uint8), connectivity=4)
    keep = np.zeros(count, dtype=bool)
    for edge in (labels[0], labels[-1], labels[:, 0], labels[:, -1]):
        keep[edge] = True
    height, width = mask.shape
    for x, y in holes:
        if 0 <= x < width and 0 <= y < height:
            keep[labels[max(y - 2, 0) : y + 3, max(x - 2, 0) : x + 3]] = True
    keep[0] = False  # label 0 is everything outside the mask
    return keep[labels]


def _grow(mask: np.ndarray, radius: int) -> np.ndarray:
    size = 2 * radius + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
    return cv2.dilate(mask.astype(np.uint8), kernel).astype(bool)


def _nearest_colour(
    rgb: np.ndarray, source: np.ndarray, where: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """For each ``where`` pixel, the locally averaged colour of the nearest
    ``source`` pixel, and the distance to it."""
    weights = source.astype(np.float32)
    total = cv2.blur(rgb * weights[..., None], (3, 3))
    average = total / np.maximum(cv2.blur(weights, (3, 3)), 1e-6)[..., None]
    distance, labels = cv2.distanceTransformWithLabels(
        (~source).astype(np.uint8),
        cv2.DIST_L2,
        cv2.DIST_MASK_5,
        labelType=cv2.DIST_LABEL_PIXEL,
    )
    by_label = np.zeros((labels.max() + 1, 3), np.float32)
    by_label[labels[source]] = average[source]
    return by_label[labels[where]], distance[where]


def _split_edge(
    rgba: np.ndarray, removed: np.ndarray, band: np.ndarray, opaque: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    """Split edge pixels into subject and background.

    Returns the subject's share of each pixel (0-1) and its colour on its own.
    """
    rgb = rgba[..., :3].astype(np.float32)
    pixels = rgb[band]
    behind, _ = _nearest_colour(rgb, removed, band)
    offset = pixels - behind

    # Fallback for parts too thin to have a solid middle: compare each pixel with
    # the least background-like pixel beside it.
    contrast = np.zeros(band.shape, np.float32)
    contrast[band] = np.linalg.norm(offset, axis=1)
    strongest = cv2.dilate(contrast, np.ones((5, 5), np.uint8))[band]
    share = contrast[band] / np.maximum(strongest, 1.0)
    subject = behind + offset / np.maximum(share, 0.05)[:, None]

    solid = opaque & ~removed & ~band
    if solid.any():
        inside, distance = _nearest_colour(rgb, solid, band)
        line = inside - behind
        length = np.einsum("ij,ij->i", line, line)
        usable = (distance <= 2 * EDGE_WIDTH + 2) & (length > 30**2)
        position = np.einsum("ij,ij->i", offset, line) / np.maximum(length, 1.0)
        # Pixels that aren't a mix of the two are details of the subject.
        gap = np.linalg.norm(offset - position[:, None] * line, axis=1)
        position = np.clip(position, 0, 1)
        position += (1 - position) * np.clip((gap - 40) / 60, 0, 1)
        share = np.where(usable, position, share)
        subject = np.where(usable[:, None], inside, subject)

    share = np.clip(share, 0, 1).astype(np.float32)
    clean = behind + offset / np.maximum(share, 0.05)[:, None]
    # Nearly clear pixels hold too little of the subject to recover its colour.
    trust = np.clip((share - 0.2) / 0.4, 0, 1)[:, None]
    return share, np.clip(clean * trust + subject * (1 - trust), 0, 255)


def _remove_smeared_tint(
    cleaned: np.ndarray, original: np.ndarray, removed: np.ndarray, opaque: np.ndarray
) -> np.ndarray:
    """Take out background tint that is stronger near the edge than further in.

    Parts of the subject that share the background's hue all the way through,
    such as purple crystals on magenta, are left as they are.
    """
    zone = _grow(removed, TINT_WIDTH) & ~removed & opaque
    deep = opaque & ~removed & ~zone
    if not zone.any() or not deep.any():
        return cleaned
    backdrop = np.median(original[removed], axis=0)
    hue = backdrop - backdrop.mean()
    strength = float(np.linalg.norm(hue))
    if strength < 40:  # grey backgrounds have no tint to leave behind
        return cleaned
    hue /= strength

    tint = cleaned @ hue
    weights = deep.astype(np.float32)
    reach = (4 * TINT_WIDTH + 1,) * 2
    total = cv2.blur(weights, reach)[zone]
    typical = cv2.blur(tint * weights, reach)[zone] / np.maximum(total, 1e-6)
    typical = np.maximum(typical, TINT_FLOOR)
    excess = np.where(total > 0.02, np.maximum(tint[zone] - typical, 0), 0)
    result = cleaned.copy()
    result[zone] -= (excess * TINT_STRENGTH)[:, None] * hue
    return result


def _apply_softness(alpha: np.ndarray, softness: int) -> np.ndarray:
    if softness == 0:
        return (alpha >= 0.5).astype(np.float32)
    if softness < 50:
        return np.clip((alpha - 0.5) * (50 / softness) + 0.5, 0, 1)
    if softness == 50:
        return alpha
    blurred = cv2.GaussianBlur(alpha, (0, 0), (softness - 50) / 50 * 3)
    return np.minimum(alpha, np.clip(2 * blurred - 1, 0, 1))
