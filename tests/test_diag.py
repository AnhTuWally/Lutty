import json
from lutty import shell

import numpy as np
import pytest

from lutty.cli.diag import build_config, parse_args
from lutty.diag import DiagConfig, equivalent_command, generate, parse_size, plan
from lutty.errors import Cancelled, LuttyError
from lutty.exrio import read_exr


def test_parse_size():
    assert parse_size("2048x858") == (2048, 858)
    assert parse_size("UHD") == (3840, 2160)
    assert parse_size("1920, 1080") == (1920, 1080)
    with pytest.raises(LuttyError):
        parse_size("banana")


@pytest.mark.parametrize("kwargs,msg", [
    (dict(width=100, height=100), "too small"),
    (dict(width=640, height=480, lattice_size=65), "largest lattice that fits"),
    (dict(input_space="custom"), "needs a kind"),
    (dict(input_space="nope"), "unknown input space"),
    (dict(domain=(1, 0)), "greater than"),
    (dict(input_space="acescg", kind="log"), "contradicts"),
])
def test_plan_errors(kwargs, msg):
    with pytest.raises(LuttyError, match=msg):
        plan(DiagConfig(**kwargs))


def test_plan_custom_warns():
    p = plan(DiagConfig(input_space="custom", kind="log"))
    assert any("grey level guessed" in w for w in p.warnings)


def test_generate_files_and_manifest(diag):
    names = sorted(p.name for p in diag.glob("*.exr"))
    assert len(names) == 6
    m = json.loads((diag / "manifest.json").read_text(encoding="utf-8"))
    assert m["lattice"]["size"] == 17
    assert all("fingerprint" in f for f in m["files"])
    assert DiagConfig.from_dict(m["config"]).width == 960
    a, b = read_exr(diag / "01_lattice.exr"), read_exr(diag / "02_lattice_repeat.exr")
    assert np.array_equal(a, b)


def test_equivalent_command_round_trips():
    cfg = DiagConfig(input_space="arri_logc4", width=2048, height=858, lattice_size=17,
                     domain=(0.0, 0.9), grey=0.3, half=True, out_dir="some dir/x")
    argv = shell.split(equivalent_command(cfg))[1:]
    assert build_config(parse_args(argv)) == cfg


def test_progress_and_cancel(tmp_path):
    seen = []
    generate(DiagConfig(out_dir=tmp_path / "a", width=640, height=480, lattice_size=9,
                        preview=False), progress=lambda f, msg: seen.append(f))
    assert seen[0] == 0.0 and seen[-1] == 1.0
    with pytest.raises(Cancelled):
        generate(DiagConfig(out_dir=tmp_path / "b", width=640, height=480, lattice_size=9,
                            preview=False), progress=lambda f, msg: False)
