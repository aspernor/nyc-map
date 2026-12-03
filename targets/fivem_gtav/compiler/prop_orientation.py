"""Semantic facing for directional native GTA V street props (Layer 3 `prop_map.json` sockets).

Conventions (verified against vanilla city `.ymap` placements and the props' own `.yft` geometry; see the
`orientation` block in `prop_map.json` and `tests/test_prop_orientation.py`):

* `heading_deg` is a counter-clockwise rotation about +Z; a prop at heading `h` maps its local +Y axis to
  world `(-sin h, cos h)`. `compile_fivem.heading_deg_to_ymap_quat` stores RAGE's inverted placement
  quaternion `(0, 0, -sin(h/2), cos(h/2))` and `ymap_quat_to_heading_deg` decodes it back.
* Every directional archetype has a semantic *front*: the streetlight/traffic-signal arm, a mailbox's
  slot face, a bench's seat, a dumpster's lid opening, and so on. `yaw_offset_deg` is the heading that
  points the front along world +Y, so the heading that points it along a world direction `d` is
  `heading_of(d) + yaw_offset_deg`, where `heading_of(d) = atan2(-dx, dy)`.
* `facing` is the placement rule: `road` = front points perpendicular into the roadbed;
  `sidewalk` = front points away from the curb toward pedestrians/buildings (back to the street);
  `curb_parallel` = the front axis runs along the curb; `any` = rotationally symmetric enough not to matter.
"""
from __future__ import annotations

import math
from typing import Any, Iterable, Mapping

FACING_RULES = ("road", "sidewalk", "curb_parallel", "any")

# Fallback when `prop_map.json` has no `orientation` block (kept in sync with it by a test).
DEFAULT_ORIENTATION: dict[str, dict[str, Any]] = {}


def heading_of(dx: float, dy: float) -> float:
    """Heading (deg, CCW about +Z) that maps local +Y onto the world direction (dx, dy)."""
    return math.degrees(math.atan2(-float(dx), float(dy))) % 360.0


def heading_vector(heading_deg: float) -> tuple[float, float]:
    """World direction of local +Y for a prop at `heading_deg`."""
    h = math.radians(float(heading_deg))
    return (-math.sin(h), math.cos(h))


def ymap_quat_to_heading_deg(q: Any) -> float:
    """Decode a (Z-only) `CEntityDef.rotation` written by `heading_deg_to_ymap_quat`."""
    x, y, z, w = (float(q.x), float(q.y), float(q.z), float(q.w)) if hasattr(q, "w") else map(float, q)
    w = max(-1.0, min(1.0, w))
    # stored (0, 0, -sin(h/2), cos(h/2))  ->  h = 2 * atan2(-z, w)
    return math.degrees(2.0 * math.atan2(-z, w)) % 360.0


def load_orientation(prop_map: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """`archetype -> {"yaw_offset_deg": float, "facing": str}` from a loaded `prop_map.json` document."""
    out: dict[str, dict[str, Any]] = {k: dict(v) for k, v in DEFAULT_ORIENTATION.items()}
    block = (prop_map or {}).get("orientation") or {}
    for arch, rec in (block.get("archetypes") or {}).items():
        if not isinstance(rec, dict):
            continue
        facing = str(rec.get("facing") or "any")
        if facing not in FACING_RULES:
            raise ValueError(f"prop_map orientation: {arch} has unknown facing {facing!r}")
        out[str(arch).lower()] = {
            "yaw_offset_deg": float(rec.get("yaw_offset_deg") or 0.0) % 360.0,
            "facing": facing,
        }
    return out


def yaw_offset(orientation: Mapping[str, Mapping[str, Any]], archetype: str) -> float:
    rec = orientation.get(str(archetype).lower())
    return float(rec["yaw_offset_deg"]) if rec else 0.0


def facing_rule(orientation: Mapping[str, Mapping[str, Any]], archetype: str) -> str:
    rec = orientation.get(str(archetype).lower())
    return str(rec["facing"]) if rec else "any"


def front_heading_deg(orientation: Mapping[str, Mapping[str, Any]], archetype: str, dx: float, dy: float) -> float:
    """Entity heading that points `archetype`'s semantic front along world direction (dx, dy)."""
    return (heading_of(dx, dy) + yaw_offset(orientation, archetype)) % 360.0


def front_vector(orientation: Mapping[str, Mapping[str, Any]], archetype: str, heading_deg: float) -> tuple[float, float]:
    """World direction of `archetype`'s semantic front for an entity placed at `heading_deg`."""
    return heading_vector(float(heading_deg) - yaw_offset(orientation, archetype))


def curb_heading_deg(
    orientation: Mapping[str, Mapping[str, Any]],
    archetype: str,
    *,
    to_road: tuple[float, float],
    along_curb: tuple[float, float],
) -> float:
    """Heading for a curbside prop from its facing rule (`to_road` = unit normal from the prop into the roadbed)."""
    rule = facing_rule(orientation, archetype)
    if rule == "road":
        return front_heading_deg(orientation, archetype, *to_road)
    if rule == "sidewalk":
        return front_heading_deg(orientation, archetype, -to_road[0], -to_road[1])
    # curb_parallel / any: front axis along the curb
    return front_heading_deg(orientation, archetype, *along_curb)


def orientation_violations(
    entities: Iterable[tuple[str, float, float, float]],
    *,
    roadbeds: Any,
    orientation: Mapping[str, Mapping[str, Any]],
    min_dot: float = 0.7,
    max_road_dist_m: float = 25.0,
    curb_band_m: float = 3.0,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Check `(archetype, x, y, heading_deg)` placements (same XY frame as `roadbeds`) against facing rules.

    `road` props must point their front at the nearest roadbed (`dot >= min_dot`); `sidewalk` props must
    point it away from the nearest roadbed (`dot <= -min_dot`) and not into a roadbed 1 m ahead;
    `curb_parallel` props within `curb_band_m` of the roadbed must keep the front within `acos(min_dot)` of
    the curb line (fence/barrier runs further away, e.g. court cages, follow their own edges).
    Returns (violations, checked-count per rule).
    """
    from shapely.geometry import Point
    from shapely.ops import nearest_points

    bad: list[dict[str, Any]] = []
    checked = {"road": 0, "sidewalk": 0, "curb_parallel": 0}
    if roadbeds is None or roadbeds.is_empty:
        return bad, checked
    for arch, x, y, hdg in entities:
        rule = facing_rule(orientation, arch)
        if rule == "any":
            continue
        p = Point(float(x), float(y))
        if roadbeds.contains(p):
            continue  # in-road props (cones, delineators on the roadbed) have no curb side
        q = nearest_points(roadbeds, p)[0]
        dist = p.distance(q)
        if dist < 1e-6 or dist > max_road_dist_m or (rule == "curb_parallel" and dist > curb_band_m):
            continue
        rx, ry = (q.x - p.x) / dist, (q.y - p.y) / dist
        fx, fy = front_vector(orientation, arch, hdg)
        dot = fx * rx + fy * ry
        checked[rule] += 1
        ok = True
        if rule == "road":
            ok = dot >= min_dot
        elif rule == "sidewalk":
            ok = dot <= -min_dot and not roadbeds.contains(Point(p.x + fx, p.y + fy))
        elif rule == "curb_parallel":
            ok = abs(dot) <= math.sqrt(max(0.0, 1.0 - min_dot * min_dot))
        if not ok:
            bad.append({"archetype": arch, "xy": [round(float(x), 2), round(float(y), 2)],
                        "heading_deg": round(float(hdg), 1), "rule": rule, "dot_to_road": round(dot, 3),
                        "road_dist_m": round(dist, 2)})
    return bad, checked
