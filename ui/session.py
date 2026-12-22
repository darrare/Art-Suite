"""The image being worked on: its steps, undo history and live preview."""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal

from core.background import BackgroundSettings
from core.resize import OutputSpec
from core.sheet import Piece, contact_sheet
from core.steps import (
    History,
    Shared,
    Steps,
    apply_steps,
    cut_out,
    finish,
    share_layout,
)
from core.terrain import Stopped

PREVIEW_DELAY_MS = 50


@dataclass(frozen=True, eq=False)
class Related:
    """Other pictures that the open one has to go with.

    ``others`` are the rest of a matched set in order, with the open image left out
    of position ``index``. ``partner`` is the fill that goes in a bar's frame.
    ``extra`` are other pictures of the same platform by name, or None if missing.
    """

    others: tuple[tuple[np.ndarray, BackgroundSettings], ...] = ()
    index: int = 0
    partner: tuple[np.ndarray, Steps, OutputSpec] | None = None
    extra: tuple[tuple[str, tuple[np.ndarray, BackgroundSettings] | None], ...] = ()


class ImageSession(QObject):
    """Recomputes the result off the UI thread whenever the steps change."""

    steps_changed = Signal()
    result_ready = Signal()
    failed = Signal(str)
    _finished = Signal(int, object, object, str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.source: np.ndarray | None = None
        self.cut: np.ndarray | None = None  # full size, background removed
        self.result: np.ndarray | None = None  # the finished asset, or all of them
        self.pieces: list[Piece] = []  # what would be saved
        self.partner: Piece | None = None  # the finished fill of a bar's frame
        self.spec = OutputSpec()
        self._related = Related()
        # Used by the worker only: finished work on related pictures.
        self._other_cuts: list[tuple[np.ndarray, BackgroundSettings, np.ndarray]] = []
        self._partner_made: tuple[object, Piece | None] = (None, None)
        self._cut_for: tuple[int, BackgroundSettings] | None = None
        self._start = Steps()
        self._history = History(self._start)
        self._latest = 0  # number of the newest request; older results are dropped
        self._result_number = -1  # the request that ``result`` belongs to
        self._busy = False
        self._waiting = False
        self._pool = ThreadPoolExecutor(max_workers=1)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(PREVIEW_DELAY_MS)
        self._timer.timeout.connect(self._start_job)
        self._finished.connect(self._job_done)

    @property
    def steps(self) -> Steps:
        """The steps in use."""
        return self._history.current

    @property
    def start(self) -> Steps:
        """The steps this image began with, which Reset returns to."""
        return self._start

    @property
    def is_working(self) -> bool:
        """Whether a newer result is on its way."""
        return self.source is not None and self._result_number != self._latest

    @property
    def can_undo(self) -> bool:
        """Whether there is a change to undo."""
        return self.source is not None and self._history.can_undo

    @property
    def can_redo(self) -> bool:
        """Whether there is an undone change to bring back."""
        return self.source is not None and self._history.can_redo

    def open(
        self, source: np.ndarray, start: Steps, saved: Steps | None, spec: OutputSpec
    ) -> None:
        """Begin work on an image. Reset returns to ``start``."""
        self.source = source
        self.cut = None
        self.result = None
        self.pieces = []
        self.partner = None
        self._related = Related()
        self.spec = spec
        self._start = start
        self._history = History(start if saved is None else saved)
        self._changed()

    def set_related(self, related: Related) -> None:
        """Say which other pictures the open image has to match."""
        self._related = related
        if self.source is not None:
            self._changed()

    def close_image(self) -> None:
        """Stop working on the current image."""
        self.source = None
        self.cut = None
        self.result = None
        self.pieces = []
        self.partner = None
        self._related = Related()
        self._history = History(Steps())
        self._latest += 1
        self._timer.stop()
        self.steps_changed.emit()

    def change(self, steps: Steps, merge_key: str | None = None) -> None:
        """Use new steps, as one undoable change."""
        if self.source is not None and steps != self.steps:
            self._history.push(steps, merge_key)
            self._changed()

    def set_spec(self, spec: OutputSpec) -> None:
        """Follow a changed asset type or project setting. Not an undo step."""
        if spec != self.spec:
            self.spec = spec
            if self.source is not None:
                self._changed()

    def end_merge(self) -> None:
        """Finish a slider drag, so the next one is undone separately."""
        self._history.end_merge()

    def undo(self) -> None:
        """Undo the last change."""
        if self.can_undo:
            self._history.undo()
            self._changed()

    def redo(self) -> None:
        """Bring back the last undone change."""
        if self.can_redo:
            self._history.redo()
            self._changed()

    def final_pieces(self) -> list[Piece]:
        """What the current steps give, even if the preview isn't ready yet."""
        if self.source is None or self._result_number == self._latest:
            return self.pieces
        shared = None
        if self._related.extra:
            shared = Shared(
                extra=tuple(
                    (name, found and cut_out(found[0], Steps(found[1])))
                    for name, found in self._related.extra
                )
            )
        return apply_steps(self.source, self.steps, self.spec, shared)

    def shut_down(self) -> None:
        """Wait for background work to end before the app closes."""
        self._timer.stop()
        self._latest += 1
        self._pool.shutdown(wait=True)

    def _changed(self) -> None:
        self._latest += 1
        self._timer.start()
        self.steps_changed.emit()

    def _start_job(self) -> None:
        if self.source is None:
            return
        if self._busy:
            self._waiting = True  # only the newest settings are worth running
            return
        self._busy = True
        self._pool.submit(
            self._run,
            self._latest,
            self.source,
            self.cut,
            self.steps,
            self.spec,
            self._related,
        )

    def _run(
        self,
        number: int,
        source: np.ndarray,
        cut: np.ndarray | None,
        steps: Steps,
        spec: OutputSpec,
        related: Related,
    ) -> None:
        result, problem = None, ""
        try:
            # Removing the background is the slow part, so reuse it if it's current.
            key = (id(source), steps.background)
            if cut is None or self._cut_for != key:
                cut = cut_out(source, steps)
            shared = None
            if related.others and not steps.sheet.enabled:
                cuts = self._cut_others(related.others)
                cuts.insert(related.index, cut)
                shared = share_layout(cuts, related.index, steps, spec)
            if related.extra:
                shared = Shared(extra=self._cut_extra(related))
            pieces = finish(
                cut, steps, spec, shared, stop=lambda: number != self._latest
            )
            partner = self._finish_partner(related)
            if steps.sheet.enabled:
                picture = contact_sheet(pieces, steps.sheet.columns)
            else:
                picture = pieces[0].pixels
            result = (picture, pieces, partner)
        except Stopped:
            pass  # newer settings are waiting
        except Exception as error:  # noqa: BLE001 - shown to the user instead
            problem = f"{type(error).__name__}: {error}"
        self._finished.emit(number, (key, cut), result, problem)

    def _cut_extra(self, related: Related) -> tuple[tuple[str, np.ndarray | None], ...]:
        found = [picture for _, picture in related.extra if picture is not None]
        cuts = iter(self._cut_others(found))
        return tuple(
            (name, None if picture is None else next(cuts))
            for name, picture in related.extra
        )

    def _cut_others(
        self, others: Sequence[tuple[np.ndarray, BackgroundSettings]]
    ) -> list[np.ndarray]:
        kept = []
        for source, background in others:
            made = next(
                (
                    old[2]
                    for old in self._other_cuts
                    if old[0] is source and old[1] == background
                ),
                None,
            )
            if made is None:
                made = cut_out(source, Steps(background))
            kept.append((source, background, made))
        self._other_cuts = kept
        return [made for _, _, made in kept]

    def _finish_partner(self, related: Related) -> Piece | None:
        if related.partner is None:
            return None
        if self._partner_made[0] is not related.partner:
            piece = apply_steps(*related.partner)[0]
            self._partner_made = (related.partner, piece)
        return self._partner_made[1]

    def _job_done(
        self, number: int, made: object, result: object, problem: str
    ) -> None:
        self._busy = False
        if self._waiting:
            self._waiting = False
            self._start_job()
        if number != self._latest:
            return
        if problem:
            self.failed.emit(problem)
            return
        self._cut_for, self.cut = made
        self.result, self.pieces, self.partner = result
        self._result_number = number
        self.result_ready.emit()
