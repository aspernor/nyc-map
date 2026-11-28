"""Version 3 layout: widen Brooklyn south-east (Flatbush, Brownsville, East New York, Canarsie)
and add three islands (Coney Island + Brighton Beach, Staten Island's north shore, City Island).
Writes tiles_v3.json, land_game_v3.geojson and designed.json (bridges, ferries)."""
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shapefile  # noqa: E402
from shapely.affinity import affine_transform, scale as sscale  # noqa: E402
from shapely.geometry import LineString, Point, Polygon, mapping, shape  # noqa: E402
from shapely.ops import nearest_points, unary_union  # noqa: E402

from common import DL_CENSUS, PITCH, SCALE, WINDOW, WORK, from_uv, to_ll, to_uv, to_xy  # noqa: E402
from layout_v2 import rot_square  # noqa: E402

DL_WATER = DL_CENSUS.parent / "dl_water"
rd = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))  # noqa: E731


def county_land(fips_set):
    shp = shapefile.Reader(str(DL_CENSUS / "cb_2023_us_county_500k.shp"))
    gi = [f[0] for f in shp.fields[1:]].index("GEOID")
    polys = []
    for sr in shp.iterShapeRecords():
        if sr.record[gi] in fips_set:
            g = shape(sr.shape.__geo_interface__)
            for p in (g.geoms if g.geom_type == "MultiPolygon" else [g]):
                polys.append(Polygon([to_xy(la, lo) for lo, la in p.exterior.coords],
                                     [[to_xy(la, lo) for lo, la in r.coords] for r in p.interiors]).buffer(0))
    water = []
    for f in fips_set:
        for s in shapefile.Reader(str(DL_WATER / f"tl_2023_{f}_areawater.shp")).shapes():
            g = shape(s.__geo_interface__)
            for p in (g.geoms if g.geom_type == "MultiPolygon" else [g]):
                water.append(Polygon([to_xy(la, lo) for lo, la in p.exterior.coords],
                                     [[to_xy(la, lo) for lo, la in r.coords] for r in p.interiors]).buffer(0))
    return unary_union(polys).difference(unary_union(water)).buffer(-4).buffer(4)


def ll_poly(pts):
    return Polygon([to_xy(la, lo) for la, lo in pts])


def big_parts(g, min_area):
    parts = g.geoms if hasattr(g, "geoms") else [g]
    return unary_union([p for p in parts if p.area >= min_area])


land_game = shape(rd(WORK / "land_game.geojson")).buffer(0)
tiles = rd(WORK / "tiles_v2.json")
have = {(t["i"], t["j"]) for t in tiles}

kings_bronx = county_land({"36047", "36005"})
richmond = county_land({"36085"})

# ---------- 1. Brooklyn south-east lobe (same global scale, joins the existing map) ----------
lobe = ll_poly([(40.7000, -73.9350), (40.6935, -73.8900), (40.6850, -73.8560), (40.6600, -73.8540),
                (40.6420, -73.8700), (40.6285, -73.8950), (40.6290, -73.9400), (40.6340, -73.9750),
                (40.6530, -73.9860), (40.6700, -73.9700)])
lobe_real = big_parts(kings_bronx.intersection(lobe), 20000)
lobe_game = sscale(lobe_real, SCALE, SCALE, origin=(0, 0)).buffer(0)
land_v3 = unary_union([land_game, lobe_game]).buffer(0)

new_tiles = []


def add_tiles(game_land, warp, tag, extra=None):
    minx, miny, maxx, maxy = game_land.bounds
    cs = [to_uv(x, y) for x, y in [(minx, miny), (minx, maxy), (maxx, miny), (maxx, maxy)]]
    i0, i1 = math.floor(min(c[0] for c in cs) / PITCH) - 1, math.ceil(max(c[0] for c in cs) / PITCH) + 1
    j0, j1 = math.floor(min(c[1] for c in cs) / PITCH) - 1, math.ceil(max(c[1] for c in cs) / PITCH) + 1
    n = 0
    for i in range(i0, i1 + 1):
        for j in range(j0, j1 + 1):
            if (i, j) in have:
                continue
            gu, gv = i * PITCH, j * PITCH
            cell = rot_square(gu, gv, PITCH / 2)
            if cell.intersection(game_land).area < 0.2 * PITCH * PITCH:
                continue
            gx, gy = from_uv(gu, gv)
            rx, ry = warp(gx, gy)
            ru, rv = to_uv(rx, ry)
            win = rot_square(ru, rv, WINDOW / 2)
            lls = [to_ll(x, y) for x, y in win.exterior.coords[:-1]]
            have.add((i, j))
            new_tiles.append({"id": len(tiles) + len(new_tiles), "i": i, "j": j, "gc": [round(gx, 2), round(gy, 2)],
                              "rc": [round(rx, 2), round(ry, 2)], "new": True, "area": tag,
                              "bbox": [min(p[0] for p in lls), min(p[1] for p in lls), max(p[0] for p in lls), max(p[1] for p in lls)]})
            n += 1
    return n


print("lobe tiles", add_tiles(lobe_game, lambda gx, gy: (gx / SCALE, gy / SCALE), "brooklyn-east"))

# ---------- 2. islands: real clip, local scale, placed by an anchor in the game ----------
ISLANDS = [
    ("Coney Island", kings_bronx, [(40.5845, -74.0150), (40.5845, -73.9290), (40.5650, -73.9290), (40.5650, -74.0150)], 0.30),
    ("Staten Island", richmond, [(40.6500, -74.1700), (40.6500, -74.0550), (40.6150, -74.0550), (40.6150, -74.1700)], 0.25),
    ("City Island", kings_bronx, [(40.8600, -73.7950), (40.8600, -73.7770), (40.8350, -73.7770), (40.8350, -73.7950)], 0.50),
]
designed = {"bridges": [], "ferries": [], "islands": []}


def place_island(name, src, clip, s):
    real = big_parts(src.intersection(ll_poly(clip)), 15000)
    c = real.centroid
    local = affine_transform(real, [s, 0, 0, s, -c.x * s, -c.y * s])  # centred at origin, local scale
    w = local.bounds
    if name == "Coney Island":
        ax = c.x * SCALE  # keep its east-west position under Brooklyn
        strip = land_v3.intersection(Polygon([(ax - 700, -1e5), (ax + 700, -1e5), (ax + 700, 1e5), (ax - 700, 1e5)]))
        south = strip.bounds[1]
        ay = south - 420 - w[3]
    elif name == "City Island":
        hy = to_xy(40.8150, -73.8900)[1] * SCALE  # beside Hunts Point
        strip = land_v3.intersection(Polygon([(-1e5, hy - 400), (1e5, hy - 400), (1e5, hy + 400), (-1e5, hy + 400)]))
        ax = strip.bounds[2] + 380 - w[0]
        ay = hy
    else:
        ax, ay = c.x * SCALE, c.y * SCALE
    for _ in range(60):  # push away until there is open water around it
        g = translate_geom(local, ax, ay)
        d = g.distance(land_v3)
        if d >= 300:
            break
        p1, p2 = nearest_points(g, land_v3)
        vx, vy = p1.x - p2.x, p1.y - p2.y
        L = math.hypot(vx, vy) or 1
        ax += vx / L * 60
        ay += vy / L * 60
    g = translate_geom(local, ax, ay).buffer(0)
    print(f"{name}: real {real.area/1e6:.2f} km2 -> game {g.area/1e6:.2f} km2, gap to mainland {g.distance(land_v3):.0f} m")
    return real, c, s, (ax, ay), g


def translate_geom(geom, ax, ay):
    return affine_transform(geom, [1, 0, 0, 1, ax, ay])


island_geoms = []
for name, src, clip, s in ISLANDS:
    real, c, s_, (ax, ay), g = place_island(name, src, clip, s)
    island_geoms.append((name, g))
    warp = (lambda c, s_, ax, ay: (lambda gx, gy: (c.x + (gx - ax) / s_, c.y + (gy - ay) / s_)))(c, s_, ax, ay)
    print("  tiles", add_tiles(g, warp, name))
    designed["islands"].append({"n": name, "real_c": [c.x, c.y], "s": s_, "anchor": [ax, ay]})
    land_v3 = unary_union([land_v3, g]).buffer(0)

mainland = land_v3.difference(unary_union([g.buffer(1) for _, g in island_geoms]))


def bridge_between(a, b, name, H):
    p1, p2 = nearest_points(a.buffer(-25), b.buffer(-25))
    ln = LineString([p1, p2])
    designed["bridges"].append({"n": name, "r": False, "H": H, "c": [round(p1.x, 1), round(p1.y, 1), round(p2.x, 1), round(p2.y, 1)]})
    print(f"bridge {name}: {ln.length:.0f} m")


geo = dict(island_geoms)
bridge_between(geo["Coney Island"], mainland, "Ocean Parkway Causeway", 16)
bridge_between(geo["City Island"], mainland, "City Island Bridge", 14)
# Staten Island: one bridge to whichever mainland shore is nearest, a second to Brooklyn if reasonable
bridge_between(geo["Staten Island"], mainland, "Kill Van Kull Bridge", 46)
bk = mainland.intersection(Polygon([(x, y) for x, y in [(-1e4, -1e4), (1e4, -1e4), (1e4, to_xy(40.70, 0)[1] * SCALE), (-1e4, to_xy(40.70, 0)[1] * SCALE)]]))
bk = bk.intersection(Polygon([(to_xy(0, -74.03)[0] * SCALE, -1e4), (1e4, -1e4), (1e4, 1e4), (to_xy(0, -74.03)[0] * SCALE, 1e4)]))
if not bk.is_empty and geo["Staten Island"].distance(bk) < 2600:
    bridge_between(geo["Staten Island"], bk, "Narrows Bridge", 62)

tiles_v3 = tiles + new_tiles
(WORK / "tiles_v3.json").write_text(json.dumps(tiles_v3), encoding="utf-8")
(WORK / "land_game_v3.geojson").write_text(json.dumps(mapping(land_v3)), encoding="utf-8")
(WORK / "designed.json").write_text(json.dumps(designed), encoding="utf-8")
lo, hi = [], []
for t in new_tiles:
    lo.append(t["bbox"][:2]); hi.append(t["bbox"][2:])
print("new tiles total", len(new_tiles), " land v3 km2", round(land_v3.area / 1e6, 2),
      " extent km", [round((land_v3.bounds[2] - land_v3.bounds[0]) / 1000, 2), round((land_v3.bounds[3] - land_v3.bounds[1]) / 1000, 2)])
