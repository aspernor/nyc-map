"""Real-height ground for the whole city: a 20 m grid over every piece of land, each point taken from
the real place the map shows there (zones and islands included), coloured by what covers it.
Usage: city_terrain.py <map dir>  -> writes city-terrain.json"""
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shapely.geometry import Point, Polygon, shape  # noqa: E402
from shapely.ops import unary_union  # noqa: E402
from shapely.prepared import prep  # noqa: E402

from common import PITCH, WORK, to_ll, to_uv  # noqa: E402
from dem import elev  # noqa: E402
from layout_v2 import warp  # noqa: E402

D = Path(sys.argv[1])
STEP = 20.0
rd = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))  # noqa: E731
land = shape(rd(WORK / "land_game_v6.geojson")).buffer(0)
tiles = rd(WORK / "tiles_v6.json")
designed = rd(WORK / "designed_v6.json")
country = rd(WORK / "country.json")
base = rd(D / "city-base.json")
islands = {i["n"]: i for i in designed["islands"]}
cells = {(t["i"], t["j"]): t.get("area") for t in tiles}
corridor = Polygon(list(zip(country["corridor"][0::2], country["corridor"][1::2])))
link_real = warp(country["link"][0], country["link"][1])
LINK_H = max(0.5, elev(*to_ll(*link_real)))


def area_of(gx, gy):
    u, v = to_uv(gx, gy)
    i, j = round(u / PITCH), round(v / PITCH)
    for di, dj in [(0, 0), (1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1)]:
        if (i + di, j + dj) in cells:
            return cells[(i + di, j + dj)]
    return None


def real_of(gx, gy):
    a = area_of(gx, gy)
    if a in islands:
        isl = islands[a]
        return isl["real_c"][0] + (gx - isl["anchor"][0]) / isl["s"], isl["real_c"][1] + (gy - isl["anchor"][1]) / isl["s"]
    return warp(gx, gy)


def poly(c):
    return Polygon(list(zip(c[0::2], c[1::2])))


cover = {}
for r in base:
    if r["k"] == "area":
        cover.setdefault(r["t"], []).append(poly(r["o"]))
    elif r["k"] == "proj":
        cover.setdefault("lawn", []).append(poly(r["o"]))
    elif r["k"] in ("plaza", "pad"):
        cover.setdefault(r["k"], []).append(poly(r["o"]))
    elif r["k"] == "site":   # stadium grounds: one flat pad
        cover.setdefault("pad", []).append(poly(r["o"]))
ORDER = ["plaza", "pad", "lawn", "water", "beach", "park", "wood", "cemetery"]
IDX = {"land": 0, "park": 1, "wood": 2, "cemetery": 3, "water": 4, "beach": 5, "lawn": 6, "plaza": 7, "pad": 8}
prepped = {k: prep(unary_union(v)) for k, v in cover.items() if v}
pland = prep(land)
pcorr = prep(corridor)
not_corr = prep(land.difference(corridor))

x0, y0, x1, y1 = land.bounds
nx, ny = int((x1 - x0) / STEP) + 2, int((y1 - y0) / STEP) + 2
# which cells are land
mask = [False] * ((nx - 1) * (ny - 1))
need = set()
for j in range(ny - 1):
    for i in range(nx - 1):
        if pland.contains(Point(x0 + (i + 0.5) * STEP, y0 + (j + 0.5) * STEP)):
            mask[j * (nx - 1) + i] = True
            need.update({(i, j), (i + 1, j), (i, j + 1), (i + 1, j + 1)})
print("grid", nx, "x", ny, "land cells", sum(mask))

H = [0.0] * (nx * ny)
L = [0] * (nx * ny)
for (i, j) in need:
    gx, gy = x0 + i * STEP, y0 + j * STEP
    p = Point(gx, gy)
    if pcorr.contains(p) and not not_corr.contains(p):
        H[j * nx + i] = LINK_H
        continue
    rx, ry = real_of(gx, gy)
    h = elev(*to_ll(rx, ry))
    kind = "land"
    for k in ORDER:
        if k in prepped and prepped[k].contains(p):
            kind = k
            break
    H[j * nx + i] = max(0.4, h) if kind != "water" else max(0.2, h)
    L[j * nx + i] = IDX[kind]

# soften the steps where neighbouring blocks were sampled far apart
H2 = H[:]
for (i, j) in need:
    acc, n = 0.0, 0
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            if (i + di, j + dj) in need:
                acc += H[(j + dj) * nx + i + di]
                n += 1
    H2[j * nx + i] = acc / n
# flat pads for the plaza and runway at their own height
for k in ("plaza", "pad"):
    for pol in cover.get(k, []):
        c = pol.centroid
        rx, ry = real_of(c.x, c.y)
        hh = max(0.4, elev(*to_ll(rx, ry)))
        for (i, j) in need:
            if pol.buffer(STEP).contains(Point(x0 + i * STEP, y0 + j * STEP)):
                H2[j * nx + i] = hh

# run-length mask: alternating counts of non-land and land cells
runs, cur, n = [], False, 0
for m in mask:
    if m == cur:
        n += 1
    else:
        runs.append(n)
        cur, n = m, 1
runs.append(n)
hmax = max(H2)
rec = {"k": "terrain", "x0": round(x0, 1), "y0": round(y0, 1), "step": STEP, "nx": nx, "ny": ny,
       "h": [int(round(v * 10)) for v in H2], "lc": L, "mask": runs, "linkH": round(LINK_H, 1)}
with open(D / "city-terrain.json", "w", encoding="utf-8") as fh:
    fh.write("[\n" + json.dumps(rec, separators=(",", ":")) + "\n]\n")
print(f"max ground height {hmax:.1f} m, link height {LINK_H:.1f} m, file {(D / 'city-terrain.json').stat().st_size/1e6:.2f} MB")
