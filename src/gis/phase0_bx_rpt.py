"""Phase 0 vertical slice for bx_rpt: AOI, public elevation / building / LION pulls, and the scene package that
the headless Blender script turns into terrain, infrastructure and a LoD2 clearance layer.

Frames
- real: EPSG:32618 (UTM 18N) metres; source data in EPSG:2263 (NY Long Island, US survey feet) is reprojected.
- layout: real + the zone's rigid 1:1 offset_m from world_layout_liberty.json (exact metres, 0 deg).
- mesh: layout - mesh_origin (a round point near the AOI centre) so Blender floats stay small; the origin is
  recorded and re-added for the .ymap placement.  Z is NAVD88 metres everywhere.

Everything large is cached under D:\\nyc-map-build\\cache\\phase0_bx_rpt and only the AOI is requested.
"""
from __future__ import annotations

import json
import math
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import numpy as np
import shapely
from shapely.geometry import LineString, MultiLineString, Point, Polygon, box, mapping, shape
from shapely.ops import transform as shp_transform, unary_union

ZONE_ID = "bx_rpt"
ATLAS = Path(r"D:\nyc-map-build\atlas")
LAYOUT_JSON = ATLAS / "world_layout_liberty.json"
ZONES_GEOJSON = ATLAS / "world_zones_real.geojson"
CACHE = Path(r"D:\nyc-map-build\cache\phase0_bx_rpt")
OUT = ATLAS / "phase0_bx_rpt"
REPO = Path(__file__).resolve().parents[2]
FOOTPRINTS = REPO / "refs" / "mlo_ground_truth" / "bx_rpt" / "buildings.geojson"  # NYC Building Footprints subset
DEM_2010 = Path(r"D:\nyc-map-build\raw_data\nyc\dem_1ft\DEM_LiDAR_1ft_2010_Improved_NYC_int.tif")
CITYGML_DIR = Path(r"D:\nyc-map-build\raw_data\nyc\building_3d\DA_WISE_GMLs")

DEM_2017_SERVICE = "https://elevation.its.ny.gov/arcgis/rest/services/NYC_TopoBathymetric_2017_1_meter/ImageServer"
LION_SERVICE = "https://services5.arcgis.com/GfwWNkhOj9bNBqoJ/arcgis/rest/services/LION/FeatureServer/0"

US_FT = 1200.0 / 3937.0      # US survey foot -> metre
BUFFER_M = 100.0
WEST_BUFFER_MAX_M = 150.0
GRID_M = 1.0                 # terrain sample spacing in the mesh frame
WATER_Z_M = 0.6              # NAVD88: below this, a DEM cell is river (bathymetry or water surface)
DECK_DEPTH_M = 1.4           # deck top to box-girder bottom (src/gis/phase0_profiles.DECK_DEPTH) for clearances
HWY_CLEARANCE_MIN_M = 4.5
RAIL_CLEARANCE_MIN_M = 5.5


# ---------------------------------------------------------------------------
# frames
# ---------------------------------------------------------------------------

def _tf(src: str, dst: str):
    from rasterio.warp import transform

    def f(x, y, z=None):
        xs, ys = transform(src, dst, np.atleast_1d(x).tolist(), np.atleast_1d(y).tolist())
        xs, ys = np.asarray(xs), np.asarray(ys)
        if np.ndim(x) == 0:
            return float(xs[0]), float(ys[0])
        return xs, ys
    return f


ll_to_utm = _tf("EPSG:4326", "EPSG:32618")
utm_to_ll = _tf("EPSG:32618", "EPSG:4326")
sp_to_utm = _tf("EPSG:2263", "EPSG:32618")
utm_to_sp = _tf("EPSG:32618", "EPSG:2263")


def load_zone() -> dict[str, Any]:
    zones = json.loads(ZONES_GEOJSON.read_text(encoding="utf-8"))
    feat = next(f for f in zones["features"] if f["properties"].get("id") == ZONE_ID)
    layout = json.loads(LAYOUT_JSON.read_text(encoding="utf-8"))
    z = next(z for z in layout["zones"] if z["id"] == ZONE_ID)
    if layout.get("real_crs") != "EPSG:32618":
        raise ValueError(f"unexpected real_crs {layout.get('real_crs')}")
    poly_ll = shape(feat["geometry"])
    poly_utm = shp_transform(lambda x, y, z=None: ll_to_utm(x, y), poly_ll)
    return {"poly_ll": poly_ll, "poly_utm": poly_utm, "offset_m": tuple(z["offset_m"]),
            "centroid_latlon": z.get("centroid_latlon"), "map_label": z.get("map_label")}


# ---------------------------------------------------------------------------
# HTTP (AOI requests only, cached)
# ---------------------------------------------------------------------------

def _get(url: str, dest: Path, *, retries: int = 4) -> Path:
    if dest.is_file() and dest.stat().st_size > 0:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    last = None
    for k in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "rome-atlas-phase0/1.0"})
            with urllib.request.urlopen(req, timeout=120) as r:
                data = r.read()
            if not data:
                raise IOError("empty response")
            if data[:1] == b"{" and b'"error"' in data[:200]:
                raise IOError(data[:300].decode("utf-8", "replace"))
            tmp = dest.with_suffix(dest.suffix + ".part")
            tmp.write_bytes(data)
            tmp.replace(dest)
            return dest
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2.0 * (k + 1))
    raise RuntimeError(f"download failed: {url[:160]} ({last})")


def fetch_dem_2017(bbox_utm, *, margin_ft: float = 60.0) -> tuple[Path, list[float]]:
    xs, ys = utm_to_sp(np.array([bbox_utm[0], bbox_utm[2], bbox_utm[0], bbox_utm[2]]),
                       np.array([bbox_utm[1], bbox_utm[1], bbox_utm[3], bbox_utm[3]]))
    x0, y0 = math.floor(xs.min() - margin_ft), math.floor(ys.min() - margin_ft)
    x1, y1 = math.ceil(xs.max() + margin_ft), math.ceil(ys.max() + margin_ft)
    w, h = int(x1 - x0), int(y1 - y0)
    q = {"bbox": f"{x0},{y0},{x1},{y1}", "bboxSR": 2263, "imageSR": 2263, "size": f"{w},{h}",
         "format": "tiff", "pixelType": "F32", "noData": -9999, "interpolation": "RSP_NearestNeighbor",
         "f": "image"}
    url = f"{DEM_2017_SERVICE}/exportImage?{urllib.parse.urlencode(q)}"
    dest = CACHE / f"dem2017_sp_{x0}_{y0}_{w}x{h}.tif"
    return _get(url, dest), [x0, y0, x1, y1]


def fetch_lion(bbox_utm) -> Path:
    lons, lats = utm_to_ll(np.array([bbox_utm[0], bbox_utm[2]]), np.array([bbox_utm[1], bbox_utm[3]]))
    env = f"{lons.min():.6f},{lats.min():.6f},{lons.max():.6f},{lats.max():.6f}"
    dest = CACHE / f"lion_aoi_{env.replace(',', '_')}.geojson"
    if dest.is_file():
        return dest
    feats, offset = [], 0
    while True:
        q = {"where": "1=1", "geometry": env, "geometryType": "esriGeometryEnvelope", "inSR": 4326,
             "spatialRel": "esriSpatialRelIntersects", "outFields": "*", "outSR": 4326, "f": "geojson",
             "resultOffset": offset, "resultRecordCount": 2000}
        part = CACHE / f"_lion_part_{offset}.geojson"
        _get(f"{LION_SERVICE}/query?{urllib.parse.urlencode(q)}", part)
        d = json.loads(part.read_text(encoding="utf-8"))
        part.unlink()
        feats.extend(d.get("features", []))
        if not d.get("exceededTransferLimit") and len(d.get("features", [])) < 2000:
            break
        offset += 2000
    dest.write_text(json.dumps({"type": "FeatureCollection", "source": "NYC DCP LION (AOI subset)",
                                "endpoint": LION_SERVICE, "envelope_4326": env, "features": feats}), encoding="utf-8")
    return dest


# ---------------------------------------------------------------------------
# AOI
# ---------------------------------------------------------------------------

def _raster_on_grid(src_path: Path, xs: np.ndarray, ys: np.ndarray, *, scale: float = 1.0, nodata=None) -> np.ndarray:
    """Bilinear-sample a State Plane raster at UTM grid points (xs, ys 2-D arrays)."""
    import rasterio

    with rasterio.open(src_path) as ds:
        sx, sy = utm_to_sp(xs.ravel(), ys.ravel())
        inv = ~ds.transform
        col, row = inv * (sx, sy)
        col = np.asarray(col) - 0.5
        row = np.asarray(row) - 0.5
        c0, r0 = np.floor(col).astype(int), np.floor(row).astype(int)
        cmin, rmin = max(int(c0.min()) - 1, 0), max(int(r0.min()) - 1, 0)
        cmax, rmax = min(int(c0.max()) + 3, ds.width), min(int(r0.max()) + 3, ds.height)
        win = rasterio.windows.Window(cmin, rmin, cmax - cmin, rmax - rmin)
        a = ds.read(1, window=win).astype(np.float64)
        nd = ds.nodata if nodata is None else nodata
        if nd is not None:
            a[a == nd] = np.nan
        a[a < -1000] = np.nan
    cc, rr = col - cmin, row - rmin
    c0, r0 = np.clip(np.floor(cc).astype(int), 0, a.shape[1] - 2), np.clip(np.floor(rr).astype(int), 0, a.shape[0] - 2)
    fc, fr = np.clip(cc - c0, 0, 1), np.clip(rr - r0, 0, 1)
    v = (a[r0, c0] * (1 - fc) * (1 - fr) + a[r0, c0 + 1] * fc * (1 - fr)
         + a[r0 + 1, c0] * (1 - fc) * fr + a[r0 + 1, c0 + 1] * fc * fr)
    return (v * scale).reshape(xs.shape)


def build_aoi(log=print) -> dict[str, Any]:
    zone = load_zone()
    poly = zone["poly_utm"]
    b = poly.buffer(BUFFER_M, join_style=2).bounds
    # probe the river: does +100 m on the west reach water (topobathy Z < WATER_Z_M)?
    probe = [b[0] - (WEST_BUFFER_MAX_M - BUFFER_M), b[1], b[2], b[3]]
    dem_path, sp_bbox = fetch_dem_2017(probe)
    west_m = BUFFER_M
    ys = np.arange(b[1], b[3], 2.0)
    for extra in np.arange(0.0, WEST_BUFFER_MAX_M - BUFFER_M + 0.1, 5.0):
        x = b[0] - extra
        col = _raster_on_grid(dem_path, np.full((len(ys), 1), x), ys[:, None])
        if np.nanmin(col) < WATER_Z_M:
            west_m = BUFFER_M + float(extra)
            break
    else:
        west_m = WEST_BUFFER_MAX_M
    bbox = [b[0] - (west_m - BUFFER_M), b[1], b[2], b[3]]
    reached = bool(np.nanmin(_raster_on_grid(dem_path, np.full((len(ys), 1), bbox[0] + 1.0), ys[:, None])) < WATER_Z_M)
    ox, oy = zone["offset_m"]
    cx, cy = (bbox[0] + bbox[2]) / 2 + ox, (bbox[1] + bbox[3]) / 2 + oy
    origin = [round(cx), round(cy), 0.0]  # mesh origin in the layout frame
    log(f"  AOI utm bbox {[round(v, 1) for v in bbox]} ({bbox[2] - bbox[0]:.0f} x {bbox[3] - bbox[1]:.0f} m), "
        f"west buffer {west_m:.0f} m, river reached {reached}")
    return {"zone": zone, "bbox_utm": bbox, "west_buffer_m": west_m, "river_reached_at_west_edge": reached,
            "dem2017": dem_path, "dem2017_sp_bbox": sp_bbox, "mesh_origin_layout": origin}


def utm_to_mesh(aoi, x, y):
    ox, oy = aoi["zone"]["offset_m"]
    o = aoi["mesh_origin_layout"]
    return np.asarray(x) + ox - o[0], np.asarray(y) + oy - o[1]


# ---------------------------------------------------------------------------
# terrain
# ---------------------------------------------------------------------------

def terrain_grid(aoi, log=print) -> dict[str, Any]:
    b = aoi["bbox_utm"]
    xs = np.arange(math.floor(b[0]), math.ceil(b[2]) + GRID_M, GRID_M)
    ys = np.arange(math.floor(b[1]), math.ceil(b[3]) + GRID_M, GRID_M)
    X, Y = np.meshgrid(xs, ys)
    z17 = _raster_on_grid(aoi["dem2017"], X, Y)               # service publishes metres (verified below)
    z10 = _raster_on_grid(DEM_2010, X, Y, scale=US_FT, nodata=0) if DEM_2010.is_file() else None
    units = verify_units(z17, z10)
    z = z17.copy()
    if np.isnan(z).any() and z10 is not None:
        z[np.isnan(z)] = z10[np.isnan(z)]
    z[np.isnan(z)] = np.nanmin(z)
    log(f"  terrain {X.shape[1]} x {X.shape[0]} @ {GRID_M} m, Z {np.nanmin(z):.2f}..{np.nanmax(z):.2f} m NAVD88; units {units}")
    return {"xs": xs, "ys": ys, "z": z, "z2010": z10, "units": units}


def verify_units(z17: np.ndarray, z10: np.ndarray | None) -> dict[str, Any]:
    """Prove the vertical unit empirically: river cells must sit near 0 m and the 2017 / 2010 surfaces must agree
    within a few decimetres on land once the 2010 integer feet are converted."""
    land = z17 > 2.0
    out: dict[str, Any] = {
        "dem2017_vertical_units": "metres NAVD88 (service publishes metres although its horizontal CRS is EPSG:2263 ft)",
        "dem2010_vertical_units": "integer US survey feet, converted * 1200/3937",
        "z2017_range_m": [round(float(np.nanmin(z17)), 2), round(float(np.nanmax(z17)), 2)],
    }
    if z10 is not None:
        d = (z17 - z10)[land & np.isfinite(z10)]
        out["land_median_diff_2017_minus_2010_m"] = round(float(np.nanmedian(d)), 3)
        out["land_p90_abs_diff_m"] = round(float(np.nanpercentile(np.abs(d), 90)), 3)
        # a feet/metres mix-up would show as a ~3.28x ratio on high ground
        hi = land & (z17 > 15.0) & np.isfinite(z10)
        out["high_ground_ratio_2017_over_2010"] = round(float(np.nanmedian(z17[hi] / np.maximum(z10[hi], 0.1))), 3)
        out["ft_m_bug"] = not (0.9 < out["high_ground_ratio_2017_over_2010"] < 1.1)
    return out


# ---------------------------------------------------------------------------
# vectors
# ---------------------------------------------------------------------------

def _lines(g):
    if g is None or g.is_empty:
        return []
    if isinstance(g, LineString):
        return [g]
    if isinstance(g, MultiLineString):
        return list(g.geoms)
    return [x for p in getattr(g, "geoms", []) for x in _lines(p)]


def load_lion(aoi) -> list[dict[str, Any]]:
    path = fetch_lion(aoi["bbox_utm"])
    d = json.loads(path.read_text(encoding="utf-8"))
    clip = box(*aoi["bbox_utm"])
    out, seen = [], set()
    for f in d["features"]:
        if not f.get("geometry"):
            continue
        p = f["properties"]
        key = (str(p.get("SegmentID")), str(p.get("FeatureTyp")))  # LION repeats a segment per street alias
        if key in seen:
            continue
        seen.add(key)
        g = shp_transform(lambda x, y, z=None: ll_to_utm(x, y), shape(f["geometry"]))
        for ln in _lines(g.intersection(clip)):
            if ln.length < 1.0:
                continue
            out.append({"props": p, "geom": ln, "boro": int(p.get("LBoro") or p.get("RBoro") or 0)})
    return out


SPOT_SERVICE = "https://data.cityofnewyork.us/resource/9uxf-ng6q.geojson"
PLANIMETRIC_WALLS = Path(r"D:\nyc-map-build\raw_data\nyc\planimetric_v1\retaining_walls.jsonl")


def spot_elevations(aoi) -> list[tuple[float, float, float, str]]:
    """NYC Planimetric Database elevation points (photogrammetric spot heights, US ft NAVD88): (x, y, z_m, sub_code)."""
    b = aoi["bbox_utm"]
    lons, lats = utm_to_ll(np.array([b[0], b[2]]), np.array([b[1], b[3]]))
    q = {"$where": f"within_box(the_geom, {lats.max():.6f}, {lons.min():.6f}, {lats.min():.6f}, {lons.max():.6f})",
         "$limit": 50000}
    dest = CACHE / f"elev_points_{lons.min():.5f}_{lats.min():.5f}.geojson"
    _get(f"{SPOT_SERVICE}?{urllib.parse.urlencode(q)}", dest)
    out = []
    for f in json.loads(dest.read_text(encoding="utf-8"))["features"]:
        pr = f["properties"]
        try:
            zf = float(pr.get("elevation"))
        except (TypeError, ValueError):
            continue
        x, y = ll_to_utm(*f["geometry"]["coordinates"][:2])
        out.append((x, y, zf * US_FT, f"{pr.get('feat_code')}/{pr.get('sub_code')}"))
    return out


def planimetric_walls(aoi) -> list[LineString]:
    clip = box(*aoi["bbox_utm"])
    out = []
    if not PLANIMETRIC_WALLS.is_file():
        return out
    lon0, lat0 = utm_to_ll(aoi["bbox_utm"][0] - 50, aoi["bbox_utm"][1] - 50)
    lon1, lat1 = utm_to_ll(aoi["bbox_utm"][2] + 50, aoi["bbox_utm"][3] + 50)
    with PLANIMETRIC_WALLS.open(encoding="utf-8") as fh:
        for line in fh:
            d = json.loads(line)
            g = d.get("the_geom")
            if not g:
                continue
            cs = [c for part in (g["coordinates"] if g["type"] == "MultiLineString" else [g["coordinates"]]) for c in part]
            if not any(lon0 <= c[0] <= lon1 and lat0 <= c[1] <= lat1 for c in cs):
                continue
            gg = shp_transform(lambda x, y, z=None: ll_to_utm(x, y), shape(g))
            out.extend(ln for ln in _lines(gg.intersection(clip)) if ln.length >= 2.0)
    return out


def classify_lion(rec) -> str | None:
    """LION -> infra class. RW_TYPE: 1 street, 2 highway, 3 bridge, 4 tunnel, 6 path/trail, 7 step street, 9 ramp,
    13 footbridge (codes are space-padded strings); FeatureTyp 1 railroad, 8/9 non-street boundaries, 6/C/W paths."""
    p = rec["props"]
    ft = str(p.get("FeatureTyp") or "").strip()
    rw = str(p.get("RW_TYPE") or "").strip()
    st = str(p.get("Street") or "").upper()
    status = str(p.get("Status") or "2").strip()
    if status not in ("2", ""):
        return None
    if ft == "1":
        return "rail"
    if ft in ("2", "3", "5", "7", "8", "9", "F", "R", "S"):
        return None
    if rw in ("13", "14") or (rw == "3" and str(p.get("NonPed") or "").strip() == "" and "PEDESTRIAN" in st) or "FOOTBRIDGE" in st \
            or ("PEDESTRIAN" in st and "BRIDGE" in st) or ("OVERPASS" in st):
        return "footbridge"
    if "MAJOR DEEGAN" in st or "I-87" in st or rw == "2":
        return "highway_ramp" if rw == "9" else "highway"
    if rw == "9":
        return "ramp"
    if rw == "3":
        return "bridge"
    if rw in ("6", "7") or ft in ("6", "C", "W"):
        return "path"
    if rw in ("1", "5", "10", "12", ""):
        return "street"
    return "street"


def lion_width_m(rec) -> float:
    p = rec["props"]
    w = p.get("StreetWidth_Min") or p.get("StreetWidth_Max") or 0
    try:
        w = float(w) * US_FT
    except (TypeError, ValueError):
        w = 0.0
    cls = classify_lion(rec)
    default = {"highway": 11.0, "highway_ramp": 6.0, "ramp": 6.0, "street": 9.0, "bridge": 9.0, "path": 3.0,
               "footbridge": 3.5, "rail": 4.0}.get(cls, 6.0)
    if cls == "rail":
        return 4.0 * max(1, _rail_tracks(rec))
    return w if 2.0 <= w <= 60.0 else default


def _rail_tracks(rec) -> int:
    t = str(rec["props"].get("Number_Total_Lanes") or "").strip()
    return int(t) if t.isdigit() and 0 < int(t) < 8 else 2


def _level(p, k) -> str:
    v = str(p.get(k) or "").strip().upper()
    return v or "M"


def load_footprints(aoi) -> list[dict[str, Any]]:
    d = json.loads(FOOTPRINTS.read_text(encoding="utf-8"))
    clip = box(*aoi["bbox_utm"])
    out = []
    for f in d["features"]:
        g = shp_transform(lambda x, y, z=None: ll_to_utm(x, y), shape(f["geometry"]))
        if not g.intersects(clip):
            continue
        p = f["properties"]
        try:
            ge = float(p.get("ground_elevation") or "nan") * US_FT
            hr = float(p.get("height_roof") or "nan") * US_FT
        except ValueError:
            ge, hr = float("nan"), float("nan")
        out.append({"bin": str(p.get("bin")), "geom": g, "ground_elev_m": ge, "height_roof_m": hr,
                    "year": p.get("construction_year")})
    return out


# ---------------------------------------------------------------------------
# LoD2 (official CityGML, streamed)
# ---------------------------------------------------------------------------

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _gml_envelope(path: Path):
    head = path.open("rb").read(20000).decode("utf-8", "ignore")
    lo = re.search(r"<gml:lowerCorner>\s*([^<]+)", head)
    hi = re.search(r"<gml:upperCorner>\s*([^<]+)", head)
    if not lo or not hi:
        return None
    a = [float(v) for v in lo.group(1).split()]
    b = [float(v) for v in hi.group(1).split()]
    return min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])


def load_lod2(aoi, log=print) -> dict[str, Any]:
    """Every CityGML building whose geometry touches the AOI: surfaces (wall / roof / ground) in UTM metres."""
    b = aoi["bbox_utm"]
    sx, sy = utm_to_sp(np.array([b[0], b[2], b[0], b[2]]), np.array([b[1], b[1], b[3], b[3]]))
    sbox = (sx.min(), sy.min(), sx.max(), sy.max())
    cache = CACHE / f"lod2_{int(sbox[0])}_{int(sbox[1])}_{int(sbox[2])}_{int(sbox[3])}.json"
    if cache.is_file():
        return json.loads(cache.read_text(encoding="utf-8"))
    files = []
    for p in sorted(CITYGML_DIR.glob("*.gml")):
        e = _gml_envelope(p)
        if e and not (e[2] < sbox[0] or sbox[2] < e[0] or e[3] < sbox[1] or sbox[3] < e[1]):
            files.append(p)
    buildings = []
    scanned = 0
    for path in files:
        for _ev, el in ET.iterparse(path, events=("end",)):
            if _local(el.tag) != "Building":
                continue
            scanned += 1
            surfaces = []
            bin_ = None
            for node in el.iter():
                ln = _local(node.tag)
                if ln == "stringAttribute" and node.attrib.get("name") == "BIN":
                    for c in node.iter():
                        if _local(c.tag) == "value" and c.text:
                            bin_ = c.text.strip()
                elif ln in ("RoofSurface", "WallSurface", "GroundSurface"):
                    kind = ln.replace("Surface", "").lower()
                    for pl in node.iter():
                        if _local(pl.tag) == "posList" and pl.text:
                            v = [float(t) for t in pl.text.split()]
                            if len(v) >= 12 and len(v) % 3 == 0:
                                surfaces.append((kind, v))
            if surfaces:
                xs = [v[i] for _, v in surfaces for i in range(0, len(v), 3)]
                ys = [v[i] for _, v in surfaces for i in range(1, len(v), 3)]
                bb = (min(xs), min(ys), max(xs), max(ys))
                if not (bb[2] < sbox[0] or sbox[2] < bb[0] or bb[3] < sbox[1] or sbox[3] < bb[1]):
                    out_s = []
                    for kind, v in surfaces:
                        a = np.asarray(v).reshape(-1, 3)
                        ux, uy = sp_to_utm(a[:, 0], a[:, 1])
                        out_s.append([kind, np.round(np.c_[ux, uy, a[:, 2] * US_FT], 3).tolist()])
                    buildings.append({"bin": bin_, "surfaces": out_s})
            el.clear()
    res = {"source": "NYC DoITT 3D Building Model (CityGML LoD2), streamed AOI subset",
           "files": [p.name for p in files], "scanned": scanned, "buildings": buildings}
    cache.write_text(json.dumps(res), encoding="utf-8")
    log(f"  LoD2: {len(buildings)} buildings in AOI from {[p.name for p in files]} ({scanned} scanned)")
    return res


# ---------------------------------------------------------------------------
# audit
# ---------------------------------------------------------------------------

class Terrain:
    def __init__(self, t):
        self.xs, self.ys, self.z = t["xs"], t["ys"], t["z"]

    def at(self, x, y) -> np.ndarray:
        x, y = np.atleast_1d(x).astype(float), np.atleast_1d(y).astype(float)
        fx = (x - self.xs[0]) / (self.xs[1] - self.xs[0])
        fy = (y - self.ys[0]) / (self.ys[1] - self.ys[0])
        c0 = np.clip(np.floor(fx).astype(int), 0, len(self.xs) - 2)
        r0 = np.clip(np.floor(fy).astype(int), 0, len(self.ys) - 2)
        tx, ty = np.clip(fx - c0, 0, 1), np.clip(fy - r0, 0, 1)
        z = self.z
        return (z[r0, c0] * (1 - tx) * (1 - ty) + z[r0, c0 + 1] * tx * (1 - ty)
                + z[r0 + 1, c0] * (1 - tx) * ty + z[r0 + 1, c0 + 1] * tx * ty)


def _profile(line: LineString, terr: Terrain, step: float = 2.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = max(2, int(line.length / step) + 1)
    s = np.linspace(0, line.length, n)
    pts = shapely.line_interpolate_point(line, s)
    xy = shapely.get_coordinates(pts)
    return s, xy, terr.at(xy[:, 0], xy[:, 1])


def deck_profile(rec, terr: Terrain, step: float = 2.0):
    """Deck Z along a bridge chain (see bridge_chains); plain records fall back to bare earth."""
    if "zdeck" in rec:
        return rec["s"], rec["xy"], rec["zdeck"], rec["zground"]
    s, xy, zg = _profile(rec["geom"], terr, step)
    return s, xy, zg, zg


def bridge_chains(lion, terr: Terrain, spots, *, near_m: float = 3.5, step: float = 2.0) -> list[dict[str, Any]]:
    """Merge each named bridge's LION pieces into chains and give them a deck profile. Bare earth has no deck, so
    the deck is interpolated through the planimetric spot heights that sit on the chain (photogrammetric, so they
    are deck-top values) with the at-grade ends as anchors; samples that dip > 2.5 m below their neighbours are
    ground shots seen past the parapet and are dropped."""
    from shapely.ops import linemerge

    by_name: dict[str, list] = {}
    for r in lion:
        if r["cls"] in ("bridge", "footbridge"):
            by_name.setdefault(str(r["props"].get("Street") or "").strip(), []).append(r)
    sp = np.array([(x, y, z) for x, y, z, _c in spots]) if spots else np.zeros((0, 3))
    chains = []
    for name, recs in by_name.items():
        merged = linemerge(unary_union([r["geom"] for r in recs]))
        for line in _lines(merged):
            if line.length < 8.0:
                continue
            s, xy, zg = _profile(line, terr, step)
            smp = []
            ends_at_grade = []
            spot_s = []
            if len(sp):
                d = shapely.distance(shapely.points(sp[:, :2]), line)
                for (x, y, z), dd in zip(sp, d):
                    if dd <= near_m:
                        sd = line.project(Point(x, y))
                        if z >= float(terr.at(x, y)[0]) - 0.5:
                            spot_s.append((sd, float(z)))
            for sd, c in ((0.0, line.coords[0]), (float(line.length), line.coords[-1])):
                lvl = "M"
                for r in recs:
                    cs = r["geom"].coords
                    if math.dist(cs[0], c) < 0.5:
                        lvl = _level(r["props"], "NodeLevelF")
                    elif math.dist(cs[-1], c) < 0.5:
                        lvl = _level(r["props"], "NodeLevelT")
                at_grade = lvl in ("M", "*")
                zend = float(zg[0] if sd == 0.0 else zg[-1])
                near = [z for ss, z in spot_s if abs(ss - sd) <= 25.0]
                if at_grade and near and min(abs(z - zend) for z in near) > 3.0:
                    at_grade = False  # measured deck stays high: the structure runs past LION's grade node
                ends_at_grade.append(at_grade)
                if at_grade:  # LION: only a grade-level node is pinned to bare earth
                    smp.append((sd, float(zg[0] if sd == 0.0 else zg[-1])))
            n_spot = 0
            for sd, z in spot_s:
                if 2.0 < sd < line.length - 2.0:
                    smp.append((sd, z))
                    n_spot += 1
            if not smp:
                smp = [(0.0, float(zg[0])), (float(line.length), float(zg[-1]))]
            smp.sort()
            changed = True
            while changed and len(smp) > 2:
                changed = False
                for i in range(1, len(smp) - 1):
                    (s0, z0), (s1, z1), (s2, z2) = smp[i - 1], smp[i], smp[i + 1]
                    zi = z0 + (z2 - z0) * (s1 - s0) / max(s2 - s0, 1e-6)
                    if z1 < zi - 2.5:
                        smp.pop(i)
                        n_spot -= 1
                        changed = True
                        break
            zd = np.maximum(np.interp(s, [a for a, _ in smp], [b for _, b in smp]), zg)
            rep0 = recs[0]
            chains.append({"props": rep0["props"], "cls": rep0["cls"], "geom": line, "boro": rep0.get("boro", 0),
                           "name": name, "s": s, "xy": xy, "zdeck": zd, "zground": zg, "spot_samples": n_spot,
                           "ends_at_grade": ends_at_grade,
                           "max_deck_above_ground_m": round(float(np.max(zd - zg)), 2)})
    return chains


APPROACH_GRADE = 0.06        # a street leaving a deck end falls at most this steeply until it meets the ground
APPROACH_MIN_LIFT_M = 1.5    # deck ends closer than this to the ground need no approach


def approach_ramps(lion, chains, terr: Terrain, *, grade: float = APPROACH_GRADE, join_m: float = 3.0,
                   max_walk_m: float = 150.0) -> list[str]:
    """LION often marks only the span itself as a structure; the street pieces between a deck end and the top of
    the bluff are plain RW_TYPE 1 records, so draping them on bare earth drops them into the cut under the bridge
    (W Tremont Av: 8.7 m deck, 2.5 m draped road, 38 % grade). Walk the same-named street pieces out of each
    raised deck end to the landing, the first sample where the ground reaches deck - grade * distance, and run the
    road straight from the deck end to the landing. Sets rec["zover"] = (s, xy, z, zground) on the records it
    lifts; returns their SegmentIDs."""
    lifted: list[str] = []
    streets = [r for r in lion if r["cls"] in ("street", "ramp", "highway_ramp")]
    for c in chains:
        for end in (0, -1):
            exy, zd = c["xy"][end], float(c["zdeck"][end])
            if zd - float(c["zground"][end]) < APPROACH_MIN_LIFT_M:
                continue
            walk, front, seen = [], [(exy, 0.0)], set()
            while front:
                pxy, d0 = front.pop()
                for r in streets:
                    if id(r) in seen or str(r["props"].get("Street") or "").strip() != c["name"]:
                        continue
                    a, b = np.asarray(r["geom"].coords[0]), np.asarray(r["geom"].coords[-1])
                    rev = None
                    if np.hypot(*(a - pxy)) <= join_m:
                        rev = False
                    elif np.hypot(*(b - pxy)) <= join_m:
                        rev = True
                    if rev is None:
                        continue
                    seen.add(id(r))
                    s, xy, zg = _profile(r["geom"], terr)
                    dd = d0 + (s[-1] - s if rev else s)
                    walk.append((r, s, xy, zg, dd))
                    far = 0 if rev else -1
                    meets = np.any(zg >= zd - grade * dd)
                    if not meets and dd[far] < max_walk_m:
                        front.append((xy[far], float(dd[far])))
            if not walk:
                continue
            dd_all = np.concatenate([w[4] for w in walk])
            zg_all = np.concatenate([w[3] for w in walk])
            hit = zg_all >= zd - grade * dd_all
            if hit.any():
                k = int(np.argmin(np.where(hit, dd_all, np.inf)))
                d_land, z_land = float(dd_all[k]), float(zg_all[k])
            else:
                k = int(np.argmax(dd_all))
                d_land, z_land = float(dd_all[k]), zd - grade * float(dd_all[k])
            for r, s, xy, zg, dd in walk:
                if dd.min() >= d_land:
                    continue
                zl = zd + (z_land - zd) * np.clip(dd / max(d_land, 1e-6), 0, 1)
                z = np.where(dd < d_land, np.maximum(zl, zg), zg)
                r["zover"] = (s, xy, z, zg)
                lifted.append(str(r["props"].get("SegmentID")))
    return lifted


def rec_profile(rec, terr: Terrain):
    """(s, xy, z, zground) of a plain LION record, honouring an approach-ramp override."""
    if "zover" in rec:
        return rec["zover"]
    s, xy, zg = _profile(rec["geom"], terr)
    return s, xy, zg, zg


def max_grade(rec, terr: Terrain, *, deck: bool = False, base: float = 20.0) -> dict[str, float]:
    s, xy, z = (rec_profile(rec, terr)[:3] if not deck else deck_profile(rec, terr)[:3])
    if s[-1] < base:
        g = abs(z[-1] - z[0]) / max(s[-1], 1e-6)
    else:
        k = max(1, int(round(base / (s[1] - s[0]))))
        g = float(np.max(np.abs(z[k:] - z[:-k]) / (s[k:] - s[:-k])))
    return {"grade_pct": round(100 * g, 2), "grade_deg": round(math.degrees(math.atan(g)), 2)}


def scene_package(log=print) -> dict[str, Any]:
    """Everything the Blender script needs, plus the audit; writes JSON + NPZ into OUT."""
    OUT.mkdir(parents=True, exist_ok=True)
    CACHE.mkdir(parents=True, exist_ok=True)
    aoi = build_aoi(log)
    t = terrain_grid(aoi, log)
    terr = Terrain(t)
    lion = load_lion(aoi)
    for r in lion:
        r["cls"] = classify_lion(r)
    lion = [r for r in lion if r["cls"]]
    spots = spot_elevations(aoi)
    chains = bridge_chains(lion, terr, spots)
    lifted = approach_ramps(lion, chains, terr)
    log(f"  approach ramps: lifted {len(lifted)} street pieces off the ground at raised deck ends")
    fps = load_footprints(aoi)
    lod2 = load_lod2(aoi, log)
    audit = elevation_audit(aoi, t, terr, lion, chains, spots, fps, lod2, log)

    # mesh-frame exports
    mx, my = utm_to_mesh(aoi, t["xs"], t["ys"])
    np.savez_compressed(OUT / "bx_rpt_terrain_grid.npz", x=mx.astype(np.float32), y=my.astype(np.float32),
                        z=t["z"].astype(np.float32))
    infra = []
    for r in lion:
        if r["cls"] in ("highway", "highway_ramp", "ramp", "street", "rail", "path"):
            _s, xy, zd, zg = rec_profile(r, terr)
            ex, ey = utm_to_mesh(aoi, xy[:, 0], xy[:, 1])
            rec = {"cls": r["cls"], "name": str(r["props"].get("Street") or "").strip(),
                   "width_m": round(lion_width_m(r), 2), "elevated": False, "boro": r.get("boro", 0),
                   "pts": np.round(np.c_[ex, ey, zd], 3).tolist()}
            if "zover" in r:
                rec["approach"] = True
                rec["ground"] = np.round(zg, 3).tolist()
            infra.append(rec)
    for c in chains:
        ex, ey = utm_to_mesh(aoi, c["xy"][:, 0], c["xy"][:, 1])
        infra.append({"cls": c["cls"], "name": c["name"], "width_m": round(lion_width_m(c), 2), "elevated": True,
                      "boro": c.get("boro", 0), "pts": np.round(np.c_[ex, ey, c["zdeck"]], 3).tolist(),
                      "ground": np.round(c["zground"], 3).tolist()})
    zone_mesh = [list(map(float, utm_to_mesh(aoi, x, y))) for x, y in aoi["zone"]["poly_utm"].exterior.coords]
    lod2_mesh = []
    for bld in lod2["buildings"]:
        surfs = []
        for kind, pts in bld["surfaces"]:
            a = np.asarray(pts)
            ex, ey = utm_to_mesh(aoi, a[:, 0], a[:, 1])
            surfs.append([kind, np.round(np.c_[ex, ey, a[:, 2]], 3).tolist()])
        lod2_mesh.append({"bin": bld["bin"], "surfaces": surfs})
    walls = [{"pts": w["pts_mesh"], "height_m": w["height_m"]} for w in audit["retaining_walls"]["walls_geom"]]
    for w in audit["retaining_walls"]["walls_geom"]:
        w.pop("pts_mesh", None)
    audit["retaining_walls"].pop("walls_geom")
    ox, oy = aoi["zone"]["offset_m"]
    pkg = {
        "zone_id": ZONE_ID,
        "frames": {"real_crs": "EPSG:32618", "offset_m": [ox, oy], "mesh_origin_layout_m": aoi["mesh_origin_layout"],
                   "mesh = layout - mesh_origin; layout = utm + offset_m": True, "z": "NAVD88 metres"},
        "aoi_bbox_utm": [round(v, 2) for v in aoi["bbox_utm"]],
        "aoi_bbox_mesh": [round(float(v), 2) for v in (*utm_to_mesh(aoi, aoi["bbox_utm"][0], aoi["bbox_utm"][1]),
                                                       *utm_to_mesh(aoi, aoi["bbox_utm"][2], aoi["bbox_utm"][3]))],
        "zone_outline_mesh": zone_mesh,
        "infra": infra,
        "retaining_walls": walls,
        "lod2": lod2_mesh,
        "section": audit.pop("_section_mesh"),
        "cameras": audit.pop("_cameras"),
    }
    (OUT / "bx_rpt_scene_package.json").write_text(json.dumps(pkg), encoding="utf-8")
    (OUT / "bx_rpt_elevation_audit.json").write_text(json.dumps(audit, indent=1), encoding="utf-8")
    log(f"  wrote scene package ({len(infra)} infra lines, {len(lod2_mesh)} LoD2 buildings) and elevation audit")
    return {"aoi": aoi, "audit": audit, "package": pkg}


def _named(lion, *keys, cls=None):
    out = []
    for r in lion:
        st = str(r["props"].get("Street") or "").upper()
        if any(k in st for k in keys) and (cls is None or r["cls"] in cls):
            out.append(r)
    return out


def _zstats(vals) -> dict[str, float] | None:
    v = np.asarray([x for x in vals if np.isfinite(x)])
    if not len(v):
        return None
    return {"min_m": round(float(v.min()), 2), "max_m": round(float(v.max()), 2), "median_m": round(float(np.median(v)), 2)}


def elevation_audit(aoi, t, terr: Terrain, lion, chains, spots, fps, lod2, log=print) -> dict[str, Any]:
    zone_poly = aoi["zone"]["poly_utm"]
    feats: dict[str, Any] = {}

    def line_z(recs, deck=False):
        zs = []
        for r in recs:
            zs.extend((deck_profile(r, terr)[2] if deck else rec_profile(r, terr)[2]).tolist())
        return _zstats(zs)

    cedar = _named(lion, "CEDAR AV", cls=("street", "ramp"))
    sedg = _named(lion, "SEDGWICK AV", cls=("street", "ramp"))
    tremont = _named(lion, "TREMONT AV", cls=("street", "ramp"))
    hwy = _named(lion, "MAJOR DEEGAN", cls=("highway",))
    ramps = [r for r in lion if r["cls"] in ("highway_ramp", "ramp") and r.get("boro") == 2]
    rail = [r for r in lion if r["cls"] == "rail"]
    bridges = [c for c in chains if c.get("boro") in (2, 0)]
    feats["upper_bluff_street_cedar_ave"] = line_z(cedar)
    feats["upper_bluff_street_sedgwick_ave"] = line_z(sedg)
    feats["west_tremont_ave"] = line_z(tremont)
    feats["major_deegan_i87_roadway"] = line_z(hwy)
    feats["metro_north_hudson_line_track_bed"] = line_z(rail)
    feats["bridge_decks"] = [{"name": c["name"], "length_m": round(c["geom"].length, 1), "spot_samples": c["spot_samples"],
                              "deck_z": _zstats(c["zdeck"].tolist()),
                              "max_deck_above_bare_earth_m": c["max_deck_above_ground_m"]} for c in bridges]

    # Richman Plaza: the podium deck = the LoD2 roof of the low wide podium around the towers vs. bare earth below
    plaza = richman_plaza(lod2, fps, terr)
    feats["richman_plaza"] = plaza

    # park esplanade + river: the low land band on the east (Bronx) bank; the AOI's west edge is the Manhattan bank
    z = t["z"]
    water = z < WATER_Z_M
    dist_e = east_bank(t)
    esplanade = z[(dist_e < 60.0) & (z < 8.0)]
    feats["roberto_clemente_park_esplanade"] = _zstats(esplanade.tolist())
    river = z[water]
    feats["harlem_river_water_cells"] = {**(_zstats(river.tolist()) or {}), "cells": int(water.sum()),
                                         "note": "topobathy: river cells are bed/water-surface returns; the bulkhead "
                                                 "top is the esplanade edge"}
    bulk = bulkhead_edge(t, terr, dist_e)
    feats["harlem_river_bulkhead_top"] = bulk

    # grades
    grades = {}
    for name, recs, deck in (("cedar_ave", cedar, False), ("sedgwick_ave", sedg, False), ("w_tremont_ave", tremont, False),
                             ("major_deegan_i87", hwy, False), ("i87_ramps", ramps, False),
                             ("richman_plaza_access", _named(lion, "RICHMAN", "MATTHEWSON", cls=("street", "ramp")), False),
                             *((f"deck_{c['name'].lower().replace(' ', '_')}", [c], True) for c in bridges)):
        g = [max_grade(r, terr, deck=deck) for r in recs if r["geom"].length >= 15.0]
        best = max(g, key=lambda q: q["grade_pct"]) if g else None
        if best and name in grades and grades[name]:
            best = max(best, grades[name], key=lambda q: q["grade_pct"])
        if best and best["grade_pct"] > 15.0:
            best = {**best, "suspect": "over 15 %: bare earth under a structure or a stair/ramp, check the render"}
        grades[name] = best
    # clearances: each elevated deck over highway / rail
    clearances = []
    seen_x = set()
    for br in bridges:
        s, xy, zd, zg = deck_profile(br, terr)
        dline = br["geom"]
        for under_name, under, need in (("major_deegan_i87", hwy + ramps, HWY_CLEARANCE_MIN_M),
                                        ("metro_north", rail, RAIL_CLEARANCE_MIN_M)):
            for u in under:
                x = dline.intersection(u["geom"])
                if x.is_empty:
                    continue
                for p in getattr(x, "geoms", [x]):
                    if p.geom_type != "Point":
                        continue
                    sd = dline.project(p)
                    key = (br["name"], under_name, round(p.x / 6.0), round(p.y / 6.0))
                    if sd < 3.0 or sd > dline.length - 3.0 or key in seen_x:
                        continue  # a road that merely touches the bridge end is not under it
                    seen_x.add(key)
                    zdeck = float(np.interp(sd, s, zd))
                    zunder = float(terr.at(p.x, p.y)[0])
                    clr = zdeck - DECK_DEPTH_M - zunder
                    clearances.append({"deck": br["name"], "deck_class": br["cls"], "deck_spot_samples": br["spot_samples"],
                                       "over": under_name, "deck_z_m": round(zdeck, 2), "under_z_m": round(zunder, 2),
                                       "clearance_m": round(clr, 2), "min_required_m": need, "flag": clr < need,
                                       "at_utm": [round(p.x, 1), round(p.y, 1)]})
    # retaining walls: >= 2.5 m drop within 2 m horizontal, chained into wall lines
    walls = retaining_walls(t, aoi)
    pw = planimetric_wall_heights(planimetric_walls(aoi), terr, aoi)
    if pw["count"]:
        walls = {**pw, "dem_detected_steps": {k: v for k, v in walls.items() if k != "walls_geom"},
                 "walls_geom": pw["walls_geom"]}
    # LoD2 metrics
    lod_inside, slopes = 0, []
    cut = 0
    for f in fps:
        g = f["geom"]
        if not g.intersects(zone_poly):
            continue
        if zone_poly.contains(g):
            lod_inside += 1
        elif g.intersection(zone_poly).area > 1.0:
            cut += 1
        cs = shapely.get_coordinates(g.boundary)
        zz = terr.at(cs[:, 0], cs[:, 1])
        slopes.append({"bin": f["bin"], "bare_earth_delta_m": round(float(np.nanmax(zz) - np.nanmin(zz)), 2),
                       "height_roof_m": round(f["height_roof_m"], 1) if np.isfinite(f["height_roof_m"]) else None})
    lod2_bins = {b["bin"] for b in lod2["buildings"]}
    section = east_west_section(aoi, t, terr, lion, lod2, plaza)
    cams = cameras(aoi, t, terr, plaza)
    audit = {
        "zone": ZONE_ID,
        "aoi": {"bbox_utm": [round(v, 2) for v in aoi["bbox_utm"]], "buffer_m": BUFFER_M,
                "west_buffer_m": aoi["west_buffer_m"], "river_reached_at_west_edge": aoi["river_reached_at_west_edge"],
                "size_m": [round(aoi["bbox_utm"][2] - aoi["bbox_utm"][0], 1), round(aoi["bbox_utm"][3] - aoi["bbox_utm"][1], 1)]},
        "sources": {
            "dem": "NYS ITS NYC_TopoBathymetric_2017 (ImageServer, EPSG:2263 1 ft cells, F32) AOI export",
            "dem_crosscheck": "NYC DoITT 1 ft LiDAR DEM 2010 (integer ft) local cache",
            "dsm": "not used: no AOI-subsettable 2017 DSM service. Bridge deck Z = NYC Planimetric elevation points "
                   "(9uxf-ng6q) on each LION bridge chain + at-grade ends; podium deck from LoD2 roofs",
            "spot_elevations": f"NYC Planimetric Database: Elevation Points 9uxf-ng6q, {len(spots)} in AOI",
            "retaining_walls": "NYC Planimetric retaining-wall lines (local cache), heights measured on the DEM",
            "lod2": lod2["files"], "footprints": "NYC Building Footprints (bin, ground_elevation, height_roof) local AOI cache",
            "lion": LION_SERVICE,
        },
        "units_check": {**t["units"], **spot_units(spots, terr)},
        "elevations_navd88_m": feats,
        "max_grades": grades,
        "clearances": clearances,
        "clearance_flags": [c for c in clearances if c["flag"]],
        "retaining_walls": walls,
        "lod2_clearance": {
            "footprints_touching_zone": sum(1 for f in fps if f["geom"].intersects(zone_poly)),
            "buildings_inside_zone": lod_inside,
            "buildings_cut_by_boundary": cut,
            "lod2_buildings_in_aoi": len(lod2["buildings"]),
            "lod2_bins_matching_footprints": len(lod2_bins & {f["bin"] for f in fps}),
            "per_building_bare_earth_delta": sorted(slopes, key=lambda q: -q["bare_earth_delta_m"]),
        },
        "_section_mesh": section,
        "_cameras": cams,
    }
    audit["sanity"] = {
        "metres_scale_ok": not t["units"].get("ft_m_bug", False),
        "river_near_zero": bool(feats["harlem_river_water_cells"].get("max_m", 99) < 1.0),
        "clearances_positive": all(c["clearance_m"] > 0 for c in clearances),
        "bluff_relief_m": round(float(np.nanpercentile(z, 99) - np.nanpercentile(z[~water], 1)), 2),
    }
    log(f"  audit: {len(clearances)} clearances ({len(audit['clearance_flags'])} flagged), "
        f"{walls['count']} retaining walls (max {walls['max_height_m']} m), sanity {audit['sanity']}")
    return audit


def spot_units(spots, terr: Terrain) -> dict[str, Any]:
    """Planimetric spot heights (ft) vs the DEM (m) on open ground: proves both vertical conversions agree."""
    d = [z - float(terr.at(x, y)[0]) for x, y, z, c in spots if c.endswith("/300000")]
    if not d:
        return {}
    return {"spot_elev_ground_median_minus_dem_m": round(float(np.median(d)), 3),
            "spot_elev_ground_p90_abs_m": round(float(np.percentile(np.abs(d), 90)), 3), "spot_elev_n": len(d)}


def planimetric_wall_heights(lines, terr: Terrain, aoi, *, side_m: float = 3.0) -> dict[str, Any]:
    walls = []
    for ln in lines:
        n = max(2, int(ln.length / 2.0) + 1)
        hs = []
        for t_ in np.linspace(0, ln.length, n):
            a = ln.interpolate(max(0.0, t_ - 0.5))
            b = ln.interpolate(min(ln.length, t_ + 0.5))
            dx, dy = b.x - a.x, b.y - a.y
            L = math.hypot(dx, dy) or 1.0
            nx, ny = -dy / L, dx / L
            p = ln.interpolate(t_)
            z1 = float(terr.at(p.x + nx * side_m, p.y + ny * side_m)[0])
            z2 = float(terr.at(p.x - nx * side_m, p.y - ny * side_m)[0])
            hs.append(abs(z1 - z2))
        h = float(np.percentile(hs, 90))
        c = ln.centroid
        ex, ey = utm_to_mesh(aoi, *np.asarray(ln.coords).T)
        walls.append({"length_m": round(ln.length, 1), "height_m": round(h, 2), "center_utm": [round(c.x, 1), round(c.y, 1)],
                      "pts_mesh": [[float(x), float(y)] for x, y in zip(ex, ey)]})
    walls.sort(key=lambda w: -w["height_m"])
    tall = [w for w in walls if w["height_m"] >= 1.0]
    return {"method": "NYC planimetric retaining-wall lines; height = p90 of the DEM drop across the wall (+-3 m)",
            "count": len(walls), "count_over_1m": len(tall), "max_height_m": walls[0]["height_m"] if walls else 0.0,
            "total_length_m": round(sum(w["length_m"] for w in walls), 1),
            "walls": [{k: v for k, v in w.items() if k != "pts_mesh"} for w in walls[:25]], "walls_geom": walls}


def richman_plaza(lod2, fps, terr: Terrain) -> dict[str, Any]:
    """Podium = the largest low (< 20 m above its ground) footprint near the towers; deck = its roof (LoD2 roof Z
    when present, else footprint height); base = bare earth along its lowest edge."""
    towers = sorted([f for f in fps if np.isfinite(f["height_roof_m"])], key=lambda f: -f["height_roof_m"])[:4]
    if not towers:
        return {"found": False}
    tow_u = unary_union([f["geom"] for f in towers])
    cands = [f for f in fps if f["geom"].distance(tow_u) < 40.0 and np.isfinite(f["height_roof_m"])
             and f["height_roof_m"] < 20.0 and f["geom"].area > 1500.0]
    if not cands:
        return {"found": False, "towers": [f["bin"] for f in towers]}
    pod = max(cands, key=lambda f: f["geom"].area)
    roof = None
    for b in lod2["buildings"]:
        if b["bin"] == pod["bin"]:
            rz = [p[2] for k, pts in b["surfaces"] if k == "roof" for p in pts]
            if rz:
                roof = float(np.median(rz))
    cs = shapely.get_coordinates(pod["geom"].boundary)
    zz = terr.at(cs[:, 0], cs[:, 1])
    deck = roof if roof is not None else float(pod["ground_elev_m"] + pod["height_roof_m"])
    return {"found": True, "podium_bin": pod["bin"], "podium_area_m2": round(pod["geom"].area, 1),
            "deck_z_m": round(deck, 2), "deck_source": "lod2_roof" if roof is not None else "footprint_height",
            "base_z_min_m": round(float(np.nanmin(zz)), 2), "base_z_max_m": round(float(np.nanmax(zz)), 2),
            "deck_minus_dem_gap_max_m": round(float(deck - np.nanmin(zz)), 2),
            "tower_bins": [f["bin"] for f in towers],
            "tower_roof_m": [round(f["ground_elev_m"] + f["height_roof_m"], 1) for f in towers],
            "centroid_utm": [round(pod["geom"].centroid.x, 1), round(pod["geom"].centroid.y, 1)]}


def east_bank(t) -> np.ndarray:
    """Per land cell: metres east of the Harlem River's east bank in its grid row (inf for cells that are not east
    of the river: the Manhattan bank, rows the river does not cross). The river = the largest water component."""
    z = t["z"]
    X, _Y = np.meshgrid(t["xs"], t["ys"])
    water = z < WATER_Z_M
    lab, n = _label(water)
    if n == 0:
        return np.full(z.shape, np.inf)
    river = lab == int(np.argmax(np.bincount(lab.ravel())[1:]) + 1)
    bank = np.where(river, X, -np.inf).max(axis=1, keepdims=True)
    d = X - bank
    return np.where((d > 0) & ~water & np.isfinite(bank), d, np.inf)


def bulkhead_edge(t, terr, dist_east=None) -> dict[str, Any]:
    """Top of the east-bank bulkhead: the first land cells east of the river."""
    z = t["z"]
    water = z < WATER_Z_M
    edge = np.zeros_like(water)
    edge[:, :-1] |= water[:, :-1] != water[:, 1:]
    edge[:-1, :] |= water[:-1, :] != water[1:, :]
    land_edge = edge & ~water
    if dist_east is not None:
        # the first land cell is a mixed water/wall pixel: take the highest cell within 4 m of the bank per row
        near = dist_east <= 4.0
        rows = near.any(axis=1)
        if not rows.any():
            return {"found": False}
        v = np.where(near, z, -np.inf).max(axis=1)[rows]
        return {"found": True, "top_z_median_m": round(float(np.median(v)), 2),
                "top_z_p90_m": round(float(np.percentile(v, 90)), 2), "rows": int(rows.sum()),
                "method": "east bank, max DEM within 4 m of the water per 1 m row"}
    if not land_edge.any():
        return {"found": False}
    v = z[land_edge]
    return {"found": True, "top_z_median_m": round(float(np.median(v)), 2), "top_z_p90_m": round(float(np.percentile(v, 90)), 2),
            "edge_cells": int(land_edge.sum())}


def retaining_walls(t, aoi, *, drop_m: float = 2.5, run_m: float = 2.0, min_len_m: float = 8.0) -> dict[str, Any]:
    z = t["z"]
    g = GRID_M
    k = max(1, int(round(run_m / g)))
    water = z < WATER_Z_M
    dzx = np.zeros_like(z)
    dzy = np.zeros_like(z)
    dzx[:, :-k] = z[:, k:] - z[:, :-k]
    dzy[:-k, :] = z[k:, :] - z[:-k, :]
    mag = np.maximum(np.abs(dzx), np.abs(dzy))
    steep = (mag >= drop_m) & ~water
    return _walls_from_mask(steep, mag, t, aoi, min_len_m)


def _walls_from_mask(steep, mag, t, aoi, min_len_m) -> dict[str, Any]:
    lab, n = _label(steep)
    xs, ys = t["xs"], t["ys"]
    walls = []
    for i in range(1, n + 1):
        rr, cc = np.nonzero(lab == i)
        if len(rr) < 3:
            continue
        px, py = xs[cc], ys[rr]
        # wall line = principal axis of the cell cluster
        P = np.c_[px, py]
        c = P.mean(0)
        u, s, vt = np.linalg.svd(P - c, full_matrices=False)
        d = vt[0]
        proj = (P - c) @ d
        length = float(proj.max() - proj.min())
        if length < min_len_m:
            continue
        # height: max Z range across the wall within 4 m either side
        h = float(np.percentile(mag[rr, cc], 90))
        span = _wall_height(t, c, d, proj)
        a, b = c + d * proj.min(), c + d * proj.max()
        ax, ay = utm_to_mesh(aoi, np.array([a[0], b[0]]), np.array([a[1], b[1]]))
        walls.append({"length_m": round(length, 1), "height_m": round(max(h, span), 2),
                      "center_utm": [round(c[0], 1), round(c[1], 1)],
                      "pts_mesh": [[float(ax[0]), float(ay[0])], [float(ax[1]), float(ay[1])]]})
    walls.sort(key=lambda w: -w["height_m"])
    return {"method": ">= 2.5 m bare-earth drop within 2 m horizontal, cells chained, >= 8 m long",
            "count": len(walls), "max_height_m": walls[0]["height_m"] if walls else 0.0,
            "walls": [{k: v for k, v in w.items() if k != "pts_mesh"} for w in walls[:25]],
            "walls_geom": walls}


def _wall_height(t, c, d, proj) -> float:
    terr = Terrain(t)
    nrm = np.array([-d[1], d[0]])
    hs = []
    for s in np.linspace(proj.min(), proj.max(), 6):
        p = c + d * s
        a = terr.at(p[0] + nrm[0] * 4, p[1] + nrm[1] * 4)[0]
        b = terr.at(p[0] - nrm[0] * 4, p[1] - nrm[1] * 4)[0]
        hs.append(abs(a - b))
    return float(np.median(hs))


def _label(mask):
    """4-connected component labelling without scipy."""
    lab = np.zeros(mask.shape, dtype=np.int32)
    n = 0
    H, W = mask.shape
    for r0 in range(H):
        for c0 in np.nonzero(mask[r0] & (lab[r0] == 0))[0]:
            if lab[r0, c0]:
                continue
            n += 1
            stack = [(r0, c0)]
            lab[r0, c0] = n
            while stack:
                r, c = stack.pop()
                for rr, cc in ((r + 1, c), (r - 1, c), (r, c + 1), (r, c - 1)):
                    if 0 <= rr < H and 0 <= cc < W and mask[rr, cc] and not lab[rr, cc]:
                        lab[rr, cc] = n
                        stack.append((rr, cc))
    return lab, n


def east_west_section(aoi, t, terr, lion, lod2, plaza) -> dict[str, Any]:
    """E-W section line through the podium centre: terrain profile + named crossings, in mesh coords."""
    b = aoi["bbox_utm"]
    cy = plaza["centroid_utm"][1] if plaza.get("found") else (b[1] + b[3]) / 2
    line = LineString([(b[0], cy), (b[2], cy)])
    s, xy, zg = _profile(line, terr, 1.0)
    cross = []
    for r in lion:
        x = line.intersection(r["geom"])
        for p in getattr(x, "geoms", [x]) if not x.is_empty else []:
            if p.geom_type == "Point":
                cross.append({"cls": r["cls"], "name": str(r["props"].get("Street") or "").strip(),
                              "x_mesh": float(utm_to_mesh(aoi, p.x, p.y)[0]), "z_m": round(float(terr.at(p.x, p.y)[0]), 2)})
    mx, my = utm_to_mesh(aoi, xy[:, 0], xy[:, 1])
    return {"y_mesh": float(my[0]), "x_mesh": [float(mx[0]), float(mx[-1])],
            "profile": np.round(np.c_[mx, zg], 2).tolist(), "crossings": cross}


def cameras(aoi, t, terr, plaza) -> dict[str, Any]:
    b = aoi["bbox_utm"]
    z = t["z"]
    X, Y = np.meshgrid(t["xs"], t["ys"])
    # park viewpoint: on the east-bank esplanade 12-18 m in from the bulkhead, ~250 m south of the plaza, looking
    # north-east so the towers, the podium and the bluff behind the expressway are in one diagonal view
    dist_e = east_bank(t)
    py = plaza["centroid_utm"][1] if plaza.get("found") else (b[1] + b[3]) / 2
    sel = (dist_e >= 12.0) & (dist_e <= 18.0) & (z < 6.0)
    if sel.any():
        i = int(np.argmin(np.where(sel, np.abs(Y - (py - 250.0)), np.inf)))
        park = (float(X.flat[i]), float(Y.flat[i]), float(z.flat[i]) + 1.7)
    else:
        park = (b[0] + 30, (b[1] + b[3]) / 2, 3.0)
    if plaza.get("found"):
        pc = plaza["centroid_utm"]
        top = (pc[0] - 10.0, pc[1], plaza["deck_z_m"] + 1.7)
    else:
        top = ((b[0] + b[2]) / 2 + 60, (b[1] + b[3]) / 2, float(np.nanmax(z)) + 1.7)

    def m(p):
        x, y = utm_to_mesh(aoi, p[0], p[1])
        return [float(x), float(y), float(p[2])]
    px = plaza["centroid_utm"][0] if plaza.get("found") else (b[0] + b[2]) / 2
    target = (px + 90.0, py - 30.0, 22.0)
    return {"park_eye": m(park), "park_target": m(target), "plaza_eye": m(top)}
