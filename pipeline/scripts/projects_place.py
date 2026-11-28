"""Place each chosen housing project as a real chunk of its towers: one city block, or two for
the biggest developments. Usage: projects_place.py <input dir> <output dir>"""
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shapely.affinity import translate
from shapely.geometry import LineString, Polygon
from shapely.ops import unary_union
from shapely.prepared import prep
from shapely.strtree import STRtree

from common import DL_OSM, PITCH, WORK, from_uv, to_uv, to_xy

SRC, DST = Path(sys.argv[1]), Path(sys.argv[2])
DST.mkdir(parents=True, exist_ok=True)
rd = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))  # noqa: E731

tiles = rd(WORK / "tiles_v6.json")
from shapely.geometry import shape  # noqa: E402
land = shape(rd(WORK / "land_game_v6.geojson")).buffer(0)
base = rd(SRC / "city-base.json")
blds = rd(SRC / "city-buildings.json")
streets = rd(SRC / "city-streets.json")
projects = rd(WORK / "projects_chosen.json")
cells = {(t["i"], t["j"]): t for t in tiles}
tile_rc = [(t["rc"][0], t["rc"][1]) for t in tiles]


def num(v):
    m = re.match(r"\s*([0-9]+(?:\.[0-9]+)?)", str(v)) if v is not None else None
    return float(m.group(1)) if m else None


def bheight(t):
    h = num(t.get("height"))
    if h is None and num(t.get("building:levels")) is not None:
        h = num(t.get("building:levels")) * 3.0 + 1.5
    return max(4.0, min(h or 14.0, 120.0))


def rect(cu, cv, hu, hv):
    return Polygon([from_uv(cu + a * hu, cv + b * hv) for a, b in [(-1, -1), (1, -1), (1, 1), (-1, 1)]])


def flat(poly):
    out = []
    for x, y in list(poly.exterior.coords)[:-1]:
        out += [round(x, 1), round(y, 1)]
    return out


def poly_of(c):
    return Polygon(list(zip(c[0::2], c[1::2])))


def snap_xy(rx, ry):
    best = min(range(len(tiles)), key=lambda i: (tile_rc[i][0] - rx) ** 2 + (tile_rc[i][1] - ry) ** 2)
    t = tiles[best]
    du, dv = to_uv(rx - t["rc"][0], ry - t["rc"][1])
    lim = PITCH / 2 - 4
    du, dv = max(-lim, min(lim, du)), max(-lim, min(lim, dv))
    cu, cv = to_uv(*t["gc"])
    return from_uv(cu + du, cv + dv)


# OSM buildings around the projects
seen, rpolys, rh = set(), [], []
for f in sorted(DL_OSM.glob("proj_b_*.json")):
    for el in rd(f).get("elements", []):
        if el.get("type") != "way" or el["id"] in seen:
            continue
        seen.add(el["id"])
        c = [to_xy(p["lat"], p["lon"]) for p in el.get("geometry", []) if p]
        if len(c) < 4:
            continue
        q = Polygon(c).buffer(0)
        if q.geom_type == "Polygon" and q.area >= 25:
            rpolys.append(q)
            rh.append(bheight(el.get("tags", {})))
rtree = STRtree(rpolys)
print("project-area buildings loaded", len(rpolys))

# things a project must not land on
obst = []
for r in base:
    if r["k"] in ("pad", "plaza"):
        obst.append(poly_of(r["o"]))
    elif r["k"] == "xway":
        obst.append(LineString(list(zip(r["c"][0::2], r["c"][1::2]))).buffer(13))
    elif r["k"] == "lm":
        obst.append(poly_of(r["o"]).buffer(4))
obstacle = unary_union(obst)

used, chunks, new_blds, recs_out, failed = set(), [], [], [], []
HALF = (PITCH - 8) / 2
for p in projects:
    P = unary_union([Polygon([to_xy(la, lo) for la, lo in ring]).buffer(0) for ring in p["rings"]])
    inside = [i for i in rtree.query(P) if P.contains(rpolys[i].representative_point())]
    if not inside:
        failed.append((p["name"], "no buildings in data"))
        continue
    two = P.area >= 110000
    pu, pv = to_uv(P.centroid.x, P.centroid.y)
    best = None
    for orient in (("u", "v") if two else ("u",)):
        hu = (PITCH - 4) if (two and orient == "u") else HALF
        hv = (PITCH - 4) if (two and orient == "v") else HALF
        for du in range(-220, 221, 20):
            for dv in range(-220, 221, 20):
                crop = prep(rect(pu + du, pv + dv, hu, hv))
                score = sum(rpolys[i].area for i in inside if crop.contains(rpolys[i].representative_point()))
                if best is None or score > best[0]:
                    best = (score, pu + du, pv + dv, hu, hv, orient)
    score, cu_r, cv_r, hu, hv, orient = best
    crop_real = rect(cu_r, cv_r, hu, hv)
    gx, gy = snap_xy(*from_uv(cu_r, cv_r))
    gu, gv = to_uv(gx, gy)
    ci, cj = round(gu / PITCH), round(gv / PITCH)
    ring = sorted({(ci + a, cj + b) for a in range(-3, 4) for b in range(-3, 4)}, key=lambda k: math.hypot(k[0] - ci, k[1] - cj))
    placed = None
    for i0, j0 in ring:
        group = [(i0, j0)] + ([(i0 + 1, j0)] if two and orient == "u" else [(i0, j0 + 1)] if two else [])
        if any(g not in cells or g in used for g in group):
            continue
        tu = sum(g[0] for g in group) / len(group) * PITCH
        tv = sum(g[1] for g in group) / len(group) * PITCH
        chunk = rect(tu, tv, hu, hv)
        if chunk.intersection(land).area < 0.75 * chunk.area or chunk.intersects(obstacle):
            continue
        placed = (group, tu, tv, chunk)
        break
    if placed is None:
        failed.append((p["name"], "no free block nearby"))
        continue
    group, tu, tv, chunk = placed
    used.update(group)
    tx, ty = from_uv(tu, tv)
    rx, ry = from_uv(cu_r, cv_r)
    dx, dy = tx - rx, ty - ry
    chunks.append(chunk)
    nb = 0
    for i in inside:
        q = rpolys[i].intersection(crop_real)
        if q.is_empty:
            continue
        q = q if q.geom_type == "Polygon" else max(q.geoms, key=lambda z: z.area)
        if q.area < 20:
            continue
        new_blds.append([round(rh[i], 1), 5] + flat(translate(q, dx, dy).intersection(chunk).simplify(0.3)))
        nb += 1
    recs_out.append({"k": "proj", "n": p["name"], "boro": p["boro"], "o": flat(chunk), "x": round(tx, 1), "y": round(ty, 1), "b": nb})
    recs_out.append({"k": "poi", "t": "projects", "n": p["name"], "x": round(tx, 1), "y": round(ty, 1)})
    print(f"{p['boro']:9s} {p['name']:22s} blocks={len(group)} towers={nb:3d} max h={max([rh[i] for i in inside]):5.1f}")

print("placed", sum(1 for r in recs_out if r["k"] == "proj"), "failed", failed)
cover = unary_union(chunks).buffer(1.5)
cprep = prep(cover)
keep = [b for b in blds if not cprep.intersects(poly_of(b[2:]))]
keep_st = [s for s in streets if not cprep.intersects(LineString(list(zip(s[1::2], s[2::2]))))]
out_base = []
for r in base:
    if r["k"] == "poi" and r.get("t") == "projects":
        continue
    if r["k"] == "seam":
        ln = LineString([(r["c"][0], r["c"][1]), (r["c"][2], r["c"][3])]).difference(cover)
        for part in (ln.geoms if hasattr(ln, "geoms") else [ln]):
            if part.geom_type == "LineString" and part.length > 5:
                (x0, y0), (x1, y1) = part.coords[0], part.coords[-1]
                out_base.append({"k": "seam", "c": [round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)]})
        continue
    out_base.append(r)
meta = out_base[0]
meta["projects"] = sum(1 for r in recs_out if r["k"] == "proj")
meta["buildings"] = len(keep) + len(new_blds)
meta["projCleared"] = len(blds) - len(keep)
meta["pois"] = sum(1 for r in out_base if r["k"] == "poi") + meta["projects"]
recs = out_base + recs_out
with open(DST / "city-base.json", "w", encoding="utf-8") as fh:
    fh.write("[\n" + ",\n".join(json.dumps(r, separators=(",", ":")) for r in recs) + "\n]\n")
with open(DST / "city-buildings.json", "w", encoding="utf-8") as fh:
    fh.write("[\n" + ",\n".join(json.dumps(b, separators=(",", ":")) for b in keep + new_blds) + "\n]\n")
with open(DST / "city-streets.json", "w", encoding="utf-8") as fh:
    fh.write("[\n" + ",\n".join(json.dumps(s, separators=(",", ":")) for s in keep_st) + "\n]\n")
print({k: meta[k] for k in ("projects", "buildings", "projCleared", "pois")})
