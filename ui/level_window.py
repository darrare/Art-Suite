"""A small level to draw in, to judge platform pieces."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QMouseEvent, QPainter, QPaintEvent
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.terrain import Terrain, build_level, sample_ground
from ui.canvas import array_to_pixmap, checkerboard


class _LevelView(QWidget):
    """The level, one picture pixel per screen pixel. Drawing changes its ground."""

    def __init__(self) -> None:
        super().__init__()
        self.terrain: Terrain | None = None
        self.ground = sample_ground()
        self._drawing: int | None = None  # what the held button puts down
        self._pixmap = None
        self._checker = checkerboard()

    def refresh(self) -> None:
        """Draw the level again, after a change to the pieces or the ground."""
        if self.terrain is None:
            return
        self._pixmap = array_to_pixmap(build_level(self.terrain, self.ground))
        self._pixmap.setDevicePixelRatio(self.devicePixelRatioF())
        self.setFixedSize(self._pixmap.deviceIndependentSize().toSize())
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QBrush(self._checker))
        if self._pixmap is not None:
            painter.drawPixmap(QPointF(0, 0), self._pixmap)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        cell = self._cell(event.position())
        if cell is None:
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._drawing = 1
        elif event.button() == Qt.MouseButton.RightButton:
            self._drawing = 0
        self._draw(cell)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        cell = self._cell(event.position())
        if cell is not None:
            self._draw(cell)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drawing = None

    def _cell(self, position: QPointF) -> tuple[int, int] | None:
        if self.terrain is None:
            return None
        ratio, (width, height) = self.devicePixelRatioF(), self.terrain.tile
        row = int(position.y() * ratio // height)
        column = int(position.x() * ratio // width)
        rows, columns = self.ground.shape
        return (row, column) if 0 <= row < rows and 0 <= column < columns else None

    def _draw(self, cell: tuple[int, int]) -> None:
        if self._drawing is not None and self.ground[cell] != self._drawing:
            self.ground[cell] = self._drawing
            self.refresh()


class LevelWindow(QDialog):
    """Stays open beside the main window and follows every change."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Try it in a level")
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        row.addWidget(QLabel("Drag to add ground. Drag with the right button to remove."))
        row.addStretch()
        clear = QPushButton("Clear")
        clear.setToolTip("Start with an empty level.")
        clear.clicked.connect(lambda: self._use(np.zeros_like(self.view.ground)))
        row.addWidget(clear)
        sample = QPushButton("Sample level")
        sample.setToolTip("Bring back the level this window opens with.")
        sample.clicked.connect(lambda: self._use(sample_ground()))
        row.addWidget(sample)
        layout.addLayout(row)
        self.view = _LevelView()
        self._scroll = QScrollArea()
        self._scroll.setWidget(self.view)
        layout.addWidget(self._scroll)

    def show_terrain(self, terrain: Terrain) -> None:
        """Show the newest version of the pieces."""
        self.view.terrain = terrain
        self.view.refresh()

    def use_starting_size(self) -> None:
        """Make room for the whole level, if the screen is large enough."""
        frame = self.sizeHint() - self._scroll.sizeHint()
        wanted = self.view.size() + frame
        most = self.screen().availableGeometry().size() * 0.85
        self.resize(wanted.grownBy(self._scroll.contentsMargins()).boundedTo(most))

    def _use(self, ground: np.ndarray) -> None:
        self.view.ground = ground
        self.view.refresh()
