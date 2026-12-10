"""lutty-analyze: analyse black-box outputs of the lutty diagnostic images.

Reads <diag>/manifest.json and the rendered results in <diag>/outputs/ (EXR, TIFF, 16-bit
PNG, DPX ... named like the inputs, optionally with a frame number) and reports whether
the black box can be captured by a LUT, and how. Writes <diag>/analysis/.
"""

from __future__ import annotations

import argparse
import sys

from ..analyze import run
from ..diag import NAMES
from ..errors import LuttyError


def parse_args(argv=None):
    p = argparse.ArgumentParser(prog="lutty-analyze", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("diagnostics", nargs="?", default="diagnostics",
                   help="folder written by lutty-diag (default ./diagnostics)")
    p.add_argument("--outputs", help="folder with the black-box results (default <diagnostics>/outputs)")
    p.add_argument("--file", action="append", default=[], metavar="NAME=PATH",
                   help="assign a specific file to a diagnostic image, e.g. "
                        "--file 01_lattice=renders/v003.png (repeatable)")
    p.add_argument("--report-dir", help="where to write the report (default <diagnostics>/analysis)")
    p.add_argument("--no-cube", action="store_true", help="do not write the provisional .cube")
    return p.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    files = {}
    for item in args.file:
        name, sep, path = item.partition("=")
        if not sep or name not in NAMES:
            print(f"error: --file expects NAME=PATH with NAME one of {', '.join(NAMES)}",
                  file=sys.stderr)
            return 2
        files[name] = path
    try:
        rep = run(args.diagnostics, outputs=args.outputs, files=files or None,
                  report_dir=args.report_dir, write_cube=not args.no_cube)
    except LuttyError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(rep.text())
    return 0


if __name__ == "__main__":
    sys.exit(main())
