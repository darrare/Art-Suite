"""The panel for resizing and sharpening."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QLabel,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.project import ASSET_TYPES
from core.resize import OutputSpec, ResizeSettings
from ui.background_panel import LabelledSlider
from ui.export_panel import TYPE_LABELS
from ui.project_dialog import SizeEdit

ALIGNMENTS = (("Centre", "centre"), ("Bottom", "bottom"))


class ResizePanel(QScrollArea):
    """Edits the resize settings of the open image."""

    settings_changed = Signal(object, str)  # new settings, key for merging undo
    type_changed = Signal(str)
    drag_ended = Signal()
    reset_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = ResizeSettings()
        self._spec = OutputSpec()
        self._showing = False  # True while displaying values, not editing them
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumSize(270, 200)
        content = QWidget()
        self.setWidget(content)
        layout = QVBoxLayout(content)

        self.enabled_box = QCheckBox("Resize for the game")
        self.enabled_box.setToolTip(
            "Shrinks the image to the size the game uses. Your original is kept."
        )
        self.enabled_box.toggled.connect(lambda on: self._change(enabled=on))
        layout.addWidget(self.enabled_box)
        self._sheet_hint = QLabel(
            "This looks like a sheet of several images. Resizing would shrink the "
            "whole sheet into one asset."
        )
        self._sheet_hint.setWordWrap(True)
        layout.addWidget(self._sheet_hint)

        self._options = QWidget()
        layout.addWidget(self._options)
        options = QVBoxLayout(self._options)
        options.setContentsMargins(0, 0, 0, 0)
        self._form = QFormLayout()
        options.addLayout(self._form)

        self.type_choice = QComboBox()
        self.type_choice.setToolTip("Decides the project's usual size for this image.")
        for kind in ASSET_TYPES:
            self.type_choice.addItem(TYPE_LABELS[kind], kind)
        self.type_choice.currentIndexChanged.connect(self._type_edited)
        self._form.addRow("Type", self.type_choice)

        self.size_choice = QComboBox()
        self.size_choice.addItems(["", "Custom"])
        self.size_choice.setToolTip(
            "The project's size keeps assets matching. Use a custom size for "
            "one-offs, such as a large boss."
        )
        self.size_choice.currentIndexChanged.connect(self._size_mode_edited)
        self._form.addRow("Size", self.size_choice)
        self.custom_size = SizeEdit("Of the finished asset.")
        self.custom_size.size_changed.connect(
            lambda: self._change("size", size=self.custom_size.size_value())
        )
        self._form.addRow("", self.custom_size)

        self.trim = QCheckBox("Cut off empty space first")
        self.trim.setToolTip(
            "Makes the subject as large as possible. Turn off to keep the "
            "subject's position in the original image."
        )
        self.trim.toggled.connect(lambda on: self._change(trim=on))
        self._form.addRow("", self.trim)

        self.margin = QSpinBox()
        self.margin.setRange(0, 512)
        self.margin.setSuffix(" px")
        self.margin.setToolTip(
            "Empty pixels to leave around the subject, so it doesn't touch the "
            "edge of an inventory slot."
        )
        self.margin.valueChanged.connect(lambda v: self._change("margin", margin=v))
        self._form.addRow("Empty border", self.margin)

        self.align = QComboBox()
        for label, value in ALIGNMENTS:
            self.align.addItem(label, value)
        self.align.setToolTip(
            "Centre suits icons. Bottom suits characters and objects that stand on "
            "the ground."
        )
        self.align.currentIndexChanged.connect(
            lambda: self._change(align=self.align.currentData())
        )
        self._form.addRow("Position", self.align)

        self._pixel_options = QWidget()
        options.addWidget(self._pixel_options)
        pixel = QVBoxLayout(self._pixel_options)
        pixel.setContentsMargins(0, 0, 0, 0)
        pixel_form = QFormLayout()
        pixel.addLayout(pixel_form)
        self.colour_limit = QSpinBox()
        self.colour_limit.setRange(0, 256)
        self.colour_limit.setSpecialValueText("Project setting")
        self.colour_limit.setToolTip(
            "Fewer colours look cleaner and more retro. The lowest setting follows "
            "the project's colour rules."
        )
        self.colour_limit.valueChanged.connect(
            lambda v: self._change("colour_limit", colour_limit=v)
        )
        pixel_form.addRow("Most colours", self.colour_limit)
        self.block = QDoubleSpinBox()
        self.block.setRange(0, 256)
        self.block.setSingleStep(0.5)
        self.block.setDecimals(2)
        self.block.setSpecialValueText("Fit to size")
        self.block.setToolTip(
            "How many pixels of the original make one square of its pixel art. Zoom "
            "in on the original to measure one. Squares too small to fit the size "
            "above are enlarged until they do."
        )
        self.block.valueChanged.connect(lambda v: self._change("block", block=v))
        pixel_form.addRow("Square size", self.block)
        self.shift_x = LabelledSlider(
            "Move grid across",
            "Lines the grid up with the drawn squares. Try it if outlines look "
            "broken or uneven.",
        )
        self.shift_y = LabelledSlider("Move grid down", self.shift_x.toolTip())
        pixel.addWidget(self.shift_x)
        pixel.addWidget(self.shift_y)

        self.sharpen = LabelledSlider(
            "Sharpen",
            "Brings back detail lost by shrinking. Around 35 suits painted art. Too "
            "much looks harsh.",
        )
        layout.addWidget(self.sharpen)
        for key, slider in (
            ("shift_x", self.shift_x),
            ("shift_y", self.shift_y),
            ("sharpen", self.sharpen),
        ):
            slider.value_changed.connect(
                lambda value, name=key: self._change(name, **{name: value})
            )
            slider.released.connect(self.drag_ended)

        reset = QPushButton("Reset")
        reset.setToolTip("Go back to this tool's starting settings. Ctrl+Z undoes it.")
        reset.clicked.connect(self.reset_requested)
        self.reset_button = reset
        layout.addWidget(reset)
        layout.addStretch()
        for choice in (self.type_choice, self.size_choice, self.align):
            choice.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            choice.setMinimumContentsLength(12)
        # Wide enough for every row, so nothing is cut off on the right.
        scroll_bar = self.verticalScrollBar().sizeHint().width()
        self.setMinimumWidth(content.minimumSizeHint().width() + scroll_bar)
        self.set_active(False)

    def set_active(self, active: bool, is_sheet: bool = False) -> None:
        """Turn the panel on for an open image, or off when there is none."""
        self.widget().setEnabled(active)
        self._sheet_hint.setVisible(active and is_sheet)

    def show_settings(
        self, settings: ResizeSettings, spec: OutputSpec, asset_type: str
    ) -> None:
        """Display settings, such as after an undo."""
        self._showing = True
        self._settings = settings
        self._spec = spec
        self.enabled_box.setChecked(settings.enabled)
        self._options.setEnabled(settings.enabled)
        self.type_choice.setCurrentIndex(ASSET_TYPES.index(asset_type))
        self.size_choice.setItemText(
            0, f"Project's size ({spec.size[0]} x {spec.size[1]})"
        )
        self.size_choice.setCurrentIndex(0 if settings.size is None else 1)
        self._form.setRowVisible(self.custom_size, settings.size is not None)
        if settings.size is not None:
            self.custom_size.set_size(settings.size)
        self.trim.setChecked(settings.trim)
        self.margin.setValue(settings.margin)
        self.align.setCurrentIndex(self.align.findData(settings.align))
        self._pixel_options.setVisible(spec.pixel_art)
        self.colour_limit.setValue(settings.colour_limit)
        self.block.setValue(settings.block)
        self.shift_x.set_value(settings.shift_x)
        self.shift_y.set_value(settings.shift_y)
        self.sharpen.set_value(settings.sharpen)
        self._showing = False

    def _change(self, key: str = "", **values: object) -> None:
        if not self._showing:
            self.settings_changed.emit(replace(self._settings, **values), key)

    def _type_edited(self) -> None:
        if not self._showing:
            self.type_changed.emit(self.type_choice.currentData())

    def _size_mode_edited(self, index: int) -> None:
        self._change(size=self._spec.size if index == 1 else None)
