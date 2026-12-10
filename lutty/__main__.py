"""python -m lutty <command> [args]   - commands: diag, analyze, bake, apply, review, simulate, gui"""

import sys

COMMANDS = {
    "diag": "lutty.cli.diag",
    "analyze": "lutty.cli.analyze",
    "analyse": "lutty.cli.analyze",
    "bake": "lutty.cli.bake",
    "apply": "lutty.cli.apply",
    "review": "lutty.cli.review",
    "simulate": "lutty.cli.simulate",
    "gui": "lutty.gui.app",
}


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help") or argv[0] not in COMMANDS:
        print("usage: python -m lutty {diag,analyze,bake,apply,review,simulate,gui} [options]\n\n"
              "  diag      generate diagnostic images for a black box\n"
              "  analyze   analyse the black box's renders of them\n"
              "  bake      bake the LUT (.cube / .clf) from the renders\n"
              "  apply     apply a .cube to an image, compare with a render\n"
              "  review    compare a LUT with the box on before/after frames (HTML report)\n"
              "  simulate  render them through a fake black box (testing / demo)\n"
              "  gui       open the desktop app (needs: pip install 'lutty[gui]')\n\n"
              "Run 'python -m lutty <command> --help' for the options of a command.")
        return 0 if argv and argv[0] in ("-h", "--help") else 2
    import importlib
    return importlib.import_module(COMMANDS[argv[0]]).main(argv[1:])


if __name__ == "__main__":
    sys.exit(main())
