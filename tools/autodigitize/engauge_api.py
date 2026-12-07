#!/usr/bin/env python3
"""Thin client for the Engauge Digitizer JSON API (`-api` mode).

Build a request dict, run the Engauge binary headlessly, get a response dict.

Example
-------
    from engauge_api import run_api, Axes

    req = {
        "image": "/abs/graph.png",
        "axes": [
            {"screen": [100, 550], "graph": [0, 0]},
            {"screen": [700, 550], "graph": [10, 0]},
            {"screen": [100, 100], "graph": [0, 9]},
        ],
        "curves": [{"name": "curve1", "kind": "line", "color": [200, 0, 0]}],
        "export": "/abs/out.csv",
    }
    resp = run_api("./bin/Engauge", req)
    print(resp["curves"])
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from typing import Any, Dict, Optional


class EngaugeApiError(RuntimeError):
    pass


def run_api(engauge_bin: str,
            request: Dict[str, Any],
            *,
            timeout: float = 900.0,
            offscreen: bool = True,
            extra_env: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
    """Run a single JSON request against Engauge and return the response dict."""
    with tempfile.TemporaryDirectory(prefix="engauge_api_") as tmp:
        req_path = os.path.join(tmp, "request.json")
        resp_path = os.path.join(tmp, "response.json")

        with open(req_path, "w", encoding="utf-8") as fh:
            json.dump(request, fh, ensure_ascii=False)

        env = dict(os.environ)
        if offscreen:
            env.setdefault("QT_QPA_PLATFORM", "offscreen")
        if extra_env:
            env.update(extra_env)

        try:
            proc = subprocess.run(
                [engauge_bin, "-api", req_path, "-apiout", resp_path],
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
            )
        except subprocess.TimeoutExpired as exc:
            raise EngaugeApiError(f"Engauge timed out after {timeout}s") from exc

        if os.path.exists(resp_path):
            with open(resp_path, "r", encoding="utf-8") as fh:
                return json.load(fh)

        # No response file: surface whatever we captured
        raise EngaugeApiError(
            "Engauge produced no response "
            f"(rc={proc.returncode}).\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )


def make_axes(screen_points, graph_points, *, x_only=(False, False, False)):
    """Convenience: build the "axes" list for three cartesian axis points."""
    axes = []
    for i, (scr, grf) in enumerate(zip(screen_points, graph_points)):
        axes.append({
            "screen": [float(scr[0]), float(scr[1])],
            "graph": [float(grf[0]), float(grf[1])],
            "isXOnly": bool(x_only[i]) if i < len(x_only) else False,
        })
    return axes


if __name__ == "__main__":
    # Minimal self-test: python engauge_api.py ./bin/Engauge request.json out.json
    import sys

    if len(sys.argv) < 3:
        print("usage: engauge_api.py <engauge_bin> <request.json> [response.json]")
        raise SystemExit(2)

    with open(sys.argv[2], "r", encoding="utf-8") as fh:
        req = json.load(fh)

    resp = run_api(sys.argv[1], req)
    text = json.dumps(resp, ensure_ascii=False, indent=2)
    if len(sys.argv) >= 4:
        with open(sys.argv[3], "w", encoding="utf-8") as fh:
            fh.write(text)
    print(text)
