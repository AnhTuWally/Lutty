"""lutty-gui --self-test: drive the real app end to end on a tiny project and report.

Used by CI and to check a frozen (PyInstaller) build: it exercises every compiled
dependency (numpy, OpenImageIO, OpenEXR, Qt, pyqtgraph) the way the app uses them.
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path


def _out(msg: str):
    stream = sys.stdout or sys.stderr
    if stream is not None:                  # windowed frozen apps have no console
        print(msg, file=stream, flush=True)


def run(app) -> int:
    import numpy
    import OpenEXR
    import OpenImageIO
    from PySide6 import __version__ as pyside_version
    from PySide6.QtCore import QThreadPool

    from .. import __version__
    from ..diag import DiagConfig, generate
    from ..simulate import SimOptions, render_folder
    from .main_window import MainWindow
    from .ramp_plot import HAVE_PG

    _out(f"Lutty {__version__} · Python {sys.version.split()[0]} · numpy {numpy.__version__} · "
         f"OpenImageIO {OpenImageIO.__version__} · OpenEXR {getattr(OpenEXR, '__version__', '?')}"
         f" · PySide6 {pyside_version} · pyqtgraph {'yes' if HAVE_PG else 'no'}")
    failures = []

    def check(ok, what):
        _out(f"  {'ok  ' if ok else 'FAIL'} {what}")
        if not ok:
            failures.append(what)

    def wait(cond, timeout=120):
        end = time.time() + timeout
        while time.time() < end and not cond():
            app.processEvents()
            QThreadPool.globalInstance().waitForDone(20)
        return cond()

    with tempfile.TemporaryDirectory(prefix="lutty-selftest-") as tmp:
        folder = Path(tmp) / "project"
        generate(DiagConfig(out_dir=folder, width=640, height=360, lattice_size=9))
        check((folder / "manifest.json").is_file(), "generate diagnostic EXRs")
        render_folder(folder, options=SimOptions(seed=1))
        check(len(list((folder / "outputs").glob("*.png"))) == 6, "simulated renders (16-bit PNG)")
        time.sleep(1.1)                     # renders younger than 1 s count as 'being written'

        win = MainWindow()
        win.confirm = lambda *a, **k: True
        errors = []
        win.error = errors.append
        win.open_project(str(folder))
        r = win.render

        def all_checked():
            r.rescan()
            c = r.counts()
            return c["checked"] == 6 and c["checking"] == 0
        check(wait(all_checked) and r.counts()["ok"] == 6, "render checks (6/6 ok)")
        win.start_analysis()
        check(wait(lambda: not win.analyse.running and win.analyse.report is not None),
              "analysis finished")
        rep = win.analyse.report or {}
        check(str(rep.get("verdict", "")).startswith("LUT-REPRESENTABLE"),
              f"verdict: {rep.get('verdict')}")
        win.show_in_viewer("spatial")
        check(win.viewer.diff is not None, "viewer difference image")
        win.go("bake")
        win.bake.start()
        check(wait(lambda: not win.bake.running and win.bake.result is not None),
              "bake finished")
        res = win.bake.result or {}
        files = [Path(f) for f in res.get("files", [])]
        check(any(f.suffix == ".cube" and f.is_file() for f in files) and
              any(f.suffix == ".clf" and f.is_file() for f in files), "wrote .cube and .clf")
        check("ramps" in res.get("accuracy", {}), f"bake checked against the ramps: "
              f"{res.get('summary', '')[:80]}")
        win.show_in_viewer("lut_ramps")
        check(win.viewer.diff is not None, "viewer: box vs baked LUT")
        from ..review import Pair
        win.go("review")
        win.review.add_pairs([Pair(folder / "04_surround_bright.exr",
                                   folder / "outputs" / "04_surround_bright.png", "bright")])
        win.review.start()
        check(wait(lambda: not win.review.running and win.review.result is not None),
              "review finished")
        check(win.review.report_path().is_file(), "review report written")
        check(not errors, f"no error dialogs {errors if errors else ''}")
        win.close()
        win.deleteLater()
        app.processEvents()
    _out("self-test " + ("PASSED" if not failures else f"FAILED: {', '.join(failures)}"))
    return 0 if not failures else 1
