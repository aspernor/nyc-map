"""Phase 0 bx_rpt vertical slice: headless Blender scene build + diagnostic renders + export mesh dump.

Run (Blender 5.x, no add-ons needed):
    blender --background --factory-startup --python scripts/phase0_bx_rpt_blender.py -- \
        [--out D:\\nyc-map-build\\atlas\\phase0_bx_rpt] [--engine auto|workbench|cycles] [--no-render]

Reads   bx_rpt_scene_package.json + bx_rpt_terrain_grid.npz  (written by src/gis/phase0_bx_rpt.scene_package)
Writes  bx_rpt_phase0.blend, renders/0[1-4]_*.png, bx_rpt_export_meshes.npz (+ .json index),
        bx_rpt_blender_report.json

Frames: everything is in the mesh frame (metres, origin = frames.mesh_origin_layout_m, Z = NAVD88 m).
Collections:
    bx_rpt_terrain         exported   (collision: GRASS, steep faces CONCRETE never; one material)
    bx_rpt_infra           exported   (roads TARMAC, decks/walls/piers CONCRETE, rail bed GRAVEL)
    bx_rpt_lod2_clearance  NOT exported (clay LoD2 buildings for clearance checks)
    bx_rpt_debug           NOT exported (zone outline, water plane, captions)
"""
from __future__ import annotations

import json
import math
import sys
import time
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.gis import phase0_profiles as pf  # noqa: E402  (pure numpy: shared with the tests)

T0 = time.time()
ARGS = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []


def _arg(name, default=None):
    if name in ARGS:
        i = ARGS.index(name)
        return ARGS[i + 1] if i + 1 < len(ARGS) and not ARGS[i + 1].startswith("--") else True
    return default


OUT = Path(_arg("--out", r"D:\nyc-map-build\atlas\phase0_bx_rpt"))
ENGINE = str(_arg("--engine", "auto"))
DO_RENDER = not _arg("--no-render", False)
DECIMATE_DEG = float(_arg("--decimate-deg", 1.0))
TERRAIN_TRIS = int(_arg("--terrain-tris", 90000))

WATER_Z = 0.6          # NAVD88 water surface used for the river plane
RIVER_BED_Z = -5.0     # the 2017 DEM has the water surface, not the bed, in river cells: carve a bed
RIVER_RAMP_CELLS = 8   # metres from the shore over which the bed falls to RIVER_BED_Z
PIER_EVERY = 30.0
LIFT = {"path": 0.10, "rail": 0.12, "street": 0.14, "ramp": 0.16, "highway_ramp": 0.16, "highway": 0.18}
ROAD_RGB = {"highway": (0.16, 0.16, 0.18), "highway_ramp": (0.20, 0.20, 0.22), "ramp": (0.20, 0.20, 0.22),
            "street": (0.26, 0.26, 0.27), "path": (0.62, 0.55, 0.42), "rail": (0.36, 0.27, 0.20)}
# exported surface materials: name -> (viewport rgb, CodeWalker collision material)
SURF = {
    "terrain": ((0.42, 0.50, 0.33), "GRASS"),
    "riverbed": ((0.30, 0.28, 0.24), "MUD_HARD"),
    "asphalt": ((0.24, 0.24, 0.25), "TARMAC"),
    "path": ((0.62, 0.55, 0.42), "CONCRETE"),
    "railbed": ((0.36, 0.27, 0.20), "GRAVEL_TRAIN_TRACK"),
    "concrete": ((0.70, 0.69, 0.66), "CONCRETE"),
    "steel": ((0.42, 0.40, 0.38), None),        # rails: visual only (vanilla track collision is the ballast)
    "sleeper": ((0.60, 0.59, 0.56), None),      # concrete sleepers: visual only
}
SURF_NAMES = list(SURF)

LOG: list[str] = []


def log(msg):
    line = f"[{time.time() - T0:6.1f}s] {msg}"
    LOG.append(line)
    print(line, flush=True)


# ------------------------------------------------------------------------------------------------ scene setup
def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.unit_settings.system = "METRIC"
    return sc


def collection(name, export: bool):
    c = bpy.data.collections.new(name)
    c["cw_export"] = bool(export)
    bpy.context.scene.collection.children.link(c)
    return c


def material(name, rgb, alpha=1.0, collision=None):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    m.diffuse_color = (*rgb, alpha)
    m.use_nodes = True
    bsdf = m.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (*rgb, 1.0)
        bsdf.inputs["Roughness"].default_value = 0.85
        if alpha < 1.0:
            bsdf.inputs["Alpha"].default_value = alpha
    if collision:
        m["cw_collision"] = collision
    return m


def mesh_object(name, verts, faces, coll, mats, face_mat=None, smooth=False):
    me = bpy.data.meshes.new(name)
    me.from_pydata([tuple(map(float, v)) for v in verts], [], [tuple(map(int, f)) for f in faces])
    me.validate(clean_customdata=False)
    for m in mats:
        me.materials.append(m)
    if face_mat is not None and len(me.polygons):
        me.polygons.foreach_set("material_index", np.asarray(face_mat, dtype=np.int32))
    me.polygons.foreach_set("use_smooth", np.full(len(me.polygons), smooth, dtype=bool))
    ob = bpy.data.objects.new(name, me)
    coll.objects.link(ob)
    return ob


# ------------------------------------------------------------------------------------------------ terrain
class Grid:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x.astype(np.float64), y.astype(np.float64), z.astype(np.float64)
        self.dx, self.dy = float(x[1] - x[0]), float(y[1] - y[0])

    def at(self, px, py):
        px, py = np.asarray(px, float), np.asarray(py, float)
        fx = np.clip((px - self.x[0]) / self.dx, 0, len(self.x) - 1.000001)
        fy = np.clip((py - self.y[0]) / self.dy, 0, len(self.y) - 1.000001)
        ix, iy = np.floor(fx).astype(int), np.floor(fy).astype(int)
        tx, ty = fx - ix, fy - iy
        z = self.z
        return ((z[iy, ix] * (1 - tx) + z[iy, ix + 1] * tx) * (1 - ty)
                + (z[iy + 1, ix] * (1 - tx) + z[iy + 1, ix + 1] * tx) * ty)


def carve_river(z):
    """River cells carry the water surface (-0.2 m); lower them to a bed that falls away from the shore."""
    water = z < WATER_Z
    dist = np.zeros(z.shape, dtype=np.int32)
    cur = water.copy()
    for k in range(1, RIVER_RAMP_CELLS + 1):
        nb = cur.copy()
        nb[1:, :] &= cur[:-1, :]
        nb[:-1, :] &= cur[1:, :]
        nb[:, 1:] &= cur[:, :-1]
        nb[:, :-1] &= cur[:, 1:]
        dist[nb] = k
        cur = nb
    t = np.clip(dist / RIVER_RAMP_CELLS, 0, 1)
    bed = np.minimum(z, WATER_Z - 0.6) * (1 - t) + RIVER_BED_Z * t
    out = z.copy()
    out[water] = bed[water]
    return out, int(water.sum())


def hypsometric(zs):
    stops = [(-6, (0.10, 0.18, 0.35)), (0.6, (0.20, 0.35, 0.55)), (0.61, (0.55, 0.62, 0.40)), (8, (0.62, 0.70, 0.42)),
             (20, (0.80, 0.74, 0.46)), (35, (0.72, 0.52, 0.34)), (60, (0.92, 0.90, 0.88))]
    xs = np.array([s[0] for s in stops], float)
    cols = np.array([s[1] for s in stops], float)
    return np.stack([np.interp(zs, xs, cols[:, i]) for i in range(3)], -1)


def build_terrain(grid: Grid, coll, mats):
    ny, nx = grid.z.shape
    X, Y = np.meshgrid(grid.x, grid.y)
    co = np.c_[X.ravel(), Y.ravel(), grid.z.ravel()].astype(np.float32)
    idx = np.arange(ny * nx).reshape(ny, nx)
    a, b, c, d = idx[:-1, :-1], idx[:-1, 1:], idx[1:, 1:], idx[1:, :-1]
    quads = np.stack([a, b, c, d], -1).reshape(-1, 4) if grid.dy > 0 else np.stack([a, d, c, b], -1).reshape(-1, 4)
    if grid.dx < 0:
        quads = quads[:, ::-1]
    me = bpy.data.meshes.new("bx_rpt_terrain_src")
    me.vertices.add(len(co))
    me.vertices.foreach_set("co", co.ravel())
    me.loops.add(quads.size)
    me.loops.foreach_set("vertex_index", quads.ravel().astype(np.int32))
    me.polygons.add(len(quads))
    me.polygons.foreach_set("loop_start", np.arange(0, quads.size, 4, dtype=np.int32))
    me.update(calc_edges=True)
    me.validate(clean_customdata=False)
    src = bpy.data.objects.new("bx_rpt_terrain_src", me)
    bpy.context.scene.collection.objects.link(src)
    n_src = len(me.polygons) * 2

    mod = src.modifiers.new("planar", "DECIMATE")
    mod.decimate_type = "DISSOLVE"
    mod.angle_limit = math.radians(DECIMATE_DEG)
    mod.use_dissolve_boundaries = False
    dg = bpy.context.evaluated_depsgraph_get()
    n_planar = len(src.evaluated_get(dg).data.polygons)
    # quadric edge collapse to the triangle budget (error-driven: keeps breaklines, thins the noisy flats)
    cmod = src.modifiers.new("collapse", "DECIMATE")
    cmod.decimate_type = "COLLAPSE"
    cmod.use_collapse_triangulate = True
    cmod.ratio = 1.0
    dg.update()
    n_after_planar = sum(max(0, len(p.vertices) - 2) for p in src.evaluated_get(dg).data.polygons)
    cmod.ratio = min(1.0, TERRAIN_TRIS / max(n_after_planar, 1))
    collapse_ratio = float(cmod.ratio)
    dg = bpy.context.evaluated_depsgraph_get()
    dg.update()
    dme = bpy.data.meshes.new_from_object(src.evaluated_get(dg))
    bm = bmesh.new()
    bm.from_mesh(dme)
    bmesh.ops.triangulate(bm, faces=bm.faces[:], quad_method="BEAUTY", ngon_method="BEAUTY")
    # dissolve can leave zero-area slivers on perfectly flat water: drop them
    bad = [f for f in bm.faces if f.calc_area() < 1e-4]
    if bad:
        bmesh.ops.delete(bm, geom=bad, context="FACES")
    terr_me = bpy.data.meshes.new("bx_rpt_terrain")
    bm.to_mesh(terr_me)
    bm.free()
    bpy.data.objects.remove(src)
    bpy.data.meshes.remove(me)
    bpy.data.meshes.remove(dme)
    for m in mats:
        terr_me.materials.append(m)
    # face material: 0 = land, 1 = river bed (centroid below the water surface)
    n = len(terr_me.polygons)
    cen = np.empty(n * 3, np.float32)
    terr_me.polygons.foreach_get("center", cen)
    cz = cen.reshape(-1, 3)[:, 2]
    terr_me.polygons.foreach_set("material_index", (cz < WATER_Z - 0.3).astype(np.int32))
    terr_me.polygons.foreach_set("use_smooth", np.ones(n, dtype=bool))
    # colour attributes: 'hyp' (hypsometric for the top-down render) and 'Col' (export vertex colour)
    vz = np.empty(len(terr_me.vertices) * 3, np.float32)
    terr_me.vertices.foreach_get("co", vz)
    vz = vz.reshape(-1, 3)[:, 2]
    hyp = terr_me.color_attributes.new("hyp", "FLOAT_COLOR", "POINT")
    hyp.data.foreach_set("color", np.c_[hypsometric(vz), np.ones(len(vz))].astype(np.float32).ravel())
    col = terr_me.color_attributes.new("Col", "BYTE_COLOR", "POINT")
    col.data.foreach_set("color", np.ones(len(vz) * 4, np.float32))
    ob = bpy.data.objects.new("bx_rpt_terrain", terr_me)
    coll.objects.link(ob)
    err = terrain_error(ob, grid)
    log(f"terrain: {n_src} tris on the 1 m grid -> {n_after_planar} after planar {DECIMATE_DEG} deg -> {n} after "
        f"collapse ({100 * n / n_src:.1f} %), {len(terr_me.vertices)} verts; |dz| vs DEM mean {err['mean_m']} "
        f"p99 {err['p99_m']} max {err['max_m']} m")
    return ob, {"grid_tris": n_src, "planar_tris": n_after_planar, "decimated_tris": n, "verts": len(terr_me.vertices),
                "decimate_deg": DECIMATE_DEG, "collapse_ratio": round(collapse_ratio, 4), "vertical_error_vs_dem": err}


class MeshZ:
    """Z of the built terrain mesh under (x, y), by ray cast; falls back to the DEM grid off the mesh."""

    def __init__(self, ob, grid: Grid):
        dg = bpy.context.evaluated_depsgraph_get()
        self.tree = BVHTree.FromObject(ob, dg)
        self.grid = grid

    def at(self, px, py):
        px, py = np.atleast_1d(np.asarray(px, float)), np.atleast_1d(np.asarray(py, float))
        out = self.grid.at(px, py)
        for i, (x, y) in enumerate(zip(px, py)):
            hit = self.tree.ray_cast(Vector((x, y, 1000.0)), Vector((0, 0, -1)))
            if hit[0] is not None:
                out[i] = hit[0].z
        return out


def terrain_error(ob, grid: Grid, step: int = 2):
    mz = MeshZ(ob, grid)
    X, Y = np.meshgrid(grid.x[1:-1:step], grid.y[1:-1:step])
    zg = grid.z[1:-1:step, 1:-1:step]
    zm = mz.at(X.ravel(), Y.ravel()).reshape(X.shape)
    d = np.abs(zm - zg)
    land = zg >= WATER_Z
    return {"samples": int(d.size), "mean_m": round(float(d.mean()), 3), "p99_m": round(float(np.percentile(d, 99)), 3),
            "max_m": round(float(d.max()), 3), "land_p99_m": round(float(np.percentile(d[land], 99)), 3)}


# ------------------------------------------------------------------------------------------------ debug helpers
def _frames(pts):
    p = np.asarray(pts, float)
    keep = np.r_[True, np.hypot(*np.diff(p[:, :2], axis=0).T) > 0.05]
    p = p[keep]
    if len(p) < 2:
        return None, None
    d = np.zeros((len(p), 2))
    d[1:-1] = p[2:, :2] - p[:-2, :2]
    d[0] = p[1, :2] - p[0, :2]
    d[-1] = p[-1, :2] - p[-2, :2]
    d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-9)
    nrm = np.c_[-d[:, 1], d[:, 0]]
    return p, nrm


class Builder:
    """Accumulates quads/tris with a material slot index, then makes one object (debug/section geometry)."""

    def __init__(self):
        self.v: list = []
        self.f: list = []
        self.m: list = []

    def add(self, verts, faces, mat):
        base = len(self.v)
        self.v.extend(map(tuple, np.asarray(verts, float)))
        self.f.extend(tuple(base + i for i in f) for f in faces)
        self.m.extend([mat] * len(faces))

    def strip(self, left, right, mat, flip=False):
        """Quads between two polylines of equal length (left/right seen along the direction of travel)."""
        n = len(left)
        verts = np.r_[left, right]
        faces = [((i, n + i, n + i + 1, i + 1) if not flip else (i, i + 1, n + i + 1, n + i)) for i in range(n - 1)]
        self.add(verts, faces, mat)

    def box(self, center, half_x, half_y, z0, z1, mat, yaw=0.0):
        c, s = math.cos(yaw), math.sin(yaw)
        cx, cy = center
        loc = [(-half_x, -half_y), (half_x, -half_y), (half_x, half_y), (-half_x, half_y)]
        ring = [(cx + x * c - y * s, cy + x * s + y * c) for x, y in loc]
        verts = [(x, y, z0) for x, y in ring] + [(x, y, z1) for x, y in ring]
        faces = [(3, 2, 1, 0), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
        self.add(verts, faces, mat)

    def object(self, name, coll, mats):
        if not self.f:
            return None
        return mesh_object(name, self.v, self.f, coll, mats, self.m, smooth=False)


# ------------------------------------------------------------------------------------------------ infra
# Construction grammar measured from vanilla GTA V pieces (src/gis/phase0_profiles.py; spec note
# gta_construction_spec.md): decks with real depth, Jersey parapets, kerbs + sidewalks, ballast + rails + sleepers,
# walls with coping/pilasters/footing, chamfered arrises, skirts into the ground everywhere.
STATION_STEP = 3.0
AT_GRADE_ROADS = ("street", "highway", "highway_ramp", "ramp", "path")


def _si(name):
    return SURF_NAMES.index(name)


def _seg_dist(P, A, B):
    """Distance from points P (k,2) to every segment A->B (s,2): (k, s)."""
    AB = B - A
    L2 = np.maximum((AB ** 2).sum(1), 1e-12)
    t = np.clip(((P[:, None, :] - A[None]) * AB[None]).sum(2) / L2[None], 0, 1)
    Q = A[None] + t[..., None] * AB[None]
    return np.linalg.norm(P[:, None, :] - Q, axis=2)


def inside_other_road(P, me, recs, pad=0.0):
    """True where points P (k,2) lie on another at-grade roadbed (junctions: kerbs and barriers stop there)."""
    hit = np.zeros(len(P), bool)
    for r in recs:
        if r is me or r["elevated"] or r["cls"] not in AT_GRADE_ROADS:
            continue
        q = np.asarray(r["pts"], float)[:, :2]
        if len(q) < 2:
            continue
        lo, hi = q.min(0) - r["width_m"], q.max(0) + r["width_m"]
        cand = np.all((P >= lo) & (P <= hi), axis=1)
        if not cand.any():
            continue
        d = _seg_dist(P[cand], q[:-1], q[1:]).min(1)
        hit[np.nonzero(cand)[0][d < r["width_m"] / 2 + pad]] = True
    return hit


def _ground_ref(grid, p, nrm):
    return lambda u: grid.at(p[:, 0] + nrm[:, 0] * u, p[:, 1] + nrm[:, 1] * u)


def road_piece(mesh: pf.Mesh, rec, recs, grid):
    p, nrm, s = pf.frames(pf.resample(rec["pts"], STATION_STEP))
    if p is None:
        return 0
    hw = rec["width_m"] / 2
    lift = LIFT.get(rec["cls"], 0.14)
    cls = rec["cls"]
    conc, asph, paving = _si("concrete"), _si("asphalt"), _si("path")
    gref = _ground_ref(grid, p, nrm)
    if rec.get("approach"):
        z = p[:, 2] + lift                      # approach profile already carried in the record z
        prof, mats = pf.fill_profile(hw, conc, asph)
        refs = {"d": z, "gb": lambda u: np.minimum(gref(u), z)}
        pf.sweep(mesh, p, nrm, prof, mats, refs, caps=False)
        return len(p)
    zc = np.maximum(p[:, 2], grid.at(p[:, 0], p[:, 1]))
    if cls == "rail":
        zl = zr = zc
    else:
        zl = np.maximum(gref(hw), zc - 0.6)
        zr = np.maximum(gref(-hw), zc - 0.6)
    zl, zr, zcm = zl + lift, zr + lift, (zl + zr) / 2 + lift if cls != "rail" else zc + lift
    road = pf.lin_ref(zl, zcm, zr, hw)
    refs = {"c": road, "d": zcm, "gb": lambda u: np.minimum(gref(u), road(u))}
    if cls == "street":
        on_l = ~(inside_other_road(p[:, :2] + nrm * (hw + 0.15), rec, recs)
                 | inside_other_road(p[:, :2] + nrm * (hw + 1.0), rec, recs))
        on_r = ~(inside_other_road(p[:, :2] - nrm * (hw + 0.15), rec, recs)
                 | inside_other_road(p[:, :2] - nrm * (hw + 1.0), rec, recs))
        prof, mats = pf.street_profile(hw, conc, asph, paving, on_l, on_r)
    elif cls in ("highway", "highway_ramp", "ramp"):
        on_l = ~inside_other_road(p[:, :2] + nrm * (hw + 0.3), rec, recs)
        on_r = ~inside_other_road(p[:, :2] - nrm * (hw + 0.3), rec, recs)
        prof, mats = pf.highway_profile(hw, conc, asph, on_l, on_r)
    elif cls == "rail":
        return rail_track(mesh, rec, p, nrm, s, zcm, gref)
    else:
        prof, mats = pf.path_profile(hw, conc, paving)
    pf.sweep(mesh, p, nrm, prof, mats, refs)
    return len(p)


def rail_track(mesh: pf.Mesh, rec, p, nrm, s, zf, gref):
    """Ballast prism for all tracks, two rails per track, concrete sleepers every 0.65 m."""
    nt = pf.tracks(rec["width_m"])
    prof, mats = pf.ballast_profile(nt, _si("railbed"))
    pf.sweep(mesh, p, nrm, prof, mats, {"d": zf, "gb": lambda u: np.minimum(gref(u), zf)})
    steel, sleeper = _si("steel"), _si("sleeper")
    top = pf.BALLAST_H + 0.05
    centres = [(k - (nt - 1) / 2) * pf.TRACK_SPACING for k in range(nt)]
    for c in centres:
        for side in (-0.5, 0.5):
            pr = pf.rail_profile(c + side * pf.GAUGE_C, top)
            pf.sweep(mesh, p, nrm, pr, [steel] * (len(pr) - 1), {"d": zf}, caps=True)
    t2 = np.c_[nrm[:, 1], -nrm[:, 0]]
    n_sl = 0
    for k in np.arange(pf.SLEEPER_EVERY / 2, s[-1], pf.SLEEPER_EVERY):
        xy = np.c_[np.interp(k, s, p[:, 0]), np.interp(k, s, p[:, 1])][0]
        i = min(int(np.searchsorted(s, k)), len(p) - 1)
        z = float(np.interp(k, s, zf))
        for c in centres:
            pf.box(mesh, xy + nrm[i] * c, t2[i], pf.SLEEPER[1] / 2, pf.SLEEPER[0] / 2,
                   z + pf.BALLAST_H - 0.05, z + top, sleeper)
            n_sl += 1
    return n_sl


def bridge_deck(mesh: pf.Mesh, rec, grid):
    p, nrm, s = pf.frames(rec["pts"])
    if p is None:
        return {}
    conc, asph = _si("concrete"), _si("asphalt")
    hw = rec["width_m"] / 2
    top = p[:, 2] + 0.05
    prof, mats = pf.deck_profile(hw, conc, asph)
    pf.sweep(mesh, p, nrm, prof, mats, {"d": top}, closed=True, caps=True)
    bot = top - pf.DECK_DEPTH
    out = hw + pf.JERSEY_W
    box_half = max(out - pf.CANTILEVER - (pf.DECK_DEPTH - pf.FASCIA_DEPTH), 0.6)
    g = grid.at(p[:, 0], p[:, 1])
    t = np.c_[nrm[:, 1], -nrm[:, 0]]
    piers, abut, cols = 0, 0, 0
    for k in np.arange(PIER_EVERY / 2, s[-1] - PIER_EVERY / 4, PIER_EVERY):
        i = int(np.searchsorted(s, k))
        if not (0 < i < len(p) - 1) or bot[i] - 1.0 - g[i] < 2.0:
            continue
        # hammerhead cap under the box (chamfered underside), then columns on plinths
        cw = box_half + 0.6
        st = np.array([p[i, :2] - t[i] * 0.8, p[i, :2] + t[i] * 0.8])
        cap = [(-cw, -0.6, "d"), (-cw, 0.0, "d"), (cw, 0.0, "d"), (cw, -0.6, "d"), (cw - 0.4, -1.0, "d"),
               (-cw + 0.4, -1.0, "d")]
        pf.sweep(mesh, st, np.array([nrm[i], nrm[i]]), cap, [conc] * len(cap), {"d": np.full(2, bot[i])},
                 closed=True, caps=True)
        offs = [0.0] if hw * 2 < 8.0 else [-min(box_half * 0.6, 1.8), min(box_half * 0.6, 1.8)]
        for u in offs:
            c = p[i, :2] + nrm[i] * u
            gz = float(np.atleast_1d(grid.at(c[0], c[1]))[0])
            pf.prism(mesh, c, 0.65, gz - 1.0, bot[i] - 0.95, conc)
            pf.prism(mesh, c, 0.95, gz - 1.0, gz + 0.35, conc, top_chamfer=0.08)
            cols += 1
        piers += 1
    for i in (0, -1):
        if bot[i] - g[i] > 0.8:
            d = t[i] * (1.0 if i == 0 else -1.0)
            c = p[i, :2] + d * 1.5
            pf.box(mesh, c, t[i], 1.6, out, g[i] - 1.0, bot[i], conc)
            abut += 1
    return {"name": rec["name"], "length_m": round(float(s[-1]), 1), "piers": piers, "columns": cols,
            "abutments": abut, "deck_depth_m": pf.DECK_DEPTH, "parapet_h_m": pf.JERSEY_H,
            "deck_z_min": round(float(top.min()), 2), "deck_z_max": round(float(top.max()), 2)}


def wall_stations(wall, grid):
    """Wall stations every 2 m, walked so the exposed (low) side is on the left (+u), with the high/low ground
    beside it and a smoothed coping level (vanilla copings run in clean lines, not following every DEM bump)."""
    p2 = np.asarray(wall["pts"], float)[:, :2]
    if len(p2) < 2:
        return None
    r = pf.resample(p2, 2.0)
    p, nrm, s = pf.frames(np.c_[r, np.zeros(len(r))])
    if p is None:
        return None
    side = np.sign(np.sum(grid.at(*(p[:, :2] - nrm * 2.5).T) - grid.at(*(p[:, :2] + nrm * 2.5).T)))
    if side < 0:
        p, nrm, s = pf.frames(p[::-1])
    samples = [grid.at(*(p[:, :2] + nrm * k).T) for k in (-3, -1.5, 1.5, 3)]
    hi, lo = np.max(samples, axis=0), np.min(samples, axis=0)
    k = min(9, len(hi) | 1)
    pad = np.pad(hi + 0.9, k // 2, mode="edge")
    top = np.maximum(np.convolve(pad, np.ones(k) / k, mode="valid"), hi + 0.5)
    return {"p": p, "nrm": nrm, "s": s, "hi": hi, "lo": lo, "top": top}


def conform_terrain_to_walls(grid, walls):
    """Vanilla ground meets its structures. The bare-earth DEM smears a wall into a slope that pokes through the
    footing, so lower the ground on each wall's low side to just under the footing top for 2 m, blending back
    to the DEM over the next 3 m (only ever lowers). Returns the wall stations (built from the same numbers)."""
    stations, n_cells = [], 0
    xs, ys, z = grid.x, grid.y, grid.z
    for w in walls:
        st = wall_stations(w, grid)
        stations.append(st)
        if st is None:
            continue
        p, nrm = st["p"], st["nrm"]
        for i in range(len(p)):
            c = p[i, :2]
            t = np.array([nrm[i, 1], -nrm[i, 0]])
            i0, i1 = np.searchsorted(ys, c[1] - 6), np.searchsorted(ys, c[1] + 6)
            j0, j1 = np.searchsorted(xs, c[0] - 6), np.searchsorted(xs, c[0] + 6)
            if i1 <= i0 or j1 <= j0:
                continue
            X, Y = np.meshgrid(xs[j0:j1], ys[i0:i1])
            d = np.stack([X - c[0], Y - c[1]], -1)
            u, along = d @ nrm[i], d @ t
            band = (np.abs(along) <= 1.2) & (u > -0.2) & (u < 5.0)
            if not band.any():
                continue
            floor = st["lo"][i] + pf.FOOT_H - 0.05
            blk = z[i0:i1, j0:j1]
            f = np.clip((u - 2.0) / 3.0, 0.0, 1.0)
            target = floor + f * (blk - floor)
            new = np.where(band, np.minimum(blk, target), blk)
            n_cells += int((new < blk - 1e-6).sum())
            z[i0:i1, j0:j1] = new
    return stations, n_cells


def retaining_wall(mesh: pf.Mesh, st, wall, grid):
    if st is None:
        return None
    p, nrm, s, lo, top = st["p"], st["nrm"], st["s"], st["lo"], st["top"]
    batter = np.clip((top - pf.COPING_H - (lo + pf.FOOT_H)) / 12.0, 0.0, None)
    conc = _si("concrete")
    prof = pf.wall_profile(batter=batter)
    pf.sweep(mesh, p, nrm, prof, [conc] * (len(prof) - 1), {"top": top, "low": lo, "base": lo - pf.WALL_BURY},
             caps=True)
    pil = 0
    for k in np.arange(pf.PILASTER_EVERY / 2, s[-1] - 1.0, pf.PILASTER_EVERY):
        i = min(int(np.searchsorted(s, k)), len(p) - 1)
        if top[i] - pf.COPING_H - (lo[i] + pf.FOOT_H) < 1.2:
            continue
        t = np.array([nrm[i, 1], -nrm[i, 0]])
        seg = np.array([p[i, :2] - t * pf.PILASTER_W / 2, p[i, :2] + t * pf.PILASTER_W / 2])
        tw, b = pf.WALL_T / 2, float(batter[i])
        pr = [(tw + b - 0.05, pf.FOOT_H, "low"), (tw - 0.05, -pf.COPING_H, "top"),
              (tw + pf.PILASTER_OUT, -pf.COPING_H, "top"), (tw + b + pf.PILASTER_OUT, pf.FOOT_H, "low")]
        pf.sweep(mesh, seg, np.array([nrm[i], nrm[i]]), pr, [conc] * 3,
                 {"top": np.full(2, top[i]), "low": np.full(2, lo[i])}, caps=True)
        pil += 1
    return {"length_m": round(float(s[-1]), 1), "height_m": wall["height_m"], "pilasters": pil,
            "built_face_m": round(float(np.max(top - (lo + pf.FOOT_H))), 2)}


def _mesh_object(name, mesh: pf.Mesh, coll, mats):
    V, F, M = mesh.arrays()
    if not F:
        return None
    return mesh_object(name, V, F, coll, mats, M, smooth=False)


def build_infra(pkg, grid, coll, mats, wall_st):
    report = {"roads": {}, "bridges": [], "walls": []}
    recs = pkg["infra"]
    m = pf.Mesh()
    for rec in recs:
        if rec["elevated"] or rec["cls"] == "rail":
            continue
        ns = road_piece(m, rec, recs, grid)
        r = report["roads"].setdefault(rec["cls"], {"pieces": 0, "stations": 0, "approach_pieces": 0})
        r["pieces"] += 1
        r["stations"] += ns
        r["approach_pieces"] += int(bool(rec.get("approach")))
    _mesh_object("bx_rpt_infra_roads", m, coll, mats)
    m = pf.Mesh()
    rail = {"pieces": 0, "sleepers": 0, "tracks": []}
    for rec in recs:
        if rec["cls"] == "rail" and not rec["elevated"]:
            rail["pieces"] += 1
            rail["sleepers"] += road_piece(m, rec, recs, grid)
            rail["tracks"].append(pf.tracks(rec["width_m"]))
    report["rail"] = rail
    _mesh_object("bx_rpt_infra_rail", m, coll, mats)
    m = pf.Mesh()
    for rec in recs:
        if rec["elevated"]:
            report["bridges"].append(bridge_deck(m, rec, grid))
    _mesh_object("bx_rpt_infra_bridges", m, coll, mats)
    m = pf.Mesh()
    for st, w in zip(wall_st, pkg["retaining_walls"]):
        r = retaining_wall(m, st, w, grid)
        if r:
            report["walls"].append(r)
    _mesh_object("bx_rpt_infra_walls", m, coll, mats)
    return report


# ------------------------------------------------------------------------------------------------ vertex AO
def _hemisphere(n_rays):
    """Cosine-weighted directions about +Z (Fibonacci spiral)."""
    k = np.arange(n_rays) + 0.5
    r = np.sqrt(k / n_rays)
    a = k * np.pi * (3 - np.sqrt(5))
    return np.c_[r * np.cos(a), r * np.sin(a), np.sqrt(1 - r ** 2)]


def bake_vertex_ao(objs, n_rays=16, dist=4.0, strength=0.85):
    """Ray-cast ambient occlusion over all exported geometry, written to each object's 'Col' attribute (as GTA
    bakes it: R = B = natural ambient, G = 0 artificial, A = 255; the exporter writes the bytes)."""
    allv, polys, base = [], [], 0
    for ob in objs:
        me = ob.data
        co = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get("co", co)
        allv.append(co.reshape(-1, 3))
        polys += [tuple(base + i for i in pl.vertices) for pl in me.polygons]
        base += len(me.vertices)
    tree = BVHTree.FromPolygons([Vector(v) for v in np.concatenate(allv)], polys)
    H = _hemisphere(n_rays)
    stats = {}
    for ob, co in zip(objs, allv):
        me = ob.data
        nr = np.empty(len(me.vertices) * 3, np.float32)
        me.vertices.foreach_get("normal", nr)
        nr = nr.reshape(-1, 3)
        up = np.where(np.abs(nr[:, 2:3]) < 0.9, np.array([[0, 0, 1.0]]), np.array([[1.0, 0, 0]]))
        tx = np.cross(up, nr)
        tx /= np.maximum(np.linalg.norm(tx, axis=1, keepdims=True), 1e-9)
        ty = np.cross(nr, tx)
        ao = np.ones(len(co))
        for i in range(len(co)):
            o = Vector(co[i] + nr[i] * 0.03)
            hits = 0
            for h in H:
                d = tx[i] * h[0] + ty[i] * h[1] + nr[i] * h[2]
                if tree.ray_cast(o, Vector(d), dist)[0] is not None:
                    hits += 1
            ao[i] = 1.0 - strength * hits / n_rays
        attr = me.color_attributes.get("Col") or me.color_attributes.new("Col", "BYTE_COLOR", "POINT")
        attr.data.foreach_set("color", np.c_[ao, ao, ao, np.ones(len(ao))].astype(np.float32).ravel())
        stats[ob.name] = {"verts": len(co), "ao_mean": round(float(ao.mean()), 3),
                          "ao_p05": round(float(np.percentile(ao, 5)), 3)}
    return stats


# ------------------------------------------------------------------------------------------------ LoD2 + debug
def build_lod2(pkg, coll):
    mats = [material("clay_wall", (0.86, 0.85, 0.82)), material("clay_roof", (0.74, 0.73, 0.71))]
    n_b, n_f = 0, 0
    for bld in pkg["lod2"]:
        bm = bmesh.new()
        for kind, pts in bld["surfaces"]:
            ring = [tuple(q) for q in pts]
            if len(ring) > 1 and ring[0] == ring[-1]:
                ring = ring[:-1]
            if len(ring) < 3:
                continue
            vs = [bm.verts.new(q) for q in ring]
            try:
                f = bm.faces.new(vs)
                f.material_index = 1 if kind == "roof" else 0
                n_f += 1
            except ValueError:
                pass
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=0.01)
        bmesh.ops.triangulate(bm, faces=bm.faces[:])
        me = bpy.data.meshes.new(f"lod2_{bld['bin']}")
        bm.to_mesh(me)
        bm.free()
        for m in mats:
            me.materials.append(m)
        ob = bpy.data.objects.new(me.name, me)
        ob["bin"] = bld["bin"]
        coll.objects.link(ob)
        n_b += 1
    log(f"lod2 clay: {n_b} buildings, {n_f} surfaces")
    return {"buildings": n_b, "surfaces": n_f}


def build_debug(pkg, grid: Grid, coll):
    red = material("debug_zone_outline", (0.95, 0.10, 0.10))
    water = material("debug_water", (0.18, 0.36, 0.55), alpha=0.75)
    # zone outline: a 0.8 m wide red band 1.5 m over the ground
    o = np.asarray(pkg["zone_outline_mesh"], float)
    if np.allclose(o[0], o[-1]):
        o = o[:-1]
    o = np.r_[o, o[:1]]
    p, nrm = _frames(np.c_[o, np.zeros(len(o))])
    z = grid.at(p[:, 0], p[:, 1]) + 0.4
    b = Builder()
    b.strip(np.c_[p[:, :2] + nrm * 0.6, z], np.c_[p[:, :2] - nrm * 0.6, z], 0)
    b.object("debug_zone_outline", coll, [red])
    x0, y0, x1, y1 = pkg["aoi_bbox_mesh"]
    mesh_object("debug_water_plane", [(x0, y0, WATER_Z), (x1, y0, WATER_Z), (x1, y1, WATER_Z), (x0, y1, WATER_Z)],
                [(0, 1, 2, 3)], coll, [water])


def section_cut(pkg, mz, coll):
    """Brown cut face (built terrain profile down to -12 m) and blue water face in the plane of the section,
    plus labels at the crossings; all hidden except in render 02. Z of labels is pre-exaggerated."""
    y = pkg["section"]["y_mesh"] + 0.05
    x0, _y0, x1, _y1 = pkg["aoi_bbox_mesh"]
    xs = np.arange(x0 + 0.5, x1 - 0.5, 1.0)
    zt = mz.at(xs, np.full(len(xs), pkg["section"]["y_mesh"] + 0.5))
    earth = material("section_earth", (0.45, 0.33, 0.22))
    water = material("section_water", (0.25, 0.45, 0.70))
    ink = material("section_ink", (0.08, 0.08, 0.08))
    b = Builder()
    b.strip(np.c_[xs, np.full(len(xs), y), np.full(len(xs), -12.0)], np.c_[xs, np.full(len(xs), y), zt], 0, flip=True)
    wet = zt < WATER_Z
    if wet.any():
        zw = np.where(wet, WATER_Z, zt)
        b.strip(np.c_[xs, np.full(len(xs), y - 0.02), zt], np.c_[xs, np.full(len(xs), y - 0.02), zw], 1, flip=True)
    objs = [b.object("section_cut", coll, [earth, water])]
    labels, seen = [], set()
    for c in sorted(pkg["section"]["crossings"], key=lambda q: q["x_mesh"]):
        tag = {"highway": "expressway", "path": "greenway"}.get(c["cls"], c["cls"])
        if any(abs(c["x_mesh"] - q) < 18 for q in seen):
            continue
        seen.add(c["x_mesh"])
        labels.append((c["x_mesh"], c["z_m"], f"{tag} {c['z_m']:.1f}"))
    plaza = pkg["cameras"]["plaza_eye"]
    labels.append((plaza[0], plaza[2] - 1.7, f"plaza deck {plaza[2] - 1.7:.1f}"))
    if wet.any():
        labels.append((float(xs[wet].mean()), WATER_Z, f"river {WATER_Z:.1f}"))
    for i, (x, z, text) in enumerate(labels):
        td = bpy.data.curves.new(f"seclab_{i}", "FONT")
        td.body = text
        td.size = 8.0
        td.align_x = "CENTER"
        ob = bpy.data.objects.new(f"seclab_{i}", td)
        ob.data.materials.append(ink)
        coll.objects.link(ob)
        ob.rotation_euler = (math.radians(90), 0, 0)
        ob.location = (x, y - 0.02, z * SECTION_EXAG + 10 + 12 * (i % 2))  # just behind the clip plane
        # leader line
        lb = Builder()
        lb.box((x, y - 0.02), 0.35, 0.01, z, z + (9 + 12 * (i % 2)) / SECTION_EXAG, 0)  # exaggerated at render
        lo = lb.object(f"seclead_{i}", coll, [ink])
        objs += [ob, lo]
    for ob in objs:
        ob.hide_render = True
    return objs


# ------------------------------------------------------------------------------------------------ cameras/render
def look_at(ob, target):
    d = Vector(target) - ob.location
    ob.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()


def camera(name, loc, *, target=None, rot=None, ortho=None, lens=24.0, clip=(0.1, 3000.0)):
    cd = bpy.data.cameras.new(name)
    if ortho:
        cd.type = "ORTHO"
        cd.ortho_scale = ortho
    else:
        cd.lens = lens
    cd.clip_start, cd.clip_end = clip
    ob = bpy.data.objects.new(name, cd)
    bpy.context.scene.collection.objects.link(ob)
    ob.location = loc
    if rot is not None:
        ob.rotation_euler = rot
    elif target is not None:
        look_at(ob, target)
    return ob


def caption(cam, lines, coll, *, size=0.022, color=(0.05, 0.05, 0.05)):
    """Screen-fixed caption at the top-left of the frame, parented to the camera."""
    m = material(f"caption_{cam.name}", color)
    cd = cam.data
    sc = bpy.context.scene
    aspect = sc.render.resolution_x / sc.render.resolution_y
    if cd.type == "ORTHO":
        dist = cd.clip_start + 1.0
        w = cd.ortho_scale
    else:
        dist = 1.0
        w = 2 * dist * math.tan(math.atan(18.0 / cd.lens))  # sensor width 36 mm
    h = w / aspect
    td = bpy.data.curves.new(f"cap_{cam.name}", "FONT")
    td.body = "\n".join(lines)
    td.size = w * size
    td.align_y = "TOP"
    ob = bpy.data.objects.new(f"cap_{cam.name}", td)
    ob.data.materials.append(m)
    coll.objects.link(ob)
    ob.parent = cam
    ob.location = (-w / 2 + w * 0.015, h / 2 - w * 0.015, -dist)
    ob.hide_render = True
    return ob


SECTION_EXAG = 2.0


def set_engine(sc, engine):
    if not sc.world:
        sc.world = bpy.data.worlds.new("world")
    sc.world.color = (0.93, 0.93, 0.91)
    sc.render.film_transparent = False
    if engine == "workbench":
        sc.render.engine = "BLENDER_WORKBENCH"
        sh = sc.display.shading
        sh.light = "STUDIO"
        sh.show_shadows = True
        sh.shadow_intensity = 0.35
        sh.show_cavity = True
        sh.cavity_type = "WORLD"
        sh.cavity_ridge_factor = 0.6
        sh.cavity_valley_factor = 1.0
        sc.display.render_aa = "8"
    else:
        sc.render.engine = "CYCLES"
        sc.cycles.samples = 32
        sc.cycles.use_denoising = True
        try:
            sc.cycles.denoiser = "OPENIMAGEDENOISE"
        except TypeError:
            pass
        sc.cycles.device = "CPU"
        if not sc.world:
            sc.world = bpy.data.worlds.new("world")
        sc.world.use_nodes = True
        bg = sc.world.node_tree.nodes.get("Background")
        if bg:
            bg.inputs["Color"].default_value = (0.75, 0.82, 0.92, 1)
            bg.inputs["Strength"].default_value = 0.8
        if "sun" not in bpy.data.objects:
            sd = bpy.data.lights.new("sun", "SUN")
            sd.energy = 3.5
            so = bpy.data.objects.new("sun", sd)
            sc.collection.objects.link(so)
            so.rotation_euler = (math.radians(50), 0, math.radians(35))


def render_still(sc, cam, path, *, color_type="MATERIAL", captions=()):
    sc.camera = cam
    sc.display.shading.color_type = color_type
    for c in captions:
        c.hide_render = False
    sc.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    for c in captions:
        c.hide_render = True
    return path.exists()


def renders(pkg, grid: Grid, colls, report):
    sc = bpy.context.scene
    sc.render.resolution_x, sc.render.resolution_y = 1920, 1080
    sc.render.resolution_percentage = 100
    sc.render.image_settings.file_format = "PNG"
    sc.view_settings.view_transform = "Standard"
    rdir = OUT / "renders"
    rdir.mkdir(parents=True, exist_ok=True)
    x0, y0, x1, y1 = pkg["aoi_bbox_mesh"]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    dbg = colls["debug"]
    clay = colls["lod2"]
    terr = bpy.data.objects["bx_rpt_terrain"]
    sec_y = pkg["section"]["y_mesh"]
    park, plaza = pkg["cameras"]["park_eye"], pkg["cameras"]["plaza_eye"]

    ortho01 = max(x1 - x0, (y1 - y0) * 16 / 9) * 1.02   # AOI on the right half, captions on the left
    cams = {
        "01_bx_rpt_topdown_dem_roads": camera("cam_topdown", (x1 + 0.01 * ortho01 - ortho01 / 2, cy, 400),
                                              rot=(0, 0, 0), ortho=ortho01, clip=(1, 1000)),
        "02_bx_rpt_ew_bluff_section": camera("cam_section", (cx, sec_y - 400, -15 + (x1 - x0) * 1.04 * 9 / 32),
                                             rot=(math.radians(90), 0, 0), ortho=(x1 - x0) * 1.04, clip=(399.9, 520)),
        "03_bx_rpt_clay_from_park": camera("cam_park", tuple(park),  # package eye z already includes 1.7 m
                                           target=pkg["cameras"].get("park_target", plaza), lens=20),
        "04_bx_rpt_clay_from_plaza": camera("cam_plaza", tuple(plaza),
                                            target=(plaza[0] - 220, plaza[1], 2.0), lens=20),
    }
    caps = {
        "01_bx_rpt_topdown_dem_roads": ["bx_rpt phase 0  top-down",
                                        "built terrain (hypsometric, NAVD88)", "+ LION roads, decks, walls", "",
                                        "blue  water (0.6 m plane)", "green  1-8 m", "tan  20 m", "brown  35 m",
                                        "white  55 m", "",
                                        "dark grey  roads and decks", "light tan  paths", "rust  rail bed",
                                        "pale  retaining walls", "red  zone outline", "", "AOI = zone + 100 m buffer",
                                        f"{x1 - x0:.0f} x {y1 - y0:.0f} m, north up"],
        "02_bx_rpt_ew_bluff_section": [f"bx_rpt phase 0  east-west section at mesh y = {sec_y:.0f} m (looking north)",
                                       "2x vertical   brown = cut through the built terrain   blue = river 0.6 m",
                                       "grey = LoD2 clay in the 120 m slab behind the cut",
                                       "labels: class and NAVD88 metres where the section crosses it"],
        "03_bx_rpt_clay_from_park": ["bx_rpt phase 0  eye 1.7 m on the waterfront esplanade, looking north-east "
                                     "at the towers and the bluff"],
        "04_bx_rpt_clay_from_plaza": ["bx_rpt phase 0  eye 1.7 m on the plaza deck, looking west to the river"],
    }
    cap_obs = {k: caption(cams[k], caps[k], dbg, size=0.016 if k.startswith("01") else 0.022) for k in cams}
    section_objs = section_cut(pkg, grid, dbg)
    order = ["workbench", "cycles"] if ENGINE == "auto" else [ENGINE]
    used = None
    results = {}
    for eng in order:
        try:
            set_engine(sc, eng)
            for name, cam in cams.items():
                path = rdir / f"{name}.png"
                ct = "MATERIAL"
                hidden = []
                exag = None
                if name.startswith("01"):
                    ct = "VERTEX"
                    terr.data.color_attributes.active_color = terr.data.color_attributes["hyp"]
                    for ob in clay.objects:
                        ob.hide_render = True
                        hidden.append(ob)
                else:
                    terr.data.color_attributes.active_color = terr.data.color_attributes["Col"]
                for ob in section_objs:
                    ob.hide_render = not name.startswith("02")
                if name.startswith("02"):
                    exag = bpy.data.objects.new("section_exag", None)
                    sc.collection.objects.link(exag)
                    for ob in list(sc.objects):
                        if ob.type == "MESH" and ob.parent is None:
                            ob.parent = exag
                    exag.scale = (1, 1, SECTION_EXAG)
                if ct == "VERTEX" and eng == "cycles":
                    ct = "MATERIAL"
                ok = render_still(sc, cam, path, color_type=ct, captions=[cap_obs[name]])
                for ob in hidden:
                    ob.hide_render = False
                if exag is not None:
                    for ob in list(exag.children):
                        mw = ob.matrix_world.copy()
                        ob.parent = None
                        ob.matrix_world = mw
                        ob.scale = (1, 1, 1)
                    bpy.data.objects.remove(exag)
                if not ok:
                    raise RuntimeError(f"render produced no file: {path}")
                results[name] = {"path": str(path), "bytes": path.stat().st_size}
                log(f"render {eng}: {path.name} ({path.stat().st_size // 1024} KB)")
            used = eng
            break
        except Exception as exc:  # noqa: BLE001 - fall back to Cycles when Workbench has no GPU context
            log(f"render with {eng} failed: {exc!r}")
            results = {}
    report["render"] = {"engine": used, "files": results}


# ------------------------------------------------------------------------------------------------ export dump
def export_dump(colls):
    """Triangulated, world-space mesh data of every exported object for the CodeWalker XML writer."""
    arrays, index = {}, []
    dg = bpy.context.evaluated_depsgraph_get()
    for key in ("terrain", "infra"):
        for ob in colls[key].objects:
            if ob.type != "MESH":
                continue
            me = bpy.data.meshes.new_from_object(ob.evaluated_get(dg))
            me.transform(ob.matrix_world)
            bm = bmesh.new()
            bm.from_mesh(me)
            bmesh.ops.triangulate(bm, faces=bm.faces[:])
            bm.to_mesh(me)
            bm.free()
            nv, nt = len(me.vertices), len(me.polygons)
            V = np.empty(nv * 3, np.float32)
            me.vertices.foreach_get("co", V)
            T = np.empty(nt * 3, np.int32)
            me.polygons.foreach_get("vertices", T)
            fm = np.empty(nt, np.int32)
            me.polygons.foreach_get("material_index", fm)
            smooth = np.empty(nt, bool)
            me.polygons.foreach_get("use_smooth", smooth)
            slot = [SURF_NAMES.index(m.name) if m and m.name in SURF else 0 for m in me.materials]
            tag = ob.name
            arrays[f"{tag}__V"] = V.reshape(-1, 3)
            arrays[f"{tag}__T"] = T.reshape(-1, 3)
            arrays[f"{tag}__M"] = np.asarray(slot, np.int32)[fm] if slot else np.zeros(nt, np.int32)
            ca = me.color_attributes.get("Col")
            if ca is not None and ca.domain == "POINT" and len(ca.data) == nv:
                C = np.empty(nv * 4, np.float32)
                ca.data.foreach_get("color", C)
                arrays[f"{tag}__C"] = C.reshape(-1, 4)[:, 0].astype(np.float32)   # vertex AO 0..1
            index.append({"name": tag, "collection": colls[key].name, "verts": nv, "tris": nt,
                          "smooth": bool(smooth.all())})
            bpy.data.meshes.remove(me)
    np.savez_compressed(OUT / "bx_rpt_export_meshes.npz", **arrays)
    doc = {"frame": "mesh (metres, origin = mesh_origin_layout_m), Z NAVD88", "surfaces": SURF_NAMES,
           "surface_collision": {k: v[1] for k, v in SURF.items()}, "objects": index}
    (OUT / "bx_rpt_export_meshes.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")
    log(f"export dump: {len(index)} objects, {sum(o['tris'] for o in index)} tris")
    return doc


# ------------------------------------------------------------------------------------------------ main
def main():
    pkg = json.loads((OUT / "bx_rpt_scene_package.json").read_text(encoding="utf-8"))
    g = np.load(OUT / "bx_rpt_terrain_grid.npz")
    z, n_water = carve_river(g["z"].astype(np.float64))
    grid = Grid(g["x"], g["y"], z)
    wall_st, n_conformed = conform_terrain_to_walls(grid, pkg["retaining_walls"])
    log(f"terrain conformed to {len(pkg['retaining_walls'])} walls: {n_conformed} cells lowered to the footings")
    log(f"package: {len(pkg['infra'])} infra lines, {len(pkg['lod2'])} LoD2 buildings; grid {z.shape}, "
        f"{n_water} river cells carved to a bed of {RIVER_BED_Z} m")
    sc = reset_scene()
    colls = {"terrain": collection("bx_rpt_terrain", True), "infra": collection("bx_rpt_infra", True),
             "lod2": collection("bx_rpt_lod2_clearance", False), "debug": collection("bx_rpt_debug", False)}
    surf_mats = [material(n, rgb, collision=cm) for n, (rgb, cm) in SURF.items()]
    report = {"zone": pkg["zone_id"], "frames": pkg["frames"], "blender": bpy.app.version_string,
              "river_cells_carved": n_water, "river_bed_z_m": RIVER_BED_Z}
    _terr, report["terrain"] = build_terrain(grid, colls["terrain"], [surf_mats[0], surf_mats[1]])
    mz = MeshZ(_terr, grid)  # drape infra on the built (decimated) terrain, not the raw DEM
    report["terrain"]["cells_conformed_to_walls"] = n_conformed
    report["infra"] = build_infra(pkg, mz, colls["infra"], surf_mats, wall_st)
    report["lod2"] = build_lod2(pkg, colls["lod2"])
    build_debug(pkg, mz, colls["debug"])
    for c in colls.values():
        report.setdefault("collections", {})[c.name] = {
            "objects": len(c.objects), "export": bool(c["cw_export"]),
            "tris": sum(sum(max(0, len(p.vertices) - 2) for p in o.data.polygons) for o in c.objects if o.type == "MESH")}
    exported = [o for k in ("terrain", "infra") for o in colls[k].objects if o.type == "MESH"]
    report["vertex_ao"] = bake_vertex_ao(exported)
    log(f"vertex AO baked on {sum(v['verts'] for v in report['vertex_ao'].values())} verts")
    report["export_dump"] = export_dump(colls)
    if DO_RENDER:
        renders(pkg, mz, colls, report)
    blend = OUT / "bx_rpt_phase0.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend), compress=True)
    report["blend"] = {"path": str(blend), "bytes": blend.stat().st_size}
    report["log"] = LOG
    (OUT / "bx_rpt_blender_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    log(f"saved {blend} ({blend.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
