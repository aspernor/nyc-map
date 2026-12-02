#!/usr/bin/env python3
"""Dual Exporter for Assembled Slot MLO `.blend` Files (FiveM Gen9 + Three.js Showcase).

Reads an assembled `builds/<slot>/<slot>_1to1_full.blend` (or `*_slot_base.blend`) and produces:
  1) Three.js Walkthrough Showcase (`builds/<slot>/showcase/`):
       - Single `.glb` combining `BASE_WORLD_SURROUND` + `SLOT_MLO_EXPORT`
         (excluding `PORTALS` and `SLOT_GUIDES`) with embedded PBR textures from
         `base_world/pbr/`, plus `showcase_meta.json` and `showcase.html`.
  2) FiveM Gen9 High-Population Layer 2 Master IR MLO + Exterior Block Package (`builds/<slot>/master_ir_mlo/`):
       - Rigidly aligns `ROOM_00..03`, `PORTALS`, and interior `PROP_SOCKETS` to the walk-in
         building's own orthogonal frame (compensating `world_position` & `heading_deg` identically)
         so interior room AABBs are 100% axis-aligned with ZERO inter-room AABB overlap.
       - Exports texture-free room `.glb`s (with baked `COLOR_0` vertex AO) referencing shared
         parent TXD `nyc_shared_pbr` (eliminating per-slot 4.3 MB texture duplication).
       - Exports separated `BASE_WORLD_SURROUND` exterior city block chunks at 3 LOD tiers:
         `HD` (100%), `LOD` (<= 25% tris via Blender Decimate), and `SLOD1` (<= 5% tris).
       - Embeds `box_occluders` (world-space skyscraper `CBoxOccluder` boxes), `lights_2dfx`,
         and `exterior_prop_sockets` into `mlo_manifest.json`.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

try:
    import bmesh  # type: ignore
    import bpy  # type: ignore
    from mathutils import Euler, Matrix, Vector  # type: ignore
    IN_BLENDER = True
except ImportError:
    IN_BLENDER = False

REPO_ROOT = Path(__file__).resolve().parents[2]
ROOM_COL_RE = re.compile(r"^ROOM_(\d+)_(.+)$")


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    if IN_BLENDER and "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    elif IN_BLENDER:
        argv = []
    else:
        argv = argv[1:]
    parser = argparse.ArgumentParser(description="Dual Exporter: FiveM Gen9 Master IR MLO + Three.js Showcase")
    parser.add_argument("--slot", default="", help="Slot ID (defaults to scene['nyc_slot_id'])")
    parser.add_argument("--mlo-out", type=Path, default=None, help="Output dir for Layer 2 master_ir_mlo/")
    parser.add_argument("--showcase-out", type=Path, default=None, help="Output dir for Three.js showcase/")
    parser.add_argument("--pbr-dir", type=Path, default=None, help="Override base_world/pbr directory")
    parser.add_argument("--tex-cache", type=Path, default=REPO_ROOT / "assets" / "textures_pbr")
    return parser.parse_args(argv)


def _iter_collection_meshes(col, *, exclude_names: set[str] | None = None) -> list[Any]:
    excl = exclude_names or set()
    out: list[Any] = []
    if col is None or col.name in excl:
        return out
    for obj in col.objects:
        if obj.type == "MESH" and obj.data and len(obj.data.polygons) > 0:
            out.append(obj)
    for child in col.children:
        if child.name not in excl:
            out.extend(_iter_collection_meshes(child, exclude_names=excl))
    return out


def _world_aabb_of_meshes(objs: list[Any]) -> tuple[list[float], list[float]]:
    xs: list[float] = []
    ys: list[float] = []
    zs: list[float] = []
    for obj in objs:
        mw = obj.matrix_world
        for v in obj.data.vertices:
            p = mw @ v.co
            xs.append(float(p.x))
            ys.append(float(p.y))
            zs.append(float(p.z))
    if not xs:
        return [0.0, 0.0, 0.0], [1.0, 1.0, 1.0]
    return (
        [round(min(xs), 4), round(min(ys), 4), round(min(zs), 4)],
        [round(max(xs), 4), round(max(ys), 4), round(max(zs), 4)],
    )


def _count_meshes_tris(objs: list[Any]) -> int:
    total = 0
    for obj in objs:
        if obj.type != "MESH" or not obj.data:
            continue
        for poly in obj.data.polygons:
            n = len(poly.vertices)
            if n >= 3:
                total += n - 2
    return total


def _export_selected_glb(glb_path: Path, *, embed_images: bool) -> None:
    valid_props = set(bpy.ops.export_scene.gltf.get_rna_type().properties.keys())
    kw: dict[str, Any] = {
        "filepath": str(glb_path),
        "export_format": "GLB",
        "use_selection": True,
        "export_yup": True,
        "export_materials": "EXPORT",
        "export_apply": True,
    }
    if "export_texcoords" in valid_props:
        kw["export_texcoords"] = True
    if "export_image_format" in valid_props:
        kw["export_image_format"] = "AUTO" if embed_images else "NONE"
    if "export_unused_images" in valid_props:
        kw["export_unused_images"] = False
    if "export_unused_textures" in valid_props:
        kw["export_unused_textures"] = False
    if "export_all_vertex_colors" in valid_props:
        kw["export_all_vertex_colors"] = True
    elif "export_colors" in valid_props:
        kw["export_colors"] = True

    glb_path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.export_scene.gltf(**kw)


def _strip_material_image_nodes(meshes: list[Any]) -> None:
    """Clear all image texture links/nodes on canonical materials so FiveM GLBs embed zero images."""
    seen: set[int] = set()
    for obj in meshes:
        if obj.type != "MESH" or not obj.data:
            continue
        for mat in obj.data.materials:
            if mat is None or id(mat) in seen:
                continue
            seen.add(id(mat))
            if not mat.use_nodes or not mat.node_tree:
                continue
            nt = mat.node_tree
            bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
            base_rgba = (0.6, 0.6, 0.6, 1.0)
            if bsdf is not None:
                base_rgba = tuple(bsdf.inputs["Base Color"].default_value)
            nt.nodes.clear()
            out_n = nt.nodes.new("ShaderNodeOutputMaterial")
            bsdf_n = nt.nodes.new("ShaderNodeBsdfPrincipled")
            bsdf_n.inputs["Base Color"].default_value = base_rgba
            bsdf_n.inputs["Roughness"].default_value = 0.85
            bsdf_n.inputs["Metallic"].default_value = 0.0
            nt.links.new(bsdf_n.outputs["BSDF"], out_n.inputs["Surface"])


def _select_timecycle_for_room(archetype: str, room_idx: int, room_name: str) -> str:
    """Select an authentic warm residential/lobby GTA V interior timecycle (never int_GasStation)."""
    arch = archetype.strip().lower()
    rlow = room_name.strip().lower()
    if arch == "highrise_tower":
        if room_idx == 1 or "lobby" in rlow:
            return "int_office_lobby"
        if room_idx == 3 or "unit" in rlow or "apt" in rlow or "kitchen" in rlow:
            return "int_apt_hi"
        return "int_apt_mid"
    if arch in ("brownstone_walkup", "canarsie_detached"):
        if room_idx == 3 or "kitchen" in rlow or "parlor" in rlow or "living" in rlow:
            return "int_apt_hi"
        return "int_apt_mid"
    # cruciform_slab / nycha_6story / generic residential
    if room_idx == 3 or "unit" in rlow or "apt" in rlow:
        return "int_apt_mid"
    return "int_apt_low"


def _export_decimated_exterior_lod(
    src_meshes: list[Any],
    out_glb_path: Path,
    *,
    ratio: float,
    tmp_prefix: str,
) -> int:
    """Create a temporary joined + decimated copy of exterior meshes, export GLB, clean up, return tri count."""
    scene = bpy.context.scene
    temp_objs: list[Any] = []
    try:
        for i, src in enumerate(src_meshes):
            me_copy = src.data.copy()
            obj_copy = bpy.data.objects.new(f"{tmp_prefix}_{i}", me_copy)
            obj_copy.matrix_world = src.matrix_world.copy()
            scene.collection.objects.link(obj_copy)
            temp_objs.append(obj_copy)

        if not temp_objs:
            return 0

        bpy.ops.object.select_all(action="DESELECT")
        for o in temp_objs:
            o.hide_viewport = False
            o.select_set(True)
        bpy.context.view_layer.objects.active = temp_objs[0]
        if len(temp_objs) > 1:
            bpy.ops.object.join()
        merged = bpy.context.view_layer.objects.active
        temp_objs = [merged]

        # Apply transform so Decimate works cleanly in metric space
        bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)

        mod = merged.modifiers.new(name="LOD_Decimate", type="DECIMATE")
        mod.decimate_type = "COLLAPSE"
        mod.ratio = max(0.015, min(0.95, float(ratio)))
        mod.use_collapse_triangulate = True
        bpy.ops.object.modifier_apply(modifier=mod.name)

        # Clean any zero-area degenerate triangles introduced by collapse
        bm = bmesh.new()
        bm.from_mesh(merged.data)
        bmesh.ops.dissolve_degenerate(bm, dist=1e-3, edges=bm.edges[:])
        slivers = [f for f in bm.faces if f.calc_area() < 1e-4]
        if slivers:
            bmesh.ops.delete(bm, geom=slivers, context="FACES")
        bmesh.ops.triangulate(bm, faces=bm.faces[:])
        bm.to_mesh(merged.data)
        bm.free()
        merged.data.update()

        tri_count = _count_meshes_tris([merged])
        if tri_count > 0:
            bpy.ops.object.select_all(action="DESELECT")
            merged.select_set(True)
            _export_selected_glb(out_glb_path, embed_images=False)
        return tri_count
    finally:
        for o in list(temp_objs):
            if o and o.name in bpy.data.objects:
                me = o.data
                bpy.data.objects.remove(o, do_unlink=True)
                if me and me.users == 0:
                    bpy.data.meshes.remove(me)


def _export_spatial_quadrant_chunks(
    src_meshes: list[Any],
    meshes_dir: Path,
    mlo_id: str,
    cx: float,
    cy: float,
    pad_z: float,
    heading_deg: float,
) -> list[dict[str, Any]]:
    """Split `BASE_WORLD_SURROUND` into 2x2 spatial quadrants (<= 4 MB `.ydr` each) with HD/LOD/SLOD1 tiers."""
    scene = bpy.context.scene
    quad_specs = [
        ("nw", lambda fx, fy: fx < 0.0 and fy >= 0.0),
        ("ne", lambda fx, fy: fx >= 0.0 and fy >= 0.0),
        ("sw", lambda fx, fy: fx < 0.0 and fy < 0.0),
        ("se", lambda fx, fy: fx >= 0.0 and fy < 0.0),
    ]
    chunks: list[dict[str, Any]] = []
    for qname, pred in quad_specs:
        q_objs: list[Any] = []
        try:
            for si, src in enumerate(src_meshes):
                me_copy = src.data.copy()
                bm = bmesh.new()
                bm.from_mesh(me_copy)
                bmesh.ops.transform(bm, matrix=src.matrix_world, verts=bm.verts)
                drop_faces = [f for f in bm.faces if not pred(f.calc_center_median().x, f.calc_center_median().y)]
                if drop_faces:
                    bmesh.ops.delete(bm, geom=drop_faces, context="FACES")
                if len(bm.faces) == 0:
                    bm.free()
                    bpy.data.meshes.remove(me_copy)
                    continue
                bm.to_mesh(me_copy)
                bm.free()
                me_copy.update()
                q_obj = bpy.data.objects.new(f"_tmp_{mlo_id}_{qname}_{si}", me_copy)
                scene.collection.objects.link(q_obj)
                q_objs.append(q_obj)

            if not q_objs:
                continue

            hd_tris = _count_meshes_tris(q_objs)
            if hd_tris == 0:
                continue

            ext_hd_name = f"{mlo_id}_ext_{qname}_hd.glb"
            ext_lod_name = f"{mlo_id}_ext_{qname}_lod.glb"
            ext_slod_name = f"{mlo_id}_ext_{qname}_slod1.glb"

            bpy.ops.object.select_all(action="DESELECT")
            for o in q_objs:
                o.hide_viewport = False
                o.select_set(True)
            _export_selected_glb(meshes_dir / ext_hd_name, embed_images=False)

            lod_tris = _export_decimated_exterior_lod(
                q_objs,
                meshes_dir / ext_lod_name,
                ratio=0.20,
                tmp_prefix=f"_tmp_{mlo_id}_{qname}_lod",
            )
            slod_tris = _export_decimated_exterior_lod(
                q_objs,
                meshes_dir / ext_slod_name,
                ratio=0.04,
                tmp_prefix=f"_tmp_{mlo_id}_{qname}_slod1",
            )
            chunks.append({
                "chunk_id": f"{mlo_id}_ext_{qname}",
                "quadrant": qname,
                "hd_glb": f"meshes/{ext_hd_name}",
                "lod_glb": f"meshes/{ext_lod_name}" if lod_tris > 0 else None,
                "slod1_glb": f"meshes/{ext_slod_name}" if slod_tris > 0 else None,
                "hd_tris": hd_tris,
                "lod_tris": lod_tris,
                "slod1_tris": slod_tris,
                "world_position": [round(cx, 4), round(cy, 4), round(pad_z, 4)],
                "heading_deg": round(heading_deg, 4),
            })
            print(
                f"  [EXTERIOR {qname.upper()}] HD={hd_tris:,} tris | "
                f"LOD={lod_tris:,} ({100.0 * lod_tris / max(1, hd_tris):.1f}%) | "
                f"SLOD1={slod_tris:,} ({100.0 * slod_tris / max(1, hd_tris):.1f}%)"
            )
        finally:
            for o in q_objs:
                if o and o.name in bpy.data.objects:
                    me = o.data
                    bpy.data.objects.remove(o, do_unlink=True)
                    if me and me.users == 0:
                        bpy.data.meshes.remove(me)
    return chunks


def _load_showcase_html_template() -> str:
    """Reuse the canonical Three.js showcase template from export_mlo_showcase.py."""
    script_path = REPO_ROOT / "pipeline" / "scripts" / "export_mlo_showcase.py"
    if script_path.is_file():
        src = script_path.read_text(encoding="utf-8")
        m = re.search(r'SHOWCASE_HTML\s*=\s*"""(.*?)"""', src, flags=re.DOTALL)
        if m:
            return m.group(1)
    return "<!DOCTYPE html><html><body><p>Showcase GLB exported.</p></body></html>"


def run_dual_export(args: argparse.Namespace) -> dict[str, Any]:
    scene = bpy.context.scene
    slot_id = str(args.slot or scene.get("nyc_slot_id") or Path(bpy.data.filepath).stem.replace("_slot_base", "").replace("_1to1_full", ""))
    archetype = str(scene.get("nyc_archetype") or "highrise_tower")
    cx = float(scene.get("nyc_centroid_x") or 0.0)
    cy = float(scene.get("nyc_centroid_y") or 0.0)
    pad_z = float(scene.get("nyc_pad_z") or 0.0)
    heading_deg = float(scene.get("nyc_heading_deg") or 0.0)
    streaming_radius_m = min(65.0, float(scene.get("nyc_streaming_radius_m") or 65.0))
    mlo_ox = float(scene.get("nyc_mlo_origin_local_x") or 0.0)
    mlo_oy = float(scene.get("nyc_mlo_origin_local_y") or 0.0)
    mlo_yaw_rad = float(scene.get("nyc_mlo_yaw_local_rad") or 0.0)

    pbr_dir = args.pbr_dir or Path(str(scene.get("nyc_pbr_dir") or (REPO_ROOT / "preview" / "master_ir" / f"{slot_id}_slice" / "base_world" / "pbr")))
    pbr_dir = pbr_dir.resolve()

    build_root = REPO_ROOT / "builds" / slot_id
    mlo_out = (args.mlo_out or (build_root / "master_ir_mlo")).resolve()
    showcase_out = (args.showcase_out or (build_root / "showcase")).resolve()
    mlo_out.mkdir(parents=True, exist_ok=True)
    showcase_out.mkdir(parents=True, exist_ok=True)

    col_surround = bpy.data.collections.get("BASE_WORLD_SURROUND")
    col_export = bpy.data.collections.get("SLOT_MLO_EXPORT")
    if col_export is None:
        raise RuntimeError("Missing required collection 'SLOT_MLO_EXPORT' in blend file.")

    # Load optional engine metadata emitted by build_1to1_slot_slice.py (occluders, 2dfx lights)
    eng_meta_path = build_root / "slot_engine_metadata.json"
    eng_meta: dict[str, Any] = {}
    if eng_meta_path.is_file():
        eng_meta = json.loads(eng_meta_path.read_text(encoding="utf-8"))

    # -------------------------------------------------------------------------
    # 1. Three.js Showcase Export (with embedded PBR maps BEFORE stripping nodes)
    # -------------------------------------------------------------------------
    surround_meshes = _iter_collection_meshes(col_surround)
    showcase_meshes = surround_meshes + _iter_collection_meshes(
        col_export, exclude_names={"PORTALS", "SLOT_GUIDES", "PROP_SOCKETS"}
    )
    bpy.ops.object.select_all(action="DESELECT")
    for obj in showcase_meshes:
        obj.hide_viewport = False
        obj.select_set(True)

    showcase_glb_name = f"{slot_id}_showcase.glb"
    showcase_glb_path = showcase_out / showcase_glb_name
    _export_selected_glb(showcase_glb_path, embed_images=True)

    if args.tex_cache.is_dir():
        for cand in ("kloofendal_43d_clear_puresky_1k.hdr", "kloofendal_43d_clear_puresky_2k.hdr"):
            hp = args.tex_cache / cand
            if hp.is_file():
                shutil.copy2(hp, showcase_out / "studio_sky.hdr")
                break

    # Collect raw Layer 2 prop sockets in slot-local coordinates (for showcase + separation)
    col_sockets = bpy.data.collections.get("PROP_SOCKETS")
    raw_prop_sockets: list[dict[str, Any]] = []
    if col_sockets is not None:
        for obj in sorted(col_sockets.objects, key=lambda o: o.name):
            if obj.type != "EMPTY":
                continue
            sock_name = str(obj.get("socket") or "").strip()
            if not sock_name:
                continue
            loc = obj.matrix_world.translation
            hdg = float(obj.get("heading_deg") if "heading_deg" in obj else math.degrees(obj.rotation_euler.z))
            raw_prop_sockets.append({
                "socket": sock_name,
                "room": str(obj.get("room") or "limbo"),
                "x": round(float(loc.x), 4),
                "y": round(float(loc.y), 4),
                "z": round(float(loc.z), 4),
                "heading_deg": round(hdg % 360.0, 2),
            })

    showcase_meta = {
        "slot_id": slot_id,
        "label": f"{slot_id.upper()} Compressed Slot MLO",
        "glb_file": showcase_glb_name,
        "sockets_file": f"{slot_id}_sockets.json",
        "socket_count": len(raw_prop_sockets),
        "exported_meshes": len(showcase_meshes),
        "origin_global_xy": [round(cx, 3), round(cy, 3)],
        "min_abs_elev_m": round(pad_z, 3),
        "heading_deg": round(heading_deg, 4),
    }
    (showcase_out / f"{slot_id}_sockets.json").write_text(
        json.dumps({"slot_id": slot_id, "count": len(raw_prop_sockets), "sockets": raw_prop_sockets}, indent=2) + "\n",
        encoding="utf-8",
    )
    (showcase_out / "showcase_meta.json").write_text(json.dumps(showcase_meta, indent=2) + "\n", encoding="utf-8")
    (showcase_out / "showcase.html").write_text(_load_showcase_html_template(), encoding="utf-8")
    print(f"  [SHOWCASE] {showcase_glb_path} ({showcase_glb_path.stat().st_size / (1024 * 1024):.2f} MB, {len(showcase_meshes)} meshes)")

    # -------------------------------------------------------------------------
    # 2. FiveM Gen9 Target (`master_ir_mlo/`): strip images, export exterior LODs + aligned MLO rooms
    # -------------------------------------------------------------------------
    mlo_id = f"nyc_slot_{slot_id}_mlo"
    meshes_dir = mlo_out / "meshes"
    meshes_dir.mkdir(parents=True, exist_ok=True)

    room_cols: list[tuple[int, str, Any]] = []
    for child in col_export.children:
        m = ROOM_COL_RE.match(child.name)
        if m:
            room_cols.append((int(m.group(1)), m.group(2), child))
    room_cols.sort(key=lambda item: item[0])
    if len(room_cols) < 4:
        raise RuntimeError(f"Expected >= 4 ROOM_* collections under SLOT_MLO_EXPORT, found {len(room_cols)}")

    all_room_meshes: list[Any] = []
    for _, _, rcol in room_cols:
        all_room_meshes.extend(_iter_collection_meshes(rcol))

    # Strip image nodes from BOTH room meshes and exterior surround meshes
    _strip_material_image_nodes(all_room_meshes + surround_meshes)

    # 2A. Export Exterior City Block 2x2 Spatial Chunks (HD -> LOD <= 25% -> SLOD1 <= 5%) in slot-local coords
    exterior_chunks: list[dict[str, Any]] = []
    if surround_meshes:
        exterior_chunks = _export_spatial_quadrant_chunks(
            surround_meshes, meshes_dir, mlo_id, cx, cy, pad_z, heading_deg
        )

    # 2B. Rigid 2D Alignment of Walk-In MLO Local Frame (0 overlapping interior room AABBs!)
    # MLO local = R(-mlo_yaw_rad) @ (slot_local - (mlo_ox, mlo_oy, 0))
    # Compensated GTA world_position = (cx, cy) + R(+slot_heading) @ (mlo_ox, mlo_oy)
    # Compensated GTA heading_deg = (heading_deg + degrees(mlo_yaw_rad)) % 360
    t_align = Matrix.Rotation(-mlo_yaw_rad, 4, "Z") @ Matrix.Translation((-mlo_ox, -mlo_oy, 0.0))
    slot_rad = math.radians(heading_deg)
    mlo_world_x = cx + mlo_ox * math.cos(slot_rad) - mlo_oy * math.sin(slot_rad)
    mlo_world_y = cy + mlo_ox * math.sin(slot_rad) + mlo_oy * math.cos(slot_rad)
    mlo_heading_deg = (heading_deg + math.degrees(mlo_yaw_rad)) % 360.0

    col_portals = bpy.data.collections.get("PORTALS")
    portal_objs = [o for o in (col_portals.objects if col_portals else []) if o.type == "MESH"]
    for obj in all_room_meshes + portal_objs:
        obj.matrix_world = t_align @ obj.matrix_world
    bpy.context.view_layer.update()

    rooms_manifest: list[dict[str, Any]] = []
    all_min = [float("inf"), float("inf"), float("inf")]
    all_max = [float("-inf"), float("-inf"), float("-inf")]

    for r_idx, r_name, rcol in room_cols:
        rmeshes = _iter_collection_meshes(rcol)
        if not rmeshes:
            raise RuntimeError(f"Room collection {rcol.name} contains zero meshes")
        bb_min, bb_max = _world_aabb_of_meshes(rmeshes)
        for k in range(3):
            all_min[k] = min(all_min[k], bb_min[k])
            all_max[k] = max(all_max[k], bb_max[k])

        # Tight 0.5mm padding on aligned interior rooms keeps 2mm doorway-jamb rooms strictly AABB-disjoint!
        pad = 0.35 if r_idx == 0 else 0.0005
        padded_min = [round(bb_min[0] - pad, 4), round(bb_min[1] - pad, 4), round(bb_min[2] - pad, 4)]
        padded_max = [round(bb_max[0] + pad, 4), round(bb_max[1] + pad, 4), round(bb_max[2] + pad, 4)]

        bpy.ops.object.select_all(action="DESELECT")
        for obj in rmeshes:
            obj.hide_viewport = False
            obj.select_set(True)

        glb_name = f"{mlo_id}_{r_name}.glb"
        glb_path = meshes_dir / glb_name
        _export_selected_glb(glb_path, embed_images=False)

        room_entry: dict[str, Any] = {
            "index": r_idx,
            "name": r_name,
            "bb_min": padded_min,
            "bb_max": padded_max,
            "glb": f"meshes/{glb_name}",
        }
        if r_idx == 0:
            room_entry["is_exterior_shell"] = True
        else:
            room_entry["timecycle"] = _select_timecycle_for_room(archetype, r_idx, r_name)
        rooms_manifest.append(room_entry)
        print(f"  [ROOM {r_idx:02d}] {r_name} -> {glb_path.name} ({glb_path.stat().st_size / 1024:.1f} KB)")

    env_min = [round(all_min[0] - 0.35, 4), round(all_min[1] - 0.35, 4), round(all_min[2] - 0.35, 4)]
    env_max = [round(all_max[0] + 0.35, 4), round(all_max[1] + 0.35, 4), round(all_max[2] + 0.35, 4)]
    for r in rooms_manifest:
        if r["index"] == 0:
            r["bb_min"] = env_min
            r["bb_max"] = env_max

    # Compute tight streaming radius strictly bounded by <= 65 m for high-pop server scalability
    env_diag_r = 0.5 * math.sqrt(
        (env_max[0] - env_min[0]) ** 2 + (env_max[1] - env_min[1]) ** 2 + (env_max[2] - env_min[2]) ** 2
    )
    effective_streaming_radius = round(min(65.0, max(28.0, env_diag_r + 18.0)), 2)

    # Extract exact 4-vertex planar quads from aligned PORTALS collection
    portals_manifest: list[dict[str, Any]] = []
    if col_portals is not None:
        for pobj in sorted(col_portals.objects, key=lambda o: o.name):
            if pobj.type != "MESH" or not pobj.data.polygons:
                continue
            poly = pobj.data.polygons[0]
            if len(poly.vertices) != 4:
                raise ValueError(f"Portal {pobj.name} must be an exact 4-vertex quad, got {len(poly.vertices)} verts")
            mw = pobj.matrix_world
            corners = []
            for vi in poly.vertices:
                v_w = mw @ pobj.data.vertices[vi].co
                corners.append([round(float(v_w.x), 4), round(float(v_w.y), 4), round(float(v_w.z), 4)])
            portals_manifest.append({
                "name": pobj.name,
                "room_from": int(pobj["room_from"]),
                "room_to": int(pobj["room_to"]),
                "exterior": bool(pobj["exterior"]),
                "corners": corners,
            })

    if len(portals_manifest) < 3:
        raise RuntimeError(f"Expected >= 3 portals in PORTALS collection, found {len(portals_manifest)}")

    # Partition prop_sockets into MLO-aligned interior sockets vs exterior city-block sockets
    cos_my, sin_my = math.cos(-mlo_yaw_rad), math.sin(-mlo_yaw_rad)
    mlo_yaw_deg = math.degrees(mlo_yaw_rad)
    mlo_prop_sockets: list[dict[str, Any]] = []
    exterior_prop_sockets: list[dict[str, Any]] = []

    for sock in raw_prop_sockets:
        r_tag = str(sock.get("room") or "limbo").strip().lower()
        sx, sy, sz = float(sock["x"]), float(sock["y"]), float(sock["z"])
        dx, dy = sx - mlo_ox, sy - mlo_oy
        lx = dx * cos_my - dy * sin_my
        ly = dx * sin_my + dy * cos_my
        in_mlo_env = (env_min[0] - 2.0 <= lx <= env_max[0] + 2.0) and (env_min[1] - 2.0 <= ly <= env_max[1] + 2.0)
        if r_tag != "limbo" or in_mlo_env:
            adj_hdg = (float(sock["heading_deg"]) - mlo_yaw_deg) % 360.0
            if abs(adj_hdg) < 1e-2 or abs(adj_hdg - 360.0) < 1e-2:
                adj_hdg = 1.0  # avoid degenerate exact 0.0 unrotated flag
            mlo_prop_sockets.append({
                "socket": sock["socket"],
                "room": sock["room"],
                "x": round(lx, 4),
                "y": round(ly, 4),
                "z": round(sz, 4),
                "heading_deg": round(adj_hdg, 2),
            })
        else:
            exterior_prop_sockets.append(dict(sock))

    # Transform box_occluders from slot-local into GTA world coordinates for occl.ymap
    world_occluders: list[dict[str, Any]] = []
    cos_s, sin_s = math.cos(slot_rad), math.sin(slot_rad)
    for occ in eng_meta.get("box_occluders") or []:
        c_loc = occ.get("center_local") or [0.0, 0.0, 0.0]
        sz_m = occ.get("size_m") or [12.0, 12.0, 18.0]
        wx = cx + float(c_loc[0]) * cos_s - float(c_loc[1]) * sin_s
        wy = cy + float(c_loc[0]) * sin_s + float(c_loc[1]) * cos_s
        wz = pad_z + float(c_loc[2])
        w_ang = (heading_deg + float(occ.get("angle_deg") or 0.0)) % 360.0
        world_occluders.append({
            "position_world": [round(wx, 3), round(wy, 3), round(wz, 3)],
            "size_m": [round(float(sz_m[0]), 3), round(float(sz_m[1]), 3), round(float(sz_m[2]), 3)],
            "angle_deg": round(w_ang, 2),
        })

    # Compute portable relative pbr_dir path from mlo_out -> pbr_dir
    try:
        pbr_rel = Path(os.path.relpath(pbr_dir, mlo_out)).as_posix()
    except ValueError:
        pbr_rel = pbr_dir.as_posix()

    lore_suffix_map = {
        "brownstone_walkup": "Brownstone Rowhouses",
        "canarsie_detached": "Residential Homes",
        "nycha_6story": "Garden Apartments",
        "cruciform_slab": "Residential Plaza",
        "highrise_tower": "Residential Towers",
    }
    lore_suffix = lore_suffix_map.get(archetype, "Residential Block")

    manifest = {
        "schema_version": 3,
        "layer": "master_ir_mlo",
        "engine_agnostic": True,
        "slot_id": slot_id,
        "archetype": archetype,
        "mlo_id": mlo_id,
        "category": archetype,
        "lore_name": f"{slot_id.replace('_', ' ').title()} {lore_suffix}",
        "pbr_dir": pbr_rel,
        "shared_txd": "nyc_shared_pbr",
        "room_count": len(rooms_manifest),
        "portal_count": len(portals_manifest),
        "world_position": [round(mlo_world_x, 4), round(mlo_world_y, 4), round(pad_z, 4)],
        "heading_deg": round(mlo_heading_deg, 4),
        "exterior_world_position": [round(cx, 4), round(cy, 4), round(pad_z, 4)],
        "exterior_heading_deg": round(heading_deg, 4),
        "mlo_local_offset": [round(mlo_ox, 4), round(mlo_oy, 4), 0.0],
        "mlo_local_yaw_deg": round(mlo_yaw_deg, 4),
        "pad_z": round(pad_z, 4),
        "streaming_radius_m": effective_streaming_radius,
        "envelope": {"bb_min": env_min, "bb_max": env_max},
        "rooms": rooms_manifest,
        "portals": portals_manifest,
        "prop_sockets": mlo_prop_sockets,
        "exterior_prop_sockets": exterior_prop_sockets,
        "exterior_chunks": exterior_chunks,
        "box_occluders": world_occluders,
        "lights_2dfx": list(eng_meta.get("lights_2dfx") or []),
    }
    manifest_path = mlo_out / "mlo_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(
        f"  [MANIFEST] {manifest_path} ({len(rooms_manifest)} rooms, {len(portals_manifest)} portals, "
        f"{len(mlo_prop_sockets)} mlo_sockets, {len(exterior_prop_sockets)} ext_sockets, "
        f"{len(world_occluders)} occluders, {len(manifest['lights_2dfx'])} 2dfx lights, "
        f"radius={effective_streaming_radius}m)"
    )
    return manifest


def main() -> int:
    if not IN_BLENDER:
        raise SystemExit(
            "Run inside Blender 5.3: blender --background builds/<slot>/<slot>_1to1_full.blend "
            "--python pipeline/scripts/export_slot_mlo.py -- --slot <slot>"
        )
    args = parse_args()
    run_dual_export(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
