"""④ Analyse: run the analysis on the assigned renders and explain the results."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QBrush, QColor, QDesktopServices, QGuiApplication, QPixmap
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QProgressBar, QPushButton, QScrollArea,
                               QSplitter, QTabWidget, QTextBrowser, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout, QWidget)

from ...analyze import equivalent_command, run
from ...diag import NAMES
from ...images import find_output
from .. import help_text as H
from ..project import Project
from ..widgets import ERR, OK, WARN, CommandPanel
from ..ramp_plot import HAVE_PG, RampPlot
from ..workers import Worker, guarded

# test -> what to show for it: a viewer comparison, or the ramps tab
SHOW = {"output_format": "input_vs_render", "geometry": "input_vs_render",
        "files": "input_vs_render", "determinism": "determinism", "spatial": "spatial",
        "content": "bright", "range": "ramps_tab", "separability": "ramps_tab",
        "lut_accuracy": "ramps_tab"}

STATUS_COLOR = {"PASS": OK, "WARN": WARN, "FAIL": ERR, "INFO": QColor("#4aa3ff"),
                "SKIP": QColor("#888")}
STATUS_TEXT = {"PASS": "✓ PASS", "WARN": "⚠ WARN", "FAIL": "✗ FAIL", "INFO": "ℹ INFO",
               "SKIP": "– not run"}
TITLES = {"output_format": "Output format", "geometry": "Geometry", "files": "Files in slots",
          "determinism": "Determinism", "spatial": "Per-pixel (shuffle)",
          "content": "Frame independence", "range": "Range coverage",
          "separability": "1D or 3D", "lut_accuracy": "LUT size / accuracy"}


def verdict_level(verdict: str) -> str:
    """ok | warn | fail traffic light for a verdict string."""
    if verdict.startswith("LUT-REPRESENTABLE -"):
        return "ok"
    if verdict.startswith(("LUT-REPRESENTABLE (", "PROBABLY")):
        return "warn"
    return "fail"


LEVEL_COLOR = {"ok": OK, "warn": WARN, "fail": ERR}


class AnalysePage(QWidget):
    analysed = Signal(object)          # report dict
    view_requested = Signal(str)       # viewer preset
    back_requested = Signal()
    next_requested = Signal()

    def __init__(self, files_provider: Callable[[], dict], outputs_provider: Callable[[], Path],
                 parent=None):
        super().__init__(parent)
        self.files_provider = files_provider
        self.outputs_provider = outputs_provider
        self.project: Optional[Project] = None
        self.report: Optional[dict] = None
        self.worker: Optional[Worker] = None
        self._build()

    # ------------------------------------------------------------------ UI
    def _build(self):
        v = QVBoxLayout(self)
        head = QHBoxLayout()
        head.addWidget(QLabel("<h2>④ Analyse</h2>"), 1)
        self.run_btn = QPushButton("Run analysis")
        self.run_btn.setObjectName("primary")
        self.run_btn.clicked.connect(self.start)
        head.addWidget(self.run_btn)
        v.addLayout(head)

        self.progress_row = QWidget()
        row = QHBoxLayout(self.progress_row)
        row.setContentsMargins(0, 0, 0, 0)
        self.progress = QProgressBar(maximum=1000, textVisible=False)
        self.message = QLabel()
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(lambda: self.worker and self.worker.cancel())
        row.addWidget(self.progress, 1)
        row.addWidget(self.message)
        row.addWidget(self.cancel)
        v.addWidget(self.progress_row)
        self.progress_row.setVisible(False)

        self.verdict = QLabel(wordWrap=True, textFormat=Qt.TextFormat.RichText)
        self.verdict.setObjectName("verdict")
        v.addWidget(self.verdict)
        self.stale = QLabel(wordWrap=True)
        self.stale.setStyleSheet(f"color:{WARN.name()};")
        v.addWidget(self.stale)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Result", "Test", "Summary"])
        self.tree.setColumnWidth(0, 90)
        self.tree.setColumnWidth(1, 150)
        self.tree.setWordWrap(True)
        self.tree.setUniformRowHeights(False)
        self.tree.currentItemChanged.connect(self._select)
        split.addWidget(self.tree)

        self.tabs = QTabWidget()
        host = QWidget()
        hv = QVBoxLayout(host)
        hv.setContentsMargins(0, 0, 0, 0)
        self.explain = QTextBrowser()
        hv.addWidget(self.explain, 1)
        self.show_btn = QPushButton("Show me")
        self.show_btn.clicked.connect(self._show_me)
        hv.addWidget(self.show_btn, 0, Qt.AlignmentFlag.AlignRight)
        self.tabs.addTab(host, "What it means")
        self.recs = QTextBrowser()
        self.tabs.addTab(self.recs, "Recommended bake")
        self.ramps = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        if HAVE_PG:
            self.ramp_plot = RampPlot()
            self.ramps_tab = self.ramp_plot
        else:
            self.ramp_plot = None
            self.ramps_tab = QScrollArea(widgetResizable=True)
            self.ramps_tab.setWidget(self.ramps)
        self.tabs.addTab(self.ramps_tab, "Ramps")
        self.text = QTextBrowser()
        self.text.setFont(QGuiApplication.font())
        self.tabs.addTab(self.text, "Full report")
        split.addWidget(self.tabs)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        v.addWidget(split, 1)

        v.addWidget(QLabel("<b>Equivalent command</b>"))
        self.command = CommandPanel("The command-line equivalent of this analysis.")
        v.addWidget(self.command)
        row = QHBoxLayout()
        b = QPushButton("←  Back to render")
        b.clicked.connect(self.back_requested)
        row.addWidget(b)
        row.addStretch()
        self.open_dir = QPushButton("Open analysis folder")
        self.open_dir.clicked.connect(lambda: self._open(self.project.analysis_dir))
        self.copy = QPushButton("Copy report")
        self.copy.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.text.toPlainText()))
        self.cube = QPushButton("Show provisional .cube")
        self.cube.setToolTip("A quick 3D LUT built from 01_lattice - for a first look, not the "
                             "final bake")
        self.cube.clicked.connect(self._open_cube)
        for b in (self.open_dir, self.copy, self.cube):
            row.addWidget(b)
        self.next_btn = QPushButton("Next: bake  →")
        self.next_btn.clicked.connect(self.next_requested)
        row.addWidget(self.next_btn)
        v.addLayout(row)

    # ------------------------------------------------------------------ state
    def show_project(self, project: Project):
        self.project = project
        self.report = project.load_report()
        self.refresh()

    def refresh(self):
        if self.project is None or self.worker is not None:
            return
        files = self.files_provider()
        outputs = self.outputs_provider()
        # Only list files the CLI would not find by name in the outputs folder.
        explicit = {k: str(v) for k, v in files.items() if find_output(outputs, k) != v}
        self.command.set_command(equivalent_command(self.project.folder, outputs, explicit))
        self.run_btn.setEnabled(self.project.generated and "01_lattice" in files)
        self.run_btn.setToolTip("" if self.run_btn.isEnabled() else
                                "Needs at least the 01_lattice render (see Render)")
        self._render_report()

    def _render_report(self):
        r = self.report
        self.tree.clear()
        has = r is not None
        for b in (self.open_dir, self.copy):
            b.setEnabled(has)
        self.cube.setEnabled(has and any(self.project.analysis_dir.glob("*.cube")))
        if not has:
            self.verdict.setStyleSheet("")
            self.verdict.setText("<p style='color:#999'>No analysis yet. Render the images "
                                 "(see Render), then press <b>Run analysis</b>.</p>")
            self.stale.setVisible(False)
            for w in (self.explain, self.recs, self.text):
                w.clear()
            self.ramps.setPixmap(QPixmap())
            self.ramps.setText("")
            if self.ramp_plot is not None:
                self.ramp_plot.set_data(None)
            return
        level = verdict_level(r["verdict"])
        col = LEVEL_COLOR[level].name()
        self.verdict.setStyleSheet(f"border:1px solid {col}; border-radius:6px; padding:8px;")
        self.verdict.setText(
            f"<span style='color:{col}; font-size:13pt'><b>{r['verdict']}</b></span><br>"
            f"<span style='color:#aaa'>{len(r['files'])} of {len(NAMES)} renders analysed"
            + (f" · missing: {', '.join(r['missing'])}" if r["missing"] else "")
            + f" · {r.get('created', '')}</span>")
        self._check_stale()
        for t in r["tests"]:
            it = QTreeWidgetItem([STATUS_TEXT.get(t["status"], t["status"]),
                                  TITLES.get(t["name"], t["name"]), t["summary"]])
            it.setForeground(0, QBrush(STATUS_COLOR.get(t["status"], QColor("#ccc"))))
            it.setData(0, Qt.ItemDataRole.UserRole, t)
            it.setToolTip(2, t["summary"])
            for d in t["details"]:
                child = QTreeWidgetItem(["", "", d])
                child.setToolTip(2, d)
                child.setData(0, Qt.ItemDataRole.UserRole, t)
                it.addChild(child)
            self.tree.addTopLevelItem(it)
        self.tree.resizeColumnToContents(0)
        recs = "".join(f"<li>{x}</li>" for x in r["recommendations"])
        self.recs.setHtml(f"<h3>Recommended bake settings</h3><ul>{recs}</ul>"
                          "<p style='color:#999'>The Bake step shows these next to its "
                          "settings.</p>")
        txt = self.project.analysis_dir / "report.txt"
        self.text.setPlainText(txt.read_text(encoding="utf-8") if txt.is_file() else "")
        png = self.project.analysis_dir / "ramps_plot.png"
        pm = QPixmap(str(png)) if png.is_file() else QPixmap()
        self.ramps.setPixmap(pm)
        self.ramps.setText("" if not pm.isNull() else "No ramps plot (06_ramps not rendered).")
        if self.ramp_plot is not None:
            self.ramp_plot.set_data(self._ramp_data(r), self.project.manifest)
        first = next((self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())
                      if self.tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)["status"]
                      in ("FAIL", "WARN")), self.tree.topLevelItem(0))
        if first:
            self.tree.setCurrentItem(first)

    def _check_stale(self):
        """Have the renders changed since this report was written?"""
        rep_file = self.project.analysis_dir / "report.json"
        used = {k: v.get("path") for k, v in self.report.get("files", {}).items()}
        now = {k: str(v) for k, v in self.files_provider().items()}
        reasons = []
        if {k: str(Path(v)) for k, v in used.items() if v} != now:
            reasons.append("the assigned renders differ from the ones analysed")
        try:
            t = rep_file.stat().st_mtime
            newer = [k for k, v in self.files_provider().items() if v.stat().st_mtime > t]
            if newer:
                reasons.append(f"newer render(s): {', '.join(newer)}")
            if (self.project.folder / "manifest.json").stat().st_mtime > t:
                reasons.append("the diagnostic images were regenerated")
        except OSError:
            pass
        self.stale.setVisible(bool(reasons))
        self.stale.setText("⚠ This analysis may be out of date (" + "; ".join(reasons) +
                           "). Run it again." if reasons else "")

    def _select(self, item, _prev=None):
        if item is None:
            return
        t = item.data(0, Qt.ItemDataRole.UserRole)
        status = t["status"]
        expl = (H.SKIPPED if status == "SKIP" else
                H.EXPLAIN.get(t["name"], {}).get(status) or
                H.EXPLAIN.get(t["name"], {}).get("INFO", ""))
        col = STATUS_COLOR.get(status, QColor("#ccc")).name()
        details = "".join(f"<li>{d}</li>" for d in t["details"])
        self.explain.setHtml(
            f"<h3>{TITLES.get(t['name'], t['name'])} - "
            f"<span style='color:{col}'>{STATUS_TEXT.get(status, status)}</span></h3>"
            f"<p><b>{t['summary']}</b></p><p>{expl}</p>"
            + (f"<h4>Details</h4><ul>{details}</ul>" if details else ""))
        self.tabs.setCurrentIndex(0)
        self._selected_test = t
        target = SHOW.get(t["name"])
        self.show_btn.setVisible(target is not None and status != "SKIP")
        self.show_btn.setText("Show the ramps" if target == "ramps_tab" else
                              "Show in viewer  →")

    # ------------------------------------------------------------------ run
    @property
    def running(self) -> bool:
        return self.worker is not None

    def start(self):
        if self.running or self.project is None:
            return
        files = self.files_provider()
        if "01_lattice" not in files:
            return
        self.progress_row.setVisible(True)
        self.run_btn.setEnabled(False)
        self.progress.setValue(0)
        self.worker = Worker(run, self.project.folder, outputs=self.outputs_provider(),
                             files=files)
        s = self.worker.signals
        s.progress.connect(guarded(self, lambda f, m: (self.progress.setValue(int(f * 1000)),
                                         self.message.setText(m))))
        s.finished.connect(guarded(self, self._finished))
        s.failed.connect(guarded(self, lambda msg: self.verdict.setText(
            f"<p style='color:{ERR.name()}'><b>✗ Analysis failed:</b> {msg}</p>")))
        s.cancelled.connect(guarded(self, lambda: self.verdict.setText("Analysis cancelled.")))
        s.done.connect(guarded(self, self._done))
        self.worker.start()

    def _finished(self, rep):
        self.report = self.project.load_report() or rep.to_dict()
        self.analysed.emit(self.report)

    def _done(self):
        self.worker = None
        self.progress_row.setVisible(False)
        self.refresh()

    def _show_me(self):
        target = SHOW.get(self._selected_test["name"])
        if target == "ramps_tab":
            self.tabs.setCurrentWidget(self.ramps_tab)
        elif target:
            self.view_requested.emit(target)

    def _ramp_data(self, r: dict):
        """Measured ramps + LUT prediction for the interactive plot, from the analysed files."""
        import numpy as np
        from ... import inspect as I
        from ...images import load_image
        f = r.get("files", {}).get("06_ramps", {}).get("path")
        if not f or not Path(f).is_file():
            return None
        try:
            img, _ = load_image(Path(f))
            lat = self.project.analysis_dir / "lattice_01.npy"
            lattice = np.load(lat) if lat.is_file() else None
            return I.ramp_data(img, self.project.manifest, lattice, r.get("noise_sigma", 0.0))
        except Exception:
            return None

    # ------------------------------------------------------------------ helpers
    def _open(self, path):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _open_cube(self):
        cubes = sorted(self.project.analysis_dir.glob("*.cube"))
        if cubes:
            self._open(cubes[0].parent)
