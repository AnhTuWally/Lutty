"""Review a baked LUT on your own before/after frames (library API).

"Before" is a frame in the LUT's input space (e.g. an ACEScg EXR); "after" is the black box's
render of that frame. For each pair the LUT is applied to the before frame and compared with
the after frame, in 10-bit code values. Writes the LUT results, difference heatmaps, a
review.json and a self-contained HTML report you can send to someone.

    from lutty import lut, review
    pairs, _, _ = review.pair_folders("frames/acescg", "frames/box")
    res = review.run(lut.load("bake/acescg_to_rec709_33.cube"), pairs, "review/v1")
    review.write_html(res, "review/v1/review.html")
"""

from __future__ import annotations

import base64
import html
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import numpy as np

from . import __version__
from . import analysis as A
from .diag import Progress
from .errors import LuttyError, report
from .images import READ_EXTENSIONS, load_image, write_image
from .inspect import heatmap, to_display
from .lut import Lut

THUMB_WIDTH = 480
DEFAULT_HEAT = 8.0             # codes shown white in the heatmaps
BEFORE_WORDS = {"before", "src", "source", "in", "input", "orig", "original", "plate", "acescg",
                "linear", "lin"}
AFTER_WORDS = {"after", "box", "render", "rendered", "out", "output", "result", "display"}
NEUTRAL_WORDS = BEFORE_WORDS | AFTER_WORDS | {"lut", "graded", "ref", "reference"}


@dataclass
class Pair:
    before: Path
    after: Path
    name: str = ""
    guessed: bool = False      # which file is "before" was guessed (swap if wrong)

    def __post_init__(self):
        self.before, self.after = Path(self.before), Path(self.after)
        if not self.name:
            self.name = match_key(self.before.stem) or self.before.stem

    def to_dict(self) -> dict:
        return {"before": str(self.before), "after": str(self.after), "name": self.name}

    @classmethod
    def from_dict(cls, d: dict) -> "Pair":
        return cls(d["before"], d["after"], d.get("name", ""))


# --------------------------------------------------------------------------- pairing

def _tokens(stem: str) -> list[str]:
    return [t for t in re.split(r"[._\-\s]+", stem.lower()) if t]


def match_key(stem: str) -> str:
    """Name two versions of the same frame share: 'shot010_before.0001' and
    'shot010_box.0001' both give 'shot010_0001' (frame numbers are kept)."""
    tokens = _tokens(stem)
    kept = [t for t in tokens if t not in NEUTRAL_WORDS]
    return "_".join(kept) if kept else (tokens[0] if tokens else "")


def _images(folder: Path) -> list[Path]:
    if not folder.is_dir():
        raise LuttyError(f"{folder} is not a folder")
    rank = {e: i for i, e in enumerate(READ_EXTENSIONS)}
    files = [p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in rank]
    return sorted(files, key=lambda p: (p.name.lower(), rank[p.suffix.lower()]))


def pair_folders(before_dir, after_dir) -> tuple[list[Pair], list[Path], list[Path]]:
    """Match frames of two folders by name. Returns (pairs, unmatched before, unmatched after)."""
    def index(folder):
        rank = {e: i for i, e in enumerate(READ_EXTENSIONS)}
        out: dict[str, Path] = {}
        for p in _images(Path(folder)):
            k = match_key(p.stem) or p.stem.lower()
            if k not in out or rank[p.suffix.lower()] < rank[out[k].suffix.lower()]:
                out[k] = p                     # same frame twice: prefer EXR, TIFF, PNG...
        return out
    b, a = index(before_dir), index(after_dir)
    pairs = [Pair(b[k], a[k], k) for k in sorted(b) if k in a]
    return (pairs, [b[k] for k in sorted(b) if k not in a],
            [a[k] for k in sorted(a) if k not in b])


def _side(p: Path) -> int:
    """+1 looks like a before frame, -1 like an after frame, 0 no idea."""
    t = set(_tokens(p.stem))
    return (1 if t & BEFORE_WORDS else 0) - (1 if t & AFTER_WORDS else 0)


def order_pair(a: Path, b: Path) -> Pair:
    """Which of two files is the before frame? Names first (before/src/plate vs after/box/
    render...), then EXR (scene-linear source) vs anything else; else a guess."""
    a, b = Path(a), Path(b)
    sa, sb = _side(a), _side(b)
    if sa != sb:
        return Pair(a, b) if sa > sb else Pair(b, a)
    ea, eb = a.suffix.lower() == ".exr", b.suffix.lower() == ".exr"
    if ea != eb:
        return Pair(a, b) if ea else Pair(b, a)
    return Pair(a, b, guessed=True)


def pair_files(paths) -> tuple[list[Pair], list[Path]]:
    """Pair a loose list of files (e.g. dropped on the app) by name. Returns (pairs, leftovers)."""
    paths = [Path(p) for p in paths if Path(p).suffix.lower() in READ_EXTENSIONS]
    if len(paths) == 2:
        return [order_pair(*paths)], []
    groups: dict[str, list[Path]] = {}
    for p in paths:
        groups.setdefault(match_key(p.stem) or p.stem.lower(), []).append(p)
    pairs, left = [], []
    for k in sorted(groups):
        g = groups[k]
        if len(g) == 2:
            pr = order_pair(*g)
            pr.name = k
            pairs.append(pr)
        else:
            left += g
    return pairs, left


# --------------------------------------------------------------------------- review

def level_of(d: dict) -> str:
    if d["p99_codes"] <= 1 and d["over_4_codes"] < 0.001:
        return "ok"
    return "warn" if d["p99_codes"] <= 4 else "fail"


def _thumb(rgb8: np.ndarray, width: int = THUMB_WIDTH) -> np.ndarray:
    k = max(1, int(np.ceil(rgb8.shape[1] / width)))
    h, w = rgb8.shape[0] // k * k, rgb8.shape[1] // k * k
    if k == 1:
        return rgb8
    x = rgb8[:h, :w].astype(np.float32).reshape(h // k, k, w // k, k, 3).mean(axis=(1, 3))
    return np.round(x).astype(np.uint8)


def _write_png8(path: Path, rgb8: np.ndarray):
    write_image(path, rgb8.astype(np.float32) / 255.0, "uint8")


def review_pair(lut: Lut, pair: Pair, out_dir: Path, heat_codes: float = DEFAULT_HEAT) -> dict:
    """Compare LUT(before) with after; write <name>_lut.exr, <name>_diff.png and thumbnails."""
    row = {"name": pair.name, "before": str(pair.before), "after": str(pair.after)}
    try:
        before, _ = load_image(pair.before)
        after, ainfo = load_image(pair.after)
    except IOError as e:
        return row | {"error": str(e)}
    if before.shape != after.shape:
        return row | {"error": f"sizes differ: before {before.shape[1]}x{before.shape[0]}, "
                               f"after {after.shape[1]}x{after.shape[0]}"}
    res = lut.apply(before)
    e = np.abs(res.astype(np.float64) - after).max(axis=2)
    from .bake import _stats
    d = _stats(e.ravel()) | {"over_1_code": float(np.mean(e > 1 / A.CODES)),
                             "over_4_codes": float(np.mean(e > 4 / A.CODES))}
    y, x = np.unravel_index(int(np.argmax(e)), e.shape)
    d["worst_xy"] = [int(x), int(y)]
    d["size"] = [int(e.shape[1]), int(e.shape[0])]
    if ainfo["kind"] == "integer" and ainfo["bits"] <= 8:
        d["note"] = "8-bit render: up to ~2 codes of the difference is rounding"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "thumbs").mkdir(exist_ok=True)
    files = {"lut": out_dir / f"{pair.name}_lut.exr", "diff": out_dir / f"{pair.name}_diff.png"}
    write_image(files["lut"], res, "float")
    heat = heatmap(e, heat_codes)
    _write_png8(files["diff"], heat)
    before_view = "srgb" if lut.shaper == "acescct" else "raw"
    thumbs = {"before": to_display(before, before_view), "after": to_display(after),
              "lut": to_display(res), "diff": heat}
    for k, img in thumbs.items():
        p = out_dir / "thumbs" / f"{pair.name}_{k}.png"
        _write_png8(p, _thumb(img))
        files[f"thumb_{k}"] = p
    return row | {"stats": d, "level": level_of(d), "files": {k: str(v) for k, v in files.items()}}


def unique_names(pairs: list[Pair]) -> list[Pair]:
    seen: dict[str, int] = {}
    for p in pairs:
        base = re.sub(r"[^\w.\-]+", "_", p.name) or "frame"
        n = seen.get(base, 0)
        seen[base] = n + 1
        p.name = base if n == 0 else f"{base}_{n + 1}"
    return pairs


def run(lut: Lut, pairs: list[Pair], out_dir: Path | str, heat_codes: float = DEFAULT_HEAT,
        lut_path: Path | str | None = None, progress: Progress = None) -> dict:
    if not pairs:
        raise LuttyError("no before/after pairs to review")
    out = Path(out_dir)
    pairs = unique_names([Pair(p.before, p.after, p.name) for p in pairs])
    rows = []
    for i, p in enumerate(pairs):
        report(progress, i / len(pairs), f"reviewing {p.name}")
        rows.append(review_pair(lut, p, out, heat_codes))
    ok = [r for r in rows if "stats" in r]
    order = {"ok": 0, "warn": 1, "fail": 2}
    level = max((r["level"] for r in ok), key=order.get, default="fail")
    counts = {k: sum(r.get("level") == k for r in ok) for k in order}
    errors = len(rows) - len(ok)
    worst = max(ok, key=lambda r: r["stats"]["p99_codes"], default=None)
    summary = (f"{len(rows)} pair(s): {counts['ok']} ✓ match, {counts['warn']} ⚠ small "
               f"differences, {counts['fail']} ✗ visible differences"
               + (f", {errors} could not be compared" if errors else "")
               + (f". Worst: {worst['name']} (max {worst['stats']['max_codes']:.1f}, p99 "
                  f"{worst['stats']['p99_codes']:.2f} codes)." if worst else "."))
    result = {"tool": "lutty_review", "lutty_version": __version__,
              "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "lut": {"path": str(lut_path) if lut_path else None, "title": lut.title,
                      "describe": lut.describe(), "shaper": lut.shaper,
                      "domain": list(lut.domain)},
              "heat_codes": heat_codes, "level": level if ok else "fail", "summary": summary,
              "pairs": rows, "out_dir": str(out)}
    try:
        out.mkdir(parents=True, exist_ok=True)
        (out / "review.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    except OSError as e:
        raise LuttyError(f"cannot write the review to {out}: {e}") from None
    report(progress, 1.0, "done")
    return result


# --------------------------------------------------------------------------- report

def _img_tag(path: Optional[str], alt: str) -> str:
    try:
        data = base64.b64encode(Path(path).read_bytes()).decode("ascii")
    except (OSError, TypeError):
        return f"<div class=missing>{html.escape(alt)}: missing</div>"
    return f'<img alt="{html.escape(alt)}" src="data:image/png;base64,{data}">'


def write_html(result: dict, path: Path | str, title: str = "Lutty LUT review") -> Path:
    """A single self-contained HTML file (images embedded): easy to send or attach."""
    col = {"ok": "#3fb96b", "warn": "#e6a23c", "fail": "#ef5b5b"}
    sym = {"ok": "✓", "warn": "⚠", "fail": "✗"}
    lut = result["lut"]
    rows = []
    for r in result["pairs"]:
        name = html.escape(r["name"])
        if "error" in r:
            rows.append(f"<section><h2>{name}</h2><p class=err>✗ {html.escape(r['error'])}</p>"
                        f"<p class=small>{html.escape(r['before'])}<br>"
                        f"{html.escape(r['after'])}</p></section>")
            continue
        s, f = r["stats"], r["files"]
        c = col[r["level"]]
        rows.append(
            f"<section><h2 style='color:{c}'>{sym[r['level']]} {name}</h2>"
            f"<p><b>LUT vs box:</b> max {s['max_codes']:.2f}, p99 {s['p99_codes']:.2f}, "
            f"rms {s['rms_codes']:.2f} codes · {s['over_1_code'] * 100:.2f}% of pixels differ "
            f"by more than 1 code, {s['over_4_codes'] * 100:.2f}% by more than 4 · worst at "
            f"x {s['worst_xy'][0]}, y {s['worst_xy'][1]}"
            + (f" · {html.escape(s['note'])}" if s.get("note") else "") + "</p>"
            "<div class=grid>"
            + "".join(f"<figure>{_img_tag(f.get('thumb_' + k), label)}<figcaption>{label}"
                      f"</figcaption></figure>"
                      for k, label in (("before", "Before (input)"), ("after", "After (black box)"),
                                       ("lut", "Baked LUT"),
                                       ("diff", f"|box − LUT| (white = "
                                                f"{result['heat_codes']:g} codes)")))
            + "</div>"
            f"<p class=small>{html.escape(r['before'])}<br>{html.escape(r['after'])}</p>"
            "</section>")
    doc = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>
body {{ background:#1e1f22; color:#ddd; font:14px/1.45 system-ui,sans-serif; margin:24px; }}
h1 {{ margin:0 0 4px; }} h2 {{ margin:0 0 6px; font-size:17px; }}
section {{ border:1px solid #3a3b40; border-radius:8px; padding:14px; margin:14px 0; }}
.grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(220px,1fr)); gap:10px; }}
figure {{ margin:0; }} img {{ width:100%; image-rendering:pixelated; border-radius:4px; }}
figcaption, .small {{ color:#999; font-size:12px; }} .err {{ color:#ef5b5b; }}
.summary {{ border-left:4px solid {col.get(result['level'], '#999')}; padding:6px 12px; }}
</style></head><body>
<h1>{html.escape(title)}</h1>
<p class=small>{html.escape(result['created'])} · Lutty {html.escape(result['lutty_version'])}</p>
<p class=summary>{html.escape(result['summary'])}</p>
<p>LUT: <b>{html.escape(Path(lut['path']).name if lut['path'] else lut['title'] or 'LUT')}</b>
 · {html.escape(lut['describe'])} · input {'ACEScct-encoded' if lut['shaper'] == 'acescct'
                                            else 'code values'}.
 Differences are in 10-bit code values (1 code = 1/1023).</p>
{''.join(rows)}
</body></html>
"""
    path = Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(doc, encoding="utf-8")
    except OSError as e:
        raise LuttyError(f"cannot write {path}: {e}") from None
    return path


def load(path: Path | str) -> Optional[dict]:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
