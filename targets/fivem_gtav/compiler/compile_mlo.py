"""Layer 3 FiveM Gen9 & Gen8 High-Population Modular MLO + Exterior Block Compiler.

Compiles an engine-agnostic Layer 2 Master IR MLO package (`mlo_manifest.json` +
per-room `.glb` meshes + optional separated exterior `HD -> LOD -> SLOD1` city block
chunks + `box_occluders` + `lights_2dfx`) into a standalone, commercially clean
FiveM Gen9/Gen8 resource:
  - Shared parent TXD (`nyc_shared_pbr`) via `gtxd.ymt` `txdRelationships` & `_manifest.ymf`
    `hd_txd_bindings`, shrinking per-slot `.ytd` from ~4.3 MB to < 4 KB (>99.9% VRAM savings).
  - Tight walk-in `CMloArchetypeDef` + `CMloInstanceDef` (<= 65 m streaming radius) with
    axis-aligned non-overlapping interior room AABBs and residential/lobby timecycles.
  - Separated exterior city-block drawables (`HD -> LOD <= 25% -> SLOD1 <= 5%`) with
    `2dfx` `YdrLight` emitters, dynamic breakable curbside props, and skyscraper `CBoxOccluder`s.
  - GTA V surface-material `.ybn` collision with `POLYFLAG_STAIRS`, `POLYFLAG_SHOOT_THROUGH`,
    and `POLYFLAG_NO_CAM_COLLISION` flags (and non-colliding water/pool surfaces).
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import sys
import zlib
from pathlib import Path
from typing import Any

from fivefury import (
    ArchetypeAssetType,
    ArchetypeFlags,
    AssetSet,
    BaseArchetypeDef,
    BoundMaterial,
    BoundMaterialType,
    BoxOccluder,
    BuildContext,
    EntityDef,
    GameTarget,
    Gtxd,
    HdTxdAssetBinding,
    MloArchetype,
    MloInstanceDef,
    MloInteriorFlags,
    PortalFlags,
    Quaternion,
    RoomFlags,
    Vector3,
    Ybn,
    Ymap,
    YmapEntityFlags,
    YmapFlags,
    YmapLodLevel,
    Ytyp,
    build_bound_from_triangles,
    build_ymf_for_ymaps,
    coerce_game_target,
    register_names,
    save_gtxd,
    save_ybn,
    save_ymf,
    save_ytyp,
)
from fivefury.vector import Vector2
from fivefury.ydr import YdrBuild, YdrMaterialInput, YdrMeshInput, save_ydr
import numpy as np
import trimesh

from .grass_batches import GrassSettings, plan_grass_batches, to_fivefury_batches
from .prop_orientation import (
    base_lift_m,
    centered_pivot_xy,
    curb_heading_deg,
    facing_rule,
    front_heading_deg,
    load_orientation,
    orientation_violations,
    panel_pivot_xy,
)

from .compile_fivem import (
    BREAKABLE_CURB_SOCKETS,
    COLLISION_TAG_TO_BOUND_MATERIAL,
    DEFAULT_PROP_MAP_PATH,
    DEFAULT_TEXCONV_PATH,
    HD_LOD_DIST,
    HD_TEXTURE_DIST,
    MATERIAL_TO_COLLISION_TAG,
    MATERIAL_TO_POLYFLAGS,
    MAX_YDR_BYTES,
    MAX_YTD_BYTES,
    NON_COLLIDING_MATERIAL_NAMES,
    ORPHAN_PROP_LOD_DIST,
    POLYFLAG_STAIRS,
    _compile_glb_to_ydr,
    _compile_minimal_override_ytd,
    _compile_pbr_ytd,
    _iter_scene_meshes_yup,
    _resolve_slice_path,
    _sanitize_rage_name,
    _write_fxmanifest,
    gltf_yup_to_gta_zup,
    heading_deg_to_ymap_quat,
    mlo_instance_quat,
)


def _fit_nu_to_world_transform(
    cl: dict[str, Any],
    manifest: dict[str, Any],
    ext_pos_default: list[float],
    ext_hdg_default: float,
) -> tuple[float, float, float, float, float]:
    """Return (tx0, ty0, cos_a, sin_a, rot_deg) mapping Layer 1 North-Up `nu` coords -> GTA world XY.

    `site_compiled_layers.json` (`nu`) is already in North-Up world-aligned meters centered at
    `ext_pos_default` (exterior GLB chunks are stored in street-grid-local coordinates and then
    rotated by `+ext_hdg_default` in `.ymap` so their final world XY matches `ext_pos_default + nu`
    at `0.0 deg`).
    """
    return float(ext_pos_default[0]), float(ext_pos_default[1]), 1.0, 0.0, 0.0


def _compute_bounds_from_positions(positions: list[Vector3]) -> tuple[Vector3, Vector3, Vector3, float]:
    arr = np.asarray([[p.x, p.y, p.z] for p in positions], dtype=np.float64)
    mn = arr.min(axis=0)
    mx = arr.max(axis=0)
    ctr = 0.5 * (mn + mx)
    rad = float(np.max(np.linalg.norm(arr - ctr, axis=1)))
    return (
        Vector3(float(mn[0]), float(mn[1]), float(mn[2])),
        Vector3(float(mx[0]), float(mx[1]), float(mx[2])),
        Vector3(float(ctr[0]), float(ctr[1]), float(ctr[2])),
        max(1.0, rad),
    )


def tire_lane_offsets(road_w: float) -> list[tuple[float, float]]:
    """Curb-relative [d0, d1] bands of the travel lanes on one half of a street `road_w` wide.

    A ~2.4 m kerbside parking lane is left free of tire polish when the half-street is wide enough
    (>= 5.4 m); the remaining width up to 0.2 m short of the centreline is split into ~3.2 m lanes.
    """
    half_w = 0.5 * float(road_w)
    start = 2.4 if half_w >= 5.4 else 0.35
    travel = half_w - start - 0.2
    if travel < 2.4:
        return []
    n = max(1, int(round(travel / 3.2)))
    lw = travel / n
    return [(round(start + i * lw, 3), round(start + (i + 1) * lw, 3)) for i in range(n)]


CL_DEDUP_LATERAL_M = 2.2  # parallel centerline pieces closer than this to a longer one are offset duplicates
CL_DEDUP_ANGLE_DEG = 20.0
CL_CHAIN_GAP_M = 1.0
CL_MIN_CHAIN_M = 6.0  # isolated double-yellow stubs shorter than this are dropped


def filter_centerline_candidates(segs: list[tuple[tuple[float, float], tuple[float, float]]]) -> list[int]:
    """Curb-derived double-yellow segments -> indices to keep. Longest first; a segment parallel to an
    accepted one whose midpoint sits within `CL_DEDUP_LATERAL_M` of it (opposite-curb / parking-bay offset
    copy) is dropped, then connected chains shorter than `CL_MIN_CHAIN_M` (stray stubs) are removed."""
    from shapely.geometry import LineString, Point

    def _ang(a, b):
        return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 180.0

    order = sorted(range(len(segs)), key=lambda i: -math.dist(*segs[i]))
    kept: list[int] = []
    for i in order:
        a, b = segs[i]
        if math.dist(a, b) < 0.05:
            continue
        mid = Point(0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]))
        dup = False
        for j in kept:
            ja, jb = segs[j]
            dang = abs((_ang(a, b) - _ang(ja, jb) + 90.0) % 180.0 - 90.0)
            if dang > CL_DEDUP_ANGLE_DEG:
                continue
            ln = LineString([ja, jb])
            t = ln.project(mid)
            if -1.0 <= t <= ln.length + 1.0 and ln.distance(mid) < CL_DEDUP_LATERAL_M:
                dup = True
                break
        if not dup:
            kept.append(i)
    # chain lengths via endpoint proximity (union-find)
    parent = {i: i for i in kept}

    def _find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for x in range(len(kept)):
        for y in range(x + 1, len(kept)):
            i, j = kept[x], kept[y]
            if min(math.dist(p, q) for p in segs[i] for q in segs[j]) <= CL_CHAIN_GAP_M:
                parent[_find(i)] = _find(j)
    chain_len: dict[int, float] = {}
    for i in kept:
        r = _find(i)
        chain_len[r] = chain_len.get(r, 0.0) + math.dist(*segs[i])
    return sorted(i for i in kept if chain_len[_find(i)] >= CL_MIN_CHAIN_M)


def mesh_marking_exclusion_nu(cl: dict[str, Any]) -> Any:
    """Union (slot nu metres) of every road marking the slice build already renders as mesh: bike-lane
    paint, DOT crosswalk bars, double-yellow centerlines, bus lanes, crosshatch median infill and parking
    lots. Flat decals stay out of it so no two marking layers ever share a pixel (no Z-fighting)."""
    from shapely.geometry import LineString, Point, Polygon
    from shapely.ops import unary_union

    parts: list[Any] = []
    for tri in cl.get("bike_lane_surface_tris") or []:
        if len(tri) == 3:
            parts.append(Polygon([tuple(p[:2]) for p in tri]).buffer(0.25))
    decks = cl.get("elevation_decks") or {}
    for cw in decks.get("crosswalks") or []:
        for bar in cw.get("bars") or []:
            parts.append(Point(*bar["xy"][:2]).buffer(1.6))
    for pts in decks.get("trimmed_centerlines") or []:
        if len(pts) >= 2:
            parts.append(LineString([tuple(p[:2]) for p in pts]).buffer(0.5))
    for bl in cl.get("bus_lanes") or []:
        if len(bl.get("pts") or []) >= 2:
            parts.append(LineString([tuple(p[:2]) for p in bl["pts"]]).buffer(0.5 * float(bl.get("width_m") or 3.25) + 0.3))
    for med in cl.get("medians") or []:
        for tri in med.get("infill_tris") or []:
            if len(tri) == 3:
                parts.append(Polygon([tuple(p[:2]) for p in tri]).buffer(0.2))
    for lot in cl.get("parking_lots") or []:
        for tri in lot.get("tris") or []:
            if len(tri) == 3:
                parts.append(Polygon([tuple(p[:2]) for p in tri]))
    parts = [p for p in parts if p.is_valid and not p.is_empty]
    return unary_union(parts) if parts else Polygon()


def _compile_rockstar_decal_ydr(
    *,
    slot_id: str,
    archetype_name: str,
    out_ydr_path: Path,
    manifest: dict[str, Any],
    ext_pos_default: list[float],
    ext_hdg_default: float,
    mlo_world_pos: list[float],
    available_textures: list[str],
    game_target: GameTarget,
    stats_out: dict[str, Any] | None = None,
) -> tuple[int, tuple[Vector3, Vector3, Vector3, float]] | None:
    """Compile a Rockstar-style `*_det.ydr` decal overlay (`decal.sps`, render_bucket=2).

    Generates 7 authentic NYC street-level weathering & roadway decal layers directly from
    `site_compiled_layers.json` in exact exterior-chunk local space (distance-sorted from hero MLO):
      1. Curb-gutter grime strips (`nyc_decal_gutter_grime`)
      2. Road oil/tar splats (`nyc_decal_oil_splats`)
      3. Ground-floor wall-base soot & rain splashback (`nyc_decal_wall_grime`)
      4. Faded NYC double-yellow road centerlines (`nyc_decal_double_yellow`)
      5. Weathered NYC white zebra crosswalk bars (`nyc_decal_crosswalk`)
      6. Cast-iron NYC manhole covers (`nyc_decal_manhole`)
      7. Cast-iron NYC curb storm-drain grates (`nyc_decal_storm_grate`)
    """
    tex_low = {t.lower() for t in available_textures}
    if not slot_id or not {"nyc_decal_gutter_grime", "nyc_decal_oil_splats", "nyc_decal_wall_grime"}.issubset(tex_low):
        return None
    repo_root = Path(__file__).resolve().parents[3]
    cl_path = repo_root / "refs" / "mlo_ground_truth" / slot_id / "site_gis" / "site_compiled_layers.json"
    if not cl_path.is_file():
        return None
    try:
        from shapely.geometry import Point, Polygon
        from shapely.ops import unary_union
    except Exception:
        return None

    cl = json.loads(cl_path.read_text(encoding="utf-8"))
    tx0, ty0, co, sn, _ = _fit_nu_to_world_transform(cl, manifest, ext_pos_default, ext_hdg_default)
    ext_rad = math.radians(ext_hdg_default)
    ce, se = math.cos(ext_rad), math.sin(ext_rad)
    ox, oy = float(ext_pos_default[0]), float(ext_pos_default[1])

    dx_m, dy_m = float(mlo_world_pos[0]) - tx0, float(mlo_world_pos[1]) - ty0
    hero_nx = co * dx_m + sn * dy_m
    hero_ny = -sn * dx_m + co * dy_m

    def nu_to_ext_local(nx: float, ny: float) -> tuple[float, float]:
        wx = tx0 + co * nx - sn * ny
        wy = ty0 + sn * nx + co * ny
        dx, dy = wx - ox, wy - oy
        return (ce * dx + se * dy, -se * dx + ce * dy)

    def _emit_flat_quad(
        pts_nu: list[tuple[float, float]],
        z_val: float,
        uvs: list[Vector2],
        vcol: tuple[float, float, float, float],
        pos_l: list[Vector3],
        nrm_l: list[Vector3],
        uv_l: list[Vector2],
        col_l: list[tuple[float, float, float, float]],
        idx_l: list[int],
    ) -> None:
        if not mesh_marking_excl.is_empty and mesh_marking_excl.intersects(Polygon(pts_nu)):
            decal_stats["skipped_on_mesh_marking"] += 1
            return  # Phase 5B: one marking layer per spot -> no decal-vs-mesh Z-fighting
        pts = [nu_to_ext_local(px, py) for px, py in pts_nu]
        p0, p1, p2, p3 = pts
        cross_z = (p1[0] - p0[0]) * (p2[1] - p0[1]) - (p1[1] - p0[1]) * (p2[0] - p0[0])
        base = len(pos_l)
        for px, py in pts:
            pos_l.append(Vector3(px, py, z_val))
            nrm_l.append(Vector3(0.0, 0.0, 1.0))
            col_l.append(vcol)
        uv_l.extend(uvs)
        if cross_z >= 0.0:
            idx_l.extend([base, base + 1, base + 2, base, base + 2, base + 3])
        else:
            idx_l.extend([base, base + 2, base + 1, base, base + 3, base + 2])

    def _rings_to_polys(ring_list: list[Any] | None) -> list[Any]:
        out = []
        for item in ring_list or []:
            ext = item.get("ext") if isinstance(item, dict) else item
            holes = item.get("holes", []) if isinstance(item, dict) else []
            if ext and len(ext) >= 3:
                p = Polygon(ext, holes)
                if not p.is_valid:
                    p = p.buffer(0)
                if not p.is_empty:
                    out.append(p)
        return out

    rings = cl.get("layer0_partition_rings") or {}
    decal_stats = stats_out if stats_out is not None else {}
    decal_stats["skipped_on_mesh_marking"] = 0
    mesh_marking_excl = mesh_marking_exclusion_nu(cl)
    bldg_polys = _rings_to_polys(rings.get("buildings"))
    road_polys = _rings_to_polys(rings.get("roadbeds"))
    sw_polys = _rings_to_polys(rings.get("sidewalks"))
    road_u = unary_union(road_polys) if road_polys else Polygon()
    sw_u = unary_union(sw_polys) if sw_polys else Polygon()

    # Sort curb edges closest-first from the hero block so streets around player get 100% coverage!
    raw_curbs: list[tuple[float, dict[str, Any]]] = []
    for edge in cl.get("curb_edges") or []:
        a, b = edge.get("a"), edge.get("b")
        if not a or not b:
            continue
        mx, my = 0.5 * (float(a[0]) + float(b[0])), 0.5 * (float(a[1]) + float(b[1]))
        raw_curbs.append(((mx - hero_nx) ** 2 + (my - hero_ny) ** 2, edge))
    raw_curbs.sort(key=lambda t: t[0])

    # 1. Curb-gutter dirt strips + 4. Double-yellow centerlines + 5. Crosswalks + 6. Manholes + 7. Storm grates
    gut_pos, gut_nrm, gut_uv, gut_col, gut_idx = [], [], [], [], []
    dy_pos, dy_nrm, dy_uv, dy_col, dy_idx = [], [], [], [], []
    cw_pos, cw_nrm, cw_uv, cw_col, cw_idx = [], [], [], [], []
    mh_pos, mh_nrm, mh_uv, mh_col, mh_idx = [], [], [], [], []
    sg_pos, sg_nrm, sg_uv, sg_col, sg_idx = [], [], [], [], []
    tl_pos, tl_nrm, tl_uv, tl_col, tl_idx = [], [], [], [], []

    has_tl = "nyc_decal_tire_lanes" in tex_low
    has_dy = "nyc_decal_double_yellow" in tex_low
    has_cw = "nyc_decal_crosswalk" in tex_low
    has_mh = "nyc_decal_manhole" in tex_low
    has_sg = "nyc_decal_storm_grate" in tex_low

    placed_cl_pts: list[tuple[float, float]] = []
    dy_cands: list[tuple[tuple[float, float], tuple[float, float], tuple[float, float], float]] = []
    placed_mh_pts: list[tuple[float, float]] = []
    placed_sg_pts: list[tuple[float, float]] = []
    placed_cw_pts: list[tuple[float, float]] = []
    safe_road_cl = road_u.buffer(-1.1) if not road_u.is_empty else Polygon()

    if not road_u.is_empty:
        for _d2, edge in raw_curbs:
            if edge.get("ramp"):
                continue
            a, b = edge.get("a"), edge.get("b")
            ax, ay = float(a[0]), float(a[1])
            bx, by = float(b[0]), float(b[1])
            mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
            if mx * mx + my * my > 195.0 * 195.0:
                continue
            elen = math.hypot(bx - ax, by - ay)
            if elen < 1.2:
                continue
            tx, ty = (bx - ax) / elen, (by - ay) / elen
            rn = None
            for sgn in (1.0, -1.0):
                nx, ny = -ty * sgn, tx * sgn
                if road_u.contains(Point(mx + nx * 0.55, my + ny * 0.55)):
                    rn = (nx, ny)
                    break
            if rn is None:
                continue

            # 1A. Curb gutter grime strip (1.15 m wide at z = 0.018 m)
            w_gut = 1.15
            u_rep = max(0.5, elen / 5.5)
            _emit_flat_quad(
                [
                    (ax + rn[0] * 0.02, ay + rn[1] * 0.02),
                    (bx + rn[0] * 0.02, by + rn[1] * 0.02),
                    (bx + rn[0] * w_gut, by + rn[1] * w_gut),
                    (ax + rn[0] * w_gut, ay + rn[1] * w_gut),
                ],
                0.018,
                [Vector2(0.0, 0.0), Vector2(u_rep, 0.0), Vector2(u_rep, 1.0), Vector2(0.0, 1.0)],
                (0.68, 0.16, 0.50, 1.0),
                gut_pos, gut_nrm, gut_uv, gut_col, gut_idx,
            )

            # 7. Cast-iron curb storm-drain grate every ~22m flush against the curb
            if has_sg and len(placed_sg_pts) < 75 and elen >= 2.5:
                if not any((mx - px) ** 2 + (my - py) ** 2 < 440.0 for px, py in placed_sg_pts):
                    sgx = mx + rn[0] * 0.42
                    sgy = my + rn[1] * 0.42
                    hw_s, hh_s = 0.50, 0.36
                    _emit_flat_quad(
                        [
                            (sgx - tx * hw_s - rn[0] * hh_s, sgy - ty * hw_s - rn[1] * hh_s),
                            (sgx + tx * hw_s - rn[0] * hh_s, sgy + ty * hw_s - rn[1] * hh_s),
                            (sgx + tx * hw_s + rn[0] * hh_s, sgy + ty * hw_s + rn[1] * hh_s),
                            (sgx - tx * hw_s + rn[0] * hh_s, sgy - ty * hw_s + rn[1] * hh_s),
                        ],
                        0.025,
                        [Vector2(0.0, 0.0), Vector2(1.0, 0.0), Vector2(1.0, 1.0), Vector2(0.0, 1.0)],
                        (0.70, 0.18, 0.50, 1.0),
                        sg_pos, sg_nrm, sg_uv, sg_col, sg_idx,
                    )
                    placed_sg_pts.append((mx, my))

            # Measure perpendicular road width to synthesize double-yellow centerlines, manholes & crosswalks
            if (has_dy or has_mh or has_cw or has_tl) and elen >= 3.2:
                road_w = 0.0
                for step_d in range(2, 23):
                    if not road_u.contains(Point(mx + rn[0] * float(step_d), my + rn[1] * float(step_d))):
                        lo_w, hi_w = float(step_d) - 1.0, float(step_d)
                        for _ in range(5):  # refine to ~3 cm so both curbs agree on the centerline
                            mid_w = 0.5 * (lo_w + hi_w)
                            if road_u.contains(Point(mx + rn[0] * mid_w, my + rn[1] * mid_w)):
                                lo_w = mid_w
                            else:
                                hi_w = mid_w
                        road_w = 0.5 * (lo_w + hi_w)
                        break
                # 8. Lane-aligned tire tracks on this curb's half of the street (parking lane kept clean)
                if has_tl and 6.0 <= road_w <= 21.5:
                    for d0, d1 in tire_lane_offsets(road_w):
                        u_tl = max(0.5, elen / 6.0)
                        _emit_flat_quad(
                            [
                                (ax + rn[0] * d0, ay + rn[1] * d0),
                                (bx + rn[0] * d0, by + rn[1] * d0),
                                (bx + rn[0] * d1, by + rn[1] * d1),
                                (ax + rn[0] * d1, ay + rn[1] * d1),
                            ],
                            0.020,
                            [Vector2(0.0, 0.0), Vector2(u_tl, 0.0), Vector2(u_tl, 1.0), Vector2(0.0, 1.0)],
                            (0.70, 0.16, 0.50, 1.0),
                            tl_pos, tl_nrm, tl_uv, tl_col, tl_idx,
                        )
                if 7.0 <= road_w <= 18.5:
                    half_w = 0.5 * road_w
                    cl_mx = mx + rn[0] * half_w
                    cl_my = my + rn[1] * half_w
                    cl_ax, cl_ay = ax + rn[0] * half_w, ay + rn[1] * half_w
                    cl_bx, cl_by = bx + rn[0] * half_w, by + rn[1] * half_w
                    # Avoid duplicating centerline from opposite curb side
                    if has_dy and safe_road_cl.contains(Point(cl_mx, cl_my)) and safe_road_cl.contains(Point(cl_ax, cl_ay)) and safe_road_cl.contains(Point(cl_bx, cl_by)):
                        if not any((cl_mx - px) ** 2 + (cl_my - py) ** 2 < 14.0 for px, py in placed_cl_pts):
                            dy_cands.append(((cl_ax, cl_ay), (cl_bx, cl_by), rn, elen))
                            placed_cl_pts.append((cl_mx, cl_my))

                            # 6. Cast-iron NYC manhole cover every ~22m along street centerline/lane
                            if has_mh and len(placed_mh_pts) < 70:
                                if not any((cl_mx - px) ** 2 + (cl_my - py) ** 2 < 480.0 for px, py in placed_mh_pts):
                                    # Slightly offset into a travel lane on alternating placements
                                    lane_off = 1.6 if (len(placed_mh_pts) % 2 == 0) else 0.0
                                    mhx = cl_mx + rn[0] * lane_off
                                    mhy = cl_my + rn[1] * lane_off
                                    if safe_road_cl.contains(Point(mhx, mhy)):
                                        r_m = 0.62
                                        _emit_flat_quad(
                                            [
                                                (mhx - tx * r_m - rn[0] * r_m, mhy - ty * r_m - rn[1] * r_m),
                                                (mhx + tx * r_m - rn[0] * r_m, mhy + ty * r_m - rn[1] * r_m),
                                                (mhx + tx * r_m + rn[0] * r_m, mhy + ty * r_m + rn[1] * r_m),
                                                (mhx - tx * r_m + rn[0] * r_m, mhy - ty * r_m + rn[1] * r_m),
                                            ],
                                            0.029,
                                            [Vector2(0.0, 0.0), Vector2(1.0, 0.0), Vector2(1.0, 1.0), Vector2(0.0, 1.0)],
                                            (0.72, 0.20, 0.50, 1.0),
                                            mh_pos, mh_nrm, mh_uv, mh_col, mh_idx,
                                        )
                                        placed_mh_pts.append((cl_mx, cl_my))

                    # 5. Weathered white NYC zebra crosswalk near curb ends / intersections
                    if has_cw and len(placed_cw_pts) < 28 and elen >= 6.0:
                        # Check if end `a` is near an intersection (point 2.5m past `a` along `-t` enters road!)
                        if road_u.contains(Point(ax - tx * 2.8 + rn[0] * 0.5, ay - ty * 2.8 + rn[1] * 0.5)):
                            cw_cx = ax + tx * 1.6 + rn[0] * half_w
                            cw_cy = ay + ty * 1.6 + rn[1] * half_w
                            if not any((cw_cx - px) ** 2 + (cw_cy - py) ** 2 < 225.0 for px, py in placed_cw_pts):
                                bar_len = 2.6
                                bar_w = 0.52
                                d_bar = 1.15
                                cur_d = 1.2
                                bars_added = 0
                                while cur_d < (road_w - 1.2):
                                    bx_c = ax + tx * 1.6 + rn[0] * cur_d
                                    by_c = ay + ty * 1.6 + rn[1] * cur_d
                                    if road_u.contains(Point(bx_c, by_c)):
                                        hl, hw_b = 0.5 * bar_len, 0.5 * bar_w
                                        _emit_flat_quad(
                                            [
                                                (bx_c - tx * hl - rn[0] * hw_b, by_c - ty * hl - rn[1] * hw_b),
                                                (bx_c + tx * hl - rn[0] * hw_b, by_c + ty * hl - rn[1] * hw_b),
                                                (bx_c + tx * hl + rn[0] * hw_b, by_c + ty * hl + rn[1] * hw_b),
                                                (bx_c - tx * hl + rn[0] * hw_b, by_c - ty * hl + rn[1] * hw_b),
                                            ],
                                            0.028,
                                            [Vector2(0.0, 0.0), Vector2(1.0, 0.0), Vector2(1.0, 1.0), Vector2(0.0, 1.0)],
                                            (0.76, 0.22, 0.50, 1.0),
                                            cw_pos, cw_nrm, cw_uv, cw_col, cw_idx,
                                        )
                                        bars_added += 1
                                    cur_d += d_bar
                                if bars_added >= 3:
                                    placed_cw_pts.append((cw_cx, cw_cy))

    # 2. Road oil splats & tar patches scattered along roadbeds (z = 0.022 m, sorted closest-first!)
    oil_pos, oil_nrm, oil_uv, oil_col, oil_idx = [], [], [], [], []
    if not road_u.is_empty:
        safe_road = road_u.buffer(-1.5)
        if not safe_road.is_empty:
            minx, miny, maxx, maxy = safe_road.bounds
            minx, maxx = max(minx, -175.0), min(maxx, 175.0)
            miny, maxy = max(miny, -175.0), min(maxy, 175.0)
            rng = np.random.default_rng(1337)
            oil_cands: list[tuple[float, float, float, float, float, float]] = []
            y_cur = miny + 3.0
            while y_cur < maxy:
                x_cur = minx + 3.0
                while x_cur < maxx:
                    jx = x_cur + float(rng.uniform(-3.0, 3.0))
                    jy = y_cur + float(rng.uniform(-3.0, 3.0))
                    if safe_road.contains(Point(jx, jy)):
                        oil_cands.append((
                            (jx - hero_nx) ** 2 + (jy - hero_ny) ** 2,
                            jx, jy,
                            float(rng.uniform(0.0, math.pi)),
                            float(rng.uniform(1.1, 2.2)),
                            float(rng.uniform(0.8, 1.6)),
                        ))
                    x_cur += 12.0
                y_cur += 12.0
            oil_cands.sort(key=lambda t: t[0])
            for _d2, jx, jy, ang, hw, hh in oil_cands[:120]:
                ca, sa = math.cos(ang), math.sin(ang)
                corners = [(-hw, -hh), (hw, -hh), (hw, hh), (-hw, hh)]
                _emit_flat_quad(
                    [(jx + ca * lx - sa * ly, jy + sa * lx + ca * ly) for lx, ly in corners],
                    0.022,
                    [Vector2(0.0, 0.0), Vector2(1.0, 0.0), Vector2(1.0, 1.0), Vector2(0.0, 1.0)],
                    (0.72, 0.18, 0.50, 1.0),
                    oil_pos, oil_nrm, oil_uv, oil_col, oil_idx,
                )

    # 3. Wall-base soot & rain-streak overlays floated 0.032 m off sidewalk-facing ground walls (closest-first!)
    wall_pos, wall_nrm, wall_uv, wall_col, wall_idx = [], [], [], [], []
    if not sw_u.is_empty and bldg_polys:
        sorted_bldgs = sorted(
            bldg_polys,
            key=lambda bp: (bp.centroid.x - hero_nx) ** 2 + (bp.centroid.y - hero_ny) ** 2,
        )
        wall_segs = 0
        for bp in sorted_bldgs:
            if wall_segs >= 420:
                break
            c_pt = bp.centroid
            if c_pt.x * c_pt.x + c_pt.y * c_pt.y > 180.0 * 180.0:
                continue
            coords = list(bp.exterior.coords)
            for i in range(len(coords) - 1):
                if wall_segs >= 420:
                    break
                x0, y0 = float(coords[i][0]), float(coords[i][1])
                x1, y1 = float(coords[i + 1][0]), float(coords[i + 1][1])
                elen = math.hypot(x1 - x0, y1 - y0)
                if elen < 2.0 or elen > 36.0:
                    continue
                mx, my = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
                tx, ty = (x1 - x0) / elen, (y1 - y0) / elen
                out_n = None
                for sgn in (1.0, -1.0):
                    nx, ny = -ty * sgn, tx * sgn
                    probe = Point(mx + nx * 0.45, my + ny * 0.45)
                    if not bp.contains(probe) and sw_u.contains(probe):
                        out_n = (nx, ny)
                        break
                if out_n is None:
                    continue
                off = 0.032
                a_l = nu_to_ext_local(x0 + out_n[0] * off, y0 + out_n[1] * off)
                b_l = nu_to_ext_local(x1 + out_n[0] * off, y1 + out_n[1] * off)
                n_end = nu_to_ext_local(mx + out_n[0], my + out_n[1])
                n_ori = nu_to_ext_local(mx, my)
                nlx, nly = n_end[0] - n_ori[0], n_end[1] - n_ori[1]
                nlen = max(1e-5, math.hypot(nlx, nly))
                nlx, nly = nlx / nlen, nly / nlen
                z0, z1 = 0.14, 3.15
                e1x, e1y = b_l[0] - a_l[0], b_l[1] - a_l[1]
                dot_out = e1y * nlx + (-e1x) * nly
                base = len(wall_pos)
                u_rep = max(1.0, elen / 4.5)
                wall_pos.extend([
                    Vector3(a_l[0], a_l[1], z0),
                    Vector3(b_l[0], b_l[1], z0),
                    Vector3(b_l[0], b_l[1], z1),
                    Vector3(a_l[0], a_l[1], z1),
                ])
                wall_nrm.extend([Vector3(nlx, nly, 0.0)] * 4)
                wall_uv.extend([Vector2(0.0, 1.0), Vector2(u_rep, 1.0), Vector2(u_rep, 0.0), Vector2(0.0, 0.0)])
                wall_col.extend([(0.62, 0.16, 0.50, 1.0)] * 4)
                if dot_out >= 0.0:
                    wall_idx.extend([base, base + 1, base + 2, base, base + 2, base + 3])
                else:
                    wall_idx.extend([base, base + 2, base + 1, base, base + 3, base + 2])
                wall_segs += 1

    # Double-yellow centerlines: dedupe offset copies and drop stray stubs before emitting
    dy_keep = filter_centerline_candidates([(c[0], c[1]) for c in dy_cands])
    decal_stats["centerline_candidates"] = len(dy_cands)
    decal_stats["centerline_kept"] = len(dy_keep)
    hw_y = 0.28
    for k in dy_keep:
        (cl_ax, cl_ay), (cl_bx, cl_by), rn_c, elen_c = dy_cands[k]
        u_y = max(0.5, elen_c / 4.0)
        _emit_flat_quad(
            [
                (cl_ax - rn_c[0] * hw_y, cl_ay - rn_c[1] * hw_y),
                (cl_bx - rn_c[0] * hw_y, cl_by - rn_c[1] * hw_y),
                (cl_bx + rn_c[0] * hw_y, cl_by + rn_c[1] * hw_y),
                (cl_ax + rn_c[0] * hw_y, cl_ay + rn_c[1] * hw_y),
            ],
            0.026,
            [Vector2(0.0, 0.0), Vector2(u_y, 0.0), Vector2(u_y, 1.0), Vector2(0.0, 1.0)],
            (0.76, 0.22, 0.50, 1.0),
            dy_pos, dy_nrm, dy_uv, dy_col, dy_idx,
        )

    meshes: list[YdrMeshInput] = []
    materials: list[YdrMaterialInput] = []
    all_positions: list[Vector3] = []
    for mname, tex_name, pos, nrm, uv, col, idx in [
        ("decal_tire_lanes", "nyc_decal_tire_lanes", tl_pos, tl_nrm, tl_uv, tl_col, tl_idx),
        ("decal_gutter_grime", "nyc_decal_gutter_grime", gut_pos, gut_nrm, gut_uv, gut_col, gut_idx),
        ("decal_oil_splats", "nyc_decal_oil_splats", oil_pos, oil_nrm, oil_uv, oil_col, oil_idx),
        ("decal_wall_grime", "nyc_decal_wall_grime", wall_pos, wall_nrm, wall_uv, wall_col, wall_idx),
        ("decal_double_yellow", "nyc_decal_double_yellow", dy_pos, dy_nrm, dy_uv, dy_col, dy_idx),
        ("decal_crosswalk", "nyc_decal_crosswalk", cw_pos, cw_nrm, cw_uv, cw_col, cw_idx),
        ("decal_manhole", "nyc_decal_manhole", mh_pos, mh_nrm, mh_uv, mh_col, mh_idx),
        ("decal_storm_grate", "nyc_decal_storm_grate", sg_pos, sg_nrm, sg_uv, sg_col, sg_idx),
    ]:
        if not idx:
            continue
        materials.append(
            YdrMaterialInput(
                name=mname,
                shader="decal.sps",
                render_bucket=2,
                textures={"DiffuseSampler": tex_name},
                parameters={"specularIntensityMult": 0.0, "specularFalloffMult": 10.0, "specularFresnel": 0.15},
            )
        )
        meshes.append(
            YdrMeshInput(
                positions=pos,
                indices=idx,
                material=mname,
                normals=nrm,
                texcoords=[uv],
                colours0=col,
            )
        )
        all_positions.extend(pos)

    if not meshes:
        return None
    ydr_ver = 159 if game_target is GameTarget.GTA5_ENHANCED else 165
    build = YdrBuild.from_meshes(meshes=meshes, materials=materials, name=archetype_name, version=ydr_ver)
    out_ydr_path.parent.mkdir(parents=True, exist_ok=True)
    save_ydr(build, out_ydr_path)
    return out_ydr_path.stat().st_size, _compute_bounds_from_positions(all_positions)


def _compile_rockstar_emissive_ydr(
    *,
    hd_glb_paths: list[Path],
    archetype_name: str,
    out_ydr_path: Path,
    available_textures: list[str],
    game_target: GameTarget,
    lit_fraction: float = 0.38,
) -> tuple[int, tuple[Vector3, Vector3, Vector3, float]] | None:
    """Compile a Rockstar-style `*_em.ydr` night-only emissive window mesh (`emissivenight_geomnightonly.sps`).

    Groups coplanar touching `WallSurface_Glass` triangles via Union-Find into whole window quads
    (ZERO diagonal half-lit triangles!), deterministically lights ~38% of whole apartments, nudges
    them outward 2.4 cm along face normal, and uses `emissivenight_geomnightonly.sps` so lit windows
    are 100% invisible at noon and glow warmly with venetian blinds at night.
    """
    if not any(t.lower() == "nyc_window_emissive_night" for t in available_textures):
        return None

    em_pos: list[Vector3] = []
    em_nrm: list[Vector3] = []
    em_uv: list[Vector2] = []
    em_col: list[tuple[float, float, float, float]] = []
    em_idx: list[int] = []

    for glb_p in hd_glb_paths:
        if not glb_p.is_file():
            continue
        scene = trimesh.load(glb_p, force="scene", process=False)
        for _gname, geom, node_mat in _iter_scene_meshes_yup(scene):
            mat_obj = getattr(geom.visual, "material", None)
            mat_name = str(getattr(mat_obj, "name", "") or "").lower()
            if "glass" not in mat_name:
                continue
            verts_yup = np.asarray(geom.vertices, dtype=np.float64)
            faces = np.asarray(geom.faces, dtype=np.int64)
            if len(verts_yup) == 0 or len(faces) == 0:
                continue
            verts_w = (verts_yup @ node_mat[:3, :3].T) + node_mat[:3, 3]
            verts_gta = gltf_yup_to_gta_zup(verts_w)
            det_node = float(np.linalg.det(node_mat[:3, :3]))
            uv_arr = np.asarray(getattr(geom.visual, "uv", []), dtype=np.float64)
            has_uv = uv_arr.ndim == 2 and len(uv_arr) == len(verts_yup)

            # Collect valid vertical window triangles, then Union-Find by shared quantized vertices + face normal
            tri_list: list[tuple[int, int, int, np.ndarray, np.ndarray]] = []
            for face in faces:
                i0, i1, i2 = int(face[0]), int(face[1]), int(face[2])
                if det_node < 0.0:
                    i1, i2 = i2, i1
                p0, p1, p2 = verts_gta[i0], verts_gta[i1], verts_gta[i2]
                ctr = (p0 + p1 + p2) / 3.0
                if ctr[2] < 2.2:
                    continue
                cr = np.cross(p1 - p0, p2 - p0)
                clen = float(np.linalg.norm(cr))
                if clen < 1e-4:
                    continue
                n = cr / clen
                if abs(float(n[2])) > 0.35:
                    continue
                tri_list.append((i0, i1, i2, n, ctr))

            if not tri_list:
                continue

            parent = list(range(len(tri_list)))

            def _find(x: int) -> int:
                while parent[x] != x:
                    parent[x] = parent[parent[x]]
                    x = parent[x]
                return x

            def _union(a: int, b: int) -> None:
                ra, rb = _find(a), _find(b)
                if ra != rb:
                    parent[rb] = ra

            vkey_owner: dict[tuple[int, int, int, int, int], int] = {}
            for ti, (i0, i1, i2, n, _ctr) in enumerate(tri_list):
                nqx, nqy = int(round(float(n[0]) * 4.0)), int(round(float(n[1]) * 4.0))
                for iv in (i0, i1, i2):
                    pv = verts_gta[iv]
                    vk = (
                        int(round(float(pv[0]) * 25.0)),
                        int(round(float(pv[1]) * 25.0)),
                        int(round(float(pv[2]) * 25.0)),
                        nqx,
                        nqy,
                    )
                    prev = vkey_owner.get(vk)
                    if prev is None:
                        vkey_owner[vk] = ti
                    else:
                        _union(prev, ti)

            groups: dict[int, list[int]] = {}
            for ti in range(len(tri_list)):
                groups.setdefault(_find(ti), []).append(ti)

            for grp in groups.values():
                # Compute whole-window centroid so the entire window quad hashes to one lit/unlit decision!
                cx = sum(float(tri_list[ti][4][0]) for ti in grp) / len(grp)
                cy = sum(float(tri_list[ti][4][1]) for ti in grp) / len(grp)
                cz = sum(float(tri_list[ti][4][2]) for ti in grp) / len(grp)
                qx = int(round(cx * 2.0))
                qy = int(round(cy * 2.0))
                qz = int(round(cz * 2.0))
                hval = ((qx * 73856093) ^ (qy * 19349663) ^ (qz * 83492791)) & 0xFFFF
                if (hval / 65535.0) >= lit_fraction:
                    continue
                lum = 0.44 + 0.56 * (((hval * 2654435761) & 0xFF) / 255.0)
                for ti in grp:
                    i0, i1, i2, n, _ctr = tri_list[ti]
                    nudge = n * 0.024
                    base = len(em_pos)
                    for idx_v in (i0, i1, i2):
                        pv = verts_gta[idx_v] + nudge
                        em_pos.append(Vector3(float(pv[0]), float(pv[1]), float(pv[2])))
                        em_nrm.append(Vector3(float(n[0]), float(n[1]), float(n[2])))
                        if has_uv:
                            em_uv.append(Vector2(float(uv_arr[idx_v, 0]), float(1.0 - uv_arr[idx_v, 1])))
                        else:
                            em_uv.append(Vector2(0.0, 0.0))
                        em_col.append((lum, lum, lum, 1.0))
                    em_idx.extend([base, base + 1, base + 2])

    if not em_idx:
        return None
    ydr_ver = 159 if game_target is GameTarget.GTA5_ENHANCED else 165
    build = YdrBuild.from_meshes(
        meshes=[
            YdrMeshInput(
                positions=em_pos,
                indices=em_idx,
                material="nyc_emissive_windows",
                normals=em_nrm,
                texcoords=[em_uv],
                colours0=em_col,
            )
        ],
        materials=[
            YdrMaterialInput(
                name="nyc_emissive_windows",
                shader="emissivenight_geomnightonly.sps",
                render_bucket=0,
                textures={"DiffuseSampler": "nyc_window_emissive_night"},
                parameters={"emissiveMultiplier": 5.0},
            )
        ],
        name=archetype_name,
        version=ydr_ver,
    )
    out_ydr_path.parent.mkdir(parents=True, exist_ok=True)
    save_ydr(build, out_ydr_path)
    return out_ydr_path.stat().st_size, _compute_bounds_from_positions(em_pos)


ROOFTOP_PROP_INSET_M: dict[str, float] = {
    "rooftop_hvac_large_ny": 2.8,
    "rooftop_hvac_med_ny": 2.2,
    "rooftop_vent_ny": 1.8,
    "rooftop_satdish_ny": 1.8,
    # 722-prop audit winners (half-diagonal of the measured footprint + 0.6 m parapet clearance)
    "rooftop_hvac_l2_ny": 6.0,
    "rooftop_hvac_l3_ny": 4.4,
    "rooftop_hvac_m4_ny": 1.9,
    "rooftop_vent_stack_ny": 1.1,
    "rooftop_vent_duct_ny": 1.6,
    "rooftop_watertower_ny": 2.5,
    "rooftop_watertower_tall_ny": 2.5,
    "rooftop_watertower_wide_ny": 3.4,
    "rooftop_cell_mast_b_ny": 1.6,
}
# NYC rooftop water tanks: pre-war walk-up / elevator buildings of 6+ storeys; very tall towers carry cell masts
WATER_TOWER_MIN_FLOORS = 6
WATER_TOWER_MAX_ROOF_M = 65.0
CELL_MAST_MIN_ROOF_M = 60.0
ROOF_PROP_CLEAR_M = 2.6  # between a tank / mast and the roof's other units
ROOFTOP_DEFAULT_INSET_M = 1.8
SKY_PROP_MIN_HEIGHT_M = 10.0


def rooftop_prop_inset_m(socket_name: str) -> float:
    """Inset from the roof edge that keeps a rooftop prop's whole footprint on its own roof."""
    return ROOFTOP_PROP_INSET_M.get(socket_name, ROOFTOP_DEFAULT_INSET_M)


def rooftop_fallback_chain(socket_name: str) -> tuple[str, ...]:
    """Requested rooftop unit first, then smaller units that need a tighter inset."""
    if socket_name == "rooftop_hvac_large_ny":
        return ("rooftop_hvac_large_ny", "rooftop_hvac_med_ny", "rooftop_vent_ny")
    if socket_name == "rooftop_hvac_med_ny":
        return ("rooftop_hvac_med_ny", "rooftop_vent_ny")
    if socket_name == "rooftop_hvac_l2_ny":
        return ("rooftop_hvac_l2_ny", "rooftop_hvac_l3_ny", "rooftop_hvac_large_ny", "rooftop_hvac_med_ny", "rooftop_hvac_m4_ny")
    if socket_name == "rooftop_hvac_l3_ny":
        return ("rooftop_hvac_l3_ny", "rooftop_hvac_large_ny", "rooftop_hvac_med_ny", "rooftop_hvac_m4_ny")
    if socket_name == "rooftop_hvac_m4_ny":
        return ("rooftop_hvac_m4_ny", "rooftop_vent_stack_ny")
    if socket_name in ("rooftop_vent_ny", "rooftop_vent_duct_ny"):
        return (socket_name, "rooftop_vent_stack_ny")
    if socket_name == "rooftop_watertower_wide_ny":
        return ("rooftop_watertower_wide_ny", "rooftop_watertower_ny")
    return (socket_name,)


def water_tower_socket(building_id: str, floors: int, roof_area_m2: float) -> str:
    """Tank variant: wide on big roofs, tall on 10+ storeys, else the classic tank (stable per building)."""
    if roof_area_m2 >= 1500.0:
        return "rooftop_watertower_wide_ny"
    if floors >= 10:
        return "rooftop_watertower_tall_ny"
    return ("rooftop_watertower_ny", "rooftop_watertower_tall_ny")[zlib.crc32(str(building_id).encode()) % 3 == 0]


def _load_building_footprints(features_path: Path) -> dict[str, tuple[Any, float]]:
    """`building_id -> (footprint polygon in nu, roof height m)` from `site_features.json` (empty if absent)."""
    if not features_path.is_file():
        return {}
    try:
        from shapely.geometry import Polygon
        doc = json.loads(features_path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    out: dict[str, tuple[Any, float]] = {}
    for b in doc.get("buildings") or []:
        ring = b.get("ring") if isinstance(b, dict) else None
        if not ring or len(ring) < 3:
            continue
        poly = Polygon(ring)
        if not poly.is_valid:
            poly = poly.buffer(0)
        if poly.is_empty:
            continue
        out[str(b.get("id") or "")] = (poly, float(b.get("height_m") or 0.0))
    return out


# Tier 1 (Studio-measured) native props: same-family rows already placed by the procedural dressing are
# the same physical object, so the Studio row is skipped instead of doubling poles/trees/hydrants.
TIER1_FAMILY_DEDUP_M: dict[str, float] = {"streetlight": 8.0, "tree": 4.0, "hydrant": 3.0, "bench": 1.0,
                                          "bollard": 0.8, "meter": 1.2, "courtyard_light": 4.0, "bus_shelter": 6.0}
TIER1_POLE_WALL_CLEAR_M = 0.6
COURT_BLEACHER_SETBACK_M = 2.2  # bleacher centre outside the court cage (depth 1.76 m + walkway)
# FDNY standpipe Siamese connections: required on 7+ storey buildings; plate pivot at its mid-height
STANDPIPE_MIN_HEIGHT_M = 21.0
STANDPIPE_PIVOT_Z_M = 0.75
STANDPIPE_WALL_OFFSET_M = {"facade_standpipe_brick_ny": 0.13, "facade_standpipe_stone_ny": 0.05, "facade_standpipe_valves_ny": 0.01}
TIER1_TREE_FACADE_CLEAR_M = 2.5  # street-tree trunks closer than this put the crown into awnings/canopies & walls
# Different physical objects that must not share a spot (a street tree trunk on a lamp pole, a hydrant in a tree pit)
TIER1_CROSS_CLEAR_M: dict[frozenset[str], float] = {
    frozenset(("tree", "streetlight")): 2.5, frozenset(("tree", "courtyard_light")): 2.0,
    frozenset(("tree", "hydrant")): 1.5, frozenset(("tree", "meter")): 1.2, frozenset(("tree", "bench")): 1.2,
    frozenset(("tree", "bollard")): 1.0,
}


def tier1_cross_conflict(fam: str, x: float, y: float, placed_by_family: dict[str, list[tuple[float, float]]]) -> str | None:
    """The other family a new row at (x, y) would collide with, per `TIER1_CROSS_CLEAR_M` (None = clear)."""
    for pair, rad in TIER1_CROSS_CLEAR_M.items():
        if fam not in pair:
            continue
        other = next(iter(pair - {fam}), fam)
        if any(math.hypot(x - px, y - py) < rad for px, py in placed_by_family.get(other, ())):
            return other
    return None
TIER1_AUTO_ORIENT_MAX_ROAD_M = 25.0  # same reach as the orientation audit


# Ground-grammar yard planting (front-yard birch, shrubs) never grows inside an existing tree: a mapped street
# tree crown is ~3.5 m in radius, the yard birch's ~2 m; a shrub may sit under a canopy but not on a trunk.
GROUND_YARD_TREE_CLEAR_M = 6.0
GROUND_SHRUB_TRUNK_CLEAR_M = 1.8


def ground_plant_crowded(socket: str, fam: str, x: float, y: float,
                         placed_by_family: dict[str, list[tuple[float, float]]]) -> bool:
    if fam == "tree":
        rad = GROUND_YARD_TREE_CLEAR_M
    elif str(socket).startswith("bush_"):
        rad = GROUND_SHRUB_TRUNK_CLEAR_M
    else:
        return False
    return any(math.hypot(x - px, y - py) < rad for px, py in placed_by_family.get("tree", ()))


def tier1_family(socket: str) -> str:
    s = str(socket)
    if s.startswith("streetlight_"):
        return "streetlight"
    if s.startswith("tree_") or s == "urban_tree_ny":
        return "tree"
    for key in ("hydrant", "bench", "bollard", "meter", "courtyard_light", "bus_shelter"):
        if key in s:
            return key
    return s


def tier1_auto_heading(orientation, archetype: str, x: float, y: float, road_u, fallback_deg: float) -> float:
    """`nu` heading for an auto-oriented Tier 1 row from its facing rule and the nearest roadbed."""
    from shapely.geometry import Point
    from shapely.ops import nearest_points

    if road_u is None or road_u.is_empty:
        return fallback_deg
    p = Point(x, y)
    if road_u.contains(p):
        return fallback_deg
    q = nearest_points(road_u, p)[0]
    d = p.distance(q)
    if d < 1e-3 or d > TIER1_AUTO_ORIENT_MAX_ROAD_M:
        return fallback_deg
    to_road = ((q.x - x) / d, (q.y - y) / d)
    return curb_heading_deg(orientation, archetype, to_road=to_road, along_curb=(-to_road[1], to_road[0]))


def tier2_hoop_points(site_gis_dir: Path) -> list[tuple[float, float]]:
    """Studio-measured gooseneck hoop positions (Tier 2) that replace the procedural pitch hoops."""
    path = Path(site_gis_dir) / "tier2_modular_kit_placements.json"
    if not path.is_file():
        return []
    try:
        rows = json.loads(path.read_text(encoding="utf-8")).get("placements") or []
    except (OSError, ValueError):
        return []
    return [(float(r["xy_nu"][0]), float(r["xy_nu"][1])) for r in rows
            if isinstance(r, dict) and r.get("kit") == "gooseneck_hoop_ny" and r.get("xy_nu")]


def sky_prop_violations(
    props_nu: list[tuple[str, float, float, float]],
    footprints: list[tuple[Any, float]],
    *,
    min_height_m: float = SKY_PROP_MIN_HEIGHT_M,
    z_tol_m: float = 0.6,
) -> list[dict[str, Any]]:
    """Props at least `min_height_m` above the pad that do not sit on a roof of matching height.

    `props_nu` holds `(socket, x_nu, y_nu, z_above_pad)`; a prop passes when its point lies inside the
    roof-sized inset of a footprint whose roof height is within `z_tol_m` of the prop base.
    """
    from shapely.geometry import Point

    bad: list[dict[str, Any]] = []
    for sname, x, y, z in props_nu:
        if z < min_height_m:
            continue
        inset = rooftop_prop_inset_m(sname)
        pt = Point(x, y)
        ok = False
        for poly, h in footprints:
            if abs(h - z) <= z_tol_m and poly.buffer(-inset + 0.05, join_style=2, mitre_limit=2.0).contains(pt):
                ok = True
                break
        if not ok:
            bad.append({"socket": sname, "xy_nu": [round(x, 2), round(y, 2)], "z_above_pad": round(z, 2)})
    return bad


def _collect_native_gtav_dressing_entities(
    *,
    slot_id: str,
    pad_z: float,
    manifest: dict[str, Any],
    socket_to_prop: dict[str, str],
    ext_pos_default: list[float],
    ext_hdg_default: float,
    mlo_world_pos: list[float],
    used_names: list[str],
    qa: dict[str, Any] | None = None,
    orientation: dict[str, dict[str, Any]] | None = None,
) -> tuple[list[EntityDef], int]:
    """Generate authentic Rockstar GTA V (`sc1_05`-parity) rooftop, curbside, facade & park props.

    Directional props are turned by their measured semantic front (`prop_map.json` -> `orientation`,
    see `prop_orientation.py`): lamp/signal arms into the roadbed, mailboxes/newsboxes/benches/
    dumpsters/utility boxes with their backs to the curb, barriers/fences along the curb.

    Reads `refs/mlo_ground_truth/<slot_id>/site_gis/site_compiled_layers.json` and places verified
    native GTA V archetypes (mapped strictly through Layer 3 `prop_map.json`):
      - Rooftops: inside THAT building's OWN footprint with prop-sized insets (`ROOFTOP_PROP_INSET_M`)
        so zero rooftop HVAC/vents ever float over streets or shorter neighbors!
      - Curbside NYC trash clusters (1 bin + 2-3 bin bags + cardboard pile), bollards, cones,
        newsboxes, mailboxes, benches & dumpsters (matching Rockstar `sc1_05_strm_0.ymap` density!)
      - Wall-base dry weeds & grass tufts tucked along sidewalk-to-building seams
      - Facade-mounted window AC units, electrical boxes & corner CCTV cameras on street walls
      - Open park swaying GTA V oak/maple trees & bushes
    """
    if not slot_id:
        return [], 0
    repo_root = Path(__file__).resolve().parents[3]
    cl_path = repo_root / "refs" / "mlo_ground_truth" / slot_id / "site_gis" / "site_compiled_layers.json"
    if not cl_path.is_file():
        return [], 0

    try:
        from shapely.geometry import LineString, Point, Polygon
        from shapely.ops import nearest_points, unary_union
    except Exception:
        return [], 0

    cl = json.loads(cl_path.read_text(encoding="utf-8"))
    tx0, ty0, co, sn, rot_deg = _fit_nu_to_world_transform(cl, manifest, ext_pos_default, ext_hdg_default)
    if orientation is None:
        orientation = load_orientation(json.loads(Path(DEFAULT_PROP_MAP_PATH).read_text(encoding="utf-8")))
    directional_nu: list[tuple[str, float, float, float]] = []  # (archetype, x_nu, y_nu, heading_nu) for QA

    def nu_to_world(nx: float, ny: float) -> tuple[float, float]:
        return (tx0 + co * nx - sn * ny, ty0 + sn * nx + co * ny)

    def _rings_to_polys(ring_list: list[Any] | None) -> list[Any]:
        polys = []
        for item in ring_list or []:
            ext = item.get("ext") if isinstance(item, dict) else item
            holes = item.get("holes", []) if isinstance(item, dict) else []
            if ext and len(ext) >= 3:
                p = Polygon(ext, holes)
                if not p.is_valid:
                    p = p.buffer(0)
                if not p.is_empty:
                    polys.append(p)
        return polys

    rings = cl.get("layer0_partition_rings") or {}
    bldg_polys = _rings_to_polys(rings.get("buildings"))
    bldg_u = unary_union(bldg_polys) if bldg_polys else Polygon()
    road_u = unary_union(_rings_to_polys(rings.get("roadbeds"))) if rings.get("roadbeds") else Polygon()
    sw_u = unary_union(_rings_to_polys(rings.get("sidewalks"))) if rings.get("sidewalks") else Polygon()
    grass_u = unary_union(_rings_to_polys(rings.get("grass_parks"))) if rings.get("grass_parks") else Polygon()
    footpath_u = unary_union(_rings_to_polys(rings.get("park_footpaths"))) if rings.get("park_footpaths") else Polygon()

    entities: list[EntityDef] = []
    breakable_added = 0
    extra_breakable_sockets = {
        "trash_bin_street_ny", "trash_bin_alt_ny", "trash_bin_c_ny",
        "trash_bags_ny", "trash_bags_alt_ny", "trash_bags_c_ny", "trash_cardpile_ny",
        "newsbox_ny", "newsbox_alt_ny", "mailbox_street_ny", "fire_hydrant_ny",
        "bench_park_ny", "trash_dumpster_ny", "trash_dumpster_alt_ny",
        "bike_delineator_ny", "road_cone_ny",
    }

    def _emit_prop(socket_name: str, wx: float, wy: float, wz: float, hdg_deg: float, *, lod: float = 150.0,
                   scale: float = 1.0) -> None:
        nonlocal breakable_added
        vprop = socket_to_prop.get(socket_name)
        if not vprop:
            return
        used_names.append(vprop)
        if facing_rule(orientation, vprop) != "any":
            dxw, dyw = float(wx) - tx0, float(wy) - ty0
            directional_nu.append((vprop, co * dxw + sn * dyw, -sn * dxw + co * dyw, (float(hdg_deg) - rot_deg) % 360.0))
        is_brk = (socket_name in BREAKABLE_CURB_SOCKETS) or (socket_name in extra_breakable_sockets)
        if is_brk:
            breakable_added += 1
        wz = float(wz) + base_lift_m(orientation, vprop)  # gate hinges / hoardings pivot above their feet
        entities.append(
            EntityDef(
                archetype_name=vprop,
                position=Vector3(float(wx), float(wy), float(wz)),
                rotation=heading_deg_to_ymap_quat(float(hdg_deg) % 360.0),
                flags=0 if is_brk else int(YmapEntityFlags.IS_FIXED),
                parent_index=-1,
                lod_dist=lod,
                child_lod_dist=0.0,
                lod_level=YmapLodLevel.DEPTH_ORPHANHD,
                num_children=0,
                scale_xy=float(scale),
                scale_z=float(scale),
            )
        )

    # Compute hero MLO position in `nu` coordinates so ALL dressing passes sort closest-first from hero block!
    dx_m, dy_m = float(mlo_world_pos[0]) - tx0, float(mlo_world_pos[1]) - ty0
    mlo_nu_x = co * dx_m + sn * dy_m
    mlo_nu_y = -sn * dx_m + co * dy_m

    # 1. Rooftop HVAC / vents / satdishes — contained inside THAT building's OWN footprint with a
    #    prop-sized inset (large chiller 2.8 m, medium 2.2 m, vents/dishes 1.8 m), closest-first.
    own_footprints = _load_building_footprints(repo_root / "refs" / "mlo_ground_truth" / slot_id / "site_gis" / "site_features.json")
    roof_hvac_cycle = ("rooftop_hvac_large_ny", "rooftop_hvac_l3_ny", "rooftop_hvac_med_ny", "rooftop_hvac_m4_ny", "rooftop_hvac_l2_ny")
    roof_vent_cycle = ("rooftop_vent_ny", "rooftop_vent_stack_ny", "rooftop_vent_duct_ny")
    bldg_info: dict[str, dict[str, Any]] = {}
    feat_path = repo_root / "refs" / "mlo_ground_truth" / slot_id / "site_gis" / "site_features.json"
    if feat_path.is_file():
        for fb in json.loads(feat_path.read_text(encoding="utf-8")).get("buildings") or []:
            if isinstance(fb, dict):
                bldg_info[str(fb.get("id") or "")] = fb
    roof_tanks = roof_masts = 0
    sorted_rooftops = sorted(
        (ra for ra in (cl.get("rooftop_assets") or []) if isinstance(ra, dict) and (ra.get("bulkhead") or {}).get("xy")),
        key=lambda ra: (
            (float(ra["bulkhead"]["xy"][0]) - mlo_nu_x) ** 2
            + (float(ra["bulkhead"]["xy"][1]) - mlo_nu_y) ** 2
        ),
    )
    roof_count = 0
    roof_rejected = 0
    roof_props_nu: list[tuple[str, float, float, float]] = []
    for idx, ra in enumerate(sorted_rooftops):
        if roof_count >= 75:
            break
        z_roof = float(ra.get("z_roof") or 0.0)
        bh = ra.get("bulkhead") or {}
        xy = bh.get("xy")
        if not xy or z_roof < 6.0:
            continue
        bx, by = float(xy[0]), float(xy[1])
        bpt = Point(bx, by)
        own_poly = None
        fp = own_footprints.get(str(ra.get("building_id") or ""))
        if fp is not None and fp[0].buffer(0.05).contains(bpt):
            own_poly = fp[0]
        if own_poly is None:
            for bp in bldg_polys:
                if bp.contains(bpt):
                    own_poly = bp
                    break
        if own_poly is None:
            continue
        inset_cache: dict[float, Any] = {}

        def _fits(px: float, py: float, sname: str) -> bool:
            inset = rooftop_prop_inset_m(sname)
            if inset not in inset_cache:
                inset_cache[inset] = own_poly.buffer(-inset, join_style=2, mitre_limit=2.0)
            safe = inset_cache[inset]
            return (not safe.is_empty) and safe.contains(Point(px, py))

        dvec = bh.get("dir") or [1.0, 0.0]
        du, dv = float(dvec[0]), float(dvec[1])
        dlen = max(1e-5, math.hypot(du, dv))
        du, dv = du / dlen, dv / dlen
        pu, pv = -dv, du
        hu = float(bh.get("half_u") or 2.0)
        hv = float(bh.get("half_v") or 1.6)
        bh_hdg = (rot_deg + math.degrees(math.atan2(-du, dv))) % 360.0

        primary_hvac = roof_hvac_cycle[idx % len(roof_hvac_cycle)]
        if primary_hvac in ("rooftop_hvac_large_ny", "rooftop_hvac_l3_ny") and own_poly.area < 400.0:
            primary_hvac = "rooftop_hvac_med_ny"
        if primary_hvac == "rooftop_hvac_l2_ny" and own_poly.area < 900.0:
            primary_hvac = "rooftop_hvac_l3_ny"
        roof_slots = [
            (hu + 1.8, 0.0, primary_hvac),
            (-(hu + 1.6), 0.5, roof_vent_cycle[idx % len(roof_vent_cycle)]),
            (0.3, hv + 1.7, "rooftop_satdish_ny" if (idx % 2 == 0) else "rooftop_hvac_m4_ny"),
        ]
        binfo = bldg_info.get(str(ra.get("building_id") or "")) or {}
        floors = int(binfo.get("floors") or round(z_roof / 3.2))
        this_roof: list[tuple[float, float]] = []
        for ou, ov, sname in roof_slots:
            px = bx + du * ou + pu * ov
            py = by + dv * ou + pv * ov
            placed_name = None
            # Prefer the requested unit; step down to a smaller unit when the roof is too tight
            for cand in rooftop_fallback_chain(sname):
                if _fits(px, py, cand):
                    placed_name = cand
                    break
            if placed_name is None:
                roof_rejected += 1
                continue
            wx, wy = nu_to_world(px, py)
            _emit_prop(placed_name, wx, wy, pad_z + z_roof, bh_hdg + (90.0 if ou < 0 else 0.0), lod=240.0)
            roof_props_nu.append((placed_name, px, py, z_roof))
            this_roof.append((px, py))
            roof_count += 1
        # Water tank (pre-war 6+ storey roofs) or cell mast (towers): the site compiler's reserved tank spot
        # first, then the bulkhead's free sides; never on a unit already on this roof.
        extra = None
        if z_roof >= CELL_MAST_MIN_ROOF_M:
            extra = "rooftop_cell_mast_b_ny"
        elif floors >= WATER_TOWER_MIN_FLOORS and z_roof <= WATER_TOWER_MAX_ROOF_M:
            extra = water_tower_socket(str(ra.get("building_id") or ""), floors, float(own_poly.area))
        wt = ra.get("water_tower") if isinstance(ra.get("water_tower"), dict) else None
        if extra is None and wt and wt.get("xy"):
            extra = "rooftop_watertower_ny"
        if extra is not None:
            cands = ([(float(wt["xy"][0]), float(wt["xy"][1]))] if wt and wt.get("xy") else []) + [
                (bx + du * ou + pu * ov, by + dv * ou + pv * ov)
                for ou, ov in ((0.0, -(hv + 3.0)), (hu + 3.6, -(hv + 1.5)), (-(hu + 3.6), -(hv + 1.5)),
                               (0.0, hv + 4.6), (hu + 5.0, hv + 2.0), (-(hu + 5.0), hv + 2.0))]
            done = False
            for px, py in cands:
                if any(math.hypot(px - qx, py - qy) < ROOF_PROP_CLEAR_M + 1.0 for qx, qy in this_roof):
                    continue
                if math.hypot(px - bx, py - by) < max(hu, hv) + 2.0:
                    continue
                for cand in rooftop_fallback_chain(extra):
                    if _fits(px, py, cand):
                        wx, wy = nu_to_world(px, py)
                        _emit_prop(cand, wx, wy, pad_z + z_roof, bh_hdg, lod=300.0)
                        roof_props_nu.append((cand, px, py, z_roof))
                        this_roof.append((px, py))
                        roof_count += 1
                        roof_masts += cand == "rooftop_cell_mast_b_ny"
                        roof_tanks += cand.startswith("rooftop_watertower")
                        done = True
                        break
                if done:
                    break

    # 1B. Native GTA V Basketball Hoops & Chain-Link Court Cages (0 MB extra VRAM)
    studio_hoops = tier2_hoop_points(repo_root / "refs" / "mlo_ground_truth" / slot_id / "site_gis")
    court_gates_nu: list[tuple[float, float]] = []
    court_polys = [Polygon(po["obb_corners"]) for po in (cl.get("pitches") or [])
                   if isinstance(po.get("obb_corners"), list) and len(po["obb_corners"]) == 4]
    for pitch in cl.get("pitches") or []:
        obb_nu = pitch.get("obb_corners")
        if not (isinstance(obb_nu, list) and len(obb_nu) == 4):
            continue
        c0, c1, c2, c3 = [(float(p[0]), float(p[1])) for p in obb_nu]
        cross_obb = (c1[0] - c0[0]) * (c2[1] - c0[1]) - (c1[1] - c0[1]) * (c2[0] - c0[0])
        if cross_obb < 0.0:
            c0, c1, c2, c3 = c1, c0, c3, c2
        obb_pts = [c0, c1, c2, c3]
        zr_c = pad_z + float(pitch.get("z_base") or 0.0) + 0.165
        ocx = 0.25 * (c0[0] + c1[0] + c2[0] + c3[0])
        ocy = 0.25 * (c0[1] + c1[1] + c2[1] + c3[1])
        l_long = math.hypot(c1[0] - c0[0], c1[1] - c0[1]) or 10.0
        l_short = math.hypot(c2[0] - c1[0], c2[1] - c1[1]) or 6.0
        lux, luy = (c1[0] - c0[0]) / l_long, (c1[1] - c0[1]) / l_long
        if l_long >= 13.0 and l_short >= 6.5:
            h_off = max(4.0, 0.5 * l_long - 0.85)
            hdg_pos = (rot_deg + math.degrees(math.atan2(luy, lux))) % 360.0
            hdg_neg = (hdg_pos + 180.0) % 360.0
            wx1, wy1 = nu_to_world(ocx - lux * h_off, ocy - luy * h_off)
            wx2, wy2 = nu_to_world(ocx + lux * h_off, ocy + luy * h_off)
            for hx, hy, hw_x, hw_y, h_hdg in ((ocx - lux * h_off, ocy - luy * h_off, wx1, wy1, hdg_pos),
                                              (ocx + lux * h_off, ocy + luy * h_off, wx2, wy2, hdg_neg)):
                if any(math.hypot(hx - sx, hy - sy) < 10.0 for sx, sy in studio_hoops):
                    continue  # the Studio-measured gooseneck (Tier 2) owns this hoop
                _emit_prop("basketball_hoop_ny", hw_x, hw_y, zr_c, h_hdg, lod=180.0)
        panel_w = 3.05
        for ei in range(4):
            a_pt, b_pt = obb_pts[ei], obb_pts[(ei + 1) % 4]
            edx, edy = b_pt[0] - a_pt[0], b_pt[1] - a_pt[1]
            elen_c = math.hypot(edx, edy)
            if elen_c < 2.5:
                continue
            steps = max(1, int(round(elen_c / panel_w)))
            f_hdg = (rot_deg + math.degrees(math.atan2(edy / elen_c, edx / elen_c))) % 360.0
            for si in range(steps):
                if ei == 0 and steps >= 3 and si == steps // 2:
                    continue  # Walk-in player gate opening
                gx_s, gy_s = a_pt[0] + edx * si / steps, a_pt[1] + edy * si / steps
                if (ei == 2 and steps >= 3 and si == steps // 2
                        and not any(math.hypot(gx_s - qx, gy_s - qy) < 6.0 for qx, qy in court_gates_nu)):
                    # closed double maintenance gate on the far long side (the walk-in opening stays open);
                    # side-by-side courts sharing a fence line get one gate, not two
                    court_gates_nu.append((gx_s, gy_s))
                    g_hdg_nu = math.degrees(math.atan2(edy / elen_c, edx / elen_c)) % 360.0
                    gpx, gpy = panel_pivot_xy(orientation, socket_to_prop.get("court_gate_double_ny", ""), gx_s, gy_s, g_hdg_nu)
                    gwx, gwy = nu_to_world(gpx, gpy)
                    _emit_prop("court_gate_double_ny", gwx, gwy, zr_c, f_hdg, lod=150.0)
                    continue
                # prop_fnclink_03a pivots at its panel END (local x 0..2.91, in-game GetModelDimensions), so the
                # entity goes at the start of its slot; a slot-centre pivot pushed every panel half a panel
                # past the next corner and left a gap at the previous one.
                frac = si / steps
                fx, fy = a_pt[0] + edx * frac, a_pt[1] + edy * frac
                wfx, wfy = nu_to_world(fx, fy)
                _emit_prop("court_fence_link_ny", wfx, wfy, zr_c, f_hdg, lod=150.0)

        # Bleachers outside the cage on the long side with clear ground, facing the court
        if l_long >= 13.0:
            for pa, pb in ((c0, c1), (c2, c3)):
                mx_e, my_e = 0.5 * (pa[0] + pb[0]), 0.5 * (pa[1] + pb[1])
                to_c = (ocx - mx_e, ocy - my_e)
                dl_c = math.hypot(*to_c) or 1.0
                inn = (to_c[0] / dl_c, to_c[1] / dl_c)
                bxn, byn = mx_e - inn[0] * COURT_BLEACHER_SETBACK_M, my_e - inn[1] * COURT_BLEACHER_SETBACK_M
                e_ux, e_uy = (pb[0] - pa[0]), (pb[1] - pa[1])
                e_l = math.hypot(e_ux, e_uy) or 1.0
                e_ux, e_uy = e_ux / e_l, e_uy / e_l
                # bleacher footprint (4.9 x 1.8 m) plus a 0.6 m aisle, outside this court's cage
                foot = LineString([(bxn - e_ux * 2.45, byn - e_uy * 2.45), (bxn + e_ux * 2.45, byn + e_uy * 2.45)]).buffer(1.5)
                if (not road_u.is_empty and road_u.buffer(0.5).intersects(foot)) or (not bldg_u.is_empty and bldg_u.buffer(0.5).intersects(foot)):
                    continue
                if any(cp.intersects(foot) for cp in court_polys):
                    continue
                b_sock = "court_bleachers_wide_ny" if l_long >= 20.0 else "court_bleachers_ny"
                b_arch = socket_to_prop.get(b_sock, "")
                b_hdg_nu = front_heading_deg(orientation, b_arch, *inn)
                bpx, bpy = centered_pivot_xy(orientation, b_arch, bxn, byn, b_hdg_nu)
                bwx, bwy = nu_to_world(bpx, bpy)
                _emit_prop(b_sock, bwx, bwy, pad_z + float(pitch.get("z_base") or 0.0) + 0.15, (rot_deg + b_hdg_nu) % 360.0, lod=160.0)
                break

    # 1C. Native GTA V Cobra Streetlights (real RAGE night light cones & breakable poles)
    for slm in (cl.get("placed") or {}).get("lamps") or []:
        lxy = slm.get("xy")
        if not lxy:
            continue
        # Arm direction: straight at the nearest roadbed edge (falls back to the site compiler's `dir`,
        # stored as the arm rotated -90 deg: dir = (arm_y, -arm_x)).
        ldir = slm.get("dir") or [1.0, 0.0]
        lux_l, luy_l = float(ldir[0]), float(ldir[1])
        arm_x, arm_y = -luy_l, lux_l
        if not road_u.is_empty:
            lp = Point(float(lxy[0]), float(lxy[1]))
            if not road_u.contains(lp):
                rq = nearest_points(road_u, lp)[0]
                rd = lp.distance(rq)
                if 1e-3 < rd < 25.0:
                    arm_x, arm_y = (rq.x - lp.x) / rd, (rq.y - lp.y) / rd
        # The cobra arm is the prop's local -Y axis (measured from the .yft and vanilla placements);
        # aiming local +Y at the road (the old formula) swung every arm back over the sidewalk.
        l_hdg = (rot_deg + front_heading_deg(orientation, socket_to_prop.get("streetlight_cobra_ny", ""), arm_x, arm_y)) % 360.0
        wlx, wly = nu_to_world(float(lxy[0]), float(lxy[1]))
        _emit_prop("streetlight_cobra_ny", wlx, wly, pad_z + 0.15, l_hdg, lod=220.0)

    # 2. Breakable NYC Curbside Clutter & Tight Trash Clusters (Rockstar `sc1_05_strm_0.ymap` density, sorted closest-first!)
    placed_dict = cl.get("placed") or {}
    existing_pts: list[tuple[float, float]] = []
    for k in ("lamps", "hydrants", "trees", "bus_shelters", "benches", "bike_racks", "muni_meters", "beacons"):
        for item in placed_dict.get(k) or []:
            if isinstance(item, dict) and item.get("xy"):
                existing_pts.append((float(item["xy"][0]), float(item["xy"][1])))
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                existing_pts.append((float(item[0]), float(item[1])))
    existing_pts.append((mlo_nu_x, mlo_nu_y))

    safe_sw = sw_u.buffer(-0.48) if not sw_u.is_empty else Polygon()
    if not safe_sw.is_empty and not bldg_u.is_empty:
        safe_sw = safe_sw.difference(bldg_u.buffer(0.95))
    if not safe_sw.is_empty and not road_u.is_empty:
        safe_sw = safe_sw.difference(road_u.buffer(0.35))
    if not safe_sw.is_empty and not footpath_u.is_empty:
        # Park/waterfront footpaths stay clear: no utility boxes, bins or benches in the walking line
        safe_sw = safe_sw.difference(footpath_u.buffer(0.6))

    curb_modes = (
        "trash_cluster", "hydrant", "news_mail", "trash_cluster",
        "bollard_pair", "bench", "elec_cone", "trash_cluster", "dumpster",
    )
    sorted_curbs = sorted(
        (e for e in (cl.get("curb_edges") or []) if not e.get("ramp") and e.get("a") and e.get("b")),
        key=lambda e: (
            (0.5 * (float(e["a"][0]) + float(e["b"][0])) - mlo_nu_x) ** 2
            + (0.5 * (float(e["a"][1]) + float(e["b"][1])) - mlo_nu_y) ** 2
        ),
    )
    placed_curb_nu: list[tuple[float, float]] = []
    curb_spots = 0
    if not safe_sw.is_empty:
        for edge in sorted_curbs:
            if curb_spots >= 76:
                break
            a, b = edge.get("a"), edge.get("b")
            mx, my = 0.5 * (float(a[0]) + float(b[0])), 0.5 * (float(a[1]) + float(b[1]))
            if (mx * mx + my * my) > (185.0 * 185.0):
                continue
            ex, ey = float(b[0]) - float(a[0]), float(b[1]) - float(a[1])
            elen = math.hypot(ex, ey)
            if elen < 2.0:
                continue
            tx, ty = ex / elen, ey / elen
            chosen = None
            for sign in (1.0, -1.0):
                nx_dir, ny_dir = -ty * sign, tx * sign
                px, py = mx + nx_dir * 0.78, my + ny_dir * 0.78
                if safe_sw.contains(Point(px, py)):
                    chosen = (px, py, nx_dir, ny_dir)
                    break
            if chosen is None:
                continue
            cx_nu, cy_nu, nx_dir, ny_dir = chosen
            if (cx_nu - mlo_nu_x) ** 2 + (cy_nu - mlo_nu_y) ** 2 < 20.0:
                continue
            if any((cx_nu - px) ** 2 + (cy_nu - py) ** 2 < 9.0 for px, py in existing_pts):
                continue
            if any((cx_nu - px) ** 2 + (cy_nu - py) ** 2 < 72.0 for px, py in placed_curb_nu):
                continue

            edge_hdg = (rot_deg + math.degrees(math.atan2(-tx, ty))) % 360.0
            to_road = (-nx_dir, -ny_dir)  # `chosen` stepped from the curb into the sidewalk along +n
            if not road_u.is_empty:
                cp = Point(cx_nu, cy_nu)
                rq = nearest_points(road_u, cp)[0]
                rd = cp.distance(rq)
                if 1e-3 < rd < 25.0:
                    to_road = ((rq.x - cx_nu) / rd, (rq.y - cy_nu) / rd)

            def _curb_hdg(sock: str) -> float:
                arch = socket_to_prop.get(sock, "")
                if facing_rule(orientation, arch) == "any":
                    return edge_hdg
                return (rot_deg + curb_heading_deg(orientation, arch, to_road=to_road, along_curb=(tx, ty))) % 360.0

            mode = curb_modes[curb_spots % len(curb_modes)]
            z_sw = pad_z + 0.15

            if mode == "trash_cluster":
                bin_sock = ("trash_bin_c_ny", "trash_bin_street_ny", "trash_bin_alt_ny", "trash_bin_wire_ny")[curb_spots % 4]
                wx, wy = nu_to_world(cx_nu, cy_nu)
                _emit_prop(bin_sock, wx, wy, z_sw, edge_hdg, lod=135.0)
                for b_off, bs in [
                    (0.75, "trash_bags_alt_ny"),
                    (-0.68, "trash_bags_c_ny"),
                    (1.25, "trash_cardpile_ny" if (curb_spots % 2 == 0) else "trash_bags_ny"),
                ]:
                    bx_n, by_n = cx_nu + tx * b_off, cy_nu + ty * b_off
                    if safe_sw.contains(Point(bx_n, by_n)):
                        bwx, bwy = nu_to_world(bx_n, by_n)
                        _emit_prop(bs, bwx, bwy, z_sw, edge_hdg + b_off * 40.0, lod=105.0)
                if curb_spots % 3 == 1:  # DSNY recycling bin beside every third litter basket
                    rx_n, ry_n = cx_nu - tx * 1.75, cy_nu - ty * 1.75
                    if safe_sw.buffer(-0.25).contains(Point(rx_n, ry_n)):
                        rwx, rwy = nu_to_world(rx_n, ry_n)
                        _emit_prop("recycle_bin_ny", rwx, rwy, z_sw, _curb_hdg("recycle_bin_ny"), lod=130.0)
            elif mode == "hydrant":
                wx, wy = nu_to_world(cx_nu, cy_nu)
                hy_sock = ("fire_hydrant_ny", "fire_hydrant_alt_ny")[(curb_spots // len(curb_modes)) % 2]
                _emit_prop(hy_sock, wx, wy, z_sw, _curb_hdg(hy_sock), lod=130.0)
            elif mode == "news_mail":
                wx, wy = nu_to_world(cx_nu, cy_nu)
                nb_sock = "newsbox_ny" if (curb_spots % 2 == 0) else "newsbox_alt_ny"
                _emit_prop(nb_sock, wx, wy, z_sw, _curb_hdg(nb_sock), lod=130.0)
                mx2, my2 = cx_nu + tx * 0.95, cy_nu + ty * 0.95
                if safe_sw.contains(Point(mx2, my2)):
                    mwx, mwy = nu_to_world(mx2, my2)
                    _emit_prop("mailbox_street_ny", mwx, mwy, z_sw, _curb_hdg("mailbox_street_ny"), lod=130.0)
            elif mode == "bollard_pair":
                for off_t in (-0.9, 0.9):
                    bx_n, by_n = cx_nu + tx * off_t, cy_nu + ty * off_t
                    if safe_sw.contains(Point(bx_n, by_n)):
                        bwx, bwy = nu_to_world(bx_n, by_n)
                        _emit_prop("bike_delineator_ny", bwx, bwy, z_sw, _curb_hdg("bike_delineator_ny"), lod=120.0)
            elif mode == "bench":
                wx, wy = nu_to_world(cx_nu, cy_nu)
                bn_sock = ("bench_park_ny", "bench_park_black_ny")[(curb_spots // len(curb_modes)) % 2]
                _emit_prop(bn_sock, wx, wy, z_sw, _curb_hdg(bn_sock), lod=135.0)
            elif mode == "elec_cone":
                wx, wy = nu_to_world(cx_nu, cy_nu)
                _emit_prop("elecbox_ny", wx, wy, z_sw, _curb_hdg("elecbox_ny"), lod=130.0)
                cx2, cy2 = cx_nu + tx * 0.85, cy_nu + ty * 0.85
                if safe_sw.contains(Point(cx2, cy2)):
                    cwx, cwy = nu_to_world(cx2, cy2)
                    _emit_prop("road_cone_ny", cwx, cwy, z_sw, edge_hdg, lod=105.0)
            elif mode == "dumpster":
                wx, wy = nu_to_world(cx_nu, cy_nu)
                dm_sock = ("trash_dumpster_ny", "dumpster_green_ny", "trash_dumpster_alt_ny")[(curb_spots // len(curb_modes)) % 3]
                _emit_prop(dm_sock, wx, wy, z_sw, _curb_hdg(dm_sock), lod=140.0)

            placed_curb_nu.append((cx_nu, cy_nu))
            curb_spots += 1

    # 3. Wall-Base Weeds & Facade-Mounted Hardware (closest-first from hero block — Rockstar `sc1_05` signature!)
    weed_cycle = ("weed_curb_a_ny", "weed_curb_b_ny", "weed_curb_c_ny")
    wall_props_nu: list[tuple[float, float]] = []
    weed_cnt = 0
    facade_cnt = 0
    if not sw_u.is_empty and bldg_polys:
        sorted_bldgs = sorted(
            bldg_polys,
            key=lambda bp: (bp.centroid.x - mlo_nu_x) ** 2 + (bp.centroid.y - mlo_nu_y) ** 2,
        )
        for bp in sorted_bldgs:
            if weed_cnt >= 64 and facade_cnt >= 72:
                break
            c_pt = bp.centroid
            if c_pt.x * c_pt.x + c_pt.y * c_pt.y > 175.0 * 175.0:
                continue
            coords = list(bp.exterior.coords)
            for i in range(len(coords) - 1):
                x0, y0 = float(coords[i][0]), float(coords[i][1])
                x1, y1 = float(coords[i + 1][0]), float(coords[i + 1][1])
                elen = math.hypot(x1 - x0, y1 - y0)
                if elen < 3.0:
                    continue
                mx, my = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
                if (mx - mlo_nu_x) ** 2 + (my - mlo_nu_y) ** 2 < 25.0:
                    continue
                tx, ty = (x1 - x0) / elen, (y1 - y0) / elen
                out_n = None
                for sgn in (1.0, -1.0):
                    nx, ny = -ty * sgn, tx * sgn
                    probe = Point(mx + nx * 0.45, my + ny * 0.45)
                    if not bp.contains(probe) and sw_u.contains(probe):
                        out_n = (nx, ny)
                        break
                if out_n is None:
                    continue
                if any((mx - px) ** 2 + (my - py) ** 2 < 30.0 for px, py in wall_props_nu):
                    continue
                wall_hdg = (rot_deg + math.degrees(math.atan2(-out_n[0], out_n[1]))) % 360.0
                if weed_cnt < 64:
                    wx, wy = nu_to_world(mx + out_n[0] * 0.24, my + out_n[1] * 0.24)
                    _emit_prop(weed_cycle[weed_cnt % len(weed_cycle)], wx, wy, pad_z + 0.14, wall_hdg, lod=90.0)
                    weed_cnt += 1
                if facade_cnt < 72:
                    kind = facade_cnt % 4
                    wx, wy = nu_to_world(mx + out_n[0] * 0.14, my + out_n[1] * 0.14)
                    if kind in (0, 1):
                        ac_s = "facade_ac_a_ny" if kind == 0 else "facade_ac_b_ny"
                        _emit_prop(ac_s, wx, wy, pad_z + (3.6 if (facade_cnt % 2 == 0) else 6.4), wall_hdg, lod=120.0)
                    elif kind == 2:
                        _emit_prop("facade_elecbox_a_ny" if (facade_cnt % 8 < 4) else "facade_elecbox_b_ny", wx, wy, pad_z + 1.35, wall_hdg, lod=105.0)
                    else:
                        _emit_prop("facade_cctv_a_ny", wx, wy, pad_z + 3.85, wall_hdg, lod=100.0)
                    facade_cnt += 1
                wall_props_nu.append((mx, my))

    # 3B. Facade standpipes (FDNY Siamese connections): one per 7+ storey building, on its longest sidewalk front,
    #     a fifth of the way along the wall (clear of the central entrance), plate on the wall, valves outward.
    standpipe_cnt = 0
    if not sw_u.is_empty:
        tall_fps = sorted(((fp, bid) for bid, (fp, h) in own_footprints.items() if h >= STANDPIPE_MIN_HEIGHT_M),
                          key=lambda t: (t[0].centroid.x - mlo_nu_x) ** 2 + (t[0].centroid.y - mlo_nu_y) ** 2)
        for fp, bid in tall_fps:
            if standpipe_cnt >= 40:
                break
            if fp.centroid.x ** 2 + fp.centroid.y ** 2 > 175.0 * 175.0:
                continue
            cs = list(fp.exterior.coords)
            best = None
            for i in range(len(cs) - 1):
                x0, y0, x1, y1 = float(cs[i][0]), float(cs[i][1]), float(cs[i + 1][0]), float(cs[i + 1][1])
                elen = math.hypot(x1 - x0, y1 - y0)
                if elen < 4.0:
                    continue
                tx, ty = (x1 - x0) / elen, (y1 - y0) / elen
                mx, my = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
                for sgn in (1.0, -1.0):
                    nx, ny = -ty * sgn, tx * sgn
                    probe = Point(mx + nx * 0.6, my + ny * 0.6)
                    if not fp.contains(probe) and sw_u.contains(probe):
                        if best is None or elen > best[0]:
                            best = (elen, x0, y0, tx, ty, (nx, ny))
                        break
            if best is None:
                continue
            elen, x0, y0, tx, ty, out_n = best
            mat = str((bldg_info.get(bid) or {}).get("wall_material") or "")
            sp_sock = ("facade_standpipe_brick_ny" if "Brick" in mat else
                       "facade_standpipe_stone_ny" if any(k in mat for k in ("Limestone", "Concrete", "Brownstone")) else
                       "facade_standpipe_valves_ny")
            d_al = max(1.2, 0.2 * elen)
            wall_off = STANDPIPE_WALL_OFFSET_M.get(sp_sock, 0.05)
            spx, spy = x0 + tx * d_al + out_n[0] * wall_off, y0 + ty * d_al + out_n[1] * wall_off
            sp_hdg_nu = front_heading_deg(orientation, socket_to_prop.get(sp_sock, ""), *out_n)
            swx, swy = nu_to_world(spx, spy)
            _emit_prop(sp_sock, swx, swy, pad_z + 0.15 + STANDPIPE_PIVOT_Z_M, (rot_deg + sp_hdg_nu) % 360.0, lod=110.0)
            standpipe_cnt += 1

    # 4. Native Swaying GTA V Park/Courtyard Trees, 3D Grass Tufts, Bushes & Park Benches inside `grass_parks` (closest-first!)
    safe_grass = grass_u.buffer(-2.6) if not grass_u.is_empty else Polygon()
    if not safe_grass.is_empty and not bldg_u.is_empty:
        safe_grass = safe_grass.difference(bldg_u.buffer(3.2))
    if not safe_grass.is_empty and not road_u.is_empty:
        safe_grass = safe_grass.difference(road_u.buffer(2.5))
    tree_cycle = ("tree_street_maple_ny", "tree_courtyard_oak_ny", "tree_maple_large_ny", "bush_park_ny")
    placed_trees_nu: list[tuple[float, float]] = []
    if not safe_grass.is_empty:
        minx, miny, maxx, maxy = safe_grass.bounds
        minx, maxx = max(minx, -175.0), min(maxx, 175.0)
        miny, maxy = max(miny, -175.0), min(maxy, 175.0)
        tree_cands: list[tuple[float, float, float]] = []
        gy = miny + 4.0
        while gy < maxy:
            gx = minx + 4.0 + ((int(gy) % 2) * 4.5)
            while gx < maxx:
                if safe_grass.contains(Point(gx, gy)):
                    tree_cands.append(((gx - mlo_nu_x) ** 2 + (gy - mlo_nu_y) ** 2, gx, gy))
                gx += 11.5
            gy += 11.5
        tree_cands.sort(key=lambda t: t[0])
        tree_count = 0
        for _d2, gx, gy in tree_cands:
            if tree_count >= 36:
                break
            if any((gx - px) ** 2 + (gy - py) ** 2 < 36.0 for px, py in existing_pts):
                continue
            if any((gx - px) ** 2 + (gy - py) ** 2 < 121.0 for px, py in placed_trees_nu):
                continue
            sname = tree_cycle[tree_count % len(tree_cycle)]
            wx, wy = nu_to_world(gx, gy)
            _emit_prop(sname, wx, wy, pad_z + 0.04, float((tree_count * 53) % 360), lod=220.0)
            placed_trees_nu.append((gx, gy))
            tree_count += 1

        # Scatter 3D native grass/weed tufts & low shrubs across flat grass courtyards so lawns look organic (not flat green!)
        tuft_grass = grass_u.buffer(-0.7) if not grass_u.is_empty else Polygon()
        if not tuft_grass.is_empty and not bldg_u.is_empty:
            tuft_grass = tuft_grass.difference(bldg_u.buffer(0.8))
        if not tuft_grass.is_empty:
            tuft_cands: list[tuple[float, float, float]] = []
            rng_t = np.random.default_rng(404)
            gy = miny + 1.5
            while gy < maxy:
                gx = minx + 1.5
                while gx < maxx:
                    jx = gx + float(rng_t.uniform(-2.0, 2.0))
                    jy = gy + float(rng_t.uniform(-2.0, 2.0))
                    if tuft_grass.contains(Point(jx, jy)):
                        tuft_cands.append(((jx - mlo_nu_x) ** 2 + (jy - mlo_nu_y) ** 2, jx, jy))
                    gx += 6.5
                gy += 6.5
            tuft_cands.sort(key=lambda t: t[0])
            tuft_cycle = ("weed_curb_b_ny", "weed_curb_a_ny", "weed_curb_c_ny", "bush_park_ny")
            for idx_t, (_d2, jx, jy) in enumerate(tuft_cands[:72]):
                wx, wy = nu_to_world(jx, jy)
                sname = tuft_cycle[idx_t % len(tuft_cycle)]
                # Only place bushes every 6th tuft so lawns stay open & natural
                if sname == "bush_park_ny" and (idx_t % 6 != 3):
                    sname = "weed_curb_b_ny"
                _emit_prop(sname, wx, wy, pad_z + 0.02, float((idx_t * 67) % 360), lod=105.0)

    # 9. Optional authored inputs (backward compatible: absent files change nothing)
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    from src.gis.tier_placements import (
        GROUND_NATIVE_FILENAME,
        expand_kit_native_sockets,
        load_tier1_native_placements,
        load_tier2_modular_kit_placements,
    )

    site_gis_dir = repo_root / "refs" / "mlo_ground_truth" / slot_id / "site_gis"
    footprint_list = list(own_footprints.values())
    t1_rows, t1_status = load_tier1_native_placements(site_gis_dir, known_sockets=set(socket_to_prop))
    g_rows, g_status = load_tier1_native_placements(site_gis_dir, known_sockets=set(socket_to_prop), filename=GROUND_NATIVE_FILENAME)
    for g_row in g_rows:
        g_row["ground"] = True  # ground-grammar planting yields to every mapped / dressing tree (crown clearance)
    t1_rows = t1_rows + g_rows  # Phase 5A lot-line fence panels ride the Tier 1 path (dedupe, sky + wall guards)
    t1_emitted = t1_sky_dropped = t1_dedup = t1_wall_nudged = t1_oriented = t1_cross = t1_tree_facade = 0
    t1_crown = 0
    prop_to_family = {}
    for sock_name, arch_name in socket_to_prop.items():
        prop_to_family.setdefault(str(arch_name).lower(), set()).add(tier1_family(sock_name))
    placed_by_family: dict[str, list[tuple[float, float]]] = {}
    for ent in entities:
        an = str(ent.archetype_name).lower()
        dxw, dyw = float(ent.position.x) - tx0, float(ent.position.y) - ty0
        for fam in prop_to_family.get(an, ()):
            placed_by_family.setdefault(fam, []).append((co * dxw + sn * dyw, -sn * dxw + co * dyw))
    for row in t1_rows:
        x_nu, y_nu = row["xy_nu"]
        z_rel = float(row["z_offset_m"])
        fam = tier1_family(row["socket"])
        rad = TIER1_FAMILY_DEDUP_M.get(fam, 1.0)
        if not row.get("panel") and z_rel < 1.0 and any(math.hypot(x_nu - px, y_nu - py) < rad for px, py in placed_by_family.get(fam, ())):
            t1_dedup += 1
            continue
        if z_rel < 1.0 and fam in ("streetlight", "courtyard_light", "hydrant", "meter", "bollard") and not bldg_u.is_empty:
            pt = Point(x_nu, y_nu)
            dwall = bldg_u.distance(pt)
            if dwall < TIER1_POLE_WALL_CLEAR_M:
                q = nearest_points(bldg_u, pt)[0]
                if dwall > 1e-3:
                    k = TIER1_POLE_WALL_CLEAR_M / dwall
                    x_nu, y_nu = q.x + (x_nu - q.x) * k, q.y + (y_nu - q.y) * k
                    t1_wall_nudged += 1
        if row.get("ground") and ground_plant_crowded(row["socket"], fam, x_nu, y_nu, placed_by_family):
            t1_crown += 1  # a front-yard birch / shrub inside an existing street or courtyard tree's crown
            continue
        if z_rel < 1.0 and tier1_cross_conflict(fam, x_nu, y_nu, placed_by_family):
            t1_cross += 1
            continue
        if fam == "tree" and z_rel < 1.0 and not bldg_u.is_empty and bldg_u.distance(Point(x_nu, y_nu)) < TIER1_TREE_FACADE_CLEAR_M:
            t1_tree_facade += 1  # narrow sidewalk: no room for a crown between curb and storefront canopy
            continue
        if sky_prop_violations([(row["socket"], x_nu, y_nu, z_rel)], footprint_list):
            t1_sky_dropped += 1
            continue
        hdg_nu = row["heading_deg"]
        row_arch = socket_to_prop.get(row["socket"], "")
        if row.get("front_dir_nu"):
            # site-anchored front (plaza bench toward its plaza, bleachers toward the court, booth toward the lot)
            hdg_nu = front_heading_deg(orientation, row_arch, *row["front_dir_nu"])
            t1_oriented += 1
        elif row.get("auto_orient"):
            hdg_nu = tier1_auto_heading(orientation, row_arch, x_nu, y_nu, road_u, hdg_nu)
            t1_oriented += 1
        if row.get("panel"):
            x_nu, y_nu = panel_pivot_xy(orientation, row_arch, x_nu, y_nu, hdg_nu)  # model's low-X end on the slot start
        else:
            x_nu, y_nu = centered_pivot_xy(orientation, row_arch, x_nu, y_nu, hdg_nu)
        wx, wy = nu_to_world(x_nu, y_nu)
        _emit_prop(row["socket"], wx, wy, pad_z + z_rel, (rot_deg + hdg_nu) % 360.0, lod=200.0,
                   scale=float(row.get("scale") or 1.0))
        placed_by_family.setdefault(fam, []).append((x_nu, y_nu))
        t1_emitted += 1
    t1_status.update({"emitted": t1_emitted, "dropped_sky": t1_sky_dropped, "dedup_against_dressing": t1_dedup,
                      "wall_nudged": t1_wall_nudged, "auto_oriented": t1_oriented, "cross_family_cleared": t1_cross,
                      "tree_facade_cleared": t1_tree_facade, "ground_plant_crown_cleared": t1_crown})

    kit_sockets_path = repo_root / "assets" / "kit_of_parts" / "native_prop_sockets.json"
    kit_sockets = json.loads(kit_sockets_path.read_text(encoding="utf-8")) if kit_sockets_path.is_file() else {}
    t2_rows, t2_status = load_tier2_modular_kit_placements(site_gis_dir, known_kits=set(kit_sockets) or None)
    t2_emitted = t2_sky_dropped = 0
    for inst in expand_kit_native_sockets(t2_rows, kit_sockets):
        x_nu, y_nu = inst["xy_nu"]
        if sky_prop_violations([(inst["kit"], x_nu, y_nu, float(inst["z_m"]))], footprint_list):
            t2_sky_dropped += 1
            continue
        wx, wy = nu_to_world(x_nu, y_nu)
        used_names.append(inst["archetype"])
        entities.append(
            EntityDef(
                archetype_name=inst["archetype"],
                position=Vector3(float(wx), float(wy), float(pad_z + inst["z_m"])),
                rotation=heading_deg_to_ymap_quat((rot_deg + inst["heading_deg"]) % 360.0),
                flags=int(YmapEntityFlags.IS_FIXED),
                parent_index=-1,
                lod_dist=200.0,
                child_lod_dist=0.0,
                lod_level=YmapLodLevel.DEPTH_ORPHANHD,
                num_children=0,
            )
        )
        t2_emitted += 1
    t2_status.update({"emitted_native_props": t2_emitted, "dropped_sky": t2_sky_dropped})

    if qa is not None:
        qa["rooftop"] = {
            "placed": roof_count,
            "rejected_no_fit": roof_rejected,
            "water_tanks": roof_tanks,
            "cell_masts": roof_masts,
            "insets_m": dict(ROOFTOP_PROP_INSET_M),
            "sky_violations": sky_prop_violations(roof_props_nu, footprint_list),
        }
        qa["tier1_native_placements"] = t1_status
        qa["ground_native_placements"] = g_status
        qa["tier2_modular_kit_placements"] = t2_status
        o_bad, o_checked = orientation_violations(directional_nu, roadbeds=road_u, orientation=orientation)
        qa["prop_orientation"] = {"checked": o_checked, "violations": o_bad[:40], "violation_count": len(o_bad)}
        qa["park_footpath_exclusion_m2"] = round(float(footpath_u.area), 1)
    return entities, breakable_added


def _ground_cover_union(cl: dict[str, Any], key: str) -> Any:
    """Union of a Phase 5A `ground_cover` ring list (campus_lawn / yard_turf / bare_soil)."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    polys = []
    for item in ((cl.get("ground_cover") or {}).get(key) or []):
        ext = item.get("ext") if isinstance(item, dict) else item
        if ext and len(ext) >= 3:
            pg = Polygon(ext, item.get("holes", []) if isinstance(item, dict) else [])
            pg = pg if pg.is_valid else pg.buffer(0)
            if not pg.is_empty:
                polys.append(pg)
    return unary_union(polys) if polys else Polygon()


def slot_grass_instance_cap(slot_id: str, manifest: dict[str, Any], slots_manifest_path: Path | None = None) -> int:
    """Grass instance cap: `grass_max_instances` from the mlo_manifest, else the slot's record in
    `config/slots_manifest.json`, else `GrassSettings.max_instances_total` (data-driven, no slot ids here)."""
    if manifest.get("grass_max_instances"):
        return int(manifest["grass_max_instances"])
    path = Path(slots_manifest_path) if slots_manifest_path else Path(__file__).resolve().parents[3] / "config" / "slots_manifest.json"
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
        rows = rows.get("slots", []) if isinstance(rows, dict) else rows
        for row in rows:
            if isinstance(row, dict) and row.get("slot_id") == slot_id and row.get("grass_max_instances"):
                return int(row["grass_max_instances"])
    except (OSError, ValueError):
        pass
    return GrassSettings().max_instances_total


def _plan_slot_grass(
    *,
    slot_id: str,
    manifest: dict[str, Any],
    ext_pos_default: list[float],
    ext_hdg_default: float,
    mlo_world_pos: list[float],
    pad_z: float,
) -> tuple[list[Any], dict[str, Any]]:
    """Plan grass batches over the slot's `grass_parks` partition (empty when inputs are missing)."""
    stats: dict[str, Any] = {"batches": 0, "instances": 0}
    if not slot_id:
        return [], stats
    repo_root = Path(__file__).resolve().parents[3]
    cl_path = repo_root / "refs" / "mlo_ground_truth" / slot_id / "site_gis" / "site_compiled_layers.json"
    if not cl_path.is_file():
        return [], stats
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    cl = json.loads(cl_path.read_text(encoding="utf-8"))
    tx0, ty0, co, sn, _rot = _fit_nu_to_world_transform(cl, manifest, ext_pos_default, ext_hdg_default)

    def nu_to_world(nx: float, ny: float) -> tuple[float, float]:
        return (tx0 + co * nx - sn * ny, ty0 + sn * nx + co * ny)

    def _union(key: str) -> Any:
        polys = []
        for item in (cl.get("layer0_partition_rings") or {}).get(key) or []:
            ext = item.get("ext") if isinstance(item, dict) else item
            holes = item.get("holes", []) if isinstance(item, dict) else []
            if ext and len(ext) >= 3:
                pg = Polygon(ext, holes)
                pg = pg if pg.is_valid else pg.buffer(0)
                if not pg.is_empty:
                    polys.append(pg)
        return unary_union(polys) if polys else Polygon()

    dx_m, dy_m = float(mlo_world_pos[0]) - tx0, float(mlo_world_pos[1]) - ty0
    focus = (co * dx_m + sn * dy_m, -sn * dx_m + co * dy_m)
    cap = slot_grass_instance_cap(slot_id, manifest)
    # Grass ground surface renders at +0.04 m above the pad (Layer 0 grass_parks z); footpaths stay bare
    return plan_grass_batches(
        _union("grass_parks"),
        nu_to_world=nu_to_world,
        ground_z=pad_z + 0.04,
        buildings_nu=_union("buildings"),
        # bare soil, mulch beds, gravel and riprap (ground grammar `no_grass_rings`) never grow grass batches
        blockers_nu=unary_union([g for g in (_union("park_footpaths"), _ground_cover_union(cl, "bare_soil_rings"),
                                             _ground_cover_union(cl, "no_grass_rings")) if not g.is_empty]),
        paved_nu=_paved_union(cl, _union),
        focus_nu=focus,
        settings=GrassSettings(max_instances_total=cap),
    )


GRASS_PAVED_LAYERS = ("park_footpaths", "sidewalks", "plazas_and_parking_lots", "playgrounds", "pitches_and_pools", "roadbeds", "raised_medians")


def _paved_union(cl: dict[str, Any], layer_union: Any) -> Any:
    """Every hard surface grass must stay clear of: paved Layer 0 partitions + bike-lane surface tris."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    parts = [layer_union(k) for k in GRASS_PAVED_LAYERS]
    tris = [Polygon([p[:2] for p in t]) for t in cl.get("bike_lane_surface_tris") or [] if len(t) == 3]
    parts.append(unary_union([t for t in tris if t.is_valid and t.area > 1e-6]) if tris else Polygon())
    parts = [g for g in parts if g is not None and not g.is_empty]
    return unary_union(parts) if parts else Polygon()


def _resolve_bound_material_and_flags(mat_name: str, *, is_stair_hint: bool = False) -> tuple[BoundMaterialType, int]:
    ml = mat_name.strip().lower()
    tag = MATERIAL_TO_COLLISION_TAG.get(mat_name)
    if tag is None:
        for k, v in MATERIAL_TO_COLLISION_TAG.items():
            if k.lower() == ml:
                tag = v
                break
    bmat_type = COLLISION_TAG_TO_BOUND_MATERIAL.get(tag or "", BoundMaterialType.CONCRETE)
    pflags = int(MATERIAL_TO_POLYFLAGS.get(ml, 0))
    if is_stair_hint:
        pflags |= POLYFLAG_STAIRS
    return bmat_type, pflags


def _extract_room_triangles_gta(
    glb_path: Path,
    room_id: int,
    mat_pair_to_idx: dict[tuple[int, BoundMaterialType, int], int],
    bound_materials: list[BoundMaterial],
    triangles: list[tuple[Vector3, Vector3, Vector3]],
    tri_mat_indices: list[int],
    *,
    room_name: str = "",
) -> int:
    """Append MLO-local Z-up collision triangles tagged with `room_id`, surface ID, and GTA V polyflags."""
    scene = trimesh.load(glb_path, force="scene", process=False)
    added = 0
    is_stair_room = "stair" in room_name.lower() or "hall" in room_name.lower() or "foyer" in room_name.lower()
    for _geom_name, geom, node_mat in _iter_scene_meshes_yup(scene):
        mat_obj = getattr(geom.visual, "material", None)
        mat_name = str(getattr(mat_obj, "name", "") or "")
        if mat_name.strip().lower() in NON_COLLIDING_MATERIAL_NAMES:
            continue

        verts_yup = np.asarray(geom.vertices, dtype=np.float64)
        verts_world_yup = (verts_yup @ node_mat[:3, :3].T) + node_mat[:3, 3]
        verts_gta = gltf_yup_to_gta_zup(verts_world_yup)
        det_node = float(np.linalg.det(node_mat[:3, :3]))
        faces = np.asarray(geom.faces, dtype=np.int64)
        vec_pool = [Vector3(float(v[0]), float(v[1]), float(v[2])) for v in verts_gta]

        base_bmat, base_flags = _resolve_bound_material_and_flags(mat_name, is_stair_hint=False)
        stair_bmat, stair_flags = _resolve_bound_material_and_flags(mat_name, is_stair_hint=True)

        for face in faces:
            i0, i1, i2 = int(face[0]), int(face[1]), int(face[2])
            if det_node < 0.0:
                i1, i2 = i2, i1
            p0, p1, p2 = verts_gta[i0], verts_gta[i1], verts_gta[i2]
            e1 = p1 - p0
            e2 = p2 - p0
            cross = np.cross(e1, e2)
            area2 = float(np.linalg.norm(cross))
            if area2 < 1e-6:
                continue  # skip degenerate zero-area collision triangles

            # Tag horizontal staircase / stoop treads with POLYFLAG_STAIRS for smooth ped traversal
            nz = float(cross[2]) / area2
            z_avg = float(p0[2] + p1[2] + p2[2]) / 3.0
            is_tread = is_stair_room and nz > 0.92 and 0.18 <= z_avg <= 2.5 and (0.5 * area2) < 1.2
            bmat_type = stair_bmat if is_tread else base_bmat
            pflags = stair_flags if is_tread else base_flags

            key = (int(room_id), bmat_type, pflags)
            mat_idx = mat_pair_to_idx.get(key)
            if mat_idx is None:
                mat_idx = len(bound_materials)
                bound_materials.append(BoundMaterial(type=bmat_type, room_id=int(room_id), flags=pflags))
                mat_pair_to_idx[key] = mat_idx

            triangles.append((vec_pool[i0], vec_pool[i1], vec_pool[i2]))
            tri_mat_indices.append(mat_idx)
            added += 1
    return added


def _compile_exterior_chunk_ybn(
    glb_path: Path,
    out_ybn_path: Path,
    *,
    world_pos: tuple[float, float, float],
    heading_deg: float,
    game_target: GameTarget,
) -> tuple[int, int]:
    """Compile a world-space static exterior `.ybn` with GTA V surface IDs & polyflags (skipping water)."""
    ox, oy, oz = (float(v) for v in world_pos)
    rad = math.radians(float(heading_deg))
    cos_h, sin_h = math.cos(rad), math.sin(rad)

    scene = trimesh.load(glb_path, force="scene", process=False)
    bound_materials: list[BoundMaterial] = []
    mat_key_to_idx: dict[tuple[BoundMaterialType, int], int] = {}
    triangles: list[tuple[Vector3, Vector3, Vector3]] = []
    tri_mat_indices: list[int] = []

    for _geom_name, geom, node_mat in _iter_scene_meshes_yup(scene):
        mat_obj = getattr(geom.visual, "material", None)
        mat_name = str(getattr(mat_obj, "name", "") or "")
        if mat_name.strip().lower() in NON_COLLIDING_MATERIAL_NAMES:
            continue

        bmat_type, pflags = _resolve_bound_material_and_flags(mat_name)
        key = (bmat_type, pflags)
        mat_idx = mat_key_to_idx.get(key)
        if mat_idx is None:
            mat_idx = len(bound_materials)
            bound_materials.append(BoundMaterial(type=bmat_type, flags=pflags))
            mat_key_to_idx[key] = mat_idx

        verts_yup = np.asarray(geom.vertices, dtype=np.float64)
        verts_world_yup = (verts_yup @ node_mat[:3, :3].T) + node_mat[:3, 3]
        verts_gta = gltf_yup_to_gta_zup(verts_world_yup)
        det_node = float(np.linalg.det(node_mat[:3, :3]))

        # Rotate local GTA Z-up vertices by +heading_deg and translate by (ox, oy, oz)
        wx = ox + verts_gta[:, 0] * cos_h - verts_gta[:, 1] * sin_h
        wy = oy + verts_gta[:, 0] * sin_h + verts_gta[:, 1] * cos_h
        wz = oz + verts_gta[:, 2]
        vec_pool = [Vector3(float(wx[k]), float(wy[k]), float(wz[k])) for k in range(len(verts_gta))]

        faces = np.asarray(geom.faces, dtype=np.int64)
        for face in faces:
            i0, i1, i2 = int(face[0]), int(face[1]), int(face[2])
            if det_node < 0.0:
                i1, i2 = i2, i1
            e1x, e1y, e1z = wx[i1] - wx[i0], wy[i1] - wy[i0], wz[i1] - wz[i0]
            e2x, e2y, e2z = wx[i2] - wx[i0], wy[i2] - wy[i0], wz[i2] - wz[i0]
            cx = e1y * e2z - e1z * e2y
            cy = e1z * e2x - e1x * e2z
            cz = e1x * e2y - e1y * e2x
            if (cx * cx + cy * cy + cz * cz) < 1e-12:
                continue
            triangles.append((vec_pool[i0], vec_pool[i1], vec_pool[i2]))
            tri_mat_indices.append(mat_idx)

    if not triangles:
        return 0, 0

    comp_bound = build_bound_from_triangles(
        triangles,
        materials=bound_materials,
        triangle_material_indices=tri_mat_indices,
    )
    ybn_res = Ybn.from_bound(comp_bound, game=game_target, path=str(out_ybn_path))
    out_ybn_path.parent.mkdir(parents=True, exist_ok=True)
    save_ybn(ybn_res, out_ybn_path, game=game_target)
    return out_ybn_path.stat().st_size, len(triangles)


def compile_mlo_to_fivem(
    mlo_dir: Path,
    out_resource_dir: Path,
    *,
    game: str | GameTarget = "gta5_enhanced",
    prop_map_path: Path = DEFAULT_PROP_MAP_PATH,
    texconv_path: Path = DEFAULT_TEXCONV_PATH,
    shared_txd_name: str | None = None,
    shared_txd_textures: list[str] | None = None,
    asset_id: str | None = None,
) -> dict[str, Any]:
    """Compile a Layer 2 `mlo_manifest.json` package into a standalone FiveM MLO + exterior resource.

    `asset_id` overrides the name every archetype / stream file is derived from (default: the manifest
    `mlo_id`). Dev hot-reload passes a per-deploy revision (`<mlo_id>_r<rev>`): a connected client keeps
    archetypes it registered at connect time, so only fresh names let a rebuilt MLO swap without reconnecting."""
    mlo_dir = Path(mlo_dir)
    out_resource_dir = Path(out_resource_dir)
    game_target = coerce_game_target(game)

    manifest_path = mlo_dir / "mlo_manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Missing mlo_manifest.json in {mlo_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    prop_map_doc = json.loads(Path(prop_map_path).read_text(encoding="utf-8"))
    socket_to_prop: dict[str, str] = {
        str(k): str(v) for k, v in (prop_map_doc.get("sockets") or {}).items()
    }

    base_id = _sanitize_rage_name(manifest.get("mlo_id") or mlo_dir.name)
    mlo_id = _sanitize_rage_name(asset_id) if asset_id else base_id

    def _asset_name(stem: str) -> str:
        """Drawable / bounds name from a GLB stem, carried over to the (revisioned) asset id."""
        nm = _sanitize_rage_name(stem)
        return mlo_id + nm[len(base_id):] if mlo_id != base_id and nm.startswith(base_id) else nm
    txd_name = f"{mlo_id}_pbr"
    stream_folder = "stream_enhanced" if game_target is GameTarget.GTA5_ENHANCED else "stream"
    stream_dir = out_resource_dir / stream_folder
    if stream_dir.is_dir():
        shutil.rmtree(stream_dir)
    stream_dir.mkdir(parents=True, exist_ok=True)
    other_stream = out_resource_dir / ("stream" if stream_folder == "stream_enhanced" else "stream_enhanced")
    if other_stream.is_dir():
        shutil.rmtree(other_stream)

    # 1. Shared Parent TXD (`nyc_shared_pbr`) via gtxd.ymt + tiny override `.ytd` (< 4 KB)
    #    OR fallback to full per-slot `.ytd` when called standalone without shared TXD textures.
    resolved_shared_txd = str(shared_txd_name or manifest.get("shared_txd") or "").strip()
    ytd_path = stream_dir / f"{txd_name}.ytd"
    gtxd_rel: str | None = None
    gtxd_bytes = 0
    txd_relationships: list[dict[str, str]] = []
    # When all materials resolve against the shared city-wide PBR TXD (`nyc_shared_pbr`),
    # bind every archetype's `texture_dictionary` directly to `resolved_shared_txd` so
    # GTA V Enhanced (Gen9) resolves Diffuse/Bump/Spec samplers natively without relying
    # on a 1x1 stub `.ytd` + GTXD parenting indirection.
    archetype_txd_name = txd_name

    if resolved_shared_txd and shared_txd_textures:
        archetype_txd_name = resolved_shared_txd
        ytd_tex_names = list(shared_txd_textures)
        ytd_bytes = _compile_minimal_override_ytd(ytd_path, game_target=game_target)
        gtxd_name = f"{mlo_id}_gtxd.ymt"
        gtxd_path = stream_dir / gtxd_name
        gtxd_obj = Gtxd.from_mapping({txd_name: resolved_shared_txd})
        save_gtxd(gtxd_obj, gtxd_path)
        gtxd_bytes = gtxd_path.stat().st_size
        gtxd_rel = f"{stream_folder}/{gtxd_name}"
        txd_relationships.append({"child": txd_name, "parent": resolved_shared_txd})
    else:
        pbr_dir = _resolve_slice_path(mlo_dir, manifest.get("pbr_dir", "pbr"))
        ytd_tex_names, ytd_bytes = _compile_pbr_ytd(
            pbr_dir,
            ytd_path,
            out_resource_dir / ".tmp_texconv",
            game_target=game_target,
            texconv_path=Path(texconv_path),
        )
        if resolved_shared_txd:
            # Still emit gtxd.ymt parenting record if manifest requested shared_txd
            gtxd_name = f"{mlo_id}_gtxd.ymt"
            gtxd_path = stream_dir / gtxd_name
            gtxd_obj = Gtxd.from_mapping({txd_name: resolved_shared_txd})
            save_gtxd(gtxd_obj, gtxd_path)
            gtxd_bytes = gtxd_path.stat().st_size
            gtxd_rel = f"{stream_folder}/{gtxd_name}"
            txd_relationships.append({"child": txd_name, "parent": resolved_shared_txd})

    env = manifest["envelope"]
    env_min = Vector3(*(float(c) for c in env["bb_min"]))
    env_max = Vector3(*(float(c) for c in env["bb_max"]))
    env_centre = Vector3(
        (env_min.x + env_max.x) * 0.5,
        (env_min.y + env_max.y) * 0.5,
        (env_min.z + env_max.z) * 0.5,
    )
    env_radius = float(
        np.linalg.norm([
            env_max.x - env_min.x,
            env_max.y - env_min.y,
            env_max.z - env_min.z,
        ])
        * 0.5
    )
    tight_streaming_radius_m = min(65.0, float(manifest.get("streaming_radius_m") or max(32.0, env_radius + 18.0)))

    mlo_arch = MloArchetype(
        name=mlo_id,
        asset_name=mlo_id,
        asset_type=ArchetypeAssetType.ASSETLESS,
        texture_dictionary=0,
        physics_dictionary=mlo_id,
        lod_dist=tight_streaming_radius_m,
        hd_texture_dist=min(HD_TEXTURE_DIST, tight_streaming_radius_m),
        flags=0,
        bb_min=env_min,
        bb_max=env_max,
        bs_centre=env_centre,
        bs_radius=max(1.0, env_radius),
        mlo_flags=int(MloInteriorFlags.ALLOW_RUN),
    )

    drawable_archetypes: list[BaseArchetypeDef] = []
    ydr_sizes: dict[str, int] = {}
    extra_ybn_sizes: dict[str, int] = {}
    bound_materials: list[BoundMaterial] = []
    mat_pair_to_idx: dict[tuple[int, BoundMaterialType, int], int] = {}
    triangles: list[tuple[Vector3, Vector3, Vector3]] = []
    tri_mat_indices: list[int] = []
    used_names: list[str] = [mlo_id, txd_name, *ytd_tex_names]
    if resolved_shared_txd:
        used_names.append(resolved_shared_txd)

    mlo_wpos = manifest.get("world_position") or [0.0, 0.0, 0.0]
    mlo_hdg = float(manifest.get("heading_deg", 0.0))
    exterior_shell_placements: list[tuple[str, Path]] = []

    rooms_raw = sorted(manifest.get("rooms") or [], key=lambda r: int(r["index"]))
    for room_spec in rooms_raw:
        r_idx = int(room_spec["index"])
        r_name = str(room_spec["name"])
        r_min = Vector3(*(float(c) for c in room_spec["bb_min"]))
        r_max = Vector3(*(float(c) for c in room_spec["bb_max"]))
        r_flags = 0 if r_idx == 0 else int(RoomFlags.FORCE_DIR_LIGHT_ON)
        tc_name = str(room_spec.get("timecycle") or "") if r_idx > 0 else ""
        if tc_name == "int_GasStation":
            tc_name = "int_apt_mid"
        if tc_name:
            used_names.append(tc_name)
        mlo_arch.room(
            r_name,
            bb_min=r_min,
            bb_max=r_max,
            blend=1.0,
            flags=r_flags,
            timecycle_name=tc_name or 0,
        )

        glb_rel = room_spec.get("glb")
        if glb_rel:
            glb_path = _resolve_slice_path(mlo_dir, glb_rel)
            if glb_path is None or not glb_path.is_file():
                raise FileNotFoundError(f"Missing MLO room GLB {glb_rel} in {mlo_dir}")
            mesh_arch = _asset_name(glb_path.stem)
            used_names.append(mesh_arch)
            ydr_path = stream_dir / f"{mesh_arch}.ydr"
            ydr_bytes, (bb_min, bb_max, bs_centre, bs_radius) = _compile_glb_to_ydr(
                glb_path,
                ydr_path,
                archetype_name=mesh_arch,
                available_textures=ytd_tex_names,
                game_target=game_target,
            )
            ydr_sizes[f"{stream_folder}/{mesh_arch}.ydr"] = ydr_bytes
            is_ext_shell = (r_idx == 0) or bool(room_spec.get("is_exterior_shell"))
            room_lod = 300.0 if is_ext_shell else 55.0
            drawable_archetypes.append(
                BaseArchetypeDef(
                    name=mesh_arch,
                    asset_name=mesh_arch,
                    asset_type=ArchetypeAssetType.DRAWABLE,
                    texture_dictionary=archetype_txd_name,
                    physics_dictionary=0,
                    lod_dist=room_lod,
                    hd_texture_dist=HD_TEXTURE_DIST if is_ext_shell else 45.0,
                    flags=int(ArchetypeFlags.IS_FIXED),
                    bb_min=bb_min,
                    bb_max=bb_max,
                    bs_centre=bs_centre,
                    bs_radius=bs_radius,
                )
            )
            if is_ext_shell:
                # GTA V does NOT render Room 0 (`limbo`) drawables as external world geometry.
                # Place the hero building's exterior shell directly into `_ext.ymap` (plus static `.ybn`)
                # so the building renders solidly from 0..300m with zero ground hole while portals stay open!
                exterior_shell_placements.append((mesh_arch, glb_path))
            else:
                mlo_arch.entity(
                    mesh_arch,
                    room=r_name,
                    position=Vector3(0.0, 0.0, 0.0),
                    rotation=Quaternion(0.0, 0.0, 0.0, 1.0),
                    flags=int(YmapEntityFlags.IS_FIXED),
                    lod_dist=room_lod,
                )
            _extract_room_triangles_gta(
                glb_path,
                r_idx,
                mat_pair_to_idx,
                bound_materials,
                triangles,
                tri_mat_indices,
                room_name=r_name,
            )

    # 3. Portals
    for p_spec in manifest.get("portals") or []:
        corners = [Vector3(*(float(c) for c in pt)) for pt in p_spec["corners"]]
        is_ext = bool(p_spec.get("exterior") or int(p_spec["room_to"]) == 0 or int(p_spec["room_from"]) == 0)
        p_flags = (
            int(
                PortalFlags.MIRROR_CAN_SEE_EXTERIOR_VIEW
                | PortalFlags.MIRROR_CAN_SEE_DIRECTIONAL_LIGHT
                | PortalFlags.USE_LIGHT_BLEED
            )
            if is_ext
            else int(PortalFlags.USE_LIGHT_BLEED)
        )
        mlo_arch.portal(
            int(p_spec["room_from"]),
            int(p_spec["room_to"]),
            corners=corners,
            flags=p_flags,
        )

    # 4. Interior mapped prop sockets
    unmapped_sockets: list[str] = []
    for sock in manifest.get("prop_sockets") or []:
        sname = str(sock["socket"])
        vprop = socket_to_prop.get(sname)
        if not vprop:
            unmapped_sockets.append(sname)
            continue
        used_names.append(vprop)
        mlo_arch.entity(
            vprop,
            room=sock.get("room", 1),
            position=Vector3(float(sock["x"]), float(sock["y"]), float(sock.get("z", 0.0))),
            rotation=heading_deg_to_ymap_quat(float(sock.get("heading_deg", 0.0))),
            flags=int(YmapEntityFlags.IS_FIXED),
            lod_dist=45.0,
        )

    mlo_arch.build()
    mlo_arch.validate().raise_for_errors()

    # 5. Compile room-tagged MLO `.ybn` collision & validate against `mlo_arch`
    ybn_path = stream_dir / f"{mlo_id}.ybn"
    comp_bound = build_bound_from_triangles(
        triangles,
        materials=bound_materials,
        triangle_material_indices=tri_mat_indices,
    )
    ybn_res = Ybn.from_bound(comp_bound, game=game_target, path=str(ybn_path))
    mlo_arch.validate_collision(ybn_res).raise_for_errors()
    save_ybn(ybn_res, ybn_path, game=game_target)
    ybn_bytes = ybn_path.stat().st_size

    # 5B. Compile Exterior City Block Chunks (`HD -> LOD -> SLOD1`), 2dfx Lights & Static `.ybn`
    ext_chunks_raw = manifest.get("exterior_chunks") or []
    lights_2dfx_raw = manifest.get("lights_2dfx") or []
    ext_slod_entities: list[EntityDef] = []
    ext_lod_entities: list[EntityDef] = []
    ext_hd_entities: list[EntityDef] = []
    ext_hd_tris = 0
    ext_lod_tris = 0
    ext_slod1_tris = 0
    ext_ybn_tris = 0
    lights_2dfx_compiled = 0
    breakable_curb_props = 0
    ext_pos_default = manifest.get("exterior_world_position") or manifest.get("world_position") or [0.0, 0.0, 0.0]
    ext_hdg_default = float(manifest.get("exterior_heading_deg", manifest.get("heading_deg", 0.0)))

    child_flags = int(YmapEntityFlags.IS_FIXED | YmapEntityFlags.LOD_IS_IN_PARENT_MAPDATA)
    for c_idx, chunk in enumerate(ext_chunks_raw):
        hd_rel = chunk.get("hd_glb")
        if not hd_rel:
            continue
        hd_glb_p = _resolve_slice_path(mlo_dir, hd_rel)
        if hd_glb_p is None or not hd_glb_p.is_file():
            continue

        c_pos_raw = chunk.get("world_position") or ext_pos_default
        c_pos = Vector3(float(c_pos_raw[0]), float(c_pos_raw[1]), float(c_pos_raw[2]))
        c_hdg = float(chunk.get("heading_deg", ext_hdg_default))
        c_quat = heading_deg_to_ymap_quat(c_hdg)

        hd_arch = _asset_name(hd_glb_p.stem)
        used_names.append(hd_arch)
        quad = str(chunk.get("quadrant") or "").lower()
        if quad in ("nw", "ne", "sw", "se"):
            chunk_lights = [
                lt for lt in lights_2dfx_raw
                if (
                    (quad == "nw" and float((lt.get("pos_local") or [0, 0])[0]) < 0.0 and float((lt.get("pos_local") or [0, 0])[1]) >= 0.0)
                    or (quad == "ne" and float((lt.get("pos_local") or [0, 0])[0]) >= 0.0 and float((lt.get("pos_local") or [0, 0])[1]) >= 0.0)
                    or (quad == "sw" and float((lt.get("pos_local") or [0, 0])[0]) < 0.0 and float((lt.get("pos_local") or [0, 0])[1]) < 0.0)
                    or (quad == "se" and float((lt.get("pos_local") or [0, 0])[0]) >= 0.0 and float((lt.get("pos_local") or [0, 0])[1]) < 0.0)
                )
            ]
        else:
            chunk_lights = lights_2dfx_raw if c_idx == 0 else None
        hd_ydr_p = stream_dir / f"{hd_arch}.ydr"
        hd_ydr_bytes, (h_min, h_max, h_ctr, h_rad) = _compile_glb_to_ydr(
            hd_glb_p,
            hd_ydr_p,
            archetype_name=hd_arch,
            available_textures=ytd_tex_names,
            game_target=game_target,
            lights_2dfx=chunk_lights,
        )
        if chunk_lights:
            lights_2dfx_compiled += min(64, len(chunk_lights))
        ydr_sizes[f"{stream_folder}/{hd_arch}.ydr"] = hd_ydr_bytes
        ext_hd_tris += int(chunk.get("hd_tris") or 0)
        drawable_archetypes.append(
            BaseArchetypeDef(
                name=hd_arch,
                asset_name=hd_arch,
                asset_type=ArchetypeAssetType.DRAWABLE,
                texture_dictionary=archetype_txd_name,
                physics_dictionary=0,
                lod_dist=600.0,
                hd_texture_dist=HD_TEXTURE_DIST,
                flags=int(ArchetypeFlags.IS_FIXED),
                bb_min=h_min,
                bb_max=h_max,
                bs_centre=h_ctr,
                bs_radius=h_rad,
            )
        )

        # Static world-space exterior physics `.ybn` (skipping water/pools, with GTA V surface IDs & polyflags)
        ext_ybn_p = stream_dir / f"{hd_arch}.ybn"
        ey_bytes, ey_tris = _compile_exterior_chunk_ybn(
            hd_glb_p,
            ext_ybn_p,
            world_pos=(c_pos.x, c_pos.y, c_pos.z),
            heading_deg=c_hdg,
            game_target=game_target,
        )
        if ey_bytes > 0:
            extra_ybn_sizes[f"{stream_folder}/{hd_arch}.ybn"] = ey_bytes
            ext_ybn_tris += ey_tris

        # LOD drawable (<= 25% tris)
        lod_rel = chunk.get("lod_glb")
        lod_glb_p = _resolve_slice_path(mlo_dir, lod_rel) if lod_rel else None
        lod_parent_idx = -1
        if lod_glb_p is not None and lod_glb_p.is_file():
            lod_arch = _asset_name(lod_glb_p.stem)
            used_names.append(lod_arch)
            lod_ydr_p = stream_dir / f"{lod_arch}.ydr"
            lod_ydr_bytes, (l_min, l_max, l_ctr, l_rad) = _compile_glb_to_ydr(
                lod_glb_p,
                lod_ydr_p,
                archetype_name=lod_arch,
                available_textures=ytd_tex_names,
                game_target=game_target,
            )
            ydr_sizes[f"{stream_folder}/{lod_arch}.ydr"] = lod_ydr_bytes
            ext_lod_tris += int(chunk.get("lod_tris") or 0)
            drawable_archetypes.append(
                BaseArchetypeDef(
                    name=lod_arch,
                    asset_name=lod_arch,
                    asset_type=ArchetypeAssetType.DRAWABLE,
                    texture_dictionary=archetype_txd_name,
                    physics_dictionary=0,
                    lod_dist=1100.0,
                    hd_texture_dist=HD_TEXTURE_DIST,
                    flags=int(ArchetypeFlags.IS_FIXED),
                    bb_min=l_min,
                    bb_max=l_max,
                    bs_centre=l_ctr,
                    bs_radius=l_rad,
                )
            )

            # SLOD1 drawable (<= 5% tris)
            slod_rel = chunk.get("slod1_glb")
            slod_glb_p = _resolve_slice_path(mlo_dir, slod_rel) if slod_rel else None
            slod_parent_idx = -1
            if slod_glb_p is not None and slod_glb_p.is_file():
                slod_arch = _asset_name(slod_glb_p.stem)
                used_names.append(slod_arch)
                slod_ydr_p = stream_dir / f"{slod_arch}.ydr"
                slod_ydr_bytes, (s_min, s_max, s_ctr, s_rad) = _compile_glb_to_ydr(
                    slod_glb_p,
                    slod_ydr_p,
                    archetype_name=slod_arch,
                    available_textures=ytd_tex_names,
                    game_target=game_target,
                )
                ydr_sizes[f"{stream_folder}/{slod_arch}.ydr"] = slod_ydr_bytes
                ext_slod1_tris += int(chunk.get("slod1_tris") or 0)
                drawable_archetypes.append(
                    BaseArchetypeDef(
                        name=slod_arch,
                        asset_name=slod_arch,
                        asset_type=ArchetypeAssetType.DRAWABLE,
                        texture_dictionary=archetype_txd_name,
                        physics_dictionary=0,
                        lod_dist=2400.0,
                        hd_texture_dist=HD_TEXTURE_DIST,
                        flags=int(ArchetypeFlags.IS_FIXED),
                        bb_min=s_min,
                        bb_max=s_max,
                        bs_centre=s_ctr,
                        bs_radius=s_rad,
                    )
                )
                slod_parent_idx = len(ext_slod_entities)
                ext_slod_entities.append(
                    EntityDef(
                        archetype_name=slod_arch,
                        position=c_pos,
                        rotation=c_quat,
                        flags=int(YmapEntityFlags.IS_FIXED),
                        parent_index=-1,
                        lod_dist=2400.0,
                        child_lod_dist=1100.0,
                        lod_level=YmapLodLevel.DEPTH_SLOD1,
                        num_children=1,
                    )
                )

            lod_parent_idx = len(ext_lod_entities)
            ext_lod_entities.append(
                EntityDef(
                    archetype_name=lod_arch,
                    position=c_pos,
                    rotation=c_quat,
                    flags=child_flags if slod_parent_idx >= 0 else int(YmapEntityFlags.IS_FIXED),
                    parent_index=slod_parent_idx,
                    lod_dist=1100.0,
                    child_lod_dist=600.0,
                    lod_level=YmapLodLevel.DEPTH_LOD,
                    num_children=1,
                )
            )

        ext_hd_entities.append(
            EntityDef(
                archetype_name=hd_arch,
                position=c_pos,
                rotation=c_quat,
                flags=child_flags if lod_parent_idx >= 0 else int(YmapEntityFlags.IS_FIXED),
                parent_index=lod_parent_idx,
                lod_dist=600.0,
                child_lod_dist=0.0,
                lod_level=YmapLodLevel.DEPTH_HD if lod_parent_idx >= 0 else YmapLodLevel.DEPTH_ORPHANHD,
                num_children=0,
            )
        )

    # Exterior street props (curbside breakables omit IS_FIXED so vehicles can knock them over!)
    ext_rad = math.radians(ext_hdg_default)
    cos_e, sin_e = math.cos(ext_rad), math.sin(ext_rad)
    for sock in manifest.get("exterior_prop_sockets") or []:
        sname = str(sock["socket"])
        vprop = socket_to_prop.get(sname)
        if not vprop:
            unmapped_sockets.append(sname)
            continue
        used_names.append(vprop)
        lx, ly, lz = float(sock["x"]), float(sock["y"]), float(sock.get("z", 0.0))
        wx = float(ext_pos_default[0]) + lx * cos_e - ly * sin_e
        wy = float(ext_pos_default[1]) + lx * sin_e + ly * cos_e
        wz = float(ext_pos_default[2]) + lz
        w_hdg = (ext_hdg_default + float(sock.get("heading_deg", 0.0))) % 360.0
        is_breakable = sname.strip().lower() in BREAKABLE_CURB_SOCKETS
        if is_breakable:
            breakable_curb_props += 1
        ext_hd_entities.append(
            EntityDef(
                archetype_name=vprop,
                position=Vector3(wx, wy, wz),
                rotation=heading_deg_to_ymap_quat(w_hdg),
                flags=0 if is_breakable else int(YmapEntityFlags.IS_FIXED),
                parent_index=-1,
                lod_dist=ORPHAN_PROP_LOD_DIST,
                child_lod_dist=0.0,
                lod_level=YmapLodLevel.DEPTH_ORPHANHD,
                num_children=0,
            )
        )

    # Place hero MLO exterior building shells (`limbo`) in `_ext.ymap` + static exterior `.ybn`
    for shell_arch, shell_glb in exterior_shell_placements:
        ext_hd_entities.append(
            EntityDef(
                archetype_name=shell_arch,
                position=Vector3(float(mlo_wpos[0]), float(mlo_wpos[1]), float(mlo_wpos[2])),
                rotation=heading_deg_to_ymap_quat(mlo_hdg),
                flags=int(YmapEntityFlags.IS_FIXED),
                parent_index=-1,
                lod_dist=300.0,
                child_lod_dist=0.0,
                lod_level=YmapLodLevel.DEPTH_ORPHANHD,
                num_children=0,
            )
        )
        shell_ybn_p = stream_dir / f"{shell_arch}.ybn"
        sy_bytes, sy_tris = _compile_exterior_chunk_ybn(
            shell_glb,
            shell_ybn_p,
            world_pos=(float(mlo_wpos[0]), float(mlo_wpos[1]), float(mlo_wpos[2])),
            heading_deg=mlo_hdg,
            game_target=game_target,
        )
        if sy_bytes > 0:
            extra_ybn_sizes[f"{stream_folder}/{shell_arch}.ybn"] = sy_bytes
            ext_ybn_tris += sy_tris

    # Native Rockstar GTA V rooftop HVAC/vents/dishes, curbside NYC grit & park foliage
    dressing_qa: dict[str, Any] = {}
    dressing_ents, dressing_brk = _collect_native_gtav_dressing_entities(
        slot_id=str(manifest.get("slot_id") or ""),
        pad_z=float(manifest.get("pad_z", mlo_wpos[2])),
        manifest=manifest,
        socket_to_prop=socket_to_prop,
        ext_pos_default=ext_pos_default,
        ext_hdg_default=ext_hdg_default,
        mlo_world_pos=mlo_wpos,
        used_names=used_names,
        qa=dressing_qa,
        orientation=load_orientation(prop_map_doc),
    )
    if dressing_ents:
        ext_hd_entities.extend(dressing_ents)
        breakable_curb_props += dressing_brk

    # Dedicated Rockstar overlay drawables: `*_det.ydr` (curb/oil/wall weathering decals) & `*_em.ydr` (night windows)
    ext_origin_vec = Vector3(float(ext_pos_default[0]), float(ext_pos_default[1]), float(ext_pos_default[2]))
    ext_origin_quat = heading_deg_to_ymap_quat(ext_hdg_default)
    det_arch = f"{mlo_id}_det"
    det_ydr_p = stream_dir / f"{det_arch}.ydr"
    det_res = _compile_rockstar_decal_ydr(
        slot_id=str(manifest.get("slot_id") or ""),
        archetype_name=det_arch,
        out_ydr_path=det_ydr_p,
        manifest=manifest,
        ext_pos_default=ext_pos_default,
        ext_hdg_default=ext_hdg_default,
        mlo_world_pos=mlo_wpos,
        available_textures=ytd_tex_names,
        game_target=game_target,
        stats_out=dressing_qa.setdefault("decals", {}),
    )
    if det_res is not None:
        det_bytes, (d_min, d_max, d_ctr, d_rad) = det_res
        used_names.append(det_arch)
        ydr_sizes[f"{stream_folder}/{det_arch}.ydr"] = det_bytes
        drawable_archetypes.append(
            BaseArchetypeDef(
                name=det_arch,
                asset_name=det_arch,
                asset_type=ArchetypeAssetType.DRAWABLE,
                texture_dictionary=archetype_txd_name,
                physics_dictionary=0,
                lod_dist=260.0,
                hd_texture_dist=200.0,
                flags=int(ArchetypeFlags.IS_FIXED),
                bb_min=d_min,
                bb_max=d_max,
                bs_centre=d_ctr,
                bs_radius=d_rad,
            )
        )
        ext_hd_entities.append(
            EntityDef(
                archetype_name=det_arch,
                position=ext_origin_vec,
                rotation=ext_origin_quat,
                flags=int(YmapEntityFlags.IS_FIXED),
                parent_index=-1,
                lod_dist=260.0,
                child_lod_dist=0.0,
                lod_level=YmapLodLevel.DEPTH_ORPHANHD,
                num_children=0,
            )
        )

    hd_glb_paths = [
        p
        for ch in (manifest.get("exterior_chunks") or [])
        for p in [_resolve_slice_path(mlo_dir, ch.get("hd_glb"))]
        if p is not None and p.is_file()
    ]
    em_arch = f"{mlo_id}_em"
    em_ydr_p = stream_dir / f"{em_arch}.ydr"
    em_res = _compile_rockstar_emissive_ydr(
        hd_glb_paths=hd_glb_paths,
        archetype_name=em_arch,
        out_ydr_path=em_ydr_p,
        available_textures=ytd_tex_names,
        game_target=game_target,
    )
    if em_res is not None:
        em_bytes, (e_min, e_max, e_ctr, e_rad) = em_res
        used_names.append(em_arch)
        ydr_sizes[f"{stream_folder}/{em_arch}.ydr"] = em_bytes
        drawable_archetypes.append(
            BaseArchetypeDef(
                name=em_arch,
                asset_name=em_arch,
                asset_type=ArchetypeAssetType.DRAWABLE,
                texture_dictionary=archetype_txd_name,
                physics_dictionary=0,
                lod_dist=350.0,
                hd_texture_dist=250.0,
                flags=int(ArchetypeFlags.IS_FIXED),
                bb_min=e_min,
                bb_max=e_max,
                bs_centre=e_ctr,
                bs_radius=e_rad,
            )
        )
        ext_hd_entities.append(
            EntityDef(
                archetype_name=em_arch,
                position=ext_origin_vec,
                rotation=ext_origin_quat,
                flags=int(YmapEntityFlags.IS_FIXED),
                parent_index=-1,
                lod_dist=350.0,
                child_lod_dist=0.0,
                lod_level=YmapLodLevel.DEPTH_ORPHANHD,
                num_children=0,
            )
        )

    # 6. Save `.ytyp` (MLO archetype + room drawables + exterior HD/LOD/SLOD1 drawables)
    ymap_name = f"{mlo_id}_milo_"
    ext_slod_ymap_name = f"{mlo_id}_ext_slod"
    ext_lod_ymap_name = f"{mlo_id}_ext_lod"
    ext_hd_ymap_name = f"{mlo_id}_ext"
    occl_ymap_name = f"{mlo_id}_occl"
    used_names.extend([ymap_name, ext_slod_ymap_name, ext_lod_ymap_name, ext_hd_ymap_name, occl_ymap_name])
    register_names(used_names)

    ytyp_obj = Ytyp(name=mlo_id, archetypes=[*drawable_archetypes, mlo_arch])
    ytyp_path = stream_dir / f"{mlo_id}.ytyp"
    save_ytyp(ytyp_obj, ytyp_path)
    ytyp_bytes = ytyp_path.stat().st_size

    # 7. Save MLO placement `.ymap` + Exterior 3-tier LOD `.ymap`s + Skyscraper `occl.ymap`
    wpos = manifest.get("world_position") or [0.0, 0.0, 0.0]
    hdg = float(manifest.get("heading_deg", 0.0))
    mlo_inst = MloInstanceDef(
        archetype_name=mlo_id,
        position=Vector3(float(wpos[0]), float(wpos[1]), float(wpos[2])),
        # MLO instances store a NON-inverted rotation (see `mlo_instance_quat`); the exterior shell entity in
        # `_ext.ymap` uses the inverted entity convention, so both decode to the same world heading.
        rotation=mlo_instance_quat(hdg),
        flags=int(YmapEntityFlags.IS_FIXED),
        lod_dist=tight_streaming_radius_m,
        lod_level=YmapLodLevel.DEPTH_ORPHANHD,
    )
    mlo_inst.build(mlo_arch)
    mlo_inst.validate(mlo_arch).raise_for_errors()

    asset_set = AssetSet()
    asset_set[f"stream/{mlo_id}.ytyp"] = ytyp_obj
    build_ctx = BuildContext(game=game_target, assets=asset_set, strict=False)
    ymap_obj = Ymap(name=ymap_name, entities=[mlo_inst])
    ymap_path = stream_dir / f"{ymap_name}.ymap"
    ymap_obj.save(ymap_path, auto_extents=True, auto_flags=True, context=build_ctx)
    ymap_bytes = ymap_path.stat().st_size

    all_ymaps: list[Ymap] = [ymap_obj]
    extra_ymap_sizes: dict[str, int] = {}

    if ext_slod_entities:
        slod_ym = Ymap(
            name=ext_slod_ymap_name,
            parent=0,
            flags=int(YmapFlags.IS_PARENT),
            entities=ext_slod_entities,
        )
        slod_p = stream_dir / f"{ext_slod_ymap_name}.ymap"
        slod_ym.save(slod_p, auto_extents=True, auto_flags=True, context=build_ctx)
        all_ymaps.append(slod_ym)
        extra_ymap_sizes[f"{stream_folder}/{ext_slod_ymap_name}.ymap"] = slod_p.stat().st_size

    if ext_lod_entities:
        lod_ym = Ymap(
            name=ext_lod_ymap_name,
            parent=ext_slod_ymap_name if ext_slod_entities else 0,
            flags=int(YmapFlags.IS_PARENT),
            entities=ext_lod_entities,
        )
        lod_p = stream_dir / f"{ext_lod_ymap_name}.ymap"
        lod_ym.save(lod_p, auto_extents=True, auto_flags=True, context=build_ctx)
        all_ymaps.append(lod_ym)
        extra_ymap_sizes[f"{stream_folder}/{ext_lod_ymap_name}.ymap"] = lod_p.stat().st_size

    if ext_hd_entities:
        ext_hd_ym = Ymap(
            name=ext_hd_ymap_name,
            parent=ext_lod_ymap_name if ext_lod_entities else 0,
            flags=0,
            entities=ext_hd_entities,
        )
        ext_hd_p = stream_dir / f"{ext_hd_ymap_name}.ymap"
        ext_hd_ym.save(ext_hd_p, auto_extents=True, auto_flags=True, context=build_ctx)
        all_ymaps.append(ext_hd_ym)
        extra_ymap_sizes[f"{stream_folder}/{ext_hd_ymap_name}.ymap"] = ext_hd_p.stat().st_size

    # Prototype desaturated urban grass `CGrassInstanceBatch` lists over `grass_parks` lawns (`*_grass.ymap`)
    grass_specs, grass_stats = _plan_slot_grass(
        slot_id=str(manifest.get("slot_id") or ""),
        manifest=manifest,
        ext_pos_default=ext_pos_default,
        ext_hdg_default=ext_hdg_default,
        mlo_world_pos=mlo_wpos,
        pad_z=float(manifest.get("pad_z", mlo_wpos[2])),
    )
    if grass_specs:
        grass_ymap_name = f"{mlo_id}_grass"
        grass_ym = Ymap(name=grass_ymap_name)
        grass_ym.ensure_instanced_data().grass_instance_list.extend(to_fivefury_batches(grass_specs))
        grass_ym.recalculate_extents(
            streaming_margin=float(grass_stats.get("lod_dist", 110)) + 10.0, include_lod_distance=False, context=build_ctx
        )
        grass_p = stream_dir / f"{grass_ymap_name}.ymap"
        grass_ym.save(grass_p, auto_extents=False, auto_flags=True, context=build_ctx)
        all_ymaps.append(grass_ym)
        extra_ymap_sizes[f"{stream_folder}/{grass_ymap_name}.ymap"] = grass_p.stat().st_size
        grass_stats["ymap"] = f"{grass_ymap_name}.ymap"
        grass_stats["ymap_bytes"] = grass_p.stat().st_size
    dressing_qa["grass_batches"] = grass_stats

    # Skyscraper CBoxOccluder `.ymap` (strictly for buildings >= 18 m tall & >= 12 m wide)
    box_occluders_compiled: list[BoxOccluder] = []
    for occ in []:  # Disabled in Phase 1: auto box occluders cause camera-angle culling
        pos_w = occ.get("position_world")
        sz_m = occ.get("size_m")
        if not pos_w or not sz_m:
            continue
        if float(sz_m[2]) < 15.0 or min(float(sz_m[0]), float(sz_m[1])) < 6.0:
            continue
        box_occluders_compiled.append(
            BoxOccluder.from_box(
                position=Vector3(float(pos_w[0]), float(pos_w[1]), float(pos_w[2])),
                size=Vector3(float(sz_m[0]), float(sz_m[1]), float(sz_m[2])),
                angle=float(occ.get("angle_deg", 0.0)),
            )
        )
    if box_occluders_compiled:
        occl_ym = Ymap(name=occl_ymap_name, box_occluders=box_occluders_compiled)
        occl_p = stream_dir / f"{occl_ymap_name}.ymap"
        occl_ym.save(occl_p, auto_extents=True, auto_flags=True, context=build_ctx)
        all_ymaps.append(occl_ym)
        extra_ymap_sizes[f"{stream_folder}/{occl_ymap_name}.ymap"] = occl_p.stat().st_size

    # 8. Pack manifest (`_manifest.ymf`) with interior bounds & shared parent TXD HD binding
    manifest_name = f"{mlo_id}_manifest"
    asset_set[f"stream/{mlo_id}.ybn"] = ybn_res
    ymf_obj = build_ymf_for_ymaps(
        all_ymaps,
        context=BuildContext(game=game_target, assets=asset_set, strict=False),
        interior_bounds={mlo_id: [mlo_id]},
        name=manifest_name,
    )
    if resolved_shared_txd:
        ymf_obj.manifest.hd_txd_bindings.append(
            HdTxdAssetBinding(target_asset=txd_name, hd_txd=resolved_shared_txd)
        )
    ymf_obj.manifest.validate().raise_for_errors()
    ymf_path = stream_dir / f"{manifest_name}.ymf"
    save_ymf(ymf_obj, ymf_path)
    ymf_bytes = ymf_path.stat().st_size

    fx_path = _write_fxmanifest(out_resource_dir, mlo_id, stream_folder, gtxd_rel=gtxd_rel)
    fx_bytes = fx_path.stat().st_size

    max_ydr_actual = max(ydr_sizes.values(), default=0)
    ytd_ok = ytd_bytes <= MAX_YTD_BYTES
    ydr_ok = max_ydr_actual <= MAX_YDR_BYTES
    if not (ytd_ok and ydr_ok):
        raise ValueError(f"MLO {mlo_id} exceeded streaming budget (ytd={ytd_bytes}, max_ydr={max_ydr_actual})")

    files_map: dict[str, int] = {
        "fxmanifest.lua": fx_bytes,
        f"{stream_folder}/{txd_name}.ytd": ytd_bytes,
        **ydr_sizes,
        f"{stream_folder}/{mlo_id}.ybn": ybn_bytes,
        **extra_ybn_sizes,
        f"{stream_folder}/{mlo_id}.ytyp": ytyp_bytes,
        f"{stream_folder}/{ymap_name}.ymap": ymap_bytes,
        **extra_ymap_sizes,
        f"{stream_folder}/{manifest_name}.ymf": ymf_bytes,
    }
    if gtxd_rel and gtxd_bytes > 0:
        files_map[gtxd_rel] = gtxd_bytes

    report: dict[str, Any] = {
        "mlo_id": mlo_id,
        "category": manifest.get("category", "custom_mlo"),
        "lore_name": manifest.get("lore_name", mlo_id),
        "game": game_target.value,
        "shared_txd": resolved_shared_txd or None,
        "txd_relationships": txd_relationships,
        "tight_streaming_radius_m": round(tight_streaming_radius_m, 2),
        "dressing_qa": dressing_qa,
        "room_count": len(mlo_arch.rooms),
        "portal_count": len(mlo_arch.portals),
        "exit_portal_count": int(mlo_inst.num_exit_portals),
        "collision_triangles": len(triangles),
        "exterior_collision_triangles": ext_ybn_tris,
        "exterior_hd_tris": ext_hd_tris,
        "exterior_lod_tris": ext_lod_tris,
        "exterior_slod1_tris": ext_slod1_tris,
        "box_occluder_count": len(box_occluders_compiled),
        "lights_2dfx_count": lights_2dfx_compiled,
        "breakable_curb_props": breakable_curb_props,
        "world_position": [float(wpos[0]), float(wpos[1]), float(wpos[2])],
        "heading_deg": hdg,
        "unmapped_sockets": sorted(set(unmapped_sockets)),
        "budgets": {
            "ytd_bytes": ytd_bytes,
            "max_ydr_bytes": max_ydr_actual,
            "within_budget": True,
        },
        "files": files_map,
    }
    (out_resource_dir / "build_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    from .compile_fivem import (
        DEFAULT_ALCHEMIST_PATH,
        DEFAULT_SLOTS_MANIFEST_PATH,
        compile_slot_to_fivem,
        run_alchemist_enhanced,
    )

    parser = argparse.ArgumentParser(description="Compile a Layer 2 MLO Master IR package or slot to FiveM.")
    parser.add_argument("--mlo-dir", type=Path, default=None)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--slot", type=str, default=None, help="Compile an isolated MLO slot into [slots]/nyc_slot_<slot_id>_mlo.")
    parser.add_argument("--slots-manifest", type=Path, default=DEFAULT_SLOTS_MANIFEST_PATH)
    parser.add_argument("--enhanced", action="store_true", help="Force GTA V Enhanced (Gen9) stream_enhanced/ output via Alchemist adapter.")
    parser.add_argument("--alchemist", type=Path, default=DEFAULT_ALCHEMIST_PATH)
    parser.add_argument("--game", default="gta5_enhanced", choices=("gta5_enhanced", "gta5"))
    parser.add_argument("--asset-revision", default=None,
                        help="Dev hot-reload only: suffix every archetype/stream name (and the shared TXD parent) with _r<rev>")
    args = parser.parse_args(argv)

    if args.slot:
        rep = compile_slot_to_fivem(
            slot_id=args.slot,
            slot_mode="mlo",
            slots_manifest_path=args.slots_manifest,
            mlo_dir=args.mlo_dir,
            out_root=args.out_dir,
            enhanced=args.enhanced or (args.game == "gta5_enhanced"),
            game=args.game,
            alchemist_path=args.alchemist,
            asset_revision=args.asset_revision,
        )
        print(
            f"Compiled MLO slot {rep['resource_name']} ({rep['archetype']}): "
            f"{rep['room_count']} rooms, {rep['portal_count']} portals, "
            f"ytd={rep['budgets']['ytd_bytes']}B, occluders={rep.get('box_occluder_count', 0)}, "
            f"2dfx={rep.get('lights_2dfx_count', 0)} -> {rep['resource_dir']}"
        )
        return 0

    if args.mlo_dir is None:
        raise SystemExit("Either --mlo-dir or --slot must be provided.")

    target_game = GameTarget.GTA5_ENHANCED if args.enhanced else args.game
    rep = compile_mlo_to_fivem(args.mlo_dir, args.out_dir, game=target_game)
    if args.enhanced:
        run_alchemist_enhanced(args.out_dir, alchemist_path=args.alchemist)
    print(f"Compiled MLO {rep['mlo_id']}: {rep['room_count']} rooms, {rep['portal_count']} portals -> {args.out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
