"""lutty-apply: apply a .cube to an image, and optionally compare with the black box's render.

The quickest test of a bake on your own footage: render a test frame through the black box,
apply the baked LUT to the same frame, and see how far apart they are (in 10-bit codes).

  lutty-apply bake/acescg_to_rec709_33.cube shot.exr --out shot_lut.exr --compare shot_box.png

lutty's own .cube files say which shaper they expect; for other .cube files pass --shaper
(acescct: the image is scene-linear and is ACEScct-encoded first; identity: used as it is).
"""

from __future__ import annotations

import argparse
import sys

from ..bake import apply_to_image
from ..errors import LuttyError
from ..lut import SHAPERS, load


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="lutty-apply", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("lut", help=".cube file")
    p.add_argument("image", help="image in the LUT's input space (EXR, TIFF, PNG, DPX ...)")
    p.add_argument("--out", help="write the result here (EXR recommended)")
    p.add_argument("--compare", metavar="RENDER",
                   help="the black box's render of the same image: report the difference")
    p.add_argument("--shaper", choices=SHAPERS,
                   help="input encoding the LUT expects (default: from the file, else identity)")
    a = p.parse_args(argv)
    if not a.out and not a.compare:
        p.error("give --out and/or --compare")
    try:
        lut = load(a.lut, a.shaper)
        res = apply_to_image(lut, a.image, a.out, a.compare)
    except LuttyError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(f"LUT: {lut.describe()}, shaper {lut.shaper}, input range "
          f"{lut.domain[0]:.4g} .. {lut.domain[1]:.4g}")
    if res["output"]:
        print(f"wrote {res['output']}")
    d = res["diff"]
    if d:
        print(f"LUT vs render: max {d['max_codes']:.2f}, p99 {d['p99_codes']:.2f}, "
              f"rms {d['rms_codes']:.2f} codes; {d['over_1_code'] * 100:.2f}% of pixels differ "
              f"by more than 1 code, {d['over_4_codes'] * 100:.2f}% by more than 4")
    return 0


if __name__ == "__main__":
    sys.exit(main())
