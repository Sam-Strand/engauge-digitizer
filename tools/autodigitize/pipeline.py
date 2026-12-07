#!/usr/bin/env python3
"""End-to-end auto-digitization pipeline: images -> Engauge JSON API -> .dig + .xlsx.

Design notes
------------
* Primary artefacts are the Engauge document (`.dig`) and the data (`.xlsx`).
  They are written into two sub-folders:  <out>/dig/  and  <out>/xlsx/.
* Many charts are monochrome: the segment-fill often follows the plot frame/axis
  instead of the curve.  We therefore pass the detected `frame` and a
  `removeNearEdges` margin so those axis-following points are dropped.
* Optional LLM verification: after digitizing we render the points over the image
  and ask an ollama vision model whether they follow the data line or wander onto
  an axis.  If so, the margin is increased / points are added and the image is
  re-digitized (a bounded loop).

Usage
-----
    # .dig + .xlsx for every image in a folder (explicit axis ranges)
    python3 pipeline.py --engauge ../../bin/Engauge --input graphs/ \
        --axes "0,10,0,9" --out results/

    # let a local vision model read the ranges AND verify/fix the result
    python3 pipeline.py --engauge ../../bin/Engauge --input graphs/ \
        --ollama qwen2.5vl:7b --verify --out results/
"""

from __future__ import annotations

import argparse
import base64
import glob
import json
import os
import sys
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from detect import find_plot_box, sample_colors
from engauge_api import run_api

import guided

DEFAULT_RANGES = (0.0, 1.0, 0.0, 1.0)


def _parse_frame(text: Optional[str]) -> Optional[Tuple[int, int, int, int]]:
    if not text:
        return None
    parts = [p.strip() for p in text.replace(";", ",").split(",") if p.strip()]
    if len(parts) != 4:
        raise SystemExit("--frame must be 'left,top,right,bottom' (pixels)")
    return tuple(int(round(float(p))) for p in parts)  # type: ignore[return-value]


# --------------------------------------------------------------------------- helpers

def _collect_images(input_path: str, pattern: str) -> List[str]:
    if os.path.isdir(input_path):
        files = sorted(glob.glob(os.path.join(input_path, pattern)))
    else:
        files = [input_path]
    return [f for f in files if os.path.isfile(f)]


def _parse_ranges(text: Optional[str]) -> Tuple[float, float, float, float]:
    if not text:
        return DEFAULT_RANGES
    parts = [p.strip() for p in text.replace(";", ",").split(",") if p.strip()]
    if len(parts) != 4:
        raise SystemExit("--axes must be 'x_min,x_max,y_min,y_max'")
    return tuple(float(p) for p in parts)  # type: ignore[return-value]


def _dedupe_colors(colors: List[List[int]], tol: int = 32) -> List[List[int]]:
    """Drop duplicate / near-duplicate colors (LLMs often repeat the same black)."""
    out: List[List[int]] = []
    for c in colors:
        if not isinstance(c, list) or len(c) != 3:
            continue
        if all(sum((a - b) ** 2 for a, b in zip(c, o)) > tol * tol for o in out):
            out.append(c)
    return out


# --------------------------------------------------------------------------- ollama

def _ollama_chat(model: str, host: str, prompt: str,
                 image_path: Optional[str]) -> Optional[Dict[str, Any]]:
    images = []
    if image_path:
        try:
            with open(image_path, "rb") as fh:
                images = [base64.b64encode(fh.read()).decode("ascii")]
        except OSError:
            images = []

    payload = {
        "model": model,
        "stream": False,
        "messages": [{"role": "user", "content": prompt, "images": images}],
    }
    req = urllib.request.Request(
        host.rstrip("/") + "/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=240) as resp:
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


def ollama_ranges_and_colors(model: str, host: str, image_path: str) -> Optional[Dict[str, Any]]:
    prompt = (
        "Analyse this chart image for digitization. Reply with STRICT JSON only: "
        '{"x_min":<num>,"x_max":<num>,"y_min":<num>,"y_max":<num>,'
        '"curves":[{"name":"<label>","color":[R,G,B]}]}. '
        "x_min/x_max/y_min/y_max are the numeric values at the plot frame edges. "
        "List each distinct data series once (do not repeat the same color). "
        "Use null when unknown."
    )
    return _ollama_chat(model, host, prompt, image_path)


# --------------------------------------------------------------------------- rendering

def render_overlay(image_path: str, points: List[List[int]], out_path: str) -> bool:
    """Draw digitized points (green circles) over the original image for LLM review."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return False
    try:
        img = Image.open(image_path).convert("RGB")
    except OSError:
        return False
    draw = ImageDraw.Draw(img)
    for xy in points:
        x, y = int(xy[0]), int(xy[1])
        draw.ellipse([x - 4, y - 4, x + 4, y + 4], outline=(0, 220, 0), width=2)
    img.save(out_path)
    return True


def ollama_verify(model: str, host: str, overlay_path: str) -> Optional[Dict[str, Any]]:
    prompt = (
        "Green circles mark points that were automatically digitized from the data line. "
        "Check whether the green points follow the data curve, or whether some of them run "
        "along the plot frame / axes (a common error). Reply with STRICT JSON only: "
        '{"follows_axis": <true|false>, "correct": <true|false>, '
        '"add_points_screen": [[x,y], ...]}. '
        "add_points_screen: pixel coordinates of missing points that should be added to "
        "bridge/lengthen the line (empty if none)."
    )
    return _ollama_chat(model, host, prompt, overlay_path)


# --------------------------------------------------------------------------- request

def build_request(image_path: str,
                  box: Tuple[int, int, int, int],
                  ranges: Tuple[float, float, float, float],
                  colors: List[List[int]],
                  dig_path: str,
                  xlsx_path: str,
                  point_separation: float,
                  remove_near_edges: float,
                  extra_points: List[List[int]]) -> Dict[str, Any]:
    left, top, right, bottom = box
    x_min, x_max, y_min, y_max = ranges

    axes = [
        {"screen": [left, bottom], "graph": [x_min, y_min]},
        {"screen": [right, bottom], "graph": [x_max, y_min]},
        {"screen": [left, top], "graph": [x_min, y_max]},
    ]

    curves = []
    for i, color in enumerate(colors):
        curve: Dict[str, Any] = {
            "name": f"curve{i + 1}",
            "kind": "line",
            "color": color,
            "includePoints": True,
        }
        if point_separation > 0:
            curve["pointSeparation"] = point_separation
        if extra_points:
            curve["addPointsScreen"] = extra_points
        curves.append(curve)

    return {
        "image": os.path.abspath(image_path),
        "axesRequired": 3,
        "frame": [left, top, right, bottom],
        "removeNearEdges": remove_near_edges,
        "axes": axes,
        "curves": curves,
        "export": os.path.abspath(xlsx_path),
        "saveDig": os.path.abspath(dig_path),
    }


# --------------------------------------------------------------------------- digitize

def digitize(engauge_bin: str,
             image_path: str,
             box: Tuple[int, int, int, int],
             ranges: Tuple[float, float, float, float],
             colors: List[List[int]],
             out_dir: str,
             name: str,
             point_separation: float,
             remove_near_edges: float,
             extra_points: List[List[int]]) -> Dict[str, Any]:
    dig_dir = os.path.join(out_dir, "dig")
    xlsx_dir = os.path.join(out_dir, "xlsx")
    os.makedirs(dig_dir, exist_ok=True)
    os.makedirs(xlsx_dir, exist_ok=True)

    dig_path = os.path.join(dig_dir, f"{name}.dig")
    xlsx_path = os.path.join(xlsx_dir, f"{name}.xlsx")

    request = build_request(image_path, box, ranges, colors,
                            dig_path, xlsx_path, point_separation,
                            remove_near_edges, extra_points)
    resp = run_api(engauge_bin, request)
    resp["_dig"] = dig_path
    resp["_xlsx"] = xlsx_path
    return resp


def process_image(engauge_bin: str,
                  image_path: str,
                  out_dir: str,
                  ranges: Optional[Tuple[float, float, float, float]],
                  ollama_model: Optional[str],
                  ollama_host: str,
                  verify: bool,
                  max_curves: int,
                  point_separation: float,
                  edge_strip: float,
                  box_override: Optional[Tuple[int, int, int, int]] = None) -> Dict[str, Any]:
    name = os.path.splitext(os.path.basename(image_path))[0]
    print(f"[{name}] detecting plot frame ...")
    box = box_override or find_plot_box(image_path)
    print(f"    box={box}")

    effective_ranges = ranges or DEFAULT_RANGES
    colors: List[List[int]] = []

    if ollama_model:
        print(f"    asking {ollama_model} for ranges/colors ...")
        answer = ollama_ranges_and_colors(ollama_model, ollama_host, image_path)
        if answer:
            try:
                if all(answer.get(k) is not None for k in ("x_min", "x_max", "y_min", "y_max")):
                    effective_ranges = (float(answer["x_min"]), float(answer["x_max"]),
                                        float(answer["y_min"]), float(answer["y_max"]))
            except (TypeError, ValueError):
                pass
            colors = _dedupe_colors([c.get("color") for c in answer.get("curves", [])
                                     if isinstance(c, dict) and isinstance(c.get("color"), list)])

    if not colors:
        print("    sampling colors ...")
        colors = _dedupe_colors(sample_colors(image_path, box, max_colors=max_curves))
    if not colors:
        colors = [[0, 0, 0]]  # monochrome fallback

    print(f"    ranges={effective_ranges} colors={colors}")

    strip = edge_strip
    extra_points: List[List[int]] = []
    attempts = 1 + (2 if (verify and ollama_model) else 0)
    resp: Dict[str, Any] = {}

    for attempt in range(attempts):
        print(f"    digitizing (attempt {attempt + 1}/{attempts}, strip={strip:.0f}px) ...")
        resp = digitize(engauge_bin, image_path, box, effective_ranges, colors,
                        out_dir, name, point_separation, strip, extra_points)

        for curve in resp.get("curves", []):
            print(f"      {curve.get('name')}: {curve.get('points')} points")

        if attempt == attempts - 1 or not resp.get("ok"):
            break

        points: List[List[int]] = []
        for curve in resp.get("curves", []):
            points.extend(curve.get("pointsScreen", []))
        if not points:
            break

        overlay = os.path.join(out_dir, f".{name}_overlay.png")
        if not render_overlay(image_path, points, overlay):
            break

        print(f"    verifying with {ollama_model} ...")
        verdict = ollama_verify(ollama_model, ollama_host, overlay)
        try:
            os.remove(overlay)
        except OSError:
            pass

        if not verdict:
            break

        add = verdict.get("add_points_screen") or []
        add = [p for p in add if isinstance(p, list) and len(p) == 2]
        if verdict.get("follows_axis"):
            strip = max(strip * 2.0, strip + 6.0)  # widen the axis-strip and retry
            print(f"      -> points follow the axis; retry with strip={strip:.0f}px")
            continue
        if add:
            extra_points.extend(add)
            print(f"      -> adding {len(add)} points; retry")
            continue
        print("      -> verification OK")
        break

    return resp


def process_image_guided(engauge_bin: str,
                         image_path: str,
                         out_dir: str,
                         structure_source: Optional[str],
                         ollama_model: Optional[str],
                         ollama_host: str,
                         point_separation: float,
                         snap_window: int,
                         min_coverage: float,
                         frame_override: Optional[Tuple[int, int, int, int]]) -> Dict[str, Any]:
    name = os.path.splitext(os.path.basename(image_path))[0]

    fallback = find_plot_box(image_path)

    structure = None
    if structure_source:
        structure = guided.load_structure(structure_source)
    elif ollama_model:
        print(f"[{name}] asking {ollama_model} for structure (frame/ranges/lines) ...")
        structure = guided.structure_from_llm(ollama_model, ollama_host, image_path)

    if not structure:
        print(f"[{name}] no structure available; skipping guided mode", file=sys.stderr)
        return {"ok": False, "error": "no structure"}

    dig_dir = os.path.join(out_dir, "dig")
    xlsx_dir = os.path.join(out_dir, "xlsx")
    os.makedirs(dig_dir, exist_ok=True)
    os.makedirs(xlsx_dir, exist_ok=True)
    dig_path = os.path.join(dig_dir, f"{name}.dig")
    xlsx_path = os.path.join(xlsx_dir, f"{name}.xlsx")

    request, report = guided.build_guided_request(
        image_path, structure, dig_path, xlsx_path,
        point_separation=point_separation, snap_window=snap_window,
        min_coverage=min_coverage, fallback_frame=frame_override or fallback)

    print(f"[{name}] guided: frame={request.get('frame')} "
          f"ranges=({structure.get('x_range')},{structure.get('y_range')})")
    kept = 0
    for item in report:
        status = "kept" if item.get("kept") else "dropped"
        print(f"    {item.get('label')}: {status} "
              f"(cov={item.get('coverage')}, pts={item.get('points')}"
              f"{', ' + item['reason'] if item.get('reason') else ''})")
        kept += 1 if item.get("kept") else 0
    print(f"    -> {kept}/{len(report)} lines kept after ink validation")

    try:
        resp = run_api(engauge_bin, request)
    except Exception as exc:  # noqa: BLE001
        print(f"    ERROR: {exc}", file=sys.stderr)
        return {"ok": False, "error": str(exc)}

    resp["_dig"] = dig_path
    resp["_xlsx"] = xlsx_path
    return resp


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Auto-digitize images into .dig + .xlsx")
    ap.add_argument("--engauge", default="./bin/Engauge", help="path to the Engauge binary")
    ap.add_argument("--input", required=True, help="image file or directory")
    ap.add_argument("--glob", default="*.png", help="glob when --input is a directory")
    ap.add_argument("--out", default=None, help="output base dir (default: alongside inputs)")
    ap.add_argument("--axes", default=None, help="graph ranges 'x_min,x_max,y_min,y_max'")
    ap.add_argument("--ollama", default=None, help="ollama vision model, e.g. qwen2.5vl:7b")
    ap.add_argument("--ollama-host", default="http://localhost:11434", help="ollama server URL")
    ap.add_argument("--verify", action="store_true",
                    help="let the vision model review and fix axis-following points")
    ap.add_argument("--max-curves", type=int, default=5, help="max curve colors to detect")
    ap.add_argument("--point-separation", type=float, default=25.0,
                    help="pixel spacing of generated points (0 = Engauge default)")
    ap.add_argument("--edge-strip", type=float, default=6.0,
                    help="drop points within this many px of the plot frame (axis artefacts)")
    ap.add_argument("--guided", action="store_true",
                    help="structure-guided mode: LLM/structure JSON gives frame, ranges and line polylines")
    ap.add_argument("--structure", default=None,
                    help="structure JSON file for --guided (frame_frac, x_range, y_range, lines)")
    ap.add_argument("--frame", default=None,
                    help="plot frame in pixels 'left,top,right,bottom' (overrides auto-detection)")
    ap.add_argument("--snap-window", type=int, default=5,
                    help="+/- px window used to pull traced points onto the ink")
    ap.add_argument("--min-coverage", type=float, default=0.5,
                    help="min fraction of a traced line that must lie on ink (guided mode)")
    args = ap.parse_args(argv)

    frame_override = _parse_frame(args.frame)
    ranges = _parse_ranges(args.axes) if args.axes else None
    images = _collect_images(args.input, args.glob)
    if not images:
        print("no images found", file=sys.stderr)
        return 2

    results = []
    for image_path in images:
        out_dir = args.out or os.path.dirname(os.path.abspath(image_path))
        if args.guided:
            results.append(process_image_guided(args.engauge, image_path, out_dir,
                                                args.structure, args.ollama, args.ollama_host,
                                                args.point_separation, args.snap_window,
                                                args.min_coverage, frame_override))
        else:
            results.append(process_image(args.engauge, image_path, out_dir, ranges,
                                         args.ollama, args.ollama_host, args.verify,
                                         args.max_curves, args.point_separation,
                                         args.edge_strip, frame_override))

    ok = sum(1 for r in results if r.get("ok"))
    total = sum(c.get("points", 0) for r in results for c in r.get("curves", []))
    print(f"\nDone: {ok}/{len(results)} images, {total} points total")
    print("Output: <out>/dig/*.dig  and  <out>/xlsx/*.xlsx")
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
