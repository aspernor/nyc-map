"""What New Jersey currently is in the map: blocks, towns, buildings, spots, bridges, tunnels."""
import json
import math
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shapefile  # noqa: E402
from shapely.geometry import Point, Polygon, shape  # noqa: E402
from shapely.ops import unary_union  # noqa: E402
from shapely.prepared import prep  # noqa: E402

from common import DL_CENSUS, WORK, to_ll, to_xy  # noqa: E402

rd = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))  # noqa: E731
PREV = WORK.parent / "preview"

shp = shapefile.Reader(str(DL_CENSUS / "cb_2023_us_county_500k.shp"))
gi = [f[0] for f in shp.fields[1:]].index("GEOID")
nj = []
for sr in shp.iterShapeRecords():
    if sr.record[gi] in ("34017", "34003"):
        g = shape(sr.shape.__geo_interface__)
        for p in (g.geoms if g.geom_type == "MultiPolygon" else [g]):
            nj.append(Polygon([to_xy(la, lo) for lo, la in p.exterior.coords]).buffer(0))
nj_real = prep(unary_union(nj))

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

tiles = rd(WORK / "tiles_v4.json")
njt = [t for t in tiles if not t.get("area") and nj_real.contains(Point(*t["rc"]))]
print("NJ blocks", len(njt), "of", len(tiles))
town = Counter(min(TXY, key=lambda k: math.dist(TXY[k], t["rc"])) for t in njt)
for k, n in town.most_common():
    print(f"  {k:26s} {n}")
lats = [to_ll(*t["rc"])[0] for t in njt]
print("NJ real lat range", round(min(lats), 4), round(max(lats), 4))

land = shape(rd(WORK / "land_game_v4.geojson")).buffer(0)
comps = sorted(land.geoms, key=lambda g: -g.area) if hasattr(land, "geoms") else [land]
njgame = []
njset = {(t["i"], t["j"]) for t in njt}
from common import PITCH, from_uv, to_uv  # noqa: E402
cells = [Point(*t["gc"]) for t in njt]
for g in comps:
    k = sum(g.contains(c) for c in cells)
    if k:
        njgame.append(g)
        print(f"land piece {g.area/1e6:.2f} km2 holds {k} NJ blocks; total blocks in it:",
              sum(g.contains(Point(*t['gc'])) for t in tiles))
nj_game = prep(unary_union(njgame))

base = rd(PREV / "city-base.json")
blds = rd(PREV / "city-buildings.json")
sts = rd(PREV / "city-streets.json")
nb = [b for b in blds if nj_game.contains(Point(b[2], b[3]))]
print("NJ buildings", len(nb), "of", len(blds), " NJ street pieces", sum(nj_game.contains(Point(s[1], s[2])) for s in sts))
print("NJ building types", Counter(b[1] for b in nb), " >100 m:", sum(b[0] > 100 for b in nb))
for r in base:
    if r["k"] in ("poi", "place", "lm", "proj") and "x" in r and nj_game.contains(Point(r["x"], r["y"])):
        print("  in NJ:", r["k"], r.get("t", ""), r.get("n"))
    if r["k"] in ("bridge", "tunnel", "xway", "el", "ferry"):
        c = r["c"]
        ends = [Point(c[0], c[1]), Point(c[-2], c[-1])]
        hit = [nj_game.contains(e) or unary_union(njgame).distance(e) < 40 for e in ends]
        if any(hit):
            print("  touches NJ:", r["k"], r.get("n"), "ends in NJ:", hit, "len", round(math.dist(c[:2], c[-2:])))
lay = rd(PREV / "city-layers.json")
print("layer kinds", Counter(r["k"] for r in lay))
