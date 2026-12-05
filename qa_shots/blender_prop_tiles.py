"""Headless Blender: render one 3/4-view tile per extracted vanilla prop (OBJ + PNG from propdump.exe).

    blender -b --factory-startup --python qa_shots/blender_prop_tiles.py -- <extract_dir> <tiles_dir> [size]

Each prop is framed on its own bounding box (GTA Z-up, metres) over a 1 m grid floor for scale.
Driven by qa_shots/prop_contact_sheet.py, which also extracts the models and assembles the sheet.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
EXTRACT, TILES = Path(argv[0]), Path(argv[1])
SIZE = int(argv[2]) if len(argv) > 2 else 520
SAMPLES = int(argv[3]) if len(argv) > 3 else 48
TILES.mkdir(parents=True, exist_ok=True)


def reset_scene() -> None:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.cycles.samples = SAMPLES
    sc.cycles.use_denoising = True
    sc.render.resolution_x = SIZE
    sc.render.resolution_y = int(SIZE * 0.82)
    sc.render.film_transparent = False
    sc.view_settings.view_transform = "Standard"
    world = bpy.data.worlds.new("w")
    sc.world = world
    world.use_nodes = True
    bg = world.node_tree.nodes["Background"]
    bg.inputs[0].default_value = (0.80, 0.82, 0.85, 1.0)
    bg.inputs[1].default_value = 0.85
    sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
    sun.data.energy = 2.6
    sun.data.angle = math.radians(8)
    sun.rotation_euler = (math.radians(50), 0.0, math.radians(-35))
    sc.collection.objects.link(sun)


def fix_materials(objs) -> None:
    """Wire each diffuse image's alpha (wire mesh, foliage cut-outs) and kill the importer's specular shine."""
    for ob in objs:
        for slot in ob.material_slots:
            m = slot.material
            if m is None or not m.use_nodes:
                continue
            nt = m.node_tree
            bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
            img = next((n for n in nt.nodes if n.type == "TEX_IMAGE"), None)
            if bsdf is None:
                continue
            bsdf.inputs["Roughness"].default_value = 0.85
            if "Specular IOR Level" in bsdf.inputs:
                bsdf.inputs["Specular IOR Level"].default_value = 0.2
            if img is not None and img.image is not None:
                img.image.alpha_mode = "STRAIGHT"
                nt.links.new(img.outputs["Alpha"], bsdf.inputs["Alpha"])
            if hasattr(m, "surface_render_method"):
                m.surface_render_method = "DITHERED"


def grid_floor(mn: Vector, mx: Vector) -> None:
    """1 m grid lines on a light floor, a little larger than the footprint."""
    pad = max(1.0, 0.35 * max(mx.x - mn.x, mx.y - mn.y))
    x0, x1 = math.floor(mn.x - pad), math.ceil(mx.x + pad)
    y0, y1 = math.floor(mn.y - pad), math.ceil(mx.y + pad)
    bpy.ops.mesh.primitive_plane_add(size=1.0, location=((x0 + x1) / 2, (y0 + y1) / 2, mn.z - 0.002))
    fl = bpy.context.active_object
    fl.scale = (x1 - x0, y1 - y0, 1)
    mf = bpy.data.materials.new("floor")
    mf.use_nodes = True
    mf.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.36, 0.36, 0.35, 1)
    fl.data.materials.append(mf)
    ml = bpy.data.materials.new("gridline")
    ml.use_nodes = True
    ml.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.12, 0.12, 0.12, 1)
    w = 0.012 * max(1.0, (x1 - x0) / 8.0)
    for x in range(x0, x1 + 1):
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(x, (y0 + y1) / 2, mn.z - 0.001))
        c = bpy.context.active_object
        c.scale = (w, y1 - y0, 0.001)
        c.data.materials.append(ml)
    for y in range(y0, y1 + 1):
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=((x0 + x1) / 2, y, mn.z - 0.001))
        c = bpy.context.active_object
        c.scale = (x1 - x0, w, 0.001)
        c.data.materials.append(ml)


def frame_camera(mn: Vector, mx: Vector) -> None:
    sc = bpy.context.scene
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    cam.data.lens = 50
    center = (mn + mx) / 2
    radius = max((mx - mn).length / 2, 0.25)
    az, el = math.radians(-38), math.radians(24)  # 3/4 view from front-right (GTA front = -Y)
    d = Vector((math.sin(-az) * math.cos(el), -math.cos(az) * math.cos(el), math.sin(el)))
    fov = 2 * math.atan(36 / 2 / cam.data.lens) * min(1.0, sc.render.resolution_y / sc.render.resolution_x)
    dist = radius / math.sin(fov / 2) * 1.02
    cam.location = center + d * dist
    cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()
    cam.data.clip_start = 0.01
    cam.data.clip_end = dist * 10


def main() -> None:
    manifest = json.loads((EXTRACT / "manifest.json").read_text(encoding="utf-8"))
    for rec in manifest:
        name = rec["name"]
        obj = EXTRACT / name / f"{name}.obj"
        out = TILES / f"{name}.png"
        if not rec.get("found") or not obj.exists() or not rec.get("tris"):
            print(f"[tiles] skip {name} (not found / no geometry)")
            continue
        if out.exists() and out.stat().st_mtime > obj.stat().st_mtime:
            continue  # already rendered from this extract (resume after an interruption)
        reset_scene()
        try:
            bpy.ops.wm.obj_import(filepath=str(obj), forward_axis="Y", up_axis="Z")
        except Exception as exc:
            print(f"[tiles] FAILED import {name}: {exc}")
            continue
        objs = [o for o in bpy.context.scene.objects if o.type == "MESH"]
        fix_materials(objs)
        mn = Vector(rec.get("mesh_min") or (-0.5, -0.5, 0))
        mx = Vector(rec.get("mesh_max") or (0.5, 0.5, 1))
        grid_floor(mn, mx)
        frame_camera(mn, mx)
        bpy.context.scene.render.filepath = str(out)
        try:
            bpy.ops.render.render(write_still=True)
        except Exception as exc:  # one bad model never stops the audit
            print(f"[tiles] FAILED {name}: {exc}")
            continue
        print(f"[tiles] {name} -> {out}")


main()
