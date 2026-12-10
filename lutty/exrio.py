"""Minimal EXR read/write on top of the OpenEXR Python bindings (3.x API).

Files are written as plain RGB with no chromaticities attribute on purpose: we do not
want any application to colour-convert the probe images on load.
"""

from __future__ import annotations

import numpy as np
import OpenEXR


def write_exr(path, rgb: np.ndarray, half: bool = False, attrs: dict | None = None):
    rgb = np.ascontiguousarray(rgb, dtype=np.float16 if half else np.float32)
    header = {"compression": OpenEXR.ZIP_COMPRESSION, "type": OpenEXR.scanlineimage}
    for k, v in (attrs or {}).items():
        header[k] = str(v)
    with OpenEXR.File(header, {"RGB": rgb}) as f:
        f.write(str(path))


def read_exr(path) -> np.ndarray:
    with OpenEXR.File(str(path)) as f:
        ch = f.channels()
        if "RGB" in ch:
            return np.asarray(ch["RGB"].pixels, dtype=np.float32)
        if "RGBA" in ch:
            return np.asarray(ch["RGBA"].pixels[..., :3], dtype=np.float32)
        return np.stack([np.asarray(ch[c].pixels, dtype=np.float32) for c in "RGB"], axis=-1)
