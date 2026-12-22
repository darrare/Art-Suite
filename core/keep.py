"""Finished work that is kept in memory, so that it needn't be done again."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Hashable, Iterator
from dataclasses import fields, is_dataclass
from threading import Lock
from typing import Any

import numpy as np


class Keep:
    """Remembers values up to a total size, and drops the ones unused for longest.

    Only pictures count towards the size, and one that several values share counts
    once. The newest value always stays. Kept pictures must not be changed.
    """

    def __init__(self, most_bytes: int) -> None:
        self._most = most_bytes
        self._values: OrderedDict[Hashable, tuple[Any, dict[int, int]]] = OrderedDict()
        self._lock = Lock()

    def get(self, key: Hashable) -> Any | None:
        """What was kept under this key, or None."""
        with self._lock:
            if key not in self._values:
                return None
            self._values.move_to_end(key)
            return self._values[key][0]

    def put(self, key: Hashable, value: Any) -> None:
        """Keep a value, and make room for it.

        If the key has the ``id`` of something, the value must hold on to that thing.
        Otherwise the same number could come to mean something else.
        """
        sizes = {id(picture): picture.nbytes for picture in _pictures(value)}
        with self._lock:
            self._values[key] = (value, sizes)
            self._values.move_to_end(key)
            while len(self._values) > 1 and self._size() > self._most:
                self._values.popitem(last=False)

    def clear(self) -> None:
        """Forget everything."""
        with self._lock:
            self._values.clear()

    def _size(self) -> int:
        every: dict[int, int] = {}
        for _, sizes in self._values.values():
            every.update(sizes)
        return sum(every.values())


def identity(value: Any) -> Hashable:
    """A key for a value with pictures in it, which are the same only if identical."""
    if isinstance(value, np.ndarray):
        return "picture", id(value)
    if isinstance(value, tuple):
        return tuple(identity(part) for part in value)
    return value


def _pictures(value: Any) -> Iterator[np.ndarray]:
    if isinstance(value, np.ndarray):
        yield value
    elif isinstance(value, dict):
        for part in value.values():
            yield from _pictures(part)
    elif isinstance(value, (list, tuple)):
        for part in value:
            yield from _pictures(part)
    elif is_dataclass(value):
        for field in fields(value):
            yield from _pictures(getattr(value, field.name))
