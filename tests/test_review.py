import json

import numpy as np
import pytest

from lutty import bake as B, review as R
from lutty.cli import review as review_cli
from lutty.errors import LuttyError
from lutty.images import load_image, write_image
from lutty.simulate import SimOptions, box


def frames(tmp_path, names=("shot010.0001", "shot020.0001"), after_fmt="{}_box"):
    """Before frames (ACEScg EXR) and the fake box's renders of them (16-bit PNG)."""
    rng = np.random.default_rng(3)
    bdir, adir = tmp_path / "before", tmp_path / "after"
    bdir.mkdir()
    adir.mkdir()
    for n in names:
        img = np.exp(rng.uniform(-5, 2, (60, 80, 3))).astype(np.float32) * 0.18
        write_image(bdir / f"{n}.exr", img, "half")
        img, _ = load_image(bdir / f"{n}.exr")
        stem, _, frame = n.partition(".")
        out = after_fmt.format(stem) + (f".{frame}" if frame else "")
        write_image(adir / f"{out}.png", box(img, SimOptions()), "uint16")
    return bdir, adir


def test_match_key_and_pairing(tmp_path):
    assert R.match_key("shot010_before.0001") == R.match_key("shot010_box.0001") == "shot010_0001"
    assert R.match_key("Plate-ACEScg") == "plate" == R.match_key("plate_render")
    bdir, adir = frames(tmp_path)
    (bdir / "extra.exr").write_bytes(b"")
    pairs, lone_b, lone_a = R.pair_folders(bdir, adir)
    assert [(p.before.name, p.after.name) for p in pairs] == [
        ("shot010.0001.exr", "shot010_box.0001.png"), ("shot020.0001.exr", "shot020_box.0001.png")]
    assert [p.name for p in lone_b] == ["extra.exr"] and lone_a == []
    with pytest.raises(LuttyError):
        R.pair_folders(tmp_path / "nope", adir)


def test_order_and_pair_files(tmp_path):
    p = R.order_pair(tmp_path / "a_box.exr", tmp_path / "a_plate.exr")
    assert p.before.name == "a_plate.exr" and not p.guessed
    p = R.order_pair(tmp_path / "a.png", tmp_path / "a.exr")          # EXR = scene-linear source
    assert p.before.name == "a.exr" and not p.guessed
    p = R.order_pair(tmp_path / "x.png", tmp_path / "y.png")
    assert p.guessed and p.before.name == "x.png"
    assert R.pair_files([tmp_path / "plate.exr", tmp_path / "plate_render.png",
                         tmp_path / "x.exr"])[0][0].after.name == "plate_render.png"
    files = [tmp_path / n for n in ("s1.exr", "s1_render.png", "s2_before.exr", "s2_after.tif",
                                    "lonely.exr", "notes.txt")]
    pairs, left = R.pair_files(files)
    assert [(p.before.name, p.after.name) for p in pairs] == [
        ("s1.exr", "s1_render.png"), ("s2_before.exr", "s2_after.tif")]
    assert [p.name for p in left] == ["lonely.exr"]


def test_review_run_and_report(diag, render, tmp_path):
    res = B.run(diag, outputs=render("clean"), write_files=False)
    bdir, adir = frames(tmp_path)
    pairs, _, _ = R.pair_folders(bdir, adir)
    pairs.append(R.Pair(bdir / "shot010.0001.exr", diag / "06_ramps.exr", "wrong_size"))
    pairs.append(R.Pair(bdir / "shot010.0001.exr", adir / "shot010_box.0001.png"))  # same name
    out = tmp_path / "rev"
    r = R.run(res.lut, pairs, out, 8, "x.cube")
    rows = r["pairs"]
    assert [x["name"] for x in rows] == ["shot010_0001", "shot020_0001", "wrong_size",
                                         "shot010_0001_2"]
    assert "sizes differ" in rows[2]["error"]
    ok = rows[0]
    assert ok["level"] in ("ok", "warn", "fail")
    # the numbers are LUT(before) vs after
    before, _ = load_image(bdir / "shot010.0001.exr")
    after, _ = load_image(adir / "shot010_box.0001.png")
    e = np.abs(res.lut.apply(before).astype(np.float64) - after).max(axis=2)
    assert ok["stats"]["max_codes"] == pytest.approx(e.max() * 1023)
    assert ok["stats"]["worst_xy"] == [int(np.argmax(e) % 80), int(np.argmax(e) // 80)]
    lut_img, _ = load_image(ok["files"]["lut"])
    assert np.abs(lut_img - res.lut.apply(before)).max() < 1e-6
    from pathlib import Path
    for k in ("diff", "thumb_before", "thumb_after", "thumb_lut", "thumb_diff"):
        assert Path(ok["files"][k]).is_file()
    assert "could not be compared" in r["summary"]
    assert json.loads((out / "review.json").read_text())["summary"] == r["summary"]
    page = R.write_html(r, tmp_path / "send" / "report.html").read_text()
    assert page.count("data:image/png;base64,") == 12        # 3 good pairs x 4 images
    assert "sizes differ" in page and "shot020_0001" in page
    with pytest.raises(LuttyError, match="no before/after"):
        R.run(res.lut, [], out)


def test_review_matches_when_lut_is_the_box(tmp_path):
    """A LUT sampled densely from a separable box reproduces it: everything ✓."""
    from lutty.lut import Lut
    from lutty import colorspaces as csp
    o = SimOptions(separable=True)
    u = np.linspace(-0.1, 1.3, 4096)
    table = box(np.repeat(csp.acescct_decode(u)[None, :, None], 3, axis=2), o)[0]
    lut = Lut("1d", table, (-0.1, 1.3), "acescct")
    rng = np.random.default_rng(0)
    img = (np.exp(rng.uniform(-4, 1, (40, 50, 3))) * 0.18).astype(np.float32)
    write_image(tmp_path / "a.exr", img, "float")
    write_image(tmp_path / "a_box.exr", box(img, o).astype(np.float32), "float")
    r = R.run(lut, [R.Pair(tmp_path / "a.exr", tmp_path / "a_box.exr")], tmp_path / "o")
    assert r["level"] == "ok" and r["pairs"][0]["stats"]["max_codes"] < 1


def test_review_cli(diag, render, tmp_path, capsys):
    B.run(diag, outputs=render("clean"), cfg=B.BakeConfig(out_dir=str(tmp_path / "bake"),
                                                          formats=("cube",)))
    cube = next((tmp_path / "bake").glob("*.cube"))
    bdir, adir = frames(tmp_path)
    assert review_cli.main([str(cube), "--before-dir", str(bdir), "--after-dir", str(adir),
                            "--pair", str(bdir / "shot010.0001.exr"),
                            str(adir / "shot010_box.0001.png"), "--heat", "4"]) == 0
    o = capsys.readouterr().out
    assert "3 pair(s)" in o and "report:" in o
    rep = tmp_path / "bake" / f"review_{cube.stem}" / "review.html"
    assert rep.is_file()
    assert review_cli.main([str(cube), "--pair", str(bdir / "nope.exr"), str(adir)]) == 0
    assert "✗ nope" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        review_cli.main([str(cube)])
