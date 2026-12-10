"""Zoomable, pannable image canvas with an optional A/B wipe."""

from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

MIN_SCALE, MAX_SCALE = 0.02, 64.0


class ImageCanvas(QWidget):
    """Shows image A (and B right of the wipe line). Wheel zooms around the cursor, drag pans,
    drag the wipe line to move it, double-click (or F) fits, 1 shows 100%."""

    hovered = Signal(int, int)          # image pixel under the cursor, (-1, -1) outside
    view_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMinimumSize(320, 200)
        self.a: Optional[QImage] = None
        self.b: Optional[QImage] = None
        self.wipe_on = False
        self.wipe = 0.5                  # fraction of the image width
        self.labels = ("A", "B")
        self.scale = 1.0
        self.off = QPointF(0, 0)
        self._fitted = True
        self._drag: Optional[str] = None
        self._last = QPointF()
        self.marks: list[tuple[int, int, QColor]] = []     # highlighted pixels

    # ------------------------------------------------------------------ content
    def set_images(self, a: Optional[QImage], b: Optional[QImage] = None, wipe: bool = False,
                   labels: tuple[str, str] = ("A", "B")):
        old = self.a.size() if self.a is not None else None
        self.a, self.b, self.wipe_on, self.labels = a, b, wipe and b is not None, labels
        if a is not None and (old is None or old != a.size() or self._fitted):
            self.fit()
        self.update()

    def image_size(self):
        return (self.a.width(), self.a.height()) if self.a is not None else (0, 0)

    # ------------------------------------------------------------------ view
    def fit(self):
        w, h = self.image_size()
        if not w:
            return
        s = min(self.width() / w, self.height() / h) * 0.98
        self._set_view(s, QPointF((self.width() - w * s) / 2, (self.height() - h * s) / 2))
        self._fitted = True

    def fit_rect(self, x: float, y: float, w: float, h: float):
        """Zoom so that this image rectangle fills the view."""
        if w <= 0 or h <= 0:
            return
        s = max(MIN_SCALE, min(MAX_SCALE, min(self.width() / w, self.height() / h) * 0.95))
        self._set_view(s, QPointF(self.width() / 2 - (x + w / 2) * s,
                                  self.height() / 2 - (y + h / 2) * s))
        self._fitted = False

    def actual_size(self, center: Optional[QPointF] = None):
        self.zoom_to(1.0, center)

    def zoom_to(self, s: float, center: Optional[QPointF] = None):
        c = center if center is not None else QPointF(self.width() / 2, self.height() / 2)
        s = max(MIN_SCALE, min(MAX_SCALE, s))
        p = (c - self.off) / self.scale
        self._set_view(s, c - p * s)
        self._fitted = False

    def center_on(self, x: float, y: float):
        self._set_view(self.scale, QPointF(self.width() / 2 - (x + 0.5) * self.scale,
                                           self.height() / 2 - (y + 0.5) * self.scale))
        self._fitted = False

    def _set_view(self, s, off):
        self.scale, self.off = s, off
        self.update()
        self.view_changed.emit()

    def to_image(self, pos: QPointF) -> tuple[int, int]:
        p = (pos - self.off) / self.scale
        return math.floor(p.x()), math.floor(p.y())

    def _wipe_x(self) -> float:
        return self.off.x() + self.wipe * self.image_size()[0] * self.scale

    # ------------------------------------------------------------------ painting
    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#141414"))
        if self.a is None:
            p.setPen(QColor("#777"))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No image")
            return
        w, h = self.image_size()
        p.save()
        p.translate(self.off)
        p.scale(self.scale, self.scale)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self.scale < 1)
        p.drawImage(0, 0, self.a)
        if self.wipe_on:
            x = self.wipe * w
            p.setClipRect(QRectF(x, 0, w - x, h))
            p.drawImage(0, 0, self.b)
            p.setClipping(False)
        if self.scale >= 12:                        # pixel grid when zoomed right in
            p.setPen(QPen(QColor(0, 0, 0, 90), 0))
            tl, br = self.to_image(QPointF(0, 0)), self.to_image(QPointF(self.width(), self.height()))
            for gx in range(max(0, tl[0]), min(w, br[0] + 1) + 1):
                p.drawLine(QPointF(gx, max(0, tl[1])), QPointF(gx, min(h, br[1] + 1)))
            for gy in range(max(0, tl[1]), min(h, br[1] + 1) + 1):
                p.drawLine(QPointF(max(0, tl[0]), gy), QPointF(min(w, br[0] + 1), gy))
        for mx, my, col in self.marks:
            p.setPen(QPen(col, 0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            r = max(1.0, 6 / self.scale)
            p.drawRect(QRectF(mx + 0.5 - r, my + 0.5 - r, 2 * r, 2 * r))
        p.restore()
        if self.wipe_on:
            x = self._wipe_x()
            p.setPen(QPen(QColor("#f0f0f0"), 1))
            p.drawLine(QPointF(x, 0), QPointF(x, self.height()))
            p.fillRect(QRectF(x - 5, self.height() / 2 - 14, 10, 28), QColor("#f0f0f0"))
            p.setPen(QColor("#f0f0f0"))
            p.drawText(QRectF(x - 210, 6, 200, 20),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self.labels[0])
            p.drawText(QRectF(x + 10, 6, 200, 20),
                       Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self.labels[1])
        p.setPen(QColor("#aaa"))
        p.drawText(QRectF(8, self.height() - 22, 200, 18), Qt.AlignmentFlag.AlignLeft,
                   f"{self.scale * 100:.0f}%")

    # ------------------------------------------------------------------ input
    def wheelEvent(self, e):
        steps = e.angleDelta().y() / 120
        if steps:
            self.zoom_to(self.scale * 1.25 ** steps, e.position())

    def mousePressEvent(self, e):
        self._last = e.position()
        if self.wipe_on and abs(e.position().x() - self._wipe_x()) < 8:
            self._drag = "wipe"
        elif e.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton):
            self._drag = "pan"
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self._drag == "pan":
            self._set_view(self.scale, self.off + (pos - self._last))
            self._fitted = False
        elif self._drag == "wipe":
            w = self.image_size()[0]
            if w:
                self.wipe = min(1.0, max(0.0, (pos.x() - self.off.x()) / (w * self.scale)))
                self.update()
        else:
            near = self.wipe_on and abs(pos.x() - self._wipe_x()) < 8
            self.setCursor(Qt.CursorShape.SplitHCursor if near else Qt.CursorShape.CrossCursor)
        self._last = pos
        x, y = self.to_image(pos)
        w, h = self.image_size()
        self.hovered.emit(*((x, y) if 0 <= x < w and 0 <= y < h else (-1, -1)))

    def mouseReleaseEvent(self, e):
        self._drag = None
        self.setCursor(Qt.CursorShape.CrossCursor)

    def mouseDoubleClickEvent(self, e):
        self.fit()

    def leaveEvent(self, e):
        self.hovered.emit(-1, -1)

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key.Key_F:
            self.fit()
        elif k == Qt.Key.Key_1:
            self.actual_size()
        elif k in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom_to(self.scale * 2)
        elif k == Qt.Key.Key_Minus:
            self.zoom_to(self.scale / 2)
        else:
            super().keyPressEvent(e)

    def resizeEvent(self, e):
        if self._fitted:
            self.fit()
        super().resizeEvent(e)
