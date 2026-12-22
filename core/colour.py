"""Adjusting colours, by hand or to go with another picture."""

from __future__ import annotations

import cmath
import math
from dataclasses import dataclass, replace

import cv2
import numpy as np

MOST = 100  # sliders go from -100 to 100, where 0 changes nothing
LONGEST = 512  # measuring looks at no more rows and columns than about this
DARK, BRIGHT = 15.0, 97.0  # outlines and glints say little about a picture's colours


@dataclass(frozen=True)
class Look:
    """The overall colours of a picture, in Lab: lightness 0-100, green to red (``a``)
    and blue to yellow (``b``)."""

    light: float
    a: float
    b: float


@dataclass(frozen=True)
class ColourSettings:
    """Changes to an image's colours.

    ``match`` is the look to move towards, by ``amount`` percent. It is a copy, so
    later changes to the picture it came from (``match_name``) don't affect it. The
    sliders apply after that.
    """

    brightness: int = 0
    contrast: int = 0
    warmth: int = 0
    strength: int = 0  # how colourful; -100 is grey
    match: Look | None = None
    match_name: str = ""
    amount: int = 100

    @property
    def changes_nothing(self) -> bool:
        """Whether an image would stay exactly as it is."""
        matching = self.match is not None and self.amount > 0
        sliders = self.brightness, self.contrast, self.warmth, self.strength
        return not matching and not any(sliders)


def measure_look(rgba: np.ndarray) -> Look | None:
    """The overall colours of a cut-out image, or None if nothing is visible.

    Very dark and very bright parts are left out, unless there is little else. A black
    outline or a dark panel would otherwise count for more than the art around it.
    """
    step = max(max(rgba.shape[:2]) // LONGEST, 1)
    small = rgba[::step, ::step]
    visible = small[small[..., 3] >= 128][:, :3]
    if not len(visible):
        return None
    lab = _to_lab(visible[None])[0]
    telling = (lab[:, 0] >= DARK) & (lab[:, 0] <= BRIGHT)
    if telling.mean() >= 0.1:
        lab = lab[telling]
    a, b = lab[:, 1:].mean(axis=0)
    # Rounded, so that it is the same after being saved to a file.
    return Look(*(round(float(v), 3) for v in (np.median(lab[:, 0]), a, b)))


def adjust_colours(
    rgba: np.ndarray, settings: ColourSettings, own: Look | None = None
) -> np.ndarray:
    """Change the colours of a cut-out image. Its transparency stays as it is.

    Black stays black and white stays white, so outlines don't fade. ``own`` is the
    look to start from, for pictures of a set that must all change in the same way.
    By default it is measured from the image.
    """
    if settings.changes_nothing:
        return rgba
    own = own or measure_look(rgba)
    if own is None:
        return rgba
    lab = _to_lab(rgba[..., :3])
    light = np.clip(lab[..., 0] / 100, 0, 1)
    tint = lab[..., 1] + 1j * lab[..., 2]  # turning it changes the hue
    middle = min(max(own.light / 100, 0.02), 0.98)

    if settings.match is not None and settings.amount > 0:
        share = settings.amount / 100
        wanted = min(max(settings.match.light / 100, 0.02), 0.98)
        power = min(max(math.log(wanted) / math.log(middle), 0.5), 2.0) ** share
        light, middle = light**power, middle**power
        tint = _match_tint(tint, light, own, settings.match, share)
    if settings.brightness:
        power = 2.0 ** (-settings.brightness / MOST)
        light, middle = light**power, middle**power
    if settings.contrast:
        light = _spread(light, middle, 2.0 ** (settings.contrast / MOST))
    if settings.warmth:
        tint = tint + (6 + 25j) * (settings.warmth / MOST) * _not_black(light)
    if settings.strength:
        tint = tint * (1 + settings.strength / MOST)

    lab = np.stack([light * 100, tint.real, tint.imag], axis=2).astype(np.float32)
    rgb = np.clip(cv2.cvtColor(lab, cv2.COLOR_Lab2RGB), 0, 1)
    result = rgba.copy()
    seen = rgba[..., 3] > 0
    result[seen, :3] = np.rint(rgb[seen] * 255).astype(np.uint8)
    return result


def without_match(settings: ColourSettings) -> ColourSettings:
    """The same sliders, no longer following another picture."""
    return replace(settings, match=None, match_name="", amount=MOST)


def _to_lab(rgb: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(rgb.astype(np.float32) / 255, cv2.COLOR_RGB2Lab)


def _not_black(light: np.ndarray) -> np.ndarray:
    """How much colour each pixel can take on, so that outlines stay black."""
    return np.minimum(light / 0.3, 1)


def _spread(light: np.ndarray, middle: float, power: float) -> np.ndarray:
    """Move tones away from the middle one, or towards it if ``power`` is below 1."""
    below = middle * (np.minimum(light, middle) / middle) ** power
    above = 1 - (1 - middle) * (
        (1 - np.maximum(light, middle)) / (1 - middle)
    ) ** power
    return np.where(light < middle, below, above)


def _match_tint(
    tint: np.ndarray, light: np.ndarray, own: Look, wanted: Look, share: float
) -> np.ndarray:
    """Move the hue and colourfulness towards another picture's.

    Turning and scaling keeps grey parts grey, such as iron on a wooden frame. That
    says nothing for a picture that is grey overall, or has quite another colour, so
    those are tinted evenly instead.
    """
    mine, theirs = complex(own.a, own.b), complex(wanted.a, wanted.b)
    tinted = tint + (theirs - mine) * share * _not_black(light)
    if abs(mine) < 1e-6 or abs(theirs) < 1e-6:
        return tinted
    size, angle = cmath.polar(theirs / mine)
    size = min(max(size, 0.4), 2.5)
    trust = _ramp(abs(mine), 4, 12) * (1 - _ramp(abs(math.degrees(angle)), 40, 80))
    turned = tint * cmath.rect(size**share, angle * share)
    return trust * turned + (1 - trust) * tinted


def _ramp(value: float, start: float, end: float) -> float:
    return min(max((value - start) / (end - start), 0.0), 1.0)
