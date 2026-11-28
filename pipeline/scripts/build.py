"""Assemble the compressed city: copy each real 120 m sample into its game block."""
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from shapely.affinity import scale as sscale, translate
from shapely.geometry import LineString, MultiLineString, Polygon, mapping, shape
from shapely.ops import linemerge, polygonize, unary_union
from shapely.strtree import STRtree

from common import (DL_OSM, PITCH, SCALE, WINDOW, WORK, from_uv, to_ll, to_uv,
                    to_xy)

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)

tiles = json.loads((WORK / "tiles.json").read_text(encoding="utf-8"))
land_game = shape(json.loads((WORK / "land_game.geojson").read_text(encoding="utf-8"))).buffer(0)
land_real = shape(json.loads((WORK / "land_real.geojson").read_text(encoding="utf-8"))).buffer(0)


def rot_square(cu, cv, half):
    return Polygon([from_uv(cu + du * half, cv + dv * half)
                    for du, dv in [(-1, -1), (1, -1), (1, 1), (-1, 1)]])


def way_coords(el):
    return [to_xy(p["lat"], p["lon"]) for p in el.get("geometry", []) if p]


def num(v):
    if v is None:
        return None
    m = re.match(r"\s*([0-9]+(?:\.[0-9]+)?)", str(v))
    if not m:
        return None
    x = float(m.group(1))
    if "ft" in str(v) or "'" in str(v):
        x *= 0.3048
    return x


RES = {"house", "residential", "apartments", "terrace", "detached", "semidetached_house", "dormitory"}
COM = {"commercial", "office", "retail", "hotel", "supermarket", "parking"}
IND = {"industrial", "warehouse", "garage", "garages", "service", "shed", "manufacture"}
CIV = {"school", "church", "hospital", "university", "college", "public", "civic", "government",
       "train_station", "transportation", "cathedral", "synagogue", "mosque", "museum", "stadium", "fire_station"}


def btype(t):
    b = t.get("building", "yes")
    if b in RES:
        return 0
    if b in COM:
        return 1
    if b in IND:
        return 2
    if b in CIV:
        return 3
    return 4


def bheight(t):
    h = num(t.get("height"))
    if h is None:
        lv = num(t.get("building:levels"))
        if lv is not None:
            h = lv * 3.3 + 1.5
    if h is None:
        h = 8.0 if t.get("building") in {"house", "detached", "garage", "shed"} else 12.0
    return max(3.0, min(h, 560.0))


# ---------- buildings ----------
bpolys, bmeta, seen = [], [], set()
for f in sorted(DL_OSM.glob("b_*.json")):
    for el in json.loads(f.read_text(encoding="utf-8")).get("elements", []):
        if el.get("type") != "way" or el["id"] in seen:
            continue
        seen.add(el["id"])
        c = way_coords(el)
        if len(c) < 4:
            continue
        p = Polygon(c)
        if not p.is_valid:
            p = p.buffer(0)
        if p.is_empty or p.area < 8:
            continue
        t = el.get("tags", {})
        bpolys.append(p)
        bmeta.append((bheight(t), btype(t), t.get("name")))
btree = STRtree(bpolys)
print("osm buildings loaded:", len(bpolys))

# ---------- roads ----------
rlines, rmeta, seen = [], [], set()
RW = {"motorway": 22, "trunk": 20, "primary": 18, "secondary": 15, "tertiary": 13,
      "residential": 10, "unclassified": 10, "living_street": 7,
      "motorway_link": 9, "trunk_link": 9, "primary_link": 9}
for f in sorted(DL_OSM.glob("r_*.json")):
    for el in json.loads(f.read_text(encoding="utf-8")).get("elements", []):
        if el.get("type") != "way" or el["id"] in seen:
            continue
        seen.add(el["id"])
        t = el.get("tags", {})
        if t.get("bridge") == "yes" or t.get("layer", "0").startswith("-"):
            continue
        c = way_coords(el)
        if len(c) < 2:
            continue
        rlines.append(LineString(c))
        rmeta.append(RW.get(t.get("highway"), 10))
rtree = STRtree(rlines) if rlines else None
print("osm roads loaded:", len(rlines))

# ---------- parks / water / cemeteries ----------
def kind(t):
    if t.get("natural") == "water":
        return "water"
    if t.get("landuse") == "cemetery":
        return "cemetery"
    if t.get("leisure") == "golf_course":
        return "park"
    if t.get("natural") == "wood":
        return "wood"
    return "park"


fpolys, fkind = [], []
fdata = json.loads((DL_OSM / "features.json").read_text(encoding="utf-8"))
for el in fdata.get("elements", []):
    t = el.get("tags", {})
    k = kind(t)
    geoms = []
    if el["type"] == "way":
        c = way_coords(el)
        if len(c) >= 4 and c[0] == c[-1]:
            geoms.append(Polygon(c).buffer(0))
    elif el["type"] == "relation":
        outers, inners = [], []
        for m in el.get("members", []):
            g = m.get("geometry")
            if m.get("type") != "way" or not g:
                continue
            cs = [to_xy(p["lat"], p["lon"]) for p in g if p]
            if len(cs) < 2:
                continue
            (inners if m.get("role") == "inner" else outers).append(LineString(cs))
        o = unary_union(list(polygonize(linemerge(outers)))) if outers else None
        if o is not None and not o.is_empty:
            if inners:
                i = unary_union(list(polygonize(linemerge(inners))))
                o = o.difference(i)
            geoms.append(o.buffer(0))
    for g in geoms:
        if not g.is_empty and g.area > 150 and (k != "water" or g.area < 3e6):
            fpolys.append(g)
            fkind.append(k)
ftree = STRtree(fpolys)
print("features loaded:", len(fpolys))


def flat(poly, nd=1):
    xs = list(poly.exterior.coords)[:-1]
    out = []
    for x, y in xs:
        out += [round(x, nd), round(y, nd)]
    return out


buildings, roads = [], []
feat_parts = {"park": [], "water": [], "cemetery": [], "wood": []}
tallest = []
for t in tiles:
    gx, gy = t["gc"]
    rx, ry = t["rc"]
    ru, rv = to_uv(rx, ry)
    win = rot_square(ru, rv, WINDOW / 2)
    dx, dy = gx - rx, gy - ry
    cell = rot_square(*to_uv(gx, gy), PITCH / 2).intersection(land_game)
    # buildings
    for idx in btree.query(win):
        p = bpolys[idx].intersection(win)
        if p.is_empty:
            continue
        h, ty, name = bmeta[idx]
        parts = p.geoms if p.geom_type in ("MultiPolygon", "GeometryCollection") else [p]
        for q in parts:
            if q.geom_type != "Polygon" or q.area < 10:
                continue
            g = translate(q, dx, dy)
            gi = g.intersection(cell)
            if gi.is_empty or gi.area < 0.6 * g.area:
                continue
            gi = gi.simplify(0.35)
            if gi.geom_type != "Polygon" or gi.area < 10:
                continue
            buildings.append([round(h, 1), ty] + flat(gi))
            if h > 200 and name:
                tallest.append((h, name, round(gx), round(gy)))
    # roads
    if rtree is not None:
        for idx in rtree.query(win):
            ln = rlines[idx].intersection(win)
            if ln.is_empty:
                continue
            parts = ln.geoms if hasattr(ln, "geoms") else [ln]
            for seg in parts:
                if seg.geom_type != "LineString" or seg.length < 3:
                    continue
                g = translate(seg, dx, dy).intersection(cell)
                for s2 in (g.geoms if hasattr(g, "geoms") else [g]):
                    if s2.geom_type == "LineString" and s2.length >= 3:
                        cs = []
                        for x, y in s2.simplify(0.5).coords:
                            cs += [round(x, 1), round(y, 1)]
                        roads.append([rmeta[idx]] + cs)
    # parks etc
    for idx in ftree.query(win):
        p = fpolys[idx].intersection(win)
        if p.is_empty or p.area < 30:
            continue
        feat_parts[fkind[idx]].append(translate(p, dx, dy))

print("buildings placed:", len(buildings), " road pieces:", len(roads))

features = {}
for k, parts in feat_parts.items():
    if not parts:
        continue
    u = unary_union(parts)
    u = u.buffer(10.6, join_style="mitre").buffer(-10.6, join_style="mitre")  # bridge the street seams
    u = u.intersection(land_game.buffer(-1)).simplify(0.8)
    polys = u.geoms if hasattr(u, "geoms") else [u]
    out = []
    for q in polys:
        if q.geom_type != "Polygon" or q.area < 60:
            continue
        out.append({"o": flat(q), "h": [flat(Polygon(r)) for r in q.interiors if Polygon(r).area > 40]})
    features[k] = out
    print(k, len(out))

# street seams between blocks
seams = []
ij = [(t["i"], t["j"]) for t in tiles]
imin = min(a for a, _ in ij) - 1; imax = max(a for a, _ in ij) + 1
jmin = min(b for _, b in ij) - 1; jmax = max(b for _, b in ij) + 1
for i in range(imin, imax + 1):
    u = (i + 0.5) * PITCH
    seams.append(LineString([from_uv(u, jmin * PITCH), from_uv(u, jmax * PITCH)]))
for j in range(jmin, jmax + 1):
    v = (j + 0.5) * PITCH
    seams.append(LineString([from_uv(imin * PITCH, v), from_uv(imax * PITCH, v)]))
seam_out = []
for ln in seams:
    g = ln.intersection(land_game)
    for s2 in (g.geoms if hasattr(g, "geoms") else [g]):
        if s2.geom_type == "LineString" and s2.length > 5:
            (x0, y0), (x1, y1) = s2.coords[0], s2.coords[-1]
            seam_out.append([round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)])
print("seam segments:", len(seam_out))

# bridges (scaled with the geography, not sampled)
bdata = json.loads((DL_OSM / "bridges.json").read_text(encoding="utf-8"))
region_game = shape(json.loads((WORK / "region_game.geojson").read_text(encoding="utf-8")))
region_real = sscale(region_game, 1 / SCALE, 1 / SCALE, origin=(0, 0))
groups = {}
for el in bdata.get("elements", []):
    t = el.get("tags", {})
    c = way_coords(el)
    if len(c) < 2:
        continue
    key = t.get("name") or f"_{el['id']}"
    rail = "railway" in t
    groups.setdefault((key, rail), []).append(LineString(c))
bridges = []
for (name, rail), lines in groups.items():
    u = unary_union(lines)
    merged = linemerge(u) if u.geom_type == "MultiLineString" else u
    merged = merged.intersection(region_real)
    parts = merged.geoms if hasattr(merged, "geoms") else [merged]
    for ln in parts:
        if ln.geom_type != "LineString" or ln.length < 250:
            continue
        over_water = ln.length - ln.intersection(land_real).length
        if over_water < 0.3 * ln.length or over_water < 120:
            continue
        g = sscale(ln, SCALE, SCALE, origin=(0, 0)).simplify(1.5)
        H = max(10.0, min(ln.length * 0.028, 62.0))
        cs = []
        for x, y in g.coords:
            cs += [round(x, 1), round(y, 1)]
        bridges.append({"n": None if name.startswith("_") else name, "r": rail, "H": round(H, 1), "c": cs})
print("bridges:", len(bridges), sorted({b["n"] for b in bridges if b["n"]}))

land_out = []
for q in (land_game.geoms if hasattr(land_game, "geoms") else [land_game]):
    q = q.simplify(1.0)
    if q.area > 500:
        land_out.append({"o": flat(q), "h": [flat(Polygon(r)) for r in q.interiors if Polygon(r).area > 300]})

PLACES = [
    ("Financial District", 40.7075, -74.0110), ("Tribeca", 40.7163, -74.0086), ("SoHo", 40.7233, -74.0030),
    ("Greenwich Village", 40.7336, -74.0027), ("East Village", 40.7265, -73.9815), ("Lower East Side", 40.7150, -73.9843),
    ("Chelsea", 40.7465, -74.0014), ("Midtown", 40.7549, -73.9840), ("Times Square", 40.7580, -73.9855),
    ("Central Park", 40.7812, -73.9665), ("Upper West Side", 40.7870, -73.9754), ("Upper East Side", 40.7736, -73.9566),
    ("Harlem", 40.8116, -73.9465), ("Washington Heights", 40.8417, -73.9394), ("Inwood", 40.8677, -73.9212),
    ("Mott Haven", 40.8091, -73.9229), ("Yankee Stadium", 40.8296, -73.9262), ("Fordham", 40.8615, -73.8904),
    ("Long Island City", 40.7447, -73.9485), ("Astoria", 40.7644, -73.9235), ("Sunnyside", 40.7433, -73.9196),
    ("Greenpoint", 40.7304, -73.9515), ("Williamsburg", 40.7081, -73.9571), ("DUMBO", 40.7033, -73.9881),
    ("Downtown Brooklyn", 40.6928, -73.9870), ("Brooklyn Heights", 40.6960, -73.9955), ("Red Hook", 40.6756, -74.0099),
    ("Park Slope", 40.6710, -73.9814), ("Prospect Park", 40.6602, -73.9690), ("Bed-Stuy", 40.6872, -73.9418),
    ("Bushwick", 40.6944, -73.9213), ("Jersey City", 40.7178, -74.0431), ("Hoboken", 40.7440, -74.0324),
    ("Weehawken", 40.7695, -74.0204), ("Fort Lee", 40.8509, -73.9701), ("Roosevelt Island", 40.7620, -73.9496),
    ("Governors Island", 40.6895, -74.0168),
]
places = []
for name, lat, lon in PLACES:
    x, y = to_xy(lat, lon)
    gx, gy = x * SCALE, y * SCALE
    places.append({"n": name, "x": round(gx, 1), "y": round(gy, 1)})

tallest.sort(reverse=True)
seen_n, top = set(), []
for h, n, x, y in tallest:
    if n not in seen_n:
        seen_n.add(n)
        top.append({"h": h, "n": n, "x": x, "y": y})
gb = land_game.bounds
meta = {
    "scale": SCALE, "pitch": PITCH, "window": WINDOW, "gridDeg": 29.0,
    "tiles": len(tiles), "buildings": len(buildings), "roads": len(roads),
    "landGameKm2": round(land_game.area / 1e6, 2), "landRealKm2": round(land_real.area / 1e6, 1),
    "extentKm": [round((gb[2] - gb[0]) / 1000, 2), round((gb[3] - gb[1]) / 1000, 2)],
    "bounds": [round(v, 1) for v in gb], "tallest": top[:8],
}
recs = [{"k": "meta", **meta}]
recs += [{"k": "land", **p} for p in land_out]
for ftype, polys in features.items():
    recs += [{"k": "area", "t": ftype, **p} for p in polys]
recs += [{"k": "seam", "c": s} for s in seam_out]
recs += [{"k": "bridge", **b} for b in bridges]
recs += [{"k": "place", **p} for p in places]
with open(OUT / "city-base.json", "w", encoding="utf-8") as fh:
    fh.write("[\n" + ",\n".join(json.dumps(r, separators=(",", ":")) for r in recs) + "\n]\n")
# buildings and roads: one record per line
with open(OUT / "city-buildings.json", "w", encoding="utf-8") as fh:
    fh.write("[\n" + ",\n".join(json.dumps(b, separators=(",", ":")) for b in buildings) + "\n]\n")
with open(OUT / "city-streets.json", "w", encoding="utf-8") as fh:
    fh.write("[\n" + ",\n".join(json.dumps(r, separators=(",", ":")) for r in roads) + "\n]\n")
for f in ["city-base.json", "city-buildings.json", "city-streets.json"]:
    print(f, round((OUT / f).stat().st_size / 1e6, 2), "MB")
print(json.dumps(meta, indent=1))
