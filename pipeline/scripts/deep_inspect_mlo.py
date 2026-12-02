#!/usr/bin/env python3
"""
Every-Inch Deep MLO Inspector for Blender 5.3 (zero external pip dependencies).

Splits merged mega-meshes into connected 3D islands and semantic material layers
to detect internal collisions, hollow rooftop shells, sealed fence loops,
crosswalk/median/bike overlaps, tangled paint strips, and slot-seam cracks,
then renders ultra-close micro-ortho grids + auto-targeted 3D defect close-ups.

Outputs per slot into builds/<slot_id>/qa_renders/deep_inspect/:
  - deep_audit.json
  - micro_ortho_NW.png, micro_ortho_NE.png, micro_ortho_SW.png, micro_ortho_SE.png
  - defect_hotspots_sheet.png
  - street_roof_sweep.png

Usage:
  blender --background --python pipeline/scripts/deep_inspect_mlo.py -- --slots bx_rpt
  blender --background --python pipeline/scripts/deep_inspect_mlo.py -- --slots bx_rpt mn_sugar_hill mn_grant
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree


# ---------------------------------------------------------------------------
# Pure-NumPy 5x7 Bitmap Font & Labeled Grid Stitcher (no Pillow required)
# ---------------------------------------------------------------------------

FONT_5X7: dict[str, list[str]] = {
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "B": ["11110", "10001", "10001", "11110", "10001", "10001", "11110"],
    "C": ["01110", "10001", "10000", "10000", "10000", "10001", "01110"],
    "D": ["11100", "10010", "10001", "10001", "10001", "10010", "11100"],
    "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
    "F": ["11111", "10000", "10000", "11110", "10000", "10000", "10000"],
    "G": ["01110", "10001", "10000", "10111", "10001", "10001", "01110"],
    "H": ["10001", "10001", "10001", "11111", "10001", "10001", "10001"],
    "I": ["01110", "00100", "00100", "00100", "00100", "00100", "01110"],
    "J": ["00111", "00010", "00010", "00010", "10010", "10010", "01100"],
    "K": ["10001", "10010", "10100", "11000", "10100", "10010", "10001"],
    "L": ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    "M": ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    "N": ["10001", "11001", "10101", "10011", "10001", "10001", "10001"],
    "O": ["01110", "10001", "10001", "10001", "10001", "10001", "01110"],
    "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    "Q": ["01110", "10001", "10001", "10001", "10101", "10010", "01101"],
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "S": ["01111", "10000", "10000", "01110", "00001", "00001", "11110"],
    "T": ["11111", "00100", "00100", "00100", "00100", "00100", "00100"],
    "U": ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    "V": ["10001", "10001", "10001", "10001", "10001", "01010", "00100"],
    "W": ["10001", "10001", "10001", "10101", "10101", "11011", "10001"],
    "X": ["10001", "10001", "01010", "00100", "01010", "10001", "10001"],
    "Y": ["10001", "10001", "01010", "00100", "00100", "00100", "00100"],
    "Z": ["11111", "00001", "00010", "00100", "01000", "10000", "11111"],
    "0": ["01110", "10011", "10101", "10101", "11001", "10001", "01110"],
    "1": ["00100", "01100", "00100", "00100", "00100", "00100", "01110"],
    "2": ["01110", "10001", "00001", "00110", "01000", "10000", "11111"],
    "3": ["11110", "00001", "00001", "01110", "00001", "00001", "11110"],
    "4": ["00010", "00110", "01010", "10010", "11111", "00010", "00010"],
    "5": ["11111", "10000", "11110", "00001", "00001", "10001", "01110"],
    "6": ["01110", "10000", "11110", "10001", "10001", "10001", "01110"],
    "7": ["11111", "00001", "00010", "00100", "01000", "01000", "01000"],
    "8": ["01110", "10001", "10001", "01110", "10001", "10001", "01110"],
    "9": ["01110", "10001", "10001", "01111", "00001", "00001", "01110"],
    "-": ["00000", "00000", "00000", "11111", "00000", "00000", "00000"],
    "_": ["00000", "00000", "00000", "00000", "00000", "00000", "11111"],
    ".": ["00000", "00000", "00000", "00000", "00000", "01100", "01100"],
    ",": ["00000", "00000", "00000", "00000", "00000", "00100", "01000"],
    ":": ["00000", "00100", "00100", "00000", "00100", "00100", "00000"],
    "/": ["00001", "00010", "00010", "00100", "01000", "01000", "10000"],
    "(": ["00010", "00100", "01000", "01000", "01000", "00100", "00010"],
    ")": ["01000", "00100", "00010", "00010", "00010", "00100", "01000"],
    "|": ["00100", "00100", "00100", "00100", "00100", "00100", "00100"],
    " ": ["00000", "00000", "00000", "00000", "00000", "00000", "00000"],
}


def draw_rect_topdown(
    canvas: np.ndarray, x0: int, y0_top: int, x1: int, y1_top: int, rgba: tuple[float, float, float, float]
) -> None:
    h, w, _ = canvas.shape
    cx0 = max(0, min(w, x0))
    cx1 = max(0, min(w, x1))
    by0 = max(0, min(h, h - y1_top))
    by1 = max(0, min(h, h - y0_top))
    if cx1 > cx0 and by1 > by0:
        canvas[by0:by1, cx0:cx1, :] = rgba


def draw_text_topdown(
    canvas: np.ndarray,
    x: int,
    y_top: int,
    text: str,
    scale: int = 2,
    rgba: tuple[float, float, float, float] = (0.95, 0.97, 1.0, 1.0),
) -> None:
    h, w, _ = canvas.shape
    cur_x = x
    for ch in text.upper():
        glyph = FONT_5X7.get(ch, FONT_5X7[" "])
        for gr, row_str in enumerate(glyph):
            for gc, bit in enumerate(row_str):
                if bit == "1":
                    px0 = cur_x + gc * scale
                    py0 = y_top + gr * scale
                    draw_rect_topdown(canvas, px0, py0, px0 + scale, py0 + scale, rgba)
        cur_x += 6 * scale
        if cur_x + 6 * scale >= w:
            break


def stitch_labeled_grid(
    tiles: list[tuple[str, Path]],
    rows: int,
    cols: int,
    out_path: Path,
    header_text: str,
) -> None:
    if not tiles:
        return
    loaded: list[tuple[str, np.ndarray]] = []
    for label, path in tiles:
        img = bpy.data.images.load(str(path), check_existing=False)
        tw, th = img.size[0], img.size[1]
        arr = np.empty(tw * th * 4, dtype=np.float32)
        img.pixels.foreach_get(arr)
        loaded.append((label, arr.reshape((th, tw, 4))))
        bpy.data.images.remove(img)

    th, tw, _ = loaded[0][1].shape
    pad = 6
    header_h = 40
    label_h = 26
    total_w = cols * tw + (cols + 1) * pad
    total_h = header_h + rows * (th + label_h + pad) + pad

    canvas = np.zeros((total_h, total_w, 4), dtype=np.float32)
    canvas[:, :, 0] = 0.06
    canvas[:, :, 1] = 0.08
    canvas[:, :, 2] = 0.11
    canvas[:, :, 3] = 1.0

    draw_text_topdown(canvas, 12, 12, header_text, scale=2, rgba=(0.95, 0.98, 1.0, 1.0))

    for idx, (label, arr) in enumerate(loaded):
        r, c = divmod(idx, cols)
        x0 = pad + c * (tw + pad)
        y0_top = header_h + r * (th + label_h + pad)
        y1_top = y0_top + th

        # Place tile (Blender image buffer is bottom-to-top)
        by0 = total_h - y1_top
        by1 = total_h - y0_top
        canvas[by0:by1, x0 : x0 + tw, :] = arr

        # Label bar underneath tile
        draw_rect_topdown(canvas, x0, y1_top, x0 + tw, y1_top + label_h, (0.10, 0.13, 0.18, 1.0))
        draw_text_topdown(canvas, x0 + 8, y1_top + 6, label, scale=2, rgba=(0.92, 0.96, 1.0, 1.0))

    import os as _os, time as _time
    tmp_out = out_path.with_name(f".{out_path.stem}_tmp{out_path.suffix}")
    out_img = bpy.data.images.new("DEEP_AUDIT_GRID", width=total_w, height=total_h, alpha=True)
    out_img.pixels.foreach_set(canvas.ravel())
    out_img.filepath_raw = str(tmp_out)
    out_img.file_format = "PNG"
    out_img.save()
    bpy.data.images.remove(out_img)
    for _att in range(5):
        try:
            _os.replace(str(tmp_out), str(out_path))
            break
        except PermissionError:
            _time.sleep(0.25)
    else:
        print(f"[WARN] Could not overwrite locked file {out_path}; left updated render at {tmp_out}")


# ---------------------------------------------------------------------------
# CLI & Blender 5.3 Setup
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description="Deep every-inch Blender 5.3 MLO inspector")
    parser.add_argument("--slots", nargs="+", default=["bx_rpt", "mn_sugar_hill", "mn_grant"])
    parser.add_argument("--repo-root", default=".")
    parser.add_argument("--micro-tile-px", type=int, default=800, help="Resolution per 75m micro-ortho tile")
    parser.add_argument("--micro-span-m", type=float, default=300.0, help="Total core width tiled into 4x4 (default 300m -> 75m/tile)")
    parser.add_argument("--hotspot-w", type=int, default=640)
    parser.add_argument("--hotspot-h", type=int, default=420)
    parser.add_argument("--samples", type=int, default=16)
    parser.add_argument("--skip-renders", action="store_true")
    return parser.parse_args(argv)


def find_slot_blend(repo_root: Path, slot_id: str) -> Path | None:
    slot_dir = repo_root / "builds" / slot_id
    for name in (f"{slot_id}_1to1_full.blend", f"{slot_id}_slot_final.blend", f"{slot_id}_slot_base.blend"):
        p = slot_dir / name
        if p.exists():
            return p
    blends = sorted(slot_dir.glob("*.blend"))
    return blends[0] if blends else None


def configure_render_engine(scene: bpy.types.Scene, samples: int) -> str:
    engine_prop = scene.render.bl_rna.properties["engine"]
    valid_ids = {item.identifier for item in engine_prop.enum_items}
    if "BLENDER_EEVEE" in valid_ids:
        scene.render.engine = "BLENDER_EEVEE"
    elif "BLENDER_EEVEE_NEXT" in valid_ids:
        scene.render.engine = "BLENDER_EEVEE_NEXT"
    else:
        scene.render.engine = "CYCLES"

    if scene.render.engine.startswith("BLENDER_EEVEE"):
        if hasattr(scene.eevee, "taa_render_samples"):
            scene.eevee.taa_render_samples = samples
    elif scene.render.engine == "CYCLES":
        scene.cycles.samples = samples
        scene.cycles.use_denoising = True

    img_cfg = scene.render.image_settings
    if hasattr(img_cfg, "media_type"):
        img_cfg.media_type = "IMAGE"
    img_cfg.file_format = "PNG"
    img_cfg.color_mode = "RGBA"
    scene.render.resolution_percentage = 100
    return scene.render.engine


def ensure_camera(scene: bpy.types.Scene) -> bpy.types.Object:
    cam_data = bpy.data.cameras.new("DEEP_INSPECT_CAM_DATA")
    cam_obj = bpy.data.objects.new("DEEP_INSPECT_CAM", cam_data)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj
    return cam_obj


def point_camera_at(cam_obj: bpy.types.Object, target: Vector) -> None:
    direction = target - cam_obj.location
    if direction.length < 1e-4:
        return
    cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


# ---------------------------------------------------------------------------
# Mesh / Island / Semantic Material Extraction
# ---------------------------------------------------------------------------

def classify_role(obj: bpy.types.Object) -> str:
    col_names = " ".join(c.name.upper() for c in obj.users_collection)
    name_u = obj.name.upper()
    if "PORTAL" in col_names or "PORTAL" in name_u:
        return "portal"
    if "GUIDE" in col_names or "BOUNDS" in name_u:
        return "guide"
    if "PROP" in name_u or "PROP" in col_names:
        return "prop"
    if "ROOM_00" in col_names or "LIMBO" in name_u:
        return "mlo_exterior"
    if "ROOM_" in col_names or "ROOM_0" in name_u:
        return "mlo_interior"
    if "BUILDING" in name_u:
        return "buildings"
    if "ROAD" in name_u or "INFRA" in name_u:
        return "roads"
    if "PARK" in name_u or "COURT" in name_u:
        return "parks"
    return "surround"


def classify_material(mat_name: str) -> str:
    m = mat_name.lower()
    if "ballast" in m:
        return "rail_ballast"
    if "playground" in m:
        return "playground"
    if "bike" in m:
        return "bike_lane"
    if "bus" in m:
        return "bus_lane"
    if "pool" in m:
        return "pool_water"
    if "water" in m:
        return "water"
    if "court" in m:
        return "court"
    if "grass" in m:
        return "grass"
    if "crosshatch" in m or "stripe" in m or "mark" in m or "line" in m or "paint" in m or "crosswalk" in m or "white" in m or "yellow" in m:
        return "road_marking"
    if "fence" in m or "metal" in m or "rail" in m:
        return "fence_metal"
    if "wall" in m or "brick" in m or "plaster" in m or "glass" in m or "roof" in m or "interior" in m or "tile" in m or "ceiling" in m:
        return "building_surface"
    if "parking" in m:
        return "parking"
    if "asphalt" in m:
        return "asphalt"
    if "concrete" in m or "curb" in m or "sidewalk" in m or "stone" in m:
        return "concrete"
    return "other"


def build_world_bmesh(obj: bpy.types.Object, depsgraph: bpy.types.Depsgraph) -> tuple[bmesh.types.BMesh, list[str]]:
    eval_obj = obj.evaluated_get(depsgraph)
    mesh = eval_obj.to_mesh()
    mat_names = [m.name if m else "NONE" for m in mesh.materials]
    bm = bmesh.new()
    bm.from_mesh(mesh)
    eval_obj.to_mesh_clear()
    bmesh.ops.transform(bm, matrix=obj.matrix_world, verts=bm.verts)
    bmesh.ops.triangulate(bm, faces=bm.faces)
    bm.verts.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.faces.ensure_lookup_table()
    bm.verts.index_update()
    bm.faces.index_update()
    bm.normal_update()
    return bm, mat_names


def extract_connected_face_islands(bm: bmesh.types.BMesh) -> list[list[bmesh.types.BMFace]]:
    n_faces = len(bm.faces)
    visited = bytearray(n_faces)
    islands: list[list[bmesh.types.BMFace]] = []

    for f in bm.faces:
        if visited[f.index]:
            continue
        comp: list[bmesh.types.BMFace] = []
        queue = deque([f])
        visited[f.index] = 1
        while queue:
            cur = queue.popleft()
            comp.append(cur)
            for v in cur.verts:
                for nf in v.link_faces:
                    if not visited[nf.index]:
                        visited[nf.index] = 1
                        queue.append(nf)
        islands.append(comp)
    return islands


def faces_to_bvh_and_bounds(
    faces: list[bmesh.types.BMFace],
) -> tuple[BVHTree, Vector, Vector, list[tuple[int, int, int]]]:
    vert_map: dict[int, int] = {}
    coords: list[Vector] = []
    polys: list[tuple[int, int, int]] = []
    min_x = min_y = min_z = 1e9
    max_x = max_y = max_z = -1e9

    for f in faces:
        tri = []
        for v in f.verts[:3]:
            idx = vert_map.get(v.index)
            if idx is None:
                idx = len(coords)
                vert_map[v.index] = idx
                co = v.co
                coords.append(co.copy())
                if co.x < min_x: min_x = co.x
                if co.y < min_y: min_y = co.y
                if co.z < min_z: min_z = co.z
                if co.x > max_x: max_x = co.x
                if co.y > max_y: max_y = co.y
                if co.z > max_z: max_z = co.z
            tri.append(idx)
        polys.append((tri[0], tri[1], tri[2]))

    bvh = BVHTree.FromPolygons(coords, polys)
    return bvh, Vector((min_x, min_y, min_z)), Vector((max_x, max_y, max_z)), polys


def aabb_overlaps(a_min: Vector, a_max: Vector, b_min: Vector, b_max: Vector, pad: float = 0.02) -> bool:
    return (
        a_min.x <= b_max.x + pad
        and a_max.x >= b_min.x - pad
        and a_min.y <= b_max.y + pad
        and a_max.y >= b_min.y - pad
        and a_min.z <= b_max.z + pad
        and a_max.z >= b_min.z - pad
    )


def aabb_center(bmin: Vector, bmax: Vector) -> Vector:
    return (bmin + bmax) * 0.5


# ---------------------------------------------------------------------------
# Deep Defect Detectors
# ---------------------------------------------------------------------------

def run_deep_audit(
    repo_root: Path, slot_id: str, depsgraph: bpy.types.Depsgraph
) -> tuple[dict[str, Any], list[dict[str, Any]], BVHTree, Vector, Vector]:
    mesh_objs = [
        o for o in bpy.data.objects
        if o.type == "MESH" and not o.hide_render and len(o.data.polygons) > 0
    ]

    obj_data: dict[str, dict[str, Any]] = {}
    all_materials_seen: dict[str, str] = {}
    scene_verts: list[Vector] = []
    scene_polys: list[tuple[int, int, int]] = []

    for obj in mesh_objs:
        role = classify_role(obj)
        if role == "guide":
            continue
        bm, mat_names = build_world_bmesh(obj, depsgraph)
        for mn in mat_names:
            all_materials_seen[mn] = classify_material(mn)

        bvh, bmin, bmax, _ = faces_to_bvh_and_bounds(list(bm.faces))
        obj_data[obj.name] = {
            "obj": obj,
            "role": role,
            "bm": bm,
            "mat_names": mat_names,
            "bvh": bvh,
            "bmin": bmin,
            "bmax": bmax,
            "tris": len(bm.faces),
        }

        # Add occluders to combined scene raycast BVH (skip water/portals)
        if role in {"buildings", "mlo_exterior", "roads", "prop", "surround"}:
            base = len(scene_verts)
            vmap = {}
            for f in bm.faces:
                tri = []
                for v in f.verts[:3]:
                    li = vmap.get(v.index)
                    if li is None:
                        li = base + len(vmap)
                        vmap[v.index] = li
                        scene_verts.append(v.co.copy())
                    tri.append(li)
                scene_polys.append((tri[0], tri[1], tri[2]))

    scene_bvh = BVHTree.FromPolygons(scene_verts, scene_polys)

    # Determine core slot bounds for micro-ortho framing
    limbo_entries = [d for d in obj_data.values() if d["role"] == "mlo_exterior"]
    if limbo_entries:
        slot_min = Vector((
            min(d["bmin"].x for d in limbo_entries),
            min(d["bmin"].y for d in limbo_entries),
            min(d["bmin"].z for d in limbo_entries),
        ))
        slot_max = Vector((
            max(d["bmax"].x for d in limbo_entries),
            max(d["bmax"].y for d in limbo_entries),
            max(d["bmax"].z for d in limbo_entries),
        ))
    else:
        slot_min, slot_max = Vector((-100, -100, 0)), Vector((100, 100, 40))

    # Defect buckets
    hollow_roof_shells: list[dict[str, Any]] = []
    prop_self_collisions: list[dict[str, Any]] = []
    prop_vs_env_collisions: list[dict[str, Any]] = []
    pool_intrusions: list[dict[str, Any]] = []
    paint_self_overlaps: list[dict[str, Any]] = []
    marking_vs_infra_overlaps: list[dict[str, Any]] = []
    sealed_fence_loops: list[dict[str, Any]] = []
    slot_seam_cracks: list[dict[str, Any]] = []
    room_z_fighting: list[dict[str, Any]] = []
    degenerate_by_obj: list[dict[str, Any]] = []
    hotspots: list[dict[str, Any]] = []

    # 1. Degenerate tris + Interior Room-to-Room Z-fighting
    for name, d in obj_data.items():
        deg = sum(1 for f in d["bm"].faces if f.calc_area() < 1e-6)
        if deg > 0:
            degenerate_by_obj.append({"object": name, "role": d["role"], "degenerate_tris": deg})

    room_entries = [d for d in obj_data.values() if d["role"] == "mlo_interior"]
    for i in range(len(room_entries)):
        for j in range(i + 1, len(room_entries)):
            a, b = room_entries[i], room_entries[j]
            if not aabb_overlaps(a["bmin"], a["bmax"], b["bmin"], b["bmax"]):
                continue
            ov = a["bvh"].overlap(b["bvh"])
            coplanar = 0
            sample = None
            for fa_i, fb_i in ov[:500]:
                fa = a["bm"].faces[fa_i]
                fb = b["bm"].faces[fb_i]
                if abs(fa.normal.dot(fb.normal)) > 0.985:
                    if abs((fb.calc_center_median() - fa.calc_center_median()).dot(fa.normal)) < 0.015:
                        coplanar += 1
                        if sample is None:
                            sample = fa.calc_center_median()
            if coplanar > 0 and sample is not None:
                rec = {
                    "object_a": a["obj"].name,
                    "object_b": b["obj"].name,
                    "coplanar_tris": coplanar,
                    "xyz": [round(sample.x, 2), round(sample.y, 2), round(sample.z, 2)],
                }
                room_z_fighting.append(rec)

    # 2. Hollow / Uncapped Elevated Rooftop Shells (Bulkheads, Parapet Gaps)
    for name, d in obj_data.items():
        if d["role"] not in {"buildings", "mlo_exterior"}:
            continue
        islands = extract_connected_face_islands(d["bm"])
        for idx, comp in enumerate(islands):
            if len(comp) < 4 or len(comp) > 600:
                continue
            xs = [v.co.x for f in comp for v in f.verts]
            ys = [v.co.y for f in comp for v in f.verts]
            zs = [v.co.z for f in comp for v in f.verts]
            zmin, zmax = min(zs), max(zs)
            height = zmax - zmin
            dx, dy = max(xs) - min(xs), max(ys) - min(ys)
            # Focus on elevated structures (bulkheads, rooftop boxes, penthouses)
            if zmin < 3.0 or height < 1.2 or max(dx, dy) < 1.2 or max(dx, dy) > 28.0:
                continue
            comp_edges = {e for f in comp for e in f.edges}
            open_edges = [e for e in comp_edges if len(e.link_faces) == 1]
            # Check for missing top roof cap
            top_cap_area = sum(
                f.calc_area()
                for f in comp
                if f.normal.z > 0.7 and f.calc_center_median().z > zmax - 0.35
            )
            footprint_approx = dx * dy
            missing_cap = top_cap_area < 0.15 * footprint_approx and height >= 1.5
            if len(open_edges) >= 4 or missing_cap:
                cx, cy, cz = (min(xs) + max(xs)) * 0.5, (min(ys) + max(ys)) * 0.5, (zmin + zmax) * 0.5
                rec = {
                    "object": name,
                    "island_id": idx,
                    "tris": len(comp),
                    "open_boundary_edges": len(open_edges),
                    "missing_roof_cap": missing_cap,
                    "size_m": [round(dx, 2), round(dy, 2), round(height, 2)],
                    "xyz": [round(cx, 2), round(cy, 2), round(cz, 2)],
                }
                hollow_roof_shells.append(rec)
                hotspots.append({
                    "type": "HOLLOW_ROOF_SHELL",
                    "severity": 100 + len(open_edges) * 5,
                    "xyz": rec["xyz"],
                    "detail": f"{len(open_edges)} open edges, cap={not missing_cap}",
                })

    # 3. Prop Island Extraction -> Internal Prop-vs-Prop + Prop-vs-Building/Road/Pool
    prop_islands_info: list[dict[str, Any]] = []
    for name, d in obj_data.items():
        if d["role"] != "prop":
            continue
        islands = extract_connected_face_islands(d["bm"])
        for idx, comp in enumerate(islands):
            if len(comp) < 4:
                continue
            bvh, bmin, bmax, _ = faces_to_bvh_and_bounds(comp)
            span = bmax - bmin
            if max(span.x, span.y, span.z) < 0.15:
                continue
            prop_islands_info.append({
                "object": name,
                "island_id": idx,
                "tris": len(comp),
                "bvh": bvh,
                "bmin": bmin,
                "bmax": bmax,
                "center": aabb_center(bmin, bmax),
            })

    # Spatial grid hash (12m cells) for fast prop-vs-prop checks
    grid_prop: dict[tuple[int, int], list[int]] = defaultdict(list)
    for i, pi in enumerate(prop_islands_info):
        gx0, gx1 = int(math.floor(pi["bmin"].x / 12.0)), int(math.floor(pi["bmax"].x / 12.0))
        gy0, gy1 = int(math.floor(pi["bmin"].y / 12.0)), int(math.floor(pi["bmax"].y / 12.0))
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                grid_prop[(gx, gy)].append(i)

    tested_pairs: set[tuple[int, int]] = set()
    for cell_idxs in grid_prop.values():
        if len(cell_idxs) < 2:
            continue
        for a_k in range(len(cell_idxs)):
            ia = cell_idxs[a_k]
            pa = prop_islands_info[ia]
            for b_k in range(a_k + 1, len(cell_idxs)):
                ib = cell_idxs[b_k]
                pair = (ia, ib) if ia < ib else (ib, ia)
                if pair in tested_pairs:
                    continue
                tested_pairs.add(pair)
                pb = prop_islands_info[ib]
                if not aabb_overlaps(pa["bmin"], pa["bmax"], pb["bmin"], pb["bmax"], pad=0.0):
                    continue
                ov = pa["bvh"].overlap(pb["bvh"])
                if len(ov) >= 4:
                    c = (pa["center"] + pb["center"]) * 0.5
                    rec = {
                        "prop_a_island": pa["island_id"],
                        "prop_b_island": pb["island_id"],
                        "overlapping_tri_pairs": len(ov),
                        "xyz": [round(c.x, 2), round(c.y, 2), round(c.z, 2)],
                    }
                    prop_self_collisions.append(rec)
                    hotspots.append({
                        "type": "PROP_VS_PROP_CLIP",
                        "severity": 85 + min(len(ov), 100),
                        "xyz": rec["xyz"],
                        "detail": f"{len(ov)} tri pairs",
                    })

    # Prop islands vs Buildings (especially rooftop water towers clipping bulkheads & wall clips)
    env_targets = [d for d in obj_data.values() if d["role"] in {"buildings", "mlo_exterior"}]
    for pi in prop_islands_info:
        for env in env_targets:
            if not aabb_overlaps(pi["bmin"], pi["bmax"], env["bmin"], env["bmax"], pad=0.0):
                continue
            ov = pi["bvh"].overlap(env["bvh"])
            if len(ov) >= 8:
                c = pi["center"]
                # Ignore tiny flat contact right at z ~ 0
                if pi["bmax"].z < 0.25:
                    continue
                is_roof = c.z > 6.0
                rec = {
                    "prop_island": pi["island_id"],
                    "hit_object": env["obj"].name,
                    "is_rooftop_clip": is_roof,
                    "overlapping_tri_pairs": len(ov),
                    "xyz": [round(c.x, 2), round(c.y, 2), round(c.z, 2)],
                }
                prop_vs_env_collisions.append(rec)
                hotspots.append({
                    "type": "ROOF_PROP_CLIP" if is_roof else "FACADE_PROP_CLIP",
                    "severity": (95 if is_roof else 80) + min(len(ov), 100),
                    "xyz": rec["xyz"],
                    "detail": f"{len(ov)} tri pairs vs {env['obj'].name}",
                })

    # 4. Semantic Material-Layer Checks (Pools, Bike Lanes, Crosswalks, Medians, Fences, Seams)
    mat_faces: dict[str, list[tuple[bmesh.types.BMFace, str]]] = defaultdict(list)
    for name, d in obj_data.items():
        if d["role"] in {"mlo_interior", "portal"}:
            continue
        mnames = d["mat_names"]
        for f in d["bm"].faces:
            mname = mnames[f.material_index] if 0 <= f.material_index < len(mnames) else "NONE"
            mcls = classify_material(mname)
            mat_faces[mcls].append((f, name))

    def build_layer_bvh(layer_key: str) -> tuple[BVHTree | None, list[bmesh.types.BMFace]]:
        items = mat_faces.get(layer_key, [])
        if not items:
            return None, []
        flist = [it[0] for it in items]
        bvh, _, _, _ = faces_to_bvh_and_bounds(flist)
        return bvh, flist

    pool_bvh, _ = build_layer_bvh("pool_water")
    bike_bvh, bike_flist = build_layer_bvh("bike_lane")
    mark_bvh, mark_flist = build_layer_bvh("road_marking")
    grass_bvh, grass_flist = build_layer_bvh("grass")

    # 4a. Props inside Swimming Pools
    if pool_bvh is not None:
        # Check prop islands whose XY sits over pool_water
        pool_faces_list = [it[0] for it in mat_faces["pool_water"]]
        pool_xs = [v.co.x for f in pool_faces_list for v in f.verts]
        pool_ys = [v.co.y for f in pool_faces_list for v in f.verts]
        pmin = Vector((min(pool_xs), min(pool_ys), -2.0))
        pmax = Vector((max(pool_xs), max(pool_ys), 10.0))
        for pi in prop_islands_info:
            if not aabb_overlaps(pi["bmin"], pi["bmax"], pmin, pmax, pad=0.2):
                continue
            origin = Vector((pi["center"].x, pi["center"].y, pi["bmax"].z + 2.0))
            hit, _, _, _ = pool_bvh.ray_cast(origin, Vector((0, 0, -1)), 15.0)
            if hit is not None:
                rec = {
                    "prop_island": pi["island_id"],
                    "xyz": [round(pi["center"].x, 2), round(pi["center"].y, 2), round(pi["center"].z, 2)],
                }
                pool_intrusions.append(rec)
                hotspots.append({
                    "type": "PROP_IN_POOL",
                    "severity": 120,
                    "xyz": rec["xyz"],
                    "detail": "Prop spawned directly over pool_water",
                })

    # 4b. Road Markings / Crosswalks overlapping Bike Lanes or Raised Medians (Grass/Curb)
    if mark_bvh is not None and bike_bvh is not None:
        # Project vertically by checking XY proximity with slight Z tolerance (0.15m)
        # Build flat Z=0 BVHs for 2D planimetric overlap detection
        def flat_bvh(flist: list[bmesh.types.BMFace]) -> BVHTree:
            coords = []
            polys = []
            for f in flist:
                base = len(coords)
                for v in f.verts[:3]:
                    coords.append(Vector((v.co.x, v.co.y, 0.0)))
                polys.append((base, base + 1, base + 2))
            return BVHTree.FromPolygons(coords, polys)

        mark_2d = flat_bvh(mark_flist)
        bike_2d = flat_bvh(bike_flist)
        ov_mb = mark_2d.overlap(bike_2d)
        if ov_mb:
            # Cluster into spatial buckets (10m)
            seen_cells = set()
            for mi, _ in ov_mb:
                c = mark_flist[mi].calc_center_median()
                cell = (int(c.x // 12), int(c.y // 12))
                if cell in seen_cells:
                    continue
                seen_cells.add(cell)
                rec = {
                    "kind": "MARKING_OVER_BIKE_LANE",
                    "xyz": [round(c.x, 2), round(c.y, 2), round(c.z, 2)],
                }
                marking_vs_infra_overlaps.append(rec)
                hotspots.append({
                    "type": "CROSSWALK_ON_BIKE",
                    "severity": 75,
                    "xyz": rec["xyz"],
                    "detail": "Road marking overlaps green bike lane",
                })

        # Self-overlapping road markings (tangled X-shaped parking grids / double crosswalks)
        ov_self = mark_2d.overlap(mark_2d)
        seen_self_cells = set()
        for i1, i2 in ov_self:
            if i1 >= i2:
                continue
            f1, f2 = mark_flist[i1], mark_flist[i2]
            # Must be non-adjacent (0 shared vertices) and same elevation
            if abs(f1.calc_center_median().z - f2.calc_center_median().z) > 0.25:
                continue
            v1 = {(round(v.co.x, 3), round(v.co.y, 3)) for v in f1.verts}
            v2 = {(round(v.co.x, 3), round(v.co.y, 3)) for v in f2.verts}
            if not v1.isdisjoint(v2):
                continue
            c = f1.calc_center_median()
            cell = (int(c.x // 12), int(c.y // 12))
            if cell in seen_self_cells:
                continue
            seen_self_cells.add(cell)
            rec = {
                "kind": "SELF_OVERLAPPING_PAINT_STRIPS",
                "xyz": [round(c.x, 2), round(c.y, 2), round(c.z, 2)],
            }
            paint_self_overlaps.append(rec)
            hotspots.append({
                "type": "TANGLED_PAINT_LINES",
                "severity": 88,
                "xyz": rec["xyz"],
                "detail": "Crossing/overlapping parking or crosswalk paint strips",
            })

    # 4c. Sealed Fence Loops (Parking Lots Enclosed With Zero Driveway Gap)
    for name, d in obj_data.items():
        if d["role"] not in {"roads", "parks", "prop", "mlo_exterior"}:
            continue
        mnames = d["mat_names"]
        fence_faces = [
            f for f in d["bm"].faces
            if 0 <= f.material_index < len(mnames) and classify_material(mnames[f.material_index]) == "fence_metal"
            and f.calc_center_median().z < 4.5
        ]
        if not fence_faces:
            continue
        # Connected components among fence faces only
        fset = set(fence_faces)
        fvis: set[int] = set()
        for f in fence_faces:
            if f.index in fvis:
                continue
            comp = []
            q = deque([f])
            fvis.add(f.index)
            while q:
                cur = q.popleft()
                comp.append(cur)
                for v in cur.verts:
                    for nf in v.link_faces:
                        if nf in fset and nf.index not in fvis:
                            fvis.add(nf.index)
                            q.append(nf)
            xs = [v.co.x for cf in comp for v in cf.verts]
            ys = [v.co.y for cf in comp for v in cf.verts]
            zs = [v.co.z for cf in comp for v in cf.verts]
            dx, dy, dz = max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs)
            # Detect large closed perimeter fences (area > 120m2) by checking angular coverage around centroid
            if dx >= 10.0 and dy >= 10.0 and 0.6 <= dz <= 4.0:
                cx, cy = (min(xs) + max(xs)) * 0.5, (min(ys) + max(ys)) * 0.5
                bins = [False] * 36
                for cf in comp:
                    c = cf.calc_center_median()
                    ang = math.degrees(math.atan2(c.y - cy, c.x - cx)) % 360.0
                    bins[int(ang // 10.0)] = True
                coverage = sum(bins) / 36.0
                if coverage >= 0.94:  # 340+ degrees enclosed = sealed loop!
                    rec = {
                        "object": name,
                        "enclosed_pct": round(coverage * 100.0, 1),
                        "size_xy_m": [round(dx, 1), round(dy, 1)],
                        "xyz": [round(cx, 2), round(cy, 2), round(max(zs) * 0.5, 2)],
                    }
                    sealed_fence_loops.append(rec)
                    hotspots.append({
                        "type": "SEALED_FENCE_LOOP",
                        "severity": 92,
                        "xyz": rec["xyz"],
                        "detail": f"{rec['enclosed_pct']}% enclosed ({dx:.0f}x{dy:.0f}m)",
                    })

    # 4d. Slot-Boundary Seam Cracks (Limbo vs Surround Ground Surface Discontinuities)
    road_entries = [d for d in obj_data.values() if d["role"] == "roads"]
    if limbo_entries and road_entries:
        road_bvh = road_entries[0]["bvh"]
        seen_seam_cells = set()
        for limb in limbo_entries:
            limbo_bm = limb["bm"]
            limbo_mnames = limb["mat_names"]
            for e in limbo_bm.edges:
                if len(e.link_faces) != 1:
                    continue
                f = e.link_faces[0]
                if f.normal.z < 0.7:
                    continue
                mname = limbo_mnames[f.material_index] if 0 <= f.material_index < len(limbo_mnames) else ""
                if classify_material(mname) not in {"asphalt", "bike_lane", "bus_lane", "concrete"}:
                    continue
                mid = (e.verts[0].co + e.verts[1].co) * 0.5
                if not (-0.5 <= mid.z <= 0.30):
                    continue
                loc, _, _, dist = road_bvh.find_nearest(mid, 1.5)
                if loc is not None and (0.015 < dist < 0.85 or abs(loc.z - mid.z) > 0.015):
                    cell = (int(mid.x // 16), int(mid.y // 16))
                    if cell in seen_seam_cells:
                        continue
                    seen_seam_cells.add(cell)
                    rec = {
                        "gap_3d_m": round(dist, 3),
                        "z_step_m": round(abs(loc.z - mid.z), 3),
                        "material": mname,
                        "xyz": [round(mid.x, 2), round(mid.y, 2), round(mid.z, 2)],
                    }
                    slot_seam_cracks.append(rec)
                    hotspots.append({
                        "type": "SLOT_SEAM_CRACK",
                        "severity": 90,
                        "xyz": rec["xyz"],
                        "detail": f"gap={dist:.3f}m dz={abs(loc.z - mid.z):.3f}m",
                    })

    # 4e. Road Vertical Clearance Check (>= 4.6 m clear above drivable Layer 0 lanes)
    road_vertical_clearance_violations: list[dict[str, Any]] = []
    overhead_verts: list[Vector] = []
    overhead_polys: list[tuple[int, int, int]] = []
    for name, d in obj_data.items():
        if d["role"] in {"mlo_interior", "portal", "guide"}:
            continue
        mnames = d["mat_names"]
        base = len(overhead_verts)
        vmap: dict[int, int] = {}
        for f in d["bm"].faces:
            cz = f.calc_center_median().z
            if cz < 0.45 or cz > 5.0:
                continue
            mname = mnames[f.material_index] if 0 <= f.material_index < len(mnames) else ""
            mcls = classify_material(mname)
            if mcls in {"water", "pool_water", "road_marking", "asphalt", "bike_lane", "bus_lane"}:
                continue
            tri = []
            for v in f.verts[:3]:
                li = vmap.get(v.index)
                if li is None:
                    li = base + len(vmap)
                    vmap[v.index] = li
                    overhead_verts.append(v.co.copy())
                tri.append(li)
            overhead_polys.append((tri[0], tri[1], tri[2]))
    if overhead_polys and mat_faces.get("asphalt"):
        overhead_bvh = BVHTree.FromPolygons(overhead_verts, overhead_polys)
        tested_lane_cells: set[tuple[int, int]] = set()
        seen_vc_cells: set[tuple[int, int]] = set()
        for f, src_name in mat_faces["asphalt"]:
            if f.normal.z < 0.90 or f.calc_area() < 0.25:
                continue
            c = f.calc_center_median()
            # Focus on ground Layer 0 drivable roadbeds near z = 0
            if not (-0.05 <= c.z <= 0.05):
                continue
            lcell = (int(c.x // 5), int(c.y // 5))
            if lcell in tested_lane_cells:
                continue
            tested_lane_cells.add(lcell)
            ray_orig = Vector((c.x, c.y, c.z + 0.55))
            hit, _, _, hdist = overhead_bvh.ray_cast(ray_orig, Vector((0.0, 0.0, 1.0)), 4.00)
            if hit is not None:
                clearance_m = 0.55 + hdist
                if clearance_m < 4.55:
                    # Exclude flush <= 0.20 m wall trims/sills at zero-sidewalk alley edges by requiring
                    # >= 3 of 4 cardinal +/-0.40 m offsets around lane sample to also hit < 4.55 m.
                    cardinal_hits = 0
                    for ox_s, oy_s in ((0.40, 0.0), (-0.40, 0.0), (0.0, 0.40), (0.0, -0.40)):
                        h2, _, _, d2 = overhead_bvh.ray_cast(Vector((c.x + ox_s, c.y + oy_s, c.z + 0.55)), Vector((0.0, 0.0, 1.0)), 4.00)
                        if h2 is not None and (0.55 + d2) < 4.55:
                            cardinal_hits += 1
                    if cardinal_hits < 3:
                        continue
                    vcell = (int(c.x // 12), int(c.y // 12))
                    if vcell in seen_vc_cells:
                        continue
                    seen_vc_cells.add(vcell)
                    rec = {
                        "clearance_m": round(clearance_m, 2),
                        "min_required_m": 4.6,
                        "xyz": [round(c.x, 2), round(c.y, 2), round(hit.z, 2)],
                    }
                    road_vertical_clearance_violations.append(rec)
                    hotspots.append({
                        "type": "LOW_ROAD_CLEARANCE",
                        "severity": 96,
                        "xyz": rec["xyz"],
                        "detail": f"clearance={clearance_m:.2f}m < 4.6m",
                    })

    # Clean up BMeshes
    for d in obj_data.values():
        d["bm"].free()

    # Deduplicate hotspots within 18m so all 12 close-up panels show distinct problem spots
    hotspots.sort(key=lambda h: h["severity"], reverse=True)
    unique_hotspots: list[dict[str, Any]] = []
    for h in hotspots:
        hx, hy, hz = h["xyz"]
        if all(
            math.hypot(hx - u["xyz"][0], hy - u["xyz"][1]) > 18.0 or abs(hz - u["xyz"][2]) > 12.0
            for u in unique_hotspots
        ):
            unique_hotspots.append(h)
        if len(unique_hotspots) >= 12:
            break

    # Manifest, interior room AABB disjointness & POI telemetry check
    manifest_warnings: list[str] = []
    interior_room_aabb_overlaps: list[dict[str, Any]] = []
    mpath = repo_root / "builds" / slot_id / "master_ir_mlo" / "mlo_manifest.json"
    if mpath.exists():
        md = json.loads(mpath.read_text(encoding="utf-8"))
        socks = md.get("prop_sockets", [])
        zero_h = sum(1 for s in socks if abs(float(s.get("heading_deg", 0.0))) < 1e-4)
        if socks and zero_h >= len(socks) * 0.20:
            manifest_warnings.append(f"{zero_h}/{len(socks)} prop_sockets unrotated (heading_deg == 0.0)")

        int_rooms = [r for r in (md.get("rooms") or []) if int(r.get("index", 0)) >= 1]
        for ia in range(len(int_rooms)):
            for ib in range(ia + 1, len(int_rooms)):
                ra, rb = int_rooms[ia], int_rooms[ib]
                amin, amax = ra["bb_min"], ra["bb_max"]
                bmin, bmax = rb["bb_min"], rb["bb_max"]
                ox = min(amax[0], bmax[0]) - max(amin[0], bmin[0])
                oy = min(amax[1], bmax[1]) - max(amin[1], bmin[1])
                oz = min(amax[2], bmax[2]) - max(amin[2], bmin[2])
                if ox > 1e-4 and oy > 1e-4 and oz > 1e-4:
                    interior_room_aabb_overlaps.append({
                        "room_a": ra["name"],
                        "room_b": rb["name"],
                        "overlap_m3": round(ox * oy * oz, 4),
                    })

    audit = {
        "slot_id": slot_id,
        "blender_version": bpy.app.version_string,
        "materials_detected": all_materials_seen,
        "summary": {
            "hollow_roof_shells": len(hollow_roof_shells),
            "prop_vs_prop_collisions": len(prop_self_collisions),
            "prop_vs_building_rooftop_collisions": sum(1 for x in prop_vs_env_collisions if x["is_rooftop_clip"]),
            "prop_vs_building_facade_collisions": sum(1 for x in prop_vs_env_collisions if not x["is_rooftop_clip"]),
            "props_inside_swimming_pools": len(pool_intrusions),
            "tangled_self_overlapping_paint_clusters": len(paint_self_overlaps),
            "crosswalk_marking_over_bike_lane_clusters": len(marking_vs_infra_overlaps),
            "sealed_fence_loops_no_driveway": len(sealed_fence_loops),
            "slot_boundary_seam_crack_clusters": len(slot_seam_cracks),
            "interior_room_z_fighting_pairs": len(room_z_fighting),
            "interior_room_aabb_overlaps": len(interior_room_aabb_overlaps),
            "road_vertical_clearance_violations": len(road_vertical_clearance_violations),
            "objects_with_degenerate_tris": len(degenerate_by_obj),
            "manifest_warnings": len(manifest_warnings),
        },
        "manifest_warnings": manifest_warnings,
        "hollow_roof_shells_top20": hollow_roof_shells[:20],
        "sealed_fence_loops": sealed_fence_loops[:20],
        "props_inside_swimming_pools": pool_intrusions[:20],
        "slot_seam_cracks_top20": slot_seam_cracks[:20],
        "tangled_paint_overlaps_top20": paint_self_overlaps[:20],
        "marking_vs_bike_overlaps_top20": marking_vs_infra_overlaps[:20],
        "prop_vs_prop_collisions_top25": prop_self_collisions[:25],
        "prop_vs_building_collisions_top25": prop_vs_env_collisions[:25],
        "interior_room_z_fighting": room_z_fighting,
        "interior_room_aabb_overlaps": interior_room_aabb_overlaps,
        "road_vertical_clearance_violations": road_vertical_clearance_violations[:20],
        "degenerate_tris": degenerate_by_obj,
        "rendered_defect_hotspots": unique_hotspots,
    }
    return audit, unique_hotspots, scene_bvh, slot_min, slot_max


# ---------------------------------------------------------------------------
# Ultra-Close Visual Rendering (16 Micro-Ortho Tiles + Defect Hotspots + Sweep)
# ---------------------------------------------------------------------------

def render_16_micro_ortho_sheets(
    scene: bpy.types.Scene,
    cam_obj: bpy.types.Object,
    slot_id: str,
    center: Vector,
    total_span_m: float,
    tile_px: int,
    out_dir: Path,
) -> list[str]:
    """
    Divides a total_span_m x total_span_m square (default 300m -> 75m/tile)
    into 16 clean North-up tiles (cols A..D west-to-east, rows 1..4 north-to-south),
    and stitches them into 4 crisp 2x2 PNGs: NW, NE, SW, SE (~10cm/pixel).
    """
    cam_obj.data.type = "ORTHO"
    cam_obj.data.clip_start = 0.5
    cam_obj.data.clip_end = 1000.0
    tile_m = total_span_m / 4.0
    cam_obj.data.ortho_scale = tile_m  # exact edge-to-edge tiling, zero double-vision overlap
    scene.render.resolution_x = tile_px
    scene.render.resolution_y = tile_px

    tmp_dir = out_dir / "_tmp_micro_ortho"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    col_letters = ["A", "B", "C", "D"]
    tile_map: dict[tuple[int, int], tuple[str, Path]] = {}

    for r in range(4):  # 0 = Northmost, 3 = Southmost
        cy = center.y + (1.5 - r) * tile_m
        for c in range(4):  # 0 = Westmost, 3 = Eastmost
            cx = center.x + (c - 1.5) * tile_m
            code = f"{col_letters[c]}{r + 1}"
            cam_obj.location = Vector((cx, cy, 260.0))
            cam_obj.rotation_euler = (0.0, 0.0, 0.0)
            p = tmp_dir / f"tile_{code}.png"
            scene.render.filepath = str(p)
            bpy.ops.render.render(write_still=True)
            label = f"{code} | XY=({cx:.0f},{cy:.0f}) | {tile_m:.0f}M"
            tile_map[(r, c)] = (label, p)

    quadrants = [
        ("NW", [(0, 0), (0, 1), (1, 0), (1, 1)]),
        ("NE", [(0, 2), (0, 3), (1, 2), (1, 3)]),
        ("SW", [(2, 0), (2, 1), (3, 0), (3, 1)]),
        ("SE", [(2, 2), (2, 3), (3, 2), (3, 3)]),
    ]
    out_files: list[str] = []
    for qname, coords in quadrants:
        qtiles = [tile_map[rc] for rc in coords]
        out_path = out_dir / f"micro_ortho_{qname}.png"
        stitch_labeled_grid(
            qtiles,
            rows=2,
            cols=2,
            out_path=out_path,
            header_text=f"{slot_id.upper()} MICRO-ORTHO {qname} ({tile_m:.0f}M/TILE, NORTH-UP)",
        )
        out_files.append(str(out_path))
    return out_files


def pick_unobstructed_camera_pos(
    target: Vector, scene_bvh: BVHTree, dist: float, z_lift: float
) -> Vector:
    offsets = [
        Vector((dist, -dist, z_lift)),
        Vector((-dist, -dist, z_lift)),
        Vector((dist, dist, z_lift)),
        Vector((-dist, dist, z_lift)),
    ]
    best_pos = target + offsets[0]
    best_clear = -1.0
    for off in offsets:
        cand = target + off
        direction = (target - cand)
        total_len = direction.length
        hit, _, _, hit_dist = scene_bvh.ray_cast(cand, direction.normalized(), total_len - 1.5)
        clearance = total_len if hit is None else hit_dist
        if clearance > best_clear:
            best_clear = clearance
            best_pos = cand
            if hit is None:
                break
    return best_pos


def render_defect_hotspots_sheet(
    scene: bpy.types.Scene,
    cam_obj: bpy.types.Object,
    slot_id: str,
    hotspots: list[dict[str, Any]],
    scene_bvh: BVHTree,
    w: int,
    h: int,
    out_dir: Path,
) -> Path | None:
    out_path = out_dir / "defect_hotspots_sheet.png"
    if not hotspots:
        if out_path.exists():
            out_path.unlink()
        return None
    cam_obj.data.type = "PERSP"
    cam_obj.data.lens = 32.0
    cam_obj.data.clip_start = 0.2
    cam_obj.data.clip_end = 1200.0
    scene.render.resolution_x = w
    scene.render.resolution_y = h

    tmp_dir = out_dir / "_tmp_hotspots"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tiles: list[tuple[str, Path]] = []

    for idx, hs in enumerate(hotspots[:12]):
        tx, ty, tz = hs["xyz"]
        target = Vector((tx, ty, tz))
        dist = 16.0 if hs["type"] in {"HOLLOW_ROOF_SHELL", "ROOF_PROP_CLIP", "PROP_VS_PROP_CLIP"} else 24.0
        z_lift = 14.0 if tz > 5.0 else 18.0
        cam_obj.location = pick_unobstructed_camera_pos(target, scene_bvh, dist, z_lift)
        point_camera_at(cam_obj, target)

        p = tmp_dir / f"hs_{idx:02d}.png"
        scene.render.filepath = str(p)
        bpy.ops.render.render(write_still=True)
        label = f"#{idx + 1} {hs['type']} ({tx:.0f},{ty:.0f},{tz:.0f})"
        tiles.append((label, p))

    cols = 4
    rows = math.ceil(len(tiles) / cols)
    out_path = out_dir / "defect_hotspots_sheet.png"
    stitch_labeled_grid(
        tiles,
        rows=rows,
        cols=cols,
        out_path=out_path,
        header_text=f"{slot_id.upper()} AUTO-TARGETED 3D DEFECT HOTSPOTS ({len(tiles)} CLUSTERS)",
    )
    return out_path


def render_street_and_roof_sweep(
    scene: bpy.types.Scene,
    cam_obj: bpy.types.Object,
    slot_id: str,
    slot_min: Vector,
    slot_max: Vector,
    scene_bvh: BVHTree,
    w: int,
    h: int,
    out_dir: Path,
) -> Path:
    cam_obj.data.type = "PERSP"
    cam_obj.data.lens = 28.0
    scene.render.resolution_x = w
    scene.render.resolution_y = h

    cx = (slot_min.x + slot_max.x) * 0.5
    cy = (slot_min.y + slot_max.y) * 0.5
    hx = max((slot_max.x - slot_min.x) * 0.45, 45.0)
    hy = max((slot_max.y - slot_min.y) * 0.45, 45.0)

    # 4 low-angle street/curb seam probes + 4 elevated rooftop inspections
    probes = [
        ("SEAM_NORTH_EDGE", Vector((cx, cy + hy, 1.5)), 38.0, 22.0),
        ("SEAM_SOUTH_EDGE", Vector((cx, cy - hy, 1.5)), 38.0, 22.0),
        ("SEAM_EAST_EDGE", Vector((cx + hx, cy, 1.5)), 38.0, 22.0),
        ("SEAM_WEST_EDGE", Vector((cx - hx, cy, 1.5)), 38.0, 22.0),
        ("ROOF_NW_BLOCK", Vector((cx - hx * 0.7, cy + hy * 0.7, 22.0)), 42.0, 26.0),
        ("ROOF_NE_BLOCK", Vector((cx + hx * 0.7, cy + hy * 0.7, 22.0)), 42.0, 26.0),
        ("ROOF_SW_BLOCK", Vector((cx - hx * 0.7, cy - hy * 0.7, 22.0)), 42.0, 26.0),
        ("ROOF_SE_BLOCK", Vector((cx + hx * 0.7, cy - hy * 0.7, 22.0)), 42.0, 26.0),
    ]

    tmp_dir = out_dir / "_tmp_sweep"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    tiles: list[tuple[str, Path]] = []

    for label, target, dist, z_lift in probes:
        cam_obj.location = pick_unobstructed_camera_pos(target, scene_bvh, dist, z_lift)
        point_camera_at(cam_obj, target)
        p = tmp_dir / f"{label}.png"
        scene.render.filepath = str(p)
        bpy.ops.render.render(write_still=True)
        tiles.append((label, p))

    out_path = out_dir / "street_roof_sweep.png"
    stitch_labeled_grid(
        tiles,
        rows=2,
        cols=4,
        out_path=out_path,
        header_text=f"{slot_id.upper()} SEAM & ROOFTOP CLOSE-UP SWEEP",
    )
    return out_path


# ---------------------------------------------------------------------------
# Main Runner
# ---------------------------------------------------------------------------

def inspect_slot(args: argparse.Namespace, repo_root: Path, slot_id: str) -> None:
    blend_path = find_slot_blend(repo_root, slot_id)
    if blend_path is None:
        print(f"[SKIP] No .blend found for '{slot_id}'")
        return

    print(f"\n=== Deep Every-Inch Inspect: {slot_id} ({blend_path.name}) ===")
    bpy.ops.wm.open_mainfile(filepath=str(blend_path))
    scene = bpy.context.scene
    engine = configure_render_engine(scene, args.samples)
    depsgraph = bpy.context.evaluated_depsgraph_get()

    out_dir = repo_root / "builds" / slot_id / "qa_renders" / "deep_inspect"
    out_dir.mkdir(parents=True, exist_ok=True)

    audit, hotspots, scene_bvh, slot_min, slot_max = run_deep_audit(repo_root, slot_id, depsgraph)
    audit["blend_file"] = str(blend_path.relative_to(repo_root))
    audit["render_engine"] = engine

    if not args.skip_renders:
        cam_obj = ensure_camera(scene)
        center = Vector(((slot_min.x + slot_max.x) * 0.5, (slot_min.y + slot_max.y) * 0.5, 0.0))
        ortho_paths = render_16_micro_ortho_sheets(
            scene, cam_obj, slot_id, center, args.micro_span_m, args.micro_tile_px, out_dir
        )
        hs_path = render_defect_hotspots_sheet(
            scene, cam_obj, slot_id, hotspots, scene_bvh, args.hotspot_w, args.hotspot_h, out_dir
        )
        sweep_path = render_street_and_roof_sweep(
            scene, cam_obj, slot_id, slot_min, slot_max, scene_bvh, args.hotspot_w, args.hotspot_h, out_dir
        )
        audit["outputs"] = {
            "micro_ortho_sheets": [str(Path(p).relative_to(repo_root)) for p in ortho_paths],
            "defect_hotspots_sheet": str(hs_path.relative_to(repo_root)) if hs_path else None,
            "street_roof_sweep": str(sweep_path.relative_to(repo_root)),
        }

    json_path = out_dir / "deep_audit.json"
    json_path.write_text(json.dumps(audit, indent=2), encoding="utf-8")
    print(f"[OK] {slot_id} -> {json_path}")
    print("     Summary:", json.dumps(audit["summary"]))


def main() -> None:
    args = parse_args()
    repo_root = Path(args.repo_root).resolve()
    for slot_id in args.slots:
        inspect_slot(args, repo_root, slot_id)


if __name__ == "__main__":
    main()