"""lutty-review: compare a baked LUT with the black box on your own before/after frames.

"Before" frames are in the LUT's input space (e.g. ACEScg EXRs); "after" frames are the black
box's renders of them. Lutty applies the LUT to each before frame, compares it with the after
frame (10-bit code values) and writes the results, heatmaps and a self-contained HTML report
that you can send to someone.

  lutty-review bake/show_33.cube --pair plate.exr plate_box.png --pair sky.exr sky_box.png
  lutty-review bake/show_33.cube --before-dir frames/acescg --after-dir frames/box
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..errors import LuttyError
from ..lut import SHAPERS, load
from ..review import DEFAULT_HEAT, Pair, pair_folders, run, write_html


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="lutty-review", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("lut", help=".cube file (lutty's own say which shaper they expect)")
    p.add_argument("--pair", nargs=2, action="append", default=[], metavar=("BEFORE", "AFTER"),
                   help="a before frame and the box's render of it (repeatable)")
    p.add_argument("--before-dir", help="folder of before frames (matched by name)")
    p.add_argument("--after-dir", help="folder of the box's renders of them")
    p.add_argument("--out", help="output folder (default review_<lut name> next to the LUT)")
    p.add_argument("--html", help="report file (default <out>/review.html)")
    p.add_argument("--heat", type=float, default=DEFAULT_HEAT,
                   help=f"codes shown white in the heatmaps (default {DEFAULT_HEAT:g})")
    p.add_argument("--shaper", choices=SHAPERS, help="input encoding the LUT expects")
    a = p.parse_args(argv)
    pairs = [Pair(b, af) for b, af in a.pair]
    if bool(a.before_dir) != bool(a.after_dir):
        p.error("--before-dir and --after-dir go together")
    try:
        if a.before_dir:
            found, lone_b, lone_a = pair_folders(a.before_dir, a.after_dir)
            pairs += found
            for f in lone_b + lone_a:
                print(f"note: no partner for {f}", file=sys.stderr)
        if not pairs:
            p.error("give --pair BEFORE AFTER and/or --before-dir/--after-dir")
        lut = load(a.lut, a.shaper)
        out = Path(a.out) if a.out else Path(a.lut).parent / f"review_{Path(a.lut).stem}"
        res = run(lut, pairs, out, a.heat, a.lut)
        report = write_html(res, a.html or out / "review.html")
    except LuttyError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(res["summary"])
    for r in res["pairs"]:
        if "error" in r:
            print(f"  ✗ {r['name']}: {r['error']}")
        else:
            s = r["stats"]
            print(f"  {dict(ok='✓', warn='⚠', fail='✗')[r['level']]} {r['name']}: max "
                  f"{s['max_codes']:.2f}, p99 {s['p99_codes']:.2f}, rms {s['rms_codes']:.2f} "
                  f"codes, {s['over_1_code'] * 100:.2f}% > 1 code")
    print(f"report: {report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
