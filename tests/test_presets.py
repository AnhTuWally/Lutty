import json

import pytest

from lutty import presets as P
from lutty.cli.diag import main as diag_main
from lutty.diag import DiagConfig, load_manifest, plan
from lutty.errors import LuttyError


def test_builtins_are_valid():
    for name, p in P.all_presets().items():
        assert p.source == P.BUILTIN_SOURCE
        plan(p.config())                                  # every built-in works


def test_config_dir_override(tmp_path):
    assert P.user_file().parent == tmp_path / "cfg"           # set by the autouse fixture


def test_save_roundtrip_and_delete():
    cfg = DiagConfig(input_space="arri_logc4", width=2048, height=858, lattice_size=17,
                     domain=(0.05, 0.95), grey=0.3, seed=7, half=True, out_dir="somewhere")
    p = P.save("LogC4 scope", cfg)
    assert p.editable and P.user_file().is_file()
    back = P.get("LogC4 scope").config(DiagConfig(out_dir="keep/me"))
    assert P.settings_of(back) == P.settings_of(cfg)
    assert str(back.out_dir) == "keep/me"                 # folder is not part of a preset
    assert P.find_matching(back) == "LogC4 scope"
    with pytest.raises(LuttyError, match="already exists"):
        P.save("LogC4 scope", cfg)
    P.save("LogC4 scope", DiagConfig(lattice_size=9), overwrite=True)
    assert P.get("LogC4 scope").settings["lattice_size"] == 9
    P.delete("LogC4 scope")
    assert "LogC4 scope" not in P.all_presets()


def test_builtins_protected_and_invalid_refused():
    name = next(iter(P.BUILTIN))
    with pytest.raises(LuttyError, match="built-in"):
        P.save(name, DiagConfig(), overwrite=True)
    with pytest.raises(LuttyError, match="built-in"):
        P.delete(name)
    with pytest.raises(LuttyError):
        P.save("too small", DiagConfig(width=200, height=200, lattice_size=65))
    assert "too small" not in P.all_presets()


def test_preset_fills_missing_fields_with_defaults():
    base = DiagConfig(grey=0.5, half=True)
    cfg = P.apply({"input_space": "acescg", "lattice_size": 17}, base)
    assert cfg.grey is None and cfg.half is False and cfg.lattice_size == 17


def test_find_matching_builtin():
    cfg = P.get("ACEScg · HD 1920×1080 · 33³").config()
    assert P.find_matching(cfg) == "ACEScg · HD 1920×1080 · 33³"
    assert P.find_matching(DiagConfig(seed=99)) is None
    assert P.get("acescg · uhd").name.startswith("ACEScg · UHD")   # unique partial match
    with pytest.raises(LuttyError, match="did you mean"):
        P.get("ACEScg")                                    # ambiguous


def test_studio_presets_export_import(tmp_path, monkeypatch):
    P.save("mine", DiagConfig(lattice_size=17))
    shared = tmp_path / "studio.json"
    P.export(["mine"], shared)
    P.delete("mine")
    monkeypatch.setenv("LUTTY_PRESETS_PATH", str(shared))
    p = P.get("mine")
    assert p.source == P.STUDIO_SOURCE and not p.editable
    with pytest.raises(LuttyError, match="studio"):
        P.delete("mine")
    monkeypatch.delenv("LUTTY_PRESETS_PATH")
    assert P.import_file(shared) == ["mine"]
    assert P.import_file(shared) == []                     # existing names skipped
    assert P.import_file(shared, overwrite=True) == ["mine"]


def test_broken_files_reported_not_fatal(monkeypatch, tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv("LUTTY_PRESETS_PATH", str(bad))
    errors = []
    ps = P.all_presets(errors)
    assert len(ps) == len(P.BUILTIN) and "cannot read" in errors[0]
    other = tmp_path / "other.json"
    other.write_text(json.dumps({"hello": 1}), encoding="utf-8")
    with pytest.raises(LuttyError, match="not a lutty presets file"):
        P.import_file(other)


def test_cli_preset_with_overrides(tmp_path, capsys):
    out = tmp_path / "d"
    rc = diag_main(["--preset", "ACEScg · UHD", "-n", "17", "--canvas", "960x540",
                    "-o", str(out), "--no-preview", "--save-preset", "small acescg"])
    assert rc == 0, capsys.readouterr().err
    m = load_manifest(out)
    assert m["input_space"]["name"] == "acescg"
    assert m["lattice"]["size"] == 17 and m["canvas"]["width"] == 960
    assert not (out / "preview").exists()
    s = P.get("small acescg").settings
    assert s["lattice_size"] == 17 and s["width"] == 960 and s["preview"] is False
    assert diag_main(["--list-presets"]) == 0
    assert "small acescg" in capsys.readouterr().out
    assert diag_main(["--preset", "nope", "-o", str(tmp_path / "x")]) == 2


def test_reads_presets_written_before_rename(tmp_path):
    old = tmp_path / "old.json"
    old.write_text(json.dumps({"format": "luter_presets", "version": 1,
                               "presets": {"legacy": {"input_space": "acescg", "lattice_size": 17}}}),
                   encoding="utf-8")
    assert P.import_file(old) == ["legacy"]
    assert P.get("legacy").settings["lattice_size"] == 17
