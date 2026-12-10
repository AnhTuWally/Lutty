import json

import numpy as np
import pytest

from lutty import analyze, bake as B, shell
from lutty import colorspaces as csp
from lutty.cli import apply as apply_cli, bake as bake_cli
from lutty.diag import load_manifest
from lutty.errors import LuttyError
from lutty.images import load_image
from lutty.lut import load
from lutty.simulate import SimOptions, box


def truth_at_nodes(m, opts):
    n, lo, hi = m["lattice"]["size"], m["domain"]["lo"], m["domain"]["hi"]
    u = B._node_coords(n, lo, hi)
    return box(csp.acescct_decode(u)[None], opts)[0].reshape(n, n, n, 3)


def test_bake_default_matches_analysis(diag, render, tmp_path):
    out = render("clean")
    res = B.run(diag, outputs=out, cfg=B.BakeConfig(out_dir=str(tmp_path / "b")))
    rep = analyze.run(diag, outputs=out, write_files=False)
    n = rep.manifest["lattice"]["size"]
    assert res.lut.kind == "3d" and res.lut.size == n and res.lut.shaper == "acescct"
    assert np.allclose(res.lut.table, rep.lattice)               # deterministic box: = 01
    assert [s["used"] for s in res.sources] == [True, True, True]
    # the off-lattice check is the analysis' own ramp check
    rc = rep.test("lut_accuracy").data["ramp_check"]
    assert res.accuracy["ramps"]["max_codes"] == pytest.approx(rc["max"] * 1023, rel=1e-9)
    assert res.level in ("ok", "warn", "fail")
    names = {p.name for p in res.written}
    stem = "acescg_to_rec709_17"
    assert names == {f"{stem}.cube", f"{stem}.clf", f"{stem}_06_ramps.exr",
                     f"{stem}_bake.json", f"{stem}_bake.txt"}
    cube = load(tmp_path / "b" / f"{stem}.cube")
    assert cube.shaper == "acescct" and np.abs(cube.table - res.lut.table).max() < 1e-6
    d = json.loads((tmp_path / "b" / f"{stem}_bake.json").read_text())
    assert d["lut"]["size"] == n and d["level"] == res.level
    txt = (tmp_path / "b" / f"{stem}_bake.txt").read_text()
    assert "HOW TO USE" in txt and "ACEScct" in txt
    # the check image is the LUT applied to the 06 input
    chk, _ = load_image(tmp_path / "b" / "check" / f"{stem}_06_ramps.exr")
    src, _ = load_image(diag / "06_ramps.exr")
    assert np.abs(chk - res.lut.apply(src)).max() < 1e-6


def test_bake_files_match_opencolorio(diag, render, tmp_path):
    O = pytest.importorskip("PyOpenColorIO")
    res = B.run(diag, outputs=render("clean"), cfg=B.BakeConfig(out_dir=str(tmp_path)))
    clf = next(p for p in res.written if p.suffix == ".clf")
    proc = O.Config.CreateRaw().getProcessor(O.FileTransform(src=str(clf))).getDefaultCPUProcessor()
    px = np.exp(np.random.default_rng(0).uniform(-7, 5, (3000, 3))).astype(np.float32)
    a = px.copy()
    proc.applyRGB(a)
    assert np.abs(a - res.lut.apply(px)).max() * 1023 < 0.05


def test_resample_and_overwrite(diag, render, tmp_path):
    out = render("clean")
    cfg = B.BakeConfig(size=9, out_dir=str(tmp_path))
    down = B.run(diag, outputs=out, cfg=cfg)
    assert down.lut.size == 9 and down.config.name == "acescg_to_rec709_9"
    assert down.accuracy["nodes"]["max_codes"] > 1                 # 17^3 detail lost at 9^3
    with pytest.raises(B.BakeExists) as e:
        B.run(diag, outputs=out, cfg=cfg)
    assert e.value.paths
    B.run(diag, outputs=out, cfg=cfg, overwrite=True)
    up = B.run(diag, outputs=out, cfg=B.BakeConfig(size=33, name="up", out_dir=str(tmp_path)))
    assert up.lut.size == 33 and up.accuracy["nodes"]["max_codes"] < 1e-6
    assert any("adds no information" in w for w in up.warnings)
    # up-sampling cannot be better than the captured lattice between nodes
    same = B.run(diag, outputs=out, write_files=False)
    assert up.accuracy["ramps"]["max_codes"] == pytest.approx(
        same.accuracy["ramps"]["max_codes"], rel=0.05)


def test_averaging_reduces_noise(diag, render):
    m = load_manifest(diag)
    out = render("noisy", fmt="exr", noise=0.004)
    avg = B.run(diag, outputs=out, write_files=False)
    one = B.run(diag, outputs=out, cfg=B.BakeConfig(sources="01"), write_files=False)
    assert [s["used"] for s in avg.sources] == [True, True, True]
    assert [s["name"] for s in one.sources if s["used"]] == ["01_lattice"]
    truth = truth_at_nodes(m, SimOptions(seed=1))
    rms = lambda lut: np.sqrt(np.mean((lut.table - truth) ** 2))
    assert rms(avg.lut) < 0.7 * rms(one.lut)                       # ~1/sqrt(3)


def test_spatial_box_leaves_out_03(diag, render):
    res = B.run(diag, outputs=render("sharp", sharpen=0.6), write_files=False)
    used = {s["name"]: s["used"] for s in res.sources}
    assert used == {"01_lattice": True, "02_lattice_repeat": True, "03_lattice_shuffled": False}
    assert any("spatial effects" in w for w in res.warnings)


def test_1d_bake(diag, render, tmp_path):
    sep = B.run(diag, outputs=render("separable", separable=True),
                cfg=B.BakeConfig(lut_type="1d", out_dir=str(tmp_path)))
    assert sep.lut.kind == "1d" and sep.lut.size == B.DEFAULT_1D
    r = sep.manifest["ramps"]
    assert sep.lut.domain == (pytest.approx(r["u_start"]), pytest.approx(r["u_end"]))
    assert sep.level == "ok" and not any("interact" in w for w in sep.warnings)
    assert sep.config.name == "acescg_to_rec709_1d4096"
    assert load(next(p for p in sep.written if p.suffix == ".cube")).kind == "1d"
    non = B.run(diag, outputs=render("clean"), cfg=B.BakeConfig(lut_type="1d", size=1024),
                write_files=False)
    assert non.level == "fail" and any("channels interact" in w for w in non.warnings)


def test_missing_renders_and_bad_settings(diag, tmp_path):
    with pytest.raises(LuttyError, match="needs the 01_lattice render"):
        B.run(diag, outputs=tmp_path, write_files=False)
    with pytest.raises(LuttyError, match="needs the 06_ramps"):
        B.run(diag, outputs=tmp_path, cfg=B.BakeConfig(lut_type="1d"), write_files=False)
    for bad in (dict(size=1), dict(lut_type="2d"), dict(formats=("png",)), dict(formats=()),
                dict(name="../x"), dict(name="a/b"), dict(sources="all")):
        with pytest.raises(LuttyError):
            B.BakeConfig(**bad).validate()
    assert B.valid_name("my LUT_v2.1-final")


def test_apply_to_image(diag, render, tmp_path):
    out = render("clean")
    res = B.run(diag, outputs=out, write_files=False)
    r = B.apply_to_image(res.lut, diag / "04_surround_bright.exr", tmp_path / "x.exr",
                         out / "04_surround_bright.png")
    written, _ = load_image(tmp_path / "x.exr")
    src, _ = load_image(diag / "04_surround_bright.exr")
    assert np.abs(written - res.lut.apply(src)).max() < 1e-6
    assert 0 < r["diff"]["p99_codes"] <= r["diff"]["max_codes"] < 50
    r = B.apply_to_image(res.lut, diag / "06_ramps.exr", None, out / "06_ramps.png")
    assert r["output"] is None and r["diff"]["max_codes"] > r["diff"]["p99_codes"] > 0
    with pytest.raises(LuttyError, match="same size"):
        B.apply_to_image(res.lut, diag / "06_ramps.exr", None, _small_png(tmp_path))


def _small_png(tmp_path):
    from lutty.images import write_image
    p = tmp_path / "small.png"
    write_image(p, np.zeros((4, 4, 3), np.float32), "uint16")
    return p


def test_cli_bake_and_apply(diag, render, tmp_path, capsys):
    out = render("clean")
    args = [str(diag), "--outputs", str(out), "--out", str(tmp_path), "--name", "cli",
            "--format", "cube"]
    assert bake_cli.main(args) == 0
    text = capsys.readouterr().out
    assert "LUTTY BAKE" in text and (tmp_path / "cli.cube").is_file()
    assert not (tmp_path / "cli.clf").exists()
    assert bake_cli.main(args) == 2
    assert "--force" in capsys.readouterr().err
    assert bake_cli.main(args + ["--force"]) == 0
    capsys.readouterr()
    assert apply_cli.main([str(tmp_path / "cli.cube"), str(diag / "06_ramps.exr"),
                           "--compare", str(out / "06_ramps.png"),
                           "--out", str(tmp_path / "a.exr")]) == 0
    o = capsys.readouterr().out
    assert "shaper acescct" in o and "LUT vs render" in o and (tmp_path / "a.exr").is_file()


def test_equivalent_command_roundtrip(diag, tmp_path):
    cfg = B.BakeConfig(lut_type="1d", size=1024, sources="01", formats=("clf",),
                       name="my lut", out_dir=str(tmp_path / "o u t"), check_image=False)
    cmd = B.equivalent_command(diag, tmp_path / "renders", {"01_lattice": tmp_path / "x.png"}, cfg)
    argv = shell.split(cmd)
    assert argv[0] == "lutty-bake"
    a = bake_cli.parse_args(argv[1:])
    assert (a.type, a.size, a.sources, a.format, a.name, a.out, a.no_check_image) == \
        ("1d", 1024, "01", "clf", "my lut", str(tmp_path / "o u t"), True)
    assert a.file == [f"01_lattice={tmp_path / 'x.png'}"]
    assert B.equivalent_command(diag) == shell.join(["lutty-bake", str(diag)])


@pytest.mark.parametrize("fmt", ["clf", "cube"])
def test_ocio_config_example_works(diag, render, tmp_path, fmt):
    """The config snippet in 'how to use' loads in a real OCIO config and gives the LUT."""
    import textwrap
    O = pytest.importorskip("PyOpenColorIO")
    try:
        base = O.Config.CreateFromFile("ocio://cg-config-latest")
    except Exception:
        pytest.skip("this OpenColorIO has no built-in CG config")
    res = B.run(diag, outputs=render("clean"),
                cfg=B.BakeConfig(formats=(fmt,), name=f"ex_{fmt}", out_dir=str(tmp_path)))
    lines = B.usage(res.to_dict(), res.manifest)
    snippet = lines[next(i for i, s in enumerate(lines) if "- !<ColorSpace>" in s):]
    snippet = textwrap.indent(textwrap.dedent("\n".join(snippet)), "  ")
    y = base.serialize().replace("\ncolorspaces:\n", "\ncolorspaces:\n" + snippet + "\n", 1)
    cfg = O.Config.CreateFromStream(y)
    cfg.clearSearchPaths()
    cfg.addSearchPath(str(tmp_path))       # not via YAML: OCIO splits search_path at ':' (C:/...)
    cfg.validate()
    proc = cfg.getProcessor("ACEScg", f"ex_{fmt}").getDefaultCPUProcessor()
    px = np.exp(np.random.default_rng(1).uniform(-7, 4, (2000, 3))).astype(np.float32)
    a = px.copy()
    proc.applyRGB(a)
    assert np.abs(a - res.lut.apply(px)).max() * 1023 < 0.05
