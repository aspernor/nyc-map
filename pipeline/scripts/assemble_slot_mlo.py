#!/usr/bin/env python3
"""Headless Blender 5.3 Real-Footprint Slot MLO Assembler (All 18 Wave 1 Slots).

Builds release-grade `builds/<slot>/<slot>_slot_final.blend` (and `_slot_base.blend`)
directly from real NYC GIS footprints in `refs/mlo_ground_truth/<slot>/mlo_1to1_blueprint.json`
under the compressed FiveM world contract (`config/slots_manifest.json`):
  - `BASE_WORLD_SURROUND`: locked `base_world` GLB (for `bx_rpt`) or auto-generated
    local curb/road/neighbor collar (for other Wave 1 slots) aligned flush at Z=0.0.
  - `SLOT_GUIDES`: non-export `slot_bounds.glb` (when present) + `CURB_ENTRY_0/1`.
  - `SLOT_MLO_EXPORT`: exact `compile_mlo.py` contract:
      - `ROOM_00_limbo`: watertight plaza deck at Z=0.0, real GIS-fitted hero complex
        skinned in windowless masonry (`WallSurface_BrownBrick_Plain`, `WallSurface_Brick_Plain`,
        `WallSurface_TanBrick_Plain`, `WallSurface_Concrete_Plain`), 3D pilasters,
        recessed glazing & mullions, cantilevered overhangs, rooftop bulkheads/HVAC,
        open wrought-iron picket fencing on concrete knee walls, open courtyard gates
        (>= 2.6 m), raised planters, stepped stairs with handrails, and entry canopy.
      - `ROOM_01_*`, `ROOM_02_*`, `ROOM_03_*`: walk-in 3-room interior shells matching
        slot archetype using ONLY `Interior_Ceiling`, `Interior_Tile`, `Interior_Plaster`,
        and windowless trim (ZERO painted exterior windows anywhere inside).
      - `PORTALS`: 3 exact 4-vertex planar quad meshes with zero crossing triangles.
      - `PROP_SOCKETS`: Empties strictly using Layer 2 socket names in `prop_map.json`.
  - `QA_CAMERAS`: 8 QA cameras rendered to `builds/<slot>/qa_renders/<pass>/`
    and stitched into `<pass>_sheet.png`.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

try:
    import bpy  # type: ignore
    import bmesh  # type: ignore
    from mathutils import Euler, Matrix, Vector  # type: ignore
    IN_BLENDER = True
except ImportError:
    IN_BLENDER = False

try:
    from PIL import Image, ImageDraw, ImageFont
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

REPO_ROOT = Path(__file__).resolve().parents[2]
UV_TILE_METRES = 4.0

CANONICAL_MATERIALS: dict[str, dict[str, Any]] = {
    "WallSurface_Brick": {"rgba": (0.52, 0.24, 0.19, 1.0), "rough": 0.86, "metal": 0.0},
    "WallSurface_BrownBrick_Plain": {"rgba": (0.54, 0.38, 0.29, 1.0), "rough": 0.87, "metal": 0.0},
    "WallSurface_Brick_Plain": {"rgba": (0.55, 0.27, 0.21, 1.0), "rough": 0.87, "metal": 0.0},
    "WallSurface_TanBrick_Plain": {"rgba": (0.76, 0.66, 0.51, 1.0), "rough": 0.86, "metal": 0.0},
    "WallSurface_Concrete": {"rgba": (0.71, 0.69, 0.64, 1.0), "rough": 0.88, "metal": 0.0},
    "WallSurface_Concrete_Plain": {"rgba": (0.71, 0.68, 0.63, 1.0), "rough": 0.87, "metal": 0.0},
    "WallSurface_Glass": {"rgba": (0.14, 0.21, 0.26, 1.0), "rough": 0.14, "metal": 0.22},
    "Interior_Plaster": {"rgba": (0.88, 0.86, 0.83, 1.0), "rough": 0.86, "metal": 0.0},
    "Interior_Tile": {"rgba": (0.79, 0.77, 0.73, 1.0), "rough": 0.30, "metal": 0.0},
    "Interior_Ceiling": {"rgba": (0.91, 0.91, 0.89, 1.0), "rough": 0.92, "metal": 0.0},
    "RoofSurface_Tar": {"rgba": (0.18, 0.19, 0.20, 1.0), "rough": 0.90, "metal": 0.0},
    "RoofSurface_Green": {"rgba": (0.29, 0.46, 0.24, 1.0), "rough": 0.88, "metal": 0.0},
    "RoofSurface_Shingle": {"rgba": (0.42, 0.34, 0.29, 1.0), "rough": 0.90, "metal": 0.0},
    "Ground_Concrete": {"rgba": (0.65, 0.64, 0.62, 1.0), "rough": 0.84, "metal": 0.0},
    "Ground_Asphalt": {"rgba": (0.16, 0.16, 0.17, 1.0), "rough": 0.88, "metal": 0.0},
    "Ground_Grass": {"rgba": (0.27, 0.41, 0.20, 1.0), "rough": 0.90, "metal": 0.0},
    "Fence_Metal": {"rgba": (0.11, 0.12, 0.14, 1.0), "rough": 0.40, "metal": 0.80},
    "Road_Markings": {"rgba": (0.95, 0.80, 0.18, 1.0), "rough": 0.72, "metal": 0.0},
}

ARCHETYPE_ROOM_NAMES: dict[str, tuple[str, str, str]] = {
    "highrise_tower": ("lobby_vestibule", "elevator_corridor", "tower_unit_a"),
    "cruciform_slab": ("lobby_vestibule", "elevator_corridor", "tower_unit_a"),
    "nycha_6story": ("lobby_vestibule", "elevator_corridor", "tower_unit_a"),
    "brownstone_walkup": ("stoop_parlor", "front_living", "back_kitchen"),
    "canarsie_detached": ("porch_foyer", "living_dining", "rear_kitchen"),
}

SLOT_MASONRY_STYLE: dict[str, tuple[str, str]] = {
    "bx_rpt": ("WallSurface_BrownBrick_Plain", "WallSurface_Concrete_Plain"),
    "mn_polo_grounds": ("WallSurface_TanBrick_Plain", "WallSurface_Concrete_Plain"),
    "bx_highbridge": ("WallSurface_Brick_Plain", "WallSurface_Concrete_Plain"),
    "bx_monterey": ("WallSurface_BrownBrick_Plain", "WallSurface_TanBrick_Plain"),
    "bx_mott_haven": ("WallSurface_Brick_Plain", "WallSurface_Concrete_Plain"),
    "bx_courtlandt": ("WallSurface_Brick_Plain", "WallSurface_TanBrick_Plain"),
    "bx_sevside_187": ("WallSurface_Brick_Plain", "WallSurface_BrownBrick_Plain"),
    "mn_sugar_hill": ("WallSurface_BrownBrick_Plain", "WallSurface_Brick_Plain"),
    "mn_grant": ("WallSurface_TanBrick_Plain", "WallSurface_Brick_Plain"),
    "mn_wagner": ("WallSurface_Brick_Plain", "WallSurface_TanBrick_Plain"),
    "mn_taft": ("WallSurface_TanBrick_Plain", "WallSurface_Brick_Plain"),
    "bk_brownsville": ("WallSurface_Brick_Plain", "WallSurface_Concrete_Plain"),
    "bk_canarsie": ("WallSurface_TanBrick_Plain", "WallSurface_Brick_Plain"),
    "bk_flatbush": ("WallSurface_BrownBrick_Plain", "WallSurface_Brick_Plain"),
    "bk_bedstuy_marcy": ("WallSurface_Brick_Plain", "WallSurface_BrownBrick_Plain"),
    "bk_east_ny_pink": ("WallSurface_Brick_Plain", "WallSurface_TanBrick_Plain"),
    "qn_queensbridge": ("WallSurface_Brick_Plain", "WallSurface_Concrete_Plain"),
    "qn_south_jamaica": ("WallSurface_Brick_Plain", "WallSurface_TanBrick_Plain"),
}


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    if IN_BLENDER and "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    elif IN_BLENDER:
        argv = []
    else:
        argv = argv[1:]
    parser = argparse.ArgumentParser(description="Headless Blender 5.3 Real-Footprint Slot MLO Assembler")
    parser.add_argument("--slot", default="bx_rpt", help="Slot ID from config/slots_manifest.json")
    parser.add_argument("--slots-manifest", type=Path, default=REPO_ROOT / "config" / "slots_manifest.json")
    parser.add_argument("--refs-root", type=Path, default=REPO_ROOT / "refs" / "mlo_ground_truth")
    parser.add_argument("--base-glb", type=Path, default=None, help="Override base_world HD GLB")
    parser.add_argument("--bounds-glb", type=Path, default=None, help="Override slot_bounds.glb")
    parser.add_argument("--pbr-dir", type=Path, default=None, help="Override base_world/pbr directory")
    parser.add_argument("--out-blend", type=Path, default=None, help="Override output .blend path")
    parser.add_argument("--pass-name", default="pass_01", help="QA render pass folder name (default: pass_01)")
    parser.add_argument("--skip-render", action="store_true", help="Build .blend without rendering QA cameras")
    parser.add_argument("--width", type=int, default=640, help="QA render width")
    parser.add_argument("--height", type=int, default=360, help="QA render height")
    parser.add_argument("--samples", type=int, default=16, help="EEVEE samples for QA render")
    parser.add_argument("--stitch-dir", type=Path, default=None, help="System Python mode: stitch pass_XX_sheet.png")
    return parser.parse_args(argv)


# --------------------------------------------------------------------------- Pure-Python 2D Geometry Helpers
def compute_polygon_centroid(ring: list[tuple[float, float]]) -> tuple[float, float]:
    n = len(ring)
    area2 = 0.0
    cx6 = 0.0
    cy6 = 0.0
    for i in range(n):
        x0, y0 = ring[i]
        x1, y1 = ring[(i + 1) % n]
        cross = x0 * y1 - x1 * y0
        area2 += cross
        cx6 += (x0 + x1) * cross
        cy6 += (y0 + y1) * cross
    if abs(area2) < 1e-9:
        return sum(p[0] for p in ring) / n, sum(p[1] for p in ring) / n
    return cx6 / (3.0 * area2), cy6 / (3.0 * area2)


def _signed_area_2d(pts: list[tuple[float, float]]) -> float:
    n = len(pts)
    return 0.5 * sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))


def _clean_ccw_ring(raw: list[Any], min_edge_m: float = 0.35) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for p in raw:
        xy = (float(p[0]), float(p[1]))
        if not pts or math.hypot(xy[0] - pts[-1][0], xy[1] - pts[-1][1]) >= min_edge_m:
            pts.append(xy)
    if len(pts) >= 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < min_edge_m:
        pts.pop()
    if len(pts) < 3:
        return []
    # Remove collinear vertices
    filtered: list[tuple[float, float]] = []
    n = len(pts)
    for i in range(n):
        a = pts[(i - 1) % n]
        b = pts[i]
        c = pts[(i + 1) % n]
        cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
        if abs(cross) > 1e-3:
            filtered.append(b)
    pts = filtered if len(filtered) >= 3 else pts
    if _signed_area_2d(pts) < 0.0:
        pts.reverse()
    return pts


def _point_in_tri_2d(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> bool:
    def sign(u, v, w):
        return (u[0] - w[0]) * (v[1] - w[1]) - (v[0] - w[0]) * (u[1] - w[1])
    d1 = sign(p, a, b)
    d2 = sign(p, b, c)
    d3 = sign(p, c, a)
    has_neg = (d1 < -1e-7) or (d2 < -1e-7) or (d3 < -1e-7)
    has_pos = (d1 > 1e-7) or (d2 > 1e-7) or (d3 > 1e-7)
    return not (has_neg and has_pos)


def _ear_clip_ccw(pts: list[tuple[float, float]]) -> list[tuple[int, int, int]]:
    n = len(pts)
    if n < 3:
        return []
    if n == 3:
        return [(0, 1, 2)]
    idx = list(range(n))
    tris: list[tuple[int, int, int]] = []
    guard = 0
    while len(idx) > 3 and guard < n * n + 16:
        guard += 1
        ear_found = False
        m = len(idx)
        for i in range(m):
            i0, i1, i2 = idx[(i - 1) % m], idx[i], idx[(i + 1) % m]
            a, b, c = pts[i0], pts[i1], pts[i2]
            cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if cross <= 1e-7:
                continue
            inside = False
            for j in idx:
                if j in (i0, i1, i2):
                    continue
                if _point_in_tri_2d(pts[j], a, b, c):
                    inside = True
                    break
            if not inside:
                tris.append((i0, i1, i2))
                idx.pop(i)
                ear_found = True
                break
        if not ear_found:
            # Fallback fan for degenerate sliver
            tris.append((idx[0], idx[1], idx[2]))
            idx.pop(1)
    if len(idx) == 3:
        tris.append((idx[0], idx[1], idx[2]))
    return tris


def _point_in_poly_2d(px: float, py: float, ring: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _interior_anchor_2d(ring: list[tuple[float, float]]) -> tuple[float, float]:
    cx, cy = compute_polygon_centroid(ring)
    if _point_in_poly_2d(cx, cy, ring):
        return cx, cy
    xs = [p[0] for p in ring]
    ys = [p[1] for p in ring]
    best = (cx, cy)
    best_d = -1.0
    for gx in range(1, 8):
        for gy in range(1, 8):
            tx = min(xs) + (max(xs) - min(xs)) * (gx / 8.0)
            ty = min(ys) + (max(ys) - min(ys)) * (gy / 8.0)
            if not _point_in_poly_2d(tx, ty, ring):
                continue
            d = min(math.hypot(tx - vx, ty - vy) for vx, vy in ring)
            if d > best_d:
                best_d = d
                best = (tx, ty)
    return best


def compute_slot_frame(slot: dict[str, Any]) -> dict[str, Any]:
    ring = [(float(p[0]), float(p[1])) for p in slot["footprint_polygon_world"]]
    cx, cy = compute_polygon_centroid(ring)
    e0x, e0y = ring[1][0] - ring[0][0], ring[1][1] - ring[0][1]
    e1x, e1y = ring[2][0] - ring[1][0], ring[2][1] - ring[1][1]
    width_m = math.hypot(e0x, e0y)
    depth_m = math.hypot(e1x, e1y)
    heading_rad = math.atan2(e0y, e0x)
    heading_deg = math.degrees(heading_rad)
    pad_z = float(slot["pad_z"])

    def to_local(wx: float, wy: float, wz: float) -> tuple[float, float, float]:
        dx, dy, dz = wx - cx, wy - cy, wz - pad_z
        c, s = math.cos(-heading_rad), math.sin(-heading_rad)
        return (dx * c - dy * s, dx * s + dy * c, dz)

    local_ring = [to_local(x, y, pad_z) for x, y in ring]
    curb_entries_local = [
        to_local(float(pt[0]), float(pt[1]), float(pt[2]) if len(pt) > 2 else pad_z)
        for pt in (slot.get("curb_entry_points") or [])
    ]
    return {
        "slot_id": str(slot["slot_id"]),
        "archetype": str(slot.get("archetype") or "highrise_tower"),
        "centroid_x": cx,
        "centroid_y": cy,
        "pad_z": pad_z,
        "heading_rad": heading_rad,
        "heading_deg": heading_deg,
        "width_m": width_m,
        "depth_m": depth_m,
        "streaming_radius_m": float(slot.get("streaming_radius_m", 180.0)),
        "footprint_world": ring,
        "footprint_local": local_ring,
        "curb_entries_local": curb_entries_local,
    }


def load_real_gis_hero_cluster(
    slot_id: str,
    archetype: str,
    frame: dict[str, Any],
    refs_root: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Select & fit real NYC GIS building footprints from `mlo_1to1_blueprint.json` into slot-local bounds.

    Returns `(hero_buildings_local, surround_context_buildings_local)`.
    """
    bp_path = refs_root / slot_id / "mlo_1to1_blueprint.json"
    if not bp_path.is_file():
        return [], []
    doc = json.loads(bp_path.read_text(encoding="utf-8"))
    raw_bldgs = doc.get("buildings") or []

    valid: list[dict[str, Any]] = []
    for b in raw_bldgs:
        outer = b.get("outer") or []
        if len(outer) < 3:
            continue
        area = float(b.get("area_m2") or 0.0)
        h = float(b.get("height_m") or 0.0)
        if area < 35.0 or h < 3.2:
            continue
        ctr = b.get("center") or [0.0, 0.0]
        dist = math.hypot(float(ctr[0]), float(ctr[1]))
        valid.append({
            "id": str(b.get("id") or ""),
            "address": str(b.get("address") or "").strip().upper(),
            "bbl": str(b.get("bbl") or "").strip(),
            "height_m": h,
            "floors": int(b.get("floors") or max(1, round(h / 3.2))),
            "area_m2": area,
            "dist_m": dist,
            "center": (float(ctr[0]), float(ctr[1])),
            "outer": [(float(p[0]), float(p[1])) for p in outer],
            "b_archetype": str(b.get("archetype") or ""),
        })
    if not valid:
        return [], []

    # 1. Select the hero cluster matching the slot's real complex
    near = [b for b in valid if b["dist_m"] <= 145.0]
    if not near:
        near = sorted(valid, key=lambda b: b["dist_m"])[:8]

    hero_raw: list[dict[str, Any]] = []
    if archetype in ("highrise_tower", "cruciform_slab", "nycha_6story"):
        # Group by address or BBL to catch multi-shaft complexes like 16 RICHMAN PLAZA / Polo Grounds / Pink / Queensbridge
        groups: dict[str, list[dict[str, Any]]] = {}
        for b in near:
            key = b["address"] or b["bbl"] or b["id"]
            groups.setdefault(key, []).append(b)
        min_tall = 35.0 if archetype == "highrise_tower" else 14.0
        best_grp: list[dict[str, Any]] = []
        best_score = -1.0
        for grp in groups.values():
            tall_cnt = sum(1 for g in grp if g["height_m"] >= min_tall)
            if len(grp) >= 2 and (tall_cnt >= 1 or max(g["area_m2"] for g in grp) >= 500.0):
                min_d = min(g["dist_m"] for g in grp)
                total_vol = sum(g["area_m2"] * g["height_m"] for g in grp)
                score = (total_vol ** 0.45) * (1.5 if tall_cnt >= 2 else 1.0) / (1.0 + min_d / 65.0)
                if score > best_score:
                    best_score = score
                    best_grp = grp
        if best_grp:
            hero_raw = sorted(best_grp, key=lambda b: (-b["height_m"], b["dist_m"]))[:6]
        else:
            # Nearest prominent residential/housing buildings
            cand = [b for b in near if b["height_m"] >= (20.0 if archetype == "highrise_tower" else 10.0)]
            if len(cand) < 2:
                cand = near
            cand.sort(key=lambda b: (b["dist_m"] - min(45.0, b["height_m"] * 0.7) - min(30.0, b["area_m2"] / 60.0)))
            hero_raw = cand[:5]
    else:
        # Brownstone walkup / Canarsie detached: authentic tight residential cluster nearest origin
        max_area = 650.0 if archetype == "canarsie_detached" else 900.0
        cand = [b for b in near if b["area_m2"] <= max_area and b["dist_m"] <= 95.0]
        if len(cand) < 3:
            cand = sorted(near, key=lambda b: b["dist_m"])[:6]
        else:
            cand.sort(key=lambda b: b["dist_m"])
            cand = cand[:7]
        hero_raw = cand

    hero_ids = {b["id"] for b in hero_raw}

    # 2. Rotate hero cluster by -heading_rad & proportionally fit inside usable parcel interior
    all_pts = [pt for b in hero_raw for pt in b["outer"]]
    bcx = sum(p[0] for p in all_pts) / len(all_pts)
    bcy = sum(p[1] for p in all_pts) / len(all_pts)
    c_r = math.cos(-frame["heading_rad"])
    s_r = math.sin(-frame["heading_rad"])

    def rot_pt(x: float, y: float) -> tuple[float, float]:
        dx, dy = x - bcx, y - bcy
        return (dx * c_r - dy * s_r, dx * s_r + dy * c_r)

    rot_rings = [[rot_pt(x, y) for x, y in b["outer"]] for b in hero_raw]
    rxs = [p[0] for r in rot_rings for p in r]
    rys = [p[1] for r in rot_rings for p in r]
    r_minx, r_maxx = min(rxs), max(rxs)
    r_miny, r_maxy = min(rys), max(rys)
    span_x = max(1.0, r_maxx - r_minx)
    span_y = max(1.0, r_maxy - r_miny)
    mid_x = 0.5 * (r_minx + r_maxx)
    mid_y = 0.5 * (r_miny + r_maxy)

    hw = frame["width_m"] * 0.5
    hd = frame["depth_m"] * 0.5
    # Leave >= 6.5 m perimeter courtyard/sidewalk margin and front plaza clearance facing CURB_ENTRY_0
    target_w = max(24.0, (hw - 7.0) * 2.0)
    target_d = max(24.0, (hd - 8.5) * 2.0)
    # Keep uniform scale <= 1.0 (never stretch small buildings artificially, compress big superblocks smoothly)
    scale_xy = min(1.0, target_w / span_x, target_d / span_y)
    # Center the cluster slightly north (+3.5 m) to showcase the front plaza & lobby entrance
    target_cy = 3.5

    max_raw_h = max((b["height_m"] for b in hero_raw), default=24.0)
    # Keep max roof height strictly <= 102 m so bulkheads/HVAC stay strictly below Z = 114 m
    cap_roof_h = 98.0 if archetype == "highrise_tower" else 76.0
    scale_h = min(1.0, cap_roof_h / max(1.0, max_raw_h))

    hero_fitted: list[dict[str, Any]] = []
    for b, rring in zip(hero_raw, rot_rings):
        fitted = _clean_ccw_ring(
            [((px - mid_x) * scale_xy, (py - mid_y) * scale_xy + target_cy) for px, py in rring],
            min_edge_m=0.35,
        )
        if len(fitted) < 3:
            continue
        f_h = max(4.2, round(b["height_m"] * scale_h, 2))
        fxs = [p[0] for p in fitted]
        fys = [p[1] for p in fitted]
        hero_fitted.append({
            "id": b["id"],
            "ring": fitted,
            "height_m": f_h,
            "raw_height_m": b["height_m"],
            "floors": max(1, round(f_h / 3.1)),
            "bbox": (min(fxs), min(fys), max(fxs), max(fys)),
            "area_m2": abs(_signed_area_2d(fitted)),
            "b_archetype": b["b_archetype"],
        })

    # 3. Also gather lightweight surrounding context buildings (strictly outside parcel + street collar)
    surround_ctx: list[dict[str, Any]] = []
    collar_x = hw + 17.0
    collar_y = hd + 17.0
    for b in valid:
        if b["id"] in hero_ids or b["dist_m"] > 220.0:
            continue
        rr = _clean_ccw_ring([rot_pt(x, y) for x, y in b["outer"]], min_edge_m=0.8)
        if len(rr) < 3:
            continue
        sring = [((px - mid_x) * 0.92, (py - mid_y) * 0.92) for px, py in rr]
        sxs = [p[0] for p in sring]
        sys_ = [p[1] for p in sring]
        # Skip anything overlapping the parcel or surrounding avenue collar
        if max(sxs) > -collar_x and min(sxs) < collar_x and max(sys_) > -collar_y and min(sys_) < collar_y:
            continue
        if max(abs(min(sxs)), abs(max(sxs)), abs(min(sys_)), abs(max(sys_))) > 155.0:
            continue
        surround_ctx.append({
            "id": b["id"],
            "ring": sring,
            "height_m": min(48.0, max(5.0, round(b["height_m"] * 0.85, 2))),
        })
        if len(surround_ctx) >= 24:
            break

    return hero_fitted, surround_ctx


# --------------------------------------------------------------------------- QA Contact Sheet Stitcher
def _load_font(size: int):
    if not HAS_PIL:
        return None
    for fname in ("segoeuib.ttf", "segoeui.ttf", "arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf"):
        for base in ("C:/Windows/Fonts", "/usr/share/fonts/truetype/dejavu", "/System/Library/Fonts/Supplemental"):
            p = Path(base) / fname
            if p.is_file():
                try:
                    return ImageFont.truetype(str(p), size)
                except Exception:
                    pass
    return ImageFont.load_default()


def stitch_pass_sheet(pass_dir: Path) -> Path | None:
    pass_name = pass_dir.name
    manifest_path = pass_dir / f"{pass_name}_manifest.json"
    if not manifest_path.is_file():
        manifest_path = pass_dir / "pass_00_manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing pass manifest in {pass_dir}")
    doc = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not HAS_PIL:
        print(f"  [NOTE] Pillow not in Blender Python; run --stitch-dir {pass_dir} with system Python.")
        return None

    renders = doc.get("renders") or []
    cols = 4
    rows = max(1, math.ceil(len(renders) / cols))
    tw, th, cap_h, pad, hdr_h = 560, 315, 34, 14, 58
    W = cols * tw + (cols + 1) * pad
    H = hdr_h + rows * (th + cap_h) + (rows + 1) * pad
    sheet = Image.new("RGB", (W, H), (12, 16, 24))
    draw = ImageDraw.Draw(sheet)
    font_hdr = _load_font(20)
    font_sub = _load_font(13)
    font_cap = _load_font(14)

    draw.rectangle([0, 0, W, hdr_h], fill=(18, 25, 38))
    draw.text(
        (pad, 10),
        f"BLENDER 5.3 RELEASE SLOT MLO QA — {doc.get('slot_id', '').upper()} ({pass_name.upper()})",
        fill=(241, 245, 249),
        font=font_hdr,
    )
    frame = doc.get("frame") or {}
    draw.text(
        (pad, 36),
        f"Archetype: {frame.get('archetype','')} | GIS hero parts: {doc.get('gis_hero_count',0)} | pad_z={frame.get('pad_z',0):.1f}m | hdg={frame.get('heading_deg',0):.2f} deg | parcel={frame.get('width_m',0):.1f}x{frame.get('depth_m',0):.1f}m",
        fill=(125, 211, 252),
        font=font_sub,
    )

    for idx, item in enumerate(renders):
        r, c = idx // cols, idx % cols
        x0 = pad + c * (tw + pad)
        y0 = hdr_h + pad + r * (th + cap_h + pad)
        img_p = pass_dir / item["file"]
        if img_p.is_file():
            with Image.open(img_p) as im:
                sheet.paste(im.convert("RGB").resize((tw, th), Image.Resampling.LANCZOS), (x0, y0))
        draw.rectangle([x0, y0, x0 + tw - 1, y0 + th + cap_h - 1], outline=(51, 65, 85), width=2)
        draw.rectangle([x0 + 1, y0 + th, x0 + tw - 2, y0 + th + cap_h - 2], fill=(20, 29, 44))
        draw.text((x0 + 10, y0 + th + 9), f"{idx + 1:02d}. {item['camera']}", fill=(226, 232, 240), font=font_cap)

    out_sheet = pass_dir / f"{pass_name}_sheet.png"
    sheet.save(out_sheet, format="PNG", optimize=True)
    print(f"  [QA SHEET] {out_sheet}")
    return out_sheet


# --------------------------------------------------------------------------- Blender Scene Builders
def _ensure_collection(name: str, parent=None):
    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
        if parent is None:
            bpy.context.scene.collection.children.link(col)
        else:
            parent.children.link(col)
    return col


def _link_exclusively(obj, target_col) -> None:
    for col in list(obj.users_collection):
        col.objects.unlink(obj)
    target_col.objects.link(obj)


def _build_pbr_material(name: str, pbr_dir: Path | None) -> Any:
    mat = bpy.data.materials.get(name)
    if mat is None:
        mat = bpy.data.materials.new(name=name)
    nt = mat.node_tree
    if nt is None:
        mat.use_nodes = True
        nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (400, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (100, 0)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    defaults = CANONICAL_MATERIALS.get(name, {"rgba": (0.6, 0.6, 0.6, 1.0), "rough": 0.85, "metal": 0.0})
    bsdf.inputs["Base Color"].default_value = defaults["rgba"]
    bsdf.inputs["Roughness"].default_value = defaults["rough"]
    bsdf.inputs["Metallic"].default_value = defaults["metal"]

    if name == "Road_Markings":
        # Preserve baked yellow/white vertex colors on road markings
        vcol = nt.nodes.new("ShaderNodeVertexColor")
        vcol.location = (-200, 200)
        nt.links.new(vcol.outputs["Color"], bsdf.inputs["Base Color"])
        return mat

    if pbr_dir and pbr_dir.is_dir():
        albedo_p = pbr_dir / f"{name}_albedo.png"
        normal_p = pbr_dir / f"{name}_normal.png"
        orm_p = pbr_dir / f"{name}_orm.png"

        if albedo_p.is_file():
            tex = nt.nodes.new("ShaderNodeTexImage")
            tex.location = (-320, 220)
            tex.image = bpy.data.images.load(str(albedo_p), check_existing=True)
            tex.image.colorspace_settings.name = "sRGB"
            nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])

        if orm_p.is_file():
            tex_orm = nt.nodes.new("ShaderNodeTexImage")
            tex_orm.location = (-440, -40)
            tex_orm.image = bpy.data.images.load(str(orm_p), check_existing=True)
            tex_orm.image.colorspace_settings.name = "Non-Color"
            sep = nt.nodes.new("ShaderNodeSeparateColor")
            sep.location = (-160, -40)
            nt.links.new(tex_orm.outputs["Color"], sep.inputs["Color"])
            nt.links.new(sep.outputs["Green"], bsdf.inputs["Roughness"])
            nt.links.new(sep.outputs["Blue"], bsdf.inputs["Metallic"])

        if normal_p.is_file():
            tex_n = nt.nodes.new("ShaderNodeTexImage")
            tex_n.location = (-440, -300)
            tex_n.image = bpy.data.images.load(str(normal_p), check_existing=True)
            tex_n.image.colorspace_settings.name = "Non-Color"
            nmap = nt.nodes.new("ShaderNodeNormalMap")
            nmap.location = (-160, -300)
            nmap.inputs["Strength"].default_value = 0.72
            nt.links.new(tex_n.outputs["Color"], nmap.inputs["Color"])
            nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    return mat


def _bind_surround_materials(objs: list[Any], materials: dict[str, Any]) -> None:
    for obj in objs:
        if obj.type != "MESH" or not obj.data:
            continue
        for i, mat in enumerate(obj.data.materials):
            if mat is None:
                continue
            base_name = mat.name.split(".")[0]
            if base_name in materials:
                obj.data.materials[i] = materials[base_name]


def _import_glb_into_collection(
    glb_path: Path,
    target_col,
    transform_matrix: Matrix,
    *,
    lock_transforms: bool = False,
    name_prefix: str = "",
) -> list[Any]:
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(glb_path))
    imported = [o for o in bpy.data.objects if o not in before]
    for obj in imported:
        _link_exclusively(obj, target_col)
        if name_prefix and not obj.name.startswith(name_prefix):
            obj.name = f"{name_prefix}{obj.name}"
    roots = [o for o in imported if o.parent is None]
    for root in roots:
        root.matrix_world = transform_matrix @ root.matrix_world
    bpy.context.view_layer.update()
    for obj in imported:
        if obj.type == "MESH":
            mw = obj.matrix_world.copy()
            obj.parent = None
            obj.matrix_world = mw
    bpy.context.view_layer.update()
    for obj in list(imported):
        if obj.type == "EMPTY" and len(obj.children) == 0:
            bpy.data.objects.remove(obj, do_unlink=True)
            imported.remove(obj)
    for obj in imported:
        if obj.type == "MESH":
            obj.data.transform(obj.matrix_world)
            obj.matrix_world = Matrix.Identity(4)
            obj.data.update()
            if lock_transforms:
                obj.lock_location = (True, True, True)
                obj.lock_rotation = (True, True, True)
                obj.lock_scale = (True, True, True)
    return imported


class MeshBuilder:
    """Metric bmesh builder with world-scale box UVs, oriented boxes, and arbitrary polygon extrusions."""

    def __init__(self, name: str, collection, materials: dict[str, Any]):
        self.name = name
        self.collection = collection
        self.materials = materials
        self.mat_list: list[str] = []
        self.mat_idx: dict[str, int] = {}
        self.bm = bmesh.new()
        self.uv_layer = self.bm.loops.layers.uv.new("UVMap")

    def _slot(self, mat_name: str) -> int:
        if mat_name not in self.mat_idx:
            self.mat_idx[mat_name] = len(self.mat_list)
            self.mat_list.append(mat_name)
        return self.mat_idx[mat_name]

    def add_tri(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        mat_name: str,
        *,
        uv_tile: float = UV_TILE_METRES,
    ) -> None:
        try:
            verts = [self.bm.verts.new(p) for p in (p0, p1, p2)]
            face = self.bm.faces.new(verts)
        except ValueError:
            return
        face.material_index = self._slot(mat_name)
        for loop in face.loops:
            co = loop.vert.co
            loop[self.uv_layer].uv = (co.x / uv_tile, co.y / uv_tile)

    def add_quad(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        p3: tuple[float, float, float],
        mat_name: str,
        *,
        uv_tile: float = UV_TILE_METRES,
    ) -> None:
        try:
            verts = [self.bm.verts.new(p) for p in (p0, p1, p2, p3)]
            face = self.bm.faces.new(verts)
        except ValueError:
            return
        face.material_index = self._slot(mat_name)
        v0 = Vector(p0)
        e_u = Vector(p1) - v0
        u_len = e_u.length
        if u_len < 1e-6:
            return
        u_axis = e_u / u_len
        e_v = Vector(p3) - v0
        v_axis = e_v - u_axis * e_v.dot(u_axis)
        v_len = v_axis.length
        if v_len < 1e-6:
            return
        v_axis = v_axis / v_len
        for loop in face.loops:
            rel = loop.vert.co - v0
            loop[self.uv_layer].uv = (rel.dot(u_axis) / uv_tile, rel.dot(v_axis) / uv_tile)

    def add_box(
        self,
        x0: float,
        y0: float,
        z0: float,
        x1: float,
        y1: float,
        z1: float,
        wall_mat: str,
        *,
        top_mat: str | None = None,
        bottom_mat: str | None = None,
        skip_faces: set[str] | None = None,
    ) -> None:
        if x1 <= x0 + 1e-4 or y1 <= y0 + 1e-4 or z1 <= z0 + 1e-4:
            return
        skip = skip_faces or set()
        tmat = top_mat or wall_mat
        bmat = bottom_mat or wall_mat
        if "bottom" not in skip:
            self.add_quad((x0, y1, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0), bmat)
        if "top" not in skip:
            self.add_quad((x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1), tmat)
        if "south" not in skip:
            self.add_quad((x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1), wall_mat)
        if "north" not in skip:
            self.add_quad((x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1), wall_mat)
        if "west" not in skip:
            self.add_quad((x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1), wall_mat)
        if "east" not in skip:
            self.add_quad((x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1), wall_mat)

    def add_oriented_box(
        self,
        cx: float,
        cy: float,
        z0: float,
        z1: float,
        len_u: float,
        len_v: float,
        ux: float,
        uy: float,
        wall_mat: str,
        *,
        top_mat: str | None = None,
    ) -> None:
        """Emit an oriented rectangular prism along unit tangent (ux, uy) and perpendicular (-uy, ux)."""
        if z1 <= z0 + 1e-4 or len_u < 1e-3 or len_v < 1e-3:
            return
        vx, vy = -uy, ux
        hu, hv = len_u * 0.5, len_v * 0.5
        c0 = (cx - ux * hu - vx * hv, cy - uy * hu - vy * hv)
        c1 = (cx + ux * hu - vx * hv, cy + uy * hu - vy * hv)
        c2 = (cx + ux * hu + vx * hv, cy + uy * hu + vy * hv)
        c3 = (cx - ux * hu + vx * hv, cy - uy * hu + vy * hv)
        tmat = top_mat or wall_mat
        self.add_quad((c0[0], c0[1], z1), (c1[0], c1[1], z1), (c2[0], c2[1], z1), (c3[0], c3[1], z1), tmat)
        self.add_quad((c3[0], c3[1], z0), (c2[0], c2[1], z0), (c1[0], c1[1], z0), (c0[0], c0[1], z0), wall_mat)
        for a, b in ((c0, c1), (c1, c2), (c2, c3), (c3, c0)):
            self.add_quad((a[0], a[1], z0), (b[0], b[1], z0), (b[0], b[1], z1), (a[0], a[1], z1), wall_mat)

    def add_polygon_prism(
        self,
        ring_ccw: list[tuple[float, float]],
        z0: float,
        z1: float,
        wall_mat: str,
        roof_mat: str,
        *,
        add_bottom: bool = False,
    ) -> None:
        if len(ring_ccw) < 3 or z1 <= z0 + 0.05:
            return
        n = len(ring_ccw)
        for i in range(n):
            ax, ay = ring_ccw[i]
            bx, by = ring_ccw[(i + 1) % n]
            if math.hypot(bx - ax, by - ay) < 0.05:
                continue
            self.add_quad((ax, ay, z0), (bx, by, z0), (bx, by, z1), (ax, ay, z1), wall_mat)
        for ia, ib, ic in _ear_clip_ccw(ring_ccw):
            a, b, c = ring_ccw[ia], ring_ccw[ib], ring_ccw[ic]
            self.add_tri((a[0], a[1], z1), (b[0], b[1], z1), (c[0], c[1], z1), roof_mat)
            if add_bottom:
                self.add_tri((a[0], a[1], z0), (c[0], c[1], z0), (b[0], b[1], z0), wall_mat)

    def add_wall_panel(
        self,
        ax: float,
        ay: float,
        bx: float,
        by: float,
        z0: float,
        z1: float,
        normal_xy: tuple[float, float],
        mat_name: str,
        openings: list[tuple[float, float, float, float]] | None = None,
    ) -> None:
        length = math.hypot(bx - ax, by - ay)
        if length < 1e-4 or z1 <= z0:
            return
        ux, uy = (bx - ax) / length, (by - ay) / length
        nx, ny = normal_xy
        cross_dot = uy * nx + (-ux) * ny

        def emit(s_a: float, s_b: float, rz0: float, rz1: float) -> None:
            if s_b - s_a < 0.01 or rz1 - rz0 < 0.01:
                return
            px0, py0 = ax + ux * s_a, ay + uy * s_a
            px1, py1 = ax + ux * s_b, ay + uy * s_b
            if cross_dot >= 0.0:
                self.add_quad((px0, py0, rz0), (px1, py1, rz0), (px1, py1, rz1), (px0, py0, rz1), mat_name)
            else:
                self.add_quad((px1, py1, rz0), (px0, py0, rz0), (px0, py0, rz1), (px1, py1, rz1), mat_name)

        if not openings:
            emit(0.0, length, z0, z1)
            return

        cursor = 0.0
        for s0, s1, oz0, oz1 in sorted(openings, key=lambda o: o[0]):
            s0 = max(cursor, min(length, s0))
            s1 = max(s0, min(length, s1))
            if s0 > cursor:
                emit(cursor, s0, z0, z1)
            if oz0 > z0:
                emit(s0, s1, z0, oz0)
            if oz1 < z1:
                emit(s0, s1, oz1, z1)
            cursor = s1
        if cursor < length:
            emit(cursor, length, z0, z1)

    def add_wrought_iron_fence_run(
        self,
        ax: float,
        ay: float,
        bx: float,
        by: float,
        *,
        knee_h: float = 0.42,
        fence_h: float = 1.85,
        picket_spacing: float = 0.28,
    ) -> None:
        """Emit authentic NYC black wrought-iron picket fence on a concrete knee-wall base (zero solid black slabs)."""
        length = math.hypot(bx - ax, by - ay)
        if length < 0.4:
            return
        ux, uy = (bx - ax) / length, (by - ay) / length
        mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
        # Concrete knee-wall base + beveled stone cap
        self.add_oriented_box(mx, my, 0.0, knee_h, length, 0.26, ux, uy, "WallSurface_Concrete_Plain")
        self.add_oriented_box(mx, my, knee_h, knee_h + 0.06, length + 0.06, 0.30, ux, uy, "WallSurface_Concrete_Plain")
        # Top, middle & bottom horizontal wrought-iron rails
        z_bot = knee_h + 0.14
        z_top = fence_h - 0.10
        self.add_oriented_box(mx, my, z_bot, z_bot + 0.05, length, 0.05, ux, uy, "Fence_Metal")
        self.add_oriented_box(mx, my, z_top, z_top + 0.05, length, 0.05, ux, uy, "Fence_Metal")
        # Structural square posts every 2.8 m
        n_posts = max(2, int(round(length / 2.8)) + 1)
        for i in range(n_posts):
            t = i / (n_posts - 1)
            px, py = ax + (bx - ax) * t, ay + (by - ay) * t
            self.add_oriented_box(px, py, knee_h + 0.06, fence_h + 0.06, 0.09, 0.09, ux, uy, "Fence_Metal")
        # Individual vertical iron pickets with real daylight gaps!
        n_pickets = max(2, int(length / max(0.22, picket_spacing)))
        for i in range(1, n_pickets):
            t = i / n_pickets
            px, py = ax + (bx - ax) * t, ay + (by - ay) * t
            self.add_oriented_box(px, py, z_bot, fence_h, 0.032, 0.032, ux, uy, "Fence_Metal")

    def add_pitched_gable_roof(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        z_eave: float,
        ridge_h: float,
        roof_mat: str,
        gable_mat: str,
        *,
        overhang: float = 0.42,
        ridge_along_x: bool = True,
    ) -> None:
        """Emit an overhanging pitched gable roof with solid gable end triangles."""
        z_peak = z_eave + max(0.8, ridge_h)
        ox0, oy0, ox1, oy1 = x0 - overhang, y0 - overhang, x1 + overhang, y1 + overhang
        if ridge_along_x:
            ym = 0.5 * (y0 + y1)
            # South & North sloped shingle planes
            self.add_quad((ox0, oy0, z_eave), (ox1, oy0, z_eave), (ox1, ym, z_peak), (ox0, ym, z_peak), roof_mat)
            self.add_quad((ox1, oy1, z_eave), (ox0, oy1, z_eave), (ox0, ym, z_peak), (ox1, ym, z_peak), roof_mat)
            # Soffit trim under eaves
            self.add_box(ox0, oy0, z_eave - 0.12, ox1, y0, z_eave, "WallSurface_Concrete_Plain")
            self.add_box(ox0, y1, z_eave - 0.12, ox1, oy1, z_eave, "WallSurface_Concrete_Plain")
            # West & East triangular gable walls
            self.add_tri((x0, y1, z_eave), (x0, y0, z_eave), (x0, ym, z_peak), gable_mat)
            self.add_tri((x1, y0, z_eave), (x1, y1, z_eave), (x1, ym, z_peak), gable_mat)
        else:
            xm = 0.5 * (x0 + x1)
            self.add_quad((ox0, oy1, z_eave), (ox0, oy0, z_eave), (xm, oy0, z_peak), (xm, oy1, z_peak), roof_mat)
            self.add_quad((ox1, oy0, z_eave), (ox1, oy1, z_eave), (xm, oy1, z_peak), (xm, oy0, z_peak), roof_mat)
            self.add_box(ox0, oy0, z_eave - 0.12, x0, oy1, z_eave, "WallSurface_Concrete_Plain")
            self.add_box(x1, oy0, z_eave - 0.12, ox1, oy1, z_eave, "WallSurface_Concrete_Plain")
            self.add_tri((x0, y0, z_eave), (x1, y0, z_eave), (xm, y0, z_peak), gable_mat)
            self.add_tri((x1, y1, z_eave), (x0, y1, z_eave), (xm, y1, z_peak), gable_mat)

    def add_hip_roof(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        z_eave: float,
        ridge_h: float,
        roof_mat: str,
        *,
        overhang: float = 0.42,
    ) -> None:
        """Emit an overhanging 4-sided pitched hip roof."""
        ox0, oy0, ox1, oy1 = x0 - overhang, y0 - overhang, x1 + overhang, y1 + overhang
        w, d = ox1 - ox0, oy1 - oy0
        z_peak = z_eave + max(0.9, ridge_h)
        if w >= d:
            inset = min(w * 0.32, d * 0.45)
            rx0, rx1, ym = ox0 + inset, ox1 - inset, 0.5 * (oy0 + oy1)
            self.add_quad((ox0, oy0, z_eave), (ox1, oy0, z_eave), (rx1, ym, z_peak), (rx0, ym, z_peak), roof_mat)
            self.add_quad((ox1, oy1, z_eave), (ox0, oy1, z_eave), (rx0, ym, z_peak), (rx1, ym, z_peak), roof_mat)
            self.add_tri((ox0, oy1, z_eave), (ox0, oy0, z_eave), (rx0, ym, z_peak), roof_mat)
            self.add_tri((ox1, oy0, z_eave), (ox1, oy1, z_eave), (rx1, ym, z_peak), roof_mat)
        else:
            inset = min(d * 0.32, w * 0.45)
            ry0, ry1, xm = oy0 + inset, oy1 - inset, 0.5 * (ox0 + ox1)
            self.add_quad((ox0, oy1, z_eave), (ox0, oy0, z_eave), (xm, ry0, z_peak), (xm, ry1, z_peak), roof_mat)
            self.add_quad((ox1, oy0, z_eave), (ox1, oy1, z_eave), (xm, ry1, z_peak), (xm, ry0, z_peak), roof_mat)
            self.add_tri((ox0, oy0, z_eave), (ox1, oy0, z_eave), (xm, ry0, z_peak), roof_mat)
            self.add_tri((ox1, oy1, z_eave), (ox0, oy1, z_eave), (xm, ry1, z_peak), roof_mat)

    def add_vertical_window(
        self,
        cx: float,
        face_y: float,
        z_sill: float,
        win_w: float,
        win_h: float,
        out_dir_y: float,
        *,
        sill_mat: str = "WallSurface_Concrete_Plain",
    ) -> None:
        """Emit an authentic tall NYC vertical double-hung window with recessed glass, stone sill/lintel & sash bar."""
        hw_w = win_w * 0.5
        y_a = face_y
        y_b = face_y + out_dir_y * 0.14
        y_lo, y_hi = min(y_a, y_b), max(y_a, y_b)
        # Recessed glass pane & dark metal frame
        self.add_box(cx - hw_w, y_lo, z_sill, cx + hw_w, y_hi, z_sill + win_h, "WallSurface_Glass")
        # Perimeter frame & center double-hung meeting rail
        y_fr_lo = min(face_y, face_y + out_dir_y * 0.18)
        y_fr_hi = max(face_y, face_y + out_dir_y * 0.18)
        self.add_box(cx - hw_w - 0.05, y_fr_lo, z_sill, cx - hw_w + 0.03, y_fr_hi, z_sill + win_h, "Fence_Metal")
        self.add_box(cx + hw_w - 0.03, y_fr_lo, z_sill, cx + hw_w + 0.05, y_fr_hi, z_sill + win_h, "Fence_Metal")
        self.add_box(cx - hw_w, y_fr_lo, z_sill + win_h * 0.48, cx + hw_w, y_fr_hi, z_sill + win_h * 0.53, "Fence_Metal")
        # Projecting carved stone sill & heavy lintel hood
        y_st_lo = min(face_y, face_y + out_dir_y * 0.24)
        y_st_hi = max(face_y, face_y + out_dir_y * 0.24)
        self.add_box(cx - hw_w - 0.12, y_st_lo, z_sill - 0.14, cx + hw_w + 0.12, y_st_hi, z_sill, sill_mat)
        self.add_box(cx - hw_w - 0.14, y_st_lo, z_sill + win_h, cx + hw_w + 0.14, y_st_hi, z_sill + win_h + 0.22, sill_mat)

    def finish(self):
        bmesh.ops.remove_doubles(self.bm, verts=self.bm.verts, dist=1e-4)
        mesh = bpy.data.meshes.new(self.name)
        self.bm.to_mesh(mesh)
        self.bm.free()
        for mname in self.mat_list:
            mesh.materials.append(self.materials[mname])
        mesh.update()
        obj = bpy.data.objects.new(self.name, mesh)
        self.collection.objects.link(obj)
        return obj


def _add_detailed_gis_building(
    mb: MeshBuilder,
    bldg: dict[str, Any],
    *,
    z_base: float,
    wall_mat: str,
    accent_mat: str,
    archetype: str,
    is_bx_rpt: bool,
) -> None:
    """Extrude a real NYC GIS polygon with non-boxy 3D pilasters, recessed glazing, cantilevers & rooftops."""
    ring = bldg["ring"]
    h = float(bldg["height_m"])
    z_top = min(106.0, z_base + h)
    actual_h = z_top - z_base
    if actual_h < 2.8 or len(ring) < 3:
        return

    roof_mat = "RoofSurface_Shingle" if archetype == "canarsie_detached" else "RoofSurface_Tar"
    # Main windowless masonry mass
    mb.add_polygon_prism(ring, z_base, z_top, wall_mat, roof_mat)

    n = len(ring)
    # 1. Corner masonry pilasters & rooftop parapet coping on every significant edge
    for i in range(n):
        ax, ay = ring[i]
        bx, by = ring[(i + 1) % n]
        elen = math.hypot(bx - ax, by - ay)
        if elen < 0.8:
            continue
        ux, uy = (bx - ax) / elen, (by - ay) / elen
        nx, ny = uy, -ux  # outward normal for CCW ring
        mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)

        # Chamfered parapet wall & concrete coping at roof
        par_h = 0.90 if actual_h >= 18.0 else 0.55
        mb.add_oriented_box(mx - nx * 0.16, my - ny * 0.16, z_top, z_top + par_h, elen, 0.34, ux, uy, wall_mat, top_mat=accent_mat)
        mb.add_oriented_box(mx - nx * 0.16, my - ny * 0.16, z_top + par_h, z_top + par_h + 0.10, elen + 0.08, 0.42, ux, uy, accent_mat)

        # Corner projecting pilaster ribs (gives deep vertical shadow relief!)
        if elen >= 2.2:
            mb.add_oriented_box(ax + nx * 0.10, ay + ny * 0.10, z_base, z_top + par_h, 0.55, 0.24, ux, uy, wall_mat)

        # Mid-height stepped cantilever / mechanical belt course on tall towers (signature River Park Towers step!)
        if actual_h >= 40.0 and elen >= 3.2:
            z_cant = z_base + actual_h * 0.54
            mb.add_oriented_box(mx + nx * 0.24, my + ny * 0.24, z_cant - 0.55, z_cant + 0.55, elen + 0.22, 0.52, ux, uy, accent_mat)
            # Lower podium transition ledge
            if z_base < 1.0:
                mb.add_oriented_box(mx + nx * 0.20, my + ny * 0.20, 7.3, 7.85, elen + 0.16, 0.42, ux, uy, accent_mat)

        # 2. Real 3D recessed glazing bands & dark steel mullions (ZERO painted windows on wall texture!)
        if elen >= 3.0 and actual_h >= 4.2:
            # Choose crisp vertical floor rhythm while keeping triangle counts lean for 17-slot builds
            if actual_h >= 65.0:
                floor_step = 4.6
                win_h = 2.0
            elif actual_h >= 24.0:
                floor_step = 3.8
                win_h = 1.75
            else:
                floor_step = 3.3
                win_h = 1.55

            z_cur = z_base + (2.6 if z_base < 1.0 else 2.2)
            # Recessed dark glazing strip + protruding concrete spandrel/sill ledges + vertical mullions
            band_w = max(1.4, elen - 1.2)
            # Corner-wrapping darker glass accent on bx_rpt high-rise shafts
            wrap_off = 0.08 if (is_bx_rpt and actual_h >= 40.0) else 0.10
            while z_cur + win_h + 0.8 < z_top:
                # Recessed glass band framed inside projecting sills/lintels
                mb.add_oriented_box(mx + nx * wrap_off, my + ny * wrap_off, z_cur, z_cur + win_h, band_w, 0.16, ux, uy, "WallSurface_Glass")
                # Protruding precast sill below & lintel hood above creating true 0.30 m shadow recess
                mb.add_oriented_box(mx + nx * 0.18, my + ny * 0.18, z_cur - 0.18, z_cur, band_w + 0.18, 0.34, ux, uy, accent_mat)
                mb.add_oriented_box(mx + nx * 0.18, my + ny * 0.18, z_cur + win_h, z_cur + win_h + 0.16, band_w + 0.18, 0.34, ux, uy, accent_mat)
                z_cur += floor_step

            # Continuous vertical dark steel mullions & intermediate brick piers spanning the glazed bays
            n_mull = max(2, min(6, int(band_w / 2.6)))
            for mi in range(n_mull + 1):
                s_off = -band_w * 0.5 + (band_w * mi / n_mull)
                px = mx + ux * s_off + nx * 0.17
                py = my + uy * s_off + ny * 0.17
                is_major = (mi == 0 or mi == n_mull or (n_mull >= 4 and mi == n_mull // 2))
                m_w = 0.36 if is_major else 0.11
                m_mat = wall_mat if is_major else "Fence_Metal"
                mb.add_oriented_box(px, py, z_base + 1.8, z_top - 0.4, m_w, 0.24, ux, uy, m_mat)

    # 3. Rooftop mechanical elevator bulkhead, HVAC units & safety rail (strictly under Z = 114 m)
    if actual_h >= 11.0 and bldg["area_m2"] >= 140.0:
        ax, ay = _interior_anchor_2d(ring)
        span_est = math.sqrt(bldg["area_m2"])
        bh_w = min(9.0, max(3.6, span_est * 0.30))
        bh_d = min(7.5, max(3.2, span_est * 0.26))
        bh_h = min(5.4, max(3.0, 113.0 - z_top))
        if bh_h >= 2.2:
            mb.add_box(ax - bh_w * 0.5, ay - bh_d * 0.5, z_top, ax + bh_w * 0.5, ay + bh_d * 0.5, z_top + bh_h, wall_mat, top_mat="RoofSurface_Tar")
            # Upper machine room tier on tall shafts
            if actual_h >= 40.0 and z_top + bh_h + 2.4 <= 113.5:
                mb.add_box(ax - bh_w * 0.32, ay - bh_d * 0.32, z_top + bh_h, ax + bh_w * 0.32, ay + bh_d * 0.32, z_top + bh_h + 2.2, wall_mat, top_mat="RoofSurface_Tar")
            # HVAC louver chiller beside bulkhead
            hx = ax + bh_w * 0.5 + 1.2
            if _point_in_poly_2d(hx, ay, ring):
                mb.add_box(hx - 0.9, ay - 1.3, z_top, hx + 0.9, ay + 1.3, z_top + 1.65, "WallSurface_Concrete_Plain", top_mat="Fence_Metal")


def _build_local_surround_collar(
    col_surround,
    frame: dict[str, Any],
    surround_ctx: list[dict[str, Any]],
    materials: dict[str, Any],
) -> None:
    """Auto-generate a watertight surrounding street/curb/outer-block ground collar at Z=0.0 (ZERO floating buildings)."""
    hw = frame["width_m"] * 0.5
    hd = frame["depth_m"] * 0.5
    road_w = 13.0
    # Extend outer ground cleanly underneath EVERY surrounding GIS context building (out to ±168 m!)
    outer_reach = 168.0
    mb = MeshBuilder(f"SURROUND_{frame['slot_id']}_collar", col_surround, materials)

    # Outer asphalt ring at Z = -0.15 m (so slot parcel sits flush with 15 cm raised NYC curb!)
    ax0, ax1 = -(hw + road_w), (hw + road_w)
    ay0, ay1 = -(hd + road_w), (hd + road_w)
    z_road = -0.15
    mb.add_box(ax0, ay0, -0.45, ax1, -hd, z_road, "Ground_Asphalt", top_mat="Ground_Asphalt")
    mb.add_box(ax0, hd, -0.45, ax1, ay1, z_road, "Ground_Asphalt", top_mat="Ground_Asphalt")
    mb.add_box(ax0, -hd, -0.45, -hw, hd, z_road, "Ground_Asphalt", top_mat="Ground_Asphalt")
    mb.add_box(hw, -hd, -0.45, ax1, hd, z_road, "Ground_Asphalt", top_mat="Ground_Asphalt")

    # Outer raised urban block ground plane (Z = 0.0) extending continuously out to ±168 m under all context blocks!
    ox0, ox1 = -outer_reach, outer_reach
    oy0, oy1 = -outer_reach, outer_reach
    outer_top = "Ground_Grass" if frame.get("archetype") == "canarsie_detached" else "Ground_Concrete"
    # Crisp 6 m concrete sidewalk rim directly facing the street, then continuous outer block ground out to ±168 m
    sw_rim = 6.0
    sx0, sx1 = ax0 - sw_rim, ax1 + sw_rim
    sy0, sy1 = ay0 - sw_rim, ay1 + sw_rim
    mb.add_box(sx0, sy0, -0.45, sx1, ay0, 0.0, "Ground_Concrete", top_mat="Ground_Concrete")
    mb.add_box(sx0, ay1, -0.45, sx1, sy1, 0.0, "Ground_Concrete", top_mat="Ground_Concrete")
    mb.add_box(sx0, ay0, -0.45, ax0, ay1, 0.0, "Ground_Concrete", top_mat="Ground_Concrete")
    mb.add_box(ax1, ay0, -0.45, sx1, ay1, 0.0, "Ground_Concrete", top_mat="Ground_Concrete")

    # Outer block ground behind the sidewalks so zero neighbor buildings ever float over empty sky
    mb.add_box(ox0, oy0, -0.45, ox1, sy0, 0.0, outer_top, top_mat=outer_top)
    mb.add_box(ox0, sy1, -0.45, ox1, oy1, 0.0, outer_top, top_mat=outer_top)
    mb.add_box(ox0, sy0, -0.45, sx0, sy1, 0.0, outer_top, top_mat=outer_top)
    mb.add_box(sx1, sy0, -0.45, ox1, sy1, 0.0, outer_top, top_mat=outer_top)

    # Surrounding GIS neighbor context massing seated strictly inside the outer block ground plane
    for idx, nb in enumerate(surround_ctx):
        xs = [p[0] for p in nb["ring"]]
        ys = [p[1] for p in nb["ring"]]
        if min(xs) < ox0 + 4.0 or max(xs) > ox1 - 4.0 or min(ys) < oy0 + 4.0 or max(ys) > oy1 - 4.0:
            continue
        nmat = ("WallSurface_Brick_Plain", "WallSurface_BrownBrick_Plain", "WallSurface_TanBrick_Plain", "WallSurface_Concrete_Plain")[idx % 4]
        mb.add_polygon_prism(nb["ring"], 0.0, nb["height_m"], nmat, "RoofSurface_Tar")

    obj = mb.finish()
    obj.lock_location = (True, True, True)
    obj.lock_rotation = (True, True, True)
    obj.lock_scale = (True, True, True)


def _create_portal_quad(name: str, corners: list[tuple[float, float, float]], room_from: int, room_to: int, exterior: bool, collection):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(corners, [], [(0, 1, 2, 3)])
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    obj["room_from"] = int(room_from)
    obj["room_to"] = int(room_to)
    obj["exterior"] = bool(exterior)
    obj.display_type = "WIRE"
    obj.hide_render = True
    collection.objects.link(obj)
    return obj


def _create_prop_socket(name: str, socket_type: str, room_name: str, xyz: tuple[float, float, float], heading_deg: float, collection):
    emp = bpy.data.objects.new(name, None)
    emp.empty_display_type = "ARROWS"
    emp.empty_display_size = 0.85
    emp.location = xyz
    emp.rotation_euler = Euler((0.0, 0.0, math.radians(heading_deg)), "XYZ")
    emp["socket"] = str(socket_type)
    emp["room"] = str(room_name)
    emp["heading_deg"] = float(heading_deg)
    collection.objects.link(emp)
    return emp


def _add_camera(name: str, location: tuple[float, float, float], target: tuple[float, float, float], lens_mm: float, collection):
    cam_data = bpy.data.cameras.new(name)
    cam_data.lens = lens_mm
    cam_data.clip_start = 0.1
    cam_data.clip_end = 1000.0
    cam_obj = bpy.data.objects.new(name, cam_data)
    cam_obj.location = Vector(location)
    direction = Vector(target) - Vector(location)
    cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    collection.objects.link(cam_obj)
    return cam_obj


def _setup_lighting(qa_col, light_specs: list[tuple[str, tuple[float, float, float], float]] | None = None) -> None:
    scene = bpy.context.scene
    world = bpy.data.worlds.get("SlotQAWorld") or bpy.data.worlds.new("SlotQAWorld")
    scene.world = world
    nt = world.node_tree
    if nt is None:
        world.use_nodes = True
        nt = world.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Color"].default_value = (0.50, 0.67, 0.88, 1.0)
    bg.inputs["Strength"].default_value = 0.90
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])

    sun_data = bpy.data.lights.new("QA_Sun", type="SUN")
    sun_data.energy = 3.6
    sun_data.angle = math.radians(1.2)
    sun_obj = bpy.data.objects.new("QA_Sun", sun_data)
    sun_obj.rotation_euler = Euler((math.radians(46), math.radians(14), math.radians(36)), "XYZ")
    qa_col.objects.link(sun_obj)

    specs = light_specs or [
        ("QA_Light_Lobby_A", (-3.5, -27.0, 3.25), 340.0),
        ("QA_Light_Lobby_B", (3.5, -27.0, 3.25), 340.0),
        ("QA_Light_Hall", (-4.5, -16.0, 3.15), 360.0),
        ("QA_Light_Unit", (6.5, -16.0, 2.95), 360.0),
    ]
    for lname, loc, energy in specs:
        ld = bpy.data.lights.new(lname, type="POINT")
        ld.energy = energy
        ld.shadow_soft_size = 0.55
        lo = bpy.data.objects.new(lname, ld)
        lo.location = loc
        qa_col.objects.link(lo)


# --------------------------------------------------------------------------- Archetype 1: Brownstone Walkup
def _assemble_brownstone_walkup(
    *,
    slot_id: str,
    frame: dict[str, Any],
    materials: dict[str, Any],
    col_r0,
    col_r1,
    col_r2,
    col_r3,
    col_portals,
) -> tuple[list[tuple[str, str, str, tuple[float, float, float], float]], list[tuple[str, tuple[float, float, float], tuple[float, float, float], float]], list[tuple[str, tuple[float, float, float], float]]]:
    """Authentic Harlem/Bronx/Brooklyn wall-to-wall brownstone street-wall block & walk-in townhouse."""
    hw = frame["width_m"] * 0.5
    hd = frame["depth_m"] * 0.5
    seed = sum(ord(c) * (i + 1) for i, c in enumerate(slot_id))
    r1_name, r2_name, r3_name = ARCHETYPE_ROOM_NAMES["brownstone_walkup"]

    r0 = MeshBuilder(f"{slot_id}_room_00_limbo", col_r0, materials)

    # Full watertight parcel ground at Z = 0.0:
    # - South & North street-wall sidewalks (4.4 m deep along front curbs) + front stoop areaways
    # - Private grassy rear courtyards / gardens between South and North townhouse rows (ZERO giant concrete plaza!)
    south_front_y = -(hd - 8.2)   # Street-wall front face (~ -39.8 m)
    south_back_y = south_front_y + 16.5
    north_front_y = (hd - 8.2)    # North row facing CURB_ENTRY_1
    north_back_y = north_front_y - 16.5

    # Watertight concrete base under sidewalks, front areaways, and townhouse footprints
    r0.add_box(-hw, -hd, -0.35, hw, south_back_y, 0.0, "Ground_Concrete", top_mat="Ground_Concrete")
    r0.add_box(-hw, north_back_y, -0.35, hw, hd, 0.0, "Ground_Concrete", top_mat="Ground_Concrete")
    # Lush private rear backyard gardens & mid-block alley between the two rows
    r0.add_box(-hw, south_back_y, -0.35, hw, north_back_y, 0.0, "Ground_Grass", top_mat="Ground_Grass")
    # Narrow east/west side sidewalks along cross-streets
    r0.add_box(-hw, south_back_y, -0.35, -(hw - 3.6), north_back_y, 0.02, "Ground_Concrete", top_mat="Ground_Concrete")
    r0.add_box(hw - 3.6, south_back_y, -0.35, hw, north_back_y, 0.02, "Ground_Concrete", top_mat="Ground_Concrete")
    # Mid-block concrete service path running east-west behind backyards
    r0.add_box(-(hw - 3.6), -1.4, 0.0, hw - 3.6, 1.4, 0.03, "Ground_Concrete", top_mat="Ground_Concrete")

    # Townhouse material palette (100% windowless PBR materials!)
    row_mats = (
        "WallSurface_BrownBrick_Plain",
        "WallSurface_Brick_Plain",
        "WallSurface_TanBrick_Plain",
        "WallSurface_Concrete_Plain",
    )

    def _add_brownstone_stoop(sx_c: float, face_y: float, out_y: float, z_top_landing: float = 1.44, stoop_w: float = 2.0) -> None:
        """Emit an authentic 8-step NYC brownstone stoop with stone cheek walls, iron handrails & under-stoop entry."""
        n_steps = 8
        step_d = 0.34
        landing_d = 1.15
        hw_s = stoop_w * 0.5
        # Top landing deck flush at z_top_landing
        y_l0 = face_y
        y_l1 = face_y + out_y * landing_d
        r0.add_box(sx_c - hw_s, min(y_l0, y_l1), 0.0, sx_c + hw_s, max(y_l0, y_l1), z_top_landing, "WallSurface_BrownBrick_Plain", top_mat="WallSurface_Concrete_Plain")
        # 8 stepped treads descending toward sidewalk
        for st in range(n_steps):
            frac_h = z_top_landing * (n_steps - st) / (n_steps + 1)
            ya = face_y + out_y * (landing_d + st * step_d)
            yb = face_y + out_y * (landing_d + (st + 1) * step_d)
            r0.add_box(sx_c - hw_s, min(ya, yb), 0.0, sx_c + hw_s, max(ya, yb), frac_h, "WallSurface_Concrete_Plain")
        # Stepped stone cheek walls & black wrought-iron handrails on both sides
        total_run = landing_d + n_steps * step_d
        for side in (-1.0, 1.0):
            cx_w = sx_c + side * (hw_s + 0.14)
            # Upper landing cheek + sloping lower cheek
            r0.add_box(cx_w - 0.14, min(y_l0, y_l1), 0.0, cx_w + 0.14, max(y_l0, y_l1), z_top_landing + 0.45, "WallSurface_BrownBrick_Plain", top_mat="WallSurface_Concrete_Plain")
            for seg in range(4):
                t0, t1 = seg / 4.0, (seg + 1) / 4.0
                sy0 = face_y + out_y * (landing_d + t0 * (n_steps * step_d))
                sy1 = face_y + out_y * (landing_d + t1 * (n_steps * step_d))
                sh = z_top_landing * (1.0 - t0 * 0.78) + 0.35
                r0.add_box(cx_w - 0.13, min(sy0, sy1), 0.0, cx_w + 0.13, max(sy0, sy1), sh, "WallSurface_BrownBrick_Plain", top_mat="WallSurface_Concrete_Plain")
            # Bottom & top wrought-iron newel posts + handrail bar
            y_bot = face_y + out_y * total_run
            r0.add_box(cx_w - 0.05, y_bot - 0.05, 0.0, cx_w + 0.05, y_bot + 0.05, 1.15, "Fence_Metal")
            r0.add_box(cx_w - 0.05, y_l1 - 0.05, z_top_landing, cx_w + 0.05, y_l1 + 0.05, z_top_landing + 0.96, "Fence_Metal")
            r0.add_box(cx_w - 0.035, min(y_bot, y_l1), z_top_landing + 0.38, cx_w + 0.035, max(y_bot, y_l1), z_top_landing + 0.44, "Fence_Metal")

    def _add_bracketed_cornice(lx0: float, lx1: float, face_y: float, out_y: float, z_roof: float, mat_c: str) -> None:
        """Emit a heavy projecting NYC brownstone cornice with decorative brackets underneath."""
        y0_c = min(face_y, face_y + out_y * 0.72)
        y1_c = max(face_y, face_y + out_y * 0.72)
        y0_m = min(face_y, face_y + out_y * 0.48)
        y1_m = max(face_y, face_y + out_y * 0.48)
        # Main crown molding slab + frieze band
        r0.add_box(lx0 - 0.06, y0_m, z_roof - 0.55, lx1 + 0.06, y1_m, z_roof - 0.18, mat_c)
        r0.add_box(lx0 - 0.12, y0_c, z_roof - 0.18, lx1 + 0.12, y1_c, z_roof + 0.22, mat_c)
        # Carved brackets every 1.1 m along the soffit
        n_br = max(3, int((lx1 - lx0) / 1.15))
        for bi in range(n_br + 1):
            bx = lx0 + 0.22 + (lx1 - lx0 - 0.44) * (bi / max(1, n_br))
            r0.add_box(bx - 0.09, y0_c, z_roof - 0.62, bx + 0.09, y1_c, z_roof - 0.16, mat_c)

    def _add_fire_escape(fx_c: float, face_y: float, out_y: float, floors: int, floor_h: float, z_base_fe: float = 4.6) -> None:
        """Emit a classic NYC black wrought-iron fire escape with balconies, railings & diagonal ladders."""
        fe_w = 2.6
        fe_d = 0.95
        y_lo = min(face_y, face_y + out_y * fe_d)
        y_hi = max(face_y, face_y + out_y * fe_d)
        y_rail = face_y + out_y * (fe_d - 0.04)
        for fl in range(floors - 1):
            zb = z_base_fe + fl * floor_h
            # Balcony platform & front railing
            r0.add_box(fx_c - fe_w * 0.5, y_lo, zb, fx_c + fe_w * 0.5, y_hi, zb + 0.07, "Fence_Metal")
            r0.add_box(fx_c - fe_w * 0.5, y_rail - 0.03, zb + 0.92, fx_c + fe_w * 0.5, y_rail + 0.03, zb + 0.98, "Fence_Metal")
            for pk in range(7):
                px = fx_c - fe_w * 0.5 + fe_w * (pk / 6.0)
                r0.add_box(px - 0.025, y_rail - 0.025, zb + 0.07, px + 0.025, y_rail + 0.025, zb + 0.94, "Fence_Metal")
            # Angled steel ladder connecting floors
            if fl < floors - 2:
                lx0 = fx_c - 0.55 if (fl % 2 == 0) else fx_c + 0.55
                lx1 = fx_c + 0.55 if (fl % 2 == 0) else fx_c - 0.55
                y_lad = face_y + out_y * (fe_d * 0.55)
                for step_i in range(4):
                    t = (step_i + 0.5) / 4.0
                    sx = lx0 + (lx1 - lx0) * t
                    sz = zb + floor_h * t
                    r0.add_box(sx - 0.20, y_lad - 0.04, sz, sx + 0.20, y_lad + 0.04, sz + 0.06, "Fence_Metal")

    def _add_rowhouse_lot(
        lx0: float,
        lx1: float,
        front_y: float,
        back_y: float,
        out_y: float,
        lot_idx: int,
        *,
        is_corner_bodega: bool = False,
        is_hero_walkin: bool = False,
    ) -> None:
        w = lx1 - lx0
        xc = 0.5 * (lx0 + lx1)
        y_lo, y_hi = min(front_y, back_y), max(front_y, back_y)
        n_floors = 4 if ((lot_idx + seed) % 3 != 0 or is_corner_bodega or is_hero_walkin) else 3
        floor_h = 3.35
        z_parlor = 1.44 if not is_corner_bodega else 0.0
        z_roof = z_parlor + (n_floors - (0 if is_corner_bodega else 1)) * floor_h + (0.45 if not is_corner_bodega else 0.0)
        if is_hero_walkin:
            z_roof = 14.8
            n_floors = 4

        wall_m = row_mats[(lot_idx * 3 + seed) % len(row_mats)]
        if is_hero_walkin:
            wall_m = "WallSurface_BrownBrick_Plain"
        trim_m = "WallSurface_Concrete_Plain"
        cornice_m = "Fence_Metal" if ((lot_idx + seed) % 2 == 0) else "WallSurface_Concrete_Plain"
        has_bow = (not is_corner_bodega) and (((lot_idx + seed) % 2 == 0) or is_hero_walkin)
        has_mansard = (not is_corner_bodega) and (not is_hero_walkin) and ((lot_idx + seed) % 3 == 1)
        has_fire_esc = (not is_hero_walkin) and (n_floors >= 4) and ((lot_idx + seed) % 2 == 1)

        if is_hero_walkin:
            # Hero walk-in Harlem brownstone centered at X[-3.6, +3.6], Y[front_y .. back_y]
            # Ground-floor rusticated base (Z = 0..1.44 m) with recessed under-stoop garden-level entry
            r0.add_box(lx0, y_lo, 0.0, lx1, y_hi, 1.44, "WallSurface_Concrete_Plain", top_mat="WallSurface_Concrete_Plain")
            # Under-stoop recessed basement doorway + iron gate on right side
            r0.add_box(xc + 0.6, front_y - 0.08, 0.0, xc + 2.0, front_y + 0.08, 1.38, "Fence_Metal")
            # Parlor floor exterior front wall (Z = 1.44..5.04 m) with TRUE geometric doorway cutout at X[-2.65, -1.15], Z[1.44, 3.84]
            # AND hollow projecting bow-front bay opening for ROOM_02_front_living on X[+0.2, +3.0]!
            r0.add_wall_panel(
                lx0, front_y, lx1, front_y, 1.44, 5.04, (0.0, -1.0), wall_m,
                openings=[
                    (-2.65 - lx0, -1.15 - lx0, 1.44, 3.84),  # Front stoop parlor portal!
                    (0.2 - lx0, 3.0 - lx0, 1.44, 5.04),      # Open bay recess owned by ROOM_02!
                ],
            )
            # Side & rear parlor walls (outside interior rooms) + upper stories (Z = 5.04..z_roof)
            r0.add_wall_panel(lx1, front_y, lx1, back_y, 1.44, 5.04, (1.0, 0.0), wall_m)
            r0.add_wall_panel(lx0, back_y, lx0, front_y, 1.44, 5.04, (-1.0, 0.0), wall_m)
            r0.add_wall_panel(lx1, back_y, lx0, back_y, 1.44, 5.04, (0.0, 1.0), wall_m)
            # Upper floors 2-4 solid shell above interior ceilings (Z = 5.04..z_roof)
            r0.add_box(lx0, y_lo, 5.04, lx1, y_hi, z_roof, wall_m, top_mat="RoofSurface_Tar")
            # Projecting 3-sided polygonal bow-front bay on floors 2-4 (matching ROOM_02's parlor bay below!)
            bay_ring = _clean_ccw_ring([
                (0.2, front_y), (0.65, front_y - 1.05), (2.55, front_y - 1.05), (3.0, front_y)
            ], min_edge_m=0.1)
            r0.add_polygon_prism(bay_ring, 5.04, z_roof - 0.45, wall_m, "RoofSurface_Tar")
            # Windows on floors 2-4 (left flat side + bow bay front)
            for fl in range(2):
                wz = 5.85 + fl * 3.55
                r0.add_vertical_window(-1.90, front_y, wz, 1.15, 2.05, -1.0)
                r0.add_vertical_window(1.60, front_y - 1.05, wz, 1.35, 2.05, -1.0)
            # Ornate stone portal architrave & pediment around front parlor doorway (strictly outside portal!)
            r0.add_box(-2.85, front_y - 0.24, 1.44, -2.66, front_y, 3.92, trim_m)
            r0.add_box(-1.14, front_y - 0.24, 1.44, -0.95, front_y, 3.92, trim_m)
            r0.add_box(-2.95, front_y - 0.34, 3.86, -0.85, front_y, 4.24, trim_m)
            # Raised 8-step front brownstone stoop directly aligned to parlor doorway X = -1.90!
            _add_brownstone_stoop(-1.90, front_y, -1.0, z_top_landing=1.44, stoop_w=1.85)
            # Low wrought-iron areaway fence enclosing front garden beside stoop
            r0.add_wrought_iron_fence_run(-0.6, front_y - 3.6, lx1 - 0.1, front_y - 3.6, knee_h=0.30, fence_h=1.15, picket_spacing=0.22)
        else:
            # Standard wall-to-wall brownstone / tenement / corner bodega lot
            r0.add_box(lx0, y_lo, 0.0, lx1, y_hi, z_roof, wall_m, top_mat="RoofSurface_Tar")
            # Rusticated limestone/brownstone ground-level base course
            if not is_corner_bodega:
                r0.add_box(lx0, min(front_y, front_y + out_y * 0.12), 0.0, lx1, max(front_y, front_y + out_y * 0.12), 1.44, trim_m)

            if is_corner_bodega:
                # Corner NYC storefront/bodega: recessed shopfront glazing, clean-IP fabric awning, half-open roll-down security gate!
                sf_x0, sf_x1 = lx0 + 0.55, lx1 - 0.55
                y_sf_lo, y_sf_hi = min(front_y, front_y + out_y * 0.18), max(front_y, front_y + out_y * 0.18)
                # Recessed shopfront glazing + dark steel mullions
                r0.add_box(sf_x0, y_sf_lo, 0.35, sf_x1, y_sf_hi, 3.15, "WallSurface_Glass")
                for mx in (sf_x0, xc - 0.7, xc + 0.7, sf_x1):
                    r0.add_box(mx - 0.06, min(front_y, front_y + out_y * 0.22), 0.0, mx + 0.06, max(front_y, front_y + out_y * 0.22), 3.25, "Fence_Metal")
                # Half-open corrugated steel roll-down security gate (hood box + upper slats descending 1.2 m!)
                y_gt_lo, y_gt_hi = min(front_y, front_y + out_y * 0.34), max(front_y, front_y + out_y * 0.34)
                r0.add_box(sf_x0 - 0.12, y_gt_lo, 3.18, sf_x1 + 0.12, y_gt_hi, 3.58, "Fence_Metal")
                r0.add_box(sf_x0, min(front_y + out_y * 0.20, front_y + out_y * 0.26), 2.15, sf_x1, max(front_y + out_y * 0.20, front_y + out_y * 0.26), 3.18, "Fence_Metal")
                # Clean-IP sloped fabric storefront awning (unbranded terracotta/green canvas)
                awn_mat = "WallSurface_Brick_Plain" if (lot_idx % 2 == 0) else "RoofSurface_Green"
                y_aw_out = front_y + out_y * 1.45
                r0.add_quad(
                    (sf_x0 - 0.1, front_y, 3.55), (sf_x1 + 0.1, front_y, 3.55),
                    (sf_x1 + 0.1, y_aw_out, 2.75), (sf_x0 - 0.1, y_aw_out, 2.75),
                    awn_mat,
                )
                r0.add_box(sf_x0 - 0.1, min(y_aw_out, y_aw_out - out_y * 0.08), 2.52, sf_x1 + 0.1, max(y_aw_out, y_aw_out - out_y * 0.08), 2.78, awn_mat)
                # Upper residential floors above storefront: 3 vertical double-hung windows per floor
                for fl in range(1, n_floors):
                    wz = 0.75 + fl * floor_h
                    if wz + 2.05 < z_roof - 0.7:
                        for w_off in (-w * 0.30, 0.0, w * 0.30):
                            r0.add_vertical_window(xc + w_off, front_y, wz, 1.05, 1.95, out_y)
            else:
                # Residential brownstone lot: stoop on one side + optional 3-sided polygonal bay on the other!
                stoop_x = lx0 + 1.45
                _add_brownstone_stoop(stoop_x, front_y, out_y, z_top_landing=1.44, stoop_w=1.70)
                # Recessed front entry door at top of stoop
                r0.add_box(
                    stoop_x - 0.58, min(front_y, front_y + out_y * 0.14), 1.44,
                    stoop_x + 0.58, max(front_y, front_y + out_y * 0.14), 3.72, "Fence_Metal",
                )
                r0.add_box(
                    stoop_x - 0.78, min(front_y, front_y + out_y * 0.24), 3.72,
                    stoop_x + 0.78, max(front_y, front_y + out_y * 0.24), 4.02, trim_m,
                )

                if has_bow:
                    # 3-sided projecting polygonal bay front (bow-front!) on the right half of townhouse
                    bx0, bx1 = lx0 + 2.85, lx1 - 0.45
                    bay_pts = [
                        (bx0, front_y), (bx0 + 0.45, front_y + out_y * 1.05),
                        (bx1 - 0.45, front_y + out_y * 1.05), (bx1, front_y),
                    ]
                    r0.add_polygon_prism(_clean_ccw_ring(bay_pts, min_edge_m=0.1), 0.0, z_roof - 0.50, wall_m, "RoofSurface_Tar")
                    bay_cx = 0.5 * (bx0 + bx1)
                    for fl in range(n_floors - 1):
                        wz = 2.05 + fl * floor_h
                        if wz + 2.05 < z_roof - 0.7:
                            r0.add_vertical_window(bay_cx, front_y + out_y * 1.05, wz, 1.35, 2.05, out_y)
                            if fl >= 1:
                                r0.add_vertical_window(stoop_x, front_y, wz, 1.05, 1.95, out_y)
                else:
                    # Classic flat brownstone with 2-3 tall vertical double-hung windows per floor
                    for fl in range(n_floors - 1):
                        wz = 2.05 + fl * floor_h
                        if wz + 2.05 < z_roof - 0.7:
                            r0.add_vertical_window(xc + w * 0.14, front_y, wz, 1.12, 2.05, out_y)
                            if fl >= 1:
                                r0.add_vertical_window(stoop_x, front_y, wz, 1.08, 1.95, out_y)

                # Low front areaway wrought-iron fence beside stoop
                r0.add_wrought_iron_fence_run(lx0 + 2.55, front_y + out_y * 3.5, lx1 - 0.10, front_y + out_y * 3.5, knee_h=0.28, fence_h=1.10, picket_spacing=0.26)
                if has_fire_esc and not has_bow:
                    _add_fire_escape(xc + 0.4, front_y, out_y, n_floors - 1, floor_h, z_base_fe=4.7)

            # Optional pitched mansard roof & dormer on select Harlem brownstones
            if has_mansard:
                r0.add_pitched_gable_roof(lx0 + 0.1, y_lo + 0.1, lx1 - 0.1, y_hi - 0.1, z_roof, 2.2, "RoofSurface_Shingle", wall_m, overhang=0.15, ridge_along_x=True)
                # Front gabled dormer window breaking the mansard slope
                r0.add_box(xc - 0.85, min(front_y + out_y * 0.15, front_y - out_y * 1.6), z_roof, xc + 0.85, max(front_y + out_y * 0.15, front_y - out_y * 1.6), z_roof + 1.55, wall_m, top_mat="RoofSurface_Shingle")
                r0.add_vertical_window(xc, front_y + out_y * 0.15, z_roof + 0.20, 0.95, 1.10, out_y)

        # Heavy projecting bracketed cornice & rear low parapet on every townhouse
        _add_bracketed_cornice(lx0, lx1, front_y, out_y, z_roof, cornice_m)
        r0.add_box(lx0, y_lo, z_roof, lx1, y_lo + 0.30, z_roof + 0.55, wall_m, top_mat=trim_m)
        r0.add_box(lx0, y_hi - 0.30, z_roof, lx1, y_hi, z_roof + 0.55, wall_m, top_mat=trim_m)

        # Private fenced backyard divider between adjacent lots
        if lx1 < hw - 5.5:
            by0 = south_back_y if out_y < 0 else 1.5
            by1 = -1.5 if out_y < 0 else north_back_y
            r0.add_wrought_iron_fence_run(lx1, by0, lx1, by1, knee_h=0.22, fence_h=1.45, picket_spacing=0.45)

    # Lay out continuous wall-to-wall townhouse lots along BOTH South & North street fronts
    # Reserve X[-3.6, +3.6] on the south row for our walk-in hero Harlem brownstone!
    row_x_min = -(hw - 3.6)
    row_x_max = (hw - 3.6)

    def _partition_lots(xa: float, xb: float, base_w: float = 6.8) -> list[tuple[float, float]]:
        span = xb - xa
        if span < 5.0:
            return []
        n = max(1, int(round(span / base_w)))
        dw = span / n
        return [(xa + i * dw, xa + (i + 1) * dw) for i in range(n)]

    south_left = _partition_lots(row_x_min, -3.6, 6.7)
    south_right = _partition_lots(3.6, row_x_max, 6.7)
    south_lots = [(a, b, False) for a, b in south_left] + [(-3.6, 3.6, True)] + [(a, b, False) for a, b in south_right]
    for idx, (lx0, lx1, is_hero) in enumerate(south_lots):
        is_corner = (idx == 0 or idx == len(south_lots) - 1)
        _add_rowhouse_lot(lx0, lx1, south_front_y, south_back_y, -1.0, idx, is_corner_bodega=is_corner, is_hero_walkin=is_hero)

    north_lots = _partition_lots(row_x_min, row_x_max, 6.9)
    for idx, (lx0, lx1) in enumerate(north_lots):
        is_corner = (idx == 0 or idx == len(north_lots) - 1)
        _add_rowhouse_lot(lx0, lx1, north_front_y, north_back_y, 1.0, idx + 20, is_corner_bodega=is_corner, is_hero_walkin=False)

    r0.finish()

    # -------------------------------------------------------------------------
    # Distinct Walk-In Brownstone Interior (elevated at parlor landing Z = 1.44 m!)
    #   ROOM_01_stoop_parlor: X[-3.4, -0.4], Y[front_y .. front_y+8.2], Z[1.44..5.04]
    #   ROOM_02_front_living: X[-0.4, +3.4], Y[front_y .. front_y+9.0] + 3-sided bay!
    #   ROOM_03_back_kitchen: X[-3.4, +3.4], Y[front_y+9.0 .. front_y+16.2], Z[1.44..4.74]
    # -------------------------------------------------------------------------
    z0 = 1.44
    z_ceil = 5.04
    fy = south_front_y
    mid_y = fy + 9.0
    back_y = fy + 16.2

    # --- ROOM_01_stoop_parlor (narrow historic brownstone vestibule & stair hall) ---
    r1 = MeshBuilder(f"{slot_id}_room_01_{r1_name}", col_r1, materials)
    r1.add_quad((-3.4, fy, z0), (-0.4, fy, z0), (-0.4, mid_y, z0), (-3.4, mid_y, z0), "Interior_Tile")
    r1.add_quad((-3.4, mid_y, z_ceil), (-0.4, mid_y, z_ceil), (-0.4, fy, z_ceil), (-3.4, fy, z_ceil), "Interior_Ceiling")
    # South wall (Y=fy, inward +Y): front stoop doorway X[-2.65, -1.15], Z[1.44..3.84]
    r1.add_wall_panel(-3.4, fy, -0.4, fy, z0, z_ceil, (0.0, 1.0), "Interior_Plaster", openings=[(0.75, 2.25, z0, z0 + 2.40)])
    # East wall (X=-0.4, inward -X, drawn fy -> mid_y): wide parlor arch doorway Y[fy+2.2 .. fy+4.8], Z[1.44..4.14]
    r1.add_wall_panel(-0.4, fy, -0.4, mid_y, z0, z_ceil, (-1.0, 0.0), "Interior_Plaster", openings=[(2.2, 4.8, z0, z0 + 2.70)])
    # North & West walls (tile wainscot + plaster)
    r1.add_wall_panel(-0.4, mid_y, -3.4, mid_y, z0, z_ceil, (0.0, -1.0), "Interior_Plaster")
    r1.add_wall_panel(-3.4, mid_y, -3.4, fy, z0, z0 + 1.15, (1.0, 0.0), "Interior_Tile")
    r1.add_wall_panel(-3.4, mid_y, -3.4, fy, z0 + 1.15, z_ceil, (1.0, 0.0), "Interior_Plaster")
    # Decorative vestibule crown molding, arched inner vestibule side piers (before parlor archway!) & interior staircase
    r1.add_box(-3.38, fy + 0.02, z_ceil - 0.18, -3.24, mid_y - 0.02, z_ceil, "WallSurface_Concrete_Plain")
    r1.add_box(-3.36, fy + 1.55, z0, -3.02, fy + 1.80, z_ceil, "WallSurface_Concrete_Plain")
    r1.add_box(-0.78, fy + 1.55, z0, -0.42, fy + 1.80, z_ceil, "WallSurface_Concrete_Plain")
    r1.add_box(-3.36, fy + 1.55, z0 + 2.75, -0.42, fy + 1.80, z_ceil, "WallSurface_Concrete_Plain")
    # Townhouse staircase ascending along west wall (8 steps + sloped balustrade handrail)
    for st in range(8):
        sy0 = fy + 5.2 + st * 0.34
        sz_top = z0 + 0.20 * (st + 1)
        r1.add_box(-3.36, sy0, z0, -2.20, sy0 + 0.34, sz_top, "WallSurface_Concrete_Plain")
        r1.add_box(-2.21, sy0, sz_top + 0.85, -2.15, sy0 + 0.34, sz_top + 0.92, "Fence_Metal")
    r1.add_box(-2.22, fy + 5.18, z0, -2.14, fy + 5.26, z0 + 1.12, "Fence_Metal")
    r1.add_box(-2.22, fy + 7.85, z0 + 1.60, -2.14, fy + 7.93, z0 + 2.52, "Fence_Metal")
    r1.add_box(-2.3, fy + 4.0, z_ceil - 0.08, -1.5, fy + 5.2, z_ceil - 0.01, "Fence_Metal", bottom_mat="WallSurface_Glass")
    r1.finish()

    # --- ROOM_02_front_living (high-ceilinged parlor with REAL projecting 3-sided polygonal bay window & fireplace!) ---
    r2 = MeshBuilder(f"{slot_id}_room_02_{r2_name}", col_r2, materials)
    # Main parlor floor & ceiling + projecting 3-sided polygonal bay floor/ceiling (X[0.2..3.0], Y[fy..fy-1.05])
    r2.add_quad((-0.4, fy, z0), (3.4, fy, z0), (3.4, mid_y, z0), (-0.4, mid_y, z0), "Interior_Tile")
    r2.add_quad((-0.4, mid_y, z_ceil), (3.4, mid_y, z_ceil), (3.4, fy, z_ceil), (-0.4, fy, z_ceil), "Interior_Ceiling")
    # 3-sided bay floor & ceiling
    bay_inner = [(0.2, fy), (0.65, fy - 1.02), (2.55, fy - 1.02), (3.0, fy)]
    r2.add_quad((0.2, fy, z0), (3.0, fy, z0), (2.55, fy - 1.02, z0), (0.65, fy - 1.02, z0), "Interior_Tile")
    r2.add_quad((0.65, fy - 1.02, z_ceil), (2.55, fy - 1.02, z_ceil), (3.0, fy, z_ceil), (0.2, fy, z_ceil), "Interior_Ceiling")
    # Bay exterior/interior wrap walls + tall glazed bay windows on all 3 faces!
    for ba, bb in ((bay_inner[0], bay_inner[1]), (bay_inner[1], bay_inner[2]), (bay_inner[2], bay_inner[3])):
        dx, dy = bb[0] - ba[0], bb[1] - ba[1]
        bl = math.hypot(dx, dy)
        # Inward normal for bay perimeter (ba -> bb runs clockwise around front projection, so inward is (dy, -dx) -> +Y)
        nx_i, ny_i = -dy / bl, dx / bl
        # Interior lower wainscot & header + glazed bay window
        r2.add_wall_panel(ba[0], ba[1], bb[0], bb[1], z0, z0 + 0.72, (nx_i, ny_i), "Interior_Plaster")
        r2.add_wall_panel(ba[0], ba[1], bb[0], bb[1], z0 + 2.92, z_ceil, (nx_i, ny_i), "Interior_Plaster")
        r2.add_wall_panel(ba[0], ba[1], bb[0], bb[1], z0 + 0.72, z0 + 2.92, (nx_i, ny_i), "WallSurface_Glass")
        # Exterior brownstone masonry skin on bay below/above glass
        r2.add_wall_panel(bb[0], bb[1], ba[0], ba[1], z0, z0 + 0.72, (-nx_i, -ny_i), "WallSurface_BrownBrick_Plain")
        r2.add_wall_panel(bb[0], bb[1], ba[0], ba[1], z0 + 2.92, z_ceil, (-nx_i, -ny_i), "WallSurface_BrownBrick_Plain")
        r2.add_wall_panel(bb[0], bb[1], ba[0], ba[1], z0 + 0.72, z0 + 2.92, (-nx_i, -ny_i), "WallSurface_Glass")
    # South wall flanking bay opening
    r2.add_wall_panel(-0.4, fy, 0.2, fy, z0, z_ceil, (0.0, 1.0), "Interior_Plaster")
    r2.add_wall_panel(3.0, fy, 3.4, fy, z0, z_ceil, (0.0, 1.0), "Interior_Plaster")
    # West wall (X=-0.4, inward +X, drawn mid_y -> fy): parlor arch opening Y[fy+2.2..fy+4.8] -> s = 4.2..6.8
    r2.add_wall_panel(-0.4, mid_y, -0.4, fy, z0, z_ceil, (1.0, 0.0), "Interior_Plaster", openings=[(4.2, 6.8, z0, z0 + 2.70)])
    # North wall (Y=mid_y, inward -Y, drawn 3.4 -> -0.4): pocket door opening X[+0.6..+2.6] -> s = 0.8..2.8
    r2.add_wall_panel(3.4, mid_y, -0.4, mid_y, z0, z_ceil, (0.0, -1.0), "Interior_Plaster", openings=[(0.8, 2.8, z0, z0 + 2.50)])
    # East party wall with decorative brownstone parlor fireplace breast & hearth!
    r2.add_wall_panel(3.4, fy, 3.4, mid_y, z0, z_ceil, (-1.0, 0.0), "Interior_Plaster")
    r2.add_box(2.92, fy + 3.4, z0, 3.38, fy + 5.6, z_ceil, "Interior_Plaster")
    r2.add_box(2.72, fy + 3.25, z0, 3.38, fy + 5.75, z0 + 0.14, "Interior_Tile")
    r2.add_box(2.78, fy + 3.32, z0 + 1.28, 3.38, fy + 5.68, z0 + 1.44, "WallSurface_Concrete_Plain")
    r2.add_box(2.88, fy + 3.95, z0 + 0.14, 2.94, fy + 5.05, z0 + 1.12, "Fence_Metal")
    # Decorative parlor ceiling medallion & crown molding
    r2.add_box(0.85, fy + 3.85, z_ceil - 0.10, 2.15, fy + 5.15, z_ceil - 0.01, "WallSurface_Concrete_Plain", bottom_mat="WallSurface_Glass")
    r2.finish()

    # --- ROOM_03_back_kitchen (wide rear townhouse kitchen & dining overlooking private backyard) ---
    r3 = MeshBuilder(f"{slot_id}_room_03_{r3_name}", col_r3, materials)
    z_kc = z0 + 3.30
    r3.add_quad((-3.4, mid_y, z0), (3.4, mid_y, z0), (3.4, back_y, z0), (-3.4, back_y, z0), "Interior_Tile")
    r3.add_quad((-3.4, back_y, z_kc), (3.4, back_y, z_kc), (3.4, mid_y, z_kc), (-3.4, mid_y, z_kc), "Interior_Ceiling")
    # South wall (Y=mid_y, inward +Y, drawn -3.4 -> +3.4): doorway X[+0.6..+2.6] -> s = 4.0..6.0
    r3.add_wall_panel(-3.4, mid_y, 3.4, mid_y, z0, z_kc, (0.0, 1.0), "Interior_Plaster", openings=[(4.0, 6.0, z0, z0 + 2.50)])
    r3.add_wall_panel(3.4, mid_y, 3.4, back_y, z0, z_kc, (-1.0, 0.0), "Interior_Plaster")
    r3.add_wall_panel(3.4, back_y, -3.4, back_y, z0, z_kc, (0.0, -1.0), "Interior_Plaster")
    r3.add_wall_panel(-3.4, back_y, -3.4, mid_y, z0, z_kc, (1.0, 0.0), "Interior_Plaster")
    # L-shaped townhouse kitchen cabinetry, tile backsplash & center island
    r3.add_box(-3.36, mid_y + 1.2, z0, -2.55, back_y - 0.05, z0 + 0.90, "Interior_Plaster", top_mat="WallSurface_Concrete_Plain")
    r3.add_box(-2.55, back_y - 0.85, z0, 1.4, back_y - 0.05, z0 + 0.90, "Interior_Plaster", top_mat="WallSurface_Concrete_Plain")
    r3.add_box(-3.36, mid_y + 1.2, z0 + 0.90, -3.26, back_y - 0.05, z0 + 1.55, "Interior_Tile")
    r3.add_box(-3.36, mid_y + 1.2, z0 + 1.55, -2.92, back_y - 0.05, z0 + 2.45, "Interior_Plaster")
    # Center island with overhang counter
    r3.add_box(-0.95, mid_y + 2.6, z0, 0.85, mid_y + 4.4, z0 + 0.88, "Interior_Plaster", top_mat="WallSurface_Concrete_Plain")
    # Twin tall garden-facing rear windows on north wall
    for wx in (-1.2, 1.6):
        r3.add_box(wx - 0.72, back_y - 0.16, z0 + 0.95, wx + 0.72, back_y - 0.02, z0 + 2.65, "WallSurface_Glass")
        r3.add_box(wx - 0.78, back_y - 0.22, z0 + 0.88, wx + 0.78, back_y - 0.02, z0 + 0.96, "WallSurface_Concrete_Plain")
        r3.add_box(wx - 0.04, back_y - 0.18, z0 + 0.95, wx + 0.04, back_y - 0.02, z0 + 2.65, "Fence_Metal")
    r3.add_box(-1.2, mid_y + 2.9, z_kc - 0.08, 1.2, mid_y + 4.1, z_kc - 0.01, "Fence_Metal", bottom_mat="WallSurface_Glass")
    r3.finish()

    # Exact 4-vertex portals (100% unobstructed)
    _create_portal_quad(
        "PORTAL_01_to_00_front_entry",
        [(-2.65, fy, z0), (-1.15, fy, z0), (-1.15, fy, z0 + 2.40), (-2.65, fy, z0 + 2.40)],
        room_from=1, room_to=0, exterior=True, collection=col_portals,
    )
    _create_portal_quad(
        "PORTAL_01_to_02_parlor_living",
        [(-0.4, fy + 2.2, z0), (-0.4, fy + 4.8, z0), (-0.4, fy + 4.8, z0 + 2.70), (-0.4, fy + 2.2, z0 + 2.70)],
        room_from=1, room_to=2, exterior=False, collection=col_portals,
    )
    _create_portal_quad(
        "PORTAL_02_to_03_living_kitchen",
        [(0.6, mid_y, z0), (2.6, mid_y, z0), (2.6, mid_y, z0 + 2.50), (0.6, mid_y, z0 + 2.50)],
        room_from=2, room_to=3, exterior=False, collection=col_portals,
    )

    socket_specs = [
        ("SOCKET_interior_lobby_bench_ny_01", "interior_lobby_bench_ny", r1_name, (-1.9, fy + 1.2, z0), 0.0),
        ("SOCKET_interior_mailbox_bank_ny_01", "interior_mailbox_bank_ny", r1_name, (-3.1, fy + 0.9, z0), 90.0),
        ("SOCKET_interior_unit_table_ny_01", "interior_unit_table_ny", r2_name, (1.4, fy + 4.4, z0), 0.0),
        ("SOCKET_interior_trash_bin_ny_01", "interior_trash_bin_ny", r3_name, (2.6, back_y - 1.2, z0), 270.0),
        ("SOCKET_streetlight_single_ny_01", "streetlight_single_ny", "limbo", (-22.0, -(hd - 1.2), 0.0), 0.0),
        ("SOCKET_streetlight_single_ny_02", "streetlight_single_ny", "limbo", (22.0, -(hd - 1.2), 0.0), 0.0),
        ("SOCKET_fire_hydrant_ny_01", "fire_hydrant_ny", "limbo", (12.0, -(hd - 1.0), 0.0), 0.0),
        ("SOCKET_trash_bin_street_ny_01", "trash_bin_street_ny", "limbo", (-(hw - 4.5), -(hd - 1.4), 0.0), 0.0),
        ("SOCKET_tree_street_maple_ny_01", "tree_street_maple_ny", "limbo", (-15.0, -(hd - 1.8), 0.0), 0.0),
        ("SOCKET_tree_street_maple_ny_02", "tree_street_maple_ny", "limbo", (16.0, -(hd - 1.8), 0.0), 0.0),
        ("SOCKET_tree_courtyard_oak_ny_01", "tree_courtyard_oak_ny", "limbo", (-14.0, 0.0, 0.0), 0.0),
        ("SOCKET_tree_courtyard_oak_ny_02", "tree_courtyard_oak_ny", "limbo", (14.0, 0.0, 0.0), 0.0),
    ]
    cam_specs = [
        ("CAM_OVERVIEW_NW", (-96.0, 86.0, 56.0), (0.0, 0.0, 8.0), 26.0),
        ("CAM_OVERVIEW_SE", (96.0, -86.0, 56.0), (0.0, 0.0, 8.0), 26.0),
        ("CAM_CURB_SEAM_0", (20.0, -(hd + 14.0), 5.2), (-2.0, south_front_y, 5.0), 28.0),
        ("CAM_CURB_SEAM_1", (-20.0, (hd + 14.0), 5.2), (2.0, north_front_y, 5.0), 28.0),
        ("CAM_PLAZA_ENTRY", (-1.9, south_front_y - 10.5, 2.8), (-0.8, south_front_y + 1.0, 3.2), 26.0),
        ("CAM_INT_LOBBY", (-1.9, fy + 1.95, z0 + 1.65), (-0.4, fy + 5.2, z0 + 1.55), 22.0),
        ("CAM_INT_HALL", (0.2, fy + 2.0, z0 + 1.7), (2.0, fy + 6.5, z0 + 1.55), 22.0),
        ("CAM_INT_UNIT", (1.6, mid_y + 0.8, z0 + 1.65), (-1.4, back_y - 1.2, z0 + 1.45), 22.0),
    ]
    light_specs = [
        ("QA_Light_Vestibule", (-1.9, fy + 3.5, z_ceil - 0.5), 220.0),
        ("QA_Light_Parlor", (1.5, fy + 4.2, z_ceil - 0.5), 320.0),
        ("QA_Light_Kitchen", (0.0, mid_y + 3.5, z_kc - 0.5), 320.0),
    ]
    return socket_specs, cam_specs, light_specs


# --------------------------------------------------------------------------- Archetype 2: Canarsie Detached
def _assemble_canarsie_detached(
    *,
    slot_id: str,
    frame: dict[str, Any],
    materials: dict[str, Any],
    col_r0,
    col_r1,
    col_r2,
    col_r3,
    col_portals,
) -> tuple[list[tuple[str, str, str, tuple[float, float, float], float]], list[tuple[str, tuple[float, float, float], tuple[float, float, float], float]], list[tuple[str, tuple[float, float, float], float]]]:
    """Suburban Brooklyn 2-story detached/semi-detached homes with pitched shingle roofs, porches & lawns."""
    hw = frame["width_m"] * 0.5
    hd = frame["depth_m"] * 0.5
    r1_name, r2_name, r3_name = ARCHETYPE_ROOM_NAMES["canarsie_detached"]
    r0 = MeshBuilder(f"{slot_id}_room_00_limbo", col_r0, materials)

    # Watertight suburban block ground:
    # - Perimeter concrete sidewalks (3.2 m wide) on all 4 sides
    # - Lush green grassy lawns (`Ground_Grass`) filling the residential lots (front yards, side yards, backyards!)
    sw = 3.2
    r0.add_box(-hw, -hd, -0.35, hw, -(hd - sw), 0.0, "Ground_Concrete", top_mat="Ground_Concrete")
    r0.add_box(-hw, hd - sw, -0.35, hw, hd, 0.0, "Ground_Concrete", top_mat="Ground_Concrete")
    r0.add_box(-hw, -(hd - sw), -0.35, -(hw - sw), hd - sw, 0.0, "Ground_Concrete", top_mat="Ground_Concrete")
    r0.add_box(hw - sw, -(hd - sw), -0.35, hw, hd - sw, 0.0, "Ground_Concrete", top_mat="Ground_Concrete")
    # Lush grassy yard ground inside the sidewalk ring
    r0.add_box(-(hw - sw), -(hd - sw), -0.35, hw - sw, hd - sw, 0.0, "Ground_Grass", top_mat="Ground_Grass")

    house_mats = (
        "WallSurface_TanBrick_Plain",
        "WallSurface_Brick_Plain",
        "WallSurface_Concrete_Plain",
        "WallSurface_BrownBrick_Plain",
    )

    south_front_y = -(hd - 11.5)   # ~7.5 m grassy front yard behind 3.2 m sidewalk!
    north_front_y = (hd - 11.5)

    def _add_canarsie_house(
        hx0: float,
        hx1: float,
        front_y: float,
        depth: float,
        out_y: float,
        idx: int,
        *,
        is_hero_walkin: bool = False,
    ) -> None:
        w = hx1 - hx0
        xc = 0.5 * (hx0 + hx1)
        back_y = front_y - out_y * depth
        y_lo, y_hi = min(front_y, back_y), max(front_y, back_y)
        wmat = "WallSurface_TanBrick_Plain" if is_hero_walkin else house_mats[idx % len(house_mats)]
        trim = "WallSurface_Concrete_Plain"
        z_porch = 0.60
        z_eave = 6.60 if is_hero_walkin else (6.30 + (idx % 2) * 0.5)
        use_hip = (not is_hero_walkin) and (idx % 2 == 1)

        # Concrete driveway running along the right side of the house from sidewalk to garage
        drv_x0, drv_x1 = hx1 + 0.25, hx1 + 3.05
        y_sw = -(hd - sw) if out_y < 0 else (hd - sw)
        r0.add_box(drv_x0, min(y_sw, back_y), 0.0, drv_x1, max(y_sw, back_y), 0.03, "Ground_Concrete", top_mat="Ground_Concrete")
        # Front concrete walkway path from sidewalk straight to front porch steps
        walk_cx = (hx0 + 2.35) if is_hero_walkin else (xc - 1.2)
        r0.add_box(walk_cx - 0.85, min(y_sw, front_y), 0.0, walk_cx + 0.85, max(y_sw, front_y), 0.03, "Ground_Concrete", top_mat="Ground_Concrete")

        # Low suburban front yard iron fence along sidewalk edge (with open walk-in gate aligned to walkway!)
        y_fence = y_sw - out_y * 0.35
        r0.add_wrought_iron_fence_run(hx0 - 0.4, y_fence, walk_cx - 1.1, y_fence, knee_h=0.22, fence_h=1.05, picket_spacing=0.30)
        r0.add_wrought_iron_fence_run(walk_cx + 1.1, y_fence, drv_x0 - 0.15, y_fence, knee_h=0.22, fence_h=1.05, picket_spacing=0.30)

        # Raised brick-and-concrete front porch (Z = 0.60 m) + steps + columns + porch roof + handrails!
        p_x0 = hx0 + 0.4
        p_x1 = hx0 + w * 0.62
        p_d = 2.35
        py0 = front_y
        py1 = front_y + out_y * p_d
        r0.add_box(p_x0, min(py0, py1), 0.0, p_x1, max(py0, py1), z_porch, "WallSurface_Brick_Plain", top_mat="Ground_Concrete")
        # 4 porch steps leading down to front walkway
        for st in range(4):
            sa = py1 + out_y * (st * 0.34)
            sb = py1 + out_y * ((st + 1) * 0.34)
            r0.add_box(walk_cx - 0.85, min(sa, sb), 0.0, walk_cx + 0.85, max(sa, sb), z_porch * (4 - st) / 4.0, "WallSurface_Concrete_Plain")
        # Porch roof slab & columns & railings
        r0.add_box(p_x0 - 0.15, min(py0, py1 + out_y * 0.25), 3.35, p_x1 + 0.15, max(py0, py1 + out_y * 0.25), 3.68, trim, top_mat="RoofSurface_Shingle")
        for col_x in (p_x0 + 0.18, walk_cx - 0.92, walk_cx + 0.92, p_x1 - 0.18):
            if p_x0 <= col_x <= p_x1:
                r0.add_box(col_x - 0.09, py1 - 0.09, z_porch, col_x + 0.09, py1 + 0.09, 3.38, trim)
        # Porch iron railings (strictly outside step opening)
        if walk_cx - 0.95 > p_x0 + 0.2:
            r0.add_box(p_x0 + 0.15, py1 - 0.04, z_porch + 0.82, walk_cx - 0.92, py1 + 0.04, z_porch + 0.88, "Fence_Metal")
        if p_x1 - 0.2 > walk_cx + 0.95:
            r0.add_box(walk_cx + 0.92, py1 - 0.04, z_porch + 0.82, p_x1 - 0.15, py1 + 0.04, z_porch + 0.88, "Fence_Metal")

        if is_hero_walkin:
            # Hero walk-in 2-story detached Canarsie house (X[-4.8, +4.8], Y[front_y .. front_y+13.0])
            # Raised brick foundation skirt (Z = 0..0.60 m)
            r0.add_box(hx0, y_lo, 0.0, hx1, y_hi, z_porch, "WallSurface_Brick_Plain", top_mat="Ground_Concrete")
            # 1st floor exterior walls (Z = 0.60..3.60) with TRUE geometric doorway cutout at X[-3.1, -1.7], Z[0.60..2.90]
            r0.add_wall_panel(
                hx0, front_y, hx1, front_y, z_porch, 3.60, (0.0, -1.0), wmat,
                openings=[(-3.1 - hx0, -1.7 - hx0, z_porch, z_porch + 2.30)],
            )
            r0.add_wall_panel(hx1, front_y, hx1, back_y, z_porch, 3.60, (1.0, 0.0), wmat)
            r0.add_wall_panel(hx1, back_y, hx0, back_y, z_porch, 3.60, (0.0, 1.0), wmat)
            r0.add_wall_panel(hx0, back_y, hx0, front_y, z_porch, 3.60, (-1.0, 0.0), wmat)
            # Solid 2nd floor box above interior ceilings (Z = 3.60..z_eave)
            r0.add_box(hx0, y_lo, 3.60, hx1, y_hi, z_eave, wmat, top_mat="RoofSurface_Tar")
            # Attached ground-level garage wing on east side aligned with concrete driveway!
            r0.add_box(hx1, y_lo + 4.5, 0.0, hx1 + 3.1, y_hi, 3.15, "WallSurface_Brick_Plain", top_mat="RoofSurface_Shingle")
            r0.add_box(hx1 + 0.35, y_lo + 4.40, 0.0, hx1 + 2.75, y_lo + 4.54, 2.35, "WallSurface_Concrete_Plain")
            for gy_l in (0.6, 1.2, 1.8):
                r0.add_box(hx1 + 0.36, y_lo + 4.37, gy_l, hx1 + 2.74, y_lo + 4.44, gy_l + 0.04, "Fence_Metal")
            # Vertical double-hung windows across 1st & 2nd floor front
            r0.add_vertical_window(1.85, front_y, 1.35, 1.80, 1.75, -1.0)
            for wx in (-2.4, 0.0, 2.4):
                r0.add_vertical_window(wx, front_y, 4.35, 1.15, 1.65, -1.0)
        else:
            # Standard 2-story detached Canarsie house
            r0.add_box(hx0, y_lo, 0.0, hx1, y_hi, z_eave, wmat, top_mat="RoofSurface_Tar")
            # Brick ground-floor base + front entry door + recessed garage door on right ground bay!
            r0.add_box(hx0 - 0.04, y_lo - 0.04, 0.0, hx1 + 0.04, y_hi + 0.04, z_porch + 0.25, "WallSurface_Brick_Plain")
            r0.add_box(walk_cx - 0.55, min(front_y, front_y + out_y * 0.14), z_porch, walk_cx + 0.55, max(front_y, front_y + out_y * 0.14), z_porch + 2.25, "Fence_Metal")
            # Ground-level garage door on right side
            gx_c = hx1 - 1.65
            r0.add_box(gx_c - 1.25, min(front_y, front_y + out_y * 0.14), 0.0, gx_c + 1.25, max(front_y, front_y + out_y * 0.14), 2.30, trim)
            for gy_l in (0.55, 1.15, 1.75):
                r0.add_box(gx_c - 1.24, min(front_y + out_y * 0.12, front_y + out_y * 0.18), gy_l, gx_c + 1.24, max(front_y + out_y * 0.12, front_y + out_y * 0.18), gy_l + 0.04, "Fence_Metal")
            # Tall vertical double-hung windows across 1st & 2nd stories
            r0.add_vertical_window(xc - 0.2, front_y, 1.35, 1.15, 1.65, out_y)
            for wx in (hx0 + 1.9, xc, hx1 - 1.9):
                r0.add_vertical_window(wx, front_y, 4.15, 1.10, 1.60, out_y)

        # Pitched overhanging shingled gable or hip roof (`RoofSurface_Shingle`)!
        if use_hip:
            r0.add_hip_roof(hx0, y_lo, hx1, y_hi, z_eave, 2.55, "RoofSurface_Shingle", overhang=0.45)
        else:
            r0.add_pitched_gable_roof(hx0, y_lo, hx1, y_hi, z_eave, 2.75, "RoofSurface_Shingle", wmat, overhang=0.45, ridge_along_x=(idx % 3 != 0))

    # Populate detached 2-story homes along BOTH South & North residential street fronts
    # Hero walk-in detached house sits cleanly at X[-4.8, +4.8] facing CURB_ENTRY_0!
    _add_canarsie_house(-4.8, 4.8, south_front_y, 13.0, -1.0, 0, is_hero_walkin=True)
    # Flanking South-row detached houses spaced cleanly with concrete driveways & grassy side alleys
    for idx, xc_off in enumerate((-45.0, -31.5, -18.0, 18.5, 32.0, 45.5), start=1):
        if abs(xc_off) + 5.0 <= hw - sw - 2.0:
            _add_canarsie_house(xc_off - 4.3, xc_off + 4.3, south_front_y, 12.2, -1.0, idx)
    # North-row detached houses facing CURB_ENTRY_1
    for idx, xc_off in enumerate((-44.0, -29.5, -15.0, 0.0, 15.0, 29.5, 44.0), start=10):
        if abs(xc_off) + 5.0 <= hw - sw - 2.0:
            _add_canarsie_house(xc_off - 4.4, xc_off + 4.4, north_front_y, 12.2, 1.0, idx)

    # Low backyard property-line fence running east-west through mid-block
    r0.add_wrought_iron_fence_run(-(hw - sw - 1.0), 0.0, hw - sw - 1.0, 0.0, knee_h=0.18, fence_h=1.35, picket_spacing=0.45)
    r0.finish()

    # -------------------------------------------------------------------------
    # Distinct Suburban House Interior (seated at porch level Z = 0.60 m!)
    #   ROOM_01_porch_foyer:   X[-4.5, -0.5], Y[fy .. fy+4.8],  Z[0.60..3.55]
    #   ROOM_02_living_dining: X[-0.5, +4.5], Y[fy .. fy+9.5],  Z[0.60..3.55]
    #   ROOM_03_rear_kitchen:  X[-4.5, +4.5], Y[fy+9.5 .. fy+12.8], Z[0.60..3.45]
    # -------------------------------------------------------------------------
    z0 = 0.60
    z_c = 3.55
    fy = south_front_y
    foyer_y = fy + 4.8
    mid_y = fy + 9.5
    back_y = fy + 12.8

    # --- ROOM_01_porch_foyer ---
    r1 = MeshBuilder(f"{slot_id}_room_01_{r1_name}", col_r1, materials)
    r1.add_quad((-4.5, fy, z0), (-0.5, fy, z0), (-0.5, foyer_y, z0), (-4.5, foyer_y, z0), "Interior_Tile")
    r1.add_quad((-4.5, foyer_y, z_c), (-0.5, foyer_y, z_c), (-0.5, fy, z_c), (-4.5, fy, z_c), "Interior_Ceiling")
    # South porch entry door X[-3.1, -1.7], Z[0.60..2.90]
    r1.add_wall_panel(-4.5, fy, -0.5, fy, z0, z_c, (0.0, 1.0), "Interior_Plaster", openings=[(1.4, 2.8, z0, z0 + 2.30)])
    # East cased opening into living/dining Y[fy+1.2..fy+3.4]
    r1.add_wall_panel(-0.5, fy, -0.5, foyer_y, z0, z_c, (-1.0, 0.0), "Interior_Plaster", openings=[(1.2, 3.4, z0, z0 + 2.35)])
    r1.add_wall_panel(-0.5, foyer_y, -4.5, foyer_y, z0, z_c, (0.0, -1.0), "Interior_Plaster")
    r1.add_wall_panel(-4.5, foyer_y, -4.5, fy, z0, z_c, (1.0, 0.0), "Interior_Plaster")
    # Coat closet bump-out & residential stairs rising along west foyer wall
    r1.add_box(-4.46, foyer_y - 1.15, z0, -3.15, foyer_y - 0.04, z_c, "Interior_Plaster")
    for st in range(6):
        r1.add_box(-4.46, fy + 0.6 + st * 0.34, z0, -3.55, fy + 0.94 + st * 0.34, z0 + 0.19 * (st + 1), "WallSurface_Concrete_Plain")
    r1.add_box(-3.0, fy + 1.8, z_c - 0.08, -1.8, fy + 3.0, z_c - 0.01, "Fence_Metal", bottom_mat="WallSurface_Glass")
    r1.finish()

    # --- ROOM_02_living_dining ---
    r2 = MeshBuilder(f"{slot_id}_room_02_{r2_name}", col_r2, materials)
    r2.add_quad((-0.5, fy, z0), (4.5, fy, z0), (4.5, mid_y, z0), (-0.5, mid_y, z0), "Interior_Tile")
    r2.add_quad((-0.5, mid_y, z_c), (4.5, mid_y, z_c), (4.5, fy, z_c), (-0.5, fy, z_c), "Interior_Ceiling")
    r2.add_wall_panel(-0.5, fy, 4.5, fy, z0, z_c, (0.0, 1.0), "Interior_Plaster")
    r2.add_wall_panel(4.5, fy, 4.5, mid_y, z0, z_c, (-1.0, 0.0), "Interior_Plaster")
    # North kitchen pass-through doorway X[+0.4..+2.4] (drawn 4.5 -> -0.5, so s = 2.1..4.1)
    r2.add_wall_panel(4.5, mid_y, -0.5, mid_y, z0, z_c, (0.0, -1.0), "Interior_Plaster", openings=[(2.1, 4.1, z0, z0 + 2.25)])
    # West wall (drawn mid_y -> fy): opening to foyer Y[fy+1.2..fy+3.4] -> s = 6.1..8.3
    r2.add_wall_panel(-0.5, mid_y, -0.5, fy, z0, z_c, (1.0, 0.0), "Interior_Plaster", openings=[(6.1, 8.3, z0, z0 + 2.35)])
    # Chair-rail wainscoting trim, picture-window casing on front wall, and east dining window!
    r2.add_box(4.38, fy + 0.04, z0 + 0.92, 4.48, mid_y - 0.04, z0 + 1.00, "WallSurface_Concrete_Plain")
    r2.add_box(4.38, fy + 0.04, z0, 4.48, mid_y - 0.04, z0 + 0.14, "WallSurface_Concrete_Plain")
    # Front picture window & side dining window
    r2.add_box(0.85, fy + 0.04, z0 + 0.78, 2.95, fy + 0.16, z0 + 2.48, "WallSurface_Glass")
    r2.add_box(0.80, fy + 0.04, z0 + 0.70, 3.00, fy + 0.20, z0 + 0.80, "WallSurface_Concrete_Plain")
    r2.add_box(4.36, fy + 5.2, z0 + 0.85, 4.48, fy + 7.6, z0 + 2.45, "WallSurface_Glass")
    r2.add_box(4.32, fy + 5.15, z0 + 0.78, 4.48, fy + 7.65, z0 + 0.86, "WallSurface_Concrete_Plain")
    r2.add_box(1.1, fy + 3.6, z_c - 0.09, 2.9, fy + 5.4, z_c - 0.01, "Fence_Metal", bottom_mat="WallSurface_Glass")
    r2.finish()

    # --- ROOM_03_rear_kitchen (wide rear suburban galley kitchen & breakfast nook) ---
    r3 = MeshBuilder(f"{slot_id}_room_03_{r3_name}", col_r3, materials)
    z_kc = z0 + 2.90
    r3.add_quad((-4.5, mid_y, z0), (4.5, mid_y, z0), (4.5, back_y, z0), (-4.5, back_y, z0), "Interior_Tile")
    r3.add_quad((-4.5, back_y, z_kc), (4.5, back_y, z_kc), (4.5, mid_y, z_kc), (-4.5, mid_y, z_kc), "Interior_Ceiling")
    # South wall (drawn -4.5 -> +4.5): doorway X[+0.4..+2.4] -> s = 4.9..6.9
    r3.add_wall_panel(-4.5, mid_y, 4.5, mid_y, z0, z_kc, (0.0, 1.0), "Interior_Plaster", openings=[(4.9, 6.9, z0, z0 + 2.25)])
    r3.add_wall_panel(4.5, mid_y, 4.5, back_y, z0, z_kc, (-1.0, 0.0), "Interior_Plaster")
    r3.add_wall_panel(4.5, back_y, -4.5, back_y, z0, z_kc, (0.0, -1.0), "Interior_Plaster")
    r3.add_wall_panel(-4.5, back_y, -4.5, mid_y, z0, z_kc, (1.0, 0.0), "Interior_Plaster")
    # Galley counters along north & west walls + upper cabinets + wide backyard window
    r3.add_box(-4.46, back_y - 0.78, z0, 3.2, back_y - 0.04, z0 + 0.88, "Interior_Plaster", top_mat="WallSurface_Concrete_Plain")
    r3.add_box(-4.46, mid_y + 0.04, z0, -3.72, back_y - 0.78, z0 + 0.88, "Interior_Plaster", top_mat="WallSurface_Concrete_Plain")
    r3.add_box(-4.46, back_y - 0.14, z0 + 0.88, 3.2, back_y - 0.04, z0 + 1.48, "Interior_Tile")
    r3.add_box(-4.46, back_y - 0.48, z0 + 1.48, -1.6, back_y - 0.04, z0 + 2.38, "Interior_Plaster")
    r3.add_box(1.4, back_y - 0.48, z0 + 1.48, 3.2, back_y - 0.04, z0 + 2.38, "Interior_Plaster")
    # Sink window overlooking grassy backyard
    r3.add_box(-1.35, back_y - 0.14, z0 + 1.05, 1.15, back_y - 0.02, z0 + 2.32, "WallSurface_Glass")
    r3.add_box(-0.04, back_y - 0.18, z0 + 1.05, 0.04, back_y - 0.02, z0 + 2.32, "Fence_Metal")
    r3.add_box(-1.2, mid_y + 1.2, z_kc - 0.08, 1.2, mid_y + 2.1, z_kc - 0.01, "Fence_Metal", bottom_mat="WallSurface_Glass")
    r3.finish()

    _create_portal_quad(
        "PORTAL_01_to_00_front_entry",
        [(-3.1, fy, z0), (-1.7, fy, z0), (-1.7, fy, z0 + 2.30), (-3.1, fy, z0 + 2.30)],
        room_from=1, room_to=0, exterior=True, collection=col_portals,
    )
    _create_portal_quad(
        "PORTAL_01_to_02_foyer_living",
        [(-0.5, fy + 1.2, z0), (-0.5, fy + 3.4, z0), (-0.5, fy + 3.4, z0 + 2.35), (-0.5, fy + 1.2, z0 + 2.35)],
        room_from=1, room_to=2, exterior=False, collection=col_portals,
    )
    _create_portal_quad(
        "PORTAL_02_to_03_dining_kitchen",
        [(0.4, mid_y, z0), (2.4, mid_y, z0), (2.4, mid_y, z0 + 2.25), (0.4, mid_y, z0 + 2.25)],
        room_from=2, room_to=3, exterior=False, collection=col_portals,
    )

    socket_specs = [
        ("SOCKET_interior_lobby_bench_ny_01", "interior_lobby_bench_ny", r1_name, (-2.2, fy + 3.8, z0), 180.0),
        ("SOCKET_interior_unit_table_ny_01", "interior_unit_table_ny", r2_name, (2.2, fy + 6.4, z0), 0.0),
        ("SOCKET_interior_trash_bin_ny_01", "interior_trash_bin_ny", r3_name, (3.8, mid_y + 1.2, z0), 270.0),
        ("SOCKET_interior_mailbox_bank_ny_01", "interior_mailbox_bank_ny", "limbo", (-1.1, -(hd - sw - 0.6), 0.0), 0.0),
        ("SOCKET_streetlight_single_ny_01", "streetlight_single_ny", "limbo", (-24.0, -(hd - 1.1), 0.0), 0.0),
        ("SOCKET_streetlight_single_ny_02", "streetlight_single_ny", "limbo", (24.0, -(hd - 1.1), 0.0), 0.0),
        ("SOCKET_fire_hydrant_ny_01", "fire_hydrant_ny", "limbo", (12.0, -(hd - 1.0), 0.0), 0.0),
        ("SOCKET_tree_street_maple_ny_01", "tree_street_maple_ny", "limbo", (-12.5, -(hd - 6.5), 0.0), 0.0),
        ("SOCKET_tree_street_maple_ny_02", "tree_street_maple_ny", "limbo", (12.5, -(hd - 6.5), 0.0), 0.0),
        ("SOCKET_tree_courtyard_oak_ny_01", "tree_courtyard_oak_ny", "limbo", (-24.0, -4.0, 0.0), 0.0),
        ("SOCKET_tree_courtyard_oak_ny_02", "tree_courtyard_oak_ny", "limbo", (24.0, 4.0, 0.0), 0.0),
    ]
    cam_specs = [
        ("CAM_OVERVIEW_NW", (-95.0, 88.0, 48.0), (0.0, 0.0, 5.0), 26.0),
        ("CAM_OVERVIEW_SE", (95.0, -88.0, 48.0), (0.0, 0.0, 5.0), 26.0),
        ("CAM_CURB_SEAM_0", (20.0, -(hd + 14.0), 5.0), (0.0, south_front_y, 3.0), 28.0),
        ("CAM_CURB_SEAM_1", (-20.0, (hd + 14.0), 5.0), (0.0, north_front_y, 3.0), 28.0),
        ("CAM_PLAZA_ENTRY", (-1.5, -(hd - 1.5), 2.1), (-0.5, south_front_y + 1.0, 2.4), 26.0),
        ("CAM_INT_LOBBY", (-2.4, fy + 0.7, z0 + 1.55), (-0.3, fy + 2.4, z0 + 1.45), 22.0),
        ("CAM_INT_HALL", (0.2, fy + 2.2, z0 + 1.60), (2.2, mid_y - 0.5, z0 + 1.45), 22.0),
        ("CAM_INT_UNIT", (1.6, mid_y + 0.6, z0 + 1.55), (-2.2, back_y - 0.6, z0 + 1.35), 22.0),
    ]
    light_specs = [
        ("QA_Light_Foyer", (-2.4, fy + 2.4, z_c - 0.4), 210.0),
        ("QA_Light_Living", (2.0, fy + 4.8, z_c - 0.4), 320.0),
        ("QA_Light_Kitchen", (0.0, mid_y + 1.6, z_kc - 0.4), 300.0),
    ]
    return socket_specs, cam_specs, light_specs


# --------------------------------------------------------------------------- Archetypes 3-5: Highrise / Cruciform / 6-Story
def _assemble_campus_housing(
    *,
    slot_id: str,
    archetype: str,
    frame: dict[str, Any],
    hero_bldgs: list[dict[str, Any]],
    primary_wall: str,
    accent_wall: str,
    materials: dict[str, Any],
    col_r0,
    col_r1,
    col_r2,
    col_r3,
    col_portals,
) -> tuple[list[tuple[str, str, str, tuple[float, float, float], float]], list[tuple[str, tuple[float, float, float], tuple[float, float, float], float]], list[tuple[str, tuple[float, float, float], float]]]:
    """Campus housing builder keeping `bx_rpt` intact while differentiating `nycha_6story` & `cruciform_slab`."""
    hw = frame["width_m"] * 0.5
    hd = frame["depth_m"] * 0.5
    is_bx_rpt = slot_id == "bx_rpt"
    is_6story = archetype == "nycha_6story"
    is_cruciform = archetype == "cruciform_slab"
    r1_name, r2_name, r3_name = ARCHETYPE_ROOM_NAMES.get(archetype, ("lobby_vestibule", "elevator_corridor", "tower_unit_a"))

    r0 = MeshBuilder(f"{slot_id}_room_00_limbo", col_r0, materials)

    # Watertight full-parcel ground/plaza deck at Z = 0.0 split cleanly around interior bay
    deck_z_bot = -0.35
    if is_6story:
        # 6-story NYCHA campus: landscaped grassy courtyards (`Ground_Grass`) + criss-crossing concrete walkways!
        base_top = "Ground_Grass"
    else:
        base_top = "Ground_Concrete"

    r0.add_box(-hw, -hd, deck_z_bot, hw, -32.0, 0.0, base_top, top_mat=base_top)
    r0.add_box(-hw, -10.0, deck_z_bot, hw, hd, 0.0, base_top, top_mat=base_top)
    r0.add_box(-hw, -32.0, deck_z_bot, -10.0, -10.0, 0.0, base_top, top_mat=base_top)
    r0.add_box(12.0, -32.0, deck_z_bot, hw, -10.0, 0.0, base_top, top_mat=base_top)
    r0.add_box(-10.0, -32.0, deck_z_bot, 12.0, -10.0, -0.05, "WallSurface_Concrete_Plain")

    if is_6story:
        # Perimeter public concrete sidewalks (3.4 m wide) + criss-crossing courtyard concrete pedestrian walkways!
        sw = 3.4
        r0.add_box(-hw, -hd, 0.0, hw, -(hd - sw), 0.03, "Ground_Concrete", top_mat="Ground_Concrete")
        r0.add_box(-hw, hd - sw, 0.0, hw, hd, 0.03, "Ground_Concrete", top_mat="Ground_Concrete")
        r0.add_box(-hw, -(hd - sw), 0.0, -(hw - sw), hd - sw, 0.03, "Ground_Concrete", top_mat="Ground_Concrete")
        r0.add_box(hw - sw, -(hd - sw), 0.0, hw, hd - sw, 0.03, "Ground_Concrete", top_mat="Ground_Concrete")
        # Central north-south & east-west courtyard paths + wide entry apron
        r0.add_box(-4.2, -hd, 0.0, 4.2, -32.0, 0.04, "Ground_Concrete", top_mat="Ground_Concrete")
        r0.add_box(-3.6, -10.0, 0.0, 3.6, hd, 0.04, "Ground_Concrete", top_mat="Ground_Concrete")
        r0.add_box(-hw, -4.0, 0.0, hw, 4.0, 0.04, "Ground_Concrete", top_mat="Ground_Concrete")
    elif is_cruciform:
        # Mixed community plaza + grassy courtyard turf lawns flanking east & west wings
        r0.add_box(-hw + 4.5, -24.0, 0.0, -24.0, 26.0, 0.04, "Ground_Grass", top_mat="Ground_Grass")
        r0.add_box(24.0, -24.0, 0.0, hw - 4.5, 26.0, 0.04, "Ground_Grass", top_mat="Ground_Grass")
        r0.add_box(-4.2, -hd, 0.0, 4.2, -32.0, 0.03, "Ground_Concrete", top_mat="Ground_Concrete")
        r0.add_box(-4.0, 22.0, 0.0, 4.0, hd, 0.03, "Ground_Concrete", top_mat="Ground_Concrete")
    else:
        # Highrise tower (bx_rpt intact!)
        r0.add_box(-4.2, -hd, 0.0, 4.2, -32.0, 0.03, "Ground_Concrete", top_mat="Ground_Concrete")
        r0.add_box(-4.0, 22.0, 0.0, 4.0, hd, 0.03, "Ground_Concrete", top_mat="Ground_Concrete")

    # Entry lobby pavilion / podium housing ROOM_01..ROOM_03
    pod_x0, pod_x1 = (-20.0, 22.0) if is_6story else ((-28.0, 28.0) if is_cruciform else (-36.0, 36.0))
    pod_y0, pod_y1 = -32.0, (-9.0 if is_6story else -6.0)
    pod_h = 19.2 if is_6story else (7.5 if archetype == "highrise_tower" else 7.0)

    door_s0 = -2.0 - pod_x0
    door_s1 = 2.0 - pod_x0
    r0.add_wall_panel(
        pod_x0, pod_y0, pod_x1, pod_y0, 0.0, pod_h, (0.0, -1.0), primary_wall,
        openings=[(door_s0, door_s1, 0.0, 3.2)],
    )
    r0.add_wall_panel(pod_x1, pod_y0, pod_x1, pod_y1, 0.0, pod_h, (1.0, 0.0), primary_wall)
    r0.add_wall_panel(pod_x1, pod_y1, pod_x0, pod_y1, 0.0, pod_h, (0.0, 1.0), primary_wall)
    r0.add_wall_panel(pod_x0, pod_y1, pod_x0, pod_y0, 0.0, pod_h, (-1.0, 0.0), primary_wall)

    if is_6story:
        # Add 6-story upper apartment vertical windows above ground lobby on the walkup entry wing!
        for fl in range(1, 6):
            wz = 4.2 + (fl - 1) * 2.95
            for wx in (-15.5, -10.5, -5.5, 0.0, 5.5, 10.5, 16.0):
                r0.add_vertical_window(wx, pod_y0, wz, 1.30, 1.70, -1.0)

    # Ground-floor lobby curtain glazing flanking open doorway
    for side in (-1.0, 1.0):
        gx0 = 4.6 if side > 0 else -11.4
        gx1 = 11.4 if side > 0 else -4.6
        r0.add_box(gx0, pod_y0 - 0.14, 0.45, gx1, pod_y0, 3.25, "WallSurface_Glass")
        r0.add_box(gx0 - 0.12, pod_y0 - 0.24, 0.28, gx1 + 0.12, pod_y0, 0.45, "WallSurface_Concrete_Plain")
        r0.add_box(gx0 - 0.12, pod_y0 - 0.24, 3.25, gx1 + 0.12, pod_y0, 3.45, "WallSurface_Concrete_Plain")
        for mx in (gx0, gx0 + (gx1 - gx0) * 0.33, gx0 + (gx1 - gx0) * 0.67, gx1):
            r0.add_box(mx - 0.06, pod_y0 - 0.20, 0.45, mx + 0.06, pod_y0, 3.25, "Fence_Metal")

    # Clean windowless masonry entrance piers & cantilevered concrete canopy
    r0.add_box(-4.4, -32.65, 0.0, -2.15, -32.0, 4.35, primary_wall, top_mat="WallSurface_Concrete_Plain")
    r0.add_box(2.15, -32.65, 0.0, 4.4, -32.0, 4.35, primary_wall, top_mat="WallSurface_Concrete_Plain")
    r0.add_box(-5.2, -35.6, 3.38, 5.2, -32.0, 3.82, "WallSurface_Concrete_Plain", top_mat="RoofSurface_Tar")
    r0.add_box(-5.35, -35.75, 3.74, 5.35, -32.0, 3.92, "Fence_Metal")
    for cx_col in (-4.6, 4.6):
        r0.add_box(cx_col - 0.24, -35.25, 0.0, cx_col + 0.24, -34.75, 0.42, "WallSurface_Concrete_Plain")
        r0.add_box(cx_col - 0.12, -35.12, 0.42, cx_col + 0.12, -34.88, 3.38, "Fence_Metal")

    # Roof deck, optional green terrace, and parapet coping
    r0.add_quad((pod_x0, pod_y0, pod_h), (pod_x1, pod_y0, pod_h), (pod_x1, pod_y1, pod_h), (pod_x0, pod_y1, pod_h), "RoofSurface_Tar")
    if not is_6story:
        r0.add_box(pod_x0 + 3.0, pod_y0 + 3.0, pod_h, -15.0, pod_y1 - 3.0, pod_h + 0.18, "RoofSurface_Green", top_mat="RoofSurface_Green")
        r0.add_box(15.0, pod_y0 + 3.0, pod_h, pod_x1 - 3.0, pod_y1 - 3.0, pod_h + 0.18, "RoofSurface_Green", top_mat="RoofSurface_Green")
    par_t, par_h = 0.40, 0.85
    r0.add_box(pod_x0, pod_y0, pod_h, pod_x1, pod_y0 + par_t, pod_h + par_h, primary_wall, top_mat="WallSurface_Concrete_Plain")
    r0.add_box(pod_x0, pod_y1 - par_t, pod_h, pod_x1, pod_y1, pod_h + par_h, primary_wall, top_mat="WallSurface_Concrete_Plain")
    r0.add_box(pod_x0, pod_y0 + par_t, pod_h, pod_x0 + par_t, pod_y1 - par_t, pod_h + par_h, primary_wall, top_mat="WallSurface_Concrete_Plain")
    r0.add_box(pod_x1 - par_t, pod_y0 + par_t, pod_h, pod_x1, pod_y1 - par_t, pod_h + par_h, primary_wall, top_mat="WallSurface_Concrete_Plain")

    # Real NYC GIS hero buildings (clamped to authentic 6-story walkup scale for `nycha_6story`, intact for `bx_rpt`!)
    int_guard = (-11.5, -45.0, 13.5, -9.0)
    for b_idx, hb in enumerate(hero_bldgs):
        bx0, by0, bx1, by1 = hb["bbox"]
        overlaps_interior = not (bx1 < int_guard[0] or bx0 > int_guard[2] or by1 < int_guard[1] or by0 > int_guard[3])
        if is_6story:
            # 6-story red/tan brick walkups sit around the landscaped grassy courtyard — skip overlaps on entry wing
            if overlaps_interior:
                continue
            hb_use = {**hb, "height_m": min(22.5, max(16.5, hb["height_m"]))}
            z_start = 0.0
        else:
            z_start = pod_h if overlaps_interior else 0.0
            if overlaps_interior and hb["height_m"] <= pod_h + 7.5:
                continue
            hb_use = hb

        if is_bx_rpt:
            w_mat = "WallSurface_BrownBrick_Plain"
            a_mat = "WallSurface_Concrete_Plain"
        else:
            w_mat = primary_wall if (b_idx % 2 == 0) else accent_wall
            a_mat = "WallSurface_Concrete_Plain"
        _add_detailed_gis_building(
            r0, hb_use, z_base=z_start, wall_mat=w_mat, accent_mat=a_mat, archetype=archetype, is_bx_rpt=is_bx_rpt,
        )

    # Raised masonry planters & steps flanking front walkway
    for side in (-1.0, 1.0):
        px_in = 5.4 if side > 0 else -14.8
        px_out = 14.8 if side > 0 else -5.4
        r0.add_box(px_in, -41.5, 0.0, px_out, -37.2, 0.68, primary_wall, top_mat="WallSurface_Concrete_Plain")
        r0.add_box(px_in + 0.35, -41.15, 0.62, px_out - 0.35, -37.55, 0.72, "Ground_Grass", top_mat="Ground_Grass")
        if not is_6story:
            tx0 = 16.5 if side > 0 else -24.5
            tx1 = 24.5 if side > 0 else -16.5
            r0.add_box(tx0, -39.5, 0.0, tx1, -34.0, 0.45, "WallSurface_Concrete_Plain", top_mat="Ground_Concrete")
            for st in range(3):
                r0.add_box(tx0 + 1.5, -40.7 + st * 0.40, 0.0, tx1 - 1.5, -40.3 + st * 0.40, 0.15 * (st + 1), "WallSurface_Concrete_Plain")
            for rx_h in (tx0 + 1.55, tx1 - 1.55):
                r0.add_box(rx_h - 0.04, -40.8, 0.0, rx_h + 0.04, -40.72, 0.92, "Fence_Metal")
                r0.add_box(rx_h - 0.04, -39.5, 0.45, rx_h + 0.04, -39.42, 1.35, "Fence_Metal")
                r0.add_box(rx_h - 0.035, -40.8, 0.90, rx_h + 0.035, -39.42, 0.96, "Fence_Metal")

    # Perimeter fencing: low 0.95 m park-style hoop border for `nycha_6story` grassy courtyards; full wrought-iron picket fence for highrise/cruciform!
    fx, fy = hw - (3.4 if is_6story else 0.85), hd - (3.4 if is_6story else 0.85)
    gate_hw = 4.2 if is_6story else 3.2
    f_h = 0.98 if is_6story else 1.85
    k_h = 0.22 if is_6story else 0.42
    r0.add_wrought_iron_fence_run(-fx, -fy, -gate_hw - 0.45, -fy, knee_h=k_h, fence_h=f_h, picket_spacing=0.34 if is_6story else 0.30)
    r0.add_wrought_iron_fence_run(gate_hw + 0.45, -fy, fx, -fy, knee_h=k_h, fence_h=f_h, picket_spacing=0.34 if is_6story else 0.30)
    r0.add_wrought_iron_fence_run(-fx, fy, -gate_hw - 0.45, fy, knee_h=k_h, fence_h=f_h, picket_spacing=0.38)
    r0.add_wrought_iron_fence_run(gate_hw + 0.45, fy, fx, fy, knee_h=k_h, fence_h=f_h, picket_spacing=0.38)
    r0.add_wrought_iron_fence_run(-fx, -fy, -fx, fy, knee_h=k_h, fence_h=f_h, picket_spacing=0.42)
    r0.add_wrought_iron_fence_run(fx, -fy, fx, fy, knee_h=k_h, fence_h=f_h, picket_spacing=0.42)

    if not is_6story:
        for gy, inward_dir in ((-fy, 1.0), (fy, -1.0)):
            for gx in (-gate_hw - 0.45, gate_hw + 0.45):
                r0.add_box(gx - 0.42, gy - 0.42, 0.0, gx + 0.42, gy + 0.42, 2.20, primary_wall, top_mat="WallSurface_Concrete_Plain")
                r0.add_box(gx - 0.48, gy - 0.48, 2.20, gx + 0.48, gy + 0.48, 2.34, "WallSurface_Concrete_Plain")
                ly0 = gy + inward_dir * 0.45
                ly1 = gy + inward_dir * 2.45
                y_lo, y_hi = min(ly0, ly1), max(ly0, ly1)
                r0.add_box(gx - 0.04, y_lo, 0.25, gx + 0.04, y_hi, 0.31, "Fence_Metal")
                r0.add_box(gx - 0.04, y_lo, 1.80, gx + 0.04, y_hi, 1.86, "Fence_Metal")
                for k in range(6):
                    py_b = y_lo + (y_hi - y_lo) * (k / 5.0)
                    r0.add_box(gx - 0.03, py_b - 0.03, 0.25, gx + 0.03, py_b + 0.03, 1.92, "Fence_Metal")

    r0.finish()

    # -------------------------------------------------------------------------
    # Distinct Walk-In Interiors per Campus Archetype (highrise vs cruciform vs 6-story!)
    # -------------------------------------------------------------------------
    # --- ROOM_01 ---
    r1 = MeshBuilder(f"{slot_id}_room_01_{r1_name}", col_r1, materials)
    r1_x0, r1_x1 = (-7.5, 7.5) if is_6story else ((-9.0, 9.0) if is_cruciform else (-10.0, 10.0))
    r1_y0, r1_y1 = -32.0, (-23.5 if is_6story else -22.0)
    r1_h = 3.25 if is_6story else (3.55 if is_cruciform else 3.80)
    r1.add_quad((r1_x0, r1_y0, 0.0), (r1_x1, r1_y0, 0.0), (r1_x1, r1_y1, 0.0), (r1_x0, r1_y1, 0.0), "Interior_Tile")
    r1.add_quad((r1_x0, r1_y1, r1_h), (r1_x1, r1_y1, r1_h), (r1_x1, r1_y0, r1_h), (r1_x0, r1_y0, r1_h), "Interior_Ceiling")
    r1.add_wall_panel(r1_x0, r1_y0, r1_x1, r1_y0, 0.0, 1.25, (0.0, 1.0), "Interior_Tile", openings=[(-2.0 - r1_x0, 2.0 - r1_x0, 0.0, 1.25)])
    r1.add_wall_panel(r1_x0, r1_y0, r1_x1, r1_y0, 1.25, r1_h, (0.0, 1.0), "Interior_Plaster", openings=[(-2.0 - r1_x0, 2.0 - r1_x0, 1.25, 3.2)])
    r1.add_wall_panel(r1_x1, r1_y1, r1_x0, r1_y1, 0.0, 1.25, (0.0, -1.0), "Interior_Tile", openings=[(r1_x1 - (-1.0), r1_x1 - (-4.0), 0.0, 1.25)])
    r1.add_wall_panel(r1_x1, r1_y1, r1_x0, r1_y1, 1.25, r1_h, (0.0, -1.0), "Interior_Plaster", openings=[(r1_x1 - (-1.0), r1_x1 - (-4.0), 1.25, 2.8)])
    r1.add_wall_panel(r1_x0, r1_y1, r1_x0, r1_y0, 0.0, 1.25, (1.0, 0.0), "Interior_Tile")
    r1.add_wall_panel(r1_x0, r1_y1, r1_x0, r1_y0, 1.25, r1_h, (1.0, 0.0), "Interior_Plaster")
    r1.add_wall_panel(r1_x1, r1_y0, r1_x1, r1_y1, 0.0, 1.25, (-1.0, 0.0), "Interior_Tile")
    r1.add_wall_panel(r1_x1, r1_y0, r1_x1, r1_y1, 1.25, r1_h, (-1.0, 0.0), "Interior_Plaster")

    # Baseboards & door surround frame
    r1.add_box(r1_x0 + 0.02, r1_y0 + 0.02, 0.0, r1_x0 + 0.12, r1_y1 - 0.02, 0.14, "WallSurface_Concrete_Plain")
    r1.add_box(r1_x1 - 0.12, r1_y0 + 0.02, 0.0, r1_x1 - 0.02, r1_y1 - 0.02, 0.14, "WallSurface_Concrete_Plain")
    r1.add_box(-2.14, r1_y0 + 0.04, 0.0, -2.02, r1_y0 + 0.18, 3.22, "Fence_Metal")
    r1.add_box(2.02, r1_y0 + 0.04, 0.0, 2.14, r1_y0 + 0.18, 3.22, "Fence_Metal")
    r1.add_box(-2.14, r1_y0 + 0.04, 3.20, 2.14, r1_y0 + 0.18, 3.30, "Fence_Metal")

    if is_6story:
        # 6-story walkup: compact recessed wall mailbox wall, interior brick accent column & twin light panels
        r1.add_box(r1_x1 - 0.32, -29.8, 0.70, r1_x1 - 0.02, -26.2, 2.05, "Fence_Metal")
        r1.add_box(2.2, -27.5, 0.0, 2.85, -26.85, r1_h, "WallSurface_Brick_Plain")
        r1.add_box(-4.8, -28.0, r1_h - 0.09, -2.8, -26.8, r1_h - 0.01, "Fence_Metal", bottom_mat="WallSurface_Glass")
        r1.add_box(2.8, -28.0, r1_h - 0.09, 4.8, -26.8, r1_h - 0.01, "Fence_Metal", bottom_mat="WallSurface_Glass")
    elif is_cruciform:
        # Mid-rise cruciform: glazed vestibule windbreak wings, L-shaped guard desk & 3 ceiling troffers
        r1.add_box(-5.5, -29.2, 0.0, -2.4, -29.06, 2.65, "WallSurface_Glass")
        r1.add_box(2.4, -29.2, 0.0, 5.5, -29.06, 2.65, "WallSurface_Glass")
        r1.add_box(2.8, -26.2, 0.0, 6.8, -24.6, 1.08, "WallSurface_Concrete_Plain", top_mat="Interior_Tile")
        r1.add_box(6.0, -24.6, 0.0, 6.8, -22.8, 1.08, "WallSurface_Concrete_Plain", top_mat="Interior_Tile")
        for lx in (-4.8, 0.0, 4.8):
            r1.add_box(lx - 1.0, -27.2, r1_h - 0.09, lx + 1.0, -26.2, r1_h - 0.01, "Fence_Metal", bottom_mat="WallSurface_Glass")
    else:
        # Highrise tower (`bx_rpt` intact!)
        r1.add_box(-9.98, -31.98, 1.22, -9.90, -22.02, 1.29, "WallSurface_Concrete_Plain")
        r1.add_box(9.90, -31.98, 1.22, 9.98, -22.02, 1.29, "WallSurface_Concrete_Plain")
        for lx in (-5.0, 0.0, 5.0):
            r1.add_box(lx - 1.1, -27.6, 3.70, lx + 1.1, -26.4, 3.79, "Fence_Metal", bottom_mat="WallSurface_Glass")
        r1.add_box(3.4, -26.6, 0.0, 7.6, -24.8, 1.08, "WallSurface_Concrete_Plain")
        r1.add_box(3.3, -26.7, 1.08, 7.7, -24.7, 1.15, "Interior_Tile")
        r1.add_box(3.5, -26.55, 1.15, 7.5, -26.47, 2.25, "WallSurface_Glass")
        for sx in (3.5, 5.5, 7.5):
            r1.add_box(sx - 0.05, -26.58, 1.15, sx + 0.05, -26.44, 2.30, "Fence_Metal")
        r1.add_box(3.45, -26.58, 2.24, 7.55, -26.44, 2.32, "Fence_Metal")
        r1.add_box(9.65, -29.8, 0.75, 9.96, -26.8, 2.05, "Fence_Metal")
    r1.finish()

    # --- ROOM_02 ---
    r2 = MeshBuilder(f"{slot_id}_room_02_{r2_name}", col_r2, materials)
    r2_x0 = -7.5 if is_6story else (-9.0 if is_cruciform else -10.0)
    r2_y0 = r1_y1
    r2_y1 = -10.5 if is_6story else -10.0
    r2_h = 3.15 if is_6story else (3.40 if is_cruciform else 3.60)
    r2.add_quad((r2_x0, r2_y0, 0.0), (1.0, r2_y0, 0.0), (1.0, r2_y1, 0.0), (r2_x0, r2_y1, 0.0), "Interior_Tile")
    r2.add_quad((r2_x0, r2_y1, r2_h), (1.0, r2_y1, r2_h), (1.0, r2_y0, r2_h), (r2_x0, r2_y0, r2_h), "Interior_Ceiling")
    r2.add_wall_panel(r2_x0, r2_y0, 1.0, r2_y0, 0.0, 1.25, (0.0, 1.0), "Interior_Tile", openings=[(-4.0 - r2_x0, -1.0 - r2_x0, 0.0, 1.25)])
    r2.add_wall_panel(r2_x0, r2_y0, 1.0, r2_y0, 1.25, r2_h, (0.0, 1.0), "Interior_Plaster", openings=[(-4.0 - r2_x0, -1.0 - r2_x0, 1.25, 2.8)])
    r2.add_wall_panel(1.0, r2_y0, 1.0, r2_y1, 0.0, 1.25, (-1.0, 0.0), "Interior_Tile", openings=[(-17.2 - r2_y0, -15.0 - r2_y0, 0.0, 1.25)])
    r2.add_wall_panel(1.0, r2_y0, 1.0, r2_y1, 1.25, r2_h, (-1.0, 0.0), "Interior_Plaster", openings=[(-17.2 - r2_y0, -15.0 - r2_y0, 1.25, 2.6)])
    r2.add_wall_panel(1.0, r2_y1, r2_x0, r2_y1, 0.0, 1.25, (0.0, -1.0), "Interior_Tile")
    r2.add_wall_panel(1.0, r2_y1, r2_x0, r2_y1, 1.25, r2_h, (0.0, -1.0), "Interior_Plaster")
    r2.add_wall_panel(r2_x0, r2_y1, r2_x0, r2_y0, 0.0, 1.25, (1.0, 0.0), "Interior_Tile")
    r2.add_wall_panel(r2_x0, r2_y1, r2_x0, r2_y0, 1.25, r2_h, (1.0, 0.0), "Interior_Plaster")

    elev_ys = (-16.8,) if is_6story else (-18.4, -14.2)
    for ey_c in elev_ys:
        r2.add_box(r2_x0 + 0.04, ey_c - 1.25, 0.0, r2_x0 + 0.20, ey_c + 1.25, 2.48, "Fence_Metal")
        r2.add_box(r2_x0 + 0.18, ey_c - 1.05, 0.0, r2_x0 + 0.24, ey_c - 0.03, 2.34, "WallSurface_Concrete_Plain")
        r2.add_box(r2_x0 + 0.18, ey_c + 0.03, 0.0, r2_x0 + 0.24, ey_c + 1.05, 2.34, "WallSurface_Concrete_Plain")
        r2.add_box(r2_x0 + 0.14, ey_c - 0.35, 2.58, r2_x0 + 0.24, ey_c + 0.35, 2.78, "WallSurface_Glass")
    if is_cruciform:
        # Built-in incinerator/trash-chute closet alcove on north-west corner
        r2.add_box(r2_x0 + 0.04, r2_y1 - 2.2, 0.0, r2_x0 + 1.6, r2_y1 - 0.04, r2_h, "Interior_Plaster")
        r2.add_box(r2_x0 + 1.56, r2_y1 - 1.6, 0.0, r2_x0 + 1.64, r2_y1 - 0.6, 2.15, "Fence_Metal")
    r2.add_box(r2_x0 + 0.08, -16.45, 1.05, r2_x0 + 0.18, -16.15, 1.38, "Fence_Metal")
    n_stairs = 7 if is_6story else 6
    for st in range(n_stairs):
        r2.add_box(-6.4 + st * 0.38, r2_y1 - 1.8, 0.0, -6.02 + st * 0.38, r2_y1 - 0.08, 0.18 * (st + 1), "WallSurface_Concrete_Plain")
    r2.add_box(-6.45, r2_y1 - 1.85, 0.0, -6.37, r2_y1 - 1.77, 0.96, "Fence_Metal")
    r2.add_box(-6.45 + n_stairs * 0.38, r2_y1 - 1.85, 0.18 * n_stairs, -6.37 + n_stairs * 0.38, r2_y1 - 1.77, 0.18 * n_stairs + 0.94, "Fence_Metal")
    r2.add_box(-6.45, r2_y1 - 1.85, 1.00, -6.37 + n_stairs * 0.38, r2_y1 - 1.77, 1.06, "Fence_Metal")
    for cy_l in (-18.5, -13.5):
        r2.add_box(-5.2, cy_l - 0.55, r2_h - 0.09, -2.6, cy_l + 0.55, r2_h - 0.01, "Fence_Metal", bottom_mat="WallSurface_Glass")
    r2.finish()

    # --- ROOM_03 ---
    r3 = MeshBuilder(f"{slot_id}_room_03_{r3_name}", col_r3, materials)
    r3_x1 = 9.5 if is_6story else (11.0 if is_cruciform else 12.0)
    r3_h = 3.10 if is_6story else (3.25 if is_cruciform else 3.40)
    r3.add_quad((1.0, r2_y0, 0.0), (r3_x1, r2_y0, 0.0), (r3_x1, r2_y1, 0.0), (1.0, r2_y1, 0.0), "Interior_Tile")
    r3.add_quad((1.0, r2_y1, r3_h), (r3_x1, r2_y1, r3_h), (r3_x1, r2_y0, r3_h), (1.0, r2_y0, r3_h), "Interior_Ceiling")
    r3.add_wall_panel(1.0, r2_y1, 1.0, r2_y0, 0.0, r3_h, (1.0, 0.0), "Interior_Plaster", openings=[(r2_y1 - (-15.0), r2_y1 - (-17.2), 0.0, 2.6)])
    r3.add_wall_panel(1.0, r2_y0, r3_x1, r2_y0, 0.0, r3_h, (0.0, 1.0), "Interior_Plaster")
    r3.add_wall_panel(r3_x1, r2_y0, r3_x1, r2_y1, 0.0, r3_h, (-1.0, 0.0), "Interior_Plaster")
    r3.add_wall_panel(r3_x1, r2_y1, 1.0, r2_y1, 0.0, r3_h, (0.0, -1.0), "Interior_Plaster")
    r3.add_box(1.02, r2_y0 + 0.02, 0.0, r3_x1 - 0.02, r2_y0 + 0.12, 0.14, "WallSurface_Concrete_Plain")
    r3.add_box(r3_x1 - 0.12, r2_y0 + 0.02, 0.0, r3_x1 - 0.02, r2_y1 - 0.02, 0.14, "WallSurface_Concrete_Plain")
    r3.add_box(1.02, r2_y1 - 0.12, 0.0, r3_x1 - 0.02, r2_y1 - 0.02, 0.14, "WallSurface_Concrete_Plain")

    # Kitchen counter, backsplash & upper cabinets
    r3.add_box(r3_x1 - 4.6, r2_y1 - 1.9, 0.0, r3_x1 - 0.15, r2_y1 - 0.12, 0.88, "Interior_Plaster")
    r3.add_box(r3_x1 - 4.65, r2_y1 - 1.96, 0.88, r3_x1 - 0.10, r2_y1 - 0.12, 0.94, "WallSurface_Concrete_Plain")
    r3.add_box(r3_x1 - 4.6, r2_y1 - 0.22, 0.94, r3_x1 - 0.15, r2_y1 - 0.12, 1.56, "Interior_Tile")
    r3.add_box(r3_x1 - 4.6, r2_y1 - 0.62, 1.56, r3_x1 - 0.15, r2_y1 - 0.12, 2.48, "Interior_Plaster")
    if is_6story:
        # Hallway entry partition divider & radiator cover under double windows
        r3.add_box(3.4, r2_y0 + 0.04, 0.0, 3.65, -18.2, r3_h, "Interior_Plaster")
        r3.add_box(r3_x1 - 0.55, -18.0, 0.0, r3_x1 - 0.06, -14.2, 0.78, "WallSurface_Concrete_Plain")
    elif is_cruciform:
        # Dining peninsula counter & dual-aspect corner windows
        r3.add_box(r3_x1 - 4.6, r2_y1 - 4.2, 0.0, r3_x1 - 3.8, r2_y1 - 1.9, 0.92, "Interior_Plaster", top_mat="WallSurface_Concrete_Plain")
        r3.add_box(3.0, r2_y0 + 0.04, 1.0, 6.2, r2_y0 + 0.16, 2.55, "WallSurface_Glass")

    # East framed window
    r3.add_box(r3_x1 - 0.22, -18.2, 0.92, r3_x1 - 0.04, -13.8, 1.02, "WallSurface_Concrete_Plain")
    r3.add_box(r3_x1 - 0.16, -18.1, 1.02, r3_x1 - 0.04, -13.9, 2.58, "WallSurface_Glass")
    for wy in (-18.1, -16.0, -13.9):
        r3.add_box(r3_x1 - 0.20, wy - 0.06, 1.02, r3_x1 - 0.04, wy + 0.06, 2.60, "Fence_Metal")
    r3.add_box(r3_x1 - 0.20, -18.16, 2.54, r3_x1 - 0.04, -13.84, 2.64, "Fence_Metal")
    r3.add_box(4.6, -17.0, r3_h - 0.10, 7.2, -15.0, r3_h - 0.01, "Fence_Metal", bottom_mat="WallSurface_Glass")
    r3.finish()

    # Exact 4-vertex portals
    _create_portal_quad(
        "PORTAL_01_to_00_front_entry",
        [(-2.0, -32.0, 0.0), (2.0, -32.0, 0.0), (2.0, -32.0, 3.2), (-2.0, -32.0, 3.2)],
        room_from=1, room_to=0, exterior=True, collection=col_portals,
    )
    _create_portal_quad(
        "PORTAL_01_to_02_lobby_hall",
        [(-4.0, r1_y1, 0.0), (-1.0, r1_y1, 0.0), (-1.0, r1_y1, 2.8), (-4.0, r1_y1, 2.8)],
        room_from=1, room_to=2, exterior=False, collection=col_portals,
    )
    _create_portal_quad(
        "PORTAL_02_to_03_hall_unit",
        [(1.0, -17.2, 0.0), (1.0, -15.0, 0.0), (1.0, -15.0, 2.6), (1.0, -17.2, 2.6)],
        room_from=2, room_to=3, exterior=False, collection=col_portals,
    )

    socket_specs = [
        ("SOCKET_interior_lobby_bench_ny_01", "interior_lobby_bench_ny", r1_name, (r1_x0 + 2.2, -27.2, 0.0), 90.0),
        ("SOCKET_interior_mailbox_bank_ny_01", "interior_mailbox_bank_ny", r1_name, (r1_x1 - 0.8, -28.3, 0.0), 270.0),
        ("SOCKET_interior_trash_bin_ny_01", "interior_trash_bin_ny", r2_name, (r2_x0 + 1.2, r2_y1 - 1.5, 0.0), 180.0),
        ("SOCKET_interior_unit_table_ny_01", "interior_unit_table_ny", r3_name, (5.5, -17.5, 0.0), 0.0),
        ("SOCKET_courtyard_light_ny_01", "courtyard_light_ny", "limbo", (-15.5, -42.2, 0.0), 0.0),
        ("SOCKET_courtyard_light_ny_02", "courtyard_light_ny", "limbo", (15.5, -42.2, 0.0), 0.0),
        ("SOCKET_bench_courtyard_ny_01", "bench_courtyard_ny", "limbo", (-19.5, -36.5, 0.0 if is_6story else 0.45), 0.0),
        ("SOCKET_bench_courtyard_ny_02", "bench_courtyard_ny", "limbo", (19.5, -36.5, 0.0 if is_6story else 0.45), 0.0),
        ("SOCKET_trash_bin_street_ny_01", "trash_bin_street_ny", "limbo", (-5.8, -43.5, 0.0), 0.0),
        ("SOCKET_trash_bin_street_ny_02", "trash_bin_street_ny", "limbo", (5.8, -43.5, 0.0), 0.0),
        ("SOCKET_fire_hydrant_ny_01", "fire_hydrant_ny", "limbo", (11.5, -(hd - 1.2), 0.0), 0.0),
        ("SOCKET_tree_courtyard_oak_ny_01", "tree_courtyard_oak_ny", "limbo", (-min(32.0, hw - 8.0), -39.5, 0.0), 0.0),
        ("SOCKET_tree_courtyard_oak_ny_02", "tree_courtyard_oak_ny", "limbo", (min(32.0, hw - 8.0), -39.5, 0.0), 0.0),
        ("SOCKET_tree_street_maple_ny_01", "tree_street_maple_ny", "limbo", (-min(28.0, hw - 9.0), fy - 4.0, 0.0), 0.0),
        ("SOCKET_tree_street_maple_ny_02", "tree_street_maple_ny", "limbo", (min(28.0, hw - 9.0), fy - 4.0, 0.0), 0.0),
    ]
    max_z_vis = 22.5 if is_6story else max([b["height_m"] for b in hero_bldgs], default=45.0)
    cam_z = max(65.0, min(122.0, max_z_vis * 1.18))
    cam_specs = [
        ("CAM_OVERVIEW_NW", (-134.0, 124.0, cam_z), (0.0, 4.0, min(42.0, max_z_vis * 0.42)), 24.0),
        ("CAM_OVERVIEW_SE", (134.0, -124.0, cam_z), (0.0, 4.0, min(42.0, max_z_vis * 0.42)), 24.0),
        ("CAM_CURB_SEAM_0", (17.0, -(hd + 17.0), 5.2), (0.0, -hd, 0.5), 32.0),
        ("CAM_CURB_SEAM_1", (-17.0, (hd + 17.0), 5.2), (0.0, hd, 0.5), 32.0),
        ("CAM_PLAZA_ENTRY", (0.0, -44.2, 2.1), (0.0, -30.0, 2.0), 26.0),
        ("CAM_INT_LOBBY", (-1.0, -31.2, 1.8), (1.2, -23.5, 1.45), 22.0),
        ("CAM_INT_HALL", (r2_x0 + 2.2, -18.8, 1.75), (1.0, -15.8, 1.45), 24.0),
        ("CAM_INT_UNIT", (2.2, -16.1, 1.75), (r3_x1 - 1.5, -13.5, 1.45), 24.0),
    ]
    light_specs = [
        ("QA_Light_Lobby_A", (-3.2, -27.5, r1_h - 0.5), 320.0),
        ("QA_Light_Lobby_B", (3.2, -27.5, r1_h - 0.5), 320.0),
        ("QA_Light_Hall", (-3.5, -16.0, r2_h - 0.4), 340.0),
        ("QA_Light_Unit", (5.5, -16.0, r3_h - 0.4), 340.0),
    ]
    return socket_specs, cam_specs, light_specs


def build_slot_blend(args: argparse.Namespace) -> tuple[Path, Path | None]:
    slots_doc = json.loads(args.slots_manifest.read_text(encoding="utf-8"))
    slot = next((s for s in slots_doc if str(s.get("slot_id")) == args.slot), None)
    if slot is None:
        raise KeyError(f"Slot {args.slot!r} not found in {args.slots_manifest}")

    frame = compute_slot_frame(slot)
    slot_id = frame["slot_id"]
    archetype = frame["archetype"]

    slice_root = REPO_ROOT / "preview" / "master_ir" / f"{slot_id}_slice"
    base_glb = args.base_glb or (slice_root / "base_world" / f"{slot_id}_base_hd.glb")
    base_manifest_p = base_glb.parent / "slice_manifest.json"
    bounds_glb = args.bounds_glb or (slice_root / f"slot_{slot_id}_proc" / "slot_bounds.glb")

    default_pbr = slice_root / "base_world" / "pbr"
    if not default_pbr.is_dir():
        default_pbr = REPO_ROOT / "preview" / "master_ir" / "bx_rpt_slice" / "base_world" / "pbr"
    pbr_dir = args.pbr_dir or default_pbr

    out_blend = args.out_blend or (REPO_ROOT / "builds" / slot_id / f"{slot_id}_slot_final.blend")
    out_blend.parent.mkdir(parents=True, exist_ok=True)

    prop_map = json.loads((REPO_ROOT / "targets" / "fivem_gtav" / "prop_map.json").read_text(encoding="utf-8"))
    valid_sockets = set((prop_map.get("sockets") or {}).keys())

    hero_bldgs, surround_ctx = load_real_gis_hero_cluster(slot_id, archetype, frame, args.refs_root)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0

    scene["nyc_slot_id"] = slot_id
    scene["nyc_archetype"] = archetype
    scene["nyc_centroid_x"] = frame["centroid_x"]
    scene["nyc_centroid_y"] = frame["centroid_y"]
    scene["nyc_pad_z"] = frame["pad_z"]
    scene["nyc_heading_deg"] = frame["heading_deg"]
    scene["nyc_width_m"] = frame["width_m"]
    scene["nyc_depth_m"] = frame["depth_m"]
    scene["nyc_streaming_radius_m"] = frame["streaming_radius_m"]
    scene["nyc_pbr_dir"] = str(pbr_dir)

    r1_name, r2_name, r3_name = ARCHETYPE_ROOM_NAMES.get(archetype, ("lobby_vestibule", "elevator_corridor", "tower_unit_a"))
    primary_wall, accent_wall = SLOT_MASONRY_STYLE.get(slot_id, ("WallSurface_Brick_Plain", "WallSurface_Concrete_Plain"))

    col_surround = _ensure_collection("BASE_WORLD_SURROUND")
    col_guides = _ensure_collection("SLOT_GUIDES")
    col_export = _ensure_collection("SLOT_MLO_EXPORT")
    col_r0 = _ensure_collection("ROOM_00_limbo", col_export)
    col_r1 = _ensure_collection(f"ROOM_01_{r1_name}", col_export)
    col_r2 = _ensure_collection(f"ROOM_02_{r2_name}", col_export)
    col_r3 = _ensure_collection(f"ROOM_03_{r3_name}", col_export)
    col_portals = _ensure_collection("PORTALS", col_export)
    col_sockets = _ensure_collection("PROP_SOCKETS", col_export)
    col_qa = _ensure_collection("QA_CAMERAS")

    materials = {m: _build_pbr_material(m, pbr_dir) for m in CANONICAL_MATERIALS}

    # 1. BASE_WORLD_SURROUND (locked reference or watertight local street+outer-ground collar)
    if base_glb.is_file():
        slice_origin = [frame["centroid_x"], frame["centroid_y"], 0.0]
        if base_manifest_p.is_file():
            bman = json.loads(base_manifest_p.read_text(encoding="utf-8"))
            if bman.get("world_origin"):
                slice_origin = [float(v) for v in bman["world_origin"]]
        shift_surround = (
            slice_origin[0] - frame["centroid_x"],
            slice_origin[1] - frame["centroid_y"],
            slice_origin[2] - frame["pad_z"],
        )
        mat_surround = Matrix.Rotation(-frame["heading_rad"], 4, "Z") @ Matrix.Translation(shift_surround)
        surround_objs = _import_glb_into_collection(
            base_glb, col_surround, mat_surround, lock_transforms=True, name_prefix="SURROUND_"
        )
        _bind_surround_materials(surround_objs, materials)
    else:
        _build_local_surround_collar(col_surround, frame, surround_ctx, materials)

    # 2. SLOT_GUIDES (non-export slot_bounds.glb + CURB_ENTRY_0/1)
    if bounds_glb.is_file():
        mat_bounds = Matrix.Rotation(-frame["heading_rad"], 4, "Z") @ Matrix.Translation((0.0, 0.0, -frame["pad_z"]))
        guide_objs = _import_glb_into_collection(
            bounds_glb, col_guides, mat_bounds, lock_transforms=False, name_prefix="GUIDE_"
        )
        for go in guide_objs:
            go.display_type = "WIRE"
            go.hide_render = True
    for idx, pt in enumerate(frame["curb_entries_local"]):
        emp = bpy.data.objects.new(f"CURB_ENTRY_{idx}", None)
        emp.empty_display_type = "PLAIN_AXES"
        emp.empty_display_size = 2.0
        emp.location = pt
        emp["curb_entry_index"] = idx
        col_guides.objects.link(emp)

    # 3. Dispatch to dedicated archetype generator!
    if archetype == "brownstone_walkup":
        socket_specs, cam_specs, light_specs = _assemble_brownstone_walkup(
            slot_id=slot_id, frame=frame, materials=materials,
            col_r0=col_r0, col_r1=col_r1, col_r2=col_r2, col_r3=col_r3, col_portals=col_portals,
        )
    elif archetype == "canarsie_detached":
        socket_specs, cam_specs, light_specs = _assemble_canarsie_detached(
            slot_id=slot_id, frame=frame, materials=materials,
            col_r0=col_r0, col_r1=col_r1, col_r2=col_r2, col_r3=col_r3, col_portals=col_portals,
        )
    else:
        socket_specs, cam_specs, light_specs = _assemble_campus_housing(
            slot_id=slot_id, archetype=archetype, frame=frame, hero_bldgs=hero_bldgs,
            primary_wall=primary_wall, accent_wall=accent_wall, materials=materials,
            col_r0=col_r0, col_r1=col_r1, col_r2=col_r2, col_r3=col_r3, col_portals=col_portals,
        )

    for s_obj_name, s_type, s_room, s_loc, s_hdg in socket_specs:
        if s_type not in valid_sockets:
            raise ValueError(f"Prop socket {s_type!r} is not mapped in targets/fivem_gtav/prop_map.json")
        _create_prop_socket(s_obj_name, s_type, s_room, s_loc, s_hdg, col_sockets)

    # 4. QA Cameras & Lighting
    _setup_lighting(col_qa, light_specs)
    cameras = [_add_camera(n, loc, tgt, lens, col_qa) for n, loc, tgt, lens in cam_specs]
    scene.camera = cameras[0]

    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))
    print(f"  [SAVED] {out_blend} (GIS hero parts={len(hero_bldgs)}, surround ctx={len(surround_ctx)})")

    pass_dir: Path | None = None
    if not args.skip_render:
        pass_dir = out_blend.parent / "qa_renders" / args.pass_name
        pass_dir.mkdir(parents=True, exist_ok=True)
        scene.render.engine = "BLENDER_EEVEE"
        scene.render.resolution_x = args.width
        scene.render.resolution_y = args.height
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = "PNG"
        if hasattr(scene, "eevee") and hasattr(scene.eevee, "taa_render_samples"):
            scene.eevee.taa_render_samples = args.samples

        render_records = []
        for idx, cam in enumerate(cameras, start=1):
            scene.camera = cam
            fname = f"{idx:02d}_{cam.name}.png"
            scene.render.filepath = str(pass_dir / fname)
            bpy.ops.render.render(write_still=True)
            render_records.append({"camera": cam.name, "file": fname})
            print(f"  [RENDER {idx}/{len(cameras)}] {fname}")

        manifest = {
            "slot_id": slot_id,
            "pass_name": args.pass_name,
            "blend_file": str(out_blend),
            "gis_hero_count": len(hero_bldgs),
            "frame": {
                "archetype": archetype,
                "centroid_x": frame["centroid_x"],
                "centroid_y": frame["centroid_y"],
                "pad_z": frame["pad_z"],
                "heading_deg": frame["heading_deg"],
                "width_m": frame["width_m"],
                "depth_m": frame["depth_m"],
            },
            "renders": render_records,
        }
        (pass_dir / f"{args.pass_name}_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        stitch_pass_sheet(pass_dir)

    return out_blend, pass_dir


def main() -> int:
    args = parse_args()
    if args.stitch_dir is not None:
        stitch_pass_sheet(args.stitch_dir.resolve())
        return 0
    if not IN_BLENDER:
        raise SystemExit(
            "Run inside Blender 5.3: blender --background --python pipeline/scripts/assemble_slot_mlo.py -- --slot bx_rpt\n"
            "Or stitch an existing pass: python pipeline/scripts/assemble_slot_mlo.py --stitch-dir builds/bx_rpt/qa_renders/pass_01"
        )
    build_slot_blend(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
