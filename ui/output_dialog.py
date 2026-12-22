"""Reviewing, describing and delivering what a project hands to the game."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QFile, QSize, QStandardPaths, Qt
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.export import OutputItem, is_only_numbered, list_output, remove_assets
from core.handoff import (
    GAME_FOLDER,
    MAX_DESCRIPTION,
    SendPlan,
    plan_send,
    send_to_game,
    set_description,
    update_package,
    zip_name,
)
from core.image_io import ImageLoadError, load_thumbnail
from core.project import Project, ProjectError, is_usual_size, save_project
from core.project_file import project_file_name, publish_with_project
from ui.canvas import array_to_pixmap

THUMBNAIL = 96
ITEM_ROLE = Qt.ItemDataRole.UserRole


def downloads_folder() -> Path:
    """Where files to give to others are suggested to go."""
    places = QStandardPaths.StandardLocation
    return Path(QStandardPaths.writableLocation(places.DownloadLocation))


def move_to_recycle_bin(path: Path) -> bool:
    """Move a file to the Windows Recycle Bin. Returns False if that failed."""
    result = QFile.moveToTrash(str(path))
    return bool(result[0] if isinstance(result, tuple) else result)


def describe_problem(project: Project, item: OutputItem) -> str:
    """What is odd about an item, or nothing if it looks as expected."""
    if not item.is_listed:
        return "Not in the asset list, so the game wouldn't know about it"
    if item.size is None:
        return "The picture file is missing"
    if item.is_padded:
        return (
            "Has invisible space around it, so menus would show gaps. Turn on “Cut "
            "off empty space first” in the Resize tab and save it again"
        )
    usual = project.asset_sizes.get(item.asset_type or "")
    if item.tile is not None:
        if item.tile == usual:
            return ""
        return (
            f"One tile is {item.tile[0]} x {item.tile[1]}, but this project's platform "
            f"pieces are usually {usual[0]} x {usual[1]}"
        )
    if usual and not is_usual_size(item.asset_type, item.size, usual):
        return (
            f"{item.size[0]} x {item.size[1]}, but this project's "
            f"{item.asset_type}s are usually {usual[0]} x {usual[1]}"
        )
    return ""


def describe_plan(plan: SendPlan) -> tuple[str, str]:
    """A short summary of what sending would do, and the full list of files."""
    lines = [f"The art goes into this folder:\n{plan.target}\n"]
    if plan.new:
        lines.append(f"{len(plan.new)} new file{'' if len(plan.new) == 1 else 's'}")
    if plan.replaced:
        lines.append(f"{len(plan.replaced)} replaced with newer versions")
    if plan.unchanged:
        lines.append(f"{len(plan.unchanged)} already up to date")
    if plan.left_over:
        lines.append(
            f"{len(plan.left_over)} from before that you no longer have here. "
            "They stay in the game, in case it still uses them."
        )
    lines.append("\nNothing else in the game is changed.")
    groups = (
        ("REPLACED", plan.replaced),
        ("NEW", plan.new),
        ("LEFT IN THE GAME", plan.left_over),
    )
    details = [f"{title}\n" + "\n".join(names) for title, names in groups if names]
    return "\n".join(lines), "\n\n".join(details)


class OutputDialog(QDialog):
    """Thumbnails of every asset in the output, and ways to deliver them."""

    def __init__(self, project: Project, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._project = project
        self.removed: list[str] = []  # IDs deleted while this was open
        self._describing: QListWidgetItem | None = None
        self.setWindowTitle(f"{project.name}: files for the game")
        self.resize(900, 640)
        layout = QVBoxLayout(self)
        self._summary = QLabel()
        self._summary.setWordWrap(True)
        layout.addWidget(self._summary)

        self.items = QListWidget()
        self.items.setViewMode(QListView.ViewMode.IconMode)
        self.items.setMovement(QListView.Movement.Static)
        self.items.setResizeMode(QListView.ResizeMode.Adjust)
        self.items.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.items.setIconSize(QSize(THUMBNAIL, THUMBNAIL))
        self.items.setGridSize(QSize(THUMBNAIL + 64, THUMBNAIL + 68))
        self.items.setWordWrap(True)
        self.items.setToolTip(
            "Click to select. Hold Ctrl or Shift, or drag a box, to select several."
        )
        self.items.itemSelectionChanged.connect(self._selection_changed)
        layout.addWidget(self.items)

        about = QHBoxLayout()
        about.addWidget(QLabel("What it shows"))
        self.description = QLineEdit()
        self.description.setMaxLength(MAX_DESCRIPTION)
        self.description.setToolTip(
            "Tells your game's Claude what this picture is, such as: emerald ore "
            "chunk. It starts as the asset's name. Press Enter to save it and move to the next one."
        )
        self.description.returnPressed.connect(self._next_description)
        about.addWidget(self.description)
        layout.addLayout(about)

        row = QHBoxLayout()
        self.select_odd = QPushButton("Select unusual ones")
        self.select_odd.setToolTip(
            "Selects everything marked ⚠, such as a whole sheet saved by mistake. "
            "Point at one to see what is odd about it."
        )
        self.select_odd.clicked.connect(self._select_odd)
        self.delete_button = QPushButton("Delete selected (999)")
        self.delete_button.setMinimumWidth(self.delete_button.sizeHint().width())
        self.delete_button.setToolTip("Moves the files to the Recycle Bin.")
        self.delete_button.clicked.connect(self._delete)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        self.publish_button = QPushButton("Publish zip...")
        self.publish_button.setToolTip(
            "Packs the pictures and instructions into one zip file, to unpack in your "
            "game's main folder. The whole ArtSuite project is in it too, so you or a "
            "friend can open it here later."
        )
        self.publish_button.clicked.connect(self._publish)
        self.send_button = QPushButton("Send to game...")
        self.send_button.setToolTip(
            f"Copies everything into the {GAME_FOLDER} folder of your Godot project. "
            "You see what will change first."
        )
        self.send_button.clicked.connect(self._send)
        for button in (
            self.select_odd,
            self.delete_button,
            self.publish_button,
            self.send_button,
            close,
        ):
            button.setAutoDefault(False)  # Enter belongs to the description box
        row.addWidget(self.select_odd)
        row.addWidget(self.delete_button)
        row.addStretch()
        row.addWidget(self.publish_button)
        row.addWidget(self.send_button)
        row.addWidget(close)
        layout.addLayout(row)
        QShortcut(QKeySequence.StandardKey.Delete, self.items, self._delete)
        self.refresh()

    def refresh(self) -> None:
        """Read the output folder again.

        Raises:
            ProjectError: if the list of assets is damaged.
        """
        update_package(self._project)
        self._describing = None
        self.items.clear()
        found = sorted(  # unusual ones first, otherwise by name
            list_output(self._project),
            key=lambda entry: not describe_problem(self._project, entry),
        )
        for entry in found:
            item = QListWidgetItem(QIcon(self._thumbnail(entry)), "")
            self._label(item, entry)
            self.items.addItem(item)
        self._summarise()
        self._selection_changed()

    def _label(self, item: QListWidgetItem, entry: OutputItem) -> None:
        problem = describe_problem(self._project, entry)
        size = f"{entry.size[0]} x {entry.size[1]}" if entry.size else "missing"
        if entry.size and entry.pose:
            count = f"{entry.frames} frame{'' if entry.frames == 1 else 's'}"
            size = f"{count}, {entry.pose[0]} x {entry.pose[1]}"
        about = entry.description
        if len(about) > 24:
            about = about[:23] + "…"
        item.setData(ITEM_ROLE, entry)
        item.setText(f"{entry.asset_id}\n{'⚠ ' if problem else ''}{size}\n{about}")
        item.setToolTip(
            "\n".join(filter(None, (entry.asset_id, entry.description, problem)))
        )

    def _summarise(self) -> None:
        entries = [
            self.items.item(i).data(ITEM_ROLE) for i in range(self.items.count())
        ]
        odd = sum(bool(describe_problem(self._project, entry)) for entry in entries)
        plain = sum(
            entry.is_listed and is_only_numbered(entry.asset_id, entry.description)
            for entry in entries
        )
        if not entries:
            text = "Nothing has been saved yet."
        else:
            count = len(entries)
            text = f"{count} asset{'' if count == 1 else 's'} in the output."
            if odd:
                text += f" {odd} marked ⚠ look{'s' if odd == 1 else ''} unusual."
            if plain:
                text += (
                    f" {plain} from sheets only {'has' if plain == 1 else 'have'} a "
                    "number. Click one and say what it shows, so your game's Claude "
                    "picks the right picture."
                )
        self._summary.setText(text)
        self.select_odd.setEnabled(odd > 0)
        listed = any(entry.is_listed for entry in entries)
        self.publish_button.setEnabled(listed)
        self.send_button.setEnabled(listed)

    def _thumbnail(self, entry: OutputItem) -> QPixmap:
        """The picture centred on a dark square, never enlarged."""
        square = QPixmap(THUMBNAIL, THUMBNAIL)
        square.fill(QColor(72, 72, 78))
        if entry.size is not None:
            try:
                picture = array_to_pixmap(load_thumbnail(entry.path, THUMBNAIL, entry.pose))
            except ImageLoadError:
                return square
            painter = QPainter(square)
            painter.drawPixmap(
                (THUMBNAIL - picture.width()) // 2,
                (THUMBNAIL - picture.height()) // 2,
                picture,
            )
            painter.end()
        return square

    def _selected(self) -> list[OutputItem]:
        return [item.data(ITEM_ROLE) for item in self.items.selectedItems()]

    def _selection_changed(self) -> None:
        count = len(self.items.selectedItems())
        self.delete_button.setEnabled(count > 0)
        self.delete_button.setText(
            f"Delete selected ({count})" if count else "Delete selected"
        )
        self._keep_description()
        chosen = self.items.selectedItems()
        single = len(chosen) == 1 and chosen[0].data(ITEM_ROLE).is_listed
        self._describing = chosen[0] if single else None
        self.description.setEnabled(single)
        self.description.setText(
            chosen[0].data(ITEM_ROLE).description if single else ""
        )
        self.description.setPlaceholderText(
            "such as: emerald ore chunk" if single else "Click one picture above"
        )

    def _keep_description(self) -> None:
        """Save the typed description, if it changed."""
        item = self._describing
        if item is None:
            return
        entry = item.data(ITEM_ROLE)
        text = " ".join(self.description.text().split())
        if text == entry.description:
            return
        try:
            text = set_description(self._project, entry.asset_id, text)
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't save the description", str(error))
            return
        self.description.setText(text)  # emptying it brings back the name
        self._label(item, replace(entry, description=text))
        self._summarise()

    def _next_description(self) -> None:
        self._keep_description()
        if self._describing is None:
            return
        row = self.items.row(self._describing) + 1
        if row < self.items.count():
            self.items.setCurrentRow(row)
        self.description.setFocus()
        self.description.selectAll()

    def done(self, result: int) -> None:
        """Close, keeping a description that is still being typed."""
        self._keep_description()
        try:
            update_package(self._project)
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't update the package", str(error))
        super().done(result)

    def _may_deliver(self) -> bool:
        """Check once before sending something that looks like a mistake."""
        self._keep_description()
        odd = [
            entry.asset_id
            for entry in list_output(self._project)
            if entry.is_listed and describe_problem(self._project, entry)
        ]
        if not odd:
            return True
        answer = QMessageBox.question(
            self,
            "Include the unusual ones?",
            f"{len(odd)} marked ⚠ may not be meant for the game:\n\n"
            + "\n".join(odd[:12])
            + ("\n..." if len(odd) > 12 else "")
            + "\n\nInclude them anyway?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _publish(self) -> None:
        if not self._may_deliver():
            return
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "Publish the art as a zip file",
            str(downloads_folder() / zip_name(self._project)),
            "Zip file (*.zip)",
        )
        if not chosen:
            return
        try:
            count = publish_with_project(self._project, Path(chosen))
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't publish", str(error))
            return
        QMessageBox.information(
            self,
            "Published",
            f"{count} assets and their instructions are in:\n{chosen}\n\nUnpack it in "
            f"your game's main folder, so that the {GAME_FOLDER} folder sits next to "
            f"project.godot. Then open {GAME_FOLDER}\\PROMPTS.md for prompts to paste "
            f"to that Claude.\n\nIt also holds {project_file_name(self._project)}: this "
            "whole project, with your original pictures and all settings. Open the zip "
            "or that file in ArtSuite with Project > Open project file. The game "
            "doesn't need it.",
        )

    def _send(self) -> None:
        if not self._may_deliver():
            return
        folder = self._project.godot_folder
        if not folder or not (Path(folder) / "project.godot").is_file():
            folder = QFileDialog.getExistingDirectory(
                self, "Choose your game's folder, the one containing project.godot"
            )
            if not folder:
                return
        try:
            plan = plan_send(self._project, Path(folder))
            if self._project.godot_folder != folder:
                self._project.godot_folder = folder
                save_project(self._project)
            if not plan.new and not plan.replaced:
                QMessageBox.information(
                    self, "Already up to date", "The game has the latest of everything."
                )
                return
            if not self._confirm(plan):
                return
            send_to_game(self._project, plan)
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't send to the game", str(error))
            return
        QMessageBox.information(
            self,
            "Sent",
            f"The art is in the game's {GAME_FOLDER} folder.\n\nOpen the game in Godot "
            "once so that it imports the pictures. Then open "
            f"{GAME_FOLDER}\\PROMPTS.md there for prompts to paste to that Claude.",
        )

    def _confirm(self, plan: SendPlan) -> bool:
        """Show what will change in the game, and ask."""
        summary, details = describe_plan(plan)
        box = QMessageBox(
            QMessageBox.Icon.Question,
            "Send to the game?",
            summary,
            QMessageBox.StandardButton.Cancel,
            self,
        )
        box.setDetailedText(details)
        send = box.addButton("Send", QMessageBox.ButtonRole.AcceptRole)
        box.exec()
        return box.clickedButton() is send

    def _select_odd(self) -> None:
        for index in range(self.items.count()):
            item = self.items.item(index)
            item.setSelected(
                bool(describe_problem(self._project, item.data(ITEM_ROLE)))
            )

    def _delete(self) -> None:
        ids = [entry.asset_id for entry in self._selected()]
        if not ids:
            return
        what = ids[0] if len(ids) == 1 else f"these {len(ids)} assets"
        answer = QMessageBox.question(
            self,
            "Delete from the output?",
            f"Delete {what} from {self._project.name}'s output?\n\nThe files go to "
            "the Recycle Bin. Your original images aren't touched, so you can save "
            "the assets again at any time.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            removed = remove_assets(self._project, ids, move_to_recycle_bin)
            self.removed += removed
            self.refresh()
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't delete", str(error))
            return
        if len(removed) < len(ids):
            QMessageBox.warning(
                self,
                "Some files are still there",
                "These couldn't be deleted. They may be open in another program:\n\n"
                + "\n".join(asset_id for asset_id in ids if asset_id not in removed),
            )
