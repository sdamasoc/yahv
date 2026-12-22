"""Image canvas: zooming, panning, rotated display and crop selection."""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QBrush, QPainter, QPainterPath, QPen, QPixmap, QTransform
from PySide6.QtWidgets import QWidget

from .edits import Edits
from .imaging import LoadedImage

MIN_ZOOM, MAX_ZOOM = 0.02, 16.0
ZOOM_STEP = 1.25
HANDLE_REACH = 12  # Distance, in screen pixels, at which a crop edge is grabbed.
MIN_CROP = 8       # Smallest crop side, in image pixels.


class ImageView(QWidget):
    zoom_changed = Signal()
    crop_changed = Signal()
    crop_accepted = Signal()
    crop_cancelled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(320, 240)
        self.message = ""
        tile = QPixmap(16, 16)
        tile.fill(QColor("#ffffff"))
        painter = QPainter(tile)
        for x, y in ((0, 0), (8, 8)):
            painter.fillRect(x, y, 8, 8, QColor("#d5d7db"))
        painter.end()
        self._checkerboard = QBrush(tile)
        self._image: LoadedImage | None = None
        self._edits = Edits()
        self._zoom = 1.0            # Screen pixels per image pixel.
        self._fit = True
        self._origin = QPointF()    # Top-left corner of the image in the widget.
        self._pan_from: QPointF | None = None
        self._crop: QRectF | None = None  # In displayed image pixels.
        self._drag: tuple | None = None   # (edges, start point, start rectangle)

    # ----- Content ---------------------------------------------------------

    def show_image(self, image: LoadedImage | None, edits: Edits, message: str = "") -> None:
        self._image, self._edits, self.message = image, edits, message
        self._crop = self._drag = self._pan_from = None
        self.unsetCursor()
        self.fit()

    def _output_size(self) -> tuple[int, int]:
        return self._edits.output_size(self._image.size)

    # ----- Zoom ------------------------------------------------------------

    @property
    def zoom(self) -> float:
        return self._zoom

    def _scale(self) -> float:
        """Logical widget units per image pixel, so 100% is exact at any DPI."""
        return self._zoom / self.devicePixelRatioF()

    def fit(self) -> None:
        """Show the whole image, without enlarging small ones."""
        self._fit = True
        if self._image:
            w, h = self._output_size()
            margin = 24 if self._crop is not None else 0
            available_w = max(1, self.width() - 2 * margin)
            available_h = max(1, self.height() - 2 * margin)
            ratio = self.devicePixelRatioF()
            self._zoom = min(1.0, available_w * ratio / w, available_h * ratio / h)
        self._place()

    def set_zoom(self, zoom: float, anchor: QPointF | None = None) -> None:
        """Change the zoom, keeping the image point under `anchor` in place."""
        if not self._image:
            return
        anchor = anchor or QPointF(self.width() / 2, self.height() / 2)
        point = (anchor - self._origin) / self._scale()
        self._fit = False
        # A huge photo may need less than MIN_ZOOM to fit: never jump upwards.
        self._zoom = max(min(MIN_ZOOM, self._zoom), min(MAX_ZOOM, zoom))
        self._origin = anchor - point * self._scale()
        self._place()

    def zoom_in(self) -> None:
        self.set_zoom(self._zoom * ZOOM_STEP)

    def zoom_out(self) -> None:
        self.set_zoom(self._zoom / ZOOM_STEP)

    def _place(self) -> None:
        """Center the image when it is smaller than the view, else limit panning."""
        if self._image:
            w, h = (side * self._scale() for side in self._output_size())
            x, y = self._origin.x(), self._origin.y()
            x = (self.width() - w) / 2 if w <= self.width() else min(0, max(self.width() - w, x))
            y = (self.height() - h) / 2 if h <= self.height() else min(0, max(self.height() - h, y))
            self._origin = QPointF(x, y)
        self.zoom_changed.emit()
        self.update()

    # ----- Crop ------------------------------------------------------------

    @property
    def cropping(self) -> bool:
        return self._crop is not None

    def start_crop(self) -> None:
        if not self._image:
            return
        w, h = self._output_size()
        self._crop = QRectF(w * 0.1, h * 0.1, w * 0.8, h * 0.8)
        self.fit()
        self.setFocus()
        self.crop_changed.emit()

    def stop_crop(self) -> None:
        self._crop = self._drag = None
        self.unsetCursor()
        self.fit()

    def crop_box(self) -> tuple[int, int, int, int]:
        """Selected area as whole pixels of the displayed image."""
        r, (w, h) = self._crop, self._output_size()
        left, top = min(w - 1, round(r.left())), min(h - 1, round(r.top()))
        return left, top, max(left + 1, round(r.right())), max(top + 1, round(r.bottom()))

    def _to_view(self, rect: QRectF) -> QRectF:
        s = self._scale()
        return QRectF(self._origin.x() + rect.x() * s, self._origin.y() + rect.y() * s,
                      rect.width() * s, rect.height() * s)

    def _to_image(self, point: QPointF) -> QPointF:
        w, h = self._output_size()
        p = (point - self._origin) / self._scale()
        return QPointF(min(w, max(0, p.x())), min(h, max(0, p.y())))

    def _edges_at(self, pos: QPointF) -> str:
        """Edges under the cursor ("lt", "r"...), "move" inside, or ""."""
        r = self._to_view(self._crop)
        near = HANDLE_REACH
        if not r.adjusted(-near, -near, near, near).contains(pos):
            return ""
        edges = ""
        if abs(pos.x() - r.left()) <= near:
            edges = "l"
        elif abs(pos.x() - r.right()) <= near:
            edges = "r"
        if abs(pos.y() - r.top()) <= near:
            edges += "t"
        elif abs(pos.y() - r.bottom()) <= near:
            edges += "b"
        return edges or "move"

    def _drag_crop(self, pos: QPointF) -> None:
        edges, start, rect = self._drag
        w, h = self._output_size()
        p = self._to_image(pos)
        if edges == "new":
            new = QRectF(start, p).normalized()
            if new.width() < MIN_CROP or new.height() < MIN_CROP:
                return
            self._crop = new
        elif edges == "move":
            x = min(w - rect.width(), max(0, rect.x() + p.x() - start.x()))
            y = min(h - rect.height(), max(0, rect.y() + p.y() - start.y()))
            self._crop = QRectF(x, y, rect.width(), rect.height())
        else:
            new = QRectF(rect)
            if "l" in edges:
                new.setLeft(max(0, min(p.x(), new.right() - MIN_CROP)))
            if "r" in edges:
                new.setRight(min(w, max(p.x(), new.left() + MIN_CROP)))
            if "t" in edges:
                new.setTop(max(0, min(p.y(), new.bottom() - MIN_CROP)))
            if "b" in edges:
                new.setBottom(min(h, max(p.y(), new.top() + MIN_CROP)))
            self._crop = new
        self.crop_changed.emit()
        self.update()

    # ----- Events ----------------------------------------------------------

    def resizeEvent(self, event):
        self.fit() if self._fit else self._place()

    def wheelEvent(self, event):
        steps = event.angleDelta().y() / 120
        if steps:
            self.set_zoom(self._zoom * ZOOM_STEP ** steps, event.position())
        event.accept()

    def mousePressEvent(self, event):
        if not self._image:
            return
        pos = event.position()
        if event.button() == Qt.LeftButton and self.cropping:
            self._drag = (self._edges_at(pos) or "new", self._to_image(pos), QRectF(self._crop))
        elif event.button() in (Qt.LeftButton, Qt.MiddleButton):
            self._pan_from = pos
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._drag:
            self._drag_crop(pos)
        elif self._pan_from is not None:
            self._origin += pos - self._pan_from
            self._pan_from = pos
            self._place()
        elif self.cropping:
            self.setCursor({
                "": Qt.CrossCursor, "move": Qt.SizeAllCursor,
                "l": Qt.SizeHorCursor, "r": Qt.SizeHorCursor,
                "t": Qt.SizeVerCursor, "b": Qt.SizeVerCursor,
                "lt": Qt.SizeFDiagCursor, "rb": Qt.SizeFDiagCursor,
                "rt": Qt.SizeBDiagCursor, "lb": Qt.SizeBDiagCursor,
            }[self._edges_at(pos)])

    def mouseReleaseEvent(self, event):
        self._drag = self._pan_from = None
        self.unsetCursor()

    def mouseDoubleClickEvent(self, event):
        if event.button() != Qt.LeftButton or not self._image:
            return
        if self.cropping:
            if self._to_view(self._crop).contains(event.position()):
                self.crop_accepted.emit()
        elif self._fit:
            self.set_zoom(1.0, event.position())
        else:
            self.fit()

    def keyPressEvent(self, event):
        if self.cropping and event.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.crop_accepted.emit()
        elif self.cropping and event.key() == Qt.Key_Escape:
            self.crop_cancelled.emit()
        else:
            super().keyPressEvent(event)

    # ----- Painting --------------------------------------------------------

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#17181b"))
        if not self._image:
            painter.setPen(QColor("#9aa0a6"))
            painter.drawText(self.rect().adjusted(24, 24, -24, -24),
                             Qt.AlignCenter | Qt.TextWordWrap, self.message)
            return
        self._paint_image(painter)
        if self.cropping:
            self._paint_crop(painter)

    def _paint_image(self, painter: QPainter) -> None:
        left, top, right, bottom = self._edits.box(self._image.size)
        w, h, scale = right - left, bottom - top, self._scale()

        # Pick the smallest copy that still has enough detail for this zoom.
        levels, index = self._image.levels, 0
        while index + 1 < len(levels) and self._zoom <= 0.5 ** (index + 1):
            index += 1
        level = levels[index]
        fx = level.width() / levels[0].width()
        fy = level.height() / levels[0].height()

        if level.hasAlphaChannel():
            # Transparent parts would be hard to see on the dark background.
            out_w, out_h = self._output_size()
            painter.setBrushOrigin(self._origin)
            painter.fillRect(QRectF(self._origin.x(), self._origin.y(), out_w * scale, out_h * scale),
                             self._checkerboard)

        # Cropped source -> rotated -> shifted back to positive -> widget.
        shift = {0: (0, 0), 1: (h, 0), 2: (w, h), 3: (0, w)}[self._edits.turns]
        transform = (QTransform().rotate(90 * self._edits.turns)
                     * QTransform.fromTranslate(*shift)
                     * QTransform.fromScale(scale, scale)
                     * QTransform.fromTranslate(self._origin.x(), self._origin.y()))
        painter.save()
        painter.setTransform(transform, True)
        # Show real pixels when zoomed in a lot.
        painter.setRenderHint(QPainter.SmoothPixmapTransform, self._zoom < 4)
        painter.drawImage(QRectF(0, 0, w, h), level, QRectF(left * fx, top * fy, w * fx, h * fy))
        painter.restore()

    def _paint_crop(self, painter: QPainter) -> None:
        r = self._to_view(self._crop)
        shade = QPainterPath()
        shade.addRect(QRectF(self.rect()))
        hole = QPainterPath()
        hole.addRect(r)
        painter.fillPath(shade - hole, QColor(0, 0, 0, 150))

        painter.setPen(QPen(QColor(255, 255, 255, 90), 1))
        for i in (1, 2):  # Rule-of-thirds guides.
            x, y = r.left() + r.width() * i / 3, r.top() + r.height() * i / 3
            painter.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
            painter.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
        painter.setPen(QPen(Qt.white, 1.5))
        painter.drawRect(r)

        painter.setPen(Qt.NoPen)
        painter.setBrush(Qt.white)
        for x in (r.left(), r.center().x(), r.right()):
            for y in (r.top(), r.center().y(), r.bottom()):
                if QPointF(x, y) != r.center():
                    painter.drawRect(QRectF(x - 4, y - 4, 8, 8))
