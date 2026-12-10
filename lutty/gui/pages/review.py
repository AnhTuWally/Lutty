"""⑥ Review: compare the baked LUT with the black box on the user's own before/after frames,
and export a self-contained HTML report to send to others."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDoubleSpinBox, QFileDialog,
                               QHBoxLayout, QHeaderView, QLabel, QProgressBar, QPushButton,
                               QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ... import bake as B
from ... import review as R
from ... import shell
from ...errors import LuttyError
from ...images import READ_EXTENSIONS
from ...lut import Lut, load as load_lut
from ..project import Project
from ..widgets import ERR, OK, WARN, CommandPanel
from ..workers import Worker, guarded

LEVEL = {"ok": ("✓ match", OK), "warn": ("⚠ small", WARN), "fail": ("✗ visible", ERR)}
COLS = ["Name", "Before (input)", "After (black box)", "Result", "max", "p99", "> 1 code",
        "> 4 codes"]
IMAGE_FILTER = "Images (" + " ".join(f"*{e}" for e in READ_EXTENSIONS) + ")"


def _dropped(e) -> list[Path]:
    md = e.mimeData()
    return [Path(u.toLocalFile()) for u in md.urls() if u.isLocalFile()] if md.hasUrls() else []


class ReviewPage(QWidget):
    reviewed = Signal(object)            # result dict
    view_requested = Signal(str)         # viewer preset
    back_requested = Signal()

    def __init__(self, bake_dir: Callable[[], Path], parent=None):
        super().__init__(parent)
        self.bake_dir = bake_dir
        self.project: Optional[Project] = None
        self.pairs: list[R.Pair] = []
        self.result: Optional[dict] = None
        self.worker: Optional[Worker] = None
        self._lut_cache: tuple[str, float, Lut] | None = None
        self.setAcceptDrops(True)
        self._build()

    # ------------------------------------------------------------------ UI
    def _build(self):
        v = QVBoxLayout(self)
        head = QHBoxLayout()
        head.addWidget(QLabel("<h2>⑥ Review</h2>"), 1)
        self.run_btn = QPushButton("Run review")
        self.run_btn.setObjectName("primary")
        self.run_btn.clicked.connect(self.start)
        head.addWidget(self.run_btn)
        v.addLayout(head)
        intro = QLabel("Check the LUT on real shots. Add <b>before / after</b> pairs: the before "
                       "frame in the input space (e.g. an ACEScg EXR) and the black box's render "
                       "of it. Lutty applies the LUT to each before frame and shows how far it is "
                       "from the box. Drop files or two folders here; frames pair up by name "
                       "(<i>shot010.0001.exr</i> ↔ <i>shot010_box.0001.png</i>).", wordWrap=True)
        intro.setStyleSheet("color:#aaa;")
        v.addWidget(intro)

        row = QHBoxLayout()
        row.addWidget(QLabel("LUT:"))
        self.lut_combo = QComboBox(minimumContentsLength=40)
        self.lut_combo.setToolTip("A bake of this project, or any .cube (lutty's own .cube files "
                                  "know their shaper; others are applied to the values as they are)")
        row.addWidget(self.lut_combo, 1)
        b = QPushButton("Other .cube…")
        b.clicked.connect(self._browse_lut)
        row.addWidget(b)
        row.addSpacing(12)
        row.addWidget(QLabel("Heatmap full scale:"))
        self.heat = QDoubleSpinBox(minimum=0.5, maximum=1023, value=R.DEFAULT_HEAT, decimals=1,
                                   suffix=" codes")
        self.heat.setToolTip("Difference shown white in the heatmaps")
        row.addWidget(self.heat)
        v.addLayout(row)

        split = QSplitter(Qt.Orientation.Vertical)
        top = QWidget()
        tv = QVBoxLayout(top)
        tv.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        for c in (1, 2):
            hh.setSectionResizeMode(c, QHeaderView.ResizeMode.Stretch)
        self.table.currentCellChanged.connect(lambda *_: self._show_selected())
        tv.addWidget(self.table, 1)
        row = QHBoxLayout()
        for text, fn, tip in (("Add pair…", self.add_pair_dialog, "Pick a before frame, then "
                               "the box's render of it"),
                              ("Add folders…", self.add_folders_dialog, "A folder of before "
                               "frames and a folder of renders, matched by name"),
                              ("⇄ Swap", self.swap_selected, "Before and after are the wrong "
                               "way round"),
                              ("Remove", self.remove_selected, ""),
                              ("Clear", self.clear_pairs, "")):
            btn = QPushButton(text)
            btn.setToolTip(tip)
            btn.clicked.connect(fn)
            row.addWidget(btn)
        row.addStretch()
        self.note = QLabel()
        self.note.setStyleSheet(f"color:{WARN.name()};")
        row.addWidget(self.note)
        tv.addLayout(row)
        split.addWidget(top)

        bottom = QWidget()
        bv = QVBoxLayout(bottom)
        bv.setContentsMargins(0, 0, 0, 0)
        self.progress_row = QWidget()
        pr = QHBoxLayout(self.progress_row)
        pr.setContentsMargins(0, 0, 0, 0)
        self.progress = QProgressBar(maximum=1000, textVisible=False)
        self.message = QLabel()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(lambda: self.worker and self.worker.cancel())
        pr.addWidget(self.progress, 1)
        pr.addWidget(self.message)
        pr.addWidget(cancel)
        bv.addWidget(self.progress_row)
        self.progress_row.setVisible(False)
        self.summary = QLabel(wordWrap=True, textFormat=Qt.TextFormat.RichText)
        self.summary.setObjectName("verdict")
        bv.addWidget(self.summary)
        self.thumbs = {}
        trow = QHBoxLayout()
        for k, label in (("before", "Before (input)"), ("after", "After (black box)"),
                         ("lut", "Baked LUT"), ("diff", "|box − LUT|")):
            col = QVBoxLayout()
            img = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
            img.setMinimumSize(200, 112)
            img.setStyleSheet("background:#111; border-radius:4px;")
            col.addWidget(img, 1)
            col.addWidget(QLabel(label, alignment=Qt.AlignmentFlag.AlignCenter))
            trow.addLayout(col)
            self.thumbs[k] = img
        bv.addLayout(trow, 1)
        self.pair_stats = QLabel(wordWrap=True, textFormat=Qt.TextFormat.RichText)
        bv.addWidget(self.pair_stats)
        row = QHBoxLayout()
        row.addStretch()
        self.view_btn = QPushButton("Box ↔ LUT wipe in viewer  →")
        self.view_btn.clicked.connect(lambda: self.view_requested.emit("review"))
        self.diff_btn = QPushButton("Difference in viewer  →")
        self.diff_btn.clicked.connect(lambda: self.view_requested.emit("review_diff"))
        row.addWidget(self.view_btn)
        row.addWidget(self.diff_btn)
        bv.addLayout(row)
        split.addWidget(bottom)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        v.addWidget(split, 1)

        v.addWidget(QLabel("<b>Equivalent command</b>"))
        self.command = CommandPanel("The command-line equivalent of this review.")
        v.addWidget(self.command)
        row = QHBoxLayout()
        b = QPushButton("←  Back to bake")
        b.clicked.connect(self.back_requested)
        row.addWidget(b)
        row.addStretch()
        self.open_dir = QPushButton("Open review folder")
        self.open_dir.clicked.connect(lambda: self._open(self.out_dir()))
        self.open_report = QPushButton("Open report")
        self.open_report.setToolTip("The HTML report (all images inside: send it as it is)")
        self.open_report.clicked.connect(lambda: self._open(self.report_path()))
        self.export = QPushButton("Export report…")
        self.export.setToolTip("Save the HTML report somewhere else, e.g. to send it")
        self.export.clicked.connect(self.export_dialog)
        for b in (self.open_dir, self.open_report, self.export):
            row.addWidget(b)
        v.addLayout(row)

        self.lut_combo.currentIndexChanged.connect(self._lut_changed)
        self.heat.valueChanged.connect(lambda _: self._changed())

    # ------------------------------------------------------------------ dialogs (overridable)
    def ask_open_file(self, title: str, start: str, filt: str = IMAGE_FILTER) -> Optional[str]:
        f, _ = QFileDialog.getOpenFileName(self, title, start, filt)
        return f or None

    def ask_folder(self, title: str, start: str) -> Optional[str]:
        return QFileDialog.getExistingDirectory(self, title, start) or None

    def ask_save_file(self, title: str, start: str) -> Optional[str]:
        f, _ = QFileDialog.getSaveFileName(self, title, start, "HTML (*.html)")
        return f or None

    def _start_dir(self) -> str:
        if self.pairs:
            return str(self.pairs[-1].before.parent)
        return str(self.project.folder) if self.project else ""

    # ------------------------------------------------------------------ project
    def show_project(self, project: Project):
        self.project = project
        self._lut_cache = None
        st = project.state.get("review", {})
        self.pairs = [R.Pair.from_dict(d) for d in st.get("pairs", [])]
        self.heat.blockSignals(True)
        self.heat.setValue(st.get("heat", R.DEFAULT_HEAT))
        self.heat.blockSignals(False)
        self._fill_luts(st.get("lut"))
        last = st.get("last")
        self.result = R.load(project._abs(last)) if last else None
        self.refresh()

    def refresh(self):
        if self.project is None:
            return
        cur = self.lut_combo.currentData()
        self._fill_luts(cur)
        self._fill_table()
        self._update()

    def _save_state(self):
        if self.project is None:
            return
        st = self.project.state.setdefault("review", {})
        st["pairs"] = [p.to_dict() for p in self.pairs]
        st["lut"] = self.lut_combo.currentData()
        st["heat"] = self.heat.value()
        self.project.save_state()

    # ------------------------------------------------------------------ LUTs
    def _fill_luts(self, want: Optional[str] = None):
        items = []
        d = self.bake_dir()
        if d.is_dir():
            for js in sorted(d.glob("*_bake.json"), key=lambda p: p.stat().st_mtime, reverse=True):
                r = B.load_result(js)
                cube = next((f for f in (r or {}).get("files", []) if f.endswith(".cube")), None)
                if cube and Path(cube).is_file():
                    lut = r["lut"]
                    kind = f"{lut['size']}³" if lut["kind"] == "3d" else f"1D {lut['size']}"
                    tag = {"ok": "✓", "warn": "⚠", "fail": "✗"}.get(r.get("level"), "")
                    items.append((f"{Path(cube).name}   ({kind} {tag})", cube))
        if want and want not in [c for _, c in items] and Path(want).is_file():
            items.append((f"{Path(want).name}   ({Path(want).parent})", want))
        self.lut_combo.blockSignals(True)
        self.lut_combo.clear()
        for label, path in items:
            self.lut_combo.addItem(label, path)
        i = self.lut_combo.findData(want) if want else -1
        self.lut_combo.setCurrentIndex(i if i >= 0 else (0 if items else -1))
        self.lut_combo.blockSignals(False)

    def _browse_lut(self):
        f = self.ask_open_file("LUT to review", str(self.bake_dir()), "LUT (*.cube)")
        if f:
            self._fill_luts(f)
            self._lut_changed()

    def _lut_changed(self, *_):
        self._changed()

    def lut_path(self) -> Optional[Path]:
        p = self.lut_combo.currentData()
        return Path(p) if p else None

    def current_lut(self) -> Optional[Lut]:
        p = self.lut_path()
        if p is None or not p.is_file():
            return None
        key = (str(p), p.stat().st_mtime)
        if self._lut_cache is None or self._lut_cache[:2] != key:
            self._lut_cache = (*key, load_lut(p))
        return self._lut_cache[2]

    def out_dir(self) -> Path:
        p = self.lut_path()
        base = self.project.folder / "review" if self.project else Path("review")
        return base / (p.stem if p else "lut")

    def report_path(self) -> Path:
        return self.out_dir() / "review.html"

    # ------------------------------------------------------------------ pairs
    def add_pairs(self, pairs: list[R.Pair]):
        have = {(str(p.before), str(p.after)) for p in self.pairs}
        new = [p for p in pairs if (str(p.before), str(p.after)) not in have]
        self.pairs += new
        guessed = [p.name for p in new if p.guessed]
        self.note.setText(f"Guessed which file is 'before' for {', '.join(guessed)} - use ⇄ Swap "
                          "if wrong." if guessed else "")
        self._changed()
        if new:
            self.table.selectRow(len(self.pairs) - 1)

    def add_pair_dialog(self):
        b = self.ask_open_file("Before frame (input space, e.g. ACEScg EXR)", self._start_dir())
        if not b:
            return
        a = self.ask_open_file("After: the black box's render of it", str(Path(b).parent))
        if a:
            self.add_pairs([R.Pair(b, a)])

    def add_folders_dialog(self):
        b = self.ask_folder("Folder of before frames (input space)", self._start_dir())
        if not b:
            return
        a = self.ask_folder("Folder of the black box's renders", str(Path(b).parent))
        if a:
            self.add_folders(Path(b), Path(a))

    def add_folders(self, before: Path, after: Path):
        try:
            pairs, lone_b, lone_a = R.pair_folders(before, after)
        except LuttyError as e:
            self.note.setText(str(e))
            return
        self.add_pairs(pairs)
        lone = len(lone_b) + len(lone_a)
        if not pairs:
            self.note.setText("No frames with matching names in those folders.")
        elif lone:
            self.note.setText(f"{len(pairs)} pair(s) added; {lone} file(s) had no partner.")

    def swap_selected(self):
        i = self.table.currentRow()
        if 0 <= i < len(self.pairs):
            p = self.pairs[i]
            self.pairs[i] = R.Pair(p.after, p.before, p.name)
            self.note.setText("")
            self._changed()
            self.table.selectRow(i)

    def remove_selected(self):
        i = self.table.currentRow()
        if 0 <= i < len(self.pairs):
            del self.pairs[i]
            self._changed()

    def clear_pairs(self):
        self.pairs = []
        self.note.setText("")
        self._changed()

    def dragEnterEvent(self, e):
        if _dropped(e):
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.drop_paths(_dropped(e))
        e.acceptProposedAction()

    def drop_paths(self, paths: list[Path]):
        dirs = [p for p in paths if p.is_dir()]
        if len(dirs) == 2:
            first, second = dirs
            if R._side(second) > R._side(first):        # 'before'/'plate' folder named so
                first, second = second, first
            self.add_folders(first, second)
            return
        pairs, left = R.pair_files([p for p in paths if p.is_file()])
        self.add_pairs(pairs)
        if left:
            self.note.setText(f"No partner found for: {', '.join(p.name for p in left)}")

    # ------------------------------------------------------------------ state display
    def _row_result(self, p: R.Pair) -> Optional[dict]:
        if not self.result:
            return None
        return next((r for r in self.result["pairs"]
                     if r["before"] == str(p.before) and r["after"] == str(p.after)), None)

    def _changed(self):
        self._save_state()
        self._fill_table()
        self._update()

    def _fill_table(self):
        sel = self.table.currentRow()
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.pairs))
        for i, p in enumerate(self.pairs):
            r = self._row_result(p)
            cells = [p.name, p.before.name, p.after.name, "", "", "", "", ""]
            color = None
            if r and "error" in r:
                cells[3], color = "✗ error", ERR
            elif r:
                s = r["stats"]
                cells[3], color = LEVEL[r["level"]]
                cells[4:] = [f"{s['max_codes']:.1f}", f"{s['p99_codes']:.2f}",
                             f"{s['over_1_code'] * 100:.2f}%", f"{s['over_4_codes'] * 100:.2f}%"]
            for c, text in enumerate(cells):
                it = QTableWidgetItem(text)
                if c in (1, 2):
                    it.setToolTip(str(p.before if c == 1 else p.after))
                if c == 3 and r and "error" in r:
                    it.setToolTip(r["error"])
                if c >= 4:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if c == 3 and color is not None:
                    it.setForeground(color)
                self.table.setItem(i, c, it)
        self.table.blockSignals(False)
        self.table.resizeColumnToContents(0)
        if self.pairs:
            self.table.selectRow(min(max(sel, 0), len(self.pairs) - 1))
        self._show_selected()

    def _update(self):
        lut_ok = self.lut_path() is not None
        missing = [p.name for p in self.pairs if not (p.before.is_file() and p.after.is_file())]
        ok = lut_ok and bool(self.pairs) and not missing and self.worker is None
        self.run_btn.setEnabled(ok)
        self.run_btn.setToolTip("" if ok else
                                "Bake a LUT first (⑤ Bake) or pick a .cube" if not lut_ok else
                                "Add before/after pairs" if not self.pairs else
                                f"Files not found for: {', '.join(missing)}" if missing else "")
        has = self.result is not None
        self.open_dir.setEnabled(has)
        self.open_report.setEnabled(has and self.report_path().is_file())
        self.export.setEnabled(has)
        self._summary()
        lut = self.lut_path()
        a = ["lutty-review", str(lut) if lut else "<lut.cube>"]
        for p in self.pairs:
            a += ["--pair", str(p.before), str(p.after)]
        a += ["--out", str(self.out_dir())]
        if self.heat.value() != R.DEFAULT_HEAT:
            a += ["--heat", f"{self.heat.value():g}"]
        self.command.set_command(shell.join(a))

    def _summary(self):
        r = self.result
        if r is None:
            self.summary.setStyleSheet("")
            self.summary.setText("<span style='color:#999'>No review yet: add pairs and press "
                                 "<b>Run review</b>.</span>" if self.lut_path() else
                                 f"<span style='color:{WARN.name()}'>No LUT yet: bake one in "
                                 "⑤ Bake first (or pick any .cube).</span>")
            return
        c = LEVEL.get(r["level"], ("", ERR))[1].name()
        stale = (r["lut"].get("path") != (str(self.lut_path()) if self.lut_path() else None) or
                 any(self._row_result(p) is None for p in self.pairs))
        self.summary.setStyleSheet(f"border:1px solid {c}; border-radius:6px; padding:8px;")
        self.summary.setText(
            f"<span style='color:{c}'><b>{html.escape(r['summary'])}</b></span><br>"
            f"<span style='color:#aaa'>LUT {html.escape(Path(r['lut']['path'] or '').name)} · "
            f"{r['created']}</span>"
            + (f"<br><span style='color:{WARN.name()}'>⚠ The LUT or the pairs changed since: "
               "run the review again.</span>" if stale else ""))

    def selected_result(self) -> Optional[dict]:
        i = self.table.currentRow()
        if 0 <= i < len(self.pairs):
            return self._row_result(self.pairs[i])
        return None

    def _show_selected(self):
        r = self.selected_result()
        has = r is not None and "files" in r
        for k, lab in self.thumbs.items():
            f = r["files"].get(f"thumb_{k}") if has else None
            pm = QPixmap(f) if f and Path(f).is_file() else QPixmap()
            lab.setPixmap(pm.scaled(lab.width(), lab.height(), Qt.AspectRatioMode.KeepAspectRatio,
                                    Qt.TransformationMode.SmoothTransformation)
                          if not pm.isNull() else pm)
        self.view_btn.setEnabled(has)
        self.diff_btn.setEnabled(has)
        if r is None:
            self.pair_stats.setText("")
        elif "error" in r:
            self.pair_stats.setText(f"<span style='color:{ERR.name()}'>✗ {html.escape(r['error'])}"
                                    "</span>")
        else:
            s = r["stats"]
            c = LEVEL[r["level"]][1].name()
            self.pair_stats.setText(
                f"<b style='color:{c}'>{html.escape(r['name'])}</b>: LUT vs box max "
                f"{s['max_codes']:.2f}, p99 {s['p99_codes']:.2f}, rms {s['rms_codes']:.2f} codes "
                f"· {s['over_1_code'] * 100:.2f}% of pixels &gt; 1 code, "
                f"{s['over_4_codes'] * 100:.2f}% &gt; 4 · worst at x {s['worst_xy'][0]}, "
                f"y {s['worst_xy'][1]}" + (f" · {html.escape(s['note'])}" if s.get("note") else ""))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._show_selected()

    # ------------------------------------------------------------------ run
    @property
    def running(self) -> bool:
        return self.worker is not None

    def level(self) -> Optional[str]:
        return self.result.get("level") if self.result else None

    def start(self):
        if self.running or not self.run_btn.isEnabled():
            return
        try:
            lut = self.current_lut()
        except LuttyError as e:
            self.summary.setText(f"<span style='color:{ERR.name()}'>✗ {html.escape(str(e))}</span>")
            return
        self.progress_row.setVisible(True)
        self.run_btn.setEnabled(False)
        self._error = None
        out, heat, lut_path = self.out_dir(), self.heat.value(), self.lut_path()
        pairs = [R.Pair(p.before, p.after, p.name) for p in self.pairs]

        def job(progress=None):                     # runs off the UI thread: no widgets here
            res = R.run(lut, pairs, out, heat, lut_path, progress=progress)
            R.write_html(res, out / "review.html", f"Lutty review - {lut_path.stem}")
            return res
        self.worker = Worker(job)
        s = self.worker.signals
        s.progress.connect(guarded(self, lambda f, m: (self.progress.setValue(int(f * 1000)),
                                                       self.message.setText(m))))
        s.finished.connect(guarded(self, self._finished))
        s.failed.connect(guarded(self, self._failed))
        s.done.connect(guarded(self, self._done))
        self.worker.start()

    def _finished(self, res: dict):
        self.result = res
        st = self.project.state.setdefault("review", {})
        st["last"] = self.project._rel(Path(res["out_dir"]) / "review.json")
        self.project.save_state()
        self.reviewed.emit(res)

    def _failed(self, msg: str):
        self._error = msg

    def _done(self):
        self.worker = None
        self.progress_row.setVisible(False)
        self._fill_table()
        self._update()
        if getattr(self, "_error", None):
            self.summary.setStyleSheet("")
            self.summary.setText(f"<span style='color:{ERR.name()}'><b>✗ Review failed:</b> "
                                 f"{html.escape(self._error)}</span>")

    # ------------------------------------------------------------------ export
    def export_dialog(self):
        if not self.result:
            return
        start = str(Path.home() / f"lutty_review_{self.out_dir().name}.html")
        f = self.ask_save_file("Export review report", start)
        if not f:
            return
        try:
            p = R.write_html(self.result, f, f"Lutty review - {self.out_dir().name}")
        except LuttyError as e:
            self.note.setText(str(e))
            return
        self.note.setText("")
        self.summary.setText(self.summary.text() + f"<br>Report saved: {html.escape(str(p))}")

    def _open(self, path: Path):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    # ------------------------------------------------------------------ viewer
    def viewer_sources(self) -> dict[str, tuple[str, Path]]:
        """The selected pair for the viewer: before, the box's after, and the LUT result."""
        r = self.selected_result()
        if not r or "files" not in r:
            return {}
        out = {"ref:review": (f"After  {Path(r['after']).name}", Path(r["after"])),
               "lut:review": (f"LUT    {r['name']}", Path(r["files"]["lut"])),
               "in:review": (f"Before {Path(r['before']).name}", Path(r["before"]))}
        return {k: v for k, v in out.items() if v[1].is_file()}
