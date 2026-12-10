"""Diagnostic image generation (library API).

    from lutty.diag import DiagConfig, plan, generate
    cfg = DiagConfig(input_space="acescg", width=1920, height=1080, out_dir="diagnostics")
    p = plan(cfg)            # validates, no files written - cheap, for live UI feedback
    result = generate(cfg)   # writes images, manifest.json, INSTRUCTIONS.txt

All problems are raised as LuttyError.
"""

from __future__ import annotations

import json
import re
from . import shell
from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from . import __version__
from . import colorspaces as csp
from .errors import LuttyError, report
from .exrio import read_exr, write_exr
from .layout import (SAFE_INSET, TileLayout, check_clear_of_markers, draw_markers,
                     largest_lattice, lattice_coords, make_tile_layout)

RAMP_SAMPLES = 1024          # maximum; fewer on narrow canvases
RAMP_MIN_SAMPLES = 64
RAMP_BAND_H = 16             # maximum; thinner on short canvases
RAMP_GAP = 8
RAMP_EXTEND = (0.10, 0.20)   # extend ramps below / above the lattice domain (fraction of span)

# Reference *linear* values, converted into the input space when its curve is known.
GREY_LIN, BRIGHT_LIN, DARK_LIN = 0.18, 8.0, 0.002

CANVAS_PRESETS = {
    "hd": (1920, 1080), "1080p": (1920, 1080), "720p": (1280, 720),
    "2k": (2048, 1080), "2k_scope": (2048, 858), "2k_flat": (1998, 1080),
    "uhd": (3840, 2160), "4k_uhd": (3840, 2160), "2160p": (3840, 2160),
    "4k": (4096, 2160), "4k_dci": (4096, 2160),
}
DEFAULT_SIZE = (1920, 1080)
MIN_SIZE, MAX_SIZE = 128, 16384
GOOD_LATTICE_SIZES = (5, 9, 17, 33, 65, 129)

NAMES = ["01_lattice", "02_lattice_repeat", "03_lattice_shuffled",
         "04_surround_bright", "05_surround_dark", "06_ramps"]

Progress = Optional[Callable[[float, str], Optional[bool]]]


# --------------------------------------------------------------------------- config

@dataclass
class DiagConfig:
    input_space: str = "acescg"
    out_dir: Path | str = "diagnostics"
    width: int = DEFAULT_SIZE[0]
    height: int = DEFAULT_SIZE[1]
    lattice_size: int = 33
    output_space: str = "rec709"
    # custom input space (kind also overrides the detected kind of an OCIO space)
    kind: Optional[str] = None
    primaries: Optional[str] = None
    description: str = ""
    # input space from an OCIO config (input_space "ocio"); config None = $OCIO
    ocio_config: Optional[str] = None
    ocio_colorspace: Optional[str] = None
    # overrides
    domain: Optional[tuple[float, float]] = None
    grey: Optional[float] = None
    bright: Optional[float] = None
    dark: Optional[float] = None
    # image settings
    guard: int = 16
    seed: int = 1234
    half: bool = False
    preview: bool = True

    def to_dict(self) -> dict:
        d = {f.name: getattr(self, f.name) for f in fields(self)}
        d["out_dir"] = str(d["out_dir"])
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "DiagConfig":
        known = {f.name for f in fields(cls)}
        cfg = cls(**{k: v for k, v in d.items() if k in known})
        if cfg.domain is not None:
            cfg.domain = tuple(cfg.domain)
        return cfg


def parse_size(s: str) -> tuple[int, int]:
    """'1920x1080', '1920 1080', '1920,1080', '1920*1080' or a preset name."""
    key = s.strip().lower()
    if key.replace(" ", "_") in CANVAS_PRESETS:
        return CANVAS_PRESETS[key.replace(" ", "_")]
    mt = re.fullmatch(r"(\d+)\s*(?:[x*,×]|\s)\s*(\d+)", key)
    if mt:
        return int(mt.group(1)), int(mt.group(2))
    raise LuttyError(f"'{s}' is not a size like 1920x1080 or a preset "
                     f"({', '.join(CANVAS_PRESETS)})")


def resolve_space(cfg: DiagConfig) -> csp.ColorSpace:
    if cfg.input_space.strip().lower() == "ocio":
        if not cfg.ocio_colorspace:
            raise LuttyError("an OCIO input space needs a colour space name from the config")
        from . import ocio
        return ocio.describe(cfg.ocio_config, cfg.ocio_colorspace, cfg.kind)
    if cfg.input_space.strip().lower() == "custom":
        if not cfg.kind:
            raise LuttyError("a custom input space needs a kind (scene_linear, log or display)")
        if cfg.kind not in csp.KINDS:
            raise LuttyError(f"kind must be one of {', '.join(csp.KINDS)}")
        return csp.custom(cfg.kind, cfg.primaries or "unknown", cfg.description)
    try:
        cs = csp.lookup(cfg.input_space)
    except KeyError:
        raise LuttyError(f"unknown input space '{cfg.input_space}'") from None
    if cfg.kind and cfg.kind != cs.kind:
        raise LuttyError(f"kind {cfg.kind} contradicts {cs.name}, which is {cs.kind}")
    return cs


def equivalent_command(cfg: DiagConfig) -> str:
    """The CLI line that reproduces this configuration."""
    a = ["lutty-diag", "-i", cfg.input_space]
    if cfg.input_space.lower() == "ocio":
        if cfg.ocio_config:
            a += ["--ocio-config", cfg.ocio_config]
        a += ["--ocio-colorspace", str(cfg.ocio_colorspace)]
        if cfg.kind:
            a += ["--kind", cfg.kind]
    if cfg.input_space.lower() == "custom":
        a += ["--kind", str(cfg.kind)]
        if cfg.primaries:
            a += ["--primaries", cfg.primaries]
        if cfg.description:
            a += ["--description", cfg.description]
    a += ["--width", str(cfg.width), "--height", str(cfg.height), "-n", str(cfg.lattice_size)]
    if cfg.output_space != "rec709":
        a += ["--output-space", cfg.output_space]
    if cfg.domain is not None:
        a += ["--domain", f"{cfg.domain[0]:g}", f"{cfg.domain[1]:g}"]
    for k in ("grey", "bright", "dark"):
        if getattr(cfg, k) is not None:
            a += [f"--{k}", f"{getattr(cfg, k):g}"]
    if cfg.guard != 16:
        a += ["--guard", str(cfg.guard)]
    if cfg.seed != 1234:
        a += ["--seed", str(cfg.seed)]
    if cfg.half:
        a.append("--half")
    if not cfg.preview:
        a.append("--no-preview")
    a += ["-o", str(cfg.out_dir)]
    return shell.join(a)


# --------------------------------------------------------------------------- plan

@dataclass
class DiagPlan:
    """Everything decided before writing files."""
    config: DiagConfig
    space: csp.ColorSpace
    lo: float
    hi: float
    layout: TileLayout
    refs: dict
    max_lattice: int
    warnings: list[str] = field(default_factory=list)

    @property
    def pixel_range(self) -> tuple[float, float]:
        return float(self.space.shaper_decode(self.lo)), float(self.space.shaper_decode(self.hi))


def plan(cfg: DiagConfig) -> DiagPlan:
    """Validate a configuration and work out the layout. Raises LuttyError. Writes nothing."""
    cs = resolve_space(cfg)
    w, h, n = cfg.width, cfg.height, cfg.lattice_size
    if w < MIN_SIZE or h < MIN_SIZE:
        raise LuttyError(f"image size {w}x{h} is too small (minimum {MIN_SIZE}x{MIN_SIZE})")
    if w > MAX_SIZE or h > MAX_SIZE:
        raise LuttyError(f"image size {w}x{h} is too large (maximum {MAX_SIZE})")
    if n < 2:
        raise LuttyError("lattice size must be at least 2")
    if cfg.guard < 0:
        raise LuttyError("guard band cannot be negative")
    lo, hi = cfg.domain if cfg.domain is not None else cs.domain
    if hi <= lo:
        raise LuttyError("domain HI must be greater than LO")

    biggest = largest_lattice(w, h, cfg.guard, max(n, 129))
    layout = make_tile_layout(n, w, h, cfg.guard)
    if layout is None:
        nice = max((k for k in GOOD_LATTICE_SIZES if k <= biggest), default=0)
        if biggest >= 2:
            hint = f"the largest lattice that fits is {biggest}"
            if nice:
                hint += f" (sizes of the form 2^k+1 work best for the analysis: use {nice})"
            hint += ", or use a bigger image"
        else:
            hint = "use a bigger image"
        raise LuttyError(f"a {n}^3 lattice does not fit in {w}x{h} pixels; {hint}.")
    g = cfg.guard
    try:
        check_clear_of_markers((layout.x0 - g, layout.y0 - g, layout.width + 2 * g,
                                layout.height + 2 * g), w, h, f"the {n}^3 lattice")
    except ValueError as e:
        raise LuttyError(str(e)) from None

    refs, warnings = _reference_values(cs, cfg, lo, hi)
    if (n - 1) % 4 != 0:
        warnings.append(f"lattice size {n} is not of the form 4k+1 (e.g. 17, 33, 65): the "
                        "analysis cannot estimate the LUT size needed")
    p = DiagPlan(cfg, cs, lo, hi, layout, refs, biggest, warnings)
    _ramps_geometry(p)        # raises if the ramps do not fit
    return p


def _reference_values(cs: csp.ColorSpace, cfg: DiagConfig, lo: float, hi: float):
    """Grey / bright / dark / marker levels, both as shaper coord u and pixel value."""
    warnings = []
    span = hi - lo
    fallback = {"grey": 0.5, "bright": 0.95, "dark": 0.05}
    lin = {"grey": GREY_LIN, "bright": BRIGHT_LIN, "dark": DARK_LIN}
    out = {}
    for key in ("grey", "bright", "dark"):
        override = getattr(cfg, key)
        if override is not None:
            u = float(cs.shaper_encode(override))
            source = "user"
        else:
            u = cs.linear_to_u(lin[key])
            source = f"linear {lin[key]}"
            if u is None:
                u = lo + fallback[key] * span
                source = f"{int(fallback[key] * 100)}% of domain (curve unknown)"
                warnings.append(f"{key} level guessed at {source}; set it explicitly")
            u = float(np.clip(u, lo, hi))
        out[key] = {"u": u, "value": float(cs.shaper_decode(u)), "source": source}
    out["marker_lo"] = {"u": lo, "value": float(cs.shaper_decode(lo)), "source": "domain min"}
    hu = lo + 0.9 * span
    out["marker_hi"] = {"u": hu, "value": float(cs.shaper_decode(hu)), "source": "90% of domain"}
    return out, warnings


# --------------------------------------------------------------------------- images

def _lattice_image(p: DiagPlan, values, order, surround):
    cfg, lay, g = p.config, p.layout, p.config.guard
    grey = p.refs["grey"]["value"]
    img = np.full((cfg.height, cfg.width, 3), surround, np.float64)
    gx, gy = lay.x0 - g, lay.y0 - g
    img[gy:gy + lay.height + 2 * g, gx:gx + lay.width + 2 * g] = grey
    xs, ys = lay.positions()
    img[ys, xs] = values[order]
    draw_markers(img, p.refs["marker_lo"]["value"], p.refs["marker_hi"]["value"])
    return img


def _ramps_geometry(p: DiagPlan):
    w, h = p.config.width, p.config.height
    samples = min(RAMP_SAMPLES, w - 2 * SAFE_INSET)
    if samples < RAMP_MIN_SAMPLES:
        raise LuttyError(f"the image is too narrow for the ramps (need width >= "
                         f"{RAMP_MIN_SAMPLES + 2 * SAFE_INSET})")
    nb = 10
    band_h, gap = RAMP_BAND_H, RAMP_GAP
    avail = h - 2 * SAFE_INSET
    while band_h > 4 and nb * band_h + (nb - 1) * gap > avail:
        band_h -= 2
        gap = max(2, band_h // 2)
    total_h = nb * band_h + (nb - 1) * gap
    if total_h > avail:
        raise LuttyError(f"the image is too short for the ramps (need height >= "
                         f"{total_h + 2 * SAFE_INSET})")
    x0, y0 = (w - samples) // 2, (h - total_h) // 2
    try:
        check_clear_of_markers((x0, y0, samples, total_h), w, h, "the ramps")
    except ValueError as e:
        raise LuttyError(str(e)) from None
    return samples, band_h, gap, x0, y0


def _ramps_image(p: DiagPlan):
    cs, lo, hi, refs = p.space, p.lo, p.hi, p.refs
    span = hi - lo
    samples, band_h, gap, x0, y0 = _ramps_geometry(p)
    u = np.linspace(lo - RAMP_EXTEND[0] * span, hi + RAMP_EXTEND[1] * span, samples)
    fixed_levels = [("domain_min", lo), ("grey", refs["grey"]["u"]), ("75pct", lo + 0.75 * span)]
    bands = [("neutral", None, None)]
    for ch in "RGB":
        for label, fu in fixed_levels:
            bands.append((ch, label, fu))

    img = np.full((p.config.height, p.config.width, 3), refs["grey"]["value"], np.float64)
    meta = []
    for i, (ch, label, fu) in enumerate(bands):
        y = y0 + i * (band_h + gap)
        band = np.empty((samples, 3))
        if ch == "neutral":
            band[:] = u[:, None]
        else:
            band[:] = fu
            band[:, "RGB".index(ch)] = u
        img[y:y + band_h, x0:x0 + samples] = cs.shaper_decode(band)[None]
        meta.append({
            "index": i, "channel": ch, "others_fixed_at": label,
            "others_fixed_u": None if fu is None else float(fu),
            "y": y, "height": band_h, "read_row": y + band_h // 2,
        })
    draw_markers(img, refs["marker_lo"]["value"], refs["marker_hi"]["value"])
    ramps_meta = {
        "x0": x0, "samples": samples,
        "u_start": float(u[0]), "u_end": float(u[-1]),
        "inside_domain": [lo, hi],
        "note": "sample k has shaper coordinate linspace(u_start, u_end, samples)[k]",
        "bands": meta,
    }
    return img, ramps_meta


def _preview(img, p: DiagPlan, path: Path):
    from .images import write_image
    u = p.space.shaper_encode(img)
    write_image(path, np.clip((u - p.lo) / (p.hi - p.lo), 0, 1), "uint8")


# --------------------------------------------------------------------------- generate

@dataclass
class DiagResult:
    out_dir: Path
    plan: DiagPlan
    manifest: dict
    files: list[Path]

    @property
    def warnings(self) -> list[str]:
        return self.plan.warnings

    def summary(self) -> str:
        p, cfg = self.plan, self.plan.config
        lo_v, hi_v = p.pixel_range
        r = p.refs
        lines = [
            f"Input space : {p.space.name} ({p.space.kind}, {p.space.primaries}) - shaper "
            f"{p.space.shaper_name}",
            f"Domain      : u = {p.lo} .. {p.hi}  ->  pixel values {lo_v:.6g} .. {hi_v:.6g}",
            f"Lattice     : {cfg.lattice_size}^3 = {cfg.lattice_size ** 3} points in a "
            f"{p.layout.width}x{p.layout.height} block, canvas {cfg.width}x{cfg.height}, "
            f"{'half' if cfg.half else 'float'} EXR",
            f"Grey / bright / dark surround: {r['grey']['value']:.6g} / "
            f"{r['bright']['value']:.6g} / {r['dark']['value']:.6g}",
        ]
        lines += [f"WARNING: {w}" for w in p.warnings]
        return "\n".join(lines)


def generate(cfg: DiagConfig, progress: Progress = None) -> DiagResult:
    """Write the diagnostic images, manifest.json and INSTRUCTIONS.txt into cfg.out_dir."""
    p = plan(cfg)
    cs, n, lo, hi = p.space, cfg.lattice_size, p.lo, p.hi
    out = Path(cfg.out_dir)
    report(progress, 0.0, "preparing")
    try:
        (out / "outputs").mkdir(parents=True, exist_ok=True)
        if cfg.preview:
            (out / "preview").mkdir(exist_ok=True)
    except OSError as e:
        raise LuttyError(f"cannot create {out}: {e}") from None

    values = cs.shaper_decode(lattice_coords(n, lo, hi))
    identity = np.arange(n ** 3)
    perm = np.random.default_rng(cfg.seed).permutation(n ** 3)
    np.save(out / "shuffle_permutation.npy", perm)
    r = p.refs

    specs = [
        ("01_lattice", lambda: _lattice_image(p, values, identity, r["grey"]["value"]),
         "Reference lattice on a mid-grey surround.",
         {"order": "identity", "surround": "grey"},
         {"ramps": False, "lattice": "ordered", "surround": "grey"}),
        ("02_lattice_repeat", None,
         "Pixel-identical copy of 01. Compared with 01 to test determinism (noise, grain, dither).",
         {"order": "identity", "surround": "grey", "same_as": "01_lattice"},
         {"ramps": False, "lattice": "ordered", "surround": "grey"}),
        ("03_lattice_shuffled", lambda: _lattice_image(p, values, perm, r["grey"]["value"]),
         "Same lattice with pixel order shuffled (shuffle_permutation.npy). "
         "Un-shuffled and compared with 01: differences mean spatial operations.",
         {"order": "shuffle_permutation.npy", "surround": "grey"},
         {"ramps": False, "lattice": "shuffled", "surround": "grey"}),
        ("04_surround_bright", lambda: _lattice_image(p, values, identity, r["bright"]["value"]),
         "Lattice inside a bright frame. Differences from 01 mean auto-exposure or adaptive "
         "tone mapping.",
         {"order": "identity", "surround": "bright"},
         {"ramps": False, "lattice": "ordered", "surround": "bright"}),
        ("05_surround_dark", lambda: _lattice_image(p, values, identity, r["dark"]["value"]),
         "Lattice inside a dark frame. Differences from 01 mean auto-exposure or adaptive "
         "tone mapping.",
         {"order": "identity", "surround": "dark"},
         {"ramps": False, "lattice": "ordered", "surround": "dark"}),
        ("06_ramps", None,
         "Neutral and per-channel ramps extending past the lattice domain: range coverage "
         "and channel separability.",
         {},
         {"ramps": True, "lattice": "none", "surround": "grey"}),
    ]
    attrs = {"lutty_version": __version__, "lutty_input_space": cs.name,
             "lutty_lattice_size": n}
    files, written, ramps_meta, img01 = [], [], None, None
    for i, (name, make, purpose, extra, fp) in enumerate(specs):
        report(progress, i / len(specs), f"writing {name}")
        if name == "02_lattice_repeat":
            img = img01
        elif name == "06_ramps":
            img, ramps_meta = _ramps_image(p)
        else:
            img = make()
        if name == "01_lattice":
            img01 = img
        path = out / f"{name}.exr"
        try:
            write_exr(path, img, half=cfg.half, attrs=attrs | {"lutty_image": name})
            if cfg.preview:
                _preview(img, p, out / "preview" / f"{name}.png")
        except Exception as e:
            raise LuttyError(f"cannot write {path}: {e}") from None
        written.append(path)
        files.append({"file": path.name, "purpose": purpose, "fingerprint": fp} | extra)

    # Self-check: read back and confirm the lattice landed where the manifest says.
    report(progress, 0.95, "verifying")
    xs, ys = p.layout.positions()
    tol = 1e-3 if cfg.half else 1e-6
    for name, order in (("01_lattice", identity), ("03_lattice_shuffled", perm)):
        back = read_exr(out / f"{name}.exr").astype(np.float64)
        expect = values[order]
        err = np.abs(back[ys, xs] - expect) / np.maximum(np.abs(expect), 1.0)
        if err.max() > tol:
            raise LuttyError(f"internal error: self-check failed for {name} "
                             f"(max rel err {err.max():.2e})")

    manifest = {
        "tool": "lutty_diag", "lutty_version": __version__,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "command": equivalent_command(cfg),
        "config": cfg.to_dict(),
        "input_space": cs.to_dict(),
        "output_space": cfg.output_space,
        "pixel_type": "half" if cfg.half else "float",
        "canvas": {"width": cfg.width, "height": cfg.height},
        "domain": {"lo": lo, "hi": hi, "units": f"shaper coordinates ({cs.shaper_name})"},
        "shaper": cs.shaper_name,
        "lattice": {
            "size": n, "ordering": "red fastest: index = r + g*N + b*N*N",
            "coordinate_k": "lo + k/(N-1) * (hi - lo), then shaper-decoded to pixel values",
            "layout": p.layout.to_dict() | {
                "tiling": "one NxN tile per blue level, tiles laid out in a cols x rows grid; "
                          "inside a tile x = red index, y = green index"},
            "guard_band_px": cfg.guard,
        },
        "shuffle": {"seed": cfg.seed, "file": "shuffle_permutation.npy",
                    "meaning": "slot k of the shuffled image holds lattice index perm[k]"},
        "reference_values": r,
        "ramps": ramps_meta,
        "markers": draw_markers(np.zeros((cfg.height, cfg.width, 3)), 0, 1),
        "files": files,
        "outputs_folder": "outputs/",
        "warnings": p.warnings,
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    _write_instructions(out, p, files)
    report(progress, 1.0, "done")
    return DiagResult(out, p, manifest, written)


def load_manifest(folder: Path | str) -> dict:
    path = Path(folder) / "manifest.json"
    if not path.is_file():
        raise LuttyError(f"{path} not found - not a lutty diagnostics folder")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise LuttyError(f"{path} is not valid JSON: {e}") from None


def _write_instructions(out: Path, p: DiagPlan, files):
    cs, cfg = p.space, p.config
    lines = [
        "LUTTY DIAGNOSTIC IMAGES",
        "=======================",
        "",
        f"Input colour space : {cs.name} - {cs.description}",
        f"Expected output    : {cfg.output_space}",
        f"Canvas             : {cfg.width}x{cfg.height}, lattice {cfg.lattice_size}^3",
        "",
        "WHAT TO DO",
        "1. Load each .exr below into the black box AS " + cs.name.upper() + ".",
        "   - Make sure the host app does NOT convert it on import (no input transform other",
        "     than telling it the file is " + cs.name + ").",
        "   - Keep the resolution: no crop, resize, letterbox or reformat.",
        "2. Render each through the black box with the SAME settings every time.",
        "3. Save each result in the outputs/ folder with the same base name, e.g.",
        "      outputs/01_lattice.png   (16-bit PNG)   or   outputs/01_lattice.exr / .tif",
        "   - Render 01_lattice and 02_lattice_repeat as two separate renders.",
        "   - No display/viewer transform on export, no burn-ins, no dithering if avoidable.",
        "4. Run the analysis on this folder:",
        f"      lutty-analyze \"{out}\"        (or: python -m lutty analyze \"{out}\")",
        "   It writes analysis/report.txt, report.json, ramps_plot.png and a provisional .cube.",
        "",
        "FILES",
    ]
    for f in files:
        lines.append(f"  {f['file']:<26} {f['purpose']}")
    lines += [
        "",
        "  manifest.json              Layout, colour space and values; needed by the analysis.",
        "  shuffle_permutation.npy    Pixel order of 03_lattice_shuffled.",
        "  preview/*.png              Viewing aids only (log/code-value view). Do NOT feed these",
        "                             to the black box.",
    ]
    (out / "INSTRUCTIONS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
