from lutty import presets as P

from .conftest import small

HD = "ACEScg · HD 1920×1080 · 33³"


def new(window, tmp_path):
    window.new_project(str(tmp_path / "proj"))
    return window.setup


def test_default_settings_match_builtin(window, tmp_path):
    s = new(window, tmp_path)
    assert s.current_preset() == HD
    small(window)
    s.validate()
    assert s.current_preset() is None
    assert s.preset.currentText() == "(custom settings)"


def test_choose_preset_keeps_folder(window, tmp_path):
    s = new(window, tmp_path)
    folder = s.folder
    s.apply_preset("ARRI LogC4 · HD 1920×1080 · 33³")
    cfg = s.current_config()
    assert cfg.input_space == "arri_logc4" and str(cfg.out_dir) == folder
    assert s.current_preset() == "ARRI LogC4 · HD 1920×1080 · 33³"
    assert not s.delete_action.isEnabled()                 # built-ins are read-only


def test_save_select_delete(window, tmp_path):
    s = new(window, tmp_path)
    small(window)
    s.seed.setValue(42)
    s.validate()
    s.ask_text = lambda *a: "Quick look"
    s.save_preset_dialog()
    assert s.current_preset() == "Quick look"
    assert P.get("Quick look").settings["seed"] == 42
    assert s.delete_action.isEnabled()

    s.apply_preset(HD)
    assert s.lattice.value() == 33 and s.seed.value() == 1234
    s.apply_preset("Quick look")
    assert s.lattice.value() == 9 and s.seed.value() == 42

    # saving under the same name asks first; declining changes nothing
    s.lattice.setValue(17)
    s.validate()
    s.confirm = lambda *a: False
    s.save_preset_dialog()
    assert P.get("Quick look").settings["lattice_size"] == 9
    s.confirm = lambda *a: True
    s.save_preset_dialog()
    assert P.get("Quick look").settings["lattice_size"] == 17

    s.delete_preset_dialog()
    assert "Quick look" not in P.all_presets()
    assert s.preset.findData("Quick look") == -1
    assert s.lattice.value() == 17                         # settings themselves untouched


def test_builtin_name_refused(window, tmp_path):
    s = new(window, tmp_path)
    msgs = []
    s.error_message = lambda text, title="": msgs.append(text)
    s.ask_text = lambda *a: HD
    s.save_preset_dialog()
    assert msgs and "built-in" in msgs[0]


def test_invalid_settings_not_saved(window, tmp_path):
    s = new(window, tmp_path)
    s.width_.setValue(300)
    s.height_.setValue(300)
    s.lattice.setValue(65)
    s.validate()
    msgs = []
    s.error_message = lambda text, title="": msgs.append(text)
    s.ask_text = lambda *a: "broken"
    s.save_preset_dialog()
    assert msgs and "broken" not in P.all_presets()
