"""The Towns' four pillars as map layers: storefront slots (run a business), property types
(own your place) and crew blocks (hold a block), with counts per neighbourhood.
Usage: layers.py <map dir>   (reads city-*.json there, writes city-layers.json)"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shapely.geometry import LineString, Point, Polygon, shape  # noqa: E402
from shapely.ops import nearest_points, unary_union  # noqa: E402
from shapely.prepared import prep  # noqa: E402
from shapely.strtree import STRtree  # noqa: E402

from common import PITCH, WORK, from_uv, to_uv  # noqa: E402

D = Path(sys.argv[1])
rd = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))  # noqa: E731
base = rd(D / "city-base.json")
blds = rd(D / "city-buildings.json")
streets = rd(D / "city-streets.json")
tiles = rd(WORK / "tiles_v6.json")
land = shape(rd(WORK / "land_game_v6.geojson")).buffer(0)


def poly(c):
    return Polygon(list(zip(c[0::2], c[1::2])))


places = [(r["n"], r["x"], r["y"]) for r in base if r["k"] == "place"]


def hood(x, y):
    return min(range(len(places)), key=lambda i: (places[i][1] - x) ** 2 + (places[i][2] - y) ** 2)


bp = [poly(b[2:]) for b in blds]
btree = STRtree(bp)

# ---------- property type per building ----------
# 0 other, 1 row house / brownstone, 2 apartment building, 3 house with yard or garage, 4 project tower, 5 estate
cls = []
for i, b in enumerate(blds):
    h, ty, g = b[0], b[1], bp[i]
    if ty == 5:
        cls.append(4)
        continue
    if ty == 6:
        cls.append(5)
        continue
    if ty not in (0, 4) or h > 120:
        cls.append(0)
        continue
    a = g.area
    detached = sum(1 for j in btree.query(g.buffer(2.5)) if j != i and bp[j].distance(g) < 2.5) == 0
    if h <= 12 and 50 <= a <= 260 and detached:
        cls.append(3)
    elif 6 <= h <= 20 and 45 <= a <= 260:
        cls.append(1)
    elif h > 20 or a > 260:
        cls.append(2)
    else:
        cls.append(0)

# ---------- storefront slots: ground floors facing the busy streets ----------
main = [LineString(list(zip(s[1::2], s[2::2]))) for s in streets if s[0] >= 13]
main_buf = prep(unary_union([m.buffer(m_w / 2 + 4) for m, m_w in zip(main, [s[0] for s in streets if s[0] >= 13])]))
mtree = STRtree(main)
stores = []
for i, b in enumerate(blds):
    h, ty, g = b[0], b[1], bp[i]
    if ty in (2, 3, 5, 6) or not (6 <= h <= 60) or not (60 <= g.area <= 2500):
        continue
    if not main_buf.intersects(g):
        continue
    near = mtree.nearest(g.centroid)
    p, _ = nearest_points(g.exterior, main[near])
    stores.append({"k": "store", "x": round(p.x, 1), "y": round(p.y, 1), "nb": hood(p.x, p.y)})

# ---------- crew blocks: every city block, typed by what's on it ----------
parks = prep(unary_union([poly(r["o"]) for r in base if r["k"] == "area" and r["t"] in ("park", "wood", "cemetery")]))
park_geom = unary_union([poly(r["o"]) for r in base if r["k"] == "area" and r["t"] in ("park", "wood", "cemetery")])
store_pts = STRtree([Point(s["x"], s["y"]) for s in stores]) if stores else None
blocks = []
for t in tiles:
    cu, cv = to_uv(*t["gc"])
    cell = Polygon([from_uv(cu + a * PITCH / 2, cv + b * PITCH / 2) for a, b in [(-1, -1), (1, -1), (1, 1), (-1, 1)]]).intersection(land)
    if cell.is_empty or cell.area < 2000:
        continue
    if cell.geom_type != "Polygon":
        cell = max(cell.geoms, key=lambda q: q.area)
    inside = [i for i in btree.query(cell) if cell.contains(bp[i].representative_point())]
    c = [cls[i] for i in inside]
    tys = [blds[i][1] for i in inside]
    nstore = len(store_pts.query(cell)) if store_pts is not None else 0
    park_share = cell.intersection(park_geom).area / cell.area if parks.intersects(cell) else 0
    if 4 in c:
        kind = "proj"
    elif 5 in c:
        kind = "estate"
    elif park_share > 0.5:
        kind = "park"
    elif not inside:
        kind = "open"
    elif tys.count(2) > len(tys) / 2:
        kind = "ind"
    elif nstore >= 4:
        kind = "com"
    elif sum(1 for v in c if v in (1, 2, 3)) >= max(3, 0.6 * len(c)):
        kind = "res"
    else:
        kind = "mixed"
    o = []
    for x, y in list(cell.simplify(1).exterior.coords)[:-1]:
        o += [round(x, 1), round(y, 1)]
    blocks.append({"k": "block", "t": kind, "o": o, "nb": hood(cell.centroid.x, cell.centroid.y),
                   "res": sum(1 for v in c if v in (1, 2, 3)), "st": nstore})

# ---------- per-neighbourhood table ----------
stats = {}
for i, b in enumerate(blds):
    g = bp[i].centroid
    s = stats.setdefault(hood(g.x, g.y), {"store": 0, "row": 0, "apt": 0, "house": 0, "proj": 0, "estate": 0, "blocks": 0, "crew": 0})
    s[{1: "row", 2: "apt", 3: "house", 4: "proj", 5: "estate"}.get(cls[i], "x")] = s.get({1: "row", 2: "apt", 3: "house", 4: "proj", 5: "estate"}.get(cls[i], "x"), 0) + 1
for s_ in stores:
    stats.setdefault(s_["nb"], {"store": 0, "row": 0, "apt": 0, "house": 0, "proj": 0, "blocks": 0, "crew": 0})["store"] += 1
for bl in blocks:
    s = stats.setdefault(bl["nb"], {"store": 0, "row": 0, "apt": 0, "house": 0, "proj": 0, "blocks": 0, "crew": 0})
    s["blocks"] += 1
    if bl["t"] in ("res", "proj", "mixed"):
        s["crew"] += 1
recs = [{"k": "names", "n": [p[0] for p in places]}, {"k": "cls", "v": cls}]
recs += [{"k": "nbstat", "nb": k, **{kk: vv for kk, vv in v.items() if kk != "x"}} for k, v in sorted(stats.items())]
recs += stores + blocks
with open(D / "city-layers.json", "w", encoding="utf-8") as fh:
    fh.write("[\n" + ",\n".join(json.dumps(r, separators=(",", ":")) for r in recs) + "\n]\n")
tot = {k: sum(v.get(k, 0) for v in stats.values()) for k in ("store", "row", "apt", "house", "proj", "estate", "blocks", "crew")}
kinds = {}
for bl in blocks:
    kinds[bl["t"]] = kinds.get(bl["t"], 0) + 1
print("totals", tot, "block types", kinds, "file MB", round((D / "city-layers.json").stat().st_size / 1e6, 2))
