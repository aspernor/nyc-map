"""Topology-clean source ground surfaces before they become render meshes.

NYC Planimetric layers can represent one athletic facility using several
overlapping sport/class polygons.  Rendering those source rows independently
creates stacked triangles, flickering surfaces, and artificial slabs.  This
module preserves the surveyed union while resolving only mutually-exclusive
ground classes according to an explicit, documented precedence.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Iterable

try:
    from shapely.geometry import GeometryCollection, MultiPolygon, Polygon
    from shapely.ops import unary_union
except ImportError:  # pragma: no cover - stdlib fallback for lightweight checks
    GeometryCollection = MultiPolygon = Polygon = None  # type: ignore[assignment]
    unary_union = None  # type: ignore[assignment]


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


def _parts(geometry: Any) -> list[Any]:
    if Polygon is not None and isinstance(geometry, Polygon):
        return [] if geometry.is_empty else [geometry]
    if MultiPolygon is not None and isinstance(geometry, (MultiPolygon, GeometryCollection)):
        return [part for part in geometry.geoms if isinstance(part, Polygon) and not part.is_empty]
    return []


def _polygon(record: Any, *, athletic: bool) -> Any | None:
    if Polygon is None:
        return None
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


def _record(polygon: Any, *, athletic: bool) -> dict[str, Any]:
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


def _slot_polygons_local(
    slots: Iterable[dict[str, Any]],
    origin_xy: tuple[float, float] = (0.0, 0.0),
) -> list[Any]:
    """Convert world-space ``slots_manifest.json`` footprints into local polygons."""
    if Polygon is None:
        return []
    ox, oy = float(origin_xy[0]), float(origin_xy[1])
    out: list[Any] = []
    for slot in slots:
        ring = slot.get("footprint_polygon_world") if isinstance(slot, dict) else None
        if not ring or len(ring) < 3:
            continue
        local_ring = [(float(p[0]) - ox, float(p[1]) - oy) for p in ring]
        poly = Polygon(local_ring)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if isinstance(poly, Polygon) and poly.area > 0.01:
            out.append(poly)
    return out


def subtract_slot_cutouts(
    features: dict[str, Any],
    slots: Iterable[dict[str, Any]] | None = None,
    *,
    origin_xy: tuple[float, float] = (0.0, 0.0),
) -> dict[str, Any]:
    """Subtract every slot ``footprint_polygon_world`` from base ground surfaces.

    Guarantees each Layer B slot sits inside a clean hole in Layer A
    ``nyc_base_world`` with zero coplanar overlap.
    """
    if slots is None:
        from src.gis.ground import load_slots_manifest
        slots = load_slots_manifest()
    slot_polys = _slot_polygons_local(slots, origin_xy=origin_xy)
    if not slot_polys or unary_union is None:
        return dict(features)

    cutout_union = unary_union(slot_polys)
    result = dict(features)
    for key in GROUND_PRECEDENCE:
        athletic = key == "athletic_courts"
        polygons = [
            polygon
            for row in features.get(key, []) or []
            if (polygon := _polygon(row, athletic=athletic)) is not None
        ]
        if not polygons:
            continue
        trimmed = unary_union(polygons).difference(cutout_union)
        parts = [part for part in _parts(trimmed) if part.area > 0.01]
        result[key] = [_record(part, athletic=athletic) for part in parts]
    return result


def snap_boundary_vertices_to_slot_pad_z(
    vertices_xyz: list[list[float]] | list[tuple[float, float, float]],
    slots: Iterable[dict[str, Any]],
    *,
    origin_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
    tol_m: float = 2.5,
) -> tuple[list[list[float]], int]:
    """Lock base-ground perimeter vertices touching a slot boundary to exact ``pad_z``."""
    from src.gis.ground import _dist_point_to_ring, _point_in_ring

    ox, oy, oz = float(origin_xyz[0]), float(origin_xyz[1]), float(origin_xyz[2])
    slot_list = [s for s in slots if isinstance(s, dict) and s.get("footprint_polygon_world")]
    snapped: list[list[float]] = []
    locked_count = 0
    for v in vertices_xyz:
        lx, ly, lz = float(v[0]), float(v[1]), float(v[2])
        wx, wy = lx + ox, ly + oy
        new_z = lz
        for slot in slot_list:
            ring = slot["footprint_polygon_world"]
            if _point_in_ring(wx, wy, ring) or _dist_point_to_ring(wx, wy, ring) <= tol_m:
                new_z = float(slot["pad_z"]) - oz
                locked_count += 1
                break
        snapped.append([lx, ly, new_z])
    return snapped, locked_count


def canonicalize_ground_features(
    features: dict[str, Any],
    *,
    slots: Iterable[dict[str, Any]] | None = None,
    origin_xy: tuple[float, float] = (0.0, 0.0),
) -> dict[str, Any]:
    """Return source-only, non-overlapping ground features for mesh emission.

    When ``slots`` are provided, every slot ``footprint_polygon_world`` is
    subtracted first so base ground surfaces leave a clean hole with zero
    coplanar overlap.
    """
    if Polygon is None or unary_union is None:
        return dict(features)
    canonical = dict(features)
    occupied: list[Any] = _slot_polygons_local(slots, origin_xy=origin_xy) if slots else []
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
