"""Per-file checks for a black-box render, run as soon as it arrives (before analysis).

    from lutty.checks import check_output
    c = check_output("outputs/01_lattice.png", manifest, "01_lattice")
    c.status    # "ok" | "warn" | "fail"
    c.messages  # human-readable findings
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np

from .analysis import _check_marker
from .errors import LuttyError
from .identify import check_slot
from .images import load_image
from .layout import MARKER_PATTERNS, marker_boxes

OK, WARN, FAIL = "ok", "warn", "fail"
_RANK = {OK: 0, WARN: 1, FAIL: 2}


@dataclass
class OutputCheck:
    slot: str
    path: Path
    status: str = OK
    messages: list[str] = field(default_factory=list)
    items: list[tuple[str, str]] = field(default_factory=list)   # (status, message)
    info: dict = field(default_factory=dict)
    thumbnail: Optional[np.ndarray] = None      # small uint8 RGB preview of the render

    def add(self, status: str, message: str):
        self.messages.append(message)
        self.items.append((status, message))
        if _RANK[status] > _RANK[self.status]:
            self.status = status


def _thumbnail(img: np.ndarray, max_width: int = 360) -> np.ndarray:
    step = max(1, img.shape[1] // max_width)
    small = np.clip(img[::step, ::step], 0, 1)
    return np.ascontiguousarray(np.round(small * 255).astype(np.uint8))


def check_output(path: Path | str, manifest: dict, slot: str,
                 thumbnail: bool = True) -> OutputCheck:
    """Load a render and check it is usable as the output for diagnostic image ``slot``."""
    path = Path(path)
    c = OutputCheck(slot, path)
    try:
        img, info = load_image(path)
    except IOError as e:
        c.add(FAIL, f"cannot read the file: {e}")
        return c
    except Exception as e:                          # truncated / still being written
        c.add(FAIL, f"cannot read the file (still being written?): {e}")
        return c
    c.info = info
    if thumbnail:
        c.thumbnail = _thumbnail(img)

    w, h = manifest["canvas"]["width"], manifest["canvas"]["height"]
    if (img.shape[1], img.shape[0]) != (w, h):
        c.add(FAIL, f"size {img.shape[1]}×{img.shape[0]}, expected {w}×{h} - check the "
                    "project / render resolution and any reformat or scaling")
        return c

    if info["kind"] == "integer" and info["bits"] <= 8:
        c.add(WARN, f"{info['bits']}-bit file: usable for diagnostics, but render 16-bit PNG/TIFF "
                    "or EXR for the final bake")
    if info["kind"] == "integer" and info["format"] in ("jpg", "jpeg"):
        c.add(FAIL, "JPEG is lossy: compression artefacts will look like spatial operations - "
                    "render PNG, TIFF or EXR")

    markers = manifest.get("markers") or {}
    boxes = {k: (v["x"], v["y"]) for k, v in markers.items()} or marker_boxes(w, h)
    patterns = {k: v["pattern"] for k, v in markers.items()} or MARKER_PATTERNS
    problems = [f"{corner}: {p}" for corner, (x, y) in boxes.items()
                if (p := _check_marker(img, x, y, patterns[corner]))]
    if problems:
        c.add(FAIL, "corner markers wrong (" + "; ".join(problems) + ") - the image is "
                    "flipped, shifted, cropped or rescaled")
        return c

    ok, msg = check_slot(img, manifest, slot)
    if not ok:
        c.add(FAIL, f"{msg} - wrong file for this slot?")
    peak = float(img.max())
    if peak <= 0.0:
        c.add(FAIL, "the image is completely black")
    elif info["kind"] != "integer" and peak > 1.5:
        c.add(WARN, f"values up to {peak:.3g}: this does not look like display-referred output "
                    "(is the output transform applied?)")
    if not c.messages:
        c.messages.append("looks right")
        c.items.append((OK, "looks right"))
    return c


def same_file(a: Path, b: Path) -> bool:
    try:
        return a.resolve() == b.resolve() or a.samefile(b)
    except OSError:
        return False


def suggest_slots(paths: list[Path], manifest: dict, taken: set[str] = frozenset()) -> dict[str, Path]:
    """Assign dropped files to slots: by file name first, then by recognising the image.

    01 and 02 look identical; recognised lattice renders fill 01 first, then 02.
    """
    from .diag import NAMES
    from .identify import identify
    out: dict[str, Path] = {}
    rest = []
    for p in paths:
        p = Path(p)
        slot = next((n for n in NAMES if p.name.lower().startswith(n.lower())), None)
        if slot and slot not in out:
            out[slot] = p
        else:
            rest.append(p)
    for p in rest:
        try:
            img, _ = load_image(p)
        except Exception:
            continue
        cands, _ = identify(img, manifest)
        slot = next((c for c in cands if c not in out and c not in taken), None)
        if slot:
            out[slot] = p
    return out
