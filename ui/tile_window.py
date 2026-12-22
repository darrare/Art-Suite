"""A window filled with copies of a tile, to judge its joins."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QSize
from PySide6.QtGui import QBrush, QColor, QPainter, QPaintEvent, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.frame import BOTH, TALL, WIDE
from ui.canvas import array_to_pixmap, checkerboard

JOIN_COLOUR = QColor(255, 190, 60)


class _TileView(QWidget):
    """Covers itself with copies, one tile pixel per screen pixel."""

    def __init__(self) -> None:
        super().__init__()
        self.rgba: np.ndarray | None = None
        self.repeats = BOTH
        self.show_joins = False
        self._checker = checkerboard()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def field(self) -> np.ndarray | None:
        """The copies that fit in the view, as one picture.

        Drawing them together keeps Windows' display scaling from adding seams.
        """
        if self.rgba is None:
            return None
        ratio = self.devicePixelRatioF()
        width, height = round(self.width() * ratio), round(self.height() * ratio)
        across = 1 if self.repeats == TALL else -(-width // self.rgba.shape[1])
        down = 1 if self.repeats == WIDE else -(-height // self.rgba.shape[0])
        return np.tile(self.rgba, (down, across, 1))[:height, :width]

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QBrush(self._checker))
        field = self.field()
        if field is None or 0 in field.shape:
            return
        ratio = self.devicePixelRatioF()
        pixmap: QPixmap = array_to_pixmap(np.ascontiguousarray(field))
        pixmap.setDevicePixelRatio(ratio)
        painter.drawPixmap(QPointF(0, 0), pixmap)
        if not self.show_joins:
            return
        painter.setPen(QPen(JOIN_COLOUR, 1))
        height, width = self.rgba.shape[:2]
        for x in range(width, field.shape[1], width):
            painter.drawLine(QPointF(x / ratio, 0), QPointF(x / ratio, self.height()))
        for y in range(height, field.shape[0], height):
            painter.drawLine(QPointF(0, y / ratio), QPointF(self.width(), y / ratio))


class TileWindow(QDialog):
    """Stays open beside the main window and follows every change."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Repeated")
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.joins = QCheckBox("Show where the joins are")
        self.joins.setToolTip("Draws a line around every copy.")
        self.joins.toggled.connect(self._joins_toggled)
        row.addWidget(self.joins)
        row.addStretch()
        row.addWidget(QLabel("Drag the window larger to see more copies."))
        layout.addLayout(row)
        self.view = _TileView()
        layout.addWidget(self.view)

    def show_tile(self, rgba: np.ndarray, repeats: str) -> None:
        """Show the newest version of the tile."""
        self.view.rgba, self.view.repeats = rgba, repeats
        self.view.update()

    def use_starting_size(self) -> None:
        """Make room for three copies each way, if the screen is large enough."""
        if self.view.rgba is None:
            return
        height, width = self.view.rgba.shape[:2]
        ratio = self.devicePixelRatioF()
        across = 1 if self.view.repeats == TALL else 3
        down = 1 if self.view.repeats == WIDE else 3
        frame = self.size() - self.view.size()
        wanted = QSize(round(width * across / ratio), round(height * down / ratio))
        most = self.screen().availableGeometry().size() * 0.85
        self.resize((wanted + frame).expandedTo(QSize(480, 300)).boundedTo(most))

    def _joins_toggled(self, on: bool) -> None:
        self.view.show_joins = on
        self.view.update()
