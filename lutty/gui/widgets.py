"""Reusable widgets: layout preview, equivalent-command panel, thumbnails."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import numpy as np
from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QGuiApplication, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSizePolicy,
                               QVBoxLayout, QWidget)

from ..diag import DiagPlan, _ramps_geometry
from ..layout import MARKER_SIZE, marker_boxes

ACCENT = QColor("#4aa3ff")
OK, WARN, ERR = QColor("#5ccf7a"), QColor("#f0b44c"), QColor("#ff6b6b")


def mono_font() -> QFont:
    f = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    return f


# --------------------------------------------------------------------------- layout preview

class LayoutPreview(QWidget):
    """Schematic of the canvas: markers, guard band, lattice tiles and ramps area."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.plan: Optional[DiagPlan] = None
        self.error: str = ""
        self.setMinimumSize(320, 200)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_plan(self, plan: Optional[DiagPlan], error: str = ""):
        self.plan, self.error = plan, error
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#1b1c1f"))
        if self.plan is None:
            p.setPen(ERR if self.error else QColor("#888"))
            p.drawText(self.rect().adjusted(12, 12, -12, -12), Qt.AlignmentFlag.AlignCenter
                       | Qt.TextFlag.TextWordWrap, self.error or "No layout")
            return
        cfg = self.plan.config
        w, h = cfg.width, cfg.height
        margin = 14
        s = min((self.width() - 2 * margin) / w, (self.height() - 2 * margin - 18) / h)
        ox = (self.width() - w * s) / 2
        oy = margin
        R = lambda x, y, ww, hh: QRectF(ox + x * s, oy + y * s, ww * s, hh * s)

        p.fillRect(R(0, 0, w, h), QColor("#6b6b6b"))                      # mid-grey canvas
        lay, g = self.plan.layout, cfg.guard
        p.fillRect(R(lay.x0 - g, lay.y0 - g, lay.width + 2 * g, lay.height + 2 * g),
                   QColor("#7a7a7a"))                                     # guard band
        # lattice tiles
        for t in range(lay.n):
            ty, tx = divmod(t, lay.cols)
            hue = int(300 * t / max(1, lay.n - 1))
            c = QColor.fromHsv(hue, 150, 210)
            p.fillRect(R(lay.x0 + tx * lay.n, lay.y0 + ty * lay.n, lay.n, lay.n), c)
        p.setPen(QPen(QColor(0, 0, 0, 90), 0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(R(lay.x0, lay.y0, lay.width, lay.height))
        # ramps area (06) - dashed outline
        try:
            samples, band_h, gap, rx, ry = _ramps_geometry(self.plan)
            p.setPen(QPen(ACCENT, 1, Qt.PenStyle.DashLine))
            p.drawRect(R(rx, ry, samples, 10 * band_h + 9 * gap))
        except Exception:
            pass
        # markers
        for name, (mx, my) in marker_boxes(w, h).items():
            q = MARKER_SIZE / 2
            p.fillRect(R(mx, my, MARKER_SIZE, MARKER_SIZE), QColor("#111"))
            p.fillRect(R(mx, my, q, q), QColor("#eee"))
        # caption
        p.setPen(QColor("#bbb"))
        p.drawText(QRectF(0, oy + h * s + 2, self.width(), 16), Qt.AlignmentFlag.AlignCenter,
                   f"{w}×{h} px   ·   {lay.n}³ lattice {lay.width}×{lay.height} px   ·   "
                   f"dashed: ramps (06)")


# --------------------------------------------------------------------------- command panel

class CommandPanel(QWidget):
    def __init__(self, tooltip: str = "", parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.edit = QLineEdit(readOnly=True)
        self.edit.setFont(mono_font())
        self.edit.setToolTip(tooltip)
        self.copy = QPushButton("Copy")
        self.copy.setToolTip("Copy the command to the clipboard")
        self.copy.clicked.connect(self._copy)
        lay.addWidget(self.edit, 1)
        lay.addWidget(self.copy)

    def set_command(self, text: str):
        self.edit.setText(text)
        self.edit.setCursorPosition(0)

    def _copy(self):
        QGuiApplication.clipboard().setText(self.edit.text())
        self.copy.setText("Copied")
        from PySide6.QtCore import QTimer
        QTimer.singleShot(1200, lambda: self.copy.setText("Copy"))


# --------------------------------------------------------------------------- thumbnails

def array_to_qimage(rgb8: np.ndarray) -> QImage:
    rgb8 = np.ascontiguousarray(rgb8, dtype=np.uint8)
    h, w = rgb8.shape[:2]
    return QImage(rgb8.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()


def exr_thumbnail(path: Path, manifest: dict, max_width: int = 360) -> QImage:
    """Log-view thumbnail of a diagnostic EXR (same view as the preview PNGs)."""
    preview = path.parent / "preview" / f"{path.stem}.png"
    if preview.is_file():
        img = QImage(str(preview))
        if not img.isNull():
            return img.scaledToWidth(max_width, Qt.TransformationMode.SmoothTransformation)
    from ..analyze import space_from_manifest
    from ..images import load_image
    arr, _ = load_image(path)
    step = max(1, arr.shape[1] // max_width)
    arr = arr[::step, ::step]
    cs = space_from_manifest(manifest)
    lo, hi = manifest["domain"]["lo"], manifest["domain"]["hi"]
    u = np.clip((cs.shaper_encode(arr) - lo) / (hi - lo), 0, 1)
    return array_to_qimage(np.round(u * 255))


class ImageCard(QFrame):
    """Thumbnail + title + one-line description."""
    clicked = Signal(str)

    def __init__(self, name: str, description: str, parent=None):
        super().__init__(parent)
        self.name = name
        self.setObjectName("card")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 8, 8, 8)
        self.image = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.image.setMinimumSize(240, 135)
        self.image.setStyleSheet("background:#111;")
        self.title = QLabel(f"<b>{name}</b>")
        self.desc = QLabel(description, wordWrap=True)
        self.desc.setStyleSheet("color:#aaa;")
        v.addWidget(self.image)
        v.addWidget(self.title)
        v.addWidget(self.desc)
        self.setToolTip(description)

    def set_image(self, img: Optional[QImage]):
        if img is None or img.isNull():
            self.image.setText("—")
            return
        pm = QPixmap.fromImage(img)
        self.image.setPixmap(pm.scaled(self.image.width(), self.image.height(),
                                       Qt.AspectRatioMode.KeepAspectRatio,
                                       Qt.TransformationMode.SmoothTransformation))

    def mouseDoubleClickEvent(self, e):
        self.clicked.emit(self.name)
        super().mouseDoubleClickEvent(e)
