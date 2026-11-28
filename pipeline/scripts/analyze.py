import json, sys, statistics as st
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from shapely.geometry import Polygon, Point, shape
from shapely.strtree import STRtree
from common import WORK, SCALE, to_xy, PITCH, from_uv, to_uv
from shapely.geometry import Polygon as P
out = WORK / "final"
B = json.loads((out / "city-buildings.json").read_text(encoding="utf-8"))
tiles = json.loads((WORK / "tiles.json").read_text(encoding="utf-8"))
land = shape(json.loads((WORK / "land_game.geojson").read_text(encoding="utf-8")))
areas, hs, types = [], [], {}
polys = []
for b in B:
    c = b[2:]; p = Polygon(list(zip(c[0::2], c[1::2])))
    areas.append(p.area); hs.append(b[0]); types[b[1]] = types.get(b[1], 0) + 1; polys.append(p)
n = len(B)
print("buildings", n, " land km2", round(land.area/1e6, 2), " per km2", round(n / (land.area/1e6)))
print("tiny (<40 m2):", sum(a < 40 for a in areas), " small (<100 m2):", sum(a < 100 for a in areas))
print("height: median", round(st.median(hs),1), " >40m", sum(h > 40 for h in hs), " >100m", sum(h > 100 for h in hs), " >200m", sum(h > 200 for h in hs))
names = {0:"residential",1:"commercial",2:"industrial",3:"civic",4:"untagged"}
print("types:", {names[k]: v for k, v in sorted(types.items())})
# buildings per block
tree = STRtree(polys); per = []
for t in tiles:
    gx, gy = t["gc"]; cu, cv = to_uv(gx, gy)
    cell = P([from_uv(cu+du*PITCH/2, cv+dv*PITCH/2) for du, dv in [(-1,-1),(1,-1),(1,1),(-1,1)]])
    per.append(sum(1 for i in tree.query(cell) if cell.contains(polys[i].representative_point())))
print("per block: median", st.median(per), " max", max(per), " empty blocks", sum(x == 0 for x in per), " blocks with 1-5", sum(1 <= x <= 5 for x in per))
for name, ll in {"Rikers Island": (40.7930, -73.8860), "LaGuardia runways": (40.7770, -73.8740), "Hunts Point": (40.8094, -73.8803),
                 "Red Hook docks": (40.6785, -74.0160), "Port Jersey/Greenville": (40.6720, -74.0750), "Brooklyn Navy Yard": (40.7010, -73.9700)}.items():
    x, y = to_xy(*ll); print(f"{name:24s} in map: {land.contains(Point(x*SCALE, y*SCALE))}")
