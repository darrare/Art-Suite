"""Tests for keeping finished work in memory."""

from __future__ import annotations

import numpy as np

from core.keep import Keep, identity
from core.sheet import Piece


def picture(size: int = 100) -> np.ndarray:
    return np.zeros(size, np.uint8)


def test_what_was_unused_for_longest_goes_first() -> None:
    keep = Keep(250)
    first, second, third = picture(), picture(), picture()
    keep.put("first", first)
    keep.put("second", second)
    assert keep.get("first") is first
    keep.put("third", third)
    assert keep.get("second") is None
    assert keep.get("first") is first and keep.get("third") is third
    keep.clear()
    assert keep.get("first") is None


def test_the_newest_stays_even_if_it_is_too_large() -> None:
    keep = Keep(50)
    keep.put("small", picture(10))
    large = picture()
    keep.put("large", large)
    assert keep.get("large") is large and keep.get("small") is None


def test_shared_pictures_count_once_and_are_found_inside_other_things() -> None:
    keep, shared = Keep(150), picture()
    keep.put(1, [Piece(shared)])
    keep.put(2, ({"walk": shared}, "text"))
    assert keep.get(1) and keep.get(2)
    keep.put(3, (Piece(picture()),))
    assert keep.get(1) is None and keep.get(2) is None and keep.get(3)


def test_identity_tells_equal_pictures_apart() -> None:
    first, second = picture(), picture()
    assert identity(("a", (first, 1))) == identity(("a", (first, 1)))
    assert identity(("a", (first, 1))) != identity(("a", (second, 1)))
    assert hash(identity((first, None))) == hash(identity((first, None)))
