"""Build the land outline and the block grid for the compressed city."""
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import shapefile
from shapely.affinity import scale as sscale
from shapely.geometry import Point, Polygon, box, mapping, shape
from shapely.ops import unary_union

from common import (DL_CENSUS, PITCH, REGION_A, REGION_B, REGION_CENTER_LL,
                    SCALE, WINDOW, WORK, from_uv, to_ll, to_uv, to_xy)

WORK.mkdir(exist_ok=True)

COUNTIES = {"36005": "Bronx", "36047": "Brooklyn", "36061": "Manhattan",
            "36081": "Queens", "34017": "Hudson NJ", "34003": "Bergen NJ"}

shp = shapefile.Reader(str(DL_CENSUS / "cb_2023_us_county_500k.shp"))
fields = [f[0] for f in shp.fields[1:]]
gi = fields.index("GEOID")
polys = []
for sr in shp.iterShapeRecords():
    if sr.record[gi] not in COUNTIES:
        continue
    geo = shape(sr.shape.__geo_interface__)
    parts = geo.geoms if geo.geom_type == "MultiPolygon" else [geo]
    for p in parts:
        ext = [to_xy(lat, lon) for lon, lat in p.exterior.coords]
        holes = [[to_xy(lat, lon) for lon, lat in r.coords] for r in p.interiors]
        polys.append(Polygon(ext, holes).buffer(0))
land_real = unary_union(polys)

# County shapes include the rivers, so cut out Census water areas.
DL_WATER = DL_CENSUS.parent / "dl_water"
water = []
for fips in COUNTIES:
    r = shapefile.Reader(str(DL_WATER / f"tl_2023_{fips}_areawater.shp"))
    for s in r.shapes():
        geo = shape(s.__geo_interface__)
        parts = geo.geoms if geo.geom_type == "MultiPolygon" else [geo]
        for p in parts:
            ext = [to_xy(lat, lon) for lon, lat in p.exterior.coords]
            holes = [[to_xy(lat, lon) for lon, lat in rr.coords] for rr in p.interiors]
            water.append(Polygon(ext, holes).buffer(0))
water_real = unary_union(water)
land_real = land_real.difference(water_real).buffer(-4).buffer(4)

# Sanity checks: Hudson River and East River should be water.
for name, ll in {"Hudson": (40.752, -74.012), "East River": (40.745, -73.968),
                 "Midtown": (40.754, -73.984), "Hoboken": (40.744, -74.032)}.items():
    print(f"{name:10s} land={land_real.contains(Point(to_xy(*ll)))}")

# Organic outer edge (the game's own coastline where the city is cut off)
cx, cy = to_xy(*REGION_CENTER_LL)
cu, cv = to_uv(cx, cy)
pts = []
for i in range(360):
    th = math.radians(i)
    r = 1 + 0.035 * math.sin(3 * th + 0.4) + 0.025 * math.sin(7 * th + 1.3) + 0.015 * math.sin(13 * th)
    u = cu + REGION_A * r * math.cos(th)
    v = cv + REGION_B * r * math.sin(th)
    pts.append(from_uv(u, v))
region = Polygon(pts)
land_real = land_real.intersection(region).buffer(0)
# drop specks
if land_real.geom_type == "MultiPolygon":
    land_real = unary_union([g for g in land_real.geoms if g.area > 20000])

land_game = sscale(land_real, SCALE, SCALE, origin=(0, 0)).buffer(0)
region_game = sscale(region, SCALE, SCALE, origin=(0, 0))
print(f"real land {land_real.area/1e6:.1f} km2 -> game land {land_game.area/1e6:.2f} km2")

# Block grid in rotated (u, v) game coordinates
minx, miny, maxx, maxy = region_game.bounds
corners = [to_uv(x, y) for x, y in [(minx, miny), (minx, maxy), (maxx, miny), (maxx, maxy)]]
umin = min(c[0] for c in corners); umax = max(c[0] for c in corners)
vmin = min(c[1] for c in corners); vmax = max(c[1] for c in corners)
i0, i1 = math.floor(umin / PITCH), math.ceil(umax / PITCH)
j0, j1 = math.floor(vmin / PITCH), math.ceil(vmax / PITCH)


def rot_square(cu_, cv_, half):
    return Polygon([from_uv(cu_ + du * half, cv_ + dv * half)
                    for du, dv in [(-1, -1), (1, -1), (1, 1), (-1, 1)]])


tiles = []
for i in range(i0, i1 + 1):
    for j in range(j0, j1 + 1):
        gu, gv = i * PITCH, j * PITCH
        cell = rot_square(gu, gv, PITCH / 2)
        a = cell.intersection(land_game).area
        if a < 0.2 * PITCH * PITCH:
            continue
        gx, gy = from_uv(gu, gv)
        rx, ry = gx / SCALE, gy / SCALE
        ru, rv = to_uv(rx, ry)
        win = rot_square(ru, rv, WINDOW / 2)
        lls = [to_ll(x, y) for x, y in win.exterior.coords[:-1]]
        tiles.append({
            "id": len(tiles), "i": i, "j": j,
            "gc": [round(gx, 2), round(gy, 2)],
            "rc": [round(rx, 2), round(ry, 2)],
            "bbox": [min(p[0] for p in lls), min(p[1] for p in lls),
                     max(p[0] for p in lls), max(p[1] for p in lls)],
        })

print(f"tiles: {len(tiles)}  grid i {i0}..{i1}  j {j0}..{j1}")
gb = land_game.bounds
print(f"game land extent: {(gb[2]-gb[0])/1000:.2f} km x {(gb[3]-gb[1])/1000:.2f} km")

(WORK / "tiles.json").write_text(json.dumps(tiles))
(WORK / "land_game.geojson").write_text(json.dumps(mapping(land_game)))
(WORK / "land_real.geojson").write_text(json.dumps(mapping(land_real)))
(WORK / "region_game.geojson").write_text(json.dumps(mapping(region_game)))
rb = land_real.bounds
lo = to_ll(rb[0], rb[1]); hi = to_ll(rb[2], rb[3])
(WORK / "real_bbox.json").write_text(json.dumps([lo[0], lo[1], hi[0], hi[1]]))
print("real bbox", lo, hi)
