import numpy as np
import pytest
from PySide6.QtCore import QPointF, Qt

from lutty.diag import DiagConfig, generate
from lutty.gui.pages.viewer import PRESETS
from lutty.simulate import SimOptions, render_folder

from .test_render_analyse import analyse, wait_checked


@pytest.fixture
def analysed(window, qtbot, tmp_path):
    folder = tmp_path / "proj"
    generate(DiagConfig(out_dir=folder, width=960, height=540, lattice_size=9, preview=False))
    render_folder(folder, options=SimOptions(seed=1, sharpen=0.6))
    window.open_project(str(folder))
    wait_checked(qtbot, window, 6)
    analyse(qtbot, window)
    return folder


def test_presets_and_difference(window, analysed):
    v = window.viewer
    window.go("viewer")
    later = {"lut_ramps", "review"}                         # need a bake / a review
    assert all(b.isEnabled() for k, b in v.preset_buttons.items() if k not in later)
    assert not any(b.isEnabled() for k, b in v.preset_buttons.items() if k in later)
    v.show_preset("determinism")
    assert v.current_mode() == "diff" and v.diff is not None
    assert v.diff[v.diff_mask].max() == 0                  # sim box is deterministic
    assert "max 0.00" in v.stats.text()
    v.show_preset("spatial")                               # sharpening box
    assert v.diff[v.diff_mask].max() * 1023 > 5
    assert v.canvas.a is not None and v.canvas.a.width() == 960


def test_unshuffled_render_lines_up(window, analysed):
    """Un-shuffling 03 of a *non*-spatial box must match 01 exactly - checked on inputs."""
    from lutty import inspect as I
    from lutty.diag import load_manifest
    from lutty.images import load_image
    m = load_manifest(analysed)
    a, _ = load_image(analysed / "01_lattice.exr")
    s, _ = load_image(analysed / "03_lattice_shuffled.exr")
    u = I.unshuffle(s, m, np.load(analysed / "shuffle_permutation.npy"))
    mask = I.pixel_map(m) >= 0
    assert np.array_equal(a[mask], u[mask])


def test_readout_and_controls(window, analysed, qtbot):
    v = window.viewer
    window.go("viewer")
    v.show_preset("input_vs_render")
    assert v.canvas.wipe_on
    from lutty import inspect as I
    xs, ys = I.layout(window.project.manifest).positions()
    v._hover(int(xs[10]), int(ys[10]))                  # left of the wipe: A = input
    t = v.readout.text()
    assert "lattice #10" in t and t.count("\n") == 2
    v._hover(-1, -1)
    assert v.readout.text().strip() == ""
    # exposure / channel / view changes redraw without errors
    v.exposure.setValue(20)
    v.channels.button(1).click()
    v.view.setCurrentIndex(3)
    qtbot.wait(60)
    assert v.exposure_label.text() == "+2.0 st"
    v.swap()
    assert v.a_combo.currentData() == "out:01_lattice"


def test_canvas_zoom_and_wipe(window, analysed, qtbot):
    v = window.viewer
    window.resize(1200, 800)
    window.go("viewer")
    v.show_preset("ramps")
    c = v.canvas
    c.actual_size()
    assert c.scale == 1.0
    c.zoom_to(4, QPointF(10, 10))
    x, y = c.to_image(QPointF(10, 10))
    c.zoom_to(8, QPointF(10, 10))
    assert c.to_image(QPointF(10, 10)) == (x, y)           # zoom keeps the point under the cursor
    c.fit()
    assert c.scale < 1.5
    wx = c._wipe_x()
    qtbot.mousePress(c, Qt.MouseButton.LeftButton, pos=QPointF(wx, 50).toPoint())
    qtbot.mouseMove(c, QPointF(wx - 100, 50).toPoint())
    qtbot.mouseRelease(c, Qt.MouseButton.LeftButton, pos=QPointF(wx - 100, 50).toPoint())
    assert c.wipe < 0.5


def test_analyse_show_me_and_ramp_plot(window, analysed):
    a = window.analyse
    window.go("analyse")
    t = a.tree.currentItem().data(0, 256)
    assert t["name"] == "spatial"
    assert a.show_btn.isVisibleTo(a)
    a._show_me()
    assert window.current_step() == "viewer"
    assert window.viewer.b_combo.currentData() == PRESETS["spatial"][1]

    rp = a.ramp_plot
    assert rp is not None and rp.band.count() == 10
    c = rp.curves()
    assert c["measured"].shape == (len(c["u"]), 3)
    assert np.isnan(c["error"][~rp.data.inside]).all()
    rp.band.setCurrentIndex(3)
    assert rp.curves()["measured"] is rp.data.rows[3]


def test_lattice_presets_zoom_to_lattice(window, analysed):
    window.resize(1200, 800)
    window.go("viewer")
    v = window.viewer
    v.show_preset("bright")
    assert v.canvas.scale > 2                                # 9^3 lattice is tiny at fit
    v.show_preset("input_vs_render")
    fit = v.canvas.scale
    assert fit < 1.5
    v.show_preset("ramps")                                   # zoomed to the ramp bands
    assert fit < v.canvas.scale < 2
