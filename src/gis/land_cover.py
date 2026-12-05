"""Phase 5A: real ground surfaces from the public NYC 6-inch Land Cover (2017) + tax lots.

Every slot runs the same code path (no per-slot overrides):

1. `fetch_land_cover_crop` reads only the slot's window out of the city-wide Cloud-Optimised GeoTIFF
   (HTTP range reads through GDAL `/vsicurl/`) and caches the crop on D: (never C:).
2. `land_cover_ground` resolves tree canopy to the surface under it (nearest non-canopy class: leaf-on
   2017 canopy hides most campus lawns), mode-downsamples to ~0.6 m cells, and polygonises grass and
   bare soil into the slot's local metre frame (`nu`, same equirectangular projection as
   `fetch_slot_site_data.wgs84_to_local_en`). Class 7 (other impervious) is left to the concrete
   partition, so the real campus walkways carve through the lawns by themselves.
3. `split_lawns` labels lawn pieces `yard_turf` (small residential tax lots: A*, B*, C0-C3) or
   `campus_lawn` (everything else: NYCHA / tower campuses / institutions).
4. `lot_fence_runs` traces interior side/rear lot lines of those residential lots (street fronts,
   buildings and driveways excluded) and `fence_panel_placements` snaps native chain-link panels
   along them.

Land cover classes (NYC OTI / U. Vermont SAL 2017): 1 tree canopy, 2 grass/shrubs, 3 bare soil,
4 water, 5 buildings, 6 roads, 7 other impervious, 8 railroads.
"""
from __future__ import annotations

import math
import os
import re
from pathlib import Path
from typing import Any, Iterable

import numpy as np

LAND_COVER_URL = "https://data.source.coop/betanyc/nyc-land-cover-2017/land-cover-2017/nyc-land-cover-2017.tif"
LAND_COVER_CACHE = Path(os.environ.get("NYC_LANDCOVER_CACHE", r"D:\nyc-map-build\landcover"))

CANOPY, GRASS, SOIL, WATER, BUILDING, ROAD, IMPERVIOUS, RAIL = 1, 2, 3, 4, 5, 6, 7, 8
N_CLASSES = 9

METERS_PER_DEG_LAT = 110574.0  # keep in sync with fetch_slot_site_data.py

DOWNSAMPLE = 4  # 0.5 ft source pixels -> 2 ft (~0.61 m) analysis cells
CANOPY_FILL_ITERS = 24  # ~15 m: wider canopy blobs are woodland floor -> lawn
LAWN_MIN_AREA_M2 = 6.0
LAWN_CLOSE_M = 0.35
LAWN_SIMPLIFY_M = 0.30
STREET_SIDEWALK_M = 4.5  # strip along every roadbed that stays concrete sidewalk

# Small residential building classes whose open ground is a private yard
YARD_CLASS_RE = re.compile(r"^(A\d|B\d|C[0-3])$")
# Backyard lot fences: 4 ft residential chain-link (vanilla prop_fnclink_01a, measured in-game with
# GetModelDimensions: local x -0.03..2.06, z 0..1.20; pivot at the panel END, panel along local +X). The
# 3.43 m tall prop_fnclink_03a read as a prison-yard maze in the in-game QA.
FENCE_PANEL_M = 2.06
FENCE_SOCKET = "yard_fence_ny"
FENCE_FRONT_SETBACK_M = 5.0
FENCE_BUILDING_CLEAR_M = 0.35
FENCE_MIN_RUN_M = 4.0  # shorter pieces read as stray stubs between yards
# Phase 5 polish: de-staircase raster edges (morphological close+open, Douglas-Peucker, Chaikin)
LAWN_SMOOTH_M = 0.60
LAWN_SMOOTH_TOL_M = 0.60
LAWN_CHAIKIN_ITERS = 2
CHAIKIN_SEGMENT_M = 1.0
LAWN_MIN_HOLE_M2 = 6.0
# Backyards: leaf-on canopy hides the yard floor. Under canopy inside a residential yard lot only the
# first ~1.2 m next to real paving may take a paved class (tree overhang over a driveway/patio); the
# rest is planted ground (the 2024 leaf-off ortho shows leaf litter / dormant lawn / beds there).
YARD_PAVED_OVERHANG_M = 1.2
FENCE_LAWN_REACH_M = 1.0  # lot fences only where they border lawn: never across paved driveways/plazas
FENCE_SPUR_MAX_TURN_DEG = 120.0  # split runs at hairpins sharper than this (acute < 60 deg), then drop short spurs


# --------------------------------------------------------------------------------------------------
# Fetch
# --------------------------------------------------------------------------------------------------

def fetch_land_cover_crop(bbox_wgs84: Iterable[float], cache_key: str, *, cache_dir: Path | None = None,
                          url: str = LAND_COVER_URL, force: bool = False) -> Path | None:
    """Crop the city-wide land-cover COG to `bbox_wgs84` (W, S, E, N) and cache it as a GeoTIFF."""
    cache_dir = Path(cache_dir or LAND_COVER_CACHE)
    out = cache_dir / f"{cache_key}_lc2017.tif"
    if out.is_file() and not force:
        return out
    try:
        import rasterio
        from rasterio.warp import transform_bounds
        from rasterio.windows import from_bounds

        os.environ.setdefault("GDAL_DISABLE_READDIR_ON_OPEN", "EMPTY_DIR")
        w, s, e, n = (float(v) for v in bbox_wgs84)
        src_path = url if not url.startswith("http") else f"/vsicurl/{url}"
        with rasterio.open(src_path) as ds:
            b = transform_bounds("EPSG:4326", ds.crs, w, s, e, n, densify_pts=21)
            # 10 m margin so polygons reach the slice edge after the overlap clip
            pad = 10.0 / 0.3048 if ds.crs and "2263" in str(ds.crs) else 10.0
            win = from_bounds(b[0] - pad, b[1] - pad, b[2] + pad, b[3] + pad, ds.transform)
            win = win.round_offsets().round_lengths()
            arr = ds.read(1, window=win, boundless=True, fill_value=0)
            prof = {"driver": "GTiff", "height": arr.shape[0], "width": arr.shape[1], "count": 1,
                    "dtype": "uint8", "crs": ds.crs, "transform": ds.window_transform(win),
                    "compress": "deflate", "tiled": True, "blockxsize": 256, "blockysize": 256, "nodata": 0}
        cache_dir.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp.tif")
        with rasterio.open(tmp, "w", **prof) as dst:
            dst.write(arr, 1)
        os.replace(tmp, out)
        return out
    except Exception as exc:  # offline / service down: the build keeps its OSM-only ground
        print(f"[land_cover] crop unavailable for {cache_key}: {exc}", flush=True)
        return None


# --------------------------------------------------------------------------------------------------
# Raster ops (numpy only)
# --------------------------------------------------------------------------------------------------

def mode_downsample(arr: np.ndarray, f: int) -> np.ndarray:
    """Majority class per f x f block (ties -> lowest class id, deterministic)."""
    h, w = (arr.shape[0] // f) * f, (arr.shape[1] // f) * f
    a = arr[:h, :w].reshape(h // f, f, w // f, f)
    counts = np.stack([(a == c).sum(axis=(1, 3)) for c in range(N_CLASSES)], axis=0)
    return counts.argmax(axis=0).astype(np.uint8)


def _shift(a: np.ndarray, dy: int, dx: int) -> np.ndarray:
    """a shifted by (dy, dx) with zero fill (np.roll would wrap the crop's far edge around)."""
    out = np.zeros_like(a)
    h, w = a.shape
    out[max(dy, 0):h + min(dy, 0), max(dx, 0):w + min(dx, 0)] = a[max(-dy, 0):h + min(-dy, 0), max(-dx, 0):w + min(-dx, 0)]
    return out


def resolve_canopy(lc: np.ndarray, iters: int = CANOPY_FILL_ITERS, *, planted: np.ndarray | None = None,
                   paved_reach: int = 2) -> np.ndarray:
    """Replace tree canopy with the nearest surface class seen around it (grass, soil, impervious,
    road). Canopy still unresolved after `iters` cells is woodland floor -> grass.

    `planted` (bool mask, e.g. residential yard lots): there paved classes may only spread
    `paved_reach` cells into the canopy; deeper canopy becomes grass/soil (backyard floor)."""
    out = lc.copy()
    paved_src = (IMPERVIOUS, ROAD)
    fill_from = np.isin(out, (GRASS, SOIL, IMPERVIOUS, ROAD))
    todo = out == CANOPY
    shifts = ((0, 1), (1, 0), (0, -1), (-1, 0))
    for it in range(iters):
        if not todo.any():
            break
        newly = np.zeros_like(todo)
        vals = np.zeros_like(out)
        for dy, dx in shifts:
            src_ok = _shift(fill_from, dy, dx)
            src_val = _shift(out, dy, dx)
            take = todo & src_ok & ~newly
            if planted is not None and it >= paved_reach:
                take &= ~(planted & np.isin(src_val, paved_src))
            vals[take] = src_val[take]
            newly |= take
        out[newly] = vals[newly]
        fill_from |= newly
        todo &= ~newly
    out[todo] = GRASS
    return out


def _rasterize_nu(geom: Any, aff: tuple[float, ...], shape: tuple[int, int]) -> np.ndarray:
    """Bool mask of a local-nu geometry on the grid described by `aff` (pixel -> nu, shapely order)."""
    from rasterio.features import rasterize
    from shapely.affinity import affine_transform

    if geom is None or geom.is_empty:
        return np.zeros(shape, dtype=bool)
    a, b, d, e, xo, yo = aff
    inv = np.linalg.inv(np.array([[a, b], [d, e]], dtype=float))
    px = affine_transform(geom, [inv[0, 0], inv[0, 1], inv[1, 0], inv[1, 1],
                                 -(inv[0, 0] * xo + inv[0, 1] * yo), -(inv[1, 0] * xo + inv[1, 1] * yo)])
    return rasterize([px], out_shape=shape, fill=0, default_value=1).astype(bool)


def _pixel_to_nu_affine(transform: Any, crs: Any, origin_lat: float, origin_lon: float,
                        shape: tuple[int, int]) -> tuple[float, float, float, float, float, float]:
    """Least-squares affine pixel (col, row) -> local nu metres. Over a ~600 m crop the State Plane ->
    WGS84 -> local-equirectangular chain is affine to well under 1 cm."""
    from rasterio.warp import transform as warp_transform

    h, w = shape
    cols = np.array([0, w, 0, w, w / 2.0], dtype=float)
    rows = np.array([0, 0, h, h, h / 2.0], dtype=float)
    xs = [transform.c + transform.a * c + transform.b * r for c, r in zip(cols, rows)]
    ys = [transform.f + transform.d * c + transform.e * r for c, r in zip(cols, rows)]
    lons, lats = warp_transform(crs, "EPSG:4326", xs, ys)
    m_lon = 111320.0 * math.cos(math.radians(origin_lat))
    e = (np.asarray(lons) - origin_lon) * m_lon
    n = (np.asarray(lats) - origin_lat) * METERS_PER_DEG_LAT
    A = np.column_stack([cols, rows, np.ones_like(cols)])
    ce, *_ = np.linalg.lstsq(A, e, rcond=None)
    cn, *_ = np.linalg.lstsq(A, n, rcond=None)
    # shapely affine_transform order: [a, b, d, e, xoff, yoff] for x' = a x + b y + xoff, y' = d x + e y + yoff
    return (float(ce[0]), float(ce[1]), float(cn[0]), float(cn[1]), float(ce[2]), float(cn[2]))


def _polygonize(mask: np.ndarray, aff: tuple[float, ...]) -> Any:
    from rasterio import features
    from shapely.affinity import affine_transform
    from shapely.geometry import shape
    from shapely.ops import unary_union

    polys = [shape(g) for g, v in features.shapes(mask.astype(np.uint8), mask=mask, connectivity=8) if v == 1]
    if not polys:
        from shapely.geometry import Polygon

        return Polygon()
    return affine_transform(unary_union(polys), aff)


def _clean(geom: Any, *, close_m: float, min_area_m2: float, simplify_m: float) -> Any:
    from shapely.geometry import MultiPolygon, Polygon

    if geom is None or geom.is_empty:
        return Polygon()
    g = geom.buffer(close_m, join_style=2).buffer(-close_m, join_style=2).buffer(0)
    parts = [p for p in (g.geoms if hasattr(g, "geoms") else [g]) if isinstance(p, Polygon) and p.area >= min_area_m2]
    if not parts:
        return Polygon()
    return MultiPolygon(parts).simplify(simplify_m, preserve_topology=True).buffer(0)


def chaikin(coords: list[tuple[float, float]], iters: int = LAWN_CHAIKIN_ITERS, closed: bool = True) -> list[tuple[float, float]]:
    """Chaikin corner cutting (1/4-3/4); closed rings stay closed."""
    pts = list(coords[:-1]) if closed and len(coords) > 1 and coords[0] == coords[-1] else list(coords)
    for _ in range(max(0, iters)):
        if len(pts) < 3:
            break
        out = [] if closed else [pts[0]]
        n = len(pts) if closed else len(pts) - 1
        for i in range(n):
            (ax, ay), (bx, by) = pts[i], pts[(i + 1) % len(pts)]
            out.append((0.75 * ax + 0.25 * bx, 0.75 * ay + 0.25 * by))
            out.append((0.25 * ax + 0.75 * bx, 0.25 * ay + 0.75 * by))
        if not closed:
            out.append(pts[-1])
        pts = out
    return pts + [pts[0]] if closed and pts else pts


def smooth_polygons(geom: Any, *, radius_m: float = LAWN_SMOOTH_M, tol_m: float = LAWN_SMOOTH_TOL_M,
                    iters: int = LAWN_CHAIKIN_ITERS, min_area_m2: float = LAWN_MIN_AREA_M2,
                    min_hole_m2: float = LAWN_MIN_HOLE_M2) -> Any:
    """Raster polygons -> smooth ground patches: close notches, open spikes (round joins), Douglas-Peucker,
    Chaikin, drop slivers and small interior holes (patio pixels inside lawns)."""
    from shapely.geometry import MultiPolygon, Polygon

    if geom is None or geom.is_empty:
        return Polygon()
    g = geom.buffer(0)
    if radius_m > 0:
        g = g.buffer(radius_m, quad_segs=4).buffer(-radius_m, quad_segs=4)  # close
        g = g.buffer(-radius_m, quad_segs=4).buffer(radius_m, quad_segs=4)  # open
    g = g.simplify(tol_m, preserve_topology=True).buffer(0)
    import shapely

    def _smooth_ring(ring: Any) -> list[tuple[float, float]]:
        # densify first so Chaikin only rounds a corner by ~1/4 of a 1 m segment (straight lot/lawn edges and
        # their corners keep their shape; only the stair-steps melt)
        return chaikin(list(shapely.segmentize(ring, CHAIKIN_SEGMENT_M).coords), iters)

    parts = []
    for p in (g.geoms if hasattr(g, "geoms") else [g]):
        if not isinstance(p, Polygon) or p.is_empty:
            continue
        holes = [_smooth_ring(h) for h in p.interiors if Polygon(h).area >= min_hole_m2]
        q = Polygon(_smooth_ring(p.exterior), [h for h in holes if len(h) >= 4]).simplify(0.03, preserve_topology=True).buffer(0)
        for qq in (q.geoms if hasattr(q, "geoms") else [q]):
            if isinstance(qq, Polygon) and qq.area >= min_area_m2:
                parts.append(qq)
    return MultiPolygon(parts).buffer(0) if parts else Polygon()


def land_cover_ground(lc_path: Path, origin_lat: float, origin_lon: float, *, downsample: int = DOWNSAMPLE,
                      planted_nu: Any = None) -> dict[str, Any]:
    """Grass / soil / impervious polygons (local nu metres) + class fractions from a cached crop.

    `planted_nu`: residential yard lots (local nu); canopy there resolves to yard floor, not paving."""
    import rasterio

    with rasterio.open(lc_path) as ds:
        raw = ds.read(1)
        tr, crs = ds.transform, ds.crs
    lc = mode_downsample(raw, downsample)
    from affine import Affine

    tr_ds = tr @ Affine.scale(downsample, downsample)
    aff = _pixel_to_nu_affine(tr_ds, crs, origin_lat, origin_lon, lc.shape)
    cell_m = math.hypot(aff[0], aff[2])
    planted = _rasterize_nu(planted_nu, aff, lc.shape) if planted_nu is not None else None
    lc_pre = lc
    lc = resolve_canopy(lc, planted=planted, paved_reach=max(1, int(round(YARD_PAVED_OVERHANG_M / max(cell_m, 1e-6)))))
    grass = _polygonize(lc == GRASS, aff)
    soil = _polygonize(lc == SOIL, aff)
    imperv = _polygonize(lc == IMPERVIOUS, aff)
    building = _clean(_polygonize(lc == BUILDING, aff), close_m=0.3, min_area_m2=8.0, simplify_m=LAWN_SIMPLIFY_M)
    lawn = smooth_polygons(grass.union(soil))
    soil = smooth_polygons(soil, radius_m=0.4, tol_m=0.4, min_area_m2=4.0, min_hole_m2=4.0)
    valid = raw > 0
    frac = {name: round(float(((raw == c) & valid).sum()) / max(1, int(valid.sum())), 4)
            for name, c in (("canopy", CANOPY), ("grass", GRASS), ("soil", SOIL), ("water", WATER),
                            ("building", BUILDING), ("road", ROAD), ("impervious", IMPERVIOUS), ("rail", RAIL))}
    resolved = {name: round(float((lc == c).sum()) / lc.size, 4) for name, c in (("grass", GRASS), ("soil", SOIL), ("impervious", IMPERVIOUS))}
    yard_cover = None
    if planted is not None and planted.any():
        ym = planted & (lc_pre != BUILDING)
        n = max(1, int(ym.sum()))
        yard_cover = {"canopy_src": round(float(((lc_pre == CANOPY) & ym).sum()) / n, 4),
                      "grass": round(float((np.isin(lc, (GRASS, SOIL)) & ym).sum()) / n, 4),
                      "impervious": round(float((np.isin(lc, (IMPERVIOUS, ROAD)) & ym).sum()) / n, 4)}
    return {"yard_open_cover": yard_cover, "lawn": lawn, "soil": soil, "impervious": imperv, "building": building, "source_fractions": frac,
            "resolved_fractions": resolved, "cell_m": round(abs(aff[0]) + abs(aff[1]), 3)}


# --------------------------------------------------------------------------------------------------
# Tax lots: yard vs campus lawns, interior lot-line fences
# --------------------------------------------------------------------------------------------------

def load_pluto_classes(path: Path) -> dict[str, dict[str, Any]]:
    """BBL -> PLUTO row from a slot's `gis/pluto_lots.json` (either a list of rows or {"rows": [...]})."""
    import json

    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    rows = doc.get("rows") if isinstance(doc, dict) else doc
    out: dict[str, dict[str, Any]] = {}
    for r in rows or []:
        bbl = str((r or {}).get("bbl") or "").split(".")[0].strip()
        if bbl:
            out[bbl] = r
    return out


def lot_classes(lots: list[dict[str, Any]], buildings: list[dict[str, Any]], pluto_by_bbl: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Attach a building class to each lot ({'bbl', 'poly'}): PLUTO by BBL, else the largest building on it."""
    from shapely.geometry import Polygon

    pluto_by_bbl = pluto_by_bbl or {}
    bpolys = []
    for b in buildings:
        ring = b.get("ring") or []
        if len(ring) >= 3:
            p = Polygon(ring)
            bpolys.append((p if p.is_valid else p.buffer(0), str(b.get("bbl") or "").split(".")[0], str(b.get("bldgclass") or "")))
    out = []
    for lot in lots:
        bbl = str(lot.get("bbl") or "").split(".")[0]
        cls = str((pluto_by_bbl.get(bbl) or {}).get("bldgclass") or "")
        src = "pluto_bbl" if cls else ""
        if not cls:
            cands = [(bp.intersection(lot["poly"]).area, c) for bp, bb, c in bpolys if c and (bb == bbl or bp.intersects(lot["poly"]))]
            cands = [x for x in cands if x[0] > 1.0]
            cls = max(cands)[1] if cands else ""
            src = "largest_building" if cls else ""
        out.append({**lot, "bldgclass": cls, "class_source": src, "yard": bool(YARD_CLASS_RE.match(cls))})
    return out


def voronoi_lots(buildings: list[dict[str, Any]], land: Any, street_u: Any) -> list[dict[str, Any]]:
    """Fallback lots when the tax-lot service is unavailable: Voronoi cells of building centroids,
    clipped to land and kept off the street (roadbeds + sidewalks)."""
    from shapely.geometry import MultiPoint, Polygon
    from shapely.ops import voronoi_diagram

    pts, meta = [], []
    for b in buildings:
        ring = b.get("ring") or []
        if len(ring) >= 3:
            c = Polygon(ring).buffer(0).representative_point()
            pts.append(c)
            meta.append(b)
    if len(pts) < 2:
        return []
    cells = voronoi_diagram(MultiPoint(pts), envelope=land.envelope)
    block = land.difference(street_u).buffer(0) if street_u is not None and not street_u.is_empty else land
    out = []
    for cell in cells.geoms:
        idx = next((i for i, p in enumerate(pts) if cell.contains(p)), None)
        if idx is None:
            continue
        poly = cell.intersection(block).buffer(0)
        if not poly.is_empty and poly.area > 20.0:
            out.append({"bbl": str(meta[idx].get("bbl") or ""), "poly": poly, "source": "voronoi"})
    return out


def split_lawns(lawn: Any, lots: list[dict[str, Any]]) -> tuple[Any, Any]:
    """(campus_lawn, yard_turf): lawn inside small residential lots is a private yard."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    if lawn is None or lawn.is_empty:
        return Polygon(), Polygon()
    yards = unary_union([lt["poly"] for lt in lots if lt.get("yard")]) if any(lt.get("yard") for lt in lots) else Polygon()
    if yards.is_empty:
        return lawn, Polygon()
    yard_turf = lawn.intersection(yards).buffer(0)
    return lawn.difference(yards).buffer(0), yard_turf


def _split_hairpins(ln: Any, max_turn_deg: float) -> list[Any]:
    """Split a polyline at vertices that turn sharper than `max_turn_deg` (acute Voronoi/lot-line spurs)."""
    from shapely.geometry import LineString

    cs = list(ln.coords)
    if len(cs) < 3:
        return [ln]
    out, cur = [], [cs[0]]
    for i in range(1, len(cs) - 1):
        cur.append(cs[i])
        (ax, ay), (bx, by), (cx, cy) = cs[i - 1], cs[i], cs[i + 1]
        h1, h2 = math.atan2(by - ay, bx - ax), math.atan2(cy - by, cx - bx)
        turn = abs((math.degrees(h2 - h1) + 180.0) % 360.0 - 180.0)
        if turn > max_turn_deg:
            out.append(LineString(cur))
            cur = [cs[i]]
    cur.append(cs[-1])
    out.append(LineString(cur))
    return [g for g in out if g.length > 0]


def lot_fence_runs(lots: list[dict[str, Any]], *, street_u: Any, buildings_u: Any, keep_out_u: Any = None,
                   lawn_u: Any = None, lawn_reach_m: float = FENCE_LAWN_REACH_M,
                   front_setback_m: float = FENCE_FRONT_SETBACK_M, min_run_m: float = FENCE_MIN_RUN_M,
                   max_turn_deg: float = FENCE_SPUR_MAX_TURN_DEG) -> list[list[list[float]]]:
    """Interior side/rear lot lines of residential yard lots as polylines (local nu). Shared lines are
    emitted once; street fronts, building walls and driveways/parking (`keep_out_u`) are excluded. With
    `lawn_u`, fences are kept only within `lawn_reach_m` of lawn (never across open paving), hairpin spurs
    are split off and pieces shorter than `min_run_m` dropped."""
    from shapely.geometry import LineString, MultiLineString
    from shapely.ops import linemerge, unary_union

    yard_lots = [lt["poly"] for lt in lots if lt.get("yard")]
    if not yard_lots:
        return []
    has_street = street_u is not None and not street_u.is_empty
    has_bldg = buildings_u is not None and not buildings_u.is_empty
    pieces = []
    for poly in yard_lots:
        edge = poly.boundary
        if has_street:
            # Front yards stay open: fences start at the building's street face (or the setback on vacant lots)
            front = front_setback_m
            if has_bldg:
                on_lot = buildings_u.intersection(poly)
                if not on_lot.is_empty and on_lot.area > 4.0:
                    front = max(front_setback_m, on_lot.distance(street_u) + 0.5)
            edge = edge.difference(street_u.buffer(front))
        pieces.append(edge)
    lines = unary_union(pieces)
    cut = [g for g in (buildings_u.buffer(FENCE_BUILDING_CLEAR_M) if has_bldg else None, keep_out_u)
           if g is not None and not g.is_empty]
    if cut and not lines.is_empty:
        lines = lines.difference(unary_union(cut))
    if lawn_u is not None and not lines.is_empty:
        lines = lines.intersection(lawn_u.buffer(lawn_reach_m)) if not lawn_u.is_empty else lines.intersection(lawn_u)
    if lines.is_empty:
        return []
    if isinstance(lines, (MultiLineString,)) or hasattr(lines, "geoms"):
        lines = linemerge([g for g in getattr(lines, "geoms", [lines]) if isinstance(g, LineString)])
    out = []
    for ln0 in getattr(lines, "geoms", [lines]):
        if not isinstance(ln0, LineString):
            continue
        for ln in _split_hairpins(ln0.simplify(0.15), max_turn_deg):
            if ln.length >= min_run_m:
                out.append([[round(x, 2), round(y, 2)] for x, y in ln.coords])
    out.sort(key=lambda r: (r[0][0], r[0][1]))
    return out


def fence_panel_placements(runs: list[list[list[float]]], *, socket: str = FENCE_SOCKET,
                           panel_m: float = FENCE_PANEL_M, yaw_offset_deg: float = 90.0,
                           pivot_at_start: bool = True,
                           source: str = "land_cover:lot_fence") -> list[dict[str, Any]]:
    """Native fence panels tiled along each run (panel local +X along the run, heading convention of
    `targets/fivem_gtav/compiler/prop_orientation.py`: heading_of(d) + yaw_offset). Vanilla chain-link
    panels pivot at one end, so `xy_nu` is the panel's START point (`pivot_at_start`); placing the pivot at
    the slot centre shifted every panel half a panel along its run (overshoot at one end, gap at the other)."""
    rows = []
    for ri, run in enumerate(runs):
        for si in range(len(run) - 1):
            (ax, ay), (bx, by) = run[si], run[si + 1]
            seg = math.hypot(bx - ax, by - ay)
            n = int(seg // panel_m) if seg >= panel_m else (1 if seg >= 0.6 * panel_m else 0)
            if n == 0:
                continue
            ux, uy = (bx - ax) / seg, (by - ay) / seg
            hdg = (math.degrees(math.atan2(-ux, uy)) + yaw_offset_deg) % 360.0
            start = 0.5 * (seg - n * panel_m)
            for k in range(n):
                d = start + (k + (0.0 if pivot_at_start else 0.5)) * panel_m
                rows.append({"socket": socket, "xy_nu": [round(ax + ux * d, 2), round(ay + uy * d, 2)],
                             "heading_deg": round(hdg, 1), "z_offset_m": 0.04,
                             "source": f"{source}:{ri}:{si}:{k}"})
    return rows


def rings_of(geom: Any, nd: int = 2) -> list[dict[str, Any]]:
    """Polygon/MultiPolygon -> [{'ext': [...], 'holes': [[...]]}] (same layout as layer0_partition_rings)."""
    from shapely.geometry import Polygon

    if geom is None or geom.is_empty:
        return []
    out = []
    for p in getattr(geom, "geoms", [geom]):
        if isinstance(p, Polygon) and not p.is_empty:
            out.append({"ext": [[round(x, nd), round(y, nd)] for x, y in p.exterior.coords],
                        "holes": [[[round(x, nd), round(y, nd)] for x, y in r.coords] for r in p.interiors]})
    return out
