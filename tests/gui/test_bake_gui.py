import json

import pytest

from lutty.diag import DiagConfig, generate
from lutty.simulate import SimOptions, render_folder

from .test_render_analyse import analyse, wait_checked


@pytest.fixture
def ready(window, qtbot, tmp_path):
    folder = tmp_path / "proj"
    generate(DiagConfig(out_dir=folder, width=960, height=540, lattice_size=9, preview=False))
    render_folder(folder, options=SimOptions(seed=1))
    window.open_project(str(folder))
    wait_checked(qtbot, window, 6)
    return folder


def do_bake(qtbot, window):
    with qtbot.waitSignal(window.bake.baked, timeout=300000):
        window.bake.start()
    qtbot.waitUntil(lambda: not window.bake.running, timeout=10000)


def test_bake_page_flow(window, qtbot, ready):
    b = window.bake
    window.go("bake")
    assert "Not analysed yet" in b.analysis.text()
    assert b.bake_btn.isEnabled() and not b.open_dir.isEnabled()
    assert b.command.edit.text().startswith("lutty-bake ")
    assert "--size" not in b.command.edit.text()                 # captured size = default
    assert b.name.placeholderText() == "acescg_to_rec709_9"
    analyse(qtbot, window)
    window.go("bake")
    assert "LUT-REPRESENTABLE" in b.analysis.text() and "LUT accuracy" in b.analysis.text()
    assert "3D needed" in b.type_hint.text()

    do_bake(qtbot, window)
    r = b.result
    assert r["lut"]["size"] == 9 and len(r["files"]) == 5
    assert all((ready / "bake" / n).is_file() for n in
               ("acescg_to_rec709_9.cube", "acescg_to_rec709_9.clf"))
    assert "Bake  " in window.steps.item(4).text() and "soon" not in window.steps.item(4).text()
    assert "Accuracy against the black box" in b.details.toHtml()
    assert "OCIOFileTransform" in b.howto.toPlainText()
    assert b.ramps_view.isEnabled() and not b.stale.isVisibleTo(b)
    # the viewer gets the LUT-applied ramps and compares them with the box
    window.show_in_viewer("lut_ramps")
    v = window.viewer
    assert v.a_combo.currentData() == "out:06_ramps" and v.b_combo.currentData() == "lut:06_ramps"
    assert v.diff is not None and v.canvas.scale > 0.9
    # settings are remembered per project
    st = json.loads((ready / "lutty_gui.json").read_text())
    assert st["bake"]["last"].endswith("acescg_to_rec709_9_bake.json")


def test_bake_settings_overwrite_and_reopen(window, qtbot, ready):
    b = window.bake
    window.go("bake")
    b.t1d.setChecked(True)
    b._type_changed()
    assert b.size.currentData() == 4096 and b.name.placeholderText().endswith("_1d4096")
    b.t3d.setChecked(True)
    b._type_changed()
    b.size.setCurrentIndex(b.size.findData(17))
    assert "--size 17" in b.command.edit.text()
    b.fmt["clf"].setChecked(False)
    b.name.setText("a/b")
    assert not b.bake_btn.isEnabled() and b.settings_error.isVisibleTo(b)
    b.name.setText("mine")
    assert b.bake_btn.isEnabled()
    do_bake(qtbot, window)
    assert [f.rsplit("/", 1)[-1].rsplit("\\", 1)[-1] for f in b.result["files"]][:1] == ["mine.cube"]
    assert not (ready / "bake" / "mine.clf").exists()

    asked = []
    b.confirm = lambda *a: asked.append(a) or False            # refuse the overwrite
    b.start()
    assert asked and not b.running
    b.confirm = lambda *a: True
    do_bake(qtbot, window)

    # reopen: settings and the last result come back
    window.close_project()
    window.open_project(str(ready))
    assert b.size.currentData() == 17 and b.name.text() == "mine"
    assert not b.fmt["clf"].isChecked()
    assert b.result is not None and b.result["lut"]["size"] == 17
    assert b.current_lut() is not None and b.current_lut().size == 17


def test_own_image_check(window, qtbot, ready):
    b = window.bake
    window.go("bake")
    assert not b.apply_btn.isEnabled()                          # nothing baked yet
    do_bake(qtbot, window)
    b.own_image.setText(str(ready / "06_ramps.exr"))
    assert b.apply_btn.isEnabled() and not b.own_view.isEnabled()
    b.own_render.setText(str(ready / "outputs" / "06_ramps.png"))
    b.apply_own()
    qtbot.waitUntil(lambda: b.worker is None, timeout=60000)
    assert b.check["diff"] is not None and "LUT vs box" in b.own_status.text()
    assert b.own_output().is_file() and b.own_view.isEnabled()
    window.show_in_viewer("lut_own")
    v = window.viewer
    assert v.a_combo.currentData() == "ref:own" and v.b_combo.currentData() == "lut:own"
    v._hover(10, 10)                                            # own images: no diagnostic info
    assert "x    10" in v.readout.text()


def test_bake_error_is_shown(window, qtbot, ready):
    b = window.bake
    window.go("bake")
    (ready / "outputs" / "01_lattice.png").unlink()
    (ready / "outputs" / "06_ramps.png").write_bytes(b"not an image")
    window.render.rescan()
    window.go("bake")
    assert not b.bake_btn.isEnabled()                           # 3D needs 01
    b.t1d.setChecked(True)
    b._type_changed()
    assert b.bake_btn.isEnabled()
    b.start()
    qtbot.waitUntil(lambda: not b.running, timeout=60000)
    assert "Bake failed" in b.status.text() and b.result is None
