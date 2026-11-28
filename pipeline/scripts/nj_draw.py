"""Draw the New Jersey side of the map (game coordinates) with each block labelled by town."""
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from PIL import Image, ImageDraw  # noqa: E402
from shapely.geometry import Point, shape  # noqa: E402

from common import PITCH, WORK, from_uv, to_uv, to_xy  # noqa: E402
from nj_look import TXY, njt, tiles  # noqa: E402  (re-runs the report, fine)

rd = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))  # noqa: E731
land = shape(rd(WORK / "land_game_v4.geojson")).buffer(0)
base = rd(WORK.parent / "preview" / "city-base.json")
xs = [t["gc"][0] for t in njt]
ys = [t["gc"][1] for t in njt]
X0, X1, Y0, Y1 = min(xs) - 700, max(xs) + 900, min(ys) - 300, max(ys) + 300
K = 0.5  # px per m
W, Hh = int((X1 - X0) * K), int((Y1 - Y0) * K)
im = Image.new("RGB", (W, Hh), (170, 200, 225))
d = ImageDraw.Draw(im)
P = lambda x, y: ((x - X0) * K, (Y1 - y) * K)  # noqa: E731
for g in (land.geoms if hasattr(land, "geoms") else [land]):
    d.polygon([P(x, y) for x, y in g.exterior.coords], fill=(225, 222, 210))
COL = {}
pal = [(230, 90, 80), (80, 160, 90), (90, 110, 220), (220, 170, 40), (160, 80, 190), (40, 170, 170), (200, 110, 40),
       (120, 120, 120), (240, 120, 180), (100, 60, 30), (20, 120, 60)]
for t in njt:
    town = min(TXY, key=lambda k: math.dist(TXY[k], t["rc"]))
    c = COL.setdefault(town, pal[len(COL) % len(pal)])
    cu, cv = to_uv(*t["gc"])
    sq = [from_uv(cu + a * PITCH / 2 - a * 6, cv + b * PITCH / 2 - b * 6) for a, b in [(-1, -1), (1, -1), (1, 1), (-1, 1)]]
    d.polygon([P(x, y) for x, y in sq], fill=c)
for t in njt:
    town = min(TXY, key=lambda k: math.dist(TXY[k], t["rc"]))
    x, y = P(*t["gc"])
    d.text((x - 20, y - 5), town[:10], fill=(0, 0, 0))
for r in base:
    if r["k"] in ("xway", "bridge", "tunnel"):
        c = r["c"]
        d.line([P(c[i], c[i + 1]) for i in range(0, len(c) - 1, 2)], fill=(60, 60, 60) if r["k"] == "xway" else (200, 0, 0), width=3)
print("image", W, Hh)
im.save(WORK / "nj_now.png")
