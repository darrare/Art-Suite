"""Drawing a coloured border around a subject."""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from core.background import hex_to_rgb

MAX_WIDTH = 32


@dataclass(frozen=True)
class OutlineSettings:
    """A border of ``width`` pixels in the finished asset. 0 means none."""

    width: int = 0
    colour: str = "#000000"


def add_outline(
    rgba: np.ndarray, settings: OutlineSettings, hard_edges: bool
) -> np.ndarray:
    """Draw a border behind the subject, following its shape.

    ``hard_edges`` keeps every pixel fully solid or clear, for pixel art.
    The border needs empty room around the subject; the image doesn't grow.
    """
    if settings.width <= 0:
        return rgba
    alpha = rgba[..., 3]
    reach = settings.width + 1
    offsets = np.arange(-reach, reach + 1)
    distance = np.hypot(*np.meshgrid(offsets, offsets))
    if hard_edges:
        kernel = (distance <= settings.width + 0.3).astype(np.uint8)
        spread = cv2.dilate(alpha, kernel).astype(np.float32)
    else:
        # Softer copies of the brush's rim give the border a smooth edge.
        brush = np.clip(settings.width + 1 - distance, 0, 1)
        spread = np.zeros(alpha.shape, np.float32)
        for level in (1.0, 0.75, 0.5, 0.25):
            kernel = (brush >= level).astype(np.uint8)
            spread = np.maximum(spread, cv2.dilate(alpha, kernel) * level)

    # Put the subject on top of the border.
    subject = alpha.astype(np.float32) / 255
    border = spread / 255 * (1 - subject)
    total = subject + border
    colour = rgba[..., :3] * subject[..., None]
    colour += np.array(hex_to_rgb(settings.colour), np.float32) * border[..., None]
    result = np.zeros_like(rgba)
    result[..., :3] = np.clip(
        np.rint(colour / np.maximum(total, 1e-6)[..., None]), 0, 255
    )
    result[..., 3] = np.rint(np.clip(total, 0, 1) * 255)
    return result
