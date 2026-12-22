"""Contents of the dockable side panels."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from ui.canvas import CanvasBackground

FINISHED, CUT, ORIGINAL = "finished", "cut", "original"
STAGE_LABELS = {
    FINISHED: "Finished asset",
    CUT: "Full size, background removed",
    ORIGINAL: "Original image",
}

BACKGROUND_TIPS = {
    CanvasBackground.CHECKERBOARD: "Shows clearly which parts are see-through.",
    CanvasBackground.LIGHT: "Reveals dark fringes left around the edges.",
    CanvasBackground.DARK: "Reveals light fringes left around the edges.",
}


class PicturePanel(QWidget):
    """What the open image is, and how the main view shows it."""

    background_changed = Signal(CanvasBackground)
    fit_requested = Signal()
    actual_size_requested = Signal()
    stage_changed = Signal()

    def __init__(self, kind: QWidget, parent: QWidget | None = None) -> None:
        """``kind`` is where the user chooses the image's type."""
        super().__init__(parent)
        layout = QVBoxLayout(self)
        self._facts = QLabel()
        self._facts.setTextFormat(Qt.TextFormat.PlainText)
        self._facts.setWordWrap(True)
        layout.addWidget(self._facts)
        layout.addWidget(kind)
        layout.addSpacing(4)

        view = QFormLayout()
        self.stage_choice = QComboBox()
        self.stage_choice.setToolTip(
            "What the main view shows. Ctrl+B switches to the original and back. "
            "Saving always uses the finished asset."
        )
        for stage, label in STAGE_LABELS.items():
            self.stage_choice.addItem(label, stage)
        self._before_original = FINISHED
        self.stage_choice.currentIndexChanged.connect(self.stage_changed)
        view.addRow("Show", self.stage_choice)

        behind = QHBoxLayout()
        self._choices = QButtonGroup(self)
        for background in CanvasBackground:
            button = QRadioButton(background.value)
            button.setToolTip(
                f"{BACKGROUND_TIPS[background]} This only changes the view, "
                "not your image."
            )
            button.setChecked(background is CanvasBackground.CHECKERBOARD)
            button.toggled.connect(
                lambda checked, choice=background: checked
                and self.background_changed.emit(choice)
            )
            self._choices.addButton(button)
            behind.addWidget(button)
        behind.addStretch()
        view.addRow("Behind it", behind)

        zoom = QHBoxLayout()
        self._zoom = QLabel("–")
        self._zoom.setMinimumWidth(self.fontMetrics().horizontalAdvance("10000%"))
        fit = QPushButton("Fit to window")
        fit.setToolTip("Show the whole image (Ctrl+0).")
        fit.clicked.connect(self.fit_requested)
        actual = QPushButton("Actual size")
        actual.setToolTip("Show one image pixel per screen pixel (Ctrl+1).")
        actual.clicked.connect(self.actual_size_requested)
        zoom.addWidget(self._zoom)
        zoom.addWidget(fit, 1)
        zoom.addWidget(actual, 1)
        view.addRow("Zoom", zoom)
        layout.addLayout(view)
        layout.addStretch()
        self.clear()

    def clear(self) -> None:
        """Show that no image is open."""
        self._facts.setText("No image open")

    def show_image(
        self, name: str, width: int, height: int, transparent: bool
    ) -> None:
        """Display the details of a newly opened image."""
        alpha = "with transparency" if transparent else "no transparency"
        self._facts.setText(f"{name}\n{width} x {height}, {alpha}")

    @property
    def stage(self) -> str:
        """Which version of the image to show."""
        return self.stage_choice.currentData()

    def set_stage(self, stage: str) -> None:
        """Choose which version of the image to show."""
        self.stage_choice.setCurrentIndex(self.stage_choice.findData(stage))

    def toggle_original(self) -> None:
        """Switch between the original and what was shown before it."""
        if self.stage == ORIGINAL:
            self.set_stage(self._before_original)
        else:
            self._before_original = self.stage
            self.set_stage(ORIGINAL)

    def show_zoom(self, zoom: float) -> None:
        """Display the current zoom as a percentage."""
        self._zoom.setText(f"{zoom:.0%}")
