"""The application window."""

from __future__ import annotations

from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PySide6.QtCore import QEvent, QMimeData, QObject, QSettings, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QColor,
    QDragEnterEvent,
    QDropEvent,
    QKeySequence,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDockWidget,
    QFileDialog,
    QInputDialog,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QTabWidget,
    QWidget,
)

from core.actions import find_action
from core.background import BackgroundSettings, suggest_colours
from core.character import AnimationSettings, film_strip
from core.colour import adjust_colours, measure_look
from core.export import (
    asset_exists,
    export_assets,
    filter_name,
    load_manifest,
    make_asset_id,
    remove_assets,
    suggest_name,
    unwanted_assets,
)
from core.frame import BOTH, Guides, as_used, guides_to_fractions
from core.handoff import update_package
from core.image_io import (
    IMAGE_EXTENSIONS,
    ImageLoadError,
    has_transparency,
    list_images,
    load_image,
)
from core.keep import Keep
from core.project import (
    STRETCHABLE,
    Project,
    ProjectError,
    import_image,
    list_projects,
    load_project,
    picture_file_name,
    save_project,
)
from core.project_file import (
    SUFFIX,
    open_project_file,
    project_file_name,
    save_project_file,
)
from core.prompts import BACKGROUND_COLOURS
from core.resize import OutputSpec, ResizeSettings, is_pixel_art, output_size
from core.sheet import Piece, SheetSettings, cell_boxes, guess_grid
from core.steps import (
    ImageRecord,
    Steps,
    Work,
    animation_details,
    apply_steps,
    cut_out,
    load_work,
    output_spec,
    piece_frames,
    piece_ids,
    apply_set,
    as_character,
    as_tile,
    extra_background,
    fit_character,
    fit_terrain,
    fit_tile,
    starting_steps,
    terrain_details,
    tile_data,
    with_shared,
    save_work,
    start_from,
    steps_for_another,
    usual_from,
)
from core.terrain import build_level, shows_pieces
from core.ui_kit import (
    FILL,
    FRAME,
    KINDS,
    as_type,
    guess_identity,
    in_order,
    is_matched,
    shares_settings,
)
from ui.animate_panel import AnimatePanel
from ui.background_panel import BackgroundPanel
from ui.batch_dialog import BatchDialog
from ui.canvas import WHEEL_STEP, Canvas, CellMark
from ui.colour_panel import ColourPanel
from ui.export_panel import ExportPanel
from ui.frame_panel import GUIDES_USED, FramePanel
from ui.image_strip import ImageStrip
from ui.level_window import LevelWindow
from ui.output_dialog import OutputDialog, downloads_folder, move_to_recycle_bin
from ui.panels import CUT, FINISHED, ORIGINAL, PicturePanel
from ui.player_window import PlayerWindow, action_label
from ui.project_dialog import ProjectDialog
from ui.prompt_panel import PromptPanel
from ui.resize_panel import ResizePanel
from ui.session import ImageSession, Related
from ui.sheet_panel import SheetPanel
from ui.side_strip import SideStrip
from ui.stretch_window import StretchWindow
from ui.tile_panel import TilePanel
from ui.tile_window import TileWindow
from ui.true_size import TrueSizeView

LAST_PROJECT = "last_project"
SAVE_DELAY_MS = 500
CELL_FULL, CELL_CUT = QColor(80, 220, 255), QColor(255, 150, 40)
CELL_EMPTY = QColor(150, 150, 150)
PAINTED_SHARPEN = 35  # brings back what shrinking to about 64 px softens


def _dropped_files(mime: QMimeData) -> list[Path]:
    return [Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile()]


GEOMETRY_KEY, LAYOUT_KEY = "window/geometry", "window/panels"
TAB_PADDING = 26  # around the name of a tab
LAYOUT_VERSION = 3  # raise it when panels are added, renamed or removed
KEPT_SOURCES = 300_000_000  # bytes of input pictures that stay in memory
WORKING = "Making the platform pieces. With many pictures this takes a few seconds."


class MainWindow(QMainWindow):
    """Canvas in the middle, with dockable panels around it."""

    def __init__(self, projects_root: Path, settings: QSettings) -> None:
        super().__init__()
        self._projects_root = projects_root
        self._settings = settings
        self._image_name: str | None = None
        self.project: Project | None = None
        self._work = Work()
        self._sources = Keep(KEPT_SOURCES)  # input pictures, as (time changed, pixels)
        self._slow_timer = QTimer(self)  # says so when platform pieces take a while
        self._slow_timer.setSingleShot(True)
        self._slow_timer.setInterval(700)
        self._slow_timer.timeout.connect(
            lambda: self.session.is_working
            and self.statusBar().showMessage(WORKING, 30000)
        )
        self._extra: tuple[str, ...] = ()  # pictures the open platform also uses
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

        self.export_panel = ExportPanel()
        self.view_panel = PicturePanel(self.export_panel.kind)
        self.view_panel.background_changed.connect(self.canvas.set_canvas_background)
        self.view_panel.fit_requested.connect(self.canvas.fit_to_view)
        self.view_panel.actual_size_requested.connect(self.canvas.show_actual_size)
        self.canvas.zoom_changed.connect(self.view_panel.show_zoom)
        self.view_dock = self.add_panel("Picture", self.view_panel)

        self.background_panel = BackgroundPanel()
        self.background_dock = self.add_panel("Background", self.background_panel)
        self.sheet_panel = SheetPanel()
        sheet_dock = self.add_panel("Sheet", self.sheet_panel)
        self._is_sheet = False
        self.colour_panel = ColourPanel()
        self._colour_dock = self.add_panel("Colour", self.colour_panel)
        self.resize_panel = ResizePanel()
        resize_dock = self.add_panel("Resize", self.resize_panel)
        self.frame_panel = FramePanel()
        frame_dock = self.add_panel("Frame", self.frame_panel)
        self.stretch_window = StretchWindow(self)
        self.tile_panel = TilePanel()
        tile_dock = self.add_panel("Tile", self.tile_panel)
        self.tile_window = TileWindow(self)
        self.level_window = LevelWindow(self)
        self.animate_panel = AnimatePanel()
        animate_dock = self.add_panel("Animate", self.animate_panel)
        self.player_window = PlayerWindow(self)
        self.true_size = TrueSizeView()
        self._connect_session()
        self.export_panel.details_changed.connect(self._asset_details_changed)
        self.export_panel.export_requested.connect(self._export)
        self.export_panel.review_requested.connect(self._review_output)
        export_dock = self.add_panel("Save", self.export_panel)
        self.setTabPosition(
            Qt.DockWidgetArea.RightDockWidgetArea, QTabWidget.TabPosition.North
        )

        self.prompt_panel = PromptPanel()
        self.prompt_panel.changed.connect(self._save_soon)
        prompt_dock = self.add_panel(
            "Gemini prompt", self.prompt_panel, Qt.DockWidgetArea.LeftDockWidgetArea
        )
        fold = prompt_dock.toggleViewAction()
        fold.setShortcut(QKeySequence("Ctrl+G"))
        fold.setToolTip(
            "Show the Gemini prompt, or fold it away to make more room (Ctrl+G)."
        )
        self.side_strip = SideStrip(prompt_dock)
        self.addToolBar(Qt.ToolBarArea.LeftToolBarArea, self.side_strip)

        self.image_strip = ImageStrip()
        self.image_strip.image_chosen.connect(self._image_chosen)
        self.image_strip.delete_requested.connect(self._delete_image)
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

        self.tabifyDockWidget(self.background_dock, sheet_dock)
        self.tabifyDockWidget(sheet_dock, self._colour_dock)
        self.tabifyDockWidget(self._colour_dock, resize_dock)
        self.tabifyDockWidget(resize_dock, frame_dock)
        self.tabifyDockWidget(frame_dock, tile_dock)
        self.tabifyDockWidget(tile_dock, animate_dock)
        self.tabifyDockWidget(animate_dock, export_dock)
        self.background_dock.raise_()
        # Background removal is judged at full size, the other tools on the result.
        for dock, stage in (
            (self.background_dock, CUT),
            (sheet_dock, CUT),
            (self._colour_dock, FINISHED),
            (resize_dock, FINISHED),
            (frame_dock, FINISHED),
            (tile_dock, FINISHED),
            (animate_dock, FINISHED),
            (export_dock, FINISHED),
        ):
            dock.visibilityChanged.connect(
                lambda visible, dock=dock, stage=stage: visible
                and self._tab_opened(dock, stage)
            )
        self._sheet_dock, self._frame_dock = sheet_dock, frame_dock
        self._tile_dock, self._save_dock = tile_dock, export_dock
        self._animate_dock = animate_dock
        self._tab: QDockWidget = self.background_dock  # the tool in front
        self._last_type = ""  # of the image that was open before
        self.resizeDocks(
            [self.view_dock, self.background_dock], [215, 560], Qt.Orientation.Vertical
        )
        self.resizeDocks([images_dock], [255], Qt.Orientation.Vertical)  # two rows
        # Wide enough to show the name of every tab in full, also in a small window.
        names = ("Background", "Sheet", "Colour", "Resize", "Frame", "Save")
        text = sum(self.fontMetrics().horizontalAdvance(name) for name in names)
        self.view_panel.setMinimumWidth(text + len(names) * TAB_PADDING)
        self.resizeDocks([self.view_dock], [440], Qt.Orientation.Horizontal)
        self.resizeDocks(
            [images_dock, true_size_dock], [420, 200], Qt.Orientation.Horizontal
        )
        for box in (self.prompt_panel.subject, self.export_panel.name):
            box.installEventFilter(self)
        self._show_tabs(None)
        self._panels_menu.addSeparator()
        self._add_action(
            self._panels_menu,
            "&Put everything back in place",
            QKeySequence(),
            self._reset_layout,
        )
        self._update_title()
        self._steps_changed()
        self._first_layout = self.saveState(LAYOUT_VERSION)
        self._restore_layout()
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

    # --- Tabs that suit the image ---

    def _tab_opened(self, dock: QDockWidget, stage: str) -> None:
        self._tab = dock
        self.view_panel.set_stage(stage)

    def _show_tabs(self, asset_type: str | None) -> None:
        """Only offer the tools that do something for this type of asset."""
        for dock, useful in (
            (self._sheet_dock, asset_type not in ("terrain", "character")),
            (self._frame_dock, asset_type in STRETCHABLE),
            (self._tile_dock, asset_type in ("tile", "terrain")),
            (self._animate_dock, asset_type == "character"),
        ):
            dock.toggleViewAction().setVisible(useful)
            if dock.isHidden() == useful:
                dock.setVisible(useful)

    def _go_to_tab(self, asset_type: str, chosen: bool = False) -> None:
        """Open the tool that matters most for this type.

        Going through several images of one type, the same tool stays in front.
        ``chosen`` means that the user just picked this type.
        """
        stay = asset_type == self._last_type and self._tab is not self._save_dock
        before = self._tab
        self._last_type = asset_type
        self._show_tabs(asset_type)
        if stay and not chosen and not before.isHidden():
            front = before
        elif asset_type in STRETCHABLE:
            front = self._frame_dock
        elif asset_type in ("tile", "terrain"):
            front = self._tile_dock
        elif asset_type == "character":
            front = self._animate_dock
        else:
            front = self.background_dock
        if not front.isHidden():  # the user may have closed it, and Qt mixes up its
            front.raise_()  # tabs when a hidden one is brought forward

    def _restore_layout(self) -> None:
        """Put the window and its panels where they were last time."""
        geometry = self._settings.value(GEOMETRY_KEY)
        state = self._settings.value(LAYOUT_KEY)
        if geometry is not None:
            self.restoreGeometry(geometry)
        if state is None:
            return
        restored = self.restoreState(state, LAYOUT_VERSION)
        for version, newer in (  # tabs that were added after a version
            (2, (self._animate_dock,)),
            (1, (self._colour_dock, self._animate_dock)),
        ):
            if not restored and self.restoreState(state, version):
                restored = True
                for dock in newer:
                    self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
                    self.tabifyDockWidget(self.background_dock, dock)
                    dock.show()
        if restored:
            self._show_tabs(None)
            self.side_strip.show()
            if not self.background_dock.isHidden():
                self.background_dock.raise_()

    def _reset_layout(self) -> None:
        self.restoreState(self._first_layout, LAYOUT_VERSION)
        if self._image_name is None:
            self._show_tabs(None)
        else:
            self._go_to_tab(self._record().asset_type, chosen=True)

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
        self.resize_panel.outline_changed.connect(
            lambda outline, key: session.change(
                replace(session.steps, outline=outline), key or None
            )
        )
        self.resize_panel.reset_requested.connect(self._reset_resize)
        self.colour_panel.settings_changed.connect(
            lambda colour, key: session.change(
                replace(session.steps, colour=colour), key or None
            )
        )
        self.colour_panel.drag_ended.connect(session.end_merge)
        self.colour_panel.reset_requested.connect(
            lambda: session.change(replace(session.steps, colour=session.start.colour))
        )
        self.colour_panel.pictures_wanted.connect(self._list_looks)
        self.colour_panel.match_requested.connect(self._match_colours)
        self.colour_panel.picture_of = lambda name: self.image_strip.thumbnail(name)
        self.sheet_panel.settings_changed.connect(self._sheet_changed)
        self.sheet_panel.reset_requested.connect(
            lambda: self._sheet_changed(session.start.sheet, "")
        )
        self.frame_panel.settings_changed.connect(
            lambda frame, key: session.change(
                replace(session.steps, frame=frame), key or None
            )
        )
        self.frame_panel.reset_requested.connect(
            lambda: session.change(replace(session.steps, frame=session.start.frame))
        )
        self.frame_panel.test_requested.connect(self._open_stretch_test)
        self.tile_panel.settings_changed.connect(
            lambda tile, key: session.change(
                replace(session.steps, tile=tile), key or None
            )
        )
        self.tile_panel.drag_ended.connect(session.end_merge)
        self.tile_panel.reset_requested.connect(
            lambda: session.change(replace(session.steps, tile=session.start.tile))
        )
        self.tile_panel.region_requested.connect(
            lambda: self.view_panel.set_stage(CUT)
        )
        self.tile_panel.test_requested.connect(self._open_tile_test)
        self.tile_panel.pictures_wanted.connect(self._list_pictures)
        self.tile_panel.picture_of = lambda name: self.image_strip.thumbnail(name)
        self._connect_player()
        self.canvas.guides_moved.connect(self._guides_moved)
        self.canvas.guide_released.connect(self._guide_released)
        self.canvas.image_clicked.connect(panel.image_clicked)
        self.view_panel.stage_changed.connect(self._stage_changed)
        session.steps_changed.connect(self._steps_changed)
        session.result_ready.connect(self._result_ready)
        session.failed.connect(
            lambda problem: self._slow_timer.stop()
            or self.statusBar().showMessage(
                f"The preview couldn't be updated ({problem})."
            )
        )

    def _connect_player(self) -> None:
        session, panel, player = self.session, self.animate_panel, self.player_window

        def change(animation: AnimationSettings, key: str = "") -> None:
            session.change(replace(session.steps, animation=animation), key or None)

        panel.settings_changed.connect(change)
        panel.drag_ended.connect(session.end_merge)
        panel.grid_changed.connect(self._pose_grid_changed)
        panel.reset_requested.connect(
            lambda: session.change(
                replace(
                    session.steps,
                    animation=session.start.animation,
                    sheet=session.start.sheet,
                )
            )
        )
        panel.play_requested.connect(self._open_player)
        panel.pose_selected.connect(player.show_pose)
        player.pose_shown.connect(panel.select)
        player.speed_changed.connect(
            lambda speed: change(replace(session.steps.animation, speed=speed), "speed")
        )
        player.speed_released.connect(session.end_merge)
        player.loops_changed.connect(
            lambda on: change(replace(session.steps.animation, loops=on))
        )
        player.action_chosen.connect(self._open_action)

    def _pose_grid_changed(self, rows: int, columns: int) -> None:
        """Cut the poses out differently. Cells then have other numbers."""
        steps = self.session.steps
        animation = replace(steps.animation, order=None, nudges=())
        sheet = replace(steps.sheet, rows=rows, columns=columns)
        self.session.change(replace(steps, sheet=sheet, animation=animation), "grid")

    def _open_player(self) -> None:
        self.player_window.show()
        self.player_window.raise_()

    def _open_action(self, action: str) -> None:
        """Open the picture of another action of the same character."""
        names = self._members(self._image_name or "").get(action)
        if names and action != self._record().part:
            self._image_chosen(self.project.input_folder / names[0])

    def _show_character(self) -> None:
        """Bring the Animate panel and the player up to date."""
        spec, pieces = self.session.spec, self.session.pieces
        character = pieces[0].character if pieces else None
        if not spec.is_character:
            self.player_window.hide()
            return
        self.animate_panel.show_character(character, spec.action)
        if character is None:
            self.player_window.hide()
        else:
            self.player_window.show_character(character, spec.action)

    def _background_changed(self, settings: BackgroundSettings, key: str) -> None:
        self.session.change(
            replace(self.session.steps, background=settings), key or None
        )

    def _resize_changed(self, settings: ResizeSettings, key: str) -> None:
        self.session.change(replace(self.session.steps, resize=settings), key or None)

    def _reset_resize(self) -> None:
        start = self.session.start
        self.session.change(
            replace(self.session.steps, resize=start.resize, outline=start.outline)
        )

    def _sheet_changed(self, settings: SheetSettings, key: str) -> None:
        steps = self.session.steps
        if settings.enabled and not steps.sheet.enabled:
            # Any earlier size was meant for the whole sheet, not for one cell.
            steps = replace(steps, resize=self._starting_resize())
        elif steps.sheet.enabled and not settings.enabled and self._is_sheet:
            steps = replace(steps, resize=ResizeSettings())  # back to full size
        self.session.change(replace(steps, sheet=settings), key or None)

    def _show_cells(self) -> None:
        """Draw the grid over the full-size image."""
        sheet, source = self.session.steps.sheet, self.session.source
        if source is None or not sheet.enabled or self.view_panel.stage == FINISHED:
            self.canvas.set_cells([])
            return
        height, width = source.shape[:2]
        if self.session.spec.is_character:
            self.canvas.set_cells(self._pose_marks(width, height))
            return
        pieces = {piece.number: piece for piece in self.session.pieces}
        marks = []
        for number, box in enumerate(cell_boxes(sheet, width, height), start=1):
            piece = pieces.get(number)
            colour = CELL_FULL
            if piece is not None and piece.is_cut:
                colour = CELL_CUT
            elif piece is not None and piece.pixels is None:
                colour = CELL_EMPTY
            marks.append(CellMark(box, number, colour))
        self.canvas.set_cells(marks)

    def _pose_marks(self, width: int, height: int) -> list[CellMark]:
        """The cells of a sheet of poses, and which of them are played."""
        pieces, action = self.session.pieces, self.session.spec.action
        character = pieces[0].character if pieces else None
        mine = character.animation(action) if character else None
        cut = {p.number for p in mine.sheet.poses if p.is_cut} if mine else set()
        marks = []
        boxes = cell_boxes(self.session.steps.sheet, width, height)
        for number, box in enumerate(boxes, start=1):
            colour = CELL_EMPTY
            if mine and number in mine.order:
                colour = CELL_CUT if number in cut else CELL_FULL
            marks.append(CellMark(box, number, colour))
        return marks

    def _show_guides(self) -> None:
        """Draw a frame's guides, or the part used for a tile, ready to drag."""
        if self._region_shown():
            height, width = self.session.source.shape[:2]
            region = self.session.steps.tile.region
            sides = (width, height, width, height)
            guides = tuple(round(a * b) for a, b in zip(region, sides, strict=True))
            self.canvas.set_guides(guides)
            return
        pieces = self.session.pieces
        single = len(pieces) == 1 and self.view_panel.stage == FINISHED
        used = GUIDES_USED[self.session.steps.frame.stretches]
        self.canvas.set_guides(pieces[0].guides if single else None, used)

    def _region_shown(self) -> bool:
        steps = self.session.steps
        return (
            self.session.source is not None
            and self.session.spec.is_tile
            and steps.tile.enabled
            and steps.tile.region is not None
            and not steps.sheet.enabled
            and self.view_panel.stage == CUT
        )

    def _guides_moved(self, guides: Guides) -> None:
        if self._region_shown():
            height, width = self.session.source.shape[:2]
            self.tile_panel.move_region(guides_to_fractions(guides, width, height))
        else:
            self.frame_panel.move_guides(guides)

    def _show_tile(self) -> None:
        """Bring the Tile panel and the window of copies up to date."""
        found = [piece for piece in self.session.pieces if piece.pixels is not None]
        if not found or not self.session.spec.is_terrain or self.project is None:
            self.level_window.hide()
        else:
            terrain = found[0].terrain
            self.tile_panel.show_terrain(terrain, self.project.game_resolution)
            self.tile_window.hide()
            if terrain:
                self.level_window.show_terrain(terrain)
            else:
                self.level_window.hide()
            return
        tile = self.session.steps.tile
        if not found or not self.session.spec.is_tile or self.project is None:
            self.tile_panel.show_result(None, (1, 1))
            self.tile_window.hide()
            return
        height, width = found[0].pixels.shape[:2]
        self.tile_panel.show_result((width, height), self.project.game_resolution)
        repeats = tile.repeats if tile.enabled else BOTH
        self.tile_window.show_tile(found[0].pixels, repeats)

    def _open_tile_test(self) -> None:
        window = self.tile_window
        if self.session.spec.is_terrain:
            window = self.level_window
        first = not window.isVisible()
        window.show()
        window.raise_()
        if first:
            window.use_starting_size()

    def _guide_released(self) -> None:
        self.session.end_merge()
        self._show_guides()

    def _show_frame(self) -> None:
        """Bring the Frame panel and the stretch test up to date."""
        found = [piece for piece in self.session.pieces if piece.pixels is not None]
        if not found:
            self.frame_panel.show_result(None, (1, 1), 0.0)
            return
        piece = found[0]
        height, width = piece.pixels.shape[:2]
        self.frame_panel.show_result(
            piece.guides, (width, height), piece.angle, piece.opening
        )
        if piece.guides is None:
            self.stretch_window.hide()
            return
        self.stretch_window.show_frame(
            piece.pixels,
            piece.guides,
            as_used(self.session.steps.frame),
            smooth=not is_pixel_art(self.session.steps.resize, self.session.spec),
            opening=piece.opening,
            fill=self.session.partner,
        )

    def _open_stretch_test(self) -> None:
        first = not self.stretch_window.isVisible()
        self.stretch_window.show()
        self.stretch_window.raise_()
        if first:
            self.stretch_window.use_preset("Square")

    def _picking_changed(self, picking: bool) -> None:
        # Clicked points belong to the full-size image, so show that.
        if picking and self.view_panel.stage == FINISHED:
            self.view_panel.set_stage(CUT)
        self.canvas.set_picking(picking)

    def _stage_changed(self) -> None:
        if self.view_panel.stage == FINISHED:
            self.background_panel.set_mode(None)
        self._show_pixels()
        self._show_cells()
        self._show_guides()

    def _spec(self) -> OutputSpec:
        """What the project asks of the open image's asset type."""
        if self.project is None:
            return OutputSpec()
        record = self._record()
        return output_spec(self.project, record.asset_type, record.part)

    def _steps_changed(self) -> None:
        steps = self.session.steps
        self.background_panel.show_settings(steps.background)
        self.resize_panel.show_settings(
            steps.resize,
            self.session.spec,
            repeats=self.session.spec.is_terrain
            or (self.session.spec.is_tile and steps.tile.enabled),
        )
        self.resize_panel.show_outline(steps.outline)
        self.sheet_panel.show_settings(steps.sheet)
        self.colour_panel.show_settings(steps.colour)
        # Platform pieces are found one by one, not cut along a grid.
        self.sheet_panel.setEnabled(not self.session.spec.is_terrain)
        self.frame_panel.show_settings(steps.frame, self.session.spec)
        self.tile_panel.show_settings(
            steps.tile, self.session.spec, steps.sheet.enabled
        )
        self.animate_panel.show_settings(steps.animation, steps.sheet)
        self.resize_panel.show_sheet_hint(self._is_sheet and not steps.sheet.enabled)
        if self.session.source is not None:
            height, width = self.session.source.shape[:2]
            cells = 0
            if steps.sheet.enabled:
                cells = steps.sheet.rows * steps.sheet.columns
                left, top, right, bottom = cell_boxes(steps.sheet, width, height)[0]
                width, height = right - left, bottom - top
            spec = self.session.spec
            depends = (spec.is_frame, spec.is_tile, spec.is_terrain, spec.is_character)
            fixed = not any(depends)
            if fixed:  # the others' size depends on the shape
                self.export_panel.set_output(
                    output_size(steps.resize, spec, (width, height)), cells
                )
        if self.session.spec.is_terrain and steps.tile.extra != self._extra:
            self._relate_platforms()  # such as after an undo
        if self.session.spec.is_terrain and self.session.source is not None:
            self._slow_timer.start()
        self._show_cells()
        self._undo_action.setEnabled(self.session.can_undo)
        self._redo_action.setEnabled(self.session.can_redo)
        if self.project is None or self._image_name is None:
            return
        record = self._record()
        if record.steps != self.session.steps or self._image_name not in self._work.images:
            touched = record.touched or self.session.steps != self.session.start
            self._update_record(
                replace(record, steps=self.session.steps, touched=touched)
            )
            if touched and shares_settings(record.asset_type):
                self._share_settings()
        self.image_strip.mark(*self._image_marks())

    def _record(self) -> ImageRecord:
        """What is remembered about the open image, or a fresh start."""
        return self._record_for(self._image_name or "")

    def _record_for(self, name: str) -> ImageRecord:
        if name in self._work.images:
            return self._work.images[name]
        guess = guess_identity(name, self._work.last_type)
        return ImageRecord(
            asset_type=guess.asset_type, asset_name=guess.name, part=guess.part
        )

    def _update_record(self, record: ImageRecord) -> None:
        if self.project is not None and self._image_name is not None:
            self._work.images[self._image_name] = record
            self._save_soon()

    def _result_ready(self) -> None:
        self._slow_timer.stop()
        if self.statusBar().currentMessage() == WORKING:
            self.statusBar().clearMessage()
        self._show_pixels()
        self.true_size.show_asset(self._in_game())
        self.sheet_panel.show_pieces(self.session.pieces)
        self.resize_panel.show_drawn(self.session.pieces)
        self._show_cells()
        self._show_frame()
        self._show_tile()
        self._show_character()
        self._show_guides()
        found = [piece for piece in self.session.pieces if piece.pixels is not None]
        spec = self.session.spec
        if (spec.is_frame or spec.is_tile or spec.is_terrain) and found:
            height, width = found[0].pixels.shape[:2]
            cells = len(self.session.pieces) if self.session.steps.sheet.enabled else 0
            self.export_panel.set_output((width, height), cells)
        if spec.is_character and found and found[0].character:
            self.export_panel.set_output(found[0].character.size, 0)

    def _in_game(self) -> np.ndarray | None:
        """What to show at in-game size: platform pieces only make sense together."""
        pieces = self.session.pieces
        if self.session.spec.is_terrain and pieces and pieces[0].terrain:
            return build_level(pieces[0].terrain, np.ones((2, 3)))
        if pieces and pieces[0].character:
            mine = pieces[0].character.animation(self.session.spec.action)
            return mine.frames[mine.order[0]]
        return self.session.result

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

    def _asset_details_changed(self, asset_type: str, name: str, part: str) -> None:
        before, source = self._record(), self.session.source
        record = replace(before, asset_type=asset_type, asset_name=name, part=part)
        new_type = asset_type != before.asset_type
        if new_type:
            record = replace(record, chosen=True)
        if new_type and asset_type in KINDS:
            who = as_type(asset_type, suggest_name(name))
            record = replace(record, asset_name=who.name, part=who.part)
        elif new_type and before.asset_type in KINDS and self._image_name:
            record = replace(record, asset_name=suggest_name(self._image_name))
        self._update_record(record)
        if new_type and asset_type in KINDS:
            self._gather_set(record)
        if source is not None and (new_type or part != before.part):
            start = self._start_for(self._image_name or "", source)
            if not before.touched:
                # Nothing has been set by hand, so use what suits the new type.
                self.session.open(source, start, None, self._spec())
            elif "character" in (asset_type, before.asset_type):
                self.session.set_spec(self._spec())
                if new_type:
                    self.session.change(as_character(self.session.steps, start))
            elif {asset_type, before.asset_type} & set(KINDS):
                # Sizes and guides for one kind of element don't suit another.
                self.session.set_spec(self._spec())
                steps = self.session.steps
                shared = with_shared(steps, start)
                self.session.change(replace(shared, colour=steps.colour))
            elif asset_type in ("tile", "terrain"):
                self.session.set_spec(self._spec())
                self.session.change(as_tile(self.session.steps, start))
        self.session.set_spec(self._spec())
        if new_type and self.project is not None and source is not None:
            height, width = source.shape[:2]
            record = self._record()
            self.export_panel.show_asset(
                self.project,
                (width, height),
                record.asset_type,
                record.asset_name,
                record.part,
            )
        self._relate()
        self._steps_changed()  # so every panel shows the same type
        if new_type and source is not None:
            self._go_to_tab(asset_type, chosen=True)

    # --- Buttons, bars and other sets ---

    def _members(self, image_name: str) -> dict[str, list[str]]:
        """The images of one button or bar, by part. Each part should have one."""
        mine = self._record_for(image_name)
        if self.project is None or mine.asset_type not in KINDS:
            return {}
        found: dict[str, list[str]] = {}
        for path in list_images(self.project.input_folder):
            record = self._record_for(path.name)
            same = suggest_name(record.asset_name) == suggest_name(mine.asset_name)
            if record.asset_type == mine.asset_type and same:
                found.setdefault(record.part, []).append(path.name)
        return {part: found[part] for part in in_order(mine.asset_type, list(found))}

    def _gather_set(self, record: ImageRecord) -> None:
        """Give images named like the rest of this set the same type."""
        for path in list_images(self.project.input_folder):
            other = self._work.images.get(path.name)
            if path.name == self._image_name or other is None or other.exported_ids:
                continue
            if other.asset_type == record.asset_type:
                continue  # it already belongs, and has settings of its own
            guess = guess_identity(path.name, "")
            same = guess.name == suggest_name(record.asset_name)
            if guess.asset_type == record.asset_type and same:
                self._work.images[path.name] = replace(
                    other,
                    asset_type=guess.asset_type,
                    asset_name=record.asset_name,
                    part=guess.part,
                    touched=False,  # its settings were for the old type
                )

    def _share_settings(self) -> None:
        """Give the rest of a matched set the open image's settings."""
        for names in self._members(self._image_name).values():
            for name in names:
                record = self._work.images.get(name)
                if name != self._image_name and record is not None:
                    steps = with_shared(record.steps, self.session.steps)
                    self._work.images[name] = replace(record, steps=steps)

    def _start_for(self, image_name: str, rgba: np.ndarray) -> Steps:
        """Starting steps for an image, following the rest of its set."""
        record = self._record_for(image_name)
        start = self._starting_steps(rgba, record.asset_type, record.part)
        if shares_settings(record.asset_type):
            for names in self._members(image_name).values():
                for name in names:
                    other = self._work.images.get(name)
                    if name != image_name and other is not None and other.touched:
                        return with_shared(start, other.steps)
        return start

    def _source(self, image_name: str) -> np.ndarray:
        """An input image, kept in memory until its file changes.

        Finished work is remembered for exactly this copy.
        """
        path = self.project.input_folder / image_name
        try:
            changed = path.stat().st_mtime_ns
        except OSError:
            changed = 0
        kept = self._sources.get(path)
        if kept is None or kept[0] != changed:
            kept = (changed, load_image(path))
            self._sources.put(path, kept)
        return kept[1]

    def _steps_for(self, image_name: str, rgba: np.ndarray) -> Steps:
        """The steps an image would open with."""
        record = self._record_for(image_name)
        if image_name == self._image_name:
            return self.session.steps
        is_sheet = self._is_sheet
        steps = record.steps if record.touched else self._start_for(image_name, rgba)
        self._is_sheet = is_sheet  # this is about the open image only
        if shares_settings(record.asset_type) and self._image_name:
            mine = self._record()
            if (mine.asset_type, suggest_name(mine.asset_name)) == (
                record.asset_type,
                suggest_name(record.asset_name),
            ):
                steps = with_shared(steps, self.session.steps)
        return steps

    def _relate(self) -> None:
        """Tell the preview and the Save panel what goes with the open image."""
        name, record = self._image_name, self._record()
        self._extra = ()
        if self.project and name and record.asset_type == "terrain":
            self._relate_platforms()
            return
        if self.project and name and record.asset_type == "character":
            self._relate_actions(name, record)
            return
        if self.project is None or name is None or record.asset_type not in KINDS:
            self.export_panel.show_set("")
            self.session.set_related(Related())
            return
        members = self._members(name)
        used = {part: names[0] for part, names in members.items()}
        used[record.part] = name
        others, partner, index = [], None, 0
        try:
            if is_matched(record.asset_type):
                order = [p for p in KINDS[record.asset_type].parts if p in used]
                index = order.index(record.part)
                for part in order:
                    if part != record.part:
                        rgba = self._source(used[part])
                        steps = self._steps_for(used[part], rgba)
                        others.append((rgba, steps.background))
            elif record.part == FRAME and FILL in used:
                rgba = self._source(used[FILL])
                partner = (
                    rgba,
                    self._steps_for(used[FILL], rgba),
                    output_spec(self.project, record.asset_type, FILL),
                )
        except ImageLoadError as error:
            self.statusBar().showMessage(str(error), 8000)
            others, partner, index = [], None, 0
        self.session.set_related(Related(tuple(others), index, partner))
        self.export_panel.show_set(self._describe_set(members, record))

    def _relate_actions(self, name: str, record: ImageRecord) -> None:
        """Hand the preview the character's other actions, so that all fit together."""
        members = self._members(name)
        cast = []
        for part, names in members.items():
            if part == record.part:
                continue
            try:
                rgba = self._source(names[0])
            except ImageLoadError as error:
                self.statusBar().showMessage(str(error), 8000)
                continue
            cast.append((part, rgba, self._steps_for(names[0], rgba)))
        self.session.set_related(Related(cast=tuple(cast)))
        self.export_panel.show_set(self._describe_actions(members))

    def _describe_actions(self, members: dict[str, list[str]]) -> str:
        labels = [action_label(part) for part in members]
        text = f"Actions of this character: {', '.join(labels)}."
        if len(members) > 1:
            text += " They share their size, sharpening, border and colours."
        else:
            text += (
                " Give its other sheets the same name, such as MageWalk and MageRun, and "
                "they are found by themselves."
            )
        for part, names in members.items():
            if len(names) > 1:
                text += (
                    f"\n\nMore than one picture is marked “{action_label(part)}”: "
                    f"{', '.join(names)}. Only one can be used, so change the Action of "
                    "the others."
                )
        return text

    def _relate_platforms(self) -> None:
        """Hand the preview the extra pictures that platform pieces are made from."""
        self._extra = self.session.steps.tile.extra
        extra = []
        for name in self._extra:
            try:
                rgba = self._source(name)
            except ImageLoadError:
                extra.append((name, None))
                continue
            other = self._work.images.get(name)
            own = other.steps.background if other and other.touched else None
            main = self.session.steps.background
            extra.append((name, (rgba, extra_background(rgba, own, main))))
        self.export_panel.show_set("")
        self.session.set_related(Related(extra=tuple(extra)))

    def _list_pictures(self) -> None:
        """Offer the project's other pictures as extra platform pieces."""
        if self.project is not None:
            names = [path.name for path in list_images(self.project.input_folder)]
            self.tile_panel.list_pictures([n for n in names if self._may_be_extra(n)])

    def _list_looks(self) -> None:
        """Offer the project's other pictures to match colours with."""
        if self.project is None or self._image_name is None:
            self.colour_panel.list_pictures([])
            return
        # The pictures of one button already change together.
        mine = {self._image_name}
        if shares_settings(self._record().asset_type):
            for names in self._members(self._image_name).values():
                mine.update(names)
        names = [path.name for path in list_images(self.project.input_folder)]
        self.colour_panel.list_pictures([n for n in names if n not in mine])

    def _match_colours(self, name: str) -> None:
        """Give the open image the overall colours of another one."""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            rgba = load_image(self.project.input_folder / name)
            theirs = self._steps_for(name, rgba)
            look = measure_look(adjust_colours(cut_out(rgba, theirs), theirs.colour))
        except ImageLoadError as error:
            self.statusBar().showMessage(str(error), 8000)
            return
        finally:
            QApplication.restoreOverrideCursor()
        if look is None:
            self.statusBar().showMessage(f"There is nothing to see in {name}.", 8000)
            return
        steps = self.session.steps
        colour = replace(steps.colour, match=look, match_name=name)
        self.session.change(replace(steps, colour=colour))

    def _may_be_extra(self, name: str) -> bool:
        """Leave out the open image, and pictures known to be something else."""
        record = self._record_for(name)
        other = record.asset_type != "terrain"
        return name != self._image_name and not (
            other and (record.exported_ids or record.asset_type in KINDS)
        )

    def _describe_set(self, members: dict[str, list[str]], record: ImageRecord) -> str:
        have = ", ".join(members)
        missing = [p for p in KINDS[record.asset_type].parts if p not in members]
        doubles = [part for part, names in members.items() if len(names) > 1]
        if doubles:
            return (
                f"More than one picture is marked {doubles[0]}: "
                f"{', '.join(members[doubles[0]])}. Change the part of one of them."
            )
        if is_matched(record.asset_type):
            text = f"Pictures of this button: {have}."
            if len(members) > 1:
                text += " They share their settings and are saved together."
            if missing:
                text += f" None yet for: {', '.join(missing)}."
            return text
        if missing:
            return (
                f"No {missing[0]} with this name yet. Any fill works with any frame, "
                "so you can also use one from another bar."
            )
        return "Has both a frame and a fill. Try them together in the stretch test."

    def _save_set(self, image_name: str) -> list[str]:
        """Save every picture of a matched set together."""
        members = self._members(image_name)
        for part, names in members.items():
            if len(names) > 1:
                QMessageBox.warning(
                    self,
                    "Couldn't save the button",
                    f"More than one picture is marked {part}: {', '.join(names)}. "
                    "Change the Part of one of them at the top right.",
                )
                return []
        record = self._record_for(image_name)
        try:
            names = [names[0] for names in members.values()]
            images = []
            for name in names:
                rgba = self._source(name)
                images.append((rgba, self._steps_for(name, rgba)))
        except ImageLoadError as error:
            QMessageBox.warning(self, "Couldn't save the button", str(error))
            return []
        spec = output_spec(self.project, record.asset_type, record.part)
        done = apply_set(images, spec)
        return self._store(
            [
                (name, pieces, steps)
                for name, pieces, (_, steps) in zip(names, done, images, strict=True)
            ]
        )

    def _save_character(self, image_name: str) -> list[str]:
        """Save every action of a character together, as they share their size."""
        members, title = self._members(image_name), "Couldn't save the character"
        for part, names in members.items():
            if len(names) > 1:
                QMessageBox.warning(
                    self,
                    title,
                    f"More than one picture is marked “{action_label(part)}”: "
                    f"{', '.join(names)}. Change the Action of one of them at the top "
                    "right, or move it out of the input folder.",
                )
                return []
        pieces = self.session.final_pieces()
        character = pieces[0].character if pieces else None
        jobs, empty = [], []
        try:
            for part, (name,) in members.items():
                moves = character.animation(part) if character else None
                if moves is None:
                    empty.append(name)
                    continue
                piece = Piece(film_strip(moves), character=character)
                jobs.append((name, [piece], self._steps_for(name, self._source(name))))
        except ImageLoadError as error:
            QMessageBox.warning(self, title, str(error))
            return []
        if empty:
            QMessageBox.warning(
                self,
                title,
                f"No poses were found in {', '.join(empty)}. Open it and check the "
                "Background and Animate tabs.",
            )
            return []
        saved = self._store(jobs)
        if saved:
            self._offer_old_actions(image_name, saved)
        return saved

    def _offer_old_actions(self, image_name: str, saved: list[str]) -> None:
        """Offer to delete saved actions that the character no longer has."""
        record = self._record_for(image_name)
        name = make_asset_id(record.asset_type, record.asset_name)
        try:
            entries = load_manifest(self.project)["assets"]
            old = [i for i, e in entries.items() if e.get("set") == name]
            old = [i for i in old if i not in saved]
            if not old:
                return
            answer = QMessageBox.question(
                self,
                "Delete old actions?",
                f"These were saved for {name} before, but it has no pictures for them "
                f"now:\n\n{chr(10).join(old)}\n\nDelete them from the output? They go "
                "to the Recycle Bin. If you keep them, the character may jump or change "
                "size when they play.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Yes:
                remove_assets(self.project, old, move_to_recycle_bin)
                update_package(self.project)
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't delete", str(error))

    def _export(self) -> None:
        if self.project is None or self._image_name is None:
            self.statusBar().showMessage(
                "Open a project and an image before saving an asset.", 8000
            )
            return
        record, steps = self._record(), self.session.steps
        if record.asset_type == "character":
            saved = self._save_character(self._image_name)
        elif is_matched(record.asset_type) and not steps.sheet.enabled:
            saved = self._save_set(self._image_name)
        else:
            pieces = self.session.final_pieces()
            saved = self._store([(self._image_name, pieces, steps)])
        if not saved:
            return
        # A sheet saved whole isn't a pattern to follow, and a fill isn't one for bars.
        whole_sheet = self._is_sheet and not steps.sheet.enabled
        if not whole_sheet and record.part != FILL:
            self._work.usual[record.asset_type] = usual_from(steps)
            # Buttons and bars are known by their file names, platforms by their looks.
            if record.asset_type not in (*KINDS, "terrain"):
                self._work.last_type = record.asset_type
        self._refresh_images()
        if record.asset_type == "character":
            name = make_asset_id(record.asset_type, record.asset_name)
            actions = "1 action" if len(saved) == 1 else f"{len(saved)} actions"
            text = f"Saved {name} with {actions}"
        elif len(saved) == 1:
            text = f"Saved {saved[0]}.png"
        else:
            text = f"Saved {len(saved)} assets, {saved[0]} to {saved[-1]},"
        self.export_panel.show_message(
            f"{text} in the project's output\\assets folder. New images will start "
            "with the same settings."
        )
        self.statusBar().showMessage(f"{text.rstrip(',')}.", 8000)

    def _store(self, jobs: list[tuple[str, list[Piece], Steps]]) -> list[str]:
        """Save the assets made from some images of one type, all together.

        Each job is an image's name, its finished pieces and its steps. Returns the
        saved IDs, or nothing if it was cancelled or failed.
        """
        ids: dict[str, list[str]] = {}
        assets, frames, details, cut = [], {}, {}, []
        typed: dict[str, str] = {}
        try:
            for image_name, pieces, steps in jobs:
                record = self._record_for(image_name)
                element = make_asset_id(record.asset_type, record.asset_name)
                base = record.asset_id()
                made = piece_ids(base, pieces)
                if not made:
                    raise ProjectError(f"Every cell of {image_name} is empty.")
                ids[image_name] = [asset_id for asset_id, _ in made]
                assets += made
                typed.update(dict.fromkeys(ids[image_name], record.asset_name))
                frames.update(piece_frames(base, pieces, steps.frame))
                cut += [str(piece.number) for piece in pieces if piece.is_cut]
                spec = output_spec(self.project, record.asset_type, record.part)
                needs = filter_name(is_pixel_art(steps.resize, spec))
                tile = tile_data(spec, steps.tile)
                for asset_id in ids[image_name]:
                    details[asset_id] = {"filter": needs}
                    if tile is not None:
                        details[asset_id]["tile"] = asdict(tile)
                    if record.part:
                        details[asset_id] |= {"set": element, "part": record.part}
                if spec.is_terrain:
                    details[ids[image_name][0]] |= terrain_details(pieces[0])
                if spec.is_character:
                    character = pieces[0].character
                    details[base] |= animation_details(character, record.part)
                    moves = character.animation(record.part)
                    cut += [
                        f"{action_label(record.part)} {number}"
                        for number in sorted(set(moves.order))
                        if moves.sheet.pose(number).is_cut
                    ]
                if len(pieces) == 1 and pieces[0].opening is not None:
                    sides = ("left", "top", "right", "bottom")
                    area = dict(zip(sides, pieces[0].opening, strict=True))
                    details[ids[image_name][0]]["fill_area"] = area
            saved = [asset_id for asset_id, _ in assets]
            existing = [i for i in saved if asset_exists(self.project, i)]
            if (existing or cut) and not self._may_save(list(ids), existing, cut):
                return []
            asset_type = self._record_for(jobs[0][0]).asset_type
            export_assets(
                self.project,
                asset_type,
                assets,
                frames,
                details=details,
                names=typed,
            )
            update_package(self.project)
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't save the asset", str(error))
            return []
        # An ID belongs to the image that saved it last.
        older = []
        for name, other in list(self._work.images.items()):
            kept = tuple(i for i in other.exported_ids if i not in saved)
            if name in ids:
                older += kept
            self._work.images[name] = replace(other, exported_ids=kept)
        for (name, _, steps) in jobs:
            self._work.images[name] = replace(
                self._record_for(name),
                steps=steps,
                exported_ids=tuple(ids[name]),
                saved_steps=steps,
                touched=True,
            )
        self._save_soon()
        self._offer_cleanup(", ".join(ids), older)
        return saved

    def _offer_cleanup(self, image_name: str, older: list[str]) -> None:
        """Offer to delete what an image was saved as before, such as a whole sheet."""
        older = [i for i in older if asset_exists(self.project, i)]
        if not older:
            return
        names = older[0] if len(older) == 1 else f"{older[0]} to {older[-1]}"
        answer = QMessageBox.question(
            self,
            "Delete the older version?",
            f"{image_name} was saved earlier under a different name: {names} "
            f"({len(older)} asset{'' if len(older) == 1 else 's'}).\n\n"
            "Delete the older version from the output? It goes to the Recycle Bin. "
            "Choose No if you want both.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            remove_assets(self.project, older, move_to_recycle_bin)
            update_package(self.project)
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't delete", str(error))

    def _offer_unknown_assets(self) -> None:
        """Offer to delete saved assets that no input picture is known for."""
        known = {i for r in self._work.images.values() for i in r.exported_ids}
        try:
            unknown = unwanted_assets(self.project, known)
            if not unknown:
                return
            shown = "\n".join(unknown[:12]) + ("\n..." if len(unknown) > 12 else "")
            answer = QMessageBox.question(
                self,
                "Delete assets without a picture?",
                f"ArtSuite doesn't know of a picture in the input folder that these "
                f"were made from:\n\n{shown}\n\nDelete them from the output? They go to "
                "the Recycle Bin.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer == QMessageBox.StandardButton.Yes:
                remove_assets(self.project, unknown, move_to_recycle_bin)
                update_package(self.project)
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't delete", str(error))

    def _review_output(self) -> None:
        if self.project is None:
            self.statusBar().showMessage("Open a project first.", 8000)
            return
        self._clean_output()
        self._offer_unknown_assets()
        if not self._save_now():  # a published zip holds the project as it was saved
            return
        try:
            dialog = OutputDialog(self.project, self)
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't open the output", str(error))
            return
        dialog.exec()
        if dialog.removed:
            for name, record in self._work.images.items():
                kept = tuple(i for i in record.exported_ids if i not in dialog.removed)
                self._work.images[name] = replace(record, exported_ids=kept)
            self._save_soon()
            self._refresh_images()

    def _use_usual_settings(self) -> None:
        source = self.session.source
        if source is not None:
            record = self._record()
            self.session.change(
                self._starting_steps(source, record.asset_type, record.part)
            )

    def _forget_usual_settings(self) -> None:
        self._work.usual.clear()
        if self.project is not None:
            self._save_soon()
        self.statusBar().showMessage(
            "New images will start with ArtSuite's own settings again.", 8000
        )

    def _may_save(
        self, image_names: list[str], existing: list[str], cut: list[str]
    ) -> bool:
        """Ask before replacing assets or saving images that look cut off."""
        text = []
        if existing:
            owners = {
                name
                for name, record in self._work.images.items()
                if set(record.exported_ids) & set(existing)
            }
            if len(existing) == 1:
                text.append(f"There is already an asset called {existing[0]}.")
            else:
                text.append(
                    f"{len(existing)} of these assets already exist, "
                    f"{existing[0]} to {existing[-1]}."
                )
            if owners and owners <= set(image_names):
                text[-1] += " It was" if len(existing) == 1 else " They were"
                same = "image" if len(image_names) == 1 else "set of images"
                text[-1] += f" saved from this same {same}."
            elif owners:
                text[-1] += f" Made from {', '.join(sorted(owners))}."
        if cut:
            text.append(
                f"Artwork touches a grid line in {image_names[0]}, so part may be "
                f"missing: {', '.join(cut)}."
            )
        text.append(
            "Replace with the new version?" if existing else "Save them anyway?"
        )
        answer = QMessageBox.question(
            self,
            "Replace assets?" if existing else "Save cut-off images?",
            "\n\n".join(text),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _use_settings_elsewhere(self) -> None:
        if self.project is None or self._image_name is None:
            self.statusBar().showMessage("Open an image first.", 8000)
            return
        others = [
            path.name
            for path in list_images(self.project.input_folder)
            if path.name != self._image_name
        ]
        if not others:
            self.statusBar().showMessage("There are no other images here yet.", 8000)
            return
        # A character is saved as a whole, from one of its own pictures.
        may_save = self._record().asset_type != "character"
        dialog = BatchDialog(self._image_name, others, self, may_save)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._apply_to(dialog.chosen(), dialog.save_too.isChecked())

    def _apply_to(self, names: list[str], save_too: bool) -> None:
        """Copy the open image's steps to others, and optionally save them."""
        steps, asset_type = self.session.steps, self._record().asset_type
        save_too = save_too and asset_type != "character"
        progress = QProgressDialog("", "Stop", 0, len(names), self)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(500)
        done, count, problems = 0, 0, []
        for index, name in enumerate(names):
            progress.setLabelText(f"Working on {name}...")
            progress.setValue(index)
            if progress.wasCanceled():
                break
            try:
                rgba = load_image(self.project.input_folder / name)
            except ImageLoadError:
                problems.append(name)
                continue
            adapted = steps_for_another(steps, self._found_colours(rgba))
            record = self._record_for(name)
            if record.asset_type != asset_type:
                who = as_type(asset_type, suggest_name(name))
                record = replace(
                    record, asset_type=asset_type, asset_name=who.name, part=who.part
                )
            if asset_type == "character":
                adapted = self._fit_poses(adapted, rgba, record.part)
            self._work.images[name] = replace(record, steps=adapted, touched=True)
            self._save_soon()
            done += 1
            if save_too:
                if is_matched(asset_type) and not adapted.sheet.enabled:
                    saved = self._save_set(name)
                else:
                    spec = output_spec(self.project, asset_type, record.part)
                    pieces = apply_steps(rgba, adapted, spec)
                    saved = self._store([(name, pieces, adapted)])
                count += len(saved)
                if not saved:
                    problems.append(name)
        progress.setValue(len(names))
        self._refresh_images()
        text = f"Settings copied to {done} image{'' if done == 1 else 's'}."
        if save_too:
            text += f" {count} assets saved."
        if problems:
            text += f" Not saved: {', '.join(problems)}."
        self.statusBar().showMessage(text, 15000)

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
            work = load_work(project)
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't open that project", str(error))
            return False
        self._use_project(project, work)
        return True

    def _use_project(self, project: Project, work: Work) -> None:
        self.project = project
        self._work = work
        self._settings.setValue(LAST_PROJECT, project.folder.name)
        self._close_image()
        self._sources.clear()
        self.session.forget()
        self.prompt_panel.set_project(project)
        self._clean_output()
        self._refresh_images()
        self._edit_project_action.setEnabled(True)
        self._save_file_action.setEnabled(True)
        self._update_title()

    def _close_image(self) -> None:
        """Go back to having no image open."""
        self._image_name = None
        self._is_sheet = False
        self.session.close_image()
        self.background_panel.set_image(None)
        self.colour_panel.set_active(False)
        self.resize_panel.set_active(False)
        self.sheet_panel.setEnabled(False)
        self.frame_panel.set_active(False)
        self.tile_panel.set_active(False)
        self.animate_panel.set_active(False)
        self.player_window.hide()
        self.tile_window.hide()
        self.level_window.hide()
        self.stretch_window.hide()
        self.canvas.set_cells([])
        self.canvas.set_guides(None)
        self.true_size.show_asset(None)
        self.canvas.clear_image()
        self.view_panel.clear()
        self.export_panel.show_asset(self.project, None)
        self._update_title()

    def _new_project(self) -> None:
        if not self._save_now():
            return
        dialog = ProjectDialog(self._projects_root, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.project:
            self._use_project(dialog.project, Work())

    def _save_project_file(self) -> None:
        """Put the whole project in one file, to keep or to give to somebody."""
        if self.project is None or not self._save_now():
            return
        chosen, _ = QFileDialog.getSaveFileName(
            self,
            "Save the whole project as one file",
            str(downloads_folder() / project_file_name(self.project)),
            f"ArtSuite project (*{SUFFIX})",
        )
        if not chosen:
            return
        try:
            save_project_file(self.project, Path(chosen))
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't save the project file", str(error))
            return
        self.statusBar().showMessage(
            f"Saved the whole project in {chosen}, with its pictures and settings.",
            12000,
        )

    def _choose_project_file(self) -> None:
        chosen, _ = QFileDialog.getOpenFileName(
            self,
            "Open a project file, or a zip that ArtSuite published",
            str(downloads_folder()),
            f"ArtSuite projects (*{SUFFIX} *.zip)",
        )
        if chosen:
            self.open_project_file(Path(chosen))

    def open_project_file(self, path: Path) -> bool:
        """Add the project in a file to the others, and open it."""
        if not self._save_now():
            return False
        try:
            folder = open_project_file(path, self._projects_root)
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't open that file", str(error))
            return False
        if not self.open_project(folder):
            return False
        self.statusBar().showMessage(
            f"Added {path.name} to your projects as “{self.project.name}”.", 12000
        )
        return True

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
            save_work(self.project, self._work)
        except ProjectError as error:
            QMessageBox.warning(self, "Couldn't save", str(error))
            return False
        self._unsaved = False
        return True

    def closeEvent(self, event: QCloseEvent) -> None:
        self._save_now()
        self._settings.setValue(GEOMETRY_KEY, self.saveGeometry())
        self._settings.setValue(LAYOUT_KEY, self.saveState(LAYOUT_VERSION))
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
            folder = path.parent
            if self.project is None:
                rgba = load_image(path)
            else:
                if path.parent != self.project.input_folder:
                    load_image(path)  # to find out that it is a picture
                    path = import_image(self.project, path)
                rgba = self._source(path.name)
            self._last_folder = folder
        except (ImageLoadError, ProjectError) as error:
            QMessageBox.warning(self, "Couldn't open that file", str(error))
            return False
        height, width = rgba.shape[:2]
        self._image_name = path.name
        if self.view_panel.stage == ORIGINAL:
            self.view_panel.toggle_original()
        self.canvas.set_image(rgba)
        self.background_panel.set_image(rgba)
        self._recognise(rgba)
        record = self._record()
        self.export_panel.show_asset(
            self.project,
            (width, height),
            record.asset_type,
            record.asset_name,
            record.part,
        )
        start = self._start_for(path.name, rgba)
        self.colour_panel.set_active(True)
        self.resize_panel.set_active(True)
        self.sheet_panel.setEnabled(True)
        self.frame_panel.set_active(True)
        self.tile_panel.set_active(True)
        self.animate_panel.set_active(True)
        steps = record.steps if record.touched else None
        self.session.open(rgba, start, steps, self._spec())
        self._relate()
        self._go_to_tab(record.asset_type)
        self._refresh_images()
        self.view_panel.show_image(path.name, width, height, has_transparency(rgba))
        self._update_title()
        self.session.show_kept()
        self.statusBar().showMessage(
            f"Opened {path.name} from {self.project.name}'s input folder."
            if self.project
            else "No project is open, so this image wasn't added to one.",
            8000,
        )
        return True

    def _recognise(self, rgba: np.ndarray) -> None:
        """Notice platform pieces, unless the user already decided what this is."""
        record = self._record()
        decided = record.chosen or record.touched or record.exported_ids
        if decided or record.asset_type in (*KINDS, "terrain") or self.project is None:
            return
        if shows_pieces(rgba):
            self._update_record(replace(record, asset_type="terrain"))

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """Let Ctrl+V add a picture even while the cursor is in a text box."""
        if event.type() == QEvent.Type.ShortcutOverride and event.matches(
            QKeySequence.StandardKey.Paste
        ):
            copied = QApplication.clipboard().mimeData()
            if copied.hasImage() and not copied.hasText():
                event.ignore()
                return True
        return super().eventFilter(watched, event)

    def _paste(self) -> None:
        """Add a copied picture to the project, such as one from Gemini's page."""
        clipboard = QApplication.clipboard()
        files = _dropped_files(clipboard.mimeData())
        if files:
            self._open_dropped(files)
            return
        picture = clipboard.image()
        if picture.isNull():
            self.statusBar().showMessage(
                "There is no picture to paste. In your browser, right-click the "
                "picture and choose Copy image.",
                8000,
            )
            return
        if self.project is None:
            self.statusBar().showMessage(
                "Open a project before pasting a picture.", 8000
            )
            return
        name, agreed = QInputDialog.getText(
            self,
            "Paste a picture",
            "What does it show? This becomes the file's name.",
            text=self.prompt_panel.subject.text().strip(),
        )
        if not agreed:
            return
        folder = self._last_folder
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / picture_file_name(name)
            if not picture.save(str(path), "PNG"):
                QMessageBox.warning(
                    self, "Couldn't paste", "That picture couldn't be read."
                )
                return
            self.open_image(path)
        self._last_folder = folder

    def _image_chosen(self, path: Path) -> None:
        if path.name != self._image_name:  # reopening would lose the undo history
            self.open_image(path)
        self._refresh_images()

    def _delete_image(self, path: Path) -> None:
        """Move an input image to the Recycle Bin, once the user agrees."""
        record = self._work.images.get(path.name)
        text = (
            f"Delete {path.name} from the project?\n\nThe image goes to the Recycle "
            "Bin. ArtSuite forgets the settings you chose for it."
        )
        if record is not None and record.exported_ids:
            ids = record.exported_ids
            what = ids[0] if len(ids) == 1 else f"{len(ids)} assets, {ids[0]} to {ids[-1]}"
            text += f"\n\nWhat was saved from it goes there too: {what}."
        answer = QMessageBox.question(
            self,
            "Delete this image?",
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if path.exists() and not move_to_recycle_bin(path):
            QMessageBox.warning(
                self,
                "Couldn't delete",
                f"{path.name} couldn't be deleted. It may be open in another program.",
            )
            return
        if path.name == self._image_name:
            self._close_image()
        self._clean_output()
        self._work.images.pop(path.name, None)
        self._save_soon()
        self._refresh_images()
        self.statusBar().showMessage(f"Moved {path.name} to the Recycle Bin.", 8000)

    def _clean_output(self) -> None:
        """Remove saved assets whose input picture is gone, so they aren't sent.

        They go to the Recycle Bin. A picture may have been removed in File Explorer.
        Assets that no picture is known for are left alone here, because the note of
        where they came from may be what is missing.
        """
        if self.project is None or not self.project.input_folder.is_dir():
            return  # nothing can be concluded if the folder isn't there
        here = {path.name for path in list_images(self.project.input_folder)}
        records = self._work.images
        wanted = {i for n in here if n in records for i in records[n].exported_ids}
        known = {i for record in records.values() for i in record.exported_ids}
        try:
            unwanted = [i for i in unwanted_assets(self.project, wanted) if i in known]
            removed = []
            if unwanted:
                removed = remove_assets(self.project, unwanted, move_to_recycle_bin)
                update_package(self.project)
            saved = set(load_manifest(self.project)["assets"])
        except ProjectError as error:
            self.statusBar().showMessage(str(error), 12000)
            return
        for name, record in list(records.items()):  # nor claim what isn't there
            kept = tuple(i for i in record.exported_ids if i in saved)
            if kept != record.exported_ids:
                records[name] = replace(record, exported_ids=kept)
                self._save_soon()
        if removed:
            what = removed[0] if len(removed) == 1 else f"{len(removed)} saved assets"
            one = len(removed) == 1
            self.statusBar().showMessage(
                f"Moved {what} from the output to the Recycle Bin, because the "
                f"picture{'' if one else 's'} {'it was' if one else 'they were'} made "
                f"from {'is' if one else 'are'} no longer in the input folder.",
                15000,
            )

    def _refresh_images(self) -> None:
        """Bring the image strip up to date with the project's input folder."""
        if self.project is None:
            return
        paths = list_images(self.project.input_folder)
        self.image_strip.show_images(paths, *self._image_marks())

    def _image_marks(
        self,
    ) -> tuple[str | None, dict[str, tuple[str, ...]], frozenset[str]]:
        """The open image, what each was saved as, and which changed since."""
        records = self._work.images.items()
        exported = {n: r.exported_ids for n, r in records if r.exported_ids}
        for _, record in records:  # a picture used for extra versions is done too
            if record.exported_ids and record.asset_type == "terrain":
                for name in record.steps.tile.extra:
                    exported.setdefault(name, record.exported_ids)
        changed = frozenset(n for n, r in records if r.changed_since_saving())
        return self._image_name, exported, changed

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        # Notice files added in File Explorer when coming back to the app.
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            self._clean_output()
            self._refresh_images()

    def _starting_resize(self) -> ResizeSettings:
        usual = self._work.usual.get(self._record().asset_type)
        if usual is not None and usual.resize.enabled:
            return usual.resize
        sharpening = 0 if self._spec().pixel_art else PAINTED_SHARPEN
        return ResizeSettings(True, sharpen=sharpening)

    def _starting_steps(self, rgba: np.ndarray, asset_type: str, part: str) -> Steps:
        """The project's usual steps for this type, fitted to what is in the image."""
        colours = self._found_colours(rgba)
        grid = guess_grid(rgba, BackgroundSettings(colours))
        if asset_type in KINDS or asset_type == "terrain":
            grid = None  # rivets, gaps and platform pieces can look like a sheet
        self._is_sheet = grid is not None
        if self.project is None:
            sheet = SheetSettings(False, *(grid or (4, 4)))
            return Steps(BackgroundSettings(colours), sheet)
        usual = None if part == FILL else self._work.usual.get(asset_type)
        if usual is None:
            sharpen = 0 if self.project.is_pixel_art else PAINTED_SHARPEN
            usual = starting_steps(asset_type, part, sharpen)
        steps = start_from(usual, colours, grid)
        if asset_type == "character":
            self._is_sheet = False  # it isn't cut into separate assets
            return self._fit_poses(steps, rgba, part)
        if asset_type == "terrain":
            return fit_terrain(steps, rgba)
        return fit_tile(steps, rgba) if asset_type == "tile" else steps

    def _fit_poses(self, steps: Steps, rgba: np.ndarray, action: str) -> Steps:
        """Adapt steps to the poses on a sheet, or else to what the prompt asks for."""
        known = find_action(action)
        usual = (known.rows, known.columns) if known else (2, 3)
        return fit_character(steps, rgba, *usual)

    def _found_colours(self, rgba: np.ndarray) -> tuple[str, ...]:
        """The background colour the prompt asked for, if this image has it."""
        requested = BACKGROUND_COLOURS["magenta"]
        if self.project is not None:
            requested = BACKGROUND_COLOURS.get(self.project.prompts.background)
        return suggest_colours(rgba, requested)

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
            self._edit_menu, "&Paste picture", QKeySequence("Ctrl+V"), self._paste
        )
        self._add_action(
            self._edit_menu,
            "Use my usual &settings on this image",
            QKeySequence("Ctrl+U"),
            self._use_usual_settings,
        )
        self._add_action(
            self._edit_menu,
            "&Forget my usual settings",
            QKeySequence(),
            self._forget_usual_settings,
        )

        self._add_action(
            self._file_menu, "&Open image...", QKeySequence("Ctrl+O"), self._choose_image
        )
        self._add_action(
            self._file_menu, "&Save asset", QKeySequence("Ctrl+S"), self._export
        )
        self._add_action(
            self._file_menu,
            "&Review output...",
            QKeySequence("Ctrl+R"),
            self._review_output,
        )
        self._add_action(
            self._file_menu,
            "&Use these settings on other images...",
            QKeySequence("Ctrl+Shift+S"),
            self._use_settings_elsewhere,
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
        self._add_action(
            self._project_menu,
            "Open project &file...",
            QKeySequence(),
            self._choose_project_file,
        )
        self._save_file_action = self._add_action(
            self._project_menu,
            "&Save as project file...",
            QKeySequence(),
            self._save_project_file,
        )
        self._save_file_action.setEnabled(False)
        self._project_menu.addSeparator()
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
        if files[0].suffix.lower() in (SUFFIX, ".zip"):
            self.open_project_file(files[0])
            return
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
