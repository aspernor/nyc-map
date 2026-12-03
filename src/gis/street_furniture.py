"""Street-furniture clearance rules shared by the site compiler, the slot compiler and their audits."""
from __future__ import annotations

import math
from typing import Any

from shapely.geometry import Point
from shapely.ops import nearest_points

STREETLIGHT_MIN_BUILDING_CLEARANCE_M = 1.2
STREETLIGHT_MIN_ROADBED_CLEARANCE_M = 0.45


def nudge_pole_off_wall(
    x: float,
    y: float,
    *,
    buildings: Any,
    roadbeds: Any,
    sidewalks: Any,
    min_building_m: float = STREETLIGHT_MIN_BUILDING_CLEARANCE_M,
    min_roadbed_m: float = STREETLIGHT_MIN_ROADBED_CLEARANCE_M,
    margin_m: float = 0.03,
) -> tuple[float, float] | None:
    """Return a pole position at least `min_building_m` from every building, or None to skip the pole.

    A pole that is too close to a wall is pushed straight away from the nearest wall point (toward
    the curb). The new spot must still be on the sidewalk and keep `min_roadbed_m` behind the
    curb line; when the sidewalk is too narrow for both, the pole is skipped.
    """
    if buildings is None or buildings.is_empty:
        return (x, y)
    pt = Point(x, y)
    d_b = float(pt.distance(buildings))
    if d_b >= min_building_m:
        return (x, y)
    _, near = nearest_points(pt, buildings)
    ax, ay = x - float(near.x), y - float(near.y)
    alen = math.hypot(ax, ay)
    if alen < 1e-6:
        # Inside or exactly on a wall: push toward the roadbed instead
        if roadbeds is None or roadbeds.is_empty:
            return None
        _, rn = nearest_points(pt, roadbeds)
        ax, ay = float(rn.x) - x, float(rn.y) - y
        alen = math.hypot(ax, ay)
        if alen < 1e-6:
            return None
    ux, uy = ax / alen, ay / alen
    step = (min_building_m - d_b) + margin_m
    nx, ny = x + ux * step, y + uy * step
    npt = Point(nx, ny)
    if float(npt.distance(buildings)) < min_building_m - 1e-6:
        return None  # corner pocket: moving away from one wall walks into another
    if sidewalks is not None and not sidewalks.is_empty and not sidewalks.buffer(0.05).contains(npt):
        return None
    if roadbeds is not None and not roadbeds.is_empty and float(npt.distance(roadbeds)) < min_roadbed_m:
        return None
    return (nx, ny)


def wall_clearance_violations(
    points: list[tuple[float, float]], buildings: Any, *, min_building_m: float = STREETLIGHT_MIN_BUILDING_CLEARANCE_M
) -> list[dict[str, Any]]:
    """Poles closer than `min_building_m` to any building footprint."""
    out: list[dict[str, Any]] = []
    if buildings is None or buildings.is_empty:
        return out
    for i, (x, y) in enumerate(points):
        d = float(Point(x, y).distance(buildings))
        if d < min_building_m - 1e-3:
            out.append({"index": i, "xy_nu": [round(x, 2), round(y, 2)], "distance_m": round(d, 3)})
    return out
