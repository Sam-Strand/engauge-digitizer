#!/usr/bin/env python3
"""Best-effort image heuristics to bootstrap an Engauge request.

These are deliberately simple (PIL only, no numpy):
  * find_plot_box  - locate the plot frame (long dark vertical/horizontal lines)
  * sample_colors  - pick the most common saturated curve colors inside the frame

They are a starting point for a fully automated pipeline and work well on clean,
synthetic or scanned line charts.  An LLM/vision step can refine the results.
"""

from __future__ import annotations

from collections import Counter
from typing import List, Optional, Tuple

try:
    from PIL import Image
except ImportError:  # pragma: no cover - PIL is the only dependency
    Image = None  # type: ignore

Box = Tuple[int, int, int, int]  # left, top, right, bottom (inclusive), original pixels


def _require_pil() -> None:
    if Image is None:
        raise RuntimeError("Pillow is required: pip install pillow")


def _downscaled(img, max_side: int = 900):
    w, h = img.size
    if max(w, h) <= max_side:
        return img, 1.0
    scale = max_side / float(max(w, h))
    return img.resize((max(1, int(w * scale)), max(1, int(h * scale)))), scale


def find_plot_box(image_path: str,
                  *,
                  dark_threshold: int = 110,
                  coverage: float = 0.55) -> Box:
    """Return the plot frame box (left, top, right, bottom) in original pixels.

    Looks for columns/rows whose dark-pixel fraction exceeds `coverage`, which are
    typically the axis frame lines of a chart.  Falls back to the full image.
    """
    _require_pil()
    img = Image.open(image_path).convert("RGB")
    small, scale = _downscaled(img)
    w, h = small.size
    gray = small.convert("L")
    px = gray.load()

    def dark(x: int, y: int) -> bool:
        return px[x, y] < dark_threshold

    col_dark = [0] * w
    row_dark = [0] * h
    for y in range(h):
        for x in range(w):
            if dark(x, y):
                col_dark[x] += 1
                row_dark[y] += 1

    strong_cols = [x for x in range(w) if col_dark[x] >= coverage * h]
    strong_rows = [y for y in range(h) if row_dark[y] >= coverage * w]

    if len(strong_cols) >= 2 and len(strong_rows) >= 2:
        left = min(strong_cols)
        right = max(strong_cols)
        top = min(strong_rows)
        bottom = max(strong_rows)
    else:
        left, top, right, bottom = 0, 0, w - 1, h - 1

    inv = 1.0 / scale if scale != 1.0 else 1.0
    L = int(round(left * inv))
    T = int(round(top * inv))
    R = int(round(right * inv))
    B = int(round(bottom * inv))
    return (L, T, R, B)


def sample_colors(image_path: str,
                  box: Box,
                  *,
                  max_colors: int = 5,
                  sat_threshold: float = 0.35,
                  hue_buckets: int = 12) -> List[List[int]]:
    """Return up to `max_colors` representative RGB colors of saturated curve pixels."""
    _require_pil()
    img = Image.open(image_path).convert("RGB")
    small, _ = _downscaled(img)
    sw, sh = small.size
    W, H = img.size

    L, T, R, B = box
    # Map original box to the downscaled image
    sx = sw / float(W) if W else 1.0
    sy = sh / float(H) if H else 1.0
    l = max(0, int(L * sx))
    t = max(0, int(T * sy))
    r = min(sw - 1, int(R * sx))
    b = min(sh - 1, int(B * sy))

    buckets: "Counter[int]" = Counter()
    reps: dict = {}
    px = small.load()

    for y in range(t, b + 1):
        for x in range(l, r + 1):
            rr, gg, bb = px[x, y]
            h, s, v = _rgb_to_hsv(rr, gg, bb)
            if s < sat_threshold or v < 0.15 or v > 0.97:
                continue
            key = int(h * hue_buckets) % hue_buckets
            buckets[key] += 1
            reps.setdefault(key, (rr, gg, bb))

    colors = []
    for key, _count in buckets.most_common(max_colors):
        colors.append(list(reps[key]))
    return colors


def _rgb_to_hsv(r: int, g: int, b: int) -> Tuple[float, float, float]:
    r_, g_, b_ = r / 255.0, g / 255.0, b / 255.0
    mx = max(r_, g_, b_)
    mn = min(r_, g_, b_)
    d = mx - mn
    v = mx
    s = 0.0 if mx == 0.0 else d / mx
    if d == 0.0:
        h = 0.0
    elif mx == r_:
        h = ((g_ - b_) / d) % 6.0
    elif mx == g_:
        h = (b_ - r_) / d + 2.0
    else:
        h = (r_ - g_) / d + 4.0
    h /= 6.0
    return h, s, v
