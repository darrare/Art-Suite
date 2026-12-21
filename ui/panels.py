"""Contents of the dockable side panels."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from ui.canvas import CanvasBackground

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
    original_toggled = Signal(bool)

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

        self.show_original = QCheckBox("Show original")
        self.show_original.setToolTip(
            "Compare with the image before any changes (Ctrl+B)."
        )
        self.show_original.toggled.connect(self.original_toggled)
        layout.addWidget(self.show_original)
        layout.addStretch()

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
