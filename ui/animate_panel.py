"""The panel for turning a sheet of poses into an action."""

from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QIcon,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.character import (
    BETWEEN_CHOICES,
    FARTHEST,
    LARGEST_SIZE,
    MOST_COLUMNS,
    MOST_POSES,
    MOST_ROWS,
    SMALLEST_SIZE,
    Animation,
    AnimationSettings,
    Character,
    pose_pictures,
)
from core.sheet import SheetSettings
from ui.background_panel import LabelledSlider
from ui.canvas import array_to_pixmap

BETWEEN_LABELS = ("None", "1 (twice as many)", "3 (four times as many)")
THUMBNAIL = 56
NOT_FOUND = (
    "Can't find any poses. Check in the Background tab that the background is "
    "completely gone, and nothing else is."
)


def _listed(numbers: list[int]) -> str:
    return ", ".join(str(number) for number in numbers)


class PoseList(QListWidget):
    """Pictures of the poses, which can be dragged into another order."""

    moved = Signal(int, int)  # the row of a pose, and the row it should get

    def __init__(self) -> None:
        super().__init__()
        self._pressed: tuple[int, QPoint] | None = None  # a row, and where
        self._at: QPoint | None = None  # the mouse, while a pose is dragged
        self._scrolling = QTimer(self)  # while a pose is held at the edge
        self._scrolling.setInterval(30)
        self._scrolling.timeout.connect(self._scroll)
        self.setViewMode(QListView.ViewMode.IconMode)
        self.setMovement(QListView.Movement.Static)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setIconSize(QSize(THUMBNAIL, THUMBNAIL))
        self.setSpacing(2)
        # Qt's own way lets pictures be put down anywhere, without changing the order.
        self.setDragEnabled(False)

    @property
    def is_dragging(self) -> bool:
        """Whether a pose is being dragged."""
        return self._at is not None

    def mousePressEvent(self, event: QMouseEvent) -> None:
        super().mousePressEvent(event)
        point = event.position().toPoint()
        row = self.row(self.itemAt(point)) if self.itemAt(point) else -1
        left = event.button() == Qt.MouseButton.LeftButton
        self._pressed = (row, point) if left and row >= 0 else None

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not event.buttons() & Qt.MouseButton.LeftButton:
            super().mouseMoveEvent(event)
            return
        if self._pressed is None:
            return
        point = event.position().toPoint()
        far = (point - self._pressed[1]).manhattanLength()
        if self._at is None and far < QApplication.startDragDistance():
            return
        if self._at is None:
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self._scrolling.start()
        self._at = point
        self.viewport().update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._at is None:
            self._pressed = None
            super().mouseReleaseEvent(event)
            return
        row, place = self._pressed[0], self._place_at(event.position().toPoint())
        self.stop_dragging()
        to = place - 1 if place > row else place
        if to != row:
            self.moved.emit(row, to)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if self.is_dragging and event.key() == Qt.Key.Key_Escape:
            self.stop_dragging()
        else:
            super().keyPressEvent(event)

    def stop_dragging(self) -> None:
        """Let go without moving the pose."""
        self._pressed = self._at = None
        self._scrolling.stop()
        self.unsetCursor()
        self.setState(QListWidget.State.NoState)
        self.viewport().update()

    def _scroll(self) -> None:
        """Move on to poses that are out of sight."""
        bar, height = self.verticalScrollBar(), self.viewport().height()
        if self._at.y() < THUMBNAIL // 4:
            bar.setValue(bar.value() - THUMBNAIL // 8)
        elif self._at.y() > height - THUMBNAIL // 4:
            bar.setValue(bar.value() + THUMBNAIL // 8)
        self.viewport().update()

    def _place_at(self, point: QPoint) -> int:
        """The row before which something at this point belongs."""
        for row in range(self.count()):
            area = self.visualItemRect(self.item(row))
            if point.y() < area.top():
                return row
            if point.y() <= area.bottom() and point.x() < area.center().x():
                return row
        return self.count()

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self._at is None or not self.count():
            return
        place = self._place_at(self._at)
        last = place == self.count()
        area = self.visualItemRect(self.item(place - 1 if last else place))
        x = area.right() + 2 if last else area.left() - 1
        painter = QPainter(self.viewport())
        painter.setPen(QPen(self.palette().highlight().color(), 3))
        painter.drawLine(x, area.top(), x, area.bottom())
        icon = self.item(self._pressed[0]).icon()
        painter.setOpacity(0.7)
        half = THUMBNAIL // 2
        icon.paint(painter, self._at.x() - half, self._at.y() - half, THUMBNAIL, THUMBNAIL)


class AnimatePanel(QScrollArea):
    """Edits which poses are played, and where they stand."""

    settings_changed = Signal(object, str)  # new settings, key for merging undo
    grid_changed = Signal(int, int)  # rows and columns
    pose_selected = Signal(int)  # position in the order
    play_requested = Signal()
    drag_ended = Signal()
    reset_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._settings = AnimationSettings()
        self._animation: Animation | None = None
        self._height = 1  # of the character in the game
        self._showing = False  # True while displaying values, not editing them
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        self.setWidget(content)
        layout = QVBoxLayout(content)

        self.play_button = QPushButton("Play it")
        self.play_button.setToolTip(
            "Opens a window that plays the action, at the size it has in the game and "
            "enlarged. It can stay open while you change things here."
        )
        self.play_button.clicked.connect(self.play_requested)
        layout.addWidget(self.play_button)
        self.facts = QLabel()
        self.facts.setWordWrap(True)
        layout.addWidget(self.facts)

        self._tools = QWidget()
        layout.addWidget(self._tools)
        tools = QVBoxLayout(self._tools)
        tools.setContentsMargins(0, 0, 0, 0)
        tools.addWidget(QLabel("Poses, in the order they are played. Drag to change it."))
        self.poses = PoseList()
        self.poses.moved.connect(self._move)
        self.poses.setFixedHeight(2 * (THUMBNAIL + 30))
        self.poses.setToolTip(
            "Drag a pose to play it earlier or later. Click one to change it with the "
            "buttons below. The number says where it is on Gemini's sheet."
        )
        self.poses.currentRowChanged.connect(self._row_changed)
        self.poses.itemClicked.connect(
            lambda: self.pose_selected.emit(self.poses.currentRow())
        )
        tools.addWidget(self.poses)

        buttons = QHBoxLayout()
        self.repeat, self.leave_out = QPushButton("Repeat"), QPushButton("Leave out")
        self.add = QToolButton()
        self.add.setText("Add a pose")
        self.add.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.add.setSizePolicy(self.repeat.sizePolicy())
        self._add_menu = QMenu(self.add)
        self.add.setMenu(self._add_menu)
        self.repeat.setToolTip(
            "Plays this pose once more, right after itself. Use it to rest on a pose, such "
            "as before a strike."
        )
        self.repeat.clicked.connect(self._repeat)
        self.leave_out.setToolTip(
            "Skips this pose. Use it for a bad one, or one that Gemini drew twice. “Add a "
            "pose” brings it back."
        )
        self.leave_out.clicked.connect(self._leave_out)
        self.add.setToolTip(
            "Plays any pose of the sheet after the selected one, also one that was left "
            "out."
        )
        for button in (self.repeat, self.leave_out, self.add):
            buttons.addWidget(button, 1)
        tools.addLayout(buttons)

        form = QFormLayout()
        self.right, self.up = QDoubleSpinBox(), QDoubleSpinBox()
        moves = QHBoxLayout()
        for box, prefix in ((self.right, "right "), (self.up, "up ")):
            box.setPrefix(prefix)
            box.setSuffix(" px")
            box.setDecimals(1)
            box.setSingleStep(0.5)
            box.setToolTip(
                "Moves only the selected pose, in pixels of the game. Negative moves it "
                "left or down. Use it if one pose jumps out of line."
            )
            box.valueChanged.connect(self._nudged)
            moves.addWidget(box, 1)
        form.addRow("Move this pose", moves)
        self.between = QComboBox()
        for count, label in zip(BETWEEN_CHOICES, BETWEEN_LABELS, strict=True):
            self.between.addItem(label, count)
        self.between.setToolTip(
            "Calculates extra poses between Gemini's, so the action looks smoother. It "
            "takes as long as before. Works best for soft creatures and small movements. "
            "If parts smear, choose fewer, or leave this off."
        )
        self.between.currentIndexChanged.connect(
            lambda: self._change(between=self.between.currentData())
        )
        form.addRow("In-between poses", self.between)
        tools.addLayout(form)

        self.grounded = QCheckBox("Keep the feet steady")
        self.grounded.setToolTip(
            "Puts the feet of every pose at the same height, and holds them still while "
            "the character stands in the same way. Gemini draws them a little off, which "
            "looks like bobbing and sliding. Steps and poses in the air stay as they are. "
            "Turn off for something that floats."
        )
        self.grounded.toggled.connect(lambda on: self._change(grounded=on))
        tools.addWidget(self.grounded)
        self.own_size = QCheckBox("Set the size of this action by hand")
        self.own_size.setToolTip(
            "ArtSuite compares the head with your other actions, so that the character "
            "keeps its size. Turn on if it still looks larger or smaller here."
        )
        self.own_size.toggled.connect(self._size_mode_edited)
        tools.addWidget(self.own_size)
        self.size_slider = LabelledSlider(
            "Size in percent", "100 is the size at which Gemini drew it."
        )
        self.size_slider.slider.setRange(SMALLEST_SIZE, LARGEST_SIZE)
        self.size_slider.slider.setPageStep(1)
        self.size_slider.value_changed.connect(lambda v: self._change("size", size=v))
        self.size_slider.released.connect(self.drag_ended)
        tools.addWidget(self.size_slider)

        grid_form = QFormLayout()
        grid = QHBoxLayout()
        self.columns, self.rows = QSpinBox(), QSpinBox()
        for box, most, suffix in (
            (self.columns, MOST_COLUMNS, " across"),
            (self.rows, MOST_ROWS, " down"),
        ):
            box.setRange(1, most)
            box.setSuffix(suffix)
            box.setToolTip(
                "How many poses Gemini drew next to each other and below each other. "
                "Change it if a pose is missing or cut. This brings back poses you left "
                "out."
            )
            box.valueChanged.connect(self._grid_edited)
            grid.addWidget(box, 1)
        grid_form.addRow("On the sheet", grid)
        layout.addLayout(grid_form)

        reset = QPushButton("Reset")
        reset.setToolTip(
            "Go back to all poses as Gemini drew them, at the usual speed. Ctrl+Z undoes "
            "it."
        )
        reset.clicked.connect(self.reset_requested)
        self.reset_button = reset
        layout.addWidget(reset)
        layout.addStretch()
        scroll_bar = self.verticalScrollBar().sizeHint().width()
        self.setMinimumWidth(content.minimumSizeHint().width() + scroll_bar)
        self.show_character(None, "")
        self.set_active(False)

    def set_active(self, active: bool) -> None:
        """Turn the panel on for an open image, or off when there is none."""
        self.widget().setEnabled(active)

    # --- Showing ---

    def show_settings(self, settings: AnimationSettings, sheet: SheetSettings) -> None:
        """Display settings, such as after an undo."""
        self._settings = settings
        self._showing = True
        self.grounded.setChecked(settings.grounded)
        self.between.setCurrentIndex(self.between.findData(settings.between))
        self.own_size.setChecked(settings.size is not None)
        self.size_slider.setVisible(settings.size is not None)
        if settings.size is not None:
            self.size_slider.set_value(settings.size)
        self.rows.setValue(sheet.rows)
        self.columns.setValue(sheet.columns)
        self._showing = False

    def show_character(self, character: Character | None, action: str) -> None:
        """Display the poses that were found."""
        animation = character.animation(action) if character else None
        self._animation = animation
        self.play_button.setEnabled(animation is not None)
        self._tools.setEnabled(animation is not None)
        if animation is None:
            self.poses.clear()
            self.facts.setText(NOT_FOUND)
            return
        self._height = character.height
        self.facts.setText(self._describe(animation, len(character.animations)))
        self._list_poses(animation)

    def _describe(self, animation: Animation, actions: int) -> str:
        found = animation.sheet.poses
        text = f"{len(found)} pose{'' if len(found) == 1 else 's'} found."
        out = [p.number for p in found if p.number not in animation.order]
        if out:
            text += f" Left out: {_listed(out)}."
        if animation.between:
            text += f" With the calculated ones it plays {len(animation.played)}."
        elif self._settings.between:
            text += "\n\nPixel art stays without in-between poses, as they would blur it."
        cut = [p.number for p in found if p.is_cut and p.number in animation.order]
        if cut:
            text += (
                f"\n\nTouching the edge of the picture or another pose, so part may be "
                f"missing: {_listed(cut)}."
            )
        if self._settings.size is None and actions > 1:
            if not animation.compared:
                text += (
                    "\n\nIts size couldn't be compared with the other actions, so check "
                    "that in the player."
                )
            elif animation.size != 100:
                drawn = "larger" if animation.size < 100 else "smaller"
                text += (
                    f"\n\nGemini drew the character {drawn} here than in the other "
                    f"actions, so it is brought to {animation.size}%."
                )
        return text

    def _list_poses(self, animation: Animation) -> None:
        icons = {n: self._icon(p) for n, p in pose_pictures(animation).items()}
        items = [self.poses.item(i) for i in range(self.poses.count())]
        if [item.data(Qt.ItemDataRole.UserRole) for item in items] == [*animation.order]:
            for item, number in zip(items, animation.order, strict=True):
                item.setIcon(icons[number])
        else:
            self.poses.stop_dragging()
            row = max(self.poses.currentRow(), 0)
            self.poses.blockSignals(True)
            self.poses.clear()
            for number in animation.order:
                item = QListWidgetItem(icons[number], str(number))
                item.setData(Qt.ItemDataRole.UserRole, number)
                self.poses.addItem(item)
            self.poses.setCurrentRow(min(row, self.poses.count() - 1))
            self.poses.blockSignals(False)
        self._add_menu.clear()
        for pose in animation.sheet.poses:
            name = f"Pose {pose.number}"
            if pose.number not in animation.order:
                name += " (left out)"
            entry = self._add_menu.addAction(icons[pose.number], name)
            entry.triggered.connect(lambda _=False, n=pose.number: self._insert(n))
        self._row_changed()

    @staticmethod
    def _icon(pixels: object) -> QIcon:
        return QIcon(
            array_to_pixmap(pixels).scaled(
                2 * THUMBNAIL,
                2 * THUMBNAIL,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    def select(self, position: int) -> None:
        """Follow the pose that the player shows."""
        self.poses.setCurrentRow(position)

    def _row_changed(self) -> None:
        """Show how the selected pose was moved, and what can be done with it."""
        row, count = self.poses.currentRow(), self.poses.count()
        chosen = 0 <= row < count and self._animation is not None
        self.repeat.setEnabled(chosen and count < MOST_POSES)
        self.add.setEnabled(chosen and count < MOST_POSES)
        self.leave_out.setEnabled(chosen and count > 1)
        self._showing = True
        right, up = (0.0, 0.0)
        if chosen:
            right, up = self._settings.nudge(self._number())
        for box, share in ((self.right, right), (self.up, up)):
            box.setEnabled(chosen)
            box.setRange(-self._height * FARTHEST, self._height * FARTHEST)
            box.setValue(share * self._height)
        self._showing = False

    # --- Changing ---

    def _number(self) -> int:
        return self._animation.order[self.poses.currentRow()]

    def _reorder(self, order: list[int], row: int) -> None:
        """Play these cells, and keep the pose at ``row`` selected."""
        everything = tuple(pose.number for pose in self._animation.sheet.poses)
        chosen = tuple(order)
        self._animation = replace(self._animation, order=chosen)
        self._list_poses(self._animation)
        self.poses.setCurrentRow(row)
        self._change(order=None if chosen == everything else chosen)

    def _move(self, row: int, to: int) -> None:
        order = list(self._animation.order)
        order.insert(to, order.pop(row))
        self._reorder(order, to)

    def _repeat(self) -> None:
        self._insert(self._number())

    def _insert(self, number: int) -> None:
        row, order = self.poses.currentRow(), list(self._animation.order)
        order.insert(row + 1, number)
        self._reorder(order, row + 1)

    def _leave_out(self) -> None:
        row, order = self.poses.currentRow(), list(self._animation.order)
        del order[row]
        self._reorder(order, min(row, len(order) - 1))

    def _nudged(self) -> None:
        if self._showing or self._animation is None:
            return
        number = self._number()
        right = round(self.right.value() / self._height, 4)
        up = round(self.up.value() / self._height, 4)
        self._change(f"nudge{number}", nudges=self._settings.nudged(number, right, up))

    def _size_mode_edited(self, own: bool) -> None:
        if not self._showing:
            now = self._animation.size if self._animation else 100
            self._change(size=now if own else None)

    def _grid_edited(self) -> None:
        if not self._showing:
            self.grid_changed.emit(self.rows.value(), self.columns.value())

    def _change(self, key: str = "", **values: object) -> None:
        if not self._showing:
            self._settings = replace(self._settings, **values)
            self.settings_changed.emit(self._settings, key)
