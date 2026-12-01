"""One continuous ground surface for the whole compressed city, with New York's real slopes.

The map keeps every block as a 1:1 copy of a real 120 m window (game point ``p`` shows real point
``rc + (p - gc)``), but packs the blocks 4x closer than in reality (140 m apart in game, ~560 m in New
York). Heights follow from that:

* **Between blocks** the ground is the city terrain grid (``preview/city-terrain.json``: real elevation
  at the real place each game point shows, 20 m grid, continuous) scaled to a quarter of real height,
  the same factor as the horizontal squeeze. A hill therefore climbs at its real steepness: it is
  shorter because three of every four blocks along it were left out, so it is also lower.
* **Inside each block** the ground is the real ground of that block's window at full size, tilt
  included, from zoom-15 elevation tiles (about 3.6 m per pixel): a street segment that rises 4% in
  New York rises 4% in the game. It is anchored at the regional height of the block and faded into the
  regional surface towards the block edge, so neighbouring blocks share their edge heights exactly
  (no steps, no cracks).

Blocks with expressway or bridge decks keep the regional surface (decks and their pillars are shaped
from it). Land never drops below 0.4 m (the sea plane is z 0 everywhere).

History: the first continuous version (2026-11-29) used half height between blocks, which with the 4x
squeeze made every regional slope 2x steeper than real (2% of road links over 15%), and replaced each
block's real tilt with that regional slope.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any, Callable, Iterable

try:
    from PIL import Image
except ImportError:  # pragma: no cover - allows geometry/slot helpers without Pillow
    Image = None  # type: ignore[assignment]

DEFAULT_DEM15_DIR = Path(r"D:\nyc-map-build\dl_terrain_z15")
DEFAULT_SLOTS_MANIFEST = Path(__file__).resolve().parents[2] / "config" / "slots_manifest.json"
SLOT_BOUNDARY_LOCK_TOL_M = 2.5

# city-terrain.json stores real elevation x0.5; x0.5 again = x0.25 = the map's squeeze between blocks.
REGIONAL_SCALE = 0.5
LOCAL_SCALE = 1.0       # inside a block the content is 1:1, so the ground is too
DETAIL_INNER = 40.0     # the block's own real ground within this half-size (m) of its centre
DETAIL_OUTER = 68.0     # the regional surface from here (the block edge is 70 m from the centre)
DETAIL_LOW = -4.0       # real elevation below this (water) counts as this
DETAIL_MAX = 15.0       # cap on a block's local relief either way (m)
LAND_MIN = 0.4          # land never drops to the water plane (z 0); city_terrain uses 0.4 for land
REAL_LAND_M = 0.5       # real elevation at or above this counts as dry land
SEA_CLEAR_M = 0.1       # ground that is not real water stays this far above the sea plane


def load_slots_manifest(path: Path | str | None = None) -> list[dict[str, Any]]:
    """Read plug-and-play housing/district slots from ``config/slots_manifest.json``."""
    target = Path(path) if path is not None else DEFAULT_SLOTS_MANIFEST
    if not target.is_file():
        return []
    raw = json.loads(target.read_text(encoding="utf-8"))
    if isinstance(raw, dict):
        raw = raw.get("slots", [])
    return [row for row in raw if isinstance(row, dict) and row.get("footprint_polygon_world")]


def _point_in_ring(x: float, y: float, ring: list[list[float]] | list[tuple[float, float]]) -> bool:
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = float(ring[i][0]), float(ring[i][1])
        xj, yj = float(ring[j][0]), float(ring[j][1])
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _dist_point_to_ring(x: float, y: float, ring: list[list[float]] | list[tuple[float, float]]) -> float:
    n = len(ring)
    if n < 2:
        return math.inf
    best = math.inf
    for i in range(n):
        ax, ay = float(ring[i][0]), float(ring[i][1])
        bx, by = float(ring[(i + 1) % n][0]), float(ring[(i + 1) % n][1])
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        t = 0.0 if seg2 <= 1e-12 else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / seg2))
        d = math.hypot(x - (ax + t * dx), y - (ay + t * dy))
        if d < best:
            best = d
    return best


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


def _smoothstep(e0: float, e1: float, x: float) -> float:
    t = min(1.0, max(0.0, (x - e0) / (e1 - e0)))
    return t * t * (3.0 - 2.0 * t)


class GroundField:
    """Continuous ground height ``height_m(x, y)`` in game metres (drop-in for ``TerrainGrid``)."""

    def __init__(self, terrain: Any, tiles: Iterable[dict[str, Any]], *,
                 dem: Any | None = None, to_uv: Callable, to_ll: Callable, pitch: float,
                 regional_scale: float = REGIONAL_SCALE, local_scale: float = LOCAL_SCALE,
                 no_detail: Iterable[tuple[int, int]] = (), direct_dem: bool = False,
                 slots: Iterable[dict[str, Any]] | None = None,
                 slot_boundary_tol_m: float = SLOT_BOUNDARY_LOCK_TOL_M):
        self.terrain, self.dem = terrain, dem
        self.to_uv, self.to_ll, self.pitch = to_uv, to_ll, pitch
        self.regional_scale, self.local_scale = regional_scale, local_scale
        self.direct_dem = bool(direct_dem)
        self.tiles: dict[tuple[int, int], dict[str, Any]] = {}
        for t in tiles:
            u, v = to_uv(*t["gc"])
            self.tiles[(round(u / pitch), round(v / pitch))] = {"gc": t["gc"], "rc": t["rc"], "uv": (u, v)}
        self.no_detail = set(no_detail)
        self._anchor: dict[tuple[int, int], tuple[float, float] | None] = {}
        self.corrections: dict[tuple[int, int], float] = {}
        self.lattice_m = 5.0
        self.grading: dict[str, Any] = {}
        self.slot_boundary_tol_m = float(slot_boundary_tol_m)
        self.slots: list[dict[str, Any]] = []
        self._slot_bboxes: list[tuple[float, float, float, float, dict[str, Any]]] = []
        if slots is not None:
            self.set_slots(slots)

    def set_slots(self, slots: Iterable[dict[str, Any]]) -> None:
        """Install plug-and-play slot footprints so boundary vertices lock to exact ``pad_z``."""
        self.slots = [dict(s) for s in slots if isinstance(s, dict) and s.get("footprint_polygon_world")]
        self._slot_bboxes = []
        for s in self.slots:
            ring = s["footprint_polygon_world"]
            xs = [float(p[0]) for p in ring]
            ys = [float(p[1]) for p in ring]
            self._slot_bboxes.append((min(xs), min(ys), max(xs), max(ys), s))

    def slot_at(self, x: float, y: float) -> dict[str, Any] | None:
        """Return the slot containing world ``(x, y)`` strictly inside its cutout, or None."""
        for minx, miny, maxx, maxy, slot in self._slot_bboxes:
            if minx <= x <= maxx and miny <= y <= maxy and _point_in_ring(x, y, slot["footprint_polygon_world"]):
                return slot
        return None

    def is_inside_slot(self, x: float, y: float) -> bool:
        return self.slot_at(x, y) is not None

    def slot_boundary_pad_z(self, x: float, y: float, tol_m: float | None = None) -> float | None:
        """Return ``pad_z`` when ``(x, y)`` sits inside or touches a slot perimeter within ``tol_m``."""
        if not self._slot_bboxes:
            return None
        tol = self.slot_boundary_tol_m if tol_m is None else float(tol_m)
        for minx, miny, maxx, maxy, slot in self._slot_bboxes:
            if x < minx - tol or x > maxx + tol or y < miny - tol or y > maxy + tol:
                continue
            ring = slot["footprint_polygon_world"]
            if _point_in_ring(x, y, ring) or _dist_point_to_ring(x, y, ring) <= tol:
                return float(slot["pad_z"])
        return None

    def set_corrections(self, corrections: dict[tuple[int, int], float], lattice_m: float) -> None:
        """Road-grading corrections on a city-wide lattice in the street-grid (UV) frame."""
        self.corrections, self.lattice_m = dict(corrections), float(lattice_m)

    def correction_m(self, x: float, y: float) -> float:
        if not self.corrections:
            return 0.0
        u, v = self.to_uv(x, y)
        fu, fv = u / self.lattice_m, v / self.lattice_m
        i, j = math.floor(fu), math.floor(fv)
        a, b = fu - i, fv - j
        c = self.corrections
        return (c.get((i, j), 0.0) * (1 - a) * (1 - b) + c.get((i + 1, j), 0.0) * a * (1 - b)
                + c.get((i, j + 1), 0.0) * (1 - a) * b + c.get((i + 1, j + 1), 0.0) * a * b)

    def regional_m(self, x: float, y: float) -> float:
        """The between-blocks surface (also what expressway / bridge decks are shaped from)."""
        return self.regional_scale * self.terrain.height_m(x, y)

    def _real(self, rx: float, ry: float) -> float | None:
        e = self.dem.elev(*self.to_ll(rx, ry))
        return None if e is None else max(DETAIL_LOW, e)

    def _uv_to_xy_delta(self, du: float, dv: float) -> tuple[float, float]:
        # to_uv is a rotation, so its inverse is the transpose
        ux, uy = self.to_uv(1.0, 0.0)
        vx, vy = self.to_uv(0.0, 1.0)
        return du * ux + dv * uy, du * vx + dv * vy

    def _block_anchor(self, key: tuple[int, int]) -> tuple[float, float] | None:
        """(regional height at the block centre, mean real elevation of the block's core)."""
        if key not in self._anchor:
            t = self.tiles[key]
            vals = []
            for a in range(-4, 5):
                for b in range(-4, 5):
                    dx, dy = self._uv_to_xy_delta(a * DETAIL_INNER / 4, b * DETAIL_INNER / 4)
                    e = self._real(t["rc"][0] + dx, t["rc"][1] + dy)
                    if e is not None:
                        vals.append(e)
            self._anchor[key] = ((self.regional_m(*t["gc"]), sum(vals) / len(vals))
                                 if len(vals) >= 40 else None)
        return self._anchor[key]

    def local(self, x: float, y: float) -> tuple[float, float, float] | None:
        """(weight, height, real elevation) of the block's own real ground here, or None outside any block."""
        if self.dem is None:
            return None
        u, v = self.to_uv(x, y)
        key = (round(u / self.pitch), round(v / self.pitch))
        t = self.tiles.get(key)
        if t is None or key in self.no_detail:
            return None
        du, dv = u - t["uv"][0], v - t["uv"][1]
        w = 1.0 - _smoothstep(DETAIL_INNER, DETAIL_OUTER, max(abs(du), abs(dv)))
        if w <= 0.0:
            return None
        anchor = self._block_anchor(key)
        if anchor is None:
            return None
        e = self._real(t["rc"][0] + (x - t["gc"][0]), t["rc"][1] + (y - t["gc"][1]))
        if e is None:
            return None
        relief = max(-DETAIL_MAX, min(DETAIL_MAX, (e - anchor[1]) * self.local_scale))
        return w, anchor[0] + relief, e

    def direct_real_elevation(self, x: float, y: float) -> float | None:
        """Sample the exact source terrain for a contiguous 1:1 tile.

        This deliberately does not blend, cap local relief, or apply the
        legacy city compression.  It is only enabled for a scope whose source
        and game tile grids have already passed the contiguous-plan contract.
        """
        if self.dem is None:
            return None
        u, v = self.to_uv(x, y)
        tile = self.tiles.get((round(u / self.pitch), round(v / self.pitch)))
        if tile is None:
            return None
        rx = float(tile["rc"][0]) + (x - float(tile["gc"][0]))
        ry = float(tile["rc"][1]) + (y - float(tile["gc"][1]))
        return self._real(rx, ry)

    def height_m(self, x: float, y: float) -> float:
        locked_pad_z = self.slot_boundary_pad_z(x, y)
        if locked_pad_z is not None:
            return locked_pad_z
        if self.direct_dem:
            direct = self.direct_real_elevation(x, y)
            if direct is not None:
                return direct
        raw = self.terrain.height_m(x, y)
        h = self.regional_scale * raw
        loc = self.local(x, y)
        real_land = real_water = False
        if loc is not None:
            w, lh, e = loc
            h = w * lh + (1.0 - w) * h
            real_land, real_water = e >= REAL_LAND_M, e < REAL_LAND_M
        h += self.correction_m(x, y)
        if raw >= LAND_MIN or real_land:
            # Land stays above the sea plane. Real dips are full size but the regional surface is at a
            # quarter height, so near the shore a block's real dip could otherwise reach below z 0 and
            # show the sea as puddles on dry streets (2.8% of ground points in 309 blocks).
            h = max(h, LAND_MIN)
        elif not real_water:
            h = max(h, SEA_CLEAR_M)   # only a block's real water may go below the sea plane
        return h


def _closest_point_on_polyline_xyz(
    px: float,
    py: float,
    polyline_xyz: list[tuple[float, float, float]],
) -> tuple[float, float]:
    """Return (min_horizontal_dist_m, interpolated_z) from (px, py) to a 3D polyline."""
    best_d = math.inf
    best_z = 0.0
    for i in range(len(polyline_xyz) - 1):
        ax, ay, az = float(polyline_xyz[i][0]), float(polyline_xyz[i][1]), float(polyline_xyz[i][2])
        bx, by, bz = float(polyline_xyz[i + 1][0]), float(polyline_xyz[i + 1][1]), float(polyline_xyz[i + 1][2])
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        t = 0.0 if seg2 <= 1e-12 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg2))
        cx, cy = ax + t * dx, ay + t * dy
        d = math.hypot(px - cx, py - cy)
        if d < best_d:
            best_d = d
            best_z = az + t * (bz - az)
    return best_d, best_z


def carve_roadbed_corridors_and_snap_terrain(
    grid_points_xy: list[tuple[float, float]],
    grid_zs: list[float],
    grid_n: int,
    road_corridors: list[dict[str, Any]],
    *,
    default_sidewalk_w_m: float = 2.8,
    curb_height_m: float = 0.15,
    snap_margin_m: float = 1.5,
) -> dict[str, Any]:
    """Grade-roads-first terrain carving: carve roadbed corridors and snap perimeter vertices.

    For every road corridor ``{"centerline_xyz": [(x, y, z), ...], "road_width_m": float,
    "sidewalk_width_m": float}``:
      1. Carves out every terrain grid cell whose center falls inside
         ``road_half_width + sidewalk_width`` so ground triangles NEVER poke
         through asphalt or sidewalks.
      2. Snaps every terrain vertex on the perimeter of a carved corridor cell
         (or within ``snap_margin_m`` of the outer sidewalk edge) flush to the
         exact outer sidewalk elevation (``road_z + curb_height_m``).

    Returns a dict with ``snapped_zs`` (updated ``(n+1)^2`` heights),
    ``cell_keep_mask`` (``n*n`` booleans; ``False`` = carved roadbed cell),
    ``carved_cell_count``, and ``snapped_vertex_count``.
    """
    n = int(grid_n)
    stride = n + 1
    if len(grid_points_xy) != stride * stride or len(grid_zs) != stride * stride:
        raise ValueError(f"Expected {(n + 1) ** 2} grid points/heights for n={n}")

    parsed_corridors: list[tuple[list[tuple[float, float, float]], float]] = []
    for cor in road_corridors or []:
        pts = cor.get("centerline_xyz") or []
        if len(pts) < 2:
            continue
        rw = float(cor.get("road_width_m", 10.0))
        sw = float(cor.get("sidewalk_width_m", default_sidewalk_w_m))
        corridor_half = max(1.0, rw * 0.5) + max(0.0, sw)
        parsed_corridors.append(
            ([(float(p[0]), float(p[1]), float(p[2])) for p in pts], corridor_half)
        )

    snapped_zs = [float(z) for z in grid_zs]
    cell_keep = [True] * (n * n)
    if not parsed_corridors:
        return {
            "snapped_zs": snapped_zs,
            "cell_keep_mask": cell_keep,
            "carved_cell_count": 0,
            "snapped_vertex_count": 0,
        }

    # 1. Carve terrain cells inside roadbed + sidewalk corridors
    carved_cells = 0
    perimeter_verts: set[int] = set()
    for b in range(n):
        for a in range(n):
            i0 = b * stride + a
            i1 = i0 + 1
            i3 = i0 + stride
            i2 = i3 + 1
            cx = 0.25 * (grid_points_xy[i0][0] + grid_points_xy[i1][0] + grid_points_xy[i2][0] + grid_points_xy[i3][0])
            cy = 0.25 * (grid_points_xy[i0][1] + grid_points_xy[i1][1] + grid_points_xy[i2][1] + grid_points_xy[i3][1])
            inside_corridor = False
            for poly_xyz, half_cor in parsed_corridors:
                d, _ = _closest_point_on_polyline_xyz(cx, cy, poly_xyz)
                if d < half_cor:
                    inside_corridor = True
                    break
            if inside_corridor:
                cell_keep[b * n + a] = False
                carved_cells += 1
                perimeter_verts.update((i0, i1, i2, i3))

    # 2. Snap terrain perimeter vertices flush to outer sidewalk edge elevation
    snapped_count = 0
    for v_idx, (vx, vy) in enumerate(grid_points_xy):
        best_gap = math.inf
        best_target_z = None
        inside_any = False
        for poly_xyz, half_cor in parsed_corridors:
            d, rz = _closest_point_on_polyline_xyz(vx, vy, poly_xyz)
            if d <= half_cor:
                inside_any = True
                gap = abs(half_cor - d)
                if gap < best_gap:
                    best_gap = gap
                    best_target_z = rz + curb_height_m
            elif d <= half_cor + snap_margin_m:
                gap = d - half_cor
                if gap < best_gap:
                    best_gap = gap
                    best_target_z = rz + curb_height_m
        if best_target_z is not None and (v_idx in perimeter_verts or inside_any or best_gap <= snap_margin_m):
            snapped_zs[v_idx] = round(float(best_target_z), 4)
            snapped_count += 1

    return {
        "snapped_zs": snapped_zs,
        "cell_keep_mask": cell_keep,
        "carved_cell_count": carved_cells,
        "snapped_vertex_count": snapped_count,
    }



_FIELDS: dict[tuple[str, str, str], GroundField] = {}


def load_ground_field(preview_dir: Path, tiles_path: Path, *, dem_dir: Path | str | None = DEFAULT_DEM15_DIR,
                      official_dem_path: Path | str | None = None, require_official_dem: bool = False,
                      direct_dem: bool = False, terrain: Any | None = None, graded: bool = True) -> GroundField:
    """Build (once per inputs) the city's ground field. Without the zoom-15 tiles it is just the regional surface.

    ``tiles_path`` must list the whole city (not one slice): road grading spans the whole road network,
    and every slice has to see the same ground at its borders.
    """
    import sys

    repo = Path(__file__).resolve().parents[2]
    if str(repo / "pipeline" / "scripts") not in sys.path:
        sys.path.insert(0, str(repo / "pipeline" / "scripts"))
    from common import PITCH, from_uv, to_ll, to_uv  # noqa: E402

    if direct_dem and not official_dem_path:
        raise ValueError("direct_dem requires an official_dem_path")
    effective_graded = bool(graded and not direct_dem)
    dem_key = str(official_dem_path) if official_dem_path else str(dem_dir)
    key = (str(Path(preview_dir).resolve()), str(Path(tiles_path).resolve()),
           f"{dem_key}|{effective_graded}|direct={direct_dem}")
    if key not in _FIELDS:
        if terrain is None:
            from src.gis.slice_exporter import TerrainGrid
            terrain = TerrainGrid(json.loads((Path(preview_dir) / "city-terrain.json").read_text(encoding="utf-8"))[0])
        tiles = json.loads(Path(tiles_path).read_text(encoding="utf-8"))
        if official_dem_path is not None:
            from src.gis.nyc_bare_earth_dem import NycBareEarthDem

            dem = NycBareEarthDem(official_dem_path)
        else:
            dem = TerrariumDem(dem_dir) if dem_dir is not None else None
        if dem is not None and not dem.available():
            if require_official_dem:
                raise FileNotFoundError(f"required official bare-earth DEM is unavailable: {official_dem_path}")
            dem = None
        base_path = Path(preview_dir) / "city-base.json"
        dem_cache_path = getattr(dem, "path", getattr(dem, "dir", None)) if dem else None
        disk_key = _ground_cache_key(Path(preview_dir), Path(tiles_path), dem_cache_path, effective_graded,
                                     direct_dem=direct_dem)
        cached = _ground_cache_get(disk_key)
        if cached is not None:
            field = GroundField(terrain, tiles, dem=dem, to_uv=to_uv, to_ll=to_ll, pitch=PITCH,
                                no_detail=cached["no_detail"], direct_dem=direct_dem)
            field.set_corrections(cached["corrections"], cached["lattice_m"])
            field.grading = {**cached["grading"], "from_cache": True}
            _FIELDS[key] = field
            return field
        no_detail: set[tuple[int, int]] = set()
        if dem is not None and base_path.is_file():
            from src.gis.infrastructure_slicer import build_infrastructure, infrastructure_for_tile

            infra = build_infrastructure(json.loads(base_path.read_text(encoding="utf-8")), terrain.height_m)
            for t in tiles:
                cu, cv = to_uv(*t["gc"])
                if infrastructure_for_tile(infra, cu, cv):
                    no_detail.add((round(cu / PITCH), round(cv / PITCH)))
        field = GroundField(terrain, tiles, dem=dem, to_uv=to_uv, to_ll=to_ll, pitch=PITCH, no_detail=no_detail,
                            direct_dem=direct_dem)
        streets_path = Path(preview_dir) / "city-streets.json"
        if effective_graded and dem is not None and base_path.is_file() and streets_path.is_file():
            from src.gis.road_graph import TileGround, graph_from_records
            from src.gis.road_grading import grade_field

            graph = graph_from_records(json.loads(streets_path.read_text(encoding="utf-8")),
                                       json.loads(base_path.read_text(encoding="utf-8")),
                                       TileGround(tiles, {t["id"] for t in tiles}, terrain, field), field.regional_m)
            field.grading = grade_field(field, graph, to_uv=to_uv, from_uv=from_uv)
            # the same precision the disk cache keeps, so cached and fresh processes build identical ground
            field.set_corrections({k: round(c, 4) for k, c in field.corrections.items()}, field.lattice_m)
        if direct_dem:
            field.grading = {"mode": "direct_official_dem", "from_cache": False}
        _ground_cache_put(disk_key, field)
        _FIELDS[key] = field
    return _FIELDS[key]


# The ground field takes ~20 s to build (infrastructure + road grading over the whole city). Parallel
# slice builds each need it, so the result is kept on disk, keyed by every input and this code.
GROUND_CACHE_VERSION = 1
_DEFAULT_GROUND_CACHE = (
    r"D:\nyc-map-build\ground_cache" if os.name == "nt" else "/tmp/nyc-map-build/ground_cache"
)
GROUND_CACHE_DIR = Path(os.environ.get("NYC_GROUND_CACHE", _DEFAULT_GROUND_CACHE))


def _ground_cache_key(preview_dir: Path, tiles_path: Path, dem_dir: Path | None, graded: bool,
                      *, direct_dem: bool = False) -> str | None:
    if not GROUND_CACHE_DIR.parent.is_dir():
        return None
    h = hashlib.sha256(f"v{GROUND_CACHE_VERSION}|graded={graded}|direct={direct_dem}".encode())
    for p in (preview_dir / "city-terrain.json", tiles_path, preview_dir / "city-base.json",
              preview_dir / "city-streets.json"):
        if p.is_file():
            h.update(p.name.encode())
            h.update(p.read_bytes())
    here = Path(__file__).resolve().parent
    for src in ("ground.py", "road_grading.py", "road_graph.py", "infrastructure_slicer.py"):
        if (here / src).is_file():
            h.update((here / src).read_bytes())
    if dem_dir is not None:
        for f in sorted(Path(dem_dir).glob("t_*.png")):
            h.update(f"{f.name}:{f.stat().st_size}".encode())
    return h.hexdigest()[:32]


def _ground_cache_get(key: str | None) -> dict[str, Any] | None:
    if key is None:
        return None
    path = GROUND_CACHE_DIR / f"ground_{key}.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {"no_detail": {tuple(k) for k in raw["no_detail"]},
            "corrections": {(int(i), int(j)): float(c) for i, j, c in raw["corrections"]},
            "lattice_m": float(raw["lattice_m"]), "grading": raw.get("grading", {})}


def _ground_cache_put(key: str | None, field: GroundField) -> None:
    if key is None:
        return
    try:
        GROUND_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        payload = {"no_detail": sorted(list(k) for k in field.no_detail),
                   "corrections": [[i, j, round(c, 4)] for (i, j), c in sorted(field.corrections.items())],
                   "lattice_m": field.lattice_m, "grading": field.grading}
        tmp = GROUND_CACHE_DIR / f"ground_{key}.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        os.replace(tmp, GROUND_CACHE_DIR / f"ground_{key}.json")
    except OSError:
        pass
