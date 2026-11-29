"""One continuous ground surface for the whole compressed city.

Before: every 140 m block was a flat slab at the terrain height of its centre, so neighbouring blocks met
with steps (median 1.5 m, 29% over 3 m). Here the ground height is one function of the world position:

* ``G``: the city terrain grid (``preview/city-terrain.json``, 20 m, already continuous across blocks).
  It is real elevation at half height (the map is squeezed 4x between blocks, so full height would make
  every slope 4x steeper than real).
* Inside each block, the real street-level bumps of the block's real 120 m sample window (park hills,
  dips, terraces, cliffs), read from zoom-15 elevation tiles (about 3.6 m per pixel). The block's overall
  tilt is removed first (``G`` already carries the slope between blocks; adding it again would make a
  sawtooth along every hillside), the rest is scaled to half height like ``G`` and faded out towards the
  block edge, so every block edge is exactly ``G`` and neighbouring blocks meet without a step.

Block content is a 1:1 copy of its real window (game point ``p`` shows real point ``rc + (p - gc)``), so the
local relief lines up with the buildings that came from the same place.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Callable, Iterable

from PIL import Image

DEFAULT_DEM15_DIR = Path(r"D:\nyc-map-build\dl_terrain_z15")

DETAIL_SCALE = 0.5      # same vertical scale as the city terrain grid (half of real)
DETAIL_INNER = 40.0     # full local relief within this half-size (m) of the block centre
DETAIL_OUTER = 68.0     # none at this half-size (the block edge is 70 m from the centre)
DETAIL_LOW = -4.0       # real elevation below this (water) counts as this
DETAIL_MAX = 6.0        # cap on local relief either way, in game metres
FIT_HALF = 60.0         # the block's real sample window is 120 m
LAND_MIN = 0.4          # land never drops to the water plane (z 0); city_terrain uses 0.4 for land


class TerrariumDem:
    """Bilinear real elevation (m) from Terrarium PNG tiles ``t_<z>_<x>_<y>.png``."""

    def __init__(self, tile_dir: Path | str = DEFAULT_DEM15_DIR, zoom: int = 15):
        self.dir, self.zoom = Path(tile_dir), zoom
        self._tiles: dict[tuple[int, int], Any] = {}

    def available(self) -> bool:
        return self.dir.is_dir() and any(self.dir.glob(f"t_{self.zoom}_*.png"))

    def _tile(self, tx: int, ty: int):
        key = (tx, ty)
        if key not in self._tiles:
            f = self.dir / f"t_{self.zoom}_{tx}_{ty}.png"
            self._tiles[key] = Image.open(f).convert("RGB").load() if f.is_file() else None
        return self._tiles[key]

    def _px(self, xx: int, yy: int) -> float | None:
        t = self._tile(xx // 256, yy // 256)
        if t is None:
            return None
        r, g, b = t[xx % 256, yy % 256]
        return (r * 256 + g + b / 256) - 32768

    def elev(self, lat: float, lon: float) -> float | None:
        n = 2 ** self.zoom * 256
        fx_ = (lon + 180) / 360 * n - 0.5
        la = math.radians(lat)
        fy_ = (1 - math.log(math.tan(la) + 1 / math.cos(la)) / math.pi) / 2 * n - 0.5
        x0, y0 = math.floor(fx_), math.floor(fy_)
        fx, fy = fx_ - x0, fy_ - y0
        vals = [self._px(x0, y0), self._px(x0 + 1, y0), self._px(x0, y0 + 1), self._px(x0 + 1, y0 + 1)]
        if any(v is None for v in vals):
            return None
        a, b, c, d = vals
        return a * (1 - fx) * (1 - fy) + b * fx * (1 - fy) + c * (1 - fx) * fy + d * fx * fy


def _fit_plane(rows: list[tuple[float, float, float]]) -> tuple[float, float, float]:
    """Least-squares ``z = a + b*x + c*y`` (normal equations, no numpy needed)."""
    n = len(rows)
    sx = sum(r[0] for r in rows); sy = sum(r[1] for r in rows); sz = sum(r[2] for r in rows)
    sxx = sum(r[0] * r[0] for r in rows); syy = sum(r[1] * r[1] for r in rows); sxy = sum(r[0] * r[1] for r in rows)
    sxz = sum(r[0] * r[2] for r in rows); syz = sum(r[1] * r[2] for r in rows)
    m = [[n, sx, sy], [sx, sxx, sxy], [sy, sxy, syy]]
    rhs = [sz, sxz, syz]

    def det3(a):
        return (a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1]) - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
                + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0]))

    d = det3(m)
    if abs(d) < 1e-9:
        return sz / n, 0.0, 0.0
    out = []
    for col in range(3):
        mc = [row[:] for row in m]
        for r in range(3):
            mc[r][col] = rhs[r]
        out.append(det3(mc) / d)
    return out[0], out[1], out[2]


def _smoothstep(e0: float, e1: float, x: float) -> float:
    t = min(1.0, max(0.0, (x - e0) / (e1 - e0)))
    return t * t * (3.0 - 2.0 * t)


class GroundField:
    """Continuous ground height ``height_m(x, y)`` in game metres (drop-in for ``TerrainGrid``)."""

    def __init__(self, terrain: Any, tiles: Iterable[dict[str, Any]], *,
                 dem: Any | None = None, to_uv: Callable, to_ll: Callable, pitch: float,
                 detail_scale: float = DETAIL_SCALE, no_detail: Iterable[tuple[int, int]] = ()):
        self.terrain, self.dem = terrain, dem
        self.to_uv, self.to_ll, self.pitch = to_uv, to_ll, pitch
        self.detail_scale = detail_scale
        # Blocks with expressway / bridge decks keep the smooth terrain: decks and their pillars are
        # shaped from it, and street-level bumps under them would make the decks wobble.
        self.no_detail = set(no_detail)
        self.tiles: dict[tuple[int, int], dict[str, Any]] = {}
        for t in tiles:
            u, v = to_uv(*t["gc"])
            self.tiles[(round(u / pitch), round(v / pitch))] = {"gc": t["gc"], "rc": t["rc"], "uv": (u, v)}
        self._anchor: dict[tuple[int, int], float | None] = {}

    # -- real relief of a block's window, relative to its mean ------------------------------------
    def _real(self, rx: float, ry: float) -> float | None:
        e = self.dem.elev(*self.to_ll(rx, ry))
        return None if e is None else max(DETAIL_LOW, e)

    def _block_plane(self, key: tuple[int, int]) -> tuple[float, float, float] | None:
        """Least-squares plane ``a + b*dx + c*dy`` through the block window's real elevation (its tilt)."""
        if key not in self._anchor:
            t = self.tiles[key]
            rows = []
            for a in range(-6, 7):
                for b in range(-6, 7):
                    dx, dy = self._uv_to_xy_delta(a * FIT_HALF / 6, b * FIT_HALF / 6)
                    e = self._real(t["rc"][0] + dx, t["rc"][1] + dy)
                    if e is not None:
                        rows.append((dx, dy, e))
            self._anchor[key] = _fit_plane(rows) if len(rows) >= 120 else None
        return self._anchor[key]

    def _uv_to_xy_delta(self, du: float, dv: float) -> tuple[float, float]:
        # to_uv is a rotation, so its inverse is the transpose
        ux, uy = self.to_uv(1.0, 0.0)
        vx, vy = self.to_uv(0.0, 1.0)
        return du * ux + dv * uy, du * vx + dv * vy

    def detail(self, x: float, y: float) -> float:
        if self.dem is None or self.detail_scale == 0.0:
            return 0.0
        u, v = self.to_uv(x, y)
        key = (round(u / self.pitch), round(v / self.pitch))
        t = self.tiles.get(key)
        if t is None or key in self.no_detail:
            return 0.0
        du, dv = u - t["uv"][0], v - t["uv"][1]
        w = 1.0 - _smoothstep(DETAIL_INNER, DETAIL_OUTER, max(abs(du), abs(dv)))
        if w <= 0.0:
            return 0.0
        plane = self._block_plane(key)
        if plane is None:
            return 0.0
        dx, dy = x - t["gc"][0], y - t["gc"][1]
        e = self._real(t["rc"][0] + dx, t["rc"][1] + dy)
        if e is None:
            return 0.0
        tilt = plane[0] + plane[1] * dx + plane[2] * dy
        d = max(-DETAIL_MAX, min(DETAIL_MAX, (e - tilt) * self.detail_scale))
        return w * d

    def height_m(self, x: float, y: float) -> float:
        g = self.terrain.height_m(x, y)
        h = g + self.detail(x, y)
        if g >= LAND_MIN:
            h = max(h, LAND_MIN)
        return h


_FIELDS: dict[tuple[str, str, str], GroundField] = {}


def load_ground_field(preview_dir: Path, tiles_path: Path, *, dem_dir: Path | str | None = DEFAULT_DEM15_DIR,
                      terrain: Any | None = None) -> GroundField:
    """Build (once per inputs) the city's ground field. Without the zoom-15 tiles it is just the terrain grid."""
    import sys

    repo = Path(__file__).resolve().parents[2]
    if str(repo / "pipeline" / "scripts") not in sys.path:
        sys.path.insert(0, str(repo / "pipeline" / "scripts"))
    from common import PITCH, to_ll, to_uv  # noqa: E402

    key = (str(Path(preview_dir).resolve()), str(Path(tiles_path).resolve()), str(dem_dir))
    if key not in _FIELDS:
        if terrain is None:
            from src.gis.slice_exporter import TerrainGrid
            terrain = TerrainGrid(json.loads((Path(preview_dir) / "city-terrain.json").read_text(encoding="utf-8"))[0])
        tiles = json.loads(Path(tiles_path).read_text(encoding="utf-8"))
        dem = TerrariumDem(dem_dir) if dem_dir is not None else None
        if dem is not None and not dem.available():
            dem = None
        no_detail: set[tuple[int, int]] = set()
        base_path = Path(preview_dir) / "city-base.json"
        if dem is not None and base_path.is_file():
            from src.gis.infrastructure_slicer import build_infrastructure, infrastructure_for_tile

            infra = build_infrastructure(json.loads(base_path.read_text(encoding="utf-8")), terrain.height_m)
            for t in tiles:
                cu, cv = to_uv(*t["gc"])
                if infrastructure_for_tile(infra, cu, cv):
                    no_detail.add((round(cu / PITCH), round(cv / PITCH)))
        _FIELDS[key] = GroundField(terrain, tiles, dem=dem, to_uv=to_uv, to_ll=to_ll, pitch=PITCH,
                                   no_detail=no_detail)
    return _FIELDS[key]
