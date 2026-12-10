"""Bake the final LUT from the black box's renders (library API).

    from lutty.bake import BakeConfig, run
    res = run("diagnostics", cfg=BakeConfig(size=33))
    print(res.text())                 # accuracy, warnings, files, how to use them

What a bake does:

1. combines the lattice renders: 01, plus 02 (repeat) and 03 (un-shuffled) when they agree
   with 01 within render-to-render noise - averaging them halves the noise in the LUT;
2. builds the table: the lattice itself, resampled (tetrahedral) to another size if asked;
   or, for a 1D LUT, the neutral ramp of 06 (which also covers beyond the lattice range);
3. checks the result against the black box where the lattice did not sample it: the ramps
   of 06 (input values between lattice points) - in 10-bit code values;
4. writes .cube (needs shaper-encoded input, e.g. ACEScct) and/or .clf (contains the shaper,
   takes e.g. ACEScg directly), a report, and the LUT applied to 06 for visual checks.

All problems are raised as LuttyError.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import numpy as np

from . import __version__
from . import analysis as A
from .analyze import resolve_outputs, space_from_manifest
from .diag import Progress, load_manifest
from .errors import LuttyError, report
from .images import load_image, write_image
from .lut import Lut, write_clf, write_cube

LUT_TYPES = ("3d", "1d")
FORMATS = {"cube": ".cube", "clf": ".clf"}
FORMAT_HELP = {
    "cube": ".cube - Resolve, Nuke, Adobe, OCIO, most apps. Takes shaper-encoded input "
            "(ACEScct for scene-linear spaces).",
    "clf": ".clf - Academy/ASC Common LUT Format (OCIO 2, Nuke 13+ via OCIO, Flame...). "
           "Contains the shaper: takes the input space directly.",
}
SOURCES = ("auto", "01")
SIZE_3D = (2, 129)
SIZE_1D = (16, 65536)
DEFAULT_1D = 4096
WRONG_FILE_CODES = 32      # a 'repeat' render this different from 01 is not the same image

# names of the input spaces in OCIO configs (for the example config snippet)
OCIO_NAMES = {"acescg": "ACEScg", "aces2065-1": "ACES2065-1", "acescct": "ACEScct",
              "acescc": "ACEScc", "lin_rec709": "Linear Rec.709 (sRGB)",
              "lin_rec2020": "Linear Rec.2020", "lin_p3d65": "Linear P3-D65",
              "arri_logc3": "ARRI LogC3 (EI800)", "arri_logc4": "ARRI LogC4",
              "sony_slog3": "S-Log3 S-Gamut3", "srgb": "sRGB Encoded Rec.709 (sRGB)",
              "rec709": "Gamma 2.4 Encoded Rec.709"}


class BakeExists(LuttyError):
    """The output files exist already; ``paths`` lists them. Pass overwrite=True to replace."""

    def __init__(self, msg: str, paths: list[Path]):
        super().__init__(msg)
        self.paths = paths


@dataclass
class BakeConfig:
    lut_type: str = "3d"
    size: Optional[int] = None          # None: the lattice size (3D) / 4096 entries (1D)
    sources: str = "auto"               # auto: average 01/02/03 when they agree; 01: 01 only
    formats: tuple = ("cube", "clf")
    name: Optional[str] = None          # file name stem; None: <input>_to_<output>_<size>
    out_dir: Optional[str] = None       # None: <diagnostics>/bake
    check_image: bool = True            # write the LUT applied to 06_ramps

    def to_dict(self) -> dict:
        d = asdict(self)
        d["formats"] = list(self.formats)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "BakeConfig":
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        if "formats" in known:
            known["formats"] = tuple(known["formats"])
        return cls(**known)

    def validate(self):
        if self.lut_type not in LUT_TYPES:
            raise LuttyError(f"LUT type must be one of {', '.join(LUT_TYPES)}")
        if self.size is not None:
            lo, hi = SIZE_3D if self.lut_type == "3d" else SIZE_1D
            if not lo <= int(self.size) <= hi:
                raise LuttyError(f"{self.lut_type.upper()} LUT size must be {lo} .. {hi}")
        if self.sources not in SOURCES:
            raise LuttyError(f"sources must be one of {', '.join(SOURCES)}")
        bad = [f for f in self.formats if f not in FORMATS]
        if bad or not self.formats:
            raise LuttyError(f"formats must be one or more of {', '.join(FORMATS)}")
        if self.name is not None and not valid_name(self.name):
            raise LuttyError(f"{self.name!r} is not a usable file name (letters, digits, "
                             "'.', '-', '_' and spaces; no folders)")


def valid_name(name: str) -> bool:
    return bool(name.strip()) and re.fullmatch(r"[\w .\-]+", name) is not None \
        and name.strip(". ") == name.strip() and ".." not in name


def default_name(m: dict, lut_type: str, size: int) -> str:
    cs = space_from_manifest(m)
    src = cs.ocio["colorspace"] if cs.ocio else cs.name
    base = f"{src}_to_{m['output_space']}"
    base = re.sub(r"[^\w.\-]+", "_", base)
    return f"{base}_{size}" if lut_type == "3d" else f"{base}_1d{size}"


def output_paths(out: Path, name: str, cfg: BakeConfig) -> dict[str, Path]:
    p = {f: out / f"{name}{FORMATS[f]}" for f in cfg.formats}
    p["json"] = out / f"{name}_bake.json"
    p["txt"] = out / f"{name}_bake.txt"
    return p


def check_image_path(out: Path, name: str) -> Path:
    return out / "check" / f"{name}_06_ramps.exr"


# --------------------------------------------------------------------------- result

@dataclass
class BakeResult:
    diagnostics: Path
    manifest: dict
    config: BakeConfig                      # with size and name filled in
    lut: Lut
    sources: list[dict]                     # name, used, why
    accuracy: dict                          # see _accuracy()
    level: str                              # ok | warn | fail | unknown
    summary: str
    warnings: list[str]
    out_dir: Path
    written: list[Path] = field(default_factory=list)
    analysis_verdict: Optional[str] = None

    def to_dict(self) -> dict:
        cs = space_from_manifest(self.manifest)
        return {
            "tool": "lutty_bake", "lutty_version": __version__,
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "diagnostics": str(self.diagnostics.resolve()),
            "input_space": self.manifest["input_space"],
            "output_space": self.manifest["output_space"],
            "config": self.config.to_dict(),
            "lut": {"kind": self.lut.kind, "size": self.lut.size, "shaper": cs.shaper_name,
                    "domain": list(self.lut.domain)},
            "sources": self.sources, "accuracy": self.accuracy,
            "level": self.level, "summary": self.summary, "warnings": self.warnings,
            "analysis_verdict": self.analysis_verdict,
            "files": [str(p) for p in self.written],
        }

    def text(self) -> str:
        return render_text(self.to_dict(), self.manifest)


def render_text(d: dict, m: dict) -> str:
    """The human-readable bake report (from a result dict, so the GUI can show saved ones)."""
    import textwrap
    wrap = lambda s, ind: textwrap.fill(s, 96, initial_indent=ind,
                                        subsequent_indent=" " * len(ind))
    lut = d["lut"]
    kind = f"{lut['size']}^3 3D" if lut["kind"] == "3d" else f"1D, {lut['size']} entries"
    L = ["LUTTY BAKE", "==========",
         f"LUT     : {kind}, input range u = {lut['domain'][0]:.4g} .. {lut['domain'][1]:.4g} "
         f"({'ACEScct-encoded' if lut['shaper'] == 'acescct' else 'code values'})",
         f"Input   : {d['input_space']['name']} ({d['input_space']['kind']})",
         f"Output  : {d['output_space']}",
         "Lattice : " + ("; ".join(f"{s['name']} {'used' if s['used'] else 'not used'}"
                                   f" ({s['why']})" for s in d["sources"]) or "-"), ""]
    L.append(wrap(d["summary"], f"[{d['level'].upper():<7}] "))
    for k, label in (("ramps", "between lattice points (06 ramps, inside the LUT range)"),
                     ("beyond", "beyond the LUT range (where the LUT clamps)"),
                     ("nodes", "at the captured lattice points (after resampling)")):
        a = d["accuracy"].get(k)
        if a:
            L.append(f"          {label}: max {a['max_codes']:.2f}, p99 {a['p99_codes']:.2f}, "
                     f"rms {a['rms_codes']:.2f} codes" + (f"  - worst: {a['worst']}"
                                                          if a.get("worst") else ""))
    if d["warnings"]:
        L += ["", "WARNINGS"] + [wrap(w, "  - ") for w in d["warnings"]]
    if d.get("analysis_verdict"):
        L += ["", wrap(d["analysis_verdict"], "Analysis verdict: ")]
    if d["files"]:
        L += ["", "FILES"] + [f"  {f}" for f in d["files"]]
    L += ["", "HOW TO USE"] + usage(d, m)
    return "\n".join(L) + "\n"


def usage(d: dict, m: dict) -> list[str]:
    """Instructions for using the written files, per format."""
    ocio_in = d["input_space"].get("ocio")
    cs_name = ocio_in["colorspace"] if ocio_in else d["input_space"]["name"]
    out = d["output_space"]
    files = [Path(f) for f in d["files"]]
    cube = next((f for f in files if f.suffix == ".cube"), None)
    clf = next((f for f in files if f.suffix == ".clf"), None)
    acescct = d["lut"]["shaper"] == "acescct"
    L = []
    if clf:
        L += [f"  {clf.name}: takes {cs_name} directly" + (" (the ACEScct shaper is inside the "
              "file)" if acescct else "") + f", outputs {out}.",
              "    - OpenColorIO 2: a FileTransform with this file (see the config example below).",
              "    - Nuke: OCIOFileTransform, file = this .clf.",
              "    - Other apps: anything that reads CLF v3 / OCIO 2 file transforms."]
    if cube:
        if acescct:
            L += [f"  {cube.name}: expects ACEScct-encoded input - convert {cs_name} to "
                  "ACEScct (same primaries) before it, outputs " + out + ".",
                  "    - Nuke: OCIOColorSpace (in: " + (cs_name if ocio_in else
                                                    OCIO_NAMES.get(cs_name, cs_name)) +
                  ", out: ACEScct), then Vectorfield (tetrahedral) with this .cube.",
                  "    - Resolve: ACEScct timeline (or a Color Space Transform to ACEScct), then "
                  "apply this LUT.",
                  "    - OCIO: as below with the shaper as a ColorSpaceTransform to ACEScct."]
        else:
            L += [f"  {cube.name}: takes {cs_name} code values directly, outputs {out}.",
                  "    - Nuke: Vectorfield (tetrahedral); Resolve: apply as a LUT; OCIO: "
                  "FileTransform."]
    if clf or cube:
        src = cs_name if ocio_in else OCIO_NAMES.get(cs_name, f"<your config's name for {cs_name}>")
        f = clf or cube
        steps = [f"        - !<ColorSpaceTransform> {{src: ACES2065-1, dst: {src}}}"]
        if f is cube and acescct:
            steps = [f"        - !<ColorSpaceTransform> {{src: ACES2065-1, dst: ACEScct}}"]
        L += ["", "  OCIO 2 config example (adapt the names to your config; the file must be "
              "on the config's search_path):",
              "    - !<ColorSpace>", f"      name: {Path(f).stem}", "      family: Lutty",
              f"      description: black box {cs_name} -> {out}, baked by lutty",
              "      from_scene_reference: !<GroupTransform>", "        children:"] + \
             ["  " + s for s in steps] + \
             [f"          - !<FileTransform> {{src: {Path(f).name}, interpolation: "
              f"{'tetrahedral' if d['lut']['kind'] == '3d' else 'linear'}}}"]
    return L


# --------------------------------------------------------------------------- run

def run(diagnostics: Path | str, outputs: Path | str | None = None,
        files: Optional[dict] = None, cfg: Optional[BakeConfig] = None,
        overwrite: bool = False, write_files: bool = True,
        progress: Progress = None) -> BakeResult:
    cfg = BakeConfig(**asdict(cfg)) if cfg else BakeConfig()
    cfg.formats = tuple(cfg.formats)
    cfg.validate()
    diag = Path(diagnostics)
    m = load_manifest(diag)
    cs = space_from_manifest(m)
    n = m["lattice"]["size"]
    lo, hi = m["domain"]["lo"], m["domain"]["hi"]
    layout = A.layout_from_manifest(m)

    size = int(cfg.size) if cfg.size else (n if cfg.lut_type == "3d" else DEFAULT_1D)
    cfg.size = size
    cfg.name = cfg.name.strip() if cfg.name else default_name(m, cfg.lut_type, size)
    out = Path(cfg.out_dir) if cfg.out_dir else diag / "bake"
    targets = output_paths(out, cfg.name, cfg)
    if write_files and not overwrite:
        exist = [p for p in targets.values() if p.exists()]
        if exist:
            raise BakeExists(f"{cfg.name} was baked before in {out} "
                             f"({', '.join(p.name for p in exist)}): choose another name or "
                             "overwrite", exist)

    # ---- load
    paths = resolve_outputs(diag, outputs, files)
    need = "01_lattice" if cfg.lut_type == "3d" else "06_ramps"
    if need not in paths:
        where = Path(outputs) if outputs else diag / "outputs"
        raise LuttyError(f"a {cfg.lut_type.upper()} bake needs the {need} render "
                         f"(not found in {where})")
    wanted = ["01_lattice", "06_ramps"]
    if cfg.sources == "auto":
        wanted += ["02_lattice_repeat"] + (["03_lattice_shuffled"] if cfg.lut_type == "3d" else [])
    images = {}
    for i, name in enumerate(x for x in wanted if x in paths):
        report(progress, 0.5 * i / len(wanted), f"loading {name}")
        try:
            images[name] = load_image(paths[name])
        except IOError as e:
            raise LuttyError(str(e)) from None
    geo = A.test_geometry(images, m["canvas"], m.get("markers"))
    bad = set(geo.data.get("bad_images", []))
    if need in bad or "01_lattice" in bad:
        raise LuttyError("cannot bake: the renders do not line up with the diagnostic images - "
                         + "; ".join(geo.details))
    infos = {k: v[1] for k, v in images.items()}
    img = {k: v[0] for k, v in images.items() if k not in bad}
    tol = A.tolerance(*infos.values())
    warnings = [f"{k} ignored: it does not line up with the diagnostic image" for k in sorted(bad)]

    # ---- lattice sources
    report(progress, 0.55, "combining lattice renders")
    sources, det, sp = [], None, None
    l1 = A.extract_lattice(img["01_lattice"], layout) if "01_lattice" in img else None
    lattice = None
    if l1 is not None:
        sources.append({"name": "01_lattice", "used": True, "why": "the reference render"})
        used = [l1]
        if "02_lattice_repeat" in img:
            l2 = A.extract_lattice(img["02_lattice_repeat"], layout)
            det = A.test_determinism(l1, l2, tol)
            s = det.data["stats"]
            if A.codes(s["p99"]) > WRONG_FILE_CODES:
                sources.append({"name": "02_lattice_repeat", "used": False,
                                "why": f"differs from 01 by p99 {A.codes(s['p99']):.0f} codes - "
                                       "not a repeat of the same image?"})
            else:
                used.append(l2)
                sources.append({"name": "02_lattice_repeat", "used": True,
                                "why": "identical to 01" if det.data["class"] == "identical" else
                                       f"repeat, rms {A.codes(s['rms']):.2f} codes from 01"})
        if "03_lattice_shuffled" in img:
            perm = np.load(diag / m["shuffle"]["file"])
            l3 = A.extract_lattice(img["03_lattice_shuffled"], layout, perm)
            ref = det or A.TestResult("determinism", A.PASS, "", data={"class": "identical"})
            sp = A.test_spatial(l1, l3, tol, ref)
            s = sp.data["stats"]
            if sp.status == A.PASS:
                used.append(l3)
                sources.append({"name": "03_lattice_shuffled", "used": True,
                                "why": "un-shuffled; agrees with 01 within noise"})
            else:
                sources.append({"name": "03_lattice_shuffled", "used": False,
                                "why": f"differs from 01 (rms {A.codes(s['rms']):.2f} codes): "
                                       "spatial effects"})
                warnings.append("The box has spatial effects (sharpening, blur...): the lattice "
                                "pixels are affected by their neighbours, so the LUT carries "
                                "some of that. Check the result visually.")
        lattice = np.mean(used, axis=0).reshape(n, n, n, 3)
    if cfg.sources == "01" and l1 is not None:
        sources.append({"name": "02/03", "used": False, "why": "01 only was asked for"})
    noise = A.noise_level(det)

    # ---- table
    report(progress, 0.65, "building the LUT")
    title = f"{cs.name} to {m['output_space']} (lutty)"
    comments = [f"Baked by lutty {__version__} from black-box renders of its diagnostic images.",
                f"LUT input: {cs.name}" + (" encoded with the ACEScct curve (apply "
                                           f"{cs.name} -> ACEScct before this LUT)"
                                           if cs.shaper_name == "acescct" else " code values"),
                f"LUT output: {m['output_space']}"]
    img6 = img.get("06_ramps")
    accuracy = {}
    if cfg.lut_type == "3d":
        table = lattice if size == n else resample(lattice, size)
        lut = Lut("3d", table, (lo, hi), cs.shaper_name, title, comments)
        if size != n:
            back = lut.apply_u(_node_coords(n, lo, hi)).reshape(-1, 3)
            accuracy["nodes"] = _stats(np.abs(back - lattice.reshape(-1, 3)).max(axis=1))
        if size > n:
            warnings.append(f"Resampled up from the captured {n}^3 lattice: a {size}^3 file adds "
                            f"no information, its accuracy is that of {n}^3. Generate the "
                            f"diagnostics with a {size}^3 lattice for a real {size}^3 bake.")
    else:
        r = m["ramps"]
        rows = A._ramp_rows(img6, r, noise)
        neutral = next(b for b in r["bands"] if b["channel"] == "neutral")
        u = np.linspace(r["u_start"], r["u_end"], r["samples"])
        grid = np.linspace(r["u_start"], r["u_end"], size)
        curve = rows[neutral["index"]]
        table = np.stack([np.interp(grid, u, curve[:, c]) for c in range(3)], -1)
        lut = Lut("1d", table, (float(r["u_start"]), float(r["u_end"])), cs.shaper_name,
                  title, comments)
        sep = A.test_separability(img6, m, noise)
        if not sep.data.get("separable"):
            ct = max(sep.data["crosstalk"].values())
            warnings.append("The channels interact (cross-talk up to "
                            f"{A.codes(ct):.0f} codes): a 1D LUT cannot reproduce this box. "
                            "Bake a 3D LUT instead.")
        sources = [{"name": "06_ramps", "used": True, "why": "neutral ramp (R = G = B)"}]
        if r["samples"] < size:
            warnings.append(f"The ramps have {r['samples']} samples; the {size}-entry 1D LUT "
                            "is interpolated between them.")

    # ---- accuracy
    report(progress, 0.75, "checking against the ramps")
    if img6 is not None:
        accuracy.update(_ramp_accuracy(lut, img6, m, noise))
    level, summary = _grade(accuracy, lut)
    fmt = A.test_output_format(infos)
    if fmt.status == A.WARN:
        warnings.append(fmt.summary)
    verdict = _analysis_verdict(diag)

    res = BakeResult(diag, m, cfg, lut, sources, accuracy, level, summary, warnings, out,
                     analysis_verdict=verdict)
    if write_files:
        report(progress, 0.85, "writing files")
        _write(res, targets, cs)
    report(progress, 1.0, "done")
    return res


def resample(lattice: np.ndarray, size: int) -> np.ndarray:
    """Tetrahedral resampling of an (N,N,N,3) [b,g,r] table to size^3 over the same domain."""
    n = lattice.shape[0]
    t = np.linspace(0, n - 1, size)
    b, g, r = np.meshgrid(t, t, t, indexing="ij")
    p = np.stack([r, g, b], -1).reshape(-1, 3)
    return A.tetrahedral(lattice, p).reshape(size, size, size, 3)


def _node_coords(n: int, lo: float, hi: float) -> np.ndarray:
    """Shaper coordinates (r,g,b) of an n^3 lattice, in lattice index order."""
    t = np.linspace(lo, hi, n)
    b, g, r = np.meshgrid(t, t, t, indexing="ij")
    return np.stack([r, g, b], -1).reshape(-1, 3)


def _stats(e: np.ndarray, worst: str = "") -> dict:
    d = {"max_codes": A.codes(e.max()), "p99_codes": A.codes(np.percentile(e, 99)),
         "rms_codes": A.codes(np.sqrt(np.mean(e ** 2))), "samples": int(e.size)}
    if worst:
        d["worst"] = worst
    return d


def _ramp_accuracy(lut: Lut, img6: np.ndarray, m: dict, noise: float) -> dict:
    """Errors of the LUT against the ramps: inside its input range, and beyond it."""
    r = m["ramps"]
    u = np.linspace(r["u_start"], r["u_end"], r["samples"])
    rows = A._ramp_rows(img6, r, noise)
    dlo, dhi = lut.domain
    inside = (u >= dlo - 1e-9) & (u <= dhi + 1e-9)
    e_in, e_out, worst_in, worst_out = [], [], (0.0, ""), (0.0, "")
    from .inspect import band_label
    for b in r["bands"]:
        coords = np.empty((len(u), 3))
        if b["channel"] == "neutral":
            coords[:] = u[:, None]
        else:
            coords[:] = b["others_fixed_u"]
            coords[:, "RGB".index(b["channel"])] = u
        e = np.abs(lut.apply_u(coords) - rows[b["index"]]).max(axis=1)
        for mask, acc, w in ((inside, e_in, 0), (~inside, e_out, 1)):
            if mask.any():
                acc.append(e[mask])
                k = int(np.argmax(np.where(mask, e, -1)))
                if e[k] > (worst_in, worst_out)[w][0]:
                    desc = (e[k], f"{band_label(b)} at u={u[k]:.4f}")
                    if w == 0:
                        worst_in = desc
                    else:
                        worst_out = desc
    out = {}
    if e_in:
        out["ramps"] = _stats(np.concatenate(e_in), worst_in[1])
    if e_out:
        out["beyond"] = _stats(np.concatenate(e_out), worst_out[1])
    return out


def _grade(acc: dict, lut: Lut) -> tuple[str, str]:
    a = acc.get("ramps")
    if a is None:
        return "unknown", ("Not checked between lattice points: render 06_ramps to measure how "
                           "well the LUT matches the box.")
    mx, p99 = a["max_codes"], a["p99_codes"]
    what = f"The {lut.describe()} LUT matches the box between lattice points"
    if p99 <= 1 and mx <= 4:
        return "ok", f"{what} within max {mx:.1f}, p99 {p99:.2f} codes - visually exact."
    if p99 <= 4:
        return "warn", (f"{what} with max {mx:.1f}, p99 {p99:.1f} codes: small errors, mostly "
                        f"at hard edges - check {a.get('worst', 'those colours')} visually.")
    return "fail", (f"The {lut.describe()} LUT misses the box by up to {mx:.0f} codes (p99 "
                    f"{p99:.1f}) between lattice points, worst at {a.get('worst', '?')}. The "
                    "box changes too sharply between lattice points there - typically saturated "
                    "colours clipping at the display gamut edge. A bigger lattice reduces this "
                    "(see the size estimate in Analyse); check those colours visually.")


def _analysis_verdict(diag: Path) -> Optional[str]:
    try:
        return json.loads((diag / "analysis" / "report.json").read_text("utf-8"))["verdict"]
    except (OSError, ValueError, KeyError):
        return None


def _write(res: BakeResult, targets: dict, cs):
    m, cfg = res.manifest, res.config
    try:
        res.out_dir.mkdir(parents=True, exist_ok=True)
        if "cube" in targets:
            write_cube(targets["cube"], res.lut)
            res.written.append(targets["cube"])
        if "clf" in targets:
            write_clf(targets["clf"], res.lut, cfg.name,
                      res.lut.comments[:1] + [f"Accuracy: {res.summary}"],
                      f"{cs.name} ({cs.description})", m["output_space"])
            res.written.append(targets["clf"])
        src = res.diagnostics / "06_ramps.exr"
        if cfg.check_image and src.is_file():
            dst = check_image_path(res.out_dir, cfg.name)
            dst.parent.mkdir(exist_ok=True)
            write_image(dst, res.lut.apply(load_image(src)[0]), "float")
            res.written.append(dst)
        res.written += [targets["json"], targets["txt"]]
        d = res.to_dict()
        targets["json"].write_text(json.dumps(d, indent=2), encoding="utf-8")
        targets["txt"].write_text(render_text(d, m), encoding="utf-8")
    except OSError as e:
        raise LuttyError(f"cannot write the bake to {res.out_dir}: {e}") from None


# --------------------------------------------------------------------------- checks

def apply_to_image(lut: Lut, image: Path | str, out: Path | str | None = None,
                   reference: Path | str | None = None, progress: Progress = None) -> dict:
    """Apply ``lut`` to an image (in the LUT's input space); optionally compare with the black
    box's own render of the same image. Returns {"output": path, "diff": stats or None}."""
    report(progress, 0.1, "loading image")
    try:
        src, _ = load_image(image)
    except IOError as e:
        raise LuttyError(str(e)) from None
    report(progress, 0.3, "applying the LUT")
    res = lut.apply(src)
    result = {"output": None, "diff": None, "width": src.shape[1], "height": src.shape[0]}
    if out is not None:
        report(progress, 0.7, "writing")
        try:
            Path(out).parent.mkdir(parents=True, exist_ok=True)
            write_image(out, res, "float")
        except (IOError, OSError) as e:
            raise LuttyError(f"cannot write {out}: {e}") from None
        result["output"] = str(out)
    if reference is not None:
        report(progress, 0.85, "comparing with the render")
        try:
            ref, _ = load_image(reference)
        except IOError as e:
            raise LuttyError(str(e)) from None
        if ref.shape != res.shape:
            raise LuttyError(f"the render is {ref.shape[1]}x{ref.shape[0]}, the image "
                             f"{res.shape[1]}x{res.shape[0]}: they must be the same size")
        e = np.abs(res.astype(np.float64) - ref).max(axis=2)
        result["diff"] = _stats(e.ravel()) | {
            "over_1_code": float(np.mean(e > 1 / A.CODES)),
            "over_4_codes": float(np.mean(e > 4 / A.CODES))}
    report(progress, 1.0, "done")
    return result


def load_result(path: Path | str) -> Optional[dict]:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def latest_result(out_dir: Path) -> Optional[Path]:
    """The most recent *_bake.json in a folder."""
    if not out_dir.is_dir():
        return None
    found = sorted(out_dir.glob("*_bake.json"), key=lambda p: p.stat().st_mtime)
    return found[-1] if found else None


def equivalent_command(diagnostics, outputs=None, files: Optional[dict] = None,
                       cfg: Optional[BakeConfig] = None) -> str:
    from . import shell
    from .diag import NAMES
    cfg = cfg or BakeConfig()
    a = ["lutty-bake", str(diagnostics)]
    if outputs is not None and Path(outputs) != Path(diagnostics) / "outputs":
        a += ["--outputs", str(outputs)]
    for name in NAMES:
        if files and files.get(name):
            a += ["--file", f"{name}={files[name]}"]
    if cfg.lut_type != "3d":
        a += ["--type", cfg.lut_type]
    if cfg.size:
        a += ["--size", str(cfg.size)]
    if cfg.sources != "auto":
        a += ["--sources", cfg.sources]
    if tuple(cfg.formats) != ("cube", "clf"):
        a += ["--format", ",".join(cfg.formats)]
    if cfg.name:
        a += ["--name", cfg.name]
    if cfg.out_dir and Path(cfg.out_dir) != Path(diagnostics) / "bake":
        a += ["--out", str(cfg.out_dir)]
    if not cfg.check_image:
        a += ["--no-check-image"]
    return shell.join(a)
