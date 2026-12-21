"""A window that shows a frame at whatever size the window is dragged to."""

from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, QSize, Qt
from PySide6.QtGui import QBrush, QPainter, QPaintEvent, QPixmap, QResizeEvent
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.frame import (
    CLEAR,
    FrameSettings,
    Guides,
    smallest_size,
    stretch_frame,
    trial_sizes,
)
from ui.canvas import array_to_pixmap, checkerboard

SMALLEST = "Smallest"


class _FrameView(QWidget):
    """Draws the frame in its middle, one asset pixel per screen pixel."""

    def __init__(self) -> None:
        super().__init__()
        self.rgba: np.ndarray | None = None
        self.guides: Guides = (0, 0, 0, 0)
        self.settings = FrameSettings()
        self.smooth = True
        self.frame_size = (1, 1)
        self._drawn: QPixmap | None = None
        self._checker = checkerboard()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def pixel_size(self) -> tuple[int, int]:
        """The room there is, in asset pixels."""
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
        ratio = self.devicePixelRatioF()
        if self._drawn is None:
            self._drawn = array_to_pixmap(
                stretch_frame(
                    self.rgba,
                    self.guides,
                    self.settings.horizontal,
                    self.settings.vertical,
                    self.frame_size,
                    self.settings.centre != CLEAR,
                    self.smooth,
                )
            )
            self._drawn.setDevicePixelRatio(ratio)
        room = self.pixel_size()
        left = max(room[0] - self._drawn.width(), 0) // 2
        top = max(room[1] - self._drawn.height(), 0) // 2
        painter.drawPixmap(QPointF(left / ratio, top / ratio), self._drawn)


class StretchWindow(QDialog):
    """Stays open beside the main window and follows every change.

    The frame fills the window as it is dragged. Sizes smaller than the window can
    go are typed in, and drawn in its middle.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._fitted: QSize | None = None  # the window's size for a typed size
        self._fitting = False
        self.setWindowTitle("Stretch test")
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.presets: dict[str, QPushButton] = {}
        for name in (*trial_sizes(1, 1), SMALLEST):
            button = QPushButton(name)
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked=False, n=name: self.use_preset(n))
            self.presets[name] = button
            row.addWidget(button)
        self.presets[SMALLEST].setToolTip(
            "The smallest the game can draw this frame, with its corners touching."
        )
        row.addStretch()
        layout.addLayout(row)
        sizes = QHBoxLayout()
        self.width_box, self.height_box = QSpinBox(), QSpinBox()
        for label, box in (("Width", self.width_box), ("Height", self.height_box)):
            box.setRange(1, 8192)
            box.setSuffix(" px")
            box.setKeyboardTracking(False)  # wait until a number is typed in full
            box.valueChanged.connect(self._size_typed)
            sizes.addWidget(QLabel(label))
            sizes.addWidget(box)
        sizes.addStretch()
        layout.addLayout(sizes)
        self.view = _FrameView()
        self.view.setMinimumSize(120, 100)
        layout.addWidget(self.view, 1)
        self._hint = QLabel()
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._hint)

    def show_frame(
        self, rgba: np.ndarray, guides: Guides, settings: FrameSettings, smooth: bool
    ) -> None:
        """Show a finished frame, keeping the size being tested."""
        view = self.view
        view.rgba, view.guides, view.settings = rgba, guides, settings
        view.smooth = smooth
        width, height = smallest_size(guides)
        self._hint.setText(
            "Drag this window's edges, or type a size.\n"
            f"Smallest possible in the game: {width} x {height} px"
        )
        for box, least in ((self.width_box, width), (self.height_box, height)):
            box.blockSignals(True)
            box.setMinimum(least)
            box.blockSignals(False)
        self._draw(*view.frame_size)

    def use_preset(self, name: str) -> None:
        """Test one of the ready-made sizes."""
        if self.view.rgba is None:
            return
        height, width = self.view.rgba.shape[:2]
        if name == SMALLEST:
            self.set_frame_size(*smallest_size(self.view.guides))
        else:
            self.set_frame_size(*trial_sizes(width, height)[name])

    def set_frame_size(self, width: int, height: int) -> None:
        """Test an exact size, making the window fit it as closely as it can."""
        ratio = self.devicePixelRatioF()
        self._fitting = True
        most = self.screen().availableGeometry().size() - QSize(40, 80)
        inside = QSize(math.ceil(width / ratio), math.ceil(height / ratio))
        self.layout().activate()
        wanted = inside + self.size() - self.view.size()
        self.resize(wanted.boundedTo(most).expandedTo(self.minimumSizeHint()))
        self.layout().activate()
        self._fitting = False
        self._fitted = self.size()
        room = self.view.pixel_size()
        self._draw(min(width, room[0]), min(height, room[1]))

    def _draw(self, width: int, height: int) -> None:
        for box, value in ((self.width_box, width), (self.height_box, height)):
            box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(False)
        self.view.frame_size = (self.width_box.value(), self.height_box.value())
        self.view.refresh()

    def _size_typed(self) -> None:
        self.set_frame_size(self.width_box.value(), self.height_box.value())

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._fitting or self.size() == self._fitted:
            return
        self._fitted = None
        self.layout().activate()
        self._draw(*self.view.pixel_size())
