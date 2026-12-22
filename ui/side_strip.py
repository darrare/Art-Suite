"""The slim strip at the window's edge that folds a panel away."""

from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent, QPalette
from PySide6.QtWidgets import (
    QDockWidget,
    QStyle,
    QStyleOption,
    QToolBar,
    QToolButton,
    QWidget,
)

ARROW = 10
GAP = 8
HOVER = QColor(128, 128, 128, 60)


class _SidewaysButton(QToolButton):
    """A button whose text reads upwards, with an arrow for what a click does."""

    def sizeHint(self) -> QSize:
        text = self.fontMetrics().size(Qt.TextFlag.TextSingleLine, self.text())
        return QSize(text.height() + GAP, text.width() + ARROW + 3 * GAP)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        if self.underMouse() or self.hasFocus():
            painter.fillRect(self.rect(), HOVER)
        arrow = QStyleOption()
        arrow.initFrom(self)
        arrow.rect = QRect((self.width() - ARROW) // 2, GAP, ARROW, ARROW)
        shape = QStyle.PrimitiveElement.PE_IndicatorArrowRight
        if self.isChecked():
            shape = QStyle.PrimitiveElement.PE_IndicatorArrowLeft
        self.style().drawPrimitive(shape, arrow, painter, self)
        painter.setPen(self.palette().color(QPalette.ColorRole.WindowText))
        painter.translate(0, self.height())
        painter.rotate(-90)
        length = self.height() - ARROW - 2 * GAP
        painter.drawText(
            QRect(0, 0, length, self.width()), Qt.AlignmentFlag.AlignCenter, self.text()
        )


class SideStrip(QToolBar):
    """Always visible, so a panel that is folded away is one click from coming back."""

    def __init__(self, dock: QDockWidget, parent: QWidget | None = None) -> None:
        super().__init__("Side strip", parent)
        self.setObjectName("side_strip")
        self.setMovable(False)
        self.toggleViewAction().setVisible(False)  # it is how the panel comes back
        self.button = _SidewaysButton()
        self.button.setDefaultAction(dock.toggleViewAction())
        self.addWidget(self.button)
