import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("pytestqt")


@pytest.fixture(autouse=True)
def isolated_settings(tmp_path, qapp):
    """Keep tests away from the user's real recent-projects list."""
    from PySide6.QtCore import QSettings
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path / "settings"))
    yield


@pytest.fixture
def window(qtbot):
    from lutty.gui.main_window import MainWindow
    w = MainWindow()
    qtbot.addWidget(w)
    w.show()
    w.confirm = lambda *a, **k: True          # answer "yes" to every question
    w.error = lambda text: pytest.fail(f"unexpected error dialog: {text}")
    w.setup.confirm = lambda *a, **k: True
    w.setup.error_message = lambda text, title="": pytest.fail(f"unexpected message: {text}")
    return w


def small(window, n=9, w=960, h=540):
    """Shrink the setup to something fast."""
    s = window.setup
    s.width_.setValue(w)
    s.height_.setValue(h)
    s.lattice.setValue(n)
    s.preview.setChecked(False)
    s.validate()
