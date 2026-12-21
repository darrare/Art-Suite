"""The application window."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMimeData, Qt, QTimer
from PySide6.QtGui import QAction, QDragEnterEvent, QDropEvent, QKeySequence
from PySide6.QtWidgets import (
    QDockWidget,
    QFileDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QWidget,
)

from core.image_io import IMAGE_EXTENSIONS, ImageLoadError, has_transparency, load_image
from ui.canvas import WHEEL_STEP, Canvas
from ui.panels import ImageInfoPanel, ViewPanel


def _dropped_files(mime: QMimeData) -> list[Path]:
    return [Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile()]


class MainWindow(QMainWindow):
    """Canvas in the middle, with dockable panels around it."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("ArtSuite")
        self.resize(1280, 860)
        self.setAcceptDrops(True)
        self._last_folder = Path.home()

        self.canvas = Canvas(self)
        self.setCentralWidget(self.canvas)

        self._file_menu = self.menuBar().addMenu("&File")
        self._view_menu = self.menuBar().addMenu("&View")
        self._panels_menu = self.menuBar().addMenu("&Panels")
        self._build_actions()

        self.view_panel = ViewPanel()
        self.view_panel.background_changed.connect(self.canvas.set_canvas_background)
        self.view_panel.fit_requested.connect(self.canvas.fit_to_view)
        self.view_panel.actual_size_requested.connect(self.canvas.show_actual_size)
        self.canvas.zoom_changed.connect(self.view_panel.show_zoom)
        self.add_panel("View", self.view_panel)

        self.info_panel = ImageInfoPanel()
        self.add_panel("Image", self.info_panel)

        self.statusBar().showMessage(
            "Wheel to zoom. Hold the middle button, or Space and drag, to move around."
        )

    def add_panel(self, title: str, content: QWidget) -> QDockWidget:
        """Add a dockable panel on the right, listed in the Panels menu."""
        dock = QDockWidget(title, self)
        dock.setObjectName(f"panel_{title.lower()}")
        dock.setWidget(content)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
        self._panels_menu.addAction(dock.toggleViewAction())
        return dock

    def open_image(self, path: Path) -> bool:
        """Open an image, or explain in plain words why it can't be opened."""
        try:
            rgba = load_image(path)
        except ImageLoadError as error:
            QMessageBox.warning(self, "Couldn't open that file", str(error))
            return False
        self._last_folder = path.parent
        height, width = rgba.shape[:2]
        self.canvas.set_image(rgba)
        self.info_panel.show_image(path.name, width, height, has_transparency(rgba))
        self.setWindowTitle(f"{path.name} - ArtSuite")
        return True

    def _build_actions(self) -> None:
        self._add_action(
            self._file_menu, "&Open image...", QKeySequence("Ctrl+O"), self._choose_image
        )
        self._file_menu.addSeparator()
        self._add_action(self._file_menu, "E&xit", QKeySequence("Ctrl+Q"), self.close)

        view = self._view_menu
        self._add_action(
            view, "&Fit to window", QKeySequence("Ctrl+0"), self.canvas.fit_to_view
        )
        self._add_action(
            view, "&Actual size", QKeySequence("Ctrl+1"), self.canvas.show_actual_size
        )
        zoom_in = self._add_action(
            view,
            "Zoom &in",
            QKeySequence("Ctrl++"),
            lambda: self.canvas.zoom_by(WHEEL_STEP),
        )
        zoom_in.setShortcuts([QKeySequence("Ctrl++"), QKeySequence("Ctrl+=")])
        self._add_action(
            view,
            "Zoom &out",
            QKeySequence("Ctrl+-"),
            lambda: self.canvas.zoom_by(1 / WHEEL_STEP),
        )

    def _add_action(
        self, menu: QMenu, text: str, shortcut: QKeySequence, handler: object
    ) -> QAction:
        action = QAction(text, self)
        action.setShortcut(shortcut)
        action.triggered.connect(lambda _checked=False: handler())
        menu.addAction(action)
        return action

    def _choose_image(self) -> None:
        patterns = " ".join(f"*{extension}" for extension in IMAGE_EXTENSIONS)
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Open image",
            str(self._last_folder),
            f"Images ({patterns});;All files (*)",
        )
        if chosen:
            self.open_image(Path(chosen))

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if _dropped_files(event.mimeData()):
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        files = _dropped_files(event.mimeData())
        if not files:
            return
        event.acceptProposedAction()
        # Finish the drop first, so an error message can't freeze File Explorer.
        QTimer.singleShot(0, lambda: self._open_dropped(files))

    def _open_dropped(self, files: list[Path]) -> None:
        if self.open_image(files[0]) and len(files) > 1:
            self.statusBar().showMessage(
                f"Opened {files[0].name}. ArtSuite opens one image at a time.", 8000
            )
