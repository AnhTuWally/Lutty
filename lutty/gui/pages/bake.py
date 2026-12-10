"""⑤ Bake: build the LUT from the renders, check it against the black box, write the files."""

from __future__ import annotations

import html
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFormLayout,
                               QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QProgressBar, QPushButton, QRadioButton, QTabWidget, QTextBrowser,
                               QVBoxLayout, QWidget)

from ... import bake as B
from ...errors import LuttyError
from ...images import find_output
from ...lut import Lut, load as load_lut
from ..project import Project
from ..widgets import ERR, OK, WARN, CommandPanel, mono_font
from ..workers import Worker, guarded
from .analyse import verdict_level

LEVEL = {"ok": ("✓", OK), "warn": ("⚠", WARN), "fail": ("✗", ERR), "unknown": ("?", WARN)}
SIZES_1D = (1024, 4096, 16384)
OWN = "own"


class BakePage(QWidget):
    baked = Signal(object)              # result dict
    view_requested = Signal(str)        # viewer preset
    back_requested = Signal()

    def __init__(self, files_provider: Callable[[], dict], outputs_provider: Callable[[], Path],
                 parent=None):
        super().__init__(parent)
        self.files_provider = files_provider
        self.outputs_provider = outputs_provider
        self.project: Optional[Project] = None
        self.result: Optional[dict] = None          # last bake (as written to *_bake.json)
        self.result_path: Optional[Path] = None
        self.worker: Optional[Worker] = None
        self.check: Optional[dict] = None           # last own-image check
        self._lut: Optional[Lut] = None
        self._loading = False
        self._error: Optional[str] = None
        self._build()

    # ------------------------------------------------------------------ UI
    def _build(self):
        v = QVBoxLayout(self)
        head = QHBoxLayout()
        head.addWidget(QLabel("<h2>⑤ Bake</h2>"), 1)
        self.bake_btn = QPushButton("Bake LUT")
        self.bake_btn.setObjectName("primary")
        self.bake_btn.clicked.connect(self.start)
        head.addWidget(self.bake_btn)
        v.addLayout(head)

        self.analysis = QLabel(wordWrap=True, textFormat=Qt.TextFormat.RichText)
        v.addWidget(self.analysis)

        top = QHBoxLayout()
        box = QGroupBox("LUT")
        f = QFormLayout(box)
        row = QHBoxLayout()
        self.type_group = QButtonGroup(self)
        self.t3d = QRadioButton("3D")
        self.t3d.setToolTip("A cube of N×N×N colours: any per-pixel colour transform, "
                            "including gamut mapping and saturation changes")
        self.t1d = QRadioButton("1D")
        self.t1d.setToolTip("Three per-channel curves: only when each output channel depends on "
                            "its own input channel alone (see Analyse → 1D or 3D)")
        self.t3d.setChecked(True)
        for i, b in enumerate((self.t3d, self.t1d)):
            self.type_group.addButton(b, i)
            row.addWidget(b)
        self.type_hint = QLabel()
        self.type_hint.setStyleSheet("color:#aaa;")
        row.addWidget(self.type_hint, 1)
        f.addRow("Type:", row)
        self.size = QComboBox()
        self.size.setToolTip("3D: resampling to a size other than the captured lattice is "
                             "possible; going up adds no information")
        f.addRow("Size:", self.size)
        self.average = QCheckBox("Average 02 and un-shuffled 03 with 01 when they agree")
        self.average.setChecked(True)
        self.average.setToolTip("Renders that differ from 01 only by noise are averaged in "
                                "(less noise in the LUT); renders with spatial effects are left out")
        f.addRow("Lattice:", self.average)
        row = QHBoxLayout()
        self.fmt = {}
        for k, label in (("cube", ".cube"), ("clf", ".clf")):
            c = QCheckBox(label)
            c.setChecked(True)
            c.setToolTip(B.FORMAT_HELP[k])
            row.addWidget(c)
            self.fmt[k] = c
        row.addStretch()
        f.addRow("Formats:", row)
        self.name = QLineEdit()
        self.name.setToolTip("File name stem - empty: automatic")
        f.addRow("Name:", self.name)
        row = QHBoxLayout()
        self.out = QLineEdit()
        self.out.setToolTip("Where the files go - empty: the project's bake folder")
        row.addWidget(self.out, 1)
        b = QPushButton("Browse…")
        b.clicked.connect(self._browse_out)
        row.addWidget(b)
        f.addRow("Folder:", row)
        self.settings_error = QLabel(wordWrap=True)
        self.settings_error.setStyleSheet(f"color:{ERR.name()};")
        f.addRow(self.settings_error)
        top.addWidget(box, 3)

        box = QGroupBox("Check with your own image")
        f = QFormLayout(box)
        f.addRow(QLabel("Render a test frame through the black box, then compare it with the "
                        "baked LUT applied to the same frame.", wordWrap=True,
                        styleSheet="color:#aaa;"))
        self.own_image, row = self._path_row("Image in the input space (EXR…)")
        f.addRow("Image:", row)
        self.own_render, row = self._path_row("The black box's render of it (optional)")
        f.addRow("Box render:", row)
        row = QHBoxLayout()
        self.apply_btn = QPushButton("Apply LUT")
        self.apply_btn.clicked.connect(self.apply_own)
        row.addWidget(self.apply_btn)
        self.own_view = QPushButton("Show in viewer  →")
        self.own_view.clicked.connect(lambda: self.view_requested.emit("lut_own"))
        row.addWidget(self.own_view)
        row.addStretch()
        f.addRow(row)
        self.own_status = QLabel(wordWrap=True, textFormat=Qt.TextFormat.RichText)
        f.addRow(self.own_status)
        top.addWidget(box, 2)
        v.addLayout(top)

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

        self.status = QLabel(wordWrap=True, textFormat=Qt.TextFormat.RichText)
        self.status.setObjectName("verdict")
        v.addWidget(self.status)
        self.stale = QLabel(wordWrap=True)
        self.stale.setStyleSheet(f"color:{WARN.name()};")
        v.addWidget(self.stale)
        self.tabs = QTabWidget()
        self.details = QTextBrowser()
        self.tabs.addTab(self.details, "Result")
        self.howto = QTextBrowser()
        self.howto.setFont(mono_font())
        self.howto.setLineWrapMode(QTextBrowser.LineWrapMode.NoWrap)
        self.tabs.addTab(self.howto, "How to use the files")
        v.addWidget(self.tabs, 1)

        v.addWidget(QLabel("<b>Equivalent command</b>"))
        self.command = CommandPanel("The command-line equivalent of this bake.")
        v.addWidget(self.command)
        row = QHBoxLayout()
        b = QPushButton("←  Back to analyse")
        b.clicked.connect(self.back_requested)
        row.addWidget(b)
        row.addStretch()
        self.open_dir = QPushButton("Open bake folder")
        self.open_dir.clicked.connect(self._open_dir)
        self.ramps_view = QPushButton("Compare box ↔ LUT on the ramps  →")
        self.ramps_view.setToolTip("Difference between the black box and the baked LUT between "
                                   "lattice points")
        self.ramps_view.clicked.connect(lambda: self.view_requested.emit("lut_ramps"))
        row.addWidget(self.open_dir)
        row.addWidget(self.ramps_view)
        v.addLayout(row)

        self.type_group.idClicked.connect(lambda _: self._type_changed())
        self.size.currentIndexChanged.connect(self._settings_changed)
        self.average.toggled.connect(self._settings_changed)
        for c in self.fmt.values():
            c.toggled.connect(self._settings_changed)
        self.name.textChanged.connect(self._settings_changed)
        self.out.textChanged.connect(self._settings_changed)
        self.own_image.textChanged.connect(self._own_changed)
        self.own_render.textChanged.connect(self._own_changed)

    def _path_row(self, tip: str):
        row = QHBoxLayout()
        e = QLineEdit()
        e.setToolTip(tip)
        e.setPlaceholderText(tip)
        row.addWidget(e, 1)
        b = QPushButton("Browse…")
        b.clicked.connect(lambda: self._browse_file(e, tip))
        row.addWidget(b)
        return e, row

    # ------------------------------------------------------------------ dialogs (overridable)
    def ask_open_file(self, title: str, start: str) -> Optional[str]:
        f, _ = QFileDialog.getOpenFileName(self, title, start,
                                           "Images (*.exr *.tif *.tiff *.png *.dpx *.jpg)")
        return f or None

    def ask_folder(self, title: str, start: str) -> Optional[str]:
        return QFileDialog.getExistingDirectory(self, title, start) or None

    def confirm(self, title: str, text: str, ok: str) -> bool:
        box = QMessageBox(QMessageBox.Icon.Question, title, text, parent=self)
        yes = box.addButton(ok, QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        return box.clickedButton() is yes

    def _browse_file(self, edit: QLineEdit, title: str):
        start = edit.text() or (str(self.project.folder) if self.project else "")
        f = self.ask_open_file(title, start)
        if f:
            edit.setText(f)

    def _browse_out(self):
        d = self.ask_folder("Bake folder", self.out.text() or str(self.default_out()))
        if d:
            self.out.setText(d)

    # ------------------------------------------------------------------ project
    def show_project(self, project: Project):
        self.project = project
        self._lut = None
        self.check = None
        st = project.state.get("bake", {})
        self._loading = True
        cfg = B.BakeConfig.from_dict(st.get("config", {}))
        (self.t1d if cfg.lut_type == "1d" else self.t3d).setChecked(True)
        self.average.setChecked(cfg.sources == "auto")
        for k, c in self.fmt.items():
            c.setChecked(k in cfg.formats)
        self.name.setText(cfg.name or "")
        self.out.setText(cfg.out_dir or "")
        self.own_image.setText(st.get("own_image", ""))
        self.own_render.setText(st.get("own_render", ""))
        self._fill_sizes(cfg.size)
        self._loading = False
        last = st.get("last")
        p = project._abs(last) if last else B.latest_result(self.default_out())
        self.result_path = p if p and p.is_file() else None
        self.result = B.load_result(self.result_path) if self.result_path else None
        self.refresh()

    def default_out(self) -> Path:
        return self.project.folder / "bake" if self.project else Path("bake")

    def refresh(self):
        if self.project is None:
            return
        self._show_analysis()
        self._settings_changed()
        self._render_result()
        self._own_changed()

    @property
    def manifest(self) -> Optional[dict]:
        return self.project.manifest if self.project else None

    # ------------------------------------------------------------------ settings
    def lut_type(self) -> str:
        return "1d" if self.t1d.isChecked() else "3d"

    def _fill_sizes(self, want: Optional[int] = None):
        m = self.manifest
        self.size.blockSignals(True)
        self.size.clear()
        if self.lut_type() == "3d":
            n = m["lattice"]["size"] if m else 33
            rec = self._recommended_size()
            for s in sorted({17, 33, 65, n}):
                tags = (["captured"] if s == n else []) + (["recommended"] if s == rec else [])
                if s > n:
                    tags.append("resampled up")
                elif s < n:
                    tags.append("resampled down")
                self.size.addItem(f"{s}³" + (f"  ({', '.join(tags)})" if tags else ""), s)
            default = n
        else:
            for s in SIZES_1D:
                self.size.addItem(f"{s} entries", s)
            default = B.DEFAULT_1D
        i = self.size.findData(want if want else default)
        self.size.setCurrentIndex(i if i >= 0 else self.size.findData(default))
        self.size.blockSignals(False)

    def _type_changed(self):
        self._fill_sizes()
        self._settings_changed()

    def default_size(self) -> int:
        if self.lut_type() == "1d":
            return B.DEFAULT_1D
        return self.manifest["lattice"]["size"] if self.manifest else 33

    def current_config(self) -> B.BakeConfig:
        size = self.size.currentData()
        return B.BakeConfig(
            lut_type=self.lut_type(), size=None if size == self.default_size() else size,
            sources="auto" if self.average.isChecked() else "01",
            formats=tuple(k for k, c in self.fmt.items() if c.isChecked()),
            name=self.name.text().strip() or None, out_dir=self.out.text().strip() or None)

    def resolved(self, cfg: B.BakeConfig) -> tuple[str, Path]:
        """(name, folder) the bake will be written to."""
        m = self.manifest
        name = cfg.name or (B.default_name(m, cfg.lut_type, cfg.size or self.default_size())
                            if m else "lut")
        return name, Path(cfg.out_dir) if cfg.out_dir else self.default_out()

    def _settings_changed(self, *_):
        if self.project is None or self._loading:
            return
        cfg = self.current_config()
        m = self.manifest
        if m:
            self.name.setPlaceholderText(B.default_name(m, cfg.lut_type,
                                                        cfg.size or self.default_size()))
        self.out.setPlaceholderText(str(self.default_out()))
        err = ""
        try:
            cfg.validate()
        except LuttyError as e:
            err = str(e)
        self.settings_error.setText(err)
        self.settings_error.setVisible(bool(err))
        files = self.files_provider()
        need = "01_lattice" if cfg.lut_type == "3d" else "06_ramps"
        ok = self.project.generated and need in files and not err and self.worker is None
        self.bake_btn.setEnabled(ok)
        self.bake_btn.setToolTip("" if ok else err or f"Needs the {need} render (see Render)")
        outputs = self.outputs_provider()
        explicit = {k: str(v) for k, v in files.items() if find_output(outputs, k) != v}
        self.command.set_command(B.equivalent_command(self.project.folder, outputs, explicit, cfg))
        self.project.state.setdefault("bake", {})["config"] = cfg.to_dict()
        self.project.save_state()
        self._type_hint()

    def _type_hint(self):
        sep = self._analysis_test("separability")
        if sep is None:
            self.type_hint.setText("")
        elif sep.get("data", {}).get("separable"):
            self.type_hint.setText("analysis: channels independent - 1D is enough")
        else:
            self.type_hint.setText("analysis: channels interact - 3D needed")

    # ------------------------------------------------------------------ analysis summary
    def _report(self) -> Optional[dict]:
        return self.project.load_report() if self.project else None

    def _analysis_test(self, name: str) -> Optional[dict]:
        r = self._report()
        return next((t for t in r["tests"] if t["name"] == name), None) if r else None

    def _recommended_size(self) -> Optional[int]:
        t = self._analysis_test("lut_accuracy")
        return t.get("data", {}).get("recommended_size") if t else None

    def _show_analysis(self):
        r = self._report()
        if r is None:
            self.analysis.setText(f"<span style='color:{WARN.name()}'>⚠ Not analysed yet. "
                                  "You can bake, but run <b>Analyse</b> first to know whether a "
                                  "LUT can represent the box.</span>")
            return
        col = {"ok": OK, "warn": WARN, "fail": ERR}[verdict_level(r["verdict"])].name()
        n = self.manifest["lattice"]["size"] if self.manifest else None
        rec = self._recommended_size()
        extra = ""
        if rec and n and rec > n:
            extra = (f"<br><span style='color:#aaa'>The analysis recommends {rec}³; this "
                     f"project captured {n}³. For a real {rec}³ LUT, generate the diagnostics "
                     f"with a {rec}³ lattice (resampling up adds no information).</span>")
        acc = self._analysis_test("lut_accuracy")
        acc_line = (f"<br><span style='color:#aaa'>LUT accuracy (from Analyse): "
                    f"{html.escape(acc['summary'])}</span>" if acc and acc["status"] != "SKIP"
                    else "")
        self.analysis.setText(f"Analysis: <b style='color:{col}'>{html.escape(r['verdict'])}"
                              f"</b>{acc_line}{extra}")

    # ------------------------------------------------------------------ bake
    @property
    def running(self) -> bool:
        return self.worker is not None

    def start(self):
        if self.running or self.project is None or not self.bake_btn.isEnabled():
            return
        cfg = self.current_config()
        name, out = self.resolved(cfg)
        exist = [p for p in B.output_paths(out, name, cfg).values() if p.exists()]
        overwrite = False
        if exist:
            if not self.confirm("Overwrite?", f"'{name}' was baked before in {out}.\n\n"
                                "Replace those files?", "Overwrite"):
                return
            overwrite = True
        self.progress_row.setVisible(True)
        self.bake_btn.setEnabled(False)
        self.progress.setValue(0)
        self._error = None
        self.worker = Worker(B.run, self.project.folder, outputs=self.outputs_provider(),
                             files=self.files_provider(), cfg=cfg, overwrite=overwrite)
        s = self.worker.signals
        s.progress.connect(guarded(self, lambda f, m: (self.progress.setValue(int(f * 1000)),
                                                       self.message.setText(m))))
        s.finished.connect(guarded(self, self._finished))
        s.failed.connect(guarded(self, self._failed))
        s.cancelled.connect(guarded(self, lambda: self.status.setText("Bake cancelled.")))
        s.done.connect(guarded(self, self._done))
        self.worker.start()

    def _finished(self, res: B.BakeResult):
        js = next(p for p in res.written if p.name.endswith("_bake.json"))
        self.result_path = js
        self.result = B.load_result(js) or res.to_dict()
        self._lut = res.lut
        self.project.state.setdefault("bake", {})["last"] = self.project._rel(js)
        self.project.save_state()
        self.baked.emit(self.result)

    def _failed(self, msg: str):
        self._error = msg
        self.status.setStyleSheet("")
        self.status.setText(f"<p style='color:{ERR.name()}'><b>✗ Bake failed:</b> "
                            f"{html.escape(msg)}</p>")

    def _done(self):
        self.worker = None
        self.progress_row.setVisible(False)
        if self._error is not None:           # keep the error on screen
            self._settings_changed()
            return
        self.refresh()

    # ------------------------------------------------------------------ result
    def level(self) -> Optional[str]:
        return self.result.get("level") if self.result else None

    def _render_result(self):
        d = self.result
        self.open_dir.setEnabled(d is not None)
        self.ramps_view.setEnabled(self._check_image() is not None)
        if d is None:
            self.status.setStyleSheet("")
            self.status.setText("<p style='color:#999'>Nothing baked yet. Choose the settings "
                                "and press <b>Bake LUT</b>.</p>")
            self.stale.setVisible(False)
            self.details.clear()
            self.howto.clear()
            return
        sym, col = LEVEL.get(d["level"], ("?", WARN))
        c = col.name()
        lut = d["lut"]
        kind = f"{lut['size']}³ 3D" if lut["kind"] == "3d" else f"1D · {lut['size']} entries"
        self.status.setStyleSheet(f"border:1px solid {c}; border-radius:6px; padding:8px;")
        self.status.setText(f"<span style='color:{c}; font-size:13pt'><b>{sym} {kind} — "
                            f"{html.escape(Path(d['files'][0]).stem) if d['files'] else ''}</b>"
                            f"</span><br>{html.escape(d['summary'])}<br>"
                            f"<span style='color:#aaa'>{d.get('created', '')}</span>")
        self._check_stale()
        rows = []
        for k, label in (("ramps", "Between lattice points (06 ramps)"),
                         ("beyond", "Beyond the LUT input range (clamped)"),
                         ("nodes", "At the captured lattice points (resampling)")):
            a = d["accuracy"].get(k)
            if a:
                rows.append(f"<tr><td>{label}</td><td align=right>{a['max_codes']:.2f}</td>"
                            f"<td align=right>{a['p99_codes']:.2f}</td>"
                            f"<td align=right>{a['rms_codes']:.2f}</td>"
                            f"<td>{html.escape(a.get('worst', ''))}</td></tr>")
        acc = ("<h3>Accuracy against the black box <span style='color:#999'>(10-bit codes)"
               "</span></h3><table cellspacing=0 cellpadding=4 border=1 style='border-color:#555'>"
               "<tr><th align=left>Where</th><th>max</th><th>p99</th><th>rms</th>"
               "<th align=left>worst</th></tr>" + "".join(rows) + "</table>"
               if rows else "<p>No accuracy check: render 06_ramps to measure it.</p>")
        warns = "".join(f"<li>{html.escape(w)}</li>" for w in d["warnings"])
        srcs = "".join(f"<li>{'✓' if s['used'] else '–'} <b>{s['name']}</b>: "
                       f"{html.escape(s['why'])}</li>" for s in d["sources"])
        files = "".join(f"<li><code>{html.escape(f)}</code></li>" for f in d["files"])
        self.details.setHtml(
            acc + (f"<h3 style='color:{WARN.name()}'>Warnings</h3><ul>{warns}</ul>" if warns
                   else "") +
            f"<h3>Made from</h3><ul>{srcs}</ul>"
            f"<p>Input range of the table: u = {lut['domain'][0]:.4g} … {lut['domain'][1]:.4g} "
            f"({'ACEScct-encoded' if lut['shaper'] == 'acescct' else 'code values'}); values "
            "outside are clamped.</p>"
            f"<h3>Files</h3><ul>{files}</ul>")
        self.howto.setPlainText("\n".join(B.usage(d, self.manifest or {})))

    def _check_stale(self):
        reasons = []
        try:
            t = self.result_path.stat().st_mtime
            newer = [k for k, p in self.files_provider().items() if p.stat().st_mtime > t]
            if newer:
                reasons.append(f"newer render(s): {', '.join(newer)}")
            if (self.project.folder / "manifest.json").stat().st_mtime > t:
                reasons.append("the diagnostic images were regenerated")
        except (OSError, AttributeError):
            pass
        self.stale.setVisible(bool(reasons))
        self.stale.setText("⚠ This bake may be out of date (" + "; ".join(reasons) +
                           "). Bake again." if reasons else "")

    def _open_dir(self):
        d = Path(self.result["files"][0]).parent if self.result and self.result["files"] \
            else self.default_out()
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))

    def _check_image(self) -> Optional[Path]:
        if not self.result:
            return None
        p = next((Path(f) for f in self.result["files"] if f.endswith("_06_ramps.exr")), None)
        return p if p and p.is_file() and "06_ramps" in self.files_provider() else None

    def current_lut(self) -> Optional[Lut]:
        """The last bake's LUT (in memory after a bake, else read from its .cube)."""
        if self._lut is None and self.result:
            cube = next((f for f in self.result["files"] if f.endswith(".cube")), None)
            if cube and Path(cube).is_file():
                try:
                    self._lut = load_lut(cube)
                except LuttyError:
                    self._lut = None
        return self._lut

    # ------------------------------------------------------------------ own image
    def _own_paths(self):
        img = Path(self.own_image.text().strip()) if self.own_image.text().strip() else None
        ref = Path(self.own_render.text().strip()) if self.own_render.text().strip() else None
        return img, ref

    def own_output(self) -> Optional[Path]:
        img, _ = self._own_paths()
        if img is None or not self.result or not self.result["files"]:
            return None
        name = Path(self.result["files"][0]).stem
        return Path(self.result["files"][0]).parent / "check" / f"{name}_{img.stem}_lut.exr"

    def _own_changed(self, *_):
        if self.project is None or self._loading:
            return
        img, ref = self._own_paths()
        st = self.project.state.setdefault("bake", {})
        st["own_image"], st["own_render"] = (str(img) if img else ""), (str(ref) if ref else "")
        self.project.save_state()
        lut_ok = self.current_lut() is not None
        self.apply_btn.setEnabled(lut_ok and img is not None and img.is_file()
                                  and self.worker is None)
        self.apply_btn.setToolTip("" if lut_ok else "Bake a LUT with the .cube format first")
        out = self.own_output()
        self.own_view.setEnabled(out is not None and out.is_file() and ref is not None
                                 and ref.is_file())

    def apply_own(self):
        lut = self.current_lut()
        img, ref = self._own_paths()
        if lut is None or img is None or self.worker is not None:
            return
        out = self.own_output()
        self.own_status.setText("Applying…")
        self.apply_btn.setEnabled(False)
        self.worker = Worker(B.apply_to_image, lut, img, out,
                             ref if ref and ref.is_file() else None)
        s = self.worker.signals
        s.finished.connect(guarded(self, self._applied))
        s.failed.connect(guarded(self, lambda msg: self.own_status.setText(
            f"<span style='color:{ERR.name()}'>✗ {html.escape(msg)}</span>")))
        s.done.connect(guarded(self, self._apply_done))
        self.worker.start()

    def _applied(self, res: dict):
        self.check = res
        d = res["diff"]
        if d is None:
            self.own_status.setText(f"Wrote <code>{html.escape(res['output'])}</code>. Add the "
                                    "box's render to compare.")
            return
        bad = d["over_4_codes"]
        col = (OK if d["p99_codes"] <= 1 and bad < 0.001 else
               WARN if d["p99_codes"] <= 4 else ERR).name()
        self.own_status.setText(
            f"<span style='color:{col}'><b>LUT vs box:</b> max {d['max_codes']:.1f}, p99 "
            f"{d['p99_codes']:.2f}, rms {d['rms_codes']:.2f} codes · "
            f"{d['over_1_code'] * 100:.2f}% of pixels &gt;1 code, {bad * 100:.2f}% &gt;4</span>")

    def _apply_done(self):
        self.worker = None
        self._own_changed()

    # ------------------------------------------------------------------ viewer
    def viewer_sources(self) -> dict[str, tuple[str, Path]]:
        """Extra images for the viewer: the LUT applied to 06 and to the user's own image."""
        out = {}
        p = self._check_image()
        if p is not None:
            out["lut:06_ramps"] = ("LUT    06_ramps", p)
        img, ref = self._own_paths()
        o = self.own_output()
        if o is not None and o.is_file():
            out[f"lut:{OWN}"] = (f"LUT    {img.name}", o)
            if ref is not None and ref.is_file():
                out[f"ref:{OWN}"] = (f"Render {ref.name}", ref)
        return out
