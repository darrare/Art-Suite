"""The images in the project's input folder: those to do, then those done."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QIcon,
    QKeyEvent,
    QPainter,
    QPixmap,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QScrollBar,
    QVBoxLayout,
    QWidget,
)

from core.image_io import ImageLoadError, load_thumbnail
from ui.canvas import array_to_pixmap

THUMBNAIL = 72
CELL = QSize(THUMBNAIL + 40, THUMBNAIL + 30)
PATH_ROLE = Qt.ItemDataRole.UserRole
CHANGED_COLOUR = QColor("#F2A33A")
DONE_OPACITY = 0.45
Key = tuple[str, int]  # an image's path and when it was last written


class _Group(QListWidget):
    """Thumbnails that take the height they need, so that only the strip scrolls."""

    delete_pressed = Signal(object)  # the item

    def __init__(self, scroll_bar: QScrollBar) -> None:
        super().__init__()
        self._scroll_bar = scroll_bar  # the strip's own
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setIconSize(QSize(THUMBNAIL, THUMBNAIL))
        self.setGridSize(CELL)
        self.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def fit(self) -> None:
        """Take exactly the height that all rows need."""
        # One spare pixel, because Qt starts a new row when a cell only just fits.
        columns = max((self.viewport().width() - 1) // CELL.width(), 1)
        rows = -(-self.count() // columns)
        self.setFixedHeight(rows * CELL.height() + 4)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.fit()

    def wheelEvent(self, event: QWheelEvent) -> None:
        QApplication.sendEvent(self._scroll_bar, event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        chosen = self.selectedItems()
        if event.key() == Qt.Key.Key_Delete and chosen:
            if not event.isAutoRepeat():
                self.delete_pressed.emit(chosen[0])
            event.accept()
            return
        super().keyPressEvent(event)


class ImageStrip(QScrollArea):
    """Thumbnails of the project's images. Click one to open it, Delete to remove it."""

    image_chosen = Signal(object)  # Path
    delete_requested = Signal(object)  # Path

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pictures: dict[Key, QPixmap] = {}
        self._keys: list[Key] = []
        self._marks: tuple[object, ...] | None = None  # what is on screen now
        self._changed: frozenset[str] = frozenset()
        self._current: str | None = None
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        self.setWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(2)
        bar = self.verticalScrollBar()
        self.to_do_label, self.to_do = QLabel(), _Group(bar)
        self.done_label, self.done = QLabel(), _Group(bar)
        self.done_label.setToolTip(
            "Images saved as assets. An orange dot means that you changed its settings "
            "afterwards. Save it again to update the asset."
        )
        for label, group in (
            (self.to_do_label, self.to_do),
            (self.done_label, self.done),
        ):
            label.hide()
            group.hide()
            layout.addWidget(label)
            layout.addWidget(group)
            group.itemClicked.connect(self._chosen)
            group.itemActivated.connect(self._chosen)
            group.delete_pressed.connect(
                lambda item: self.delete_requested.emit(Path(item.data(PATH_ROLE)[0]))
            )
        layout.addStretch()
        self.setMinimumHeight(CELL.height() + 32)
        # Thumbnails load one per tick, so a full folder never freezes the app.
        self._loader = QTimer(self)
        self._loader.setInterval(0)
        self._loader.timeout.connect(self._load_next)

    def show_images(
        self,
        paths: list[Path],
        current: str | None,
        exported: dict[str, tuple[str, ...]],
        changed: frozenset[str],
    ) -> None:
        """List these images. See ``mark`` for the rest."""
        keys = []
        for path in paths:
            try:
                keys.append((str(path), path.stat().st_mtime_ns))
            except OSError:  # deleted since the folder was read
                continue
        self._keys = keys
        self._pictures = {k: p for k, p in self._pictures.items() if k in set(keys)}
        self.mark(current, exported, changed)
        self._loader.start()

    def mark(
        self,
        current: str | None,
        exported: dict[str, tuple[str, ...]],
        changed: frozenset[str],
    ) -> None:
        """Highlight the open image and sort the others.

        ``exported`` holds the assets saved from each image. ``changed`` names those
        whose settings were changed after that.
        """
        marks = (tuple(self._keys), current, dict(exported), changed)
        if marks == self._marks:
            return
        self._marks, self._changed = marks, changed
        done = [key for key in self._keys if exported.get(Path(key[0]).name)]
        waiting = [key for key in self._keys if key not in set(done)]
        for group, keys in ((self.to_do, waiting), (self.done, done)):
            self._fill(group, keys)
            for item in self._items(group):
                self._describe(item, exported, current)
        self._show_headings(len(waiting), len(done))
        if current != self._current:
            self._current = current
            # Once Qt has given the thumbnails their places.
            QTimer.singleShot(0, self._show_current)

    def _show_current(self) -> None:
        """Scroll to the open image."""
        for group in (self.to_do, self.done):
            for item in group.selectedItems():
                area = group.visualItemRect(item)
                middle = group.mapTo(self.widget(), area.center())
                self.ensureVisible(
                    middle.x(), middle.y(), area.width() // 2, area.height() // 2
                )

    def _fill(self, group: _Group, keys: list[Key]) -> None:
        if keys != [item.data(PATH_ROLE) for item in self._items(group)]:
            group.clear()
            for key in keys:
                item = QListWidgetItem("")
                item.setData(PATH_ROLE, key)
                item.setSizeHint(CELL)  # or wide pictures push the others aside
                group.addItem(item)
            group.fit()

    def _describe(
        self,
        item: QListWidgetItem,
        exported: dict[str, tuple[str, ...]],
        current: str | None,
    ) -> None:
        name = Path(item.data(PATH_ROLE)[0]).name
        saved = exported.get(name, ())
        item.setText(name)
        tip = name
        if len(saved) == 1:
            tip += f"\nSaved as {saved[0]}"
        elif saved:
            tip += f"\nSaved as {len(saved)} assets, {saved[0]} to {saved[-1]}"
        if name in self._changed:
            tip += "\nChanged since saving. Save it again to update the asset"
        item.setToolTip(f"{tip}\nPress Delete to remove it from the project")
        item.setIcon(self._icon(item))
        item.setSelected(name == current)

    def thumbnail(self, name: str) -> QIcon:
        """The small version of an image, or a blank one until it has loaded."""
        for key, picture in self._pictures.items():
            if Path(key[0]).name == name:
                return QIcon(picture)
        return QIcon(self._blank())

    def _show_headings(self, waiting: int, done: int) -> None:
        self.to_do_label.setText(
            f"<b>To do ({waiting})</b>" if waiting else "<b>To do</b>: nothing left"
        )
        text = f"<b>Done ({done})</b>"
        shown = {Path(key[0]).name for key in self._keys}
        changed = len(self._changed & shown)
        if changed:
            colour = CHANGED_COLOUR.name()
            text += f' <span style="color:{colour}">● {changed} changed since saving</span>'
        self.done_label.setText(text)
        self.to_do_label.setVisible(waiting + done > 0)
        self.to_do.setVisible(waiting > 0)
        self.done_label.setVisible(done > 0)
        self.done.setVisible(done > 0)

    def _chosen(self, item: QListWidgetItem) -> None:
        self.image_chosen.emit(Path(item.data(PATH_ROLE)[0]))

    @staticmethod
    def _items(group: _Group) -> list[QListWidgetItem]:
        return [group.item(index) for index in range(group.count())]

    def _icon(self, item: QListWidgetItem) -> QIcon:
        """A thumbnail, dimmed once done, with a dot if it has changed since."""
        key = item.data(PATH_ROLE)
        picture = self._pictures.get(key, self._blank())
        done = item.listWidget() is self.done
        changed = done and Path(key[0]).name in self._changed
        side = max(picture.width(), picture.height())
        shown = QPixmap(side, side)  # square, so that every picture is centred
        shown.fill(Qt.GlobalColor.transparent)
        left, top = (side - picture.width()) // 2, (side - picture.height()) // 2
        painter = QPainter(shown)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(DONE_OPACITY if done and not changed else 1)
        painter.drawPixmap(left, top, picture)
        if changed:
            size = side // 6
            painter.setBrush(CHANGED_COLOUR)
            painter.setPen(QColor(0, 0, 0, 160))
            painter.drawEllipse(side - size - 2, max(top - size // 2, 1), size, size)
        painter.end()
        icon = QIcon(shown)
        icon.addPixmap(shown, QIcon.Mode.Selected)
        return icon

    def _load_next(self) -> None:
        for item in self._items(self.to_do) + self._items(self.done):
            key = item.data(PATH_ROLE)
            if key in self._pictures:
                continue
            try:
                picture = array_to_pixmap(load_thumbnail(key[0], THUMBNAIL * 2))
            except ImageLoadError:
                picture = self._blank()
            self._pictures[key] = picture
            item.setIcon(self._icon(item))
            return
        self._loader.stop()

    @staticmethod
    def _blank() -> QPixmap:
        pixmap = QPixmap(THUMBNAIL, THUMBNAIL)
        pixmap.fill(Qt.GlobalColor.darkGray)
        return pixmap
