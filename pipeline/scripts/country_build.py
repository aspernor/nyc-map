"""Build the upstate open country (Bear Mountain / Harriman / Stony Point) for the preview:
a terrain grid with real hills (shrunk: 0.12 across, 0.3 up), land cover colours, draped roads,
small-town buildings and RP spots. Usage: country_build.py <output dir>"""
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image  # noqa: E402
from shapely.affinity import translate  # noqa: E402
from shapely.geometry import LineString, Point, Polygon  # noqa: E402
from shapely.ops import linemerge, polygonize, unary_union  # noqa: E402
from shapely.prepared import prep  # noqa: E402
from shapely.strtree import STRtree  # noqa: E402

from common import DL_OSM, WORK, to_ll, to_xy  # noqa: E402

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)
rd = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))  # noqa: E731
C = rd(WORK / "country.json")
S, (CX, CY), (AX, AY) = C["s"], C["real_c"], C["anchor"]
V = 1.0            # real heights
STEP = 30.0        # game metres between terrain samples
outline = Polygon(list(zip(C["o"][0::2], C["o"][1::2])))
lx0, ly0, lx1, ly1 = C["link"]


def to_game(rx, ry):
    return AX + (rx - CX) * S, AY + (ry - CY) * S


def to_real(gx, gy):
    return CX + (gx - AX) / S, CY + (gy - AY) / S


# ---------- real elevation ----------
from dem import elev  # noqa: E402
from layout_v2 import warp  # noqa: E402

_rx, _ry = warp(C["link"][0], C["link"][1])
LINK_H = max(0.5, elev(*to_ll(_rx, _ry)))   # ground height where the parkway leaves the Bronx

# ---------- land cover polygons ----------
def way_xy(el):
    return [to_xy(p["lat"], p["lon"]) for p in el.get("geometry", []) if p]


cover = {"water": [], "forest": [], "field": [], "scrub": [], "town": [], "rock": []}
for el in rd(DL_OSM / "country_cover.json").get("elements", []):
    t = el.get("tags", {})
    kind = ("water" if t.get("natural") in ("water", "wetland") else
            "forest" if t.get("landuse") == "forest" or t.get("natural") == "wood" else
            "field" if t.get("landuse") in ("farmland", "meadow", "orchard", "grass") or t.get("leisure") == "golf_course" else
            "town" if t.get("landuse") == "residential" else
            "rock" if t.get("natural") == "bare_rock" or t.get("landuse") == "quarry" else
            "scrub" if t.get("natural") == "scrub" else None)
    if kind is None:
        continue
    if el["type"] == "way":
        c = way_xy(el)
        if len(c) >= 4 and c[0] == c[-1]:
            cover[kind].append(Polygon(c).buffer(0))
    else:
        outers, inners = [], []
        for m in el.get("members", []):
            g = m.get("geometry")
            if m.get("type") == "way" and g:
                cs = [to_xy(p["lat"], p["lon"]) for p in g if p]
                if len(cs) >= 2:
                    (inners if m.get("role") == "inner" else outers).append(LineString(cs))
        if outers:
            o = unary_union(list(polygonize(linemerge(outers))))
            if inners:
                o = o.difference(unary_union(list(polygonize(linemerge(inners)))))
            if not o.is_empty:
                cover[kind].append(o.buffer(0))
prepped = {k: prep(unary_union(v)) if v else None for k, v in cover.items()}
print({k: len(v) for k, v in cover.items()})

COL = {"water": (0.31, 0.50, 0.54), "forest": (0.25, 0.42, 0.23), "field": (0.56, 0.64, 0.35),
       "scrub": (0.44, 0.54, 0.31), "town": (0.66, 0.64, 0.58), "rock": (0.54, 0.52, 0.47), "default": (0.40, 0.55, 0.30)}

# ---------- terrain grid ----------
gx0, gy0, gx1, gy1 = outline.bounds
nx, ny = int((gx1 - gx0) / STEP) + 2, int((gy1 - gy0) / STEP) + 2
edge = outline.exterior
heights, colors = [], []
for j in range(ny):
    for i in range(nx):
        gx, gy = gx0 + i * STEP, gy0 + j * STEP
        rx, ry = to_real(gx, gy)
        lat, lon = to_ll(rx, ry)
        h = max(0.0, elev(lat, lon)) * V
        p = Point(rx, ry)
        kind = "default"
        for k in ("water", "town", "rock", "field", "scrub", "forest"):
            if prepped[k] is not None and prepped[k].contains(p):
                kind = k
                break
        if kind == "water":
            h = min(h, max(0.0, elev(lat, lon) * V))
        # fade to sea level at the region's edge and where the parkway arrives
        gp = Point(gx, gy)
        d_edge = gp.distance(edge) if outline.contains(gp) else 0.0
        f = min(1.0, d_edge / 120.0)
        f = f * f * (3 - 2 * f)                      # cut edges slope down to the water
        d_link = math.hypot(gx - lx1, gy - ly1)
        g = min(1.0, d_link / 320.0)
        g = g * g * (3 - 2 * g)                      # and meet the parkway at its real height
        h = LINK_H + (h * f - LINK_H) * g if d_link < 320 else h * f
        h = h - (2.4 if d_edge <= 0 else 0.0)
        heights.append(round(h, 1))
        r, gg, b = COL[kind]
        k = 0.9 + ((i * 7919 + j * 104729) % 97) / 97 * 0.2
        if kind not in ("water", "town") and h > 300:   # bare tops on the high ridges
            r, gg, b = (r + 0.54) / 2, (gg + 0.52) / 2, (b + 0.47) / 2
        colors.append([round(r * k, 3), round(gg * k, 3), round(b * k, 3)])
print("terrain grid", nx, "x", ny, " max height", max(heights))


def h_at(gx, gy):
    fi, fj = (gx - gx0) / STEP, (gy - gy0) / STEP
    i, j = max(0, min(nx - 2, int(fi))), max(0, min(ny - 2, int(fj)))
    fx, fy = min(1, max(0, fi - i)), min(1, max(0, fj - j))
    H = lambda a, b: heights[b * nx + a]  # noqa: E731
    return (H(i, j) * (1 - fx) * (1 - fy) + H(i + 1, j) * fx * (1 - fy) + H(i, j + 1) * (1 - fx) * fy + H(i + 1, j + 1) * fx * fy)


# ---------- roads and buildings ----------
RW = {"motorway": 18, "trunk": 14, "primary": 13, "secondary": 11, "tertiary": 9, "unclassified": 7,
      "residential": 7, "service": 5, "track": 5}
roads, bldgs, placed = [], [], []
inside = prep(outline.buffer(-8))
els = rd(DL_OSM / "country_roads_bldg.json").get("elements", [])
for el in els:
    t = el.get("tags", {})
    if "highway" not in t:
        continue
    c = [to_game(*xy) for xy in way_xy(el)]
    if len(c) < 2:
        continue
    ln = LineString(c).intersection(outline.buffer(-10))
    for part in (ln.geoms if hasattr(ln, "geoms") else [ln]):
        if part.geom_type != "LineString" or part.length < 8:
            continue
        part = part.simplify(2.5)
        pts = []
        for x, y in part.coords:
            pts += [round(x, 1), round(y, 1), round(h_at(x, y) + 0.5, 1)]
        roads.append({"w": RW.get(t["highway"], 6), "dirt": t["highway"] == "track", "c": pts})
tree_items = []
for el in els:
    t = el.get("tags", {})
    if "building" not in t:
        continue
    c = way_xy(el)
    if len(c) < 4:
        continue
    q = Polygon(c).buffer(0)
    if q.geom_type != "Polygon" or q.area < 30 or q.area > 6000:
        continue
    cx, cy = q.centroid.x, q.centroid.y
    gx, gy = to_game(cx, cy)
    g = translate(q, gx - cx, gy - cy)
    if not inside.contains(g.centroid):
        continue
    if prepped["water"] is not None and prepped["water"].contains(Point(cx, cy)):
        continue
    if any(g.buffer(1.5).intersects(o) for o in placed[-400:] if o.distance(g) < 40):
        continue
    placed.append(g)
    m = re.match(r"\s*([0-9.]+)", str(t.get("height", "")))
    lv = re.match(r"\s*([0-9.]+)", str(t.get("building:levels", "")))
    h = float(m.group(1)) if m else (float(lv.group(1)) * 3 + 2 if lv else 7.0)
    base = h_at(g.centroid.x, g.centroid.y)
    pts = []
    for x, y in list(g.simplify(0.4).exterior.coords)[:-1]:
        pts += [round(x, 1), round(y, 1)]
    bldgs.append([round(min(h, 30), 1), round(base, 1)] + pts)
    if len(bldgs) >= 2500:
        break
print("roads", len(roads), "buildings", len(bldgs))

PO = [
    ("Mountain overlook (Bear Mountain summit)", 41.3126, -73.9888, "Scenic drive to the top; meetups and photos"),
    ("Lake and fishing spot (Hessian Lake)", 41.3107, -73.9954, "Fishing, picnics, ice skating in winter"),
    ("State park lodge and campground", 41.3111, -73.9900, "Cabins, campfires and park ranger jobs"),
    ("Seven Lakes scenic road", 41.2700, -74.0600, "Winding mountain road for cruises and chases"),
    ("Lake Welch beach", 41.2380, -74.0480, "Lake beach and campground"),
    ("Hunting grounds", 41.2600, -74.0750, "Deep forest for hunting RP"),
    ("Dirt trails", 41.2300, -74.0200, "Off-road trails and quad rides"),
    ("Small town main street (Stony Point)", 41.2290, -73.9870, "Diner, hardware store, small-town life"),
    ("Quarry and gravel yard", 41.2570, -73.9850, "Trucking and heavy-equipment jobs"),
    ("Farm stand and orchard", 41.2640, -73.9880, "Fresh produce for city restaurants"),
    ("Riverside lighthouse", 41.2414, -73.9727, "Historic lighthouse over the Hudson"),
    ("Iona Island marsh", 41.3030, -73.9770, "Birdwatching and quiet river views"),
    ("Gas station and diner, Route 9W", 41.2350, -73.9900, "Last fill-up before the city"),
    ("Cabin rentals", 41.2850, -74.0400, "Weekend getaways and hideouts"),
]
pois = []
for name, lat, lon, d in PO:
    gx, gy = to_game(*to_xy(lat, lon))
    if outline.contains(Point(gx, gy)):
        pois.append({"k": "poi", "t": "country", "n": name, "d": d, "x": round(gx, 1), "y": round(gy, 1), "z": round(h_at(gx, gy), 1)})
print("country spots", len(pois))

recs = [{"k": "grid", "x0": round(gx0, 1), "y0": round(gy0, 1), "step": STEP, "nx": nx, "ny": ny,
         "h": heights, "c": [v for rgb in colors for v in rgb]},
        {"k": "link", "c": C["link"]}]
recs += [{"k": "croad", **r} for r in roads]
recs += [{"k": "cbld", "b": b} for b in bldgs]
recs += pois
with open(OUT / "city-country.json", "w", encoding="utf-8") as fh:
    fh.write("[\n" + ",\n".join(json.dumps(r, separators=(",", ":")) for r in recs) + "\n]\n")
print("city-country.json", round((OUT / "city-country.json").stat().st_size / 1e6, 2), "MB")
