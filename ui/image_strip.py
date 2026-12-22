"""The strip of images waiting in the project's input folder."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QKeyEvent, QPixmap
from PySide6.QtWidgets import QListView, QListWidget, QListWidgetItem, QWidget

from core.image_io import ImageLoadError, load_thumbnail
from ui.canvas import array_to_pixmap

THUMBNAIL = 72
PATH_ROLE = Qt.ItemDataRole.UserRole


class ImageStrip(QListWidget):
    """Thumbnails of the project's images. Click one to open it, Delete to remove it."""

    image_chosen = Signal(object)  # Path
    delete_requested = Signal(object)  # Path

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._icons: dict[tuple[str, int], QIcon] = {}
        self._shown: list[tuple[str, int]] = []
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setIconSize(QSize(THUMBNAIL, THUMBNAIL))
        self.setGridSize(QSize(THUMBNAIL + 40, THUMBNAIL + 30))
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setMinimumHeight(THUMBNAIL + 44)
        self.itemClicked.connect(self._chosen)
        self.itemActivated.connect(self._chosen)
        # Thumbnails load one per tick, so a full folder never freezes the app.
        self._loader = QTimer(self)
        self._loader.setInterval(0)
        self._loader.timeout.connect(self._load_next)

    def show_images(self, paths: list[Path]) -> None:
        """List these images. Does nothing if they haven't changed."""
        keys = []
        for path in paths:
            try:
                keys.append((str(path), path.stat().st_mtime_ns))
            except OSError:  # deleted since the folder was read
                continue
        if keys == self._shown:
            return
        self._shown = keys
        self.clear()
        for key in keys:
            item = QListWidgetItem(self._icons.get(key, self._blank()), "")
            item.setData(PATH_ROLE, key)
            self.addItem(item)
        self._loader.start()

    def mark(self, current: str | None, exported: dict[str, tuple[str, ...]]) -> None:
        """Highlight the open image and tick those already saved as assets."""
        for index in range(self.count()):
            item = self.item(index)
            name = Path(item.data(PATH_ROLE)[0]).name
            saved = exported.get(name, ())
            item.setText(f"✓ {name}" if saved else name)
            tip = name
            if len(saved) == 1:
                tip += f"\nSaved as {saved[0]}"
            elif saved:
                tip += f"\nSaved as {len(saved)} assets, {saved[0]} to {saved[-1]}"
            item.setToolTip(f"{tip}\nPress Delete to remove it from the project")
            item.setSelected(name == current)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        chosen = self.selectedItems()
        if event.key() == Qt.Key.Key_Delete and chosen:
            if not event.isAutoRepeat():
                self.delete_requested.emit(Path(chosen[0].data(PATH_ROLE)[0]))
            event.accept()
            return
        super().keyPressEvent(event)

    def _chosen(self, item: QListWidgetItem) -> None:
        self.image_chosen.emit(Path(item.data(PATH_ROLE)[0]))

    def _load_next(self) -> None:
        for index in range(self.count()):
            item = self.item(index)
            key = item.data(PATH_ROLE)
            if key in self._icons:
                continue
            try:
                pixmap = array_to_pixmap(load_thumbnail(key[0], THUMBNAIL * 2))
                self._icons[key] = QIcon(pixmap)
            except ImageLoadError:
                self._icons[key] = self._blank()
            item.setIcon(self._icons[key])
            return
        self._loader.stop()

    @staticmethod
    def _blank() -> QIcon:
        pixmap = QPixmap(THUMBNAIL, THUMBNAIL)
        pixmap.fill(Qt.GlobalColor.darkGray)
        return QIcon(pixmap)
