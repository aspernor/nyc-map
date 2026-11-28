"""Version 5 layout: add the Rockaways (beach town, Queens) as an island south of Brooklyn and
place an upstate open-country region (Bear Mountain / Harriman, Hudson Valley) north of the Bronx.
Reads tiles_v3 / land_game_v3 / designed.json, writes tiles_v4, land_game_v4, country.json, designed_v4.json."""
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shapely.affinity import affine_transform  # noqa: E402
from shapely.geometry import LineString, Polygon, mapping, shape  # noqa: E402
from shapely.ops import nearest_points, unary_union  # noqa: E402

from common import PITCH, SCALE, WINDOW, WORK, from_uv, to_ll, to_uv, to_xy  # noqa: E402
from layout_v2 import rot_square  # noqa: E402
from layout_v3 import big_parts, county_land, ll_poly  # noqa: E402  (importing also re-runs v3 layout, harmless)

rd = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))  # noqa: E731
tiles = rd(WORK / "tiles_v3.json")
land = shape(rd(WORK / "land_game_v3.geojson")).buffer(0)
designed = rd(WORK / "designed.json")
have = {(t["i"], t["j"]) for t in tiles}
new_tiles = []


def add_tiles(game_land, warp, tag):
    minx, miny, maxx, maxy = game_land.bounds
    cs = [to_uv(x, y) for x, y in [(minx, miny), (minx, maxy), (maxx, miny), (maxx, maxy)]]
    n = 0
    for i in range(math.floor(min(c[0] for c in cs) / PITCH) - 1, math.ceil(max(c[0] for c in cs) / PITCH) + 2):
        for j in range(math.floor(min(c[1] for c in cs) / PITCH) - 1, math.ceil(max(c[1] for c in cs) / PITCH) + 2):
            if (i, j) in have:
                continue
            gu, gv = i * PITCH, j * PITCH
            if rot_square(gu, gv, PITCH / 2).intersection(game_land).area < 0.2 * PITCH * PITCH:
                continue
            gx, gy = from_uv(gu, gv)
            rx, ry = warp(gx, gy)
            ru, rv = to_uv(rx, ry)
            lls = [to_ll(x, y) for x, y in rot_square(ru, rv, WINDOW / 2).exterior.coords[:-1]]
            have.add((i, j))
            new_tiles.append({"id": len(tiles) + len(new_tiles), "i": i, "j": j, "gc": [round(gx, 2), round(gy, 2)],
                              "rc": [round(rx, 2), round(ry, 2)], "new": True, "area": tag,
                              "bbox": [min(p[0] for p in lls), min(p[1] for p in lls), max(p[0] for p in lls), max(p[1] for p in lls)]})
            n += 1
    return n


def push_clear(local, ax, ay, others, gap):
    for _ in range(80):
        g = affine_transform(local, [1, 0, 0, 1, ax, ay])
        if g.distance(others) >= gap:
            return ax, ay, g
        p1, p2 = nearest_points(g, others)
        vx, vy = p1.x - p2.x, p1.y - p2.y
        L = math.hypot(vx, vy) or 1
        ax += vx / L * 50
        ay += vy / L * 50
    return ax, ay, affine_transform(local, [1, 0, 0, 1, ax, ay])


# ---------- the Rockaways: beach town, boardwalk, dunes, Far Rockaway ----------
queens = county_land({"36081"})
rock_real = big_parts(queens.intersection(ll_poly([(40.6120, -73.9450), (40.6120, -73.7350), (40.5400, -73.7350), (40.5400, -73.9450)])), 30000)
S_R = 0.22
c = rock_real.centroid
local = affine_transform(rock_real, [S_R, 0, 0, S_R, -c.x * S_R, -c.y * S_R])
# nearest spot to its real (shrunk) position that leaves 320-420 m of open water around it
gx0, gy0 = c.x * SCALE, c.y * SCALE
best = None
land_s = land.simplify(20)
local_s = local.simplify(20)
for dx in range(-2400, 2401, 150):
    for dy in range(-2400, 1201, 150):
        g = affine_transform(local_s, [1, 0, 0, 1, gx0 + dx, gy0 + dy])
        d = g.distance(land_s)
        if 320 <= d <= 420:
            cost = math.hypot(dx, dy)
            if best is None or cost < best[0]:
                best = (cost, gx0 + dx, gy0 + dy)
ax, ay = best[1], best[2]
rock_game = affine_transform(local, [1, 0, 0, 1, ax, ay]).buffer(0)
n = add_tiles(rock_game, (lambda gx, gy: (c.x + (gx - ax) / S_R, c.y + (gy - ay) / S_R)), "Rockaways")
print(f"Rockaways: real {rock_real.area/1e6:.1f} km2 -> game {rock_game.area/1e6:.2f} km2, tiles {n}, gap {rock_game.distance(land):.0f} m")
designed["islands"].append({"n": "Rockaways", "real_c": [c.x, c.y], "s": S_R, "anchor": [ax, ay]})
p1, p2 = nearest_points(rock_game.buffer(-25), land.buffer(-25))
designed["bridges"].append({"n": "Marine Parkway Bridge", "r": False, "H": 30, "c": [round(p1.x, 1), round(p1.y, 1), round(p2.x, 1), round(p2.y, 1)]})
print(f"bridge to Rockaways: {LineString([p1, p2]).length:.0f} m")
land4 = unary_union([land, rock_game]).buffer(0)

# ---------- upstate open country north of the Bronx (no city blocks: its own terrain) ----------
UP_BBOX = (41.210, -74.100, 41.330, -73.950)   # Bear Mountain, Harriman's east side, Stony Point, the Hudson
S_U = 0.12
s_, w_, n_, e_ = UP_BBOX
up_real = ll_poly([(s_, w_), (s_, e_), (n_, e_), (n_, w_)])
uc = up_real.centroid
up_local = affine_transform(up_real, [S_U, 0, 0, S_U, -uc.x * S_U, -uc.y * S_U])
lw = up_local.bounds
bronx_x = to_xy(40.845, -73.900)[0] * SCALE
strip = land4.intersection(Polygon([(bronx_x - 900, -1e5), (bronx_x + 900, -1e5), (bronx_x + 900, 1e5), (bronx_x - 900, 1e5)]))
north = strip.bounds[3]
uax, uay = bronx_x, north + 280 - lw[1]
up_game = affine_transform(up_local, [1, 0, 0, 1, uax, uay])
# keep it clear of everything else (e.g. City Island to the east)
uax, uay, up_game = push_clear(up_local, uax, uay, land4, 250)
# a parkway corridor joining the Bronx to the country
top_pt = Polygon([(bronx_x - 900, north - 400), (bronx_x + 900, north - 400), (bronx_x + 900, north + 1), (bronx_x - 900, north + 1)]).intersection(land4)
a, b = nearest_points(top_pt, up_game)
corridor = LineString([a, b]).buffer(70, cap_style=2)
print(f"Upstate: real {up_real.area/1e6:.0f} km2 -> game {up_game.area/1e6:.2f} km2, parkway {a.distance(b):.0f} m")

country = {"bbox": UP_BBOX, "s": S_U, "real_c": [uc.x, uc.y], "anchor": [uax, uay],
           "o": [round(v, 1) for xy in list(up_game.exterior.coords)[:-1] for v in xy],
           "link": [round(a.x, 1), round(a.y, 1), round(b.x, 1), round(b.y, 1)],
           "corridor": [round(v, 1) for xy in list(corridor.exterior.coords)[:-1] for v in xy]}
(WORK / "country.json").write_text(json.dumps(country), encoding="utf-8")
(WORK / "tiles_v4.json").write_text(json.dumps(tiles + new_tiles), encoding="utf-8")
(WORK / "land_game_v4.geojson").write_text(json.dumps(mapping(unary_union([land4, corridor]).buffer(0))), encoding="utf-8")
(WORK / "designed_v4.json").write_text(json.dumps(designed), encoding="utf-8")
print("new tiles", len(new_tiles))
