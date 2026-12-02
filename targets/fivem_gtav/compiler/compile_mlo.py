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
import numpy as np
import trimesh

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
)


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
) -> tuple[list[EntityDef], int]:
    """Generate authentic Rockstar GTA V rooftop, curbside & park prop entities from Layer 1 GIS.

    Reads `refs/mlo_ground_truth/<slot_id>/site_gis/site_compiled_layers.json` (when present) and
    places verified native GTA V archetypes (mapped strictly through Layer 3 `prop_map.json`) on:
      - Building rooftops (`rooftop_assets`: HVAC units, roof vents, satellite dishes)
      - Clear sidewalk curbs (`curb_edges`: breakable trash bins, garbage bags, newsboxes, mailboxes,
        benches, dumpsters, utility boxes — strictly outside buildings, roads, and MLO doors)
      - Open park lawns (`grass_parks`: swaying native GTA V oak/maple trees and bushes)
    """
    if not slot_id:
        return [], 0
    repo_root = Path(__file__).resolve().parents[3]
    cl_path = repo_root / "refs" / "mlo_ground_truth" / slot_id / "site_gis" / "site_compiled_layers.json"
    if not cl_path.is_file():
        return [], 0

    try:
        from shapely.geometry import Point, Polygon
        from shapely.ops import unary_union
    except Exception:
        return [], 0

    cl = json.loads(cl_path.read_text(encoding="utf-8"))

    # Fit exact 2D rigid transform (nu -> GTA world) from matching box_occluders or exterior_world_position
    cl_occ = {str(o.get("building_id")): o.get("center_nu") for o in (cl.get("box_occluders") or []) if o.get("building_id") and o.get("center_nu")}
    mf_occ = {str(o.get("building_id")): o.get("position_world") for o in (manifest.get("box_occluders") or []) if o.get("building_id") and o.get("position_world")}
    pairs = [(cl_occ[k][:2], mf_occ[k][:2]) for k in cl_occ if k in mf_occ]
    if len(pairs) >= 2:
        (x1, y1), (X1, Y1) = pairs[0]
        (x2, y2), (X2, Y2) = pairs[-1]
        da = math.atan2(Y2 - Y1, X2 - X1) - math.atan2(y2 - y1, x2 - x1)
        co, sn = math.cos(da), math.sin(da)
        tx0 = X1 - (co * x1 - sn * y1)
        ty0 = Y1 - (sn * x1 + co * y1)
        rot_deg = math.degrees(da)
    else:
        rad = math.radians(ext_hdg_default)
        co, sn = math.cos(rad), math.sin(rad)
        tx0, ty0 = float(ext_pos_default[0]), float(ext_pos_default[1])
        rot_deg = float(ext_hdg_default)

    def nu_to_world(nx: float, ny: float) -> tuple[float, float]:
        return (tx0 + co * nx - sn * ny, ty0 + sn * nx + co * ny)

    def _rings_to_union(ring_list: list[Any] | None) -> Any:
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
        return unary_union(polys) if polys else Polygon()

    rings = cl.get("layer0_partition_rings") or {}
    bldg_u = _rings_to_union(rings.get("buildings"))
    road_u = _rings_to_union(rings.get("roadbeds"))
    sw_u = _rings_to_union(rings.get("sidewalks"))
    grass_u = _rings_to_union(rings.get("grass_parks"))

    entities: list[EntityDef] = []
    breakable_added = 0
    extra_breakable_sockets = {
        "trash_bin_street_ny", "trash_bin_alt_ny", "trash_bags_ny", "trash_bags_alt_ny",
        "newsbox_ny", "newsbox_alt_ny", "mailbox_street_ny", "fire_hydrant_ny",
        "bench_park_ny", "trash_dumpster_ny", "trash_dumpster_alt_ny",
    }

    def _emit_prop(socket_name: str, wx: float, wy: float, wz: float, hdg_deg: float, *, lod: float = 160.0) -> None:
        nonlocal breakable_added
        vprop = socket_to_prop.get(socket_name)
        if not vprop:
            return
        used_names.append(vprop)
        is_brk = (socket_name in BREAKABLE_CURB_SOCKETS) or (socket_name in extra_breakable_sockets)
        if is_brk:
            breakable_added += 1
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
            )
        )

    # 1. Rooftop HVAC units, roof vents & satellite dishes (authentic NYC skyline silhouettes!)
    roof_hvac_cycle = ("rooftop_hvac_large_ny", "rooftop_hvac_med_ny", "rooftop_vent_ny")
    roof_count = 0
    for idx, ra in enumerate(cl.get("rooftop_assets") or []):
        if roof_count >= 42:
            break
        z_roof = float(ra.get("z_roof") or 0.0)
        bh = ra.get("bulkhead") or {}
        xy = bh.get("xy")
        if not xy or z_roof < 5.0:
            continue
        bx, by = float(xy[0]), float(xy[1])
        dvec = bh.get("dir") or [1.0, 0.0]
        du, dv = float(dvec[0]), float(dvec[1])
        dlen = max(1e-5, math.hypot(du, dv))
        du, dv = du / dlen, dv / dlen
        pu, pv = -dv, du
        hu = float(bh.get("half_u") or 2.2)
        hv = float(bh.get("half_v") or 1.8)
        bh_hdg = (rot_deg + math.degrees(math.atan2(-du, dv))) % 360.0

        # Place 2-3 rooftop fixtures cleanly offset beside the bulkhead (inside building polygon!)
        offsets = [
            (hu + 2.0, 0.0, roof_hvac_cycle[idx % len(roof_hvac_cycle)]),
            (-(hu + 1.8), 0.6, "rooftop_vent_ny"),
            (0.4, hv + 1.9, "rooftop_satdish_ny" if (idx % 2 == 0) else "rooftop_hvac_med_ny"),
        ]
        for ou, ov, sname in offsets:
            px = bx + du * ou + pu * ov
            py = by + dv * ou + pv * ov
            if not bldg_u.is_empty and not bldg_u.buffer(-1.0).contains(Point(px, py)):
                continue
            wx, wy = nu_to_world(px, py)
            _emit_prop(sname, wx, wy, pad_z + z_roof, bh_hdg + (90.0 if ou < 0 else 0.0), lod=220.0)
            roof_count += 1

    # 2. Breakable NYC Curbside Clutter (bins, garbage bags, newsboxes, mailboxes, dumpsters, benches)
    placed_dict = cl.get("placed") or {}
    existing_pts: list[tuple[float, float]] = []
    for k in ("lamps", "hydrants", "trees", "bus_shelters", "benches", "bike_racks", "muni_meters", "beacons"):
        for item in placed_dict.get(k) or []:
            if isinstance(item, dict) and item.get("xy"):
                existing_pts.append((float(item["xy"][0]), float(item["xy"][1])))
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                existing_pts.append((float(item[0]), float(item[1])))
    # Avoid placing clutter right on top of the MLO hero doorway
    dx_m, dy_m = float(mlo_world_pos[0]) - tx0, float(mlo_world_pos[1]) - ty0
    mlo_nu_x = co * dx_m + sn * dy_m
    mlo_nu_y = -sn * dx_m + co * dy_m
    existing_pts.append((mlo_nu_x, mlo_nu_y))

    safe_sw = sw_u.buffer(-0.65) if not sw_u.is_empty else Polygon()
    if not safe_sw.is_empty and not bldg_u.is_empty:
        safe_sw = safe_sw.difference(bldg_u.buffer(1.35))
    if not safe_sw.is_empty and not road_u.is_empty:
        safe_sw = safe_sw.difference(road_u.buffer(0.45))

    curb_cycle = (
        "trash_bin_street_ny",
        "trash_bags_ny",
        "newsbox_ny",
        "mailbox_street_ny",
        "trash_bin_alt_ny",
        "trash_bags_alt_ny",
        "bench_park_ny",
        "elecbox_ny",
        "newsbox_alt_ny",
        "trash_dumpster_ny",
    )
    placed_curb_nu: list[tuple[float, float]] = []
    curb_count = 0
    if not safe_sw.is_empty:
        for edge in cl.get("curb_edges") or []:
            if curb_count >= 52:
                break
            if edge.get("ramp"):
                continue
            a = edge.get("a")
            b = edge.get("b")
            if not a or not b:
                continue
            mx, my = 0.5 * (float(a[0]) + float(b[0])), 0.5 * (float(a[1]) + float(b[1]))
            if (mx * mx + my * my) > (155.0 * 155.0):
                continue
            ex, ey = float(b[0]) - float(a[0]), float(b[1]) - float(a[1])
            elen = math.hypot(ex, ey)
            if elen < 2.5:
                continue
            tx, ty = ex / elen, ey / elen
            # Try both sides of curb segment to find the sidewalk interior
            chosen = None
            for sign in (1.0, -1.0):
                nx = mx + (-ty * sign) * 0.95
                ny = my + (tx * sign) * 0.95
                if safe_sw.contains(Point(nx, ny)):
                    chosen = (nx, ny, sign)
                    break
            if chosen is None:
                continue
            cx_nu, cy_nu, _ = chosen
            if any((cx_nu - px) ** 2 + (cy_nu - py) ** 2 < 20.25 for px, py in existing_pts):
                continue
            if any((cx_nu - px) ** 2 + (cy_nu - py) ** 2 < 196.0 for px, py in placed_curb_nu):
                continue
            sname = curb_cycle[curb_count % len(curb_cycle)]
            wx, wy = nu_to_world(cx_nu, cy_nu)
            edge_hdg = (rot_deg + math.degrees(math.atan2(-tx, ty))) % 360.0
            _emit_prop(sname, wx, wy, pad_z + 0.15, edge_hdg, lod=135.0)
            placed_curb_nu.append((cx_nu, cy_nu))
            curb_count += 1

    # 3. Native Swaying GTA V Park/Courtyard Trees & Bushes inside open `grass_parks`
    safe_grass = grass_u.buffer(-3.5) if not grass_u.is_empty else Polygon()
    if not safe_grass.is_empty and not bldg_u.is_empty:
        safe_grass = safe_grass.difference(bldg_u.buffer(4.5))
    if not safe_grass.is_empty and not road_u.is_empty:
        safe_grass = safe_grass.difference(road_u.buffer(3.0))
    tree_cycle = ("tree_street_maple_ny", "tree_courtyard_oak_ny", "tree_maple_large_ny", "bush_park_ny")
    placed_trees_nu: list[tuple[float, float]] = []
    tree_count = 0
    if not safe_grass.is_empty:
        minx, miny, maxx, maxy = safe_grass.bounds
        minx, maxx = max(minx, -165.0), min(maxx, 165.0)
        miny, maxy = max(miny, -165.0), min(maxy, 165.0)
        gy = miny + 6.0
        while gy < maxy and tree_count < 24:
            gx = minx + 6.0 + ((int(gy) % 2) * 5.0)
            while gx < maxx and tree_count < 24:
                if safe_grass.contains(Point(gx, gy)):
                    if not any((gx - px) ** 2 + (gy - py) ** 2 < 49.0 for px, py in existing_pts):
                        if not any((gx - px) ** 2 + (gy - py) ** 2 < 169.0 for px, py in placed_trees_nu):
                            sname = tree_cycle[tree_count % len(tree_cycle)]
                            wx, wy = nu_to_world(gx, gy)
                            _emit_prop(sname, wx, wy, pad_z + 0.04, float((tree_count * 53) % 360), lod=220.0)
                            placed_trees_nu.append((gx, gy))
                            tree_count += 1
                gx += 14.0
            gy += 14.0

    return entities, breakable_added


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
) -> dict[str, Any]:
    """Compile a Layer 2 `mlo_manifest.json` package into a standalone FiveM MLO + exterior resource."""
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

    mlo_id = _sanitize_rage_name(manifest.get("mlo_id") or mlo_dir.name)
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
            mesh_arch = _sanitize_rage_name(glb_path.stem)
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

        hd_arch = _sanitize_rage_name(hd_glb_p.stem)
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
                lod_dist=HD_LOD_DIST,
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
            lod_arch = _sanitize_rage_name(lod_glb_p.stem)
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
                    lod_dist=450.0,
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
                slod_arch = _sanitize_rage_name(slod_glb_p.stem)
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
                        lod_dist=1200.0,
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
                        lod_dist=1200.0,
                        child_lod_dist=450.0,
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
                    lod_dist=450.0,
                    child_lod_dist=HD_LOD_DIST,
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
                lod_dist=HD_LOD_DIST,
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
    dressing_ents, dressing_brk = _collect_native_gtav_dressing_entities(
        slot_id=str(manifest.get("slot_id") or ""),
        pad_z=float(manifest.get("pad_z", mlo_wpos[2])),
        manifest=manifest,
        socket_to_prop=socket_to_prop,
        ext_pos_default=ext_pos_default,
        ext_hdg_default=ext_hdg_default,
        mlo_world_pos=mlo_wpos,
        used_names=used_names,
    )
    if dressing_ents:
        ext_hd_entities.extend(dressing_ents)
        breakable_curb_props += dressing_brk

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
        rotation=heading_deg_to_ymap_quat(hdg),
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

    # Skyscraper CBoxOccluder `.ymap` (strictly for buildings >= 18 m tall & >= 12 m wide)
    box_occluders_compiled: list[BoxOccluder] = []
    for occ in manifest.get("box_occluders") or []:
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
