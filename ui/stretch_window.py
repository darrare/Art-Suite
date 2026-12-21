"""A window that shows a frame at whatever size the window is dragged to."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QBrush, QPainter, QPaintEvent, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.frame import CLEAR, FrameSettings, Guides, stretch_frame, trial_sizes
from ui.canvas import array_to_pixmap, checkerboard


class _FrameView(QWidget):
    """Draws the frame to fill itself, one asset pixel per screen pixel."""

    def __init__(self) -> None:
        super().__init__()
        self.rgba: np.ndarray | None = None
        self.guides: Guides = (0, 0, 0, 0)
        self.settings = FrameSettings()
        self.smooth = True
        self._drawn: QPixmap | None = None
        self._checker = checkerboard()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def pixel_size(self) -> tuple[int, int]:
        """The size being drawn, in asset pixels."""
        ratio = self.devicePixelRatioF()
        return round(self.width() * ratio), round(self.height() * ratio)

    def refresh(self) -> None:
        """Draw again after a change."""
        self._drawn = None
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QBrush(self._checker))
        if self.rgba is None:
            return
        size = self.pixel_size()
        if self._drawn is None or (self._drawn.width(), self._drawn.height()) != size:
            self._drawn = array_to_pixmap(
                stretch_frame(
                    self.rgba,
                    self.guides,
                    self.settings.horizontal,
                    self.settings.vertical,
                    size,
                    self.settings.centre != CLEAR,
                    self.smooth,
                )
            )
            self._drawn.setDevicePixelRatio(self.devicePixelRatioF())
        painter.drawPixmap(0, 0, self._drawn)


class StretchWindow(QDialog):
    """Stays open beside the main window and follows every change."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Stretch test")
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.presets: dict[str, QPushButton] = {}
        for name in trial_sizes(1, 1):
            button = QPushButton(name)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, n=name: self.use_preset(n))
            self.presets[name] = button
            row.addWidget(button)
        self._size = QLabel()
        row.addWidget(self._size)
        row.addStretch()
        layout.addLayout(row)
        self.view = _FrameView()
        layout.addWidget(self.view)
        hint = QLabel("Drag the edges of this window to try any size.")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(hint)

    def show_frame(
        self, rgba: np.ndarray, guides: Guides, settings: FrameSettings, smooth: bool
    ) -> None:
        """Show a finished frame, keeping the window's size."""
        view = self.view
        view.rgba, view.guides, view.settings = rgba, guides, settings
        view.smooth = smooth
        ratio = self.devicePixelRatioF()
        left, top, right, bottom = guides
        view.setMinimumSize(
            int((left + right + 1) / ratio) + 1, int((top + bottom + 1) / ratio) + 1
        )
        view.refresh()

    def use_preset(self, name: str) -> None:
        """Resize the window so that the frame gets one of the trial sizes."""
        if self.view.rgba is None:
            return
        height, width = self.view.rgba.shape[:2]
        wanted = QSize(*trial_sizes(width, height)[name]) / self.devicePixelRatioF()
        around = self.size() - self.view.size()
        most = self.screen().availableGeometry().size() - QSize(40, 80)
        self.resize((wanted + around).boundedTo(most))

    def resizeEvent(self, event: object) -> None:
        super().resizeEvent(event)
        self.layout().activate()
        width, height = self.view.pixel_size()
        self._size.setText(f"{width} x {height} px")
