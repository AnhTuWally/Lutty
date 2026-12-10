"""Image I/O via OpenImageIO.

OIIO reads EXR, 8/16-bit PNG, 8/16/32-bit TIFF, DPX and more, returning raw stored
values: integer formats are normalised to 0-1 (code / (2^bits - 1)), float formats are
returned as stored. No colour management is applied, which is what we want for probing.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import OpenImageIO as oiio

READ_EXTENSIONS = (".exr", ".tif", ".tiff", ".png", ".dpx", ".jpg", ".jpeg")


def load_image(path) -> tuple[np.ndarray, dict]:
    """Return (HxWx3 float32 RGB, info). Single-channel images are replicated to RGB."""
    path = str(path)
    inp = oiio.ImageInput.open(path)
    if inp is None:
        raise IOError(f"cannot open {path}: {oiio.geterror()}")
    try:
        spec = inp.spec()
        nch = spec.nchannels
        pix = inp.read_image(0, 0, 0, min(nch, 3), "float")
    finally:
        inp.close()
    if pix is None:
        raise IOError(f"cannot read {path}: {oiio.geterror()}")
    pix = np.asarray(pix, dtype=np.float32).reshape(spec.height, spec.width, -1)
    if pix.shape[2] == 1:
        pix = np.repeat(pix, 3, axis=2)
    elif pix.shape[2] == 2:
        raise IOError(f"{path}: 2-channel images are not supported")

    fmt = str(spec.format)
    bits = spec.get_int_attribute("oiio:BitsPerSample", 0) or {
        "uint8": 8, "uint16": 16, "uint32": 32, "half": 16, "float": 32}.get(fmt, 0)
    if fmt.startswith("uint") or fmt.startswith("int"):
        kind = "integer"
        step = 1.0 / (2 ** bits - 1)
    elif fmt == "half":
        kind, step = "half", None
    else:
        kind, step = "float", None
    info = {
        "path": path, "format": Path(path).suffix.lstrip(".").lower(), "pixel_type": fmt,
        "bits": bits, "kind": kind, "quant_step": step,
        "width": spec.width, "height": spec.height, "channels": nch,
        "channel_names": list(spec.channelnames),
        "tagged_colorspace": spec.get_string_attribute("oiio:ColorSpace", ""),
    }
    return pix, info


def write_image(path, rgb: np.ndarray, pixel_type: str = "float"):
    """Write RGB with OIIO. pixel_type: uint8, uint16, half, float."""
    rgb = np.ascontiguousarray(rgb, dtype=np.float32)
    h, w = rgb.shape[:2]
    out = oiio.ImageOutput.create(str(path))
    if out is None:
        raise IOError(f"cannot create {path}: {oiio.geterror()}")
    spec = oiio.ImageSpec(w, h, 3, pixel_type)
    if not out.open(str(path), spec):
        raise IOError(f"cannot open {path} for writing: {out.geterror()}")
    if pixel_type.startswith("uint"):
        rgb = np.clip(rgb, 0.0, 1.0)
    out.write_image(rgb)
    out.close()


def find_output(folder: Path, base: str) -> Path | None:
    """Locate <folder>/<base>.<ext>, preferring EXR, then TIFF, PNG, DPX, JPEG."""
    for ext in READ_EXTENSIONS:
        for cand in (folder / f"{base}{ext}", folder / f"{base}{ext.upper()}"):
            if cand.is_file():
                return cand
    # Renders often add a frame number: 01_lattice.0001.png, 01_lattice_0001.exr ...
    hits = sorted(p for p in folder.glob(f"{base}[._]*")
                  if p.suffix.lower() in READ_EXTENSIONS and p.stem[len(base) + 1:].isdigit())
    if len(hits) > 1:
        raise IOError(f"several candidates for {base} in {folder}: {[h.name for h in hits]}")
    return hits[0] if hits else None
