"""The panel for making a texture repeat."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.frame import BOTH, TALL, WIDE
from core.project import Size
from core.prompts import another_version_text
from core.resize import OutputSpec
from core.terrain import MAX_VERSIONS, Terrain
from core.tile import Region, TileSettings
from ui.background_panel import LabelledSlider

REPEAT_LABELS = (
    ("In every direction", BOTH),
    ("Side by side only", WIDE),
    ("Stacked only", TALL),
)
FIRST_REGION: Region = (0.15, 0.15, 0.15, 0.15)
NOT_FOUND = (
    "Can't find the pieces. The picture needs three rows of three separate pieces, with "
    "only background between them. If it looks right, check in the Background tab that "
    "the background is completely gone."
)
MAX_EXTRA = 11
PICTURE = 32  # the size of an extra picture's thumbnail
MANY = 10  # copies across the screen from which a pattern is easy to notice


class _TickMenu(QMenu):
    """A menu that stays open while several things are ticked."""

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        action = self.actionAt(event.position().toPoint())
        if action is not None and action.isEnabled() and action.isCheckable():
            action.trigger()
        else:
            super().mouseReleaseEvent(event)


class _Chosen(QWidget):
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


class TilePanel(QScrollArea):
    """Edits the tile settings of the open image."""

    settings_changed = Signal(object, str)  # new settings, key for merging undo
    make_tile_requested = Signal()
    make_terrain_requested = Signal()
    region_requested = Signal()  # the user is about to choose a part
    test_requested = Signal()
    pictures_wanted = Signal()  # call ``list_pictures`` before returning
    drag_ended = Signal()
    reset_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = TileSettings()
        self._terrain = False
        self._listed: tuple[str, ...] = ()  # the extra pictures on screen
        # The main window replaces this, since it has the thumbnails.
        self.picture_of: Callable[[str], QIcon] = lambda name: QIcon()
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
        self.make_terrain = QPushButton("This image shows platform pieces")
        self.make_terrain.setToolTip(
            "For a picture of nine separate pieces: the corners, edges and inside of a "
            "platform. They become a set that builds a platform of any shape."
        )
        self.make_terrain.clicked.connect(self.make_terrain_requested)
        other.addWidget(self.make_terrain)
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
        self._form = form = QFormLayout()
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

        self._more = QWidget()
        more = QFormLayout(self._more)
        more.setContentsMargins(0, 0, 0, 0)
        self.versions = QSpinBox()
        self.versions.setRange(1, MAX_VERSIONS)
        self.versions.setToolTip(
            "Makes several versions of every piece, with its details in other places. "
            "The game picks one at random, so large areas don't look like a grid. With "
            "extra pictures, each picture gives this many. 1 uses the pictures exactly "
            "as they are."
        )
        self.versions.valueChanged.connect(lambda n: self._change("versions", versions=n))
        more.addRow("Versions from each picture", self.versions)
        self._chosen = QVBoxLayout()
        self._chosen.setSpacing(2)
        more.addRow(self._chosen)
        self.extra_button = QToolButton()
        self.extra_button.setText("Add other pictures...")
        self.extra_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.extra_button.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed
        )
        self.extra_button.setToolTip(
            "Optional. Uses the pieces of other pictures of the same platform too, for "
            f"details that this one doesn't have. Tick up to {MAX_EXTRA}. They should be "
            "the same picture with small changes, or the pieces won't look like one "
            "place."
        )
        self._extra_menu = _TickMenu(self.extra_button)
        self._extra_menu.setToolTipsVisible(True)
        self._extra_menu.aboutToShow.connect(self.pictures_wanted)
        self.extra_button.setMenu(self._extra_menu)
        more.addRow(self.extra_button)
        self.copy_button = QPushButton("Copy prompt for another picture")
        self.copy_button.setToolTip(
            "Copies a request for a slightly different picture. In Gemini, attach this "
            "picture and paste it. Then put the result in the project's input folder "
            "and add it above. Do this as often as you like."
        )
        self.copy_button.clicked.connect(self._copy_prompt)
        self._copied_timer = QTimer(self)
        self._copied_timer.setSingleShot(True)
        self._copied_timer.setInterval(1500)
        self._copied_timer.timeout.connect(
            lambda: self.copy_button.setText("Copy prompt for another picture")
        )
        more.addRow(self.copy_button)
        options.addWidget(self._more)

        self._facts = QLabel()
        self._facts.setWordWrap(True)
        options.addWidget(self._facts)
        self.test_button = QPushButton("See it repeated")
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
        self._terrain = spec.is_terrain
        self._not_tile.setVisible(not (spec.is_tile or spec.is_terrain))
        self._tools.setVisible(spec.is_tile or spec.is_terrain)
        self.enabled_box.setVisible(spec.is_tile)
        self.enabled_box.setChecked(settings.enabled)
        self._options.setEnabled(settings.enabled or spec.is_terrain)
        self._form.setRowVisible(self.repeats, spec.is_tile)
        self.part_box.setVisible(spec.is_tile)
        self._more.setVisible(spec.is_terrain)
        self.versions.setValue(settings.versions)
        self._show_chosen(settings.extra)
        self.test_button.setText(
            "Try it in a level" if spec.is_terrain else "See it repeated"
        )
        self.test_button.setToolTip(
            "Opens a small level that you can change by drawing in it."
            if spec.is_terrain
            else "Opens a window filled with copies, at the size they have in the game."
        )
        self.repeats.setCurrentIndex(self.repeats.findData(settings.repeats))
        self.join.set_value(settings.join)
        self.part_box.setChecked(settings.region is not None)
        self.part_box.setEnabled(not is_sheet)  # the sheet's cells are the parts
        self._showing = False

    def list_pictures(self, names: list[str]) -> None:
        """Offer these pictures as extra ones, with the ones in use ticked."""
        self._extra_menu.clear()
        chosen = self._settings.extra
        for name in [*names, *(n for n in chosen if n not in names)]:
            action = self._extra_menu.addAction(name.replace("&", "&&"))
            action.setCheckable(True)
            action.setChecked(name in chosen)
            action.setIcon(self.picture_of(name))
            action.toggled.connect(lambda on, n=name: self._extra_edited(n, on))
        self._limit_choice()
        if self._extra_menu.isEmpty():
            self._extra_menu.addAction("There are no other pictures").setEnabled(False)

    def _extra_edited(self, name: str, on: bool) -> None:
        kept = tuple(n for n in self._settings.extra if n != name)
        self._change(extra=(*kept, name) if on else kept)
        self._limit_choice()

    def _limit_choice(self) -> None:
        """Once enough pictures are ticked, only let them be unticked."""
        full = len(self._settings.extra) >= MAX_EXTRA
        for action in self._extra_menu.actions():
            if action.isCheckable():
                action.setEnabled(action.isChecked() or not full)

    def _show_chosen(self, names: tuple[str, ...]) -> None:
        """List the extra pictures in use."""
        if names == self._listed:
            return
        self._listed = names
        while self._chosen.count():
            self._chosen.takeAt(0).widget().deleteLater()
        for name in names:
            row = _Chosen(name, self.picture_of(name))
            row.removed.connect(lambda n=name: self._extra_edited(n, False))
            self._chosen.addWidget(row)

    def _copy_prompt(self) -> None:
        QApplication.clipboard().setText(another_version_text())
        self.copy_button.setText("Copied")
        self._copied_timer.start()

    def show_terrain(self, terrain: Terrain | None, screen: Size) -> None:
        """Say what was made of a picture of platform pieces, or that it failed."""
        self.test_button.setEnabled(terrain is not None)
        if terrain is None:
            self._facts.setText(NOT_FOUND)
            return
        tile = terrain.tile
        problem = ""
        if terrain.unused:
            problem = (
                f"Can't find nine pieces in {', '.join(terrain.unused)}, so it isn't "
                "used. Open it to check that its background is gone, or untick it.\n\n"
            )
        times = f", in {terrain.versions} versions" if terrain.versions > 1 else ""
        pictures = 1 + len(self._settings.extra) - len(terrain.unused)
        if pictures > 1:
            times += f" from {pictures} pictures"
        if terrain.versions < pictures * self._settings.versions:
            times += " (the most that fits, so some were left out)"
        across, down = (max(round(a / b), 1) for a, b in zip(screen, tile, strict=True))
        self._facts.setText(
            f"{problem}Found all nine pieces, and made the 47 that a level needs"
            f"{times}. Each is "
            f"{tile[0]} x {tile[1]} pixels, so the game's screen is about {across} "
            f"tiles wide and {down} high. Change the size in the Resize tab.\n\nThe "
            "finished picture looks jumbled, because it holds every piece side by side. "
            "To see them put together, try them in a level."
        )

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
