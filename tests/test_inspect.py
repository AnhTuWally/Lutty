import numpy as np
import pytest

from lutty import inspect as I
from lutty.analyze import run, space_from_manifest
from lutty.diag import load_manifest
from lutty.images import load_image


@pytest.fixture(scope="module")
def m(diag):
    return load_manifest(diag)


def test_unshuffle_restores_lattice_order(diag, m):
    perm = np.load(diag / m["shuffle"]["file"])
    a, _ = load_image(diag / "01_lattice.exr")
    s, _ = load_image(diag / "03_lattice_shuffled.exr")
    u = I.unshuffle(s, m, perm)
    xs, ys = I.layout(m).positions()
    assert np.array_equal(u[ys, xs], a[ys, xs])


def test_pixel_map_and_describe_lattice(diag, m):
    perm = np.load(diag / m["shuffle"]["file"])
    a, _ = load_image(diag / "01_lattice.exr")
    s, _ = load_image(diag / "03_lattice_shuffled.exr")
    xs, ys = I.layout(m).positions()
    n = m["lattice"]["size"]
    for idx in (0, 5, n ** 3 // 2, n ** 3 - 1):
        info = I.describe_pixel(m, "01_lattice", int(xs[idx]), int(ys[idx]))
        assert info.region == "lattice" and info.lattice_index == idx
        np.testing.assert_allclose(info.input_value, a[ys[idx], xs[idx]], rtol=1e-3, atol=1e-6)
    pm = I.pixel_map(m, perm)
    k = 123
    info = I.describe_pixel(m, "03_lattice_shuffled", int(xs[k]), int(ys[k]), pm)
    assert info.lattice_index == perm[k]
    np.testing.assert_allclose(info.input_value, s[ys[k], xs[k]], rtol=1e-3, atol=1e-6)


def test_describe_other_regions(diag, m):
    r = m["ramps"]
    b = r["bands"][4]
    img, _ = load_image(diag / "06_ramps.exr")
    x, y = r["x0"] + 100, b["y"] + 2
    info = I.describe_pixel(m, "06_ramps", x, y)
    assert info.region == "ramp" and info.ramp_band == 4 and info.ramp_sample == 100
    np.testing.assert_allclose(info.input_value, img[y, x], rtol=1e-3, atol=1e-6)
    assert I.describe_pixel(m, "06_ramps", 10, 10).region == "marker"
    assert I.describe_pixel(m, "04_surround_bright", 5, 270).text == "bright surround"
    assert I.describe_pixel(m, "01_lattice", -1, 0).region == "outside"
    lay = I.layout(m)
    assert I.describe_pixel(m, "01_lattice", lay.x0 - 3, lay.y0).region == "guard"


def test_display_and_heatmap(diag, m):
    img, _ = load_image(diag / "01_lattice.exr")
    for mode in I.VIEW_MODES:
        for ch in I.CHANNELS:
            d = I.to_display(img, mode, 1.0, 1.0, ch, m)
            assert d.shape == img.shape and d.dtype == np.uint8
    d = I.to_display(img, "raw", channel="r")
    assert np.array_equal(d[..., 0], d[..., 1])
    diff = np.array([[0.0, 1 / 1023, 10 / 1023]], np.float32)
    h = I.heatmap(diff, 10)
    assert tuple(h[0, 0]) == (0, 0, 0) and tuple(h[0, 2]) == (255, 255, 255)
    with pytest.raises(ValueError):
        I.abs_diff(img, img[1:])


def test_ramp_prediction_matches_clean_box(diag, render, m, tmp_path):
    out = render("clean")
    rep = run(diag, out, report_dir=tmp_path, write_files=False)
    img, _ = load_image(out / "06_ramps.png")
    rd = I.ramp_data(img, m, rep.lattice)
    assert set(rd.rows) == {b["index"] for b in m["ramps"]["bands"]}
    worst = 0.0
    for k, rows in rd.rows.items():
        p = rd.predicted[k]
        assert np.isnan(p[~rd.inside]).all()
        worst = max(worst, np.abs(p[rd.inside] - rows[rd.inside]).max())
    # same numbers as the analysis' own off-lattice check
    assert worst == pytest.approx(rep.test("lut_accuracy").data["ramp_check"]["max"], rel=1e-6)
    assert I.band_label(m["ramps"]["bands"][0]).startswith("Neutral")
