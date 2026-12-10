# Lutty

Build LUTs from black-box colour transforms by probing them with known images.
Runs on Windows, macOS and Linux (Python 3.10+, everything installs with pip).

You don't know what's inside the box (a comp, a grade, a game engine's post stack...), only
its input and output colour spaces. Lutty generates probe images, you render them through the
box, and Lutty tells you whether a LUT can reproduce it, which size it needs, and what gets in
the way (sharpening, auto exposure, noise, clipping, ...). Then it bakes the LUT (.cube and
.clf) and measures how closely it matches the box.

## Download

Stand-alone apps for Windows, macOS and Linux (no Python needed) are attached to each
[release](https://github.com/AnhTuWally/Lutty/releases). Unzip and run **Lutty**; the
`lutty` program next to it is the command line
(`lutty diag | analyze | bake | apply | simulate`).

## Setup from source

```
python -m venv .venv
.venv/bin/pip install -e ".[dev]"        # Windows: .venv\Scripts\pip install -e ".[dev]"
```

Extras: `gui` (desktop app), `test` (library tests only), `dev` (everything, including the
GUI tests), `build` (PyInstaller).

This installs the commands `lutty-diag`, `lutty-analyze`, `lutty-bake`, `lutty-apply` and
`lutty-simulate` (also available as `python -m lutty diag|analyze|bake|apply|simulate`). Image I/O uses OpenImageIO:
EXR, 16-bit PNG/TIFF and DPX are read bit-exact, with no colour management applied.

## Desktop app

```
pip install -e ".[gui]"
lutty-gui                      # or: lutty-gui path/to/project, python -m lutty gui
```

A project is a folder. The app walks through the steps in a sidebar:

- **Setup** - colour spaces, image size in pixels, lattice, advanced settings; validated live,
  with a layout preview and the equivalent command line. **Presets** save and recall whole
  setups (built-in ones like "ACEScg · HD 1920×1080 · 33³", your own, and studio-wide ones).
- **Generate** - writes the images in the background and shows thumbnails.
- **Render** - you render the images in your own app. Six output slots fill automatically as
  renders appear in the outputs folder (or any folder you pick); drop files on a slot, or drop
  a batch on the page to have them sorted by content. Every file is checked on arrival (size,
  bit depth, flips/shifts, wrong slot, same file twice). Includes a render checklist and hints
  for Nuke, Resolve, Unreal and Houdini.
- **Analyse** - runs the analysis; colour-coded verdict, every test with a "what it means /
  what to do" explanation, recommended bake settings, ramp plot, full report, and a warning
  when the renders changed since the last run.
- **Viewer** - look at the inputs and renders: exposure, gamma, channel isolate, raw / log /
  sRGB view, zoom to pixels, A/B wipe and difference heatmaps, and a pixel readout that tells
  you which lattice point (and input value) you are looking at. One-click comparisons match
  the analysis tests (01↔02, 01↔03 un-shuffled, 01↔04/05, input↔render) and the bake (box ↔
LUT on the ramps and on your own image); "Show me" on a test
  in Analyse jumps straight there. The Analyse page's Ramps tab is an interactive plot of the
  box's response along each ramp, with the LUT's prediction and its error in codes.
- **Bake** - 3D (or 1D) LUT, size, which lattice renders to average, .cube and/or .clf, name
  and folder. Shows the accuracy against the box between lattice points (in 10-bit codes),
  warnings, and how to use the files in Nuke, Resolve and OCIO (with a config example).
  "Check with your own image": render a test frame through the box, apply the LUT to the same
  frame, and see the difference in numbers and in the Viewer.

Per-project GUI state (outputs folder, manual slot assignments, checklist, bake settings) is
stored in
`lutty_gui.json` in the project folder.

`lutty-gui --self-test` checks an installation end to end (generate, simulated renders,
checks, analysis, viewer, bake) on a tiny project and exits.

## Presets

```
lutty-diag --list-presets
lutty-diag --preset "ACEScg · UHD" -o shot010_diag      # a unique part of the name is enough
lutty-diag --preset "ACEScg · HD" -n 17                # a preset with one setting changed
lutty-diag -i arri_logc4 -n 17 --save-preset "LogC4 quick"
```

Your presets live in `presets.json` in the user config folder (`%APPDATA%\lutty`,
`~/Library/Application Support/lutty`, `~/.config/lutty`; override with `LUTTY_CONFIG_DIR`).
To share presets with a team, export them (Setup page ⋯ menu) to a shared drive and point
`LUTTY_PRESETS_PATH` at the file(s) (separated by `;` on Windows, `:` elsewhere): they show up
read-only for everyone.

## Step 1 - diagnostic images

```
lutty-diag --input-space acescg              # or omit -i to be asked
lutty-diag -i acescg --canvas uhd            # image size preset
lutty-diag -i acescg --width 2048 --height 858
lutty-diag --list-spaces
lutty-diag -i custom --kind log --grey 0.41  # describe an unknown space
```

Writes `diagnostics/` with six EXR probe images, `manifest.json` and `INSTRUCTIONS.txt`.
Use the image size the black box expects; the lattice and ramps adapt to any size.

## Step 2 - render through the black box (manually)

Render each EXR unchanged and save results in `diagnostics/outputs/` with the same base
names (EXR, TIFF, 16-bit PNG or DPX; a frame-number suffix like `.0001` is fine).

## Step 3 - analyse

```
lutty-analyze diagnostics
lutty-analyze diagnostics --file 01_lattice=renders/v003.png   # files with other names
```

Checks geometry, that each file is in the right slot, determinism, per-pixel behaviour
(shuffle test), frame dependence (auto-exposure), range coverage, channel separability and
the LUT size needed, then gives a verdict and recommended bake settings. Writes
`diagnostics/analysis/`: `report.txt`, `report.json`, `ramps_plot.png`,
`lattice_01.npy` and a provisional `.cube` (for a first look - bake the real one next).

## Step 4 - bake

```
lutty-bake diagnostics                          # 3D LUT at the captured lattice size
lutty-bake diagnostics --size 33 --name show_lut --format cube
lutty-bake diagnostics --type 1d                # per-channel curves (only if separable)
lutty-apply diagnostics/bake/show_lut.cube shot.exr --out shot_lut.exr --compare shot_box.png
```

The bake averages 01 with 02 and the un-shuffled 03 when they agree within noise (less noise in
the LUT; renders with spatial effects are left out), resamples if another size is asked for,
then checks the LUT against the box between lattice points using the 06 ramps. Writes
`diagnostics/bake/`:

- `<name>.cube` - takes **ACEScct-encoded** input for scene-linear spaces (convert ACEScg →
  ACEScct before it), code values for log/display spaces. Resolve, Nuke, Adobe, OCIO...
- `<name>.clf` - Academy/ASC Common LUT Format v3 with the ACEScct shaper inside: takes the
  input space (e.g. ACEScg) directly. OpenColorIO 2, Nuke's OCIOFileTransform...
- `<name>_bake.txt/.json` - accuracy, warnings, how to use the files, an OCIO config example.
- `check/<name>_06_ramps.exr` - the LUT applied to the ramps, for the Viewer.

Both formats are tested against OpenColorIO 2 (they match Lutty's own LUT evaluation within
0.05 of a 10-bit code), including the OCIO config example.

Accuracy is graded on the error between lattice points: ✓ under ~1 code (p99), ⚠ a few codes,
✗ more. Large errors usually sit where saturated colours clip at the display gamut edge: the
box changes faster there than any lattice can follow. A bigger lattice helps (the analysis
estimates how much); resampling a captured lattice up does not.

## Library API

```python
from lutty.diag import DiagConfig, plan, generate
from lutty.analyze import run
from lutty import bake, lut

cfg = DiagConfig(input_space="acescg", width=1920, height=1080, out_dir="diagnostics")
plan(cfg)                      # validate only (cheap) - raises LuttyError
generate(cfg, progress=lambda f, msg: print(f, msg))
rep = run("diagnostics")       # AnalysisReport: verdict, recommendations, tests, ...
res = bake.run("diagnostics", cfg=bake.BakeConfig(size=33))   # BakeResult: lut, accuracy, ...
out = lut.load("diagnostics/bake/acescg_to_rec709_33.cube").apply(acescg_pixels)
```

## Testing

```
pytest                                      # full suite, uses the fake black box
lutty-simulate diagnostics --sharpen 0.5    # fake renders with problems, for demos
lutty-simulate diagnostics --separable      # a box a 1D LUT can represent
```

CI (`.github/workflows/ci.yml`) runs the suite on Windows, macOS and Linux with Python 3.10
and 3.13, plus a library-only job without Qt.

## Building the stand-alone app

```
pip install -e ".[gui,build]"
python tools/build_app.py --test --zip      # -> dist/Lutty/, dist/Lutty-<version>-<os>.zip
```

PyInstaller builds for the OS it runs on. Pushing a `v*` tag runs
`.github/workflows/build.yml`, which builds, self-tests and attaches the apps for every OS
to the release.
