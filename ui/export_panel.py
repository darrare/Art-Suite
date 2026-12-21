"""The panel for naming and saving a finished asset."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from core.export import make_asset_id
from core.project import ASSET_TYPES, Project, ProjectError, Size, is_usual_size

TYPE_LABELS = {
    "icon": "Icon",
    "tile": "Tile (repeating surface)",
    "frame": "Frame (menu border)",
    "sprite": "Sprite (character or object)",
}


class ExportPanel(QWidget):
    """Chooses an asset's type and name, and shows the ID the game will use."""

    details_changed = Signal(str, str)  # asset type, name
    export_requested = Signal()
    review_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._project: Project | None = None
        self._size: Size | None = None
        self._cells = 0  # in the grid, or 0 if the image isn't split

        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
        self.type_choice = QComboBox()
        self.type_choice.setToolTip("What the game will use this image for.")
        for kind in ASSET_TYPES:
            self.type_choice.addItem(TYPE_LABELS[kind], kind)
        form.addRow("Type", self.type_choice)
        self.name = QLineEdit()
        self.name.setPlaceholderText("such as: copper ore")
        self.name.setToolTip("What it is, in a word or two.")
        self.name.setAcceptDrops(False)
        form.addRow("Name", self.name)
        self._id = QLabel()
        self._id.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._id.setWordWrap(True)
        self._id.setToolTip("The file name, and the name your game uses for it.")
        form.addRow("Saved as", self._id)
        self._size_label = QLabel()
        self._size_label.setWordWrap(True)
        form.addRow("Size", self._size_label)

        self.export_button = QPushButton("Save asset")
        self.export_button.clicked.connect(self.export_requested)
        layout.addWidget(self.export_button)
        self.review_button = QPushButton("Review output...")
        self.review_button.setToolTip(
            "See everything saved for the game, and delete what you don't want."
        )
        self.review_button.clicked.connect(self.review_requested)
        layout.addWidget(self.review_button)
        self._message = QLabel()
        self._message.setWordWrap(True)
        self._message.setTextFormat(Qt.TextFormat.PlainText)
        self._message.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        layout.addWidget(self._message)
        layout.addStretch()

        # Long names wrap or clip instead of widening the whole panel.
        for label in (self._id, self._size_label, self._message):
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)

        self.type_choice.currentIndexChanged.connect(self._edited)
        self.name.textChanged.connect(self._edited)
        self.show_asset(None, None)

    @property
    def asset_type(self) -> str:
        """The chosen type."""
        return self.type_choice.currentData()

    def show_asset(
        self,
        project: Project | None,
        size: Size | None,
        asset_type: str = "icon",
        name: str = "",
    ) -> None:
        """Show the details of the open image, or that there is none."""
        self._project = project
        self._size = size
        for widget in (self.type_choice, self.name):
            widget.blockSignals(True)
        self.type_choice.setCurrentIndex(ASSET_TYPES.index(asset_type))
        self.name.setText(name)
        for widget in (self.type_choice, self.name):
            widget.blockSignals(False)
        self._message.clear()
        self.refresh()

    def set_output(self, size: Size, cells: int) -> None:
        """Show the size of what will be saved, and how many cells it has."""
        if (size, cells) != (self._size, self._cells):
            self._size = size
            self._cells = cells
            self.refresh()

    def set_type(self, asset_type: str) -> None:
        """Follow a type chosen in another panel."""
        self.type_choice.setCurrentIndex(ASSET_TYPES.index(asset_type))

    def show_message(self, text: str) -> None:
        """Say what happened after saving."""
        self._message.setText(text)

    def refresh(self) -> None:
        """Update the ID, size and button, such as after a settings change."""
        ready = self._project is not None and self._size is not None
        self.review_button.setEnabled(self._project is not None)
        self.type_choice.setEnabled(ready)
        self.name.setEnabled(ready)
        self.export_button.setEnabled(False)
        self._id.setText("–")
        self._size_label.setText("–")
        if self._project is None:
            self.export_button.setToolTip("Open a project first.")
            return
        if self._size is None:
            self.export_button.setToolTip("Open an image first.")
            return
        width, height = self._size
        text = f"{width} x {height} pixels"
        if self._cells:
            text += " each"
        usual = self._project.asset_sizes[self.asset_type]
        if not is_usual_size(self.asset_type, self._size, usual):
            text += (
                f". This project's {self.asset_type}s are usually "
                f"{usual[0]} x {usual[1]}."
            )
        self._size_label.setText(text)
        try:
            asset_id = make_asset_id(self.asset_type, self.name.text())
        except ProjectError as error:
            self.export_button.setToolTip(str(error))
            return
        if self._cells:
            digits = max(len(str(self._cells)), 2)
            asset_id = f"{asset_id}_{1:0{digits}} to {self._cells:0{digits}}"
        self._id.setText(asset_id)
        self.export_button.setText("Save all assets" if self._cells else "Save asset")
        self.export_button.setEnabled(True)
        self.export_button.setToolTip(
            "Save the finished asset (Ctrl+S)."
        )

    def _edited(self) -> None:
        self._message.clear()
        self.refresh()
        self.details_changed.emit(self.asset_type, self.name.text())
