"""The image being worked on: its steps, undo history and live preview."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import numpy as np
from PySide6.QtCore import QObject, QTimer, Signal

from core.steps import History, Steps, apply_steps

PREVIEW_DELAY_MS = 50


class ImageSession(QObject):
    """Recomputes the result off the UI thread whenever the steps change."""

    steps_changed = Signal()
    result_ready = Signal()
    failed = Signal(str)
    _finished = Signal(int, object, str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.source: np.ndarray | None = None
        self.result: np.ndarray | None = None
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
    def can_undo(self) -> bool:
        """Whether there is a change to undo."""
        return self.source is not None and self._history.can_undo

    @property
    def can_redo(self) -> bool:
        """Whether there is an undone change to bring back."""
        return self.source is not None and self._history.can_redo

    def open(self, source: np.ndarray, start: Steps, saved: Steps | None) -> None:
        """Begin work on an image. Reset returns to ``start``."""
        self.source = source
        self.result = None
        self._start = start
        self._history = History(start if saved is None else saved)
        self._changed()

    def close_image(self) -> None:
        """Stop working on the current image."""
        self.source = None
        self.result = None
        self._history = History(Steps())
        self._latest += 1
        self._timer.stop()
        self.steps_changed.emit()

    def change(self, steps: Steps, merge_key: str | None = None) -> None:
        """Use new steps, as one undoable change."""
        if self.source is not None and steps != self.steps:
            self._history.push(steps, merge_key)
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

    def reset(self) -> None:
        """Go back to the starting settings. This can be undone."""
        self.change(self._start)

    def final_pixels(self) -> np.ndarray | None:
        """The result of the current steps, even if the preview isn't ready yet."""
        if self.source is None or self._result_number == self._latest:
            return self.result
        return apply_steps(self.source, self.steps)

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
        self._pool.submit(self._run, self._latest, self.source, self.steps)

    def _run(self, number: int, source: np.ndarray, steps: Steps) -> None:
        try:
            result, problem = apply_steps(source, steps), ""
        except Exception as error:  # noqa: BLE001 - shown to the user instead
            result, problem = None, f"{type(error).__name__}: {error}"
        self._finished.emit(number, result, problem)

    def _job_done(self, number: int, result: object, problem: str) -> None:
        self._busy = False
        if self._waiting:
            self._waiting = False
            self._start_job()
        if number != self._latest:
            return
        if problem:
            self.failed.emit(problem)
            return
        self.result = result
        self._result_number = number
        self.result_ready.emit()
