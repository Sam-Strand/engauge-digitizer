#!/usr/bin/env python3
"""Structure-guided digitization.

On charts with a dense grid and many close, monochrome lines the color-based
Segment Fill fails: it follows the grid/text instead of the data lines.  This
module uses a *structure* (frame, axis ranges, and a coarse polyline per line)
that an LLM — or a human — provides, then:

  1. converts fractional coordinates to pixels,
  2. snaps every point to the darkest nearby pixel (the actual ink),
  3. densifies the polyline,
  4. builds an Engauge request that adds those points in "manual" mode
     (`kind:"none"` + `addPointsScreen`), so no grid-following happens.

Structure JSON
--------------
    {
      "frame_frac":  [l, t, r, b],          // plot/axis box, fractions 0..1
      "x_range":     [x_min, x_max],
      "y_range":     [y_min, y_max],
      "converge_frac": [x, y],              // optional shared end point
      "lines": [
        {"label": "1.0", "points_frac": [[fx, fy], ...]},   // along the line
        {"label": "0.9", "start_frac": [fx, fy]}            // uses converge_frac
      ]
    }
"""

from __future__ import annotations

import base64
import json
import math
import os
import sys
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None  # type: ignore

Point = Tuple[float, float]


# --------------------------------------------------------------------------- structure

def _require_pil() -> None:
    if Image is None:
        raise RuntimeError("Pillow is required: pip install pillow")


def load_structure(data: Any) -> Dict[str, Any]:
    if isinstance(data, dict):
        return data
    with open(data, "r", encoding="utf-8") as fh:
        return json.load(fh)


def structure_from_llm(model: str, host: str, image_path: str) -> Optional[Dict[str, Any]]:
    """Ask a vision model for the frame/ranges/line polylines as JSON."""
    try:
        with open(image_path, "rb") as fh:
            b64 = base64.b64encode(fh.read()).decode("ascii")
    except OSError:
        return None

    prompt = (
        "You are digitizing a chart. Reply with STRICT JSON only, no prose:\n"
        '{"frame_frac":[l,t,r,b],'
        '"x_range":[xmin,xmax],"y_range":[ymin,ymax],'
        '"converge_frac":[x,y],'
        '"lines":[{"label":"<text near the line>","points_frac":[[fx,fy],...]}]}\n'
        "frame_frac = the PLOT AREA (the axis box) as fractions of image width/height (0..1). "
        "x_range/y_range = numeric labels at the box edges. "
        "points_frac = 2-3 points ALONG each data line (fractions of width/height), "
        "listed once per line (do not duplicate). converge_frac optional if all lines meet."
    )
    payload = {
        "model": model,
        "stream": False,
        "messages": [{"role": "user", "content": prompt, "images": [b64]}],
    }
    req = urllib.request.Request(
        host.rstrip("/") + "/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            body = json.load(resp)
    except Exception as exc:  # noqa: BLE001
        print(f"    [ollama] request failed: {exc}", file=sys.stderr)
        return None

    text = (body.get("message") or {}).get("content", "")
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < 0:
        return None
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None


# --------------------------------------------------------------------------- geometry

def resolve_frame_px(struct: Dict[str, Any], w: int, h: int,
                     fallback: Optional[Tuple[int, int, int, int]] = None) -> Tuple[int, int, int, int]:
    if isinstance(struct.get("frame_px"), list) and len(struct["frame_px"]) == 4:
        return tuple(int(round(v)) for v in struct["frame_px"])  # type: ignore[return-value]
    if isinstance(struct.get("frame_frac"), list) and len(struct["frame_frac"]) == 4:
        f = struct["frame_frac"]
        return (int(round(f[0] * w)), int(round(f[1] * h)),
                int(round(f[2] * w)), int(round(f[3] * h)))
    if fallback is not None:
        return fallback
    return (0, 0, w - 1, h - 1)


def densify(points: List[Point], step: float) -> List[Point]:
    if len(points) < 2 or step <= 0:
        return list(points)
    out: List[Point] = [points[0]]
    for a, b in zip(points, points[1:]):
        d = math.hypot(b[0] - a[0], b[1] - a[1])
        n = max(1, int(d // step))
        for i in range(1, n + 1):
            t = i / n
            out.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
    return out


def snap_to_ink(gray, points: List[Point], window: int = 6) -> List[Tuple[int, int]]:
    """Move each point to the darkest pixel within +/-window (prefers dark, then near)."""
    W, H = gray.size
    px = gray.load()
    snapped: List[Tuple[int, int]] = []
    for x, y in points:
        xi, yi = int(round(x)), int(round(y))
        xi = min(max(xi, 0), W - 1)
        yi = min(max(yi, 0), H - 1)
        best = (xi, yi)
        best_key = (px[xi, yi], 0)
        for yy in range(max(0, yi - window), min(H, yi + window + 1)):
            for xx in range(max(0, xi - window), min(W, xi + window + 1)):
                key = (px[xx, yy], (xx - xi) ** 2 + (yy - yi) ** 2)
                if key < best_key:
                    best_key = key
                    best = (xx, yy)
        snapped.append(best)
    return snapped


# --------------------------------------------------------------------------- request

def build_guided_request(image_path: str,
                         struct: Dict[str, Any],
                         dig_path: str,
                         xlsx_path: str,
                         point_separation: float = 20.0,
                         snap_window: int = 6,
                         fallback_frame: Optional[Tuple[int, int, int, int]] = None) -> Tuple[Dict[str, Any], Dict[str, int]]:
    _require_pil()
    img = Image.open(image_path)
    W, H = img.size
    gray = img.convert("L")

    frame = resolve_frame_px(struct, W, H, fallback_frame)
    l, t, r, b = frame

    x_min, x_max = struct.get("x_range", [0, 1])
    y_min, y_max = struct.get("y_range", [0, 1])

    axes = [
        {"screen": [l, b], "graph": [x_min, y_min]},
        {"screen": [r, b], "graph": [x_max, y_min]},
        {"screen": [l, t], "graph": [x_min, y_max]},
    ]

    converge_px = None
    if isinstance(struct.get("converge_frac"), list) and len(struct["converge_frac"]) == 2:
        cx, cy = struct["converge_frac"]
        converge_px = (cx * W, cy * H)

    curves = []
    stats: Dict[str, int] = {}
    for i, line in enumerate(struct.get("lines", [])):
        pts: List[Point] = []
        if isinstance(line.get("points_frac"), list) and line["points_frac"]:
            pts = [(float(f[0]) * W, float(f[1]) * H)
                   for f in line["points_frac"] if isinstance(f, list) and len(f) == 2]
        elif isinstance(line.get("start_frac"), list) and len(line["start_frac"]) == 2 and converge_px:
            sx, sy = line["start_frac"]
            pts = [(sx * W, sy * H), converge_px]
        elif isinstance(line.get("points_px"), list) and line["points_px"]:
            pts = [(float(p[0]), float(p[1])) for p in line["points_px"]
                   if isinstance(p, list) and len(p) == 2]

        if len(pts) < 2:
            continue

        dense = densify(pts, point_separation)
        snapped = snap_to_ink(gray, dense, snap_window)

        name = str(line.get("label") or f"curve{i + 1}")
        curves.append({
            "name": name,
            "kind": "none",                      # do NOT run segment fill
            "addPointsScreen": [[int(x), int(y)] for x, y in snapped],
            "includePoints": True,
        })
        stats[name] = len(snapped)

    request = {
        "image": os.path.abspath(image_path),
        "axesRequired": 3,
        "frame": [l, t, r, b],
        "removeNearEdges": 0,
        "axes": axes,
        "curves": curves,
        "export": os.path.abspath(xlsx_path),
        "saveDig": os.path.abspath(dig_path),
    }
    return request, stats
