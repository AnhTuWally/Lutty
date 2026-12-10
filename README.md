# Lutty

Build LUTs from black-box colour transforms by probing them with known images.
Runs on Windows, macOS and Linux (Python 3.10+, everything installs with pip).

You don't know what's inside the box (a comp, a grade, a game engine's post stack...), only
its input and output colour spaces. Lutty generates probe images, you render them through the
box, and Lutty tells you whether a LUT can reproduce it, which size it needs, and what gets in
the way (sharpening, auto exposure, noise, clipping, ...). Then it bakes the LUT (.cube and
.clf), measures how closely it matches the box, and lets you review it on your own
before/after frames with a report you can send.

## How it relates to a HALD CLUT

At its core Lutty uses the same idea as a HALD CLUT: an image that contains every colour of a
3D lattice (`01_lattice.exr`) is rendered through the unknown transform, and each output pixel
becomes one LUT entry. The differences:

| | HALD CLUT | Lutty |
|---|---|---|
| Lattice spacing | even in 0-1 display values | even in ACEScct (log) for scene-linear inputs, covering about -0.007 to 222 linear |
| Size | fixed by the level L: an L² cube in an L³ × L³ image | any lattice size (17, 33, 65...) laid out at the exact resolution the box expects |
| File | usually 8-bit PNG | float EXR: exact input values |
| Layout | bare grid | corner markers and guard bands: crops, resizes, shifts and flips are detected |
| Checks | assumes the transform is per-pixel and repeatable | five more probe images test it: a repeat (noise), a shuffled copy (sharpening, blur), bright/dark surrounds (auto-exposure), ramps (accuracy between lattice points) |
| Output | the rendered image is the LUT | .cube and .clf (with the ACEScct shaper inside), a measured accuracy report, and review on your own frames |

In short: a HALD captures the transform and trusts it is LUT-shaped; Lutty captures it the same
way, first checks whether it really is LUT-shaped, then measures how good the resulting LUT is.

## Download

Stand-alone apps for Windows, macOS and Linux (no Python needed) are attached to each
[release](https://github.com/AnhTuWally/Lutty/releases). Unzip and run **Lutty**; the
`lutty` program next to it is the command line
(`lutty diag | analyze | bake | apply | review | simulate`).

## Setup from source

```
python -m venv .venv
.venv/bin/pip install -e ".[dev]"        # Windows: .venv\Scripts\pip install -e ".[dev]"
```

Extras: `gui` (desktop app, includes OpenColorIO), `ocio` (OCIO input spaces on the command
line), `test` (library tests only), `dev` (everything, including the GUI tests), `build`
(PyInstaller).

This installs the commands `lutty-diag`, `lutty-analyze`, `lutty-bake`, `lutty-apply`,
`lutty-review` and `lutty-simulate` (also available as `python -m lutty <command>`). Image I/O uses OpenImageIO:
EXR, 16-bit PNG/TIFF and DPX are read bit-exact, with no colour management applied.

## Desktop app

```
pip install -e ".[gui]"
lutty-gui                      # or: lutty-gui path/to/project, python -m lutty gui
```

A project is a folder. The app walks through the steps in a sidebar:

- **Setup** - colour spaces (built-in, custom, or any space of an OCIO config), image size in
  pixels, lattice, advanced settings; validated live,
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
LUT on the ramps and on review pairs); "Show me" on a test
  in Analyse jumps straight there. The Analyse page's Ramps tab is an interactive plot of the
  box's response along each ramp, with the LUT's prediction and its error in codes.
- **Bake** - 3D (or 1D) LUT, size, which lattice renders to average, .cube and/or .clf, name
  and folder. Shows the accuracy against the box between lattice points (in 10-bit codes),
  warnings, and how to use the files in Nuke, Resolve and OCIO (with a config example).
- **Review** - check the LUT on real shots: add before/after pairs (the before frame in the
  input space, the after frame rendered by the box), or drop two folders and frames pair up by
  name (`shot010.0001.exr` ↔ `shot010_box.0001.png`). For each pair: thumbnails, LUT-vs-box
  numbers in codes, a difference heatmap, and Viewer wipe/difference. Writes a
  self-contained HTML report (all images embedded) to send to someone.

Per-project GUI state (outputs folder, manual slot assignments, checklist, bake settings) is
stored in
`lutty_gui.json` in the project folder.

`lutty-gui --self-test` checks an installation end to end (generate, simulated renders,
checks, analysis, viewer, bake, review) on a tiny project and exits.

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

### Input space from an OCIO config

Any colour space of your show's OCIO config (or OpenColorIO's built-in ACES configs) can be
the input space - camera logs, display encodings, anything Lutty does not know by itself:

```
lutty-diag --ocio-config /show/config.ocio --list-ocio-spaces
lutty-diag --ocio-config /show/config.ocio --ocio-colorspace "ARRI LogC4"
lutty-diag --ocio-config ocio://studio-config-latest --ocio-colorspace "S-Log3 S-Gamut3"
lutty-diag --ocio-colorspace ACEScct          # config from $OCIO
```

In the app: Setup → Input colour space → **OCIO**, then pick the config and the colour space.
Lutty takes the kind (scene-linear / log / display) from the space's `encoding` - or measures
it when the config does not say - and places mid-grey and the surrounds using OCIO's curve
(against the `scene_linear` role, or `cie_xyz_d65_interchange` for display spaces). `--kind`
overrides the kind. Only this step needs OpenColorIO (`pip install opencolorio`, included in
the `gui` extra); the project records the space, and the bake's OCIO config example uses its
name from your config.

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

## Step 5 - review on your own frames

```
lutty-review diagnostics/bake/show_lut.cube --before-dir frames/acescg --after-dir frames/box
lutty-review diagnostics/bake/show_lut.cube --pair plate.exr plate_box.png --html send.html
```

Render a few real frames through the black box ("after"), keep the originals ("before"), and
Lutty compares LUT(before) with after: max / p99 / rms in 10-bit codes, the share of pixels
off by more than 1 and 4 codes, and where the worst pixel is. Writes the LUT results,
heatmaps, `review.json` and `review.html` - one file with every image embedded, ready to
attach to an email or a ticket.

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
