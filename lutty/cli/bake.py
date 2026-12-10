"""lutty-bake: bake the final LUT from the black box's renders of the diagnostic images.

Reads <diag>/manifest.json and the renders in <diag>/outputs/ (like lutty-analyze), builds
the LUT, checks it against the black box between lattice points (06_ramps) and writes
<diag>/bake/<name>.cube / .clf, a report and the LUT applied to 06_ramps (for viewing).

  .cube  takes shaper-encoded input: ACEScct for scene-linear input spaces such as ACEScg
  .clf   contains the shaper: takes the input space (e.g. ACEScg) directly
"""

from __future__ import annotations

import argparse
import sys

from ..bake import DEFAULT_1D, FORMATS, BakeConfig, BakeExists, run
from ..diag import NAMES
from ..errors import LuttyError


def parse_args(argv=None):
    p = argparse.ArgumentParser(prog="lutty-bake", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("diagnostics", nargs="?", default="diagnostics",
                   help="folder written by lutty-diag (default ./diagnostics)")
    p.add_argument("--outputs", help="folder with the black-box results (default <diagnostics>/outputs)")
    p.add_argument("--file", action="append", default=[], metavar="NAME=PATH",
                   help="assign a specific file to a diagnostic image (repeatable)")
    p.add_argument("--type", choices=["3d", "1d"], default="3d",
                   help="3d (default) or 1d - 1d only if the channels are independent "
                        "(see lutty-analyze 'separability')")
    p.add_argument("--size", type=int,
                   help=f"LUT size: 3D default = the lattice size (resampled if different); "
                        f"1D default {DEFAULT_1D} entries")
    p.add_argument("--sources", choices=["auto", "01"], default="auto",
                   help="auto (default): average 01 with 02 and un-shuffled 03 when they agree "
                        "with it within noise; 01: use 01_lattice only")
    p.add_argument("--format", default="cube,clf",
                   help=f"comma-separated: {', '.join(FORMATS)} (default both)")
    p.add_argument("--name", help="file name stem (default <input>_to_<output>_<size>)")
    p.add_argument("--out", help="output folder (default <diagnostics>/bake)")
    p.add_argument("--no-check-image", action="store_true",
                   help="do not write the LUT applied to 06_ramps")
    p.add_argument("-f", "--force", action="store_true", help="overwrite an earlier bake")
    return p.parse_args(argv)


def main(argv=None) -> int:
    a = parse_args(argv)
    files = {}
    for item in a.file:
        name, sep, path = item.partition("=")
        if not sep or name not in NAMES:
            print(f"error: --file expects NAME=PATH with NAME one of {', '.join(NAMES)}",
                  file=sys.stderr)
            return 2
        files[name] = path
    cfg = BakeConfig(lut_type=a.type, size=a.size, sources=a.sources,
                     formats=tuple(f.strip() for f in a.format.split(",") if f.strip()),
                     name=a.name, out_dir=a.out, check_image=not a.no_check_image)
    try:
        res = run(a.diagnostics, outputs=a.outputs, files=files or None, cfg=cfg,
                  overwrite=a.force)
    except BakeExists as e:
        print(f"error: {e} (use --force)", file=sys.stderr)
        return 2
    except LuttyError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(res.text())
    return 0


if __name__ == "__main__":
    sys.exit(main())
