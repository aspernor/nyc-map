#!/usr/bin/env python3
"""Ingest Studio mega-data exports into a slot's `site_gis/` (Phase 4A/4B).

Deterministic: the same inputs always produce byte-identical outputs (sorted keys, rounded coordinates,
no timestamps). Run one slot (`--slot bx_rpt`) or every slot in the Studio master index (`--all-wave1`).

Inputs (per slot):
  refs/studio_exports/all_18_mlos_master_index.json        slot list + canonical origins
  refs/studio_exports/all_18_mlos_building_colors.json     building colours for all 18 slots
  refs/mlo_ground_truth/<slot>/site_gis/<slot>_building_colors.json      (preferred when present)
  refs/mlo_ground_truth/<slot>/site_gis/<slot>_full_slice_complete.json  (atlas tiles; its hero_closeups are ignored)
  builds/<slot>/qa_refs/atlas/<slot>_*.json and builds/all_18_mlos_*.json  (raw 6-inch atlas generator
      output from scripts/build_all_mlo_atlases.py + build_all_mlo_building_colors.py; used when the
      site_gis / refs/studio_exports copies are absent)
  refs/mlo_ground_truth/<slot>/site_gis/site_features.json, aerial_bounds.json, building_overrides.json

Outputs (in the same `site_gis/`, schemas read by `src/gis/tier_placements.py`):
  tier1_native_placements.json, tier2_modular_kit_placements.json, building_material_buckets.json,
  studio_building_enrichment.json, feature_routing.json, studio_ingest_report.json

Uniform 64-tile pipeline: every slot builds only from its atlas tiles + public NYC ground data. Bespoke
hero closeups and Tier 3 landmarks are retired; their features route like any other atlas feature.

Data guards: (1) every Studio item is re-anchored from its own `gps_latlon` into the slot's canonical
origin (hero closeups use a different export origin); (2) buildings join by BIN first, empty-BIN
near-duplicates (IoU > 0.5) are dropped; (3) colours are clamped into the dark East Coast palette and
shadow-tainted dark-navy samples are discarded. See `src/gis/studio_ingest.py`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.arch.facade_kit import entry_t as _kit_entry_t, stoop_steps, storefront_bay_layout  # noqa: E402
from src.gis.studio_ingest import (  # noqa: E402
    ROOF_BUCKET_MATERIAL,
    address_street,
    classify_edges,
    classify_typology,
    iter_studio_items,
    match_buildings,
    nearest_bucket_material,
    normalize_item,
    rgb01_to_hex,
    roof_bucket,
    roof_bucket_material,
    street_key,
    wall_bucket,
)

STUDIO_DIR = REPO / "refs" / "studio_exports"
MASTER_INDEX = STUDIO_DIR / "all_18_mlos_master_index.json"
ALL_COLORS = STUDIO_DIR / "all_18_mlos_building_colors.json"
# Where scripts/build_all_mlo_atlases.py & build_all_mlo_building_colors.py write (builds/ is not in git)
ATLAS_BUILDS_DIR = REPO / "builds"
ATLAS_MASTER_INDEX = ATLAS_BUILDS_DIR / "all_18_mlos_atlas_index.json"
ATLAS_MASTER_COLORS = ATLAS_BUILDS_DIR / "all_18_mlos_building_colors_master.json"


def studio_slot_file(slot_id: str, site_gis: Path, suffix: str) -> Path | None:
    """`<slot>_<suffix>` from the slot's site_gis, else from the atlas generator's builds/<slot>/qa_refs/atlas/."""
    for cand in (site_gis / f"{slot_id}_{suffix}", ATLAS_BUILDS_DIR / slot_id / "qa_refs" / "atlas" / f"{slot_id}_{suffix}"):
        if cand.is_file():
            return cand
    return None


def master_file(primary: Path, fallback: Path) -> Path:
    return primary if primary.is_file() else fallback
SCHEMA_VERSION = 1

# --- Tier 1: Studio item name -> native socket (first match wins) -----------------------------------
TIER1_RULES: tuple[tuple[str, str, str], ...] = (
    # (category, name regex, socket)
    ("light_pole", r"double-arm", "streetlight_double_ny"),
    ("light_pole", r"parking deck light", "streetlight_single_ny"),
    ("light_pole", r"floodlight", "streetlight_single_ny"),
    ("light_pole", r"esplanade|pedestrian light", "courtyard_light_ny"),
    ("light_pole", r"cobra|streetlight", "streetlight_cobra_ny"),
    ("bench_prop", r"hydrant", "fire_hydrant_ny"),
    ("bench_prop", r"pay kiosk|muni.?meter", "muni_meter_ny"),
    ("bench_prop", r"bollard", "bollard_ny"),
    ("fence_gate", r"bollard", "bollard_ny"),
    ("bench_prop", r"bench", "bench_courtyard_ny"),
    ("vegetation_tree", r"sidewalk tree pit", "tree_street_maple_ny"),
    ("vegetation_tree", r"park deciduous tree stand", "tree_maple_large_ny"),
    ("bench_prop", r"bus stop", "bus_shelter_ny"),
    ("vegetation_tree", r"shade tree cluster", "tree_courtyard_oak_ny"),
)
# Same-socket rows closer than this are one physical object (4 m atlas tile overlap + hero/atlas overlap)
TIER1_DEDUP_RADIUS_M: dict[str, float] = {
    "streetlight_cobra_ny": 4.0, "streetlight_double_ny": 4.0, "streetlight_single_ny": 3.0,
    "courtyard_light_ny": 3.0, "fire_hydrant_ny": 2.5, "muni_meter_ny": 1.5, "bollard_ny": 0.9,
    "bench_courtyard_ny": 0.7, "tree_street_maple_ny": 2.5, "tree_maple_large_ny": 3.0, "bus_shelter_ny": 6.0,
    "tree_courtyard_oak_ny": 3.0,
}
# Directional sockets the compiler orients from the roadbed (prop_map.json `orientation` facing rules)
AUTO_ORIENT_SOCKETS = frozenset({"streetlight_cobra_ny", "streetlight_double_ny", "streetlight_single_ny",
                                 "fire_hydrant_ny", "muni_meter_ny"})

LINEAR_RULES: tuple[tuple[str, str, str], ...] = (
    ("road_marking", r"crosswalk", "crosswalk"),
    ("road_marking", r"bike lane", "bike_lane"),
    ("stair_ramp", r"cycleway|greenway", "bike_path"),
    ("stair_ramp", r"curb-cut", "curb_cut_ramp"),
    ("road_marking", r"curb-cut", "curb_cut_ramp"),
    ("fence_gate", r"wall line|perimeter wall|masonry wall", "wall"),
    ("fence_gate", r"chain-link|fence line|iron fence|enclosure fence", "fence"),
    ("fence_gate", r"seawall|railing", "railing"),
    ("fence_gate", r"security gate|lift gate", "gate"),
)

# --- Phase 5B: resolve linear runs against what the build already renders from public data ----------
LINEAR_COVER_TOL_M = {"fence": 2.0, "wall": 2.0, "bike_lane": 8.0, "bike_path": 8.0}
LINEAR_COVER_MIN_FRAC = 0.6
GATE_COVER_M = 6.0
FENCE_PANEL_Z_M = 0.04


def resolve_linear_runs(linear: list[dict[str, Any]], site_gis: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Mark every atlas linear run `covered` (already built from OSM barriers / DOT bike lanes / court and
    parking fences), `emit` (fence -> native chain-link panels; wall -> masonry wall mesh in the slice
    build) or `skipped` (no geometry the build can honour). Returns the native fence panel rows."""
    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import unary_union

    sys.path.insert(0, str(REPO))
    from src.gis.land_cover import fence_panel_placements

    def _lines(pts_list):
        out = [LineString(p) for p in pts_list if p and len(p) >= 2]
        return unary_union(out) if out else None

    barriers = _read(site_gis / "site_barriers.json") if (site_gis / "site_barriers.json").is_file() else {}
    comp = _read(site_gis / "site_compiled_layers.json") if (site_gis / "site_compiled_layers.json").is_file() else {}
    ways = barriers.get("way_barriers") or []
    fence_src = [w["pts"] for w in ways if str(w.get("barrier")) not in ("wall", "retaining_wall")]
    fence_src += [seg for lot in comp.get("parking_lots") or [] for seg in lot.get("fence_segments") or []]
    for pit in comp.get("pitches") or []:
        obb = pit.get("obb_corners")
        if isinstance(obb, list) and len(obb) == 4:
            fence_src.append(list(obb) + [obb[0]])
    gis = {
        "fence": _lines(fence_src),
        "wall": _lines([w["pts"] for w in ways if str(w.get("barrier")) in ("wall", "retaining_wall")]),
        "bike_lane": _lines([b.get("pts") for b in comp.get("bike_lanes") or []]),
    }
    # Off-street greenways (OSM highway=cycleway) are paved as paths through the ground partition
    sf_doc = _read(site_gis / "site_features.json") if (site_gis / "site_features.json").is_file() else {}
    cyc = _lines([r.get("pts") for r in sf_doc.get("roads") or [] if r.get("highway") == "cycleway"])
    gis["bike_path"] = gis["bike_lane"]
    cyc_cover = cyc
    gates = [Point(n["xy_nu"]) for n in barriers.get("node_barriers") or [] if n.get("xy_nu")]
    stats: dict[str, Any] = {}
    panels: list[dict[str, Any]] = []
    for lf in linear:
        kind = lf["kind"]
        geom = None
        if lf.get("line_nu") and len(lf["line_nu"]) >= 2:
            geom = LineString(lf["line_nu"])
        elif lf.get("poly_nu") and len(lf["poly_nu"]) >= 3:
            geom = Polygon(lf["poly_nu"]).exterior
        if kind == "gate":
            xy = lf.get("xy_nu")
            near = xy is not None and any(g.distance(Point(xy)) <= GATE_COVER_M for g in gates)
            res = "covered:osm_gate_node" if near else "skipped:point_gate_without_run"
        elif geom is None or geom.length < 0.5:
            res = "skipped:no_geometry"
        else:
            ref = gis.get(kind)
            frac = 0.0
            if ref is not None and not ref.is_empty:
                frac = geom.intersection(ref.buffer(LINEAR_COVER_TOL_M.get(kind, 2.0))).length / geom.length
            dot_frac = frac
            if kind in ("bike_lane", "bike_path") and frac < LINEAR_COVER_MIN_FRAC and cyc_cover is not None:
                frac = geom.intersection(cyc_cover.buffer(LINEAR_COVER_TOL_M[kind])).length / geom.length
            if kind in ("bike_lane", "bike_path") and frac >= LINEAR_COVER_MIN_FRAC and dot_frac < LINEAR_COVER_MIN_FRAC:
                res = "covered:osm_cycleway_path"  # greenway paved as a path by the ground partition
            elif frac >= LINEAR_COVER_MIN_FRAC:
                res = {"fence": "covered:osm_or_site_fence", "wall": "covered:osm_wall",
                       "bike_lane": "covered:dot_bike_lane", "bike_path": "covered:dot_bike_lane"}.get(kind, "covered")
            elif kind == "fence":
                rows = fence_panel_placements([[list(c) for c in geom.coords]], socket="chainlink_fence_ny",
                                              panel_m=3.05, source=f"{lf['source']}:panel")
                for r in rows:
                    r["z_offset_m"] = FENCE_PANEL_Z_M
                panels.extend(rows)
                res = "emit:native_chainlink_panels"
                lf["panels"] = len(rows)
            elif kind == "wall":
                res = "emit:masonry_wall_mesh"
            elif kind in ("bike_lane", "bike_path"):
                res = "skipped:centerline_without_side_or_width"
            else:
                res = "skipped:no_consumer"
            lf["covered_frac"] = _r(frac, 3)
        lf["resolution"] = res
        k = f"{kind}:{res}"
        stats[k] = stats.get(k, 0) + 1
    stats["fence_panels"] = len(panels)
    return panels, stats


# --- Feature routing: what every Studio/atlas feature becomes when it is not a Tier 1/2/3 placement ---
# (category, name regex, base-world layer, consumer). First match wins; order specific -> generic.
BASE_WORLD_RULES: tuple[tuple[str, str, str, str], ...] = (
    ("*", r"retaining wall|planter wall|perimeter wall|wall line", "terrain:walls",
     "masonry / retaining / planter wall (OSM barrier=wall) -> extruded wall in the ground partition"),
    ("*", r"traffic island|guard island|raised .*island", "ground:median", "raised island in the ground partition"),
    ("building_structure", r".", "buildings", "site_features footprint extruded by the slice build; facade/roof from building_material_buckets"),
    ("bench_prop", r"clean-ip .*entry", "building_entry", "entry marker consumed by studio building enrichment (door side)"),
    ("road_marking", r"parking lot", "ground:parking", "planar ground partition (parking class)"),
    ("road_marking", r"median", "ground:median", "planar ground partition (median / island)"),
    ("road_marking", r".", "road_graph", "OSM road graph -> roadbed, curbs and sidewalks"),
    ("stair_ramp", r"staircase|step street|steps", "terrain:steps", "OSM steps way -> stepped path in the slice build"),
    ("stair_ramp", r".", "ground:paths", "OSM footway/path -> paved path in the ground partition"),
    ("surface_color", r"ground cover", "ground:cover", "atlas ground-cover class (paved/turf/soil/shadow) for the Phase 5 ground pass"),
    ("surface_color", r".", "ground:plaza", "planar ground partition (plaza / hardscape)"),
    ("vegetation_tree", r"lawn|turf|ground surface", "ground:grass", "park polygon -> turf material + grass batches"),
    ("waterfront_pool", r"water channel|tidal", "water", "water polygons -> water plane"),
    ("waterfront_pool", r"pool", "ground:pool", "pool polygon -> recessed basin"),
    ("court_sport", r"court|playground|safety pad", "ground:court_surface", "sport-court / play-surface polygon in the ground partition"),
    ("fence_gate", r"rail", "railway", "OSM railway -> track bed / viaduct"),
)


def route_features(items: list[dict[str, Any]], tier1: list[dict[str, Any]], linear: list[dict[str, Any]],
                   tier2: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Every kept Studio/atlas feature -> one primary bucket (tier1 | tier2 | tier1_linear |
    base_world | unrouted) with the target it feeds and why. A feature can feed more than one consumer
    (a deck light is a Tier 1 pole *and* part of a Tier 3 landmark); those extra routes go in `also`."""
    t1_src = {r["source"] for r in tier1}
    t2_src = {r.get("source") for r in tier2 if r.get("source")}
    lin_src = {r["source"]: r["kind"] for r in linear}
    rows = []
    for it in items:
        src = f"studio:{it['src']}:{it['id']}"
        routes = []
        if src in t2_src:
            routes.append(("tier2", "kit", "studio-measured court furniture -> modular kit"))
        sock = _match_rule(TIER1_RULES, it["cat"], it["name"])
        if sock:
            routes.append(("tier1", sock, "placed" if src in t1_src else "matched; every instance merged by same-socket dedupe or dropped inside a building"))
        if src in lin_src:
            routes.append(("tier1_linear", lin_src[src], "linear native run (fence / crosswalk / bike lane / curb cut)"))
        for cat, pat, layer, why in BASE_WORLD_RULES:
            if cat in ("*", it["cat"]) and re.search(pat, it["name"].lower()):
                routes.append(("base_world", layer, why))
                break
        if not routes:
            kind = _match_rule(LINEAR_RULES, it["cat"], it["name"])
            routes.append(("unrouted", kind or it["cat"],
                           "linear rule matched but the feature has no line/poly geometry" if kind else "no Tier 1/2/3 rule or base-world layer"))
        b, tgt, why = routes[0]
        rows.append({"source": src, "cat": it["cat"], "name": it["name"], "xy_nu": it["xy"], "bucket": b,
                     "target": tgt, "reason": why, "also": [{"bucket": r[0], "target": r[1]} for r in routes[1:]]})
    rows.sort(key=lambda r: (r["bucket"], r["target"], r["source"]))
    summary: dict[str, Any] = {"features": len(rows), "by_bucket": {}, "by_target": {}}
    for r in rows:
        summary["by_bucket"][r["bucket"]] = summary["by_bucket"].get(r["bucket"], 0) + 1
        k = f"{r['bucket']}:{r['target']}"
        summary["by_target"][k] = summary["by_target"].get(k, 0) + 1
    summary["unrouted"] = summary["by_bucket"].get("unrouted", 0)
    return rows, summary


PREWAR_YEAR = 1940
FIRE_ESCAPE_FLOORS = (4, 7)
SHED_MIN_FLOORS = 6
SHED_SELECT_MOD = 4  # deterministic: ~1 in 4 eligible pre-war buildings carries a facade-inspection shed
SHED_DEPTH_M = 2.4
SHED_MIN_SIDEWALK_M = 3.2
SHED_MIN_SPAN_M = 6.0
DECK_POLE_INSET_M = 1.2
BOLLARD_ROW = (5, 1.4)  # count, spacing (m) for a single "entry bollards" marker


def _r(v: float, nd: int = 2) -> float:
    return round(float(v), nd)


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, doc: Any) -> None:
    path.write_text(json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=True) + "\n", encoding="utf-8")


def _stable_hash(s: str) -> int:
    return int(hashlib.sha1(s.encode("utf-8")).hexdigest()[:8], 16)


def _clean_name(s: str) -> str:
    return re.sub(r"\s+", " ", str(s or "").replace("—", "-").replace("�", "-")).strip()


def slot_origin(site_gis: Path, master_entry: dict[str, Any] | None) -> tuple[float, float]:
    ab = site_gis / "aerial_bounds.json"
    if ab.is_file():
        o = _read(ab).get("origin_wgs84") or {}
        if "lat" in o:
            return float(o["lat"]), float(o["lon"])
    o = (master_entry or {}).get("origin_wgs84") or {}
    return float(o["lat"]), float(o["lon"])


def studio_buildings_for(slot_id: str, site_gis: Path, all_colors: dict[str, Any] | None) -> tuple[list[dict[str, Any]], str]:
    per_slot = studio_slot_file(slot_id, site_gis, "building_colors.json")
    if per_slot is not None:
        doc = _read(per_slot)
        return list(doc.get("buildings") or []), per_slot.name
    for m in (all_colors or {}).get("mlos") or []:
        if m.get("slot_id") == slot_id:
            return list(m.get("buildings") or []), "all_18_mlos_building_colors"
    return [], "absent"


# ---------------------------------------------------------------------------------------------------
# Buildings: buckets, typology, frontage
# ---------------------------------------------------------------------------------------------------

def build_enrichment(
    pairs: list[tuple[dict[str, Any], dict[str, Any]]],
    site: dict[str, Any],
    overrides: dict[str, Any],
    entry_markers: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    from shapely.geometry import LineString, Point, Polygon
    from shapely.strtree import STRtree

    roads = []
    for rd in site.get("roads") or []:
        pts = rd.get("pts") or []
        if len(pts) >= 2 and rd.get("name"):
            roads.append({"key": street_key(rd["name"]), "line": LineString([(float(p[0]), float(p[1])) for p in pts]),
                          "width_m": float(rd.get("width_m") or 9.0)})
    all_polys = []
    for b in site.get("buildings") or []:
        ring = b.get("ring") or []
        if len(ring) >= 3:
            p = Polygon(ring)
            all_polys.append((str(b.get("id")), p if p.is_valid else p.buffer(0)))
    tree = STRtree([p for _, p in all_polys])
    by_bin_override = {str(k): v for k, v in ((overrides or {}).get("by_bin") or {}).items()}
    walkin_bid = str((site.get("walkin_interior") or {}).get("building_id") or "")

    buckets: dict[str, Any] = {}
    enrich: dict[str, Any] = {}
    stats = {"shadow_filtered": 0, "roof_bright_clamped": 0, "wall_clamped": 0, "typology": {}, "overrides_applied": 0,
             "wall_bucket": {}, "roof_bucket": {}, "front_by_address": 0, "front_fallback": 0, "no_front": 0}
    for rec, sb in sorted(pairs, key=lambda p: str(p[1].get("id"))):
        bid = str(sb.get("id"))
        facade = rec.get("facade") or {}
        roof = rec.get("roof") or {}
        height = float(sb.get("height_m") or rec.get("height_m") or 0.0)
        wb, wrgb, wkey = wall_bucket(facade, height_m=height)
        if wkey != "hex":
            stats["shadow_filtered"] += 1
        rb, rrgb = roof_bucket(roof)
        raw_roof = roof.get("hex")
        if raw_roof and rrgb is not None and rgb01_to_hex(rrgb) != str(raw_roof).upper():
            stats["roof_bright_clamped"] += 1
        if wrgb is not None and facade.get("hex") and rgb01_to_hex(wrgb) != str(facade.get("hex")).upper():
            stats["wall_clamped"] += 1
        wall_mat = nearest_bucket_material(wb, wrgb, str(facade.get("color_name") or ""), height_m=height or None)
        roof_mat = roof_bucket_material(rb, str(roof.get("color_name") or ""))
        stats["wall_bucket"][wb] = stats["wall_bucket"].get(wb, 0) + 1
        stats["roof_bucket"][rb] = stats["roof_bucket"].get(rb, 0) + 1
        buckets[bid] = {"wall": wb, "roof": rb, "wall_material": wall_mat, "roof_material": roof_mat}

        typ = classify_typology(rec, sb)
        ov = by_bin_override.get(str(sb.get("bin") or rec.get("bin") or ""))
        if ov and ov.get("typology"):
            typ = str(ov["typology"])
            stats["overrides_applied"] += 1
        stats["typology"][typ] = stats["typology"].get(typ, 0) + 1

        poly = Polygon(sb["ring"])
        poly = poly if poly.is_valid else poly.buffer(0)
        neigh = [all_polys[i][1] for i in tree.query(poly.buffer(1.0)) if all_polys[i][0] != bid]
        markers = [tuple(m["xy"]) for m in entry_markers if poly.exterior.distance(Point(*m["xy"])) < 10.0]
        edges = classify_edges(sb["ring"], address=str(rec.get("address") or ""), roads=roads, neighbours=neigh,
                               entry_markers=markers)
        want = address_street(str(rec.get("address") or ""))
        if any(e["role"] == "front" and e["street"] == want and want for e in edges):
            stats["front_by_address"] += 1
        elif any(e["role"] == "front" for e in edges):
            stats["front_fallback"] += 1
        else:
            stats["no_front"] += 1
        # Sidewalk depth in front of each street edge: edge midpoint -> road centreline minus half width
        for e in edges:
            if e["role"] in ("front", "street_side") and e["street_dist_m"] is not None:
                rw = min((r["width_m"] for r in roads if r["key"] == e["street"]), default=9.0)
                e["sidewalk_m"] = _r(max(0.0, float(e["street_dist_m"]) - 0.5 * rw))
        floors = int(sb.get("floors") or rec.get("floors") or 0) or max(1, int(round(height / 3.2)))
        enrich[bid] = {
            "bin": str(sb.get("bin") or rec.get("bin") or ""),
            "address": str(rec.get("address") or ""),
            "floors": floors,
            "height_m": _r(height),
            "year_built": int(rec.get("year_built") or sb.get("yearbuilt") or 0),
            "bldg_class": str(rec.get("bldg_class") or sb.get("bldgclass") or ""),
            "typology": typ,
            "override": bool(ov),
            "has_stoop": bool(sb.get("has_stoop")) and typ in ("rowhouse_stoop", "detached_house", "walkup_prewar"),
            "walkin": bid == walkin_bid,
            "wall_material_bucket": wb,
            "roof_material_bucket": rb,
            "wall_material": wall_mat,
            "roof_material": roof_mat,
            "facade_hex_clamped": rgb01_to_hex(wrgb) if wrgb else None,
            "roof_hex_clamped": rgb01_to_hex(rrgb) if rrgb else None,
            "facade_sample": wkey,
            "roof_style": str(roof.get("style") or "flat_parapet"),
            "facade_source": str(facade.get("source") or ""),
            "edges": edges,
        }
    return buckets, enrich, stats


# ---------------------------------------------------------------------------------------------------
# Tier extraction
# ---------------------------------------------------------------------------------------------------

def _match_rule(rules, cat: str, name: str) -> str | None:
    low = name.lower()
    for c, pat, out in rules:
        if c == cat and re.search(pat, low):
            return out
    return None


def _line_points(line: list[list[float]], n: int) -> list[tuple[float, float]]:
    """`n` evenly spaced points along a polyline (inclusive ends when n > 1)."""
    from shapely.geometry import LineString

    ls = LineString(line)
    if n <= 1:
        p = ls.interpolate(0.5, normalized=True)
        return [(p.x, p.y)]
    return [(ls.interpolate(i / (n - 1), normalized=True).x, ls.interpolate(i / (n - 1), normalized=True).y) for i in range(n)]


def _count_in_name(name: str, default: int) -> int:
    m = re.search(r"\((\d+)\s+(unit|mapped|paired)", name.lower()) or re.search(r"row of (\d+)", name.lower()) \
        or re.search(r"(\d+)\+?\s+paired", name.lower())
    return int(m.group(1)) if m else default


def extract_items(slice_doc: dict[str, Any], origin: tuple[float, float]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Normalized, deduplicated Studio items (hero closeups win over atlas duplicates of the same object)."""
    raw = []
    shifts = {"atlas": [], "hero": []}
    pre_dup = 0
    for src, zone, it in iter_studio_items(slice_doc):
        if it.get("duplicate_of"):
            pre_dup += 1  # cross-tile copy; the generator kept the canonical one
            continue
        g = normalize_item(it, origin)
        if g is None:
            continue
        shifts[src].append(g["shift_m"])
        iid = str(it.get("uid") or (f"{zone}:{it.get('id')}" if src == "atlas" and zone else it.get("id")) or "")
        raw.append({"src": src, "zone": zone, "id": iid, "cat": str(it.get("cat") or ""),
                    "name": _clean_name(it.get("name")), "hex": it.get("sampled_hex"), "surface": it.get("surface_kind"), **g})
    raw.sort(key=lambda r: (0 if r["src"] == "hero" else 1, r["cat"], r["name"], r["xy"][0], r["xy"][1], r["id"]))
    kept: list[dict[str, Any]] = []
    dropped = 0
    for r in raw:
        dup = False
        for k in kept:
            if k["cat"] == r["cat"] and k["name"] == r["name"] and math.dist(k["xy"], r["xy"]) < 4.0:
                dup = True
                # keep the richer geometry
                for key in ("poly", "line", "points"):
                    if not k.get(key) and r.get(key):
                        k[key] = r[key]
                break
        if dup:
            dropped += 1
        else:
            kept.append(r)

    def med(v):
        if not v:
            return None
        xs = sorted(s[0] for s in v)
        ys = sorted(s[1] for s in v)
        return [_r(xs[len(xs) // 2]), _r(ys[len(ys) // 2])]

    return kept, {"raw": len(raw), "kept": len(kept), "duplicates_dropped": dropped, "generator_duplicates_skipped": pre_dup,
                  "median_shift_m": {k: med(v) for k, v in shifts.items()}}


def _building_index(site: dict[str, Any], enrich: dict[str, Any]):
    from shapely.geometry import Polygon

    out = []
    for b in site.get("buildings") or []:
        ring = b.get("ring") or []
        if len(ring) < 3:
            continue
        p = Polygon(ring)
        out.append((str(b.get("id")), p if p.is_valid else p.buffer(0), float(b.get("height_m") or 0.0),
                    (enrich.get(str(b.get("id"))) or {}).get("typology", "")))
    return out


def _row_along_nearest_road(xy, roads_xy, n: int, spacing: float):
    """`n` points centred on `xy`, spaced along the tangent of the nearest road centreline."""
    from shapely.geometry import Point

    p = Point(*xy)
    line = min(roads_xy, key=lambda ln: ln.distance(p))
    s = line.project(p)
    a, b = line.interpolate(max(0.0, s - 1.0)), line.interpolate(min(line.length, s + 1.0))
    L = math.hypot(b.x - a.x, b.y - a.y) or 1.0
    ux, uy = (b.x - a.x) / L, (b.y - a.y) / L
    pts = [(xy[0] + ux * spacing * (i - 0.5 * (n - 1)), xy[1] + uy * spacing * (i - 0.5 * (n - 1))) for i in range(n)]
    return pts, math.degrees(math.atan2(uy, ux)) % 360.0


def build_tier1(items: list[dict[str, Any]], bidx: list[Any], roads_xy: list[Any] = ()) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    from shapely.geometry import Point
    from shapely.ops import nearest_points

    rows: list[dict[str, Any]] = []
    linear: list[dict[str, Any]] = []
    stats = {"by_socket": {}, "inside_building_dropped": 0, "on_deck_roof": 0, "dedup_dropped": 0, "linear": {}}
    for it in items:
        name = it["name"]
        sock = _match_rule(TIER1_RULES, it["cat"], name)
        if sock:
            if it.get("points"):
                pts = [tuple(p) for p in it["points"]]
            elif it.get("line") and sock in ("muni_meter_ny", "bench_courtyard_ny", "bollard_ny", "tree_street_maple_ny"):
                n = _count_in_name(name, 2 if sock == "muni_meter_ny" else 4)
                if sock == "bench_courtyard_ny":
                    n = max(n, 8)
                pts = _line_points(it["line"], n)
            else:
                pts = [tuple(it["xy"])]
            heading = None
            axis = it.get("line") if it.get("line") and len(it["line"]) >= 2 else (it.get("points") if len(it.get("points") or []) >= 2 else None)
            if axis:
                (ax, ay), (bx, by) = axis[0], axis[-1]
                heading = math.degrees(math.atan2(by - ay, bx - ax)) % 360.0  # bench seat axis along the row
            if sock == "bollard_ny" and len(pts) == 1 and roads_xy:
                pts, heading = _row_along_nearest_road(pts[0], roads_xy, *BOLLARD_ROW)
            expanded = []
            for x, y in pts:
                if sock == "bench_courtyard_ny" and "paired" in name.lower() and heading is not None:
                    # back-to-back pair: two seats facing away from each other across the row axis
                    nx, ny = -math.sin(math.radians(heading)), math.cos(math.radians(heading))
                    expanded.append((x + nx * 0.45, y + ny * 0.45, heading))
                    expanded.append((x - nx * 0.45, y - ny * 0.45, (heading + 180.0) % 360.0))
                else:
                    expanded.append((x, y, heading))
            for x, y, heading in expanded:
                z = 0.15
                pt = Point(x, y)
                inside = next((b for b in bidx if b[1].contains(pt)), None)
                if inside is not None:
                    if inside[3] == "parking_garage":
                        # Deck light on the roof deck: keep it clear of the parapet (rooftop inset)
                        core = inside[1].buffer(-DECK_POLE_INSET_M)
                        if not core.is_empty and not core.contains(pt):
                            q = nearest_points(core, pt)[0]
                            x, y = q.x, q.y
                        z = inside[2]
                        stats["on_deck_roof"] += 1
                    else:
                        stats["inside_building_dropped"] += 1
                        continue
                rows.append({"socket": sock, "xy_nu": [_r(x), _r(y)], "heading_deg": _r(heading or 0.0, 1),
                             "z_offset_m": _r(z), "auto_orient": sock in AUTO_ORIENT_SOCKETS,
                             "source": f"studio:{it['src']}:{it['id']}", "name": name})
            continue
        kind = _match_rule(LINEAR_RULES, it["cat"], name)
        if kind == "gate" and not (it.get("line") or it.get("poly")):
            # point gate (OSM barrier node): a single opening, no run geometry
            hm = re.search(r"\((\d+(?:\.\d+)?)m high\)", name.lower())
            linear.append({"kind": kind, "name": name, "line_nu": None, "poly_nu": None, "xy_nu": it["xy"],
                           "height_m": float(hm.group(1)) if hm else None, "source": f"studio:{it['src']}:{it['id']}"})
            stats["linear"][kind] = stats["linear"].get(kind, 0) + 1
        elif kind and (it.get("line") or it.get("poly")):
            hm = re.search(r"\((\d+(?:\.\d+)?)m high\)", name.lower())
            linear.append({"kind": kind, "name": name, "line_nu": it.get("line"), "poly_nu": it.get("poly"),
                           "height_m": float(hm.group(1)) if hm else None, "source": f"studio:{it['src']}:{it['id']}"})
            stats["linear"][kind] = stats["linear"].get(kind, 0) + 1
    # Same-socket radius dedup (deterministic order: hero rows first, then by position)
    rows.sort(key=lambda r: (0 if ":hero:" in r["source"] else 1, r["socket"], r["xy_nu"][0], r["xy_nu"][1]))
    kept: list[dict[str, Any]] = []
    for r in rows:
        rad = TIER1_DEDUP_RADIUS_M.get(r["socket"], 1.5)
        if any(k["socket"] == r["socket"] and math.dist(k["xy_nu"], r["xy_nu"]) < rad for k in kept):
            stats["dedup_dropped"] += 1
            continue
        kept.append(r)
    kept.sort(key=lambda r: (r["socket"], r["xy_nu"][0], r["xy_nu"][1]))
    for r in kept:
        stats["by_socket"][r["socket"]] = stats["by_socket"].get(r["socket"], 0) + 1
    linear.sort(key=lambda r: (r["kind"], r["name"], r["source"]))
    return kept, linear, stats


def _heading_out(e: dict[str, Any]) -> float:
    """Heading whose local +Y is the edge's outward normal (CCW ring)."""
    (ax, ay), (bx, by) = e["a"], e["b"]
    L = math.hypot(bx - ax, by - ay) or 1.0
    ox, oy = (by - ay) / L, -(bx - ax) / L
    return math.degrees(math.atan2(-ox, oy)) % 360.0


def _edge_point(e: dict[str, Any], t: float) -> tuple[float, float]:
    (ax, ay), (bx, by) = e["a"], e["b"]
    return ax + (bx - ax) * t, ay + (by - ay) * t


def build_tier2(items: list[dict[str, Any]], enrich: dict[str, Any], tier1: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    from shapely.geometry import Point, Polygon

    rows: list[dict[str, Any]] = []
    stats = {"by_kit": {}, "shed_rejected_clearance": 0, "shed_rejected_sidewalk": 0, "fire_escape_rejected_short_front": 0}
    # Studio-measured court furniture
    hoops = [it for it in items if it["cat"] == "court_sport" and re.search(r"basketball hoop", it["name"].lower())]
    for it in sorted(hoops, key=lambda i: i["name"]):
        m = re.search(r"#(\d+)", it["name"])
        num = int(m.group(1)) if m else 0
        partner = next((h for h in hoops if re.search(rf"#{num + (1 if num % 2 else -1)}\b", h["name"])), None)
        if partner is not None:
            dx, dy = partner["xy"][0] - it["xy"][0], partner["xy"][1] - it["xy"][1]
            hdg = math.degrees(math.atan2(dy, dx)) % 360.0  # backboard (local +X) faces the opposite hoop
        else:
            hdg = 0.0
        rows.append({"kit": "gooseneck_hoop_ny", "xy_nu": it["xy"], "heading_deg": _r(hdg, 1), "z_m": 0.0,
                     "source": f"studio:{it['src']}:{it['id']}", "name": it["name"]})
    for it in items:
        if re.search(r"bleacher", it["name"].lower()) and it.get("poly"):
            poly = Polygon(it["poly"])
            mrr = poly.minimum_rotated_rectangle
            c = list(mrr.exterior.coords)[:4]
            l01 = math.dist(c[0], c[1])
            l12 = math.dist(c[1], c[2])
            if l01 >= l12:
                ax, ay, L, D = c[1][0] - c[0][0], c[1][1] - c[0][1], l01, l12
            else:
                ax, ay, L, D = c[2][0] - c[1][0], c[2][1] - c[1][1], l12, l01
            # Steps rise away from the nearest court (court centroid from the courts in the same slice)
            courts = [Polygon(k["poly"]).centroid for k in items if re.search(r"basketball court", k["name"].lower()) and k.get("poly")]
            cen = poly.centroid
            ux, uy = ax / L, ay / L
            nx, ny = -uy, ux
            if courts:
                cc = min(courts, key=lambda q: q.distance(cen))
                if (cc.x - cen.x) * nx + (cc.y - cen.y) * ny > 0:
                    nx, ny = -nx, -ny  # +Y (rise direction) points away from the court
            m = re.search(r"(\d+)\s+stepped", it["name"].lower())
            rows.append({"kit": "stepped_bleachers_ny", "xy_nu": [_r(cen.x), _r(cen.y)],
                         "heading_deg": _r(math.degrees(math.atan2(-nx, ny)) % 360.0, 1), "z_m": 0.0,
                         "width_m": _r(L), "depth_m": _r(D), "bays": int(m.group(1)) if m else 3, "tiers": 4,
                         "source": f"studio:{it['src']}:{it['id']}", "name": it["name"]})
    # Building-derived street silhouettes (front edges only)
    t1_pts = [Point(*r["xy_nu"]) for r in tier1 if r["z_offset_m"] < 1.0]
    shed_elig = sorted((bid for bid, b in enrich.items() if 0 < b["year_built"] < PREWAR_YEAR
                        and b["floors"] >= SHED_MIN_FLOORS and not b["walkin"]),
                       key=lambda k: _stable_hash(enrich[k]["bin"] or k))
    for bid in sorted(enrich):
        b = enrich[bid]
        fronts = [e for e in b["edges"] if e["role"] == "front"]
        if not fronts or b["walkin"]:
            continue
        fe = max(fronts, key=lambda e: e["len_m"])
        hdg = _heading_out(fe)
        floor_h = b["height_m"] / max(1, b["floors"])
        t_door = _kit_entry_t(fe["len_m"], b["typology"])
        base = {"building_id": bid, "edge_a": fe["a"], "edge_b": fe["b"], "heading_deg": _r(hdg, 1)}
        if b["has_stoop"]:
            x, y = _edge_point(fe, t_door)
            n_steps = stoop_steps(min(1.6, max(0.9, 0.45 * floor_h)), fe.get("sidewalk_m"))
            (ax, ay), (bx, by) = fe["a"], fe["b"]
            L = fe["len_m"]
            ox, oy = (by - ay) / L, -(bx - ax) / L
            st_depth = 1.0 + max(0, n_steps - 1) * 0.28
            st_rect = Polygon([(x - oy * 1.1, y + ox * 1.1), (x + oy * 1.1, y - ox * 1.1),
                               (x + oy * 1.1 + ox * st_depth, y - ox * 1.1 + oy * st_depth),
                               (x - oy * 1.1 + ox * st_depth, y + ox * 1.1 + oy * st_depth)]).buffer(0.3)
            if n_steps == 0:
                stats["stoop_rejected_sidewalk"] = stats.get("stoop_rejected_sidewalk", 0) + 1
            elif any(st_rect.contains(p) for p in t1_pts):
                stats["stoop_rejected_clearance"] = stats.get("stoop_rejected_clearance", 0) + 1
            else:
                rows.append({"kit": "stoop_ny", "xy_nu": [_r(x), _r(y)], "z_m": 0.0, **base,
                             "n_steps": n_steps, "rise_m": _r(n_steps * 0.18), "depth_m": _r(st_depth), "width_m": 1.7})
        if b["typology"] == "commercial_podium":
            # same bay layout the facade kit cuts (src/arch/facade_kit.storefront_bay_layout)
            for t, w in storefront_bay_layout(fe["len_m"], t_door):
                x, y = _edge_point(fe, t)
                rows.append({"kit": "storefront_awning_ny", "xy_nu": [_r(x), _r(y)], "z_m": 2.3, **base,
                             "width_m": _r(w), "depth_m": 1.1})
        prewar = 0 < b["year_built"] < PREWAR_YEAR
        walkup = b["typology"] in ("walkup_prewar", "apartment_midrise") or b["bldg_class"].startswith("C")
        if prewar and walkup and FIRE_ESCAPE_FLOORS[0] <= b["floors"] <= FIRE_ESCAPE_FLOORS[1]:
            if fe["len_m"] < 9.0:
                stats["fire_escape_rejected_short_front"] += 1
            else:
                t_fe = 0.72 if t_door <= 0.5 else 0.28
                x, y = _edge_point(fe, t_fe)
                rows.append({"kit": "fire_escape_bay_ny", "xy_nu": [_r(x), _r(y)], "z_m": 0.0, **base,
                             "floors": b["floors"], "floor_h_m": _r(floor_h), "width_m": _r(min(6.0, 0.36 * fe["len_m"])),
                             "depth_m": 1.05, "first_platform_floor": 2})
    # Facade-inspection sidewalk sheds: walk eligible pre-war buildings in stable hash order until the
    # quota is met; a candidate whose shed would enclose a pole/hydrant/tree pit (or whose sidewalk is
    # too narrow for a 2.4 m deck plus clear path) is skipped.
    quota = max(1, len(shed_elig) // SHED_SELECT_MOD) if shed_elig else 0
    placed = 0
    for bid in shed_elig:
        if placed >= quota:
            break
        b = enrich[bid]
        fronts = [e for e in b["edges"] if e["role"] == "front"]
        if not fronts:
            continue
        fe = max(fronts, key=lambda e: e["len_m"])
        sw = fe.get("sidewalk_m")
        if sw is None or sw < SHED_MIN_SIDEWALK_M:
            stats["shed_rejected_sidewalk"] += 1
            continue
        (ax, ay), (bx, by) = fe["a"], fe["b"]
        L = fe["len_m"]
        ox, oy = (by - ay) / L, -(bx - ax) / L
        # Longest obstacle-free run along the front (poles/hydrants/tree pits keep 0.35 m clearance)
        step = 0.25
        n = int(L / step)
        free = []
        for i in range(n + 1):
            px, py = _edge_point(fe, i / max(1, n))
            cell = Polygon([(px, py), (px + ox * SHED_DEPTH_M, py + oy * SHED_DEPTH_M),
                            (px + ox * SHED_DEPTH_M + 0.01, py + oy * SHED_DEPTH_M + 0.01)]).buffer(0.35)
            free.append(not any(cell.intersects(p) for p in t1_pts))
        best, cur_start = (0, 0), None
        for i, ok in enumerate(free + [False]):
            if ok and cur_start is None:
                cur_start = i
            elif not ok and cur_start is not None:
                if i - cur_start > best[1] - best[0]:
                    best = (cur_start, i)
                cur_start = None
        span = min((best[1] - best[0]) * step - 0.5, 18.0)
        if span < SHED_MIN_SPAN_M:
            stats["shed_rejected_clearance"] += 1
            continue
        tc = (best[0] + best[1]) * 0.5 * step / L
        x, y = _edge_point(fe, tc)
        rows.append({"kit": "sidewalk_shed_ny", "xy_nu": [_r(x), _r(y)], "z_m": 0.0, "building_id": bid,
                     "edge_a": fe["a"], "edge_b": fe["b"], "heading_deg": _r(_heading_out(fe), 1),
                     "width_m": _r(span), "depth_m": SHED_DEPTH_M, "clear_h_m": 3.0})
        placed += 1
    rows.sort(key=lambda r: (r["kit"], r.get("building_id", ""), r["xy_nu"][0], r["xy_nu"][1]))
    for r in rows:
        stats["by_kit"][r["kit"]] = stats["by_kit"].get(r["kit"], 0) + 1
    return rows, stats


# ---------------------------------------------------------------------------------------------------

def ingest_slot(slot_id: str, *, master: dict[str, Any] | None, all_colors: dict[str, Any] | None,
                write: bool = True) -> dict[str, Any]:
    site_gis = REPO / "refs" / "mlo_ground_truth" / slot_id / "site_gis"
    master_entry = next((m for m in (master or {}).get("mlos") or [] if m.get("slot_id") == slot_id), None)
    report: dict[str, Any] = {"slot_id": slot_id, "schema_version": SCHEMA_VERSION}
    sf_path = site_gis / "site_features.json"
    if not sf_path.is_file():
        report["status"] = "skipped: no site_features.json (run fetch_slot_site_data.py first)"
        return report
    site = _read(sf_path)
    origin = slot_origin(site_gis, master_entry)
    report["origin_wgs84"] = [origin[0], origin[1]]
    overrides = _read(site_gis / "building_overrides.json") if (site_gis / "building_overrides.json").is_file() else {}

    slice_path = studio_slot_file(slot_id, site_gis, "full_slice_complete.json")
    items, item_stats = ([], {"status": "absent"})
    if slice_path is not None:
        slice_doc = _read(slice_path)
        sources = [slice_path.relative_to(REPO).as_posix()]
        fresh = ATLAS_BUILDS_DIR / slot_id / "qa_refs" / "atlas" / f"{slot_id}_full_slice_complete.json"
        if slice_path.parent == site_gis and fresh.is_file():
            fd = _read(fresh)
            if fd.get("quality"):  # regenerated atlas (shadow-aware, deduped, labelled): its tiles win
                slice_doc = fd
                sources = [fresh.relative_to(REPO).as_posix() + " (atlas tiles)"]
        # Uniform 64-tile pipeline: bespoke hero closeups are never ingested (no per-slot hero overrides)
        hero_n = sum(len(h.get("items") or []) for h in slice_doc.get("hero_closeups") or [])
        slice_doc = {**slice_doc, "hero_closeups": []}
        items, item_stats = extract_items(slice_doc, origin)
        item_stats["hero_items_ignored"] = hero_n
        item_stats["source"] = " + ".join(sources)
    report["items"] = item_stats
    entry_markers = [it for it in items if "clean-ip" in it["name"].lower() and "entry" in it["name"].lower()]

    studio_bldgs, colors_src = studio_buildings_for(slot_id, site_gis, all_colors)
    site_bldgs = [b for b in site.get("buildings") or [] if len(b.get("ring") or []) >= 3]
    pairs, match_stats = match_buildings(studio_bldgs, site_bldgs)
    report["buildings"] = {"colors_source": colors_src, **match_stats}
    buckets, enrich, b_stats = build_enrichment(pairs, site, overrides, entry_markers)
    report["buildings"].update(b_stats)

    bidx = _building_index(site, enrich)
    from shapely.geometry import LineString

    roads_xy = [LineString(r["pts"]) for r in site.get("roads") or [] if len(r.get("pts") or []) >= 2]
    tier1, linear, t1_stats = build_tier1(items, bidx, roads_xy)
    fence_panels, t1_stats["linear_resolution"] = resolve_linear_runs(linear, site_gis)
    tier2, t2_stats = build_tier2(items, enrich, tier1)
    report["tier1"] = t1_stats
    report["tier2"] = t2_stats
    routing, report["routing"] = route_features(items, tier1, linear, tier2)
    tier1 = tier1 + fence_panels  # after routing: panels are expansions of the routed fence runs
    report["status"] = "ok"

    if write:
        src = {"studio_slice": slice_path.name if slice_path is not None else None, "studio_colors": colors_src,
               "origin_wgs84": [origin[0], origin[1]], "generator": "pipeline/scripts/ingest_studio_exports.py"}
        _write(site_gis / "tier1_native_placements.json",
               {"schema_version": SCHEMA_VERSION, "source": src, "placements": tier1, "linear_features": linear})
        _write(site_gis / "tier2_modular_kit_placements.json",
               {"schema_version": SCHEMA_VERSION, "source": src, "placements": tier2})
        (site_gis / "tier3_hero_landmarks.json").unlink(missing_ok=True)  # Tier 3 retired: no bespoke landmarks
        _write(site_gis / "building_material_buckets.json",
               {"schema_version": SCHEMA_VERSION, "source": src, "buildings": buckets})
        _write(site_gis / "studio_building_enrichment.json",
               {"schema_version": SCHEMA_VERSION, "source": src, "buildings": enrich})
        _write(site_gis / "feature_routing.json", {"schema_version": SCHEMA_VERSION, "source": src,
                                                   "summary": report["routing"], "features": routing})
        _write(site_gis / "studio_ingest_report.json", report)
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--slot", action="append", help="slot id (repeatable)")
    g.add_argument("--all-wave1", action="store_true", help="every slot in the Studio master index")
    ap.add_argument("--dry-run", action="store_true", help="report only, write nothing")
    args = ap.parse_args(argv)
    idx_p, col_p = master_file(MASTER_INDEX, ATLAS_MASTER_INDEX), master_file(ALL_COLORS, ATLAS_MASTER_COLORS)
    master = _read(idx_p) if idx_p.is_file() else {}
    all_colors = _read(col_p) if col_p.is_file() else {}
    slots = args.slot or [m["slot_id"] for m in master.get("mlos") or []]
    rc = 0
    for sid in slots:
        rep = ingest_slot(sid, master=master, all_colors=all_colors, write=not args.dry_run)
        b = rep.get("buildings") or {}
        print(f"[studio-ingest] {sid}: {rep.get('status')} | buildings bin={b.get('bin_matched')} iou={b.get('iou_matched')} "
              f"dup_dropped={b.get('dropped_duplicate')} unmatched={b.get('unmatched')} | "
              f"tier1={sum((rep.get('tier1') or {}).get('by_socket', {}).values())} "
              f"tier2={sum((rep.get('tier2') or {}).get('by_kit', {}).values())} | "
              f"routing={(rep.get('routing') or {}).get('by_bucket')}")
        if not str(rep.get("status", "")).startswith(("ok", "skipped")):
            rc = 1
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
