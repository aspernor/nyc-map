"""Topology-clean source ground surfaces before they become render meshes.

NYC Planimetric layers can represent one athletic facility using several
overlapping sport/class polygons.  Rendering those source rows independently
creates stacked triangles, flickering surfaces, and artificial slabs.  This
module preserves the surveyed union while resolving only mutually-exclusive
ground classes according to an explicit, documented precedence.
"""
from __future__ import annotations

from typing import Any

from shapely.geometry import GeometryCollection, MultiPolygon, Polygon
from shapely.ops import unary_union


# Higher entries own shared boundary area.  This mirrors physical surface
# hierarchy: roadbed, then walkable pedestrian surface, then lots/recreation,
# with landscaped ground last.  It never invents geometry; it only removes
# duplicate/occluded pieces of supplied source polygons.
GROUND_PRECEDENCE = (
    "road_pavements",
    "sidewalks",
    "parking_lots",
    "athletic_courts",
    "grass_lawns",
)


def _parts(geometry: Any) -> list[Polygon]:
    if isinstance(geometry, Polygon):
        return [] if geometry.is_empty else [geometry]
    if isinstance(geometry, (MultiPolygon, GeometryCollection)):
        return [part for part in geometry.geoms if isinstance(part, Polygon) and not part.is_empty]
    return []


def _polygon(record: Any, *, athletic: bool) -> Polygon | None:
    data = record.get("poly", record) if athletic and isinstance(record, dict) else record
    if not isinstance(data, dict):
        return None
    outer = data.get("outer") or data.get("pts") or data.get("footprint_xy") or []
    holes = data.get("holes") or []
    if not isinstance(outer, list) or len(outer) < 3:
        return None
    try:
        polygon = Polygon(outer, holes)
    except (TypeError, ValueError):
        return None
    if not polygon.is_valid:
        polygon = polygon.buffer(0)
    return polygon if isinstance(polygon, Polygon) and polygon.area > 0.01 else None


def _record(polygon: Polygon, *, athletic: bool) -> dict[str, Any]:
    raw = {
        "outer": [[round(float(x), 4), round(float(y), 4)] for x, y in list(polygon.exterior.coords)[:-1]],
        "holes": [
            [[round(float(x), 4), round(float(y), 4)] for x, y in list(ring.coords)[:-1]]
            for ring in polygon.interiors
        ],
    }
    # Keep the historic court wrapper so all existing consumers, including the
    # source-reliability gate, can read the canonical form.
    return {"poly": raw, "sport": "multi_use"} if athletic else raw


def canonicalize_ground_features(features: dict[str, Any]) -> dict[str, Any]:
    """Return source-only, non-overlapping ground features for mesh emission.

    Unknown keys (fences, sockets, water metadata) are retained untouched.  No
    fallback surface is introduced when a class becomes empty after subtracting
    its authoritative higher-precedence neighbours.
    """
    canonical = dict(features)
    occupied: list[Polygon] = []
    for key in GROUND_PRECEDENCE:
        athletic = key == "athletic_courts"
        polygons = [
            polygon
            for row in features.get(key, []) or []
            if (polygon := _polygon(row, athletic=athletic)) is not None
        ]
        if not polygons:
            canonical[key] = []
            continue
        merged = unary_union(polygons)
        if occupied:
            merged = merged.difference(unary_union(occupied))
        parts = [part for part in _parts(merged) if part.area > 0.01]
        canonical[key] = [_record(part, athletic=athletic) for part in parts]
        occupied.extend(parts)
    return canonical
