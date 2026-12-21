"""Reviewing and cleaning up what a project will hand to the game."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QFile, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.export import OutputItem, list_output, remove_assets
from core.image_io import ImageLoadError, load_thumbnail
from core.project import Project, ProjectError, is_usual_size
from ui.canvas import array_to_pixmap

THUMBNAIL = 96
ITEM_ROLE = Qt.ItemDataRole.UserRole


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
    usual = project.asset_sizes.get(item.asset_type or "")
    if usual and not is_usual_size(item.asset_type, item.size, usual):
        return (
            f"{item.size[0]} x {item.size[1]}, but this project's "
            f"{item.asset_type}s are usually {usual[0]} x {usual[1]}"
        )
    return ""


class OutputDialog(QDialog):
    """Thumbnails of every asset in the output, with a way to delete them."""

    def __init__(self, project: Project, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._project = project
        self.removed: list[str] = []  # IDs deleted while this was open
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
        self.items.setGridSize(QSize(THUMBNAIL + 64, THUMBNAIL + 52))
        self.items.setWordWrap(True)
        self.items.setToolTip(
            "Click to select. Hold Ctrl or Shift, or drag a box, to select several."
        )
        self.items.itemSelectionChanged.connect(self._selection_changed)
        layout.addWidget(self.items)

        row = QHBoxLayout()
        self.select_odd = QPushButton("Select unusual ones")
        self.select_odd.setToolTip(
            "Selects assets that aren't the project's usual size, such as a whole "
            "sheet saved by mistake, and files the game wouldn't know about."
        )
        self.select_odd.clicked.connect(self._select_odd)
        self.delete_button = QPushButton("Delete selected")
        self.delete_button.setToolTip("Moves the files to the Recycle Bin.")
        self.delete_button.clicked.connect(self._delete)
        close = QPushButton("Close")
        close.setDefault(True)
        close.clicked.connect(self.accept)
        row.addWidget(self.select_odd)
        row.addWidget(self.delete_button)
        row.addStretch()
        row.addWidget(close)
        layout.addLayout(row)
        QShortcut(QKeySequence.StandardKey.Delete, self.items, self._delete)
        self.refresh()

    def refresh(self) -> None:
        """Read the output folder again.

        Raises:
            ProjectError: if the list of assets is damaged.
        """
        self.items.clear()
        odd = 0
        found = sorted(  # unusual ones first, otherwise by name
            list_output(self._project),
            key=lambda entry: not describe_problem(self._project, entry),
        )
        for entry in found:
            problem = describe_problem(self._project, entry)
            odd += bool(problem)
            size = f"{entry.size[0]} x {entry.size[1]}" if entry.size else "missing"
            mark = "⚠ " if problem else ""
            item = QListWidgetItem(
                QIcon(self._thumbnail(entry)), f"{entry.asset_id}\n{mark}{size}"
            )
            item.setData(ITEM_ROLE, entry)
            item.setToolTip(
                f"{entry.asset_id}\n{problem}" if problem else entry.asset_id
            )
            self.items.addItem(item)
        if not found:
            text = "Nothing has been saved yet."
        else:
            text = f"{len(found)} asset{'' if len(found) == 1 else 's'} in the output."
            if odd:
                text += f" {odd} marked ⚠ look{'s' if odd == 1 else ''} unusual."
        self._summary.setText(text)
        self.select_odd.setEnabled(odd > 0)
        self._selection_changed()

    def _thumbnail(self, entry: OutputItem) -> QPixmap:
        """The picture centred on a dark square, never enlarged."""
        square = QPixmap(THUMBNAIL, THUMBNAIL)
        square.fill(QColor(72, 72, 78))
        if entry.size is not None:
            try:
                picture = array_to_pixmap(load_thumbnail(entry.path, THUMBNAIL))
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
