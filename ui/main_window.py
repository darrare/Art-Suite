"""The application window."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QMimeData, QSettings, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QDragEnterEvent,
    QDropEvent,
    QKeySequence,
)
from PySide6.QtWidgets import (
    QDialog,
    QDockWidget,
    QFileDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QWidget,
)

from core.image_io import IMAGE_EXTENSIONS, ImageLoadError, has_transparency, load_image
from core.project import (
    Project,
    ProjectError,
    import_image,
    list_projects,
    load_project,
    save_project,
)
from ui.canvas import WHEEL_STEP, Canvas
from ui.panels import ImageInfoPanel, ViewPanel
from ui.project_dialog import ProjectDialog
from ui.prompt_panel import PromptPanel

LAST_PROJECT = "last_project"
SAVE_DELAY_MS = 500


def _dropped_files(mime: QMimeData) -> list[Path]:
    return [Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile()]


class MainWindow(QMainWindow):
    """Canvas in the middle, with dockable panels around it."""

    def __init__(self, projects_root: Path, settings: QSettings) -> None:
        super().__init__()
        self._projects_root = projects_root
        self._settings = settings
        self._image_name: str | None = None
        self.project: Project | None = None
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(SAVE_DELAY_MS)
        self._save_timer.timeout.connect(self._save_now)
        self.resize(1280, 860)
        self.setAcceptDrops(True)
        self._last_folder = Path.home()

        self.canvas = Canvas(self)
        self.setCentralWidget(self.canvas)

        self._file_menu = self.menuBar().addMenu("&File")
        self._project_menu = self.menuBar().addMenu("&Project")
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

        self.prompt_panel = PromptPanel()
        self.prompt_panel.changed.connect(self._save_timer.start)
        self.add_panel(
            "Gemini prompt", self.prompt_panel, Qt.DockWidgetArea.LeftDockWidgetArea
        )

        self._update_title()
        self.statusBar().showMessage(
            "Wheel to zoom. Hold the middle button, or Space and drag, to move around."
        )

    def add_panel(
        self,
        title: str,
        content: QWidget,
        area: Qt.DockWidgetArea = Qt.DockWidgetArea.RightDockWidgetArea,
    ) -> QDockWidget:
        """Add a dockable panel, listed in the Panels menu."""
        dock = QDockWidget(title, self)
        dock.setObjectName(f"panel_{title.lower().replace(' ', '_')}")
        dock.setWidget(content)
        self.addDockWidget(area, dock)
        self._panels_menu.addAction(dock.toggleViewAction())
        return dock

    # --- Projects ---

    def reopen_last_project(self) -> None:
        """Open the project that was in use last time, if it is still there."""
        name = self._settings.value(LAST_PROJECT, "", str)
        folder = self._projects_root / name
        if name and folder in list_projects(self._projects_root):
            self.open_project(folder)

    def open_project(self, folder: Path) -> bool:
        """Open a project, or explain in plain words why it can't be opened."""
        if not self._save_now():
            return False
        try:
            project = load_project(folder)
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't open that project", str(error))
            return False
        self._use_project(project)
        return True

    def _use_project(self, project: Project) -> None:
        self.project = project
        self._settings.setValue(LAST_PROJECT, project.folder.name)
        self._image_name = None
        self.canvas.clear_image()
        self.info_panel.clear()
        self.prompt_panel.set_project(project)
        self._edit_project_action.setEnabled(True)
        self._update_title()

    def _new_project(self) -> None:
        if not self._save_now():
            return
        dialog = ProjectDialog(self._projects_root, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.project:
            self._use_project(dialog.project)

    def _edit_project(self) -> None:
        if self.project is None:
            return
        dialog = ProjectDialog(self._projects_root, self.project, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.prompt_panel.refresh()
            self._update_title()

    def _list_projects(self) -> None:
        self._open_project_menu.clear()
        folders = list_projects(self._projects_root)
        for folder in folders:
            action = self._open_project_menu.addAction(folder.name.replace("&", "&&"))
            action.triggered.connect(
                lambda _checked=False, chosen=folder: self.open_project(chosen)
            )
        if not folders:
            self._open_project_menu.addAction("No projects yet").setEnabled(False)

    def _save_now(self) -> bool:
        """Write any waiting prompt edits. Returns False if that failed."""
        if self.project is None or not self._save_timer.isActive():
            return True
        self._save_timer.stop()
        return self._try_save()

    def _try_save(self) -> bool:
        try:
            save_project(self.project)
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't save", str(error))
            return False
        return True

    def closeEvent(self, event: QCloseEvent) -> None:
        self._save_now()
        super().closeEvent(event)

    def _update_title(self) -> None:
        parts = [self._image_name, self.project.name if self.project else None]
        self.setWindowTitle(" - ".join([part for part in parts if part] + ["ArtSuite"]))

    # --- Images ---

    def open_image(self, path: Path) -> bool:
        """Open an image, or explain in plain words why it can't be opened.

        With a project open, the image is copied into its input folder first.
        """
        try:
            rgba = load_image(path)
            self._last_folder = path.parent
            if self.project is not None:
                path = import_image(self.project, path)
        except (ImageLoadError, ProjectError) as error:
            QMessageBox.warning(self, "Couldn't open that file", str(error))
            return False
        height, width = rgba.shape[:2]
        self.canvas.set_image(rgba)
        self.info_panel.show_image(path.name, width, height, has_transparency(rgba))
        self._image_name = path.name
        self._update_title()
        self.statusBar().showMessage(
            f"Opened {path.name} from {self.project.name}'s input folder."
            if self.project
            else "No project is open, so this image wasn't added to one.",
            8000,
        )
        return True

    def _build_actions(self) -> None:
        self._add_action(
            self._file_menu, "&Open image...", QKeySequence("Ctrl+O"), self._choose_image
        )
        self._file_menu.addSeparator()
        self._add_action(self._file_menu, "E&xit", QKeySequence("Ctrl+Q"), self.close)

        self._add_action(
            self._project_menu,
            "&New project...",
            QKeySequence("Ctrl+N"),
            self._new_project,
        )
        self._open_project_menu = self._project_menu.addMenu("&Open project")
        self._open_project_menu.aboutToShow.connect(self._list_projects)
        self._edit_project_action = self._add_action(
            self._project_menu,
            "Project &settings...",
            QKeySequence("Ctrl+,"),
            self._edit_project,
        )
        self._edit_project_action.setEnabled(False)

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
