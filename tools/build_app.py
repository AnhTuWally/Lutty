"""Build the stand-alone Lutty app with PyInstaller (no Python needed on the target machine).

    pip install -e ".[gui,build]"
    python tools/build_app.py            # -> dist/Lutty/ (and dist/Lutty.app on macOS)
    python tools/build_app.py --zip      # also dist/Lutty-<version>-<platform>.zip
    python tools/build_app.py --test     # run the frozen self-test afterwards

PyInstaller cannot cross-compile: build on each OS you want to ship for (the GitHub
'build' workflow does Windows, macOS and Linux).
"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def platform_tag() -> str:
    system = {"win32": "windows", "darwin": "macos"}.get(sys.platform, "linux")
    machine = platform.machine().lower().replace("amd64", "x86_64").replace("aarch64", "arm64")
    return f"{system}-{machine}"


def cli_path(dist: Path) -> Path:
    exe = "lutty.exe" if sys.platform == "win32" else "lutty"
    return dist / "Lutty" / exe


def gui_path(dist: Path) -> Path:
    exe = "Lutty.exe" if sys.platform == "win32" else "Lutty"
    return dist / "Lutty" / exe


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--zip", action="store_true", help="zip the result for distribution")
    p.add_argument("--test", action="store_true", help="run the frozen app's self-test")
    p.add_argument("--dist", default=str(ROOT / "dist"))
    args = p.parse_args(argv)
    from lutty import __version__

    dist, work = Path(args.dist), ROOT / "build"
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
                    "--distpath", str(dist), "--workpath", str(work),
                    str(ROOT / "packaging" / "lutty.spec")], check=True, cwd=ROOT)
    print(f"\nBuilt {dist / 'Lutty'}")

    if args.test:
        env = dict(os.environ)
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
        # the CLI executable runs the same self-test through 'lutty gui --self-test' and,
        # unlike the windowed app, has a console to report to
        for cmd in ([str(cli_path(dist)), "--help"],
                    [str(cli_path(dist)), "gui", "--self-test"]):
            print("$", " ".join(cmd), flush=True)
            r = subprocess.run(cmd, env=env)
            if r.returncode != 0:
                print(f"FAILED ({r.returncode})", file=sys.stderr)
                return 1

    if args.zip:
        src = dist / "Lutty.app" if sys.platform == "darwin" else dist / "Lutty"
        base = dist / f"Lutty-{__version__}-{platform_tag()}"
        shutil.make_archive(str(base), "zip", root_dir=src.parent, base_dir=src.name)
        print(f"Wrote {base}.zip")
    return 0


if __name__ == "__main__":
    sys.exit(main())
