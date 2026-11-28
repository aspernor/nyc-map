"""RP layout: same block grid, but Midtown and the Financial District sample the real
city twice as densely (lighter compression), blending back to normal at their edges."""
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from shapely.geometry import Polygon  # noqa: E402

from common import SCALE, WINDOW, WORK, from_uv, to_ll, to_uv, to_xy  # noqa: E402

# (name, real centre, inner game radius, outer game radius, local scale)
ZONES = [
    ("Midtown", (40.7560, -73.9845), 380.0, 640.0, 0.5),
    ("Financial District", (40.7075, -74.0100), 300.0, 520.0, 0.5),
]


def smooth(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


def warp(gx, gy):
    """Game position -> real position of the sample shown there."""
    rx, ry = gx / SCALE, gy / SCALE
    best = None
    for _, ll, rin, rout, sz in ZONES:
        zx, zy = to_xy(*ll)
        zgx, zgy = zx * SCALE, zy * SCALE
        d = math.hypot(gx - zgx, gy - zgy)
        if d >= rout:
            continue
        w = 1.0 if d <= rin else smooth(1 - (d - rin) / (rout - rin))
        zrx, zry = zx + (gx - zgx) / sz, zy + (gy - zgy) / sz
        cand = (w, rx + (zrx - rx) * w, ry + (zry - ry) * w)
        if best is None or cand[0] > best[0]:
            best = cand
    return (best[1], best[2]) if best else (rx, ry)


def rot_square(cu, cv, half):
    return Polygon([from_uv(cu + du * half, cv + dv * half) for du, dv in [(-1, -1), (1, -1), (1, 1), (-1, 1)]])


if __name__ == "__main__":
    tiles = json.loads((WORK / "tiles.json").read_text(encoding="utf-8"))
    moved = 0
    for t in tiles:
        rx, ry = warp(*t["gc"])
        if math.hypot(rx - t["rc"][0], ry - t["rc"][1]) > 1.0:
            moved += 1
            t["new"] = True
            t["rc"] = [round(rx, 2), round(ry, 2)]
            ru, rv = to_uv(rx, ry)
            win = rot_square(ru, rv, WINDOW / 2)
            lls = [to_ll(x, y) for x, y in win.exterior.coords[:-1]]
            t["bbox"] = [min(p[0] for p in lls), min(p[1] for p in lls), max(p[0] for p in lls), max(p[1] for p in lls)]
    (WORK / "tiles_v2.json").write_text(json.dumps(tiles), encoding="utf-8")
    print("tiles", len(tiles), "re-sampled", moved)
