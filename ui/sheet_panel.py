"""The panel for splitting a sheet into separate images."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.sheet import MAX_CELLS, Piece, SheetSettings

FIELDS = (
    ("rows", "Rows", 1, MAX_CELLS, "", "How many images from top to bottom."),
    ("columns", "Columns", 1, MAX_CELLS, "", "How many images from left to right."),
    (
        "offset_x",
        "Move grid across",
        -512,
        512,
        " px",
        "Use this if the lines cut through images. Negative moves left.",
    ),
    (
        "offset_y",
        "Move grid down",
        -512,
        512,
        " px",
        "Use this if the lines cut through images. Negative moves up.",
    ),
    (
        "inset",
        "Ignore cell edges",
        0,
        256,
        " px",
        "Skips a strip inside each cell. Use it if Gemini drew grid lines or a "
        "neighbour pokes in.",
    ),
)


class SheetPanel(QWidget):
    """Edits the grid that cuts the open image up."""

    settings_changed = Signal(object, str)  # new settings, key for merging undo
    reset_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = SheetSettings()
        self._showing = False
        layout = QVBoxLayout(self)
        self.enabled_box = QCheckBox("Split into separate images")
        self.enabled_box.setToolTip(
            "Saves every cell of the grid as its own numbered asset. Empty cells "
            "are skipped."
        )
        self.enabled_box.toggled.connect(lambda on: self._change("", enabled=on))
        layout.addWidget(self.enabled_box)

        self._options = QWidget()
        form = QFormLayout(self._options)
        form.setContentsMargins(0, 0, 0, 0)
        self.fields: dict[str, QSpinBox] = {}
        for key, label, least, most, suffix, tip in FIELDS:
            box = QSpinBox()
            box.setRange(least, most)
            box.setSuffix(suffix)
            box.setToolTip(tip)
            box.valueChanged.connect(
                lambda value, name=key: self._change(name, **{name: value})
            )
            self.fields[key] = box
            form.addRow(label, box)
        layout.addWidget(self._options)

        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.reset_button = QPushButton("Reset")
        self.reset_button.setToolTip("Go back to the suggested grid. Ctrl+Z undoes it.")
        self.reset_button.clicked.connect(self.reset_requested)
        layout.addWidget(self.reset_button)
        layout.addStretch()
        self.setEnabled(False)

    def show_settings(self, settings: SheetSettings) -> None:
        """Display settings, such as after an undo."""
        self._showing = True
        self._settings = settings
        self.enabled_box.setChecked(settings.enabled)
        self._options.setEnabled(settings.enabled)
        for key, box in self.fields.items():
            box.setValue(getattr(settings, key))
        self._showing = False

    def show_pieces(self, pieces: list[Piece]) -> None:
        """Say what the current grid finds."""
        if not self._settings.enabled:
            self.status.clear()
            return
        found = sum(piece.pixels is not None for piece in pieces)
        text = f"{found} image{'' if found == 1 else 's'} found."
        if found < len(pieces):
            text += f" {len(pieces) - found} empty, which will be skipped."
        cut = [str(piece.number) for piece in pieces if piece.is_cut]
        if cut:
            text += (
                f"\n\nTouching a grid line, so part may be missing: {', '.join(cut)}. "
                "Try moving the grid."
            )
        self.status.setText(text)

    def _change(self, key: str, **values: object) -> None:
        if not self._showing:
            self.settings_changed.emit(replace(self._settings, **values), key)
