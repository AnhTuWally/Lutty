"""Image layout shared by the diagnostic generator and (later) the analyser / baker.

Coordinates are (x, y) with y going down, matching image rows.
Lattice index ordering is .cube order: red varies fastest, then green, then blue:

    index = r + g * N + b * N * N
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

import numpy as np

MARKER_SIZE = 32        # each corner marker is MARKER_SIZE x MARKER_SIZE
MARKER_MARGIN = 8       # distance from the canvas edge


# --------------------------------------------------------------------------- lattice

def lattice_coords(n: int, lo: float, hi: float) -> np.ndarray:
    """(N^3, 3) lattice in shaper coordinates, red fastest."""
    g = np.linspace(lo, hi, n, dtype=np.float64)
    b, gg, r = np.meshgrid(g, g, g, indexing="ij")
    return np.stack([r.ravel(), gg.ravel(), b.ravel()], axis=-1)


@dataclass
class TileLayout:
    """N tiles of N x N pixels, one tile per blue level, in a grid of cols x rows."""
    n: int
    cols: int
    rows: int
    x0: int
    y0: int

    @property
    def width(self) -> int:
        return self.cols * self.n

    @property
    def height(self) -> int:
        return self.rows * self.n

    def positions(self) -> tuple[np.ndarray, np.ndarray]:
        """(xs, ys) canvas pixel position of every lattice index."""
        n = self.n
        idx = np.arange(n ** 3)
        r = idx % n
        g = (idx // n) % n
        b = idx // (n * n)
        ty, tx = np.divmod(b, self.cols)
        return self.x0 + tx * n + r, self.y0 + ty * n + g

    def to_dict(self) -> dict:
        return asdict(self) | {"width": self.width, "height": self.height}


SAFE_INSET = MARKER_MARGIN * 2 + MARKER_SIZE + 8     # keep clear of the corner markers


def make_tile_layout(n: int, canvas_w: int, canvas_h: int, guard: int = 0) -> TileLayout | None:
    """Arrange N tiles of NxN to fit the canvas (any aspect ratio), centred.

    Picks the tile grid (cols x rows) that leaves the most room; None if nothing fits.
    """
    uw, uh = canvas_w - 2 * SAFE_INSET - 2 * guard, canvas_h - 2 * SAFE_INSET - 2 * guard
    best = None
    for cols in range(1, n + 1):
        rows = math.ceil(n / cols)
        w, h = cols * n, rows * n
        if w <= uw and h <= uh:
            score = max(w / uw, h / uh)
            if best is None or score < best[0]:
                best = (score, cols, rows)
    if best is None:
        return None
    _, cols, rows = best
    w, h = cols * n, rows * n
    return TileLayout(n, cols, rows, (canvas_w - w) // 2, (canvas_h - h) // 2)


def largest_lattice(canvas_w: int, canvas_h: int, guard: int = 0, start: int = 129) -> int:
    """Largest lattice size N whose N^3 tiles fit the canvas (0 if none)."""
    for n in range(start, 1, -1):
        if make_tile_layout(n, canvas_w, canvas_h, guard) is not None:
            return n
    return 0


# --------------------------------------------------------------------------- markers

# 2x2 quadrant patterns. Every marker has the bright quadrant top-left, so any flip or
# rotation changes what a corner looks like; the exact quadrant edges pin down shifts.
MARKER_PATTERNS = {
    "top_left": [[1, 0], [0, 0]],
    "top_right": [[1, 0], [0, 0]],
    "bottom_left": [[1, 0], [0, 0]],
    "bottom_right": [[1, 0], [0, 0]],
}


def marker_boxes(canvas_w: int, canvas_h: int) -> dict[str, tuple[int, int]]:
    s, m = MARKER_SIZE, MARKER_MARGIN
    return {
        "top_left": (m, m),
        "top_right": (canvas_w - m - s, m),
        "bottom_left": (m, canvas_h - m - s),
        "bottom_right": (canvas_w - m - s, canvas_h - m - s),
    }


def draw_markers(img: np.ndarray, lo_val: float, hi_val: float) -> dict:
    h, w = img.shape[:2]
    q = MARKER_SIZE // 2
    out = {}
    for name, (x, y) in marker_boxes(w, h).items():
        pat = MARKER_PATTERNS[name]
        for qy in range(2):
            for qx in range(2):
                v = hi_val if pat[qy][qx] else lo_val
                img[y + qy * q:y + (qy + 1) * q, x + qx * q:x + (qx + 1) * q] = v
        out[name] = {"x": x, "y": y, "size": MARKER_SIZE, "pattern": pat}
    return out


def boxes_overlap(a, b) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return ax < bx + bw and bx < ax + aw and ay < by + bh and by < ay + ah


def check_clear_of_markers(box, canvas_w: int, canvas_h: int, what: str):
    pad = MARKER_MARGIN
    for name, (mx, my) in marker_boxes(canvas_w, canvas_h).items():
        mbox = (mx - pad, my - pad, MARKER_SIZE + 2 * pad, MARKER_SIZE + 2 * pad)
        if boxes_overlap(box, mbox):
            raise ValueError(f"{what} overlaps the {name} marker - use a bigger --canvas")
    x, y, w, h = box
    if x < 0 or y < 0 or x + w > canvas_w or y + h > canvas_h:
        raise ValueError(f"{what} ({w}x{h}) does not fit in the {canvas_w}x{canvas_h} canvas")
