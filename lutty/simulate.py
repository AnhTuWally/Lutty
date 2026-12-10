"""A fake black box for testing and demos: ACEScg -> Rec.709 (gamma 2.4), with optional
problems (sharpening, noise, auto-exposure, flips, shifts) to exercise the analysis.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np

from .diag import NAMES, Progress
from .errors import LuttyError, report
from .images import load_image, write_image

AP1_TO_709 = np.array([[1.70505, -0.62179, -0.08326],
                       [-0.13026, 1.14080, -0.01055],
                       [-0.02400, -0.12897, 1.15297]])

FORMATS = {"png16": (".png", "uint16"), "png8": (".png", "uint8"),
           "tif16": (".tif", "uint16"), "exr": (".exr", "half")}


@dataclass
class SimOptions:
    exposure: float = 1.0
    harsh: bool = False            # gamut-convert before tone mapping: hard highlight edges
    highlight_range: bool = False  # keep responding far above the lattice top
    auto_exposure: bool = False
    sharpen: float = 0.0
    noise: float = 0.0
    flip: bool = False
    shift: int = 0
    seed: Optional[int] = None
    separable: bool = False        # per-channel curves only (no matrix, no saturation)


def box(img: np.ndarray, o: SimOptions, rng: Optional[np.random.Generator] = None) -> np.ndarray:
    rng = rng or np.random.default_rng(o.seed)
    x = img.astype(np.float64)
    if o.auto_exposure:
        lum = np.clip(x.mean(axis=2), 1e-4, None)
        x = x * (0.18 / np.exp(np.mean(np.log(lum))))

    def tone(v):
        v = np.maximum(v * 0.6 * o.exposure, 0)
        return v * (2.51 * v + 0.03) / (v * (2.43 * v + 0.59) + 0.14)   # filmic curve

    if o.separable:
        x = tone(x)
    else:
        x = tone(x @ AP1_TO_709.T) if o.harsh else tone(x) @ AP1_TO_709.T
        if o.highlight_range:
            x = x * (1 - 0.15 * np.exp(-img.mean(axis=2, keepdims=True) / 400.0))
        lum = x @ np.array([0.2126, 0.7152, 0.0722])
        x = lum[..., None] + 1.15 * (x - lum[..., None])                # saturation: non-separable
    x = np.clip(x, 0, 1) ** (1 / 2.4)
    if o.sharpen:
        pad = np.pad(x, ((1, 1), (1, 1), (0, 0)), mode="edge")
        blur = sum(pad[dy:dy + x.shape[0], dx:dx + x.shape[1]]
                   for dy in range(3) for dx in range(3)) / 9
        x = x + o.sharpen * (x - blur)
    if o.noise:
        x = x + rng.normal(0, o.noise, x.shape)
    if o.flip:
        x = x[::-1]
    if o.shift:
        x = np.roll(x, o.shift, axis=1)
    return np.clip(x, 0, 1)


def render_folder(diagnostics: Path | str, out: Path | str | None = None,
                  options: Optional[SimOptions] = None, fmt: str = "png16",
                  progress: Progress = None) -> list[Path]:
    """Render every diagnostic EXR through the fake box into out (default <diag>/outputs)."""
    if fmt not in FORMATS:
        raise LuttyError(f"format must be one of {', '.join(FORMATS)}")
    diag = Path(diagnostics)
    out = Path(out) if out else diag / "outputs"
    out.mkdir(parents=True, exist_ok=True)
    o = options or SimOptions()
    rng = np.random.default_rng(o.seed)
    ext, ptype = FORMATS[fmt]
    written = []
    for i, name in enumerate(NAMES):
        src = diag / f"{name}.exr"
        if not src.is_file():
            raise LuttyError(f"{src} not found")
        report(progress, i / len(NAMES), f"rendering {name}")
        img, _ = load_image(src)
        dst = out / f"{name}{ext}"
        write_image(dst, box(img, o, rng), ptype)
        written.append(dst)
    report(progress, 1.0, "done")
    return written
