"""Hero-infrastructure quarantine for grade-separated corridors (rail, depressed roads, bridges).

Procedurally extruded trenches, rail cuts, bridge decks, parapets, piers and underpass portals read
as broken "box slop" next to hand-modelled hero assets. In quarantine mode the slot compiler:

* records every grade-separated corridor in ``hero_infrastructure_manifest.json`` (stable ids,
  source OSM ids/tags, centerlines, footprints, grade, crossings) for per-slot hero modelling;
* strips the procedural geometry for those corridors out of ``elevation_decks``;
* fills each corridor footprint with a flat at-grade placeholder surface so no sky holes appear
  until the hero asset lands.

Hand-authored fields on manifest entries (``status``, ``hero_asset``, ``notes``, ``override``) are
preserved across regeneration, so per-slot hero overrides survive procedural rebuilds.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

try:  # pragma: no cover
    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import unary_union
except Exception:  # pragma: no cover
    LineString = None  # type: ignore[assignment]
    Point = None  # type: ignore[assignment]
    Polygon = None  # type: ignore[assignment]
    unary_union = None  # type: ignore[assignment]

from src.gis.mesh_hygiene import iter_polygons, quality_triangulate_polygon

MANIFEST_FILENAME = "hero_infrastructure_manifest.json"
MANIFEST_SCHEMA_VERSION = 1
PRESERVED_ENTRY_FIELDS = ("status", "hero_asset", "notes", "override")

# Procedural grade-separation geometry withheld from the slice while a corridor is quarantined.
QUARANTINED_DECK_KEYS: tuple[str, ...] = (
    "trench_deck_tris",
    "trench_retaining_walls",
    "trench_retaining_wall_ztops",
    "trench_jersey_barriers",
    "rail_ballast_tris",
    "rail_retaining_walls",
    "rail_retaining_wall_ztops",
    "bridge_deck_tris",
    "bridge_asphalt_tris",
    "bridge_parapets",
    "grade_bridge_deck_tris",
    "grade_bridge_asphalt_tris",
    "grade_bridge_parapets",
    "elevated_bridge_deck_tris",
    "elevated_bridge_asphalt_tris",
    "elevated_bridge_parapets",
    "bridge_piers",
    "elevated_rail_piers",
    "rail_underpass_portals",
)

# Flat at-grade placeholder surfaces (z is slot-local metres above the Layer 0 datum).
PLACEHOLDER_STYLE: dict[str, dict[str, Any]] = {
    "rail_corridor": {"material": "Surface_Rail_Ballast", "z": 0.05},
    "depressed_roadway": {"material": "Ground_Asphalt", "z": 0.00},
    "bridge_over_water": {"material": "Ground_Concrete", "z": 0.05},
}

_RAIL_LINE_TYPES = {"rail", "subway", "light_rail", "narrow_gauge"}
_VEHICULAR = {
    "motorway", "trunk", "primary", "secondary", "tertiary", "residential", "unclassified",
    "living_street", "service", "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link",
}


def _r(v: float, nd: int = 3) -> float:
    return round(float(v), nd)


def _line_pts(geom: Any) -> list[list[float]]:
    return [[_r(x), _r(y)] for x, y in list(geom.coords)]


def _rings(geom: Any, min_area: float = 0.5) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for p in iter_polygons(geom):
        if p.area < min_area:
            continue
        out.append({
            "ext": [[_r(x), _r(y)] for x, y in list(p.exterior.coords)[:-1]],
            "holes": [[[_r(x), _r(y)] for x, y in list(r.coords)[:-1]] for r in p.interiors if len(r.coords) >= 4],
        })
    return out


def _geom_or_empty(g: Any) -> Any:
    return g if g is not None and not g.is_empty else Polygon()


def _crossings(footprint: Any, layers: dict[str, Any]) -> list[str]:
    hits: list[str] = []
    for name, g in layers.items():
        if g is not None and not g.is_empty and footprint.intersects(g) and footprint.intersection(g).area >= 4.0:
            hits.append(name)
    return hits


def _rail_grade(rw: dict[str, Any]) -> str:
    layer = int(rw.get("layer") or 0)
    if rw.get("bridge") or layer >= 1:
        return "elevated"
    if rw.get("tunnel") or layer <= -2:
        return "tunnel"
    if layer < 0:
        return "sunken"
    return "at_grade"


def build_hero_infrastructure_manifest(
    *,
    slot_id: str,
    roads: list[dict[str, Any]],
    railways: list[dict[str, Any]],
    elev_decks: dict[str, Any],
    rail_corridor_geom: Any,
    trench_corridor_geom: Any,
    water_geom: Any,
    slot_poly_nu: Any,
    quarantined: bool = True,
    existing: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Describe every grade-separated corridor in the slice as a hero-modelling work item."""
    rail_corridor = _geom_or_empty(rail_corridor_geom)
    trench_corridor = _geom_or_empty(trench_corridor_geom)
    water = _geom_or_empty(water_geom)
    grade_bridge = _geom_or_empty(elev_decks.get("grade_bridge_deck_geom"))
    elev_bridge = _geom_or_empty(elev_decks.get("elevated_bridge_deck_geom"))
    bridge_all = _geom_or_empty(elev_decks.get("bridge_deck_geom"))
    entries: list[dict[str, Any]] = []
    span_layers = {"water": water, "rail_corridor": rail_corridor, "depressed_roadway": trench_corridor}

    # 1. Railway lines & platforms (one entry per OSM way; split segments of one way are merged)
    by_id: dict[str, list[dict[str, Any]]] = {}
    for rw in railways:
        by_id.setdefault(str(rw.get("id") or f"rw_{len(by_id)}"), []).append(rw)
    for rid, parts in sorted(by_id.items()):
        rw0 = parts[0]
        kind_src = str(rw0.get("railway") or "rail")
        if kind_src == "platform":
            ring_polys = [Polygon(p["ring"]).buffer(0) for p in parts if len(p.get("ring") or []) >= 3]
            fp = unary_union(ring_polys).buffer(0) if ring_polys else Polygon()
            entries.append({
                "id": f"rail_platform:{rid}",
                "kind": "rail_platform",
                "source": {"osm_id": rid, "railway": kind_src, "name": str(rw0.get("name") or ""), "layer": int(rw0.get("layer") or 0)},
                "grade": _rail_grade(rw0),
                "footprint_rings": _rings(fp),
                "area_m2": _r(fp.area, 1),
                "in_slot": bool(not fp.is_empty and fp.intersects(slot_poly_nu)),
            })
            continue
        if kind_src not in _RAIL_LINE_TYPES:
            continue
        lines = [LineString(p["pts"]) for p in parts if len(p.get("pts") or []) >= 2]
        if not lines:
            continue
        grade = _rail_grade(rw0)
        fp = unary_union([ln.buffer(4.2, cap_style=2, join_style=2) for ln in lines]).buffer(0)
        if grade == "at_grade" and not rail_corridor.is_empty:
            clipped = rail_corridor.intersection(unary_union([ln.buffer(8.0, cap_style=2) for ln in lines])).buffer(0)
            if not clipped.is_empty:
                fp = clipped
        entries.append({
            "id": f"rail_line:{rid}",
            "kind": "rail_line",
            "source": {
                "osm_id": rid,
                "railway": kind_src,
                "name": str(rw0.get("name") or ""),
                "layer": int(rw0.get("layer") or 0),
                "bridge": bool(rw0.get("bridge")),
            },
            "grade": grade,
            "procedural_z_hint_m": 5.65 if grade == "elevated" else -1.62,
            "centerlines_nu": [_line_pts(ln) for ln in lines],
            "length_m": _r(sum(ln.length for ln in lines), 1),
            "corridor_width_m": 8.4,
            "footprint_rings": _rings(fp),
            "crosses": _crossings(fp, {"water": water, "depressed_roadway": trench_corridor, "bridge_deck": bridge_all}),
            "in_slot": bool(any(ln.intersects(slot_poly_nu) for ln in lines)),
        })

    # 2. Depressed roadways (trench carriageways & ramps) and road bridges
    rd_groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for rd in roads:
        pts = rd.get("pts") or []
        if len(pts) < 2:
            continue
        is_bridge = bool(rd.get("bridge")) or int(rd.get("layer") or 0) > 0
        is_dep = bool(rd.get("depressed")) or int(rd.get("layer") or 0) < 0
        if is_dep:
            rd_groups.setdefault(("depressed_roadway", str(rd.get("id") or "")), []).append(rd)
        elif is_bridge:
            rd_groups.setdefault(("road_bridge", str(rd.get("id") or "")), []).append(rd)
    for (kind, rid), parts in sorted(rd_groups.items()):
        rd0 = parts[0]
        w_m = float(rd0.get("width_m") or 9.0)
        lines = [LineString(p["pts"]) for p in parts]
        hw = str(rd0.get("highway") or "")
        src = {"osm_id": rid, "name": str(rd0.get("name") or ""), "highway": hw, "layer": int(rd0.get("layer") or 0), "width_m": w_m}
        if kind == "depressed_roadway":
            fp = unary_union([ln.buffer(0.5 * w_m + 0.55, cap_style=2, join_style=2) for ln in lines]).buffer(0)
            entries.append({
                "id": f"depressed_roadway:{rid}",
                "kind": "depressed_roadway",
                "source": src,
                "grade": "depressed",
                "procedural_z_hint_m": -5.2,
                "centerlines_nu": [_line_pts(ln) for ln in lines],
                "length_m": _r(sum(ln.length for ln in lines), 1),
                "footprint_rings": _rings(fp),
                "crosses": _crossings(fp, {"rail_corridor": rail_corridor, "bridge_deck": bridge_all}),
                "in_slot": bool(any(ln.intersects(slot_poly_nu) for ln in lines)),
            })
            continue
        fp = unary_union([ln.buffer(0.5 * w_m + 1.15, cap_style=2, join_style=2) for ln in lines]).buffer(0)
        on_deck = (not bridge_all.is_empty) and fp.intersects(bridge_all) and fp.intersection(bridge_all).area >= 4.0
        if not on_deck:
            continue  # bridge-tagged path the deck builder already ignored (e.g. footway over a cul-de-sac)
        is_elev = (not elev_bridge.is_empty) and fp.intersection(elev_bridge).area > fp.intersection(grade_bridge).area
        entries.append({
            "id": f"road_bridge:{rid}",
            "kind": "road_bridge" if hw in _VEHICULAR else "footbridge",
            "source": src,
            "grade": "elevated_viaduct" if is_elev else "grade_overpass",
            "procedural_z_hint_m": 5.45 if is_elev else 0.05,
            "centerlines_nu": [_line_pts(ln) for ln in lines],
            "length_m": _r(sum(ln.length for ln in lines), 1),
            "deck_width_m": _r(w_m + 2.3, 2),
            "footprint_rings": _rings(fp.intersection(bridge_all).buffer(0)),
            "spans": _crossings(fp, span_layers),
            "in_slot": bool(any(ln.intersects(slot_poly_nu) for ln in lines)),
        })

    # 3. Rail underpass portals (procedural tunnel-mouth markers)
    for i, rp in enumerate(elev_decks.get("rail_underpass_portals") or []):
        cx, cy = rp["center_nu"]
        entries.append({
            "id": f"rail_underpass_portal:{_r(cx, 1)}_{_r(cy, 1)}",
            "kind": "rail_underpass_portal",
            "grade": "portal",
            "center_nu": [_r(cx), _r(cy)],
            "dir_nu": rp.get("dir_nu"),
            "width_m": rp.get("width_m"),
            "clear_height_m": rp.get("clear_height_m"),
            "procedural_z_hint_m": rp.get("z_base"),
            "in_slot": bool(slot_poly_nu.buffer(1.0).contains(Point(cx, cy))),
        })

    # Preserve hand-authored per-slot hero overrides across regeneration
    prev = {str(e.get("id")): e for e in ((existing or {}).get("entries") or []) if isinstance(e, dict)}
    for e in entries:
        e.setdefault("status", "quarantined" if quarantined else "procedural")
        e.setdefault("hero_asset", None)
        old = prev.get(e["id"])
        if old:
            for f in PRESERVED_ENTRY_FIELDS:
                if f in old and old[f] not in (None, ""):
                    e[f] = old[f]
    orphaned = [prev[k] for k in sorted(prev) if k not in {e["id"] for e in entries} and any(prev[k].get(f) for f in ("hero_asset", "override", "notes"))]

    counts: dict[str, int] = {}
    for e in entries:
        counts[e["kind"]] = counts.get(e["kind"], 0) + 1
    reserved = unary_union([g for g in (rail_corridor, trench_corridor) if not g.is_empty]) if (not rail_corridor.is_empty or not trench_corridor.is_empty) else Polygon()
    return {
        "schema_version": MANIFEST_SCHEMA_VERSION,
        "slot_id": slot_id,
        "quarantined": bool(quarantined),
        "policy": (
            "Grade-separated corridors are hero-modelled per slot. While quarantined, procedural trench/rail/"
            "bridge/portal geometry is withheld and each corridor footprint gets a flat at-grade placeholder."
        ),
        "counts": counts,
        "reserved_corridor_rings": _rings(reserved),
        "reserved_corridor_area_m2": _r(reserved.area, 1) if not reserved.is_empty else 0.0,
        "entries": entries,
        "orphaned_overrides": orphaned,
    }


def quarantine_elevation_decks(decks: dict[str, Any]) -> tuple[dict[str, Any], dict[str, int]]:
    """Return a copy of serialized ``elevation_decks`` with procedural grade-separation geometry removed."""
    out = dict(decks)
    removed: dict[str, int] = {}
    for k in QUARANTINED_DECK_KEYS:
        if k in out:
            n = len(out[k] or [])
            if n:
                removed[k] = n
            out[k] = []
    return out, removed


def build_corridor_placeholders(
    *,
    rail_corridor_geom: Any,
    trench_corridor_geom: Any,
    bridge_deck_geom: Any,
    water_geom: Any,
    max_edge_m: float = 6.0,
) -> list[dict[str, Any]]:
    """Flat at-grade surfaces that fill quarantined corridor footprints (no sky holes, no fake trenches)."""
    rail = _geom_or_empty(rail_corridor_geom)
    trench = _geom_or_empty(trench_corridor_geom)
    if not trench.is_empty and not rail.is_empty:
        trench = trench.difference(rail).buffer(0)
    bridge_water = Polygon()
    bd = _geom_or_empty(bridge_deck_geom)
    wt = _geom_or_empty(water_geom)
    if not bd.is_empty and not wt.is_empty:
        bridge_water = bd.intersection(wt).buffer(0)
    out: list[dict[str, Any]] = []
    for kind, geom in (("rail_corridor", rail), ("depressed_roadway", trench), ("bridge_over_water", bridge_water)):
        if geom.is_empty or geom.area < 1.0:
            continue
        style = PLACEHOLDER_STYLE[kind]
        tris = quality_triangulate_polygon(geom, max_edge_m=max_edge_m, snap_m=0.0)
        if tris:
            out.append({"kind": kind, "material": style["material"], "z": style["z"], "area_m2": _r(geom.area, 1), "tris": tris})
    return out


def quarantined_railway_ids(manifest: dict[str, Any]) -> list[str]:
    if not manifest.get("quarantined"):
        return []
    ids = []
    for e in manifest.get("entries") or []:
        if e.get("kind") in ("rail_line", "rail_platform") and e.get("status", "quarantined") == "quarantined":
            ids.append(str((e.get("source") or {}).get("osm_id") or ""))
    return sorted(i for i in ids if i)


def load_manifest(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    except Exception:
        return None


def write_manifest(path: Path, manifest: dict[str, Any]) -> None:
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
