import json

import pytest

from lutty.diag import equivalent_command
from lutty.gui.project import recent_projects

from .conftest import small


def generate(window, qtbot):
    with qtbot.waitSignal(window.generate.generated, timeout=300000):
        window.start_generation()
    qtbot.waitUntil(lambda: not window.generate.running, timeout=10000)


def test_welcome_then_new_project(window, tmp_path):
    assert window.current_step() is None
    assert not window.steps.isEnabled()
    window.new_project(str(tmp_path / "proj"))
    assert window.current_step() == "setup"
    assert window.steps.isEnabled()
    assert window.setup.plan is not None
    assert window.setup.generate_btn.isEnabled()
    cfg = window.setup.current_config()
    assert window.setup.command.edit.text() == equivalent_command(cfg)
    assert cfg.out_dir == str(tmp_path / "proj")


def test_live_validation(window, tmp_path):
    window.new_project(str(tmp_path / "p"))
    s = window.setup
    small(window, n=33, w=200, h=200)
    assert s.plan is None and not s.generate_btn.isEnabled()
    assert "largest lattice that fits" in s.status.text()
    s.lattice.setValue(9)
    s.validate()
    assert s.plan is not None and s.generate_btn.isEnabled()
    assert "Setup  ✓" in window.steps.item(0).text()


def test_size_presets(window, tmp_path):
    window.new_project(str(tmp_path / "p"))
    s = window.setup
    s.size_preset.setCurrentText("UHD 3840×2160")
    assert (s.width_.value(), s.height_.value()) == (3840, 2160)
    s.width_.setValue(3000)
    assert s.size_preset.currentText() == "Custom"
    s.width_.setValue(1920)
    s.height_.setValue(1080)
    assert s.size_preset.currentText() == "HD 1920×1080"


def test_custom_space(window, tmp_path):
    window.new_project(str(tmp_path / "p"))
    s = window.setup
    s.space.setCurrentIndex(s.space.findData("custom"))
    assert s.kind.isVisibleTo(s)
    s.kind.setCurrentText("log")
    s.grey.set_value(0.41)
    s.validate()
    cfg = s.current_config()
    assert cfg.input_space == "custom" and cfg.kind == "log" and cfg.grey == pytest.approx(0.41)
    assert s.plan is not None
    s.space.setCurrentIndex(s.space.findData("acescg"))
    assert not s.kind.isVisibleTo(s)


def test_generate_and_reopen(window, qtbot, tmp_path):
    folder = tmp_path / "gen"
    window.new_project(str(folder))
    small(window)
    generate(window, qtbot)
    assert window.current_step() == "generate"
    m = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    assert m["config"]["lattice_size"] == 9
    assert all(c.image.pixmap() is not None and not c.image.pixmap().isNull()
               for c in window.generate.cards.values())
    assert "Generate  ✓" in window.steps.item(1).text()
    assert folder in recent_projects()

    # settings drift -> warning
    window.go("setup")
    window.setup.lattice.setValue(17)
    window.setup.validate()
    assert "⚠" in window.steps.item(1).text()
    window.go("generate")
    assert window.generate.banner.isVisible()

    # reopen restores the generated settings
    window.close_project()
    window.open_project(str(folder))
    assert window.current_step() == "generate"
    assert window.setup.lattice.value() == 9
    assert window.setup.width_.value() == 960


def test_regenerate_moves_renders_aside(window, qtbot, tmp_path):
    folder = tmp_path / "re"
    window.new_project(str(folder))
    small(window)
    generate(window, qtbot)
    (folder / "outputs" / "01_lattice.png").write_bytes(b"fake render")
    window.setup.lattice.setValue(5)
    window.setup.validate()
    generate(window, qtbot)
    backups = list(folder.glob("outputs_old_*"))
    assert len(backups) == 1 and (backups[0] / "01_lattice.png").is_file()
    assert not any((folder / "outputs").iterdir())


def test_regenerate_declined(window, qtbot, tmp_path):
    folder = tmp_path / "no"
    window.new_project(str(folder))
    small(window)
    generate(window, qtbot)
    (folder / "outputs" / "01_lattice.png").write_bytes(b"fake render")
    window.confirm = lambda *a, **k: False
    window.start_generation()
    assert not window.generate.running
    assert (folder / "outputs" / "01_lattice.png").is_file()


def test_open_errors(window, tmp_path):
    errors = []
    window.error = errors.append
    window.open_project(str(tmp_path))                     # no manifest
    assert errors and "not found" in errors[0]
    assert window.current_step() is None


def test_open_old_manifest(window, tmp_path):
    """Projects from lutty 0.1 (no 'config' in the manifest) still open."""
    from lutty.diag import DiagConfig, generate as gen
    folder = tmp_path / "old"
    gen(DiagConfig(out_dir=folder, width=800, height=450, lattice_size=9, preview=False,
                   guard=12, seed=7))
    mp = folder / "manifest.json"
    m = json.loads(mp.read_text(encoding="utf-8"))
    del m["config"]
    mp.write_text(json.dumps(m), encoding="utf-8")
    window.open_project(str(folder))
    s = window.setup
    assert (s.width_.value(), s.lattice.value(), s.guard.value(), s.seed.value()) == (800, 9, 12, 7)
    assert "Generate  ✓" in window.steps.item(1).text()


def test_worker_cancel(qtbot):
    from lutty.diag import DiagConfig, generate as gen
    from lutty.gui.workers import Worker
    w = Worker(gen, DiagConfig(out_dir="never_written", width=640, height=480, lattice_size=5))
    w.cancel()
    with qtbot.waitSignal(w.signals.cancelled, timeout=10000):
        w.start()


def test_quick_fix_lattice(window, tmp_path):
    window.new_project(str(tmp_path / "q"))
    s = window.setup
    small(window, n=33, w=400, h=300)
    assert s.plan is None and s.quick_fix.isVisibleTo(s)
    assert "max 32" in s.lattice_info.text()
    s.quick_fix.click()
    assert s.lattice.value() == 17 and s.plan is not None
    assert not s.quick_fix.isVisibleTo(s)
