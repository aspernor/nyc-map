#!/usr/bin/env python3
"""Dual Exporter for Assembled Slot MLO `.blend` Files (FiveM Gen9 + Three.js Showcase).

Reads an assembled `builds/<slot>/<slot>_slot_base.blend` and produces:
  1) Three.js Walkthrough Showcase (`builds/<slot>/showcase/`):
       - Single `.glb` combining `BASE_WORLD_SURROUND` + `SLOT_MLO_EXPORT`
         (excluding `PORTALS` and `SLOT_GUIDES`) with embedded PBR textures from
         `base_world/pbr/`, plus `showcase_meta.json` and `showcase.html`
         compatible with `pipeline/scripts/export_mlo_showcase.py --serve`.
  2) FiveM Gen9 Layer 2 Master IR MLO Package (`builds/<slot>/master_ir_mlo/`):
       - Per-room Y-up `.glb` files exported from each `ROOM_*` collection under
         `SLOT_MLO_EXPORT` with NO embedded image textures (empty image slots on
         canonical material names) so `compile_fivem._compile_glb_to_ydr()`
         automatically binds `<mlo_id>_pbr.ytd` diffuse, normal, and specular proxies.
       - Programmatic `mlo_manifest.json` derived from room bounding boxes,
         `PORTALS` 4-vertex quads, `PROP_SOCKETS`, `world_position`, `heading_deg`,
         and `pbr_dir`.

Usage:
  blender --background builds/bx_rpt/bx_rpt_slot_base.blend ^
    --python pipeline/scripts/export_slot_mlo.py -- --slot bx_rpt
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
    import bpy  # type: ignore
    from mathutils import Vector  # type: ignore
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
        if obj.type == "MESH":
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
    """Clear all image texture links/nodes on canonical materials so FiveM room GLBs embed zero images."""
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
            out = next((n for n in nt.nodes if n.type == "OUTPUT_MATERIAL"), None)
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
    slot_id = str(args.slot or scene.get("nyc_slot_id") or Path(bpy.data.filepath).stem.replace("_slot_base", ""))
    archetype = str(scene.get("nyc_archetype") or "highrise_tower")
    cx = float(scene.get("nyc_centroid_x") or 0.0)
    cy = float(scene.get("nyc_centroid_y") or 0.0)
    pad_z = float(scene.get("nyc_pad_z") or 0.0)
    heading_deg = float(scene.get("nyc_heading_deg") or 0.0)
    streaming_radius_m = float(scene.get("nyc_streaming_radius_m") or 180.0)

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

    # -------------------------------------------------------------------------
    # 1. Three.js Showcase Export (with embedded PBR maps BEFORE stripping nodes)
    # -------------------------------------------------------------------------
    showcase_meshes = _iter_collection_meshes(col_surround) + _iter_collection_meshes(
        col_export, exclude_names={"PORTALS", "SLOT_GUIDES", "PROP_SOCKETS"}
    )
    bpy.ops.object.select_all(action="DESELECT")
    for obj in showcase_meshes:
        obj.hide_viewport = False
        obj.select_set(True)

    showcase_glb_name = f"{slot_id}_showcase.glb"
    showcase_glb_path = showcase_out / showcase_glb_name
    _export_selected_glb(showcase_glb_path, embed_images=True)

    # Copy optional sky HDRI for export_mlo_showcase.py --serve compatibility
    if args.tex_cache.is_dir():
        for cand in ("kloofendal_43d_clear_puresky_1k.hdr", "kloofendal_43d_clear_puresky_2k.hdr"):
            hp = args.tex_cache / cand
            if hp.is_file():
                shutil.copy2(hp, showcase_out / "studio_sky.hdr")
                break

    # Collect Layer 2 prop sockets for both manifest and showcase metadata
    col_sockets = bpy.data.collections.get("PROP_SOCKETS")
    prop_sockets: list[dict[str, Any]] = []
    if col_sockets is not None:
        for obj in sorted(col_sockets.objects, key=lambda o: o.name):
            if obj.type != "EMPTY":
                continue
            sock_name = str(obj.get("socket") or "").strip()
            if not sock_name:
                continue
            loc = obj.matrix_world.translation
            hdg = float(obj.get("heading_deg") if "heading_deg" in obj else math.degrees(obj.rotation_euler.z))
            prop_sockets.append({
                "socket": sock_name,
                "room": str(obj.get("room") or "limbo"),
                "x": round(float(loc.x), 4),
                "y": round(float(loc.y), 4),
                "z": round(float(loc.z), 4),
                "heading_deg": round(hdg, 2),
            })

    showcase_meta = {
        "slot_id": slot_id,
        "label": f"{slot_id.upper()} Compressed Slot MLO",
        "glb_file": showcase_glb_name,
        "sockets_file": f"{slot_id}_sockets.json",
        "socket_count": len(prop_sockets),
        "exported_meshes": len(showcase_meshes),
        "origin_global_xy": [round(cx, 3), round(cy, 3)],
        "min_abs_elev_m": round(pad_z, 3),
        "heading_deg": round(heading_deg, 4),
    }
    (showcase_out / f"{slot_id}_sockets.json").write_text(
        json.dumps({"slot_id": slot_id, "count": len(prop_sockets), "sockets": prop_sockets}, indent=2) + "\n",
        encoding="utf-8",
    )
    (showcase_out / "showcase_meta.json").write_text(json.dumps(showcase_meta, indent=2) + "\n", encoding="utf-8")
    (showcase_out / "showcase.html").write_text(_load_showcase_html_template(), encoding="utf-8")
    print(f"  [SHOWCASE] {showcase_glb_path} ({showcase_glb_path.stat().st_size / (1024 * 1024):.2f} MB, {len(showcase_meshes)} meshes)")

    # -------------------------------------------------------------------------
    # 2. FiveM Gen9 Target (`master_ir_mlo/`): strip image textures, export rooms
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

    # Strip image nodes from all room meshes so exported GLBs contain ZERO embedded images
    all_room_meshes: list[Any] = []
    for _, _, rcol in room_cols:
        all_room_meshes.extend(_iter_collection_meshes(rcol))
    _strip_material_image_nodes(all_room_meshes)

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

        # Slight padding so portal quad edges on shared walls sit cleanly inside both room bounds
        pad = 0.5 if r_idx == 0 else 0.15
        padded_min = [round(bb_min[0] - pad, 3), round(bb_min[1] - pad, 3), round(bb_min[2] - pad, 3)]
        padded_max = [round(bb_max[0] + pad, 3), round(bb_max[1] + pad, 3), round(bb_max[2] + pad, 3)]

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
            room_entry["timecycle"] = "int_GasStation"
        rooms_manifest.append(room_entry)
        print(f"  [ROOM {r_idx:02d}] {r_name} -> {glb_path.name} ({glb_path.stat().st_size / 1024:.1f} KB)")

    env_min = [round(all_min[0] - 0.5, 3), round(all_min[1] - 0.5, 3), round(all_min[2] - 0.5, 3)]
    env_max = [round(all_max[0] + 0.5, 3), round(all_max[1] + 0.5, 3), round(all_max[2] + 0.5, 3)]
    # Ensure room 0 (limbo) spans the complete envelope
    for r in rooms_manifest:
        if r["index"] == 0:
            r["bb_min"] = env_min
            r["bb_max"] = env_max

    # Extract exact 4-vertex planar quads from PORTALS collection
    col_portals = bpy.data.collections.get("PORTALS")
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
        "schema_version": 2,
        "layer": "master_ir_mlo",
        "engine_agnostic": True,
        "slot_id": slot_id,
        "archetype": archetype,
        "mlo_id": mlo_id,
        "category": archetype,
        "lore_name": f"{slot_id.replace('_', ' ').title()} {lore_suffix}",
        "pbr_dir": pbr_rel,
        "room_count": len(rooms_manifest),
        "portal_count": len(portals_manifest),
        "world_position": [round(cx, 4), round(cy, 4), round(pad_z, 4)],
        "heading_deg": round(heading_deg, 4),
        "pad_z": round(pad_z, 4),
        "streaming_radius_m": round(streaming_radius_m, 2),
        "envelope": {"bb_min": env_min, "bb_max": env_max},
        "rooms": rooms_manifest,
        "portals": portals_manifest,
        "prop_sockets": prop_sockets,
    }
    manifest_path = mlo_out / "mlo_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"  [MANIFEST] {manifest_path} ({len(rooms_manifest)} rooms, {len(portals_manifest)} portals, {len(prop_sockets)} sockets)")
    return manifest


def main() -> int:
    if not IN_BLENDER:
        raise SystemExit(
            "Run inside Blender 5.3: blender --background builds/<slot>/<slot>_slot_base.blend "
            "--python pipeline/scripts/export_slot_mlo.py -- --slot <slot>"
        )
    args = parse_args()
    run_dual_export(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
