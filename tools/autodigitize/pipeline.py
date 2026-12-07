#!/usr/bin/env python3
"""End-to-end auto-digitization pipeline: image(s) -> Engauge JSON API -> CSV/XLSX.

For every image it:
  1. detects the plot frame and (optionally) asks an ollama vision model for the
     axis value ranges and curve colors,
  2. builds an Engauge `-api` request (axes + curves + automatic segment fill),
  3. runs Engauge headlessly and reports how many points were digitized per curve,
  4. writes the exported data next to the input (or into --out).

Usage
-----
    # explicit axis ranges, automatic colors
    python3 pipeline.py --engauge ../../bin/Engauge --input graphs/ \
        --axes "0,10,0,9" --format xlsx

    # let a local vision model read the ranges from the image
    python3 pipeline.py --engauge ../../bin/Engauge --input graphs/ \
        --ollama qwen2.5vl:7b

Notes
-----
* `--axes` is `x_min,x_max,y_min,y_max` in *graph* units.  Screen (pixel) positions
  of the axis points are detected from the image frame.
* The heuristic detector works best on clean line charts with a visible frame.
  Use `--ollama` (or pass `--axes`) for harder images and iterate on the filter.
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
from engauge_api import EngaugeApiError, run_api

DEFAULT_RANGES = (0.0, 1.0, 0.0, 1.0)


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


def _ollama_ask(model: str,
                host: str,
                image_path: str) -> Optional[Dict[str, Any]]:
    """Ask a vision model for axis ranges and curve colors. Returns dict or None."""
    try:
        with open(image_path, "rb") as fh:
            b64 = base64.b64encode(fh.read()).decode("ascii")
    except OSError:
        return None

    prompt = (
        "You are analysing a chart image to digitize it. "
        "Reply with STRICT JSON only, no prose, using this schema: "
        '{"x_min":<number>,"x_max":<number>,"y_min":<number>,"y_max":<number>,'
        '"curves":[{"name":"<label>","color":[R,G,B]}]}. '
        "x_min/x_max/y_min/y_max are the numeric values at the plot frame edges. "
        "curves lists each distinct data series with its approximate RGB color. "
        "If a value is unknown use null."
    )

    payload = {
        "model": model,
        "stream": False,
        "messages": [
            {"role": "user", "content": prompt, "images": [b64]},
        ],
    }
    req = urllib.request.Request(
        host.rstrip("/") + "/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            body = json.load(resp)
    except Exception as exc:  # noqa: BLE001 - network/model errors are non-fatal
        print(f"    [ollama] request failed: {exc}", file=sys.stderr)
        return None

    text = (body.get("message") or {}).get("content", "")
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end < 0:
        return None
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None


def _build_request(image_path: str,
                   box: Tuple[int, int, int, int],
                   ranges: Tuple[float, float, float, float],
                   colors: List[List[int]],
                   out_path: str,
                   point_separation: float) -> Dict[str, Any]:
    left, top, right, bottom = box
    x_min, x_max, y_min, y_max = ranges

    axes = [
        {"screen": [left, bottom], "graph": [x_min, y_min]},
        {"screen": [right, bottom], "graph": [x_max, y_min]},
        {"screen": [left, top], "graph": [x_min, y_max]},
    ]

    curves = []
    for i, color in enumerate(colors):
        curve = {"name": f"curve{i + 1}", "kind": "line", "color": color}
        if point_separation > 0:
            curve["pointSeparation"] = point_separation
        curves.append(curve)

    return {
        "image": os.path.abspath(image_path),
        "axesRequired": 3,
        "axes": axes,
        "curves": curves,
        "export": os.path.abspath(out_path),
    }


def process_image(engauge_bin: str,
                  image_path: str,
                  out_dir: str,
                  ranges: Optional[Tuple[float, float, float, float]],
                  ollama_model: Optional[str],
                  ollama_host: str,
                  fmt: str,
                  max_curves: int,
                  point_separation: float) -> Dict[str, Any]:
    name = os.path.splitext(os.path.basename(image_path))[0]
    print(f"[{name}] detecting plot frame ...")
    box = find_plot_box(image_path)
    print(f"    box={box}")

    effective_ranges = ranges or DEFAULT_RANGES

    if ollama_model:
        print(f"    asking {ollama_model} for ranges/colors ...")
        answer = _ollama_ask(ollama_model, ollama_host, image_path)
        if answer:
            try:
                if all(answer.get(k) is not None for k in ("x_min", "x_max", "y_min", "y_max")):
                    effective_ranges = (float(answer["x_min"]), float(answer["x_max"]),
                                        float(answer["y_min"]), float(answer["y_max"]))
            except (TypeError, ValueError):
                pass
            llm_colors = [c.get("color") for c in answer.get("curves", [])
                          if isinstance(c, dict) and isinstance(c.get("color"), list)]
            detected = [c for c in llm_colors if len(c) == 3]
            if detected:
                print(f"    llm ranges={effective_ranges} colors={detected}")
                return _run(engauge_bin, image_path, box, effective_ranges, detected,
                            out_dir, name, fmt, point_separation)

    print(f"    sampling colors ...")
    colors = sample_colors(image_path, box, max_colors=max_curves)
    if not colors:
        # Fall back to a single black curve (dark-line charts)
        colors = [[0, 0, 0]]
    print(f"    ranges={effective_ranges} colors={colors}")
    return _run(engauge_bin, image_path, box, effective_ranges, colors,
                out_dir, name, fmt, point_separation)


def _run(engauge_bin: str,
         image_path: str,
         box: Tuple[int, int, int, int],
         ranges: Tuple[float, float, float, float],
         colors: List[List[int]],
         out_dir: str,
         name: str,
         fmt: str,
         point_separation: float) -> Dict[str, Any]:
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, f"{name}.{fmt}")

    request = _build_request(image_path, box, ranges, colors, out_path, point_separation)
    try:
        response = run_api(engauge_bin, request)
    except EngaugeApiError as exc:
        print(f"    ERROR: {exc}", file=sys.stderr)
        return {"image": image_path, "ok": False, "error": str(exc)}

    for curve in response.get("curves", []):
        print(f"    {curve.get('name')}: {curve.get('points')} points "
              f"(mode={curve.get('mode')})")

    response["_image"] = image_path
    response["_output"] = out_path
    return response


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Auto-digitize images with Engauge + optional LLM")
    ap.add_argument("--engauge", default="./bin/Engauge", help="path to the Engauge binary")
    ap.add_argument("--input", required=True, help="image file or directory")
    ap.add_argument("--glob", default="*.png", help="glob when --input is a directory")
    ap.add_argument("--out", default=None, help="output directory (default: alongside inputs)")
    ap.add_argument("--axes", default=None, help="graph ranges 'x_min,x_max,y_min,y_max'")
    ap.add_argument("--ollama", default=None, help="ollama vision model name, e.g. qwen2.5vl:7b")
    ap.add_argument("--ollama-host", default="http://localhost:11434", help="ollama server URL")
    ap.add_argument("--format", default="csv", choices=["csv", "tsv", "xlsx"], help="export format")
    ap.add_argument("--max-curves", type=int, default=5, help="max curve colors to detect")
    ap.add_argument("--point-separation", type=float, default=25.0,
                    help="pixel spacing of generated points (0 = Engauge default)")
    args = ap.parse_args(argv)

    ranges = _parse_ranges(args.axes) if args.axes else None
    images = _collect_images(args.input, args.glob)
    if not images:
        print("no images found", file=sys.stderr)
        return 2

    results = []
    for image_path in images:
        out_dir = args.out or os.path.dirname(os.path.abspath(image_path))
        results.append(process_image(args.engauge, image_path, out_dir, ranges,
                                     args.ollama, args.ollama_host, args.format,
                                     args.max_curves, args.point_separation))

    ok = sum(1 for r in results if r.get("ok"))
    total_points = sum(c.get("points", 0) for r in results for c in r.get("curves", []))
    print(f"\nDone: {ok}/{len(results)} images, {total_points} points total")
    return 0 if ok == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
