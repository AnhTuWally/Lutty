"""Helpers for looking at images: view transforms, pixel descriptions, difference maps,
un-shuffling, and ramp curves with the LUT's prediction. Pure numpy - used by the GUI viewer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

from . import analysis as A
from .analyze import space_from_manifest
from .colorspaces import srgb_encode
from .layout import MARKER_SIZE, TileLayout

VIEW_MODES = ("raw", "log", "srgb")        # raw values / input-space log view / linear -> sRGB
CHANNELS = ("rgb", "r", "g", "b", "luma")
LUMA = np.array([0.2126, 0.7152, 0.0722], np.float32)


# --------------------------------------------------------------------------- display

def to_display(img: np.ndarray, mode: str = "raw", exposure: float = 0.0, gamma: float = 1.0,
               channel: str = "rgb", manifest: Optional[dict] = None) -> np.ndarray:
    """Float image -> uint8 RGB for display (like a compositing viewer's controls).

    raw:  values as stored (right for display-referred renders)
    log:  through the input space's shaper, scaled to the lattice domain (right for the
          scene-linear diagnostic inputs - the same view as the preview PNGs)
    srgb: linear values through the sRGB curve
    Exposure is applied in linear light (before the log / sRGB curve).
    """
    x = img.astype(np.float32, copy=False)
    if exposure:
        x = x * np.float32(2.0 ** exposure)
    if mode == "log":
        if manifest is None:
            raise ValueError("log view needs the manifest")
        cs = space_from_manifest(manifest)
        lo, hi = manifest["domain"]["lo"], manifest["domain"]["hi"]
        x = ((cs.shaper_encode(x) - lo) / (hi - lo)).astype(np.float32)
    elif mode == "srgb":
        x = srgb_encode(np.clip(x, 0, None)).astype(np.float32)
    if gamma != 1.0:
        x = np.sign(x) * np.abs(x) ** np.float32(1.0 / gamma)
    if channel in ("r", "g", "b"):
        x = np.repeat(x[..., "rgb".index(channel), None], 3, axis=-1)
    elif channel == "luma":
        x = np.repeat((x @ LUMA)[..., None], 3, axis=-1)
    return np.ascontiguousarray(np.round(np.clip(x, 0, 1) * 255).astype(np.uint8))


_HEAT_STOPS = np.array([[0, 0, 0], [60, 10, 110], [190, 40, 80], [250, 140, 20],
                        [250, 230, 80], [255, 255, 255]], np.float32)


def heatmap(diff: np.ndarray, full_scale_codes: float) -> np.ndarray:
    """|A-B| (max over channels, output units) -> uint8 RGB heat colours.

    Black = identical; white = ``full_scale_codes`` 10-bit codes or more.
    """
    v = np.clip(diff * A.CODES / full_scale_codes, 0, 1)
    pos = np.linspace(0, 1, len(_HEAT_STOPS))
    rgb = np.stack([np.interp(v, pos, _HEAT_STOPS[:, c]) for c in range(3)], axis=-1)
    return np.ascontiguousarray(rgb.astype(np.uint8))


def abs_diff(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    if a.shape != b.shape:
        raise ValueError(f"images differ in size: {a.shape[1]}x{a.shape[0]} vs "
                         f"{b.shape[1]}x{b.shape[0]}")
    return np.abs(a.astype(np.float32) - b.astype(np.float32)).max(axis=-1)


# --------------------------------------------------------------------------- lattice pixels

def layout(m: dict) -> TileLayout:
    return A.layout_from_manifest(m)


def pixel_map(m: dict, perm: Optional[np.ndarray] = None) -> np.ndarray:
    """(H, W) int32: lattice index shown at each pixel, -1 outside the lattice.

    ``perm`` is the shuffle permutation for 03 (slot k holds lattice index perm[k]).
    """
    h, w = m["canvas"]["height"], m["canvas"]["width"]
    out = np.full((h, w), -1, np.int32)
    xs, ys = layout(m).positions()
    out[ys, xs] = perm if perm is not None else np.arange(len(xs))
    return out


def unshuffle(img03: np.ndarray, m: dict, perm: np.ndarray) -> np.ndarray:
    """Put the 03 render's lattice pixels back in 01's order, so it can be compared with 01."""
    xs, ys = layout(m).positions()
    out = img03.copy()
    out[ys[perm], xs[perm]] = img03[ys, xs]
    return out


@dataclass
class PixelInfo:
    region: str                         # lattice / ramp / marker / guard / surround / outside
    text: str                           # one line for the readout
    lattice_index: Optional[int] = None
    rgb_index: Optional[tuple] = None
    u: Optional[tuple] = None           # shaper coordinates of the input colour
    input_value: Optional[tuple] = None
    ramp_band: Optional[int] = None
    ramp_sample: Optional[int] = None


def describe_pixel(m: dict, name: str, x: int, y: int,
                   pmap: Optional[np.ndarray] = None) -> PixelInfo:
    """What is at pixel (x, y) of diagnostic image ``name``?"""
    w, h = m["canvas"]["width"], m["canvas"]["height"]
    if not (0 <= x < w and 0 <= y < h):
        return PixelInfo("outside", "outside the image")
    for corner, mk in (m.get("markers") or {}).items():
        if mk["x"] <= x < mk["x"] + MARKER_SIZE and mk["y"] <= y < mk["y"] + MARKER_SIZE:
            return PixelInfo("marker", f"{corner.replace('_', ' ')} alignment marker")
    cs = space_from_manifest(m)
    lo, hi = m["domain"]["lo"], m["domain"]["hi"]
    if "06_ramps" in name:
        r = m["ramps"]
        if r["x0"] <= x < r["x0"] + r["samples"]:
            for b in r["bands"]:
                if b["y"] <= y < b["y"] + b["height"]:
                    k = x - r["x0"]
                    uk = r["u_start"] + k / (r["samples"] - 1) * (r["u_end"] - r["u_start"])
                    if b["channel"] == "neutral":
                        u = (uk, uk, uk)
                        label = "neutral ramp"
                    else:
                        u = [b["others_fixed_u"]] * 3
                        u["RGB".index(b["channel"])] = uk
                        u = tuple(u)
                        label = f"{b['channel']} ramp (others at {b['others_fixed_at']})"
                    val = tuple(float(v) for v in cs.shaper_decode(np.array(u)))
                    inside = "" if lo <= uk <= hi else "  [outside lattice range]"
                    return PixelInfo("ramp", f"{label}, sample {k}: u={uk:.4f} → input "
                                     f"{_fmt3(val)}{inside}", u=u, input_value=val,
                                     ramp_band=b["index"], ramp_sample=k)
        return PixelInfo("surround", "mid-grey background")
    if pmap is None:
        pmap = pixel_map(m)
    idx = int(pmap[y, x])
    if idx >= 0:
        n = m["lattice"]["size"]
        ri, gi, bi = idx % n, (idx // n) % n, idx // (n * n)
        u = tuple(lo + i / (n - 1) * (hi - lo) for i in (ri, gi, bi))
        val = tuple(float(v) for v in cs.shaper_decode(np.array(u)))
        return PixelInfo("lattice", f"lattice #{idx} (r{ri} g{gi} b{bi}) → input {_fmt3(val)}",
                         lattice_index=idx, rgb_index=(ri, gi, bi), u=u, input_value=val)
    lay, g = layout(m), m["lattice"]["guard_band_px"]
    if lay.x0 - g <= x < lay.x0 + lay.width + g and lay.y0 - g <= y < lay.y0 + lay.height + g:
        return PixelInfo("guard", "mid-grey guard band / unused tile area")
    surround = "bright" if "bright" in name else "dark" if "dark" in name else "mid-grey"
    return PixelInfo("surround", f"{surround} surround")


def _fmt3(v) -> str:
    return "(" + ", ".join(f"{x:.5g}" for x in v) + ")"


# --------------------------------------------------------------------------- ramps

@dataclass
class RampData:
    u: np.ndarray                       # (samples,) shaper coordinate of each sample
    inside: np.ndarray                  # (samples,) bool: inside the lattice domain
    rows: dict                          # band index -> (samples, 3) measured output
    predicted: Optional[dict] = None    # band index -> (samples, 3) LUT prediction (inside only)
    bands: list = None
    lo: float = 0.0
    hi: float = 1.0


def ramp_data(img06: np.ndarray, m: dict, lattice: Optional[np.ndarray] = None,
              noise: float = 0.0) -> RampData:
    r = m["ramps"]
    lo, hi = m["domain"]["lo"], m["domain"]["hi"]
    u = np.linspace(r["u_start"], r["u_end"], r["samples"])
    inside = (u >= lo) & (u <= hi)
    rows = A._ramp_rows(img06, r, noise)
    pred = None
    if lattice is not None:
        n = lattice.shape[0]
        pred = {}
        for b in r["bands"]:
            coords = np.empty((len(u), 3))
            if b["channel"] == "neutral":
                coords[:] = u[:, None]
            else:
                coords[:] = b["others_fixed_u"]
                coords[:, "RGB".index(b["channel"])] = u
            p = np.clip((coords - lo) / (hi - lo), 0, 1) * (n - 1)
            pr = A.tetrahedral(lattice, p)
            pr[~inside] = np.nan                       # the LUT clamps outside its domain
            pred[b["index"]] = pr
    return RampData(u, inside, rows, pred, r["bands"], lo, hi)


def band_label(b: dict) -> str:
    if b["channel"] == "neutral":
        return "Neutral ramp (R = G = B)"
    return f"{b['channel']} ramp, others at {b['others_fixed_at'].replace('_', ' ')}"
