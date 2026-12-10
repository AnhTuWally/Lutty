"""Interactive ramp plot (pyqtgraph): the box's response along each ramp, the LUT's
prediction, and the error, with a hover readout."""

from __future__ import annotations

from typing import Optional

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from .. import analysis as A
from ..analyze import space_from_manifest
from ..inspect import RampData, band_label

try:
    import pyqtgraph as pg
    HAVE_PG = True
except Exception:                                 # optional dependency
    pg = None
    HAVE_PG = False

COLORS = ("#ff5c5c", "#5cd65c", "#5c9cff")


class RampPlot(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.data: Optional[RampData] = None
        self.manifest: Optional[dict] = None
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.band = QComboBox()
        self.band.currentIndexChanged.connect(self._plot)
        row.addWidget(self.band, 1)
        self.show_pred = QCheckBox("LUT prediction", checked=True)
        self.show_pred.setToolTip("Dashed: what a LUT built from 01_lattice would output "
                                  "(it clamps outside the lattice range)")
        self.show_pred.toggled.connect(self._plot)
        row.addWidget(self.show_pred)
        v.addLayout(row)
        if not HAVE_PG:
            v.addWidget(QLabel("Install pyqtgraph for the interactive plot."))
            return
        pg.setConfigOptions(antialias=True)
        self.glw = pg.GraphicsLayoutWidget()
        self.glw.setBackground("#1b1c1f")
        self.top = self.glw.addPlot(row=0, col=0)
        self.err = self.glw.addPlot(row=1, col=0)
        self.glw.ci.layout.setRowStretchFactor(0, 3)
        self.glw.ci.layout.setRowStretchFactor(1, 1)
        self.err.setXLink(self.top)
        self.top.setLabel("left", "output")
        self.err.setLabel("left", "LUT error", units="codes")
        self.err.setLabel("bottom", "ramp position (shaper coordinate u)")
        for p in (self.top, self.err):
            p.showGrid(x=True, y=True, alpha=0.15)
        self.vline = pg.InfiniteLine(angle=90, pen=pg.mkPen("#888", style=Qt.PenStyle.DotLine))
        self.vline2 = pg.InfiniteLine(angle=90, pen=pg.mkPen("#888", style=Qt.PenStyle.DotLine))
        self.top.addItem(self.vline, ignoreBounds=True)
        self.err.addItem(self.vline2, ignoreBounds=True)
        v.addWidget(self.glw, 1)
        self.readout = QLabel(" ")
        self.readout.setTextFormat(Qt.TextFormat.RichText)
        v.addWidget(self.readout)
        self.glw.scene().sigMouseMoved.connect(self._moved)

    def set_data(self, data: Optional[RampData], manifest: Optional[dict] = None):
        self.data, self.manifest = data, manifest
        cur = self.band.currentIndex()
        self.band.blockSignals(True)
        self.band.clear()
        if data is not None:
            for b in data.bands:
                self.band.addItem(band_label(b), b["index"])
            self.band.setCurrentIndex(cur if 0 <= cur < self.band.count() else 0)
        self.band.blockSignals(False)
        self.show_pred.setEnabled(data is not None and data.predicted is not None)
        self._plot()

    def curves(self) -> dict:
        """Data being shown (for tests): measured, predicted, error (codes)."""
        if self.data is None or self.band.currentIndex() < 0:
            return {}
        k = self.band.currentData()
        meas = self.data.rows[k]
        pred = self.data.predicted.get(k) if self.data.predicted else None
        err = None if pred is None else np.abs(pred - meas).max(axis=1) * A.CODES
        return {"u": self.data.u, "measured": meas, "predicted": pred, "error": err}

    def _plot(self, *_):
        if not HAVE_PG:
            return
        self.top.clear()
        self.err.clear()
        self.top.addItem(self.vline, ignoreBounds=True)
        self.err.addItem(self.vline2, ignoreBounds=True)
        c = self.curves()
        if not c:
            return
        d, u = self.data, c["u"]
        for p in (self.top, self.err):
            region = pg.LinearRegionItem((d.lo, d.hi), movable=False,
                                         brush=pg.mkBrush(255, 255, 255, 12),
                                         pen=pg.mkPen("#555"))
            region.setZValue(-10)
            p.addItem(region)
        self.top.addItem(pg.TextItem("lattice range", color="#888", anchor=(0, 0)))
        self.top.items[-1].setPos(d.lo, 1.05)
        for i in range(3):
            self.top.plot(u, c["measured"][:, i], pen=pg.mkPen(COLORS[i], width=2))
            if c["predicted"] is not None and self.show_pred.isChecked():
                self.top.plot(u, c["predicted"][:, i],
                              pen=pg.mkPen(COLORS[i], width=1, style=Qt.PenStyle.DashLine))
        if c["error"] is not None:
            e = np.nan_to_num(c["error"], nan=0.0)
            self.err.plot(u, e, pen=pg.mkPen("#f0b44c", width=1.5), fillLevel=0,
                          brush=pg.mkBrush(240, 180, 76, 60))
            self.err.addItem(pg.InfiniteLine(1.0, angle=0, pen=pg.mkPen("#5ccf7a", width=1,
                                                                        style=Qt.PenStyle.DashLine)))
        self.top.enableAutoRange()

    def _moved(self, pos):
        c = self.curves()
        if not c or not self.top.sceneBoundingRect().contains(pos) and \
                not self.err.sceneBoundingRect().contains(pos):
            return
        vb = self.top.vb if self.top.sceneBoundingRect().contains(pos) else self.err.vb
        x = vb.mapSceneToView(pos).x()
        u = c["u"]
        k = int(np.clip(np.searchsorted(u, x), 0, len(u) - 1))
        self.vline.setPos(u[k])
        self.vline2.setPos(u[k])
        val = float(space_from_manifest(self.manifest).shaper_decode(np.array(u[k])))
        m = c["measured"][k]
        txt = (f"u {u[k]:.4f} (input {val:.5g})"
               + ("" if self.data.inside[k] else " <span style='color:#f0b44c'>outside "
                  "the lattice range</span>")
               + " · measured " + " ".join(f"<span style='color:{COLORS[i]}'>{m[i]:.5f}</span>"
                                           for i in range(3)))
        if c["predicted"] is not None and self.data.inside[k]:
            p = c["predicted"][k]
            txt += (" · LUT " + " ".join(f"<span style='color:{COLORS[i]}'>{p[i]:.5f}</span>"
                                         for i in range(3))
                    + f" · error {c['error'][k]:.2f} codes")
        self.readout.setText(txt)
