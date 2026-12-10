"""LUT objects: apply them, read and write .cube, write .clf (Academy/ASC Common LUT Format).

A ``Lut`` is a table over *shaper coordinates* ``u`` (see colorspaces.py):

* ``shaper`` "acescct": input pixels are scene-linear and are encoded with the ACEScct curve
  before the table lookup (what lutty's lattice is uniform in for scene-linear inputs);
* ``shaper`` "identity": input pixels are used as they are (log and display inputs).

``domain`` is the input range the table covers, in u. Values outside it are clamped, as every
LUT implementation does.

    lut = load("bake/acescg_to_rec709_33.cube")
    out = lut.apply(acescg_pixels)
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from xml.sax.saxutils import escape, quoteattr

import numpy as np

from . import colorspaces as csp
from .analysis import tetrahedral
from .errors import LuttyError

SHAPERS = ("acescct", "identity")
CHUNK = 1 << 18                      # pixels per tetrahedral batch (bounds memory use)

# ACEScct as a CLF "cameraLinToLog" Log node (S-2016-001):
#   lin > 0.0078125 : (log2(lin) + 9.72) / 17.52      else 10.5402377416545 * lin + 0.0729...
ACESCCT_LOG_PARAMS = {
    "base": 2.0, "logSideSlope": 1 / 17.52, "logSideOffset": 9.72 / 17.52,
    "linSideSlope": 1.0, "linSideOffset": 0.0, "linSideBreak": 0.0078125,
    "linearSlope": 10.5402377416545,
}
_MARK = "lutty-shaper:"              # machine-readable comment in lutty's .cube files


def shaper_encode(name: str, x: np.ndarray) -> np.ndarray:
    if name == "acescct":
        return csp.acescct_encode(x)
    if name == "identity":
        return np.asarray(x, np.float64)
    raise LuttyError(f"unknown shaper {name!r} (one of {', '.join(SHAPERS)})")


@dataclass
class Lut:
    kind: str                                  # "3d" or "1d"
    table: np.ndarray                          # 3d: (N,N,N,3) indexed [b,g,r]; 1d: (M,3)
    domain: tuple[float, float] = (0.0, 1.0)   # input range of the table, in shaper coordinates
    shaper: str = "identity"
    title: str = ""
    comments: list[str] = field(default_factory=list)

    def __post_init__(self):
        t = np.asarray(self.table, np.float64)
        if self.kind == "3d":
            if t.ndim != 4 or t.shape[3] != 3 or len(set(t.shape[:3])) != 1 or t.shape[0] < 2:
                raise LuttyError(f"a 3D LUT table must be (N,N,N,3), got {t.shape}")
        elif self.kind == "1d":
            if t.ndim != 2 or t.shape[1] != 3 or t.shape[0] < 2:
                raise LuttyError(f"a 1D LUT table must be (M,3), got {t.shape}")
        else:
            raise LuttyError(f"LUT kind must be 3d or 1d, not {self.kind!r}")
        lo, hi = (float(v) for v in self.domain)
        if not hi > lo:
            raise LuttyError(f"LUT domain must have max > min, got {lo} .. {hi}")
        if self.shaper not in SHAPERS:
            raise LuttyError(f"unknown shaper {self.shaper!r}")
        self.table, self.domain = t, (lo, hi)

    @property
    def size(self) -> int:
        return self.table.shape[0]

    def describe(self) -> str:
        return f"{self.size}^3 3D" if self.kind == "3d" else f"1D, {self.size} entries"

    # ---- apply
    def apply_u(self, u) -> np.ndarray:
        """Look up shaper coordinates (..., 3) -> output (..., 3)."""
        u = np.nan_to_num(np.asarray(u, np.float64), nan=0.0, posinf=1e30, neginf=-1e30)
        shape = u.shape
        u = np.clip(u.reshape(-1, 3), *self.domain)
        lo, hi = self.domain
        t = (u - lo) / (hi - lo) * (self.size - 1)
        if self.kind == "1d":
            grid = np.arange(self.size)
            out = np.stack([np.interp(t[:, c], grid, self.table[:, c]) for c in range(3)], -1)
        else:
            out = np.empty_like(t)
            for s in range(0, len(t), CHUNK):
                out[s:s + CHUNK] = tetrahedral(self.table, t[s:s + CHUNK])
        return out.reshape(shape)

    def apply(self, rgb) -> np.ndarray:
        """Apply to pixels in the LUT's input space (shaper encoding is done here)."""
        rgb = np.asarray(rgb)
        return self.apply_u(shaper_encode(self.shaper, rgb)).astype(np.float32)


# --------------------------------------------------------------------------- .cube

def write_cube(path, lut: Lut):
    """Adobe/Resolve .cube; a non-[0,1] domain is written as DOMAIN_MIN / DOMAIN_MAX."""
    lines = [f"# {c}" for c in lut.comments]
    lines.append(f"# {_MARK} {lut.shaper}")
    lines.append(f'TITLE "{lut.title.replace(chr(34), chr(39))}"')
    if lut.kind == "3d":
        lines.append(f"LUT_3D_SIZE {lut.size}")
    else:
        lines.append(f"LUT_1D_SIZE {lut.size}")
    lo, hi = lut.domain
    if (lo, hi) != (0.0, 1.0):
        lines += [f"DOMAIN_MIN {lo:.9g} {lo:.9g} {lo:.9g}", f"DOMAIN_MAX {hi:.9g} {hi:.9g} {hi:.9g}"]
    body = "\n".join(f"{r:.7f} {g:.7f} {b:.7f}" for r, g, b in lut.table.reshape(-1, 3))
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n" + body + "\n")


def read_cube(path, shaper: Optional[str] = None) -> Lut:
    """Read a 1D or 3D .cube (Adobe DOMAIN_* or Resolve LUT_*_INPUT_RANGE keywords).

    ``shaper``: how the LUT expects its input. Default: what a lutty comment in the file says,
    else identity (the table is applied to the pixel values directly).
    """
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        raise LuttyError(f"cannot read {path}: {e}") from None
    title, size1, size3, file_shaper = "", None, None, None
    dmin = dmax = None
    comments, rows = [], []
    for ln, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            c = line[1:].strip()
            if c.startswith(_MARK):
                file_shaper = c[len(_MARK):].strip()
            else:
                comments.append(c)
            continue
        key, _, rest = line.partition(" ")
        try:
            if key == "TITLE":
                title = rest.strip().strip('"')
            elif key == "LUT_1D_SIZE":
                size1 = int(rest)
            elif key == "LUT_3D_SIZE":
                size3 = int(rest)
            elif key in ("DOMAIN_MIN", "DOMAIN_MAX"):
                v = [float(x) for x in rest.split()]
                if len(set(v)) != 1:
                    raise LuttyError(f"{path}: different {key} per channel is not supported")
                if key == "DOMAIN_MIN":
                    dmin = v[0]
                else:
                    dmax = v[0]
            elif key in ("LUT_1D_INPUT_RANGE", "LUT_3D_INPUT_RANGE"):
                dmin, dmax = (float(x) for x in rest.split())
            elif re.match(r"^[-+0-9.eE]", key):
                rows.append([float(x) for x in line.split()[:3]])
            else:
                continue                               # unknown keyword: ignore, like most readers
        except ValueError:
            raise LuttyError(f"{path}, line {ln}: cannot read {raw.strip()!r}") from None
    if size1 and size3:
        raise LuttyError(f"{path}: .cube files with both a 1D shaper and a 3D table are not "
                         "supported")
    if not (size1 or size3):
        raise LuttyError(f"{path}: no LUT_1D_SIZE or LUT_3D_SIZE - not a .cube file?")
    data = np.asarray(rows, np.float64)
    want = size3 ** 3 if size3 else size1
    if data.shape != (want, 3):
        raise LuttyError(f"{path}: expected {want} rows of 3 values, found {len(rows)}")
    domain = (0.0 if dmin is None else dmin, 1.0 if dmax is None else dmax)
    table = data.reshape(size3, size3, size3, 3) if size3 else data    # red fastest -> [b,g,r]
    sh = shaper or file_shaper or "identity"
    return Lut("3d" if size3 else "1d", table, domain, sh, title, comments)


def load(path, shaper: Optional[str] = None) -> Lut:
    p = Path(path)
    if p.suffix.lower() == ".cube":
        return read_cube(p, shaper)
    raise LuttyError(f"{p.name}: lutty can apply .cube files (for .clf use OpenColorIO)")


# --------------------------------------------------------------------------- .clf

def write_clf(path, lut: Lut, name: str, description: list[str] = (),
              input_descriptor: str = "", output_descriptor: str = ""):
    """CLF v3 ProcessList: [ACEScct Log] -> [Range to 0..1] -> LUT1D / LUT3D.

    Unlike .cube, the file contains the shaper, so it takes the input space directly
    (e.g. ACEScg linear). Readable by OpenColorIO 2 and other CLF implementations.
    """
    f = lambda v: repr(float(v))
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           f'<ProcessList xmlns="urn:AMPAS:CLF:v3.0" compCLFversion="3" '
           f'id={quoteattr("urn:uuid:" + str(uuid.uuid4()))} name={quoteattr(name)}>']
    out += [f"    <Description>{escape(d)}</Description>" for d in description]
    if input_descriptor:
        out.append(f"    <InputDescriptor>{escape(input_descriptor)}</InputDescriptor>")
    if output_descriptor:
        out.append(f"    <OutputDescriptor>{escape(output_descriptor)}</OutputDescriptor>")
    bd = 'inBitDepth="32f" outBitDepth="32f"'
    if lut.shaper == "acescct":
        params = " ".join(f'{k}="{f(v)}"' for k, v in ACESCCT_LOG_PARAMS.items())
        out += [f'    <Log {bd} style="cameraLinToLog" name="linear to ACEScct (shaper)">',
                f"        <LogParams {params}/>", "    </Log>"]
    lo, hi = lut.domain
    if (lo, hi) != (0.0, 1.0):
        out += [f'    <Range {bd} style="Clamp" name="LUT input range to 0..1">',
                f"        <minInValue>{f(lo)}</minInValue>", f"        <maxInValue>{f(hi)}</maxInValue>",
                "        <minOutValue>0.0</minOutValue>", "        <maxOutValue>1.0</maxOutValue>",
                "    </Range>"]
    if lut.kind == "3d":
        n = lut.size
        rows = lut.table.transpose(2, 1, 0, 3).reshape(-1, 3)     # CLF: blue varies fastest
        out += [f'    <LUT3D {bd} interpolation="tetrahedral">', f'        <Array dim="{n} {n} {n} 3">']
        end = ["        </Array>", "    </LUT3D>"]
    else:
        rows = lut.table
        out += [f"    <LUT1D {bd}>", f'        <Array dim="{lut.size} 3">']
        end = ["        </Array>", "    </LUT1D>"]
    out += [f"{r:.7f} {g:.7f} {b:.7f}" for r, g, b in rows]
    out += end + ["</ProcessList>"]
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(out) + "\n")
