"""Finding the pixels that an image was drawn with.

Gemini's pixel art is a large picture of squares that vary in size and drift out of
line, so no even grid fits it. Following the edges between the squares does.

The idea of walking from edge to edge comes from Sprite Fusion Pixel Snapper,
Copyright (c) 2025 Hugo Duprez, MIT License:
https://github.com/Hugo-Dz/spritefusion-pixel-snapper
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

SMALLEST = 4.0  # source pixels per square; smaller ones can't be told from detail
FEWEST = 8  # squares across the image
NOISE = 12  # colour steps up to this are grain or JPEG marks, not edges
REACH = 0.35  # how far from its expected place an edge may be, in squares
CLEAR_ENOUGH = 0.55  # see _score; painted art reaches 0.4, blurry pixel art 0.7


@dataclass(frozen=True)
class Grid:
    """Where the squares of an image begin and end, including its two ends."""

    across: tuple[int, ...]
    down: tuple[int, ...]

    @property
    def size(self) -> tuple[int, int]:
        """How many squares wide and high the image is."""
        return len(self.across) - 1, len(self.down) - 1


def find_grid(rgba: np.ndarray) -> Grid | None:
    """Find the squares an image is drawn with, or None if it isn't pixel art.

    The image must already be trimmed to its subject.
    """
    height, width = rgba.shape[:2]
    largest = min(width, height) / FEWEST
    if largest < SMALLEST:
        return None
    # Multiplying by alpha makes the subject's outer edge count, whatever colour
    # is hidden behind it.
    seen = rgba.astype(np.int32)
    seen[..., :3] = seen[..., :3] * seen[..., 3:] // 255
    profiles = (_profile(seen), _profile(seen.transpose(1, 0, 2)))
    if min(profile.sum() for profile in profiles) == 0:
        return None

    count = int(np.log(largest / SMALLEST) / np.log(1.04)) + 1
    best, found = CLEAR_ENOUGH, None
    for step in np.geomspace(SMALLEST, largest, count):
        cuts = [_walk(profile, step) for profile in profiles]
        score = min(
            _score(profile, edges, step)
            for profile, edges in zip(profiles, cuts, strict=True)
        )
        if score > best:
            best, found = score, step
    if found is None:
        return None
    across, down = (_best_cuts(profile, found) for profile in profiles)
    return Grid(across, down)


def _profile(seen: np.ndarray) -> np.ndarray:
    """How strong the edges are at each position across the image."""
    steps = np.abs(np.diff(seen, axis=1)).max(axis=2)
    steps[steps <= NOISE] = 0
    # Outlines are far stronger than other edges, but no better at showing a grid.
    total = np.minimum(steps, 64).sum(axis=0).astype(np.float64)
    return np.concatenate([[0], total, [0]])


def _walk(profile: np.ndarray, step: float) -> list[int]:
    """Go from the strongest edge to both ends, one square at a time."""
    end = len(profile) - 1
    window = max(step * REACH, 1.0)
    faint = profile.mean() * 0.5
    start = int(profile.argmax())
    cuts = [start]
    for direction in (1, -1):
        place = float(start)
        while True:
            place += direction * step
            if not step / 2 < place < end - step / 2:
                break  # what is left over belongs to the last square
            first = max(int(np.ceil(place - window)), 1)
            near = profile[first : int(place + window) + 1]
            strongest = int(near.argmax())
            if near[strongest] > faint:
                place = float(first + strongest)
            cuts.append(round(place))
    # The strongest edge may itself be the end, or a sliver away from it.
    inner = {cut for cut in cuts if step / 2 <= cut <= end - step / 2}
    return [0, *sorted(inner), end]


def _best_cuts(profile: np.ndarray, step: float) -> tuple[int, ...]:
    """The cuts that explain the most edges while keeping squares near ``step`` wide.

    Unlike ``_walk``, this weighs all cuts together, so one odd square can't throw
    off its neighbours.
    """
    end = len(profile) - 1
    # Only the middle of a blurred edge counts, or it could be cut twice.
    top = (profile[1:-1] > profile[:-2]) & (profile[1:-1] >= profile[2:])
    peaks = np.concatenate([[0], profile[1:-1] * top, [0]])
    typical = np.median(peaks[peaks > profile.mean()])
    # A cut where there is no edge costs a little, and one on a clear edge pays.
    gain = np.minimum(peaks / typical, 1) - 0.25
    least, most = max(round(step * 0.4), 2), round(step * 1.7)
    widths = np.arange(most, least - 1, -1)
    cost = (widths / step - 1) ** 2
    total = np.full(end + 1, -np.inf)
    total[0] = 0
    before = np.zeros(end + 1, int)
    for place in range(least, end + 1):
        skip = max(most - place, 0)  # widths that would start outside the image
        options = total[place - widths[skip:]] - cost[skip:]
        choice = int(options.argmax())
        total[place] = options[choice] + gain[place]
        before[place] = place - widths[skip + choice]
    cuts = [end]
    while cuts[-1] > 0:
        cuts.append(int(before[cuts[-1]]))
    return tuple(reversed(cuts))


def _score(profile: np.ndarray, cuts: list[int], step: float) -> float:
    """How well squares explain the image, where 1 is perfect.

    Two things have to hold: squares are flat inside, compared with the edges between
    them, and few edges lie anywhere else. The first rules out squares that are too
    small, whose extra edges show nothing. The second rules out skipped ones.
    """
    reach = max(round(step * 0.15), 1)
    places = np.array(cuts)
    total = np.concatenate([[0], np.cumsum(profile)])
    widths = np.diff(places)
    first = places[:-1] + np.ceil(widths * 0.35).astype(int)
    last = np.maximum(places[:-1] + (widths * 0.65).astype(int), first)
    inside = (total[last + 1] - total[first]) / (last + 1 - first)
    clear, near = [], np.zeros(len(profile), bool)
    for cut in cuts:
        near[max(cut - reach, 0) : cut + reach + 1] = True
    for i, cut in enumerate(cuts[1:-1]):
        edge = profile[max(cut - reach, 0) : cut + reach + 1].max()
        clear.append(1 - min((inside[i] + inside[i + 1]) / 2 / edge, 1) if edge else 0)
    explained = profile[near].sum() / profile.sum()
    return float(np.mean(clear) * explained) if clear else 0.0
