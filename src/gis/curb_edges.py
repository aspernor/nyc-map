"""Derive curb lines from authoritative roadbed + sidewalk polygons.

A curb exists exactly where a surveyed sidewalk/plaza polygon meets the surveyed roadbed polygon.
Nothing is inferred: if the two source layers do not touch, no curb is produced.  Each emitted
record is one short straight segment plus the unit normal pointing towards the roadway, which is
all the mesh builder needs to orient the vertical curb face.
"""
from __future__ import annotations

import math
from typing import Any

from shapely.geometry import LineString, MultiLineString, Polygon, box
from shapely.ops import unary_union

ROAD_TOUCH_M = 0.4      # source layers are surveyed independently; allow centimetre-level slivers
MIN_RUN_M = 1.0         # ignore corner-touch slivers
MAX_SEG_M = 5.0         # keep each face short so it follows the draped grade


def _poly(row: Any) -> Polygon | None:
    if not isinstance(row, dict):
        return None
    outer = row.get("outer") or []
    if len(outer) < 3:
        return None
    p = Polygon(outer, row.get("holes") or []).buffer(0)
    return p if isinstance(p, Polygon) and p.area > 0.01 else None


def _lines(geom: Any) -> list[LineString]:
    if geom.is_empty:
        return []
    if isinstance(geom, LineString):
        return [geom]
    if isinstance(geom, MultiLineString) or hasattr(geom, "geoms"):
        out: list[LineString] = []
        for g in geom.geoms:
            out.extend(_lines(g))
        return out
    return []


def derive_curb_edges(
    roadbeds: list[dict[str, Any]],
    sidewalks: list[dict[str, Any]],
    *,
    window_half_m: float | None = None,
) -> list[dict[str, Any]]:
    """Return ``[{"coords": [[x0, y0], [x1, y1]], "nx": .., "ny": ..}, ...]`` in local metres."""
    roads = [p for r in roadbeds if (p := _poly(r)) is not None]
    walks = [p for r in sidewalks if (p := _poly(r)) is not None]
    if not roads or not walks:
        return []
    road_union = unary_union(roads)
    near_road = road_union.buffer(ROAD_TOUCH_M)
    border = None
    if window_half_m is not None:
        h = float(window_half_m)
        border = box(-h, -h, h, h).exterior

    records: list[dict[str, Any]] = []
    for walk in walks:
        rings = [walk.exterior, *walk.interiors]
        for ring in rings:
            for run in _lines(ring.intersection(near_road)):
                if run.length < MIN_RUN_M:
                    continue
                n_seg = max(1, int(math.ceil(run.length / MAX_SEG_M)))
                for i in range(n_seg):
                    a = run.interpolate(run.length * i / n_seg)
                    b = run.interpolate(run.length * (i + 1) / n_seg)
                    dx, dy = b.x - a.x, b.y - a.y
                    seg = math.hypot(dx, dy)
                    if seg < 0.05:
                        continue
                    mx, my = (a.x + b.x) / 2.0, (a.y + b.y) / 2.0
                    # Segments lying on the clip window are artefacts of the cut, not curbs.
                    if border is not None and border.distance(LineString([(a.x, a.y), (b.x, b.y)])) < 0.06:
                        continue
                    nx, ny = -dy / seg, dx / seg
                    probe = 0.25
                    if road_union.contains(box(mx + nx * probe - 0.01, my + ny * probe - 0.01,
                                               mx + nx * probe + 0.01, my + ny * probe + 0.01)):
                        pass
                    elif road_union.contains(box(mx - nx * probe - 0.01, my - ny * probe - 0.01,
                                                 mx - nx * probe + 0.01, my - ny * probe + 0.01)):
                        nx, ny = -nx, -ny
                    else:
                        continue
                    records.append({
                        "coords": [[round(a.x, 3), round(a.y, 3)], [round(b.x, 3), round(b.y, 3)]],
                        "nx": round(nx, 4),
                        "ny": round(ny, 4),
                    })
    return records
