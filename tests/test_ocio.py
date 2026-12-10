import dataclasses
import json
import sys

import pytest

from lutty import analyze, ocio, presets as P, shell
from lutty.cli import diag as diag_cli
from lutty.diag import DiagConfig, equivalent_command, generate, plan
from lutty.errors import LuttyError
from lutty.simulate import render_folder

O = pytest.importorskip("PyOpenColorIO")

CG, STUDIO = "ocio://cg-config-latest", "ocio://studio-config-latest"


@pytest.fixture(scope="module")
def builtin():
    try:
        O.Config.CreateFromFile(STUDIO)
    except Exception:
        pytest.skip("this OpenColorIO has no built-in ACES configs")


# A config without encodings: lutty has to measure the kind from the curve.
MINIMAL = """ocio_profile_version: 2
roles:
  scene_linear: lin
  reference: lin
  default: lin
displays:
  sRGB: [!<View> {name: Raw, colorspace: lin}]
colorspaces:
  - !<ColorSpace>
    name: lin
  - !<ColorSpace>
    name: mylog
    from_scene_reference: !<LogAffineTransform> {base: 2, log_side_slope: 0.05, log_side_offset: 0.5}
  - !<ColorSpace>
    name: mygamma
    aliases: [g22]
    from_scene_reference: !<ExponentTransform> {value: [0.4545, 0.4545, 0.4545, 1], style: pass_thru}
  - !<ColorSpace>
    name: raw
    isdata: true
"""


@pytest.fixture
def minimal(tmp_path):
    p = tmp_path / "mini.ocio"
    p.write_text(MINIMAL)
    return str(p)


def test_builtin_spaces(builtin):
    expect = {CG: {"ACEScg": ("scene_linear", 0.4136), "ACEScct": ("log", 0.4136),
                   "sRGB Encoded Rec.709 (sRGB)": ("display", 0.4614),
                   "srgb_display": ("display", 0.4614)},
              STUDIO: {"ARRI LogC4": ("log", 0.2784), "S-Log3 S-Gamut3": ("log", 0.4106)}}
    for cfg, spaces in expect.items():
        for name, (kind, grey_u) in spaces.items():
            cs = ocio.describe(cfg, name)
            assert cs.kind == kind and cs.name.startswith("ocio:")
            assert cs.linear_to_u(0.18) == pytest.approx(grey_u, abs=2e-3), name
            assert cs.ocio["config"] == cfg
    assert ocio.describe(CG, "srgb_display").ocio["colorspace"] == "sRGB - Display"   # alias
    assert ocio.describe(CG, "ACEScct", kind="display").kind == "display"           # override
    names = [s["name"] for s in ocio.colorspaces(CG)]
    assert "ACEScg" in names and "Raw" not in names                                  # no data


def test_detection_and_errors(minimal, tmp_path, monkeypatch):
    assert ocio.describe(minimal, "lin").kind == "scene_linear"
    log = ocio.describe(minimal, "mylog")
    assert log.kind == "log"
    # u = 0.05 * log2(lin) + 0.5  ->  0.18 at 0.05*log2(0.18)+0.5
    import math
    assert log.linear_to_u(0.18) == pytest.approx(0.05 * math.log2(0.18) + 0.5, abs=1e-3)
    assert ocio.describe(minimal, "g22").ocio["colorspace"] == "mygamma"
    with pytest.raises(LuttyError, match="data space"):
        ocio.describe(minimal, "raw")
    with pytest.raises(LuttyError, match="did you mean 'mylog'"):
        ocio.describe(minimal, "mylogg")
    with pytest.raises(LuttyError, match="not found"):
        ocio.describe(str(tmp_path / "missing.ocio"), "lin")
    monkeypatch.delenv("OCIO", raising=False)
    with pytest.raises(LuttyError, match="OCIO environment variable"):
        ocio.describe(None, "lin")
    monkeypatch.setenv("OCIO", minimal)
    assert ocio.describe(None, "mylog").kind == "log"                               # $OCIO
    assert "mylog" in ocio.describe_spaces()


def test_generate_and_analyse_without_ocio(minimal, tmp_path, monkeypatch):
    cfg = DiagConfig(input_space="ocio", ocio_config=minimal, ocio_colorspace="mylog",
                     out_dir=tmp_path / "d", width=960, height=540, lattice_size=9,
                     preview=False)
    p = plan(cfg)
    assert p.space.kind == "log" and p.refs["grey"]["source"] == "linear 0.18"
    generate(cfg)
    m = json.loads((tmp_path / "d" / "manifest.json").read_text())
    assert m["input_space"]["name"] == "ocio:mylog"
    assert m["input_space"]["ocio"]["colorspace"] == "mylog"
    assert m["config"]["ocio_colorspace"] == "mylog"
    render_folder(tmp_path / "d")
    monkeypatch.setitem(sys.modules, "PyOpenColorIO", None)       # later steps need no OCIO
    rep = analyze.run(tmp_path / "d", write_files=False)
    cs = analyze.space_from_manifest(rep.manifest)
    assert cs.kind == "log" and cs.name == "ocio:mylog" and rep.verdict
    from lutty import bake
    res = bake.run(tmp_path / "d", write_files=False)
    assert res.config.name == "mylog_to_rec709_9"
    assert "dst: mylog" in "\n".join(bake.usage(res.to_dict() | {"files": ["x.clf"]},
                                                res.manifest))


def test_missing_opencolorio_is_explained(monkeypatch):
    monkeypatch.setitem(sys.modules, "PyOpenColorIO", None)
    with pytest.raises(LuttyError, match="pip install opencolorio"):
        plan(DiagConfig(input_space="ocio", ocio_config="x.ocio", ocio_colorspace="lin"))
    assert not ocio.available()


def test_cli_and_presets(minimal, tmp_path, capsys):
    assert diag_cli.main(["--ocio-config", minimal, "--list-ocio-spaces"]) == 0
    out = capsys.readouterr().out
    assert "mylog" in out and "raw" not in out
    args = diag_cli.parse_args(["--ocio-config", minimal, "--ocio-colorspace", "mylog",
                                "--width", "960", "--height", "540", "-n", "9"])
    cfg = diag_cli.build_config(args)
    assert cfg.input_space == "ocio" and cfg.ocio_colorspace == "mylog"
    cmd = equivalent_command(cfg)
    again = diag_cli.build_config(diag_cli.parse_args(shell.split(cmd)[1:]))
    assert dataclasses.asdict(again) == dataclasses.asdict(cfg)
    with pytest.raises(LuttyError, match="needs a colour space"):
        plan(DiagConfig(input_space="ocio", ocio_config=minimal))
    P.save("show log", cfg)
    back = P.get("show log").config(DiagConfig(out_dir="x"))
    assert (back.input_space, back.ocio_config, back.ocio_colorspace) == ("ocio", minimal, "mylog")
    # a preset with the colour space changed on the command line
    a = diag_cli.parse_args(["--preset", "show log", "--ocio-colorspace", "lin"])
    c = diag_cli.build_config(a, diag_cli.explicit_args(["--preset", "show log",
                                                         "--ocio-colorspace", "lin"]))
    assert c.ocio_colorspace == "lin" and c.input_space == "ocio"
