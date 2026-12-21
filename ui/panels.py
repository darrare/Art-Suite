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


class ViewPanel(QWidget):
    """Zoom controls and the choice of background behind the image."""

    background_changed = Signal(CanvasBackground)
    fit_requested = Signal()
    actual_size_requested = Signal()
    stage_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)

        layout.addWidget(QLabel("Show behind transparent areas"))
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
            layout.addWidget(button)

        self._zoom = QLabel("Zoom: –")
        layout.addSpacing(8)
        layout.addWidget(self._zoom)

        row = QHBoxLayout()
        fit = QPushButton("Fit to window")
        fit.setToolTip("Show the whole image (Ctrl+0).")
        fit.clicked.connect(self.fit_requested)
        actual = QPushButton("Actual size")
        actual.setToolTip("Show one image pixel per screen pixel (Ctrl+1).")
        actual.clicked.connect(self.actual_size_requested)
        row.addWidget(fit)
        row.addWidget(actual)
        layout.addLayout(row)

        self.stage_choice = QComboBox()
        self.stage_choice.setToolTip(
            "What the main view shows. Ctrl+B switches to the original and back. "
            "Saving always uses the finished asset."
        )
        for stage, label in STAGE_LABELS.items():
            self.stage_choice.addItem(label, stage)
        self._before_original = FINISHED
        self.stage_choice.currentIndexChanged.connect(self.stage_changed)
        layout.addWidget(self.stage_choice)
        layout.addStretch()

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
        self._zoom.setText(f"Zoom: {zoom:.0%}")


class ImageInfoPanel(QWidget):
    """Basic facts about the open image."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QFormLayout(self)
        self._name = QLabel("No image open")
        self._name.setWordWrap(True)
        self._name.setTextFormat(Qt.TextFormat.PlainText)
        self._size = QLabel("–")
        self._transparency = QLabel("–")
        self._transparency.setToolTip(
            "Gemini images normally have none, even when they show a "
            "painted-on checkerboard."
        )
        layout.addRow("File", self._name)
        layout.addRow("Size", self._size)
        layout.addRow("Transparency", self._transparency)

    def clear(self) -> None:
        """Show that no image is open."""
        self._name.setText("No image open")
        self._size.setText("–")
        self._transparency.setText("–")

    def show_image(
        self, name: str, width: int, height: int, transparent: bool
    ) -> None:
        """Display the details of a newly opened image."""
        self._name.setText(name)
        self._size.setText(f"{width} x {height} pixels")
        self._transparency.setText("Yes" if transparent else "None")
