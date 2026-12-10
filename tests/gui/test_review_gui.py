import json

import pytest

from lutty.diag import DiagConfig, generate
from lutty.simulate import SimOptions, render_folder

from ..test_review import frames
from .test_bake_gui import do_bake
from .test_render_analyse import wait_checked


@pytest.fixture
def baked(window, qtbot, tmp_path):
    folder = tmp_path / "proj"
    generate(DiagConfig(out_dir=folder, width=960, height=540, lattice_size=9, preview=False))
    render_folder(folder, options=SimOptions(seed=1))
    window.open_project(str(folder))
    wait_checked(qtbot, window, 6)
    window.go("bake")
    do_bake(qtbot, window)
    return folder


def run_review(qtbot, window):
    with qtbot.waitSignal(window.review.reviewed, timeout=120000):
        window.review.start()
    qtbot.waitUntil(lambda: not window.review.running, timeout=10000)


def test_review_flow(window, qtbot, baked, tmp_path):
    rv = window.review
    window.bake.review_btn.click()
    assert window.current_step() == "review"
    assert rv.lut_path().name == "acescg_to_rec709_9.cube"
    assert not rv.run_btn.isEnabled()                          # no pairs yet
    bdir, adir = frames(tmp_path)
    rv.drop_paths([adir, bdir])                                 # order does not matter...
    assert [(p.before.name, p.after.name) for p in rv.pairs] == [
        ("shot010.0001.exr", "shot010_box.0001.png"), ("shot020.0001.exr", "shot020_box.0001.png")]
    rv.drop_paths([adir, bdir])                                 # ...and no duplicates
    assert len(rv.pairs) == 2 and rv.table.rowCount() == 2
    assert rv.run_btn.isEnabled() and rv.command.edit.text().startswith("lutty-review ")

    run_review(qtbot, window)
    r = rv.result
    assert len(r["pairs"]) == 2 and rv.table.item(0, 3).text()
    assert rv.report_path().is_file() and rv.open_report.isEnabled()
    assert "Review  " in window.steps.item(5).text()
    rv.table.selectRow(1)
    assert "shot020_0001" in rv.pair_stats.text()
    assert not rv.thumbs["diff"].pixmap().isNull()
    window.show_in_viewer("review_diff")
    v = window.viewer
    assert v.a_combo.currentData() == "ref:review" and v.b_combo.currentData() == "lut:review"
    assert v.diff is not None and "max" in v.stats.text()
    assert "After  shot020_box.0001.png" in v.a_combo.currentText()

    # export the report somewhere else (to send it)
    dest = tmp_path / "send" / "r.html"
    rv.ask_save_file = lambda *a: str(dest)
    rv.export_dialog()
    assert dest.is_file() and dest.read_text().count("data:image/png") == 8

    # changing the pairs marks the result stale; state survives a reopen
    rv.table.selectRow(0)
    rv.swap_selected()
    assert "changed since" in rv.summary.text()
    rv.swap_selected()
    window.close_project()
    window.open_project(str(baked))
    assert len(rv.pairs) == 2 and rv.result is not None
    st = json.loads((baked / "lutty_gui.json").read_text())
    assert st["review"]["last"].endswith("review.json")


def test_add_pair_dialogs_and_errors(window, qtbot, baked, tmp_path):
    rv = window.review
    window.go("review")
    bdir, adir = frames(tmp_path)
    answers = iter([str(bdir / "shot010.0001.exr"), str(adir / "shot010_box.0001.png")])
    rv.ask_open_file = lambda *a: next(answers)
    rv.add_pair_dialog()
    assert len(rv.pairs) == 1
    for n in ("x.png", "y.png"):
        (tmp_path / n).write_bytes(b"")
    rv.drop_paths([tmp_path / "x.png", tmp_path / "y.png"])    # names say nothing
    assert "Guessed" in rv.note.text() and len(rv.pairs) == 2
    (tmp_path / "y.png").unlink()
    rv.refresh()
    assert not rv.run_btn.isEnabled() and "not found" in rv.run_btn.toolTip()
    rv.remove_selected()
    assert len(rv.pairs) == 1 and rv.run_btn.isEnabled()
    rv.add_pairs([__import__("lutty.review", fromlist=["Pair"]).Pair(
        bdir / "shot010.0001.exr", baked / "06_ramps.exr", "bad")])
    run_review(qtbot, window)
    assert rv.table.item(1, 3).text() == "✗ error"
    rv.table.selectRow(1)
    assert "sizes differ" in rv.pair_stats.text()
    assert not rv.view_btn.isEnabled()
    rv.clear_pairs()
    assert rv.table.rowCount() == 0 and not rv.run_btn.isEnabled()
