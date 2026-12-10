import pytest

from lutty.analysis import FAIL, PASS, SKIP, WARN
from lutty.analyze import run

SCENARIOS = {
    # name: (sim options, format, {test: status}, verdict prefix)
    "clean": ({}, "png16", {"geometry": PASS, "files": PASS, "determinism": PASS,
                            "spatial": PASS, "content": PASS, "range": PASS},
              "LUT-REPRESENTABLE -"),
    "noise": ({"noise": 0.002}, "png16", {"determinism": WARN, "spatial": PASS,
                                          "content": PASS, "range": PASS},
              "LUT-REPRESENTABLE (colour part only)"),
    "sharpen": ({"sharpen": 0.5}, "png16", {"spatial": FAIL, "content": PASS},
                "LUT-REPRESENTABLE (colour part only)"),
    "autoexp": ({"auto_exposure": True}, "png16", {"content": FAIL, "spatial": PASS},
                "NOT FULLY"),
    "flip": ({"flip": True}, "png16", {"geometry": FAIL}, "CANNOT ANALYSE"),
    "shift1": ({"shift": 1}, "png16", {"geometry": FAIL}, "CANNOT ANALYSE"),
    "png8": ({}, "png8", {"output_format": WARN, "spatial": PASS}, "LUT-REPRESENTABLE -"),
    "hirange": ({"highlight_range": True}, "png16", {"range": WARN}, "LUT-REPRESENTABLE -"),
    "exr": ({}, "exr", {"output_format": PASS, "determinism": PASS}, "LUT-REPRESENTABLE -"),
}


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_scenario(diag, render, scenario):
    opts, fmt, expected, verdict = SCENARIOS[scenario]
    out = render(f"{scenario}_{fmt}", fmt, **opts)
    rep = run(diag, outputs=out, write_files=False)
    got = {t.name: t.status for t in rep.tests}
    for name, status in expected.items():
        assert got[name] == status, f"{scenario}: {name} is {got[name]}\n{rep.text()}"
    assert rep.verdict.startswith(verdict), rep.verdict


def test_swapped_slots(diag, render):
    out = render("clean")
    files = {"03_lattice_shuffled": out / "04_surround_bright.png",
             "04_surround_bright": out / "03_lattice_shuffled.png"}
    rep = run(diag, outputs=out, files=files, write_files=False)
    assert rep.test("files").status == FAIL
    assert rep.verdict.startswith("CHECK FILES")


def test_partial_outputs(diag, render, tmp_path):
    src = render("clean")
    rep = run(diag, files={"01_lattice": src / "01_lattice.png"}, outputs=tmp_path,
              write_files=False)
    assert rep.test("spatial").status == SKIP
    assert rep.verdict.startswith("PROBABLY")
    assert len(rep.missing) == 5


def test_writes_report(diag, render, tmp_path):
    rep = run(diag, outputs=render("clean"), report_dir=tmp_path)
    for f in ("report.txt", "report.json", "ramps_plot.png", "lattice_01.npy"):
        assert (tmp_path / f).is_file()
    cube = next(tmp_path.glob("*.cube")).read_text(encoding="utf-8").splitlines()
    assert "LUT_3D_SIZE 17" in cube
    assert len([l for l in cube if l and l[0].isdigit()]) == 17 ** 3


def test_lut_size_estimate_is_honest(diag, render):
    """The analyser's error estimate must be in the same ballpark as reality."""
    rep = run(diag, outputs=render("clean"), write_files=False)
    acc = rep.test("lut_accuracy")
    assert acc.data["recommended_size"] in (17, 33, 65)
    assert acc.data["size_estimate"]["convergence_rate"]["p99"] <= 2.0
