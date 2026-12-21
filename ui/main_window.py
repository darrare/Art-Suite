"""The application window."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
from PySide6.QtCore import QEvent, QMimeData, QSettings, Qt, QTimer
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
    QTabWidget,
    QWidget,
)

from core.background import BackgroundSettings, suggest_colours
from core.export import asset_exists, export_asset, make_asset_id, suggest_name
from core.image_io import (
    IMAGE_EXTENSIONS,
    ImageLoadError,
    has_transparency,
    list_images,
    load_image,
)
from core.project import (
    Project,
    ProjectError,
    import_image,
    list_projects,
    load_project,
    save_project,
)
from core.prompts import BACKGROUND_COLOURS
from core.resize import OutputSpec, ResizeSettings, looks_like_sheet, output_size
from core.steps import ImageRecord, Steps, load_records, output_spec, save_records
from ui.background_panel import BackgroundPanel
from ui.canvas import WHEEL_STEP, Canvas
from ui.export_panel import ExportPanel
from ui.image_strip import ImageStrip
from ui.panels import CUT, FINISHED, ORIGINAL, ImageInfoPanel, ViewPanel
from ui.project_dialog import ProjectDialog
from ui.prompt_panel import PromptPanel
from ui.resize_panel import ResizePanel
from ui.session import ImageSession
from ui.true_size import TrueSizeView

LAST_PROJECT = "last_project"
SAVE_DELAY_MS = 500
PAINTED_SHARPEN = 35  # brings back what shrinking to about 64 px softens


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
        self._records: dict[str, ImageRecord] = {}
        self.session = ImageSession(self)
        self._unsaved = False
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
        self._edit_menu = self.menuBar().addMenu("&Edit")
        self._project_menu = self.menuBar().addMenu("&Project")
        self._view_menu = self.menuBar().addMenu("&View")
        self._panels_menu = self.menuBar().addMenu("&Panels")
        self._build_actions()

        self.view_panel = ViewPanel()
        self.view_panel.background_changed.connect(self.canvas.set_canvas_background)
        self.view_panel.fit_requested.connect(self.canvas.fit_to_view)
        self.view_panel.actual_size_requested.connect(self.canvas.show_actual_size)
        self.canvas.zoom_changed.connect(self.view_panel.show_zoom)
        self.view_dock = self.add_panel("View", self.view_panel)

        self.background_panel = BackgroundPanel()
        self.background_dock = self.add_panel("Remove background", self.background_panel)
        self.resize_panel = ResizePanel()
        resize_dock = self.add_panel("Resize", self.resize_panel)
        self.true_size = TrueSizeView()
        self._connect_session()
        self.export_panel = ExportPanel()
        self.export_panel.details_changed.connect(self._asset_details_changed)
        self.export_panel.export_requested.connect(self._export)
        export_dock = self.add_panel("Save asset", self.export_panel)
        self.setTabPosition(
            Qt.DockWidgetArea.RightDockWidgetArea, QTabWidget.TabPosition.North
        )

        self.info_panel = ImageInfoPanel()
        self.add_panel("Image", self.info_panel)

        self.prompt_panel = PromptPanel()
        self.prompt_panel.changed.connect(self._save_soon)
        self.add_panel(
            "Gemini prompt", self.prompt_panel, Qt.DockWidgetArea.LeftDockWidgetArea
        )

        self.image_strip = ImageStrip()
        self.image_strip.image_chosen.connect(self._image_chosen)
        images_dock = self.add_panel(
            "Project images", self.image_strip, Qt.DockWidgetArea.BottomDockWidgetArea
        )
        true_size_dock = self.add_panel(
            "In-game size", self.true_size, Qt.DockWidgetArea.BottomDockWidgetArea
        )
        self.setCorner(
            Qt.Corner.BottomLeftCorner, Qt.DockWidgetArea.LeftDockWidgetArea
        )
        self.setCorner(
            Qt.Corner.BottomRightCorner, Qt.DockWidgetArea.RightDockWidgetArea
        )

        self.tabifyDockWidget(self.background_dock, resize_dock)
        self.tabifyDockWidget(resize_dock, export_dock)
        self.background_dock.raise_()
        # Background removal is judged at full size, the other tools on the result.
        for dock, stage in (
            (self.background_dock, CUT),
            (resize_dock, FINISHED),
            (export_dock, FINISHED),
        ):
            dock.visibilityChanged.connect(
                lambda visible, shown=stage: visible and self.view_panel.set_stage(shown)
            )
        self.resizeDocks(
            [self.view_dock, self.background_dock], [230, 480], Qt.Orientation.Vertical
        )
        self.resizeDocks([images_dock], [140], Qt.Orientation.Vertical)
        self.resizeDocks(
            [images_dock, true_size_dock], [420, 200], Qt.Orientation.Horizontal
        )
        self._update_title()
        self._steps_changed()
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

    # --- Editing ---

    def _connect_session(self) -> None:
        session, panel = self.session, self.background_panel
        panel.settings_changed.connect(self._background_changed)
        panel.drag_ended.connect(session.end_merge)
        panel.reset_requested.connect(
            lambda: self._background_changed(session.start.background, "")
        )
        panel.picking_changed.connect(self._picking_changed)
        self.resize_panel.settings_changed.connect(self._resize_changed)
        self.resize_panel.drag_ended.connect(session.end_merge)
        self.resize_panel.reset_requested.connect(
            lambda: self._resize_changed(session.start.resize, "")
        )
        self.resize_panel.type_changed.connect(
            lambda kind: self.export_panel.set_type(kind)
        )
        self.canvas.image_clicked.connect(panel.image_clicked)
        self.view_panel.stage_changed.connect(self._stage_changed)
        session.steps_changed.connect(self._steps_changed)
        session.result_ready.connect(self._result_ready)
        session.failed.connect(
            lambda problem: self.statusBar().showMessage(
                f"The preview couldn't be updated ({problem})."
            )
        )

    def _background_changed(self, settings: BackgroundSettings, key: str) -> None:
        self.session.change(
            replace(self.session.steps, background=settings), key or None
        )

    def _resize_changed(self, settings: ResizeSettings, key: str) -> None:
        self.session.change(replace(self.session.steps, resize=settings), key or None)

    def _picking_changed(self, picking: bool) -> None:
        # Clicked points belong to the full-size image, so show that.
        if picking and self.view_panel.stage == FINISHED:
            self.view_panel.set_stage(CUT)
        self.canvas.set_picking(picking)

    def _stage_changed(self) -> None:
        if self.view_panel.stage == FINISHED:
            self.background_panel.set_mode(None)
        self._show_pixels()

    def _spec(self) -> OutputSpec:
        """What the project asks of the open image's asset type."""
        if self.project is None:
            return OutputSpec()
        return output_spec(self.project, self._record().asset_type)

    def _steps_changed(self) -> None:
        steps = self.session.steps
        self.background_panel.show_settings(steps.background)
        self.resize_panel.show_settings(
            steps.resize, self.session.spec, self._record().asset_type
        )
        if self.session.source is not None:
            height, width = self.session.source.shape[:2]
            self.export_panel.set_size(
                output_size(steps.resize, self.session.spec, (width, height))
            )
        self._undo_action.setEnabled(self.session.can_undo)
        self._redo_action.setEnabled(self.session.can_redo)
        if self.project is None or self._image_name is None:
            return
        record = self._record()
        if record.steps != self.session.steps or self._image_name not in self._records:
            self._update_record(replace(record, steps=self.session.steps))

    def _record(self) -> ImageRecord:
        """What is remembered about the open image, or a fresh start."""
        name = self._image_name or ""
        return self._records.get(name) or ImageRecord(asset_name=suggest_name(name))

    def _update_record(self, record: ImageRecord) -> None:
        if self.project is not None and self._image_name is not None:
            self._records[self._image_name] = record
            self._save_soon()

    def _result_ready(self) -> None:
        self._show_pixels()
        self.true_size.show_asset(self.session.result)

    def _show_pixels(self) -> None:
        """Show the chosen version of the image."""
        pixels = {
            ORIGINAL: self.session.source,
            CUT: self.session.cut,
            FINISHED: self.session.result,
        }[self.view_panel.stage]
        if pixels is not None:
            self.canvas.update_image(pixels)

    # --- Saving assets ---

    def _asset_details_changed(self, asset_type: str, name: str) -> None:
        self._update_record(
            replace(self._record(), asset_type=asset_type, asset_name=name)
        )
        self.session.set_spec(self._spec())
        self._steps_changed()  # so both panels show the same type

    def _export(self) -> None:
        if self.project is None or self._image_name is None:
            self.statusBar().showMessage(
                "Open a project and an image before saving an asset.", 8000
            )
            return
        record = self._record()
        try:
            asset_id = make_asset_id(record.asset_type, record.asset_name)
            if asset_exists(self.project, asset_id) and not self._may_replace(asset_id):
                return
            pixels = self.session.final_pixels()
            path = export_asset(self.project, record.asset_type, asset_id, pixels)
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't save the asset", str(error))
            return
        # An ID belongs to the image that saved it last.
        for name, other in self._records.items():
            if other.exported_id == asset_id:
                self._records[name] = replace(other, exported_id=None)
        self._update_record(replace(self._record(), exported_id=asset_id))
        self._refresh_images()
        self.export_panel.show_message(
            f"Saved {path.name} in the project's output\\assets folder."
        )
        self.statusBar().showMessage(f"Saved {path.name}.", 8000)

    def _may_replace(self, asset_id: str) -> bool:
        owner = next(
            (name for name, rec in self._records.items() if rec.exported_id == asset_id),
            None,
        )
        if owner == self._image_name:
            origin = " It was saved from this same image."
        else:
            origin = f" It was made from {owner}." if owner else ""
        answer = QMessageBox.question(
            self,
            "Replace this asset?",
            f"There is already an asset called {asset_id}.{origin}\n\n"
            "Replace it with the image as it looks now?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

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
            records = load_records(project)
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't open that project", str(error))
            return False
        self._use_project(project, records)
        return True

    def _use_project(self, project: Project, records: dict[str, ImageRecord]) -> None:
        self.project = project
        self._records = records
        self._settings.setValue(LAST_PROJECT, project.folder.name)
        self._image_name = None
        self.session.close_image()
        self.background_panel.set_image(None)
        self.resize_panel.set_active(False)
        self.true_size.show_asset(None)
        self.canvas.clear_image()
        self.info_panel.clear()
        self.export_panel.show_asset(project, None)
        self.prompt_panel.set_project(project)
        self._refresh_images()
        self._edit_project_action.setEnabled(True)
        self._update_title()

    def _new_project(self) -> None:
        if not self._save_now():
            return
        dialog = ProjectDialog(self._projects_root, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.project:
            self._use_project(dialog.project, {})

    def _edit_project(self) -> None:
        if self.project is None:
            return
        dialog = ProjectDialog(self._projects_root, self.project, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.prompt_panel.refresh()
            self.export_panel.refresh()
            self.session.set_spec(self._spec())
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

    def _save_soon(self) -> None:
        self._unsaved = True
        self._save_timer.start()

    def _save_now(self) -> bool:
        """Write any waiting edits. Returns False if that failed."""
        self._save_timer.stop()
        if self.project is None or not self._unsaved:
            return True
        return self._try_save()

    def _try_save(self) -> bool:
        try:
            save_project(self.project)
            save_records(self.project, self._records)
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't save", str(error))
            return False
        self._unsaved = False
        return True

    def closeEvent(self, event: QCloseEvent) -> None:
        self._save_now()
        self.session.shut_down()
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
        self._image_name = path.name
        if self.view_panel.stage == ORIGINAL:
            self.view_panel.toggle_original()
        self.canvas.set_image(rgba)
        self.background_panel.set_image(rgba)
        saved = self._records.get(path.name)
        record = self._record()
        self.export_panel.show_asset(
            self.project, (width, height), record.asset_type, record.asset_name
        )
        start = self._starting_steps(rgba)
        is_sheet = looks_like_sheet(rgba, start.background)
        if self.project is not None and not is_sheet:
            sharpening = 0 if self._spec().pixel_art else PAINTED_SHARPEN
            start = replace(start, resize=ResizeSettings(True, sharpen=sharpening))
        self.resize_panel.set_active(True, is_sheet)
        self.session.open(rgba, start, saved.steps if saved else None, self._spec())
        self._refresh_images()
        self.info_panel.show_image(path.name, width, height, has_transparency(rgba))
        self._update_title()
        self.statusBar().showMessage(
            f"Opened {path.name} from {self.project.name}'s input folder."
            if self.project
            else "No project is open, so this image wasn't added to one.",
            8000,
        )
        return True

    def _image_chosen(self, path: Path) -> None:
        if path.name != self._image_name:  # reopening would lose the undo history
            self.open_image(path)
        self._refresh_images()

    def _refresh_images(self) -> None:
        """Bring the image strip up to date with the project's input folder."""
        if self.project is None:
            return
        self.image_strip.show_images(list_images(self.project.input_folder))
        exported = {
            name: record.exported_id
            for name, record in self._records.items()
            if record.exported_id
        }
        self.image_strip.mark(self._image_name, exported)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        # Notice files added in File Explorer when coming back to the app.
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self._refresh_images()

    def _starting_steps(self, rgba: np.ndarray) -> Steps:
        """Remove the colour the prompt asked for, if this image has it."""
        requested = BACKGROUND_COLOURS["magenta"]
        if self.project is not None:
            requested = BACKGROUND_COLOURS.get(self.project.prompts.background)
        return Steps(BackgroundSettings(suggest_colours(rgba, requested)))

    def _toggle_original(self) -> None:
        """Switch between the original and the current view."""
        self.view_panel.toggle_original()

    def _build_actions(self) -> None:
        self._undo_action = self._add_action(
            self._edit_menu, "&Undo", QKeySequence("Ctrl+Z"), self.session.undo
        )
        self._redo_action = self._add_action(
            self._edit_menu, "&Redo", QKeySequence("Ctrl+Y"), self.session.redo
        )
        self._redo_action.setShortcuts(
            [QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")]
        )

        self._add_action(
            self._file_menu, "&Open image...", QKeySequence("Ctrl+O"), self._choose_image
        )
        self._add_action(
            self._file_menu, "&Save asset", QKeySequence("Ctrl+S"), self._export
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
        self._add_action(
            view,
            "Show &original",
            QKeySequence("Ctrl+B"),
            self._toggle_original,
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
        if not self.open_image(files[0]) or len(files) == 1:
            return
        if self.project is None:
            self.statusBar().showMessage(
                f"Opened {files[0].name}. Open a project to add several at once.", 8000
            )
            return
        skipped = []
        for path in files[1:]:
            try:
                load_image(path)  # make sure it really is an image
                import_image(self.project, path)
            except (ImageLoadError, ProjectError):
                skipped.append(path.name)
        self._refresh_images()
        message = f"Added {len(files) - len(skipped)} images to {self.project.name}."
        if skipped:
            message += f" Couldn't add: {', '.join(skipped)}."
        self.statusBar().showMessage(message, 12000)
