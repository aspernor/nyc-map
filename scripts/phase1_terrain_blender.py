"""Phase 1 terrain QA renders (Blender Workbench, background). Loads the COMPILED sector meshes (CodeWalker reload
dumps converted to npz by src/gis/phase1_terrain_atlas.py: world-space V, T and per-vertex colour C) and renders
every shot of a job file.

    blender --background --factory-startup --python scripts/phase1_terrain_blender.py -- --job job.json

job.json: {"tiles": [npz paths], "shots": [{"out", "loc": [x, y, z], "look": [x, y, z], "lens", "res": [w, h]}]}
"""
import json
import math
import sys
import time

import bpy
import numpy as np
from mathutils import Vector


def args():
    a = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    return a[a.index("--job") + 1]


def clear():
    bpy.ops.wm.read_factory_settings(use_empty=True)


def mesh_from_arrays(name, V, T, C):
    me = bpy.data.meshes.new(name)
    me.vertices.add(len(V))
    me.vertices.foreach_set("co", V.astype(np.float32).ravel())
    me.loops.add(len(T) * 3)
    me.loops.foreach_set("vertex_index", T.astype(np.int32).ravel())
    me.polygons.add(len(T))
    me.polygons.foreach_set("loop_start", (np.arange(len(T), dtype=np.int32) * 3))
    me.update(calc_edges=True)
    attr = me.color_attributes.new("Col", "FLOAT_COLOR", "POINT")
    rgba = np.c_[C.astype(np.float32), np.ones(len(C), np.float32)]
    attr.data.foreach_set("color", rgba.ravel())
    me.color_attributes.active_color = attr
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def setup(sc):
    if not sc.world:
        sc.world = bpy.data.worlds.new("world")
    sc.world.color = (0.62, 0.72, 0.84)
    sc.render.engine = "BLENDER_WORKBENCH"
    sh = sc.display.shading
    sh.light = "STUDIO"
    sh.color_type = "VERTEX"
    sh.show_shadows = True
    sh.shadow_intensity = 0.45
    sh.show_cavity = True
    sh.cavity_type = "WORLD"
    sh.cavity_ridge_factor = 0.8
    sh.cavity_valley_factor = 1.0
    sc.display.render_aa = "8"
    sc.display.light_direction = (0.45, -0.35, 0.82)
    sc.render.image_settings.file_format = "PNG"
    sc.view_settings.view_transform = "Standard"
    sc.render.resolution_percentage = 100


def main():
    job = json.load(open(args(), encoding="utf-8"))
    clear()
    sc = bpy.context.scene
    setup(sc)
    t0 = time.time()
    for k, p in enumerate(job["tiles"]):
        d = np.load(p)
        mesh_from_arrays(f"t{k}", d["V"], d["T"], d["C"])
    print(f"[blender] loaded {len(job['tiles'])} sectors in {time.time() - t0:.1f}s", flush=True)
    cd = bpy.data.cameras.new("cam")
    cd.clip_start = 0.5
    cd.clip_end = 20000
    cam = bpy.data.objects.new("cam", cd)
    sc.collection.objects.link(cam)
    sc.camera = cam
    for s in job["shots"]:
        sc.render.resolution_x, sc.render.resolution_y = s.get("res", [960, 540])
        cd.lens = s.get("lens", 35)
        if s.get("ortho"):
            cd.type = "ORTHO"
            cd.ortho_scale = s["ortho_scale"]
        else:
            cd.type = "PERSP"
        loc, look = Vector(s["loc"]), Vector(s["look"])
        cam.location = loc
        cam.rotation_euler = (look - loc).to_track_quat("-Z", "Y").to_euler()
        sc.render.filepath = s["out"]
        bpy.ops.render.render(write_still=True)
    print(f"[blender] rendered {len(job['shots'])} shots in {time.time() - t0:.1f}s", flush=True)


main()
