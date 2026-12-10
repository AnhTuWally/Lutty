"""Main window: step sidebar + page stack, menus, project handling."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
                               QMainWindow, QMessageBox, QStackedWidget, QVBoxLayout, QWidget)

from .. import __version__
from ..errors import LuttyError
from . import help_text as H
from .pages.analyse import AnalysePage, verdict_level
from .pages.bake import BakePage
from .pages.generate import GeneratePage
from .pages.render import RenderPage
from .pages.review import ReviewPage
from .pages.viewer import ViewerPage
from .pages.setup import SetupPage
from .pages.welcome import WelcomePage
from .project import Project, add_recent, recent_projects

STEPS = [("setup", "① Setup"), ("generate", "② Generate"), ("render", "③ Render"),
         ("analyse", "④ Analyse"), ("bake", "⑤ Bake"), ("review", "⑥ Review"),
         ("viewer", "🔍 Viewer")]


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.project: Optional[Project] = None
        self.setWindowTitle("Lutty")
        self.resize(1360, 860)
        self._build()
        self._build_menus()
        self._show_welcome()

    # ------------------------------------------------------------------ UI
    def _build(self):
        central = QWidget()
        h = QHBoxLayout(central)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        side = QWidget(objectName="sidebar")
        sv = QVBoxLayout(side)
        sv.setContentsMargins(10, 14, 10, 10)
        self.project_label = QLabel(wordWrap=True)
        self.project_label.setObjectName("projectLabel")
        sv.addWidget(self.project_label)
        self.steps = QListWidget(objectName="steps")
        self.steps.setIconSize(QSize(0, 0))
        for key, label in STEPS:
            it = QListWidgetItem(label)
            it.setData(Qt.ItemDataRole.UserRole, key)
            it.setSizeHint(QSize(180, 38))
            self.steps.addItem(it)
        self.steps.currentRowChanged.connect(self._step_selected)
        sv.addWidget(self.steps, 1)
        side.setFixedWidth(210)
        h.addWidget(side)

        self.stack = QStackedWidget()
        self.welcome = WelcomePage()
        self.setup = SetupPage()
        self.generate = GeneratePage()
        self.render = RenderPage()
        self.analyse = AnalysePage(self.render.effective_files, self.render.outputs_dir)
        self.bake = BakePage(self.render.effective_files, self.render.outputs_dir)
        self.review = ReviewPage(lambda: self.bake.default_out())
        self.viewer = ViewerPage(self.render.effective_files,
                                 lambda: self.bake.viewer_sources() | self.review.viewer_sources())
        self.pages = {
            "setup": self.setup,
            "generate": self.generate,
            "render": self.render,
            "analyse": self.analyse,
            "bake": self.bake,
            "review": self.review,
            "viewer": self.viewer,
        }
        self.stack.addWidget(self.welcome)
        for page in self.pages.values():
            self.stack.addWidget(page)
        h.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        self.welcome.new_requested.connect(self.new_project_dialog)
        self.welcome.open_requested.connect(self.open_project_dialog)
        self.welcome.open_path.connect(self.open_project)
        self.setup.generate_requested.connect(self.start_generation)
        self.setup.config_changed.connect(self._setup_changed)
        self.generate.generated.connect(self._generated)
        self.generate.back_requested.connect(lambda: self.go("setup"))
        self.generate.next_requested.connect(lambda: self.go("render"))
        self.render.back_requested.connect(lambda: self.go("generate"))
        self.render.analyse_requested.connect(self.start_analysis)
        self.render.status_changed.connect(self._render_changed)
        self.analyse.back_requested.connect(lambda: self.go("render"))
        self.analyse.analysed.connect(lambda _: self._update_steps())
        self.analyse.view_requested.connect(self.show_in_viewer)
        self.analyse.next_requested.connect(lambda: self.go("bake"))
        self.bake.back_requested.connect(lambda: self.go("analyse"))
        self.bake.baked.connect(lambda _: self._update_steps())
        self.bake.view_requested.connect(self.show_in_viewer)
        self.bake.review_requested.connect(lambda: self.go("review"))
        self.review.back_requested.connect(lambda: self.go("bake"))
        self.review.reviewed.connect(lambda _: self._update_steps())
        self.review.view_requested.connect(self.show_in_viewer)

    def _build_menus(self):
        m = self.menuBar().addMenu("&File")
        a = QAction("&New project…", self, shortcut=QKeySequence.StandardKey.New)
        a.triggered.connect(self.new_project_dialog)
        m.addAction(a)
        a = QAction("&Open project…", self, shortcut=QKeySequence.StandardKey.Open)
        a.triggered.connect(self.open_project_dialog)
        m.addAction(a)
        self.recent_menu = m.addMenu("Open &recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent)
        self.close_action = QAction("&Close project", self)
        self.close_action.triggered.connect(self.close_project)
        m.addAction(self.close_action)
        m.addSeparator()
        a = QAction("&Quit", self, shortcut=QKeySequence.StandardKey.Quit)
        a.triggered.connect(self.close)
        m.addAction(a)
        m = self.menuBar().addMenu("&Help")
        a = QAction("&About Lutty", self)
        a.triggered.connect(lambda: QMessageBox.about(
            self, "About Lutty", f"<b>Lutty {__version__}</b><br>Build LUTs from black-box "
            "colour transforms by probing them with known images."))
        m.addAction(a)

    def _fill_recent(self):
        self.recent_menu.clear()
        items = recent_projects()
        for p in items:
            a = self.recent_menu.addAction(f"{p.name}  —  {p}")
            a.triggered.connect(lambda _=False, p=p: self.open_project(str(p)))
        if not items:
            self.recent_menu.addAction("No recent projects").setEnabled(False)

    # ------------------------------------------------------------------ navigation
    def go(self, key: str):
        row = next(i for i, (k, _) in enumerate(STEPS) if k == key)
        if self.steps.currentRow() == row:
            self._step_selected(row)          # no change signal when re-selecting the same row
        else:
            self.steps.setCurrentRow(row)

    def current_step(self) -> Optional[str]:
        if self.stack.currentWidget() is self.welcome:
            return None
        return next(k for k, p in self.pages.items() if p is self.stack.currentWidget())

    def _step_selected(self, row: int):
        if row < 0 or self.project is None:
            return
        key = STEPS[row][0]
        self.stack.setCurrentWidget(self.pages[key])
        if key == "generate":
            self.generate.refresh()
        elif key == "analyse":
            self.analyse.refresh()
        elif key == "bake":
            self.bake.refresh()
        elif key == "review":
            self.review.refresh()
        elif key == "viewer":
            self.viewer.refresh()

    def _show_welcome(self):
        self.welcome.refresh()
        self.stack.setCurrentWidget(self.welcome)
        self.steps.setEnabled(False)
        self.steps.setCurrentRow(-1)
        self.close_action.setEnabled(False)
        self.project_label.setText("<span style='color:#888'>No project</span>")
        self._update_steps()
        self.statusBar().showMessage("Create or open a project to start.")

    # ------------------------------------------------------------------ projects
    def ask_folder(self, title: str) -> Optional[str]:
        """Folder picker (separate method so tests can replace it)."""
        d = QFileDialog.getExistingDirectory(self, title)
        return d or None

    def confirm(self, title: str, text: str, ok: str = "Continue") -> bool:
        """Yes/no question (separate method so tests can replace it)."""
        box = QMessageBox(QMessageBox.Icon.Question, title, text, parent=self)
        yes = box.addButton(ok, QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        return box.clickedButton() is yes

    def error(self, text: str):
        QMessageBox.warning(self, "Lutty", text)

    def new_project_dialog(self):
        if not self._can_leave():
            return
        folder = self.ask_folder("New project - choose or create an empty folder")
        if not folder:
            return
        path = Path(folder)
        if (path / "manifest.json").exists():
            if self.confirm("Existing project", f"{path} already contains a lutty project.\n\n"
                            "Open it instead?", "Open it"):
                self.open_project(folder)
            return
        if any(path.iterdir()) and not self.confirm(
                "Folder not empty", f"{path} is not empty. lutty will add its files to it "
                "(nothing existing is deleted).", "Use this folder"):
            return
        self.new_project(folder)

    def open_project_dialog(self):
        if not self._can_leave():
            return
        folder = self.ask_folder("Open project - choose a lutty project folder")
        if folder:
            self.open_project(folder)

    def new_project(self, folder: str):
        try:
            self._set_project(Project.new(folder))
        except LuttyError as e:
            self.error(str(e))
            return
        self.go("setup")

    def open_project(self, folder: str):
        if not self._can_leave():
            return
        try:
            project = Project.open(folder)
        except LuttyError as e:
            self.error(str(e))
            return
        self._set_project(project)
        add_recent(project.folder)
        self.go("generate" if project.generated else "setup")

    def close_project(self):
        if not self._can_leave():
            return
        self.render.stop()
        self.project = None
        self._show_welcome()

    def _set_project(self, project: Project):
        self.project = project
        self.project_label.setText(f"<b>{project.name}</b><br>"
                                   f"<span style='color:#888'>{project.folder}</span>")
        self.setWindowTitle(f"Lutty — {project.name}")
        self.steps.setEnabled(True)
        self.close_action.setEnabled(True)
        self.setup.load_config(project.config, str(project.folder))
        self.generate.show_project(project)
        self.render.stop()
        if project.generated:
            self.render.show_project(project)
        self.analyse.show_project(project)
        self.bake.show_project(project)
        self.review.show_project(project)
        self.viewer.show_project(project)
        self.statusBar().showMessage(f"Project: {project.folder}")
        self._update_steps()

    def _can_leave(self) -> bool:
        if self.generate.running:
            self.error("Image generation is still running - wait for it or cancel it first.")
            return False
        if self.analyse.running:
            self.error("The analysis is still running - wait for it or cancel it first.")
            return False
        if self.bake.running:
            self.error("A bake is still running - wait for it or cancel it first.")
            return False
        if self.review.running:
            self.error("A review is still running - wait for it or cancel it first.")
            return False
        return True

    # ------------------------------------------------------------------ generation
    def start_generation(self):
        p = self.project
        if p is None or self.setup.plan is None:
            return
        p.config = self.setup.current_config()
        if p.generated and p.config_matches_generated() and not self.confirm(
                "Already generated", "The images were already generated with exactly these "
                "settings. Generate them again?", "Generate again"):
            return
        renders = p.output_files()
        if renders:
            if not self.confirm("Existing renders", H.REGENERATE_WITH_OUTPUTS.format(n=len(renders)),
                                "Move renders aside and regenerate"):
                return
            try:
                dest = p.move_outputs_aside()
            except OSError as e:
                self.error(f"Could not move the renders aside: {e}")
                return
            self.statusBar().showMessage(f"Previous renders moved to {dest}")
        self.go("generate")
        self.generate.start(p.config)

    def _generated(self, manifest):
        add_recent(self.project.folder)
        self.render.show_project(self.project)
        self.analyse.show_project(self.project)
        self.bake.show_project(self.project)
        self.review.show_project(self.project)
        self.viewer.show_project(self.project)
        self._update_steps()
        self.statusBar().showMessage(f"Generated {len(manifest['files'])} images in "
                                     f"{self.project.folder}")

    def _setup_changed(self):
        if self.project is not None:
            self.project.config = self.setup.current_config()
        self._update_steps()

    def show_in_viewer(self, preset: str):
        self.go("viewer")
        self.viewer.show_preset(preset)

    def start_analysis(self):
        self.go("analyse")
        self.analyse.start()

    def _render_changed(self):
        self._update_steps()
        if self.current_step() == "analyse":
            self.analyse.refresh()
        elif self.current_step() == "bake":
            self.bake.refresh()
        elif self.current_step() == "viewer":
            self.viewer.refresh()

    def _update_steps(self):
        p = self.project
        marks = {k: "" for k, _ in STEPS}
        if p is not None:
            marks["setup"] = "  ✓" if self.setup.plan is not None else "  ✗"
            if p.generated:
                marks["generate"] = "  ✓" if p.config_matches_generated() else "  ⚠"
                c = self.render.counts()
                if c["present"]:
                    sym = ("  ✗" if c["fail"] else "  ⚠" if c["warn"] else
                           "  ✓" if c["ok"] == 6 else "")
                    marks["render"] = f"  {c['present']}/6{sym}"
                r = self.analyse.report
                if r:
                    marks["analyse"] = {"ok": "  ✓", "warn": "  ⚠", "fail": "  ✗"}[
                        verdict_level(r["verdict"])]
                lv = self.bake.level()
                if lv:
                    marks["bake"] = {"ok": "  ✓", "warn": "  ⚠", "fail": "  ✗"}.get(lv, "  ✓")
            lv = self.review.level()
            if lv:
                marks["review"] = {"ok": "  ✓", "warn": "  ⚠", "fail": "  ✗"}.get(lv, "")
        for i, (key, label) in enumerate(STEPS):
            it = self.steps.item(i)
            it.setText(label + marks[key])
            it.setToolTip({"setup": "Settings for the probe images",
                           "generate": "Write the diagnostic images",
                           "render": "Bring the black box's renders back",
                           "analyse": "Analyse the renders",
                           "bake": "Bake the LUT (.cube / .clf) and check it against the box",
                           "review": "Compare the LUT with the box on your own before/after "
                                     "frames; export a report to send",
                           "viewer": "Look at the inputs and renders: exposure, channels, "
                                     "pixel values, A/B wipe, differences"}[key])

    # ------------------------------------------------------------------ close
    def closeEvent(self, e):
        busy = [w for w in (self.generate.worker, self.analyse.worker, self.bake.worker,
                            self.review.worker) if w is not None]
        if busy:
            if not self.confirm("Work in progress", "Images are still being generated, "
                                "analysed or baked. Cancel and quit?", "Cancel and quit"):
                e.ignore()
                return
            for w in busy:
                w.cancel()
            from PySide6.QtCore import QThreadPool
            QThreadPool.globalInstance().waitForDone(5000)
        e.accept()
