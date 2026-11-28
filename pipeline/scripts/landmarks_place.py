"""Place hand-picked landmarks (real footprints and setbacks) into the RP layout.
Usage: landmarks_place.py <v2 output dir> <v3 output dir>"""
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shapely.affinity import translate
from shapely.geometry import LineString, Polygon, shape
from shapely.ops import unary_union
from shapely.strtree import STRtree

from common import PITCH, WORK, from_uv, to_uv, to_xy

SRC, DST = Path(sys.argv[1]), Path(sys.argv[2])
DST.mkdir(parents=True, exist_ok=True)
rd = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))  # noqa: E731

# In-game names are invented so no trademark or brand appears in the game. "style" picks the colours.
GAME = {
    1: ("Harbor Spire", "glass"), 2: ("Church Street Tower", "glass"), 3: ("Cathedral Building", "stone"),
    4: ("Pine Street Spire", "stone"), 5: ("Wall Street Crown", "stone"), 6: ("Keystone Building", "stone"),
    7: ("Lexington Crown", "steel"), 8: ("Terminal Tower", "glass"), 9: ("Parkview Tower", "glass"),
    10: ("57th Street Needle", "stone"), 11: ("Gridline Tower", "white"), 12: ("West Yards Tower", "glass"),
    13: ("Bryant Tower", "glass"), 14: ("Eighth Avenue Tower", "glass"), 15: ("Rink Plaza Tower", "stone"),
    16: ("Wedge Building", "stone"), 17: ("World Assembly Tower", "glass"), 18: ("Central Terminal", "stone"),
    19: ("Garden Arena", "arena"), 20: ("Bronx Ballpark", "arena"), 21: ("Atlantic Arena", "arena"),
    22: ("DeKalb Tower", "stone"), 23: ("Hanson Clock Tower", "stone"), 24: ("Court Square Tower", "glass"),
    25: ("Paulus Hook Tower", "glass"), 26: ("Hudson Point Tower", "glass"), 27: ("Village Arch", "white"),
}

tiles = rd(WORK / "tiles_v6.json")
land_game = shape(rd(WORK / "land_game_v6.geojson")).buffer(0)
base = rd(SRC / "city-base.json")
blds = rd(SRC / "city-buildings.json")
streets_path = SRC / "city-streets.json"
lms = [r for r in rd(WORK / "landmarks.json") if r.get("found")]

tile_rc = [(t["rc"][0], t["rc"][1]) for t in tiles]


def snap_xy(rx, ry):
    best = min(range(len(tiles)), key=lambda i: (tile_rc[i][0] - rx) ** 2 + (tile_rc[i][1] - ry) ** 2)
    t = tiles[best]
    du, dv = to_uv(rx - t["rc"][0], ry - t["rc"][1])
    lim = PITCH / 2 - 4
    du, dv = max(-lim, min(lim, du)), max(-lim, min(lim, dv))
    cu, cv = to_uv(*t["gc"])
    return from_uv(cu + du, cv + dv)


def ring_xy(ring):
    return [to_xy(lat, lon) for lat, lon in ring]


def flat(poly):
    out = []
    for x, y in list(poly.exterior.coords)[:-1]:
        out += [round(x, 1), round(y, 1)]
    return out


def poly_of(flatc):
    return Polygon(list(zip(flatc[0::2], flatc[1::2])))


# obstacles: runway pad, hub plaza, expressways
obst = []
for r in base:
    if r["k"] in ("pad", "plaza", "site", "lm"):
        obst.append(poly_of(r["o"]).buffer(10 if r["k"] == "lm" else 0))
    elif r["k"] == "xway":
        obst.append(LineString(list(zip(r["c"][0::2], r["c"][1::2]))).buffer(13))
obstacle = unary_union(obst)

# candidate nudges: stay put, then step half a block at a time along the grid
nudges = [(0.0, 0.0)]
for k in range(1, 5):
    for du in range(-k, k + 1):
        for dv in range(-k, k + 1):
            if max(abs(du), abs(dv)) == k:
                nudges.append(from_uv(du * PITCH / 2, dv * PITCH / 2))
nudges.sort(key=lambda d: math.hypot(*d))

bpolys = [poly_of(b[2:]) for b in blds]
btree = STRtree(bpolys)
cleared = set()
placed, failed, out_recs = [], [], []
for lm in sorted(lms, key=lambda r: -(r.get("height_m") or 0)):
    outline = Polygon(ring_xy(lm["outline"])).buffer(0)
    if outline.geom_type != "Polygon":
        outline = max(outline.geoms, key=lambda q: q.area)
    parts = []
    for p in lm.get("parts", []):
        if not p.get("ring") or not p.get("height_m"):
            continue
        q = Polygon(ring_xy(p["ring"])).buffer(0)
        if q.geom_type == "Polygon" and q.area > 0.3:   # keep thin spires
            parts.append((q, float(p["height_m"]), float(p.get("min_height_m") or 0)))
    c = outline.centroid
    gx, gy = snap_xy(c.x, c.y)
    dx0, dy0 = gx - c.x, gy - c.y
    taken = unary_union([p["poly"].buffer(6) for p in placed]) if placed else None
    ok = None
    for ox, oy in nudges:
        g = translate(outline, dx0 + ox, dy0 + oy)
        if g.intersection(land_game).area < 0.92 * g.area:
            continue
        if g.buffer(3).intersects(obstacle):
            continue
        if taken is not None and g.intersects(taken):
            continue
        ok = (dx0 + ox, dy0 + oy, math.hypot(ox, oy))
        break
    name, style = GAME.get(lm["n"], (lm["name"], "glass"))
    if ok is None:
        failed.append(lm["name"])
        continue
    dx, dy, moved = ok
    g = translate(outline, dx, dy)
    for i in btree.query(g.buffer(3)):
        if bpolys[i].intersects(g.buffer(3)):
            cleared.add(i)
    rec_parts = [{"h": round(h, 1), "mh": round(mh, 1), "o": flat(translate(q, dx, dy))} for q, h, mh in parts]
    # the outline's own height is sometimes only the podium (e.g. a 27 m base under a 274 m tower)
    H = max([float(lm.get("height_m") or 0)] + [h for _, h, _ in parts] + [30.0 if style == "arena" else 12.0])
    placed.append({"poly": g})
    out_recs.append({"k": "lm", "n": name, "real": lm["name"], "style": style, "h": round(H, 1),
                     "o": flat(g), "parts": rec_parts, "x": round(g.centroid.x, 1), "y": round(g.centroid.y, 1),
                     "moved": round(moved)})
    print(f"{lm['name'][:34]:34s} -> {name:22s} h={H:6.1f} parts={len(rec_parts):3d} nudged={moved:5.0f} m cleared_so_far={len(cleared)}")

print("placed", len(out_recs), "failed", failed, "buildings cleared", len(cleared))

keep = [b for i, b in enumerate(blds) if i not in cleared]
meta = base[0]
pre = [r for r in base[1:] if r["k"] == "lm"]   # built by build_v6 (the stadium and arena)
out_all = out_recs + pre
hs = [b[0] for b in keep] + [r["h"] for r in out_recs]
meta.update({
    "version": max(3, base[0].get("version", 3)), "buildings": len(keep), "landmarks": len(out_all), "lmCleared": len(cleared),
    "towers100": sum(h > 100 for h in hs), "towers200": sum(h > 200 for h in hs),
    "v2": {"buildings": len(blds), "towers100": base[0]["towers100"], "towers200": base[0]["towers200"]},
    "tallest": [{"h": r["h"], "n": r["n"], "real": r["real"], "x": r["x"], "y": r["y"]}
                for r in sorted(out_all, key=lambda r: -r["h"])],
})
recs = [meta] + base[1:] + out_recs
with open(DST / "city-base.json", "w", encoding="utf-8") as fh:
    fh.write("[\n" + ",\n".join(json.dumps(r, separators=(",", ":")) for r in recs) + "\n]\n")
with open(DST / "city-buildings.json", "w", encoding="utf-8") as fh:
    fh.write("[\n" + ",\n".join(json.dumps(b, separators=(",", ":")) for b in keep) + "\n]\n")
(DST / "city-streets.json").write_bytes(streets_path.read_bytes())
print({k: meta[k] for k in ("buildings", "landmarks", "lmCleared", "towers100", "towers200")})
