"""The image being worked on: its steps, undo history and live preview."""

from __future__ import annotations

from collections.abc import Hashable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal

from core.background import BackgroundSettings
from core.character import ActionSheet, PoseSheet, find_poses
from core.keep import Keep, identity
from core.resize import OutputSpec
from core.sheet import Piece, SheetSettings, contact_sheet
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
# How much finished work stays in memory, for going back to a picture at once.
KEPT_PARTS = 400_000_000
KEPT_RESULTS = 800_000_000


@dataclass(frozen=True, eq=False)
class Related:
    """Other pictures that the open one has to go with.

    ``others`` are the rest of a matched set in order, with the open image left out
    of position ``index``. ``partner`` is the fill that goes in a bar's frame.
    ``extra`` are other pictures of the same platform by name, or None if missing.
    ``cast`` are a character's other actions, with their pictures and steps.
    """

    others: tuple[tuple[np.ndarray, BackgroundSettings], ...] = ()
    index: int = 0
    partner: tuple[np.ndarray, Steps, OutputSpec] | None = None
    extra: tuple[tuple[str, tuple[np.ndarray, BackgroundSettings] | None], ...] = ()
    cast: tuple[tuple[str, np.ndarray, Steps], ...] = ()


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
        self._parts = Keep(KEPT_PARTS)  # cut-out pictures and the poses on them
        self._results = Keep(KEPT_RESULTS)  # finished characters and previews
        self._partner_made: tuple[object, Piece | None] = (None, None)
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

    def show_kept(self) -> bool:
        """Show the result at once if it was made before, and say whether it was."""
        if self.source is None:
            return False
        kept = self._results.get(self._key())
        if kept is None:
            return False
        self._timer.stop()
        self._waiting = False
        self._show(*kept[2:])
        return True

    def forget(self) -> None:
        """Free the memory of finished work, such as for another project."""
        self._parts.clear()
        self._results.clear()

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
        cut = self._cut(self.source, self.steps.background)
        if self._related.extra:
            shared = Shared(extra=self._cut_extra(self._related))
        if self.spec.is_character:
            shared = self._share_poses(cut, self.steps, self._related)
        return finish(cut, self.steps, self.spec, shared, keep=self._results)

    def shut_down(self) -> None:
        """Wait for background work to end before the app closes."""
        self._timer.stop()
        self._latest += 1
        self._pool.shutdown(wait=True)

    def _changed(self) -> None:
        self._latest += 1
        self._timer.start()
        self.steps_changed.emit()

    def _key(self) -> Hashable:
        """Everything that the result depends on."""
        related = self._related
        others = related.others, related.index, related.partner, related.extra
        everything = self.source, self.steps, self.spec, *others, related.cast
        return "result", identity(everything)

    def _start_job(self) -> None:
        if self.source is None or self.show_kept():
            return
        if self._busy:
            self._waiting = True  # only the newest settings are worth running
            return
        self._busy = True
        self._pool.submit(
            self._run,
            self._latest,
            self._key(),
            self.source,
            self.steps,
            self.spec,
            self._related,
        )

    def _run(
        self,
        number: int,
        key: Hashable,
        source: np.ndarray,
        steps: Steps,
        spec: OutputSpec,
        related: Related,
    ) -> None:
        cut, result, problem = None, None, ""
        try:
            cut = self._cut(source, steps.background)
            shared = None
            if related.others and not steps.sheet.enabled:
                cuts = self._cut_others(related.others)
                cuts.insert(related.index, cut)
                shared = share_layout(cuts, related.index, steps, spec)
            if related.extra:
                shared = Shared(extra=self._cut_extra(related))
            if spec.is_character:
                shared = self._share_poses(cut, steps, related)
            pieces = finish(
                cut,
                steps,
                spec,
                shared,
                stop=lambda: number != self._latest,
                keep=self._results,
            )
            partner = self._finish_partner(related)
            if steps.sheet.enabled and not spec.is_character:
                picture = contact_sheet(pieces, steps.sheet.columns)
            else:
                picture = pieces[0].pixels
            result = (picture, pieces, partner)
            self._results.put(key, (source, related, cut, result))
        except Stopped:
            pass  # newer settings are waiting
        except Exception as error:  # noqa: BLE001 - shown to the user instead
            problem = f"{type(error).__name__}: {error}"
        self._finished.emit(number, cut, result, problem)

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
        return [self._cut(source, background) for source, background in others]

    def _cut(self, source: np.ndarray, background: BackgroundSettings) -> np.ndarray:
        """A picture without its background, which is slow to remove."""
        key = ("cut", id(source), background)
        kept = self._parts.get(key)
        if kept is None:
            kept = (source, cut_out(source, Steps(background)))
            self._parts.put(key, kept)
        return kept[1]

    def _share_poses(self, cut: np.ndarray, steps: Steps, related: Related) -> Shared:
        """The poses of the open picture and of the character's other actions."""
        cuts = self._cut_others([(rgba, s.background) for _, rgba, s in related.cast])
        own = self._find(cut, steps.sheet)
        cast = tuple(
            ActionSheet(action, self._find(other, s.sheet), s.animation)
            for other, (action, _, s) in zip(cuts, related.cast, strict=True)
        )
        return Shared(poses=own, cast=cast)

    def _find(self, cut: np.ndarray, sheet: SheetSettings) -> PoseSheet:
        key = ("poses", id(cut), sheet.rows, sheet.columns)
        kept = self._parts.get(key)
        if kept is None:
            kept = (cut, find_poses(cut, sheet.rows, sheet.columns))
            self._parts.put(key, kept)
        return kept[1]

    def _finish_partner(self, related: Related) -> Piece | None:
        if related.partner is None:
            return None
        if self._partner_made[0] is not related.partner:
            piece = apply_steps(*related.partner)[0]
            self._partner_made = (related.partner, piece)
        return self._partner_made[1]

    def _job_done(
        self, number: int, cut: object, result: object, problem: str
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
        self._show(cut, result)

    def _show(
        self,
        cut: np.ndarray,
        result: tuple[np.ndarray, list[Piece], Piece | None],
    ) -> None:
        self.cut = cut
        self.result, self.pieces, self.partner = result
        self._result_number = self._latest
        self.result_ready.emit()
