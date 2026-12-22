"""The panel for resizing and sharpening."""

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
    QLabel,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.outline import MAX_WIDTH, OutlineSettings
from core.resize import OutputSpec, ResizeSettings, is_pixel_art
from core.sheet import Piece
from ui.background_panel import LabelledSlider
from ui.project_dialog import SizeEdit

ALIGNMENTS = (("Centre", "centre"), ("Bottom", "bottom"))


class ResizePanel(QScrollArea):
    """Edits the resize settings of the open image."""

    settings_changed = Signal(object, str)  # new settings, key for merging undo
    outline_changed = Signal(object, str)
    drag_ended = Signal()
    reset_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = ResizeSettings()
        self._outline = OutlineSettings()
        self._spec = OutputSpec()
        self._showing = False  # True while displaying values, not editing them
        self._repeats = False  # a tile, on which a border would show at every join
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
            "This looks like a sheet of several images. Turn on splitting in the "
            "Sheet tab, or the whole sheet will become one asset."
        )
        self._sheet_hint.setWordWrap(True)
        layout.addWidget(self._sheet_hint)

        self._options = QWidget()
        layout.addWidget(self._options)
        options = QVBoxLayout(self._options)
        options.setContentsMargins(0, 0, 0, 0)
        self._form = QFormLayout()
        options.addLayout(self._form)


        self.size_choice = QComboBox()
        self.size_choice.addItems(["", "Custom"])
        self.size_choice.setToolTip(
            "The project's size keeps assets matching. Use a custom size for "
            "one-offs, such as a large boss."
        )
        self.size_choice.currentIndexChanged.connect(self._size_mode_edited)
        self._form.addRow("Size", self.size_choice)
        self._height_hint = QLabel(
            "How tall the character is when it stands. All its actions follow this size, "
            "the sharpening, the border and the colours."
        )
        self._height_hint.setWordWrap(True)
        self._form.addRow(self._height_hint)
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

        self.sharpen = LabelledSlider(
            "Sharpen",
            "Brings back detail lost by shrinking. Around 35 suits painted art. Too "
            "much looks harsh.",
        )
        layout.addWidget(self.sharpen)

        outline_form = QFormLayout()
        self.outline_width = QSpinBox()
        self.outline_width.setRange(0, MAX_WIDTH)
        self.outline_width.setSuffix(" px")
        self.outline_width.setSpecialValueText("None")
        self.outline_width.setToolTip(
            "Draws a border around the subject's shape so it stands out. 1 to 3 "
            "suits a 64 px icon. The subject shrinks slightly to make room."
        )
        self.outline_width.valueChanged.connect(
            lambda v: self._change_outline("outline_width", width=v)
        )
        outline_form.addRow("Border", self.outline_width)
        self.outline_colour = QPushButton()
        self.outline_colour.setToolTip("Choose the border's colour.")
        self.outline_colour.clicked.connect(self._choose_colour)
        outline_form.addRow("Border colour", self.outline_colour)
        layout.addLayout(outline_form)

        self.pixels = QCheckBox("Make it pixel art")
        self.pixels.setToolTip(
            "Gives the finished image, border included, hard edges and few colours. "
            "If Gemini drew it as pixel art, its uneven squares become true pixels."
        )
        self.pixels.toggled.connect(lambda on: self._change(pixels=on))
        layout.addWidget(self.pixels)
        self._drawn_hint = QLabel()
        self._drawn_hint.setWordWrap(True)
        layout.addWidget(self._drawn_hint)
        self._pixel_options = QWidget()
        self._pixel_options.setObjectName("pixel_options")
        layout.addWidget(self._pixel_options)
        pixel = QVBoxLayout(self._pixel_options)
        pixel.setContentsMargins(0, 0, 0, 0)
        self._pixel_form = pixel_form = QFormLayout()
        pixel.addLayout(pixel_form)
        self.colour_limit = QSpinBox()
        self.colour_limit.setRange(0, 256)
        self.colour_limit.setSpecialValueText("Automatic")
        self.colour_limit.setToolTip(
            "Fewer colours look cleaner and more retro. Automatic follows the "
            "project's colour rules, or uses 24 if it has none."
        )
        self.colour_limit.valueChanged.connect(
            lambda v: self._change("colour_limit", colour_limit=v)
        )
        pixel_form.addRow("Most colours", self.colour_limit)
        self.block = QDoubleSpinBox()
        self.block.setRange(0, 256)
        self.block.setSingleStep(0.5)
        self.block.setDecimals(2)
        self.block.setSpecialValueText("Automatic")
        self.block.setToolTip(
            "How many pixels of the original become one pixel of the asset. Automatic "
            "keeps the pixels that Gemini drew, if it finds them. If it gets them "
            "wrong, zoom in on the original, measure one square and enter that. "
            "Enter 1 to ignore them."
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
        for choice in (self.size_choice, self.align):
            choice.setSizeAdjustPolicy(
                QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
            )
            choice.setMinimumContentsLength(12)
        # Wide enough for every row, so nothing is cut off on the right.
        scroll_bar = self.verticalScrollBar().sizeHint().width()
        self.setMinimumWidth(content.minimumSizeHint().width() + scroll_bar)
        self.show_outline(self._outline)
        self.show_sheet_hint(False)
        self.show_drawn([])
        self.set_active(False)

    def set_active(self, active: bool) -> None:
        """Turn the panel on for an open image, or off when there is none."""
        self.widget().setEnabled(active)

    def show_sheet_hint(self, visible: bool) -> None:
        """Warn that a whole sheet is about to become one asset."""
        self._sheet_hint.setVisible(visible)

    def show_drawn(self, pieces: list[Piece]) -> None:
        """Say whether the image turned out to be drawn as pixel art."""
        sizes = [piece.drawn for piece in pieces if piece.drawn is not None]
        self._drawn_hint.setVisible(bool(sizes))
        if not sizes:
            return
        widest, tallest = max(w for w, _ in sizes), max(h for _, h in sizes)
        if len(pieces) == 1:
            text = f"Gemini drew this as {widest} x {tallest} pixels."
        else:
            text = f"Gemini drew {len(sizes)} of these as pixel art, up to {widest} x "
            text += f"{tallest} pixels."
        room = self._settings.size or self._spec.size
        taken = 2 * (self._settings.margin + self._outline.width)
        if widest > room[0] - taken or tallest > room[1] - taken:
            text += (
                f" That is too many for {room[0]} x {room[1]}, so some detail is lost. "
                "Ask Gemini for fewer, larger pixels, or use a bigger size."
            )
        self._drawn_hint.setText(text)

    def show_outline(self, outline: OutlineSettings) -> None:
        """Display the border settings, such as after an undo."""
        self._outline = outline
        self._showing = True
        self.outline_width.setValue(outline.width)
        self._showing = False
        pixmap = QPixmap(16, 16)
        pixmap.fill(QColor(outline.colour))
        self.outline_colour.setIcon(QIcon(pixmap))
        self.outline_colour.setText(outline.colour)
        self.outline_colour.setEnabled(outline.width > 0 and not self._repeats)

    def _change_outline(self, key: str, **values: object) -> None:
        if not self._showing:
            self.outline_changed.emit(replace(self._outline, **values), key)

    def _choose_colour(self) -> None:
        chosen = QColorDialog.getColor(
            QColor(self._outline.colour), self, "Border colour"
        )
        if chosen.isValid():
            self._change_outline("", colour=chosen.name().upper())

    def show_settings(
        self,
        settings: ResizeSettings,
        spec: OutputSpec,
        repeats: bool = False,
    ) -> None:
        """Display settings, such as after an undo.

        ``repeats`` turns off what would show at the joins of a repeating tile.
        """
        self._showing = True
        self._settings = settings
        self._spec = spec
        self.enabled_box.setChecked(settings.enabled)
        self._options.setEnabled(settings.enabled)
        # A character's poses all need the same treatment, or it would jump about.
        poses = spec.is_character
        size = f"{spec.size[0]} x {spec.size[1]}"
        if poses:
            size = f"{spec.size[1]} tall"
        self.size_choice.setItemText(0, f"Project's size ({size})")
        self.custom_size.set_only_height(poses)
        self._form.setRowVisible(self._height_hint, poses)
        for row in (self.trim, self.margin, self.align):
            self._form.setRowVisible(row, not poses)
        self._pixel_form.setRowVisible(self.block, not poses)
        self.size_choice.setCurrentIndex(0 if settings.size is None else 1)
        self._form.setRowVisible(self.custom_size, settings.size is not None)
        if settings.size is not None:
            self.custom_size.set_size(settings.size)
        self.trim.setChecked(settings.trim)
        self.margin.setValue(settings.margin)
        self.align.setCurrentIndex(self.align.findData(settings.align))
        # A pixel art project makes everything pixel art, so there is no choice.
        self.pixels.setVisible(not spec.pixel_art)
        self.pixels.setEnabled(settings.enabled)
        self.pixels.setChecked(settings.pixels)
        self._pixel_options.setVisible(is_pixel_art(settings, spec))
        self._pixel_options.setEnabled(settings.enabled)
        for slider in (self.shift_x, self.shift_y):  # only an even grid can be moved
            slider.setVisible((spec.pixel_art or settings.block > 0) and not poses)
        self.colour_limit.setValue(settings.colour_limit)
        self.block.setValue(settings.block)
        self.shift_x.set_value(settings.shift_x)
        self.shift_y.set_value(settings.shift_y)
        self.sharpen.set_value(settings.sharpen)
        for control in (
            self.trim,
            self.margin,
            self.align,
            self.outline_width,
            self.block,
        ):
            control.setEnabled(not repeats)
        self._repeats = repeats
        self._showing = False

    def _change(self, key: str = "", **values: object) -> None:
        if not self._showing:
            self.settings_changed.emit(replace(self._settings, **values), key)

    def _size_mode_edited(self, index: int) -> None:
        self._change(size=self._spec.size if index == 1 else None)
