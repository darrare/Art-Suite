"""The panel for straightening a frame and setting how it stretches."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.frame import (
    CLEAR,
    FILL_LAYOUT,
    KEEP,
    MAX_ANGLE,
    PLAIN,
    STRETCH,
    TILE,
    TILE_FIT,
    FrameSettings,
    Guides,
    clamp_guides,
    guides_to_fractions,
)
from core.project import Size
from core.resize import OutputSpec

SIDE_LABELS = (("Stretch", STRETCH), ("Repeat", TILE), ("Repeat to fit", TILE_FIT))
CENTRE_LABELS = (
    ("Keep as drawn", KEEP),
    ("One plain colour", PLAIN),
    ("See-through", CLEAR),
)
SIDE_TIP = (
    "Stretch suits plain sides and wood grain. Repeat suits patterns, such as rope, "
    "studs or bricks, but may cut the last copy short. Repeat to fit resizes the "
    "copies slightly so that they always end whole."
)


class FramePanel(QScrollArea):
    """Edits the frame settings of the open image."""

    settings_changed = Signal(object, str)  # new settings, key for merging undo
    make_frame_requested = Signal()
    test_requested = Signal()
    reset_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = FrameSettings()
        self._guides: Guides | None = None
        self._size: Size = (1, 1)
        self._angle = 0.0
        self._opening: Guides | None = None
        self._showing = False  # True while displaying values, not editing them
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        self.setWidget(content)
        layout = QVBoxLayout(content)

        self._not_frame = QWidget()
        other = QVBoxLayout(self._not_frame)
        other.setContentsMargins(0, 0, 0, 0)
        hint = QLabel("These tools are for menu borders, panels, buttons and bars.")
        hint.setWordWrap(True)
        other.addWidget(hint)
        self.make_frame = QPushButton("This image is a frame")
        self.make_frame.setToolTip("Changes the asset's type to Frame.")
        self.make_frame.clicked.connect(self.make_frame_requested)
        other.addWidget(self.make_frame)
        layout.addWidget(self._not_frame)

        self._tools = QWidget()
        layout.addWidget(self._tools)
        tools = QVBoxLayout(self._tools)
        tools.setContentsMargins(0, 0, 0, 0)

        self.auto_angle = QCheckBox("Straighten automatically")
        self.auto_angle.setToolTip("Finds how crooked the outer edges are.")
        self.auto_angle.toggled.connect(self._auto_angle_edited)
        tools.addWidget(self.auto_angle)
        form = QFormLayout()
        self.angle = QDoubleSpinBox()
        self.angle.setRange(-MAX_ANGLE, MAX_ANGLE)
        self.angle.setSingleStep(0.1)
        self.angle.setSuffix("°")
        self.angle.setToolTip("Turns the frame. Above 0 is clockwise.")
        self.angle.valueChanged.connect(lambda v: self._change("angle", angle=v))
        form.addRow("Turn", self.angle)
        tools.addLayout(form)

        self.enabled_box = QCheckBox("Can stretch to any size")
        self.enabled_box.setToolTip(
            "Lets the game resize the frame without changing its corners."
        )
        self.enabled_box.toggled.connect(lambda on: self._change(enabled=on))
        tools.addWidget(self.enabled_box)

        self._options = QWidget()
        tools.addWidget(self._options)
        options = QVBoxLayout(self._options)
        options.setContentsMargins(0, 0, 0, 0)
        self.auto_guides = QCheckBox("Place guides automatically")
        self.auto_guides.setToolTip(
            "The guides mark off the corners. Drag them in the main view to move "
            "them yourself."
        )
        self.auto_guides.toggled.connect(self._auto_guides_edited)
        options.addWidget(self.auto_guides)
        grid = QGridLayout()
        self.margins: list[QSpinBox] = []
        for index, name in enumerate(("Left", "Top", "Right", "Bottom")):
            box = QSpinBox()
            box.setRange(0, 4096)
            box.setSuffix(" px")
            box.setToolTip("How far this guide is from the edge.")
            box.valueChanged.connect(self._margins_edited)
            self.margins.append(box)
            row, column = divmod(index, 2)
            grid.addWidget(QLabel(name), row, column * 2)
            grid.addWidget(box, row, column * 2 + 1)
        options.addLayout(grid)

        side_form = QFormLayout()
        self.horizontal = self._choice(SIDE_LABELS, SIDE_TIP, "horizontal")
        self.vertical = self._choice(SIDE_LABELS, SIDE_TIP, "vertical")
        self.centre = self._choice(
            CENTRE_LABELS,
            "What shows behind your menu's text. Keep leaves it as Gemini drew it. "
            "Plain fills it with one colour. See-through lets the game show behind.",
            "centre",
        )
        side_form.addRow("When wider", self.horizontal)
        side_form.addRow("When taller", self.vertical)
        side_form.addRow("Middle", self.centre)
        self.centre_colour = QPushButton()
        self.centre_colour.setToolTip(
            "Choose the middle's colour. Until you do, it is matched to the image."
        )
        self.centre_colour.clicked.connect(self._choose_colour)
        side_form.addRow("Middle colour", self.centre_colour)
        options.addLayout(side_form)
        self.clean = QCheckBox("Clean up the sides")
        self.clean.setToolTip(
            "Stops cracks and grain from smearing when stretched, and hides the "
            "joins when repeated. Corners aren't touched."
        )
        self.clean.toggled.connect(lambda on: self._change(clean=on))
        options.addWidget(self.clean)
        self._bar_options = QWidget()
        bar = QVBoxLayout(self._bar_options)
        bar.setContentsMargins(0, 0, 0, 0)
        self.auto_inset = QCheckBox("Find where the fill goes")
        self.auto_inset.setToolTip(
            "Measures the empty opening inside the frame. Turn it off to set it "
            "yourself, such as when the frame's middle is painted."
        )
        self.auto_inset.toggled.connect(self._auto_inset_edited)
        bar.addWidget(self.auto_inset)
        inset_form = QFormLayout()
        self.inset_x, self.inset_y = QSpinBox(), QSpinBox()
        for box, label in (
            (self.inset_x, "Fill from sides"),
            (self.inset_y, "Fill from top"),
        ):
            box.setRange(0, 2048)
            box.setSuffix(" px")
            box.setToolTip("How far in from the frame's edge the coloured part starts.")
            box.valueChanged.connect(self._inset_edited)
            inset_form.addRow(label, box)
        bar.addLayout(inset_form)
        options.addWidget(self._bar_options)
        self.test_button = QPushButton("Stretch test...")
        self.test_button.setToolTip(
            "Opens a window that shows the frame at any size, as Godot draws it."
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

    def _choice(
        self, labels: tuple[tuple[str, str], ...], tip: str, key: str
    ) -> QComboBox:
        box = QComboBox()
        for label, value in labels:
            box.addItem(label, value)
        box.setToolTip(tip)
        box.currentIndexChanged.connect(
            lambda: self._change(**{key: box.currentData()})
        )
        return box

    def set_active(self, active: bool) -> None:
        """Turn the panel on for an open image, or off when there is none."""
        self.widget().setEnabled(active)

    def show_settings(self, settings: FrameSettings, spec: OutputSpec) -> None:
        """Display settings, such as after an undo."""
        self._settings = settings
        self._showing = True
        self._not_frame.setVisible(not spec.is_frame)
        self._tools.setVisible(spec.is_frame)
        self._bar_options.setVisible(spec.has_opening)
        self.auto_inset.setChecked(settings.fill_inset is None)
        for box in (self.inset_x, self.inset_y):
            box.setEnabled(settings.fill_inset is not None)
        for box in (self.horizontal, self.vertical):
            box.setEnabled(spec.layout != FILL_LAYOUT)  # Godot only stretches fills
        self.enabled_box.setChecked(settings.enabled)
        self._options.setEnabled(settings.enabled)
        self.auto_angle.setChecked(settings.angle is None)
        self.auto_guides.setChecked(settings.guides is None)
        self.angle.setEnabled(settings.angle is not None)
        if settings.angle is not None:
            self.angle.setValue(settings.angle)
        for box in self.margins:
            box.setEnabled(settings.guides is not None)
        for box, value in (
            (self.horizontal, settings.horizontal),
            (self.vertical, settings.vertical),
            (self.centre, settings.centre),
        ):
            box.setCurrentIndex(box.findData(value))
        self.clean.setChecked(settings.clean)
        self.centre_colour.setEnabled(settings.centre == PLAIN)
        self.centre_colour.setText(settings.centre_colour or "Matched automatically")
        icon = QIcon()
        if settings.centre_colour:
            pixmap = QPixmap(16, 16)
            pixmap.fill(QColor(settings.centre_colour))
            icon = QIcon(pixmap)
        self.centre_colour.setIcon(icon)
        self._showing = False

    def show_result(
        self,
        guides: Guides | None,
        size: Size,
        angle: float,
        opening: Guides | None = None,
    ) -> None:
        """Display what was measured, and the guides in finished pixels."""
        self._guides, self._size, self._angle = guides, size, angle
        self._opening = opening
        self._showing = True
        self.angle.setValue(angle)
        if opening is not None:
            self.inset_x.setValue(opening[0])
            self.inset_y.setValue(opening[1])
        for box, value in zip(self.margins, guides or (0, 0, 0, 0), strict=True):
            box.setValue(value)
        self.test_button.setEnabled(guides is not None)
        self._showing = False

    def move_guides(self, guides: Guides) -> None:
        """Use guides dragged by hand, as one undoable change per drag."""
        guides = clamp_guides(guides, *self._size)
        self._change("guides", guides=guides_to_fractions(guides, *self._size))

    def _change(self, key: str = "", **values: object) -> None:
        if not self._showing:
            self.settings_changed.emit(replace(self._settings, **values), key)

    def _choose_colour(self) -> None:
        chosen = QColorDialog.getColor(
            QColor(self._settings.centre_colour or "#2A1E14"), self, "Middle colour"
        )
        if chosen.isValid():
            self._change(centre_colour=chosen.name().upper())

    def _auto_angle_edited(self, on: bool) -> None:
        self._change(angle=None if on else self._angle)

    def _auto_guides_edited(self, on: bool) -> None:
        if on or self._guides is None:
            self._change(guides=None)
        else:
            self._change(guides=guides_to_fractions(self._guides, *self._size))

    def _auto_inset_edited(self, on: bool) -> None:
        if on or self._opening is None:
            self._change(fill_inset=None)
        else:
            self._use_inset(self._opening[0], self._opening[1], "")

    def _inset_edited(self) -> None:
        if not self._showing:
            self._use_inset(self.inset_x.value(), self.inset_y.value(), "fill_inset")

    def _use_inset(self, across: int, down: int, key: str) -> None:
        width, height = self._size
        inset = (min(across / width, 0.5), min(down / height, 0.5))
        self._change(key, fill_inset=inset)

    def _margins_edited(self) -> None:
        if not self._showing:
            left, top, right, bottom = (box.value() for box in self.margins)
            self.move_guides((left, top, right, bottom))
