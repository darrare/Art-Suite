"""The panel for adjusting colours and matching them to another picture."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.colour import MOST, ColourSettings, without_match
from ui.background_panel import LabelledSlider
from ui.picture_row import PictureRow

SLIDERS = (
    (
        "brightness",
        "Brightness",
        "Lighter or darker. Black outlines and white glints stay as they are.",
    ),
    (
        "contrast",
        "Contrast",
        "Higher makes light parts lighter and dark parts darker, so shapes stand out. "
        "Lower makes the picture softer and calmer.",
    ),
    (
        "warmth",
        "Warmth",
        "Higher is more yellow, like candle light. Lower is bluer, like moonlight.",
    ),
    (
        "strength",
        "Colour strength",
        "Higher is more colourful. The lowest is grey, such as for something disabled.",
    ),
)


class ColourPanel(QScrollArea):
    """Edits the colour settings of the open image."""

    settings_changed = Signal(object, str)  # new settings, key for merging undo
    match_requested = Signal(str)  # the name of the picture to match
    pictures_wanted = Signal()  # call ``list_pictures`` before returning
    drag_ended = Signal()
    reset_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = ColourSettings()
        # The main window replaces this, since it has the thumbnails.
        self.picture_of: Callable[[str], QIcon] = lambda name: QIcon()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        self.setWidget(content)
        layout = QVBoxLayout(content)

        self.match_button = QPushButton("Match another picture...")
        self.match_button.setToolTip(
            "Gives this picture the overall colours of another one, so that they look "
            "like they belong together. Works best between similar things, such as two "
            "wooden frames."
        )
        self.menu = QMenu(self.match_button)
        self.menu.aboutToShow.connect(self.pictures_wanted)
        self.match_button.setMenu(self.menu)
        layout.addWidget(self.match_button)

        self._matching = QWidget()
        layout.addWidget(self._matching)
        self._match_layout = QVBoxLayout(self._matching)
        self._match_layout.setContentsMargins(0, 0, 0, 0)
        self._row: PictureRow | None = None
        self.amount = LabelledSlider(
            "How much", "100 matches fully. Lower it to meet somewhere in between."
        )
        self.amount.value_changed.connect(lambda v: self._change("amount", amount=v))
        self.amount.released.connect(self.drag_ended)
        self._match_layout.addWidget(self.amount)
        note = QLabel(
            "This copied the other picture's colours as they are now. If you change "
            "that picture later, choose it again."
        )
        note.setWordWrap(True)
        self._match_layout.addWidget(note)

        layout.addSpacing(6)
        self.sliders: dict[str, LabelledSlider] = {}
        for key, title, tip in SLIDERS:
            slider = LabelledSlider(title, f"{tip} 0 changes nothing.", least=-MOST)
            slider.value_changed.connect(
                lambda value, name=key: self._change(name, **{name: value})
            )
            slider.released.connect(self.drag_ended)
            layout.addWidget(slider)
            self.sliders[key] = slider

        self.reset_button = QPushButton("Reset")
        self.reset_button.setToolTip(
            "Go back to the picture's own colours. Ctrl+Z undoes it."
        )
        self.reset_button.clicked.connect(self.reset_requested)
        layout.addWidget(self.reset_button)
        layout.addStretch()
        self.show_settings(self._settings)
        self.set_active(False)

    def set_active(self, active: bool) -> None:
        """Turn the panel on for an open image, or off when there is none."""
        self.widget().setEnabled(active)

    def show_settings(self, settings: ColourSettings) -> None:
        """Display settings, such as after an undo."""
        self._settings = settings
        for key, slider in self.sliders.items():
            slider.set_value(getattr(settings, key))
        self.amount.set_value(settings.amount)
        name = settings.match_name if settings.match is not None else None
        self._matching.setVisible(name is not None)
        if self._row is not None and self._row.label.text() != name:
            self._row.deleteLater()
            self._row = None
        if self._row is None and name is not None:
            self._row = PictureRow(name, self.picture_of(name))
            self._row.removed.connect(
                lambda: self.settings_changed.emit(without_match(self._settings), "")
            )
            self._match_layout.insertWidget(0, self._row)

    def list_pictures(self, names: list[str]) -> None:
        """Fill the menu with the pictures that can be matched."""
        self.menu.clear()
        for name in names:
            action = self.menu.addAction(name.replace("&", "&&"))
            action.setIcon(self.picture_of(name))
            action.triggered.connect(lambda _=False, n=name: self.match_requested.emit(n))
        if not names:
            self.menu.addAction("There are no other pictures").setEnabled(False)

    def _change(self, key: str, **values: int) -> None:
        self.settings_changed.emit(replace(self._settings, **values), key)
