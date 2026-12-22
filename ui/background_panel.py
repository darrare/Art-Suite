"""The panel for removing an image's background."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from core.background import BackgroundSettings, can_remove_at, sample_colour

PICK, ADD, HOLE = "pick", "add", "hole"
MODE_HINTS = {
    PICK: "Click the background in the image.",
    ADD: "Click the other background colour, such as the second checkerboard square.",
    HOLE: "Click each enclosed area to remove. Press the button again when done.",
}


class LabelledSlider(QWidget):
    """A slider up to 100 with a plain name and its value."""

    value_changed = Signal(int)
    released = Signal()

    def __init__(self, title: str, tip: str, least: int = 0) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        header = QHBoxLayout()
        header.addWidget(QLabel(title))
        header.addStretch()
        self._value = QLabel()
        header.addWidget(self._value)
        layout.addLayout(header)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(least, 100)
        self.slider.setPageStep(5)
        self.slider.valueChanged.connect(self._changed)
        self.slider.sliderReleased.connect(self.released)
        layout.addWidget(self.slider)
        self.setToolTip(tip)

    def set_value(self, value: int) -> None:
        """Show a value without reporting it as a change."""
        self.slider.blockSignals(True)
        self.slider.setValue(value)
        self.slider.blockSignals(False)
        self._value.setText(str(value))

    def _changed(self, value: int) -> None:
        self._value.setText(str(value))
        self.value_changed.emit(value)


class BackgroundPanel(QScrollArea):
    """Edits the background removal settings of the open image."""

    settings_changed = Signal(object, str)  # new settings, key for merging undo
    drag_ended = Signal()
    picking_changed = Signal(bool)
    reset_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = BackgroundSettings()
        self._source: np.ndarray | None = None
        self._mode: str | None = None
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumSize(270, 200)

        content = QWidget()
        self.setWidget(content)
        layout = QVBoxLayout(content)

        layout.addWidget(QLabel("Background colours"))
        self._swatches = QVBoxLayout()
        layout.addLayout(self._swatches)

        self.mode_buttons: dict[str, QPushButton] = {}
        row = QHBoxLayout()
        for mode, text, tip in (
            (PICK, "Pick colour", "Click the image to choose the colour to remove."),
            (
                ADD,
                "Add another",
                "Remove a second colour as well. For a painted-on checkerboard, "
                "pick one square, then add the other.",
            ),
        ):
            row.addWidget(self._mode_button(mode, text, tip))
        layout.addLayout(row)

        self._hint = QLabel()
        self._hint.setWordWrap(True)
        layout.addWidget(self._hint)

        layout.addSpacing(6)
        layout.addWidget(QLabel("Remove it"))
        self.outside = QRadioButton("Only around the outside")
        self.outside.setToolTip(
            "Keeps matching colours inside the subject. The safer choice."
        )
        self.everywhere = QRadioButton("Everywhere it appears")
        self.everywhere.setToolTip(
            "Also clears holes, such as the middle of a ring. Use it when the "
            "subject has none of the background colour in it."
        )
        self._where = QButtonGroup(self)
        for button in (self.outside, self.everywhere):
            self._where.addButton(button)
            layout.addWidget(button)
        self.everywhere.toggled.connect(
            lambda on: self._change("where", connected_only=not on)
        )
        layout.addWidget(
            self._mode_button(
                HOLE,
                "Remove enclosed areas",
                "Click holes one at a time, such as the gap in a mug handle.",
            )
        )

        layout.addSpacing(6)
        self.tolerance = LabelledSlider(
            "Colour range",
            "How different a colour can be and still count as background. Raise it "
            "if specks are left behind, lower it if the subject gets eaten.",
        )
        self.softness = LabelledSlider(
            "Soften edges",
            "50 keeps the edge as drawn. Lower is crisper, higher fades the edge "
            "inwards.",
        )
        self.spill = LabelledSlider(
            "Remove colour tint",
            "Takes the background's colour out of the subject's edges. Lower it "
            "only if edge colours look wrong.",
        )
        for key, slider in (
            ("tolerance", self.tolerance),
            ("softness", self.softness),
            ("spill", self.spill),
        ):
            slider.value_changed.connect(
                lambda value, name=key: self._change(name, **{name: value})
            )
            slider.released.connect(self.drag_ended)
            layout.addWidget(slider)

        self.reset_button = QPushButton("Reset")
        self.reset_button.setToolTip(
            "Go back to the starting settings for this image. Ctrl+Z undoes it."
        )
        self.reset_button.clicked.connect(self.reset_requested)
        layout.addWidget(self.reset_button)
        layout.addStretch()
        self.set_image(None)

    def set_image(self, source: np.ndarray | None) -> None:
        """Work on another original image, or none."""
        self._source = source
        self.set_mode(None)
        self.widget().setEnabled(source is not None)

    def show_settings(self, settings: BackgroundSettings) -> None:
        """Display settings, such as after an undo."""
        self._settings = settings
        for slider, value in (
            (self.tolerance, settings.tolerance),
            (self.softness, settings.softness),
            (self.spill, settings.spill),
        ):
            slider.set_value(value)
        self.everywhere.blockSignals(True)
        self.outside.setChecked(settings.connected_only)
        self.everywhere.setChecked(not settings.connected_only)
        self.everywhere.blockSignals(False)
        self._show_swatches()
        has_colour = bool(settings.colours)
        self.mode_buttons[ADD].setEnabled(has_colour)
        self.mode_buttons[HOLE].setEnabled(has_colour and settings.connected_only)
        if self._mode and not self.mode_buttons[self._mode].isEnabled():
            self.set_mode(None)
        self._show_hint()

    def set_mode(self, mode: str | None) -> None:
        """Choose what clicking the image does, or None for nothing."""
        self._mode = mode
        for name, button in self.mode_buttons.items():
            button.setChecked(name == mode)
        self._show_hint()
        self.picking_changed.emit(mode is not None)

    def image_clicked(self, x: int, y: int) -> None:
        """Use a clicked point of the original image."""
        if self._source is None or self._mode is None:
            return
        if self._mode == HOLE:
            if not can_remove_at(self._source, self._settings, x, y):
                self._hint.setText(
                    "That spot isn't close enough to the background colour. Raise "
                    "“Colour range”, or add its colour."
                )
                return
            self._change("", holes=(*self._settings.holes, (x, y)))
            return
        colour = sample_colour(self._source, x, y)
        if colour is None:
            self._hint.setText("That spot is already see-through. Try another.")
            return
        colours = () if self._mode == PICK else self._settings.colours
        self.set_mode(None)
        if colour not in colours:
            self._change("", colours=(*colours, colour))

    def _mode_button(self, mode: str, text: str, tip: str) -> QPushButton:
        button = QPushButton(text)
        button.setCheckable(True)
        button.setToolTip(tip)
        button.clicked.connect(lambda on: self.set_mode(mode if on else None))
        self.mode_buttons[mode] = button
        return button

    def _change(self, key: str, **values: object) -> None:
        self.settings_changed.emit(replace(self._settings, **values), key)

    def _show_hint(self) -> None:
        if self._mode:
            text = MODE_HINTS[self._mode]
        elif self._source is None:
            text = "Open an image first."
        elif not self._settings.colours:
            text = "Nothing is being removed. Pick a colour to start."
        else:
            text = ""
        self._hint.setText(text)
        self._hint.setVisible(bool(text))

    def _show_swatches(self) -> None:
        while self._swatches.count():
            self._swatches.takeAt(0).widget().deleteLater()
        for colour in self._settings.colours:
            pixmap = QPixmap(16, 16)
            pixmap.fill(QColor(colour))
            button = QPushButton(QIcon(pixmap), f"{colour}   (stop removing)")
            button.setToolTip("Click to leave this colour in the image.")
            button.clicked.connect(
                lambda _checked=False, gone=colour: self._change(
                    "", colours=tuple(c for c in self._settings.colours if c != gone)
                )
            )
            self._swatches.addWidget(button)
