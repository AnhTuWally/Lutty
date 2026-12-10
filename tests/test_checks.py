from lutty import shell
import shutil

import numpy as np
import pytest

from lutty.analyze import equivalent_command
from lutty.checks import FAIL, OK, WARN, check_output, suggest_slots
from lutty.cli.analyze import parse_args
from lutty.diag import NAMES, load_manifest
from lutty.images import load_image, write_image


def test_clean_outputs_all_ok(diag, render):
    out, m = render("clean"), load_manifest(diag)
    for name in NAMES:
        c = check_output(out / f"{name}.png", m, name)
        assert c.status == OK, (name, c.messages)
        assert c.thumbnail is not None and c.thumbnail.dtype == np.uint8


def test_8bit_warns(diag, render):
    c = check_output(render("png8_png8", "png8") / "01_lattice.png", load_manifest(diag), "01_lattice")
    assert c.status == WARN and "8-bit" in c.messages[0]


@pytest.mark.parametrize("problem", ["size", "flip", "slot", "corrupt"])
def test_failures(diag, render, tmp_path, problem):
    m, src = load_manifest(diag), render("clean") / "01_lattice.png"
    img, _ = load_image(src)
    bad = tmp_path / "bad.png"
    if problem == "size":
        write_image(bad, img[::2, ::2], "uint16")
    elif problem == "flip":
        write_image(bad, img[::-1], "uint16")
    elif problem == "slot":
        shutil.copy(render("clean") / "06_ramps.png", bad)
    else:
        bad.write_bytes(src.read_bytes()[:500])
    c = check_output(bad, m, "01_lattice")
    assert c.status == FAIL, c.messages


def test_suggest_slots_by_content(diag, render, tmp_path):
    out, m = render("clean"), load_manifest(diag)
    renamed = []
    for i, name in enumerate(NAMES):
        p = tmp_path / f"render_v{i:03d}.png"
        shutil.copy(out / f"{name}.png", p)
        renamed.append(p)
    got = suggest_slots(renamed, m)
    assert set(got) == set(NAMES)
    for i, name in enumerate(NAMES[2:], start=2):         # 01/02 are interchangeable
        assert got[name] == renamed[i]
    assert {got["01_lattice"], got["02_lattice_repeat"]} == set(renamed[:2])


def test_suggest_slots_by_name(diag, render, tmp_path):
    p = tmp_path / "03_lattice_shuffled_v002.png"
    shutil.copy(render("clean") / "03_lattice_shuffled.png", p)
    assert suggest_slots([p], load_manifest(diag)) == {"03_lattice_shuffled": p}


def test_analyze_equivalent_command(tmp_path):
    cmd = equivalent_command(tmp_path / "d", tmp_path / "r", {"01_lattice": "a b/x.png"})
    args = parse_args(shell.split(cmd)[1:])
    assert args.outputs == str(tmp_path / "r") and args.file == ["01_lattice=a b/x.png"]
    assert "--outputs" not in equivalent_command(tmp_path, tmp_path / "outputs")
