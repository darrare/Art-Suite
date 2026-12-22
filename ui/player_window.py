"""A window that plays a character's actions."""

from __future__ import annotations

from dataclasses import dataclass, replace

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QHideEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSlider,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from core.actions import find_action
from core.character import FASTEST, Animation, Character, Frame
from ui.canvas import array_to_pixmap

GROUND_COLOUR = QColor(255, 170, 40)
DARK, LIGHT = QColor(70, 70, 76), QColor(225, 225, 225)
GHOST = 0.35  # how visible the previous pose is
HOLD = 0.6  # seconds to rest on the last pose of an action that plays once
LONG_ENOUGH = 2.0  # seconds to walk before standing still
STILL = "idle"
ROOM = 16  # screen pixels around the character at game size


def action_label(action: str) -> str:
    """A readable name, also for an action in the user's own words."""
    known = find_action(action)
    return known.label if known else action.replace("_", " ").capitalize()


@dataclass(frozen=True)
class _Moment:
    action: str
    position: int  # in the order of its action
    index: int  # among all frames of its action
    frame: Frame
    seconds: float


class _Stage(QWidget):
    """Draws one pose, and faintly the one before it."""

    def __init__(self, fill: bool) -> None:
        super().__init__()
        self._fill = fill  # as large as fits, instead of the size in the game
        self.character: Character | None = None
        self.pose: QPixmap | None = None
        self.before: QPixmap | None = None
        self.faces_left = False
        self.ground = True
        self.light = False
        policy = QSizePolicy.Policy.Expanding if fill else QSizePolicy.Policy.Fixed
        self.setSizePolicy(policy, policy)

    def sizeHint(self) -> QSize:
        return QSize(420, 420)

    def fit(self) -> None:
        """Take the room that the character needs at its size in the game."""
        if self.character is not None and not self._fill:
            ratio = self.devicePixelRatioF()
            width, height = self.character.size
            self.setFixedSize(
                round(width / ratio) + 2 * ROOM, round(height / ratio) + 2 * ROOM
            )

    def zoom(self) -> int:
        """Screen pixels for each pixel of the asset."""
        if self.character is None or not self._fill:
            return 1
        ratio = self.devicePixelRatioF()
        width, height = self.character.size
        across, down = self.width() * ratio / width, self.height() * ratio / height
        return max(int(min(across, down)), 1)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), LIGHT if self.light else DARK)
        if self.character is None or self.pose is None:
            return
        ratio, zoom = self.devicePixelRatioF(), self.zoom()
        painter.scale(1 / ratio, 1 / ratio)  # from here on in screen pixels
        width, height = (side * zoom for side in self.character.size)
        left = round((self.width() * ratio - width) / 2)
        top = round((self.height() * ratio - height) / 2)
        if self.ground:
            line = top + self.character.feet[1] * zoom
            painter.setPen(QPen(GROUND_COLOUR, 1))
            painter.drawLine(QPointF(0, line), QPointF(self.width() * ratio, line))
        if self.faces_left:  # mirrored in place, as Godot's flip_h does
            painter.translate(2 * left + width, 0)
            painter.scale(-1, 1)
        area = QRectF(left, top, width, height)
        for pixmap, strength in ((self.before, GHOST), (self.pose, 1.0)):
            if pixmap is not None:
                painter.setOpacity(strength)
                painter.drawPixmap(area, pixmap, QRectF(pixmap.rect()))


class PlayerWindow(QDialog):
    """Stays open beside the main window and follows every change."""

    action_chosen = Signal(str)
    pose_shown = Signal(int)  # position in the action's order, while paused
    speed_changed = Signal(int)
    speed_released = Signal()
    loops_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Play the character")
        self._character: Character | None = None
        self._action = ""
        self._pictures: dict[tuple[str, Frame], QPixmap] = {}
        self._moments: list[_Moment] = []
        self._at = 0
        self._playing = True
        # Standing still in between shows whether the character jumps to another
        # place. It is a nuisance when watching a walk for a while.
        self._between = {True: False, False: True}  # by whether the action loops
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._advance)
        self._clock = QElapsedTimer()
        self._due = 0.0  # when the next pose should appear, in ms on the clock

        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel("Action"))
        self.action_choice = QComboBox()
        self.action_choice.setToolTip(
            "Opens the picture of that action, so you can also change it."
        )
        self.action_choice.activated.connect(
            lambda: self.action_chosen.emit(self.action_choice.currentData())
        )
        top.addWidget(self.action_choice, 1)
        self.left_box = QCheckBox("Faces left")
        self.left_box.setToolTip("Mirrors the character, the way the game does.")
        self.left_box.toggled.connect(self._look_changed)
        top.addWidget(self.left_box)
        layout.addLayout(top)

        stages = QHBoxLayout()
        self.large, self.small = _Stage(True), _Stage(False)
        self.small.setToolTip("As large as in a game at your screen's resolution.")
        stages.addWidget(self.large, 1)
        side = QVBoxLayout()
        side.addWidget(QLabel("In-game size"))
        side.addWidget(self.small)
        side.addStretch()
        stages.addLayout(side)
        layout.addLayout(stages, 1)

        transport = QHBoxLayout()
        self.play_button = QPushButton("Pause")
        self.play_button.clicked.connect(lambda: self.play(not self._playing))
        transport.addWidget(self.play_button)
        self.back_button, self.next_button = QToolButton(), QToolButton()
        for button, arrow, step, tip in (
            (self.back_button, Qt.ArrowType.LeftArrow, -1, "One pose back."),
            (self.next_button, Qt.ArrowType.RightArrow, 1, "One pose further."),
        ):
            button.setArrowType(arrow)
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, by=step: self.step(by))
            transport.addWidget(button)
        self._count = QLabel()
        self._count.setMinimumWidth(self.fontMetrics().horizontalAdvance("Pose 00 of 00"))
        transport.addWidget(self._count)
        transport.addWidget(QLabel("Speed"))
        self.speed = QSlider(Qt.Orientation.Horizontal)
        self.speed.setRange(1, FASTEST)
        self.speed.setToolTip(
            "Gemini's poses per second. In-between poses make it smoother, not slower. "
            "Saved with the action, so the game plays it like this."
        )
        self.speed.valueChanged.connect(self._speed_edited)
        self.speed.sliderReleased.connect(self.speed_released)
        transport.addWidget(self.speed, 1)
        self._speed_label = QLabel()
        self._speed_label.setMinimumWidth(
            self.fontMetrics().horizontalAdvance("00 per second")
        )
        transport.addWidget(self._speed_label)
        layout.addLayout(transport)

        options = QHBoxLayout()
        self.loops_box = QCheckBox("Repeats")
        self.loops_box.setToolTip(
            "Whether the game plays this action over and over, such as a walk, or once, "
            "such as an attack. Saved with the action."
        )
        self.loops_box.clicked.connect(self.loops_changed)
        self.between_box = QCheckBox("Stand still in between")
        self.between_box.setToolTip(
            "Goes back to standing after the action, as in the game. The character "
            "shouldn't jump to another place. This only changes the preview."
        )
        self.between_box.clicked.connect(self._between_changed)
        self.ghost_box = QCheckBox("Previous pose")
        self.ghost_box.setToolTip(
            "Shows the pose before this one faintly behind it. Pause and step through "
            "to see what moves."
        )
        self.ghost_box.toggled.connect(self._look_changed)
        self.ground_box = QCheckBox("Ground")
        self.ground_box.setToolTip("Draws a line where the feet should be.")
        self.ground_box.setChecked(True)
        self.ground_box.toggled.connect(self._look_changed)
        self.light_box = QCheckBox("Light background")
        self.light_box.setToolTip("Reveals dark fringes around the edges.")
        self.light_box.toggled.connect(self._look_changed)
        for box in (
            self.loops_box,
            self.between_box,
            self.ghost_box,
            self.ground_box,
            self.light_box,
        ):
            options.addWidget(box)
        options.addStretch()
        layout.addLayout(options)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)

    # --- What to play ---

    def show_character(self, character: Character, action: str) -> None:
        """Play the newest version of a character, from the same moment on."""
        same = action == self._action
        self._character, self._action = character, action
        self._pictures = {
            (animation.action, frame): array_to_pixmap(pixels)
            for animation in character.animations
            for frame, pixels in animation.frames.items()
        }
        for stage in (self.large, self.small):
            stage.character = character
        self.small.fit()
        self.action_choice.clear()
        for animation in character.animations:
            self.action_choice.addItem(action_label(animation.action), animation.action)
        self.action_choice.setCurrentIndex(self.action_choice.findData(action))
        mine = character.animation(action)
        self.speed.blockSignals(True)
        self.speed.setValue(mine.speed)
        self.speed.blockSignals(False)
        self._speed_label.setText(f"{mine.speed} per second")
        self.loops_box.setChecked(mine.loops)
        has_still = action != STILL and character.animation(STILL) is not None
        self.between_box.setVisible(has_still)
        self.between_box.setChecked(self._between[mine.loops])
        self._plan(mine, has_still)
        self._at = min(self._at, len(self._moments) - 1) if same else 0
        self._show()
        if self._playing and self.isVisible() and not self._timer.isActive():
            self._start_timer()

    def _plan(self, mine: Animation, has_still: bool) -> None:
        """List every pose to show, one after another, before starting again."""

        def moments(animation: Animation) -> list[_Moment]:
            return [
                _Moment(
                    animation.action,
                    i // (animation.between + 1),
                    i,
                    frame,
                    1 / animation.frame_rate,
                )
                for i, frame in enumerate(animation.played)
            ]

        planned = moments(mine)
        if has_still and self._between[mine.loops]:
            if mine.loops:
                length = len(mine.order) / mine.speed
                planned *= max(round(LONG_ENOUGH / length), 1)
            planned += moments(self._character.animation(STILL))
        elif not mine.loops:
            planned[-1] = replace(planned[-1], seconds=planned[-1].seconds + HOLD)
        self._moments = planned

    # --- Playing ---

    @property
    def is_playing(self) -> bool:
        """Whether it moves by itself."""
        return self._playing

    def play(self, on: bool) -> None:
        """Start or pause."""
        self._playing = on
        self.play_button.setText("Pause" if on else "Play")
        if on and self.isVisible():
            self._start_timer()
        else:
            self._timer.stop()
        self._show()

    def step(self, by: int) -> None:
        """Pause, and go some poses further or back."""
        if self._moments:
            self._at = (self._at + by) % len(self._moments)
            self.play(False)
            moment = self._moments[self._at]
            if moment.action == self._action:
                self.pose_shown.emit(moment.position)

    def show_pose(self, position: int) -> None:
        """Pause on one pose of the action."""
        for index, moment in enumerate(self._moments):
            if (moment.action, moment.position) == (self._action, position):
                self._at = index
                self.play(False)
                return

    def _start_timer(self) -> None:
        if self._moments:
            self._clock.start()
            self._due = self._moments[self._at].seconds * 1000
            self._timer.start(round(self._due))

    def _advance(self) -> None:
        self._at = (self._at + 1) % len(self._moments)
        self._show()
        # Counting from the start keeps small delays from adding up. After a long
        # one, such as while the window was dragged, just go on from here.
        length = self._moments[self._at].seconds * 1000
        now = self._clock.elapsed()
        self._due = max(self._due, now - length) + length
        self._timer.start(max(round(self._due - now), 1))

    def _show(self) -> None:
        if not self._moments:
            return
        moment = self._moments[self._at]
        earlier = self._moments[self._at - 1]
        for stage in (self.large, self.small):
            stage.pose = self._pictures[moment.action, moment.frame]
            stage.before = None
            if self.ghost_box.isChecked():
                stage.before = self._pictures[earlier.action, earlier.frame]
            stage.update()
        if moment.action == self._action:
            total = len(self._character.animation(self._action).played)
            self._count.setText(f"Pose {moment.index + 1} of {total}")
        else:
            self._count.setText("Standing still")

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.small.fit()
        if self._playing:
            self._start_timer()

    def hideEvent(self, event: QHideEvent) -> None:
        self._timer.stop()
        super().hideEvent(event)

    # --- Controls ---

    def _look_changed(self) -> None:
        for stage in (self.large, self.small):
            stage.faces_left = self.left_box.isChecked()
            stage.ground = self.ground_box.isChecked()
            stage.light = self.light_box.isChecked()
        self._show()

    def _between_changed(self, on: bool) -> None:
        mine = self._character.animation(self._action)
        self._between[mine.loops] = on
        self._plan(mine, True)
        self._at = min(self._at, len(self._moments) - 1)
        self._show()

    def _speed_edited(self, value: int) -> None:
        self._speed_label.setText(f"{value} per second")
        self.speed_changed.emit(value)
