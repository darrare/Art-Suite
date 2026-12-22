"""The zoomable, pannable image view."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QEnterEvent,
    QFocusEvent,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPen,
    QPixmap,
    QResizeEvent,
    QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QFrame,
    QGraphicsPixmapItem,
    QGraphicsScene,
    QGraphicsView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
    QWidget,
)

from core.frame import Guides

MIN_ZOOM = 0.05
MAX_ZOOM = 64.0
WHEEL_STEP = 1.25
CHECKER_SQUARE = 12
GUIDE_REACH = 6  # screen pixels from a guide that still grab it
GUIDE_COLOUR = QColor(255, 190, 60)
VISIBLE_EDGE = 32  # screen pixels of image that always stay in view when panning
SURROUND = QColor(58, 58, 62)
TEXT_INPUTS = (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)


class CanvasBackground(Enum):
    """What is drawn behind transparent parts of the image."""

    CHECKERBOARD = "Checkerboard"
    LIGHT = "Light"
    DARK = "Dark"


def array_to_pixmap(rgba: np.ndarray) -> QPixmap:
    """Convert an RGBA ``uint8`` array to a pixmap that owns its own memory."""
    height, width = rgba.shape[:2]
    data = np.ascontiguousarray(rgba)
    image = QImage(data.data, width, height, width * 4, QImage.Format.Format_RGBA8888)
    return QPixmap.fromImage(image.copy())


def checkerboard() -> QPixmap:
    """A small grey pattern to repeat behind transparent images."""
    tile = QPixmap(CHECKER_SQUARE * 2, CHECKER_SQUARE * 2)
    tile.fill(QColor(204, 204, 204))
    painter = QPainter(tile)
    for offset in (0, CHECKER_SQUARE):
        painter.fillRect(
            offset, offset, CHECKER_SQUARE, CHECKER_SQUARE, QColor(160, 160, 160)
        )
    painter.end()
    return tile


@dataclass(frozen=True)
class CellMark:
    """A numbered box to draw over the image."""

    box: tuple[int, int, int, int]  # left, top, right, bottom in image pixels
    number: int
    colour: QColor


class Canvas(QGraphicsView):
    """Shows one image, with wheel zoom and middle-click or space-drag panning.

    Zoom is measured in physical screen pixels, so 100% shows one image pixel
    per screen pixel even when Windows display scaling is on.
    """

    zoom_changed = Signal(float)
    image_clicked = Signal(int, int)  # only while picking is on
    guides_moved = Signal(object)  # left, top, right, bottom margins
    guide_released = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._item = QGraphicsPixmapItem()
        self._item.setShapeMode(QGraphicsPixmapItem.ShapeMode.BoundingRectShape)
        scene = QGraphicsScene(self)
        scene.addItem(self._item)
        self.setScene(scene)

        self._background = CanvasBackground.CHECKERBOARD
        self._checker = checkerboard()
        self._space_held = False
        self._picking = False
        self._cells: list[CellMark] = []
        self._guides: Guides | None = None
        self._guides_used = (0, 1, 2, 3)  # a 3-slice frame only has two
        self._held_guide: int | None = None  # index into ``_guides``
        self._pan_button: Qt.MouseButton | None = None
        self._pan_from = QPoint()
        # Cursor position and the image point under it, kept while the wheel
        # turns so that rounding to whole pixels can't add up into a drift.
        self._wheel_anchor: tuple[QPointF, QPointF] | None = None

        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.viewport().setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorViewCenter)
        self.setViewportUpdateMode(
            QGraphicsView.ViewportUpdateMode.FullViewportUpdate
        )
        # The main window handles dropped files.
        self.setAcceptDrops(False)
        self.viewport().setAcceptDrops(False)

        self._hint = QLabel("Drop an image here, or press Ctrl+O", self.viewport())
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint.setStyleSheet("color: #c8c8cc; font-size: 16px;")
        self._hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    # --- Image and background ---

    def has_image(self) -> bool:
        """Whether an image is being shown."""
        return not self._item.pixmap().isNull()

    def set_image(self, rgba: np.ndarray) -> None:
        """Show a new image, scaled to fit the view."""
        self._item.setPixmap(array_to_pixmap(rgba))
        self._hint.hide()
        self.fit_to_view()

    def update_image(self, rgba: np.ndarray) -> None:
        """Show changed pixels. The view only moves if the image size changed."""
        before = self._item.pixmap().size()
        self._item.setPixmap(array_to_pixmap(rgba))
        if self._item.pixmap().size() != before:
            self.fit_to_view()

    def set_picking(self, picking: bool) -> None:
        """Turn reporting of clicked image pixels on or off."""
        self._picking = picking
        self._update_cursor()

    def set_cells(self, cells: list[CellMark]) -> None:
        """Draw these boxes over the image. An empty list removes them."""
        self._cells = cells
        self.viewport().update()

    def set_guides(
        self, guides: Guides | None, used: tuple[int, ...] = (0, 1, 2, 3)
    ) -> None:
        """Draw a frame's draggable lines, or none. ``used`` picks some by position."""
        if self._held_guide is not None and guides is not None:
            return  # an older result mustn't pull the line out of the user's hand
        self._guides, self._guides_used = guides, used
        self._held_guide = None
        self._update_cursor()
        self.viewport().update()

    def _guide_lines(self) -> list[float]:
        """Where each guide is on screen: x, y, x, y."""
        left, top, right, bottom = self._guides
        size = self._item.pixmap().size()
        to_view = self.viewportTransform()
        first = to_view.map(QPointF(left, top))
        last = to_view.map(QPointF(size.width() - right, size.height() - bottom))
        return [first.x(), first.y(), last.x(), last.y()]

    def _guide_at(self, position: QPointF) -> int | None:
        if self._guides is None or not self.has_image():
            return None
        point = (position.x(), position.y())
        lines = self._guide_lines()
        gaps = {i: abs(lines[i] - point[i % 2]) for i in self._guides_used}
        nearest = min(gaps, key=gaps.get)
        return nearest if gaps[nearest] <= GUIDE_REACH else None

    def _drag_guide(self, position: QPointF) -> None:
        point = self._image_point(position)
        size = self._item.pixmap().size()
        distances = (
            point.x(),
            point.y(),
            size.width() - point.x(),
            size.height() - point.y(),
        )
        guides, held = list(self._guides), self._held_guide
        length = size.width() if held % 2 == 0 else size.height()
        most = length - 1 - guides[(held + 2) % 4]  # never past the opposite guide
        guides[held] = min(max(round(distances[held]), 0), most)
        if tuple(guides) != self._guides:
            self._guides = tuple(guides)
            self.viewport().update()
            self.guides_moved.emit(self._guides)

    def clear_image(self) -> None:
        """Go back to the empty view."""
        self._item.setPixmap(QPixmap())
        self._hint.show()
        self.viewport().update()

    def set_canvas_background(self, background: CanvasBackground) -> None:
        """Choose what is drawn behind transparent parts of the image."""
        self._background = background
        self.viewport().update()

    # --- Zoom ---

    def zoom(self) -> float:
        """Current zoom, where 1.0 is one image pixel per screen pixel."""
        return self.transform().m11() * self.devicePixelRatioF()

    def set_zoom(self, zoom: float) -> None:
        """Zoom around the centre of the view."""
        self._wheel_anchor = None
        centre = QRectF(self.viewport().rect()).center()
        self._zoom_around(zoom, centre, self._image_point(centre))

    def _image_point(self, position: QPointF) -> QPointF:
        to_scene, _ = self.viewportTransform().inverted()
        return to_scene.map(position)

    def _zoom_around(self, zoom: float, anchor: QPointF, target: QPointF) -> None:
        """Zoom so that image point ``target`` sits at view position ``anchor``."""
        if not self.has_image():
            return

        scale = min(max(zoom, MIN_ZOOM), MAX_ZOOM) / self.devicePixelRatioF()
        self.setTransform(QTransform.fromScale(scale, scale))
        self._update_pan_limits()

        drift = self.viewportTransform().map(target) - anchor
        self._scroll_by(round(drift.x()), round(drift.y()))
        # Crisp squares when enlarged, smooth when shrunk to fit.
        self._item.setTransformationMode(
            Qt.TransformationMode.FastTransformation
            if self.zoom() >= 1
            else Qt.TransformationMode.SmoothTransformation
        )
        self.zoom_changed.emit(self.zoom())

    def zoom_by(self, factor: float) -> None:
        """Zoom in or out around the centre of the view."""
        self.set_zoom(self.zoom() * factor)

    def show_actual_size(self) -> None:
        """Show one image pixel per screen pixel."""
        self.set_zoom(1.0)

    def fit_to_view(self) -> None:
        """Show the whole image, centred, with a small margin."""
        if not self.has_image():
            return
        size = self._item.boundingRect().size()
        view = self.viewport().size()
        scale = 0.95 * min(view.width() / size.width(), view.height() / size.height())
        self.set_zoom(scale * self.devicePixelRatioF())
        self.centerOn(self._item)

    def _update_pan_limits(self) -> None:
        """Let the image move freely, but never completely out of view."""
        scale = self.transform().m11()
        margin_x = max(self.viewport().width() - VISIBLE_EDGE, 0) / scale
        margin_y = max(self.viewport().height() - VISIBLE_EDGE, 0) / scale
        self.setSceneRect(
            self._item.boundingRect().adjusted(-margin_x, -margin_y, margin_x, margin_y)
        )

    def _scroll_by(self, dx: int, dy: int) -> None:
        horizontal, vertical = self.horizontalScrollBar(), self.verticalScrollBar()
        horizontal.setValue(horizontal.value() + dx)
        vertical.setValue(vertical.value() + dy)

    # --- Events ---

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta().y()
        if delta:
            factor = WHEEL_STEP ** (delta / 120)
            position = event.position()
            if self._wheel_anchor is None or self._wheel_anchor[0] != position:
                self._wheel_anchor = (position, self._image_point(position))
            self._zoom_around(self.zoom() * factor, *self._wheel_anchor)
        event.accept()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        button = event.button()
        space_drag = self._space_held and button == Qt.MouseButton.LeftButton
        if self._pan_button is None and (
            button == Qt.MouseButton.MiddleButton or space_drag
        ):
            self._pan_button = button
            self._wheel_anchor = None
            self._pan_from = event.position().toPoint()
            self._update_cursor()
            event.accept()
            return
        if (
            self._picking
            and self._pan_button is None
            and button == Qt.MouseButton.LeftButton
        ):
            point = self._image_point(event.position())
            if self.has_image() and self._item.boundingRect().contains(point):
                size = self._item.pixmap().size()
                self.image_clicked.emit(
                    min(int(point.x()), size.width() - 1),
                    min(int(point.y()), size.height() - 1),
                )
            event.accept()
            return
        if button == Qt.MouseButton.LeftButton and self._pan_button is None:
            self._held_guide = self._guide_at(event.position())
            if self._held_guide is not None:
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._pan_button is not None:
            position = event.position().toPoint()
            moved = position - self._pan_from
            self._pan_from = position
            self._wheel_anchor = None
            self._scroll_by(-moved.x(), -moved.y())
            event.accept()
            return
        if self._held_guide is not None:
            self._drag_guide(event.position())
            event.accept()
            return
        self._update_cursor(self._guide_at(event.position()))
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._pan_button is not None and event.button() == self._pan_button:
            self._pan_button = None
            self._update_cursor()
            event.accept()
            return
        if self._held_guide is not None and event.button() == Qt.MouseButton.LeftButton:
            self._held_guide = None
            self.guide_released.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def enterEvent(self, event: QEnterEvent) -> None:
        # Lets space-drag work without clicking the canvas first, but never
        # takes the keyboard away from someone who is typing.
        if not isinstance(QApplication.focusWidget(), TEXT_INPUTS):
            self.setFocus(Qt.FocusReason.MouseFocusReason)
        super().enterEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                self._space_held = True
                self._update_cursor()
            event.accept()
            return
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                self._space_held = False
                self._update_cursor()
            event.accept()
            return
        super().keyReleaseEvent(event)

    def focusOutEvent(self, event: QFocusEvent) -> None:
        self._space_held = False
        self._update_cursor()
        super().focusOutEvent(event)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._hint.setGeometry(self.viewport().rect())
        self._wheel_anchor = None
        if self.has_image():
            self._update_pan_limits()

    def _update_cursor(self, guide: int | None = None) -> None:
        if self._pan_button is not None:
            self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        elif self._space_held:
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        elif self._picking:
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)
        elif guide is not None:
            self.viewport().setCursor(
                Qt.CursorShape.SplitHCursor
                if guide % 2 == 0
                else Qt.CursorShape.SplitVCursor
            )
        else:
            self.viewport().unsetCursor()

    def drawForeground(self, painter: QPainter, rect: QRectF) -> None:
        if not self.has_image():
            return
        if self._guides is not None:
            self._draw_guides(painter)
        if not self._cells:
            return
        painter.save()
        to_view = painter.worldTransform()
        painter.resetTransform()  # keep lines and numbers the same size on screen
        font = painter.font()
        font.setPixelSize(13)
        font.setBold(True)
        painter.setFont(font)
        for cell in self._cells:
            left, top, right, bottom = cell.box
            area = to_view.mapRect(QRectF(left, top, right - left, bottom - top))
            for width, colour in ((3, QColor(0, 0, 0, 160)), (1, cell.colour)):
                painter.setPen(QPen(colour, width))
                painter.drawRect(area)
            tag = QRectF(area.left() + 2, area.top() + 2, 26, 18)
            painter.fillRect(tag, QColor(0, 0, 0, 170))
            painter.setPen(cell.colour)
            painter.drawText(tag, Qt.AlignmentFlag.AlignCenter, str(cell.number))
        painter.restore()

    def _draw_guides(self, painter: QPainter) -> None:
        painter.save()
        painter.resetTransform()
        area = self.viewport().rect()
        lines = self._guide_lines()
        for index in self._guides_used:
            at = round(lines[index])
            ends = (
                (at, area.top(), at, area.bottom())
                if index % 2 == 0
                else (area.left(), at, area.right(), at)
            )
            dashes = QPen(GUIDE_COLOUR, 1, Qt.PenStyle.DashLine)
            for pen in (QPen(QColor(0, 0, 0, 150), 3), dashes):
                painter.setPen(pen)
                painter.drawLine(*ends)
        painter.restore()

    def drawBackground(self, painter: QPainter, rect: QRectF) -> None:
        painter.fillRect(rect, SURROUND)
        if not self.has_image():
            return
        if self._background is CanvasBackground.CHECKERBOARD:
            brush = QBrush(self._checker)
            # Undo the zoom so the squares stay the same size on screen.
            scale = 1 / self.transform().m11()
            brush.setTransform(QTransform.fromScale(scale, scale))
        elif self._background is CanvasBackground.LIGHT:
            brush = QBrush(QColor(245, 245, 245))
        else:
            brush = QBrush(QColor(24, 24, 27))
        painter.fillRect(self._item.boundingRect(), brush)
