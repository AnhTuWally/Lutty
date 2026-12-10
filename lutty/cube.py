"""Write Resolve/Adobe-style .cube files."""

from __future__ import annotations

import numpy as np


def write_cube_3d(path, lut: np.ndarray, title: str, comments: list[str] = (),
                  domain: tuple[float, float] = (0.0, 1.0)):
    """lut: (N,N,N,3) indexed [b,g,r]; written red-fastest as .cube requires."""
    n = lut.shape[0]
    lines = [f"# {c}" for c in comments]
    lines += [f'TITLE "{title}"', f"LUT_3D_SIZE {n}"]
    if tuple(domain) != (0.0, 1.0):
        lo, hi = domain
        lines += [f"DOMAIN_MIN {lo:.6f} {lo:.6f} {lo:.6f}", f"DOMAIN_MAX {hi:.6f} {hi:.6f} {hi:.6f}"]
    body = "\n".join(f"{r:.6f} {g:.6f} {b:.6f}" for r, g, b in lut.reshape(-1, 3))
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n" + body + "\n")
