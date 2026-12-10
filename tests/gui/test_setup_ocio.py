import json

import pytest

from ..test_ocio import MINIMAL

pytest.importorskip("PyOpenColorIO")


def test_setup_ocio_rows(window, qtbot, tmp_path, monkeypatch):
    monkeypatch.delenv("OCIO", raising=False)
    cfg_file = tmp_path / "show.ocio"
    cfg_file.write_text(MINIMAL)
    folder = tmp_path / "proj"
    window.new_project(str(folder))
    s = window.setup
    assert not s.ocio_space.isVisibleTo(s)
    s.space.setCurrentIndex(s.space.findData("ocio"))
    assert s.ocio_space.isVisibleTo(s) and not s.kind.isVisibleTo(s)
    s.ask_ocio_file = lambda: str(cfg_file)
    s.ocio_browse.click()
    assert s.ocio_config.currentData() == str(cfg_file)
    names = [s.ocio_space.itemData(i) for i in range(s.ocio_space.count())]
    assert names == ["lin", "mylog", "mygamma"]                 # no data space
    s.ocio_space.setCurrentIndex(s.ocio_space.findData("mylog"))
    s.validate()
    assert s.plan is not None and s.plan.space.kind == "log"
    assert "treats it as <b>log</b>" in s.ocio_info.text()
    assert "--ocio-colorspace mylog" in s.command.edit.text()
    s.ocio_kind.setCurrentIndex(s.ocio_kind.findData("display"))
    s.validate()
    assert s.plan.space.kind == "display"
    s.ocio_kind.setCurrentIndex(0)
    s.validate()
    s.width_.setValue(960)
    s.height_.setValue(540)
    s.lattice.setValue(9)
    s.preview.setChecked(False)
    s.validate()
    with qtbot.waitSignal(window.generate.generated, timeout=300000):
        window.start_generation()
    m = json.loads((folder / "manifest.json").read_text())
    assert m["input_space"]["name"] == "ocio:mylog"
    # reopen: the OCIO choice comes back
    window.close_project()
    window.open_project(str(folder))
    assert s.space.currentData() == "ocio" and s.ocio_space.currentData() == "mylog"
    assert s.ocio_config.currentData() == str(cfg_file)
    assert window.project.config_matches_generated()


def test_setup_ocio_bad_config(window, tmp_path, monkeypatch):
    monkeypatch.delenv("OCIO", raising=False)
    window.new_project(str(tmp_path / "p"))
    s = window.setup
    s.space.setCurrentIndex(s.space.findData("ocio"))
    bad = tmp_path / "bad.ocio"
    bad.write_text("not: [a config")
    s.ask_ocio_file = lambda: str(bad)
    s.ocio_browse.click()
    s.validate()
    assert s.plan is None and "cannot read OCIO config" in s.ocio_info.text()
    assert not s.generate_btn.isEnabled()
