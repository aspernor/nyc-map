"""Phase 1 terrain sources: DEM + vector inputs for the citywide terrain compiler, cached under
D:\\nyc-map-build\\cache\\phase1_terrain.

Frames
    real    EPSG:32618 (UTM 18N) metres.
    layout  real + piece offset (1:1, no rotation), from pipeline/scripts/export_world_geometry.py.
            Layout [0, 0, 0] = game world [0, 0, 0]; sea level Z = 0.

DEMs (both NAVD88 metres)
    NYC  NYS ITS NYC_TopoBathymetric_2017_1_meter ImageServer, requested in EPSG:2263 (US ft) on a global tile
         grid of 1000 x 1000 px at 1 m (3.2808333 US ft) per pixel. Values are metres (not feet).
    NJ   USGS 3DEP 3DEPElevation ImageServer (bare earth, best available: 1 m LiDAR here), requested in EPSG:32618
         on a global 1000 m tile grid at 1 m per pixel.
    Each landmass samples its primary source and falls back to the other where the primary has no data.

Vectors
    NYC footprints: NYC Open Data Building Footprints (5zhs-2jue), per piece real bbox.
    NJ footprints:  OpenStreetMap building=* ways via Overpass (mask only; nothing is redistributed).
    LION roads/rail (cached citywide by world_atlas_fetch), Planimetric retaining walls (local jsonl).
"""
from __future__ import annotations

import json
import math
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

import numpy as np

CACHE = Path(r"D:\nyc-map-build\cache\phase1_terrain")
NYC_DEM = "https://elevation.its.ny.gov/arcgis/rest/services/NYC_TopoBathymetric_2017_1_meter/ImageServer"
USGS_3DEP = "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer"
OVERPASS = "https://overpass-api.de/api/interpreter"
UA = "rome-atlas-phase1/1.0"
US_FT = 1200.0 / 3937.0
TILE_PX = 1000
SP_PX_FT = 1.0 / US_FT            # 1 m in US survey feet
NODATA = -9999.0
NYC_LANDMASSES = ("manhattan", "bronx", "bk_qn", "staten_island", "rikers")
MAX_WORKERS = 2


# ------------------------------------------------------------------------------------------------ frames
def _tf(src: str, dst: str):
    from rasterio.warp import transform

    def f(x, y):
        xs, ys = transform(src, dst, np.atleast_1d(x).astype(float).tolist(), np.atleast_1d(y).astype(float).tolist())
        return np.asarray(xs), np.asarray(ys)
    return f


utm_to_sp = _tf("EPSG:32618", "EPSG:2263")
utm_to_ll = _tf("EPSG:32618", "EPSG:4326")
ll_to_utm = _tf("EPSG:4326", "EPSG:32618")


class QuadMap:
    """2-D quadratic polynomial fitted to an exact CRS transform over a box (sub-millimetre over a few km);
    evaluating it is ~100x faster than the per-point GDAL transform for millions of grid nodes."""

    def __init__(self, f: Callable, box: tuple[float, float, float, float], n: int = 25):
        x0, y0, x1, y1 = box
        gx, gy = np.meshgrid(np.linspace(x0, x1, n), np.linspace(y0, y1, n))
        tx, ty = f(gx.ravel(), gy.ravel())
        self.c = (x0 + x1) / 2, (y0 + y1) / 2
        A = self._design(gx.ravel(), gy.ravel())
        self.kx = np.linalg.lstsq(A, tx, rcond=None)[0]
        self.ky = np.linalg.lstsq(A, ty, rcond=None)[0]
        self.max_residual = float(max(np.abs(A @ self.kx - tx).max(), np.abs(A @ self.ky - ty).max()))

    def _design(self, x, y):
        u, v = (np.asarray(x, float) - self.c[0]) / 1000.0, (np.asarray(y, float) - self.c[1]) / 1000.0
        return np.stack([np.ones_like(u), u, v, u * u, u * v, v * v, u ** 3, u * u * v, u * v * v, v ** 3], -1)

    def __call__(self, x, y):
        A = self._design(x, y)
        return A @ self.kx, A @ self.ky


# ------------------------------------------------------------------------------------------------ HTTP
def _get(url: str, dest: Path, *, data: bytes | None = None, retries: int = 5, timeout: int = 180) -> Path:
    if dest.is_file() and dest.stat().st_size > 0:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    last = None
    for k in range(retries):
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
            if not body:
                raise IOError("empty response")
            if body[:1] == b"{" and b'"error"' in body[:300]:
                raise IOError(body[:300].decode("utf-8", "replace"))
            tmp = dest.with_suffix(dest.suffix + ".part")
            tmp.write_bytes(body)
            tmp.replace(dest)
            return dest
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(3.0 * (k + 1))
    raise RuntimeError(f"download failed: {url[:200]} ({last})")


# ------------------------------------------------------------------------------------------------ DEM tiles
def nyc_tile_bbox(i: int, j: int) -> tuple[float, float, float, float]:
    s = TILE_PX * SP_PX_FT
    return i * s, j * s, (i + 1) * s, (j + 1) * s


def nj_tile_bbox(i: int, j: int) -> tuple[float, float, float, float]:
    return i * 1000.0, j * 1000.0, (i + 1) * 1000.0, (j + 1) * 1000.0


def fetch_nyc_tile(i: int, j: int) -> Path:
    x0, y0, x1, y1 = nyc_tile_bbox(i, j)
    q = {"bbox": f"{x0:.4f},{y0:.4f},{x1:.4f},{y1:.4f}", "bboxSR": 2263, "imageSR": 2263,
         "size": f"{TILE_PX},{TILE_PX}", "format": "tiff", "pixelType": "F32", "noData": NODATA,
         "interpolation": "RSP_BilinearInterpolation", "f": "image"}
    return _get(f"{NYC_DEM}/exportImage?{urllib.parse.urlencode(q)}", CACHE / "dem_nyc2017" / f"nyc_{i}_{j}.tif")


def fetch_nj_tile(i: int, j: int) -> Path:
    x0, y0, x1, y1 = nj_tile_bbox(i, j)
    q = {"bbox": f"{x0:.1f},{y0:.1f},{x1:.1f},{y1:.1f}", "bboxSR": 32618, "imageSR": 32618,
         "size": f"{TILE_PX},{TILE_PX}", "format": "tiff", "pixelType": "F32", "noData": NODATA,
         "interpolation": "RSP_BilinearInterpolation", "f": "image"}
    return _get(f"{USGS_3DEP}/exportImage?{urllib.parse.urlencode(q)}", CACHE / "dem_3dep" / f"3dep_{i}_{j}.tif")


def tiles_for_polygon(poly_utm, source: str) -> list[tuple[int, int]]:
    """Tile indices whose footprint intersects a real-frame (UTM) polygon."""
    from shapely.geometry import box

    if source == "nyc":
        bx = poly_utm.bounds
        qm = QuadMap(utm_to_sp, bx, n=9)
        sx, sy = qm(np.array([bx[0], bx[2], bx[0], bx[2]]), np.array([bx[1], bx[1], bx[3], bx[3]]))
        s = TILE_PX * SP_PX_FT
        cand = [(i, j) for i in range(int(math.floor(sx.min() / s)), int(math.floor(sx.max() / s)) + 1)
                for j in range(int(math.floor(sy.min() / s)), int(math.floor(sy.max() / s)) + 1)]
        # keep tiles whose (approximate, inverse-quadratic) UTM footprint touches the polygon
        inv = QuadMap(_tf("EPSG:2263", "EPSG:32618"), (sx.min() - s, sy.min() - s, sx.max() + s, sy.max() + s), n=9)
        out = []
        for i, j in cand:
            b = nyc_tile_bbox(i, j)
            ux, uy = inv(np.array([b[0], b[2], b[2], b[0]]), np.array([b[1], b[1], b[3], b[3]]))
            from shapely.geometry import Polygon
            if Polygon(np.c_[ux, uy]).intersects(poly_utm):
                out.append((i, j))
        return out
    bx = poly_utm.bounds
    return [(i, j) for i in range(int(bx[0] // 1000), int(bx[2] // 1000) + 1)
            for j in range(int(bx[1] // 1000), int(bx[3] // 1000) + 1)
            if box(*nj_tile_bbox(i, j)).intersects(poly_utm)]


def fetch_tiles(tiles: list[tuple[str, int, int]], log=print) -> dict[tuple[str, int, int], Path]:
    out: dict[tuple[str, int, int], Path] = {}

    def one(t):
        src, i, j = t
        return t, (fetch_nyc_tile(i, j) if src == "nyc" else fetch_nj_tile(i, j))

    todo = sorted(set(tiles))
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        for k, (t, p) in enumerate(ex.map(one, todo)):
            out[t] = p
            if (k + 1) % 25 == 0:
                log(f"    dem tiles {k + 1}/{len(todo)}")
    return out


class TileSampler:
    """Bilinear sampler over a set of cached 1000 x 1000 tiles of one source (nodata -> NaN)."""

    def __init__(self, source: str, paths: dict[tuple[int, int], Path]):
        import rasterio

        self.source = source
        self.arr: dict[tuple[int, int], np.ndarray] = {}
        for (i, j), p in paths.items():
            with rasterio.open(p) as ds:
                a = ds.read(1).astype(np.float32)
            a[(a <= -1000) | (a == NODATA) | ~np.isfinite(a)] = np.nan
            self.arr[(i, j)] = a
        self.size = TILE_PX * SP_PX_FT if source == "nyc" else 1000.0
        self.px = SP_PX_FT if source == "nyc" else 1.0

    def __call__(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """x, y in the source CRS (2263 ft for nyc, 32618 m for nj)."""
        x = np.asarray(x, np.float64)
        y = np.asarray(y, np.float64)
        out = np.full(x.shape, np.nan, np.float32)
        ti = np.floor(x / self.size).astype(np.int64)
        tj = np.floor(y / self.size).astype(np.int64)
        keys = np.unique(np.c_[ti.ravel(), tj.ravel()], axis=0)
        for i, j in keys:
            m = (ti == i) & (tj == j)
            a = self._padded(int(i), int(j))
            if a is None:
                continue
            # pixel centres: col c at x0 + (c + 0.5) px; rows run north -> south. Padded by one pixel all round.
            x0 = i * self.size
            y1 = (j + 1) * self.size
            col = (x[m] - x0) / self.px - 0.5 + 1.0
            row = (y1 - y[m]) / self.px - 0.5 + 1.0
            c0 = np.clip(np.floor(col).astype(np.int64), 0, a.shape[1] - 2)
            r0 = np.clip(np.floor(row).astype(np.int64), 0, a.shape[0] - 2)
            fc = (col - c0).astype(np.float32)
            fr = (row - r0).astype(np.float32)
            v00, v01 = a[r0, c0], a[r0, c0 + 1]
            v10, v11 = a[r0 + 1, c0], a[r0 + 1, c0 + 1]
            w = np.stack([(1 - fc) * (1 - fr), fc * (1 - fr), (1 - fc) * fr, fc * fr], -1)
            v = np.stack([v00, v01, v10, v11], -1)
            ok = np.isfinite(v)
            ws = (w * ok).sum(-1)
            val = (np.where(ok, v, 0) * w).sum(-1) / np.maximum(ws, 1e-6)
            out[m] = np.where(ws > 0.5, val, np.nan)
        return out

    _pad_cache: dict = {}

    def _padded(self, i: int, j: int):
        key = (id(self), i, j)
        if key in TileSampler._pad_cache:
            return TileSampler._pad_cache[key]
        if (i, j) not in self.arr:
            return None
        n = TILE_PX
        a = np.full((n + 2, n + 2), np.nan, np.float32)
        a[1:-1, 1:-1] = self.arr[(i, j)]
        for (di, dj), (dst, srcsl) in {
            (-1, 0): ((slice(1, -1), 0), (slice(None), -1)), (1, 0): ((slice(1, -1), -1), (slice(None), 0)),
            (0, 1): ((0, slice(1, -1)), (-1, slice(None))), (0, -1): ((-1, slice(1, -1)), (0, slice(None)))}.items():
            nb = self.arr.get((i + di, j + dj))
            if nb is not None:
                a[dst] = nb[srcsl]
        for (di, dj), (r, c, rs, cs) in {(-1, 1): (0, 0, -1, -1), (1, 1): (0, -1, -1, 0),
                                         (-1, -1): (-1, 0, 0, -1), (1, -1): (-1, -1, 0, 0)}.items():
            nb = self.arr.get((i + di, j + dj))
            if nb is not None:
                a[r, c] = nb[rs, cs]
        if len(TileSampler._pad_cache) > 64:
            TileSampler._pad_cache.clear()
        TileSampler._pad_cache[key] = a
        return a


# ------------------------------------------------------------------------------------------------ footprints
def fetch_nyc_footprints(tag: str, bbox_ll: tuple[float, float, float, float], log=print) -> Path:
    from src.gis import world_atlas_fetch as wf

    last = None
    for k in range(6):
        try:
            return wf.fetch_bbox_buildings(f"p1_{tag}", bbox_ll, log=log)
        except Exception as e:  # noqa: BLE001  (transient 5xx from the open-data API)
            last = e
            time.sleep(10.0 * (k + 1))
    raise RuntimeError(f"footprints {tag}: {last}")


def fetch_osm_footprints(tag: str, bbox_ll: tuple[float, float, float, float], log=print) -> Path:
    """OSM building ways (outer rings) inside a WGS84 bbox, as GeoJSON polygons. Used as a pit mask only."""
    dest = CACHE / "footprints" / f"osm_buildings_{tag}.geojson"
    if dest.is_file():
        return dest
    w, s, e, n = bbox_ll
    q = f'[out:json][timeout:180];(way["building"]({s},{w},{n},{e}););out geom;'
    raw = _get(OVERPASS, CACHE / "footprints" / f"_osm_raw_{tag}.json",
               data=urllib.parse.urlencode({"data": q}).encode("ascii"))
    doc = json.loads(raw.read_text(encoding="utf-8"))
    feats = []
    for el in doc.get("elements", []):
        g = el.get("geometry") or []
        if len(g) >= 4:
            ring = [[p["lon"], p["lat"]] for p in g]
            if ring[0] != ring[-1]:
                ring.append(ring[0])
            feats.append({"type": "Feature", "properties": {"osm_id": el.get("id")},
                          "geometry": {"type": "Polygon", "coordinates": [ring]}})
    dest.write_text(json.dumps({"type": "FeatureCollection", "source": "OpenStreetMap contributors (ODbL), building=*",
                                "bbox": bbox_ll, "features": feats}), encoding="utf-8")
    log(f"    osm footprints {tag}: {len(feats)}")
    return dest


def load_polys_utm(path: Path, key: str = "the_geom"):
    """GeoJSON / jsonl polygons (WGS84) -> list of shapely polygons in UTM."""
    from shapely.geometry import shape
    from shapely.ops import transform as stf

    feats = json.loads(Path(path).read_text(encoding="utf-8")).get("features", [])
    out = []
    f_ll = lambda x, y, z=None: tuple(ll_to_utm(x, y))  # noqa: E731
    for f in feats:
        g = f.get("geometry") or f.get(key)
        if not g:
            continue
        try:
            gg = shape(g)
            if not gg.is_valid:
                gg = gg.buffer(0)
            if gg.is_empty:
                continue
            out.append(stf(f_ll, gg))
        except Exception:  # noqa: BLE001
            continue
    return out


def load_retaining_walls_utm(bbox_utm_list: list[tuple[float, float, float, float]]):
    """Planimetric retaining walls (MultiLineString, WGS84 jsonl) -> UTM lines inside any of the given boxes."""
    from shapely.geometry import box, shape
    from shapely.ops import transform as stf

    boxes = [box(*b) for b in bbox_utm_list]
    p = Path(r"D:\nyc-map-build\raw_data\nyc\planimetric_v1\retaining_walls.jsonl")
    out = []
    f_ll = lambda x, y, z=None: tuple(ll_to_utm(x, y))  # noqa: E731
    with open(p, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            g = json.loads(line).get("the_geom")
            if not g:
                continue
            gg = stf(f_ll, shape(g))
            if any(gg.intersects(b) for b in boxes):
                out.append(gg)
    return out
