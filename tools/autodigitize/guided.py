#!/usr/bin/env python3
"""Structure-guided digitization with magnetic ink tracing.

On charts with a dense grid and many close, monochrome lines the color-based
Segment Fill fails (it follows the grid/text).  Instead of trusting an LLM for
every pixel, we ask for a *minimal structure* — the plot frame, the axis ranges,
and 1-2 anchor points per data line (e.g. its start near the label and a shared
convergence point).  Then we:

  1. trace each line magnetically: walk from anchor to anchor, and at every step
     pull sideways toward the darkest nearby pixel (the actual ink);
  2. validate: measure how much of the traced path lies on dark ink, and drop
     lines that are not really on a curve (this rejects hallucinated lines);
  3. densify to a chosen spacing and hand the points to Engauge in manual mode
     (`kind:"none"` + `addPointsScreen`) — no grid-following, original image kept.

Structure JSON
--------------
    {
      "frame_frac":   [l, t, r, b],          // plot/axis box, fractions 0..1
      "x_range":      [x_min, x_max],
      "y_range":      [y_min, y_max],
      "converge_frac": [x, y],               // optional shared end point
      "min_coverage": 0.5,                   // optional per-file threshold
      "lines": [
        {"label": "1.0", "start_frac": [fx, fy]},              // start -> converge
        {"label": "0.9", "points_frac": [[fx, fy], [fx, fy]]}  // traced through anchors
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

import numpy as np
from PIL import Image

Point = Tuple[float, float]


# --------------------------------------------------------------------------- structure

def load_structure(data: Any) -> Dict[str, Any]:
    if isinstance(data, dict):
        return data
    with open(data, "r", encoding="utf-8") as fh:
        return json.load(fh)


def structure_from_llm(model: str, host: str, image_path: str) -> Optional[Dict[str, Any]]:
    """Ask a vision model for the frame/ranges and 1-2 anchors per line as JSON."""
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
        '"lines":[{"label":"<text near the line>","start_frac":[fx,fy]}]}\n'
        "frame_frac = the PLOT AREA (the axis box) as fractions of image width/height (0..1). "
        "x_range/y_range = numeric labels at the box edges. "
        "start_frac = ONE point near where each data line begins (fraction of width/height); "
        "the line is traced to converge_frac automatically. List each line once by its label. "
        "Do NOT invent many points; just the starting point per line."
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


def trace_ink(gray: np.ndarray,
              p0: Point,
              p1: Point,
              step: float = 3.0,
              window: int = 5) -> List[Point]:
    """Walk p0 -> p1, pulling toward the darkest nearby pixel at each step."""
    h, w = gray.shape
    cur = np.array(p0, dtype=float)
    target = np.array(p1, dtype=float)
    path: List[Point] = [(float(cur[0]), float(cur[1]))]
    offs = np.arange(-window, window + 0.5, 1.0)

    for _ in range(20000):
        d = target - cur
        length = float(np.hypot(d[0], d[1]))
        if length <= step:
            path.append((float(target[0]), float(target[1])))
            break
        dirv = d / length
        nxt = cur + dirv * step
        perp = np.array([-dirv[1], dirv[0]])
        best = nxt
        best_val = 256.0
        for o in offs:
            q = nxt + perp * o
            xi, yi = int(round(q[0])), int(round(q[1]))
            if 0 <= xi < w and 0 <= yi < h and gray[yi, xi] < best_val:
                best_val = float(gray[yi, xi])
                best = q
        cur = best
        path.append((float(cur[0]), float(cur[1])))
    return path


def path_coverage(gray: np.ndarray, path: List[Point], thr: int = 110) -> float:
    if not path:
        return 0.0
    h, w = gray.shape
    vals = []
    for x, y in path:
        xi, yi = int(round(x)), int(round(y))
        if 0 <= xi < w and 0 <= yi < h:
            vals.append(gray[yi, xi])
    if not vals:
        return 0.0
    arr = np.asarray(vals)
    return float((arr < thr).mean())


def decimate(path: List[Point], step: float) -> List[Point]:
    if len(path) < 2:
        return path
    if step <= 0:
        return path
    out = [path[0]]
    acc = 0.0
    prev = path[0]
    for p in path[1:]:
        acc += math.hypot(p[0] - prev[0], p[1] - prev[1])
        prev = p
        if acc >= step:
            out.append(p)
            acc = 0.0
    if out[-1] != path[-1]:
        out.append(path[-1])
    return out


# --------------------------------------------------------------------------- request

def build_guided_request(image_path: str,
                         struct: Dict[str, Any],
                         dig_path: str,
                         xlsx_path: str,
                         point_separation: float = 20.0,
                         snap_window: int = 5,
                         min_coverage: float = 0.5,
                         fallback_frame: Optional[Tuple[int, int, int, int]] = None) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    img = Image.open(image_path)
    w, h = img.size
    gray = np.array(img.convert("L"))

    frame = resolve_frame_px(struct, w, h, fallback_frame)
    l, t, r, b = frame

    x_min, x_max = struct.get("x_range", [0, 1])
    y_min, y_max = struct.get("y_range", [0, 1])
    if "min_coverage" in struct:
        try:
            min_coverage = float(struct["min_coverage"])
        except (TypeError, ValueError):
            pass

    axes = [
        {"screen": [l, b], "graph": [x_min, y_min]},
        {"screen": [r, b], "graph": [x_max, y_min]},
        {"screen": [l, t], "graph": [x_min, y_max]},
    ]

    converge_px: Optional[Point] = None
    if isinstance(struct.get("converge_frac"), list) and len(struct["converge_frac"]) == 2:
        converge_px = (float(struct["converge_frac"][0]) * w,
                       float(struct["converge_frac"][1]) * h)

    curves: List[Dict[str, Any]] = []
    report: List[Dict[str, Any]] = []

    for i, line in enumerate(struct.get("lines", [])):
        anchors: List[Point] = []
        if isinstance(line.get("points_frac"), list) and line["points_frac"]:
            anchors = [(float(p[0]) * w, float(p[1]) * h)
                       for p in line["points_frac"] if isinstance(p, list) and len(p) == 2]
        elif isinstance(line.get("start_frac"), list) and len(line["start_frac"]) == 2 and converge_px:
            anchors = [(float(line["start_frac"][0]) * w, float(line["start_frac"][1]) * h),
                       converge_px]
        elif isinstance(line.get("points_px"), list) and line["points_px"]:
            anchors = [(float(p[0]), float(p[1])) for p in line["points_px"]
                       if isinstance(p, list) and len(p) == 2]

        label = str(line.get("label") or f"line{i + 1}")

        if len(anchors) < 2:
            report.append({"label": label, "kept": False, "coverage": 0.0, "points": 0,
                           "reason": "need start+converge or >=2 points"})
            continue

        # Trace through the anchors and stitch the path
        full: List[Point] = [anchors[0]]
        for a, bb in zip(anchors, anchors[1:]):
            seg = trace_ink(gray, a, bb, window=snap_window)
            full.extend(seg[1:])

        cov = path_coverage(gray, full)
        if cov < min_coverage:
            report.append({"label": label, "kept": False, "coverage": round(cov, 3),
                           "points": 0, "reason": "low ink coverage (rejected)"})
            continue

        pts = decimate(full, point_separation)
        curves.append({
            "name": label,
            "kind": "none",
            "addPointsScreen": [[int(round(x)), int(round(y))] for x, y in pts],
            "includePoints": True,
        })
        report.append({"label": label, "kept": True, "coverage": round(cov, 3), "points": len(pts)})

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
    return request, report
