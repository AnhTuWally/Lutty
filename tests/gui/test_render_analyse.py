import json
import shutil
import time

import pytest

from lutty.diag import NAMES, DiagConfig, generate
from lutty.simulate import SimOptions, render_folder


@pytest.fixture
def project(tmp_path):
    folder = tmp_path / "proj"
    generate(DiagConfig(out_dir=folder, width=960, height=540, lattice_size=9, preview=False))
    return folder


def wait_checked(qtbot, window, n):
    r = window.render

    def done():
        r.rescan()
        c = r.counts()
        return c["checked"] >= n and c["checking"] == 0
    qtbot.waitUntil(done, timeout=120000)


def analyse(qtbot, window):
    with qtbot.waitSignal(window.analyse.analysed, timeout=300000):
        window.start_analysis()
    qtbot.waitUntil(lambda: not window.analyse.running, timeout=10000)


def test_render_pickup_and_analyse(window, qtbot, project):
    window.open_project(str(project))
    window.go("render")
    assert window.render.counts()["present"] == 0
    assert not window.render.analyse.isEnabled()
    render_folder(project, options=SimOptions(seed=1))       # renders appear in outputs/
    wait_checked(qtbot, window, 6)
    c = window.render.counts()
    assert c == {"present": 6, "checked": 6, "ok": 6, "warn": 0, "fail": 0, "checking": 0}
    assert "6/6  ✓" in window.steps.item(2).text()
    assert window.render.analyse.isEnabled()

    analyse(qtbot, window)
    a = window.analyse
    assert window.current_step() == "analyse"
    assert a.report["verdict"].startswith("LUT-REPRESENTABLE -")
    assert a.tree.topLevelItemCount() == len(a.report["tests"])
    assert "Analyse  ✓" in window.steps.item(3).text()
    assert not a.stale.isVisibleTo(a)
    assert (project / "analysis" / "report.json").is_file()

    # a render changes after the analysis -> stale warning
    time.sleep(0.05)
    shutil.copy(project / "outputs" / "01_lattice.png", project / "outputs" / "tmp.png")
    (project / "outputs" / "tmp.png").replace(project / "outputs" / "01_lattice.png")
    a.refresh()
    assert a.stale.isVisibleTo(a) and "newer render" in a.stale.text()

    # reopening shows the saved report
    window.close_project()
    window.open_project(str(project))
    assert window.analyse.report is not None


def test_problem_box_explained(window, qtbot, project):
    render_folder(project, options=SimOptions(seed=1, sharpen=0.6))
    window.open_project(str(project))
    wait_checked(qtbot, window, 6)
    analyse(qtbot, window)
    a = window.analyse
    assert a.report["verdict"].startswith("LUT-REPRESENTABLE (colour part only)")
    item = a.tree.currentItem()                            # first failing test pre-selected
    t = item.data(0, 256)
    assert t["name"] == "spatial" and t["status"] == "FAIL"
    assert "What to do" in a.explain.toHtml()
    assert "Analyse  ⚠" in window.steps.item(3).text()


def test_manual_assignment_persists(window, qtbot, project, tmp_path):
    elsewhere = tmp_path / "renders"
    render_folder(project, elsewhere, SimOptions(seed=1))
    window.open_project(str(project))
    r = window.render
    r._slot_dropped("03_lattice_shuffled", elsewhere / "03_lattice_shuffled.png")
    wait_checked(qtbot, window, 1)
    assert r.slots["03_lattice_shuffled"].status == "ok"
    assert r.slots["03_lattice_shuffled"].manual.isVisibleTo(r.slots["03_lattice_shuffled"])
    state = json.loads((project / "lutty_gui.json").read_text(encoding="utf-8"))
    assert "03_lattice_shuffled" in state["assignments"]

    window.close_project()
    window.open_project(str(project))
    wait_checked(qtbot, window, 1)
    assert window.render.assigned["03_lattice_shuffled"] == elsewhere / "03_lattice_shuffled.png"
    window.render._clear_manual("03_lattice_shuffled")
    assert "03_lattice_shuffled" not in window.render.assigned


def test_wrong_slot_and_same_file(window, qtbot, project, tmp_path):
    src = tmp_path / "r"
    render_folder(project, src, SimOptions(seed=1))
    window.open_project(str(project))
    r = window.render
    r._slot_dropped("01_lattice", src / "06_ramps.png")            # wrong content
    r._slot_dropped("03_lattice_shuffled", src / "04_surround_bright.png")
    r._slot_dropped("04_surround_bright", src / "04_surround_bright.png")  # same file twice
    wait_checked(qtbot, window, 3)
    assert r.slots["01_lattice"].status == "fail"
    assert "06_ramps" in r.slots["01_lattice"].messages.text()
    assert r.slots["04_surround_bright"].status == "fail"
    assert "same file" in r.slots["04_surround_bright"].messages.text()
    assert "✗" in window.steps.item(2).text()


def test_drop_many_files_assigns_by_content(window, qtbot, project, tmp_path):
    src = tmp_path / "r"
    render_folder(project, src, SimOptions(seed=1))
    renamed = []
    for i, n in enumerate(NAMES):
        p = tmp_path / f"shot_v{i}.png"
        shutil.copy(src / f"{n}.png", p)
        renamed.append(p)
    window.open_project(str(project))
    window.render.assign_files(renamed)
    qtbot.waitUntil(lambda: len(window.render.assigned) == 6, timeout=120000)
    wait_checked(qtbot, window, 6)
    assert window.render.counts()["ok"] == 6


def test_checklist_and_hints_persist(window, project):
    window.open_project(str(project))
    r = window.render
    assert "acescg" in r.checklist[0].text() and "960×540" in r.checklist[1].text()
    r.checklist[2].setChecked(True)
    r.app.setCurrentText("Unreal Engine")
    assert "Manual" in r.hints.toPlainText()
    window.close_project()
    window.open_project(str(project))
    assert window.render.checklist[2].isChecked()
    assert window.render.app.currentText() == "Unreal Engine"


def test_analyse_command_lists_only_explicit_files(window, qtbot, project, tmp_path):
    render_folder(project, options=SimOptions(seed=1))
    other = tmp_path / "elsewhere.png"
    shutil.copy(project / "outputs" / "06_ramps.png", other)
    window.open_project(str(project))
    window.render._slot_dropped("06_ramps", other)
    wait_checked(qtbot, window, 6)
    window.analyse.refresh()
    cmd = window.analyse.command.edit.text()
    assert cmd.count("--file") == 1 and "06_ramps=" in cmd


def test_slot_grid_reflows(window, project):
    window.open_project(str(project))
    r = window.render
    r._reflow(1)
    assert r.grid.getItemPosition(r.grid.indexOf(r.slots["06_ramps"]))[:2] == (5, 0)
    r._reflow(3)
    assert r.grid.getItemPosition(r.grid.indexOf(r.slots["06_ramps"]))[:2] == (1, 2)


def test_reads_gui_state_written_before_rename(window, project):
    (project / "luter_gui.json").write_text(json.dumps({"app": "Houdini (COPs)"}), encoding="utf-8")
    window.open_project(str(project))
    assert window.render.app.currentText() == "Houdini (COPs)"
    assert (project / "lutty_gui.json").is_file()                # saved under the new name


def test_window_destroyed_while_checking(qtbot, project):
    """Checks still running when the window goes away must not touch deleted widgets
    (pytest-qt fails the test on any exception raised in the Qt event loop)."""
    from PySide6.QtCore import QThreadPool
    from PySide6.QtWidgets import QApplication

    from lutty.gui.main_window import MainWindow

    render_folder(project, options=SimOptions(seed=1))
    time.sleep(1.1)                                  # old enough to be checked right away
    w = MainWindow()
    w.confirm = lambda *a, **k: True
    w.open_project(str(project))
    assert w.render._workers                         # checks are running
    import shiboken6
    w.close()
    shiboken6.delete(w)                              # destroy the C++ widgets right now
    QThreadPool.globalInstance().waitForDone(30000)
    for _ in range(20):                              # deliver the workers' queued signals
        QApplication.processEvents()
