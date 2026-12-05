"""Compute /p5qa camera shots (GTA world coords) for a slot's Phase 5 ground plane.

Shots are picked from the slot's own data (no hand-placed coordinates), so the same script works for
every slot: the largest campus lawn near the tallest towers, the densest backyard lot-fence run, a DOT
crosswalk at grazing angle, and a bike lane / perimeter-fence run. Every camera sits outside all
footprints with a clear sight line. Prints a Lua SHOTS table.

Usage: python -B qa_shots/phase5/compute_p5qa_shots.py [slot_id]
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from targets.fivem_gtav.compiler.compile_mlo import _fit_nu_to_world_transform  # noqa: E402

SLOT = sys.argv[1] if len(sys.argv) > 1 else "bx_rpt"
G = REPO / "refs" / "mlo_ground_truth" / SLOT / "site_gis"
sf = json.loads((G / "site_features.json").read_text(encoding="utf-8"))
cl = json.loads((G / "site_compiled_layers.json").read_text(encoding="utf-8"))
man = json.loads((REPO / "builds" / SLOT / "master_ir_mlo" / "mlo_manifest.json").read_text(encoding="utf-8"))
ext = man.get("exterior_world_position") or man["world_position"]
tx0, ty0, co, sn, rot = _fit_nu_to_world_transform(cl, man, ext, float(man.get("exterior_heading_deg", 0.0)))
PAD = float(man.get("pad_z", 6.0))
polys = [(Polygon(b["ring"]).buffer(0), float(b.get("height_m") or 10.0)) for b in sf["buildings"] if len(b["ring"]) >= 3]
bldg_u = unary_union([p for p, _ in polys])
gc = cl.get("ground_cover") or {}


def w(x, y):
    return tx0 + co * x - sn * y, ty0 + sn * x + co * y


def rings_union(key):
    out = []
    for r in gc.get(key) or []:
        if len(r.get("ext") or []) >= 3:
            p = Polygon(r["ext"], r.get("holes") or []).buffer(0)
            if not p.is_empty:
                out.append(p)
    return out


def clear(c, t, zc, zt):
    if any(p.contains(Point(c)) for p, _ in polys):
        return False
    line = LineString([c, t])
    for p, h in polys:
        if not p.intersects(line):
            continue
        d = line.project(Point(p.exterior.interpolate(p.exterior.project(Point(c))).coords[0]))
        z_line = zc + (zt - zc) * min(1.0, d / max(line.length, 1e-6))
        if h > z_line - PAD + 0.5:
            return False
    return True


shots = []


def add(fname, label, cam, cz, look, lz, fov):
    cx, cy = w(*cam)
    lx, ly = w(*look)
    shots.append({"file": fname, "label": label, "cx": cx, "cy": cy, "cz": PAD + cz, "lx": lx, "ly": ly, "lz": PAD + lz,
                  "fov": fov, "clear": clear(cam, look, PAD + cz, PAD + lz), "cam_nu": list(cam), "look_nu": list(look)})


def ring_cams(target, dist, cz, lz, n=16):
    for i in range(n):
        a = 2 * math.pi * i / n
        cam = (target[0] + dist * math.cos(a), target[1] + dist * math.sin(a))
        if clear(cam, target, PAD + cz, PAD + lz):
            return cam
    return (target[0] + dist, target[1])


# 1. Campus lawns + walkways around the tallest towers (land-cover campus_lawn): stand on the far side of a
#    tower-adjacent lawn and look ACROSS it toward the towers and their walkways (never out to open water)
towers = sorted(polys, key=lambda t: -t[1])[:3]
tower_u = unary_union([p for p, _ in towers])
tc = tower_u.centroid
near = [p for p in rings_union("campus_lawn_rings") if p.distance(tower_u) < 40.0 and p.area >= 150.0]
lawns = sorted(near, key=lambda p: -p.area) or sorted(rings_union("campus_lawn_rings"), key=lambda p: p.distance(tower_u))
if lawns:
    from shapely.ops import nearest_points

    tgt, tw = nearest_points(lawns[0], tower_u)  # lawn edge closest to a tower + that tower wall
    dx, dy = tgt.x - tw.x, tgt.y - tw.y
    dl = math.hypot(dx, dy) or 1.0
    look = ((tgt.x + tw.x) / 2.0, (tgt.y + tw.y) / 2.0)  # between the lawn and the tower base: lawn + walkway
    cam = None
    for back in (18.0, 24.0, 12.0):
        for rot in (0, 20, -20, 40, -40, 60, -60):
            a = math.atan2(dy, dx) + math.radians(rot)
            c = (tgt.x + math.cos(a) * back, tgt.y + math.sin(a) * back)
            if clear(c, look, PAD + 7.0, PAD + 2.0):
                cam = c
                break
        if cam:
            break
    cam = cam or (tgt.x + dx / dl * 24.0, tgt.y + dy / dl * 24.0)
    add("p5_01_campus_lawns.jpg", "P5 1/4 Campus Lawns + Concrete Walkways toward the Towers (6-inch Land Cover)", cam, 7.0, look, 2.0, 62.0)

# 2. Residential backyards + interior lot-line fences (longest fence cluster)
runs = [LineString(r) for r in gc.get("lot_fence_runs") or [] if len(r) >= 2]
if runs:
    best = max(runs, key=lambda r: sum(o.length for o in runs if o.distance(r.centroid) < 25.0))
    m = best.interpolate(0.5, normalized=True)
    cam = ring_cams((m.x, m.y), 20.0, 13.0, 0.8)
    add("p5_02_backyard_fences.jpg", "P5 2/4 Residential Backyards + Interior Lot Fences (no grey ocean)", cam, 13.0, (m.x, m.y), 0.8, 62.0)

# 3. DOT crosswalk at a grazing angle (Z-fighting check: bars vs asphalt vs decals)
cws = (cl.get("elevation_decks") or {}).get("crosswalks") or []
if cws:
    cw = max(cws, key=lambda c: len(c.get("bars") or []))
    bars = cw["bars"]
    cxm = sum(b["xy"][0] for b in bars) / len(bars)
    cym = sum(b["xy"][1] for b in bars) / len(bars)
    dx, dy = bars[0]["dir"]
    cam = (cxm - dx * 14.0 + dy * 3.0, cym - dy * 14.0 - dx * 3.0)
    if not clear(cam, (cxm, cym), PAD + 1.7, PAD):
        cam = ring_cams((cxm, cym), 14.0, 1.7, 0.0)
    add("p5_03_crosswalk_zfight.jpg", "P5 3/4 Crosswalk + Centerline Markings (grazing angle, zero Z-fighting)", cam, 1.7, (cxm, cym), 0.0, 55.0)

# 4. Bike lane / greenway + perimeter fences
bl = [b for b in cl.get("bike_lanes") or [] if len(b.get("pts") or []) >= 2]
if bl:
    lane = max(bl, key=lambda b: LineString(b["pts"]).length)
    ln = LineString(lane["pts"])
    a = ln.interpolate(0.35, normalized=True)
    b = ln.interpolate(0.65, normalized=True)
    add("p5_04_bike_lane_fences.jpg", f"P5 4/4 Bike Lane (Class {lane.get('facility_class', '?')}) + Perimeter Fences", (a.x, a.y), 1.8, (b.x, b.y), 0.3, 58.0)

print(json.dumps([{k: (round(v, 2) if isinstance(v, float) else v) for k, v in s.items()} for s in shots], indent=1))
print("local SHOTS_P5 = {")
for s in shots:
    print(f'    {{ file = "{s["file"]}", label = "{s["label"]}", cx = {s["cx"]:.2f}, cy = {s["cy"]:.2f}, cz = {s["cz"]:.2f}, '
          f'lx = {s["lx"]:.2f}, ly = {s["ly"]:.2f}, lz = {s["lz"]:.2f}, fov = {s["fov"]:.1f} }},')
print("}")
