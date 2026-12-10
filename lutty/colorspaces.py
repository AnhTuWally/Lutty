"""Input colour space definitions.

Each colour space tells lutty three things:

* ``kind``      - scene_linear, log or display. This decides how the lattice is laid out.
* ``to_linear`` / ``from_linear`` - the transfer function (encoded value <-> linear).
                  Used to place reference values (mid-grey, bright and dark surrounds)
                  correctly in the space. ``None`` for custom spaces with an unknown curve.
* ``domain``    - the default lattice range in *shaper coordinates* (see below).

Shaper coordinates
------------------
The lattice is uniform in shaper coordinates ``u``; ``shaper_decode(u)`` gives the actual
pixel value written to the image.

* scene_linear spaces use an ACEScct curve as shaper, so u in [0, 1] covers
  roughly -0.0069 .. 222.86 linear, with log-spaced samples.
* log and display spaces are already perceptually spaced: the shaper is the identity and
  u is simply the encoded code value.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

import numpy as np

SCENE_LINEAR = "scene_linear"
LOG = "log"
DISPLAY = "display"
KINDS = (SCENE_LINEAR, LOG, DISPLAY)

Curve = Callable[[np.ndarray], np.ndarray]


# --------------------------------------------------------------------------- curves

def _f64(x) -> np.ndarray:
    return np.asarray(x, dtype=np.float64)


def acescct_decode(x):
    x = _f64(x)
    with np.errstate(over="ignore"):
        hi = np.minimum(2.0 ** (x * 17.52 - 9.72), 65504.0)
    lo = (x - 0.0729055341958355) / 10.5402377416545
    return np.where(x <= 0.155251141552511, lo, hi)


def acescct_encode(y):
    y = _f64(y)
    with np.errstate(divide="ignore", invalid="ignore"):
        hi = (np.log2(np.maximum(y, 1e-30)) + 9.72) / 17.52
    return np.where(y <= 0.0078125, 10.5402377416545 * y + 0.0729055341958355, hi)


def acescc_decode(x):
    x = _f64(x)
    with np.errstate(over="ignore"):
        p = 2.0 ** (x * 17.52 - 9.72)
    return np.where(
        x < (9.72 - 15.0) / 17.52,
        (p - 2.0 ** -16) * 2.0,
        np.where(x < (np.log2(65504.0) + 9.72) / 17.52, p, 65504.0),
    )


def acescc_encode(y):
    y = _f64(y)
    with np.errstate(divide="ignore", invalid="ignore"):
        small = (np.log2(2.0 ** -16 + np.maximum(y, 0.0) * 0.5) + 9.72) / 17.52
        big = (np.log2(np.maximum(y, 1e-30)) + 9.72) / 17.52
    return np.where(y <= 0.0, (-16.0 + 9.72) / 17.52, np.where(y < 2.0 ** -15, small, big))


def srgb_decode(x):
    x = _f64(x)
    a = np.abs(x)
    return np.sign(x) * np.where(a <= 0.04045, a / 12.92, ((a + 0.055) / 1.055) ** 2.4)


def srgb_encode(y):
    y = _f64(y)
    a = np.abs(y)
    return np.sign(y) * np.where(a <= 0.0031308, a * 12.92, 1.055 * a ** (1 / 2.4) - 0.055)


def gamma_decode(g: float) -> Curve:
    return lambda x: np.sign(_f64(x)) * np.abs(_f64(x)) ** g


def gamma_encode(g: float) -> Curve:
    return lambda y: np.sign(_f64(y)) * np.abs(_f64(y)) ** (1.0 / g)


# ARRI LogC3, EI 800
_L3 = dict(cut=0.010591, a=5.555556, b=0.052272, c=0.247190, d=0.385537, e=5.367655, f=0.092809)


def logc3_decode(x):
    x, k = _f64(x), _L3
    return np.where(x > k["e"] * k["cut"] + k["f"],
                    (10.0 ** ((x - k["d"]) / k["c"]) - k["b"]) / k["a"],
                    (x - k["f"]) / k["e"])


def logc3_encode(y):
    y, k = _f64(y), _L3
    with np.errstate(invalid="ignore", divide="ignore"):
        hi = k["c"] * np.log10(np.maximum(k["a"] * y + k["b"], 1e-30)) + k["d"]
    return np.where(y > k["cut"], hi, k["e"] * y + k["f"])


# ARRI LogC4
_L4_A = (2.0 ** 18 - 16.0) / 117.45
_L4_B = (1023.0 - 95.0) / 1023.0
_L4_C = 95.0 / 1023.0
_L4_S = (7.0 * np.log(2.0) * 2.0 ** (7.0 - 14.0 * _L4_C / _L4_B)) / (_L4_A * _L4_B)
_L4_T = (2.0 ** (14.0 * (-_L4_C / _L4_B) + 6.0) - 64.0) / _L4_A


def logc4_decode(x):
    x = _f64(x)
    return np.where(x >= 0.0,
                    (2.0 ** (14.0 * (x - _L4_C) / _L4_B + 6.0) - 64.0) / _L4_A,
                    x * _L4_S + _L4_T)


def logc4_encode(y):
    y = _f64(y)
    with np.errstate(invalid="ignore", divide="ignore"):
        hi = (np.log2(np.maximum(_L4_A * y + 64.0, 1e-30)) - 6.0) / 14.0 * _L4_B + _L4_C
    return np.where(y >= _L4_T, hi, (y - _L4_T) / _L4_S)


# Sony S-Log3
def slog3_decode(x):
    x = _f64(x)
    return np.where(x >= 171.2102946929 / 1023.0,
                    10.0 ** ((x * 1023.0 - 420.0) / 261.5) * (0.18 + 0.01) - 0.01,
                    (x * 1023.0 - 95.0) * 0.01125000 / (171.2102946929 - 95.0))


def slog3_encode(y):
    y = _f64(y)
    with np.errstate(invalid="ignore", divide="ignore"):
        hi = (420.0 + np.log10(np.maximum((y + 0.01) / (0.18 + 0.01), 1e-30)) * 261.5) / 1023.0
    return np.where(y >= 0.01125000, hi,
                    (y * (171.2102946929 - 95.0) / 0.01125000 + 95.0) / 1023.0)


def _identity(x):
    return _f64(x)


# --------------------------------------------------------------------------- spaces

@dataclass(frozen=True)
class ColorSpace:
    name: str
    description: str
    kind: str
    primaries: str
    to_linear: Optional[Curve]
    from_linear: Optional[Curve]
    domain: tuple[float, float] = (0.0, 1.0)
    aliases: tuple[str, ...] = ()
    ocio: Optional[dict] = None          # config / colorspace, for spaces from an OCIO config

    # ---- shaper: lattice coordinate u <-> pixel value in this space
    @property
    def shaper_name(self) -> str:
        return "acescct" if self.kind == SCENE_LINEAR else "identity"

    def shaper_decode(self, u):
        return acescct_decode(u) if self.kind == SCENE_LINEAR else _f64(u)

    def shaper_encode(self, v):
        return acescct_encode(v) if self.kind == SCENE_LINEAR else _f64(v)

    def linear_to_u(self, lin: float) -> Optional[float]:
        """Shaper coordinate of a *linear* value, or None if the curve is unknown."""
        if self.kind == SCENE_LINEAR:
            return float(acescct_encode(lin))
        if self.from_linear is None:
            return None
        return float(self.from_linear(lin))

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "kind": self.kind,
            "primaries": self.primaries,
            "shaper": self.shaper_name,
            "default_domain": list(self.domain),
            "transfer_known": self.kind == SCENE_LINEAR or self.to_linear is not None,
        } | ({"ocio": self.ocio} if self.ocio else {})


def _lin(name, desc, prim, aliases=()):
    return ColorSpace(name, desc, SCENE_LINEAR, prim, _identity, _identity, (0.0, 1.0), aliases)


PRESETS: dict[str, ColorSpace] = {}


def _register(cs: ColorSpace):
    PRESETS[cs.name] = cs


_register(_lin("acescg", "ACEScg - scene-linear, AP1 primaries", "AP1", ("aces_cg",)))
_register(_lin("aces2065-1", "ACES2065-1 - scene-linear, AP0 primaries", "AP0", ("ap0", "aces")))
_register(_lin("lin_rec709", "Linear Rec.709 / linear sRGB primaries", "Rec.709", ("lin_srgb",)))
_register(_lin("lin_rec2020", "Linear Rec.2020", "Rec.2020"))
_register(_lin("lin_p3d65", "Linear P3-D65", "P3-D65"))
_register(ColorSpace("acescct", "ACEScct - log, AP1 primaries", LOG, "AP1",
                     acescct_decode, acescct_encode, (0.0, 1.0)))
_register(ColorSpace("acescc", "ACEScc - pure log, AP1 primaries", LOG, "AP1",
                     acescc_decode, acescc_encode, (-0.3584, 1.468)))
_register(ColorSpace("arri_logc3", "ARRI LogC3 (EI 800) / AWG3", LOG, "ARRI Wide Gamut 3",
                     logc3_decode, logc3_encode, (0.0, 1.0), ("logc3", "logc")))
_register(ColorSpace("arri_logc4", "ARRI LogC4 / AWG4", LOG, "ARRI Wide Gamut 4",
                     logc4_decode, logc4_encode, (0.0, 1.0), ("logc4",)))
_register(ColorSpace("sony_slog3", "Sony S-Log3 / S-Gamut3(.Cine)", LOG, "S-Gamut3",
                     slog3_decode, slog3_encode, (0.0, 1.0), ("slog3",)))
_register(ColorSpace("srgb", "sRGB display encoding (piecewise sRGB curve)", DISPLAY, "Rec.709",
                     srgb_decode, srgb_encode, (0.0, 1.0), ("srgb_display",)))
_register(ColorSpace("rec709", "Rec.709 display encoding (BT.1886 gamma 2.4)", DISPLAY, "Rec.709",
                     gamma_decode(2.4), gamma_encode(2.4), (0.0, 1.0), ("bt1886", "rec709_g24")))
_register(ColorSpace("rec709_g22", "Rec.709 primaries, gamma 2.2 display encoding", DISPLAY,
                     "Rec.709", gamma_decode(2.2), gamma_encode(2.2), (0.0, 1.0), ("gamma22",)))


def lookup(name: str) -> ColorSpace:
    key = name.strip().lower().replace(" ", "_").replace(".", "")
    for cs in PRESETS.values():
        keys = {cs.name.lower().replace(".", "")} | {a.replace(".", "") for a in cs.aliases}
        if key in keys:
            return cs
    raise KeyError(name)


def custom(kind: str, primaries: str = "unknown", description: str = "") -> ColorSpace:
    """A user-described space whose transfer curve is unknown (or linear)."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    if kind == SCENE_LINEAR:
        return ColorSpace("custom", description or "custom scene-linear space", kind, primaries,
                          _identity, _identity, (0.0, 1.0))
    return ColorSpace("custom", description or f"custom {kind} space", kind, primaries,
                      None, None, (0.0, 1.0))


def recorded(name: str, kind: str, primaries: str = "unknown", description: str = "",
             ocio: Optional[dict] = None) -> ColorSpace:
    """A space known only by what a manifest recorded (curve unknown, kind known)."""
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    ident = kind == SCENE_LINEAR
    return ColorSpace(name, description or name, kind, primaries,
                      _identity if ident else None, _identity if ident else None,
                      (0.0, 1.0), ocio=ocio)


def describe_presets() -> str:
    lines = []
    for cs in PRESETS.values():
        alias = f"  (aliases: {', '.join(cs.aliases)})" if cs.aliases else ""
        lines.append(f"  {cs.name:<13} {cs.kind:<13} {cs.description}{alias}")
    lines.append("  custom        <--kind>      describe it yourself: --kind, --domain, --grey ...")
    lines.append("  ocio          <--ocio-colorspace>  any space of an OCIO config: --ocio-config, "
                 "--ocio-colorspace, --list-ocio-spaces")
    return "\n".join(lines)
