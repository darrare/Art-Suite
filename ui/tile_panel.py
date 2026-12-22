"""The panel for making a texture repeat."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.frame import BOTH, TALL, WIDE
from core.project import Size
from core.resize import OutputSpec
from core.tile import Region, TileSettings
from ui.background_panel import LabelledSlider

REPEAT_LABELS = (
    ("In every direction", BOTH),
    ("Side by side only", WIDE),
    ("Stacked only", TALL),
)
FIRST_REGION: Region = (0.15, 0.15, 0.15, 0.15)
MANY = 10  # copies across the screen from which a pattern is easy to notice


class TilePanel(QScrollArea):
    """Edits the tile settings of the open image."""

    settings_changed = Signal(object, str)  # new settings, key for merging undo
    make_tile_requested = Signal()
    region_requested = Signal()  # the user is about to choose a part
    test_requested = Signal()
    drag_ended = Signal()
    reset_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = TileSettings()
        self._showing = False  # True while displaying values, not editing them
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        self.setWidget(content)
        layout = QVBoxLayout(content)

        self._not_tile = QWidget()
        other = QVBoxLayout(self._not_tile)
        other.setContentsMargins(0, 0, 0, 0)
        hint = QLabel("These tools are for ground, walls and other repeating surfaces.")
        hint.setWordWrap(True)
        other.addWidget(hint)
        self.make_tile = QPushButton("This image is a tile")
        self.make_tile.setToolTip("Changes the asset's type to Tile.")
        self.make_tile.clicked.connect(self.make_tile_requested)
        other.addWidget(self.make_tile)
        layout.addWidget(self._not_tile)

        self._tools = QWidget()
        layout.addWidget(self._tools)
        tools = QVBoxLayout(self._tools)
        tools.setContentsMargins(0, 0, 0, 0)
        self.enabled_box = QCheckBox("Make it repeat")
        self.enabled_box.setToolTip(
            "Lets copies sit next to each other without a visible line between them."
        )
        self.enabled_box.toggled.connect(lambda on: self._change(enabled=on))
        tools.addWidget(self.enabled_box)

        self._options = QWidget()
        tools.addWidget(self._options)
        options = QVBoxLayout(self._options)
        options.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        self.repeats = QComboBox()
        for label, value in REPEAT_LABELS:
            self.repeats.addItem(label, value)
        self.repeats.setToolTip(
            "Every direction suits floors, walls and ground seen from above. Side by "
            "side suits ground seen from the side, with sky above it. Stacked suits "
            "pillars, ropes and ladders."
        )
        self.repeats.currentIndexChanged.connect(
            lambda: self._change(repeats=self.repeats.currentData())
        )
        form.addRow("Repeats", self.repeats)
        options.addLayout(form)

        self.join = LabelledSlider(
            "Blend the joins",
            "How much of the picture is used to hide the joins. Try more if you can "
            "see a line, or less if the tile looks smudged. 0 turns blending off, so "
            "you can compare.",
        )
        self.join.value_changed.connect(lambda v: self._change("join", join=v))
        self.join.released.connect(self.drag_ended)
        options.addWidget(self.join)

        self.part_box = QCheckBox("Use only part of the picture")
        self.part_box.setToolTip(
            "Leaves out something that shouldn't repeat, such as one big flower. Drag "
            "the orange lines on the picture to choose the part."
        )
        self.part_box.toggled.connect(self._part_edited)
        options.addWidget(self.part_box)

        self._facts = QLabel()
        self._facts.setWordWrap(True)
        options.addWidget(self._facts)
        self.test_button = QPushButton("See it repeated")
        self.test_button.setToolTip(
            "Opens a window filled with copies, at the size they have in the game."
        )
        self.test_button.clicked.connect(self.test_requested)
        options.addWidget(self.test_button)

        reset = QPushButton("Reset")
        reset.setToolTip("Go back to the starting settings. Ctrl+Z undoes it.")
        reset.clicked.connect(self.reset_requested)
        tools.addWidget(reset)
        layout.addStretch()
        scroll_bar = self.verticalScrollBar().sizeHint().width()
        self.setMinimumWidth(content.minimumSizeHint().width() + scroll_bar)
        self.set_active(False)

    def set_active(self, active: bool) -> None:
        """Turn the panel on for an open image, or off when there is none."""
        self.widget().setEnabled(active)

    def show_settings(
        self, settings: TileSettings, spec: OutputSpec, is_sheet: bool
    ) -> None:
        """Display settings, such as after an undo."""
        self._settings = settings
        self._showing = True
        self._not_tile.setVisible(not spec.is_tile)
        self._tools.setVisible(spec.is_tile)
        self.enabled_box.setChecked(settings.enabled)
        self._options.setEnabled(settings.enabled)
        self.repeats.setCurrentIndex(self.repeats.findData(settings.repeats))
        self.join.set_value(settings.join)
        self.part_box.setChecked(settings.region is not None)
        self.part_box.setEnabled(not is_sheet)  # the sheet's cells are the parts
        self._showing = False

    def show_result(self, size: Size | None, screen: Size) -> None:
        """Say how often a finished tile repeats across the game's screen."""
        self.test_button.setEnabled(size is not None)
        if size is None:
            self._facts.setText("")
            return
        tall = self._settings.repeats == TALL
        side, length = (size[1], screen[1]) if tall else (size[0], screen[0])
        copies = max(round(length / side), 1)
        text = f"{size[0]} x {size[1]} pixels, so the game's screen shows about "
        text += f"{copies} {'on top of each other' if tall else 'side by side'}."
        if copies > MANY:
            text += (
                " That often makes a pattern you can notice. For ground, a larger size "
                "such as 256 x 256 looks more natural: choose Custom in the Resize tab."
            )
        self._facts.setText(text)

    def move_region(self, region: Region) -> None:
        """Use a part chosen by dragging, as one undoable change per drag."""
        self._change("region", region=region)

    def _part_edited(self, on: bool) -> None:
        if not self._showing:
            self._change(region=FIRST_REGION if on else None)
            if on:
                self.region_requested.emit()

    def _change(self, key: str = "", **values: object) -> None:
        if not self._showing:
            self.settings_changed.emit(replace(self._settings, **values), key)
