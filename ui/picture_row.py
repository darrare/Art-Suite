"""One line in a panel for a picture that is in use."""

from __future__ import annotations

from PySide6.QtCore import QSize, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QHBoxLayout, QLabel, QSizePolicy, QToolButton, QWidget

PICTURE = 32  # the size of its thumbnail


class PictureRow(QWidget):
    """One picture in use, with a button to stop using it."""

    removed = Signal()

    def __init__(self, name: str, picture: QIcon) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        shown = QLabel()
        shown.setPixmap(picture.pixmap(QSize(PICTURE, PICTURE)))
        shown.setFixedSize(PICTURE, PICTURE)
        row.addWidget(shown)
        self.label = QLabel(name)
        self.label.setToolTip(name)
        self.label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        row.addWidget(self.label, 1)
        self.remove = QToolButton()
        self.remove.setText("✕")
        self.remove.setAutoRaise(True)
        self.remove.setToolTip("Stop using this picture. The picture itself is kept.")
        self.remove.clicked.connect(self.removed)
        row.addWidget(self.remove)
