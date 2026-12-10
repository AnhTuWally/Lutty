"""lutty-gui entry point: `lutty-gui [project folder]` or `python -m lutty gui`."""

from __future__ import annotations

import sys

STYLE = """
QWidget { font-size: 10pt; }
#sidebar { background: #202124; border-right: 1px solid #333; }
#projectLabel { padding: 4px 4px 12px 4px; }
#steps { background: transparent; border: none; font-size: 11pt; }
#steps::item { padding: 6px 8px; border-radius: 4px; }
#steps::item:selected { background: #2f4f73; color: white; }
#steps::item:hover:!selected { background: #2a2b2f; }
QPushButton { padding: 6px 12px; }
QPushButton#primary { background: #2f6fb3; color: white; border: 1px solid #3d82cc;
                      border-radius: 4px; font-weight: bold; }
QPushButton#primary:hover { background: #3a7fc8; }
QPushButton#primary:disabled { background: #2b3440; color: #777; border-color: #333; }
QGroupBox { font-weight: bold; border: 1px solid #3a3b3f; border-radius: 6px;
            margin-top: 10px; padding-top: 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px; }
#card { background: #232428; border: 1px solid #34353a; border-radius: 6px; }
"""


def dark_palette():
    from PySide6.QtGui import QColor, QPalette
    p = QPalette()
    c = {QPalette.ColorRole.Window: "#26272b", QPalette.ColorRole.WindowText: "#e6e6e6",
         QPalette.ColorRole.Base: "#1b1c1f", QPalette.ColorRole.AlternateBase: "#232428",
         QPalette.ColorRole.ToolTipBase: "#2d2e33", QPalette.ColorRole.ToolTipText: "#e6e6e6",
         QPalette.ColorRole.Text: "#e6e6e6", QPalette.ColorRole.Button: "#303136",
         QPalette.ColorRole.ButtonText: "#e6e6e6", QPalette.ColorRole.BrightText: "#ff6b6b",
         QPalette.ColorRole.Highlight: "#2f6fb3", QPalette.ColorRole.HighlightedText: "#ffffff",
         QPalette.ColorRole.Link: "#4aa3ff", QPalette.ColorRole.PlaceholderText: "#777"}
    for role, col in c.items():
        p.setColor(role, QColor(col))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText,
                 QPalette.ColorRole.WindowText):
        p.setColor(QPalette.ColorGroup.Disabled, role, QColor("#6d6d6d"))
    return p


def create_app(argv=None):
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(argv or sys.argv[:1])
    app.setApplicationName("Lutty")
    app.setOrganizationName("lutty")
    app.setStyle("Fusion")
    app.setPalette(dark_palette())
    app.setStyleSheet(STYLE)
    return app


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("-h", "--help"):
        print("usage: lutty-gui [project folder]\n       lutty-gui --self-test   "
              "(check the installation end to end, then quit)")
        return 0
    try:
        from .main_window import MainWindow
    except ImportError as e:
        if (getattr(e, "name", "") or "").startswith("PySide6"):
            print(f"error: the GUI needs PySide6 - install it with: pip install 'lutty[gui]'\n({e})",
                  file=sys.stderr)
            return 2
        raise
    app = create_app()
    if argv and argv[0] == "--self-test":
        from .selftest import run
        return run(app)
    win = MainWindow()
    win.show()
    if argv:
        win.open_project(argv[0])
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
