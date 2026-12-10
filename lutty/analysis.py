"""Analysis of black-box outputs for the lutty diagnostic images.

All differences are measured in the black box's OUTPUT values and reported in 10-bit
code values ("codes", 1 code = 1/1023), which is an intuitive scale for display output.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .layout import MARKER_PATTERNS, MARKER_SIZE, TileLayout

CODES = 1023.0                # report differences in 10-bit code values
NEGLIGIBLE = 0.5 / CODES      # below this a difference is visually irrelevant
NOTABLE = 1.0 / CODES         # threshold for "this behaviour exists" in ramp tests

PASS, INFO, WARN, FAIL, SKIP = "PASS", "INFO", "WARN", "FAIL", "SKIP"


def codes(x) -> float:
    return float(x) * CODES


@dataclass
class TestResult:
    name: str
    status: str
    summary: str
    details: list[str] = field(default_factory=list)
    data: dict = field(default_factory=dict)

    def to_dict(self):
        return {"name": self.name, "status": self.status, "summary": self.summary,
                "details": self.details, "data": self.data}


# --------------------------------------------------------------------------- basics

def tolerance(*infos) -> float:
    """Largest 'same value' tolerance among the files being compared."""
    tol = 1e-6
    for info in infos:
        if info["kind"] == "integer":
            tol = max(tol, 1.01 * info["quant_step"])
        elif info["kind"] == "half":
            tol = max(tol, 2.0 ** -10)       # ~1 half ULP at 1.0
    return tol


def diff_stats(a: np.ndarray, b: np.ndarray) -> dict:
    d = np.abs(a.astype(np.float64) - b.astype(np.float64)).max(axis=-1)
    return {
        "max": float(d.max()), "p99": float(np.percentile(d, 99)),
        "rms": float(np.sqrt(np.mean(d ** 2))), "mean": float(d.mean()),
        "frac_changed": float(np.mean(d > 0)),
    }


def classify(stats: dict, tol: float) -> str:
    if stats["max"] <= tol:
        return "identical"
    if stats["max"] <= max(tol, NEGLIGIBLE):
        return "negligible"
    return "significant"


def fmt_stats(s: dict) -> str:
    return (f"max {codes(s['max']):.3g}, p99 {codes(s['p99']):.3g}, "
            f"rms {codes(s['rms']):.3g} codes")


def layout_from_manifest(m: dict) -> TileLayout:
    lay = m["lattice"]["layout"]
    return TileLayout(lay["n"], lay["cols"], lay["rows"], lay["x0"], lay["y0"])


def extract_lattice(img: np.ndarray, layout: TileLayout, perm: np.ndarray | None = None):
    """(N^3, 3) outputs in lattice index order (un-shuffling if perm is given)."""
    xs, ys = layout.positions()
    vals = img[ys, xs].astype(np.float64)
    if perm is None:
        return vals
    out = np.empty_like(vals)
    out[perm] = vals            # slot k holds lattice index perm[k]
    return out


# --------------------------------------------------------------------------- interpolation

def tetrahedral(lut: np.ndarray, p: np.ndarray) -> np.ndarray:
    """Tetrahedral interpolation. lut: (N,N,N,3) indexed [b,g,r]; p: (M,3) r,g,b in index units."""
    n = lut.shape[0]
    p = np.clip(p, 0, n - 1)
    i0 = np.minimum(np.floor(p).astype(int), n - 2)
    f = p - i0
    r0, g0, b0 = i0[:, 0], i0[:, 1], i0[:, 2]
    fr, fg, fb = f[:, 0:1], f[:, 1:2], f[:, 2:3]

    def c(dr, dg, db):
        return lut[b0 + db, g0 + dg, r0 + dr]

    c000, c111 = c(0, 0, 0), c(1, 1, 1)
    c100, c010, c001 = c(1, 0, 0), c(0, 1, 0), c(0, 0, 1)
    c110, c101, c011 = c(1, 1, 0), c(1, 0, 1), c(0, 1, 1)
    cases = [
        c000 + fr * (c100 - c000) + fg * (c110 - c100) + fb * (c111 - c110),  # r>=g>=b
        c000 + fr * (c100 - c000) + fb * (c101 - c100) + fg * (c111 - c101),  # r>=b>=g
        c000 + fb * (c001 - c000) + fr * (c101 - c001) + fg * (c111 - c101),  # b>=r>=g
        c000 + fg * (c010 - c000) + fr * (c110 - c010) + fb * (c111 - c110),  # g>=r>=b
        c000 + fg * (c010 - c000) + fb * (c011 - c010) + fr * (c111 - c011),  # g>=b>=r
        c000 + fb * (c001 - c000) + fg * (c011 - c001) + fr * (c111 - c011),  # b>=g>=r
    ]
    conds = [(fr >= fg) & (fg >= fb), (fr >= fb) & (fb >= fg), (fb >= fr) & (fr >= fg),
             (fg >= fr) & (fr >= fb), (fg >= fb) & (fb >= fr), (fb >= fg) & (fg >= fr)]
    return np.select(conds, cases)


# --------------------------------------------------------------------------- tests

def _check_marker(img, x, y, pat) -> str | None:
    """None if the marker is where and how it should be, else a short problem description."""
    q = MARKER_SIZE // 2
    pat = np.array(pat)
    lum = np.empty((2, 2))
    for qy in range(2):
        for qx in range(2):
            lum[qy, qx] = img[y + qy * q + 4:y + (qy + 1) * q - 4,
                              x + qx * q + 4:x + (qx + 1) * q - 4].mean()
    hy, hx = np.argwhere(pat == 1)[0]
    if not (lum[hy, hx] - lum[pat == 0].max() > 0.05):
        return "pattern missing or flipped"
    # Exact edges: the strongest step between the bright quadrant and its horizontal /
    # vertical neighbours must sit exactly on the quadrant boundary.
    row = img[y + hy * q + q // 2, x + q - 4:x + q + 4].mean(axis=-1)
    col = img[y + q - 4:y + q + 4, x + hx * q + q // 2].mean(axis=-1)
    if int(np.argmax(np.abs(np.diff(row)))) != 3 or int(np.argmax(np.abs(np.diff(col)))) != 3:
        return "shifted by a few pixels"
    return None


def test_geometry(images: dict, canvas: dict, markers: dict | None = None) -> TestResult:
    from .layout import marker_boxes
    w, h = canvas["width"], canvas["height"]
    details, bad = [], []
    if markers:
        boxes = {k: (v["x"], v["y"]) for k, v in markers.items()}
        patterns = {k: v["pattern"] for k, v in markers.items()}
    else:
        boxes, patterns = marker_boxes(w, h), MARKER_PATTERNS
    for name, (img, _info) in images.items():
        if img.shape[1] != w or img.shape[0] != h:
            bad.append(name)
            details.append(f"{name}: size {img.shape[1]}x{img.shape[0]}, expected {w}x{h}")
            continue
        problems = [f"{corner} {p}" for corner, (x, y) in boxes.items()
                    if (p := _check_marker(img, x, y, patterns[corner]))]
        if problems:
            bad.append(name)
            details.append(f"{name}: corner marker problem: {'; '.join(problems)}")
    if len({str(p) for p in patterns.values()}) > 1:
        details.append("These diagnostics use the older marker style, which cannot detect "
                       "flips; regenerate them to check for flips too.")
    if bad:
        return TestResult("geometry", FAIL,
                          "Output is cropped, resized, shifted or flipped - lattice pixels cannot "
                          "be located, so later results are unreliable.", details,
                          {"bad_images": bad})
    return TestResult("geometry", PASS,
                      f"All outputs are {w}x{h}, pixel-aligned, with all corner markers in place.",
                      details)


def test_determinism(l1, l2, tol) -> TestResult:
    s = diff_stats(l1, l2)
    cls = classify(s, tol)
    data = {"stats": s, "class": cls}
    if cls == "identical":
        return TestResult("determinism", PASS, "Two renders of the same image are identical.", data=data)
    if cls == "negligible":
        return TestResult("determinism", PASS,
                          f"Two renders differ only negligibly ({fmt_stats(s)}).", data=data)
    noise = s["rms"] / np.sqrt(2)
    return TestResult("determinism", WARN,
                      f"Two renders of the same image differ ({fmt_stats(s)}): the box adds noise, "
                      f"grain or dither (per-render noise ~{codes(noise):.2g} codes rms).",
                      ["A LUT can only capture the average response. Bake with patch mode "
                       "(averaged blocks) and/or average several renders."], data)


def test_spatial(l1, l3, tol, det: TestResult) -> TestResult:
    s = diff_stats(l1, l3)
    cls = classify(s, tol)
    data = {"stats": s, "class": cls}
    noisy = det.data.get("class") == "significant"
    if noisy:
        rep = det.data["stats"]
        spatial = s["rms"] > 1.5 * rep["rms"] + 1e-6
        data["repeat_rms"] = rep["rms"]
        if not spatial:
            return TestResult("spatial", PASS,
                              f"Shuffled lattice differs ({fmt_stats(s)}), but no more than the "
                              f"render-to-render noise - no sign of spatial operations.", data=data)
    elif cls != "significant":
        return TestResult("spatial", PASS,
                          "Shuffling pixels does not change their output: the box works per pixel, "
                          "so a LUT can represent it." if cls == "identical" else
                          f"Shuffling pixels changes output only negligibly ({fmt_stats(s)}).",
                          data=data)
    return TestResult("spatial", FAIL,
                      f"Shuffling pixels changes their output ({fmt_stats(s)}): the box has spatial "
                      "operations (sharpening, blur, halation, local contrast, ...).",
                      ["A LUT cannot reproduce these. Bake in patch mode (each lattice point a flat "
                       "block, centre sampled) to capture the per-pixel colour transform only."], data)


def test_content(l1, l4, l5, tol, det: TestResult | None = None) -> TestResult:
    details, worst, data = [], "identical", {}
    noisy = det is not None and det.data.get("class") == "significant"
    for label, other in (("bright", l4), ("dark", l5)):
        if other is None:
            details.append(f"{label} surround: not rendered")
            continue
        s = diff_stats(l1, other)
        cls = classify(s, tol)
        shift = float(np.mean(other - l1))
        s["mean_signed"] = shift
        if noisy and cls == "significant":
            # Render-to-render noise alone makes them differ: only flag a systematic change.
            rep_rms = det.data["stats"]["rms"]
            if s["rms"] <= 1.5 * rep_rms + 1e-6 and abs(shift) <= NEGLIGIBLE:
                cls = "within noise"
        data[label] = {"stats": s, "class": cls}
        line = f"{label} surround: {cls} ({fmt_stats(s)}, mean shift {codes(shift):+.2f})"
        if cls == "significant":
            worst = "significant"
            # Rough exposure shift, assuming a ~2.4 display gamma on output.
            a = np.clip(l1.mean(axis=1), 1e-4, None)
            b = np.clip(other.mean(axis=1), 1e-4, None)
            mid = (a > 0.15) & (a < 0.85)
            if mid.any():
                shift = float(np.median(np.log2((b[mid] / a[mid]) ** 2.4)))
                data[label]["approx_stops"] = shift
                line += f"; mid-tones shifted ~{shift:+.2f} stops"
        elif cls == "negligible" and worst == "identical":
            worst = "negligible"
        details.append(line)
    if not data:
        return TestResult("content", SKIP, "Surround images not rendered.", details)
    if worst == "significant":
        return TestResult("content", FAIL,
                          "The output depends on the rest of the frame: auto-exposure or adaptive "
                          "tone mapping. No static LUT can fully reproduce this.",
                          details + ["Lock exposure/adaptation in the box if possible; otherwise a "
                                     "LUT captures it at one fixed state only (bake on 01's mid-grey "
                                     "frame)."], data)
    return TestResult("content", PASS,
                      "The rest of the frame does not affect the lattice output.", details, data)


RAMP_SMOOTH = 9


def noise_level(det: TestResult | None) -> float:
    """Per-render noise sigma (output units) from the determinism test, 0 if clean."""
    if det is None or det.data.get("class") != "significant":
        return 0.0
    return det.data["stats"]["rms"] / np.sqrt(2)


def _ramp_rows(img, ramps, noise: float = 0.0):
    """Ramp responses: average of each band's central rows (keeps clear of the band edges,
    where spatial operations bleed in); smoothed along the ramp when the box is noisy."""
    x0, s = ramps["x0"], ramps["samples"]
    out = {}
    for b in ramps["bands"]:
        y0, h = b["y"], b["height"]
        rows = img[y0 + h // 4:y0 + h - h // 4, x0:x0 + s].astype(np.float64).mean(axis=0)
        if noise > 0:
            k = np.ones(RAMP_SMOOTH) / RAMP_SMOOTH
            pad = np.pad(rows, ((RAMP_SMOOTH // 2,) * 2, (0, 0)), mode="edge")
            rows = np.stack([np.convolve(pad[:, c], k, mode="valid") for c in range(3)], -1)
        out[b["index"]] = rows
    return out


def _ramp_tol(noise: float, ramps: dict, base: float) -> float:
    if noise <= 0:
        return base
    h = ramps["bands"][0]["height"]
    n_avg = (h - 2 * (h // 4)) * RAMP_SMOOTH
    return base + 4 * noise / np.sqrt(n_avg)


def test_range(img6, manifest, shaper_decode, noise: float = 0.0) -> TestResult:
    r = manifest["ramps"]
    lo, hi = manifest["domain"]["lo"], manifest["domain"]["hi"]
    u = np.linspace(r["u_start"], r["u_end"], r["samples"])
    neutral = _ramp_rows(img6, r, noise)[0]
    tol_r = _ramp_tol(noise, r, NEGLIGIBLE)
    y = neutral.mean(axis=1)
    inside = (u >= lo) & (u <= hi)
    i_lo, i_hi = np.argmax(inside), len(u) - 1 - np.argmax(inside[::-1])
    details, status = [], PASS
    data = {"y_at_domain_top": float(y[i_hi]), "y_at_ramp_end": float(y[-1])}

    # Top: does the response keep changing above the domain?
    settled = np.abs(y - y[-1]) <= tol_r
    k = len(y) - 1
    while k > 0 and settled[k - 1]:
        k -= 1
    u_sat = float(u[k])
    data["u_settles"] = u_sat
    if k >= len(u) - 2 and abs(y[-1] - y[-3]) > tol_r / 4:
        status = WARN
        details.append(f"Neutral response is still changing at the end of the ramp "
                       f"(u={u[-1]:.3f}, value {float(shaper_decode(u[-1])):.4g}). "
                       f"The box uses values far above the lattice range.")
        data["suggested_domain_hi"] = float(u[-1])
    elif u_sat > hi:
        status = WARN
        sug = min(float(u[-1]), u_sat + 0.02 * (hi - lo))
        data["suggested_domain_hi"] = sug
        details.append(f"Highlights keep changing up to u={u_sat:.3f} "
                       f"(value {float(shaper_decode(u_sat)):.4g}), above the lattice top "
                       f"u={hi} ({float(shaper_decode(hi)):.4g}). Values above the top clamp.")
        details.append(f"Suggest --domain {lo} {sug:.3f} when baking.")
    else:
        details.append(f"Neutral output settles at u={u_sat:.3f} "
                       f"(value {float(shaper_decode(u_sat)):.4g}), inside the lattice range.")

    # Bottom: does anything happen below the domain?
    below = abs(y[i_lo] - y[0])
    data["below_domain_change"] = below
    if below > tol_r:
        details.append(f"Output still changes below the lattice bottom by {codes(below):.2g} codes "
                       f"(values < {float(shaper_decode(lo)):.4g}); they will clamp in a LUT.")
        status = WARN if status == PASS else status

    # Shape of the neutral axis
    dy = np.diff(y[inside])
    if (dy < -tol_r).any():
        details.append("Neutral response is not monotonic (it goes down somewhere) - unusual, "
                       "check the box's look.")
    chroma = float((neutral[inside].max(axis=1) - neutral[inside].min(axis=1)).max())
    data["neutral_max_chroma"] = chroma
    details.append("Neutral input stays neutral." if chroma <= _ramp_tol(noise, r, NOTABLE) else
                   f"Neutral input gets tinted by up to {codes(chroma):.1f} codes "
                   "(white balance / look in the box).")
    clip = float(np.mean(y[inside] >= y[inside].max() - NEGLIGIBLE))
    data["frac_neutral_at_peak"] = clip
    summary = ("Lattice range covers the box's response." if status == PASS else
               "Lattice range may not cover everything the box responds to.")
    return TestResult("range", status, summary, details, data)


def test_separability(img6, manifest, noise: float = 0.0) -> TestResult:
    r = manifest["ramps"]
    lo, hi = manifest["domain"]["lo"], manifest["domain"]["hi"]
    u = np.linspace(r["u_start"], r["u_end"], r["samples"])
    inside = (u >= lo) & (u <= hi)
    rows = _ramp_rows(img6, r, noise)
    tol_s = _ramp_tol(noise, r, NOTABLE)
    crosstalk, dependence = {}, {}
    for ci, ch in enumerate("RGB"):
        bands = [b for b in r["bands"] if b["channel"] == ch]
        curves = [rows[b["index"]][inside] for b in bands]
        others = [o for o in range(3) if o != ci]
        crosstalk[ch] = max(float(np.ptp(c[:, others], axis=0).max()) for c in curves)
        main = np.stack([c[:, ci] for c in curves])
        dependence[ch] = float(np.ptp(main, axis=0).max())
    ct, dep = max(crosstalk.values()), max(dependence.values())
    data = {"crosstalk": crosstalk, "level_dependence": dependence}
    details = [f"cross-talk (other channels move when one channel changes): "
               + ", ".join(f"{k} {codes(v):.1f}" for k, v in crosstalk.items()) + " codes",
               f"dependence on the other channels' level: "
               + ", ".join(f"{k} {codes(v):.1f}" for k, v in dependence.items()) + " codes"]
    if ct <= tol_s and dep <= tol_s:
        return TestResult("separability", INFO,
                          "Channels are independent: a 1D LUT (per-channel curves) is sufficient.",
                          details, data | {"separable": True})
    return TestResult("separability", INFO,
                      "Channels interact (gamut mapping, saturation, hue changes): a 3D LUT is "
                      "needed - expected for ACES-style output transforms and looks.",
                      details, data | {"separable": False})


def test_lut_accuracy(lut: np.ndarray, img6, manifest, noise: float = 0.0) -> TestResult:
    """How well would LUTs of different sizes reproduce the box?"""
    n = lut.shape[0]
    data, details = {}, []
    # 1) Off-lattice check: predict the ramps from the N^3 lattice.
    r = manifest["ramps"]
    lo, hi = manifest["domain"]["lo"], manifest["domain"]["hi"]
    u = np.linspace(r["u_start"], r["u_end"], r["samples"])
    inside = (u >= lo) & (u <= hi)
    rows = _ramp_rows(img6, r, noise)
    errs = []
    for b in r["bands"]:
        coords = np.empty((inside.sum(), 3))
        if b["channel"] == "neutral":
            coords[:] = u[inside, None]
        else:
            coords[:] = b["others_fixed_u"]
            coords[:, "RGB".index(b["channel"])] = u[inside]
        p = (coords - lo) / (hi - lo) * (n - 1)
        errs.append(np.abs(tetrahedral(lut, p) - rows[b["index"]][inside]).max(axis=1))
    e = np.concatenate(errs)
    data["ramp_check"] = {"size": n, "max": float(e.max()), "p99": float(np.percentile(e, 99))}
    details.append(f"A {n}^3 LUT built from 01 reproduces the off-lattice ramps with "
                   f"max {codes(e.max()):.2f}, p99 {codes(np.percentile(e, 99)):.2f} codes.")

    # 2) Size estimate: sub-sample the lattice (every 2nd and every 4th node), measure the
    #    error at the dropped nodes, derive the observed convergence rate and extrapolate.
    #    Smooth transforms converge ~h^2; hard clips and kinks converge slower, and the
    #    measured rate captures that instead of assuming it.
    idx = np.stack(np.meshgrid(*[np.arange(n)] * 3, indexing="ij"), -1).reshape(-1, 3)
    truth = lut.reshape(-1, 3)
    u_nodes = lo + idx[:, ::-1] / (n - 1) * (hi - lo)          # r,g,b shaper coords

    def sub_error(step):
        coarse = lut[::step, ::step, ::step]
        e = np.abs(tetrahedral(coarse, idx[:, ::-1] / step) - truth).max(axis=1)
        return e[(idx % step != 0).any(axis=1)], (idx % step != 0).any(axis=1), coarse.shape[0]

    if n >= 9 and (n - 1) % 4 == 0:
        e2, mask2, m2 = sub_error(2)
        e4, _, m4 = sub_error(4)
        meas = {m2: {"max": float(e2.max()), "p99": float(np.percentile(e2, 99))},
                m4: {"max": float(e4.max()), "p99": float(np.percentile(e4, 99))}}
        rate = {}
        for k in ("max", "p99"):
            a, b = meas[m4][k], meas[m2][k]
            rate[k] = float(np.clip(np.log2(a / b), 0.0, 2.0)) if a > 0 and b > 0 else 2.0
        est = {}
        for size in (17, 33, 65):
            f = (size - 1) / (m2 - 1)
            est[size] = {k: meas[m2][k] / f ** rate[k] for k in ("max", "p99")}
        data["size_estimate"] = {"measured": meas, "convergence_rate": rate, "estimates": est}
        details.append(f"Error at dropped nodes: {m4}^3 max {codes(meas[m4]['max']):.1f} / "
                       f"p99 {codes(meas[m4]['p99']):.2f}; {m2}^3 max {codes(meas[m2]['max']):.1f} "
                       f"/ p99 {codes(meas[m2]['p99']):.2f} codes.")
        details.append(f"Observed convergence: error ~ h^{rate['p99']:.2f} (p99), "
                       f"h^{rate['max']:.2f} (max)  [smooth = h^2]")
        details.append("Estimated error by LUT size (max / p99 codes): " + ", ".join(
            f"{s}^3 ~{codes(v['max']):.1f} / {codes(v['p99']):.2f}" for s, v in est.items()))
        if rate["max"] < 1.0:
            details.append("The worst-case error barely shrinks with size: the box has hard "
                           "edges (clips / discontinuities) no LUT size fully resolves.")
        rec = next((s for s in (17, 33, 65) if est[s]["p99"] <= NOTABLE and
                    est[s]["max"] <= 4 * NOTABLE), 65)
        data["recommended_size"] = rec

        # Where are the hard regions? (classify the 17^3-test nodes with > 1 code error)
        bad = e2 > NOTABLE
        if bad.any():
            un = (u_nodes[mask2][bad] - lo) / (hi - lo)
            top, spread = un.max(axis=1), np.ptp(un, axis=1)
            regions = {
                "saturated highlights": (top > 0.7) & (spread > 0.25),
                "neutral-ish highlights": (top > 0.7) & (spread <= 0.25),
                "saturated mid/shadows": (top <= 0.7) & (spread > 0.25),
                "near-neutral mid/shadows": (top <= 0.7) & (spread <= 0.25),
            }
            share = {k: float(v.mean()) for k, v in regions.items()}
            data["hard_regions"] = share
            details.append("Where the hard regions are (" + f"{int(bad.sum())} nodes >1 code at "
                           f"{m2}^3): " + ", ".join(f"{k} {v:.0%}" for k, v in share.items() if v > 0))
    else:
        data["recommended_size"] = 65
    ok = data["ramp_check"]["max"] <= 2 * NOTABLE
    rec = data["recommended_size"]
    summary = (f"A {n}^3 LUT already matches the box closely off-lattice." if ok else
               f"A {n}^3 LUT misses by up to {codes(e.max()):.1f} codes on the off-lattice "
               f"ramps (p99 {codes(np.percentile(e, 99)):.1f}); recommended bake size {rec}^3.")
    return TestResult("lut_accuracy", PASS if ok else INFO, summary, details, data)


def test_output_format(infos: dict) -> TestResult:
    kinds = {i["pixel_type"] + "/" + i["format"] for i in infos.values()}
    bits = min((i["bits"] for i in infos.values() if i["kind"] == "integer"), default=None)
    data = {"formats": sorted(kinds)}
    tagged = {i["tagged_colorspace"] for i in infos.values() if i["tagged_colorspace"]}
    details = [f"tagged colour space (ignored, raw values used): {', '.join(sorted(tagged))}"] if tagged else []
    if bits is not None and bits <= 8:
        return TestResult("output_format", WARN,
                          f"Outputs are {bits}-bit ({', '.join(sorted(kinds))}): LUT entries carry "
                          "+-0.5 code rounding at 8-bit; use 16-bit or EXR for the bake.",
                          details, data)
    return TestResult("output_format", PASS, f"Outputs: {', '.join(sorted(kinds))}.", details, data)


def clipping_stats(l1: np.ndarray) -> dict:
    return {
        "frac_at_or_below_0": float(np.mean((l1 <= NEGLIGIBLE).all(axis=1))),
        "frac_any_channel_at_or_above_1": float(np.mean((l1 >= 1 - NEGLIGIBLE).any(axis=1))),
        "min": l1.min(axis=0).tolist(), "max": l1.max(axis=0).tolist(),
    }
