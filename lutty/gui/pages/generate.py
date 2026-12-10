"""② Generate: write the diagnostic images (in the background) and show what was made."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (QGridLayout, QHBoxLayout, QLabel, QMessageBox, QProgressBar,
                               QPushButton, QScrollArea, QVBoxLayout, QWidget)

from ...diag import NAMES, DiagConfig, generate
from .. import help_text as H
from ..project import Project
from ..widgets import ERR, OK, WARN, ImageCard, exr_thumbnail
from ..workers import Worker, guarded


class GeneratePage(QWidget):
    generated = Signal(object)       # manifest dict
    next_requested = Signal()
    back_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.project: Optional[Project] = None
        self.worker: Optional[Worker] = None
        self._build()

    def _build(self):
        v = QVBoxLayout(self)
        v.addWidget(QLabel("<h2>② Generate</h2>Write the six diagnostic images for the black box."))
        self.banner = QLabel(wordWrap=True)
        self.banner.setObjectName("banner")
        v.addWidget(self.banner)

        row = QHBoxLayout()
        self.progress = QProgressBar(maximum=1000, textVisible=False)
        self.message = QLabel()
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self._cancel)
        row.addWidget(self.progress, 1)
        row.addWidget(self.message)
        row.addWidget(self.cancel)
        self.progress_row = QWidget()
        self.progress_row.setLayout(row)
        v.addWidget(self.progress_row)

        self.summary = QLabel(wordWrap=True, textFormat=Qt.TextFormat.RichText)
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        v.addWidget(self.summary)

        grid_host = QWidget()
        self.grid = QGridLayout(grid_host)
        self.cards = {}
        for i, name in enumerate(NAMES):
            card = ImageCard(name, H.IMAGES[name])
            card.clicked.connect(self._open_image)
            self.cards[name] = card
            self.grid.addWidget(card, i // 3, i % 3)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setWidget(grid_host)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        v.addWidget(scroll, 1)

        row = QHBoxLayout()
        self.back = QPushButton("←  Back to setup")
        self.back.clicked.connect(self.back_requested)
        self.open_folder = QPushButton("Open folder")
        self.open_folder.setToolTip("Open the project folder in your file browser")
        self.open_folder.clicked.connect(lambda: self._open(self.project.folder))
        self.copy_path = QPushButton("Copy path")
        self.copy_path.setToolTip("Copy the project folder path, to paste into your app's file dialog")
        self.copy_path.clicked.connect(
            lambda: QGuiApplication.clipboard().setText(str(self.project.folder.resolve())))
        self.instructions = QPushButton("Open INSTRUCTIONS.txt")
        self.instructions.clicked.connect(lambda: self._open(self.project.folder / "INSTRUCTIONS.txt"))
        self.next = QPushButton("Next: render  →")
        self.next.setObjectName("primary")
        self.next.clicked.connect(self.next_requested)
        row.addWidget(self.back)
        row.addStretch()
        for b in (self.open_folder, self.copy_path, self.instructions, self.next):
            row.addWidget(b)
        v.addLayout(row)
        self._set_running(False)

    # ------------------------------------------------------------------ state
    def show_project(self, project: Project):
        self.project = project
        self.refresh()

    def refresh(self):
        p = self.project
        if p is None or self.running:
            return
        done = p.generated
        for b in (self.open_folder, self.copy_path, self.instructions, self.next):
            b.setEnabled(done)
        if not done:
            self._banner("", None)
            self.summary.setText("<p style='color:#999'>No images yet. Go to Setup and press "
                                 "<b>Generate images</b>.</p>")
            for c in self.cards.values():
                c.set_image(None)
            return
        if not p.config_matches_generated():
            self._banner("⚠ The settings in Setup differ from the ones these images were "
                         "generated with. Generate again to apply them.", WARN)
        else:
            self._banner("", None)
        self._show_summary(p.manifest)
        for name, card in self.cards.items():
            try:
                card.set_image(exr_thumbnail(p.folder / f"{name}.exr", p.manifest))
            except Exception:
                card.set_image(None)

    @property
    def running(self) -> bool:
        return self.worker is not None

    def _show_summary(self, m: dict):
        sp, lat = m["input_space"], m["lattice"]
        warns = "".join(f"<br><span style='color:{WARN.name()}'>⚠ {w}</span>"
                        for w in m.get("warnings", []))
        self.summary.setText(
            f"<p style='color:{OK.name()}'><b>✓ {len(m['files'])} images in "
            f"{self.project.folder}</b></p>"
            f"{sp['name']} → {m['output_space']} · {m['canvas']['width']}×{m['canvas']['height']} px · "
            f"{lat['size']}³ lattice · {m['pixel_type']} EXR · generated {m['created']}{warns}"
            f"<br><br><b>Next:</b> load each EXR in the black box <b>as {sp['name']}</b> (no other "
            f"input transform), render at the same size and save the results to "
            f"<code>outputs/</code> with the same names. Double-click a thumbnail to open the file.")

    def _banner(self, text: str, color):
        self.banner.setVisible(bool(text))
        self.banner.setText(text)
        if color is not None:
            self.banner.setStyleSheet(f"color:{color.name()}; padding:6px; "
                                      f"border:1px solid {color.name()}; border-radius:4px;")

    # ------------------------------------------------------------------ generation
    def start(self, cfg: DiagConfig):
        if self.running:
            return
        self._set_running(True)
        self.summary.setText("")
        self._banner("", None)
        for c in self.cards.values():
            c.set_image(None)
        self.worker = Worker(generate, cfg)
        s = self.worker.signals
        s.progress.connect(guarded(self, self._on_progress))
        s.finished.connect(guarded(self, self._on_finished))
        s.failed.connect(guarded(self, self._on_failed))
        s.cancelled.connect(guarded(self, lambda: self._banner("Generation cancelled.", WARN)))
        s.done.connect(guarded(self, self._on_done))
        self.worker.start()

    def _cancel(self):
        if self.worker:
            self.worker.cancel()
            self.message.setText("cancelling…")

    def _on_progress(self, f: float, msg: str):
        self.progress.setValue(int(f * 1000))
        self.message.setText(msg)

    def _on_finished(self, result):
        self.project.set_generated(result.manifest)
        self.generated.emit(result.manifest)

    def _on_failed(self, msg: str):
        self._banner(f"✗ Generation failed: {msg}", ERR)

    def _on_done(self):
        self.worker = None
        self._set_running(False)
        self.refresh()

    def _set_running(self, on: bool):
        self.progress_row.setVisible(on)
        self.back.setEnabled(not on)
        if on:
            self.progress.setValue(0)
            self.message.setText("starting…")

    # ------------------------------------------------------------------ helpers
    def _open(self, path):
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            QMessageBox.information(self, "Lutty", f"Could not open {path}")

    def _open_image(self, name: str):
        if self.project and self.project.generated:
            self._open(self.project.folder / f"{name}.exr")
