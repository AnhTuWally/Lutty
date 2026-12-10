"""Recognise which diagnostic image a black-box output is.

The colour transform is unknown, so identification uses structure that survives any
reasonable (roughly monotonic) colour transform:

  ramps     - the neutral ramp row goes from dark to bright             (06)
  lattice   - pixel-to-pixel roughness inside the lattice block:
              smooth = ordered (01/02/04/05), rough = shuffled (03)
  surround  - frame compared with the mid-grey guard band:
              brighter (04), darker (05) or the same (01/02/03)

01 and 02 are identical inputs, so they cannot be told apart (both are accepted).
"""

from __future__ import annotations

import numpy as np

from .layout import SAFE_INSET, TileLayout

SURROUND_THRESHOLD = 0.03
ROUGH_THRESHOLD = 0.15


def _layout(m: dict) -> TileLayout:
    lay = m["lattice"]["layout"]
    return TileLayout(lay["n"], lay["cols"], lay["rows"], lay["x0"], lay["y0"])


def fingerprints(m: dict) -> dict[str, dict]:
    """Expected fingerprint per diagnostic image (also for manifests written before v0.2)."""
    out = {}
    for f in m["files"]:
        name = f["file"].rsplit(".", 1)[0]
        if "fingerprint" in f:
            out[name] = f["fingerprint"]
        elif name.endswith("ramps"):
            out[name] = {"ramps": True, "lattice": "none", "surround": "grey"}
        else:
            out[name] = {"ramps": False,
                         "lattice": "ordered" if f.get("order") == "identity" else "shuffled",
                         "surround": f.get("surround", "grey")}
    return out


def features(img: np.ndarray, m: dict) -> dict:
    """Measure the identifying features of an output image (same size as the canvas)."""
    h, w = img.shape[:2]
    if (w, h) != (m["canvas"]["width"], m["canvas"]["height"]):
        return {"size_ok": False}
    luma = img.astype(np.float64).mean(axis=-1)
    feats = {"size_ok": True}

    # Ramps: neutral band, dark at the start and bright at the end, rising steadily.
    r = m["ramps"]
    b0 = r["bands"][0]
    q = max(1, b0["height"] // 4)
    row = luma[b0["y"] + q:b0["y"] + b0["height"] - q, r["x0"]:r["x0"] + r["samples"]].mean(axis=0)
    k = max(4, len(row) // 20)
    rise = float(row[-k:].mean() - row[:k].mean())
    corr = float(np.corrcoef(np.arange(len(row)), row)[0, 1]) if row.std() > 1e-6 else 0.0
    feats["ramp_rise"], feats["ramp_corr"] = rise, corr
    feats["ramps"] = rise > 0.25 and corr > 0.8

    # Lattice block roughness (relative to its own value spread).
    lay = _layout(m)
    block = luma[lay.y0:lay.y0 + lay.height, lay.x0:lay.x0 + lay.width]
    spread = float(np.percentile(block, 95) - np.percentile(block, 5))
    rough = float(np.abs(np.diff(block, axis=1)).mean() / spread) if spread > 1e-4 else 0.0
    feats["lattice_spread"], feats["lattice_roughness"] = spread, rough
    if spread < 0.02:
        feats["lattice"] = "none"
    else:
        feats["lattice"] = "shuffled" if rough > ROUGH_THRESHOLD else "ordered"

    # Surround vs guard band.
    g = m["lattice"]["guard_band_px"]
    if g >= 4:
        guard = luma[lay.y0 - g + 1:lay.y0 - 1, lay.x0:lay.x0 + lay.width]
    else:
        guard = luma[lay.y0:lay.y0 + 1, lay.x0:lay.x0 + 1]     # degenerate: no guard band
    xs_end = lay.x0 - g - 4
    if xs_end - SAFE_INSET >= 4:
        sur = luma[SAFE_INSET:h - SAFE_INSET, SAFE_INSET:xs_end]
    else:
        sur = luma[SAFE_INSET:max(SAFE_INSET + 4, lay.y0 - g - 4), SAFE_INSET:w - SAFE_INSET]
    diff = float(np.median(sur) - np.median(guard))
    feats["surround_minus_guard"] = diff
    feats["surround"] = ("bright" if diff > SURROUND_THRESHOLD else
                         "dark" if diff < -SURROUND_THRESHOLD else "grey")
    return feats


def matches(feats: dict, fp: dict) -> bool:
    if not feats.get("size_ok"):
        return False
    if fp["ramps"] or feats["ramps"]:
        return fp["ramps"] == feats["ramps"]
    return fp["lattice"] == feats["lattice"] and fp["surround"] == feats["surround"]


def identify(img: np.ndarray, m: dict) -> tuple[list[str], dict]:
    """Names of the diagnostic images this output is consistent with, and the features."""
    feats = features(img, m)
    return [name for name, fp in fingerprints(m).items() if matches(feats, fp)], feats


def check_slot(img: np.ndarray, m: dict, slot: str) -> tuple[bool, str]:
    """Is this output plausibly the render of diagnostic image ``slot``? (ok, message)"""
    cands, feats = identify(img, m)
    if not feats.get("size_ok"):
        return False, (f"size {img.shape[1]}x{img.shape[0]} does not match the "
                       f"{m['canvas']['width']}x{m['canvas']['height']} diagnostics")
    if slot in cands:
        return True, "looks right"
    if not cands:
        return False, "does not look like any of the diagnostic images"
    return False, f"looks like {' / '.join(cands)}, not {slot}"
