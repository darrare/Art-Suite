"""The window for creating a project or changing its settings."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.project import (
    ASSET_TYPES,
    MAX_SIZE,
    PRESETS,
    ArtStyle,
    Palette,
    Project,
    ProjectError,
    Size,
    create_project,
    default_asset_sizes,
    parse_colours,
    save_project,
)

STYLE_LABELS = {
    ArtStyle.PIXEL: "Pixel art (visible squares)",
    ArtStyle.SMOOTH: "Painted (smooth, detailed)",
}
SIZE_TIPS = {
    "icon": "Inventory items, skills and buttons.",
    "tile": "Ground and wall squares that repeat.",
    "terrain": "One tile of a platform. A level is built from many of them.",
    "frame": "Menu panels and borders.",
    "button": "The most a button's picture may measure. The game stretches it.",
    "bar": "The most a health bar's picture may measure. The game stretches it.",
    "sprite": "Objects in the world, and characters that don't move.",
    "character": "How tall a moving character is when it stands.",
}
NO_PALETTE, LIMIT, FIXED = range(3)


class SizeEdit(QWidget):
    """A width and height in pixels."""

    size_changed = Signal()

    def __init__(self, tip: str) -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._width, self._height = QSpinBox(), QSpinBox()
        for box, side in ((self._width, "Width"), (self._height, "Height")):
            box.setRange(1, MAX_SIZE)
            box.setSuffix(" px")
            box.setToolTip(f"{side}. {tip}")
            box.valueChanged.connect(self.size_changed)
        layout.addWidget(self._width, 1)
        self._times = QLabel("x")
        layout.addWidget(self._times)
        layout.addWidget(self._height, 1)

    def set_only_height(self, only: bool) -> None:
        """Ask only for a height, such as for a character. The width follows it."""
        self._width.setVisible(not only)
        self._times.setVisible(not only)
        self._height.setSuffix(" px tall" if only else " px")

    def size_value(self) -> Size:
        """The chosen width and height."""
        return self._width.value(), self._height.value()

    def set_size(self, size: Size) -> None:
        """Show a width and height."""
        self._width.setValue(size[0])
        self._height.setValue(size[1])


class ProjectDialog(QDialog):
    """Creates a project, or edits an existing one, when accepted."""

    def __init__(
        self, root: Path, project: Project | None = None, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._root = root
        self.project = project
        self.setWindowTitle("Project settings" if project else "New project")
        self.setMinimumWidth(460)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        self.name = QLineEdit()
        self.name.setToolTip("The game's name. A working title is fine.")
        form.addRow("Name", self.name)

        self.preset = QComboBox()
        self.preset.setToolTip(
            "Fills in the style and sizes below. You can still change any of them."
        )
        self.preset.addItems([preset.name for preset in PRESETS])
        if project is None:
            form.addRow("Start from", self.preset)

        self.style_choice = QComboBox()
        self.style_choice.setToolTip(
            "Decides how images are shrunk and what the prompts ask for."
        )
        for style, label in STYLE_LABELS.items():
            self.style_choice.addItem(label, style)
        form.addRow("Art style", self.style_choice)

        self.mood = QLineEdit()
        self.mood.setPlaceholderText("such as: cozy fantasy")
        self.mood.setToolTip("A few words, added to every suggested prompt.")
        form.addRow("Mood", self.mood)

        self.base_unit = QSpinBox()
        self.base_unit.setRange(1, 512)
        self.base_unit.setSuffix(" px")
        self.base_unit.setToolTip(
            "The size of one basic square in your game. Changing it also updates "
            "any size below that you haven't set yourself."
        )
        self._last_unit = 64
        self.base_unit.valueChanged.connect(self._base_unit_changed)
        form.addRow("Base unit", self.base_unit)

        self.sizes = {kind: SizeEdit(SIZE_TIPS[kind]) for kind in ASSET_TYPES}
        self.sizes["character"].set_only_height(True)
        for kind, editor in self.sizes.items():
            form.addRow(f"{kind.capitalize()} size", editor)

        self.resolution = SizeEdit("The game's screen size.")
        form.addRow("Game resolution", self.resolution)

        self.palette_mode = QComboBox()
        self.palette_mode.addItems(
            ["Any colours", "Limit the number", "Only these colours"]
        )
        self.palette_mode.setToolTip(
            "Fewer, shared colours make separate images look like one set. "
            "Most useful for pixel art."
        )
        form.addRow("Colours", self.palette_mode)
        self.limit = QSpinBox()
        self.limit.setRange(2, 256)
        self.limit.setValue(32)
        self.limit.setToolTip("The most colours any one image may use.")
        self.colours = QLineEdit()
        self.colours.setPlaceholderText("#3A2E1F, #C87533, ...")
        self.colours.setToolTip("Colour codes separated by commas or spaces.")
        form.addRow("Most colours", self.limit)
        form.addRow("Colour codes", self.colours)
        self._form = form
        self.palette_mode.currentIndexChanged.connect(self._show_palette_fields)

        self.godot = QLineEdit()
        self.godot.setPlaceholderText("Optional, can be added later")
        self.godot.setToolTip(
            "The folder containing your game's project.godot file. Used later to "
            "send finished assets to the game."
        )
        browse = QPushButton("Browse...")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.godot)
        row.addWidget(browse)
        form.addRow("Godot folder", row)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText(
            "Save" if project else "Create"
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        if project is None:
            self.resolution.set_size((1920, 1080))
            self.preset.currentIndexChanged.connect(self._apply_preset)
            self.preset.setCurrentIndex(len(PRESETS) - 1)
        else:
            self._show_project(project)
        self._show_palette_fields()

    def accept(self) -> None:
        """Check and save the settings; stay open if something needs fixing."""
        try:
            self._save()
        except ProjectError as error:
            QMessageBox.warning(self, "Please check the settings", str(error))
            return
        super().accept()

    def _save(self) -> None:
        # Check everything before changing or creating anything.
        name = self.name.text().strip()
        if not name:
            raise ProjectError("Please give the project a name.")
        palette = Palette()
        if self.palette_mode.currentIndex() == LIMIT:
            palette.max_colours = self.limit.value()
        elif self.palette_mode.currentIndex() == FIXED:
            palette.colours = parse_colours(self.colours.text())
            if not palette.colours:
                raise ProjectError("Add at least one colour code, or allow any colours.")
        godot = self.godot.text().strip() or None
        already_saved = self.project is not None and self.project.godot_folder == godot
        if godot and not already_saved and not (Path(godot) / "project.godot").is_file():
            raise ProjectError(
                "That Godot folder doesn't contain a project.godot file. Choose the "
                "game's main folder, or leave this empty for now."
            )

        project = self.project
        if project is None:
            project = create_project(
                self._root, name, PRESETS[self.preset.currentIndex()]
            )
        project.name = name
        project.art_style = self.style_choice.currentData()
        project.base_unit = self.base_unit.value()
        project.asset_sizes = {
            kind: editor.size_value() for kind, editor in self.sizes.items()
        }
        project.game_resolution = self.resolution.size_value()
        project.palette = palette
        project.godot_folder = godot
        project.prompts.mood = self.mood.text().strip().rstrip(".")
        self.project = project
        save_project(project)

    def _show_project(self, project: Project) -> None:
        self.name.setText(project.name)
        self.style_choice.setCurrentIndex(
            list(STYLE_LABELS).index(project.art_style)
        )
        self.mood.setText(project.prompts.mood)
        self.base_unit.setValue(project.base_unit)
        for kind, size in project.asset_sizes.items():
            self.sizes[kind].set_size(size)
        self.resolution.set_size(project.game_resolution)
        if project.palette.colours:
            self.palette_mode.setCurrentIndex(FIXED)
            self.colours.setText(", ".join(project.palette.colours))
        elif project.palette.max_colours:
            self.palette_mode.setCurrentIndex(LIMIT)
            self.limit.setValue(project.palette.max_colours)
        self.godot.setText(project.godot_folder or "")

    def _apply_preset(self, index: int) -> None:
        preset = PRESETS[index]
        self.style_choice.setCurrentIndex(list(STYLE_LABELS).index(preset.art_style))
        self.base_unit.setValue(preset.base_unit)
        for kind, size in default_asset_sizes(preset.base_unit).items():
            self.sizes[kind].set_size(size)

    def _base_unit_changed(self, unit: int) -> None:
        old, new = default_asset_sizes(self._last_unit), default_asset_sizes(unit)
        for kind, editor in self.sizes.items():
            if editor.size_value() == old[kind]:
                editor.set_size(new[kind])
        self._last_unit = unit

    def _show_palette_fields(self) -> None:
        mode = self.palette_mode.currentIndex()
        self._form.setRowVisible(self.limit, mode == LIMIT)
        self._form.setRowVisible(self.colours, mode == FIXED)

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, "Choose the Godot project folder", self.godot.text()
        )
        if folder:
            self.godot.setText(folder)
