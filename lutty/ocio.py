"""Input colour spaces from an OpenColorIO config.

Any colour space of a studio's OCIO config (or OCIO's built-in ACES configs) can be the
black box's input space. Lutty asks OCIO for two things:

* the kind - from the colour space's ``encoding`` (scene-linear / log / sdr-video ...), or
  measured from its curve when the config does not say;
* the transfer curve on neutral values - to place mid-grey and the bright/dark surrounds.
  Scene-referred spaces are measured against the config's ``scene_linear`` role, display-
  referred ones against ``cie_xyz_d65_interchange``.

Only the diagnostics step needs OpenColorIO (``pip install opencolorio``): the manifest
records the space's name and kind, which is all that analysis, bake and review use.
"""

from __future__ import annotations

import difflib
import os
from functools import lru_cache
from pathlib import Path
from typing import Optional

import numpy as np

from . import colorspaces as csp
from .errors import LuttyError

BUILTIN = {
    "ocio://cg-config-latest": "ACES CG config (built into OpenColorIO)",
    "ocio://studio-config-latest": "ACES Studio config, with camera spaces (built into OpenColorIO)",
}
PREFIX = "ocio:"                  # ColorSpace.name of spaces from a config: "ocio:<name>"
ENCODING_KIND = {"scene-linear": csp.SCENE_LINEAR, "log": csp.LOG, "sdr-video": csp.DISPLAY,
                 "hdr-video": csp.DISPLAY, "edr-video": csp.DISPLAY,
                 "display-linear": csp.DISPLAY}
SAMPLES = 4097


def _O():
    try:
        import PyOpenColorIO
    except ImportError:
        raise LuttyError("OCIO input spaces need OpenColorIO: pip install opencolorio") from None
    return PyOpenColorIO


def available() -> bool:
    try:
        _O()
        return True
    except LuttyError:
        return False


def env_config() -> Optional[str]:
    """The config named by $OCIO, if any."""
    v = os.environ.get("OCIO", "").strip()
    return v or None


def resolve_path(path: Optional[str]) -> str:
    p = (path or "").strip() or env_config()
    if not p:
        raise LuttyError("no OCIO config: choose one, or set the OCIO environment variable")
    return p


def _stamp(path: str):
    if path.startswith("ocio://"):
        return 0
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        raise LuttyError(f"OCIO config not found: {path}") from None


@lru_cache(maxsize=8)
def _load(path: str, stamp):
    O = _O()
    try:
        return O.Config.CreateFromFile(path)
    except Exception as e:
        raise LuttyError(f"cannot read OCIO config {path}: {e}") from None


def load_config(path: Optional[str] = None):
    _O()                                           # say "install OpenColorIO" first
    p = resolve_path(path)
    return _load(p, _stamp(p))


def config_label(path: Optional[str]) -> str:
    p = resolve_path(path)
    return BUILTIN.get(p, Path(p).name if not p.startswith("ocio://") else p)


def colorspaces(path: Optional[str] = None) -> list[dict]:
    """The config's usable input spaces (data spaces left out), in config order."""
    cfg = load_config(path)
    out = []
    for cs in cfg.getColorSpaces():
        if cs.isData() or cs.getEncoding() == "data":
            continue
        out.append({"name": cs.getName(), "family": cs.getFamily(),
                    "encoding": cs.getEncoding(), "description": cs.getDescription().strip(),
                    "display": _is_display(cs), "aliases": list(cs.getAliases())})
    return out


def _is_display(cs) -> bool:
    O = _O()
    return cs.getReferenceSpaceType() == O.REFERENCE_SPACE_DISPLAY


def _find(cfg, name: str):
    cs = cfg.getColorSpace(name)                  # names and aliases, case-insensitive
    if cs is None:
        names = [c.getName() for c in cfg.getColorSpaces()]
        close = difflib.get_close_matches(name, names, n=3, cutoff=0.5)
        raise LuttyError(f"the OCIO config has no colour space '{name}'"
                         + (f" - did you mean {', '.join(repr(c) for c in close)}?" if close else ""))
    if cs.isData() or cs.getEncoding() == "data":
        raise LuttyError(f"'{cs.getName()}' is a data space (no colour encoding): not an input "
                         "space for a colour transform")
    return cs


def _neutral_curve(cfg, cs) -> Optional[tuple[np.ndarray, np.ndarray]]:
    """(encoded values, linear luminance) along the neutral axis, or None if OCIO cannot
    relate the space to a linear one."""
    if _is_display(cs):
        target = cfg.getColorSpace("cie_xyz_d65_interchange")
        weights = np.array([0.0, 1.0, 0.0])                       # Y of XYZ
    else:
        target = cfg.getColorSpace("scene_linear") or cfg.getColorSpace("reference")
        weights = np.array(cfg.getDefaultLumaCoefs(), np.float64)
    if target is None:
        return None
    try:
        proc = cfg.getProcessor(cs.getName(), target.getName()).getDefaultCPUProcessor()
    except Exception:
        return None
    v = np.linspace(0.0, 1.0, SAMPLES)
    px = np.ascontiguousarray(np.repeat(v[:, None], 3, axis=1), np.float32)
    proc.applyRGB(px)
    return v, px.astype(np.float64) @ weights


def _curves(v: np.ndarray, lin: np.ndarray):
    """to_linear / from_linear from a sampled neutral curve (None if not increasing)."""
    if not np.all(np.isfinite(lin)) or lin[-1] <= lin[0]:
        return None, None
    mono = np.maximum.accumulate(lin)
    keep = np.concatenate([[True], np.diff(mono) > 1e-12])
    vk, lk = v[keep], mono[keep]

    def to_linear(x):
        return np.interp(np.asarray(x, np.float64), v, lin)

    def from_linear(y):
        return np.interp(np.asarray(y, np.float64), lk, vk)
    return to_linear, from_linear


def _detect_kind(cs, v, lin) -> str:
    kind = ENCODING_KIND.get(cs.getEncoding())
    if kind:
        return kind
    if _is_display(cs):
        return csp.DISPLAY
    if lin is not None:
        m = (v > 0.05)
        ratio = lin[m] / v[m]
        if np.all(np.isfinite(ratio)) and np.ptp(ratio) <= 0.01 * abs(np.mean(ratio)):
            return csp.SCENE_LINEAR
    return csp.LOG


def describe(path: Optional[str], name: str, kind: Optional[str] = None) -> csp.ColorSpace:
    """A lutty ColorSpace for an OCIO colour space. ``kind`` overrides the detected kind."""
    p = resolve_path(path)
    cfg = load_config(p)
    cs = _find(cfg, name)
    curve = _neutral_curve(cfg, cs)
    v, lin = curve if curve else (None, None)
    detected = _detect_kind(cs, v, lin)
    if kind is not None and kind not in csp.KINDS:
        raise LuttyError(f"kind must be one of {', '.join(csp.KINDS)}")
    k = kind or detected
    if k == csp.SCENE_LINEAR:
        to_lin, from_lin = csp._identity, csp._identity
    elif curve is not None:
        to_lin, from_lin = _curves(v, lin)
    else:
        to_lin = from_lin = None
    fam = f" ({cs.getFamily()})" if cs.getFamily() else ""
    return csp.ColorSpace(
        name=PREFIX + cs.getName(),
        description=f"{cs.getName()}{fam} from OCIO config {config_label(p)}",
        kind=k, primaries="from the OCIO config", to_linear=to_lin, from_linear=from_lin,
        domain=(0.0, 1.0),
        ocio={"config": p, "colorspace": cs.getName(), "encoding": cs.getEncoding(),
              "detected_kind": detected, "reference": "display" if _is_display(cs) else "scene"})


def describe_spaces(path: Optional[str] = None) -> str:
    lines = [f"Colour spaces in {config_label(path)}:"]
    for s in colorspaces(path):
        kind = ENCODING_KIND.get(s["encoding"], "?")
        lines.append(f"  {s['name']:<40} {kind:<13} {s['family']}")
    return "\n".join(lines)
