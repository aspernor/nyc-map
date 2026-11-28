"""Layer 1 elevated-infrastructure slicer: bridges, expressways and elevated rail.

Converts ``bridge`` / ``xway`` / ``el`` polylines from ``city-base.json`` into
standard building-prism dicts (``pts`` / ``base_z`` / ``height`` / ``btype``) so the
Master IR block exporter extrudes them into concrete walls + tar-roof decks with no
schema changes. Height profiles match ``preview/index.html``.

Each deck span (<= ``MAX_SPAN_M``) and each pillar is assigned to exactly one 140 m
UV cell by its midpoint, so adjacent tiles never duplicate geometry and every
block-local vertex stays close to the tile centre.
"""
from __future__ import annotations

import bisect
import math
import sys
from pathlib import Path
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "pipeline" / "scripts"))
from common import PITCH, to_uv  # noqa: E402

HALF = PITCH / 2.0
MAX_SPAN_M = 35.0
INFRA_KINDS = ("bridge", "xway", "el")
BTYPE = "concrete"
BRIDGE_PIER_BASE_Z = -2.0
MIN_PILLAR_H = 0.3

# kind -> (deck thickness, pillar size, pillar spacing, first pillar offset)
_XWAY = {"width": 22.0, "thick": 1.8, "top": 8.0, "ramp": 90.0, "pil": 3.0, "every": 65.0, "start": 45.0}
_EL = {"width": 9.0, "thick": 1.3, "top": 7.5, "ramp": 45.0, "pil": 1.6, "every": 40.0, "start": 25.0}
_BRIDGE = {"thick": 2.2, "pil": 4.0, "every": 90.0, "start": 45.0}
_LOW = 0.6  # deck clearance at ramp ends (matches preview)

HeightFn = Callable[[float, float], float]


def _pairs(flat: list[float]) -> list[tuple[float, float]]:
    return [(flat[i], flat[i + 1]) for i in range(0, len(flat) - 1, 2)]


def _cum_lengths(pts: list[tuple[float, float]]) -> list[float]:
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
    return cum


def _point_at(pts: list[tuple[float, float]], cum: list[float], s: float) -> tuple[float, float, float, float]:
    """(x, y, ux, uy) at arc length ``s`` along the polyline."""
    i = max(0, min(bisect.bisect_right(cum, s) - 1, len(pts) - 2))
    seg = (cum[i + 1] - cum[i]) or 1.0
    t = (s - cum[i]) / seg
    ax, ay = pts[i]
    bx, by = pts[i + 1]
    return ax + (bx - ax) * t, ay + (by - ay) * t, (bx - ax) / seg, (by - ay) / seg


def _rect(x0: float, y0: float, x1: float, y1: float, width: float) -> list[tuple[float, float]]:
    dx, dy = x1 - x0, y1 - y0
    ln = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / ln * width / 2.0, dx / ln * width / 2.0
    return [(x0 + nx, y0 + ny), (x1 + nx, y1 + ny), (x1 - nx, y1 - ny), (x0 - nx, y0 - ny)]


def _square(x: float, y: float, ux: float, uy: float, size: float) -> list[tuple[float, float]]:
    h = size / 2.0
    nx, ny = -uy, ux
    return [(x - ux * h - nx * h, y - uy * h - ny * h), (x + ux * h - nx * h, y + uy * h - ny * h),
            (x + ux * h + nx * h, y + uy * h + ny * h), (x - ux * h + nx * h, y - uy * h + ny * h)]


def _prism(pts: list[tuple[float, float]], base_z: float, height: float, part: str, kind: str,
           cx: float, cy: float) -> dict[str, Any]:
    u, v = to_uv(cx, cy)
    return {"pts": pts, "base_z": base_z, "height": height, "btype": BTYPE,
            "part": part, "infra_kind": kind, "u": u, "v": v}


def slice_polyline(kind: str, rec: dict[str, Any], terrain_h: HeightFn) -> list[dict[str, Any]]:
    """All deck-span and pillar prisms for one infrastructure polyline (absolute coords)."""
    pts = _pairs(rec.get("c") or [])
    if kind not in INFRA_KINDS or len(pts) < 2:
        return []
    cum = _cum_lengths(pts)
    total = cum[-1]
    if total < 0.5:
        return []

    if kind == "bridge":
        cfg = _BRIDGE
        width = 10.0 if rec.get("r") else 17.0
        hs = max(0.0, terrain_h(*pts[0]))
        he = max(0.0, terrain_h(*pts[-1]))
        arch = float(rec.get("H", 0.0))

        def top_at(s: float, x: float, y: float) -> float:
            t = min(1.0, s / total)
            return hs + (he - hs) * t + 1.0 + arch * (max(0.0, math.sin(math.pi * t)) ** 0.55)

        pillar_base: Callable[[float, float], float] = lambda x, y: BRIDGE_PIER_BASE_Z
    else:
        cfg = _XWAY if kind == "xway" else _EL
        width = cfg["width"]

        def top_at(s: float, x: float, y: float) -> float:
            ramp = min(1.0, s / cfg["ramp"], (total - s) / cfg["ramp"])
            return terrain_h(x, y) + _LOW + (cfg["top"] - _LOW) * max(0.0, ramp)

        pillar_base = terrain_h

    out: list[dict[str, Any]] = []
    thick = cfg["thick"]
    for i in range(len(pts) - 1):
        (ax, ay), (bx, by) = pts[i], pts[i + 1]
        seg = cum[i + 1] - cum[i]
        if seg < 0.05:
            continue
        n = max(1, math.ceil(seg / MAX_SPAN_M))
        for j in range(n):
            f0, f1 = j / n, (j + 1) / n
            x0, y0 = ax + (bx - ax) * f0, ay + (by - ay) * f0
            x1, y1 = ax + (bx - ax) * f1, ay + (by - ay) * f1
            mx, my = (x0 + x1) / 2.0, (y0 + y1) / 2.0
            top = top_at(cum[i] + seg * (f0 + f1) / 2.0, mx, my)
            out.append(_prism(_rect(x0, y0, x1, y1, width), top - thick, thick, "deck", kind, mx, my))

    s = cfg["start"]
    while s < total - cfg["start"]:
        x, y, ux, uy = _point_at(pts, cum, s)
        bottom = top_at(s, x, y) - thick
        base = pillar_base(x, y)
        if bottom - base > MIN_PILLAR_H:
            out.append(_prism(_square(x, y, ux, uy, cfg["pil"]), base, bottom - base, "pillar", kind, x, y))
        s += cfg["every"]
    return out


def build_infrastructure(base: list[dict[str, Any]], terrain_h: HeightFn) -> list[dict[str, Any]]:
    """Slice every bridge / xway / el polyline of ``city-base.json`` once."""
    out: list[dict[str, Any]] = []
    for rec in base:
        k = rec.get("k")
        if k in INFRA_KINDS:
            out.extend(slice_polyline(k, rec, terrain_h))
    return out


def infrastructure_for_tile(prisms: list[dict[str, Any]], cu: float, cv: float) -> list[dict[str, Any]]:
    """Prisms whose midpoint lies inside the tile's 140 m UV cell."""
    return [p for p in prisms if abs(p["u"] - cu) <= HALF and abs(p["v"] - cv) <= HALF]


def slice_infrastructure(tile_uv: tuple[float, float], base: list[dict[str, Any]],
                         terrain_h: HeightFn) -> list[dict[str, Any]]:
    """Convenience: build + filter for a single tile."""
    return infrastructure_for_tile(build_infrastructure(base, terrain_h), *tile_uv)
