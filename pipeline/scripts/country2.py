"""Re-place the upstate region at real height: a smaller box around Bear Mountain, Iona Island and
Tomkins Cove, shrunk ~3.6x (like the city) instead of 8x, docked to the same parkway corridor."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shapely.affinity import affine_transform  # noqa: E402
from shapely.geometry import LineString, Polygon, shape  # noqa: E402

from common import WORK, to_xy  # noqa: E402

rd = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))  # noqa: E731
C = rd(WORK / "country.json")
land = shape(rd(WORK / "land_game_v4.geojson")).buffer(0)
corr = Polygon(list(zip(C["corridor"][0::2], C["corridor"][1::2])))
others = land.difference(corr.buffer(5))
_, _, bx, by = C["link"]

BBOX = (41.255, -74.045, 41.335, -73.955)
S = 0.28
s_, w_, n_, e_ = BBOX
real = Polygon([to_xy(s_, w_), to_xy(s_, e_), to_xy(n_, e_), to_xy(n_, w_)])
c = real.centroid
local = affine_transform(real, [S, 0, 0, S, -c.x * S, -c.y * S])
x0, y0, x1, y1 = local.bounds
best = None
for dx in range(int(x0) + 120, int(x1) - 120, 40):          # slide along the corridor end, keep docked
    ax, ay = bx - dx, by - y0 - 2
    g = affine_transform(local, [1, 0, 0, 1, ax, ay])
    d = g.distance(others)
    if d >= 180 and (best is None or abs(dx) < abs(best[0])):
        best = (dx, ax, ay, g)
dx, ax, ay, g = best
print(f"upstate: {real.area/1e6:.0f} km2 real -> {g.area/1e6:.2f} km2 game, clearance {g.distance(others):.0f} m, dock offset {dx} m")
C.update({"bbox": BBOX, "s": S, "real_c": [c.x, c.y], "anchor": [ax, ay],
          "o": [round(v, 1) for xy in list(g.exterior.coords)[:-1] for v in xy]})
(WORK / "country.json").write_text(json.dumps(C), encoding="utf-8")
