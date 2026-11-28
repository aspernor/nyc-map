import json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from shapely.geometry import Point, shape
from common import WORK, SCALE, to_xy
land = shape(json.loads((WORK / "land_game.geojson").read_text(encoding="utf-8")))
region = shape(json.loads((WORK / "region_game.geojson").read_text(encoding="utf-8")))
parts = list(land.geoms) if hasattr(land, "geoms") else [land]
for name, ll in {"Governors Island": (40.6895, -74.0168), "Roosevelt Island": (40.7620, -73.9496),
                 "Randalls/Wards Island": (40.7930, -73.9220), "North Brother Island": (40.7998, -73.8983),
                 "Liberty Island": (40.6892, -74.0445), "Ellis Island": (40.6995, -74.0396),
                 "Rikers Island": (40.7930, -73.8860), "Coney Island": (40.5755, -73.9707),
                 "Staten Island (St. George)": (40.6437, -74.0739), "City Island": (40.8468, -73.7867)}.items():
    x, y = to_xy(*ll); p = Point(x * SCALE, y * SCALE)
    near = min(parts, key=lambda g: g.distance(p))
    print(f"{name:28s} in map edge: {region.contains(p)!s:5s} on land: {land.contains(p)!s:5s} island size in game: {round(near.area) if near.distance(p) < 30 else '-'} m2")
