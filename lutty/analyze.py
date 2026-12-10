"""Analysis of black-box outputs (library API).

    from lutty.analyze import run
    rep = run("diagnostics")                       # outputs/ found by name
    rep = run("diagnostics", files={"01_lattice": "renders/v003.png", ...})   # explicit slots
    print(rep.verdict, rep.recommendations)
    rep.text()                                     # same report the CLI prints

All problems are raised as LuttyError.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import numpy as np

from . import __version__
from . import analysis as A
from . import colorspaces as csp
from .cube import write_cube_3d
from .diag import NAMES, Progress, load_manifest
from .errors import LuttyError, report
from .identify import check_slot
from .images import find_output, load_image


def space_from_manifest(m: dict) -> csp.ColorSpace:
    s = m["input_space"]
    if s["name"] == "custom":
        return csp.custom(s["kind"], s.get("primaries", "unknown"), s.get("description", ""))
    if s["name"].startswith("ocio:"):
        return csp.recorded(s["name"], s["kind"], s.get("primaries", "unknown"),
                            s.get("description", ""), s.get("ocio"))
    return csp.lookup(s["name"])


@dataclass
class AnalysisReport:
    diagnostics: Path
    manifest: dict
    verdict: str
    recommendations: list[str]
    tests: list[A.TestResult]
    infos: dict                       # per image: file info (path, bits, ...)
    missing: list[str]
    tolerance: float
    written: list[str] = field(default_factory=list)
    report_dir: Optional[Path] = None
    lattice: Optional[np.ndarray] = None          # (N,N,N,3) output of 01, [b,g,r]
    ramp_rows: Optional[dict] = None              # band index -> (samples, 3)
    images: Optional[dict] = None                 # name -> HxWx3 (only with keep_images)
    noise: float = 0.0                            # per-pixel noise sigma of the box

    def test(self, name: str) -> Optional[A.TestResult]:
        return next((t for t in self.tests if t.name == name), None)

    @property
    def status(self) -> str:
        """Overall traffic light: PASS, WARN or FAIL."""
        sts = {t.status for t in self.tests}
        return A.FAIL if A.FAIL in sts else A.WARN if A.WARN in sts else A.PASS

    def to_dict(self) -> dict:
        return {
            "tool": "lutty_analyze", "lutty_version": __version__,
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "diagnostics": str(self.diagnostics.resolve()),
            "input_space": self.manifest["input_space"],
            "output_space": self.manifest["output_space"],
            "files": self.infos, "missing": self.missing, "tolerance": self.tolerance,
            "verdict": self.verdict, "recommendations": self.recommendations,
            "tests": [t.to_dict() for t in self.tests],
            "noise_sigma": self.noise,
            "lattice_01_clipping": (A.clipping_stats(self.lattice.reshape(-1, 3))
                                    if self.lattice is not None else None),
        }

    def text(self) -> str:
        import textwrap
        wrap = lambda s, ind: textwrap.fill(s, 96, initial_indent=ind,
                                            subsequent_indent=" " * len(ind))
        sp = self.manifest["input_space"]
        L = ["LUTTY ANALYSIS", "==============",
             f"Input  : {sp['name']} ({sp['kind']})",
             f"Output : {self.manifest['output_space']}",
             f"Files  : {len(self.infos)} of {len(NAMES)} rendered"
             + (f" (missing: {', '.join(self.missing)})" if self.missing else ""),
             f"Units  : differences in 10-bit code values (1 code = 1/1023); "
             f"'same' tolerance {A.codes(self.tolerance):.3g} codes", ""]
        for r in self.tests:
            L.append(wrap(r.summary, f"[{r.status:<4}] {r.name:<13} "))
            for d in r.details:
                L.append(wrap(d, " " * 21 + "- "))
        L += ["", wrap(self.verdict, "VERDICT: "), "", "RECOMMENDED BAKE SETTINGS"]
        L += [wrap(r, "  - ") for r in self.recommendations]
        if self.report_dir is not None:
            L += ["", f"Written to {self.report_dir.resolve()}:"]
            L += [f"  {w}" for w in self.written]
        return "\n".join(L) + "\n"


def resolve_outputs(diagnostics: Path, outputs: Optional[Path] = None,
                    files: Optional[dict] = None) -> dict[str, Path]:
    """Map diagnostic name -> output file. Explicit ``files`` win over the folder search."""
    outdir = Path(outputs) if outputs else Path(diagnostics) / "outputs"
    found = {}
    for name in NAMES:
        if files and files.get(name):
            found[name] = Path(files[name])
            continue
        if outdir.is_dir():
            try:
                p = find_output(outdir, name)
            except IOError as e:
                raise LuttyError(str(e)) from None
            if p is not None:
                found[name] = p
    return found


def run(diagnostics: Path | str, outputs: Path | str | None = None,
        files: Optional[dict] = None, report_dir: Path | str | None = None,
        write_files: bool = True, write_cube: bool = True, keep_images: bool = False,
        progress: Progress = None) -> AnalysisReport:
    diag = Path(diagnostics)
    m = load_manifest(diag)
    cs = space_from_manifest(m)
    try:
        perm = np.load(diag / m["shuffle"]["file"])
    except OSError as e:
        raise LuttyError(f"cannot read the shuffle permutation: {e}") from None
    layout = A.layout_from_manifest(m)
    n = m["lattice"]["size"]

    # ---- load
    paths = resolve_outputs(diag, outputs, files)
    images, missing = {}, []
    for i, name in enumerate(NAMES):
        report(progress, 0.6 * i / len(NAMES), f"loading {name}")
        if name not in paths:
            missing.append(name)
            continue
        try:
            images[name] = load_image(paths[name])
        except IOError as e:
            raise LuttyError(str(e)) from None
    if "01_lattice" not in images:
        where = Path(outputs) if outputs else diag / "outputs"
        raise LuttyError(f"no output for 01_lattice in {where} "
                         f"(expected e.g. 01_lattice.exr / .tif / .png)")
    infos = {k: v[1] for k, v in images.items()}

    report(progress, 0.65, "checking files")
    results: list[A.TestResult] = [A.test_output_format(infos)]
    geo = A.test_geometry(images, m["canvas"], m.get("markers"))
    results.append(geo)
    results.append(_test_files(images, m, geo))

    bad = set(geo.data.get("bad_images", []))
    img = {k: v[0] for k, v in images.items() if k not in bad}
    tol = A.tolerance(*infos.values())

    lattice_ok = "01_lattice" in img
    l1 = A.extract_lattice(img["01_lattice"], layout) if lattice_ok else None
    lut = l1.reshape(n, n, n, 3) if lattice_ok else None

    def skip(name, why):
        results.append(A.TestResult(name, A.SKIP, why))

    report(progress, 0.7, "comparing renders")
    if lattice_ok and "02_lattice_repeat" in img:
        det = A.test_determinism(l1, A.extract_lattice(img["02_lattice_repeat"], layout), tol)
    else:
        det = A.TestResult("determinism", A.SKIP, "02_lattice_repeat not available.")
    results.append(det)

    if lattice_ok and "03_lattice_shuffled" in img:
        results.append(A.test_spatial(
            l1, A.extract_lattice(img["03_lattice_shuffled"], layout, perm), tol, det))
    else:
        skip("spatial", "03_lattice_shuffled not available - per-pixel behaviour is ASSUMED.")

    l4 = A.extract_lattice(img["04_surround_bright"], layout) if "04_surround_bright" in img else None
    l5 = A.extract_lattice(img["05_surround_dark"], layout) if "05_surround_dark" in img else None
    if lattice_ok and (l4 is not None or l5 is not None):
        results.append(A.test_content(l1, l4, l5, tol, det))
    else:
        skip("content", "04/05 surround images not available - frame independence is ASSUMED.")

    report(progress, 0.8, "analysing ramps")
    ramps = img.get("06_ramps")
    noise = A.noise_level(det)
    ramp_rows = None
    if ramps is not None:
        ramp_rows = A._ramp_rows(ramps, m["ramps"], noise)
        results.append(A.test_range(ramps, m, cs.shaper_decode, noise))
        results.append(A.test_separability(ramps, m, noise))
        if lattice_ok:
            results.append(A.test_lut_accuracy(lut, ramps, m, noise))
    else:
        for t in ("range", "separability", "lut_accuracy"):
            skip(t, "06_ramps not available.")

    by = {r.name: r for r in results}
    verdict, recs = recommend(by, m, cs)
    rep = AnalysisReport(diag, m, verdict, recs, results, infos, missing, tol,
                         lattice=lut, ramp_rows=ramp_rows, noise=float(noise),
                         images={k: v[0] for k, v in images.items()} if keep_images else None)

    if write_files:
        report(progress, 0.9, "writing report")
        _write(rep, Path(report_dir) if report_dir else diag / "analysis", cs, write_cube,
               geo.status != A.FAIL)
    report(progress, 1.0, "done")
    return rep


def _test_files(images: dict, m: dict, geo: A.TestResult) -> A.TestResult:
    """Is every output in the right slot (not swapped / mislabelled)?"""
    details, wrong = [], []
    bad = set(geo.data.get("bad_images", []))
    for name, (img, _info) in images.items():
        if name in bad:
            continue
        ok, msg = check_slot(img, m, name)
        if not ok:
            wrong.append(name)
            details.append(f"{name}: {msg}")
    if wrong:
        return A.TestResult("files", A.FAIL,
                            "Some outputs do not look like the diagnostic image they are named "
                            "after - files swapped or mislabelled?", details, {"wrong": wrong})
    return A.TestResult("files", A.PASS, "Every output matches the diagnostic image it is named "
                        "after.")


def _write(rep: AnalysisReport, repdir: Path, cs, write_cube: bool, geometry_ok: bool):
    m = rep.manifest
    n = m["lattice"]["size"]
    try:
        repdir.mkdir(parents=True, exist_ok=True)
        written = []
        if rep.lattice is not None:
            np.save(repdir / "lattice_01.npy", rep.lattice)
            written.append("lattice_01.npy")
            if write_cube and geometry_ok:
                cube_name = f"provisional_{cs.name}_to_{m['output_space']}_{n}.cube"
                input_desc = (f"{cs.name} encoded with the ACEScct curve (apply ACEScg->ACEScct, "
                              f"or lin->ACEScct, before this LUT)" if cs.shaper_name == "acescct"
                              else f"{cs.name} code values")
                write_cube_3d(repdir / cube_name, rep.lattice,
                              f"lutty provisional {cs.name} to {m['output_space']}",
                              [f"Generated by lutty {__version__} from 01_lattice - PROVISIONAL, "
                               "not validated as a final bake.",
                               f"LUT input: {input_desc}", f"LUT output: {m['output_space']}",
                               f"Verdict at analysis: {rep.verdict}"],
                              (m["domain"]["lo"], m["domain"]["hi"]))
                written.append(cube_name)
        if rep.ramp_rows is not None:
            from .plot import ramps_plot
            ramps_plot(repdir / "ramps_plot.png", m, rep.ramp_rows)
            written.append("ramps_plot.png")
        rep.report_dir = repdir
        rep.written = written + ["report.txt", "report.json"]
        (repdir / "report.json").write_text(json.dumps(rep.to_dict(), indent=2), encoding="utf-8")
        (repdir / "report.txt").write_text(rep.text(), encoding="utf-8")
    except OSError as e:
        raise LuttyError(f"cannot write the report to {repdir}: {e}") from None


# --------------------------------------------------------------------------- verdict

def recommend(by: dict, m: dict, cs) -> tuple[str, list[str]]:
    st = lambda k: by[k].status if k in by else A.SKIP
    recs = []
    if st("geometry") == A.FAIL:
        return ("CANNOT ANALYSE - the outputs do not line up with the inputs",
                ["Re-render without crop, resize, reformat, letterbox or flip, at "
                 f"{m['canvas']['width']}x{m['canvas']['height']}.",
                 "Check the host app's project/timeline resolution and output scaling."])
    if st("files") == A.FAIL:
        return ("CHECK FILES - some outputs look like they are in the wrong slot",
                ["Check the file names / slot assignment; " + "; ".join(by["files"].details)])

    if st("content") == A.FAIL:
        verdict = "NOT FULLY LUT-REPRESENTABLE - output depends on frame content"
    elif st("spatial") == A.FAIL or st("determinism") == A.WARN:
        verdict = "LUT-REPRESENTABLE (colour part only) - bake in patch mode"
    elif A.SKIP in (st("spatial"), st("content")):
        verdict = "PROBABLY LUT-REPRESENTABLE - some tests were not run"
    else:
        verdict = "LUT-REPRESENTABLE - the box behaves like a pure per-pixel colour transform"

    if st("spatial") == A.FAIL or st("determinism") == A.WARN:
        recs.append("Probe mode: PATCH (flat blocks per lattice point, centre-averaged).")
    else:
        recs.append("Probe mode: PIXEL (one pixel per lattice point) is fine.")
    if st("content") == A.FAIL:
        recs.append("Disable auto-exposure / adaptation in the box before baking, if possible.")

    sep = by.get("separability")
    if sep and sep.data.get("separable"):
        recs.append("LUT type: 1D (per-channel curves, e.g. 4096 entries) over the "
                    f"{cs.shaper_name} shaper.")
    else:
        size = by["lut_accuracy"].data.get("recommended_size", 65) if "lut_accuracy" in by else 65
        shaper = "ACEScct shaper (1D) + " if cs.shaper_name == "acescct" else ""
        recs.append(f"LUT type: {shaper}3D LUT, size {size}^3 (tetrahedral interpolation).")
        acc = by.get("lut_accuracy")
        est = acc.data.get("size_estimate") if acc else None
        if est:
            e65 = est["estimates"][65]
            if e65["max"] > 4 * A.NOTABLE:
                where = acc.data.get("hard_regions", {})
                top = max(where, key=where.get) if where else "a few regions"
                recs.append(f"Expect residual error even at 65^3 (est. max ~{A.codes(e65['max']):.0f}, "
                            f"p99 ~{A.codes(e65['p99']):.1f} codes), mostly in {top}: the box has "
                            "hard edges (clipping) there. A bigger LUT helps only slowly; check "
                            "those colours visually after the bake.")

    rng = by.get("range")
    if rng and "suggested_domain_hi" in rng.data:
        recs.append(f"Range: extend the lattice top to u={rng.data['suggested_domain_hi']:.3f} "
                    f"(--domain {m['domain']['lo']} {rng.data['suggested_domain_hi']:.3f}).")
    else:
        recs.append(f"Range: keep the lattice domain {m['domain']['lo']} .. {m['domain']['hi']}.")
    fmt = by.get("output_format")
    if fmt and fmt.status == A.WARN:
        recs.append("Output format: render the bake as 16-bit PNG/TIFF or EXR.")
    return verdict, recs


def equivalent_command(diagnostics: Path | str, outputs: Path | str | None = None,
                       files: Optional[dict] = None) -> str:
    """The lutty-analyze command line for these inputs."""
    from . import shell
    a = ["lutty-analyze", str(diagnostics)]
    if outputs is not None and Path(outputs) != Path(diagnostics) / "outputs":
        a += ["--outputs", str(outputs)]
    for name in NAMES:
        if files and files.get(name):
            a += ["--file", f"{name}={files[name]}"]
    return shell.join(a)
