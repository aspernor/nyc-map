#!/usr/bin/env python3
"""Automated 3D Geometry Linter Gate (Invariant 4).

Validates a compiled 1:1 NYC slot MLO against 6 hard geometric & architectural invariants:
  1. ZERO_WALL_ROAD_CROSSINGS
  2. ZERO_PROP_COLLISIONS
  3. ZERO_PLAYGROUND_ON_COURT
  4. ZERO_SAME_LAYER_OVERLAPS
  5. UNOBSTRUCTED_PORTALS_AND_MIN_INTERIOR_DETAIL
  6. ZERO_SLOT_ID_HARDCODING

Writes `builds/<slot_id>/geometry_lint_report.json` and exits 0 ONLY when ALL 6 checks
pass with 0 violations (exits 1 otherwise).
"""
from __future__ import annotations

import argparse
import ast
import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
import trimesh
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.gis.road_graph import LAYER0_PRIORITY_ORDER
from src.gis.spatial_registry import make_oriented_rect
from targets.fivem_gtav.compiler.compile_fivem import gltf_yup_to_gta_zup

DEFAULT_SLOTS_MANIFEST = REPO_ROOT / "config" / "slots_manifest.json"
DEFAULT_REFS = REPO_ROOT / "refs" / "mlo_ground_truth"
DEFAULT_BUILDS = REPO_ROOT / "builds"

VEHICULAR_HIGHWAYS = frozenset({
    "motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
    "secondary", "secondary_link", "tertiary", "tertiary_link", "residential",
    "unclassified", "service", "living_street",
})

AUDIT_SOURCE_FILES = (
    REPO_ROOT / "pipeline" / "scripts" / "fetch_slot_site_data.py",
    REPO_ROOT / "pipeline" / "scripts" / "build_1to1_slot_slice.py",
    REPO_ROOT / "src" / "gis" / "road_graph.py",
    REPO_ROOT / "src" / "gis" / "spatial_registry.py",
    REPO_ROOT / "pipeline" / "scripts" / "lint_slot_geometry.py",
)


def _rings_to_geom(rings: list[Any]) -> Any:
    polys: list[Polygon] = []
    for item in rings or []:
        try:
            if isinstance(item, dict):
                ext = item.get("ext") or []
                holes = [h for h in (item.get("holes") or []) if len(h) >= 3]
                if len(ext) >= 3:
                    p = Polygon(ext, holes).buffer(0)
                    if not p.is_empty and p.area > 1e-4:
                        polys.append(p)
            elif isinstance(item, list) and len(item) >= 3:
                p = Polygon(item).buffer(0)
                if not p.is_empty and p.area > 1e-4:
                    polys.append(p)
        except Exception:
            continue
    return unary_union(polys).buffer(0) if polys else Polygon()


def _iter_polys(geom: Any) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    gt = geom.geom_type
    if gt == "Polygon":
        return [geom]
    if gt in ("MultiPolygon", "GeometryCollection"):
        out: list[Polygon] = []
        for g in geom.geoms:
            out.extend(_iter_polys(g))
        return out
    return []


def _shrink_line(ln: LineString, margin: float = 0.6) -> LineString | None:
    if ln.length <= 2.0 * margin + 0.1:
        return None
    try:
        from shapely.ops import substring
        return substring(ln, margin, ln.length - margin)
    except Exception:
        return ln


# ---------------------------------------------------------------------------
# Check 1: ZERO_WALL_ROAD_CROSSINGS
# ---------------------------------------------------------------------------

def check_zero_wall_road_crossings(sf: dict[str, Any], compiled: dict[str, Any]) -> dict[str, Any]:
    violations: list[dict[str, Any]] = []
    roads_by_layer: dict[int, list[LineString]] = {-1: [], 0: [], 1: []}
    for rd in sf.get("roads") or []:
        if str(rd.get("highway") or "") not in VEHICULAR_HIGHWAYS:
            continue
        pts = rd.get("pts") or []
        if len(pts) < 2:
            continue
        ln = LineString(pts)
        if ln.length < 1.5:
            continue
        if bool(rd.get("depressed")) or int(rd.get("layer") or 0) < 0:
            roads_by_layer[-1].append(ln)
        elif bool(rd.get("bridge")) or int(rd.get("layer") or 0) > 0:
            roads_by_layer[1].append(ln)
        else:
            roads_by_layer[0].append(ln)

    decks = compiled.get("elevation_decks") or {}

    def _check_segments(kind: str, segs: list[Any], layer_idx: int) -> None:
        r_lines = roads_by_layer.get(layer_idx) or []
        if not r_lines or not segs:
            return
        for idx_s, seg in enumerate(segs):
            if not isinstance(seg, list) or len(seg) < 2:
                continue
            wln = LineString(seg)
            w_inner = _shrink_line(wln, 0.35)
            if w_inner is None:
                continue
            for r_ln in r_lines:
                r_inner = _shrink_line(r_ln, 0.8)
                if r_inner is None:
                    continue
                if w_inner.crosses(r_inner):
                    violations.append({
                        "kind": kind,
                        "layer": layer_idx,
                        "segment_index": idx_s,
                        "length_m": round(float(wln.length), 2),
                    })
                    break

    _check_segments("trench_retaining_wall", decks.get("trench_retaining_walls") or [], -1)
    _check_segments("bridge_parapet", decks.get("bridge_parapets") or [], 1)
    _check_segments("trench_jersey_barrier", decks.get("trench_jersey_barriers") or [], -1)
    way_barrier_lines = [wb["pts"] for wb in (compiled.get("barriers") or {}).get("way_barriers") or [] if len(wb.get("pts") or []) >= 2]
    _check_segments("way_barrier_fence", way_barrier_lines, 0)

    return {
        "check": "ZERO_WALL_ROAD_CROSSINGS",
        "passed": len(violations) == 0,
        "violation_count": len(violations),
        "violations": violations[:25],
    }


# ---------------------------------------------------------------------------
# Check 2: ZERO_PROP_COLLISIONS
# ---------------------------------------------------------------------------

def check_zero_prop_collisions(compiled: dict[str, Any]) -> dict[str, Any]:
    violations: list[dict[str, Any]] = []
    placed = compiled.get("placed") or {}
    rings = compiled.get("layer0_partition_rings") or {}

    roadbeds_u = _rings_to_geom(rings.get("roadbeds") or [])
    pitches_pools_u = _rings_to_geom(rings.get("pitches_and_pools") or [])
    bldgs_u = _rings_to_geom(rings.get("buildings") or [])
    medians_u = _rings_to_geom(rings.get("raised_medians") or [])
    median_polys = _iter_polys(medians_u)

    bike_bufs = []
    for bk in compiled.get("bike_lanes") or []:
        pts = bk.get("pts") or []
        if len(pts) >= 2:
            bike_bufs.append(LineString(pts).buffer(0.5 * float(bk.get("width_m") or 1.8), cap_style=2))
    bike_u = unary_union(bike_bufs).buffer(0) if bike_bufs else Polygon()

    tw_lines = [LineString(s) for s in (compiled.get("elevation_decks") or {}).get("trench_retaining_walls") or [] if len(s) >= 2]
    retaining_walls_u = unary_union(tw_lines) if tw_lines else Polygon()

    # Build 3D solid-prop envelopes (geom, z_min, z_max, category, label)
    solid_items: list[tuple[Any, float, float, str, str]] = []

    for i, gn in enumerate(placed.get("gantries") or []):
        cx, cy = gn["center_nu"]
        ux, uy = gn["dir_nu"]
        nx, ny = -uy, ux
        hs = float(gn.get("half_span_m") or 8.0)
        zb = float(gn.get("z_base") or -5.2)
        for si, sgn in enumerate((-1.0, 1.0)):
            fx, fy = cx + nx * (sgn * hs), cy + ny * (sgn * hs)
            fg = Point(fx, fy).buffer(0.45, resolution=6)
            solid_items.append((fg, zb, zb + 7.2, "gantry_footing", f"gantry_{i}_f{si}"))
            if not retaining_walls_u.is_empty:
                d_wall = float(Point(fx, fy).distance(retaining_walls_u))
                if d_wall < 2.95:
                    violations.append({
                        "kind": "gantry_wall_clearance",
                        "item": f"gantry_{i}_f{si}",
                        "distance_m": round(d_wall, 3),
                        "min_required_m": 3.0,
                    })

    for i, bs in enumerate(placed.get("bus_shelters") or []):
        g = make_oriented_rect(bs["xy"][0], bs["xy"][1], 1.85, 0.72, bs["dir"][0], bs["dir"][1])
        solid_items.append((g, 0.15, 2.85, "bus_shelter", f"bus_shelter_{i}"))
    for i, lm in enumerate(placed.get("lamps") or []):
        solid_items.append((Point(lm["xy"]).buffer(0.24, resolution=6), 0.15, 7.0, "street_lamp", f"lamp_{i}"))
    for i, hy in enumerate(placed.get("hydrants") or []):
        solid_items.append((Point(hy).buffer(0.24, resolution=6), 0.15, 1.1, "fire_hydrant", f"hydrant_{i}"))
    for i, bc in enumerate(placed.get("beacons") or []):
        solid_items.append((Point(bc).buffer(0.22, resolution=6), 0.15, 2.3, "keep_right_beacon", f"beacon_{i}"))
    for i, mm in enumerate(placed.get("muni_meters") or []):
        solid_items.append((Point(mm["xy"]).buffer(0.24, resolution=6), 0.15, 1.65, "muni_meter", f"muni_meter_{i}"))
    for i, pl in enumerate(placed.get("planters") or []):
        solid_items.append((Point(pl).buffer(0.90, resolution=6), 0.15, 1.2, "plaza_planter", f"planter_{i}"))
    for i, bn in enumerate(placed.get("benches") or []):
        g = make_oriented_rect(bn["xy"][0], bn["xy"][1], 1.0, 0.35, bn["dir"][0], bn["dir"][1])
        solid_items.append((g, 0.15, 1.1, "bench", f"bench_{i}"))
    for i, br in enumerate(placed.get("bike_racks") or []):
        g = make_oriented_rect(br["xy"][0], br["xy"][1], 1.1, 0.45, br["dir"][0], br["dir"][1])
        solid_items.append((g, 0.15, 1.0, "bike_rack", f"bike_rack_{i}"))
    for i, ps in enumerate(placed.get("playground_structures") or []):
        cx_p, cy_p = ps["xy"]
        solid_items.append((box(cx_p - 1.6, cy_p - 1.6, cx_p + 3.4, cy_p + 1.6), 0.06, 3.8, "playground_structure", f"play_{i}"))

    # Trees: dual trunk + crown envelopes + narrow-island exclusion check
    for i, tr in enumerate(placed.get("trees") or []):
        tx, ty = tr["xy"]
        zb = float(tr.get("z_base") or 0.04)
        trunk_r = 0.35 if tr.get("has_pit") else 0.38
        crown_r = 1.85 if tr.get("has_pit") else 2.1
        crown_z_min = zb + 3.55
        crown_z_max = zb + 6.7
        pt = Point(tx, ty)
        solid_items.append((pt.buffer(trunk_r, resolution=8), zb, crown_z_min, "tree_trunk", f"tree_{i}_trunk"))
        solid_items.append((pt.buffer(crown_r, resolution=10), crown_z_min, crown_z_max, "tree_crown", f"tree_{i}_crown"))
        # Narrow-island check (< 4.0 m width)
        for mp in median_polys:
            if mp.contains(pt):
                if mp.buffer(-1.95).is_empty:
                    violations.append({
                        "kind": "narrow_island_tree",
                        "item": f"tree_{i}",
                        "xy": [tx, ty],
                        "median_area_m2": round(float(mp.area), 2),
                    })
                break

    # Pairwise 3D solid-prop collision check
    n = len(solid_items)
    for i in range(n):
        gi, za_i, zb_i, cat_i, lbl_i = solid_items[i]
        # Hard clearance volume intrusions (skip gantry footings which live at z = -5.2 in trench)
        if cat_i != "gantry_footing":
            if cat_i != "tree_crown":
                if not roadbeds_u.is_empty and gi.intersection(roadbeds_u).area > 0.05:
                    violations.append({"kind": "prop_in_roadbed", "item": lbl_i, "area_m2": round(float(gi.intersection(roadbeds_u).area), 3)})
                if not bike_u.is_empty and gi.intersection(bike_u).area > 0.05 and za_i < 3.2:
                    violations.append({"kind": "prop_in_bike_lane", "item": lbl_i, "area_m2": round(float(gi.intersection(bike_u).area), 3)})
            else:
                if not roadbeds_u.is_empty and gi.intersection(roadbeds_u).area > 0.05 and za_i < 3.50:
                    violations.append({"kind": "low_tree_crown_over_road", "item": lbl_i, "z_min": round(za_i, 2)})
                if not bike_u.is_empty and gi.intersection(bike_u).area > 0.05 and za_i < 3.50:
                    violations.append({"kind": "low_tree_crown_over_bike", "item": lbl_i, "z_min": round(za_i, 2)})
            if not pitches_pools_u.is_empty and gi.intersection(pitches_pools_u).area > 0.05:
                violations.append({"kind": "prop_in_pitch_or_pool", "item": lbl_i, "area_m2": round(float(gi.intersection(pitches_pools_u).area), 3)})
            if not bldgs_u.is_empty and gi.intersection(bldgs_u).area > 0.05:
                violations.append({"kind": "prop_in_building", "item": lbl_i, "area_m2": round(float(gi.intersection(bldgs_u).area), 3)})

        for j in range(i + 1, n):
            gj, za_j, zb_j, cat_j, lbl_j = solid_items[j]
            # Same tree trunk + crown touch at z == crown_z_min; skip self-pair
            if lbl_i.rsplit("_", 1)[0] == lbl_j.rsplit("_", 1)[0] and {cat_i, cat_j} == {"tree_trunk", "tree_crown"}:
                continue
            if zb_i <= za_j + 1e-3 or zb_j <= za_i + 1e-3:
                continue
            if gi.intersects(gj):
                ov = float(gi.intersection(gj).area)
                if ov > 0.04:
                    violations.append({
                        "kind": "prop_prop_collision",
                        "item_a": lbl_i,
                        "item_b": lbl_j,
                        "overlap_m2": round(ov, 3),
                    })

    return {
        "check": "ZERO_PROP_COLLISIONS",
        "passed": len(violations) == 0,
        "violation_count": len(violations),
        "solid_prop_count": n,
        "violations": violations[:25],
    }


# ---------------------------------------------------------------------------
# Check 3: ZERO_PLAYGROUND_ON_COURT
# ---------------------------------------------------------------------------

def check_zero_playground_on_court(compiled: dict[str, Any]) -> dict[str, Any]:
    violations: list[dict[str, Any]] = []
    rings = compiled.get("layer0_partition_rings") or {}
    pg_play = _rings_to_geom(rings.get("playgrounds") or [])
    pg_pp = _rings_to_geom(rings.get("pitches_and_pools") or [])

    ov_area = float(pg_play.intersection(pg_pp).area) if (not pg_play.is_empty and not pg_pp.is_empty) else 0.0
    if ov_area > 1e-3:
        violations.append({"kind": "playground_surface_on_pitch_or_pool", "overlap_m2": round(ov_area, 4)})

    for i, ps in enumerate((compiled.get("placed") or {}).get("playground_structures") or []):
        cx_p, cy_p = ps["xy"]
        g_ps = box(cx_p - 1.6, cy_p - 1.6, cx_p + 3.4, cy_p + 1.6)
        if not pg_pp.is_empty and g_ps.intersects(pg_pp):
            violations.append({
                "kind": "playground_structure_on_pitch_or_pool",
                "index": i,
                "overlap_m2": round(float(g_ps.intersection(pg_pp).area), 3),
            })

    return {
        "check": "ZERO_PLAYGROUND_ON_COURT",
        "passed": len(violations) == 0,
        "violation_count": len(violations),
        "overlap_m2": round(ov_area, 4),
        "violations": violations[:25],
    }


# ---------------------------------------------------------------------------
# Check 4: ZERO_SAME_LAYER_OVERLAPS
# ---------------------------------------------------------------------------

def check_zero_same_layer_overlaps(compiled: dict[str, Any]) -> dict[str, Any]:
    violations: list[dict[str, Any]] = []
    rings = compiled.get("layer0_partition_rings") or {}
    geoms = {k: _rings_to_geom(rings.get(k) or []) for k in LAYER0_PRIORITY_ORDER}
    keys = list(LAYER0_PRIORITY_ORDER)
    max_ov = 0.0
    for i in range(len(keys)):
        ga = geoms[keys[i]]
        if ga.is_empty:
            continue
        for j in range(i + 1, len(keys)):
            gb = geoms[keys[j]]
            if gb.is_empty:
                continue
            ov = float(ga.intersection(gb).area)
            if ov > max_ov:
                max_ov = ov
            if ov >= 0.5:
                violations.append({
                    "layer_a": keys[i],
                    "layer_b": keys[j],
                    "overlap_m2": round(ov, 3),
                })

    return {
        "check": "ZERO_SAME_LAYER_OVERLAPS",
        "passed": len(violations) == 0,
        "violation_count": len(violations),
        "max_pair_overlap_m2": round(max_ov, 4),
        "violations": violations[:25],
    }


# ---------------------------------------------------------------------------
# Check 5: UNOBSTRUCTED_PORTALS_AND_MIN_INTERIOR_DETAIL
# ---------------------------------------------------------------------------

def _load_glb_tris_zup(glb_path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Load all mesh triangles from a glTF Y-up GLB converted into GTA/Blender Z-up."""
    sc = trimesh.load(glb_path, force="scene", process=False)
    v_list: list[np.ndarray] = []
    f_list: list[np.ndarray] = []
    v_off = 0
    for node_name in sc.graph.nodes_geometry:
        mat, geom_name = sc.graph[node_name]
        geom = sc.geometry.get(geom_name)
        if not isinstance(geom, trimesh.Trimesh) or len(geom.faces) == 0:
            continue
        verts = trimesh.transformations.transform_points(np.asarray(geom.vertices, dtype=np.float64), mat)
        verts_zup = gltf_yup_to_gta_zup(verts.astype(np.float32)).astype(np.float64)
        v_list.append(verts_zup)
        f_list.append(np.asarray(geom.faces, dtype=np.int64) + v_off)
        v_off += len(verts_zup)
    if not v_list:
        return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.int64)
    return np.vstack(v_list), np.vstack(f_list)


def _ray_triangles_min_t(
    origin: np.ndarray,
    direction: np.ndarray,
    tris_v0: np.ndarray,
    tris_v1: np.ndarray,
    tris_v2: np.ndarray,
    *,
    t_min: float = 1e-4,
) -> float:
    """Vectorized Möller–Trumbore ray-triangle intersection returning nearest t (inf if no hit)."""
    if len(tris_v0) == 0:
        return float("inf")
    eps = 1e-8
    e1 = tris_v1 - tris_v0
    e2 = tris_v2 - tris_v0
    h = np.cross(direction[None, :], e2)
    a = np.einsum("ij,ij->i", e1, h)
    valid = np.abs(a) > eps
    if not np.any(valid):
        return float("inf")
    f = np.zeros_like(a)
    f[valid] = 1.0 / a[valid]
    s = origin[None, :] - tris_v0
    u = f * np.einsum("ij,ij->i", s, h)
    valid &= (u >= 0.0) & (u <= 1.0)
    if not np.any(valid):
        return float("inf")
    q = np.cross(s, e1)
    v = f * np.einsum("ij,j->i", q, direction)
    valid &= (v >= 0.0) & ((u + v) <= 1.0)
    if not np.any(valid):
        return float("inf")
    t = f * np.einsum("ij,ij->i", e2, q)
    valid &= t > t_min
    if not np.any(valid):
        return float("inf")
    return float(np.min(t[valid]))


def _count_tris_piercing_portal(
    corners: list[list[float]],
    tris_v0: np.ndarray,
    tris_v1: np.ndarray,
    tris_v2: np.ndarray,
    *,
    shrink_m: float = 0.08,
) -> int:
    """Count mesh triangles whose interior intersects a portal quad shrunk inward by `shrink_m`."""
    if len(corners) < 3 or len(tris_v0) == 0:
        return 0
    c = np.asarray(corners[:4], dtype=np.float64)
    center = c.mean(axis=0)
    # Build orthonormal portal plane frame (u_ax, v_ax, n_ax)
    e_u = c[1] - c[0]
    e_v = c[3] - c[0]
    lu = float(np.linalg.norm(e_u))
    lv = float(np.linalg.norm(e_v))
    if lu < 0.25 or lv < 0.25:
        return 0
    u_ax = e_u / lu
    n_ax = np.cross(e_u, e_v)
    ln = float(np.linalg.norm(n_ax))
    if ln < 1e-6:
        return 0
    n_ax = n_ax / ln
    v_ax = np.cross(n_ax, u_ax)

    # Compute local (u, v) bounds of portal shrunk by shrink_m
    rel_c = c - center[None, :]
    cu = rel_c @ u_ax
    cv = rel_c @ v_ax
    u_min, u_max = float(cu.min()) + shrink_m, float(cu.max()) - shrink_m
    v_min, v_max = float(cv.min()) + shrink_m, float(cv.max()) - shrink_m
    if u_max <= u_min or v_max <= v_min:
        return 0

    # Signed distances of all triangle vertices to portal plane
    d0 = (tris_v0 - center[None, :]) @ n_ax
    d1 = (tris_v1 - center[None, :]) @ n_ax
    d2 = (tris_v2 - center[None, :]) @ n_ax

    # Keep only triangles that straddle or lie within +/- 0.03 m of the portal plane
    d_min = np.minimum(np.minimum(d0, d1), d2)
    d_max = np.maximum(np.maximum(d0, d1), d2)
    cand = np.nonzero((d_min <= 0.03) & (d_max >= -0.03))[0]
    if len(cand) == 0:
        return 0

    # For each candidate triangle, test segment/plane intersections & coplanar centroid inside shrunk portal rect
    piercing = 0
    for idx in cand:
        pts = (tris_v0[idx], tris_v1[idx], tris_v2[idx])
        ds = (float(d0[idx]), float(d1[idx]), float(d2[idx]))
        # Collect points of the triangle intersecting the portal plane (|d| <= 0.03 or edge crossing d=0)
        hit_pts: list[np.ndarray] = []
        for k in range(3):
            if abs(ds[k]) <= 0.03:
                hit_pts.append(pts[k])
            kn = (k + 1) % 3
            if (ds[k] < 0.0 and ds[kn] > 0.0) or (ds[k] > 0.0 and ds[kn] < 0.0):
                t = -ds[k] / (ds[kn] - ds[k])
                hit_pts.append(pts[k] + t * (pts[kn] - pts[k]))
        if not hit_pts:
            continue
        hp = np.asarray(hit_pts, dtype=np.float64) - center[None, :]
        hu = hp @ u_ax
        hv = hp @ v_ax
        # Also include midpoint of crossing segment so large walls spanning across the portal are caught!
        if len(hit_pts) >= 2:
            hu = np.append(hu, 0.5 * (hu[0] + hu[-1]))
            hv = np.append(hv, 0.5 * (hv[0] + hv[-1]))
        # Check if segment / polygon in (u,v) intersects [u_min, u_max] x [v_min, v_max]
        if float(hu.max()) < u_min or float(hu.min()) > u_max or float(hv.max()) < v_min or float(hv.min()) > v_max:
            continue
        # Test exact 2D overlap against shrunk portal rectangle using Shapely
        p_rect = box(u_min, v_min, u_max, v_max)
        if len(hu) >= 3:
            poly_uv = Polygon(zip(hu.tolist(), hv.tolist())).buffer(0)
            if poly_uv.intersects(p_rect):
                piercing += 1
        elif len(hu) == 2:
            if LineString([(float(hu[0]), float(hv[0])), (float(hu[1]), float(hv[1]))]).intersects(p_rect):
                piercing += 1
        else:
            if p_rect.contains(Point(float(hu[0]), float(hv[0]))):
                piercing += 1
    return piercing


def check_portals_and_interior_detail(mlo_dir: Path) -> dict[str, Any]:
    violations: list[dict[str, Any]] = []
    manifest_path = mlo_dir / "mlo_manifest.json"
    if not manifest_path.is_file():
        return {
            "check": "UNOBSTRUCTED_PORTALS_AND_MIN_INTERIOR_DETAIL",
            "passed": False,
            "violation_count": 1,
            "violations": [{"kind": "missing_mlo_manifest", "path": str(manifest_path)}],
        }
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    rooms = manifest.get("rooms") or []
    portals = manifest.get("portals") or []

    room_tris_counts: dict[str, int] = {}
    room_v_zup: dict[int, np.ndarray] = {}
    all_v0: list[np.ndarray] = []
    all_v1: list[np.ndarray] = []
    all_v2: list[np.ndarray] = []

    for rspec in rooms:
        r_idx = int(rspec["index"])
        r_name = str(rspec["name"])
        glb_p = mlo_dir / str(rspec["glb"])
        verts, faces = _load_glb_tris_zup(glb_p)
        n_tris = int(len(faces))
        room_tris_counts[r_name] = n_tris
        room_v_zup[r_idx] = verts
        if n_tris > 0:
            all_v0.append(verts[faces[:, 0]])
            all_v1.append(verts[faces[:, 1]])
            all_v2.append(verts[faces[:, 2]])
        if r_idx >= 1 and n_tris < 250:
            violations.append({
                "kind": "interior_room_below_min_tris",
                "room": r_name,
                "tris": n_tris,
                "min_required": 250,
            })

    tv0 = np.vstack(all_v0) if all_v0 else np.zeros((0, 3), dtype=np.float64)
    tv1 = np.vstack(all_v1) if all_v1 else np.zeros((0, 3), dtype=np.float64)
    tv2 = np.vstack(all_v2) if all_v2 else np.zeros((0, 3), dtype=np.float64)

    portal_piercing_counts: dict[str, int] = {}
    entry_sightline_m: float | None = None

    for pspec in portals:
        pname = str(pspec.get("name") or "portal")
        corners = pspec.get("corners") or []
        n_pierce = _count_tris_piercing_portal(corners, tv0, tv1, tv2, shrink_m=0.08)
        portal_piercing_counts[pname] = n_pierce
        if n_pierce > 0:
            violations.append({
                "kind": "portal_piercing_faces",
                "portal": pname,
                "piercing_face_count": n_pierce,
            })

        # Exterior entry portal sightline into ROOM_01 (>= 2.0 m unobstructed!)
        r_from = int(pspec.get("room_from", -1))
        r_to = int(pspec.get("room_to", -1))
        if {r_from, r_to} == {0, 1} and len(corners) >= 4:
            c = np.asarray(corners[:4], dtype=np.float64)
            p_center = c.mean(axis=0)
            n_ax = np.cross(c[1] - c[0], c[3] - c[0])
            ln = float(np.linalg.norm(n_ax))
            if ln > 1e-6:
                n_ax = n_ax / ln
                # Orient n_ax inward toward ROOM_01 centroid
                r1_v = room_v_zup.get(1)
                if r1_v is not None and len(r1_v) > 0:
                    r1_center = 0.5 * (r1_v.min(axis=0) + r1_v.max(axis=0))
                    if float(np.dot(r1_center - p_center, n_ax)) < 0.0:
                        n_ax = -n_ax
                ray_origin = p_center + n_ax * 0.12
                min_t = _ray_triangles_min_t(ray_origin, n_ax, tv0, tv1, tv2, t_min=0.05)
                entry_sightline_m = round(float(min_t), 3) if math.isfinite(min_t) else 99.0
                if min_t < 2.0:
                    violations.append({
                        "kind": "obstructed_entry_portal_sightline",
                        "portal": pname,
                        "sightline_m": entry_sightline_m,
                        "min_required_m": 2.0,
                    })

    return {
        "check": "UNOBSTRUCTED_PORTALS_AND_MIN_INTERIOR_DETAIL",
        "passed": len(violations) == 0,
        "violation_count": len(violations),
        "room_tris": room_tris_counts,
        "portal_piercing_counts": portal_piercing_counts,
        "entry_sightline_m": entry_sightline_m,
        "violations": violations[:25],
    }


# ---------------------------------------------------------------------------
# Check 6: ZERO_SLOT_ID_HARDCODING
# ---------------------------------------------------------------------------

def check_zero_slot_id_hardcoding(slots_manifest_path: Path = DEFAULT_SLOTS_MANIFEST) -> dict[str, Any]:
    violations: list[dict[str, Any]] = []
    slots_doc = json.loads(slots_manifest_path.read_text(encoding="utf-8"))
    slot_ids = {str(s["slot_id"]) for s in slots_doc}

    def _const_strings(node: ast.AST) -> list[str]:
        out: list[str] = []
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            out.append(node.value)
        elif isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            for elt in node.elts:
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                    out.append(elt.value)
        return out

    for fpath in AUDIT_SOURCE_FILES:
        if not fpath.is_file():
            continue
        tree = ast.parse(fpath.read_text(encoding="utf-8"), filename=str(fpath))
        for node in ast.walk(tree):
            # Flag any comparison against a slot_id literal (e.g. `if slot_id == "bx_rpt":` or `in ("bx_rpt", ...)`)
            if isinstance(node, ast.Compare):
                for sub in [node.left, *node.comparators]:
                    for s in _const_strings(sub):
                        if s in slot_ids:
                            violations.append({
                                "file": str(fpath.relative_to(REPO_ROOT).as_posix()),
                                "line": int(getattr(node, "lineno", 0)),
                                "kind": "slot_id_comparison",
                                "value": s,
                            })
            # Flag any dict literal with a slot_id literal as a key
            elif isinstance(node, ast.Dict):
                for k in node.keys:
                    if isinstance(k, ast.Constant) and isinstance(k.value, str) and k.value in slot_ids:
                        violations.append({
                            "file": str(fpath.relative_to(REPO_ROOT).as_posix()),
                            "line": int(getattr(node, "lineno", 0)),
                            "kind": "slot_id_dict_key",
                            "value": k.value,
                        })

    return {
        "check": "ZERO_SLOT_ID_HARDCODING",
        "passed": len(violations) == 0,
        "violation_count": len(violations),
        "audited_files": [str(p.relative_to(REPO_ROOT).as_posix()) for p in AUDIT_SOURCE_FILES if p.is_file()],
        "violations": violations[:25],
    }


# ---------------------------------------------------------------------------
# Main Runner
# ---------------------------------------------------------------------------

def lint_slot(
    slot_id: str,
    *,
    refs_dir: Path = DEFAULT_REFS,
    builds_dir: Path = DEFAULT_BUILDS,
    slots_manifest: Path = DEFAULT_SLOTS_MANIFEST,
) -> dict[str, Any]:
    site_gis_dir = refs_dir / slot_id / "site_gis"
    sf_path = site_gis_dir / "site_features.json"
    compiled_path = site_gis_dir / "site_compiled_layers.json"
    mlo_dir = builds_dir / slot_id / "master_ir_mlo"

    if not sf_path.is_file() or not compiled_path.is_file():
        raise FileNotFoundError(f"Missing site_features.json or site_compiled_layers.json in {site_gis_dir}")

    sf = json.loads(sf_path.read_text(encoding="utf-8"))
    compiled = json.loads(compiled_path.read_text(encoding="utf-8"))

    checks = [
        check_zero_wall_road_crossings(sf, compiled),
        check_zero_prop_collisions(compiled),
        check_zero_playground_on_court(compiled),
        check_zero_same_layer_overlaps(compiled),
        check_portals_and_interior_detail(mlo_dir),
        check_zero_slot_id_hardcoding(slots_manifest),
    ]
    total_violations = sum(int(c["violation_count"]) for c in checks)
    all_passed = all(bool(c["passed"]) for c in checks)

    report = {
        "slot_id": slot_id,
        "all_passed": all_passed,
        "total_violations": total_violations,
        "checks": {c["check"]: c for c in checks},
    }
    out_path = builds_dir / slot_id / "geometry_lint_report.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Automated 3D Geometry Linter Gate (Invariant 4)")
    parser.add_argument("--slot", default="", help="Slot ID to lint")
    parser.add_argument("--all-wave1", action="store_true", help="Lint all 17 Wave 1 slots")
    parser.add_argument("--slots-manifest", type=Path, default=DEFAULT_SLOTS_MANIFEST)
    parser.add_argument("--refs-dir", type=Path, default=DEFAULT_REFS)
    parser.add_argument("--builds-dir", type=Path, default=DEFAULT_BUILDS)
    args = parser.parse_args(argv)

    if args.all_wave1:
        slots_doc = json.loads(args.slots_manifest.read_text(encoding="utf-8"))
        slot_ids = [str(s["slot_id"]) for s in slots_doc if int(s.get("wave", 0)) == 1]
    elif args.slot:
        slot_ids = [args.slot]
    else:
        raise SystemExit("Pass --slot <slot_id> or --all-wave1")

    any_failed = False
    for sid in slot_ids:
        rep = lint_slot(sid, refs_dir=args.refs_dir, builds_dir=args.builds_dir, slots_manifest=args.slots_manifest)
        status = "PASS" if rep["all_passed"] else "FAIL"
        summary_parts = [
            f"{k}=OK" if v["passed"] else f"{k}=FAIL({v['violation_count']})"
            for k, v in rep["checks"].items()
        ]
        print(f"[LINT {status}] {sid} | violations={rep['total_violations']} | " + " | ".join(summary_parts))
        if not rep["all_passed"]:
            any_failed = True
            for k, v in rep["checks"].items():
                if not v["passed"]:
                    print(f"  -> {k}: {v['violations'][:5]}")
    return 1 if any_failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
