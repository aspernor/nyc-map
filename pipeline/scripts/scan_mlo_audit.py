#!/usr/bin/env python3
"""
Standalone headless Blender 5.3 every-inch MLO audit scanner.
Outputs per slot into builds/<slot_id>/qa_renders/every_inch_audit/:
  1. ortho_4quadrants.png   — 2x2 North-up 4x zoomed orthographic grid (NW, NE, SW, SE)
  2. perimeter_360_sheet.png — 2x4 low-altitude 360-degree orbit around every facade & seam
  3. mesh_audit.json        — bmesh + BVHTree geometry, Z-fighting, floating-prop, portal & manifest audit

Usage:
  blender --background --python pipeline/scripts/scan_mlo_audit.py -- --slots bx_rpt mn_sugar_hill mn_grant
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

try:
    from PIL import Image, ImageDraw
    HAS_PIL = True
except Exception:
    HAS_PIL = False


# ---------------------------------------------------------------------------
# CLI & Blend Discovery
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description="Every-inch Blender 5.3 MLO audit scanner")
    parser.add_argument(
        "--slots",
        nargs="+",
        default=["bx_rpt", "mn_sugar_hill", "mn_grant"],
        help="Slot IDs under builds/<slot_id>/ to audit",
    )
    parser.add_argument("--repo-root", default=".", help="Repository root directory")
    parser.add_argument("--tile-size", type=int, default=1024, help="Tile resolution for ortho quadrants (px)")
    parser.add_argument("--orbit-width", type=int, default=960, help="Per-angle width for 360 perimeter sheet")
    parser.add_argument("--orbit-height", type=int, default=540, help="Per-angle height for 360 perimeter sheet")
    parser.add_argument("--samples", type=int, default=16, help="Render samples")
    parser.add_argument("--skip-renders", action="store_true", help="Only run mesh_audit.json")
    return parser.parse_args(argv)


def find_slot_blend(repo_root: Path, slot_id: str) -> Path | None:
    slot_dir = repo_root / "builds" / slot_id
    candidates = [
        slot_dir / f"{slot_id}_1to1_full.blend",
        slot_dir / f"{slot_id}_slot_final.blend",
        slot_dir / f"{slot_id}_slot_base.blend",
    ]
    for path in candidates:
        if path.exists():
            return path
    blends = sorted(slot_dir.glob("*.blend"))
    return blends[0] if blends else None


# ---------------------------------------------------------------------------
# Blender 5.x Render Setup & Native Grid Stitching
# ---------------------------------------------------------------------------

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


def ensure_audit_camera(scene: bpy.types.Scene) -> bpy.types.Object:
    cam_data = bpy.data.cameras.new("AUDIT_SCAN_CAM_DATA")
    cam_obj = bpy.data.objects.new("AUDIT_SCAN_CAM", cam_data)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj
    return cam_obj


def point_camera_at(cam_obj: bpy.types.Object, target: Vector) -> None:
    direction = target - cam_obj.location
    rot_quat = direction.to_track_quat("-Z", "Y")
    cam_obj.rotation_euler = rot_quat.to_euler()


def stitch_grid_png(
    tile_paths: list[tuple[str, Path]],
    rows: int,
    cols: int,
    out_path: Path,
    header_text: str,
) -> None:
    if HAS_PIL:
        first = Image.open(tile_paths[0][1]).convert("RGB")
        tw, th = first.size
        header_h = 44
        label_h = 26
        canvas = Image.new("RGB", (cols * tw, header_h + rows * (th + label_h)), (16, 20, 26))
        draw = ImageDraw.Draw(canvas)
        draw.text((16, 14), header_text, fill=(235, 242, 250))

        for idx, (label, path) in enumerate(tile_paths):
            r, c = divmod(idx, cols)
            x0 = c * tw
            y0 = header_h + r * (th + label_h)
            tile = Image.open(path).convert("RGB")
            canvas.paste(tile, (x0, y0))
            draw.rectangle([x0, y0 + th, x0 + tw, y0 + th + label_h], fill=(22, 28, 36))
            draw.text((x0 + 10, y0 + th + 6), label, fill=(220, 230, 240))

        canvas.save(out_path)
        return

    # Pure Blender + NumPy fallback (zero external pip dependencies)
    loaded = []
    for _, path in tile_paths:
        img = bpy.data.images.load(str(path), check_existing=False)
        w, h = img.size[0], img.size[1]
        arr = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(arr)
        loaded.append(arr.reshape((h, w, 4)))
        bpy.data.images.remove(img)

    th, tw, _ = loaded[0].shape
    grid = np.zeros((rows * th, cols * tw, 4), dtype=np.float32)
    grid[:, :, 3] = 1.0
    for idx, tile in enumerate(loaded):
        r, c = divmod(idx, cols)
        # Blender image buffers are bottom-to-top
        y0 = (rows - 1 - r) * th
        x0 = c * tw
        grid[y0 : y0 + th, x0 : x0 + tw, :] = tile

    out_img = bpy.data.images.new("AUDIT_GRID_TMP", width=cols * tw, height=rows * th, alpha=True)
    out_img.pixels.foreach_set(grid.ravel())
    out_img.filepath_raw = str(out_path)
    out_img.file_format = "PNG"
    out_img.save()
    bpy.data.images.remove(out_img)


# ---------------------------------------------------------------------------
# Scene Bounds & Collections Helpers
# ---------------------------------------------------------------------------

def get_collection_objects(name_prefix: str) -> list[bpy.types.Object]:
    objs: list[bpy.types.Object] = []
    seen: set[str] = set()
    for col in bpy.data.collections:
        if col.name == name_prefix or col.name.startswith(name_prefix):
            for obj in col.all_objects:
                if obj.name not in seen:
                    seen.add(obj.name)
                    objs.append(obj)
    return objs


def object_world_aabb(obj: bpy.types.Object) -> tuple[Vector, Vector]:
    corners = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]
    xs = [c.x for c in corners]
    ys = [c.y for c in corners]
    zs = [c.z for c in corners]
    return Vector((min(xs), min(ys), min(zs))), Vector((max(xs), max(ys), max(zs)))


def aabb_overlaps(
    a_min: Vector, a_max: Vector, b_min: Vector, b_max: Vector, eps: float = 0.01
) -> bool:
    return (
        a_min.x <= b_max.x + eps
        and a_max.x >= b_min.x - eps
        and a_min.y <= b_max.y + eps
        and a_max.y >= b_min.y - eps
        and a_min.z <= b_max.z + eps
        and a_max.z >= b_min.z - eps
    )


def compute_scene_bounds(mesh_objs: list[bpy.types.Object]) -> tuple[Vector, Vector]:
    slot_objs = [o for o in get_collection_objects("SLOT_MLO_EXPORT") if o.type == "MESH"]
    target_objs = slot_objs if slot_objs else mesh_objs
    mins, maxs = [], []
    for obj in target_objs:
        if "PORTAL" in obj.name.upper() or "BOUNDS" in obj.name.upper():
            continue
        bmin, bmax = object_world_aabb(obj)
        mins.append(bmin)
        maxs.append(bmax)
    if not mins:
        return Vector((-100, -100, 0)), Vector((100, 100, 40))
    return (
        Vector((min(v.x for v in mins), min(v.y for v in mins), min(v.z for v in mins))),
        Vector((max(v.x for v in maxs), max(v.y for v in maxs), max(v.z for v in maxs))),
    )


# ---------------------------------------------------------------------------
# 1. Ortho 4-Quadrants + 2. Perimeter 360 Renders
# ---------------------------------------------------------------------------

def render_ortho_4quadrants(
    scene: bpy.types.Scene,
    cam_obj: bpy.types.Object,
    slot_id: str,
    center: Vector,
    span_m: float,
    tile_size: int,
    out_dir: Path,
) -> Path:
    cam_obj.data.type = "ORTHO"
    cam_obj.data.clip_start = 0.5
    cam_obj.data.clip_end = 1000.0
    quad_span = span_m * 0.50  # exact seamless 2x2 quadrants (zero duplicated center seam)
    cam_obj.data.ortho_scale = quad_span
    scene.render.resolution_x = tile_size
    scene.render.resolution_y = tile_size

    q_off = span_m * 0.25
    quads = [
        ("Q1_NW_ZOOM", Vector((center.x - q_off, center.y + q_off, 280.0))),
        ("Q2_NE_ZOOM", Vector((center.x + q_off, center.y + q_off, 280.0))),
        ("Q3_SW_ZOOM", Vector((center.x - q_off, center.y - q_off, 280.0))),
        ("Q4_SE_ZOOM", Vector((center.x + q_off, center.y - q_off, 280.0))),
    ]

    tiles: list[tuple[str, Path]] = []
    tmp_dir = out_dir / "_tmp_ortho"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    for label, pos in quads:
        cam_obj.location = pos
        cam_obj.rotation_euler = (0.0, 0.0, 0.0)  # strictly North-up (+Y up, -Z down)
        tile_path = tmp_dir / f"{label}.png"
        scene.render.filepath = str(tile_path)
        bpy.ops.render.render(write_still=True)
        tiles.append((f"{label} ({quad_span:.0f}m x {quad_span:.0f}m)", tile_path))

    sheet_path = out_dir / "ortho_4quadrants.png"
    stitch_grid_png(
        tiles,
        rows=2,
        cols=2,
        out_path=sheet_path,
        header_text=f"EVERY-INCH ORTHO 4-QUADRANT AUDIT — {slot_id.upper()} (North-Up | {span_m:.0f}m window)",
    )
    return sheet_path


def render_perimeter_360(
    scene: bpy.types.Scene,
    cam_obj: bpy.types.Object,
    slot_id: str,
    slot_min: Vector,
    slot_max: Vector,
    width: int,
    height: int,
    out_dir: Path,
) -> Path:
    cam_obj.data.type = "PERSP"
    cam_obj.data.lens = 28.0
    cam_obj.data.clip_start = 0.2
    cam_obj.data.clip_end = 1500.0
    scene.render.resolution_x = width
    scene.render.resolution_y = height

    center = Vector(((slot_min.x + slot_max.x) * 0.5, (slot_min.y + slot_max.y) * 0.5, 8.0))
    radius = max(slot_max.x - slot_min.x, slot_max.y - slot_min.y) * 0.72
    radius = max(radius, 85.0)
    cam_z = 26.0

    angles = [
        ("01_N_000deg", 0),
        ("02_NE_045deg", 45),
        ("03_E_090deg", 90),
        ("04_SE_135deg", 135),
        ("05_S_180deg", 180),
        ("06_SW_225deg", 225),
        ("07_W_270deg", 270),
        ("08_NW_315deg", 315),
    ]

    tiles: list[tuple[str, Path]] = []
    tmp_dir = out_dir / "_tmp_orbit"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    for label, deg in angles:
        rad = math.radians(deg)
        # 0 deg = looking from North (+Y) southwards
        cam_x = center.x + math.sin(rad) * radius
        cam_y = center.y + math.cos(rad) * radius
        cam_obj.location = Vector((cam_x, cam_y, cam_z))
        point_camera_at(cam_obj, center)
        tile_path = tmp_dir / f"{label}.png"
        scene.render.filepath = str(tile_path)
        bpy.ops.render.render(write_still=True)
        tiles.append((f"{label} (r={radius:.0f}m, z={cam_z:.0f}m)", tile_path))

    sheet_path = out_dir / "perimeter_360_sheet.png"
    stitch_grid_png(
        tiles,
        rows=2,
        cols=4,
        out_path=sheet_path,
        header_text=f"EVERY-INCH 360 PERIMETER ORBIT AUDIT — {slot_id.upper()}",
    )
    return sheet_path


# ---------------------------------------------------------------------------
# 3. Mathematical bmesh + BVHTree + Manifest Audit
# ---------------------------------------------------------------------------

def build_world_bmesh_and_bvh(
    obj: bpy.types.Object, depsgraph: bpy.types.Depsgraph
) -> tuple[bmesh.types.BMesh, BVHTree]:
    eval_obj = obj.evaluated_get(depsgraph)
    mesh = eval_obj.to_mesh()
    bm = bmesh.new()
    bm.from_mesh(mesh)
    eval_obj.to_mesh_clear()
    bmesh.ops.transform(bm, matrix=obj.matrix_world, verts=bm.verts)
    bmesh.ops.triangulate(bm, faces=bm.faces)
    bm.faces.ensure_lookup_table()
    bm.edges.ensure_lookup_table()
    bm.verts.ensure_lookup_table()
    bm.normal_update()
    bvh = BVHTree.FromBMesh(bm)
    return bm, bvh


def classify_object_role(obj: bpy.types.Object) -> str:
    col_names = " ".join(c.name.upper() for c in obj.users_collection)
    name_u = obj.name.upper()
    if "PORTAL" in col_names or "PORTAL" in name_u:
        return "portal"
    if "GUIDE" in col_names or "BOUNDS" in name_u:
        return "guide"
    if any(k in col_names or k in name_u for k in ("PROP", "TREE", "LAMP", "BENCH", "HYDRANT", "BEACON", "GANTRY", "BOLLARD", "SHELTER", "HOOP", "PLAYGROUND")):
        return "prop"
    if "ROOM_00" in col_names or "LIMBO" in name_u:
        return "mlo_exterior"
    if "ROOM_0" in col_names or "ROOM_" in name_u:
        return "mlo_interior"
    return "surround"


def run_mesh_and_manifest_audit(
    repo_root: Path, slot_id: str, depsgraph: bpy.types.Depsgraph
) -> dict[str, Any]:
    mesh_objs = [
        o for o in bpy.data.objects
        if o.type == "MESH" and not o.hide_render and len(o.data.polygons) > 0
    ]

    cache: dict[str, dict[str, Any]] = {}
    topology_issues: list[dict[str, Any]] = []
    inverted_normal_objects: list[dict[str, Any]] = []
    floating_props: list[dict[str, Any]] = []
    z_fighting_pairs: list[dict[str, Any]] = []
    prop_intersections: list[dict[str, Any]] = []
    portal_piercings: list[dict[str, Any]] = []

    total_tris = 0

    for obj in mesh_objs:
        role = classify_object_role(obj)
        if role == "guide":
            continue
        bm, bvh = build_world_bmesh_and_bvh(obj, depsgraph)
        bmin, bmax = object_world_aabb(obj)
        tri_count = len(bm.faces)
        total_tris += tri_count

        degenerate = sum(1 for f in bm.faces if f.calc_area() < 1e-6)
        non_manifold = sum(1 for e in bm.edges if not e.is_manifold and not e.is_boundary)
        loose_verts = sum(1 for v in bm.verts if len(v.link_edges) == 0)

        # Check closed-shell inverted normals (negative signed volume)
        is_closed = len(bm.edges) > 0 and all(e.is_manifold for e in bm.edges)
        signed_vol = bm.calc_volume(signed=True) if is_closed else None
        if signed_vol is not None and signed_vol < -1e-3:
            inverted_normal_objects.append({
                "object": obj.name,
                "role": role,
                "signed_volume_m3": round(signed_vol, 3),
                "center": [round((bmin.x + bmax.x) * 0.5, 2), round((bmin.y + bmax.y) * 0.5, 2), round((bmin.z + bmax.z) * 0.5, 2)],
            })

        # Flag downward-facing ground/roof slabs on large flat meshes
        if degenerate > 0 or non_manifold > 0 or loose_verts > 0:
            topology_issues.append({
                "object": obj.name,
                "role": role,
                "tris": tri_count,
                "degenerate_tris": degenerate,
                "non_manifold_edges": non_manifold,
                "loose_verts": loose_verts,
            })

        cache[obj.name] = {
            "obj": obj,
            "role": role,
            "bm": bm,
            "bvh": bvh,
            "bmin": bmin,
            "bmax": bmax,
            "tris": tri_count,
        }

    # Build combined ground/environment raycast list for floating-prop checks
    support_roles = {"surround", "mlo_exterior", "mlo_interior"}
    prop_entries = [v for v in cache.values() if v["role"] == "prop"]
    support_entries = [v for v in cache.values() if v["role"] in support_roles]

    for p in prop_entries:
        bmin, bmax = p["bmin"], p["bmax"]
        if bmin.z <= 0.18:
            continue
        origin = Vector(((bmin.x + bmax.x) * 0.5, (bmin.y + bmax.y) * 0.5, bmin.z + 0.08))
        down = Vector((0.0, 0.0, -1.0))
        min_dist = 999.0
        for s in support_entries:
            if not (s["bmin"].x - 0.5 <= origin.x <= s["bmax"].x + 0.5 and s["bmin"].y - 0.5 <= origin.y <= s["bmax"].y + 0.5):
                continue
            hit, _, _, dist = s["bvh"].ray_cast(origin, down, 50.0)
            if hit is not None and dist < min_dist:
                min_dist = dist
        if min_dist > 0.30:
            floating_props.append({
                "object": p["obj"].name,
                "bottom_z": round(bmin.z, 3),
                "gap_to_support_m": round(min_dist, 3) if min_dist < 900 else None,
                "xy": [round(origin.x, 2), round(origin.y, 2)],
            })

    # Pairwise BVH overlap for Z-fighting, prop collisions & portal piercing
    names = list(cache.keys())
    for i in range(len(names)):
        a = cache[names[i]]
        for j in range(i + 1, len(names)):
            b = cache[names[j]]
            if not aabb_overlaps(a["bmin"], a["bmax"], b["bmin"], b["bmax"], eps=0.005):
                continue

            # Portal piercing check
            if a["role"] == "portal" or b["role"] == "portal":
                portal_e = a if a["role"] == "portal" else b
                other_e = b if a["role"] == "portal" else a
                if other_e["role"] == "portal":
                    continue
                pairs = portal_e["bvh"].overlap(other_e["bvh"])
                if pairs:
                    # Filter out edge-only touches by verifying centroid distance to portal plane
                    p_face = portal_e["bm"].faces[0]
                    p_center = p_face.calc_center_median()
                    p_norm = p_face.normal
                    piercing_hits = 0
                    for _, of_idx in pairs[:500]:
                        of = other_e["bm"].faces[of_idx]
                        # Check vertices on both sides of the portal plane
                        dots = [(v.co - p_center).dot(p_norm) for v in of.verts]
                        if min(dots) < -0.02 and max(dots) > 0.02:
                            piercing_hits += 1
                    if piercing_hits > 0:
                        portal_piercings.append({
                            "portal": portal_e["obj"].name,
                            "pierced_by": other_e["obj"].name,
                            "piercing_tris": piercing_hits,
                        })
                continue

            overlaps = a["bvh"].overlap(b["bvh"])
            if not overlaps:
                continue

            coplanar_count = 0
            sample_xyz = None
            for fa_idx, fb_idx in overlaps[:400]:
                fa = a["bm"].faces[fa_idx]
                fb = b["bm"].faces[fb_idx]
                if abs(fa.normal.dot(fb.normal)) > 0.985:
                    plane_dist = abs((fb.calc_center_median() - fa.calc_center_median()).dot(fa.normal))
                    if plane_dist < 0.015:
                        coplanar_count += 1
                        if sample_xyz is None:
                            c = fa.calc_center_median()
                            sample_xyz = [round(c.x, 2), round(c.y, 2), round(c.z, 2)]

            if coplanar_count > 0:
                z_fighting_pairs.append({
                    "object_a": a["obj"].name,
                    "object_b": b["obj"].name,
                    "coplanar_overlapping_tris": coplanar_count,
                    "sample_xyz": sample_xyz,
                })
            elif a["role"] == "prop" or b["role"] == "prop":
                c = a["bm"].faces[overlaps[0][0]].calc_center_median()
                prop_intersections.append({
                    "object_a": a["obj"].name,
                    "role_a": a["role"],
                    "object_b": b["obj"].name,
                    "role_b": b["role"],
                    "overlapping_tri_pairs": len(overlaps),
                    "sample_xyz": [round(c.x, 2), round(c.y, 2), round(c.z, 2)],
                })

    # Clean up BMesh memory
    for entry in cache.values():
        entry["bm"].free()

    # Telemetry & Manifest Audit (catches unrotated sockets & Overture fallbacks)
    manifest_findings: list[str] = []
    manifest_path = repo_root / "builds" / slot_id / "master_ir_mlo" / "mlo_manifest.json"
    if manifest_path.exists():
        mdata = json.loads(manifest_path.read_text(encoding="utf-8"))
        sockets = mdata.get("prop_sockets", [])
        zero_hdg = sum(1 for s in sockets if abs(float(s.get("heading_deg", 0.0))) < 1e-4)
        if sockets and zero_hdg >= len(sockets) * 0.75:
            manifest_findings.append(
                f"{zero_hdg}/{len(sockets)} prop_sockets have heading_deg == 0.0 (unrotated relative to curbs/walls)"
            )
        limbo_bb = mdata.get("envelope", {})
        if limbo_bb.get("bb_max", [0, 0, 0])[2] > 119.5:
            manifest_findings.append(
                f"Envelope max Z ({limbo_bb['bb_max'][2]}m) approaches FiveM +120m entity extent clamp"
            )

    poi_path = repo_root / "builds" / slot_id / "qa_renders" / "pass_1to1" / "poi_qa_report.json"
    if not poi_path.exists():
        poi_path = repo_root / "builds" / slot_id / "poi_qa_report.json"
    if poi_path.exists():
        pdata = json.loads(poi_path.read_text(encoding="utf-8"))
        if pdata.get("overture_source") == "osm_only_fallback":
            manifest_findings.append(
                "POI harvester fell back to osm_only_fallback (Overture Maps Places unavailable — local retail/restaurants likely under-represented)"
            )

    # Sort biggest offenders first
    z_fighting_pairs.sort(key=lambda x: x["coplanar_overlapping_tris"], reverse=True)
    prop_intersections.sort(key=lambda x: x["overlapping_tri_pairs"], reverse=True)

    return {
        "slot_id": slot_id,
        "blender_version": bpy.app.version_string,
        "mesh_objects_scanned": len(cache),
        "total_scene_tris": total_tris,
        "summary": {
            "topology_issue_objects": len(topology_issues),
            "inverted_normal_objects": len(inverted_normal_objects),
            "floating_props": len(floating_props),
            "z_fighting_object_pairs": len(z_fighting_pairs),
            "prop_intersection_pairs": len(prop_intersections),
            "portal_piercing_violations": len(portal_piercings),
            "manifest_warnings": len(manifest_findings),
        },
        "manifest_warnings": manifest_findings,
        "portal_piercings": portal_piercings,
        "inverted_normal_objects": inverted_normal_objects,
        "floating_props": floating_props[:50],
        "z_fighting_top25": z_fighting_pairs[:25],
        "prop_intersections_top40": prop_intersections[:40],
        "topology_issues_top25": topology_issues[:25],
    }


# ---------------------------------------------------------------------------
# Main Runner
# ---------------------------------------------------------------------------

def audit_slot(args: argparse.Namespace, repo_root: Path, slot_id: str) -> None:
    blend_path = find_slot_blend(repo_root, slot_id)
    if blend_path is None:
        print(f"[SKIP] No .blend file found for slot '{slot_id}' under {repo_root / 'builds' / slot_id}")
        return

    print(f"\n=== Auditing {slot_id} ({blend_path.name}) ===")
    bpy.ops.wm.open_mainfile(filepath=str(blend_path))
    scene = bpy.context.scene
    engine_used = configure_render_engine(scene, args.samples)
    depsgraph = bpy.context.evaluated_depsgraph_get()

    out_dir = repo_root / "builds" / slot_id / "qa_renders" / "every_inch_audit"
    out_dir.mkdir(parents=True, exist_ok=True)

    audit_data = run_mesh_and_manifest_audit(repo_root, slot_id, depsgraph)
    audit_data["blend_file"] = str(blend_path.relative_to(repo_root))
    audit_data["render_engine"] = engine_used

    if not args.skip_renders:
        mesh_objs = [o for o in bpy.data.objects if o.type == "MESH" and not o.hide_render]
        slot_min, slot_max = compute_scene_bounds(mesh_objs)
        center = Vector(((slot_min.x + slot_max.x) * 0.5, (slot_min.y + slot_max.y) * 0.5, 0.0))
        # Clamp ortho audit span to ~460m so all 4 quadrants stay tightly zoomed (~245m per quadrant)
        all_xs, all_ys = [], []
        for o in mesh_objs:
            if "WATER" in o.name.upper() or "GUIDE" in o.name.upper():
                continue
            bmin, bmax = object_world_aabb(o)
            all_xs.extend([bmin.x, bmax.x])
            all_ys.extend([bmin.y, bmax.y])
        span_m = min(
            460.0,
            max(
                (max(all_xs) - min(all_xs)) if all_xs else 400.0,
                (max(all_ys) - min(all_ys)) if all_ys else 400.0,
                260.0,
            ),
        )

        cam_obj = ensure_audit_camera(scene)
        ortho_path = render_ortho_4quadrants(
            scene, cam_obj, slot_id, center, span_m, args.tile_size, out_dir
        )
        orbit_path = render_perimeter_360(
            scene, cam_obj, slot_id, slot_min, slot_max, args.orbit_width, args.orbit_height, out_dir
        )
        audit_data["outputs"] = {
            "ortho_4quadrants": str(ortho_path.relative_to(repo_root)),
            "perimeter_360_sheet": str(orbit_path.relative_to(repo_root)),
        }

    json_path = out_dir / "mesh_audit.json"
    json_path.write_text(json.dumps(audit_data, indent=2), encoding="utf-8")
    print(f"[OK] {slot_id} -> {json_path}")
    print("     Summary:", json.dumps(audit_data["summary"]))


def main() -> None:
    args = parse_args()
    repo_root = Path(args.repo_root).resolve()
    for slot_id in args.slots:
        audit_slot(args, repo_root, slot_id)


if __name__ == "__main__":
    main()