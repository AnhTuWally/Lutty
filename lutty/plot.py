"""Tiny dependency-free line plots rendered with numpy + OIIO text."""

from __future__ import annotations

import numpy as np
import OpenImageIO as oiio

PW, PH, ML, MR, MT, MB = 640, 380, 56, 16, 34, 40     # panel size and margins
BG, AXIS, GRID = (0.09, 0.09, 0.10), (0.55, 0.55, 0.55), (0.2, 0.2, 0.21)
CH = {"R": (0.95, 0.30, 0.30), "G": (0.35, 0.85, 0.35), "B": (0.40, 0.55, 1.0)}


def _line(img, x, y, color, x_off, y_off):
    for i in range(len(x) - 1):
        n = int(max(abs(x[i + 1] - x[i]), abs(y[i + 1] - y[i]))) + 1
        xs = np.round(np.linspace(x[i], x[i + 1], n)).astype(int) + x_off
        ys = np.round(np.linspace(y[i], y[i + 1], n)).astype(int) + y_off
        ok = (xs >= 0) & (xs < img.shape[1]) & (ys >= 0) & (ys < img.shape[0])
        img[ys[ok], xs[ok]] = color
        img[np.clip(ys[ok] + 1, 0, img.shape[0] - 1), xs[ok]] = color   # 2px thick


def panel(img, ox, oy, title, u, series, lo, hi, y_max, texts):
    """series: list of (values, color). Draws one panel at (ox, oy)."""
    w, h = PW - ML - MR, PH - MT - MB
    x0, y0 = ox + ML, oy + MT
    img[y0:y0 + h, x0:x0 + w] = BG
    for frac in (0.25, 0.5, 0.75, 1.0):
        yy = y0 + h - int(round(frac / y_max * h))
        if y0 <= yy < y0 + h:
            img[yy, x0:x0 + w] = GRID
        texts.append((ox + 6, yy + 4, f"{frac:.2f}", 11, AXIS))
    sx = lambda v: (v - u[0]) / (u[-1] - u[0]) * (w - 1)
    for edge in (lo, hi):
        xx = x0 + int(round(sx(edge)))
        img[y0:y0 + h:4, xx] = AXIS
    img[y0 + h, x0:x0 + w] = AXIS
    img[y0:y0 + h, x0] = AXIS
    for vals, color in series:
        y = h - 1 - np.clip(vals / y_max, 0, 1) * (h - 1)
        _line(img, sx(u), y, color, x0, y0)
    texts.append((x0, oy + 22, title, 15, (0.92, 0.92, 0.92)))
    texts.append((x0, y0 + h + 16, f"u={u[0]:.2f}", 11, AXIS))
    texts.append((x0 + w - 60, y0 + h + 16, f"u={u[-1]:.2f}", 11, AXIS))
    texts.append((x0 + int(sx(lo)) + 3, y0 + 14, "domain", 11, AXIS))


def ramps_plot(path, manifest, ramp_rows: dict):
    r = manifest["ramps"]
    lo, hi = manifest["domain"]["lo"], manifest["domain"]["hi"]
    u = np.linspace(r["u_start"], r["u_end"], r["samples"])
    y_max = max(1.0, max(float(v.max()) for v in ramp_rows.values()) * 1.02)
    img = np.zeros((PH * 2 + 30, PW * 2, 3), np.float32)
    img[:] = (0.05, 0.05, 0.055)
    texts = []

    neutral = ramp_rows[0]
    panel(img, 0, 30, "Neutral ramp: output R, G, B", u,
          [(neutral[:, i], CH[c]) for i, c in enumerate("RGB")], lo, hi, y_max, texts)
    for k, ch in enumerate("RGB"):
        ci = "RGB".index(ch)
        series = []
        bands = [b for b in r["bands"] if b["channel"] == ch]
        for j, b in enumerate(bands):
            shade = 0.45 + 0.275 * j
            series += [(ramp_rows[b["index"]][:, o], tuple(0.35 + 0.1 * j for _ in range(3)))
                       for o in range(3) if o != ci]
            series.append((ramp_rows[b["index"]][:, ci], tuple(c * shade for c in CH[ch])))
        pos = [(PW, 30), (0, PH + 30), (PW, PH + 30)][k]
        panel(img, *pos, f"{ch} ramp, others at min/grey/75%  (grey = other channels)",
              u, series, lo, hi, y_max, texts)

    buf = oiio.ImageBuf(img)
    texts.insert(0, (12, 20, "lutty - black-box response along ramps "
                     "(x: input shaper coordinate u, y: output value)", 15, (0.95, 0.95, 0.95)))
    for x, y, s, size, col in texts:
        # OIIO needs a font; on systems without one, keep the plot and skip the labels.
        if not oiio.ImageBufAlgo.render_text(buf, int(x), int(y), s, size, "", col):
            break
    srgb = np.clip(np.asarray(buf.get_pixels(oiio.FLOAT)), 0, 1)
    out = oiio.ImageBuf(srgb.astype(np.float32))
    out.write(str(path), oiio.UINT8)
