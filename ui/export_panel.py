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

from core.actions import ACTIONS
from core.export import make_asset_id, suggest_part
from core.project import ASSET_TYPES, Project, ProjectError, Size, is_usual_size
from core.ui_kit import KINDS, is_matched, is_part

TYPE_LABELS = {
    "icon": "Icon",
    "tile": "Tile (repeating surface)",
    "terrain": "Platform pieces",
    "frame": "Frame (menu border)",
    "button": "Button",
    "bar": "Bar (health, mana)",
    "sprite": "Sprite (a still picture)",
    "character": "Character (with animations)",
}
OWN_PART = "own"  # until the user has named it
PART_LABELS = {
    "normal": "Normal",
    "hover": "Hover (mouse over it)",
    "pressed": "Pressed",
    "disabled": "Disabled (can't be used)",
    "frame": "Frame",
    "fill": "Fill (the coloured part)",
    **{action.key: action.label for action in ACTIONS},
}


class ExportPanel(QWidget):
    """Chooses an asset's type and name, and shows the ID the game will use.

    The type is in ``kind``, a separate widget to place elsewhere.
    """

    details_changed = Signal(str, str, str)  # asset type, name, part
    export_requested = Signal()
    review_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._project: Project | None = None
        self._size: Size | None = None
        self._cells = 0  # in the grid, or 0 if the image isn't split

        # The main window shows this part at the top, for every tool.
        self.kind = QWidget()
        kind_form = QFormLayout(self.kind)
        kind_form.setContentsMargins(0, 0, 0, 0)
        self.type_choice = QComboBox()
        self.type_choice.setToolTip(
            "What the game will use this picture for. It decides which tabs you see, "
            "and the usual size."
        )
        for kind in ASSET_TYPES:
            self.type_choice.addItem(TYPE_LABELS[kind], kind)
        kind_form.addRow("Type", self.type_choice)
        self._kind_form = kind_form
        self.part_choice = QComboBox()
        self.part_choice.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        kind_form.addRow("Part", self.part_choice)
        self.own_part = QLineEdit()
        self.own_part.setPlaceholderText("such as: drinks potion")
        self.own_part.setToolTip("What the character does, in a word or two.")
        self.own_part.setAcceptDrops(False)
        kind_form.addRow("", self.own_part)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)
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

        self._set_label = QLabel()
        self._set_label.setWordWrap(True)
        layout.addWidget(self._set_label)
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
        for label in (self._id, self._size_label, self._message, self._set_label):
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)

        self.type_choice.currentIndexChanged.connect(self._type_edited)
        self.part_choice.currentIndexChanged.connect(self._part_edited)
        self.own_part.textChanged.connect(self._edited)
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
        part: str = "",
    ) -> None:
        """Show the details of the open image, or that there is none."""
        self._project = project
        self._size = size
        inputs = (self.type_choice, self.name, self.part_choice, self.own_part)
        for widget in inputs:
            widget.blockSignals(True)
        self.type_choice.setCurrentIndex(ASSET_TYPES.index(asset_type))
        self.name.setText(name)
        self._list_parts(part)
        for widget in inputs:
            widget.blockSignals(False)
        self._message.clear()
        self.refresh()

    def set_output(self, size: Size, cells: int) -> None:
        """Show the size of what will be saved, and how many cells it has."""
        if (size, cells) != (self._size, self._cells):
            self._size = size
            self._cells = cells
            self.refresh()

    @property
    def part(self) -> str:
        """The chosen part, or nothing for types without parts."""
        part = self.part_choice.currentData() or ""
        return suggest_part(self.own_part.text()) or part if part == OWN_PART else part

    def _list_parts(self, chosen: str = "") -> None:
        kind = KINDS.get(self.asset_type)
        self.part_choice.clear()
        for part in kind.parts if kind else ():
            self.part_choice.addItem(PART_LABELS[part], part)
        named = kind is not None and kind.own_parts
        if named:
            self.part_choice.addItem("Something else", OWN_PART)
        place = self.part_choice.findData(chosen)
        if place < 0 and named and is_part(self.asset_type, chosen):
            place = self.part_choice.findData(OWN_PART)
            self.own_part.setText(chosen.replace("_", " "))
        self.part_choice.setCurrentIndex(max(place, 0))
        self._kind_form.setRowVisible(self.part_choice, kind is not None)
        self._kind_form.labelForField(self.part_choice).setText(
            "Action" if named else "Part"
        )
        self.part_choice.setToolTip(
            "What the character does on this sheet."
            if named
            else "Which picture of the button or bar this is."
        )
        self._show_own_part()

    def _show_own_part(self) -> None:
        own = self.part_choice.currentData() == OWN_PART
        self._kind_form.setRowVisible(self.own_part, own)

    def show_set(self, text: str) -> None:
        """Say which other pictures belong with this one."""
        self._set_label.setText(text)
        self._set_label.setVisible(bool(text))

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
        self.part_choice.setEnabled(ready)
        self.own_part.setEnabled(ready)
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
        if self.asset_type == "terrain":
            text += " for all the pieces together"
        elif self.asset_type == "character":
            text += " for each pose, with room for the widest one"
        if self._cells:
            text += " each"
        usual = self._project.asset_sizes[self.asset_type]
        usual_now = is_usual_size(self.asset_type, self._size, usual)
        if not usual_now and self.asset_type != "terrain":  # the Tile tab says more
            text += (
                f". This project's {self.asset_type}s are usually "
                f"{usual[0]} x {usual[1]}."
            )
        self._size_label.setText(text)
        try:
            asset_id = make_asset_id(self.asset_type, self.name.text())
            if self.part:
                asset_id += f"_{self.part}"
        except ProjectError as error:
            self.export_button.setToolTip(str(error))
            return
        if self._cells:
            digits = max(len(str(self._cells)), 2)
            asset_id = f"{asset_id}_{1:0{digits}} to {self._cells:0{digits}}"
        self._id.setText(asset_id)
        matched = is_matched(self.asset_type)
        self.export_button.setText(
            "Save all assets"
            if self._cells
            else "Save the whole character"
            if self.asset_type == "character"
            else "Save the whole button"
            if matched
            else "Save asset"
        )
        self.export_button.setEnabled(True)
        self.export_button.setToolTip(
            "Save every action of this character for the game (Ctrl+S)."
            if self.asset_type == "character"
            else "Save the finished asset (Ctrl+S)."
        )

    def _type_edited(self) -> None:
        self.part_choice.blockSignals(True)
        self._list_parts()
        self.part_choice.blockSignals(False)
        self._edited()

    def _part_edited(self) -> None:
        self._show_own_part()
        self._edited()

    def _edited(self) -> None:
        self._message.clear()
        self.refresh()
        self.details_changed.emit(self.asset_type, self.name.text(), self.part)
