"""③ Render: bring the black box's renders back - slots, folder watcher, checks on arrival."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QFileSystemWatcher, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QGroupBox,
                               QHBoxLayout, QLabel, QPushButton, QScrollArea, QSplitter,
                               QTextBrowser, QVBoxLayout, QWidget)

from ...checks import FAIL, OK, WARN, OutputCheck, check_output, same_file, suggest_slots
from ...diag import NAMES
from ...images import READ_EXTENSIONS, find_output
from .. import help_text as H
from ..project import Project
from ..widgets import ERR, OK as OKC, WARN as WARNC, array_to_qimage
from ..workers import Worker, guarded

STATUS_STYLE = {OK: (OKC, "✓"), WARN: (WARNC, "⚠"), FAIL: (ERR, "✗"), None: (None, "○")}


def _dropped_paths(event) -> list[Path]:
    return [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]


class SlotWidget(QFrame):
    dropped = Signal(str, object)        # slot, Path
    choose = Signal(str)
    clear = Signal(str)

    def __init__(self, slot: str, parent=None):
        super().__init__(parent)
        self.slot = slot
        self.setObjectName("card")
        self.setAcceptDrops(True)
        self.setToolTip(f"{H.IMAGES[slot]}\n\n{H.SLOT_HELP}")
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 8, 8, 8)
        top = QHBoxLayout()
        self.icon = QLabel("○")
        self.icon.setFixedWidth(18)
        top.addWidget(self.icon)
        top.addWidget(QLabel(f"<b>{slot}</b>"), 1)
        self.manual = QLabel("manual")
        self.manual.setStyleSheet("color:#4aa3ff;")
        self.manual.setToolTip("Assigned by hand (drop / Choose…) rather than found by name")
        top.addWidget(self.manual)
        v.addLayout(top)
        self.image = QLabel("Drop render here", alignment=Qt.AlignmentFlag.AlignCenter)
        self.image.setMinimumSize(220, 124)
        self.image.setStyleSheet("background:#111; color:#666; border:1px dashed #444;")
        v.addWidget(self.image)
        self.file = QLabel(wordWrap=True)
        self.file.setStyleSheet("color:#ccc;")
        self.file.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        v.addWidget(self.file)
        self.messages = QLabel(wordWrap=True, textFormat=Qt.TextFormat.RichText)
        v.addWidget(self.messages)
        row = QHBoxLayout()
        b = QPushButton("Choose…")
        b.clicked.connect(lambda: self.choose.emit(self.slot))
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.setToolTip("Forget the manual assignment and go back to finding the file by name")
        self.clear_btn.clicked.connect(lambda: self.clear.emit(self.slot))
        self.open_btn = QPushButton("Open")
        self.open_btn.clicked.connect(self._open)
        row.addWidget(b)
        row.addWidget(self.clear_btn)
        row.addWidget(self.open_btn)
        row.addStretch()
        v.addLayout(row)
        v.addStretch()
        self.path: Optional[Path] = None
        self.set_empty()

    def set_empty(self):
        self.path = None
        self._set_status(None)
        self.image.setPixmap(QPixmap())
        self.image.setText("Drop render here")
        self.file.setText("<span style='color:#777'>no file yet</span>")
        self.messages.setText("")
        self.manual.setVisible(False)
        self.clear_btn.setVisible(False)
        self.open_btn.setEnabled(False)

    def set_pending(self, path: Path, manual: bool):
        self.path = path
        self.file.setText(path.name)
        self.messages.setText("<span style='color:#999'>checking…</span>")
        self.manual.setVisible(manual)
        self.clear_btn.setVisible(manual)
        self.open_btn.setEnabled(True)

    def set_check(self, c: OutputCheck, extra: list[tuple[str, str]] = ()):
        status = c.status
        msgs = list(c.items)
        for st, m in extra:
            msgs.append((st, m))
            if (st == FAIL) or (st == WARN and status == OK):
                status = st
        self._set_status(status)
        info = c.info
        details = (f"{info.get('width')}×{info.get('height')} · {info.get('pixel_type')} "
                   f"{info.get('format', '').upper()}") if info else ""
        self.file.setText(f"{c.path.name}<br><span style='color:#888'>{details}</span>")
        self.messages.setText("<br>".join(
            f"<span style='color:{STATUS_STYLE[s][0].name()}'>{STATUS_STYLE[s][1]} {m}</span>"
            for s, m in msgs))
        if c.thumbnail is not None:
            pm = QPixmap.fromImage(array_to_qimage(c.thumbnail))
            self.image.setPixmap(pm.scaled(self.image.width(), self.image.height(),
                                           Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation))
        self.status = status

    def _set_status(self, status):
        self.status = status
        color, sym = STATUS_STYLE[status]
        self.icon.setText(sym)
        self.icon.setStyleSheet(f"color:{color.name()}; font-weight:bold;" if color else "color:#777;")

    def _open(self):
        if self.path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.path)))

    # drag & drop
    def dragEnterEvent(self, e):
        paths = _dropped_paths(e)
        if len(paths) == 1 and paths[0].suffix.lower() in READ_EXTENSIONS:
            e.acceptProposedAction()
            self.setStyleSheet("#card { border: 1px solid #4aa3ff; }")

    def dragLeaveEvent(self, e):
        self.setStyleSheet("")

    def dropEvent(self, e):
        self.setStyleSheet("")
        paths = _dropped_paths(e)
        if paths:
            self.dropped.emit(self.slot, paths[0])
            e.acceptProposedAction()


class RenderPage(QWidget):
    status_changed = Signal()
    analyse_requested = Signal()
    back_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project: Optional[Project] = None
        self.checks: dict[str, OutputCheck] = {}
        self._keys: dict[str, tuple] = {}            # slot -> (path, mtime, size) last checked
        self._workers: dict[str, Worker] = {}
        self.assigned: dict[str, Path] = {}
        self.auto_errors: dict[str, str] = {}
        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(lambda _: self._debounce.start())
        self.watcher.fileChanged.connect(lambda _: self._debounce.start())
        self._debounce = QTimer(self, singleShot=True, interval=400)
        self._debounce.timeout.connect(self.rescan)
        self._poll = QTimer(self, interval=3000)       # network drives miss watcher events
        self._poll.timeout.connect(self.rescan)
        self.setAcceptDrops(True)
        self._build()

    # ------------------------------------------------------------------ UI
    def _build(self):
        v = QVBoxLayout(self)
        v.addWidget(QLabel("<h2>③ Render</h2>Render the six EXRs through the black box, then "
                           "bring the results back here. Files are checked as they arrive."))
        row = QHBoxLayout()
        row.addWidget(QLabel("Outputs folder:"))
        self.folder_label = QLabel()
        self.folder_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(self.folder_label, 1)
        b = QPushButton("Change…")
        b.setToolTip("Use another folder for the renders (e.g. where your app writes them). "
                     "You can also drop a folder anywhere on this page.")
        b.clicked.connect(self._change_folder)
        row.addWidget(b)
        self.reset_folder = QPushButton("Use project outputs/")
        self.reset_folder.clicked.connect(lambda: self.set_outputs_dir(self.project.outputs_dir))
        row.addWidget(self.reset_folder)
        b = QPushButton("Open folder")
        b.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(self.outputs_dir()))))
        row.addWidget(b)
        v.addLayout(row)

        split = QSplitter(Qt.Orientation.Horizontal)
        host = QWidget()
        self.grid = QGridLayout(host)
        self.slots: dict[str, SlotWidget] = {}
        for name in NAMES:
            w = SlotWidget(name)
            w.dropped.connect(self._slot_dropped)
            w.choose.connect(self._choose_file)
            w.clear.connect(self._clear_manual)
            self.slots[name] = w
        self._cols = 0
        self.slot_scroll = QScrollArea(widgetResizable=True)
        self.slot_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.slot_scroll.setWidget(host)
        self.slot_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.slot_scroll.viewport().installEventFilter(self)
        self._reflow(3)
        split.addWidget(self.slot_scroll)

        side = QWidget()
        sv = QVBoxLayout(side)
        box = QGroupBox("Before you render")
        bv = QVBoxLayout(box)
        self.checklist: list[QCheckBox] = []
        for _ in H.CHECKLIST:
            cb = QCheckBox()
            cb.toggled.connect(self._save_checklist)
            self.checklist.append(cb)
            bv.addWidget(cb)
        sv.addWidget(box)
        box = QGroupBox("Hints for your app")
        bv = QVBoxLayout(box)
        self.app = QComboBox()
        self.app.addItems(list(H.APP_HINTS))
        self.app.currentTextChanged.connect(self._show_hints)
        bv.addWidget(self.app)
        self.hints = QTextBrowser(openExternalLinks=True)
        bv.addWidget(self.hints)
        sv.addWidget(box, 1)
        split.addWidget(side)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        v.addWidget(split, 1)

        row = QHBoxLayout()
        b = QPushButton("←  Back")
        b.clicked.connect(self.back_requested)
        row.addWidget(b)
        self.summary = QLabel()
        row.addWidget(self.summary, 1)
        self.analyse = QPushButton("Analyse  →")
        self.analyse.setObjectName("primary")
        self.analyse.setToolTip("Needs at least 01_lattice. Missing renders are reported as "
                                "'not run (assumed)'.")
        self.analyse.clicked.connect(self.analyse_requested)
        row.addWidget(self.analyse)
        v.addLayout(row)

    # ------------------------------------------------------------------ responsive grid
    SLOT_WIDTH = 270

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent
        if obj is self.slot_scroll.viewport() and event.type() == QEvent.Type.Resize:
            self._reflow(max(1, min(3, event.size().width() // self.SLOT_WIDTH)))
        return super().eventFilter(obj, event)

    def _reflow(self, cols: int):
        if cols == self._cols:
            return
        self._cols = cols
        for w in self.slots.values():
            self.grid.removeWidget(w)
        for i, name in enumerate(NAMES):
            self.grid.addWidget(self.slots[name], i // cols, i % cols)

    # ------------------------------------------------------------------ project
    def show_project(self, project: Project):
        self.project = project
        self.checks.clear()
        self._keys.clear()
        st = project.state
        m = project.manifest or {}
        fmt = dict(space=m.get("input_space", {}).get("name", project.config.input_space),
                   w=project.config.width, h=project.config.height,
                   out=m.get("output_space", project.config.output_space))
        done = st.get("checklist", [])
        for i, (cb, text) in enumerate(zip(self.checklist, H.CHECKLIST)):
            cb.blockSignals(True)
            cb.setText(text.format(**fmt))
            cb.setChecked(i < len(done) and bool(done[i]))
            cb.blockSignals(False)
        self._fmt = fmt
        self.app.blockSignals(True)
        self.app.setCurrentText(st.get("app", "Nuke"))
        self.app.blockSignals(False)
        self._show_hints(self.app.currentText())
        for w in self.slots.values():
            w.set_empty()
        self._watch()
        self.rescan()

    def outputs_dir(self) -> Path:
        return self.project.get_outputs_dir() if self.project else Path(".")

    def set_outputs_dir(self, path: Path):
        self.project.set_outputs_dir(path)
        self._watch()
        self.rescan()

    def _watch(self):
        for p in self.watcher.directories() + self.watcher.files():
            self.watcher.removePath(p)
        d = self.outputs_dir()
        d.mkdir(parents=True, exist_ok=True) if d == self.project.outputs_dir else None
        if d.is_dir():
            self.watcher.addPath(str(d))
        self.folder_label.setText(str(d))
        self.reset_folder.setVisible(d != self.project.outputs_dir)
        self._poll.start()

    def stop(self):
        self._poll.stop()
        for p in self.watcher.directories() + self.watcher.files():
            self.watcher.removePath(p)

    # ------------------------------------------------------------------ assignment + checks
    def effective_files(self) -> dict[str, Path]:
        return dict(self.assigned)

    def rescan(self):
        p = self.project
        if p is None or p.manifest is None:
            return
        manual = p.manual_assignments()
        d = self.outputs_dir()
        assigned, self.auto_errors = {}, {}
        for slot in NAMES:
            if slot in manual and manual[slot].is_file():
                assigned[slot] = manual[slot]
                continue
            if d.is_dir():
                try:
                    f = find_output(d, slot)
                except IOError as e:
                    self.auto_errors[slot] = str(e)
                    f = None
                if f is not None:
                    assigned[slot] = f
        self.assigned = assigned
        recheck_soon = False
        for slot, w in self.slots.items():
            path = assigned.get(slot)
            if path is None:
                if w.path is not None or slot in self.auto_errors:
                    w.set_empty()
                    if slot in self.auto_errors:
                        w.messages.setText(f"<span style='color:{WARNC.name()}'>⚠ "
                                           f"{self.auto_errors[slot]}</span>")
                self.checks.pop(slot, None)
                self._keys.pop(slot, None)
                continue
            try:
                stt = path.stat()
            except OSError:
                continue
            key = (str(path), stt.st_mtime_ns, stt.st_size)
            if time.time() - stt.st_mtime < 1.0:
                recheck_soon = True                    # probably still being written
                continue
            if self._keys.get(slot) == key:
                continue                               # already checked, or being checked
            self._keys[slot] = key
            w.set_pending(path, slot in manual)
            self._start_check(slot, path, key)
        if recheck_soon:
            QTimer.singleShot(1200, guarded(self, self.rescan))
        self._refresh_summary()

    def _start_check(self, slot: str, path: Path, key: tuple):
        def job(progress=None):
            return check_output(path, self.project.manifest, slot)
        worker = Worker(job)
        self._workers[slot] = worker
        worker.signals.finished.connect(guarded(self, lambda c, s=slot, k=key: self._checked(s, k, c)))
        worker.signals.failed.connect(guarded(self, lambda msg, s=slot: self._check_failed(s, msg)))
        worker.signals.done.connect(guarded(self, lambda s=slot, w=worker: self._worker_done(s, w)))
        worker.start()

    def _worker_done(self, slot, worker):
        if self._workers.get(slot) is worker:
            del self._workers[slot]
        self._refresh_summary()

    def _checked(self, slot: str, key: tuple, c: OutputCheck):
        if self._keys.get(slot) != key:
            return                                     # superseded by a newer file
        self.checks[slot] = c
        self._apply_cross_checks()

    def _check_failed(self, slot, msg):
        c = OutputCheck(slot, self.assigned.get(slot, Path("?")))
        c.add(FAIL, msg)
        self.checks[slot] = c
        self._apply_cross_checks()

    def _apply_cross_checks(self):
        """Per-file results plus checks across slots (same file used twice)."""
        for slot, c in self.checks.items():
            extra = []
            for other, oc in self.checks.items():
                if other != slot and same_file(c.path, oc.path):
                    extra.append((FAIL if {slot, other} != {"01_lattice", "02_lattice_repeat"}
                                  else WARN,
                                  f"same file as {other} - render {slot} separately"))
            self.slots[slot].set_check(c, extra)
        self._refresh_summary()

    # ------------------------------------------------------------------ summary
    def counts(self) -> dict:
        sts = [self.slots[s].status for s in NAMES if s in self.checks]
        return {"present": len(self.assigned), "checked": len(sts),
                "ok": sts.count(OK), "warn": sts.count(WARN), "fail": sts.count(FAIL),
                "checking": len(self._workers)}

    def _refresh_summary(self):
        c = self.counts()
        parts = [f"<b>{c['present']} of {len(NAMES)}</b> renders"]
        if c["checking"]:
            parts.append("checking…")
        if c["warn"]:
            parts.append(f"<span style='color:{WARNC.name()}'>{c['warn']} warning(s)</span>")
        if c["fail"]:
            parts.append(f"<span style='color:{ERR.name()}'>{c['fail']} problem(s)</span>")
        self.summary.setText(" · ".join(parts))
        self.analyse.setEnabled("01_lattice" in self.assigned)
        self.status_changed.emit()

    # ------------------------------------------------------------------ user actions
    def _slot_dropped(self, slot: str, path: Path):
        self.project.set_manual_assignment(slot, path)
        self.rescan()

    def choose_file_dialog(self, slot: str) -> Optional[str]:
        exts = " ".join(f"*{e}" for e in READ_EXTENSIONS)
        f, _ = QFileDialog.getOpenFileName(self, f"Render for {slot}", str(self.outputs_dir()),
                                           f"Images ({exts});;All files (*)")
        return f or None

    def _choose_file(self, slot: str):
        f = self.choose_file_dialog(slot)
        if f:
            self._slot_dropped(slot, Path(f))

    def _clear_manual(self, slot: str):
        self.project.set_manual_assignment(slot, None)
        self.slots[slot].set_empty()
        self._keys.pop(slot, None)
        self.checks.pop(slot, None)
        self.rescan()

    def _change_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Folder with the renders", str(self.outputs_dir()))
        if d:
            self.set_outputs_dir(Path(d))

    def assign_files(self, paths: list[Path]):
        """Several files dropped on the page: assign each to its slot (name, then content)."""
        taken = set(self.assigned)
        worker = Worker(lambda progress=None: suggest_slots(paths, self.project.manifest, taken))
        worker.signals.finished.connect(guarded(self, self._assign_suggested))
        self._assign_worker = worker
        worker.start()

    def _assign_suggested(self, mapping: dict):
        for slot, path in mapping.items():
            self.project.set_manual_assignment(slot, path)
        self.rescan()

    def dragEnterEvent(self, e):
        if _dropped_paths(e):
            e.acceptProposedAction()

    def dropEvent(self, e):
        paths = _dropped_paths(e)
        if len(paths) == 1 and paths[0].is_dir():
            self.set_outputs_dir(paths[0])
        else:
            files = [p for p in paths if p.suffix.lower() in READ_EXTENSIONS]
            if files:
                self.assign_files(files)
        e.acceptProposedAction()

    # ------------------------------------------------------------------ checklist + hints
    def _save_checklist(self, *_):
        if self.project:
            self.project.state["checklist"] = [cb.isChecked() for cb in self.checklist]
            self.project.save_state()

    def _show_hints(self, app: str):
        fmt = getattr(self, "_fmt", dict(space="the input space", w="W", h="H", out="the output"))
        self.hints.setHtml(H.APP_HINTS.get(app, "").format(**fmt))
        if self.project:
            self.project.state["app"] = app
            self.project.save_state()
