#!/usr/bin/env python3
"""
Headless Blender 5.3 Deterministic 1:1 NYC MLO Assembler v2 (Zero AI Quota)
---------------------------------------------------------------------------
Reads a verified `mlo_1to1_blueprint.json` + `cameras.json` + NYS ITS leaf-off
aerial + your cached Poly Haven CC0 PBR scans (`assets/textures_pbr/`) and builds
a richly detailed, Pass-1-ready `<slot>_base.blend` inside Headless Blender 5.3.

v2 Upgrades (Caught from Sugar Hill Pass 0 QA Renders):
  1. Extended Outer Horizon Apron + Deep 8m Building Foundation Skirts:
     Eliminates floating border buildings and blue sky voids past the 500m tile edge.
  2. Crisp Sidewalk Concrete Base + Properly UV-Mapped Scanned Asphalt Roads:
     Replaces blurry winter-glare aerial ground at street level with real tiled
     sidewalk concrete, UV-mapped `asphalt_07` roadways, granite curb strips,
     and NYC double-yellow avenue centerlines (while keeping the aerial ortho
     in `00_Aerial_Blueprint_Ref` for top-down reference).
  3. Deterministic 3D Architectural Detailing on Every Owned Building:
     - Party-wall detection so windows never clip into neighboring attached rowhouses.
     - Real 3D recessed windows (dark frames, reflective glass, protruding sills &
       lintels) tailored per archetype (brownstone, prewar, postwar, modern glass,
       school ribbon bays, church arched/tall bays).
     - Real 3D stepped roof cornices & parapets.
     - Real 3D street-facing ground-floor storefronts (glass bays, dark sign fascia,
       sloped fabric awnings in varied NYC tones).
     - Real 3D brownstone stoops with matte black iron railings on stoop-flagged lots.
     - Real 3D gas station canopies + yellow trim bands.
  4. Inward-Looking Golden QA Camera Filter:
     Ensures every `CAM_STREET_*` camera looks *into* owned tile blocks (never
     off the tile border into untextured skyline boxes) and skips tight alleys.
  5. Toggleable Street Tree Canopy Proxies (`07_Visual_Prop_Proxies`):
     Gives street-level renders authentic tree-lined NYC avenue framing while
     keeping `05_Native_GTAV_Sockets` clean for FiveM `.ymap` export.

Run with Blender 5.3:
  blender --background --python pipeline/scripts/assemble_mlo_base.py -- --slot mn_sugar_hill
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import bpy
import bmesh
from mathutils import Vector
from mathutils.geometry import tessellate_polygon


# ---------------------------------------------------------------------------
# Argument Parsing (Handles Blender's `--` separator cleanly)
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    else:
        argv = []
    parser = argparse.ArgumentParser(description="Headless Blender 5.3 NYC 1:1 MLO Assembler v2")
    parser.add_argument("--slot", required=True, help="MLO slot_id (e.g., mn_sugar_hill, bx_rpt)")
    parser.add_argument("--refs-root", default="refs/mlo_ground_truth", help="Ground truth root folder")
    parser.add_argument("--tex-cache", default="assets/textures_pbr", help="Poly Haven CC0 PBR texture cache")
    parser.add_argument("--out-root", default="builds", help="Output root directory for .blend files")
    parser.add_argument("--res", default="1k", choices=["1k", "2k"], help="Preferred Poly Haven texture resolution")
    parser.add_argument("--max-cameras", type=int, default=24, help="Max Golden street QA cameras to spawn (default: 24)")
    parser.add_argument("--no-tree-proxies", action="store_true", help="Skip visual street tree meshes in 07_Visual_Prop_Proxies")
    parser.add_argument("--aerial-ground", action="store_true", help="Use aerial ortho directly on main terrain instead of sidewalk concrete")
    return parser.parse_args(argv)


# ---------------------------------------------------------------------------
# Blender 4.x / 5.x Safe Engine, World HDRI & Collection Helpers
# ---------------------------------------------------------------------------

def clear_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)


def get_or_create_collection(name: str, parent=None):
    if name in bpy.data.collections:
        return bpy.data.collections[name]
    col = bpy.data.collections.new(name)
    if parent is None:
        bpy.context.scene.collection.children.link(col)
    else:
        parent.children.link(col)
    return col


def link_object(obj, collection) -> None:
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    collection.objects.link(obj)


def configure_render_engine_and_world(scene, tex_cache: Path, res: str) -> None:
    engines = {item.identifier for item in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items}
    for cand in ("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT", "CYCLES"):
        if cand in engines:
            scene.render.engine = cand
            break

    scene.render.resolution_x = 1280
    scene.render.resolution_y = 720
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"

    vt_items = {item.identifier for item in scene.view_settings.bl_rna.properties["view_transform"].enum_items}
    if "AgX" in vt_items:
        scene.view_settings.view_transform = "AgX"
    elif "Filmic" in vt_items:
        scene.view_settings.view_transform = "Filmic"
    scene.view_settings.exposure = -0.10

    world = bpy.data.worlds.new("NYC_Daylight_World")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()

    out_node = nt.nodes.new("ShaderNodeOutputWorld")
    bg_node = nt.nodes.new("ShaderNodeBackground")
    bg_node.inputs["Strength"].default_value = 0.92
    nt.links.new(bg_node.outputs["Background"], out_node.inputs["Surface"])

    hdr_candidates = [
        tex_cache / f"kloofendal_43d_clear_puresky_{res}.hdr",
        tex_cache / "kloofendal_43d_clear_puresky_1k.hdr",
        tex_cache / "kloofendal_43d_clear_puresky_2k.hdr",
    ]
    hdr_path = next((p for p in hdr_candidates if p.exists()), None)
    if hdr_path is not None:
        env_node = nt.nodes.new("ShaderNodeTexEnvironment")
        env_node.image = bpy.data.images.load(str(hdr_path), check_existing=True)
        nt.links.new(env_node.outputs["Color"], bg_node.inputs["Color"])
    else:
        sky_node = nt.nodes.new("ShaderNodeTexSky")
        sky_types = {i.identifier for i in sky_node.bl_rna.properties["sky_type"].enum_items}
        sky_node.sky_type = "NISHITA" if "NISHITA" in sky_types else "PREETHAM"
        nt.links.new(sky_node.outputs["Color"], bg_node.inputs["Color"])

    sun_data = bpy.data.lights.new(name="NYC_Sun", type="SUN")
    sun_data.energy = 3.4
    sun_data.angle = math.radians(1.1)
    sun_obj = bpy.data.objects.new(name="NYC_Sun", object_data=sun_data)
    sun_obj.rotation_euler = (math.radians(46.0), math.radians(14.0), math.radians(-35.0))
    scene.collection.objects.link(sun_obj)


# ---------------------------------------------------------------------------
# Calibrated Poly Haven CC0 PBR Shader Library (With Vertex Color AO Mix)
# ---------------------------------------------------------------------------

def _load_pbr_image(path: Path, colorspace: str = "sRGB"):
    if not path.exists():
        return None
    img = bpy.data.images.load(str(path), check_existing=True)
    try:
        img.colorspace_settings.name = colorspace
    except Exception:
        pass
    return img


def make_pbr_material(
    name: str,
    tex_cache: Path,
    res: str,
    ph_asset: Optional[str],
    tint_rgb: Tuple[float, float, float],
    roughness: float = 0.88,
    metallic: float = 0.0,
    normal_strength: float = 0.85,
    use_albedo_tex: bool = True,
    use_vertex_ao: bool = True,
):
    if name in bpy.data.materials:
        return bpy.data.materials[name]

    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (620, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (280, 0)
    bsdf.inputs["Roughness"].default_value = roughness
    bsdf.inputs["Metallic"].default_value = metallic
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    color_socket = None
    if ph_asset:
        adir = tex_cache / ph_asset
        diff_p = adir / f"diff_{res}.jpg"
        if not diff_p.exists():
            diff_p = adir / "diff_1k.jpg"
        nor_p = adir / f"nor_gl_{res}.jpg"
        if not nor_p.exists():
            nor_p = adir / "nor_gl_1k.jpg"
        arm_p = adir / f"arm_{res}.jpg"
        if not arm_p.exists():
            arm_p = adir / "arm_1k.jpg"

        if use_albedo_tex and diff_p.exists():
            tex_diff = nt.nodes.new("ShaderNodeTexImage")
            tex_diff.location = (-520, 260)
            tex_diff.image = _load_pbr_image(diff_p, "sRGB")

            mix_tint = nt.nodes.new("ShaderNodeMix")
            mix_tint.data_type = "RGBA"
            mix_tint.blend_type = "MULTIPLY"
            mix_tint.inputs["Factor"].default_value = 1.0
            mix_tint.inputs["B"].default_value = (tint_rgb[0], tint_rgb[1], tint_rgb[2], 1.0)
            mix_tint.location = (-220, 240)
            nt.links.new(tex_diff.outputs["Color"], mix_tint.inputs["A"])
            color_socket = mix_tint.outputs["Result"]

        if arm_p.exists():
            tex_arm = nt.nodes.new("ShaderNodeTexImage")
            tex_arm.location = (-520, -40)
            tex_arm.image = _load_pbr_image(arm_p, "Non-Color")
            sep = nt.nodes.new("ShaderNodeSeparateColor")
            sep.location = (-240, -40)
            nt.links.new(tex_arm.outputs["Color"], sep.inputs["Color"])

            mul_r = nt.nodes.new("ShaderNodeMath")
            mul_r.operation = "MULTIPLY"
            mul_r.inputs[1].default_value = roughness
            mul_r.location = (20, -40)
            nt.links.new(sep.outputs["Green"], mul_r.inputs[0])
            nt.links.new(mul_r.outputs["Value"], bsdf.inputs["Roughness"])

        if nor_p.exists():
            tex_nor = nt.nodes.new("ShaderNodeTexImage")
            tex_nor.location = (-520, -340)
            tex_nor.image = _load_pbr_image(nor_p, "Non-Color")
            nmap = nt.nodes.new("ShaderNodeNormalMap")
            nmap.inputs["Strength"].default_value = normal_strength
            nmap.location = (-120, -340)
            nt.links.new(tex_nor.outputs["Color"], nmap.inputs["Color"])
            nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])

    if color_socket is None:
        rgb_node = nt.nodes.new("ShaderNodeRGB")
        rgb_node.outputs["Color"].default_value = (tint_rgb[0], tint_rgb[1], tint_rgb[2], 1.0)
        rgb_node.location = (-220, 240)
        color_socket = rgb_node.outputs["Color"]

    if use_vertex_ao:
        vcol = nt.nodes.new("ShaderNodeVertexColor")
        vcol.layer_name = "Col"
        vcol.location = (-220, 440)
        mix_ao = nt.nodes.new("ShaderNodeMix")
        mix_ao.data_type = "RGBA"
        mix_ao.blend_type = "MULTIPLY"
        mix_ao.inputs["Factor"].default_value = 0.88
        mix_ao.location = (40, 260)
        nt.links.new(color_socket, mix_ao.inputs["A"])
        nt.links.new(vcol.outputs["Color"], mix_ao.inputs["B"])
        nt.links.new(mix_ao.outputs["Result"], bsdf.inputs["Base Color"])
    else:
        nt.links.new(color_socket, bsdf.inputs["Base Color"])

    return mat


def build_nyc_material_library(tex_cache: Path, res: str) -> Dict[str, bpy.types.Material]:
    return {
        # Building masonry & facade claddings
        "brownstone": make_pbr_material("NYC_Brownstone", tex_cache, res, "plastered_wall", (0.24, 0.14, 0.105), 0.94, 0.0, 0.75),
        "vinyl_siding": make_pbr_material("NYC_OuterBoro_Siding", tex_cache, res, "corrugated_iron", (0.14, 0.24, 0.22), 0.72, 0.05, 0.55, use_albedo_tex=False),
        "brick_red": make_pbr_material("NYC_Brick_Red", tex_cache, res, "red_brick", (0.72, 0.62, 0.58), 0.96, 0.0, 1.10),
        "brick_tan": make_pbr_material("NYC_Brick_Tan", tex_cache, res, "red_brick", (0.82, 0.70, 0.48), 0.94, 0.0, 0.95),
        "nycha_brick": make_pbr_material("NYC_NYCHA_Brick", tex_cache, res, "red_brick", (0.58, 0.40, 0.36), 0.96, 0.0, 1.15),
        "limestone": make_pbr_material("NYC_Limestone", tex_cache, res, "plastered_wall", (0.64, 0.61, 0.54), 0.90, 0.0, 0.55),
        "modern_dark": make_pbr_material("NYC_Modern_GlassPanel", tex_cache, res, "concrete_slab_wall", (0.08, 0.10, 0.13), 0.38, 0.38, 0.35, use_albedo_tex=False),
        "concrete": make_pbr_material("NYC_Concrete", tex_cache, res, "concrete_slab_wall", (0.50, 0.49, 0.46), 0.95, 0.0, 0.85),

        # Architectural 3D trim, glass, cornices, storefronts & awnings
        "window_glass": make_pbr_material("NYC_Window_Glass", tex_cache, res, None, (0.025, 0.042, 0.058), 0.07, 0.15, 0.0, use_albedo_tex=False, use_vertex_ao=False),
        "window_frame": make_pbr_material("NYC_Window_Frame", tex_cache, res, "blue_metal_plate", (0.032, 0.035, 0.040), 0.55, 0.38, 0.35, use_albedo_tex=False),
        "stone_trim": make_pbr_material("NYC_Stone_Trim", tex_cache, res, "plastered_wall", (0.52, 0.49, 0.44), 0.92, 0.0, 0.60),
        "brownstone_trim": make_pbr_material("NYC_Brownstone_Trim", tex_cache, res, "plastered_wall", (0.16, 0.095, 0.072), 0.95, 0.0, 0.70),
        "cornice_copper": make_pbr_material("NYC_Cornice_Dark", tex_cache, res, "rusty_metal_04", (0.07, 0.095, 0.09), 0.72, 0.58, 0.65, use_albedo_tex=False),
        "wrought_iron": make_pbr_material("NYC_Wrought_Iron", tex_cache, res, "rusty_metal_04", (0.018, 0.020, 0.022), 0.56, 0.35, 0.60, use_albedo_tex=False),
        "storefront_base": make_pbr_material("NYC_Storefront_Base", tex_cache, res, "concrete_slab_wall", (0.14, 0.14, 0.15), 0.88, 0.12, 0.75, use_albedo_tex=False),
        "awning_burgundy": make_pbr_material("NYC_Awning_Burgundy", tex_cache, res, "plastered_wall", (0.28, 0.045, 0.055), 0.90, 0.0, 0.35, use_albedo_tex=False),
        "awning_green": make_pbr_material("NYC_Awning_Green", tex_cache, res, "plastered_wall", (0.03, 0.16, 0.075), 0.90, 0.0, 0.35, use_albedo_tex=False),
        "awning_navy": make_pbr_material("NYC_Awning_Navy", tex_cache, res, "plastered_wall", (0.035, 0.075, 0.22), 0.90, 0.0, 0.35, use_albedo_tex=False),
        "sign_fascia": make_pbr_material("NYC_Sign_Fascia", tex_cache, res, "blue_metal_plate", (0.52, 0.34, 0.04), 0.42, 0.18, 0.25, use_albedo_tex=False),
        "roof_tar": make_pbr_material("NYC_Roof_TarGravel", tex_cache, res, "asphalt_07", (0.22, 0.22, 0.23), 0.95, 0.0, 1.05),
        "gas_canopy": make_pbr_material("NYC_Gas_Canopy_Green", tex_cache, res, "corrugated_iron", (0.022, 0.14, 0.055), 0.54, 0.45, 0.85, use_albedo_tex=False),
        "gas_trim": make_pbr_material("NYC_Gas_Trim_Yellow", tex_cache, res, "blue_metal_plate", (0.68, 0.46, 0.02), 0.48, 0.25, 0.35, use_albedo_tex=False),

        # Ground, roads, curbs, lane markings, parks & street tree proxies
        "sidewalk_concrete": make_pbr_material("NYC_Sidewalk_Concrete", tex_cache, res, "concrete_slab_wall", (0.48, 0.47, 0.44), 0.94, 0.0, 0.90, use_vertex_ao=False),
        "curb_granite": make_pbr_material("NYC_Curb_Granite", tex_cache, res, "concrete_slab_wall", (0.34, 0.34, 0.33), 0.90, 0.04, 1.05, use_vertex_ao=False),
        "asphalt": make_pbr_material("NYC_Road_Asphalt", tex_cache, res, "asphalt_07", (0.25, 0.26, 0.28), 0.90, 0.03, 1.15, use_vertex_ao=False),
        "road_yellow": make_pbr_material("NYC_Road_YellowLine", tex_cache, res, None, (0.68, 0.44, 0.03), 0.82, 0.0, 0.0, use_albedo_tex=False, use_vertex_ao=False),
        "road_white": make_pbr_material("NYC_Road_WhiteLine", tex_cache, res, None, (0.72, 0.72, 0.70), 0.82, 0.0, 0.0, use_albedo_tex=False, use_vertex_ao=False),
        "park_turf": make_pbr_material("NYC_Park_Green", tex_cache, res, "plastered_wall", (0.11, 0.21, 0.08), 0.96, 0.0, 0.65, use_albedo_tex=False, use_vertex_ao=False),
        "court_asphalt": make_pbr_material("NYC_Court_Surface", tex_cache, res, "asphalt_07", (0.16, 0.28, 0.22), 0.88, 0.02, 0.70, use_vertex_ao=False),
        "tree_bark": make_pbr_material("NYC_Tree_Bark", tex_cache, res, "wood_plank_wall", (0.22, 0.16, 0.11), 0.95, 0.0, 1.0, use_vertex_ao=False),
        "tree_foliage": make_pbr_material("NYC_Tree_Foliage", tex_cache, res, "plastered_wall", (0.09, 0.19, 0.06), 0.92, 0.0, 0.50, use_albedo_tex=False, use_vertex_ao=False),

        # Subtle muted tones for border-neighbor & distant skyline reference blocks
        "skyline_ref": make_pbr_material("NYC_Skyline_Ref", tex_cache, res, "concrete_slab_wall", (0.34, 0.36, 0.40), 0.95, 0.0, 0.40, use_vertex_ao=False),
        "neighbor_ref": make_pbr_material("NYC_Neighbor_Tile_Ref", tex_cache, res, "red_brick", (0.48, 0.42, 0.38), 0.95, 0.0, 0.60, use_vertex_ao=False),
    }


# ---------------------------------------------------------------------------
# Terrain Interpolation, Extended Ground Apron & Roads + Sidewalks + Markings
# ---------------------------------------------------------------------------

def sample_terrain_z(east: float, north: float, elev_samples: List[List[float]]) -> float:
    if not elev_samples:
        return 0.0
    num = 0.0
    den = 0.0
    for sx, sy, sz in elev_samples:
        dx = east - sx
        dy = north - sy
        d2 = dx * dx + dy * dy
        if d2 < 4.0:
            return float(sz)
        w = 1.0 / (d2 + 140.0)
        num += w * float(sz)
        den += w
    return num / den if den > 0.0 else 0.0


def build_terrain_and_horizon(
    bp: dict,
    slot_dir: Path,
    col_terrain,
    col_aerial_ref,
    mats: Dict[str, bpy.types.Material],
    use_aerial_ground: bool = False,
):
    bounds = bp["bounds_en"]
    min_e, max_e = float(bounds["min_e"]), float(bounds["max_e"])
    min_n, max_n = float(bounds["min_n"]), float(bounds["max_n"])
    elev_samples = bp.get("elev_samples") or []

    # 1. Extended Ground Terrain covering core + 240m outer apron (eliminates ALL sky voids!)
    pad = 240.0
    ex0, ex1 = min_e - pad, max_e + pad
    ny0, ny1 = min_n - pad, max_n + pad
    grid_n = 72
    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    uv_tile_scale = 0.22  # ~4.5m per concrete slab repeat

    verts_grid = []
    for r in range(grid_n + 1):
        v = r / float(grid_n)
        ny = ny0 + (ny1 - ny0) * v
        row_v = []
        for c in range(grid_n + 1):
            u = c / float(grid_n)
            ex = ex0 + (ex1 - ex0) * u
            # Clamp IDW lookup slightly inside core bounds so outer apron extends smoothly
            cl_e = max(min_e - 40.0, min(max_e + 40.0, ex))
            cl_n = max(min_n - 40.0, min(max_n + 40.0, ny))
            z = sample_terrain_z(cl_e, cl_n, elev_samples) - 0.05
            row_v.append(bm.verts.new((ex, ny, z)))
        verts_grid.append(row_v)

    for r in range(grid_n):
        for c in range(grid_n):
            f = bm.faces.new((
                verts_grid[r][c],
                verts_grid[r][c + 1],
                verts_grid[r + 1][c + 1],
                verts_grid[r + 1][c],
            ))
            f.smooth = True
            for loop in f.loops:
                co = loop.vert.co
                loop[uv_layer].uv = (co.x * uv_tile_scale, co.y * uv_tile_scale)

    mesh = bpy.data.meshes.new(f"{bp['slot_id']}_SidewalkTerrain")
    bm.to_mesh(mesh)
    bm.free()
    terr_obj = bpy.data.objects.new(f"{bp['slot_id']}_SidewalkTerrain", mesh)
    terr_obj.data.materials.append(mats["sidewalk_concrete"])
    link_object(terr_obj, col_terrain)

    # 2. Core Leaf-Off Aerial Blueprint Reference Plane (exact 1:1 top-down map)
    aerial_rel = bp.get("aerial_file")
    aerial_path = slot_dir / aerial_rel if aerial_rel else None
    if aerial_path and aerial_path.exists():
        bm_a = bmesh.new()
        uv_a = bm_a.loops.layers.uv.new("UVMap")
        ag = 44
        av_grid = []
        for r in range(ag + 1):
            v = r / float(ag)
            ny = min_n + (max_n - min_n) * v
            row_v = []
            for c in range(ag + 1):
                u = c / float(ag)
                ex = min_e + (max_e - min_e) * u
                z = sample_terrain_z(ex, ny, elev_samples) + (0.01 if use_aerial_ground else -0.22)
                row_v.append(bm_a.verts.new((ex, ny, z)))
            av_grid.append(row_v)
        for r in range(ag):
            for c in range(ag):
                f = bm_a.faces.new((av_grid[r][c], av_grid[r][c + 1], av_grid[r + 1][c + 1], av_grid[r + 1][c]))
                f.smooth = True
                uvs = (
                    (c / float(ag), r / float(ag)),
                    ((c + 1) / float(ag), r / float(ag)),
                    ((c + 1) / float(ag), (r + 1) / float(ag)),
                    (c / float(ag), (r + 1) / float(ag)),
                )
                for loop, uv in zip(f.loops, uvs):
                    loop[uv_a].uv = uv
        ma = bpy.data.meshes.new(f"{bp['slot_id']}_AerialBlueprint")
        bm_a.to_mesh(ma)
        bm_a.free()

        mat_a = bpy.data.materials.new("NYC_Aerial_Blueprint")
        mat_a.use_nodes = True
        nt = mat_a.node_tree
        bsdf = nt.nodes.get("Principled BSDF")
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = _load_pbr_image(aerial_path, "sRGB")
        tex.extension = "CLIP"
        bsdf.inputs["Roughness"].default_value = 0.94
        nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])

        obj_a = bpy.data.objects.new(f"{bp['slot_id']}_AerialBlueprint", ma)
        obj_a.data.materials.append(mat_a)
        link_object(obj_a, col_terrain if use_aerial_ground else col_aerial_ref)
        if not use_aerial_ground:
            obj_a.hide_render = True

    return terr_obj


def build_roads_and_parks(bp: dict, col_terrain, mats: Dict[str, bpy.types.Material]) -> None:
    elev_samples = bp.get("elev_samples") or []
    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    # Material slots: 0=asphalt, 1=curb_granite, 2=road_yellow, 3=road_white
    def add_ribbon_quad(
        p00: Tuple[float, float, float],
        p10: Tuple[float, float, float],
        p11: Tuple[float, float, float],
        p01: Tuple[float, float, float],
        mat_idx: int,
        u0: float,
        u1: float,
        v0: float,
        v1: float,
    ) -> None:
        v_a = bm.verts.new(p00)
        v_b = bm.verts.new(p10)
        v_c = bm.verts.new(p11)
        v_d = bm.verts.new(p01)
        try:
            f = bm.faces.new((v_a, v_b, v_c, v_d))
            f.material_index = mat_idx
            for loop, uv in zip(f.loops, ((u0, v0), (u1, v0), (u1, v1), (u0, v1))):
                loop[uv_layer].uv = uv
        except ValueError:
            pass

    for rd in (bp.get("roads") or []):
        if rd.get("kind") == "walkway":
            continue
        pts = rd.get("pts") or []
        is_ave = rd.get("kind") == "avenue"
        half_w = max(3.6, float(rd.get("width_m") or (12.0 if is_ave else 8.8)) * 0.46)
        curb_w = 0.35
        dist_acc = 0.0

        for i in range(len(pts) - 1):
            x0, y0 = float(pts[i][0]), float(pts[i][1])
            x1, y1 = float(pts[i + 1][0]), float(pts[i + 1][1])
            dx, dy = x1 - x0, y1 - y0
            seg_len = math.hypot(dx, dy)
            if seg_len < 0.4:
                continue
            nx, ny = -dy / seg_len, dx / seg_len

            # Subdivide long road segments every ~8m so asphalt hugs Sugar Hill slopes cleanly
            sub_n = max(1, int(math.ceil(seg_len / 8.0)))
            for s in range(sub_n):
                t0 = s / float(sub_n)
                t1 = (s + 1) / float(sub_n)
                ax, ay = x0 + dx * t0, y0 + dy * t0
                bx, by = x0 + dx * t1, y0 + dy * t1
                slen = seg_len / float(sub_n)
                za = sample_terrain_z(ax, ay, elev_samples) + 0.03
                zb = sample_terrain_z(bx, by, elev_samples) + 0.03

                v0_uv = dist_acc * 0.18
                v1_uv = (dist_acc + slen) * 0.18

                # Main UV-mapped scanned asphalt carriageway
                add_ribbon_quad(
                    (ax - nx * half_w, ay - ny * half_w, za),
                    (ax + nx * half_w, ay + ny * half_w, za),
                    (bx + nx * half_w, by + ny * half_w, zb),
                    (bx - nx * half_w, by - ny * half_w, zb),
                    mat_idx=0, u0=-half_w * 0.18, u1=half_w * 0.18, v0=v0_uv, v1=v1_uv,
                )

                # Beveled granite curb strips on left & right edges (14cm higher than asphalt)
                for side in (-1.0, 1.0):
                    c_in = side * half_w
                    c_out = side * (half_w + curb_w)
                    if side > 0:
                        p00 = (ax + nx * c_in, ay + ny * c_in, za + 0.10)
                        p10 = (ax + nx * c_out, ay + ny * c_out, za + 0.10)
                        p11 = (bx + nx * c_out, by + ny * c_out, zb + 0.10)
                        p01 = (bx + nx * c_in, by + ny * c_in, zb + 0.10)
                    else:
                        p00 = (ax + nx * c_out, ay + ny * c_out, za + 0.10)
                        p10 = (ax + nx * c_in, ay + ny * c_in, za + 0.10)
                        p11 = (bx + nx * c_in, by + ny * c_in, zb + 0.10)
                        p01 = (bx + nx * c_out, by + ny * c_out, zb + 0.10)
                    add_ribbon_quad(p00, p10, p11, p01, mat_idx=1, u0=0.0, u1=0.2, v0=v0_uv, v1=v1_uv)

                # Double-yellow centerlines on avenues
                if is_ave:
                    for off in (-0.14, 0.14):
                        lw = 0.06
                        add_ribbon_quad(
                            (ax + nx * (off - lw), ay + ny * (off - lw), za + 0.025),
                            (ax + nx * (off + lw), ay + ny * (off + lw), za + 0.025),
                            (bx + nx * (off + lw), by + ny * (off + lw), zb + 0.025),
                            (bx + nx * (off - lw), by + ny * (off - lw), zb + 0.025),
                            mat_idx=2, u0=0.0, u1=1.0, v0=0.0, v1=1.0,
                        )
                dist_acc += slen

    mesh = bpy.data.meshes.new(f"{bp['slot_id']}_RoadsAndCurbs")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(f"{bp['slot_id']}_RoadsAndCurbs", mesh)
    obj.data.materials.append(mats["asphalt"])
    obj.data.materials.append(mats["curb_granite"])
    obj.data.materials.append(mats["road_yellow"])
    obj.data.materials.append(mats["road_white"])
    link_object(obj, col_terrain)

    # Parks & Courts Surface Polygons
    bm_p = bmesh.new()
    uv_p = bm_p.loops.layers.uv.new("UVMap")
    for pk in (bp.get("parks") or []):
        ring = _clean_ring(pk.get("pts") or [])
        if len(ring) < 3:
            continue
        if _signed_area_2d(ring) < 0:
            ring.reverse()
        is_court = pk.get("kind") in ("basketball", "pitch")
        poly_verts = [
            bm_p.verts.new((x, y, sample_terrain_z(x, y, elev_samples) + (0.06 if is_court else 0.02)))
            for x, y in ring
        ]
        for tri in tessellate_polygon([[Vector((x, y, 0.0)) for x, y in ring]]):
            try:
                f = bm_p.faces.new((poly_verts[tri[0]], poly_verts[tri[1]], poly_verts[tri[2]]))
                f.material_index = 1 if is_court else 0
                for loop in f.loops:
                    co = loop.vert.co
                    loop[uv_p].uv = (co.x * 0.15, co.y * 0.15)
            except ValueError:
                pass
    if len(bm_p.faces) > 0:
        mp = bpy.data.meshes.new(f"{bp['slot_id']}_ParksAndCourts")
        bm_p.to_mesh(mp)
        bm_p.free()
        po = bpy.data.objects.new(f"{bp['slot_id']}_ParksAndCourts", mp)
        po.data.materials.append(mats["park_turf"])
        po.data.materials.append(mats["court_asphalt"])
        link_object(po, col_terrain)
    else:
        bm_p.free()


# ---------------------------------------------------------------------------
# Polygon Helpers, Party-Wall Detector & Deterministic 3D Building Builder
# ---------------------------------------------------------------------------

def _clean_ring(ring: List[List[float]]) -> List[Tuple[float, float]]:
    pts = [(float(p[0]), float(p[1])) for p in ring]
    if len(pts) > 1 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-4:
        pts = pts[:-1]
    dedup: List[Tuple[float, float]] = []
    for pt in pts:
        if not dedup or math.hypot(pt[0] - dedup[-1][0], pt[1] - dedup[-1][1]) > 0.03:
            dedup.append(pt)
    return dedup


def _signed_area_2d(pts: List[Tuple[float, float]]) -> float:
    a = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        a += x0 * y1 - x1 * y0
    return a * 0.5


def _point_in_poly_2d(px: float, py: float, poly: List[Tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _bm_add_oriented_box(
    bm,
    uv_layer,
    origin: Tuple[float, float, float],
    tx: float,
    ty: float,
    nx: float,
    ny: float,
    u0: float,
    u1: float,
    d0: float,
    d1: float,
    z0: float,
    z1: float,
    mat_idx: int,
    uv_scale: float = 0.35,
) -> None:
    """Adds a 3D box aligned to wall tangent (tx, ty) and outward normal (nx, ny)."""
    ox, oy, oz = origin

    def pt(u: float, d: float, z: float) -> Tuple[float, float, float]:
        return (ox + tx * u + nx * d, oy + ty * u + ny * d, oz + z)

    v = [
        bm.verts.new(pt(u0, d0, z0)),  # 0
        bm.verts.new(pt(u1, d0, z0)),  # 1
        bm.verts.new(pt(u1, d1, z0)),  # 2
        bm.verts.new(pt(u0, d1, z0)),  # 3
        bm.verts.new(pt(u0, d0, z1)),  # 4
        bm.verts.new(pt(u1, d0, z1)),  # 5
        bm.verts.new(pt(u1, d1, z1)),  # 6
        bm.verts.new(pt(u0, d1, z1)),  # 7
    ]
    quads = (
        (v[3], v[2], v[6], v[7]),  # Front (+normal)
        (v[1], v[0], v[4], v[5]),  # Back (-normal)
        (v[2], v[1], v[5], v[6]),  # Right (+tangent)
        (v[0], v[3], v[7], v[4]),  # Left (-tangent)
        (v[7], v[6], v[5], v[4]),  # Top (+Z)
        (v[0], v[1], v[2], v[3]),  # Bottom (-Z)
    )
    for q in quads:
        try:
            f = bm.faces.new(q)
            f.material_index = mat_idx
            for loop in f.loops:
                co = loop.vert.co
                loop[uv_layer].uv = ((co.x + co.y) * uv_scale, co.z * uv_scale)
        except ValueError:
            pass


def build_extruded_building(
    b: dict,
    mats: Dict[str, bpy.types.Material],
    collection,
    neighbor_index: List[Tuple[str, float, float, float, float, List[Tuple[float, float]]]],
    is_reference_only: bool = False,
    ref_mat_key: str = "skyline_ref",
):
    raw_outer = _clean_ring(b.get("outer") or [])
    if len(raw_outer) < 3:
        return None

    street_set = set(int(i) for i in (b.get("street_facing_edges") or []))
    n_orig = len(raw_outer)
    edge_records = [
        (raw_outer[i], raw_outer[(i + 1) % n_orig], i in street_set)
        for i in range(n_orig)
    ]

    outer = list(raw_outer)
    if _signed_area_2d(outer) < 0:
        outer.reverse()
        edge_records = [(p1, p0, is_st) for (p0, p1, is_st) in reversed(edge_records)]

    holes = []
    for h_raw in (b.get("holes") or []):
        hr = _clean_ring(h_raw)
        if len(hr) >= 3:
            if _signed_area_2d(hr) > 0:
                hr.reverse()
            holes.append(hr)

    z_ground = float(b.get("ground_z_m") or 0.0)
    skirt_m = 8.0  # Deep 8m foundation skirt so NO building ever floats on steep Harlem hills
    z0 = z_ground - skirt_m
    height_m = max(3.0, float(b.get("height_m") or 12.0))
    z_top = z_ground + height_m
    arch = b.get("archetype") or "prewar_apartment"
    floors = max(1, int(b.get("floors") or round(height_m / 3.3)))
    has_storefront = bool(b.get("has_storefront")) and not is_reference_only
    has_stoop = bool(b.get("has_stoop")) and not is_reference_only

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    uv_scale = 0.28

    # Deterministic awning color per building address/coord
    awning_keys = ("awning_burgundy", "awning_green", "awning_navy")
    awning_key = awning_keys[abs(int(round(b["center"][0] * 3 + b["center"][1] * 5))) % len(awning_keys)]

    # Fixed Material Slot Layout on Owned Buildings:
    # 0=Wall, 1=Roof, 2=WindowGlass, 3=WindowFrame, 4=StoneTrim, 5=Cornice/Iron, 6=StorefrontBase, 7=Awning, 8=SignFascia
    if is_reference_only:
        slot_mats = [mats[ref_mat_key], mats["roof_tar"]]
    else:
        wall_mat = mats.get(b.get("material") or "brick_red", mats["brick_red"])
        roof_mat = mats["gas_canopy"] if arch == "gas_station" else mats["roof_tar"]
        trim_mat = mats["brownstone_trim"] if b.get("material") == "brownstone" else mats["stone_trim"]
        corn_mat = mats["gas_trim"] if arch == "gas_station" else (
            mats["cornice_copper"] if arch in ("brownstone_rowhouse", "tenement_bodega", "prewar_apartment") else mats["wrought_iron"]
        )
        slot_mats = [
            wall_mat,              # 0
            roof_mat,              # 1
            mats["window_glass"],  # 2
            mats["window_frame"],  # 3
            trim_mat,              # 4
            corn_mat,              # 5
            mats["storefront_base"],  # 6
            mats[awning_key],      # 7
            mats["sign_fascia"],   # 8
        ]

    # Helper: checks if an outward wall faces open air vs. an attached party wall
    bid_self = b["id"]

    def is_party_wall(mx: float, my: float, nx: float, ny: float) -> bool:
        tx, ty = mx + nx * 0.95, my + ny * 0.95
        for oid, ox0, oy0, ox1, oy1, opoly in neighbor_index:
            if oid == bid_self:
                continue
            if ox0 <= tx <= ox1 and oy0 <= ty <= oy1:
                if _point_in_poly_2d(tx, ty, opoly):
                    return True
        return False

    def add_ring_walls(ring_pts: List[Tuple[float, float]], za: float, zb: float, mat_idx: int) -> None:
        n = len(ring_pts)
        u_acc = 0.0
        for i in range(n):
            p0 = ring_pts[i]
            p1 = ring_pts[(i + 1) % n]
            elen = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
            if elen < 1e-4:
                continue
            v0 = bm.verts.new((p0[0], p0[1], za))
            v1 = bm.verts.new((p1[0], p1[1], za))
            v2 = bm.verts.new((p1[0], p1[1], zb))
            v3 = bm.verts.new((p0[0], p0[1], zb))
            try:
                f = bm.faces.new((v0, v1, v2, v3))
                f.material_index = mat_idx
                u0, u1 = u_acc * uv_scale, (u_acc + elen) * uv_scale
                va, vb = (za - z_ground) * uv_scale, (zb - z_ground) * uv_scale
                for loop, uv in zip(f.loops, ((u0, va), (u1, va), (u1, vb), (u0, vb))):
                    loop[uv_layer].uv = uv
            except ValueError:
                pass
            u_acc += elen

    # 1. Core Building Shell + Courtyard Holes + Roof Cap
    add_ring_walls(outer, z0, z_top, mat_idx=0)
    for hr in holes:
        add_ring_walls(hr, z0, z_top, mat_idx=0)

    poly_lists = [[Vector((x, y, 0.0)) for x, y in outer]] + [
        [Vector((x, y, 0.0)) for x, y in hr] for hr in holes
    ]
    all_2d = outer + [pt for hr in holes for pt in hr]
    roof_verts = [bm.verts.new((x, y, z_top)) for x, y in all_2d]
    for tri in tessellate_polygon(poly_lists):
        try:
            f = bm.faces.new((roof_verts[tri[0]], roof_verts[tri[1]], roof_verts[tri[2]]))
            f.material_index = 1
            for loop in f.loops:
                co = loop.vert.co
                loop[uv_layer].uv = (co.x * 0.22, co.y * 0.22)
        except ValueError:
            pass

    # 2. Deterministic 3D Architectural Detailing on Owned Buildings (Zero AI Quota!)
    if not is_reference_only:
        stoop_placed = False
        has_any_street_edge = any(is_st for _, _, is_st in edge_records)

        # Parapet rim on flat-roofed buildings
        if arch not in ("gas_station", "outer_boro_house") and height_m >= 6.0:
            add_ring_walls(outer, z_top, z_top + 0.52, mat_idx=0)

        for p0, p1, is_street in edge_records:
            dx, dy = p1[0] - p0[0], p1[1] - p0[1]
            elen = math.hypot(dx, dy)
            if elen < 2.2:
                continue
            tx, ty = dx / elen, dy / elen
            nx, ny = ty, -tx  # Outward horizontal normal for CCW ring
            mx, my = (p0[0] + p1[0]) * 0.5, (p0[1] + p1[1]) * 0.5

            if is_party_wall(mx, my, nx, ny):
                continue

            is_primary_face = is_street or (not has_any_street_edge and elen >= 4.2)

            # A) Gas Station Canopy Overhang Band
            if arch == "gas_station":
                _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, -0.05, elen + 0.05, 0.0, 0.45, height_m - 0.15, height_m + 0.65, mat_idx=1)
                _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, -0.06, elen + 0.06, 0.42, 0.48, height_m - 0.15, height_m + 0.05, mat_idx=5)
                continue

            # B) Stepped 3D Roof Cornice & Parapet Band
            if is_primary_face and arch in ("brownstone_rowhouse", "tenement_bodega", "prewar_apartment", "church_civic", "school_civic") and height_m >= 6.5:
                overhang = 0.52 if arch in ("brownstone_rowhouse", "tenement_bodega") else 0.36
                _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, -0.04, elen + 0.04, 0.0, overhang * 0.55, height_m - 0.42, height_m - 0.16, mat_idx=4)
                _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, -0.08, elen + 0.08, 0.0, overhang, height_m - 0.16, height_m + 0.18, mat_idx=5)

            # C) Ground-Floor 3D Storefront (Glass Bay + Fascia Signboard + Sloped Awning)
            ground_clear_z = 0.45
            if has_storefront and is_primary_face and elen >= 3.2:
                sf_h = min(3.75, height_m - 0.6)
                ground_clear_z = sf_h + 0.45
                _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, 0.18, elen - 0.18, -0.02, 0.10, 0.0, 0.58, mat_idx=6)
                _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, 0.22, elen - 0.22, 0.0, 0.06, 0.58, sf_h - 0.85, mat_idx=2)
                # Aluminum/dark mullions every ~2.2m
                n_mull = max(2, int(round(elen / 2.2)))
                for mi in range(n_mull + 1):
                    mu = 0.22 + (elen - 0.44) * (mi / float(n_mull))
                    _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, mu - 0.04, mu + 0.04, 0.02, 0.11, 0.0, sf_h - 0.80, mat_idx=3)
                # Fascia signboard box
                _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, 0.18, elen - 0.18, 0.0, 0.20, sf_h - 0.68, sf_h - 0.08, mat_idx=8 if arch != "modern_infill" else 3)
                # Sloped fabric awning on brick/bodega storefronts
                if arch not in ("modern_infill", "postwar_apartment"):
                    _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, 0.22, elen - 0.22, 0.0, 0.92, sf_h - 1.10, sf_h - 0.72, mat_idx=7)
                    _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, 0.22, elen - 0.22, 0.86, 0.94, sf_h - 1.30, sf_h - 1.10, mat_idx=7)

            # D) Brownstone 3D Entry Stoop (Once per Brownstone on Street Face)
            if has_stoop and not stoop_placed and is_primary_face and 3.8 <= elen <= 11.0 and not has_storefront:
                stoop_placed = True
                su0 = 0.45
                su1 = min(elen - 0.45, su0 + 1.55)
                stoop_h = 1.35
                # Landing + 5 descending stone steps + side cheek walls + matte black iron rail
                _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, su0, su1, 0.0, 0.85, -1.5, stoop_h, mat_idx=4)
                for st_i in range(5):
                    sy = stoop_h * (1.0 - (st_i + 1) / 5.5)
                    sd0 = 0.85 + st_i * 0.30
                    _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, su0, su1, sd0, sd0 + 0.32, -1.0, sy, mat_idx=4)
                # Side balustrades
                _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, su0 - 0.16, su0, 0.0, 2.35, -1.0, 1.05, mat_idx=4)
                _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, su1, su1 + 0.16, 0.0, 2.35, -1.0, 1.05, mat_idx=4)
                _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, su0 - 0.10, su0 - 0.04, 0.0, 2.35, 1.05, 1.85, mat_idx=5)
                _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, su1 + 0.04, su1 + 0.10, 0.0, 2.35, 1.05, 1.85, mat_idx=5)

            # E) Upper-Floor 3D Framed Window Bays (With Protruding Sills, Lintels & Mullions)
            if elen >= 2.8 and height_m >= 4.2:
                # Choose bay spacing and window dimensions by NYC archetype
                if arch == "modern_infill":
                    bay_pitch, win_w_frac, win_h_frac = 2.6, 0.72, 0.68
                elif arch == "school_civic":
                    bay_pitch, win_w_frac, win_h_frac = 3.2, 0.66, 0.58
                elif arch == "church_civic":
                    bay_pitch, win_w_frac, win_h_frac = 3.8, 0.42, 0.68
                elif arch == "brownstone_rowhouse":
                    bay_pitch, win_w_frac, win_h_frac = 2.1, 0.48, 0.56
                elif arch == "industrial_auto":
                    bay_pitch, win_w_frac, win_h_frac = 3.6, 0.54, 0.42
                else:
                    bay_pitch, win_w_frac, win_h_frac = 2.55, 0.48, 0.54

                avail_w = elen - 0.70
                n_bays = max(1, min(14, int(round(avail_w / bay_pitch))))
                bay_step = avail_w / float(n_bays)
                win_w = min(2.3, max(0.85, bay_step * win_w_frac))

                usable_h = height_m - ground_clear_z - 0.65
                if usable_h > 1.4:
                    fl_h = max(2.85, min(4.2, height_m / float(max(1, floors))))
                    start_fl = 1 if (has_storefront and is_primary_face) else 0
                    fl_z = ground_clear_z if start_fl > 0 else 0.75
                    fl_count = 0
                    while fl_z + fl_h * 0.72 < height_m - 0.45 and fl_count < 36:
                        win_h = min(fl_h * win_h_frac, 2.35)
                        wz0 = fl_z + (fl_h - win_h) * 0.35
                        wz1 = wz0 + win_h

                        for bi in range(n_bays):
                            uc = 0.35 + (bi + 0.5) * bay_step
                            wu0, wu1 = uc - win_w * 0.5, uc + win_w * 0.5
                            # Outer frame surround (protrudes slightly for crisp 3D shadow relief)
                            _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, wu0, wu1, 0.0, 0.09, wz0, wz1, mat_idx=3)
                            # Recessed dark reflective glass pane inside frame
                            _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, wu0 + 0.06, wu1 - 0.06, 0.04, 0.10, wz0 + 0.06, wz1 - 0.06, mat_idx=2)
                            # Center sash meeting rail
                            wmz = (wz0 + wz1) * 0.5
                            _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, wu0 + 0.04, wu1 - 0.04, 0.08, 0.12, wmz - 0.03, wmz + 0.03, mat_idx=3)
                            # Protruding stone sill & lintel (classic NYC depth catch)
                            if arch != "modern_infill":
                                _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, wu0 - 0.07, wu1 + 0.07, 0.0, 0.18, wz0 - 0.09, wz0 + 0.02, mat_idx=4)
                                _bm_add_oriented_box(bm, uv_layer, (p0[0], p0[1], z_ground), tx, ty, nx, ny, wu0 - 0.06, wu1 + 0.06, 0.0, 0.15, wz1 - 0.01, wz1 + 0.14, mat_idx=4)
                        fl_z += fl_h
                        fl_count += 1

    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=0.004)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)

    obj_name = f"BLDG_{b['id']}_{arch}"
    mesh = bpy.data.meshes.new(obj_name)
    bm.to_mesh(mesh)
    bm.free()

    # Bake Ground-Seam & Cornice Vertex AO into `Col` color attribute (GTA V CPV style)
    if not is_reference_only:
        col_attr = mesh.color_attributes.new(name="Col", type="BYTE_COLOR", domain="CORNER")
        verts = mesh.vertices
        for poly in mesh.polygons:
            for loop_idx in poly.loop_indices:
                v_co = verts[mesh.loops[loop_idx].vertex_index].co
                h_above = max(0.0, v_co.z - z_ground)
                if h_above < 1.45:
                    t = h_above / 1.45
                    ao = 0.52 + 0.48 * (t * (2.0 - t))
                elif v_co.z > z_top - 0.35:
                    ao = 0.85
                else:
                    ao = 0.96
                col_attr.data[loop_idx].color = (ao, ao, ao, 1.0)

    obj = bpy.data.objects.new(obj_name, mesh)
    for sm in slot_mats:
        obj.data.materials.append(sm)

    obj["nyc_bin"] = str(b.get("bin", ""))
    obj["nyc_bbl"] = str(b.get("bbl", ""))
    obj["nyc_address"] = str(b.get("address", ""))
    obj["nyc_archetype"] = arch
    obj["nyc_material"] = str(b.get("material", ""))
    obj["nyc_yearbuilt"] = str(b.get("yearbuilt", ""))
    obj["nyc_floors"] = int(floors)
    obj["nyc_window_bays"] = int(b.get("window_bays") or 3)
    obj["nyc_height_m"] = float(height_m)
    obj["nyc_abs_elev_m"] = float(b.get("abs_elev_m") or 0.0)
    obj["nyc_tile_ownership"] = str(b.get("tile_ownership", "owned"))
    obj["nyc_has_storefront"] = bool(has_storefront)
    obj["nyc_has_stoop"] = bool(has_stoop)
    obj["nyc_street_edges"] = json.dumps(b.get("street_facing_edges") or [])
    obj["nyc_matched_cameras"] = json.dumps(b.get("matched_cameras") or [])

    link_object(obj, collection)
    return obj


# ---------------------------------------------------------------------------
# Native GTA V Prop Sockets + Visual Street Tree Proxies + Golden QA Cameras
# ---------------------------------------------------------------------------

def spawn_gtav_prop_sockets_and_trees(
    bp: dict,
    col_sockets,
    col_proxies,
    mats: Dict[str, bpy.types.Material],
    out_json: Path,
    with_tree_proxies: bool = True,
) -> int:
    elev_samples = bp.get("elev_samples") or []
    origin_gx, origin_gy = bp.get("origin_global_xy", [0.0, 0.0])
    min_abs = float((bp.get("elevation_stats_m") or {}).get("min_abs_m") or 0.0)
    sockets: List[dict] = []

    def add_socket(name: str, archetype: str, x: float, y: float, z: float, rot_deg: float = 0.0):
        emp = bpy.data.objects.new(name, None)
        emp.empty_display_type = "PLAIN_AXES"
        emp.empty_display_size = 1.2
        emp.location = (x, y, z)
        emp.rotation_euler = (0.0, 0.0, math.radians(rot_deg))
        emp["gtav_archetype"] = archetype
        link_object(emp, col_sockets)
        sockets.append({
            "name": name,
            "gtav_archetype": archetype,
            "local_xyz": [round(x, 3), round(y, 3), round(z, 3)],
            "global_nyc_xyz": [round(origin_gx + x, 3), round(origin_gy + y, 3), round(min_abs + z, 3)],
            "rot_z_deg": round(rot_deg, 1),
        })

    # Shared instanced tree proxy mesh (fast, low-poly, realistic NYC street canopy framing)
    tree_mesh = None
    if with_tree_proxies:
        bm_t = bmesh.new()
        uv_t = bm_t.loops.layers.uv.new("UVMap")
        res_tr = bmesh.ops.create_cone(bm_t, cap_ends=True, cap_tris=False, segments=7, radius1=0.20, radius2=0.13, depth=3.1)
        for v in res_tr["verts"]:
            v.co.z += 1.55
        for f in bm_t.faces:
            f.material_index = 0
            for loop in f.loops:
                co = loop.vert.co
                loop[uv_t].uv = ((co.x + co.y) * 1.2, co.z * 0.5)
        res_cr = bmesh.ops.create_icosphere(bm_t, subdivisions=2, radius=2.15)
        cr_verts = set(res_cr["verts"])
        for v in cr_verts:
            v.co.z = v.co.z * 0.85 + 4.45
        for f in bm_t.faces:
            if all(v in cr_verts for v in f.verts):
                f.material_index = 1
                f.smooth = True
                for loop in f.loops:
                    co = loop.vert.co
                    loop[uv_t].uv = (co.x * 0.35, co.y * 0.35)
        tree_mesh = bpy.data.meshes.new("NYC_StreetTree_ProxyMesh")
        bm_t.to_mesh(tree_mesh)
        bm_t.free()
        tree_mesh.materials.append(mats["tree_bark"])
        tree_mesh.materials.append(mats["tree_foliage"])

    for idx, tr in enumerate(bp.get("trees") or []):
        tx, ty = float(tr["x"]), float(tr["y"])
        tz = sample_terrain_z(tx, ty, elev_samples)
        add_socket(f"SOCK_TREE_{idx:03d}", "prop_tree_eng_oak_01", tx, ty, tz)
        if tree_mesh is not None:
            tobj = bpy.data.objects.new(f"PROXY_TREE_{idx:03d}", tree_mesh)
            rad = max(0.65, min(1.45, float(tr.get("radius_m") or 2.6) / 2.6))
            tobj.location = (tx, ty, tz)
            tobj.scale = (rad, rad, rad * 1.05)
            link_object(tobj, col_proxies)

    for idx, hy in enumerate(bp.get("hydrants") or []):
        hx, hy_n = float(hy[0]), float(hy[1])
        add_socket(f"SOCK_HYDRANT_{idx:03d}", "prop_fire_hydrant_1", hx, hy_n, sample_terrain_z(hx, hy_n, elev_samples))

    for idx, poi in enumerate(bp.get("pois") or []):
        px, py = float(poi["x"]), float(poi["y"])
        kind = poi.get("kind")
        if kind == "traffic_signals":
            add_socket(f"SOCK_SIGNAL_{idx:03d}", "prop_traffic_01a", px, py, sample_terrain_z(px, py, elev_samples))
        elif kind == "bus_stop":
            add_socket(f"SOCK_BUSSTOP_{idx:03d}", "prop_busstop_02", px, py, sample_terrain_z(px, py, elev_samples))
        elif kind == "subway_entrance":
            add_socket(f"SOCK_SUBWAY_{idx:03d}", "nyc_subway_entrance", px, py, sample_terrain_z(px, py, elev_samples))

    for b in bp.get("buildings") or []:
        if b.get("tile_ownership") == "owned" and b.get("archetype") == "gas_station":
            cx, cy = float(b["center"][0]), float(b["center"][1])
            gz = float(b.get("ground_z_m") or 0.0)
            add_socket(f"SOCK_GASPUMP_{b['id']}_A", "prop_gas_pump_1a", cx - 1.2, cy, gz)
            add_socket(f"SOCK_GASPUMP_{b['id']}_B", "prop_gas_pump_1b", cx + 1.2, cy, gz)

    out_json.write_text(json.dumps({"slot_id": bp["slot_id"], "count": len(sockets), "sockets": sockets}, indent=2), encoding="utf-8")
    return len(sockets)


def spawn_qa_cameras(bp: dict, col_cams, max_street_cams: int = 24) -> int:
    elev_samples = bp.get("elev_samples") or []
    bounds = bp["bounds_en"]
    min_e, max_e = float(bounds["min_e"]), float(bounds["max_e"])
    min_n, max_n = float(bounds["min_n"]), float(bounds["max_n"])
    mid_e = (min_e + max_e) * 0.5
    mid_n = (min_n + max_n) * 0.5
    base_z = sample_terrain_z(mid_e, mid_n, elev_samples)

    overviews = [
        ("CAM_OVERVIEW_TOP", (mid_e, mid_n, base_z + 390.0), (0.0, 0.0, 0.0), 50.0),
        ("CAM_OVERVIEW_NW", (mid_e + 195.0, mid_n - 195.0, base_z + 135.0), (math.radians(58.0), 0.0, math.radians(45.0)), 42.0),
        ("CAM_OVERVIEW_SE", (mid_e - 195.0, mid_n + 195.0, base_z + 135.0), (math.radians(58.0), 0.0, math.radians(-135.0)), 42.0),
        ("CAM_OVERVIEW_LOW", (mid_e + 105.0, mid_n - 115.0, base_z + 52.0), (math.radians(74.0), 0.0, math.radians(42.0)), 38.0),
    ]
    spawned = 0
    for cname, loc, rot, fov in overviews:
        cd = bpy.data.cameras.new(cname)
        cd.lens_unit = "FOV"
        cd.angle = math.radians(fov)
        cd.clip_start = 0.2
        cd.clip_end = 2500.0
        co = bpy.data.objects.new(cname, cd)
        co.location = loc
        co.rotation_euler = rot
        co["qa_kind"] = "overview"
        link_object(co, col_cams)
        spawned += 1

    new_builds = [
        (float(b["center"][0]), float(b["center"][1]), int(b["yearbuilt"]))
        for b in (bp.get("buildings") or [])
        if str(b.get("yearbuilt", "")).isdigit() and int(b["yearbuilt"]) >= 2014
    ]
    owned_centers = [
        (float(b["center"][0]), float(b["center"][1]))
        for b in (bp.get("buildings") or [])
        if b.get("tile_ownership") == "owned"
    ]

    cams = list(bp.get("cameras") or [])
    cams.sort(
        key=lambda c: (
            1 if c.get("pose_calibrated") else 0,
            int(c.get("capture_year") or 0),
            float(c.get("quality_score") or 0.5),
        ),
        reverse=True,
    )

    # Filter cameras so both position AND 45m look-ahead target stay cleanly inside the owned core tile
    margin = 18.0
    picked: List[dict] = []
    for c in cams:
        ex, ny = float(c["blender_xyz"][0]), float(c["blender_xyz"][1])
        comp = float(c.get("compass_deg") or 0.0)
        comp_rad = math.radians(comp)
        look_e = ex + math.sin(comp_rad) * 45.0
        look_n = ny + math.cos(comp_rad) * 45.0

        # Reject border cameras pointing outward into untextured skyline boxes
        if not (min_e + margin <= ex <= max_e - margin and min_n + margin <= ny <= max_n - margin):
            continue
        if not (min_e + 12.0 <= look_e <= max_e - 12.0 and min_n + 12.0 <= look_n <= max_n - 12.0):
            continue

        # Reject tight alley/wall shots where a building center is practically on top of the camera
        if any(math.hypot(ex - bx, ny - by) < 7.5 for bx, by in owned_centers):
            continue

        c_yr = int(c.get("capture_year") or 0)
        if c_yr > 0 and any(math.hypot(ex - bx, ny - by) < 35.0 and c_yr < byr for bx, by, byr in new_builds):
            continue
        if any(math.hypot(ex - float(p["blender_xyz"][0]), ny - float(p["blender_xyz"][1])) < 28.0 for p in picked):
            continue

        picked.append(c)
        if len(picked) >= max_street_cams:
            break

    for idx, c in enumerate(picked):
        ex, ny = float(c["blender_xyz"][0]), float(c["blender_xyz"][1])
        eye_z = sample_terrain_z(ex, ny, elev_samples) + float(c["blender_xyz"][2] if len(c["blender_xyz"]) > 2 else 1.8)
        comp = float(c.get("compass_deg") or 0.0)
        pitch = float(c.get("blender_pitch_deg") or 4.0)
        fov = min(82.0, max(48.0, float(c.get("fov_deg") or 75.0) * 0.78))

        cname = f"CAM_STREET_{idx:02d}_{c['id']}"
        cd = bpy.data.cameras.new(cname)
        cd.lens_unit = "FOV"
        cd.sensor_fit = "HORIZONTAL"
        cd.angle = math.radians(fov)
        cd.clip_start = 0.2
        cd.clip_end = 1500.0

        co = bpy.data.objects.new(cname, cd)
        co.location = (ex, ny, eye_z)
        co.rotation_euler = (math.pi * 0.5 + math.radians(pitch), 0.0, -math.radians(comp))
        co["qa_kind"] = "street"
        co["qa_photo_file"] = str(c.get("file", ""))
        co["qa_camera_id"] = str(c.get("id", ""))
        co["qa_capture_year"] = int(c.get("capture_year") or 0)
        co["qa_compass_deg"] = comp
        link_object(co, col_cams)
        spawned += 1

    return spawned


# ---------------------------------------------------------------------------
# Main Assembler Entry Point
# ---------------------------------------------------------------------------

def main() -> None:
    args = parse_args()
    slot_dir = Path(args.refs_root).resolve() / args.slot
    bp_path = slot_dir / "mlo_1to1_blueprint.json"
    if not bp_path.exists():
        raise SystemExit(f"Blueprint not found: {bp_path}. Run build_mlo_1to1_studio.py --slot {args.slot} first.")

    bp = json.loads(bp_path.read_text(encoding="utf-8"))
    tex_cache = Path(args.tex_cache).resolve()
    out_dir = Path(args.out_root).resolve() / args.slot
    out_dir.mkdir(parents=True, exist_ok=True)

    clear_scene()
    scene = bpy.context.scene
    scene.name = f"NYC_{args.slot}"

    scene["nyc_slot_id"] = bp["slot_id"]
    scene["nyc_label"] = bp.get("label", bp["slot_id"])
    scene["nyc_origin_global_x_m"] = float(bp["origin_global_xy"][0])
    scene["nyc_origin_global_y_m"] = float(bp["origin_global_xy"][1])
    scene["nyc_min_abs_elev_m"] = float((bp.get("elevation_stats_m") or {}).get("min_abs_m") or 0.0)
    scene["nyc_refs_dir"] = str(slot_dir)

    configure_render_engine_and_world(scene, tex_cache, args.res)
    mats = build_nyc_material_library(tex_cache, args.res)

    col_aerial = get_or_create_collection("00_Aerial_Blueprint_Ref")
    col_terrain = get_or_create_collection("01_Terrain_And_Roads")
    col_owned = get_or_create_collection("02_MLO_Owned_Buildings")
    col_neighbors = get_or_create_collection("03_Border_Neighbors_Ref")
    col_skyline = get_or_create_collection("04_Skyline_Backdrop")
    col_sockets = get_or_create_collection("05_Native_GTAV_Sockets")
    col_cams = get_or_create_collection("06_QA_Cameras")
    col_proxies = get_or_create_collection("07_Visual_Prop_Proxies")

    print(f"\n=== Headless Blender 5.3 Assembler v2: {args.slot} ({bp.get('label', '')}) ===")
    build_terrain_and_horizon(bp, slot_dir, col_terrain, col_aerial, mats, use_aerial_ground=args.aerial_ground)
    build_roads_and_parks(bp, col_terrain, mats)

    # Pre-build lightweight 2D AABB + ring index for fast party-wall detection
    all_core = bp.get("buildings") or []
    neighbor_index = []
    for b in all_core:
        ring = _clean_ring(b.get("outer") or [])
        if len(ring) >= 3:
            xs = [p[0] for p in ring]
            ys = [p[1] for p in ring]
            neighbor_index.append((b["id"], min(xs) - 0.5, min(ys) - 0.5, max(xs) + 0.5, max(ys) + 0.5, ring))

    owned_cnt = 0
    neighbor_cnt = 0
    for b in all_core:
        if b.get("tile_ownership") == "owned":
            if build_extruded_building(b, mats, col_owned, neighbor_index, is_reference_only=False):
                owned_cnt += 1
        else:
            if build_extruded_building(b, mats, col_neighbors, neighbor_index, is_reference_only=True, ref_mat_key="neighbor_ref"):
                neighbor_cnt += 1

    sky_cnt = 0
    for sb in bp.get("skyline_buildings") or []:
        if build_extruded_building(sb, mats, col_skyline, [], is_reference_only=True, ref_mat_key="skyline_ref"):
            sky_cnt += 1

    sock_cnt = spawn_gtav_prop_sockets_and_trees(
        bp,
        col_sockets,
        col_proxies,
        mats,
        out_dir / f"{args.slot}_gtav_sockets.json",
        with_tree_proxies=not args.no_tree_proxies,
    )
    cam_cnt = spawn_qa_cameras(bp, col_cams, max_street_cams=args.max_cameras)

    first_cam = bpy.data.objects.get("CAM_OVERVIEW_NW") or next(iter(col_cams.objects), None)
    if first_cam:
        scene.camera = first_cam

    blend_path = out_dir / f"{args.slot}_base.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
    print(
        f"  [SAVED] {blend_path}\n"
        f"          {owned_cnt} owned 3D-detailed PBR buildings (windows, cornices, storefronts, stoops, CPV AO)\n"
        f"          {neighbor_cnt} border refs + {sky_cnt} skyline + extended horizon ground + UV roads\n"
        f"          {sock_cnt} Native GTA V Prop Sockets + {cam_cnt} inward-looking Golden QA Cameras\n"
    )


if __name__ == "__main__":
    main()