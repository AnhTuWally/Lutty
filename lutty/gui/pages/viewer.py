"""Viewer: look at the diagnostic inputs and the renders - exposure, channels, pixel readout,
A/B wipe and difference heatmaps, with one-click comparisons for each analysis test."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

import numpy as np
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel,
                               QPushButton, QSlider, QToolButton, QVBoxLayout, QWidget)

from ... import analysis as A
from ... import inspect as I
from ...diag import NAMES
from ...images import load_image
from ..canvas import ImageCanvas
from ..project import Project
from ..widgets import array_to_qimage

UNSHUFFLED = "03_lattice_unshuffled"
LATTICE_SLOTS = {"01_lattice", "02_lattice_repeat", "03_lattice_shuffled", "04_surround_bright",
                 "05_surround_dark", UNSHUFFLED}

# name -> (A, B, mode, tooltip)
PRESETS = {
    "input_vs_render": ("in:01_lattice", "out:01_lattice", "wipe",
                        "The input lattice (log view) next to the black box's render"),
    "determinism": ("out:01_lattice", "out:02_lattice_repeat", "diff",
                    "Two renders of the same image: any difference is noise or randomness"),
    "spatial": ("out:01_lattice", f"out:{UNSHUFFLED}", "diff",
                "01 against 03 put back in order: differences are spatial effects "
                "(sharpening, blur, bloom...)"),
    "bright": ("out:01_lattice", "out:04_surround_bright", "diff",
               "Lattice colours with a bright surround: differences mean the box adapts to the "
               "frame (auto exposure, local contrast...)"),
    "dark": ("out:01_lattice", "out:05_surround_dark", "diff",
             "Lattice colours with a dark surround"),
    "ramps": ("in:06_ramps", "out:06_ramps", "wipe", "The ramps image: input against render"),
    "lut_ramps": ("out:06_ramps", "lut:06_ramps", "diff",
                  "The black box against the baked LUT on the ramps: what the LUT gets wrong "
                  "between lattice points"),
    "review": ("ref:review", "lut:review", "wipe",
               "Review pair: the black box's render against the baked LUT on your own frame"),
    "review_diff": ("ref:review", "lut:review", "diff",
                    "Review pair: difference between the black box and the baked LUT"),
}
PRESET_LABELS = {"input_vs_render": "Input ↔ render", "determinism": "01 ↔ 02 repeat",
                 "spatial": "01 ↔ 03 un-shuffled", "bright": "01 ↔ 04 bright",
                 "dark": "01 ↔ 05 dark", "ramps": "Ramps in ↔ out",
                 "lut_ramps": "Box ↔ LUT ramps", "review": "Box ↔ LUT review"}
MODES = [("single", "A only"), ("wipe", "A | B wipe"), ("diff", "Difference |A − B|")]
VIEWS = [("auto", "Auto"), ("raw", "Raw values"), ("log", "Log (input space)"),
         ("srgb", "Linear → sRGB")]


def _mono() -> QFont:
    return QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)


class ViewerPage(QWidget):
    back_requested = Signal()

    def __init__(self, files_provider: Callable[[], dict],
                 extras_provider: Optional[Callable[[], dict]] = None, parent=None):
        super().__init__(parent)
        self.files_provider = files_provider
        self.extras_provider = extras_provider      # key -> (label, path): e.g. baked LUT checks
        self.project: Optional[Project] = None
        self._cache: dict[tuple, np.ndarray] = {}
        self._pmaps: dict[str, np.ndarray] = {}
        self.arr_a = self.arr_b = None
        self.diff = None
        self.diff_mask = None
        self._timer = QTimer(self, singleShot=True, interval=25)
        self._timer.timeout.connect(self._redraw)
        self._build()

    # ------------------------------------------------------------------ UI
    def _build(self):
        v = QVBoxLayout(self)
        head = QHBoxLayout()
        head.addWidget(QLabel("<h2>Viewer</h2>"))
        head.addSpacing(16)
        head.addWidget(QLabel("Compare:"))
        self.preset_buttons = {}
        for key, label in PRESET_LABELS.items():
            b = QPushButton(label)
            b.setToolTip(PRESETS[key][3])
            b.clicked.connect(lambda _=False, k=key: self.show_preset(k))
            head.addWidget(b)
            self.preset_buttons[key] = b
        head.addStretch()
        v.addLayout(head)

        row = QHBoxLayout()
        row.addWidget(QLabel("A:"))
        self.a_combo = QComboBox(minimumContentsLength=22)
        row.addWidget(self.a_combo)
        swap = QToolButton(text="⇄")
        swap.setToolTip("Swap A and B")
        swap.clicked.connect(self.swap)
        row.addWidget(swap)
        row.addWidget(QLabel("B:"))
        self.b_combo = QComboBox(minimumContentsLength=22)
        row.addWidget(self.b_combo)
        row.addSpacing(12)
        self.mode = QComboBox()
        for k, t in MODES:
            self.mode.addItem(t, k)
        row.addWidget(self.mode)
        row.addWidget(QLabel("Heat full scale:"))
        self.heat = QDoubleSpinBox(minimum=0.5, maximum=1023, value=8, decimals=1, suffix=" codes")
        self.heat.setToolTip("Difference shown white at this many 10-bit codes (black = identical)")
        row.addWidget(self.heat)
        self.legend = QLabel()
        self.legend.setToolTip("Heat colours: black = identical → white = full scale or more")
        row.addWidget(self.legend)
        row.addStretch()
        v.addLayout(row)

        row = QHBoxLayout()
        row.addWidget(QLabel("View:"))
        self.view = QComboBox()
        for k, t in VIEWS:
            self.view.addItem(t, k)
        self.view.setToolTip("Auto: diagnostic inputs in the input space's log view, renders as "
                             "their raw (display) values")
        row.addWidget(self.view)
        row.addWidget(QLabel("Exposure:"))
        self.exposure = QSlider(Qt.Orientation.Horizontal, minimum=-100, maximum=100, value=0)
        self.exposure.setFixedWidth(160)
        row.addWidget(self.exposure)
        self.exposure_label = QLabel("+0.0 st")
        self.exposure_label.setFixedWidth(56)
        row.addWidget(self.exposure_label)
        row.addWidget(QLabel("Gamma:"))
        self.gamma = QDoubleSpinBox(minimum=0.2, maximum=5, value=1.0, singleStep=0.1)
        row.addWidget(self.gamma)
        reset = QToolButton(text="Reset")
        reset.clicked.connect(lambda: (self.exposure.setValue(0), self.gamma.setValue(1.0)))
        row.addWidget(reset)
        row.addSpacing(12)
        self.channels = QButtonGroup(self)
        for i, (k, t) in enumerate([("rgb", "RGB"), ("r", "R"), ("g", "G"), ("b", "B"),
                                    ("luma", "Luma")]):
            b = QToolButton(text=t, checkable=True)
            b.setProperty("key", k)
            b.setChecked(i == 0)
            self.channels.addButton(b, i)
            row.addWidget(b)
        row.addStretch()
        fit = QPushButton("Fit")
        fit.setToolTip("Fit to window (F, or double-click)")
        one = QPushButton("100%")
        one.setToolTip("Actual pixels (1). Wheel zooms, drag pans.")
        row.addWidget(fit)
        row.addWidget(one)
        v.addLayout(row)

        self.canvas = ImageCanvas()
        fit.clicked.connect(self.canvas.fit)
        one.clicked.connect(lambda: self.canvas.actual_size())
        self.canvas.hovered.connect(self._hover)
        v.addWidget(self.canvas, 1)

        self.stats = QLabel()
        self.stats.setWordWrap(True)
        v.addWidget(self.stats)
        self.readout = QLabel(" ")
        self.readout.setFont(_mono())
        self.readout.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.readout.setMinimumHeight(3 * self.readout.fontMetrics().height() + 4)
        self.readout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        v.addWidget(self.readout)

        for w in (self.a_combo, self.b_combo, self.mode):
            w.currentIndexChanged.connect(self._reload)
        for w in (self.view, ):
            w.currentIndexChanged.connect(self._timer.start)
        self.heat.valueChanged.connect(self._timer.start)
        self.gamma.valueChanged.connect(self._timer.start)
        self.exposure.valueChanged.connect(self._exposure_changed)
        self.channels.idClicked.connect(lambda _: self._timer.start())
        self._make_legend()

    def _make_legend(self):
        from PySide6.QtGui import QPixmap
        ramp = np.linspace(0, 1, 120, dtype=np.float32)[None, :].repeat(12, 0) / A.CODES
        img = array_to_qimage(I.heatmap(ramp, 1.0))
        self.legend.setPixmap(QPixmap.fromImage(img))

    # ------------------------------------------------------------------ sources
    def show_project(self, project: Project):
        self.project = project
        self._cache.clear()
        self._pmaps.clear()
        self.refresh()

    def sources(self) -> dict[str, tuple[str, Optional[Path]]]:
        """key -> (label, path). Only what exists."""
        out = {}
        if self.project is None or not self.project.generated:
            return out
        files = self.files_provider()
        for n in NAMES:
            p = self.project.folder / f"{n}.exr"
            if p.is_file():
                out[f"in:{n}"] = (f"Input  {n}", p)
        for n in NAMES:
            if n in files:
                out[f"out:{n}"] = (f"Render {n}", files[n])
                if n == "03_lattice_shuffled":
                    out[f"out:{UNSHUFFLED}"] = ("Render 03 un-shuffled", files[n])
        if self.extras_provider is not None:
            out.update(self.extras_provider())
        return out

    def refresh(self):
        src = self.sources()
        for combo in (self.a_combo, self.b_combo):
            cur = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            for k, (label, _) in src.items():
                combo.addItem(label, k)
            i = combo.findData(cur)
            combo.setCurrentIndex(i if i >= 0 else -1)
            combo.blockSignals(False)
        if self.a_combo.currentIndex() < 0 and src:
            first = "out:01_lattice" if "out:01_lattice" in src else next(iter(src))
            self.a_combo.setCurrentIndex(self.a_combo.findData(first))
            self.b_combo.setCurrentIndex(self.b_combo.findData(
                "in:01_lattice" if first.startswith("out") else first))
        for k, b in self.preset_buttons.items():
            a, bb, _, _ = PRESETS[k]
            b.setEnabled(a in src and bb in src)
        self._reload()

    def show_preset(self, key: str):
        a, b, mode, _ = PRESETS[key]
        for combo, k in ((self.a_combo, a), (self.b_combo, b)):
            combo.blockSignals(True)
            combo.setCurrentIndex(combo.findData(k))
            combo.blockSignals(False)
        self.mode.blockSignals(True)
        self.mode.setCurrentIndex(self.mode.findData(mode))
        self.mode.blockSignals(False)
        self._reload()
        self.zoom_to_content(key)

    def zoom_to_content(self, preset: str):
        """Lattice comparisons: zoom to the lattice; others: fit the frame."""
        m = self.project.manifest if self.project else None
        if m is None or self.canvas.a is None:
            return
        if preset in ("determinism", "spatial", "bright", "dark"):
            lay, g = I.layout(m), m["lattice"]["guard_band_px"]
            self.canvas.fit_rect(lay.x0 - g, lay.y0 - g, lay.width + 2 * g, lay.height + 2 * g)
        elif preset in ("ramps", "lut_ramps") and m.get("ramps"):
            r = m["ramps"]
            y0 = min(b["y"] for b in r["bands"])
            y1 = max(b["y"] + b["height"] for b in r["bands"])
            pad = 24
            self.canvas.fit_rect(r["x0"] - pad, y0 - pad, r["samples"] + 2 * pad, y1 - y0 + 2 * pad)
        else:
            self.canvas.fit()

    def swap(self):
        a, b = self.a_combo.currentIndex(), self.b_combo.currentIndex()
        for combo, i in ((self.a_combo, b), (self.b_combo, a)):
            combo.blockSignals(True)
            combo.setCurrentIndex(i)
            combo.blockSignals(False)
        self._reload()

    def _slot(self, key: Optional[str]) -> Optional[str]:
        return key.split(":", 1)[1] if key else None

    def _load(self, key: Optional[str]) -> Optional[np.ndarray]:
        src = self.sources()
        if key not in src:
            return None
        path = src[key][1]
        try:
            st = path.stat()
        except OSError:
            return None
        ck = (key, str(path), st.st_mtime_ns, st.st_size)
        if ck not in self._cache:
            if len(self._cache) > 8:
                self._cache.pop(next(iter(self._cache)))
            img, _ = load_image(path)
            if self._slot(key) == UNSHUFFLED:
                m = self.project.manifest
                perm = np.load(self.project.folder / m["shuffle"]["file"])
                img = I.unshuffle(img, m, perm)
            self._cache[ck] = img
        return self._cache[ck]

    def _pmap(self, slot: str) -> np.ndarray:
        if slot not in self._pmaps:
            m = self.project.manifest
            perm = (np.load(self.project.folder / m["shuffle"]["file"])
                    if slot == "03_lattice_shuffled" else None)
            self._pmaps[slot] = I.pixel_map(m, perm)
        return self._pmaps[slot]

    # ------------------------------------------------------------------ display
    def _reload(self, *_):
        self.stats.setText("")
        try:
            self.arr_a = self._load(self.a_combo.currentData())
            self.arr_b = self._load(self.b_combo.currentData())
        except Exception as e:                     # unreadable file: show why, keep going
            self.arr_a = self.arr_b = None
            self.stats.setText(f"<span style='color:#ff6b6b'>Cannot read image: {e}</span>")
        self.diff = self.diff_mask = None
        if self.current_mode() == "diff" and self.arr_a is not None and self.arr_b is not None:
            try:
                self.diff = I.abs_diff(self.arr_a, self.arr_b)
            except ValueError as e:
                self.stats.setText(f"<span style='color:#ff6b6b'>{e}</span>")
            else:
                sa, sb = self._slot(self.a_combo.currentData()), self._slot(self.b_combo.currentData())
                if (sa in LATTICE_SLOTS and sb in LATTICE_SLOTS and
                        "03_lattice_shuffled" not in (sa, sb)):
                    self.diff_mask = self._pmap("01_lattice") >= 0
                self._diff_stats()
        self._redraw()

    def current_mode(self) -> str:
        return self.mode.currentData() or "single"

    def _view_for(self, key: Optional[str]) -> str:
        v = self.view.currentData() or "auto"
        if v != "auto":
            return v
        return "log" if key and key.startswith("in:") else "raw"

    def _channel(self) -> str:
        return self.channels.checkedButton().property("key")

    def _display(self, arr, key):
        return array_to_qimage(I.to_display(arr, self._view_for(key), self.exposure.value() / 10,
                                            self.gamma.value(), self._channel(),
                                            self.project.manifest))

    def _redraw(self):
        mode = self.current_mode()
        self.heat.setEnabled(mode == "diff")
        self.legend.setVisible(mode == "diff")
        ka, kb = self.a_combo.currentData(), self.b_combo.currentData()
        if self.arr_a is None:
            self.canvas.set_images(None)
            return
        if mode == "diff" and self.diff is not None:
            heat = I.heatmap(self.diff, self.heat.value())
            if self.diff_mask is not None:
                dim = (I.to_display(self.arr_a, self._view_for(ka)) // 4)
                heat = np.where(self.diff_mask[..., None], heat, dim)
            self.canvas.set_images(array_to_qimage(heat))
            return
        qa = self._display(self.arr_a, ka)
        qb = self._display(self.arr_b, kb) if mode == "wipe" and self.arr_b is not None else None
        self.canvas.set_images(qa, qb, wipe=qb is not None,
                               labels=(self.a_combo.currentText().strip(),
                                       self.b_combo.currentText().strip()))

    def _diff_stats(self):
        d = self.diff if self.diff_mask is None else self.diff[self.diff_mask]
        c = d * A.CODES
        where = "lattice pixels" if self.diff_mask is not None else "all pixels"
        self.stats.setText(
            f"<b>|A − B|</b> over {where}: max {c.max():.2f}, p99 {np.percentile(c, 99):.2f}, "
            f"rms {np.sqrt((c ** 2).mean()):.2f} codes · {(c > 1).mean() * 100:.2f}% of "
            f"pixels differ by more than 1 code"
            + ("" if self.diff_mask is None else " · <span style='color:#888'>the surround "
               "is dimmed: it differs by design</span>"))

    def _exposure_changed(self, v):
        self.exposure_label.setText(f"{v / 10:+.1f} st")
        self._timer.start()

    # ------------------------------------------------------------------ readout
    def _hover(self, x: int, y: int):
        if x < 0 or self.arr_a is None or self.project is None:
            self.readout.setText(" ")
            return
        ka, kb = self.a_combo.currentData(), self.b_combo.currentData()
        mode = self.current_mode()
        # in wipe mode the pixel belongs to whichever side of the line it is on
        show_b_first = (mode == "wipe" and self.arr_b is not None and
                        x >= self.canvas.wipe * self.arr_a.shape[1])
        slot = self._slot(kb if show_b_first else ka)
        if slot not in NAMES and slot != UNSHUFFLED:           # not a diagnostic image
            info = I.PixelInfo("other", "")
        else:
            info = I.describe_pixel(self.project.manifest,
                                    "01_lattice" if slot == UNSHUFFLED else slot, x, y,
                                    self._pmap("01_lattice" if slot == UNSHUFFLED else slot)
                                    if slot in LATTICE_SLOTS else None)

        def val(arr):
            if arr is None or y >= arr.shape[0] or x >= arr.shape[1]:
                return "-"
            return "  ".join(f"{c:+.6f}" for c in arr[y, x])
        lines = [f"x {x:5d}  y {y:5d}   {info.text}",
                 f"A  {val(self.arr_a)}   {self.a_combo.currentText().strip()}"]
        if mode != "single" and self.arr_b is not None:
            lines.append(f"B  {val(self.arr_b)}   {self.b_combo.currentText().strip()}")
            if self.diff is not None:
                lines[-1] += f"    |A−B| {self.diff[y, x] * A.CODES:.2f} codes"
        self.readout.setText("\n".join(lines))
