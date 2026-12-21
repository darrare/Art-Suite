"""A preview of the finished asset at the size it has in the game."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPoint, QSize
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPixmap
from PySide6.QtWidgets import QFrame, QScrollArea, QWidget

from ui.canvas import array_to_pixmap

GAP = 12
LIGHT, DARK = QColor(245, 245, 245), QColor(24, 24, 27)


class _Swatches(QWidget):
    """The asset once on a dark and once on a light background."""

    def __init__(self) -> None:
        super().__init__()
        self.pixmap = QPixmap()

    def paintEvent(self, event: QPaintEvent) -> None:
        if self.pixmap.isNull():
            return
        painter = QPainter(self)
        width = round(self.pixmap.deviceIndependentSize().width())
        half = width + 2 * GAP
        painter.fillRect(0, 0, half, self.height(), DARK)
        painter.fillRect(half, 0, half, self.height(), LIGHT)
        painter.drawPixmap(QPoint(GAP, GAP), self.pixmap)
        painter.drawPixmap(QPoint(half + GAP, GAP), self.pixmap)


class TrueSizeView(QScrollArea):
    """Shows one asset pixel per screen pixel, whatever the canvas zoom is."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setMinimumWidth(2 * 64 + 5 * GAP)
        self.setToolTip(
            "The finished asset as large as it appears in a game running at your "
            "screen's resolution."
        )
        self._swatches = _Swatches()
        self.setWidget(self._swatches)

    def show_asset(self, rgba: np.ndarray | None) -> None:
        """Show a finished asset, or nothing."""
        pixmap = QPixmap() if rgba is None else array_to_pixmap(rgba)
        if not pixmap.isNull():
            pixmap.setDevicePixelRatio(self.devicePixelRatioF())
        self._swatches.pixmap = pixmap
        size = pixmap.deviceIndependentSize().toSize()
        self._swatches.resize(
            QSize(0, 0)
            if pixmap.isNull()
            else QSize(2 * size.width() + 4 * GAP, size.height() + 2 * GAP)
        )
        self._swatches.update()
