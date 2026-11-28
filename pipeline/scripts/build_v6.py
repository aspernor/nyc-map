"""Version 6 RP layout build (New Jersey trimmed to estates, waterfront spots and a stadium): whole buildings only, denser downtown, expressways, airport runway,
prison island, hub plaza and marked RP locations."""
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from shapely.affinity import scale as sscale, translate
from shapely.geometry import LineString, Point, Polygon, shape
from shapely.ops import linemerge, polygonize, unary_union
from shapely.strtree import STRtree

from common import DL_OSM, PITCH, SCALE, WINDOW, WORK, from_uv, to_uv, to_xy

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
rd = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))  # noqa: E731

tiles = rd(WORK / "tiles_v6.json")
land_game = shape(rd(WORK / "land_game_v6.geojson")).buffer(0)
D6 = rd(WORK / "designed_v6.json")
P6 = lambda o: Polygon(list(zip(o[0::2], o[1::2])))  # noqa: E731
site_poly = unary_union([P6(o) for o in D6["site"]]) if D6.get("site") else Polygon()
stadium_poly = P6(D6["stadium"]["o"]) if D6.get("stadium") else None
arena_poly = P6(D6["arena"]["o"]) if D6.get("arena") else None
lot_polys = [P6(o) for o in D6.get("lots", [])]
land_real = shape(rd(WORK / "land_real.geojson")).buffer(0)
region_real = sscale(shape(rd(WORK / "region_game.geojson")), 1 / SCALE, 1 / SCALE, origin=(0, 0))


def rot_square(cu, cv, half_u, half_v=None):
    half_v = half_u if half_v is None else half_v
    return Polygon([from_uv(cu + du * half_u, cv + dv * half_v) for du, dv in [(-1, -1), (1, -1), (1, 1), (-1, 1)]])


def way_coords(el):
    return [to_xy(p["lat"], p["lon"]) for p in el.get("geometry", []) if p]


def num(v):
    if v is None:
        return None
    m = re.match(r"\s*([0-9]+(?:\.[0-9]+)?)", str(v))
    if not m:
        return None
    x = float(m.group(1))
    return x * 0.3048 if ("ft" in str(v) or "'" in str(v)) else x


RES = {"house", "residential", "apartments", "terrace", "detached", "semidetached_house", "dormitory"}
COM = {"commercial", "office", "retail", "hotel", "supermarket", "parking"}
IND = {"industrial", "warehouse", "garage", "garages", "service", "shed", "manufacture"}
CIV = {"school", "church", "hospital", "university", "college", "public", "civic", "government",
       "train_station", "transportation", "cathedral", "synagogue", "mosque", "museum", "stadium", "fire_station"}


def btype(t):
    b = t.get("building", "yes")
    return 0 if b in RES else 1 if b in COM else 2 if b in IND else 3 if b in CIV else 4


def bheight(t):
    h = num(t.get("height"))
    if h is None:
        lv = num(t.get("building:levels"))
        if lv is not None:
            h = lv * 3.3 + 1.5
    if h is None:
        h = 8.0 if t.get("building") in {"house", "detached", "garage", "shed"} else 12.0
    return max(3.0, min(h, 560.0))


def flat(poly, nd=1):
    out = []
    for x, y in list(poly.exterior.coords)[:-1]:
        out += [round(x, nd), round(y, nd)]
    return out


def flat_line(ln, nd=1):
    out = []
    for x, y in ln.coords:
        out += [round(x, nd), round(y, nd)]
    return out


# ---------- snapping a real place to where its content sits in the game ----------
tile_rc = [(t["rc"][0], t["rc"][1]) for t in tiles]


def snap(lat, lon):
    rx, ry = to_xy(lat, lon)
    best = min(range(len(tiles)), key=lambda i: (tile_rc[i][0] - rx) ** 2 + (tile_rc[i][1] - ry) ** 2)
    t = tiles[best]
    du, dv = to_uv(rx - t["rc"][0], ry - t["rc"][1])
    lim = PITCH / 2 - 4
    du, dv = max(-lim, min(lim, du)), max(-lim, min(lim, dv))
    cu, cv = to_uv(*t["gc"])
    return from_uv(cu + du, cv + dv)


# ---------- RP features that clear space ----------
lga = snap(40.7769, -73.8740)
hd = math.radians(44.0)
dirx, diry = math.sin(hd), math.cos(hd)
px, py = -diry, dirx


def oriented_rect(c, L, W):
    cx, cy = c
    return Polygon([(cx + dirx * a * L / 2 + px * b * W / 2, cy + diry * a * L / 2 + py * b * W / 2)
                    for a, b in [(-1, -1), (1, -1), (1, 1), (-1, 1)]])


runway = oriented_rect(lga, 1100, 45)
pad = oriented_rect(lga, 1200, 150)
taxi = translate(oriented_rect(lga, 950, 22), px * 70, py * 70)

ts = snap(40.7580, -73.9855)
tu, tv = to_uv(*ts)
plaza = rot_square(tu, tv, 85, 36)

rikers_pt = Point(snap(40.7930, -73.8860))
prison_poly = None
for g in (land_game.geoms if hasattr(land_game, "geoms") else [land_game]):
    if g.distance(rikers_pt) < 60 and g.area < 2e6:
        prison_poly = g
        break
print("LaGuardia game pos", [round(v) for v in lga], " pad clear of Rikers:", pad.distance(rikers_pt) > 50,
      " prison island found:", prison_poly is not None)

# ---------- expressways ----------
xdata = rd(DL_OSM / "expressways.json")
xgroups = {}
for el in xdata.get("elements", []):
    t = el.get("tags", {})
    if t.get("tunnel") in ("yes", "building_passage") or t.get("bridge") == "yes" or t.get("layer", "0").startswith("-"):
        continue
    label = (t.get("name", "") + " " + t.get("ref", ""))
    if t.get("highway") == "trunk" and not re.search(r"West Side|Henry Hudson|Harlem River|Roosevelt|9A|Expressway|Parkway|Drive", label):
        continue
    c = way_coords(el)
    if len(c) < 2:
        continue
    key = t.get("ref") or t.get("name") or "?"
    xgroups.setdefault(key, []).append(LineString(c))
cands = []
for key, lines in xgroups.items():
    u = unary_union(lines)
    m = linemerge(u) if u.geom_type == "MultiLineString" else u
    m = m.intersection(region_real)
    g = sscale(m, SCALE, SCALE, origin=(0, 0)).intersection(land_game.buffer(-6)).difference(site_poly.buffer(8))
    for part in (g.geoms if hasattr(g, "geoms") else [g]):
        if part.geom_type == "LineString" and part.length >= 150:
            cands.append((key, part.simplify(4)))
# the two directions of a divided highway sit ~5 m apart once shrunk: keep one
cands.sort(key=lambda kp: -kp[1].length)
xways, xlen, kept = [], 0.0, None
for key, part in cands:
    if kept is not None and part.intersection(kept.buffer(14)).length > 0.5 * part.length:
        continue
    xways.append({"n": key, "c": flat_line(part)})
    xlen += part.length
    kept = part if kept is None else unary_union([kept, part])
corridor = unary_union([LineString(list(zip(x["c"][0::2], x["c"][1::2]))).buffer(16) for x in xways])
print("expressway pieces", len(xways), "length km", round(xlen / 1000, 1))

# elevated subway lines (the J over Broadway, the 4 and 2 in the Bronx, the 7 in Queens...)
lobe_poly = Polygon([to_xy(la, lo) for la, lo in [(40.7000, -73.9350), (40.6935, -73.8900), (40.6850, -73.8560), (40.6600, -73.8540),
                     (40.6420, -73.8700), (40.6285, -73.8950), (40.6290, -73.9400), (40.6340, -73.9750), (40.6530, -73.9860), (40.6700, -73.9700)]])
el_clip = unary_union([region_real, lobe_poly])
el_groups = {}
for el in rd(DL_OSM / "subway_elevated.json").get("elements", []):
    t = el.get("tags", {})
    if t.get("tunnel") == "yes":
        continue
    c = way_coords(el)
    if len(c) >= 2:
        el_groups.setdefault(t.get("name") or t.get("ref") or "?", []).append(LineString(c))
el_cands = []
for key, lines in el_groups.items():
    u = unary_union(lines)
    m = (linemerge(u) if u.geom_type == "MultiLineString" else u).intersection(el_clip)
    g = sscale(m, SCALE, SCALE, origin=(0, 0)).intersection(land_game.buffer(-4))
    for part in (g.geoms if hasattr(g, "geoms") else [g]):
        if part.geom_type == "LineString" and part.length >= 90:
            el_cands.append((key, part.simplify(3)))
el_cands.sort(key=lambda kp: -kp[1].length)
elevated, el_kept, el_len = [], None, 0.0
for key, part in el_cands:
    if el_kept is not None and part.intersection(el_kept.buffer(9)).length > 0.5 * part.length:
        continue
    elevated.append({"n": key, "c": flat_line(part)})
    el_len += part.length
    el_kept = part if el_kept is None else unary_union([el_kept, part])
el_corr = unary_union([LineString(list(zip(e["c"][0::2], e["c"][1::2]))).buffer(7) for e in elevated]) if elevated else Polygon()
print("elevated subway pieces", len(elevated), "km", round(el_len / 1000, 1))

carve = unary_union([corridor, pad, plaza, el_corr, site_poly])

# ---------- load OSM ----------
def load(globs):
    seen, els = set(), []
    for gl in globs:
        for f in sorted(DL_OSM.glob(gl)):
            for el in rd(f).get("elements", []):
                if el.get("type") == "way" and el["id"] not in seen:
                    seen.add(el["id"])
                    els.append(el)
    return els


bpolys, bmeta = [], []
for el in load(["b_*.json", "v2b_*.json", "v3b_*.json", "v4b_*.json", "v6b_*.json"]):
    c = way_coords(el)
    if len(c) < 4:
        continue
    p = Polygon(c)
    if not p.is_valid:
        p = p.buffer(0)
    if p.is_empty or p.geom_type != "Polygon" or p.area < 25:
        continue
    t = el.get("tags", {})
    bpolys.append(p)
    bmeta.append((bheight(t), btype(t), t.get("name")))
btree = STRtree(bpolys)

RW = {"motorway": 22, "trunk": 20, "primary": 18, "secondary": 15, "tertiary": 13, "residential": 10,
      "unclassified": 10, "living_street": 7, "motorway_link": 9, "trunk_link": 9, "primary_link": 9}
rlines, rmeta = [], []
for el in load(["r_*.json", "v2r_*.json", "v3r_*.json", "v4r_*.json", "v6r_*.json"]):
    t = el.get("tags", {})
    if t.get("bridge") == "yes" or t.get("layer", "0").startswith("-"):
        continue
    c = way_coords(el)
    if len(c) >= 2:
        rlines.append(LineString(c))
        rmeta.append(RW.get(t.get("highway"), 10))
rtree = STRtree(rlines)

fpolys, fkind = [], []
for el in [e for ff in sorted(DL_OSM.glob("features*.json")) for e in rd(ff).get("elements", [])]:
    t = el.get("tags", {})
    k = ("water" if t.get("natural") == "water" else "beach" if t.get("natural") == "beach" else
         "cemetery" if t.get("landuse") == "cemetery" else "wood" if t.get("natural") == "wood" or t.get("landuse") == "forest" else "park")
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
            if len(cs) >= 2:
                (inners if m.get("role") == "inner" else outers).append(LineString(cs))
        o = unary_union(list(polygonize(linemerge(outers)))) if outers else None
        if o is not None and not o.is_empty:
            if inners:
                o = o.difference(unary_union(list(polygonize(linemerge(inners)))))
            geoms.append(o.buffer(0))
    for g in geoms:
        if not g.is_empty and g.area > 150 and (k != "water" or g.area < 3e6):
            fpolys.append(g)
            fkind.append(k)
ftree = STRtree(fpolys)

# ---------- place blocks ----------
buildings, roads, tallest = [], [], []
feat_parts = {"park": [], "water": [], "cemetery": [], "wood": [], "beach": []}
stats = {"dropped_edge": 0, "carved": 0}
for t in tiles:
    gx, gy = t["gc"]
    rx, ry = t["rc"]
    ru, rv = to_uv(rx, ry)
    win = rot_square(ru, rv, WINDOW / 2)
    dx, dy = gx - rx, gy - ry
    cu, cv = to_uv(gx, gy)
    cell = rot_square(cu, cv, PITCH / 2).intersection(land_game)
    cell_in = rot_square(cu, cv, PITCH / 2 - 3).intersection(land_game)
    for idx in btree.query(win):
        p = bpolys[idx]
        if not win.contains(p.representative_point()):
            continue
        g = translate(p, dx, dy)
        inside = g.intersection(cell_in)
        # small buildings: whole or not at all; big ones may be trimmed flat at the street edge
        keep = (not inside.is_empty) and (inside.area >= 0.9 * g.area or (inside.area >= 0.5 * g.area and inside.area >= 150) or inside.area >= 400)
        if not keep:
            stats["dropped_edge"] += 1
            continue
        if g.intersects(carve):
            stats["carved"] += 1
            continue
        if inside.area < g.area * 0.999:
            g = inside if inside.geom_type == "Polygon" else max(inside.geoms, key=lambda q: q.area)
        g = g.simplify(0.35)
        if g.geom_type != "Polygon" or g.area < 40:
            continue
        h, ty, name = bmeta[idx]
        if t.get("estate") and ty in (0, 4) and g.area >= 120:
            ty = 6
        buildings.append([round(h, 1), ty] + flat(g))
        if h > 180 and name:
            tallest.append((h, name, round(g.centroid.x), round(g.centroid.y)))
    for idx in rtree.query(win):
        ln = rlines[idx].intersection(win)
        for seg in (ln.geoms if hasattr(ln, "geoms") else [ln]):
            if seg.geom_type != "LineString" or seg.length < 3:
                continue
            g = translate(seg, dx, dy).intersection(cell)
            for s2 in (g.geoms if hasattr(g, "geoms") else [g]):
                if s2.geom_type == "LineString" and s2.length >= 3:
                    roads.append([rmeta[idx]] + flat_line(s2.simplify(0.5)))
    for idx in ftree.query(win):
        p = fpolys[idx].intersection(win)
        if not p.is_empty and p.area >= 30:
            feat_parts[fkind[idx]].append(translate(p, dx, dy))
print("buildings placed", len(buildings), stats, " road pieces", len(roads))

feat_parts["wood"] += [P6(o) for o in D6.get("nj_wood", [])]
features = {}
for k, parts in feat_parts.items():
    if not parts:
        continue
    u = unary_union(parts).buffer(10.6, join_style="mitre").buffer(-10.6, join_style="mitre")
    u = u.intersection(land_game.buffer(-1)).difference(pad).difference(plaza).difference(site_poly).simplify(0.8)
    features[k] = [{"o": flat(q), "h": [flat(Polygon(r)) for r in q.interiors if Polygon(r).area > 40]}
                   for q in (u.geoms if hasattr(u, "geoms") else [u]) if q.geom_type == "Polygon" and q.area >= 60]

# seams
ij = [(t["i"], t["j"]) for t in tiles]
imin, imax = min(a for a, _ in ij) - 1, max(a for a, _ in ij) + 1
jmin, jmax = min(b for _, b in ij) - 1, max(b for _, b in ij) + 1
seam_lines = [LineString([from_uv((i + .5) * PITCH, jmin * PITCH), from_uv((i + .5) * PITCH, jmax * PITCH)]) for i in range(imin, imax + 1)]
seam_lines += [LineString([from_uv(imin * PITCH, (j + .5) * PITCH), from_uv(imax * PITCH, (j + .5) * PITCH)]) for j in range(jmin, jmax + 1)]
seams = []
for ln in seam_lines:
    g = ln.intersection(land_game).difference(pad).difference(site_poly.buffer(-1))
    for s2 in (g.geoms if hasattr(g, "geoms") else [g]):
        if s2.geom_type == "LineString" and s2.length > 5:
            (x0, y0), (x1, y1) = s2.coords[0], s2.coords[-1]
            seams.append([round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1)])

# bridges
groups = {}
for el in rd(DL_OSM / "bridges.json").get("elements", []):
    t = el.get("tags", {})
    c = way_coords(el)
    if len(c) >= 2:
        groups.setdefault((t.get("name") or f"_{el['id']}", "railway" in t), []).append(LineString(c))
bridges = []
for (name, rail), lines in groups.items():
    u = unary_union(lines)
    m = (linemerge(u) if u.geom_type == "MultiLineString" else u).intersection(region_real)
    for ln in (m.geoms if hasattr(m, "geoms") else [m]):
        if ln.geom_type != "LineString" or ln.length < 250:
            continue
        over_water = ln.length - ln.intersection(land_real).length
        if over_water < 0.3 * ln.length or over_water < 120:
            continue
        g = sscale(ln, SCALE, SCALE, origin=(0, 0)).simplify(1.5)
        bridges.append({"n": None if name.startswith("_") else name, "r": rail,
                        "H": round(max(10.0, min(ln.length * 0.028, 62.0)), 1), "c": flat_line(g)})

# bridges and ferries designed for the new islands
designed = D6
bridges += designed["bridges"]
ferries = []
for a, b in [((40.6437, -74.0739), (40.7015, -74.0130)), ((40.6895, -74.0168), (40.7013, -74.0115)), ((40.7770, -74.0130), (40.7595, -74.0045))]:
    p, q = snap(*a), snap(*b)
    ferries.append({"c": [round(p[0], 1), round(p[1], 1), round(q[0], 1), round(q[1], 1)]})

land_out = []
for q in (land_game.geoms if hasattr(land_game, "geoms") else [land_game]):
    q = q.simplify(1.0)
    if q.area > 500:
        land_out.append({"o": flat(q), "h": [flat(Polygon(r)) for r in q.interiors if Polygon(r).area > 300]})

PLACES = [
    ("Financial District", 40.7075, -74.0110), ("Tribeca", 40.7163, -74.0086), ("SoHo", 40.7233, -74.0030),
    ("Greenwich Village", 40.7336, -74.0027), ("East Village", 40.7265, -73.9815), ("Lower East Side", 40.7150, -73.9843),
    ("Chelsea", 40.7465, -74.0014), ("Midtown", 40.7549, -73.9840),
    ("Central Park", 40.7812, -73.9665), ("Upper West Side", 40.7870, -73.9754), ("Upper East Side", 40.7736, -73.9566),
    ("Harlem", 40.8116, -73.9465), ("Washington Heights", 40.8417, -73.9394), ("Inwood", 40.8677, -73.9212),
    ("Mott Haven", 40.8091, -73.9229), ("Fordham", 40.8615, -73.8904),
    ("Long Island City", 40.7447, -73.9485), ("Astoria", 40.7644, -73.9235), ("Sunnyside", 40.7433, -73.9196),
    ("Jackson Heights", 40.7557, -73.8831), ("Greenpoint", 40.7304, -73.9515), ("Williamsburg", 40.7081, -73.9571),
    ("DUMBO", 40.7033, -73.9881), ("Downtown Brooklyn", 40.6928, -73.9870), ("Red Hook", 40.6756, -74.0099),
    ("Park Slope", 40.6710, -73.9814), ("Prospect Park", 40.6602, -73.9690), ("Bed-Stuy", 40.6872, -73.9418),
    ("Bushwick", 40.6944, -73.9213), ("Exchange Place", 40.7163, -74.0335), ("Hoboken", 40.7440, -74.0324),
    ("Weehawken", 40.7695, -74.0204), ("Port Imperial", 40.7800, -74.0110), ("Edgewater", 40.8270, -73.9760),
    ("Fort Lee", 40.8509, -73.9701), ("Liberty State Park", 40.7040, -74.0545), ("Palisades Estates", 40.9550, -73.9250), ("Roosevelt Island", 40.7620, -73.9496),
    ("Governors Island", 40.6895, -74.0168),
    ("Crown Heights", 40.6680, -73.9440), ("Flatbush", 40.6450, -73.9580), ("Brownsville", 40.6630, -73.9100),
    ("East New York", 40.6660, -73.8820), ("Canarsie", 40.6400, -73.9000),
    ("Coney Island", 40.5755, -73.9850), ("Brighton Beach", 40.5780, -73.9600),
    ("St. George", 40.6430, -74.0770), ("Stapleton", 40.6270, -74.0770), ("West Brighton", 40.6320, -74.1100),
    ("Port Richmond", 40.6350, -74.1300), ("City Island", 40.8470, -73.7870),
]
places = []
for name, lat, lon in PLACES:
    x, y = snap(lat, lon)
    places.append({"n": name, "x": round(x, 1), "y": round(y, 1)})
if stadium_poly is not None:
    _c = stadium_poly.centroid
    places.append({"n": "Meadowlands", "x": round(_c.x, 1), "y": round(_c.y + 190, 1)})

POIS = [
    ("hub", "Times Square plaza", 40.7580, -73.9855),
    ("police", "Police HQ", 40.7123, -74.0020), ("police", "Precinct, Harlem", 40.8075, -73.9500),
    ("police", "Precinct, Bronx", 40.8094, -73.9196), ("police", "Precinct, Brooklyn", 40.6930, -73.9877),
    ("police", "Precinct, Queens", 40.7638, -73.9248), ("police", "Precinct, Jersey City", 40.7190, -74.0470),
    ("medical", "Bellevue Hospital", 40.7393, -73.9758), ("medical", "Mount Sinai", 40.7900, -73.9526),
    ("medical", "Lincoln Hospital", 40.8170, -73.9246), ("medical", "Brooklyn Hospital", 40.6905, -73.9776),
    ("medical", "Elmhurst Hospital", 40.7445, -73.8855),
    ("civic", "City Hall and courts", 40.7127, -74.0059), ("civic", "Bronx courthouse", 40.8268, -73.9230),
    ("civic", "Brooklyn courthouse", 40.6936, -73.9900),
    ("projects", "Queensbridge", 40.7560, -73.9445), ("projects", "Marcy", 40.6955, -73.9495),
    ("projects", "Polo Grounds", 40.8300, -73.9370), ("projects", "Patterson", 40.8140, -73.9230),
    ("projects", "Red Hook Houses", 40.6755, -74.0050), ("projects", "Wagner", 40.7985, -73.9365),
    ("projects", "Smith Houses", 40.7105, -73.9985), ("projects", "Farragut", 40.6995, -73.9800),
    ("street", "125th Street", 40.8089, -73.9482), ("street", "Fordham Road", 40.8616, -73.8906),
    ("street", "Fulton Mall", 40.6905, -73.9850), ("street", "Canal Street and Chinatown", 40.7178, -73.9990),
    ("street", "Diamond District jewelers", 40.7570, -73.9800), ("street", "Jackson Heights", 40.7480, -73.8910),
    ("street", "Journal Square", 40.7329, -74.0628),
    ("culture", "Rucker Park courts", 40.8296, -73.9365), ("culture", "West 4th Street courts", 40.7313, -74.0010),
    ("culture", "Yankee Stadium events", 40.8296, -73.9262), ("culture", "Bushwick nightlife", 40.7050, -73.9230),
    ("culture", "Meatpacking clubs", 40.7400, -74.0070), ("culture", "Governors Island festival ground", 40.6895, -74.0168),
    ("culture", "Randalls Island fields", 40.7930, -73.9220), ("culture", "North Brother Island ruins", 40.7998, -73.8983),
    ("jobs", "Car dealers, Northern Blvd", 40.7505, -73.9365), ("jobs", "Container port, Red Hook", 40.6830, -74.0115),
    ("jobs", "Hunts Point Market", 40.8100, -73.8750), ("jobs", "Navy Yard workshops", 40.7010, -73.9700),
    ("jobs", "Taxi garages, Long Island City", 40.7430, -73.9370), ("jobs", "Auto body shops, Gowanus", 40.6760, -73.9900),
    ("transport", "City airport (LaGuardia site)", 40.7769, -73.8740), ("transport", "Downtown Heliport", 40.7012, -74.0091),
    # places standard RP rules name as safe zones
    ("street", "Manhattan Mall", 40.7491, -73.9886), ("civic", "DMV, Lower Manhattan", 40.7040, -74.0140),
    ("civic", "Bank, 125th Street", 40.8094, -73.9480), ("civic", "Bank, Fordham Road", 40.8616, -73.8906),
    ("civic", "Bank, Fulton Street", 40.6905, -73.9890), ("jobs", "Impound lot, West Side", 40.7605, -74.0025),
    ("jobs", "Impound lot, Navy Yard", 40.7025, -73.9690), ("culture", "Bowling alley, Chelsea Piers", 40.7465, -74.0080),
    ("culture", "Movie theater, 42nd Street", 40.7565, -73.9890), ("culture", "Movie theater, Court Street", 40.6915, -73.9915),
    ("culture", "Country club (Silver Lake golf course)", 40.6250, -74.0930),
    ("medical", "Fire and EMS, Harlem", 40.8095, -73.9445), ("medical", "Fire and EMS, Midtown", 40.7590, -73.9900),
    ("medical", "Fire and EMS, Bronx", 40.8150, -73.9180), ("medical", "Fire and EMS, Brooklyn", 40.6925, -73.9850),
    # city jobs (the "wear the badge" pillar covers more than police and EMS)
    ("jobs", "Sanitation garage, Spring Street", 40.7255, -74.0090), ("jobs", "Bus depot, Manhattanville", 40.8170, -73.9600),
    ("jobs", "Bus depot, East New York", 40.6790, -73.9045),
    ("transport", "Ferry terminal", 40.7015, -74.0130), ("transport", "Roosevelt Island tram", 40.7613, -73.9640),
    ("prison", "Rikers Island prison", 40.7930, -73.8860),
    # east Brooklyn
    ("police", "Precinct, Brownsville", 40.6620, -73.9090), ("medical", "Brookdale Hospital", 40.6555, -73.9120),
    ("street", "Flatbush and Church", 40.6505, -73.9585), ("street", "Pitkin Avenue", 40.6700, -73.9090),
    ("culture", "Flatbush theater", 40.6460, -73.9575), ("culture", "Brownsville rec center", 40.6650, -73.9150),
    ("jobs", "Canarsie pier and boats", 40.6320, -73.8850),
    # Coney Island and Brighton Beach
    ("culture", "Boardwalk, beach and rides", 40.5737, -73.9785), ("culture", "Coney Island ballpark", 40.5745, -73.9845),
    ("street", "Brighton Beach Avenue", 40.5778, -73.9590), ("transport", "Stillwell Avenue terminal", 40.5772, -73.9811),
    ("jobs", "Sheepshead Bay fishing boats", 40.5830, -73.9445),
    # Staten Island north shore: civilian life and events
    ("transport", "St. George ferry terminal", 40.6437, -74.0739), ("culture", "Snug Harbor cultural center", 40.6436, -74.1027),
    ("culture", "Waterfront ballpark", 40.6455, -74.0770),
    ("street", "Bay Street, Stapleton", 40.6270, -74.0760), ("street", "Port Richmond Avenue", 40.6370, -74.1340),
    ("police", "Precinct, Staten Island", 40.6410, -74.0770), ("medical", "Staten Island hospital", 40.6355, -74.1065),
    # City Island
    ("street", "City Island Avenue seafood row", 40.8470, -73.7865), ("jobs", "Marinas and boatyards", 40.8440, -73.7840),
    ("culture", "Yacht club and fishing pier", 40.8520, -73.7880),
]
# safe zones per standard RP server guidelines (interiors of these places; open player businesses too)
from pois_v6 import POIS, SAFE_CATS, SAFE_WORDS  # noqa: E402  (version 6 list replaces the one above)
ANCHOR = {}
if stadium_poly is not None:
    ANCHOR['@stadium'] = (stadium_poly.centroid.x, stadium_poly.centroid.y)
if arena_poly is not None:
    ANCHOR['@arena'] = (arena_poly.centroid.x, arena_poly.centroid.y)
if lot_polys:
    _l = max(lot_polys, key=lambda q: q.area).representative_point()
    ANCHOR['@lot'] = (_l.x, _l.y)
pois = []
for cat, name, lat, lon, desc in POIS:
    if isinstance(lat, str):
        if lat not in ANCHOR:
            continue
        x, y = ANCHOR[lat]
    else:
        x, y = snap(lat, lon)
    if cat == "transport" and "airport" in name.lower():
        x, y = lga
    safe = cat in SAFE_CATS or any(w in name.lower() for w in SAFE_WORDS)
    pois.append({"t": cat, "n": name, "x": round(x, 1), "y": round(y, 1), "safe": safe, "d": desc})

tallest.sort(reverse=True)
seen_n, top = set(), []
for h, n, x, y in tallest:
    if n not in seen_n:
        seen_n.add(n)
        top.append({"h": h, "n": n, "x": x, "y": y})
hs = [b[0] for b in buildings]
gb = land_game.bounds
meta = {
    "scale": SCALE, "pitch": PITCH, "window": WINDOW, "gridDeg": 29.0, "version": 6,
    "nj": D6.get("nj_counts"), "estateBlocks": D6.get("estates"), "estateHomes": sum(1 for b in buildings if b[1] == 6),
    "tiles": len(tiles), "buildings": len(buildings), "roads": len(roads),
    "towers100": sum(h > 100 for h in hs), "towers200": sum(h > 200 for h in hs),
    "v1": {"buildings": 17182, "towers100": 38, "towers200": 5, "slivers": 2453},
    "droppedEdge": stats["dropped_edge"], "carved": stats["carved"],
    "xwayKm": round(xlen / 1000, 1), "pois": len(pois),
    "landGameKm2": round(land_game.area / 1e6, 2), "landRealKm2": round(land_real.area / 1e6, 1),
    "extentKm": [round((gb[2] - gb[0]) / 1000, 2), round((gb[3] - gb[1]) / 1000, 2)],
    "bounds": [round(v, 1) for v in gb], "tallest": top[:10],
}
recs = [{"k": "meta", **meta}]
recs += [{"k": "land", **p} for p in land_out]
recs.append({"k": "pad", "o": flat(pad)})
recs.append({"k": "runway", "o": flat(runway), "taxi": flat(taxi), "dir": [round(dirx, 4), round(diry, 4)], "c": [round(lga[0], 1), round(lga[1], 1)], "L": 1100})
recs.append({"k": "plaza", "o": flat(plaza)})
if prison_poly is not None:
    pp = prison_poly.buffer(-10).simplify(2)
    if pp.geom_type == "MultiPolygon":
        pp = max(pp.geoms, key=lambda q: q.area)
    recs.append({"k": "prison", "o": flat(pp)})
for ftype, polys in features.items():
    recs += [{"k": "area", "t": ftype, **p} for p in polys]
recs += [{"k": "seam", "c": s} for s in seams]
recs += [{"k": "xway", **x} for x in xways]
recs += [{"k": "bridge", **b} for b in bridges]
recs += [{"k": "ferry", **f} for f in ferries]
recs += [{"k": "el", **e} for e in elevated]
for tname, a, b in [("Holland Tunnel", (40.7255, -74.0110), (40.7270, -74.0390)),
                    ("Lincoln Tunnel", (40.7590, -73.9990), (40.7650, -74.0230)),
                    ("Battery Tunnel", (40.7015, -74.0145), (40.6880, -74.0010)),
                    ("Midtown Tunnel", (40.7475, -73.9740), (40.7425, -73.9520))]:
    p, q = snap(*a), snap(*b)
    recs.append({"k": "tunnel", "n": tname, "c": [round(p[0], 1), round(p[1], 1), round(q[0], 1), round(q[1], 1)]})
if not site_poly.is_empty:
    recs.append({"k": "site", "o": flat(site_poly)})
    recs += [{"k": "lot", "o": flat(q)} for q in lot_polys]
for poly_, nm, real, hh in ((stadium_poly, 'Meadows Stadium', 'MetLife Stadium, Meadowlands', 46.0), (arena_poly, 'Meadows Arena', 'Meadowlands Arena', 30.0)):
    if poly_ is not None:
        recs.append({"k": "lm", "n": nm, "real": real, "style": "arena", "h": hh, "o": flat(poly_), "parts": [],
                     "x": round(poly_.centroid.x, 1), "y": round(poly_.centroid.y, 1), "moved": 0})
recs += [{"k": "place", **p} for p in places]
recs += [{"k": "poi", **p} for p in pois]
with open(OUT / "city-base.json", "w", encoding="utf-8") as fh:
    fh.write("[\n" + ",\n".join(json.dumps(r, separators=(",", ":")) for r in recs) + "\n]\n")
with open(OUT / "city-buildings.json", "w", encoding="utf-8") as fh:
    fh.write("[\n" + ",\n".join(json.dumps(b, separators=(",", ":")) for b in buildings) + "\n]\n")
with open(OUT / "city-streets.json", "w", encoding="utf-8") as fh:
    fh.write("[\n" + ",\n".join(json.dumps(r, separators=(",", ":")) for r in roads) + "\n]\n")
for f in ["city-base.json", "city-buildings.json", "city-streets.json"]:
    print(f, round((OUT / f).stat().st_size / 1e6, 2), "MB")
print(json.dumps({k: v for k, v in meta.items() if k not in ("tallest", "bounds")}))
print("tallest:", [(round(t["h"]), t["n"]) for t in top[:10]])
