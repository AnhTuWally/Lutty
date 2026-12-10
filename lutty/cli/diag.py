"""lutty-diag: generate diagnostic probe images for a black-box colour transform.

Run every image in the output folder through the black box, unchanged, and save the
results under <out>/outputs/ with the same base name (as .exr, .tif or 16-bit .png).
Then run lutty-analyze on the folder.

Examples
--------
  lutty-diag --input-space acescg
  lutty-diag -i arri_logc4 -n 17 --canvas uhd
  lutty-diag -i acescg --width 2048 --height 858        # any size in pixels
  lutty-diag -i custom --kind log --domain 0 1 --grey 0.41
  lutty-diag --list-spaces
  lutty-diag --ocio-config /show/config.ocio --ocio-colorspace "ARRI LogC4"
  lutty-diag --ocio-config ocio://studio-config-latest --list-ocio-spaces
  lutty-diag --preset "ACEScg · HD 1920×1080 · 33³" -o shot010_diag
  lutty-diag --preset acescg -n 17                       # a preset, with one setting changed
  lutty-diag -i arri_logc4 -n 17 --save-preset "LogC4 quick"
  lutty-diag --list-presets
"""

from __future__ import annotations

import argparse
import dataclasses
import sys

from .. import colorspaces as csp
from .. import presets as P
from ..diag import CANVAS_PRESETS, DEFAULT_SIZE, DiagConfig, generate, parse_size
from ..errors import LuttyError


def make_parser(explicit_only: bool = False) -> argparse.ArgumentParser:
    """explicit_only: every default is suppressed, so the namespace holds only the options
    actually given on the command line (used to apply them on top of a preset)."""
    def d(value):
        return argparse.SUPPRESS if explicit_only else value
    p = argparse.ArgumentParser(
        prog="lutty-diag",
        description="Generate diagnostic images for probing a black-box colour transform.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        argument_default=argparse.SUPPRESS if explicit_only else None,
        epilog="Input colour spaces:\n" + csp.describe_presets())
    g = p.add_argument_group("presets")
    g.add_argument("--preset", "-p", help="start from a saved settings preset; other options "
                   "given on the command line change it (see --list-presets)")
    g.add_argument("--save-preset", metavar="NAME",
                   help="also save the resulting settings as a preset")
    g.add_argument("--overwrite-preset", action="store_true", default=d(False),
                   help="allow --save-preset to replace an existing preset of yours")
    g.add_argument("--list-presets", action="store_true", default=d(False),
                   help="list presets and exit")
    p.add_argument("--input-space", "-i",
                   help="colour space of the images the black box expects (see list below). "
                        "Asked interactively if omitted.")
    p.add_argument("--list-spaces", action="store_true", default=d(False),
                   help="list known input spaces and exit")

    g = p.add_argument_group("input space from an OCIO config (--input-space ocio)")
    g.add_argument("--ocio-config", metavar="PATH",
                   help="OCIO config file, or ocio://cg-config-latest / "
                        "ocio://studio-config-latest (default: $OCIO)")
    g.add_argument("--ocio-colorspace", metavar="NAME",
                   help="the input colour space, by name or alias (implies -i ocio); its kind "
                        "comes from the config, --kind overrides it")
    g.add_argument("--list-ocio-spaces", action="store_true", default=d(False),
                   help="list the colour spaces of the OCIO config and exit")

    g = p.add_argument_group("describing a custom input space (--input-space custom)")
    g.add_argument("--kind", choices=csp.KINDS,
                   help="scene_linear: unbounded linear light; log: camera/ACES log encoding; "
                        "display: display-referred 0-1 code values")
    g.add_argument("--primaries", default=d(None), help="primaries label, recorded for reference")
    g.add_argument("--description", default=d(""), help="free text, recorded in the manifest")

    g = p.add_argument_group("overrides (any space)")
    g.add_argument("--domain", nargs=2, type=float, metavar=("LO", "HI"),
                   help="lattice range in shaper coordinates: code values for log/display "
                        "spaces, ACEScct values for scene-linear spaces (default 0 1)")
    g.add_argument("--grey", type=float, help="mid-grey pixel value in the input space")
    g.add_argument("--bright", type=float, help="bright-surround pixel value in the input space")
    g.add_argument("--dark", type=float, help="dark-surround pixel value in the input space")
    g.add_argument("--output-space", default=d("rec709"),
                   help="what the black box outputs, recorded for later steps (default rec709)")

    g = p.add_argument_group("image settings")
    g.add_argument("--lattice-size", "-n", type=int, default=d(33),
                   help="points per axis of the diagnostic lattice (default 33)")
    g.add_argument("--canvas", default=d(None),
                   help="image size in pixels as WxH (e.g. 2048x858) or a preset: "
                        + ", ".join(CANVAS_PRESETS) + ". Use the resolution the black box "
                        f"expects (default {DEFAULT_SIZE[0]}x{DEFAULT_SIZE[1]}; asked "
                        "interactively if -i is also omitted)")
    g.add_argument("--width", type=int, help="image width in pixels (overrides --canvas)")
    g.add_argument("--height", type=int, help="image height in pixels (overrides --canvas)")
    g.add_argument("--guard", type=int, default=d(16),
                   help="mid-grey guard band in pixels around the lattice (default 16)")
    g.add_argument("--seed", type=int, default=d(1234), help="random seed for the shuffle test")
    g.add_argument("--half", action="store_true", default=d(False), help="write 16-bit half EXRs instead of 32-bit float")
    g.add_argument("--out", "-o", default=d("diagnostics"), help="output folder (default ./diagnostics)")
    g.add_argument("--no-preview", action="store_true", default=d(False), help="skip the preview PNGs")
    return p


def parse_args(argv=None):
    return make_parser().parse_args(argv)


def explicit_args(argv=None) -> dict:
    """Only the options given on the command line."""
    return vars(make_parser(explicit_only=True).parse_args(argv))


def prompt_space() -> tuple[str, str | None]:
    names = list(csp.PRESETS)
    print("Which colour space does the black box expect as INPUT?")
    for i, name in enumerate(names, 1):
        print(f"  {i:2d}. {name:<13} {csp.PRESETS[name].description}")
    print(f"  {len(names) + 1:2d}. custom        (describe it yourself)")
    while True:
        ans = input("Number or name: ").strip()
        if ans.isdigit() and 1 <= int(ans) <= len(names) + 1:
            ans = names[int(ans) - 1] if int(ans) <= len(names) else "custom"
        if ans == "custom":
            k = input(f"Kind of encoding ({' / '.join(csp.KINDS)}): ").strip()
            if k in csp.KINDS:
                return "custom", k
            print("  Please type one of:", ", ".join(csp.KINDS))
            continue
        try:
            return csp.lookup(ans).name, None
        except KeyError:
            print(f"  Unknown space '{ans}'.")


def prompt_size() -> tuple[int, int]:
    default = f"{DEFAULT_SIZE[0]}x{DEFAULT_SIZE[1]}"
    while True:
        ans = input(f"Image size in pixels, WxH or preset ({', '.join(CANVAS_PRESETS)}) "
                    f"[{default}]: ").strip() or default
        try:
            return parse_size(ans)
        except LuttyError as e:
            print(" ", e)


# command-line option -> DiagConfig field, for applying options on top of a preset
_OVERRIDES = {"input_space": "input_space", "kind": "kind", "primaries": "primaries",
              "description": "description", "output_space": "output_space",
              "lattice_size": "lattice_size", "grey": "grey", "bright": "bright",
              "dark": "dark", "guard": "guard", "seed": "seed", "half": "half",
              "ocio_config": "ocio_config", "ocio_colorspace": "ocio_colorspace"}


def build_config(args, explicit: dict | None = None) -> DiagConfig:
    if getattr(args, "preset", None):
        return _config_from_preset(args, explicit if explicit is not None else vars(args))
    if args.ocio_colorspace and not args.input_space:
        args.input_space = "ocio"
    interactive = not args.input_space and sys.stdin.isatty()
    space, kind = args.input_space, args.kind
    if not space:
        if not interactive:
            raise LuttyError("--input-space is required (see --list-spaces)")
        space, k = prompt_space()
        kind = kind or k
    if args.canvas is not None:
        w, h = parse_size(args.canvas)
    elif interactive and args.width is None and args.height is None:
        w, h = prompt_size()
    else:
        w, h = DEFAULT_SIZE
    return DiagConfig(
        input_space=space, kind=kind, primaries=args.primaries, description=args.description,
        ocio_config=args.ocio_config, ocio_colorspace=args.ocio_colorspace,
        out_dir=args.out,
        width=args.width if args.width is not None else w,
        height=args.height if args.height is not None else h,
        lattice_size=args.lattice_size, output_space=args.output_space,
        domain=tuple(args.domain) if args.domain else None,
        grey=args.grey, bright=args.bright, dark=args.dark,
        guard=args.guard, seed=args.seed, half=args.half, preview=not args.no_preview)


def _config_from_preset(args, explicit: dict) -> DiagConfig:
    cfg = P.get(args.preset).config(DiagConfig(out_dir=args.out))
    changes = {f: explicit[o] for o, f in _OVERRIDES.items() if o in explicit}
    if "domain" in explicit:
        changes["domain"] = tuple(explicit["domain"])
    if "no_preview" in explicit:
        changes["preview"] = not explicit["no_preview"]
    if "canvas" in explicit:
        changes["width"], changes["height"] = parse_size(explicit["canvas"])
    for k in ("width", "height"):
        if k in explicit:
            changes[k] = explicit[k]
    if "ocio_colorspace" in changes and "input_space" not in changes:
        changes["input_space"] = "ocio"
    if changes.get("input_space", cfg.input_space) != "custom" and "input_space" in changes:
        changes.setdefault("kind", None)
    return dataclasses.replace(cfg, **changes)


def main(argv=None) -> int:
    args = parse_args(argv)
    if args.list_spaces:
        print("Input colour spaces:\n" + csp.describe_presets())
        return 0
    if args.list_ocio_spaces:
        from .. import ocio
        try:
            print(ocio.describe_spaces(args.ocio_config))
        except LuttyError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        return 0
    if args.list_presets:
        errors: list = []
        P.all_presets(errors)
        print("Presets:\n" + P.describe())
        print(f"\nYour presets are saved in {P.user_file()}")
        for e in errors:
            print(f"warning: {e}", file=sys.stderr)
        return 0
    try:
        cfg = build_config(args, explicit_args(argv))
        if args.save_preset:
            P.save(args.save_preset, cfg, overwrite=args.overwrite_preset)
            print(f"Saved preset '{args.save_preset}' in {P.user_file()}")
        result = generate(cfg)
    except LuttyError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except (KeyboardInterrupt, EOFError):
        print("\ncancelled", file=sys.stderr)
        return 130
    out = result.out_dir.resolve()
    print(result.summary())
    print(f"\nWrote {len(result.files)} images + manifest.json to {out}")
    print(f"Next: run each image through the black box and save the results in "
          f"{out / 'outputs'} (see INSTRUCTIONS.txt).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
