import json, sys, math
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from shapely.geometry import Point, shape, Polygon, MultiPolygon
from common import WORK, SCALE, to_xy, to_ll
raw = json.loads((WORK.parent / "dl_research" / "nycha_boundaries.json").read_text(encoding="utf-8"))
region = shape(json.loads((WORK / "region_game.geojson").read_text(encoding="utf-8")))
cited = {r["name"].lower() for r in (json.loads(l) for l in (WORK / "drill_projects.json").read_text(encoding="utf-8").strip().strip("[]").split("\n") if l.strip().strip(",")) } if False else set()
try:
    cited = {r["name"].split(" (")[0].lower(): r["evidence"] for r in json.loads((WORK / "drill_projects.json").read_text(encoding="utf-8"))}
except Exception as e:
    print("cited parse:", e)
HUBS = {
 "BRONX": [("Mott Haven",40.809,-73.923),("Melrose",40.822,-73.915),("Highbridge",40.837,-73.926),("Edenwald/Eastchester",40.880,-73.845),("Fordham",40.864,-73.890)],
 "BROOKLYN": [("Brownsville",40.663,-73.910),("East New York",40.666,-73.882),("Canarsie",40.640,-73.900),("Flatbush",40.645,-73.958),("Coney Island",40.577,-73.985),("Bed-Stuy",40.690,-73.944)],
 "QUEENS": [("Long Island City",40.752,-73.940),("South Jamaica",40.690,-73.795),("Far Rockaway",40.597,-73.770)],
 "MANHATTAN": [("Harlem",40.811,-73.946),("East Harlem",40.797,-73.938),("Lower East Side",40.715,-73.984)],
 "STATEN IS": [("North Shore",40.635,-74.090)],
}
devs = []
for r in raw:
    g = r["the_geom"]; g = json.loads(g.replace("'", '"')) if isinstance(g, str) else g
    polys = []
    for poly in (g["coordinates"] if g["type"] == "MultiPolygon" else [g["coordinates"]]):
        ext = [to_xy(lat, lon) for lon, lat in poly[0]]
        if len(ext) >= 4: polys.append(Polygon(ext).buffer(0))
    if not polys: continue
    mp = MultiPolygon([p for p in polys if p.geom_type == "Polygon"]) if len(polys) > 1 else polys[0]
    c = mp.centroid
    devs.append({"name": r["developmen"].title(), "boro": (r.get("borough") or "").upper(), "area": mp.area, "x": c.x, "y": c.y})
print("developments", len(devs), "boroughs", sorted({d['boro'] for d in devs}))
for boro, hubs in HUBS.items():
    pool = [d for d in devs if d["boro"].startswith(boro[:5])]
    rows = []
    for hn, lat, lon in hubs:
        hx, hy = to_xy(lat, lon)
        near = sorted([d for d in pool if math.hypot(d["x"]-hx, d["y"]-hy) < 1600 and d["area"] > 15000], key=lambda d: -d["area"])
        for d in near: d.setdefault("hub", hn)
        rows.append([d for d in near if d["hub"] == hn])
    picked, i = [], 0
    while len(picked) < 12 and any(rows):
        for lst in rows:
            if lst and len(picked) < 12:
                d = lst.pop(0)
                if d not in picked: picked.append(d)
    print(f"\n{boro}")
    for d in picked:
        inmap = region.contains(Point(d["x"] * SCALE, d["y"] * SCALE))
        ev = next((v for k, v in cited.items() if k.split()[0] in d["name"].lower()), "")
        lat, lon = to_ll(d["x"], d["y"])
        print(f"  {d['name'][:30]:30s} {d['hub']:20s} {d['area']/10000:5.1f} ha  {'IN MAP ' if inmap else 'outside'} {ev:6s} {lat:.4f},{lon:.4f}")
