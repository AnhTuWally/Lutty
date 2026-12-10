"""lutty-simulate: render diagnostic images through a fake ACEScg -> Rec.709 black box.

For testing and demos without the real black box.

  lutty-simulate diagnostics                     # clean, per-pixel, 16-bit PNG
  lutty-simulate diagnostics --sharpen 0.5       # spatial operation
  lutty-simulate diagnostics --noise 0.002       # grain
  lutty-simulate diagnostics --auto-exposure     # frame-dependent
  lutty-simulate diagnostics --flip --format png8
"""

from __future__ import annotations

import argparse
import sys

from ..errors import LuttyError
from ..simulate import FORMATS, SimOptions, render_folder


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="lutty-simulate", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("diagnostics")
    p.add_argument("--out", help="output folder (default <diagnostics>/outputs)")
    p.add_argument("--format", choices=list(FORMATS), default="png16")
    p.add_argument("--sharpen", type=float, default=0.0)
    p.add_argument("--noise", type=float, default=0.0)
    p.add_argument("--auto-exposure", action="store_true")
    p.add_argument("--flip", action="store_true")
    p.add_argument("--shift", type=int, default=0, help="shift the output right by N pixels")
    p.add_argument("--exposure", type=float, default=1.0)
    p.add_argument("--harsh", action="store_true",
                   help="gamut-convert before tone mapping (hard edges in saturated highlights)")
    p.add_argument("--highlight-range", action="store_true",
                   help="make the box respond to values far above the lattice top")
    p.add_argument("--seed", type=int, default=None, help="noise seed")
    p.add_argument("--separable", action="store_true",
                   help="per-channel curves only (a 1D LUT can represent it)")
    a = p.parse_args(argv)
    o = SimOptions(exposure=a.exposure, harsh=a.harsh, highlight_range=a.highlight_range,
                   auto_exposure=a.auto_exposure, sharpen=a.sharpen, noise=a.noise,
                   flip=a.flip, shift=a.shift, seed=a.seed,
                   separable=a.separable)
    try:
        written = render_folder(a.diagnostics, a.out, o, a.format)
    except LuttyError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(f"rendered {len(written)} images to {written[0].parent}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
