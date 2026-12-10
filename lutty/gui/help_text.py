"""Tooltips and help texts, written for technical artists."""

INPUT_SPACE = (
    "The colour space the black box expects its input images in.\n\n"
    "This decides how the probe values are spread: scene-linear spaces (ACEScg, linear "
    "Rec.709 ...) are sampled through an ACEScct log curve so every stop gets equal "
    "attention; log and display spaces are sampled evenly in their own code values.\n\n"
    "It must match what you tell the host app the file is (its input / read colour space).")

CUSTOM_KIND = (
    "scene_linear: linear light, unbounded (like ACEScg).\n"
    "log: a camera or ACES log encoding, roughly 0-1.\n"
    "display: display-referred code values 0-1 (like sRGB or Rec.709 gamma 2.4).")

PRIMARIES = "Recorded for reference only - the primaries do not change the probe images."

OUTPUT_SPACE = (
    "What the black box outputs. Recorded in the project and the LUT header; it does not "
    "change the probe images.")

SIZE = (
    "Image size in pixels. Use the resolution the black box works at (project / timeline / "
    "render resolution) so nothing gets reformatted. The lattice and ramps adapt to any size.")

LATTICE = (
    "Points per axis of the diagnostic lattice (N x N x N colours).\n\n"
    "33 is a good default for diagnostics. Sizes of the form 2^k+1 (17, 33, 65) let the "
    "analysis estimate how big the final LUT needs to be.")

DOMAIN = (
    "The input range the lattice covers, in shaper coordinates:\n"
    " - scene-linear spaces: ACEScct values (0-1 = -0.007 to 222.9 linear)\n"
    " - log / display spaces: code values\n\n"
    "Extend it if the analysis says highlights keep changing above the lattice top.")

GREY = ("Mid-grey pixel value used for the background and the guard band. Default: linear "
        "0.18 converted into the input space.")
BRIGHT = ("Surround value for the bright-frame test (04). Default: linear 8.0 (about 5.5 stops "
          "over grey) - bright enough to trigger auto-exposure if the box has it.")
DARK = ("Surround value for the dark-frame test (05). Default: linear 0.002 (about 6.5 stops "
        "under grey).")
GUARD = ("Mid-grey band around the lattice, in pixels. It keeps blur/sharpen/halation from the "
         "surround out of the lattice, so the surround tests measure global effects only.")
SEED = "Random seed for the shuffled lattice (03). Any value works; it is stored in the project."
HALF = ("Write 16-bit half-float EXRs instead of 32-bit float. Only needed if the black box "
        "cannot read 32-bit float.")
PREVIEW = "Also write small log-view PNGs in preview/ for quick viewing. Never feed them to the box."

COMMAND = ("The command-line equivalent of these settings. Paste it in a terminal or a script "
           "to reproduce the exact same images.")

IMAGES = {
    "01_lattice": "Reference: every lattice colour, one pixel each, on a mid-grey frame.",
    "02_lattice_repeat": "Same pixels as 01. Render it separately: tests whether the box is "
                         "deterministic (grain, noise, dither).",
    "03_lattice_shuffled": "Same colours in a random pixel order: tests whether pixels affect "
                           "their neighbours (sharpening, blur, halation).",
    "04_surround_bright": "Lattice in a bright frame: tests for auto-exposure / adaptation.",
    "05_surround_dark": "Lattice in a dark frame: tests for auto-exposure / adaptation.",
    "06_ramps": "Neutral and per-channel ramps past the lattice range: range coverage and "
                "1D vs 3D behaviour.",
}

REGENERATE_WITH_OUTPUTS = (
    "This project already has {n} render(s) in outputs/.\n\n"
    "Regenerating replaces the diagnostic images, so those renders will no longer match. "
    "They will be moved to a backup folder (outputs_old_<date>), not deleted.")


# --------------------------------------------------------------------------- ③ Render

CHECKLIST = [
    "Each EXR is read as the input colour space ({space}) - no other input transform",
    "Output resolution is {w}×{h}: no reformat, crop, letterbox or scaling",
    "The black box's settings are the same for every render",
    "No viewer / display transform baked in on export (unless it is part of the black box)",
    "Saved as 16-bit PNG / TIFF or EXR, no dithering, no burn-ins or watermarks",
    "01 and 02 were rendered as two separate renders",
]

APP_HINTS = {
    "Nuke": """
<b>Read nodes</b>: set <i>Input Transform</i> (colorspace) to <b>{space}</b> and leave <i>raw data</i> off
unless the black box expects raw values. Format must stay {w}×{h}.<br>
<b>Project settings</b>: full-size format {w}×{h} so nothing gets reformatted.<br>
<b>The black box</b>: check for <i>Reformat</i>, <i>Transform</i>, <i>Sharpen</i>, <i>Glow</i>,
<i>Grain</i> nodes - the analysis will see them, but you may want them off.<br>
<b>Write node</b>: PNG 16-bit / TIFF 16-bit / EXR. Set its <i>Output Transform</i> so the
black box's output is written <b>once</b> - if the box already ends with the display transform,
write <i>raw</i>; otherwise write the output space ({out}).<br>
<b>Viewer</b>: the viewer process does not affect renders, but compare against it before
trusting the bake.""",
    "DaVinci Resolve": """
<b>Project settings</b>: timeline resolution {w}×{h}; <i>Mismatched resolution</i> = <b>Center crop
with no resizing</b>; <i>Image scaling</i> off.<br>
<b>Colour management</b>: set the clips' input colour space to <b>{space}</b> (or the matching
IDT/ACES input transform).<br>
<b>Grade / black box</b>: watch for noise reduction, sharpening, blur, halation or film-grain
OFX - the shuffle test will catch them.<br>
<b>Deliver</b>: TIFF 16-bit or EXR, <i>Render at source resolution</i>, data levels <b>Full</b>,
one file per clip, same name as the input (e.g. <code>01_lattice</code>).""",
    "Unreal Engine": """
<b>Texture import</b>: import the EXRs as HDR (compression <i>HDR</i> / <i>HDR Compressed</i> off),
<b>sRGB off</b>, <b>no mipmaps</b>, filter <i>Nearest</i>, never stream.<br>
<b>Display 1:1</b>: show each image full-screen at exactly {w}×{h} (e.g. a UMG image or a
media plate in screen space) - any texture filtering mixes lattice pixels.<br>
<b>Post process</b>: exposure <b>Manual</b> (auto-exposure off), bloom, vignette, film grain,
chromatic aberration, lens flares and motion blur off - unless they are what you want to bake.<br>
<b>Anti-aliasing</b>: TAA/TSR blend neighbouring pixels: turn AA off for the probe renders.<br>
<b>Movie Render Queue</b>: output {w}×{h}, PNG 16-bit or EXR, no burn-ins.""",
    "Houdini (COPs)": """
<b>File COP</b>: read as <b>{space}</b> (OCIO colour space on the File node), keep the
resolution {w}×{h} - no scale or crop.<br>
<b>The black box</b>: check for blur / sharpen / glow nodes in the network.<br>
<b>ROP</b>: PNG 16-bit / TIFF 16-bit / EXR, output colour space set so the box's output is
written once ({out}).""",
    "Other": """
<b>Input</b>: tell the app the files are <b>{space}</b> and make sure it does not convert them
on import.<br>
<b>Resolution</b>: keep {w}×{h}, no scaling, cropping or letterboxing.<br>
<b>Effects</b>: auto-exposure, sharpening, blur, bloom, grain and anti-aliasing are all things
the analysis will detect - decide whether they belong in the LUT.<br>
<b>Export</b>: 16-bit PNG / TIFF or EXR, same base name as the input, into the outputs folder.""",
}

SLOT_HELP = ("Drop a render here (or use Choose…). Files in the outputs folder are picked up "
             "automatically when their name starts with the slot name.")

# --------------------------------------------------------------------------- ④ Analyse

EXPLAIN = {
    "output_format": {
        "PASS": "The renders have enough precision to measure the black box.",
        "WARN": "8-bit renders round every value to 1/255. Fine for diagnostics, but the LUT "
                "built from them inherits that rounding (visible as banding in gradients). "
                "<b>What to do:</b> render the final bake as 16-bit PNG/TIFF or EXR.",
    },
    "geometry": {
        "PASS": "Every render has the right size and the corner markers are exactly where they "
                "should be, so every lattice pixel can be found.",
        "FAIL": "A render is resized, cropped, shifted or flipped, so lutty cannot tell which "
                "pixel is which colour. <b>What to do:</b> check the project / timeline "
                "resolution, reformat / scaling options, overscan and letterboxing, then render "
                "again. Nothing else in the report can be trusted until this passes.",
    },
    "files": {
        "PASS": "Each render looks like the diagnostic image it was assigned to.",
        "FAIL": "At least one render looks like a different diagnostic image (for example the "
                "shuffled lattice in the 01 slot). <b>What to do:</b> check the file names and "
                "the slot assignments on the Render page.",
    },
    "determinism": {
        "PASS": "Rendering the same image twice gives the same result.",
        "WARN": "Two renders of the same image differ: the box adds grain, noise or dither. A "
                "LUT can only capture the average colour response. <b>What to do:</b> switch "
                "grain / noise / dither off if you can; otherwise bake in patch mode, which "
                "averages blocks of pixels.",
    },
    "spatial": {
        "PASS": "Each pixel's output depends only on its own input colour - exactly what a LUT "
                "can represent.",
        "FAIL": "Shuffling the pixels changed their output, so neighbouring pixels influence "
                "each other: sharpening, blur, bloom/halation, local contrast, lens effects or "
                "anti-aliasing. <b>What to do:</b> switch those off for the bake if they should "
                "not be in the LUT; otherwise bake in patch mode, which captures the colour part "
                "only (the spatial effect itself cannot be in a LUT).",
    },
    "content": {
        "PASS": "The rest of the frame does not change the lattice's colours: no auto-exposure "
                "or adaptive tone mapping.",
        "FAIL": "The same colours came out differently in a bright and a dark frame: the box "
                "adapts to the image (auto-exposure, eye adaptation, adaptive tone mapping). No "
                "static LUT can do that. <b>What to do:</b> lock exposure / adaptation in the "
                "box (e.g. Manual exposure) and render again.",
    },
    "range": {
        "PASS": "The lattice covers the whole input range the black box responds to.",
        "WARN": "The black box still changes beyond the lattice range, so values outside it "
                "would be clamped by the LUT. <b>What to do:</b> use the suggested domain "
                "(Setup → Advanced → Lattice domain) for the bake.",
    },
    "separability": {
        "INFO": "Shows whether the channels act independently (a 1D LUT would do) or interact "
                "(a 3D LUT is needed - normal for gamut mapping, saturation and looks).",
    },
    "lut_accuracy": {
        "PASS": "A LUT of the diagnostic size already reproduces the box closely between "
                "lattice points.",
        "INFO": "Estimates how large the LUT must be by checking how fast the error shrinks with "
                "resolution. Large errors that barely shrink mean the box has hard edges "
                "(clipping), usually in saturated highlights - check those colours visually "
                "after the bake.",
    },
}
SKIPPED = ("This test was not run because the render it needs is missing; its result is "
           "<b>assumed</b>. Add the render on the Render page and analyse again.")
