# PyInstaller spec: one folder holding two programs that share their libraries -
#   Lutty      the desktop app (no console window)
#   lutty      the command-line tools: lutty diag | analyze | simulate | gui
# On macOS the desktop app is also wrapped as Lutty.app.
# Build with:  python tools/build_app.py      (see that file for options)
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH).parent
sys.path.insert(0, str(ROOT))
from lutty import __version__  # noqa: E402

datas, binaries, hidden = [], [], []
# OpenImageIO / OpenColorIO ship their own shared libraries (and OIIO plugins, fonts).
for pkg in ("OpenImageIO", "PyOpenColorIO"):
    d, b, h = collect_all(pkg)
    datas += d
    binaries += b
    hidden += h
hidden += collect_submodules("lutty")
# OpenEXR's C extension imports the pure-Python Imath module at load time, invisibly to
# PyInstaller's import scan.
hidden += ["OpenEXR", "Imath", "pyqtgraph", "pyqtgraph.graphicsItems", "pyqtgraph.widgets"]

EXCLUDES = ["tkinter", "matplotlib", "scipy", "pandas", "IPython", "PIL", "pytest",
            "pyqtgraph.opengl", "pyqtgraph.examples", "pyqtgraph.jupyter",
            "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.Qt3DCore",
            "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtMultimedia", "PySide6.QtCharts",
            "PySide6.QtDataVisualization", "PySide6.QtPdf", "PySide6.QtBluetooth",
            "PyQt5", "PyQt6"]


def analysis(script):
    return Analysis([str(ROOT / "packaging" / script)], pathex=[str(ROOT)], binaries=binaries,
                    datas=datas, hiddenimports=hidden, excludes=EXCLUDES, noarchive=False)


a_gui = analysis("entry_gui.py")
a_cli = analysis("entry_cli.py")
pyz_gui = PYZ(a_gui.pure)
pyz_cli = PYZ(a_cli.pure)

exe_gui = EXE(pyz_gui, a_gui.scripts, [], exclude_binaries=True, name="Lutty",
              console=False, upx=False, disable_windowed_traceback=False)
exe_cli = EXE(pyz_cli, a_cli.scripts, [], exclude_binaries=True, name="lutty",
              console=True, upx=False)

coll = COLLECT(exe_gui, a_gui.binaries, a_gui.datas,
               exe_cli, a_cli.binaries, a_cli.datas,
               upx=False, name="Lutty")

if sys.platform == "darwin":
    app = BUNDLE(coll, name="Lutty.app", bundle_identifier="io.github.anhtuwally.lutty",
                 version=__version__,
                 info_plist={"NSHighResolutionCapable": True,
                             "CFBundleShortVersionString": __version__})
