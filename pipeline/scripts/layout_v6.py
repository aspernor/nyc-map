"""Version 6 layout: New Jersey trimmed to what urban RP uses it for, which is rich people's houses,
civilian spots and events. This is a New York map.

Kept: the Hudson waterfront (Liberty State Park, Exchange Place, Hoboken, Weehawken, then a two-block strip
north through the waterfront condos to Edgewater and Fort Lee at the bridge).
New: the cliff-top blocks behind Fort Lee become an estate district, each block a real 120 m sample of
the mansion streets of Alpine, Englewood Cliffs and Saddle River; the blocks behind Weehawken, at the
Lincoln Tunnel exit, become a stadium with its parking lots.
Cut: everything else in New Jersey. The new inland edge is a wooded strip, like the Palisades.
Reads tiles_v4 / land_game_v4 / designed_v4, writes tiles_v6 / land_game_v6 / designed_v6 and nj_plan.png."""
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shapefile  # noqa: E402
from shapely.affinity import rotate, translate  # noqa: E402
from shapely.geometry import LineString, Point, Polygon, mapping, shape  # noqa: E402
from shapely.ops import nearest_points, unary_union  # noqa: E402
from shapely.prepared import prep  # noqa: E402
from shapely.strtree import STRtree  # noqa: E402

from common import DL_CENSUS, DL_OSM, PITCH, WINDOW, WORK, to_ll, to_uv, to_xy  # noqa: E402
from layout_v2 import rot_square, warp  # noqa: E402

rd = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))  # noqa: E731
DL_WATER = DL_CENSUS.parent / "dl_water"
tiles = rd(WORK / "tiles_v4.json")
land = shape(rd(WORK / "land_game_v4.geojson")).buffer(0)
designed = rd(WORK / "designed_v4.json")


def county(fips, cut_water):
    shp = shapefile.Reader(str(DL_CENSUS / "cb_2023_us_county_500k.shp"))
    gi = [f[0] for f in shp.fields[1:]].index("GEOID")
    polys = []
    for sr in shp.iterShapeRecords():
        if sr.record[gi] in fips:
            g = shape(sr.shape.__geo_interface__)
            for p in (g.geoms if g.geom_type == "MultiPolygon" else [g]):
                polys.append(Polygon([to_xy(la, lo) for lo, la in p.exterior.coords],
                                     [[to_xy(la, lo) for lo, la in r.coords] for r in p.interiors]).buffer(0))
    out = unary_union(polys)
    if cut_water:
        water = []
        for f in fips:
            for s in shapefile.Reader(str(DL_WATER / f"tl_2023_{f}_areawater.shp")).shapes():
                g = shape(s.__geo_interface__)
                for p in (g.geoms if g.geom_type == "MultiPolygon" else [g]):
                    water.append(Polygon([to_xy(la, lo) for lo, la in p.exterior.coords],
                                         [[to_xy(la, lo) for lo, la in r.coords] for r in p.interiors]).buffer(0))
        out = out.difference(unary_union(water))
    return out


def flat(poly, nd=1):
    out = []
    for x, y in list(poly.exterior.coords)[:-1]:
        out += [round(x, nd), round(y, nd)]
    return out


def parts(g):
    return list(g.geoms) if hasattr(g, "geoms") else [g]


nj_all = prep(county({"34017", "34003"}, False))
TOWNS = {"Bayonne": (40.6687, -74.1143), "JC Greenville": (40.695, -74.088), "JC Bergen-Lafayette": (40.711, -74.068),
         "JC Downtown/Exchange Pl": (40.716, -74.036), "JC Journal Square": (40.733, -74.063), "JC Heights": (40.748, -74.048),
         "Liberty State Park": (40.704, -74.054), "Hoboken": (40.744, -74.032), "Weehawken": (40.769, -74.020),
         "Union City": (40.778, -74.032), "West New York": (40.788, -74.012), "Guttenberg": (40.792, -74.004),
         "North Bergen": (40.804, -74.020), "Secaucus": (40.789, -74.057), "Fairview": (40.813, -73.999),
         "Cliffside Park": (40.822, -73.988), "Edgewater": (40.827, -73.976), "Ridgefield": (40.834, -74.009),
         "Palisades Park": (40.848, -73.998), "Fort Lee": (40.851, -73.970), "Leonia": (40.862, -73.988),
         "Englewood Cliffs": (40.885, -73.952), "Englewood": (40.893, -73.973), "Teaneck": (40.898, -74.016),
         "Kearny": (40.768, -74.145), "Harrison": (40.746, -74.156)}
TXY = {k: to_xy(*v) for k, v in TOWNS.items()}

nj = [t for t in tiles if not t.get("area") and nj_all.contains(Point(*t["rc"]))]
town = {t["id"]: min(TXY, key=lambda k: math.dist(TXY[k], t["rc"])) for t in nj}
maxj = {}
for t in nj:
    maxj[t["i"]] = max(maxj.get(t["i"], -10 ** 9), t["j"])
rank = {t["id"]: maxj[t["i"]] - t["j"] for t in nj}   # 0 = the column on the river

# ---------- V2 Non-Uniform Borough Compression & Cut-Region Rules ----------
CUT_REGIONS = frozenset({"upstate", "rockaways", "city_island"})
CUT_ISLANDS = frozenset({"City Island", "Rockaways"})
CUT_BRIDGES = frozenset({"City Island Bridge", "Marine Parkway Bridge"})
BOROUGH_SCALE_TARGETS = {
    "manhattan": 0.25,       # ~1:4 primary detail centerpiece
    "bronx": 0.25,           # ~1:4 primary detail centerpiece (capped north)
    "brooklyn": 1.0 / 6.0,   # ~1:6 back-to-back neighborhood stitch
    "queens": 1.0 / 7.5,     # ~1:7.5 compact crescent with South Jamaica pulled inward
    "staten_island": 0.16,   # compact North Shore civilian/ferry town
    "new_jersey": 0.12,      # narrow Palisades ridge + waterfront strip, zero turf slots
}
NORTH_BRONX_CAP_Y = 3430.0
NORTH_BRONX_PARKWAY_LOOP = [
    1040.0, 3260.0, 1180.0, 3380.0, 1460.0, 3425.0, 1820.0, 3430.0,
    2190.0, 3415.0, 2520.0, 3330.0, 2710.0, 3140.0, 2755.0, 2860.0, 2680.0, 2560.0,
]


def is_cut_region_xy(x: float, y: float) -> bool:
    """Return True for Upstate, City Island, and Rockaways coordinates cut for v1."""
    if y > 3640.0:  # Upstate
        return True
    if x > 2920.0 and 900.0 < y < 2500.0:  # City Island
        return True
    if y < -3420.0 and x > 1180.0:  # Rockaways
        return True
    if y < -4370.0 and x > 540.0:
        return True
    return False


def compress_borough_xy(x: float, y: float) -> tuple[float, float]:
    """Apply non-uniform borough compression while keeping 1:1 local block scale."""
    if x < -1650.0 and y < -2650.0:  # Staten Island compact North Shore
        return -1950.0 + (x + 2080.0) * 0.52, -2680.0 + (y + 3080.0) * 0.52
    if y < -3750.0 and -1100.0 <= x <= 1250.0:  # Coney Island pulled onto BK shore
        return 50.0 + (x - 50.0) * 0.68, -2980.0 + (y + 4100.0) * 0.62
    x_hudson = -880.0 + (y + 1300.0) * 0.34
    if x < x_hudson - 180.0 and y > -2000.0:  # NJ narrow Palisades + waterfront strip
        river_edge = x_hudson - 160.0
        inland = min(420.0, (river_edge - x) * 0.44)
        return river_edge - inland, y
    x_east_river = -460.0 if y < -1300.0 else (-460.0 + (y + 1300.0) * 0.52)
    if y < 1150.0 and x > x_east_river + 40.0:
        t_bk = max(0.0, min(1.0, (-750.0 - y) / 600.0))
        w_bk = t_bk * t_bk * (3.0 - 2.0 * t_bk)
        t_e = max(0.0, min(1.0, (x - (x_east_river + 40.0)) / 220.0))
        w_e = t_e * t_e * (3.0 - 2.0 * t_e)
        bk_x, bk_y = -220.0 + (x + 220.0) * (4.0 / 6.0), -1650.0 + (y + 1650.0) * (4.0 / 6.0)
        qn_x, qn_y = 580.0 + (x - 580.0) * (4.0 / 7.5), -240.0 + (y + 240.0) * 0.64
        tx = w_bk * bk_x + (1.0 - w_bk) * qn_x
        ty = w_bk * bk_y + (1.0 - w_bk) * qn_y
        return x + (tx - x) * w_e, y + (ty - y) * w_e
    if y > 3200.0:  # North Bronx coastal parkway cap
        return x, 3200.0 + min(230.0, (y - 3200.0) * 0.52)
    return x, y


KEEP_ALL = {"Liberty State Park", "JC Downtown/Exchange Pl", "Hoboken", "Weehawken"}
STRIP = {"West New York", "Guttenberg", "North Bergen", "Fairview", "Cliffside Park", "Edgewater", "Fort Lee",
         "Englewood Cliffs", "Englewood", "Leonia", "Palisades Park"}
ESTATE = {"Fort Lee", "Englewood Cliffs", "Englewood", "Palisades Park", "Edgewater"}
STADIUM: set[str] = set()  # NJ trimmed to narrow Palisades ridge + waterfront strip; zero turf slots


def classify(t):
    tw, r = town[t["id"]], rank[t["id"]]
    if (tw in KEEP_ALL and r <= 1) or (tw in STRIP and r == 0):
        return "keep"
    if tw in ESTATE and r <= 1:
        return "estate"
    return "cut"


cls = {t["id"]: classify(t) for t in nj}
cell = lambda t: rot_square(*to_uv(*t["gc"]), PITCH / 2 + 0.6)  # noqa: E731  (gc is rounded, so overlap a hair)
groups = {k: [t for t in nj if cls[t["id"]] == k] for k in ("keep", "estate", "stadium", "cut")}
print("New Jersey blocks", len(nj), {k: len(v) for k, v in groups.items()})

# ---------- new New Jersey land ----------
keep_cells = unary_union([cell(t) for t in groups["keep"] + groups["estate"]])
site_cells = unary_union([cell(t) for t in groups["stadium"]])
cut_cells = unary_union([cell(t) for t in groups["cut"]])
nj_ids = set(cls)
old_nj = []
for g in parts(land):
    rp = g.representative_point()
    if not nj_all.contains(Point(*warp(rp.x, rp.y))):
        continue
    holds_nj = any(g.intersects(cell(t)) for t in nj)
    if holds_nj or g.area >= 20000:      # small islands like Ellis stay
        old_nj.append(g)
old_nj = unary_union(old_nj)
new_nj = old_nj.intersection(unary_union([keep_cells, site_cells]).buffer(40, join_style=2)).buffer(0)
new_nj = unary_union([p for p in parts(new_nj) if p.area >= 4000])
wood = new_nj.intersection(cut_cells).difference(unary_union([keep_cells, site_cells]).buffer(10, join_style=2))  # past the edge street
wood = [p for p in parts(wood.buffer(0)) if p.geom_type == "Polygon" and p.area >= 300]
land6 = unary_union([land.difference(old_nj.buffer(0.5)), new_nj]).buffer(0)
print(f"New Jersey land {old_nj.area/1e6:.2f} -> {new_nj.area/1e6:.2f} km2, whole map {land.area/1e6:.2f} -> {land6.area/1e6:.2f} km2, wooded edge {sum(p.area for p in wood)/1e4:.1f} ha")

# ---------- the estate district: real mansion streets, one 120 m sample per block ----------
bergen = county({"34003"}, True)
bergen_p = prep(bergen)
RESISH = {"house", "detached", "residential", "yes", "semidetached_house", "villa", "mansion"}
NONRES = {"commercial", "office", "retail", "industrial", "warehouse", "school", "church", "hospital", "university",
          "college", "public", "civic", "government", "hotel", "supermarket", "apartments"}
bpolys, btags = [], []
for el in rd(DL_OSM / "v6b_estates.json").get("elements", []):
    c = [to_xy(p["lat"], p["lon"]) for p in el.get("geometry", []) if p]
    if el.get("type") != "way" or len(c) < 4:
        continue
    p = Polygon(c).buffer(0)
    if p.is_empty or p.geom_type != "Polygon" or p.area < 25:
        continue
    bpolys.append(p)
    btags.append(el.get("tags", {}).get("building", "yes"))
btree = STRtree(bpolys)
EST = [(40.895, -73.975, 40.990, -73.905), (40.995, -74.125, 41.045, -74.075)]
cands = []
for s_, w_, n_, e_ in EST:
    xs = [to_uv(*to_xy(la, lo)) for la, lo in [(s_, w_), (s_, e_), (n_, w_), (n_, e_)]]
    u0, u1 = min(p[0] for p in xs), max(p[0] for p in xs)
    v0, v1 = min(p[1] for p in xs), max(p[1] for p in xs)
    u = u0 + 60
    while u < u1 - 60:
        v = v0 + 60
        while v < v1 - 60:
            win = rot_square(u, v, WINDOW / 2)
            if all(bergen_p.contains(Point(x, y)) for x, y in list(win.exterior.coords)[:4]) and bergen_p.contains(win.centroid):
                big, small, bad, n = [], 0, 0.0, 0
                for k in btree.query(win):
                    p = bpolys[k]
                    if not win.contains(p.representative_point()):
                        continue
                    a, tg = p.area, btags[k]
                    if a >= 120:
                        n += 1
                    if tg in NONRES or a > 2500:
                        bad += a
                    elif tg in RESISH and 280 <= a <= 2500:
                        big.append(a)
                    elif tg in RESISH and 120 <= a < 280:
                        small += 1
                if big and bad == 0 and n <= 6:
                    score = sum(min(a, 1500) for a in big) - 150 * small
                    if score > 0:
                        cands.append((score, u, v, len(big), win))
            v += 50
        u += 50
cands.sort(key=lambda c: -c[0])
chosen = []
for c in cands:
    if all(not c[4].intersects(o[4]) for o in chosen):
        chosen.append(c)
    if len(chosen) >= len(groups["estate"]):
        break
est_tiles = sorted(groups["estate"], key=lambda t: (rank[t["id"]], -t["i"]))
estate_ids = {}
for t, c in zip(est_tiles, chosen):
    _, u, v, nbig, win = c
    rx, ry = win.centroid.x, win.centroid.y
    lls = [to_ll(x, y) for x, y in list(win.exterior.coords)[:-1]]
    estate_ids[t["id"]] = {"rc": [round(rx, 2), round(ry, 2)], "area": "estates", "estate": True,
                           "bbox": [min(p[0] for p in lls), min(p[1] for p in lls), max(p[0] for p in lls), max(p[1] for p in lls)]}
print(f"estate candidates {len(cands)}, chosen {len(chosen)} for {len(est_tiles)} blocks, "
      f"mansions in them {sum(c[3] for c in chosen)}, from Saddle River {sum(1 for c in chosen if to_ll(c[4].centroid.x, c[4].centroid.y)[0] > 40.99)}")

# ---------- the stadium and its lots ----------
site = site_cells.buffer(-10, join_style=2)
stad_local, arena_local, real_lots = None, None, []
mf = DL_OSM / "v6_meadowlands.json"
if mf.exists():
    named = {}
    for el in rd(mf).get("elements", []):
        t = el.get("tags", {})
        c = [to_xy(p["lat"], p["lon"]) for p in el.get("geometry", []) if p]
        if el.get("type") != "way" or len(c) < 4 or not (t.get("building") == "stadium" or t.get("leisure") == "stadium"):
            continue
        p = Polygon(c).buffer(0)
        if p.geom_type == "Polygon":
            named[t.get("name", "")] = p
    for key, var in (("MetLife Stadium", "stad"), ("Meadowlands Arena", "arena")):
        if key in named:
            c = named[key].centroid
            g = translate(named[key], -c.x, -c.y)
            if var == "stad":
                stad_local = g
            else:
                arena_local = g
real_outline = stad_local is not None
if stad_local is None:      # fallback: a bowl the size of the real one
    from shapely.affinity import scale as _sc
    stad_local = _sc(Point(0, 0).buffer(1, 64), 150, 128)
print(f"stadium footprint {stad_local.area:.0f} m2 ({'real outline' if real_outline else 'stand-in oval'})")


def long_axis(g):
    r = g.minimum_rotated_rectangle
    pts = list(r.exterior.coords)[:4]
    e = [(pts[i], pts[i + 1]) for i in range(3)]
    a, b = max(e[:2], key=lambda ab: math.dist(*ab))
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))


print("stadium site pieces", [round(p.area) for p in parts(site)])
site = max(parts(site), key=lambda p: p.area)
inner = site.buffer(-14)
best = None
minx, miny, maxx, maxy = site.bounds
for rot in [long_axis(site) - long_axis(stad_local) + k for k in (0, 90, 29, 119, 15, 45, 75, 105)]:
    stad_r = rotate(stad_local, rot, origin=(0, 0))
    y = miny
    while y <= maxy:
        x = minx
        while x <= maxx:
            g = translate(stad_r, x, y)
            if inner.contains(g):
                d = site.exterior.distance(g)
                if best is None or d > best[0]:
                    best = (d, g)
            x += 8
        y += 8
    if best:
        break
stadium = best[1] if best else None
print("stadium placed:", stadium is not None, "site", round(site.area), "m2", "bbox", [round(v) for v in site.bounds])
# the concert arena next door, wherever it fits best in the rest of the site
arena = None
if stadium is not None and arena_local is not None:
    room = site.buffer(-14).difference(stadium.buffer(40))
    bx = None
    for rot in (0, 29, 60, 90, 119, 150):
        ar = rotate(arena_local, rot, origin=(0, 0))
        y = miny
        while y <= maxy:
            x = minx
            while x <= maxx:
                g = translate(ar, x, y)
                if room.contains(g):
                    d = stadium.distance(g)
                    if bx is None or d < bx[0]:
                        bx = (d, g)
                x += 8
            y += 8
    arena = bx[1] if bx else None
print("arena placed:", arena is not None, round(arena.area) if arena else "")
taken = unary_union([g.buffer(22) for g in (stadium, arena) if g is not None])
lots = [p for p in parts(site.difference(taken).buffer(0)) if p.geom_type == "Polygon" and p.area > 800] if stadium else [site]

# ---------- bridges: Staten Island's second bridge used to land in Bayonne ----------
bridges = []
narrows = next((b for b in designed["bridges"] if b["n"] == "Narrows Bridge"), None)
for b in designed["bridges"]:
    if b["n"] == "Kill Van Kull Bridge" and land6.distance(Point(b["c"][2], b["c"][3])) > 25:
        si = next(g for g in parts(land6) if g.distance(Point(b["c"][0], b["c"][1])) < 30)
        main = unary_union([g for g in parts(land6) if g.area > 1e6 and not g.equals(si)])
        p1, p2 = nearest_points(si.buffer(-25), main.buffer(-25))
        if narrows and math.dist((p2.x, p2.y), narrows["c"][2:4]) < 1500:
            print("Kill Van Kull bridge dropped: its landing is gone and the Narrows already reach Brooklyn")
            continue
        b = {**b, "c": [round(p1.x, 1), round(p1.y, 1), round(p2.x, 1), round(p2.y, 1)]}
        print("Kill Van Kull bridge re-aimed, length", round(p1.distance(p2)))
    bridges.append(b)

# ---------- write ----------
tiles6 = []
for t in tiles:
    k = cls.get(t["id"])
    if k in ("cut", "stadium"):
        continue
    tiles6.append({**t, **estate_ids[t["id"]]} if t["id"] in estate_ids else t)
d6 = {**designed, "bridges": bridges,
      "stadium": {"o": flat(stadium), "h": 46} if stadium else None,
      "arena": {"o": flat(arena), "h": 30} if arena else None,
      "lots": [flat(p) for p in lots], "site": [flat(p) for p in parts(site)],
      "nj_wood": [flat(p) for p in wood],
      "nj_counts": {k: len(v) for k, v in groups.items()}, "estates": len(estate_ids)}
(WORK / "tiles_v6.json").write_text(json.dumps(tiles6), encoding="utf-8")
(WORK / "land_game_v6.geojson").write_text(json.dumps(mapping(land6)), encoding="utf-8")
(WORK / "designed_v6.json").write_text(json.dumps(d6), encoding="utf-8")
print("tiles", len(tiles), "->", len(tiles6))

# ---------- picture of the plan ----------
try:
    from PIL import Image, ImageDraw
    xs = [t["gc"][0] for t in nj]
    ys = [t["gc"][1] for t in nj]
    X0, X1, Y0, Y1 = min(xs) - 500, max(xs) + 900, min(ys) - 300, max(ys) + 300
    K = 0.45
    im = Image.new("RGB", (int((X1 - X0) * K), int((Y1 - Y0) * K)), (170, 200, 225))
    d = ImageDraw.Draw(im)
    P = lambda x, y: ((x - X0) * K, (Y1 - y) * K)  # noqa: E731
    for g in parts(land):
        d.polygon([P(x, y) for x, y in g.exterior.coords], fill=(236, 233, 224))
    for g in parts(land6):
        d.polygon([P(x, y) for x, y in g.exterior.coords], fill=(205, 203, 195))
    COL = {"keep": (120, 140, 170), "estate": (215, 170, 50), "stadium": (220, 80, 70), "cut": (240, 238, 232)}
    for t in nj:
        cu, cv = to_uv(*t["gc"])
        sq = rot_square(cu, cv, PITCH / 2 - 7)
        d.polygon([P(x, y) for x, y in sq.exterior.coords], fill=COL[cls[t["id"]]])
    for p in wood:
        d.polygon([P(x, y) for x, y in p.exterior.coords], fill=(90, 125, 75))
    for o in lots:
        d.polygon([P(x, y) for x, y in o.exterior.coords], fill=(150, 150, 150))
    for g in (stadium, arena):
        if g is not None:
            d.polygon([P(x, y) for x, y in g.exterior.coords], fill=(250, 250, 250), outline=(0, 0, 0))
    im.save(WORK / "nj_plan.png")
except Exception as e:  # noqa: BLE001
    print("no picture:", e)
