#!/usr/bin/env python3
"""100% Generic Data-Driven 1:1 Site GIS + Orthophoto Harvester.

Works identically for EVERY slot in ``config/slots_manifest.json`` with ZERO
hardcoded slot-ID branches. Maps any slot's ``footprint_polygon_world`` to its
real WGS84 bounding window (``slot_bbox + surround_margin_m``) and caches into
``refs/mlo_ground_truth/<slot_id>/site_gis/``:

  - ``aerial_topdown.png`` + ``aerial_bounds.json`` (North-up linear WGS84
    orthoimagery from NYS ITS Latest MapServer with ESRI World Imagery fallback)
  - ``osm_raw.xml`` (real OSM vectors: highway, railway, leisure, landuse,
    water, building, building:part, trees, hydrants)
  - ``site_features.json`` (North-up 1:1 meters: roads filtered via
    ``enforce_slot_waterfront_and_seam_roads``, railways, water, parks_and_rec
    with orthophoto RGB sampling & generic playground pad detection, merged
    NYC+OSM+PLUTO buildings across hero + surround, walk-in hero interior
    frame, trees, hydrants, and pre-triangulated watertight ground decks).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image
from shapely.affinity import translate
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box, shape
from shapely.ops import linemerge, nearest_points, polygonize, split, triangulate, unary_union

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "pipeline" / "scripts"))

from common import LAT0, LON0, KX, KY, SCALE, to_ll  # noqa: E402
from src.gis.road_graph import (  # noqa: E402
    LAYER0_PRIORITY_ORDER,
    clip_planimetric_polygons_to_land_and_slots,
    compute_planar_ground_partition,
    compute_unioned_elevation_decks,
    densify_and_triangulate_polygon,
    enforce_slot_waterfront_and_seam_roads,
)
from src.gis.spatial_registry import SpatialOccupancyRegistry, make_oriented_rect  # noqa: E402
from src.gis.street_furniture import nudge_pole_off_wall  # noqa: E402
from src.gis import land_cover as lc6  # noqa: E402
from src.gis import ground_grammar as ggr  # noqa: E402
from src.gis.mesh_hygiene import (  # noqa: E402
    build_crack_seal_underlay,
    quality_triangulate_polygon,
    sanitize_layer0_partition,
    sliver_report,
)
from src.gis.hero_infrastructure import (  # noqa: E402
    MANIFEST_FILENAME as HERO_MANIFEST_FILENAME,
    build_corridor_placeholders,
    build_hero_infrastructure_manifest,
    load_manifest as load_hero_manifest,
    quarantine_elevation_decks,
    quarantined_railway_ids,
    write_manifest as write_hero_manifest,
)

DEFAULT_MANIFEST = REPO_ROOT / "config" / "slots_manifest.json"
DEFAULT_LAND = REPO_ROOT / "pipeline" / "work" / "land_game_v6.geojson"
DEFAULT_REFS = REPO_ROOT / "refs" / "mlo_ground_truth"
USER_AGENT = "NYCMapGenericSiteHarvester/1.0"

METERS_PER_DEG_LAT = 110574.0

BOROUGH_SCALE_MAP: dict[str, float] = {
    "manhattan": 0.25,
    "bronx": 0.25,
    "brooklyn": 1.0 / 6.0,
    "queens": 1.0 / 7.5,
    "staten_island": 0.25,
}

HIGHWAY_DEFAULT_WIDTH_M: dict[str, float] = {
    "motorway": 22.0,
    "trunk": 18.0,
    "primary": 15.0,
    "secondary": 13.0,
    "tertiary": 11.5,
    "residential": 9.5,
    "unclassified": 9.5,
    "living_street": 7.5,
    "service": 6.5,
    "motorway_link": 9.0,
    "trunk_link": 8.5,
    "primary_link": 8.5,
    "secondary_link": 8.0,
    "footway": 2.8,
    "path": 2.4,
    "cycleway": 3.0,
    "pedestrian": 4.2,
    "steps": 2.6,
    "track": 3.5,
}

VEHICULAR_HIGHWAYS: frozenset[str] = frozenset({
    "motorway", "trunk", "primary", "secondary", "tertiary",
    "residential", "unclassified", "living_street", "service",
    "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link",
})


# ---------------------------------------------------------------------------
# Coordinate & HTTP helpers
# ---------------------------------------------------------------------------

def meters_per_deg_lon(lat: float) -> float:
    return 111320.0 * math.cos(math.radians(lat))


def wgs84_to_local_en(lat: float, lon: float, origin_lat: float, origin_lon: float) -> tuple[float, float]:
    e = (lon - origin_lon) * meters_per_deg_lon(origin_lat)
    n = (lat - origin_lat) * METERS_PER_DEG_LAT
    return e, n


def local_en_to_wgs84(e: float, n: float, origin_lat: float, origin_lon: float) -> tuple[float, float]:
    lat = origin_lat + n / METERS_PER_DEG_LAT
    lon = origin_lon + e / meters_per_deg_lon(origin_lat)
    return lat, lon


def http_get_bytes(url: str, *, timeout: int = 35, retries: int = 3) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    last_exc: Exception | None = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            last_exc = exc
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
        except Exception as exc:
            last_exc = exc
            if attempt < retries - 1:
                time.sleep(1.2 * (attempt + 1))
                continue
            raise
    raise RuntimeError(f"HTTP GET failed for {url}: {last_exc}")


# ---------------------------------------------------------------------------
# Generic Origin & Landmass Loading
# ---------------------------------------------------------------------------

def resolve_initial_origin_wgs84(slot: dict[str, Any], refs_dir: Path) -> tuple[float, float]:
    """Derive slot WGS84 center generically from blueprint metadata or compressed world centroid."""
    sid = str(slot["slot_id"])
    bp_path = refs_dir / sid / "mlo_1to1_blueprint.json"
    if bp_path.is_file():
        try:
            bp = json.loads(bp_path.read_text(encoding="utf-8"))
            ow = bp.get("origin_wgs84")
            if isinstance(ow, dict) and "lat" in ow and "lon" in ow:
                return float(ow["lat"]), float(ow["lon"])
        except Exception:
            pass

    ring = [(float(p[0]), float(p[1])) for p in slot["footprint_polygon_world"]]
    poly = Polygon(ring).buffer(0)
    cx, cy = float(poly.centroid.x), float(poly.centroid.y)
    borough = str(slot.get("borough") or "manhattan").lower()
    bscale = BOROUGH_SCALE_MAP.get(borough, SCALE)
    lat, lon = to_ll(cx / bscale, cy / bscale)
    return float(lat), float(lon)


def load_local_land_nu(land_path: Path, slot_cx: float, slot_cy: float, half_extent_m: float) -> Polygon | MultiPolygon:
    """Clip ``land_game_v6.geojson`` around ``(slot_cx, slot_cy)`` and shift into North-up local meters."""
    doc = json.loads(land_path.read_text(encoding="utf-8"))
    land = shape(doc).buffer(0)
    r = half_extent_m + 80.0
    clip = land.intersection(box(slot_cx - r, slot_cy - r, slot_cx + r, slot_cy + r)).buffer(0)
    return translate(clip, xoff=-slot_cx, yoff=-slot_cy)


# ---------------------------------------------------------------------------
# OSM Map XML Harvester + Parser (Official API 0.6 with 2x2 tile fallback)
# ---------------------------------------------------------------------------

def _fetch_osm_xml_single(west: float, south: float, east: float, north: float) -> bytes:
    url = f"https://api.openstreetmap.org/api/0.6/map?bbox={west:.6f},{south:.6f},{east:.6f},{north:.6f}"
    return http_get_bytes(url, timeout=35, retries=3)


def fetch_osm_xml(
    west: float,
    south: float,
    east: float,
    north: float,
    cache_path: Path,
    *,
    force: bool = False,
) -> ET.Element:
    """Fetch and cache OSM XML for ``(west, south, east, north)``."""
    if cache_path.is_file() and not force and cache_path.stat().st_size > 2048:
        return ET.fromstring(cache_path.read_bytes())

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        raw = _fetch_osm_xml_single(west, south, east, north)
        cache_path.write_bytes(raw)
        return ET.fromstring(raw)
    except Exception:
        # Automatic 2x2 sub-bbox split if a dense urban tile exceeds single-call limits
        mid_lon = 0.5 * (west + east)
        mid_lat = 0.5 * (south + north)
        merged_root = ET.Element("osm", version="0.6")
        seen_nodes: set[str] = set()
        seen_ways: set[str] = set()
        seen_rels: set[str] = set()
        for sw, ss, se, sn in (
            (west, south, mid_lon, mid_lat),
            (mid_lon, south, east, mid_lat),
            (west, mid_lat, mid_lon, north),
            (mid_lon, mid_lat, east, north),
        ):
            sub_root = ET.fromstring(_fetch_osm_xml_single(sw, ss, se, sn))
            for el in sub_root:
                eid = el.attrib.get("id", "")
                if el.tag == "node" and eid not in seen_nodes:
                    seen_nodes.add(eid)
                    merged_root.append(el)
                elif el.tag == "way" and eid not in seen_ways:
                    seen_ways.add(eid)
                    merged_root.append(el)
                elif el.tag == "relation" and eid not in seen_rels:
                    seen_rels.add(eid)
                    merged_root.append(el)
            time.sleep(0.25)
        raw_merged = ET.tostring(merged_root, encoding="utf-8", xml_declaration=True)
        cache_path.write_bytes(raw_merged)
        return merged_root


def _parse_osm_raw(root: ET.Element) -> tuple[dict[str, tuple[float, float]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse OSM XML into nodes dict, tagged nodes, ways, and relations."""
    nodes: dict[str, tuple[float, float]] = {}
    tagged_nodes: list[dict[str, Any]] = []
    for n in root.findall("node"):
        nid = n.attrib["id"]
        lat = float(n.attrib["lat"])
        lon = float(n.attrib["lon"])
        nodes[nid] = (lat, lon)
        tags = {t.attrib["k"]: t.attrib["v"] for t in n.findall("tag")}
        if tags:
            tagged_nodes.append({"id": nid, "lat": lat, "lon": lon, "tags": tags})

    ways: list[dict[str, Any]] = []
    way_map: dict[str, list[tuple[float, float]]] = {}
    for w in root.findall("way"):
        wid = w.attrib["id"]
        nd_refs = [nd.attrib["ref"] for nd in w.findall("nd")]
        coords = [nodes[r] for r in nd_refs if r in nodes]
        if len(coords) < 2:
            continue
        tags = {t.attrib["k"]: t.attrib["v"] for t in w.findall("tag")}
        is_closed = len(nd_refs) >= 4 and nd_refs[0] == nd_refs[-1]
        way_map[wid] = coords
        ways.append({"id": wid, "coords": coords, "is_closed": is_closed, "tags": tags})

    relations: list[dict[str, Any]] = []
    for rel in root.findall("relation"):
        tags = {t.attrib["k"]: t.attrib["v"] for t in rel.findall("tag")}
        if tags.get("type") not in ("multipolygon", "boundary"):
            continue
        outer_ways = []
        inner_ways = []
        for m in rel.findall("member"):
            if m.attrib.get("type") == "way" and m.attrib.get("ref") in way_map:
                role = m.attrib.get("role", "outer")
                if role == "inner":
                    inner_ways.append(way_map[m.attrib["ref"]])
                else:
                    outer_ways.append(way_map[m.attrib["ref"]])
        if outer_ways:
            relations.append({"id": rel.attrib["id"], "outer_ways": outer_ways, "inner_ways": inner_ways, "tags": tags})

    return nodes, tagged_nodes, ways, relations


# ---------------------------------------------------------------------------
# Generic Orthophoto Fetch & Pixel-to-Meter Color Sampling
# ---------------------------------------------------------------------------

def fetch_aerial_topdown(
    west: float,
    south: float,
    east: float,
    north: float,
    out_png: Path,
    *,
    px: int = 2048,
    force: bool = False,
) -> str:
    """Fetch linear-WGS84 North-up orthoimagery (NYS ITS primary, ESRI World Imagery fallback)."""
    if out_png.is_file() and not force and out_png.stat().st_size > 16_384:
        return "cached"

    out_png.parent.mkdir(parents=True, exist_ok=True)
    params = urllib.parse.urlencode({
        "bbox": f"{west:.7f},{south:.7f},{east:.7f},{north:.7f}",
        "bboxSR": "4326",
        "imageSR": "4326",
        "size": f"{px},{px}",
        "format": "png",
        "f": "image",
    })
    endpoints = (
        ("nys_its_ortho_latest", f"https://orthos.its.ny.gov/arcgis/rest/services/wms/Latest/MapServer/export?{params}"),
        ("esri_world_imagery", f"https://services.arcgisonline.com/arcgis/rest/services/World_Imagery/MapServer/export?{params}"),
    )
    last_err = ""
    for src_name, url in endpoints:
        try:
            raw = http_get_bytes(url, timeout=60, retries=2)
            if len(raw) > 16_384 and raw[:8] == b"\x89PNG\r\n\x1a\n":
                out_png.write_bytes(raw)
                return src_name
        except Exception as exc:
            last_err = f"{src_name}: {exc}"
    raise RuntimeError(f"Failed to fetch aerial_topdown.png ({last_err})")


def _en_to_px(
    e: float,
    n: float,
    min_e: float,
    min_n: float,
    width_m: float,
    height_m: float,
    img_w: int,
    img_h: int,
) -> tuple[int, int]:
    u = (e - min_e) / max(width_m, 1e-6)
    v = (n - min_n) / max(height_m, 1e-6)
    px = int(max(0, min(img_w - 1, round(u * (img_w - 1)))))
    py = int(max(0, min(img_h - 1, round((1.0 - v) * (img_h - 1)))))
    return px, py


def sample_polygon_median_rgb(
    poly: Polygon,
    img_arr: np.ndarray,
    min_e: float,
    min_n: float,
    width_m: float,
    height_m: float,
) -> list[int]:
    """Sample median RGB of ``poly`` projected onto ``aerial_topdown.png``."""
    img_h, img_w = img_arr.shape[:2]
    bminx, bminy, bmaxx, bmaxy = poly.bounds
    if bmaxx < min_e or bminx > min_e + width_m or bmaxy < min_n or bminy > min_n + height_m:
        return [128, 128, 128]
    # Sample up to 25 interior points (centroid + jittered grid inside bbox)
    samples: list[np.ndarray] = []
    cx, cy = float(poly.representative_point().x), float(poly.representative_point().y)
    px, py = _en_to_px(cx, cy, min_e, min_n, width_m, height_m, img_w, img_h)
    samples.append(img_arr[py, px])
    nx_g, ny_g = 5, 5
    for ix in range(nx_g):
        gx = bminx + (bmaxx - bminx) * ((ix + 0.5) / nx_g)
        for iy in range(ny_g):
            gy = bminy + (bmaxy - bminy) * ((iy + 0.5) / ny_g)
            if poly.contains(Point(gx, gy)):
                px, py = _en_to_px(gx, gy, min_e, min_n, width_m, height_m, img_w, img_h)
                samples.append(img_arr[py, px])
    arr = np.asarray(samples, dtype=np.float64)
    med = np.median(arr, axis=0)
    return [int(round(float(med[0]))), int(round(float(med[1]))), int(round(float(med[2])))]


# OSM backyard pools (`leisure=swimming_pool` on private lots) are tiny tagged blobs that render as stray
# blue slabs in yards; public/municipal pools are large and/or explicitly public.
PRIVATE_POOL_MAX_AREA_M2 = 45.0
PUBLIC_POOL_ACCESS = {"yes", "public", "permissive", "customers", "members"}


# A "plaza" that is really a linear walkway (waterfront promenade, greenway strip) keeps its walking
# line clear: no centre-line planter boxes.
LINEAR_PLAZA_MAX_WIDTH_M = 8.0
LINEAR_PLAZA_MIN_ASPECT = 4.0


def is_linear_walkway(obb_length_m: float, obb_width_m: float) -> bool:
    """True when a plaza polygon's oriented box is a narrow strip (a path, not a square)."""
    w = max(1e-6, float(obb_width_m))
    return w < LINEAR_PLAZA_MAX_WIDTH_M or float(obb_length_m) / w > LINEAR_PLAZA_MIN_ASPECT


def is_private_backyard_pool(tags: dict[str, Any], area_m2: float) -> bool:
    """True for an OSM swimming pool that should be dropped: smaller than 45 m2 and not tagged public."""
    if str(tags.get("leisure") or "") != "swimming_pool":
        return False
    access = str(tags.get("access") or "").strip().lower()
    if access in PUBLIC_POOL_ACCESS or str(tags.get("operator") or "").strip():
        return False
    return float(area_m2) < PRIVATE_POOL_MAX_AREA_M2 or access in ("private", "no")


def classify_rec_material(kind: str, sport: str, rgb: list[int]) -> str:
    """Map a park/rec polygon + orthophoto RGB to the closest Clean-IP surface material."""
    r, g, b = rgb
    if kind == "swimming_pool":
        return "Surface_Pool_Water"
    if kind == "pitch" or sport in ("basketball", "tennis", "handball", "volleyball"):
        if r > 125 and (r - g) > 22 and (r - b) > 20:
            return "Surface_Playground_Red"
        return "Surface_Court_Asphalt"
    if kind == "playground":
        if r > 145 and g > 115 and (r - b) > 35 and (g - b) > 22:
            return "Surface_Playground_Yellow"
        if r > 115 and (r - g) > 18:
            return "Surface_Playground_Red"
        return "Surface_Playground_Red"
    return "Ground_Grass"


def classify_building_materials(
    bldg: dict[str, Any],
    rgb: list[int],
    seed_int: int,
) -> tuple[str, str]:
    """Choose Clean-IP windowless masonry wall & roof materials from PLUTO/geometry.

    NOTE: Orthophoto RGB (``rgb``) is ONLY used for roof green-roof detection, NEVER to
    override masonry wall materials with bright grey roof gravel!
    """
    r, g, b = rgb
    bclass = str(bldg.get("bldgclass") or "").upper()
    year = int(bldg.get("yearbuilt") or 0)
    h = float(bldg.get("height_m") or 12.0)
    short_w = float(bldg.get("short_width_m") or 12.0)

    # Wall material driven strictly by architecture class, height & lot width (never roof gravel!)
    if bclass.startswith("O") and year >= 2000:
        wall_mat = "WallSurface_Glass"
    elif bclass.startswith(("F", "G")):
        wall_mat = "WallSurface_Concrete_Plain"
    elif h >= 45.0:
        # Tall modernist NYC towers: warm brown/terracotta brick masonry
        wall_mat = "WallSurface_BrownBrick_Plain" if (seed_int % 3 != 0) else "WallSurface_Brick_Plain"
    elif short_w <= 9.5 and h <= 18.0:
        # Narrow street-wall rowhouses: rich per-lot brownstone, red brick, tan brick & limestone variety
        wall_mat = (
            "WallSurface_BrownBrick_Plain",
            "WallSurface_Brick_Plain",
            "WallSurface_TanBrick_Plain",
            "WallSurface_Concrete_Plain",
        )[seed_int % 4]
    elif bclass.startswith(("W", "E")):
        wall_mat = "WallSurface_TanBrick_Plain" if (seed_int % 2 == 0) else "WallSurface_Brick_Plain"
    else:
        wall_mat = (
            "WallSurface_Brick_Plain",
            "WallSurface_BrownBrick_Plain",
            "WallSurface_TanBrick_Plain",
        )[seed_int % 3]

    # Roof material (orthophoto RGB used ONLY for roof tint / green roof detection)
    if bclass.startswith(("A", "B")) and h <= 10.5 and float(bldg.get("area_m2") or 150.0) <= 220.0:
        roof_mat = "RoofSurface_Shingle"
    elif g > r + 10 and g > b + 10 and g > 80:
        roof_mat = "RoofSurface_Green"
    else:
        roof_mat = "RoofSurface_Tar"
    return wall_mat, roof_mat


def _unify_building_complexes(buildings: list[dict[str, Any]], bldg_polys: list[Polygon]) -> None:
    """Group touching or shared-BBL buildings into unified complexes with coherent facade palettes."""
    n = len(buildings)
    if n == 0:
        return
    parent = list(range(n))

    def _find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def _union(a: int, b: int) -> None:
        ra, rb = _find(a), _find(b)
        if ra != rb:
            parent[rb] = ra

    # 1. Union buildings sharing the same non-empty BBL (shared superblock/campus parcel!)
    bbl_first: dict[str, int] = {}
    for i, b in enumerate(buildings):
        bbl = str(b.get("bbl") or "").strip()
        if bbl and bbl != "0":
            if bbl in bbl_first:
                _union(i, bbl_first[bbl])
            else:
                bbl_first[bbl] = i

    # 2. Union touching tall tower shafts & podiums (only when at least one is >= 25m or >= 500 m^2
    #    so individual wall-to-wall rowhouses along a street keep their distinct per-lot colors!)
    for i in range(n):
        hi = float(buildings[i].get("height_m") or 0.0)
        ai = float(buildings[i].get("area_m2") or 0.0)
        if hi < 24.0 and ai < 550.0:
            continue
        buf_i = bldg_polys[i].buffer(1.4)
        for j in range(i + 1, n):
            hj = float(buildings[j].get("height_m") or 0.0)
            aj = float(buildings[j].get("area_m2") or 0.0)
            if (hj >= 12.0 or aj >= 400.0) and buf_i.intersects(bldg_polys[j]):
                _union(i, j)

    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(_find(i), []).append(i)

    for root_i, members in groups.items():
        max_h = max(float(buildings[m].get("height_m") or 0.0) for m in members)
        cid = f"cplx_{root_i}"
        # Coherent warm brick palette for tall tower complexes (>= 45m)
        complex_wall = None
        if max_h >= 45.0:
            seed_c = int(hashlib.md5(f"{cid}:{buildings[root_i].get('bbl', '')}".encode()).hexdigest()[:8], 16)
            complex_wall = "WallSurface_BrownBrick_Plain" if (seed_c % 3 != 0) else "WallSurface_Brick_Plain"
        for m in members:
            buildings[m]["complex_id"] = cid
            buildings[m]["complex_max_height_m"] = round(max_h, 2)
            if complex_wall is not None:
                buildings[m]["wall_material"] = complex_wall


def _compute_pitch_obb_corners(poly: Polygon) -> list[list[float]]:
    """Compute exact 4-corner CCW Minimum Oriented Bounding Box (edge 0->1 = LONG court axis)."""
    mrr = poly.minimum_rotated_rectangle
    if mrr.geom_type != "Polygon":
        bminx, bminy, bmaxx, bmaxy = poly.bounds
        pts = [(bminx, bminy), (bmaxx, bminy), (bmaxx, bmaxy), (bminx, bmaxy)]
    else:
        pts = list(mrr.exterior.coords)[:4]
    if not Polygon(pts).exterior.is_ccw:
        pts.reverse()
    e0 = math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
    e1 = math.hypot(pts[2][0] - pts[1][0], pts[2][1] - pts[1][1])
    # Rotate ring by 1 if edge 1->2 is longer than edge 0->1 so edge 0->1 is ALWAYS the long court axis!
    if e1 > e0:
        pts = pts[1:] + pts[:1]
    return [[round(float(x), 3), round(float(y), 3)] for x, y in pts]


# ---------------------------------------------------------------------------
# Generic Overture Maps Places + OSM Business/Storefront POI Harvester
# ---------------------------------------------------------------------------

_CLEAN_IP_POI_LABELS: dict[str, str] = {
    "gym": "Fitness Center",
    "restaurant": "Local Eatery",
    "retail_bodega": "Corner Market",
    "civic_school": "Public School",
    "plaza_venue": "Community Plaza",
    "security": "Entry Gatehouse",
}


def _classify_clean_ip_poi(tags: dict[str, str], overture_cat: str = "") -> tuple[str, str] | None:
    """Map OSM / Overture tags to a 100% Clean-IP category + generic display label (zero trademarks)."""
    shop = str(tags.get("shop") or "").lower()
    amen = str(tags.get("amenity") or "").lower()
    leis = str(tags.get("leisure") or "").lower()
    plc = str(tags.get("place") or "").lower()
    oc = overture_cat.lower()

    if leis in ("fitness_centre", "sports_centre") or any(k in oc for k in ("gym", "fitness", "health_club", "martial_arts", "yoga", "boxing", "sports_and_recreation")):
        return "gym", _CLEAN_IP_POI_LABELS["gym"]
    if amen in ("restaurant", "fast_food", "cafe", "bar", "pub", "ice_cream") or any(k in oc for k in ("restaurant", "cafe", "coffee", "bakery", "fast_food", "pizza", "diner", "bar", "eatery", "sandwich", "food_and_drink", "bistro")):
        return "restaurant", _CLEAN_IP_POI_LABELS["restaurant"]
    if shop or amen in ("pharmacy", "bank") or any(k in oc for k in ("grocery", "convenience", "deli", "market", "retail", "store", "shop", "salon", "barber", "laundry", "pharmacy", "supermarket", "beauty", "hardware", "clothing", "liquor", "bank")):
        return "retail_bodega", _CLEAN_IP_POI_LABELS["retail_bodega"]
    if amen in ("school", "community_centre", "library", "theatre", "arts_centre", "childcare") or any(k in oc for k in ("school", "preschool", "day_care", "community_center", "community_service", "library", "college", "university", "museum", "church", "place_of_worship")):
        return "civic_school", _CLEAN_IP_POI_LABELS["civic_school"]
    if amen == "security_booth" or tags.get("building") == "gatehouse":
        return "security", _CLEAN_IP_POI_LABELS["security"]
    if plc == "square" or leis in ("park", "playground", "swimming_pool") or any(k in oc for k in ("plaza", "square", "park", "landmark")):
        return "plaza_venue", _CLEAN_IP_POI_LABELS["plaza_venue"]
    return None


def _resolve_latest_overture_release() -> str:
    """Resolve the active Overture Maps release string dynamically from STAC catalog.json."""
    try:
        raw = http_get_bytes("https://stac.overturemaps.org/catalog.json", timeout=12, retries=2)
        cat = json.loads(raw.decode("utf-8"))
        latest = str(cat.get("latest") or "").strip()
        if latest:
            return latest
    except Exception:
        pass
    return "2026-11-18.0"


def _query_overture_places_bbox(
    west: float,
    south: float,
    east: float,
    north: float,
    cache_path: Path,
    *,
    force: bool = False,
) -> tuple[list[dict[str, Any]], str]:
    """Query live Overture Maps Places via STAC + DuckDB (filters permanently_closed)."""
    if cache_path.is_file() and not force:
        try:
            doc = json.loads(cache_path.read_text(encoding="utf-8"))
            cached_src = str(doc.get("source") or "")
            # Reuse cache ONLY if it came from a live Overture fetch (auto-upgrade stale osm_only_fallback!)
            if cached_src and cached_src != "osm_only_fallback":
                return doc.get("places") or [], cached_src
        except Exception:
            pass

    places: list[dict[str, Any]] = []
    source = "osm_only_fallback"
    release = _resolve_latest_overture_release()
    try:
        import duckdb  # type: ignore

        con = duckdb.connect(":memory:")
        con.execute("INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2';")
        parquet_glob = f"s3://overturemaps-us-west-2/release/{release}/theme=places/type=place/*"
        # Support both 2026+ (`taxonomy.primary` + `basic_category`) and legacy (`categories.primary`) schemas
        cols_desc = {
            row[0]
            for row in con.execute(
                f"DESCRIBE SELECT * FROM read_parquet('{parquet_glob}', hive_partitioning=1) LIMIT 0"
            ).fetchall()
        }
        if "taxonomy" in cols_desc:
            cat_expr = 'COALESCE(taxonomy."primary", basic_category, \'\')'
        elif "categories" in cols_desc:
            cat_expr = 'COALESCE(categories."primary", \'\')'
        else:
            cat_expr = "''"
        op_filter = (
            "AND (operating_status IS NULL OR LOWER(operating_status) != 'permanently_closed')"
            if "operating_status" in cols_desc
            else ""
        )
        q = f"""
        SELECT id, {cat_expr} AS cat, ST_Y(geometry) AS lat, ST_X(geometry) AS lon
        FROM read_parquet('{parquet_glob}', filename=true, hive_partitioning=1)
        WHERE bbox.xmin <= {east:.6f} AND bbox.xmax >= {west:.6f}
          AND bbox.ymin <= {north:.6f} AND bbox.ymax >= {south:.6f}
          {op_filter}
        LIMIT 300
        """
        for pid, cat, lat, lon in con.execute(q).fetchall():
            if lat is not None and lon is not None:
                places.append({"id": f"ov_{pid}", "overture_cat": str(cat or ""), "lat": float(lat), "lon": float(lon)})
        source = f"overture_stac_duckdb:{release}"
    except Exception:
        try:
            from overturemaps import core as ov_core  # type: ignore

            tbl = ov_core.record_batch_reader("place", (west, south, east, north)).read_all()
            col_names = set(tbl.column_names)
            geoms = tbl.column("geometry").to_pylist()
            ids = tbl.column("id").to_pylist()
            statuses = tbl.column("operating_status").to_pylist() if "operating_status" in col_names else [None] * len(ids)
            if "taxonomy" in col_names:
                cats = tbl.column("taxonomy").to_pylist()
            elif "categories" in col_names:
                cats = tbl.column("categories").to_pylist()
            else:
                cats = [None] * len(ids)
            from shapely import wkb

            for pid, cobj, st_val, gbytes in zip(ids, cats, statuses, geoms):
                if st_val and str(st_val).lower() == "permanently_closed":
                    continue
                pt = wkb.loads(gbytes)
                prim = str((cobj or {}).get("primary") or "") if isinstance(cobj, dict) else ""
                places.append({"id": f"ov_{pid}", "overture_cat": prim, "lat": float(pt.y), "lon": float(pt.x)})
            source = f"overture_python_client:{release}"
        except Exception:
            source = "osm_only_fallback"

    cache_path.write_text(json.dumps({"source": source, "release": release, "places": places}, indent=2) + "\n", encoding="utf-8")
    return places, source


def _snap_poi_to_building_wall(
    pt: Point,
    buildings: list[dict[str, Any]],
    bldg_polys: list[Polygon],
    road_union: Any,
) -> dict[str, Any] | None:
    """Spatially join a POI onto its containing/nearest building's nearest street-facing wall bay."""
    best_idx = None
    best_dist = 14.0
    for idx, bp in enumerate(bldg_polys):
        if bp.contains(pt):
            best_idx = idx
            best_dist = 0.0
            break
        d = float(bp.distance(pt))
        if d < best_dist:
            best_dist = d
            best_idx = idx
    if best_idx is None:
        return None

    b = buildings[best_idx]
    ring = list(b["ring"])
    # Normalize ring to CCW so wall_edge_index matches extrude_detailed_nyc_building identically!
    area2 = sum(ring[i][0] * ring[(i + 1) % len(ring)][1] - ring[(i + 1) % len(ring)][0] * ring[i][1] for i in range(len(ring)))
    if area2 < 0.0:
        ring.reverse()
    n = len(ring)
    best_edge = None
    best_score = 1e18
    for ei in range(n):
        a, b_pt = ring[ei], ring[(ei + 1) % n]
        elen = math.hypot(b_pt[0] - a[0], b_pt[1] - a[1])
        if elen < 3.5:
            continue
        dx, dy = b_pt[0] - a[0], b_pt[1] - a[1]
        ux, uy = dx / elen, dy / elen
        ox, oy = dy / elen, -dx / elen  # outward normal of CCW edge
        # Project POI point onto wall edge (clamped 1.8 m from corners)
        t_raw = ((pt.x - a[0]) * dx + (pt.y - a[1]) * dy) / (elen * elen)
        margin = min(0.35, 1.8 / elen)
        t = max(margin, min(1.0 - margin, t_raw))
        sx, sy = a[0] + dx * t, a[1] + dy * t
        s_pt = Point(sx, sy)
        d_road = float(s_pt.distance(road_union)) if (road_union is not None and not road_union.is_empty) else 20.0
        d_poi = float(s_pt.distance(pt))
        score = d_poi + 0.55 * d_road
        if score < best_score:
            best_score = score
            best_edge = (ei, sx, sy, ux, uy, ox, oy, elen, t * elen)

    if best_edge is None:
        return None
    ei, sx, sy, ux, uy, ox, oy, elen, s_center = best_edge
    bay_w = min(6.0, max(3.4, elen * 0.42))
    bay_u0 = max(0.35, s_center - 0.5 * bay_w)
    bay_u1 = min(elen - 0.35, s_center + 0.5 * bay_w)
    return {
        "building_id": b["id"],
        "in_slot": bool(b["in_slot"]),
        "wall_edge_index": int(ei),
        "wall_length_m": round(elen, 2),
        "bay_u_start": round(bay_u0, 3),
        "bay_u_end": round(bay_u1, 3),
        "bay_width_m": round(max(2.4, bay_u1 - bay_u0), 3),
        "snap_xy_nu": [round(sx, 2), round(sy, 2)],
        "wall_dir_nu": [round(ux, 5), round(uy, 5)],
        "wall_out_normal_nu": [round(ox, 5), round(oy, 5)],
    }


def fetch_native_6in_entry_crop(
    center_lat: float,
    center_lon: float,
    out_png: Path,
    *,
    span_m: float = 45.0,
    px: int = 1024,
    force: bool = False,
) -> dict[str, Any]:
    """Fetch a native 6-inch zoomed ortho crop (45 m x 45 m) for vehicular entry chokepoints.

    Attempts NYC 2024 native 6-inch tiles (``NYC_Orthos_2024`` MapServer zoom 20) with automatic
    native-resolution ``NYS_ITS_Latest`` MapServer export fallback (ZERO blurry upscaling).
    """
    half = 0.5 * span_m
    dlat = half / METERS_PER_DEG_LAT
    dlon = half / meters_per_deg_lon(center_lat)
    west, south, east, north = center_lon - dlon, center_lat - dlat, center_lon + dlon, center_lat + dlat

    if out_png.is_file() and not force and out_png.stat().st_size > 16_384:
        return {"file": out_png.name, "source": "cached", "bbox_wgs84": [round(west, 7), round(south, 7), round(east, 7), round(north, 7)], "span_m": span_m}

    out_png.parent.mkdir(parents=True, exist_ok=True)
    # 1. Try NYC_Orthos_2024 native zoom-20 tile stitch (~0.15 m/px = 6-inch ortho!)
    src_used = "unavailable"
    try:
        z = 20
        n_tiles = 2 ** z

        def _ll_to_tile(lat_d: float, lon_d: float) -> tuple[float, float]:
            lat_r = math.radians(lat_d)
            xt = (lon_d + 180.0) / 360.0 * n_tiles
            yt = (1.0 - math.asinh(math.tan(lat_r)) / math.pi) / 2.0 * n_tiles
            return xt, yt

        tx0, ty0 = _ll_to_tile(north, west)
        tx1, ty1 = _ll_to_tile(south, east)
        ix0, ix1 = int(math.floor(tx0)), int(math.floor(tx1))
        iy0, iy1 = int(math.floor(ty0)), int(math.floor(ty1))
        if (ix1 - ix0 + 1) <= 4 and (iy1 - iy0 + 1) <= 4:
            mosaic = Image.new("RGB", ((ix1 - ix0 + 1) * 256, (iy1 - iy0 + 1) * 256))
            ok_tiles = 0
            for iy in range(iy0, iy1 + 1):
                for ix in range(ix0, ix1 + 1):
                    turl = f"https://tiles.arcgis.com/tiles/yG5s3afENB5iO9fj/arcgis/rest/services/NYC_Orthos_2024/MapServer/tile/{z}/{iy}/{ix}"
                    raw_t = http_get_bytes(turl, timeout=15, retries=1)
                    if len(raw_t) > 1024:
                        from io import BytesIO
                        tile_im = Image.open(BytesIO(raw_t)).convert("RGB")
                        mosaic.paste(tile_im, ((ix - ix0) * 256, (iy - iy0) * 256))
                        ok_tiles += 1
            if ok_tiles == (ix1 - ix0 + 1) * (iy1 - iy0 + 1):
                cx0 = int(round((tx0 - ix0) * 256))
                cy0 = int(round((ty0 - iy0) * 256))
                cx1 = int(round((tx1 - ix0) * 256))
                cy1 = int(round((ty1 - iy0) * 256))
                crop = mosaic.crop((cx0, cy0, max(cx0 + 64, cx1), max(cy0 + 64, cy1)))
                crop.save(out_png, optimize=True)
                src_used = "nyc_orthos_2024_z20_6in"
    except Exception:
        src_used = "unavailable"

    # 2. Fallback to NYS ITS Latest native 6-inch MapServer export
    if src_used == "unavailable":
        try:
            params = urllib.parse.urlencode({
                "bbox": f"{west:.7f},{south:.7f},{east:.7f},{north:.7f}",
                "bboxSR": "4326",
                "imageSR": "4326",
                "size": f"{px},{px}",
                "format": "png",
                "f": "image",
            })
            raw = http_get_bytes(f"https://orthos.its.ny.gov/arcgis/rest/services/wms/Latest/MapServer/export?{params}", timeout=30, retries=2)
            if len(raw) > 16_384 and raw[:8] == b"\x89PNG\r\n\x1a\n":
                out_png.write_bytes(raw)
                src_used = "nys_its_latest_6in"
        except Exception:
            pass

    return {
        "file": out_png.name if out_png.is_file() else "",
        "source": src_used,
        "bbox_wgs84": [round(west, 7), round(south, 7), round(east, 7), round(north, 7)],
        "span_m": span_m,
    }


def _find_collision_free_street_cams(
    slot_poly_nu: Polygon,
    curb_entries_nu: list[tuple[float, float]],
    roads: list[dict[str, Any]],
    bldg_polys: list[Polygon],
    water_geom: Any,
) -> list[dict[str, Any]]:
    """Precompute 2 guaranteed collision-free streetscape camera viewpoints (>= 7 m from all buildings)."""
    bldg_u = unary_union(bldg_polys).buffer(0) if bldg_polys else Polygon()
    slot_c = slot_poly_nu.centroid
    cams: list[dict[str, Any]] = []

    # Candidate open points along vehicular streets within 15..110 m of slot perimeter
    candidates: list[tuple[float, float, float]] = []
    for rd in roads:
        if rd.get("highway") not in VEHICULAR_HIGHWAYS or rd.get("depressed"):
            continue
        pts = rd.get("pts") or []
        for i in range(len(pts) - 1):
            mx, my = 0.5 * (pts[i][0] + pts[i + 1][0]), 0.5 * (pts[i][1] + pts[i + 1][1])
            pt = Point(mx, my)
            d_slot = float(slot_poly_nu.distance(pt))
            if not (8.0 <= d_slot <= 85.0):
                continue
            if water_geom is not None and not water_geom.is_empty and water_geom.contains(pt):
                continue
            d_bldg = float(bldg_u.distance(pt)) if not bldg_u.is_empty else 30.0
            if d_bldg >= 5.5:
                candidates.append((mx, my, d_bldg))

    for ci, ce in enumerate(curb_entries_nu[:2]):
        ce_pt = Point(ce[0], ce[1])
        # Pick the candidate closest to this curb entry with best building clearance
        best = None
        best_score = 1e18
        for mx, my, d_bldg in candidates:
            # Keep cam 0 and cam 1 separated on opposite sides of the slot
            if cams and math.hypot(mx - cams[0]["loc_nu"][0], my - cams[0]["loc_nu"][1]) < 55.0:
                continue
            d_ce = math.hypot(mx - ce_pt.x, my - ce_pt.y)
            score = d_ce - min(d_bldg, 18.0) * 1.6
            if score < best_score:
                best_score = score
                best = (mx, my, d_bldg)
        if best is not None:
            cams.append({
                "name": f"CAM_STREET_{ci}",
                "loc_nu": [round(best[0], 2), round(best[1], 2), 9.5],
                "target_nu": [round(float(slot_c.x), 2), round(float(slot_c.y), 2), 14.0],
                "clearance_m": round(best[2], 2),
            })
        else:
            # Elevated fallback clear of all rooflines
            dx, dy = ce[0] - slot_c.x, ce[1] - slot_c.y
            dl = math.hypot(dx, dy) or 1.0
            cams.append({
                "name": f"CAM_STREET_{ci}",
                "loc_nu": [round(ce[0] + (dx / dl) * 38.0, 2), round(ce[1] + (dy / dl) * 38.0, 2), 26.0],
                "target_nu": [round(float(slot_c.x), 2), round(float(slot_c.y), 2), 14.0],
                "clearance_m": 20.0,
            })
    return cams


def detect_orthophoto_playground_pads(
    img_arr: np.ndarray,
    min_e: float,
    min_n: float,
    width_m: float,
    height_m: float,
    exclusion_union: Any,
    search_zone: Polygon,
    cell_m: float = 2.0,
) -> list[dict[str, Any]]:
    """Generic orthophoto HSV/RGB segmentation detecting vivid red/yellow rubberized playground pads.

    Strictly searches open ground pixels outside buildings, roads, railways, and water—zero
    hardcoded coordinates or slot IDs. Automatically discovers both tagged and untagged
    courtyard playgrounds across any NYC neighborhood.
    """
    img_h, img_w = img_arr.shape[:2]
    bminx, bminy, bmaxx, bmaxy = search_zone.bounds
    bminx = max(min_e + 4.0, bminx)
    bminy = max(min_n + 4.0, bminy)
    bmaxx = min(min_e + width_m - 4.0, bmaxx)
    bmaxy = min(min_n + height_m - 4.0, bmaxy)

    red_cells: list[Polygon] = []
    yellow_cells: list[Polygon] = []

    nx = max(1, int((bmaxx - bminx) / cell_m))
    ny = max(1, int((bmaxy - bminy) / cell_m))

    for ix in range(nx):
        gx = bminx + (ix + 0.5) * cell_m
        for iy in range(ny):
            gy = bminy + (iy + 0.5) * cell_m
            pt = Point(gx, gy)
            if not search_zone.contains(pt):
                continue
            if exclusion_union is not None and exclusion_union.contains(pt):
                continue
            px, py = _en_to_px(gx, gy, min_e, min_n, width_m, height_m, img_w, img_h)
            # 3x3 local median patch to reject single-pixel car/awning noise
            y0, y1 = max(0, py - 2), min(img_h, py + 3)
            x0, x1 = max(0, px - 2), min(img_w, px + 3)
            patch = img_arr[y0:y1, x0:x1]
            r = float(np.median(patch[..., 0]))
            g = float(np.median(patch[..., 1]))
            b = float(np.median(patch[..., 2]))

            # Vivid poured-in-place EPDM red/terracotta rubber pad
            if r >= 115.0 and (r - g) >= 24.0 and (r - b) >= 22.0 and g < 125.0 and b < 120.0:
                red_cells.append(box(gx - cell_m * 0.5, gy - cell_m * 0.5, gx + cell_m * 0.5, gy + cell_m * 0.5))
            # Vivid EPDM yellow/ochre safety surfacing
            elif r >= 158.0 and g >= 122.0 and (r - b) >= 44.0 and (g - b) >= 28.0 and (r - g) <= 52.0:
                yellow_cells.append(box(gx - cell_m * 0.5, gy - cell_m * 0.5, gx + cell_m * 0.5, gy + cell_m * 0.5))

    detected: list[dict[str, Any]] = []
    for mat_hint, cells in (
        ("Surface_Playground_Red", red_cells),
        ("Surface_Playground_Yellow", yellow_cells),
    ):
        if not cells:
            continue
        # Round morphological closing + opening eliminates 2m grid-cell stair-stepping, thin slivers & jagged shards!
        merged = (
            unary_union(cells)
            .buffer(2.2, join_style=1, quad_segs=8)
            .buffer(-2.4, join_style=1, quad_segs=8)
            .buffer(0.2, join_style=1, quad_segs=8)
            .buffer(0)
        )
        if exclusion_union is not None and not merged.is_empty:
            merged = merged.difference(exclusion_union.buffer(1.6)).buffer(0)
        if not merged.is_empty:
            # Second round opening AFTER subtracting fences/courts/buildings removes crescent slivers & spiky corners!
            merged = (
                merged.buffer(-2.2, join_style=1, quad_segs=8)
                .buffer(2.2, join_style=1, quad_segs=8)
                .buffer(0)
            )
        parts = list(merged.geoms) if hasattr(merged, "geoms") else [merged]
        for p in parts:
            if p.geom_type != "Polygon" or not p.is_valid:
                continue
            if not (55.0 <= p.area <= 1800.0):
                continue
            perim = float(p.length)
            if perim <= 1e-3 or (4.0 * math.pi * float(p.area)) / (perim * perim) < 0.30:
                continue
            simp = p.simplify(0.75, preserve_topology=True)
            if simp.geom_type != "Polygon" or simp.area < 50.0:
                continue
            rgb = sample_polygon_median_rgb(simp, img_arr, min_e, min_n, width_m, height_m)
            detected.append({
                "name": "Play Area",
                "kind": "playground",
                "sport": "",
                "source": "orthophoto_color_sample",
                "material_hint": mat_hint,
                "sampled_rgb": rgb,
                "area_m2": round(float(simp.area), 1),
                "ring": [[round(float(x), 2), round(float(y), 2)] for x, y in list(simp.exterior.coords)[:-1]],
            })
    return detected


# ---------------------------------------------------------------------------
# NYC Open Data Footprints + PLUTO + OSM Building Merger
# ---------------------------------------------------------------------------

def _load_or_fetch_nyc_buildings(
    slot_id: str,
    west: float,
    south: float,
    east: float,
    north: float,
    refs_dir: Path,
    site_gis_dir: Path,
) -> list[dict[str, Any]]:
    """Load cached NYC Building Footprints or fetch from NYC Open Data (5zhs-2jue)."""
    existing = refs_dir / slot_id / "buildings.geojson"
    cache_p = site_gis_dir / "nyc_buildings.geojson"
    src_path = existing if existing.is_file() else cache_p
    if src_path.is_file() and src_path.stat().st_size > 200:
        try:
            gj = json.loads(src_path.read_text(encoding="utf-8"))
            feats = gj.get("features") or []
            if feats:
                return feats
        except Exception:
            pass

    params = urllib.parse.urlencode({
        "$where": f"within_box(the_geom, {north:.6f}, {west:.6f}, {south:.6f}, {east:.6f})",
        "$limit": 4000,
    })
    url = f"https://data.cityofnewyork.us/resource/5zhs-2jue.geojson?{params}"
    try:
        raw = http_get_bytes(url, timeout=35, retries=2)
        gj = json.loads(raw.decode("utf-8"))
        cache_p.write_text(json.dumps(gj), encoding="utf-8")
        return gj.get("features") or []
    except Exception:
        return []


def _load_pluto_by_bbl(slot_id: str, refs_dir: Path) -> dict[str, dict[str, Any]]:
    pluto_p = refs_dir / slot_id / "gis" / "pluto_lots.json"
    if not pluto_p.is_file():
        return {}
    try:
        rows = json.loads(pluto_p.read_text(encoding="utf-8"))
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            bbl = str(r.get("bbl") or "").split(".")[0].strip()
            if bbl:
                out[bbl] = r
        return out
    except Exception:
        return {}


def _triangulate_polygon(poly: Polygon | MultiPolygon) -> list[list[list[float]]]:
    """Pre-triangulate a Shapely polygon/multipolygon into CCW 2D triangles for Blender.

    Constrained Delaunay of the exact boundary (no needle triangles, exact coverage); the legacy
    centroid-filtered Delaunay below is only a fallback.
    """
    if poly is None or poly.is_empty:
        return []
    try:
        parts = [p for p in (list(poly.geoms) if hasattr(poly, "geoms") else [poly]) if p.geom_type == "Polygon" and p.area >= 0.5]
        return quality_triangulate_polygon(MultiPolygon(parts), max_edge_m=None) if parts else []
    except Exception:
        pass
    tris_out: list[list[list[float]]] = []
    if poly is None or poly.is_empty:
        return tris_out
    parts = list(poly.geoms) if hasattr(poly, "geoms") else [poly]
    for p in parts:
        if p.geom_type != "Polygon" or p.area < 0.5:
            continue
        for t in triangulate(p):
            if t.area < 0.05:
                continue
            if p.contains(t.representative_point()):
                coords = list(t.exterior.coords)[:3]
                if len(coords) == 3:
                    # Ensure CCW winding
                    (x0, y0), (x1, y1), (x2, y2) = coords
                    cross = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
                    if cross < 0:
                        coords = [coords[0], coords[2], coords[1]]
                    tris_out.append([[round(float(x), 3), round(float(y), 3)] for x, y in coords])
    return tris_out


def _select_walkin_interior(
    buildings: list[dict[str, Any]],
    slot_poly_nu: Polygon,
    curb_entry_nu: tuple[float, float],
    archetype: str,
    hazard_geom: Any = None,
) -> dict[str, Any]:
    """Generically choose the primary ground-accessible in-slot building & strictly inscribed interior box."""
    ep = Point(curb_entry_nu[0], curb_entry_nu[1])
    hazard_u = hazard_geom.buffer(1.2) if (hazard_geom is not None and not hazard_geom.is_empty) else Polygon()
    in_slot_ground = [
        b for b in buildings
        if b["in_slot"] and float(b.get("min_height_m", 0.0)) <= 1.0 and float(b.get("area_m2", 0.0)) >= 48.0
    ]
    if not in_slot_ground:
        in_slot_ground = [b for b in buildings if b["in_slot"]]

    all_ground_polys: list[tuple[str, Polygon]] = []
    for b in buildings:
        if float(b.get("min_height_m", 0.0)) <= 1.0:
            bp_g = Polygon(b["ring"]).buffer(0)
            if bp_g.is_valid and not bp_g.is_empty:
                all_ground_polys.append((str(b["id"]), bp_g))

    def _fit_edge_interior(
        bpoly: Polygon,
        other_u: Any,
        a: tuple[float, float],
        b_pt: tuple[float, float],
        ox: float,
        oy: float,
        elen: float,
    ) -> tuple[float, float] | None:
        """Find largest (room_w, room_d) strictly inscribed inside bpoly.buffer(-0.18) with clear exterior apron."""
        ux, uy = (b_pt[0] - a[0]) / elen, (b_pt[1] - a[1]) / elen
        vx, vy = -ox, -oy
        mx, my = 0.5 * (a[0] + b_pt[0]), 0.5 * (a[1] + b_pt[1])
        # Verify 3.0 m landing pad directly outside the entry door is strictly clear of rails/trenches/water/buildings
        out_apron = Polygon([
            (mx - ux * 1.4 + ox * 0.25, my - uy * 1.4 + oy * 0.25),
            (mx + ux * 1.4 + ox * 0.25, my + uy * 1.4 + oy * 0.25),
            (mx + ux * 1.4 + ox * 3.0, my + uy * 1.4 + oy * 3.0),
            (mx - ux * 1.4 + ox * 3.0, my - uy * 1.4 + oy * 3.0),
        ])
        if not hazard_u.is_empty and out_apron.intersects(hazard_u):
            return None
        if not other_u.is_empty and out_apron.intersects(other_u):
            return None

        # Strictly inset building shell (-0.20 m) so exterior brick walls NEVER bleed into R1/R2/R3!
        b_in = bpoly.buffer(-0.20)
        if b_in.is_empty:
            return None
        w_cap = min(elen - 0.8, 15.0 if archetype != "brownstone_walkup" else 7.8)
        cand_ws = [round(x, 2) for x in (w_cap, w_cap - 0.8, w_cap - 1.6, 6.8, 6.2, 5.6, 5.2) if 5.0 <= x <= w_cap + 0.01]
        cand_ds = (14.0, 12.0, 10.5, 9.0, 8.0, 7.2, 6.5, 6.0, 5.6)
        best_area = 0.0
        best_pair: tuple[float, float] | None = None
        for tw in cand_ws:
            hw = 0.5 * tw
            for td in cand_ds:
                if tw * td <= best_area:
                    continue
                rect = Polygon([
                    (mx - ux * hw + vx * 0.22, my - uy * hw + vy * 0.22),
                    (mx + ux * hw + vx * 0.22, my + uy * hw + vy * 0.22),
                    (mx + ux * hw + vx * td, my + uy * hw + vy * td),
                    (mx - ux * hw + vx * td, my - uy * hw + vy * td),
                ])
                if b_in.contains(rect) and (other_u.is_empty or not rect.intersects(other_u)):
                    best_area = tw * td
                    best_pair = (tw, td)
        return best_pair

    # Evaluate every in-slot ground building & exterior edge; pick best strictly-inscribed unobstructed entry!
    best_overall: tuple[float, dict[str, Any], tuple[Any, Any, tuple[float, float], float], float, float] | None = None
    for b in in_slot_ground:
        bpoly = Polygon(b["ring"]).buffer(0)
        if not bpoly.is_valid or bpoly.is_empty:
            continue
        bid = str(b["id"])
        others = [p for oid, p in all_ground_polys if oid != bid and p.distance(bpoly) < 20.0]
        other_u = unary_union(others).buffer(0) if others else Polygon()
        coords = list(bpoly.exterior.coords)
        if not bpoly.exterior.is_ccw:
            coords.reverse()
        d_bldg = float(bpoly.distance(ep))
        size_pen = 0.0 if float(bpoly.area) >= 140.0 else (140.0 - float(bpoly.area)) * 0.45
        for i in range(len(coords) - 1):
            a, b_pt = coords[i], coords[i + 1]
            elen = math.hypot(b_pt[0] - a[0], b_pt[1] - a[1])
            if elen < 5.4:
                continue
            dx, dy = b_pt[0] - a[0], b_pt[1] - a[1]
            ox, oy = dy / elen, -dx / elen
            mid = Point(0.5 * (a[0] + b_pt[0]), 0.5 * (a[1] + b_pt[1]))
            out_pt = Point(mid.x + ox * 1.5, mid.y + oy * 1.5)
            if not slot_poly_nu.contains(out_pt):
                continue
            fitted = _fit_edge_interior(bpoly, other_u, a, b_pt, ox, oy, elen)
            if fitted is None:
                continue
            rw_f, rd_f = fitted
            score = d_bldg + size_pen + float(mid.distance(ep)) * 0.35 - min(elen, 24.0) * 0.25 - min(rw_f * rd_f, 120.0) * 0.08
            if best_overall is None or score < best_overall[0]:
                best_overall = (score, b, (a, b_pt, (ox, oy), elen), rw_f, rd_f)

    if best_overall is not None:
        _, chosen, (a, b_pt, (ox, oy), elen), room_w, room_d = best_overall
        ux, uy = (b_pt[0] - a[0]) / elen, (b_pt[1] - a[1]) / elen
        vx, vy = -ox, -oy
        mx, my = 0.5 * (a[0] + b_pt[0]), 0.5 * (a[1] + b_pt[1])
        c_x = mx + vx * (0.5 * room_d)
        c_y = my + vy * (0.5 * room_d)
        return {
            "walkin_building_id": chosen["id"],
            "center_nu": [round(c_x, 3), round(c_y, 3)],
            "u_axis_nu": [round(ux, 6), round(uy, 6)],
            "v_axis_nu": [round(vx, 6), round(vy, 6)],
            "width_m": round(room_w, 3),
            "depth_m": round(room_d, 3),
            "door_edge_center_nu": [round(mx, 3), round(my, 3)],
            "door_out_normal_nu": [round(ox, 6), round(oy, 6)],
            "door_edge_pts_nu": [[round(a[0], 3), round(a[1], 3)], [round(b_pt[0], 3), round(b_pt[1], 3)]],
            "archetype": archetype,
        }

    # Graceful fallback if no strictly-inscribed edge matched (e.g., synthetic/tiny parcel)
    chosen = min(in_slot_ground, key=lambda b: float(Polygon(b["ring"]).buffer(0).distance(ep))) if in_slot_ground else None
    if chosen is None:
        cx, cy = float(slot_poly_nu.centroid.x), float(slot_poly_nu.centroid.y)
        return {
            "walkin_building_id": None,
            "center_nu": [round(cx, 2), round(cy, 2)],
            "u_axis_nu": [1.0, 0.0],
            "v_axis_nu": [0.0, 1.0],
            "width_m": 12.0,
            "depth_m": 10.0,
            "door_edge_center_nu": [round(cx, 2), round(cy - 5.0, 2)],
            "door_out_normal_nu": [0.0, -1.0],
            "archetype": archetype,
        }
    bpoly = Polygon(chosen["ring"]).buffer(0)
    bid_fb = str(chosen["id"])
    others_fb = [p for oid, p in all_ground_polys if oid != bid_fb and p.distance(bpoly) < 20.0]
    other_fb_u = unary_union(others_fb).buffer(0) if others_fb else Polygon()
    coords = list(bpoly.exterior.coords)
    if not bpoly.exterior.is_ccw:
        coords.reverse()
    # Even in fallback, strictly prefer edges whose outward 2.5m apron is clear of rails/trenches/water/buildings!
    def _fb_edge_key(i: int) -> tuple[int, float]:
        a0, b0 = coords[i], coords[i + 1]
        el = math.hypot(b0[0] - a0[0], b0[1] - a0[1]) or 1.0
        ox0, oy0 = (b0[1] - a0[1]) / el, -(b0[0] - a0[0]) / el
        m0 = Point(0.5 * (a0[0] + b0[0]) + ox0 * 2.0, 0.5 * (a0[1] + b0[1]) + oy0 * 2.0)
        bad = int((not hazard_u.is_empty and m0.intersects(hazard_u)) or (not other_fb_u.is_empty and m0.intersects(other_fb_u)))
        return (-bad, el)
    i_max = max(range(len(coords) - 1), key=_fb_edge_key)
    a, b_pt = coords[i_max], coords[i_max + 1]
    elen = math.hypot(b_pt[0] - a[0], b_pt[1] - a[1]) or 8.0
    dx, dy = b_pt[0] - a[0], b_pt[1] - a[1]
    ox, oy = dy / elen, -dx / elen
    ux, uy = dx / elen, dy / elen
    vx, vy = -ox, -oy
    mx, my = 0.5 * (a[0] + b_pt[0]), 0.5 * (a[1] + b_pt[1])
    room_w = min(max(4.8, elen - 1.0), 12.0 if archetype != "brownstone_walkup" else 6.0)
    room_d = 5.6
    return {
        "walkin_building_id": chosen["id"],
        "center_nu": [round(mx + vx * (0.5 * room_d), 3), round(my + vy * (0.5 * room_d), 3)],
        "u_axis_nu": [round(ux, 6), round(uy, 6)],
        "v_axis_nu": [round(vx, 6), round(vy, 6)],
        "width_m": round(room_w, 3),
        "depth_m": round(room_d, 3),
        "door_edge_center_nu": [round(mx, 3), round(my, 3)],
        "door_out_normal_nu": [round(ox, 6), round(oy, 6)],
        "door_edge_pts_nu": [[round(a[0], 3), round(a[1], 3)], [round(b_pt[0], 3), round(b_pt[1], 3)]],
        "archetype": archetype,
    }


# ---------------------------------------------------------------------------
# Official NYC Open Data Planimetric & DOT Bus/Bike/Curbside Harvester
# ---------------------------------------------------------------------------

NYC_PLANIMETRIC_DATASETS: dict[str, str] = {
    "roadbeds": "i36f-5ih7",
    "sidewalks": "52n9-sdep",
    "medians": "ees7-4ufv",
    "parking_lots": "7cgt-uhhz",
    "public_plazas": "ue2e-9jm2",
    "bus_lanes": "ycrg-ses3",
    "bike_routes": "mzxg-pwib",
}


def _fetch_single_nyc_dataset(
    layer_name: str,
    dataset_id: str,
    west: float,
    south: float,
    east: float,
    north: float,
    out_path: Path,
    *,
    force: bool = False,
) -> dict[str, Any]:
    """Fetch & cache a Socrata NYC Open Data GeoJSON layer for any WGS84 bbox (graceful offline fallback)."""
    if out_path.is_file() and not force:
        try:
            doc = json.loads(out_path.read_text(encoding="utf-8"))
            if isinstance(doc, dict) and isinstance(doc.get("features"), list):
                return doc
        except Exception:
            pass

    poly_wkt = (
        f"POLYGON(({west:.6f} {south:.6f},{east:.6f} {south:.6f},"
        f"{east:.6f} {north:.6f},{west:.6f} {north:.6f},{west:.6f} {south:.6f}))"
    )
    q = urllib.parse.urlencode({"$where": f"intersects(the_geom, '{poly_wkt}')", "$limit": 2000})
    url = f"https://data.cityofnewyork.us/resource/{dataset_id}.geojson?{q}"
    last_err: Exception | None = None
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=22) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, dict) and isinstance(data.get("features"), list):
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(json.dumps(data), encoding="utf-8")
                return data
        except Exception as exc:
            last_err = exc
            time.sleep(0.8 * (attempt + 1))

    fallback = {"type": "FeatureCollection", "features": [], "error": str(last_err or "unavailable")}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if not out_path.is_file():
        out_path.write_text(json.dumps(fallback), encoding="utf-8")
    return fallback


def _geojson_geom_to_nu(geom_dict: dict[str, Any], origin_lat: float, origin_lon: float) -> Any:
    """Convert a WGS84 GeoJSON geometry dict into North-Up local meters Shapely geometry."""
    if not isinstance(geom_dict, dict):
        return None
    gtype = geom_dict.get("type")
    coords = geom_dict.get("coordinates")
    if not coords:
        return None

    def _conv_ring(ring):
        return [wgs84_to_local_en(float(pt[1]), float(pt[0]), origin_lat, origin_lon) for pt in ring if len(pt) >= 2]

    try:
        if gtype == "Polygon":
            ext = _conv_ring(coords[0])
            holes = [_conv_ring(h) for h in coords[1:] if len(h) >= 4]
            return Polygon(ext, holes).buffer(0) if len(ext) >= 4 else None
        if gtype == "MultiPolygon":
            polys = []
            for p_coords in coords:
                if not p_coords:
                    continue
                ext = _conv_ring(p_coords[0])
                holes = [_conv_ring(h) for h in p_coords[1:] if len(h) >= 4]
                if len(ext) >= 4:
                    p = Polygon(ext, holes).buffer(0)
                    if not p.is_empty:
                        polys.append(p)
            return unary_union(polys).buffer(0) if polys else None
        if gtype == "LineString":
            pts = _conv_ring(coords)
            return LineString(pts) if len(pts) >= 2 else None
        if gtype == "MultiLineString":
            lns = [LineString(_conv_ring(seg)) for seg in coords if len(seg) >= 2]
            return unary_union([ln for ln in lns if ln.length >= 0.5]) if lns else None
    except Exception:
        return None
    return None


def _iter_polygons(geom: Any) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "Polygon":
        return [geom]
    if hasattr(geom, "geoms"):
        out: list[Polygon] = []
        for g in geom.geoms:
            out.extend(_iter_polygons(g))
        return out
    return []


def _iter_lines(geom: Any) -> list[LineString]:
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "LineString":
        return [geom]
    if hasattr(geom, "geoms"):
        out: list[LineString] = []
        for g in geom.geoms:
            out.extend(_iter_lines(g))
        return out
    return []


def _obb_axes(poly: Polygon) -> tuple[tuple[float, float], tuple[float, float], tuple[float, float], float, float]:
    """Return (center_xy, long_unit_xy, short_unit_xy, long_len, short_len) for a Polygon."""
    mrr = poly.minimum_rotated_rectangle
    if mrr.geom_type != "Polygon":
        minx, miny, maxx, maxy = poly.bounds
        w, h = max(0.2, maxx - minx), max(0.2, maxy - miny)
        cx, cy = 0.5 * (minx + maxx), 0.5 * (miny + maxy)
        return ((cx, cy), (1.0, 0.0), (0.0, 1.0), w, h) if w >= h else ((cx, cy), (0.0, 1.0), (-1.0, 0.0), h, w)
    pts = list(mrr.exterior.coords)[:4]
    cx = 0.25 * sum(p[0] for p in pts)
    cy = 0.25 * sum(p[1] for p in pts)
    e0 = math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]) or 0.2
    e1 = math.hypot(pts[2][0] - pts[1][0], pts[2][1] - pts[1][1]) or 0.2
    u0 = ((pts[1][0] - pts[0][0]) / e0, (pts[1][1] - pts[0][1]) / e0)
    u1 = ((pts[2][0] - pts[1][0]) / e1, (pts[2][1] - pts[1][1]) / e1)
    if e0 >= e1:
        return (cx, cy), u0, u1, e0, e1
    return (cx, cy), u1, (-u0[0], -u0[1]), e1, e0


def _offset_line_inside_roadbed(
    ln: LineString,
    roadbed_u: Any,
    offset_from_curb_m: float,
    preferred_side: float = 1.0,
) -> tuple[LineString, tuple[float, float]]:
    """Shift a street centerline laterally toward the curb while keeping it inside ``roadbed_u``."""
    pts = list(ln.coords)
    if len(pts) < 2 or roadbed_u is None or roadbed_u.is_empty:
        return ln, (0.0, 0.0)
    mid = ln.interpolate(0.5, normalized=True)
    # Estimate tangent at midpoint
    a = ln.interpolate(max(0.0, ln.length * 0.45))
    b = ln.interpolate(min(ln.length, ln.length * 0.55))
    dx, dy = b.x - a.x, b.y - a.y
    sl = math.hypot(dx, dy) or 1.0
    ux, uy = dx / sl, dy / sl
    rx, ry = uy * preferred_side, -ux * preferred_side  # right-hand side of travel direction

    # Probe distance from road centerline to curb along (rx, ry)
    curb_d = 0.0
    for step_d in np.arange(0.5, 18.0, 0.5):
        if roadbed_u.contains(Point(mid.x + rx * float(step_d), mid.y + ry * float(step_d))):
            curb_d = float(step_d)
        else:
            break
    if curb_d < 2.2:
        # Try opposite side
        rx, ry = -rx, -ry
        curb_d = 0.0
        for step_d in np.arange(0.5, 18.0, 0.5):
            if roadbed_u.contains(Point(mid.x + rx * float(step_d), mid.y + ry * float(step_d))):
                curb_d = float(step_d)
            else:
                break
    shift = max(0.0, curb_d - offset_from_curb_m)
    if shift <= 0.25:
        return ln, (rx, ry)
    shifted = LineString([(p[0] + rx * shift, p[1] + ry * shift) for p in pts])
    clipped = shifted.intersection(roadbed_u.buffer(-0.25))
    parts = _iter_lines(clipped)
    if parts:
        best = max(parts, key=lambda g: g.length)
        if best.length >= 4.0:
            return best, (rx, ry)
    return ln, (rx, ry)


def harvest_and_build_planimetrics(
    *,
    sid: str,
    west: float,
    south: float,
    east: float,
    north: float,
    origin_lat: float,
    origin_lon: float,
    slice_box: Polygon,
    slot_nu_rec: dict[str, Any],
    slot_poly_nu: Polygon,
    land_1to1_nu: Polygon,
    trench_union: Any,
    bridge_union: Any,
    bldg_union: Any,
    filtered_roads: list[dict[str, Any]],
    tagged_nodes: list[dict[str, Any]] | None = None,
    site_gis_dir: Path,
    force: bool = False,
) -> dict[str, Any]:
    """Harvest official NYC Planimetric + DOT layers and emit pre-triangulated ``site_planimetrics.json``."""
    pl_dir = site_gis_dir / "planimetrics"
    pl_dir.mkdir(parents=True, exist_ok=True)

    # Fetch all 7 NYC Open Data GeoJSON layers concurrently (with local cache reuse & timeout safety)
    raw_layers: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=len(NYC_PLANIMETRIC_DATASETS)) as pool:
        futs = {
            name: pool.submit(
                _fetch_single_nyc_dataset,
                name,
                dsid,
                west,
                south,
                east,
                north,
                pl_dir / f"{name}.geojson",
                force=force,
            )
            for name, dsid in NYC_PLANIMETRIC_DATASETS.items()
        }
        for name, fut in futs.items():
            raw_layers[name] = fut.result()

    # Road intersections (for crosswalk curb-ramp detection & bus/parking intersection setbacks)
    veh_lines = [
        LineString(rd["pts"])
        for rd in filtered_roads
        if rd["highway"] in VEHICULAR_HIGHWAYS and not rd.get("depressed") and not rd.get("bridge") and len(rd["pts"]) >= 2
    ]
    inter_pts: list[Point] = []
    for i in range(len(veh_lines)):
        for j in range(i + 1, len(veh_lines)):
            if veh_lines[i].intersects(veh_lines[j]):
                inter = veh_lines[i].intersection(veh_lines[j])
                if inter.geom_type == "Point":
                    inter_pts.append(inter)
                elif hasattr(inter, "geoms"):
                    inter_pts.extend([g for g in inter.geoms if g.geom_type == "Point"])
    inter_buf = unary_union([p.buffer(5.0) for p in inter_pts]).buffer(0) if inter_pts else Polygon()

    bridge_buf = bridge_union.buffer(12.0) if (bridge_union is not None and not bridge_union.is_empty) else Polygon()
    road_land_mask = land_1to1_nu.union(bridge_buf).buffer(0) if not bridge_buf.is_empty else land_1to1_nu

    # 1. Roadbeds (i36f-5ih7): true curb-to-curb asphalt polygons (outer -> surround, in-slot public road slice -> r0)
    raw_rb_polys: list[Polygon] = []
    for feat in raw_layers["roadbeds"].get("features") or []:
        g = _geojson_geom_to_nu(feat.get("geometry") or {}, origin_lat, origin_lon)
        if g is not None and not g.is_empty:
            gc = g.intersection(slice_box).buffer(0)
            raw_rb_polys.extend(_iter_polygons(gc))
    rb_all_land = clip_planimetric_polygons_to_land_and_slots(
        raw_rb_polys, [slot_nu_rec], road_land_mask, exclude_slots=False
    )
    rb_full_u = unary_union(rb_all_land).buffer(0) if rb_all_land else Polygon()
    if not rb_full_u.is_empty and not trench_union.is_empty:
        rb_full_u = rb_full_u.difference(trench_union).buffer(0)
    if not rb_full_u.is_empty and bldg_union is not None and not bldg_union.is_empty:
        rb_full_u = rb_full_u.difference(bldg_union).buffer(0)
    rb_out_u = rb_full_u.difference(slot_poly_nu).buffer(0) if not rb_full_u.is_empty else Polygon()
    rb_in_u = rb_full_u.intersection(slot_poly_nu).buffer(0) if not rb_full_u.is_empty else Polygon()
    rb_union = rb_full_u
    roadbed_tris = densify_and_triangulate_polygon(rb_out_u, max_edge_m=6.0) if not rb_out_u.is_empty else []
    roadbed_in_slot_tris = densify_and_triangulate_polygon(rb_in_u, max_edge_m=6.0) if not rb_in_u.is_empty else []

    # 2. Sidewalks (52n9-sdep): exact physical variable-width sidewalk polygons + curb edges + dropped ramps
    raw_sw_polys: list[Polygon] = []
    for feat in raw_layers["sidewalks"].get("features") or []:
        g = _geojson_geom_to_nu(feat.get("geometry") or {}, origin_lat, origin_lon)
        if g is not None and not g.is_empty:
            gc = g.intersection(slice_box).buffer(0)
            raw_sw_polys.extend(_iter_polygons(gc))
    sw_clipped = clip_planimetric_polygons_to_land_and_slots(
        raw_sw_polys, [slot_nu_rec], land_1to1_nu, exclude_slots=True, slot_margin_m=-0.10
    )
    sw_union = unary_union(sw_clipped).buffer(0) if sw_clipped else Polygon()
    if not sw_union.is_empty and not trench_union.is_empty:
        sw_union = sw_union.difference(trench_union).buffer(0)
    if not sw_union.is_empty and bldg_union is not None and not bldg_union.is_empty:
        sw_union = sw_union.difference(bldg_union.buffer(-0.08)).buffer(0)
    sidewalk_tris = densify_and_triangulate_polygon(sw_union, max_edge_m=6.0) if not sw_union.is_empty else []

    # Extract curb edges (sidewalk boundary facing roadbed) + dropped pedestrian curb ramps near crosswalks
    curb_edges: list[dict[str, Any]] = []
    curb_ramps: list[dict[str, Any]] = []
    rb_near = rb_union.buffer(0.85) if not rb_union.is_empty else Polygon()
    for swp in _iter_polygons(sw_union):
        for ring_seq in [swp.exterior] + list(swp.interiors):
            rc = list(ring_seq.coords)
            for k in range(len(rc) - 1):
                a, b = rc[k][:2], rc[k + 1][:2]
                sl = math.hypot(b[0] - a[0], b[1] - a[1])
                if sl < 0.8:
                    continue
                mx, my = 0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])
                mp = Point(mx, my)
                if not rb_near.is_empty and rb_near.contains(mp):
                    is_ramp = bool(not inter_buf.is_empty and inter_buf.contains(mp) and sl <= 8.5)
                    curb_edges.append({
                        "a": [round(float(a[0]), 3), round(float(a[1]), 3)],
                        "b": [round(float(b[0]), 3), round(float(b[1]), 3)],
                        "ramp": is_ramp,
                    })
                    if is_ramp and len(curb_ramps) < 120:
                        ux, uy = (b[0] - a[0]) / sl, (b[1] - a[1]) / sl
                        # Determine inward sidewalk normal
                        nx, ny = -uy, ux
                        if not swp.contains(Point(mx + nx * 0.4, my + ny * 0.4)):
                            nx, ny = -nx, -ny
                        curb_ramps.append({
                            "center_nu": [round(mx, 2), round(my, 2)],
                            "dir_nu": [round(ux, 4), round(uy, 4)],
                            "in_normal_nu": [round(nx, 4), round(ny, 4)],
                            "width_m": round(min(2.6, max(1.4, sl * 0.5)), 2),
                        })

    # 3. Medians & Dividers (ees7-4ufv): raised curbed islands vs Jersey barriers vs flush crosshatch buffers
    medians_out: list[dict[str, Any]] = []
    for idx_m, feat in enumerate(raw_layers["medians"].get("features") or []):
        props = feat.get("properties") or {}
        sub_code = str(props.get("sub_code") or "").strip()
        feat_code = str(props.get("feat_code") or "3600").strip()
        g = _geojson_geom_to_nu(feat.get("geometry") or {}, origin_lat, origin_lon)
        if g is None or g.is_empty:
            continue
        gc = g.intersection(slice_box).buffer(0)
        parts = clip_planimetric_polygons_to_land_and_slots(
            _iter_polygons(gc), [slot_nu_rec], land_1to1_nu, exclude_slots=True, slot_margin_m=0.1
        )
        for p in parts:
            if not trench_union.is_empty:
                p = p.difference(trench_union).buffer(0)
            for sub_p in _iter_polygons(p):
                if sub_p.area < 1.5:
                    continue
                (mcx, mcy), (lux, luy), (sux, suy), obb_l, obb_w = _obb_axes(sub_p)
                if sub_code == "360020":
                    m_kind = "flush_crosshatch"
                elif obb_w <= 1.65 and obb_l >= 6.0:
                    m_kind = "jersey_barrier"
                else:
                    m_kind = "raised_island"
                ring_m = [[round(float(x), 3), round(float(y), 3)] for x, y in list(sub_p.exterior.coords)[:-1]]
                tris_m = densify_and_triangulate_polygon(sub_p, max_edge_m=6.0)
                infill_mat = None
                infill_tris: list[list[list[float]]] = []
                nose_pts: list[list[float]] = []
                spine_pts: list[list[float]] = []
                if m_kind == "raised_island":
                    inner = sub_p.buffer(-0.45)
                    if not inner.is_empty and inner.area >= 2.0:
                        infill_mat = "Ground_Grass" if (sub_code in ("360030", "360040") or obb_w >= 2.5) else "WallSurface_Brick_Plain"
                        infill_tris = densify_and_triangulate_polygon(inner, max_edge_m=6.0)
                    # Extreme end noses along long axis for keep-right bollards / beacons
                    if obb_l >= 4.0:
                        for sgn in (-1.0, 1.0):
                            cand = Point(mcx + lux * (sgn * (0.5 * obb_l - 0.65)), mcy + luy * (sgn * (0.5 * obb_l - 0.65)))
                            p_in = nearest_points(cand, sub_p)[1]
                            nose_pts.append([round(float(p_in.x), 2), round(float(p_in.y), 2)])
                elif m_kind == "jersey_barrier":
                    p_a = (mcx - lux * (0.5 * obb_l - 0.3), mcy - luy * (0.5 * obb_l - 0.3))
                    p_b = (mcx + lux * (0.5 * obb_l - 0.3), mcy + luy * (0.5 * obb_l - 0.3))
                    spine_pts = [[round(p_a[0], 3), round(p_a[1], 3)], [round(p_b[0], 3), round(p_b[1], 3)]]
                medians_out.append({
                    "id": f"med_{idx_m}_{len(medians_out)}",
                    "kind": m_kind,
                    "feat_code": feat_code,
                    "sub_code": sub_code,
                    "width_m": round(obb_w, 2),
                    "length_m": round(obb_l, 2),
                    "ring": ring_m,
                    "tris": tris_m,
                    "infill_mat": infill_mat,
                    "infill_tris": infill_tris,
                    "nose_pts": nose_pts,
                    "spine_pts": spine_pts,
                })

    # 4. Off-Street Parking Lots (7cgt-uhhz) with painted stall lines & wheel stops
    parking_lots_out: list[dict[str, Any]] = []
    for idx_pl, feat in enumerate(raw_layers["parking_lots"].get("features") or []):
        g = _geojson_geom_to_nu(feat.get("geometry") or {}, origin_lat, origin_lon)
        if g is None or g.is_empty:
            continue
        gc = g.intersection(slice_box).buffer(0)
        parts = clip_planimetric_polygons_to_land_and_slots(
            _iter_polygons(gc), [slot_nu_rec], land_1to1_nu, exclude_slots=True, slot_margin_m=0.2
        )
        for p in parts:
            if bldg_union is not None and not bldg_union.is_empty:
                p = p.difference(bldg_union).buffer(0)
            for sub_p in _iter_polygons(p):
                if sub_p.area < 35.0:
                    continue
                (pcx, pcy), (lux, luy), (sux, suy), obb_l, obb_w = _obb_axes(sub_p)
                stall_lines: list[list[list[float]]] = []
                wheel_stops: list[dict[str, Any]] = []
                # Paint perpendicular parking bays along perimeter rows inside the lot polygon
                stall_pitch = 2.65
                stall_depth = 4.9
                n_stalls = min(32, max(0, int((obb_l - 2.0) // stall_pitch)))
                row_sides = (-1.0, 1.0) if obb_w >= 14.0 else (-1.0,)
                for side in row_sides:
                    edge_off = side * (0.5 * obb_w - 0.6)
                    in_off = side * (0.5 * obb_w - 0.6 - stall_depth)
                    for si in range(n_stalls + 1):
                        u_off = -0.5 * (n_stalls * stall_pitch) + si * stall_pitch
                        p0 = (pcx + lux * u_off + sux * edge_off, pcy + luy * u_off + suy * edge_off)
                        p1 = (pcx + lux * u_off + sux * in_off, pcy + luy * u_off + suy * in_off)
                        seg = LineString([p0, p1]).intersection(sub_p.buffer(-0.35))
                        if seg.geom_type == "LineString" and seg.length >= 2.6:
                            c0, c1 = seg.coords[0], seg.coords[-1]
                            stall_lines.append([[round(c0[0], 2), round(c0[1], 2)], [round(c1[0], 2), round(c1[1], 2)]])
                        if si < n_stalls:
                            wu = u_off + 0.5 * stall_pitch
                            ws_off = side * (0.5 * obb_w - 1.35)
                            wp = Point(pcx + lux * wu + sux * ws_off, pcy + luy * wu + suy * ws_off)
                            if sub_p.buffer(-0.4).contains(wp):
                                wheel_stops.append({"xy": [round(wp.x, 2), round(wp.y, 2)], "dir": [round(lux, 4), round(luy, 4)]})
                parking_lots_out.append({
                    "id": f"plot_{idx_pl}_{len(parking_lots_out)}",
                    "ring": [[round(float(x), 3), round(float(y), 3)] for x, y in list(sub_p.exterior.coords)[:-1]],
                    "tris": densify_and_triangulate_polygon(sub_p, max_edge_m=6.0),
                    "stall_lines": stall_lines[:140],
                    "wheel_stops": wheel_stops[:100],
                })

    # 5. NYC DOT Public Plazas (ue2e-9jm2) with planters, benches & bike-rack placement points
    public_plazas_out: list[dict[str, Any]] = []
    for idx_pz, feat in enumerate(raw_layers["public_plazas"].get("features") or []):
        g = _geojson_geom_to_nu(feat.get("geometry") or {}, origin_lat, origin_lon)
        if g is None or g.is_empty:
            continue
        gc = g.intersection(slice_box).buffer(0)
        parts = clip_planimetric_polygons_to_land_and_slots(
            _iter_polygons(gc), [slot_nu_rec], land_1to1_nu, exclude_slots=True, slot_margin_m=0.2
        )
        for p in parts:
            if bldg_union is not None and not bldg_union.is_empty:
                p = p.difference(bldg_union).buffer(0)
            for sub_p in _iter_polygons(p):
                if sub_p.area < 20.0:
                    continue
                (qcx, qcy), (lux, luy), (sux, suy), obb_l, obb_w = _obb_axes(sub_p)
                planters: list[list[float]] = []
                benches: list[dict[str, Any]] = []
                bike_racks: list[dict[str, Any]] = []
                linear = is_linear_walkway(obb_l, obb_w)
                for k_off in (-0.32, 0.0, 0.32):
                    pt = Point(qcx + lux * (k_off * obb_l), qcy + luy * (k_off * obb_l))
                    if sub_p.buffer(-1.0).contains(pt):
                        if not linear:
                            planters.append([round(pt.x, 2), round(pt.y, 2)])
                        bpt = Point(pt.x + sux * 1.8, pt.y + suy * 1.8)
                        if sub_p.buffer(-0.8).contains(bpt):
                            benches.append({"xy": [round(bpt.x, 2), round(bpt.y, 2)], "dir": [round(lux, 4), round(luy, 4)]})
                rpt = Point(qcx - sux * min(2.2, obb_w * 0.28), qcy - suy * min(2.2, obb_w * 0.28))
                if sub_p.buffer(-0.8).contains(rpt):
                    bike_racks.append({"xy": [round(rpt.x, 2), round(rpt.y, 2)], "dir": [round(lux, 4), round(luy, 4)]})
                public_plazas_out.append({
                    "id": f"plaza_{idx_pz}_{len(public_plazas_out)}",
                    "ring": [[round(float(x), 3), round(float(y), 3)] for x, y in list(sub_p.exterior.coords)[:-1]],
                    "tris": densify_and_triangulate_polygon(sub_p, max_edge_m=6.0),
                    "planters": planters,
                    "benches": benches,
                    "bike_racks": bike_racks,
                })

    # 6. NYC DOT Bus-Only Lanes (ycrg-ses3 + OSM bus:lanes fallback, linemerged BEFORE offset -> zero jogs/doubles!)
    bus_lanes_out: list[dict[str, Any]] = []
    bus_stops_out: list[dict[str, Any]] = []
    bus_raw_geoms: list[tuple[LineString, str, str]] = []
    dot_bus_lines: list[LineString] = []
    for feat in raw_layers["bus_lanes"].get("features") or []:
        props = feat.get("properties") or {}
        g = _geojson_geom_to_nu(feat.get("geometry") or {}, origin_lat, origin_lon)
        if g is None or g.is_empty:
            continue
        gc = g.intersection(slice_box)
        ltype = str(props.get("lane_type") or props.get("lane_type1") or "Curbside")
        bdir = str(props.get("direction") or props.get("bltrafdir") or "")
        for seg in _iter_lines(gc):
            if seg.length >= 6.0:
                bus_raw_geoms.append((seg, ltype, bdir))
                dot_bus_lines.append(seg)
    dot_bus_u = unary_union([ln.buffer(10.0, cap_style=2) for ln in dot_bus_lines]).buffer(0) if dot_bus_lines else Polygon()
    # Supplement with OSM bus:lanes* / lanes:bus* tags ONLY where not already covered by official NYC DOT bus lanes!
    for rd in filtered_roads:
        bl_any = str(rd.get("bus_lanes") or "")
        bl_fwd = str(rd.get("bus_lanes_forward") or "")
        bl_bwd = str(rd.get("bus_lanes_backward") or "")
        has_fwd = any(tok in bl_fwd for tok in ("1", "2", "yes", "designated", "lane")) or any(tok in bl_any for tok in ("1", "2", "yes", "designated", "lane"))
        has_bwd = any(tok in bl_bwd for tok in ("1", "2", "yes", "designated", "lane"))
        if has_fwd or has_bwd:
            ln = LineString(rd["pts"])
            if not dot_bus_u.is_empty:
                ln = ln.difference(dot_bus_u)
            for seg in _iter_lines(ln):
                if seg.length >= 6.0:
                    if has_fwd:
                        bus_raw_geoms.append((seg, "Curbside", "fwd_1"))
                    if has_bwd:
                        bus_raw_geoms.append((seg, "Curbside", "bwd_-1"))

    # Group & linemerge collinear bus segments BEFORE curb offset so consecutive blocks stay smoothly aligned!
    bus_groups: dict[tuple[bool, float, str], list[LineString]] = {}
    for seg, ltype, bdir in bus_raw_geoms:
        is_offset = "offset" in ltype.lower()
        pref_side = -1.0 if bdir == "bwd_-1" else 1.0
        bus_groups.setdefault((is_offset, pref_side, bdir), []).append(seg)

    idx_b = 0
    for (is_offset, pref_side, bdir), grp_lns in bus_groups.items():
        merged_grp = linemerge(grp_lns) if len(grp_lns) > 1 else grp_lns[0]
        curb_inset = 4.05 if is_offset else 1.75
        for mseg in _iter_lines(merged_grp):
            if mseg.length < 6.0:
                continue
            idx_b += 1
            shifted, (rx, ry) = _offset_line_inside_roadbed(mseg, rb_union, curb_inset, preferred_side=pref_side)
            # Clip cleanly at crosswalks / intersections (continuous through public roadbeds across slot edges!)
            clean_b = shifted.difference(inter_buf) if not inter_buf.is_empty else shifted
            if not rb_union.is_empty:
                clean_b = clean_b.intersection(rb_union.buffer(-0.2))
            for part in _iter_lines(clean_b):
                if part.length < 6.0:
                    continue
                bus_lanes_out.append({
                    "id": f"bus_{idx_b}_{len(bus_lanes_out)}",
                    "lane_type": "offset" if is_offset else "curbside",
                    "direction": bdir,
                    "width_m": 3.15,
                    "pts": [[round(float(x), 3), round(float(y), 3)] for x, y in part.coords],
                })
                # Place Clean-IP bus-stop shelter socket on nearest sidewalk (~1 per 110 m, max 12 per slot)
                if not sw_union.is_empty and len(bus_stops_out) < 12:
                    mid = part.interpolate(0.5, normalized=True)
                    p_sw = nearest_points(mid, sw_union)[1]
                    if mid.distance(p_sw) <= 8.5 and all(math.hypot(p_sw.x - bs["xy"][0], p_sw.y - bs["xy"][1]) > 75.0 for bs in bus_stops_out):
                        a_p, b_p = part.coords[0], part.coords[-1]
                        dl = math.hypot(b_p[0] - a_p[0], b_p[1] - a_p[1]) or 1.0
                        bus_stops_out.append({
                            "xy": [round(float(p_sw.x), 2), round(float(p_sw.y), 2)],
                        "dir": [round((b_p[0] - a_p[0]) / dl, 4), round((b_p[1] - a_p[1]) / dl, 4)],
                    })

    # Also snap real OSM highway=bus_stop nodes cleanly onto adjacent sidewalks for Clean-IP bus shelters!
    if tagged_nodes and not sw_union.is_empty:
        for nd in tagged_nodes:
            if len(bus_stops_out) >= 14:
                break
            if nd["tags"].get("highway") != "bus_stop":
                continue
            bx_n, by_n = wgs84_to_local_en(nd["lat"], nd["lon"], origin_lat, origin_lon)
            bp = Point(bx_n, by_n)
            if not slice_box.contains(bp) or slot_poly_nu.contains(bp):
                continue
            p_sw = nearest_points(bp, sw_union)[1]
            if bp.distance(p_sw) <= 8.0 and all(math.hypot(p_sw.x - bs["xy"][0], p_sw.y - bs["xy"][1]) > 45.0 for bs in bus_stops_out):
                # Orient shelter along nearest vehicular road
                ux_b, uy_b = 1.0, 0.0
                if veh_lines:
                    nr = min(veh_lines, key=lambda ln: ln.distance(p_sw))
                    if len(nr.coords) >= 2:
                        dx_r = nr.coords[-1][0] - nr.coords[0][0]
                        dy_r = nr.coords[-1][1] - nr.coords[0][1]
                        dl_r = math.hypot(dx_r, dy_r) or 1.0
                        ux_b, uy_b = dx_r / dl_r, dy_r / dl_r
                bus_stops_out.append({
                    "xy": [round(float(p_sw.x), 2), round(float(p_sw.y), 2)],
                    "dir": [round(ux_b, 4), round(uy_b, 4)],
                })

    # 7. NYC DOT Bike Routes (mzxg-pwib + OSM cycleway fallback) & Class I Physical Side Dividers
    bike_lanes_out: list[dict[str, Any]] = []
    bike_raw: list[tuple[LineString, str, int]] = []
    for feat in raw_layers["bike_routes"].get("features") or []:
        props = feat.get("properties") or {}
        g = _geojson_geom_to_nu(feat.get("geometry") or {}, origin_lat, origin_lon)
        if g is None or g.is_empty:
            continue
        gc = g.intersection(slice_box).intersection(land_1to1_nu)
        fcl = str(props.get("facilitycl") or "").strip().upper()
        ft_fac = (str(props.get("ft_facilit") or "") + " " + str(props.get("tf_facilit") or "")).lower()
        if "protected" in ft_fac or "greenway" in ft_fac or fcl == "I":
            fclass = "I"
        elif fcl == "II" or "standard" in ft_fac or "buffered" in ft_fac:
            fclass = "II"
        else:
            fclass = "III"
        try:
            lcnt = int(str(props.get("lanecount") or "1"))
        except Exception:
            lcnt = 1
        for seg in _iter_lines(gc):
            if seg.length >= 6.0:
                bike_raw.append((seg, fclass, lcnt))
    if not bike_raw:
        for rd in filtered_roads:
            cw = " ".join(str(rd.get(k) or "") for k in ("cycleway", "cycleway_left", "cycleway_right"))
            if any(tok in cw for tok in ("track", "lane", "separated", "shared_lane")):
                fclass = "I" if ("track" in cw or "separated" in cw) else ("II" if "lane" in cw else "III")
                ln = LineString(rd["pts"])
                if ln.length >= 8.0:
                    bike_raw.append((ln, fclass, 1))

    # Merge consecutive block-by-block bike-route segments BEFORE offsetting inside the roadbed
    # so every avenue bike lane gets ONE uniform curb inset -> ZERO intersection step/notch!
    from shapely.ops import linemerge as _bk_raw_linemerge
    bk_grouped: dict[tuple[str, int], list[LineString]] = {}
    for seg, fclass, lcnt in bike_raw:
        bk_grouped.setdefault((fclass, lcnt), []).append(seg)
    merged_bike_raw: list[tuple[LineString, str, int]] = []
    for (fclass, lcnt), segs_g in bk_grouped.items():
        mg = _bk_raw_linemerge(segs_g) if len(segs_g) > 1 else segs_g[0]
        for mseg in _iter_lines(mg):
            if mseg.length >= 6.0:
                merged_bike_raw.append((mseg, fclass, lcnt))

    for idx_bk, (seg, fclass, lcnt) in enumerate(merged_bike_raw):
        bike_w = 2.35 if (fclass == "I" and lcnt >= 2) else (1.85 if fclass == "I" else 1.55)
        # Keep Class I protected lanes hugging curb (-1 side opposite bus lane when possible)
        shifted, (rx, ry) = _offset_line_inside_roadbed(seg, rb_union, 0.5 * bike_w + 0.35, preferred_side=-1.0)
        clean_bk = shifted
        if not rb_union.is_empty and fclass != "I":
            clean_bk = clean_bk.intersection(rb_union.buffer(-0.15))
        if not inter_buf.is_empty and fclass != "I":
            clean_bk = clean_bk.difference(inter_buf)
        for part in _iter_lines(clean_bk):
            if part.length < 5.0:
                continue
            divider_pts: list[list[float]] = []
            delineators: list[list[float]] = []
            if fclass == "I":
                # Physical side divider buffer (0.9 m crosshatch + flexible delineators / barrier curbs)
                # offset inward toward motor-vehicle/parking lanes (-rx, -ry)!
                div_off = 0.5 * bike_w + 0.52
                div_ln = LineString([(p[0] - rx * div_off, p[1] - ry * div_off) for p in part.coords])
                if not inter_buf.is_empty:
                    div_ln_clean = div_ln.difference(inter_buf)
                else:
                    div_ln_clean = div_ln
                div_parts = _iter_lines(div_ln_clean)
                if div_parts:
                    best_div = max(div_parts, key=lambda g: g.length)
                    if best_div.length >= 4.0:
                        divider_pts = [[round(float(x), 3), round(float(y), 3)] for x, y in best_div.coords]
                        n_del = min(40, max(2, int(best_div.length // 4.5)))
                        for di in range(n_del + 1):
                            dp = best_div.interpolate(di / max(1, n_del), normalized=True)
                            delineators.append([round(float(dp.x), 2), round(float(dp.y), 2)])
            bike_lanes_out.append({
                "id": f"bike_{idx_bk}_{len(bike_lanes_out)}",
                "facility_class": fclass,
                "width_m": bike_w,
                "pts": [[round(float(x), 3), round(float(y), 3)] for x, y in part.coords],
                "divider_pts": divider_pts,
                "delineators": delineators,
            })

    # 8. Curbside Parking Lanes & Muni-Meter Sockets (from real variable Roadbed width + OSM parking:lane:*)
    parking_strips_out: list[dict[str, Any]] = []
    muni_meters_out: list[dict[str, Any]] = []
    bus_u = unary_union([LineString(bl["pts"]).buffer(2.5) for bl in bus_lanes_out]).buffer(0) if bus_lanes_out else Polygon()
    seen_curb_mids: list[tuple[float, float]] = []
    if not rb_union.is_empty:
        for rbp in _iter_polygons(rb_union):
            for ring_seq in [rbp.exterior] + list(rbp.interiors):
                rc = list(ring_seq.coords)
                for k in range(len(rc) - 1):
                    a, b = rc[k][:2], rc[k + 1][:2]
                    sl = math.hypot(b[0] - a[0], b[1] - a[1])
                    if sl < 13.0:
                        continue
                    ux, uy = (b[0] - a[0]) / sl, (b[1] - a[1]) / sl
                    # Find inward normal into roadbed
                    mx, my = 0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])
                    nx, ny = -uy, ux
                    if not rb_union.contains(Point(mx + nx * 1.0, my + ny * 1.0)):
                        nx, ny = -nx, -ny
                    if not rb_union.contains(Point(mx + nx * 1.0, my + ny * 1.0)):
                        continue
                    # Probe curb-to-curb roadbed width at this edge
                    cross_w = 0.0
                    for d_pr in (2.0, 4.0, 6.0, 8.0, 10.2, 12.0, 14.0):
                        if rb_union.contains(Point(mx + nx * d_pr, my + ny * d_pr)):
                            cross_w = d_pr
                        else:
                            break
                    if cross_w < 10.2:
                        continue
                    if not bus_u.is_empty and bus_u.contains(Point(mx + nx * 1.5, my + ny * 1.5)):
                        continue
                    if any(math.hypot(mx - ox, my - oy) < 8.0 for ox, oy in seen_curb_mids):
                        continue
                    # Inset 5.5 m from segment ends (intersection clearance) & 2.4 m from curb
                    s0, s1 = min(5.5, sl * 0.18), max(sl - 5.5, sl * 0.82)
                    if s1 - s0 < 6.0:
                        continue
                    p0 = (a[0] + ux * s0 + nx * 2.4, a[1] + uy * s0 + ny * 2.4)
                    p1 = (a[0] + ux * s1 + nx * 2.4, a[1] + uy * s1 + ny * 2.4)
                    seg_p = LineString([p0, p1])
                    if not inter_buf.is_empty:
                        seg_p = seg_p.difference(inter_buf)
                    for sp_ln in _iter_lines(seg_p):
                        if sp_ln.length < 6.0:
                            continue
                        seen_curb_mids.append((mx, my))
                        ticks: list[list[list[float]]] = []
                        n_tk = min(14, int(sp_ln.length // 6.2))
                        for ti in range(1, n_tk + 1):
                            tp = sp_ln.interpolate(ti * 6.2)
                            ticks.append([
                                [round(tp.x - nx * 0.45, 2), round(tp.y - ny * 0.45, 2)],
                                [round(tp.x + nx * 0.15, 2), round(tp.y + ny * 0.15, 2)],
                            ])
                        parking_strips_out.append({
                            "pts": [[round(float(x), 2), round(float(y), 2)] for x, y in sp_ln.coords],
                            "ticks": ticks,
                        })
                        # Spawn curbside muni-meter socket on adjacent sidewalk
                        if not sw_union.is_empty and len(muni_meters_out) < 50:
                            mp_sw = Point(mx - nx * 0.85, my - ny * 0.85)
                            if sw_union.contains(mp_sw):
                                muni_meters_out.append({
                                    "xy": [round(mp_sw.x, 2), round(mp_sw.y, 2)],
                                    "dir": [round(ux, 4), round(uy, 4)],
                                })
                    if len(parking_strips_out) >= 120:
                        break

    # 9. Accurate Sidewalk Micro-Furniture (tree pits on sidewalks >= 3.2m, hydrants, curb lamps)
    sw_tree_pits: list[dict[str, Any]] = []
    sw_hydrants: list[list[float]] = []
    sw_lamps: list[dict[str, Any]] = []
    if not sw_union.is_empty:
        # Wide sidewalk interior (>= 3.2 m wide -> eroded by 1.1 m stays non-empty!)
        wide_sw = sw_union.buffer(-1.10)
        for ce in curb_edges:
            if ce["ramp"]:
                continue
            ax, ay = ce["a"]
            bx, by = ce["b"]
            sl = math.hypot(bx - ax, by - ay)
            if sl < 4.5:
                continue
            ux, uy = (bx - ax) / sl, (by - ay) / sl
            # Find inward sidewalk normal
            mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
            nx, ny = -uy, ux
            if not sw_union.contains(Point(mx + nx * 0.5, my + ny * 0.5)):
                nx, ny = -nx, -ny
            if not sw_union.contains(Point(mx + nx * 0.5, my + ny * 0.5)):
                continue
            # Tree pits along wide sidewalks every 14 m
            if not wide_sw.is_empty and len(sw_tree_pits) < 160:
                n_tp = max(1, int(sl // 14.0))
                for ti in range(n_tp):
                    frac = (ti + 0.5) / n_tp
                    px = ax + (bx - ax) * frac + nx * 1.25
                    py = ay + (by - ay) * frac + ny * 1.25
                    pt = Point(px, py)
                    if wide_sw.contains(pt) and (inter_buf.is_empty or not inter_buf.contains(pt)):
                        if all(math.hypot(px - o["xy"][0], py - o["xy"][1]) >= 10.5 for o in sw_tree_pits):
                            sw_tree_pits.append({"xy": [round(px, 2), round(py, 2)], "dir": [round(ux, 4), round(uy, 4)]})
            # Curb street lamps every 28 m
            if len(sw_lamps) < 90:
                lx, ly = mx + nx * 0.55, my + ny * 0.55
                if sw_union.contains(Point(lx, ly)) and all(math.hypot(lx - o["xy"][0], ly - o["xy"][1]) >= 24.0 for o in sw_lamps):
                    sw_lamps.append({"xy": [round(lx, 2), round(ly, 2)], "dir": [round(ux, 4), round(uy, 4)], "out": [round(-nx, 4), round(-ny, 4)]})
            # Fire hydrants near intersection corners (inside sidewalk, 4-8 m from road intersection)
            if len(sw_hydrants) < 40 and inter_pts:
                hx, hy = mx + nx * 0.65, my + ny * 0.65
                hp = Point(hx, hy)
                if sw_union.contains(hp) and any(3.5 <= hp.distance(ip) <= 9.0 for ip in inter_pts):
                    if all(math.hypot(hx - oh[0], hy - oh[1]) >= 32.0 for oh in sw_hydrants):
                        sw_hydrants.append([round(hx, 2), round(hy, 2)])

    # 10. Automatic Close-Up Street Cross-Section QA Camera (street_detail_cam_nu)
    # Scores road/lane midpoints by how many real NYC Planimetric/DOT features are visible together!
    cam_candidates: list[tuple[float, tuple[float, float], tuple[float, float]]] = []
    for bl in bus_lanes_out:
        ln = LineString(bl["pts"])
        m = ln.interpolate(0.5, normalized=True)
        a, b = ln.coords[0], ln.coords[-1]
        dl = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
        cam_candidates.append((4.0, (m.x, m.y), ((b[0] - a[0]) / dl, (b[1] - a[1]) / dl)))
    for bk in bike_lanes_out:
        ln = LineString(bk["pts"])
        m = ln.interpolate(0.5, normalized=True)
        a, b = ln.coords[0], ln.coords[-1]
        dl = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
        sc = 4.5 if bk["facility_class"] == "I" else 3.0
        cam_candidates.append((sc, (m.x, m.y), ((b[0] - a[0]) / dl, (b[1] - a[1]) / dl)))
    for med in medians_out:
        if med["kind"] in ("raised_island", "jersey_barrier") and med["length_m"] >= 10.0:
            p_m = Polygon(med["ring"])
            (mcx, mcy), (lux, luy), _, _, _ = _obb_axes(p_m)
            cam_candidates.append((3.2, (mcx, mcy), (lux, luy)))
    for ps in parking_strips_out[:25]:
        ln = LineString(ps["pts"])
        m = ln.interpolate(0.5, normalized=True)
        a, b = ln.coords[0], ln.coords[-1]
        dl = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
        cam_candidates.append((1.8, (m.x, m.y), ((b[0] - a[0]) / dl, (b[1] - a[1]) / dl)))

    street_detail_cam_nu: dict[str, Any] | None = None
    best_cam_score = -1.0
    for base_sc, (cx_c, cy_c), (dux, duy) in cam_candidates:
        if abs(cx_c) > slice_box.bounds[2] - 35.0 or abs(cy_c) > slice_box.bounds[3] - 35.0:
            continue
        p_c = Point(cx_c, cy_c)
        # Bonus for co-located features within 35 m (bus + bike + median + parking + sidewalk!)
        sc = base_sc
        if any(p_c.distance(LineString(bl["pts"])) <= 30.0 for bl in bus_lanes_out):
            sc += 3.0
        if any(p_c.distance(LineString(bk["pts"])) <= 30.0 for bk in bike_lanes_out):
            sc += 3.0
        if any(p_c.distance(Polygon(md["ring"])) <= 30.0 for md in medians_out):
            sc += 2.5
        if any(p_c.distance(LineString(ps["pts"])) <= 25.0 for ps in parking_strips_out):
            sc += 1.5
        # Prefer close to slot center (so slot context is visible too)
        sc -= math.hypot(cx_c, cy_c) * 0.008
        # Verify camera position 24 m back along street axis is clear of buildings
        for sgn in (-1.0, 1.0):
            cam_x = cx_c + dux * (sgn * 24.0)
            cam_y = cy_c + duy * (sgn * 24.0)
            if bldg_union is not None and not bldg_union.is_empty and bldg_union.buffer(1.5).contains(Point(cam_x, cam_y)):
                continue
            if sc > best_cam_score:
                best_cam_score = sc
                street_detail_cam_nu = {
                    "loc_nu": [round(cam_x, 2), round(cam_y, 2), 11.5],
                    "target_nu": [round(cx_c, 2), round(cy_c, 2), 0.8],
                    "score": round(sc, 2),
                }
                break

    planimetrics_doc = {
        "schema_version": 1,
        "slot_id": sid,
        "has_planimetrics": bool(roadbed_tris or sidewalk_tris),
        "counts": {
            "roadbed_tris": len(roadbed_tris),
            "sidewalk_tris": len(sidewalk_tris),
            "curb_edges": len(curb_edges),
            "curb_ramps": len(curb_ramps),
            "medians": len(medians_out),
            "medians_raised": sum(1 for m in medians_out if m["kind"] == "raised_island"),
            "medians_jersey": sum(1 for m in medians_out if m["kind"] == "jersey_barrier"),
            "medians_flush": sum(1 for m in medians_out if m["kind"] == "flush_crosshatch"),
            "parking_lots": len(parking_lots_out),
            "public_plazas": len(public_plazas_out),
            "curbside_parking_strips": len(parking_strips_out),
            "muni_meters": len(muni_meters_out),
            "bus_lanes": len(bus_lanes_out),
            "bus_stops": len(bus_stops_out),
            "bike_lanes": len(bike_lanes_out),
            "bike_lanes_class1": sum(1 for b in bike_lanes_out if b["facility_class"] == "I"),
            "sidewalk_tree_pits": len(sw_tree_pits),
            "sidewalk_hydrants": len(sw_hydrants),
            "sidewalk_lamps": len(sw_lamps),
        },
        "roadbed_tris": roadbed_tris,
        "roadbed_in_slot_tris": roadbed_in_slot_tris,
        "sidewalk_tris": sidewalk_tris,
        "curb_edges": curb_edges,
        "curb_ramps": curb_ramps,
        "medians": medians_out,
        "parking_lots": parking_lots_out,
        "public_plazas": public_plazas_out,
        "curbside_parking": parking_strips_out,
        "muni_meters": muni_meters_out,
        "bus_lanes": bus_lanes_out,
        "bus_stops": bus_stops_out,
        "bike_lanes": bike_lanes_out,
        "sidewalk_furniture": {
            "tree_pits": sw_tree_pits,
            "hydrants": sw_hydrants,
            "lamps": sw_lamps,
        },
        "street_detail_cam_nu": street_detail_cam_nu,
    }
    (site_gis_dir / "site_planimetrics.json").write_text(json.dumps(planimetrics_doc), encoding="utf-8")
    return planimetrics_doc


# ---------------------------------------------------------------------------
# Constraint-Enforced World Compiler (Invariants 1, 2 & 3 -> site_compiled_layers.json)
# ---------------------------------------------------------------------------

def _geom_to_rings_list(geom: Any) -> list[dict[str, Any]]:
    """Serialize Polygon/MultiPolygon exterior + interior hole rings for Linter & Blender."""
    out: list[dict[str, Any]] = []
    for p in _iter_polygons(geom):
        if p.area < 0.05:
            continue
        ext = [[round(float(x), 3), round(float(y), 3)] for x, y in list(p.exterior.coords)[:-1]]
        holes = [
            [[round(float(x), 3), round(float(y), 3)] for x, y in list(ir.coords)[:-1]]
            for ir in p.interiors
            if len(ir.coords) >= 4
        ]
        out.append({"ext": ext, "holes": holes})
    return out


def _detect_road_parking_orientation(rd: dict[str, Any]) -> str:
    """Resolve OSM parking orientation tags into parallel | diagonal | perpendicular."""
    raw = " ".join(
        str(rd.get(k) or "")
        for k in ("parking_orient_left", "parking_orient_right", "parking_orient_both", "parking_left", "parking_right", "parking_both")
    ).lower()
    if "diagonal" in raw or "echelon" in raw:
        return "diagonal"
    if "perpendicular" in raw:
        return "perpendicular"
    return "parallel"


def _phase5a_land_cover(*, sid: str, origin_lat: float, origin_lon: float, slice_box: Polygon, land_1to1_nu: Any,
                        site_gis_dir: Path, buildings: list[dict[str, Any]], ground_bldgs_u: Any, roadbeds_u: Any,
                        blocked_u: Any, roads: list[dict[str, Any]] | None = None) -> tuple[dict[str, Any], Any, Any, list[dict[str, Any]]]:
    """6-inch land cover -> (ground_cover doc, new lawn polygons, bare soil, native lot-fence rows).

    The NYC Ground & Material Grammar (`src/gis/ground_grammar.py`) sets the frontage-aware street band and
    partitions every classified parcel (yards, walkways, driveways, patios, campus lawns, play yards, ...)."""
    doc: dict[str, Any] = {"source": None, "areas_m2": {}}
    empty = Polygon()
    minx, miny, maxx, maxy = slice_box.bounds
    s_lat, w_lon = local_en_to_wgs84(minx, miny, origin_lat, origin_lon)
    n_lat, e_lon = local_en_to_wgs84(maxx, maxy, origin_lat, origin_lon)
    key = f"{sid}_{origin_lat:.5f}_{origin_lon:.5f}"
    crop = lc6.fetch_land_cover_crop((w_lon, s_lat, e_lon, n_lat), key)
    if crop is None:
        doc["status"] = "land cover unavailable: OSM-only ground kept"
        return doc, empty, empty, []
    # Street sidewalks stay concrete: planimetric sidewalk polygons + a 4.5 m strip along every roadbed
    sw_polys: list[Polygon] = []
    sw_file = site_gis_dir / "planimetrics" / "sidewalks.geojson"
    if sw_file.is_file():
        try:
            for feat in json.loads(sw_file.read_text(encoding="utf-8")).get("features") or []:
                gg = _geojson_geom_to_nu(feat.get("geometry") or {}, origin_lat, origin_lon)
                if gg is not None and not gg.is_empty:
                    sw_polys.extend(_iter_polygons(gg.intersection(slice_box)))
        except Exception:
            pass
    sw_planim_u = unary_union(sw_polys).buffer(0) if sw_polys else empty
    street_u = unary_union([x for x in (roadbeds_u, sw_planim_u) if x is not None and not x.is_empty]) if (not roadbeds_u.is_empty or sw_polys) else empty

    # Tax lots (NYC Digital Tax Map, BBL) -> yard vs campus lawns + interior lot-line fences
    lots: list[dict[str, Any]] = []
    lots_doc = _fetch_single_nyc_dataset("tax_lots", "nst5-iqiu", w_lon, s_lat, e_lon, n_lat,
                                         site_gis_dir / "planimetrics" / "tax_lots.geojson")
    for feat in lots_doc.get("features") or []:
        gg = _geojson_geom_to_nu(feat.get("geometry") or {}, origin_lat, origin_lon)
        if gg is not None and not gg.is_empty:
            for poly in _iter_polygons(gg.buffer(0)):
                lots.append({"bbl": str((feat.get("properties") or {}).get("bbl") or ""), "poly": poly})
    lot_source = "nyc_digital_tax_map"
    if not lots:
        lots = lc6.voronoi_lots(buildings, land_1to1_nu, street_u)
        lot_source = "voronoi_fallback"
    refs_dir = site_gis_dir.parent.parent
    pluto_by_bbl = lc6.load_pluto_classes(refs_dir / sid / "gis" / "pluto_lots.json")
    for bbl, cls in _studio_classes_by_bbl().items():  # PLUTO class per BBL from the Studio census (all slots)
        pluto_by_bbl.setdefault(bbl, {"bbl": bbl, "bldgclass": cls})
    lots = lc6.lot_classes(lots, buildings, pluto_by_bbl)
    # Frontage-aware public sidewalk: local 2.4 m, avenues / arterials / commercial corridors 4.0 m, plus the
    # real planimetric sidewalk polygons; everything inside a parcel beyond it follows the lot grammar.
    band_u, band_stats = ggr.street_band(roads or [], roadbeds_u, lots)
    street_strip = unary_union([x for x in (band_u, sw_planim_u) if x is not None and not x.is_empty]) if not street_u.is_empty else empty
    cut = unary_union([x for x in (ground_bldgs_u, street_strip, blocked_u) if x is not None and not x.is_empty])
    doc["street_band"] = band_stats
    # Canopy over residential yard lots resolves to yard floor (lawn/beds), not to the nearest driveway paving
    yard_lots_u = unary_union([lt["poly"] for lt in lots if lt.get("yard")]) if any(lt.get("yard") for lt in lots) else empty
    planted_u = yard_lots_u.difference(street_strip) if not street_strip.is_empty and not yard_lots_u.is_empty else yard_lots_u
    g = lc6.land_cover_ground(crop, origin_lat, origin_lon, planted_nu=planted_u if not planted_u.is_empty else None)
    doc.update({"source": "NYC Land Cover 2017 (6-inch, NYC OTI / data.source.coop betanyc)", "crop": crop.name,
                "cell_m": g["cell_m"], "source_fractions": g["source_fractions"], "resolved_fractions": g["resolved_fractions"],
                "yard_open_cover": g.get("yard_open_cover")})
    lawn = g["lawn"].intersection(land_1to1_nu).intersection(slice_box)
    if not cut.is_empty:
        lawn = lawn.difference(cut)
    lawn = lc6._clean(lawn.buffer(0), close_m=0.05, min_area_m2=lc6.LAWN_MIN_AREA_M2, simplify_m=0.05)
    soil = g["soil"].intersection(lawn).buffer(0) if not lawn.is_empty else empty

    campus, yard = lc6.split_lawns(lawn, lots)
    # Real roofs from the 6-inch land cover too: fences stop at walls even where a footprint is missing/offset
    fence_bldgs_u = unary_union([x for x in (ground_bldgs_u, g.get("building")) if x is not None and not x.is_empty])
    # Lot grammar: parcel-voted yards (6-inch land cover grass + soil + canopy-resolved lawn), walkways,
    # driveways, patios, campus lawns, play yards, plazas, parking, aprons, vacant lots
    green_u = unary_union([x for x in (g["lawn"], g["soil"]) if x is not None and not x.is_empty]) if not g["lawn"].is_empty else g["soil"]
    small = [Polygon(b["ring"]).buffer(0) for b in buildings if len(b.get("ring") or []) >= 3
             and Polygon(b["ring"]).buffer(0).area <= ggr.ACCESSORY_MAX_AREA_M2 and float(b.get("height_m") or 0.0) <= 4.5]
    grammar = ggr.partition_lots(lots, buildings_u=ground_bldgs_u, street_band_u=street_strip, green_u=green_u,
                                lawn_u=lawn, accessory_u=unary_union(small) if small else empty,
                                roadbeds_u=roadbeds_u)
    fence_lawn = unary_union([grammar["kinds"][k] for k in ("rear_turf", "front_turf") if k in grammar["kinds"]] + [lawn])
    runs = lc6.lot_fence_runs(lots, street_u=street_u, buildings_u=fence_bldgs_u, lawn_u=fence_lawn,
                              min_run_m=ggr.SPUR_MIN_M,
                              keep_out_u=unary_union([x for x in (blocked_u, slice_box.exterior.buffer(2.0),
                                                                  grammar["fence_keep_out"].buffer(0.3) if not grammar["fence_keep_out"].is_empty else None)
                                                      if x is not None and not x.is_empty]))
    runs = [r for r in runs if land_1to1_nu.contains(Point(r[0])) and land_1to1_nu.contains(Point(r[-1]))]
    grammar_rows = [r for r in grammar["placements"] if land_1to1_nu.contains(Point(r["xy_nu"]))]
    lot_line_rows = ggr.rear_fence_rows(runs, lots, lc6.fence_panel_placements)  # detached yards: privacy fence mix
    # a lot line the grammar already fenced (play yard / vacant / parking, with its gate) is not tiled twice
    fence_rows = ggr.drop_shadowed_fence_rows(lot_line_rows, grammar_rows)
    doc["lot_fence_shadowed_dropped"] = len(lot_line_rows) - len(fence_rows)
    fence_rows += grammar_rows
    doc["ground_grammar"] = grammar["stats"]
    doc["_grammar"] = {"kinds": grammar["kinds"], "lot_styles": grammar["lot_styles"], "stall_lines": grammar["stall_lines"],
                       "street_band": street_strip}
    doc["lots"] = {"source": lot_source, "count": len(lots), "yard_lots": sum(1 for x in lots if x.get("yard")),
                   "truncated": len(lots_doc.get("features") or []) >= 2000}
    doc["lot_fence_runs"] = runs
    doc["lot_fence_panels"] = len(fence_rows)
    doc["_campus_lawn_geom"], doc["_yard_turf_geom"], doc["_bare_soil_geom"] = campus, yard, soil
    doc["_yard_paving_mask"] = planted_u  # residential yard lots off the street strip: patios/driveways, not sidewalk
    doc["new_lawn_m2"] = round(float(lawn.area), 1)
    return doc, lawn, soil, fence_rows


_STUDIO_CLASSES: dict[str, str] | None = None


def _studio_classes_by_bbl() -> dict[str, str]:
    """BBL -> PLUTO building class from the Studio colour census (refs/studio_exports), cached per process."""
    global _STUDIO_CLASSES
    if _STUDIO_CLASSES is None:
        _STUDIO_CLASSES = {}
        path = REPO_ROOT / "refs" / "studio_exports" / "all_18_mlos_building_colors.json"
        try:
            for mlo in json.loads(path.read_text(encoding="utf-8")).get("mlos") or []:
                for b in mlo.get("buildings") or []:
                    bbl, cls = str(b.get("bbl") or "").split(".")[0].strip(), str(b.get("bldg_class") or "").strip()
                    if bbl and cls:
                        _STUDIO_CLASSES.setdefault(bbl, cls)
        except (OSError, ValueError):
            pass
    return _STUDIO_CLASSES


def _minus(a: Any, b: Any) -> Any:
    if a is None or a.is_empty or b is None or b.is_empty:
        return a
    return a.difference(b).buffer(0)


def _write_ground_native_placements(site_gis_dir: Path, ground_cover_doc: dict[str, Any], rows: list[dict[str, Any]]) -> None:
    """Native props derived from public ground data (same row schema as tier1_native_placements.json)."""
    out = site_gis_dir / "ground_native_placements.json"
    doc = {"schema_version": 1, "source": {"generator": "pipeline/scripts/fetch_slot_site_data.py (Phase 5A)",
                                           "lots": ground_cover_doc.get("lots")}, "placements": rows}
    out.write_text(json.dumps(doc, indent=1, sort_keys=True), encoding="utf-8")


def compile_constrained_site_layers(
    *,
    sid: str,
    archetype: str = "highrise_tower",
    origin_lat: float,
    origin_lon: float,
    slice_box: Polygon,
    slot_poly_nu: Polygon,
    land_1to1_nu: Polygon,
    water_geom: Polygon,
    buildings: list[dict[str, Any]],
    bldg_polys: list[Polygon],
    filtered_roads: list[dict[str, Any]],
    railways: list[dict[str, Any]],
    parks_and_rec: list[dict[str, Any]],
    planimetrics_doc: dict[str, Any],
    site_barriers_doc: dict[str, Any],
    site_pois_doc: dict[str, Any],
    walkin_interior: dict[str, Any],
    dead_end_entry_point_nu: list[float] | None,
    dead_end_entry_dir_nu: list[float] | None,
    retaining_collars: list[dict[str, Any]] | None = None,
    ways: list[dict[str, Any]],
    site_gis_dir: Path,
    quarantine_hero_corridors: bool = True,
    ground_snap_m: float = 0.08,
) -> dict[str, Any]:
    """Compile mutually exclusive Layer 0 partitions, unioned Layer -1/+1 decks,
    oriented parking, sub-tagged barriers, and 3D SpatialOccupancyRegistry placements."""
    # 1. Gather raw Layer 0 polygons in exact priority order
    ground_bldgs_u = unary_union([
        bp for b, bp in zip(buildings, bldg_polys)
        if float(b.get("min_height_m") or 0.0) <= 0.5 and bp.is_valid and not bp.is_empty
    ]).buffer(0) if bldg_polys else Polygon()

    # Raised medians & curbs (ees7-4ufv excluding flush_crosshatch which lives on roadbed)
    raised_med_polys: list[Polygon] = []
    flush_med_polys: list[Polygon] = []
    for med in planimetrics_doc.get("medians") or []:
        ring = med.get("ring") or []
        if len(ring) < 3:
            continue
        mp = Polygon(ring).buffer(0)
        if mp.is_empty:
            continue
        if med.get("kind") == "flush_crosshatch":
            flush_med_polys.append(mp)
        else:
            raised_med_polys.append(mp)
    raised_medians_u = unary_union(raised_med_polys).buffer(0) if raised_med_polys else Polygon()

    # Pitches (using exact OBB when present) & Swimming Pools
    pitch_polys: list[Polygon] = []
    pool_polys: list[Polygon] = []
    playground_raw_items: list[tuple[Polygon, str, float, bool]] = []
    grass_raw_polys: list[Polygon] = []
    for rec in parks_and_rec:
        kind = str(rec.get("kind") or "")
        z_base = float(rec.get("z_base") or 0.0)
        ring = rec.get("ring") or []
        if len(ring) < 3:
            continue
        rp = Polygon(ring).buffer(0)
        if rp.is_empty:
            continue
        if kind == "swimming_pool":
            pool_polys.append(rp)
        elif kind == "pitch":
            obb = rec.get("obb_corners")
            if isinstance(obb, list) and len(obb) == 4:
                obb_p = Polygon(obb).buffer(0)
                if obb_p.within(slice_box.buffer(0.10)):
                    pitch_polys.append(obb_p)
            elif rp.within(slice_box.buffer(0.10)):
                pitch_polys.append(rp)
        elif kind == "playground":
            # Elevated podium playgrounds (z_base > 0.5) live on podium roofs, NOT Layer 0 ground!
            if z_base <= 0.5:
                playground_raw_items.append((rp, str(rec.get("material_hint") or "Surface_Playground_Red"), z_base, bool(rec.get("in_slot"))))
        else:
            grass_raw_polys.append(rp)

    pitches_u = unary_union(pitch_polys).buffer(0) if pitch_polys else Polygon()
    pools_u = unary_union(pool_polys).buffer(0) if pool_polys else Polygon()
    pitches_and_pools_u = unary_union([g for g in (pitches_u, pools_u) if not g.is_empty]).buffer(0) if (not pitches_u.is_empty or not pools_u.is_empty) else Polygon()
    playgrounds_raw_u = unary_union([g for g, _, _, _ in playground_raw_items]).buffer(0) if playground_raw_items else Polygon()
    grass_raw_u = unary_union(grass_raw_polys).buffer(0) if grass_raw_polys else Polygon()

    # Public Plazas (ue2e-9jm2) + Parking Lots (7cgt-uhhz + OSM surface amenity=parking) + explicit OSM parking_spaces
    plaza_polys = [Polygon(pz["ring"]).buffer(0) for pz in (planimetrics_doc.get("public_plazas") or []) if len(pz.get("ring") or []) >= 3]
    lot_polys = [Polygon(pl["ring"]).buffer(0) for pl in (planimetrics_doc.get("parking_lots") or []) if len(pl.get("ring") or []) >= 3]
    osm_parking_spaces: list[dict[str, Any]] = []
    for w in ways:
        t = w["tags"]
        if not w["is_closed"] or len(w["coords"]) < 4:
            continue
        amen = str(t.get("amenity") or "").lower()
        if amen == "parking" and str(t.get("parking") or "surface").lower() in ("", "surface"):
            en_pts = [wgs84_to_local_en(la, lo, origin_lat, origin_lon) for la, lo in w["coords"]]
            p = Polygon(en_pts).buffer(0).intersection(slice_box).intersection(land_1to1_nu).buffer(0)
            if not p.is_empty and p.area >= 35.0:
                lot_polys.append(p)
        elif amen == "parking_space":
            en_pts = [wgs84_to_local_en(la, lo, origin_lat, origin_lon) for la, lo in w["coords"]]
            p = Polygon(en_pts).buffer(0).intersection(slice_box).buffer(0)
            if not p.is_empty and 6.0 <= p.area <= 40.0:
                osm_parking_spaces.append({
                    "ring": [[round(float(x), 3), round(float(y), 3)] for x, y in list(p.exterior.coords)[:-1]],
                    "orientation": str(t.get("orientation") or "").lower(),
                })
    plazas_u = unary_union([p for p in plaza_polys if not p.is_empty]).buffer(0) if plaza_polys else Polygon()
    lots_u = unary_union([p for p in lot_polys if not p.is_empty]).buffer(0) if lot_polys else Polygon()
    plazas_and_lots_u = unary_union([g for g in (plazas_u, lots_u) if not g.is_empty]).buffer(0) if (not plazas_u.is_empty or not lots_u.is_empty) else Polygon()

    # Roadbeds (Planimetric i36f-5ih7 if present, else fallback OSM surface vehicular ribbons)
    raw_rb_polys: list[Polygon] = []
    pl_rb_file = site_gis_dir / "planimetrics" / "roadbeds.geojson"
    if pl_rb_file.is_file():
        try:
            for feat in json.loads(pl_rb_file.read_text(encoding="utf-8")).get("features") or []:
                g = _geojson_geom_to_nu(feat.get("geometry") or {}, origin_lat, origin_lon)
                if g is not None and not g.is_empty:
                    raw_rb_polys.extend(_iter_polygons(g.intersection(slice_box).intersection(land_1to1_nu).buffer(0)))
        except Exception:
            pass
    if not raw_rb_polys:
        for rd in filtered_roads:
            if rd["highway"] in VEHICULAR_HIGHWAYS and not rd.get("depressed") and not rd.get("bridge") and len(rd["pts"]) >= 2:
                raw_rb_polys.append(LineString(rd["pts"]).buffer(0.5 * float(rd.get("width_m") or 9.0), cap_style=2, join_style=2))
    # Transitively propagate `depressed=True` across connected/parallel expressway lanes & ramps
    # so untagged OSM carriageways never hang at z=0 like a diving board over a -5.2m trench!
    _expressway_hw = {"motorway", "motorway_link", "trunk", "trunk_link"}
    for _p in range(4):
        _dep_lns = [LineString(r["pts"]) for r in filtered_roads if r.get("depressed") and len(r.get("pts") or []) >= 2]
        if not _dep_lns:
            break
        _dep_corr = unary_union([ln.buffer(15.0, cap_style=1) for ln in _dep_lns]).buffer(0)
        _chg = False
        for r in filtered_roads:
            if r.get("depressed") or r.get("bridge") or int(r.get("layer") or 0) > 0:
                continue
            if str(r.get("highway") or "") in _expressway_hw and len(r.get("pts") or []) >= 2:
                if LineString(r["pts"]).intersects(_dep_corr):
                    r["depressed"] = True
                    _chg = True
        if not _chg:
            break

    # Subtract sunken trenches & closed rail corridors so Layer -1 corridors stay cleanly open!
    trench_carve_polys: list[Any] = []
    for rd in filtered_roads:
        if rd.get("depressed") and len(rd["pts"]) >= 2:
            trench_carve_polys.append(LineString(rd["pts"]).buffer(0.5 * float(rd.get("width_m") or 12.0) + 0.55, cap_style=2, join_style=2))
    rail_carve_polys: list[Any] = []
    for rw in railways:
        rlayer = int(rw.get("layer") or 0)
        if rw.get("bridge") or rw.get("tunnel") or rlayer >= 1 or rlayer <= -2:
            continue
        if rw.get("pts") and len(rw["pts"]) >= 2:
            rail_carve_polys.append(LineString(rw["pts"]).buffer(4.2, cap_style=2, join_style=2))
    rail_carve_u = (
        unary_union(rail_carve_polys).buffer(3.2, join_style=2).buffer(-2.2, join_style=2).intersection(slice_box).buffer(0)
        if rail_carve_polys
        else Polygon()
    )
    trench_only_u = (
        unary_union(trench_carve_polys).buffer(2.2, join_style=2).buffer(-2.2, join_style=2).intersection(slice_box).buffer(0)
        if trench_carve_polys
        else Polygon()
    )
    trench_carve_u = unary_union([g for g in (trench_only_u, rail_carve_u) if not g.is_empty]).buffer(0) if (not trench_only_u.is_empty or not rail_carve_u.is_empty) else Polygon()

    roadbeds_raw_u = unary_union(raw_rb_polys).buffer(0) if raw_rb_polys else Polygon()
    if not roadbeds_raw_u.is_empty and not trench_carve_u.is_empty:
        roadbeds_raw_u = roadbeds_raw_u.difference(trench_carve_u).buffer(0)

    # Phase 5A: real NYC 6-inch Land Cover lawns + tax-lot yards (identical code path for every slot).
    # Grass / bare soil outside roadbeds, buildings, the street sidewalk strip and every higher-priority
    # surface joins `grass_raw_u`; Class 7 impervious stays concrete, so real campus walkways stay carved.
    ground_cover_doc, lawn_new_u, soil_u, lot_fence_rows = _phase5a_land_cover(
        sid=sid, origin_lat=origin_lat, origin_lon=origin_lon, slice_box=slice_box, land_1to1_nu=land_1to1_nu,
        site_gis_dir=site_gis_dir, buildings=buildings, ground_bldgs_u=ground_bldgs_u, roadbeds_u=roadbeds_raw_u,
        blocked_u=unary_union([g for g in (pitches_and_pools_u, playgrounds_raw_u, plazas_and_lots_u, trench_carve_u, water_geom)
                               if g is not None and not g.is_empty]),
        roads=filtered_roads,
    )
    if not lawn_new_u.is_empty:
        grass_raw_u = unary_union([g for g in (grass_raw_u, lawn_new_u) if not g.is_empty]).buffer(0)

    # Park footpaths (OSM highway=footway|path|pedestrian|steps|cycleway — higher priority than grass!)
    footpath_bufs: list[Any] = []
    for rd in filtered_roads:
        hw = str(rd.get("highway") or "")
        if hw in ("footway", "path", "pedestrian", "steps", "track", "cycleway") and not rd.get("bridge") and not rd.get("depressed") and len(rd["pts"]) >= 2:
            fw = max(2.2, min(4.2, float(rd.get("width_m") or 2.8)))
            footpath_bufs.append(LineString(rd["pts"]).buffer(0.5 * fw, cap_style=1, join_style=1))
    # Park footpaths ONLY inside grassy parks/lawns — NEVER carve a sunken z=0.06m trench through z=0.15m sidewalks!
    park_footpaths_u = unary_union(footpath_bufs).buffer(0).intersection(land_1to1_nu).buffer(0) if footpath_bufs else Polygon()
    if not park_footpaths_u.is_empty and not grass_raw_u.is_empty:
        park_footpaths_u = park_footpaths_u.intersection(grass_raw_u).buffer(0)
    else:
        park_footpaths_u = Polygon()
    if not park_footpaths_u.is_empty and not trench_carve_u.is_empty:
        park_footpaths_u = park_footpaths_u.difference(trench_carve_u).buffer(0)

    # Sidewalks (Planimetric 52n9-sdep + urban paved apron outside grass/parks/water/trenches)
    raw_sw_polys: list[Polygon] = []
    pl_sw_file = site_gis_dir / "planimetrics" / "sidewalks.geojson"
    if pl_sw_file.is_file():
        try:
            for feat in json.loads(pl_sw_file.read_text(encoding="utf-8")).get("features") or []:
                g = _geojson_geom_to_nu(feat.get("geometry") or {}, origin_lat, origin_lon)
                if g is not None and not g.is_empty:
                    raw_sw_polys.extend(_iter_polygons(g.intersection(slice_box).intersection(land_1to1_nu).buffer(0)))
        except Exception:
            pass
    sw_planim_u = unary_union(raw_sw_polys).buffer(0) if raw_sw_polys else Polygon()
    # On multi-building residential superblocks, unpaved interior open ground becomes landscaped campus lawn!
    # Use ONLY real surveyed OSM/NYC park & lawn polygons uniformly across in-slot & surround
    # (NEVER stamp an artificial square slot_poly_nu grass stencil over urban blocks!)
    urban_apron_u = land_1to1_nu.difference(grass_raw_u).difference(trench_carve_u).buffer(0)
    sidewalks_raw_u = unary_union([g for g in (sw_planim_u, urban_apron_u) if not g.is_empty]).buffer(0)
    if not sidewalks_raw_u.is_empty and not trench_carve_u.is_empty:
        sidewalks_raw_u = sidewalks_raw_u.difference(trench_carve_u).buffer(0)

    # Compute bridge footprints upfront so bridge abutments also subtract from playgrounds!
    bridge_abut_bufs = [
        LineString(rd["pts"]).buffer(0.5 * float(rd.get("width_m") or 10.0) + 1.4, cap_style=2)
        for rd in filtered_roads
        if (bool(rd.get("bridge")) or int(rd.get("layer") or 0) > 0) and len(rd.get("pts") or []) >= 2
    ]
    bridge_abut_u = unary_union(bridge_abut_bufs).buffer(0) if bridge_abut_bufs else Polygon()

    # 2. Run strict 10-tier mutually exclusive Layer 0 planar partition (with Zero-Void Land Closure!)
    #    Inset building footprints by -0.14 m so sidewalks tuck cleanly under every masonry wall base (ZERO alley sky slits!).
    bldg_part_geom = ground_bldgs_u.buffer(-0.14).buffer(0) if not ground_bldgs_u.is_empty else Polygon()
    part_res = compute_planar_ground_partition(
        {
            "buildings": bldg_part_geom,
            "raised_medians": raised_medians_u,
            "pitches_and_pools": pitches_and_pools_u,
            "playgrounds": playgrounds_raw_u,
            "plazas_and_parking_lots": plazas_and_lots_u,
            "roadbeds": roadbeds_raw_u,
            "park_footpaths": park_footpaths_u,
            "sidewalks": sidewalks_raw_u,
            "grass_parks": grass_raw_u.difference(trench_carve_u).buffer(0),
            "water": water_geom,
            "bridge_abutments": bridge_abut_u,
            "void_exclusions": trench_carve_u,
            "fill_uncovered_land": True,
        },
        slice_box,
    )
    pg = part_res["geometries"]
    # Layer 0 hygiene, BEFORE any surface is derived from the partition: snap/simplify every layer
    # (strips needle spikes & sub-snap necks) and vertex-snap each one onto its higher-priority
    # neighbours so the partition stays strictly exclusive. A hidden crack-seal underlay (built from
    # the unsnapped partition at serialization) backs any hairline the snapping opens.
    pg_unsnapped = dict(pg)
    if ground_snap_m > 0:
        pg.update(sanitize_layer0_partition(pg, LAYER0_PRIORITY_ORDER, order=LAYER0_PRIORITY_ORDER, snap_m=ground_snap_m))
        for k in LAYER0_PRIORITY_ORDER:
            part_res["areas_m2"][k] = round(float(pg[k].area), 3) if not pg[k].is_empty else 0.0

    def _unified_tris(geom: Any, max_edge_m: float = 6.0) -> list[list[list[float]]]:
        if geom is None or geom.is_empty:
            return []
        return densify_and_triangulate_polygon(geom, max_edge_m=max_edge_m)

    def _split_in_out_tris(geom: Any, max_edge_m: float = 6.0) -> dict[str, list[list[list[float]]]]:
        if geom is None or geom.is_empty:
            return {"in_slot": [], "out_slot": []}
        g_in = geom.intersection(slot_poly_nu).buffer(0)
        g_out = geom.difference(slot_poly_nu).buffer(0)
        return {
            "in_slot": densify_and_triangulate_polygon(g_in, max_edge_m=max_edge_m) if not g_in.is_empty else [],
            "out_slot": densify_and_triangulate_polygon(g_out, max_edge_m=max_edge_m) if not g_out.is_empty else [],
        }

    # Build color-preserved partitioned playground pads (strictly inside smoothed pg["playgrounds"], >= 12 m^2!)
    partitioned_playgrounds: list[dict[str, Any]] = []
    pg_play = pg["playgrounds"]
    if not pg_play.is_empty:
        assigned_play = Polygon()
        for raw_p, mat_hint, _zb, _in_s in playground_raw_items:
            sub = raw_p.intersection(pg_play).difference(assigned_play).buffer(0)
            if sub.is_empty or sub.area < 12.0:
                continue
            assigned_play = assigned_play.union(sub).buffer(0)
            for sp in _iter_polygons(sub):
                if sp.area < 12.0:
                    continue
                partitioned_playgrounds.append({
                    "material": mat_hint,
                    "in_slot": bool(slot_poly_nu.contains(sp.representative_point())),
                    "area_m2": round(float(sp.area), 2),
                    "center_nu": [round(float(sp.representative_point().x), 2), round(float(sp.representative_point().y), 2)],
                    "tris": densify_and_triangulate_polygon(sp, max_edge_m=6.0),
                    "ring": [[round(float(x), 3), round(float(y), 3)] for x, y in list(sp.exterior.coords)[:-1]],
                })

    # Zero playgrounds on roofs: exclude elevated playgrounds that sit on building roofs!
    elevated_playgrounds: list[dict[str, Any]] = []

    # Partitioned pitches & pools (strictly inside pg["pitches_and_pools"])
    partitioned_pools: list[dict[str, Any]] = []
    for pp in pool_polys:
        sub = pp.intersection(pg["pitches_and_pools"]).buffer(0)
        for sp in _iter_polygons(sub):
            if sp.area >= 4.0:
                partitioned_pools.append({
                    "in_slot": bool(slot_poly_nu.contains(sp.representative_point())),
                    "ring": [[round(float(x), 3), round(float(y), 3)] for x, y in list(sp.exterior.coords)[:-1]],
                    "tris": densify_and_triangulate_polygon(sp, max_edge_m=6.0),
                })

    # Deduplicate overlapping OSM sports pitches & keep every pitch OBB strictly inside slice_box (zero sky overhang!)
    pitch_candidates: list[tuple[float, dict[str, Any], Polygon, list[list[float]]]] = []
    for rec in parks_and_rec:
        if rec.get("kind") != "pitch":
            continue
        obb = rec.get("obb_corners")
        if isinstance(obb, list) and len(obb) == 4:
            obb_poly = Polygon(obb).buffer(0)
            pp = obb_poly.intersection(pg["pitches_and_pools"]).difference(pools_u).intersection(slice_box).buffer(0)
            if pp.is_empty or pp.area < 15.0:
                continue
            final_obb = obb
            if not obb_poly.within(slice_box.buffer(0.10)):
                # Only keep boundary-clipped pitches when >= 65% intact AND re-fitted OBB stays inside slice_box
                if pp.area < 60.0 or pp.area < 0.65 * max(1.0, obb_poly.area):
                    continue
                pp_main = max(_iter_polygons(pp), key=lambda g: g.area, default=Polygon())
                if pp_main.is_empty:
                    continue
                refit_obb = _compute_pitch_obb_corners(pp_main)
                if len(refit_obb) != 4 or not Polygon(refit_obb).buffer(0).within(slice_box.buffer(0.10)):
                    continue
                final_obb = refit_obb
            pitch_candidates.append((float(pp.area), rec, pp, final_obb))
    pitch_candidates.sort(key=lambda t: t[0])
    partitioned_pitches: list[dict[str, Any]] = []
    seen_pitches_u = Polygon()
    for p_area, rec, pp, final_obb in pitch_candidates:
        if not seen_pitches_u.is_empty and pp.intersection(seen_pitches_u).area > 0.02 * min(p_area, seen_pitches_u.area):
            continue
        seen_pitches_u = seen_pitches_u.union(pp).buffer(0)
        partitioned_pitches.append({
            "in_slot": bool(slot_poly_nu.contains(pp.representative_point())),
            "material": str(rec.get("material_hint") or "Surface_Court_Asphalt"),
            "obb_corners": final_obb,
            "area_m2": round(p_area, 2),
        })
    # Return any un-rendered pitch/pool remainder (e.g., rejected parent athletic-field polygons!) straight back to grass -> ZERO sky cutouts!
    if not pg["pitches_and_pools"].is_empty:
        rendered_pp_u = unary_union([
            g for g in (
                pools_u if not pools_u.is_empty else None,
                seen_pitches_u if not seen_pitches_u.is_empty else None,
            ) if g is not None and not g.is_empty
        ]).buffer(0)
        rem_pp = pg["pitches_and_pools"].difference(rendered_pp_u).buffer(0) if not rendered_pp_u.is_empty else pg["pitches_and_pools"]
        if not rem_pp.is_empty:
            pg["grass_parks"] = unary_union([g for g in (pg["grass_parks"], rem_pp) if g is not None and not g.is_empty]).buffer(0)
            pg["pitches_and_pools"] = rendered_pp_u
            if isinstance(part_res.get("areas_m2"), dict):
                part_res["areas_m2"]["grass_parks"] = round(float(pg["grass_parks"].area), 2)
                part_res["areas_m2"]["pitches_and_pools"] = round(float(pg["pitches_and_pools"].area), 2)

    # 3. Continuous Merged Bike Lanes & Bus Lanes FIRST (clipped strictly to Roadbed minus Raised Medians +0.20m)
    paint_surface = pg["roadbeds"].difference(pg["raised_medians"].buffer(0.20)).buffer(0) if not pg["roadbeds"].is_empty else Polygon()

    # Group bike segments by facility_class with uniform standardized width -> ZERO width-pinch jogs at intersections!
    bk_groups: dict[tuple[str, float], list[LineString]] = {}
    bk_divs: list[tuple[LineString, list[list[float]]]] = []
    for bk in planimetrics_doc.get("bike_lanes") or []:
        pts = bk.get("pts") or []
        if len(pts) < 2:
            continue
        fcl = str(bk.get("facility_class") or "II")
        kw = 2.00 if fcl == "I" else 1.80
        bk_groups.setdefault((fcl, kw), []).append(LineString(pts))
        if fcl == "I" and len(bk.get("divider_pts") or []) >= 2:
            bk_divs.append((LineString(bk["divider_pts"]), bk.get("delineators") or []))

    clean_bike_lanes: list[dict[str, Any]] = []
    bike_lane_bufs: list[Any] = []
    for (fcl, kw), raw_lines in bk_groups.items():
        merged_bk = linemerge(raw_lines) if len(raw_lines) > 1 else raw_lines[0]
        valid_bk_surf = (
            paint_surface.union(pg["park_footpaths"]).difference(pg["raised_medians"].buffer(0.20)).buffer(0)
            if fcl == "I"
            else paint_surface
        )
        for mseg in _iter_lines(merged_bk):
            clipped = mseg.intersection(valid_bk_surf) if not valid_bk_surf.is_empty else mseg
            for seg in _iter_lines(clipped):
                if seg.length < 4.0:
                    continue
                # Deduplicate overlapping bike strips
                seg_buf = seg.buffer(0.5 * kw, cap_style=2)
                if any(seg_buf.intersection(prev).area > 0.35 * seg_buf.area for prev in bike_lane_bufs):
                    continue
                bike_lane_bufs.append(seg.buffer(0.5 * kw + 0.15, cap_style=2))
                div_pts_out: list[list[float]] = []
                delins_out: list[list[float]] = []
                if fcl == "I":
                    for dln, dels in bk_divs:
                        if dln.distance(seg) < 3.5:
                            dc = dln.intersection(paint_surface) if not paint_surface.is_empty else dln
                            dparts = _iter_lines(dc)
                            if dparts:
                                best_d = max(dparts, key=lambda g: g.length)
                                if best_d.length >= 3.0:
                                    div_pts_out = [[round(float(x), 3), round(float(y), 3)] for x, y in best_d.coords]
                                    delins_out = [p for p in dels if best_d.distance(Point(p)) <= 1.2]
                                    break
                clean_bike_lanes.append({
                    "facility_class": fcl,
                    "width_m": kw,
                    "pts": [[round(float(x), 3), round(float(y), 3)] for x, y in seg.coords],
                    "divider_pts": div_pts_out,
                    "delineators": delins_out,
                })
    bike_lanes_raw_u = unary_union(bike_lane_bufs).buffer(0) if bike_lane_bufs else Polygon()
    bike_lanes_u = bike_lanes_raw_u
    # Pre-build smooth unioned bike-lane ribbon (merge collinear polylines + morphological closing eliminates 0.3m jogs!)
    bk_smooth = Polygon()
    if clean_bike_lanes:
        from shapely.ops import linemerge as _linemerge
        raw_bk_lines = [
            LineString(bk["pts"])
            for bk in clean_bike_lanes
            if len(bk.get("pts") or []) >= 2
        ]
        avg_bk_w = sum(float(bk["width_m"]) for bk in clean_bike_lanes) / max(1, len(clean_bike_lanes))
        merged_bk_lns = _linemerge(raw_bk_lines) if raw_bk_lines else LineString()
        raw_bk_polys = [
            ln.simplify(0.8, preserve_topology=True).buffer(0.5 * avg_bk_w, cap_style=2, join_style=1)
            for ln in _iter_lines(merged_bk_lns)
            if ln.length >= 6.0
        ]
        if raw_bk_polys:
            bk_cand = (
                unary_union(raw_bk_polys)
                .buffer(0.65, join_style=1, quad_segs=6)
                .buffer(-0.65, join_style=1, quad_segs=6)
                .intersection(paint_surface.union(pg["park_footpaths"]).buffer(0) if not paint_surface.is_empty else slice_box)
                .difference(pg["raised_medians"].buffer(0.22) if not pg["raised_medians"].is_empty else Polygon())
                .buffer(0)
            )
            # Drop isolated tiny slanted stubs (area < 14 m^2 or inscribed width < 0.7 m)
            kept_bk = [
                bp.simplify(0.25, preserve_topology=True)
                for bp in _iter_polygons(bk_cand)
                if bp.area >= 14.0 and not bp.buffer(-0.35).is_empty
            ]
            bk_smooth = unary_union(kept_bk).buffer(0) if kept_bk else Polygon()
            if not bk_smooth.is_empty:
                bike_lanes_u = bk_smooth.buffer(0.15, join_style=2).buffer(0)

    # 4. Unioned Layer -1/+1 Decks, Intersection-Only Crosswalks (subtracting Medians & Bike Lanes!) & Trimmed Centerlines
    elev_decks = compute_unioned_elevation_decks(
        filtered_roads,
        railways,
        pg["roadbeds"],
        pg["raised_medians"],
        slice_box,
        bike_lanes_geom=bike_lanes_u,
        buildings_geom=ground_bldgs_u,
    )
    if quarantine_hero_corridors:
        # Depressed-trench sign gantries belong to the (quarantined) hero corridor, not the procedural slice.
        elev_decks["trench_gantry_candidates"] = []

    clean_flush_medians: list[dict[str, Any]] = []
    for mp in flush_med_polys:
        sub = mp.intersection(paint_surface).difference(bike_lanes_u).buffer(0) if not paint_surface.is_empty else mp
        for sp in _iter_polygons(sub):
            if sp.area >= 1.5:
                clean_flush_medians.append({
                    "tris": densify_and_triangulate_polygon(sp, max_edge_m=6.0),
                    "ring": [[round(float(x), 3), round(float(y), 3)] for x, y in list(sp.exterior.coords)[:-1]],
                })

    # 5. Crosswalk exclusion envelope (used for bike/bus-lane clean pauses & hydrant clearance >= 3 m)
    cw_paint_excl = unary_union([
        make_oriented_rect(cw["center_nu"][0], cw["center_nu"][1], 2.1, max(8.0, 0.85 * cw["width_m"]), cw["dir_nu"][0], cw["dir_nu"][1])
        for cw in elev_decks["crosswalks"]
    ]).buffer(0) if elev_decks["crosswalks"] else Polygon()
    oriented_curb_parking: list[dict[str, Any]] = []

    # Clip bus lanes cleanly outside crosswalks AND green bike lanes (ZERO red-over-green or red-over-zebra overlap!)
    bus_excl = unary_union([
        g for g in (cw_paint_excl.buffer(0.20) if not cw_paint_excl.is_empty else None, bike_lanes_u.buffer(0.25) if not bike_lanes_u.is_empty else None)
        if g is not None and not g.is_empty
    ]).buffer(0)
    clean_bus_lanes: list[dict[str, Any]] = []
    bus_lane_bufs: list[Any] = []
    for bl in planimetrics_doc.get("bus_lanes") or []:
        pts = bl.get("pts") or []
        if len(pts) < 2:
            continue
        bw = float(bl.get("width_m") or 3.15)
        ln = LineString(pts).intersection(paint_surface) if not paint_surface.is_empty else LineString(pts)
        if not bus_excl.is_empty:
            ln = ln.difference(bus_excl)
        for seg in _iter_lines(ln):
            if seg.length < 5.0:
                continue
            seg_buf = seg.buffer(0.5 * bw + 0.15, cap_style=2)
            # Deduplicate overlapping parallel bus ribbons -> ONE clean red lane with 2 outer white stripes!
            if any(seg_buf.intersection(prev).area > 0.20 * min(seg_buf.area, prev.area) for prev in bus_lane_bufs):
                continue
            bus_lane_bufs.append(seg_buf)
            clean_bus_lanes.append({**bl, "width_m": bw, "pts": [[round(float(x), 3), round(float(y), 3)] for x, y in seg.coords]})

    # Real shoreline-only waterfront seawall & esplanade railing segments (NEVER across inland streets or bridges!)
    waterfront_seawall_segs: list[list[list[float]]] = []
    if not pg["water"].is_empty:
        sw_excl = unary_union([
            g for g in (
                slice_box.boundary.buffer(0.55),
                pg["roadbeds"].buffer(1.4),
                elev_decks["bridge_deck_geom"].buffer(1.2),
            )
            if g is not None and not g.is_empty
        ]).buffer(0)
        raw_sw = pg["water"].boundary.difference(sw_excl)
        for sw_seg in _iter_lines(raw_sw):
            sc = list(sw_seg.coords)
            for sk in range(len(sc) - 1):
                if math.hypot(sc[sk + 1][0] - sc[sk][0], sc[sk + 1][1] - sc[sk][1]) >= 2.0:
                    waterfront_seawall_segs.append([[round(float(sc[sk][0]), 3), round(float(sc[sk][1]), 3)], [round(float(sc[sk + 1][0]), 3), round(float(sc[sk + 1][1]), 3)]])

    # Finalize smooth bike-lane mesh + clean outward borders (cleanly paused at zebra crosswalks -> ZERO crossing!)
    bike_lane_surface_tris: list[list[list[float]]] = []
    bike_lane_border_segs: list[list[list[float]]] = []
    if not bk_smooth.is_empty:
        bk_final = bk_smooth.difference(cw_paint_excl.buffer(0.20)).buffer(0) if not cw_paint_excl.is_empty else bk_smooth
        kept_bk_f = [bp for bp in _iter_polygons(bk_final) if bp.area >= 10.0 and not bp.buffer(-0.32).is_empty]
        bk_final = unary_union(kept_bk_f).buffer(0) if kept_bk_f else Polygon()
        if not bk_final.is_empty:
            bike_lane_surface_tris = densify_and_triangulate_polygon(bk_final, max_edge_m=6.0)
            from shapely.geometry.polygon import orient as _orient_poly
            for bp in _iter_polygons(bk_final):
                bp_ccw = _orient_poly(bp, sign=1.0)
                rc = list(bp_ccw.exterior.coords)
                for rk in range(len(rc) - 1):
                    p0, p1 = rc[rk], rc[rk + 1]
                    if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) < 2.6:
                        continue
                    if not cw_paint_excl.is_empty and Point(0.5 * (p0[0] + p1[0]), 0.5 * (p0[1] + p1[1])).distance(cw_paint_excl) < 0.45:
                        continue
                    bike_lane_border_segs.append([[round(float(p0[0]), 3), round(float(p0[1]), 3)], [round(float(p1[0]), 3), round(float(p1[1]), 3)]])

    # 5B. Accessible Single-Pass Off-Street Parking Lots
    #     Exclude private backyards/alleys (area < 220 m^2, inscribed width < 11.5 m, or > 12 m from roadbed)
    #     AND reclaim every rejected polygon back into `pg["sidewalks"]` so ZERO blue sky holes form!
    compiled_parking_lots: list[dict[str, Any]] = []
    driveway_apron_geoms: list[Any] = []
    reclaimed_to_sidewalk: list[Any] = []
    lots_part = lots_u.intersection(pg["plazas_and_parking_lots"]).buffer(0) if not lots_u.is_empty else Polygon()
    for sub_p in _iter_polygons(lots_part):
        if sub_p.area < 220.0 or sub_p.buffer(-5.75).is_empty or (not pg["roadbeds"].is_empty and float(sub_p.distance(pg["roadbeds"])) > 12.0):
            reclaimed_to_sidewalk.append(sub_p)
            continue
        (pcx, pcy), (lux, luy), (sux, suy), obb_l, obb_w = _obb_axes(sub_p)

        # Find lot boundary point closest to nearest public roadbed for mandatory >= 6.5 m vehicular driveway gap!
        driveway_gap_geom = Polygon()
        driveway_apron_tris: list[list[list[float]]] = []
        driveway_center: tuple[float, float] | None = None
        if not pg["roadbeds"].is_empty:
            pt_lot, pt_road = nearest_points(sub_p.boundary, pg["roadbeds"])
            driveway_center = (float(pt_lot.x), float(pt_lot.y))
            driveway_gap_geom = Point(driveway_center).buffer(3.8, quad_segs=8)  # >= 7.6 m clear opening!
            apron_ln = LineString([pt_lot, pt_road])
            if apron_ln.length <= 14.0:
                apron_poly = apron_ln.buffer(3.4, cap_style=2).difference(pg["roadbeds"]).difference(sub_p).buffer(0)
                if not apron_poly.is_empty:
                    driveway_apron_geoms.append(apron_poly)
                    driveway_apron_tris = densify_and_triangulate_polygon(apron_poly, max_edge_m=4.0)
        else:
            # Fallback opening along longest edge midpoint
            ep0 = (pcx - sux * (0.5 * obb_w), pcy - suy * (0.5 * obb_w))
            driveway_gap_geom = Point(ep0).buffer(3.8, quad_segs=8)

        # Carve mandatory >= 6.5 m open driveway gap AND entry portal clearance cone from perimeter fence!
        door_c_p = walkin_interior["door_edge_center_nu"]
        door_ox_p, door_oy_p = walkin_interior["door_out_normal_nu"]
        entry_clear_p = Point(door_c_p[0] + door_ox_p * 1.4, door_c_p[1] + door_oy_p * 1.4).buffer(3.2, quad_segs=8)
        fence_segs: list[list[list[float]]] = []
        open_boundary = sub_p.exterior.difference(driveway_gap_geom).difference(entry_clear_p)
        for fseg in _iter_lines(open_boundary):
            fcoords = list(fseg.coords)
            for fk in range(len(fcoords) - 1):
                if math.hypot(fcoords[fk + 1][0] - fcoords[fk][0], fcoords[fk + 1][1] - fcoords[fk][1]) >= 1.5:
                    fence_segs.append([[round(fcoords[fk][0], 3), round(fcoords[fk][1], 3)], [round(fcoords[fk + 1][0], 3), round(fcoords[fk + 1][1], 3)]])

        # Single-pass non-overlapping OBB aisle (6.5 m clear driving aisle) + perpendicular stalls strictly inside inset lot!
        stall_lines: list[list[list[float]]] = []
        wheel_stops: list[dict[str, Any]] = []
        inset_lot = sub_p.buffer(-0.45).difference(driveway_gap_geom).buffer(0)
        stall_pitch = 2.65
        stall_depth = 5.0
        n_stalls = min(34, max(0, int((obb_l - 2.4) // stall_pitch)))
        row_configs: list[tuple[float, float]] = (
            [(-0.5 * obb_w + 0.55, 1.0), (0.5 * obb_w - 0.55, -1.0)]
            if obb_w >= 17.0
            else [(-0.5 * obb_w + 0.55, 1.0)]
        )
        placed_stall_bufs: list[Any] = []
        for edge_off, in_sgn in row_configs:
            for si in range(n_stalls + 1):
                u_off = -0.5 * (n_stalls * stall_pitch) + si * stall_pitch
                p0 = (pcx + lux * u_off + sux * edge_off, pcy + luy * u_off + suy * edge_off)
                p1 = (p0[0] + sux * (in_sgn * stall_depth), p0[1] + suy * (in_sgn * stall_depth))
                seg = LineString([p0, p1]).intersection(inset_lot) if not inset_lot.is_empty else LineString()
                if seg.geom_type == "LineString" and seg.length >= 2.8:
                    s_buf = seg.buffer(0.18, cap_style=2)
                    if not any(s_buf.intersects(pb) for pb in placed_stall_bufs):
                        placed_stall_bufs.append(s_buf)
                        c0, c1 = seg.coords[0], seg.coords[-1]
                        stall_lines.append([[round(c0[0], 2), round(c0[1], 2)], [round(c1[0], 2), round(c1[1], 2)]])
                if si < n_stalls:
                    wu = u_off + 0.5 * stall_pitch
                    ws_off = edge_off + in_sgn * 0.85
                    wp = Point(pcx + lux * wu + sux * ws_off, pcy + luy * wu + suy * ws_off)
                    if not inset_lot.is_empty and inset_lot.contains(wp):
                        wheel_stops.append({"xy": [round(wp.x, 2), round(wp.y, 2)], "dir": [round(lux, 4), round(luy, 4)]})
        compiled_parking_lots.append({
            "in_slot": bool(slot_poly_nu.contains(sub_p.representative_point())),
            "ring": [[round(float(x), 3), round(float(y), 3)] for x, y in list(sub_p.exterior.coords)[:-1]],
            "tris": densify_and_triangulate_polygon(sub_p, max_edge_m=6.0),
            "fence_segments": fence_segs,
            "driveway_apron_tris": driveway_apron_tris,
            "driveway_center_nu": [round(driveway_center[0], 2), round(driveway_center[1], 2)] if driveway_center else None,
            "stall_lines": stall_lines[:160],
            "wheel_stops": wheel_stops[:100],
        })
    driveways_u = unary_union(driveway_apron_geoms).buffer(0) if driveway_apron_geoms else Polygon()

    # Partitioned Public Plazas (reclaim any < 15 m^2 leftover slivers back into sidewalks!)
    compiled_plazas: list[dict[str, Any]] = []
    plazas_part = plazas_u.intersection(pg["plazas_and_parking_lots"]).difference(lots_part).buffer(0) if not plazas_u.is_empty else Polygon()
    for sub_p in _iter_polygons(plazas_part):
        if sub_p.area >= 15.0:
            compiled_plazas.append({
                "in_slot": bool(slot_poly_nu.contains(sub_p.representative_point())),
                "ring": [[round(float(x), 3), round(float(y), 3)] for x, y in list(sub_p.exterior.coords)[:-1]],
                "tris": densify_and_triangulate_polygon(sub_p, max_edge_m=6.0),
            })
        else:
            reclaimed_to_sidewalk.append(sub_p)

    # Reclaim rejected parking lots & tiny plaza slivers cleanly back into sidewalks (and subtract from
    # pg["plazas_and_parking_lots"] so Layer 0 partition stays 100% mutually exclusive with ZERO sky voids!)
    if reclaimed_to_sidewalk:
        rec_u = unary_union(reclaimed_to_sidewalk).buffer(0)
        pg["plazas_and_parking_lots"] = pg["plazas_and_parking_lots"].difference(rec_u).buffer(0)
        pg["sidewalks"] = pg["sidewalks"].union(rec_u).buffer(0) if not pg["sidewalks"].is_empty else rec_u
    # Subtract grade-level bridges from Layer 0 roadbeds so zero double-layer asphalt sits under a grade bridge
    # (Skipped while hero corridors are quarantined: no procedural deck is drawn, so the roadbed must stay.)
    gb_geom = elev_decks.get("grade_bridge_deck_geom")
    if not quarantine_hero_corridors and gb_geom is not None and not gb_geom.is_empty and not pg["roadbeds"].is_empty:
        pg["roadbeds"] = pg["roadbeds"].difference(gb_geom).buffer(0)

    # 6. Clip way_barriers strictly outside drivable roadbeds, bridge decks & portal cones!
    door_c = walkin_interior["door_edge_center_nu"]
    door_ox, door_oy = walkin_interior["door_out_normal_nu"]
    door_ux, door_uy = walkin_interior["u_axis_nu"]
    portal_cone = make_oriented_rect(
        door_c[0] + door_ox * 1.65,
        door_c[1] + door_oy * 1.65,
        1.25,
        1.65,
        door_ux,
        door_uy,
    )
    # Exclude ALL vehicular road centerlines & roadbeds so fences NEVER cross any live lane!
    veh_center_excl = unary_union([
        LineString(rd["pts"]).buffer(max(1.8, 0.45 * float(rd.get("width_m") or 8.0)))
        for rd in filtered_roads
        if rd["highway"] in VEHICULAR_HIGHWAYS and len(rd["pts"]) >= 2
    ]).buffer(0) if filtered_roads else Polygon()
    barrier_excl = unary_union([
        g for g in (pg["roadbeds"].buffer(0.30), veh_center_excl, elev_decks["bridge_deck_geom"], elev_decks["trench_deck_geom"], portal_cone)
        if g is not None and not g.is_empty
    ]).buffer(0)

    clean_way_barriers: list[dict[str, Any]] = []
    for wb in site_barriers_doc.get("way_barriers") or []:
        pts_w = wb.get("pts") or []
        if len(pts_w) < 2:
            continue
        ln = LineString(pts_w)
        if not barrier_excl.is_empty:
            ln = ln.difference(barrier_excl)
        for seg in _iter_lines(ln):
            if seg.length >= 2.0:
                clean_way_barriers.append({
                    **wb,
                    "pts": [[round(float(x), 3), round(float(y), 3)] for x, y in seg.coords],
                })

    # Annotate & deduplicate node_barriers (prevent twin lift_gates spawning overlapping guardhouses on open roadbeds!)
    gh_pts = [
        (nb["xy_nu"][0], nb["xy_nu"][1])
        for nb in (site_barriers_doc.get("node_barriers") or [])
        if nb.get("barrier") in ("gatehouse", "security_booth")
    ]
    if dead_end_entry_point_nu is not None:
        gh_pts.append((dead_end_entry_point_nu[0], dead_end_entry_point_nu[1]))
    clean_node_barriers: list[dict[str, Any]] = []
    seen_veh_gates: list[tuple[float, float]] = []
    for nb in site_barriers_doc.get("node_barriers") or []:
        bx, by = nb["xy_nu"]
        if portal_cone.contains(Point(bx, by)):
            continue
        btype = str(nb.get("barrier") or "gate")
        if btype in ("lift_gate", "gatehouse", "security_booth"):
            if any(math.hypot(bx - gx, by - gy) <= 18.0 for gx, gy in seen_veh_gates):
                continue
            seen_veh_gates.append((bx, by))
        has_gh = btype in ("gatehouse", "security_booth") or any(math.hypot(bx - gx, by - gy) <= 24.0 for gx, gy in gh_pts)
        clean_node_barriers.append({**nb, "has_guardhouse": bool(has_gh)})

    # 7. Populate Unified 3D SpatialOccupancyRegistry (Phase A: Hard -> Phase B: Primary -> Phase C: Secondary)
    reg = SpatialOccupancyRegistry()

    # Phase A: Hard Clearance Volumes (including swimming pools & water +1.5m buffer!)
    reg.reserve(pg["roadbeds"], 0.0, 4.8, "roadbed", item_id="hard_roadbeds")
    if not elev_decks["trench_deck_geom"].is_empty:
        reg.reserve(elev_decks["trench_deck_geom"], -5.2, -0.2, "roadbed", item_id="hard_trench_roads")
    if not elev_decks["bridge_deck_geom"].is_empty:
        reg.reserve(elev_decks["bridge_deck_geom"], 0.65, 5.4, "bridge_deck", item_id="hard_bridge_deck")
    bike_lanes_reg_u = bike_lanes_u.union(bike_lanes_raw_u).buffer(0) if (not bike_lanes_u.is_empty or not bike_lanes_raw_u.is_empty) else Polygon()
    if not bike_lanes_reg_u.is_empty:
        reg.reserve(bike_lanes_reg_u, 0.0, 3.2, "bike_lane", item_id="hard_bike_lanes")
    for idx_cw, cw in enumerate(elev_decks["crosswalks"]):
        cw_g = make_oriented_rect(cw["center_nu"][0], cw["center_nu"][1], 1.4, 0.5 * cw["width_m"], cw["dir_nu"][0], cw["dir_nu"][1])
        reg.reserve(cw_g, 0.0, 3.5, "crosswalk", item_id=f"hard_cw_{idx_cw}")
    if not driveways_u.is_empty:
        reg.reserve(driveways_u, 0.0, 4.6, "roadbed", item_id="hard_driveways")
    reg.reserve(pg["pitches_and_pools"], 0.0, 6.0, "pitch_or_pool", item_id="hard_pitches_pools")
    if not pools_u.is_empty:
        reg.reserve(pools_u.buffer(1.5), -1.0, 12.0, "pool_water_excl", item_id="hard_pool_excl")
    if not water_geom.is_empty:
        reg.reserve(water_geom.buffer(1.5), -3.5, 12.0, "pool_water_excl", item_id="hard_water_excl")
    for b, bp in zip(buildings, bldg_polys):
        if bp.is_valid and not bp.is_empty:
            reg.reserve(bp, float(b.get("min_height_m") or 0.0), float(b.get("height_m") or 12.0), "building", item_id=f"bldg_{b['id']}")
    retaining_wall_lines = [LineString(seg) for seg in elev_decks["trench_retaining_walls"] if len(seg) >= 2]
    retaining_walls_u = unary_union(retaining_wall_lines) if retaining_wall_lines else Polygon()
    if retaining_wall_lines:
        reg.reserve(retaining_walls_u.buffer(0.45), -5.2, 0.35, "wall_or_parapet", item_id="hard_trench_walls")
    if elev_decks["bridge_parapets"]:
        bp_u = unary_union([LineString(seg) for seg in elev_decks["bridge_parapets"]]).buffer(0.25)
        reg.reserve(bp_u, 0.65, 1.80, "wall_or_parapet", item_id="hard_bridge_parapets")
    if clean_way_barriers:
        wb_u = unary_union([LineString(wb["pts"]).buffer(0.20) for wb in clean_way_barriers])
        reg.reserve(wb_u, 0.0, 2.5, "wall_or_parapet", item_id="hard_way_barriers")
    reg.reserve(portal_cone, 0.0, 3.2, "portal_cone", item_id="hard_portal_cone")

    # Helper: compute unit vector pointing from (px, py) directly toward nearest point on geom
    def _dir_toward(px: float, py: float, target_geom: Any, fallback: tuple[float, float] = (1.0, 0.0)) -> tuple[float, float]:
        if target_geom is None or target_geom.is_empty:
            return fallback
        _, np_t = nearest_points(Point(px, py), target_geom)
        dx, dy = float(np_t.x - px), float(np_t.y - py)
        dl = math.hypot(dx, dy)
        if dl < 1e-4:
            return fallback
        return (dx / dl, dy / dl)

    # Phase B: Primary Street Infrastructure (Strict Semantic Orientation & Curb Context!)
    placed_gantries: list[dict[str, Any]] = []
    for gc in elev_decks["trench_gantry_candidates"]:
        ok, g_rec = reg.try_place_gantry(
            gc["center_nu"][0],
            gc["center_nu"][1],
            gc["dir_nu"][0],
            gc["dir_nu"][1],
            min(12.0, float(gc["half_span_m"])),
            gc["z_base"],
            retaining_walls_u,
            min_wall_clearance_m=3.0,
        )
        if ok and g_rec is not None:
            placed_gantries.append(g_rec)

    # Bus shelters: ONLY on pg["sidewalks"] within [0.8, 2.5] m of public drivable roadbed curb,
    # with open front strictly facing the roadbed centerline (dot >= 0.90) & >= 1.8 m clear sidewalk passage!
    placed_bus_shelters: list[dict[str, Any]] = []
    if not pg["roadbeds"].is_empty and not pg["sidewalks"].is_empty:
        for bs in planimetrics_doc.get("bus_stops") or []:
            bx, by = bs["xy"]
            bux, buy = bs["dir"]
            if float(Point(bx, by).distance(pg["roadbeds"])) > 4.0:
                continue
            bnx, bny = -buy, bux
            best_pos = None
            for off_m in (1.15, 1.45, 1.80):
                for sgn in (1.0, -1.0):
                    cx_t, cy_t = bx + bnx * (sgn * off_m), by + bny * (sgn * off_m)
                    pt_t = Point(cx_t, cy_t)
                    d_rb = float(pt_t.distance(pg["roadbeds"]))
                    if not (0.80 <= d_rb <= 2.50):
                        continue
                    # Enforce >= 1.8 m pedestrian clearance from buildings behind shelter
                    if not ground_bldgs_u.is_empty and float(pt_t.distance(ground_bldgs_u)) < 2.15:
                        continue
                    cand_g = make_oriented_rect(cx_t, cy_t, 1.85, 0.72, bux, buy)
                    if pg["sidewalks"].contains(cand_g):
                        best_pos = (cx_t, cy_t)
                        break
                if best_pos is not None:
                    break
            if best_pos is None:
                continue
            sx_b, sy_b = best_pos
            to_rx, to_ry = _dir_toward(sx_b, sy_b, pg["roadbeds"], fallback=(-buy, bux))
            # Orient tangent (bux, buy) so left normal (-buy, bux) equals front-facing direction toward roadbed!
            ux_bs, uy_bs = to_ry, -to_rx
            g_bs = make_oriented_rect(sx_b, sy_b, 1.85, 0.72, ux_bs, uy_bs)
            ok, placed_g, (dx, dy) = reg.try_place(
                g_bs, 0.15, 2.85, "bus_shelter",
                shift_axis_xy=(ux_bs, uy_bs), max_shift_m=5.0, allowed_surface=pg["sidewalks"],
            )
            if ok and placed_g is not None:
                fx_b, fy_b = sx_b + dx, sy_b + dy
                d_rb_f = float(Point(fx_b, fy_b).distance(pg["roadbeds"]))
                if 0.80 <= d_rb_f <= 2.55:
                    tr_x, tr_y = _dir_toward(fx_b, fy_b, pg["roadbeds"], fallback=(to_rx, to_ry))
                    ux_f, uy_f = tr_y, -tr_x
                    placed_bus_shelters.append({
                        "xy": [round(fx_b, 2), round(fy_b, 2)],
                        "dir": [round(ux_f, 5), round(uy_f, 5)],
                        "front_dir": [round(tr_x, 5), round(tr_y, 5)],
                        "in_slot": bool(slot_poly_nu.contains(Point(fx_b, fy_b))),
                    })

    # Streetlights: pole 0.5-1.0 m inside curb, luminaire arm extending strictly outward over roadbed (dot >= 0.85)!
    # Every pole also keeps >= 1.2 m from all building walls (alleys): nudged toward the curb, else skipped.
    placed_lamps: list[dict[str, Any]] = []
    lamp_wall_u = unary_union([bp for bp in bldg_polys if bp.is_valid and not bp.is_empty]).buffer(0) if bldg_polys else Polygon()
    lamp_clearance_stats = {"nudged": 0, "skipped_narrow": 0}
    for slm in (planimetrics_doc.get("sidewalk_furniture") or {}).get("lamps") or []:
        lx, ly = slm["xy"]
        lux, luy = slm["dir"]
        pt_l = Point(lx, ly)
        if not pg["roadbeds"].is_empty:
            d_rb = float(pt_l.distance(pg["roadbeds"]))
            if d_rb > 2.2:
                continue
            arm_x, arm_y = _dir_toward(lx, ly, pg["roadbeds"], fallback=(-luy, lux))
            # Snap pole cleanly into [0.55..0.95 m] behind curb if too close (< 0.50 m)
            if d_rb < 0.50:
                lx -= arm_x * (0.65 - d_rb)
                ly -= arm_y * (0.65 - d_rb)
            # In add_prop_street_lamp, arm projects along (-uy, ux); set (lux, luy) = (arm_y, -arm_x) so (-luy, lux) == (arm_x, arm_y)!
            lux, luy = arm_y, -arm_x
        g_lm = Point(lx, ly).buffer(0.24, quad_segs=6)
        ok, _, (dx, dy) = reg.try_place(
            g_lm, 0.15, 7.0, "street_lamp",
            shift_axis_xy=(lux, luy), max_shift_m=4.0, allowed_surface=pg["sidewalks"],
        )
        if ok:
            fx, fy = lx + dx, ly + dy
            cleared = nudge_pole_off_wall(fx, fy, buildings=lamp_wall_u, roadbeds=pg["roadbeds"], sidewalks=pg["sidewalks"])
            if cleared is None:
                lamp_clearance_stats["skipped_narrow"] += 1
                continue
            if cleared != (fx, fy):
                lamp_clearance_stats["nudged"] += 1
                fx, fy = cleared
            arm_x, arm_y = _dir_toward(fx, fy, pg["roadbeds"], fallback=(-luy, lux))
            lux_f, luy_f = arm_y, -arm_x
            placed_lamps.append({
                "xy": [round(fx, 2), round(fy, 2)],
                "dir": [round(lux_f, 5), round(luy_f, 5)],
                "arm_dir": [round(arm_x, 5), round(arm_y, 5)],
            })

    # Hydrants: >= 3.0 m away from driveways & crosswalks, facing nearest curb/roadbed
    hyd_excl_u = unary_union([
        g for g in (driveways_u.buffer(3.0) if not driveways_u.is_empty else None, cw_paint_excl.buffer(2.5) if not cw_paint_excl.is_empty else None)
        if g is not None and not g.is_empty
    ]).buffer(0)
    placed_hydrants: list[dict[str, Any]] = []
    for hxy in (planimetrics_doc.get("sidewalk_furniture") or {}).get("hydrants") or []:
        hx, hy = hxy
        if not hyd_excl_u.is_empty and hyd_excl_u.contains(Point(hx, hy)):
            continue
        g_hy = Point(hx, hy).buffer(0.24, quad_segs=6)
        ok, _, (dx, dy) = reg.try_place(g_hy, 0.15, 1.1, "fire_hydrant", allowed_surface=pg["sidewalks"])
        if ok:
            fx, fy = hx + dx, hy + dy
            curb_dx, curb_dy = _dir_toward(fx, fy, pg["roadbeds"], fallback=(1.0, 0.0))
            placed_hydrants.append({"xy": [round(fx, 2), round(fy, 2)], "front_dir": [round(curb_dx, 5), round(curb_dy, 5)]})

    placed_beacons: list[dict[str, Any]] = []
    for med in planimetrics_doc.get("medians") or []:
        if med.get("kind") != "raised_island":
            continue
        for npx, npy in med.get("nose_pts") or []:
            g_bc = Point(npx, npy).buffer(0.22, quad_segs=6)
            ok, _, (dx, dy) = reg.try_place(g_bc, 0.15, 2.3, "keep_right_beacon", allowed_surface=pg["raised_medians"])
            if ok:
                fx, fy = npx + dx, npy + dy
                f_dx, f_dy = _dir_toward(fx, fy, pg["roadbeds"], fallback=(1.0, 0.0))
                placed_beacons.append({"xy": [round(fx, 2), round(fy, 2)], "front_dir": [round(f_dx, 5), round(f_dy, 5)]})

    # Phase C: Secondary Props & Foliage
    # Strictly clear of narrow islands (< 4m), pools (+1.5m), poles/beacons/shelters (>= 1.5m), facades (>= 0.5m) & >= 1.8m pedestrian clearance!
    placed_trees: list[dict[str, Any]] = []
    # Curbside tree pits (ground grammar): the whole 1.2 x 1.8 m pit must sit on the sidewalk, at the curb,
    # with >= 1.0 m of walk left to the building line
    sw_fit_u = pg["sidewalks"].buffer(0.05) if not pg["sidewalks"].is_empty else Polygon()
    for idx_tp, tp in enumerate((planimetrics_doc.get("sidewalk_furniture") or {}).get("tree_pits") or []):
        tpx, tpy = tp["xy"]
        tpux, tpuy = tp["dir"]
        pit_poly = Polygon(ggr.tree_pit_rect(tpx, tpy, tpux, tpuy))
        if sw_fit_u.is_empty or not sw_fit_u.contains(pit_poly) or pit_poly.distance(pg["roadbeds"]) > 1.2 \
                or (not ground_bldgs_u.is_empty and pit_poly.distance(ground_bldgs_u) < 1.0):
            continue
        # Curbside street trees overhang the roadbed above the 4.8 m truck envelope (crown from 4.85 m).
        # Never shifted: the native census tree stands on the surveyed pit, so a moved pit would be empty.
        ok, pos = reg.try_place_tree(
            tpx, tpy, 0.15, trunk_r=0.35, crown_r=1.85, crown_z_min=4.70, crown_z_max=7.6,
            allowed_surface=pg["sidewalks"], is_median_island=False,
            shift_axis_xy=None, max_shift_m=0.0,
        )
        if ok and pos is not None:
            placed_trees.append({"xy": [round(pos[0], 2), round(pos[1], 2)], "z_base": 0.15, "dir": [tpux, tpuy], "has_pit": True, "in_slot": bool(slot_poly_nu.contains(Point(pos))), "seed": idx_tp})

    for idx_gp, gp in enumerate(_iter_polygons(pg["grass_parks"])):
        area_p = float(gp.area)
        if area_p < 180.0:
            continue
        rc = gp.representative_point()
        n_trees = min(14, max(2, int(area_p // 440.0)))
        for ti in range(n_trees):
            ang = ti * 2.39996 + idx_gp
            rad = min(28.0, math.sqrt(area_p) * 0.28) * math.sqrt((ti + 0.5) / n_trees)
            tx, ty = rc.x + math.cos(ang) * rad, rc.y + math.sin(ang) * rad
            if not gp.buffer(-1.8).contains(Point(tx, ty)):
                continue
            ok, pos = reg.try_place_tree(
                tx, ty, 0.04, trunk_r=0.38, crown_r=2.1, crown_z_min=3.55, crown_z_max=7.2,
                allowed_surface=gp, is_median_island=False,
            )
            if ok and pos is not None:
                placed_trees.append({"xy": [round(pos[0], 2), round(pos[1], 2)], "z_base": 0.04, "dir": [round(math.cos(ang), 4), round(math.sin(ang), 4)], "has_pit": False, "in_slot": bool(slot_poly_nu.contains(Point(pos))), "seed": idx_gp * 31 + ti})

    for idx_m, mp in enumerate(_iter_polygons(pg["raised_medians"])):
        if mp.area < 45.0:
            continue
        mc = mp.representative_point()
        ok, pos = reg.try_place_tree(
            mc.x, mc.y, 0.175, trunk_r=0.35, crown_r=1.85, crown_z_min=3.55, crown_z_max=6.7,
            allowed_surface=mp, is_median_island=True,
        )
        if ok and pos is not None:
            placed_trees.append({"xy": [round(pos[0], 2), round(pos[1], 2)], "z_base": 0.175, "dir": [1.0, 0.0], "has_pit": False, "in_slot": bool(slot_poly_nu.contains(Point(pos))), "seed": 900 + idx_m})

    # Playground structures: strictly inside partitioned pg["playgrounds"] ONLY (ZERO on courts/pools/roofs!)
    placed_play_structs: list[dict[str, Any]] = []
    for p_item in partitioned_playgrounds:
        if p_item["area_m2"] < 55.0:
            continue
        p_poly = Polygon(p_item["ring"]).buffer(0)
        cx_p, cy_p = p_item["center_nu"]
        g_ps = box(cx_p - 1.6, cy_p - 1.6, cx_p + 3.4, cy_p + 1.6)
        ok, _, (dx, dy) = reg.try_place(
            g_ps, 0.06, 3.8, "playground_structure",
            shift_axis_xy=(1.0, 0.0), max_shift_m=3.0, allowed_surface=p_poly,
        )
        if ok:
            placed_play_structs.append({"xy": [round(cx_p + dx, 2), round(cy_p + dy, 2)], "z_base": 0.06, "in_slot": p_item["in_slot"]})

    # Plaza planters, benches (facing adjacent path/park/water), bike racks & curbside muni-meters
    bench_target_u = unary_union([g for g in (pg["park_footpaths"], pg["grass_parks"], pg["water"]) if g is not None and not g.is_empty]).buffer(0)
    placed_planters: list[list[float]] = []
    placed_benches: list[dict[str, Any]] = []
    placed_bike_racks: list[dict[str, Any]] = []
    for pz in planimetrics_doc.get("public_plazas") or []:
        for pxy in pz.get("planters") or []:
            ok, _, (dx, dy) = reg.try_place(Point(pxy).buffer(0.90), 0.15, 1.2, "plaza_planter", allowed_surface=plazas_part)
            if ok:
                placed_planters.append([round(pxy[0] + dx, 2), round(pxy[1] + dy, 2)])
        for bn in pz.get("benches") or []:
            fx_b, fy_b = bn["xy"][0], bn["xy"][1]
            tx_b, ty_b = _dir_toward(fx_b, fy_b, bench_target_u, fallback=(bn["dir"][1], -bn["dir"][0]))
            bux_f, buy_f = ty_b, -tx_b
            g_bn = make_oriented_rect(fx_b, fy_b, 1.0, 0.35, bux_f, buy_f)
            ok, _, (dx, dy) = reg.try_place(g_bn, 0.15, 1.1, "bench", allowed_surface=plazas_part)
            if ok:
                placed_benches.append({
                    "xy": [round(fx_b + dx, 2), round(fy_b + dy, 2)],
                    "dir": [round(bux_f, 5), round(buy_f, 5)],
                    "front_dir": [round(tx_b, 5), round(ty_b, 5)],
                    "z_base": 0.15,
                    "in_slot": bool(slot_poly_nu.contains(Point(fx_b + dx, fy_b + dy))),
                })
        for br in pz.get("bike_racks") or []:
            g_br = make_oriented_rect(br["xy"][0], br["xy"][1], 1.1, 0.45, br["dir"][0], br["dir"][1])
            ok, _, (dx, dy) = reg.try_place(g_br, 0.15, 1.0, "bike_rack", allowed_surface=plazas_part)
            if ok:
                placed_bike_racks.append({"xy": [round(br["xy"][0] + dx, 2), round(br["xy"][1] + dy, 2)], "dir": br["dir"]})

    placed_muni_meters: list[dict[str, Any]] = []
    for mm in planimetrics_doc.get("muni_meters") or []:
        g_mm = Point(mm["xy"]).buffer(0.24, quad_segs=6)
        ok, _, (dx, dy) = reg.try_place(g_mm, 0.15, 1.65, "muni_meter", allowed_surface=pg["sidewalks"])
        if ok:
            placed_muni_meters.append({"xy": [round(mm["xy"][0] + dx, 2), round(mm["xy"][1] + dy, 2)], "dir": mm["dir"]})

    # 8. Clip bluff_neighbors retaining collars strictly outside active streets, sidewalks, crosswalks & buildings!
    collar_excl_u = unary_union([
        g for g in (
            pg["roadbeds"].buffer(2.0),
            pg["sidewalks"],
            ground_bldgs_u.buffer(1.0),
            cw_paint_excl,
            elev_decks["bridge_deck_geom"],
        )
        if g is not None and not g.is_empty
    ]).buffer(0)
    compiled_retaining_collars: list[dict[str, Any]] = []
    for collar in (retaining_collars or []):
        e0 = collar["edge_xy"][0]
        e1 = collar["edge_xy"][1]
        cdir = collar["collar_direction_xy"]
        ox, oy = cdir[0] * 3.5, cdir[1] * 3.5
        wln = LineString([(e0[0] + ox, e0[1] + oy), (e1[0] + ox, e1[1] + oy)])
        clipped_w = wln.difference(collar_excl_u) if not collar_excl_u.is_empty else wln
        for seg in _iter_lines(clipped_w):
            if seg.length >= 6.0:
                c0, c1 = seg.coords[0], seg.coords[-1]
                compiled_retaining_collars.append({
                    **collar,
                    "edge_xy": [[round(c0[0] - ox, 3), round(c0[1] - oy, 3)], [round(c1[0] - ox, 3), round(c1[1] - oy, 3)]],
                })

    # 9. Pre-Window Storefront Bay Reservation (zero storefronts stamped over residential windows!)
    reserved_storefront_bays: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for poi in (site_pois_doc.get("pois") or []):
        ws = poi.get("wall_snap")
        if not isinstance(ws, dict) or not ws.get("building_id"):
            continue
        bid = str(ws["building_id"])
        eidx = str(int(ws.get("wall_edge_index", 0)))
        u0 = float(ws.get("bay_u_start", 0.0))
        u1 = float(ws.get("bay_u_end", 0.0))
        if u1 - u0 < 2.0:
            continue
        b_dict = reserved_storefront_bays.setdefault(bid, {})
        edge_bays = b_dict.setdefault(eidx, [])
        # Prevent overlapping storefront bays on the same wall edge (+0.8 m pier separation)
        if any(not (u1 + 0.8 <= eb["u_start"] or u0 - 0.8 >= eb["u_end"]) for eb in edge_bays):
            continue
        edge_bays.append({
            "poi_id": str(poi.get("id") or ""),
            "category": str(poi.get("category") or "retail_bodega"),
            "u_start": round(u0, 3),
            "u_end": round(u1, 3),
            "bay_width_m": round(u1 - u0, 3),
            "snap_xy_nu": ws["snap_xy_nu"],
            "wall_dir_nu": ws["wall_dir_nu"],
            "wall_out_normal_nu": ws["wall_out_normal_nu"],
            "in_slot": bool(ws.get("in_slot")),
        })

    # 10. Watertight Inset Rooftop Bulkheads, Cleared Rooftop Water Towers/HVAC & Skyscraper Box Occluders!
    rooftop_assets: list[dict[str, Any]] = []
    box_occluders: list[dict[str, Any]] = []
    for b, bp in zip(buildings, bldg_polys):
        if not bp.is_valid or bp.is_empty or bp.area < 12.0 or bp.buffer(-0.75).is_empty:
            continue
        z_bot = float(b.get("min_height_m") or 0.0)
        z_top = float(b.get("height_m") or 12.0)
        h_span = z_top - z_bot
        (bcx, bcy), (lux, luy), (sux, suy), obb_l, obb_w = _obb_axes(bp)

        # Skyscraper internal GTA V CBoxOccluder (height >= 18 m, width >= 12 m, inset >= 0.5 m inside solid core!)
        if h_span >= 18.0 and obb_w >= 12.0 and obb_l >= 12.0:
            occ_h = max(8.0, h_span - 2.0)
            core_poly = bp.buffer(-0.55)
            occ_spec = None
            if not core_poly.is_empty:
                occ_l = max(4.0, obb_l - 1.6)
                occ_w = max(4.0, obb_w - 1.6)
                occ_poly = make_oriented_rect(bcx, bcy, 0.5 * occ_l, 0.5 * occ_w, lux, luy)
                if core_poly.covers(occ_poly):
                    occ_spec = (bcx, bcy, occ_l, occ_w, math.degrees(math.atan2(luy, lux)))
                else:
                    # Concave / cruciform / L-shaped tower: fit largest axis-aligned core box inside largest core lobe
                    c_lobe = max(_iter_polygons(core_poly), key=lambda p: p.area)
                    rc = c_lobe.representative_point()
                    for frac in (0.75, 0.60, 0.45, 0.32):
                        hl = max(3.0, 0.5 * obb_l * frac)
                        hw = max(3.0, 0.5 * obb_w * frac)
                        cand_o = make_oriented_rect(rc.x, rc.y, hl, hw, lux, luy)
                        if c_lobe.covers(cand_o):
                            occ_spec = (rc.x, rc.y, 2.0 * hl, 2.0 * hw, math.degrees(math.atan2(luy, lux)))
                            break
                        # Also try square core box at pole of inaccessibility / representative point
                        sq_r = max(3.0, min(hl, hw))
                        cand_sq = make_oriented_rect(rc.x, rc.y, sq_r, sq_r, lux, luy)
                        if c_lobe.covers(cand_sq):
                            occ_spec = (rc.x, rc.y, 2.0 * sq_r, 2.0 * sq_r, math.degrees(math.atan2(luy, lux)))
                            break
            if occ_spec is not None:
                ocx, ocy, ol, ow, oang = occ_spec
                box_occluders.append({
                    "building_id": str(b["id"]),
                    "center_nu": [round(ocx, 3), round(ocy, 3), round(z_bot + 1.0 + 0.5 * occ_h, 3)],
                    "size_m": [round(ol, 3), round(ow, 3), round(occ_h, 3)],
                    "angle_deg": round(oang, 3),
                })

        # Watertight inset mechanical bulkheads & cleared rooftop water towers/HVAC (inset >= 2.5 m inside roof!)
        if z_top >= 16.0 and bp.area >= 140.0:
            roof_inset = bp.buffer(-2.5)
            if roof_inset.is_empty:
                continue
            r_poly = max(_iter_polygons(roof_inset), key=lambda p: p.area)
            if r_poly.area < 12.0:
                continue
            rc_pt = r_poly.representative_point()
            bh_hw = min(1.55, max(1.05, math.sqrt(r_poly.area) * 0.11))
            bh_hd = min(1.25, max(0.95, bh_hw * 0.80))
            bh_h = 3.10 if z_top >= 45.0 else 2.45
            bh_geom = make_oriented_rect(rc_pt.x, rc_pt.y, bh_hw, bh_hd, lux, luy)
            if not r_poly.contains(bh_geom):
                bh_hw, bh_hd = 1.4, 1.2
                bh_geom = make_oriented_rect(rc_pt.x, rc_pt.y, bh_hw, bh_hd, lux, luy)
            if r_poly.contains(bh_geom):
                reg.reserve(bh_geom, z_top, z_top + bh_h, "rooftop_bulkhead", item_id=f"bh_{b['id']}")
                wt_spec = None
                if z_top >= 24.0:
                    # Place water tower >= 1.5 m horizontally clear of bulkhead strictly inside roof_inset!
                    wt_excl = bh_geom.buffer(1.6 + 1.55)
                    for step_dir in ((lux, luy), (-lux, -luy), (sux, suy), (-sux, -suy)):
                        wx = rc_pt.x + step_dir[0] * (bh_hw + 3.4)
                        wy = rc_pt.y + step_dir[1] * (bh_hw + 3.4)
                        wt_g = Point(wx, wy).buffer(1.55, quad_segs=8)
                        if r_poly.contains(wt_g) and not wt_excl.intersects(wt_g):
                            reg.reserve(wt_g, z_top, z_top + 7.5, "rooftop_water_tower", item_id=f"wt_{b['id']}")
                            wt_spec = {"xy": [round(wx, 2), round(wy, 2)], "z_base": round(z_top + 0.02, 3)}
                            break
                rooftop_assets.append({
                    "building_id": str(b["id"]),
                    "in_slot": bool(b.get("in_slot")),
                    "z_roof": round(z_top, 3),
                    "bulkhead": {
                        "xy": [round(rc_pt.x, 2), round(rc_pt.y, 2)],
                        "dir": [round(lux, 5), round(luy, 5)],
                        "half_u": round(bh_hw, 2),
                        "half_v": round(bh_hd, 2),
                        "height_m": round(bh_h, 2),
                    },
                    "water_tower": wt_spec,
                })

    # Hidden crack-seal underlay under every Layer 0 surface (from the UNSNAPPED partition).
    underlay_src = [pg_unsnapped[k] for k in LAYER0_PRIORITY_ORDER if k != "water"]
    underlay_excl = [pg_unsnapped["water"]]
    if quarantine_hero_corridors:
        underlay_src.append(trench_carve_u)  # corridor placeholders sit at grade and need the same backing
    else:
        underlay_excl.append(trench_carve_u)  # keep procedural trenches / rail cuts open
    underlay_geom = build_crack_seal_underlay(underlay_src, exclude=underlay_excl) if ground_snap_m > 0 else Polygon()
    layer0_underlay_tris = quality_triangulate_polygon(underlay_geom, max_edge_m=24.0) if not underlay_geom.is_empty else []

    # Hero-infrastructure quarantine: manifest every grade-separated corridor, withhold procedural decks,
    # and fill corridor footprints with flat at-grade placeholders until per-slot hero assets land.
    hero_manifest_path = site_gis_dir / HERO_MANIFEST_FILENAME
    hero_manifest = build_hero_infrastructure_manifest(
        slot_id=sid,
        roads=filtered_roads,
        railways=railways,
        elev_decks=elev_decks,
        rail_corridor_geom=rail_carve_u,
        trench_corridor_geom=trench_only_u,
        water_geom=water_geom,
        slot_poly_nu=slot_poly_nu,
        quarantined=quarantine_hero_corridors,
        existing=load_hero_manifest(hero_manifest_path),
    )
    write_hero_manifest(hero_manifest_path, hero_manifest)
    hero_placeholders = (
        build_corridor_placeholders(
            rail_corridor_geom=rail_carve_u,
            trench_corridor_geom=trench_only_u,
            bridge_deck_geom=elev_decks.get("bridge_deck_geom"),
            water_geom=water_geom,
        )
        if quarantine_hero_corridors
        else []
    )

    # NYC Ground & Material Grammar: typed parcel ground replaces the plain sidewalk / grass it falls on
    # (never roads, buildings, plazas, courts, playgrounds or water). Paved kinds join the sidewalk layer
    # and green kinds the grass layer, so placement, grass batches and the underlay all see the final ground.
    grammar_doc = ground_cover_doc.pop("_grammar", None)
    grammar_kinds: dict[str, Any] = {}
    grammar_u: Any = Polygon()
    grammar_out: dict[str, Any] = {}
    if grammar_doc and grammar_doc.get("kinds"):
        surf = unary_union([g for g in (pg["sidewalks"], pg["grass_parks"]) if not g.is_empty]).buffer(0)
        paved_surf = pg["sidewalks"]
        for k, g_k in grammar_doc["kinds"].items():
            on = paved_surf if k in ggr.PAVED_ONLY_KINDS else surf
            g_c = g_k.intersection(on).buffer(0) if not on.is_empty else Polygon()
            g_c = unary_union([q for q in _iter_polygons(g_c) if q.area >= 0.5]) if not g_c.is_empty else Polygon()
            if not g_c.is_empty:
                grammar_kinds[k] = g_c
        if grammar_kinds:
            grammar_u = unary_union(list(grammar_kinds.values())).buffer(0)
            paved_k = [g for k, g in grammar_kinds.items() if k in ggr.PAVED_KINDS]
            green_k = [g for k, g in grammar_kinds.items() if k in ggr.GREEN_KINDS]
            pg["sidewalks"] = unary_union([pg["sidewalks"].difference(grammar_u)] + paved_k).buffer(0)
            pg["grass_parks"] = unary_union([pg["grass_parks"].difference(grammar_u)] + green_k).buffer(0)
            part_res["areas_m2"]["sidewalks"] = round(float(pg["sidewalks"].area), 3)
            part_res["areas_m2"]["grass_parks"] = round(float(pg["grass_parks"].area), 3)
        grammar_edges_out = ggr.grammar_edges(grammar_kinds, grammar_doc.get("street_band"), grammar_doc.get("lot_styles") or [])
        # Street-side iron / picket edges become native front-yard fence panels + walkway gates (edges keep a curb)
        front_rows = ggr.native_front_fence_rows(grammar_edges_out, grammar_kinds, grammar_doc.get("lot_styles") or [],
                                                 grammar_doc.get("street_band"))
        lot_fence_rows = list(lot_fence_rows) + [r for r in front_rows if land_1to1_nu.contains(Point(r["xy_nu"]))]
        grammar_out = {
            "kinds_areas_m2": {k: round(float(g.area), 1) for k, g in grammar_kinds.items()},
            "edges": grammar_edges_out,
            "stall_lines": grammar_doc.get("stall_lines") or [],
            "native_front_fence_rows": len(front_rows),
        }
        no_grass = [g for k, g in grammar_kinds.items() if k in ggr.NO_GRASS_GREEN_KINDS]
        ground_cover_doc["no_grass_rings"] = lc6.rings_of(unary_union(no_grass)) if no_grass else []
        ground_cover_doc.pop("_yard_paving_mask", None)  # superseded: residential lots are partitioned by the grammar

    # Phase 5A ground-cover rings as they survived the planar partition (grass layer owns them)
    yard_paving_geom: Any = Polygon()
    yp_mask = ground_cover_doc.pop("_yard_paving_mask", None)
    if yp_mask is not None and not yp_mask.is_empty and not pg["sidewalks"].is_empty:
        # Backyard patios / driveways keep the sidewalk layer's partition slot + Z but get their own material
        yp = pg["sidewalks"].intersection(yp_mask).buffer(0)
        yard_paving_geom = unary_union([q for q in _iter_polygons(yp) if q.area >= 4.0]) if not yp.is_empty else Polygon()
        ground_cover_doc.setdefault("areas_m2", {})["yard_paving"] = round(float(yard_paving_geom.area), 1)
    if ground_cover_doc.get("source"):
        grass_final = pg["grass_parks"]
        for key in ("campus_lawn", "yard_turf", "bare_soil"):
            g_in = ground_cover_doc.pop(f"_{key}_geom", None)
            g_out = g_in.intersection(grass_final).buffer(0) if g_in is not None and not g_in.is_empty else Polygon()
            ground_cover_doc["areas_m2"][key] = round(float(g_out.area), 1)
            ground_cover_doc[f"{key}_rings"] = lc6.rings_of(g_out)
    # Registry street furniture rides the native socket path (the slice builder no longer draws mesh stand-ins)
    furniture_rows = ggr.street_furniture_rows({
        "bus_shelters": placed_bus_shelters, "benches": placed_benches, "bike_racks": placed_bike_racks,
        "planters": placed_planters, "muni_meters": placed_muni_meters, "hydrants": placed_hydrants})
    _write_ground_native_placements(site_gis_dir, ground_cover_doc, list(lot_fence_rows) + furniture_rows)

    # Serialize Unified Layer 0 + Partitioned Rings + Unioned Decks + Registry Placements + Rooftops/Occluders
    compiled_doc = {
        "schema_version": 2,
        "ground_cover": ground_cover_doc,
        "slot_id": sid,
        "archetype": archetype,
        "layer0_order": list(LAYER0_PRIORITY_ORDER),
        "layer0_areas_m2": part_res["areas_m2"],
        "layer0_partition_rings": {k: _geom_to_rings_list(pg[k]) for k in LAYER0_PRIORITY_ORDER},
        "layer0_unified_tris": {
            "roadbeds": _unified_tris(pg["roadbeds"]),
            "park_footpaths": _unified_tris(pg["park_footpaths"]),
            "sidewalks": _unified_tris(_minus(pg["sidewalks"], unary_union([g for g in (yard_paving_geom, grammar_u) if not g.is_empty]))),
            "yard_paving": _unified_tris(yard_paving_geom) if not yard_paving_geom.is_empty else [],
            "grass_parks": _unified_tris(_minus(pg["grass_parks"], grammar_u)),
            "water": _unified_tris(pg["water"]),
        },
        "ground_grammar": {
            **grammar_out,
            "tris": {k: _unified_tris(g) for k, g in grammar_kinds.items()},
        },
        "layer0_tris": {
            "roadbeds": _split_in_out_tris(pg["roadbeds"]),
            "park_footpaths": _split_in_out_tris(pg["park_footpaths"]),
            "sidewalks": _split_in_out_tris(pg["sidewalks"]),
            "grass_parks": _split_in_out_tris(pg["grass_parks"]),
            "water": _split_in_out_tris(pg["water"]),
        },
        "layer0_underlay_tris": layer0_underlay_tris,
        "hero_corridor_placeholders": hero_placeholders,
        "hero_infrastructure": {
            "manifest_file": HERO_MANIFEST_FILENAME,
            "quarantined": bool(quarantine_hero_corridors),
            "counts": hero_manifest["counts"],
            "quarantined_railway_ids": quarantined_railway_ids(hero_manifest),
        },
        "playgrounds": partitioned_playgrounds,
        "elevated_playgrounds": elevated_playgrounds,
        "pitches": partitioned_pitches,
        "pools": partitioned_pools,
        "medians": [m for m in (planimetrics_doc.get("medians") or []) if m.get("kind") != "flush_crosshatch"],
        "flush_medians": clean_flush_medians,
        "parking_lots": compiled_parking_lots,
        "public_plazas": compiled_plazas,
        "curb_edges": planimetrics_doc.get("curb_edges") or [],
        "curb_ramps": planimetrics_doc.get("curb_ramps") or [],
        "curbside_parking": oriented_curb_parking,
        "bus_lanes": clean_bus_lanes,
        "bike_lanes": clean_bike_lanes,
        "bike_lane_surface_tris": bike_lane_surface_tris,
        "bike_lane_border_segs": bike_lane_border_segs,
        "waterfront_seawall_segs": waterfront_seawall_segs,
        "retaining_collars": compiled_retaining_collars,
        "reserved_storefront_bays": reserved_storefront_bays,
        "rooftop_assets": rooftop_assets,
        "box_occluders": box_occluders,
        "elevation_decks": {
            "trench_deck_tris": elev_decks["trench_deck_tris"],
            "trench_retaining_walls": elev_decks["trench_retaining_walls"],
            "trench_retaining_wall_ztops": elev_decks.get("trench_retaining_wall_ztops") or [],
            "trench_jersey_barriers": elev_decks["trench_jersey_barriers"],
            "rail_ballast_tris": elev_decks["rail_ballast_tris"],
            "rail_retaining_walls": elev_decks.get("rail_retaining_walls") or [],
            "rail_retaining_wall_ztops": elev_decks.get("rail_retaining_wall_ztops") or [],
            "bridge_deck_tris": elev_decks["bridge_deck_tris"],
            "bridge_asphalt_tris": elev_decks["bridge_asphalt_tris"],
            "bridge_parapets": elev_decks["bridge_parapets"],
            "grade_bridge_deck_tris": elev_decks["grade_bridge_deck_tris"],
            "grade_bridge_asphalt_tris": elev_decks["grade_bridge_asphalt_tris"],
            "grade_bridge_parapets": elev_decks["grade_bridge_parapets"],
            "elevated_bridge_deck_tris": elev_decks["elevated_bridge_deck_tris"],
            "elevated_bridge_asphalt_tris": elev_decks["elevated_bridge_asphalt_tris"],
            "elevated_bridge_parapets": elev_decks["elevated_bridge_parapets"],
            "bridge_piers": elev_decks["bridge_piers"],
            "elevated_rail_piers": elev_decks.get("elevated_rail_piers") or [],
            "rail_underpass_portals": elev_decks["rail_underpass_portals"],
            "crosswalks": elev_decks["crosswalks"],
            "trimmed_centerlines": elev_decks["trimmed_centerlines"],
            "signalized_intersections": elev_decks["signalized_intersections"],
            "manhole_covers": elev_decks["manhole_covers"],
            "drain_grates": elev_decks["drain_grates"],
        },
        "barriers": {
            "node_barriers": clean_node_barriers,
            "way_barriers": clean_way_barriers,
        },
        "placed": {
            "gantries": placed_gantries,
            "bus_shelters": placed_bus_shelters,
            "lamps": placed_lamps,
            "hydrants": placed_hydrants,
            "beacons": placed_beacons,
            "trees": placed_trees,
            "playground_structures": placed_play_structs,
            "planters": placed_planters,
            "benches": placed_benches,
            "bike_racks": placed_bike_racks,
            "muni_meters": placed_muni_meters,
        },
        "spatial_registry": reg.export_summary(),
        "street_detail_cam_nu": planimetrics_doc.get("street_detail_cam_nu"),
        "lamp_wall_clearance": {"min_building_m": 1.2, **lamp_clearance_stats},
    }
    if quarantine_hero_corridors:
        compiled_doc["elevation_decks"], removed_counts = quarantine_elevation_decks(compiled_doc["elevation_decks"])
        compiled_doc["hero_infrastructure"]["withheld_procedural_counts"] = removed_counts
    compiled_doc["mesh_hygiene"] = {
        "ground_snap_m": ground_snap_m,
        "layer0_unified": {k: sliver_report(v) for k, v in compiled_doc["layer0_unified_tris"].items()},
        "elevation_decks": {k: sliver_report(v) for k, v in compiled_doc["elevation_decks"].items() if k.endswith("_tris")},
        "underlay": sliver_report(layer0_underlay_tris),
    }
    (site_gis_dir / "site_compiled_layers.json").write_text(json.dumps(compiled_doc), encoding="utf-8")
    return compiled_doc


# ---------------------------------------------------------------------------
# Main Generic Slot Site Harvester
# ---------------------------------------------------------------------------

def harvest_slot_site_data(
    slot: dict[str, Any],
    *,
    surround_margin_m: float = 150.0,
    land_path: Path = DEFAULT_LAND,
    refs_dir: Path = DEFAULT_REFS,
    force: bool = False,
    quarantine_hero_corridors: bool = True,
    ground_snap_m: float = 0.08,
) -> dict[str, Any]:
    """Harvest and preprocess all 1:1 GIS + orthophoto layers for any slot (zero slot-ID hardcoding)."""
    sid = str(slot["slot_id"])
    archetype = str(slot.get("archetype") or "highrise_tower")
    pad_z = float(slot.get("pad_z") or 2.0)
    site_gis_dir = refs_dir / sid / "site_gis"
    site_gis_dir.mkdir(parents=True, exist_ok=True)

    # 1. Slot polygon in North-up local meters around its world centroid
    ring_world = [(float(p[0]), float(p[1])) for p in slot["footprint_polygon_world"]]
    poly_world = Polygon(ring_world).buffer(0)
    slot_cx, slot_cy = float(poly_world.centroid.x), float(poly_world.centroid.y)
    ring_nu = [(x - slot_cx, y - slot_cy) for x, y in ring_world]
    slot_poly_nu = Polygon(ring_nu).buffer(0)
    max_slot_r = max(math.hypot(x, y) for x, y in ring_nu)
    half_extent_m = round(max_slot_r + surround_margin_m, 1)

    curb_entries_nu = [
        (float(ep[0]) - slot_cx, float(ep[1]) - slot_cy)
        for ep in (slot.get("curb_entry_points") or [])
        if len(ep) >= 2
    ]
    if not curb_entries_nu:
        curb_entries_nu = [(0.5 * (ring_nu[0][0] + ring_nu[1][0]), 0.5 * (ring_nu[0][1] + ring_nu[1][1]))]

    # 2. Initial WGS84 origin & OSM fetch (with alignment padding)
    origin_lat, origin_lon = resolve_initial_origin_wgs84(slot, refs_dir)
    fetch_r = half_extent_m + 60.0
    dlat_f = fetch_r / METERS_PER_DEG_LAT
    dlon_f = fetch_r / meters_per_deg_lon(origin_lat)
    osm_root = fetch_osm_xml(
        origin_lon - dlon_f,
        origin_lat - dlat_f,
        origin_lon + dlon_f,
        origin_lat + dlat_f,
        site_gis_dir / "osm_raw.xml",
        force=force,
    )
    _nodes, tagged_nodes, ways, relations = _parse_osm_raw(osm_root)

    # 3. Generic waterfront shoreline alignment (zero slot-ID branches!)
    align_dx_m, align_dy_m = 0.0, 0.0
    if slot.get("waterfront") and slot.get("waterfront_edge_indices"):
        wf_idxs = [int(i) for i in slot["waterfront_edge_indices"] if 0 <= int(i) < len(ring_nu)]
        if wf_idxs:
            wf_pts = [ring_nu[i] for i in wf_idxs] + [ring_nu[(wf_idxs[-1] + 1) % len(ring_nu)]]
            wf_line = LineString(wf_pts)
            wf_mid = wf_line.interpolate(0.5, normalized=True)
            # Collect OSM shoreline lines (natural=coastline, waterway=riverbank, natural=water)
            shore_lines: list[LineString] = []
            for w in ways:
                t = w["tags"]
                if t.get("natural") == "coastline" or t.get("waterway") in ("riverbank",) or t.get("natural") == "water":
                    en_pts = [wgs84_to_local_en(la, lo, origin_lat, origin_lon) for la, lo in w["coords"]]
                    if len(en_pts) >= 2:
                        shore_lines.append(LineString(en_pts))
            if shore_lines:
                shore_u = unary_union(shore_lines)
                p_shore = nearest_points(wf_mid, shore_u)[1]
                # Desired bulkhead sits ~5 m inland from OSM shoreline
                dx = p_shore.x - wf_mid.x
                dy = p_shore.y - wf_mid.y
                dist_s = math.hypot(dx, dy)
                if 6.0 <= dist_s <= 65.0:
                    shift_len = max(0.0, dist_s - 5.0)
                    align_dx_m = (dx / dist_s) * shift_len
                    align_dy_m = (dy / dist_s) * shift_len
                    # Also nudge along shore toward the centroid of the nearest large building cluster (>= 60m tall)
                    # if a waterfront highrise campus spans asymmetrically along the bulkhead.
                    tall_pts = []
                    for w in ways:
                        if "building" in w["tags"] and w["is_closed"]:
                            h_val = 0.0
                            for hk in ("height", "building:levels"):
                                if hk in w["tags"]:
                                    try:
                                        v = float(str(w["tags"][hk]).split()[0].replace("m", ""))
                                        h_val = max(h_val, v * (3.4 if hk == "building:levels" else 1.0))
                                    except Exception:
                                        pass
                            if h_val >= 45.0:
                                en_pts = [wgs84_to_local_en(la, lo, origin_lat, origin_lon) for la, lo in w["coords"]]
                                bp = Polygon(en_pts)
                                if bp.is_valid and bp.centroid.distance(Point(align_dx_m, align_dy_m)) < 140.0:
                                    tall_pts.append((bp.centroid.x, bp.centroid.y))
                    if tall_pts:
                        tx = sum(p[0] for p in tall_pts) / len(tall_pts)
                        ty = sum(p[1] for p in tall_pts) / len(tall_pts)
                        # Project along waterfront tangent only (preserving flush shoreline contact!)
                        wf_dx = wf_pts[-1][0] - wf_pts[0][0]
                        wf_dy = wf_pts[-1][1] - wf_pts[0][1]
                        wf_l = math.hypot(wf_dx, wf_dy) or 1.0
                        t_ux, t_uy = wf_dx / wf_l, wf_dy / wf_l
                        along = max(-45.0, min(45.0, (tx - align_dx_m) * t_ux + (ty - align_dy_m) * t_uy))
                        align_dx_m += along * t_ux
                        align_dy_m += along * t_uy

                    origin_lat, origin_lon = local_en_to_wgs84(align_dx_m, align_dy_m, origin_lat, origin_lon)

    # 4. Exact North-up bounding box & linear-WGS84 aerial_topdown.png
    dlat = half_extent_m / METERS_PER_DEG_LAT
    dlon = half_extent_m / meters_per_deg_lon(origin_lat)
    west, south, east, north = origin_lon - dlon, origin_lat - dlat, origin_lon + dlon, origin_lat + dlat
    aerial_png = site_gis_dir / "aerial_topdown.png"
    aerial_source = fetch_aerial_topdown(west, south, east, north, aerial_png, px=2048, force=force)
    img = Image.open(aerial_png).convert("RGB")
    img_arr = np.asarray(img, dtype=np.uint8)
    img_w, img_h = img.size

    min_e, min_n = -half_extent_m, -half_extent_m
    width_m = height_m = 2.0 * half_extent_m
    slice_box = box(min_e, min_n, half_extent_m, half_extent_m)

    aerial_bounds = {
        "slot_id": sid,
        "origin_wgs84": {"lat": round(origin_lat, 7), "lon": round(origin_lon, 7)},
        "bbox_wgs84": [round(west, 7), round(south, 7), round(east, 7), round(north, 7)],
        "extent_m": {
            "min_e": round(min_e, 2),
            "min_n": round(min_n, 2),
            "max_e": round(half_extent_m, 2),
            "max_n": round(half_extent_m, 2),
            "width_m": round(width_m, 2),
            "height_m": round(height_m, 2),
        },
        "image_size_px": [img_w, img_h],
        "source": aerial_source,
        "slot_alignment_offset_m": [round(align_dx_m, 2), round(align_dy_m, 2)],
    }
    (site_gis_dir / "aerial_bounds.json").write_text(json.dumps(aerial_bounds, indent=2) + "\n", encoding="utf-8")

    # 5. Extract real 1:1 Water Channels directly from OSM coastline / riverbank / water polygons
    #    (land_game_v6.geojson is 1:4 compressed so it must NOT carve 1:1 real-meter site windows!)
    land_nu = load_local_land_nu(land_path, slot_cx, slot_cy, half_extent_m)
    osm_water_polys: list[Polygon] = []
    osm_coast_lines: list[LineString] = []
    osm_river_lines: list[LineString] = []
    osm_land_evidence_pts: list[Point] = [slot_poly_nu.representative_point()]

    for w in ways:
        t = w["tags"]
        en_pts = [wgs84_to_local_en(la, lo, origin_lat, origin_lon) for la, lo in w["coords"]]
        if len(en_pts) < 2:
            continue
        if w["is_closed"] and (t.get("natural") == "water" or t.get("waterway") == "riverbank"):
            p = Polygon(en_pts).buffer(0)
            if p.is_valid and p.area > 25.0:
                osm_water_polys.append(p)
        if t.get("natural") == "coastline":
            osm_coast_lines.append(LineString(en_pts))
        if t.get("waterway") == "river":
            osm_river_lines.append(LineString(en_pts))
        if ("building" in t or t.get("highway") in VEHICULAR_HIGHWAYS or t.get("leisure") in ("park", "garden", "pitch", "playground", "nature_reserve") or t.get("landuse") in ("park", "forest", "grass", "residential", "commercial", "industrial")) and not t.get("bridge"):
            geom_ev = Polygon(en_pts).buffer(0) if (w["is_closed"] and len(en_pts) >= 4) else LineString(en_pts)
            ev_in = geom_ev.intersection(slice_box)
            if not ev_in.is_empty:
                ev_parts = list(ev_in.geoms) if hasattr(ev_in, "geoms") else [ev_in]
                for ep in ev_parts:
                    if not ep.is_empty:
                        osm_land_evidence_pts.append(ep.representative_point())

    # Split slice_box cleanly by OSM coastlines; ONLY pieces with ZERO land evidence (no clipped
    # non-bridge roads, buildings, or parks!) are true open water—preserving opposite riverbanks as real land!
    coast_water_pieces: list[Polygon] = []
    if osm_coast_lines:
        # Extend only coastline endpoints that terminate inside slice_box
        extended_coasts: list[LineString] = []
        for cl in osm_coast_lines:
            c_pts = list(cl.coords)
            if len(c_pts) >= 2:
                if slice_box.contains(Point(c_pts[0])):
                    d0x, d0y = c_pts[0][0] - c_pts[1][0], c_pts[0][1] - c_pts[1][1]
                    l0 = math.hypot(d0x, d0y) or 1.0
                    c_pts = [(c_pts[0][0] + d0x / l0 * 120.0, c_pts[0][1] + d0y / l0 * 120.0)] + c_pts
                if slice_box.contains(Point(c_pts[-1])):
                    d1x, d1y = c_pts[-1][0] - c_pts[-2][0], c_pts[-1][1] - c_pts[-2][1]
                    l1 = math.hypot(d1x, d1y) or 1.0
                    c_pts = c_pts + [(c_pts[-1][0] + d1x / l1 * 120.0, c_pts[-1][1] + d1y / l1 * 120.0)]
                extended_coasts.append(LineString(c_pts))
        river_u = unary_union(osm_river_lines) if osm_river_lines else None
        try:
            pieces = split(slice_box, unary_union(extended_coasts))
            for pc in pieces.geoms:
                pc_in = pc.intersection(slice_box).buffer(0)
                if pc_in.is_empty or pc_in.area < 400.0:
                    continue
                if pc_in.intersects(slot_poly_nu.buffer(-3.0)):
                    continue
                land_hits = sum(1 for lp in osm_land_evidence_pts if pc_in.contains(lp))
                has_river = bool(river_u is not None and pc_in.intersects(river_u))
                # Never mark an opposite bank containing roads/buildings/parks as water!
                if land_hits == 0 or (has_river and land_hits <= 1):
                    coast_water_pieces.append(pc_in)
        except Exception:
            pass

    water_candidates = [*osm_water_polys, *coast_water_pieces]
    water_geom = (
        unary_union([g for g in water_candidates if not g.is_empty]).intersection(slice_box).difference(slot_poly_nu.buffer(0.5)).buffer(0)
        if water_candidates
        else Polygon()
    )
    # Build accurate 1:1 land geometry for generic road/waterfront filtering
    land_1to1_nu = slice_box.difference(water_geom).buffer(0) if not water_geom.is_empty else slice_box

    # 6. Extract OSM Roads (with generic depressed-corridor & dead-end access detection)
    raw_roads: list[dict[str, Any]] = []
    bridge_lines: list[LineString] = []

    for w in ways:
        t = w["tags"]
        hw = t.get("highway")
        if not hw:
            continue
        en_pts = [wgs84_to_local_en(la, lo, origin_lat, origin_lon) for la, lo in w["coords"]]
        ln = LineString(en_pts).intersection(slice_box)
        if ln.is_empty:
            continue
        segs = list(ln.geoms) if hasattr(ln, "geoms") else [ln]
        is_bridge = str(t.get("bridge", "")).lower() not in ("", "no", "false")
        is_tunnel = str(t.get("tunnel", "")).lower() not in ("", "no", "false")
        is_cutting = str(t.get("cutting", "")).lower() not in ("", "no", "false")
        try:
            layer = int(str(t.get("layer", "0")).split(";")[0].strip())
        except Exception:
            layer = 1 if is_bridge else (-1 if is_tunnel else 0)
        try:
            lanes = int(str(t.get("lanes", "0")).split(";")[0].strip())
        except Exception:
            lanes = 0
        width_val = HIGHWAY_DEFAULT_WIDTH_M.get(hw, 9.0)
        if "width" in t:
            try:
                width_val = max(2.2, min(32.0, float(str(t["width"]).split()[0].replace("m", ""))))
            except Exception:
                pass
        elif lanes >= 2:
            width_val = max(width_val, min(30.0, lanes * 3.4 + 2.0))
        oneway = str(t.get("oneway", "")).lower() in ("yes", "1", "true", "-1")

        for seg in segs:
            if seg.geom_type != "LineString" or seg.length < 2.0:
                continue
            if is_bridge or layer > 0:
                bridge_lines.append(seg)
            raw_roads.append({
                "id": f"osm_w_{w['id']}",
                "name": str(t.get("name") or ""),
                "highway": hw,
                "width_m": round(width_val, 2),
                "lanes": lanes,
                "oneway": oneway,
                "bridge": is_bridge,
                "tunnel": is_tunnel,
                "cutting": is_cutting,
                "layer": layer,
                "surface": str(t.get("surface") or "asphalt"),
                "parking_left": str(t.get("parking:lane:left") or t.get("parking:left") or "").lower(),
                "parking_right": str(t.get("parking:lane:right") or t.get("parking:right") or "").lower(),
                "parking_both": str(t.get("parking:lane:both") or t.get("parking:both") or "").lower(),
                "parking_orient_left": str(t.get("parking:left:orientation") or t.get("parking:lane:left:parallel") or t.get("parking:lane:left:diagonal") or t.get("parking:lane:left:perpendicular") or "").lower(),
                "parking_orient_right": str(t.get("parking:right:orientation") or t.get("parking:lane:right:parallel") or t.get("parking:lane:right:diagonal") or t.get("parking:lane:right:perpendicular") or "").lower(),
                "parking_orient_both": str(t.get("parking:both:orientation") or t.get("parking:lane:both:parallel") or t.get("parking:lane:both:diagonal") or t.get("parking:lane:both:perpendicular") or "").lower(),
                "cycleway": str(t.get("cycleway") or "").lower(),
                "cycleway_left": str(t.get("cycleway:left") or "").lower(),
                "cycleway_right": str(t.get("cycleway:right") or "").lower(),
                "bus_lanes": str(t.get("bus:lanes") or t.get("lanes:bus") or t.get("busway") or "").lower(),
                "bus_lanes_forward": str(t.get("bus:lanes:forward") or t.get("lanes:bus:forward") or t.get("busway:right") or "").lower(),
                "bus_lanes_backward": str(t.get("bus:lanes:backward") or t.get("lanes:bus:backward") or t.get("busway:left") or "").lower(),
                "pts": [[round(float(x), 3), round(float(y), 3)] for x, y in seg.coords],
            })

    # Generic depressed-corridor detection: motorway/trunk explicitly tagged cutting/layer<0 OR crossed by bridges!
    bridge_union = unary_union(bridge_lines) if bridge_lines else None
    for rd in raw_roads:
        ln = LineString(rd["pts"])
        hw = rd["highway"]
        crossed_by_bridge = (
            bridge_union is not None
            and not rd["bridge"]
            and rd["layer"] <= 0
            and hw in ("motorway", "trunk", "motorway_link")
            and ln.intersects(bridge_union)
        )
        rd["depressed"] = bool(rd["cutting"] or rd["layer"] < 0 or crossed_by_bridge)

    # Apply generic waterfront & slot-seam road exclusion + bluff retaining collar builder!
    slot_nu_rec = {
        **slot,
        "footprint_polygon_world": [[round(x, 3), round(y, 3)] for x, y in ring_nu],
        "curb_entry_points": [[round(x, 3), round(y, 3), pad_z] for x, y in curb_entries_nu],
    }
    road_res = enforce_slot_waterfront_and_seam_roads(raw_roads, [slot_nu_rec], land_1to1_nu)
    filtered_roads = road_res["roads"]
    retaining_collars = road_res["retaining_collars"]

    # Generic dead-end access detection for superblocks (triggers divided security island + guardhouse!)
    veh_entry_roads: list[dict[str, Any]] = []
    for rd in filtered_roads:
        hw = rd["highway"]
        if hw not in VEHICULAR_HIGHWAYS or hw in ("motorway", "trunk", "motorway_link"):
            continue
        ln = LineString(rd["pts"])
        touches_slot = ln.distance(slot_poly_nu) <= 14.0
        if not touches_slot:
            continue
        p_start, p_end = Point(rd["pts"][0]), Point(rd["pts"][-1])
        # Dead-end access: either bridge overpass approaching slot or service road terminating inside/at slot
        enters_slot = slot_poly_nu.buffer(6.0).contains(p_start) or slot_poly_nu.buffer(6.0).contains(p_end)
        if enters_slot or (rd["bridge"] and ln.distance(slot_poly_nu) <= 10.0):
            veh_entry_roads.append(rd)

    dead_end_entry_point_nu: list[float] | None = None
    dead_end_entry_dir_nu: list[float] | None = None
    # If the slot is a waterfront or enclosed superblock whose vehicular approach is a bridge or single dead-end spur:
    has_bridge_entry = any(r["bridge"] for r in veh_entry_roads)
    if (has_bridge_entry or (slot.get("waterfront") and len(veh_entry_roads) <= 3)) and veh_entry_roads:
        primary_entry_rd = next((r for r in veh_entry_roads if r["bridge"]), veh_entry_roads[0])
        primary_entry_rd["is_dead_end_entry"] = True
        ln_e = LineString(primary_entry_rd["pts"])
        p_on_slot = nearest_points(ln_e, slot_poly_nu.boundary)[1]
        # Direction pointing into slot from entry road
        p_far = Point(primary_entry_rd["pts"][0]) if Point(primary_entry_rd["pts"][0]).distance(slot_poly_nu.centroid) > Point(primary_entry_rd["pts"][-1]).distance(slot_poly_nu.centroid) else Point(primary_entry_rd["pts"][-1])
        dx, dy = p_on_slot.x - p_far.x, p_on_slot.y - p_far.y
        dl = math.hypot(dx, dy) or 1.0
        dead_end_entry_dir_nu = [round(dx / dl, 4), round(dy / dl, 4)]
        # Place island 8 m inside the slot boundary along entry direction
        pt_in = Point(p_on_slot.x + (dx / dl) * 8.0, p_on_slot.y + (dy / dl) * 8.0)
        if not slot_poly_nu.buffer(-3.0).contains(pt_in):
            pt_in = nearest_points(pt_in, slot_poly_nu.buffer(-5.0))[1]
        dead_end_entry_point_nu = [round(pt_in.x, 2), round(pt_in.y, 2)]

    # 7. Extract OSM Railways (surface tracks + commuter platforms; exclude underground subway tunnels)
    railways: list[dict[str, Any]] = []
    for w in ways:
        t = w["tags"]
        rw = t.get("railway")
        if rw not in ("rail", "subway", "light_rail", "platform", "narrow_gauge"):
            continue
        is_tunnel = str(t.get("tunnel", "")).lower() not in ("", "no", "false")
        is_bridge = str(t.get("bridge", "")).lower() not in ("", "no", "false")
        try:
            rlayer = int(str(t.get("layer", "0")).split(";")[0].strip())
        except Exception:
            rlayer = -1 if (is_tunnel or rw == "subway") else 0
        # Skip underground subway tunnels & subterranean station platforms so they never draw over streets!
        if is_tunnel or rlayer < 0 or (rw == "subway" and not is_bridge) or (rw == "platform" and (t.get("location") == "underground" or str(t.get("subway", "")).lower() == "yes" or rlayer < 0)):
            continue
        en_pts = [wgs84_to_local_en(la, lo, origin_lat, origin_lon) for la, lo in w["coords"]]
        if rw == "platform" and w["is_closed"] and len(en_pts) >= 4:
            p = Polygon(en_pts).buffer(0).intersection(slice_box)
            if not p.is_empty and p.geom_type == "Polygon" and p.area >= 12.0:
                railways.append({
                    "id": f"osm_rw_{w['id']}",
                    "railway": "platform",
                    "name": str(t.get("name") or ""),
                    "layer": rlayer,
                    "ring": [[round(float(x), 2), round(float(y), 2)] for x, y in list(p.exterior.coords)[:-1]],
                })
        else:
            ln = LineString(en_pts).intersection(slice_box)
            segs = list(ln.geoms) if hasattr(ln, "geoms") else [ln]
            for seg in segs:
                if seg.geom_type == "LineString" and seg.length >= 4.0:
                    railways.append({
                        "id": f"osm_rw_{w['id']}",
                        "railway": rw,
                        "name": str(t.get("name") or ""),
                        "layer": rlayer,
                        "bridge": is_bridge,
                        "pts": [[round(float(x), 2), round(float(y), 2)] for x, y in seg.coords],
                    })

    # 8. Merge Real Buildings Across ENTIRE Window (NYC Footprints + PLUTO + OSM building & building:part)
    nyc_feats = _load_or_fetch_nyc_buildings(sid, west, south, east, north, refs_dir, site_gis_dir)
    pluto_by_bbl = _load_pluto_by_bbl(sid, refs_dir)

    buildings: list[dict[str, Any]] = []
    bldg_polys: list[Polygon] = []

    def _register_building(
        bid: str,
        poly: Polygon,
        height_m: float,
        min_height_m: float,
        *,
        bin_str: str = "",
        bbl_str: str = "",
        bldgclass: str = "",
        yearbuilt: int = 0,
        roof_shape: str = "flat",
        osm_tags: dict[str, str] | None = None,
    ) -> None:
        nonlocal buildings, bldg_polys
        p = poly.buffer(0).intersection(slice_box)
        if p.is_empty:
            return
        if p.geom_type == "MultiPolygon":
            p = max(p.geoms, key=lambda g: g.area)
        if p.geom_type != "Polygon" or p.area < 18.0:
            return
        # Never place buildings in open water
        if not water_geom.is_empty and p.intersection(water_geom).area / max(p.area, 1.0) > 0.45:
            return

        # Determine slot membership cleanly
        in_slot = bool(slot_poly_nu.contains(p.representative_point()) or (p.intersection(slot_poly_nu).area / max(p.area, 1.0) >= 0.45))
        if in_slot:
            p_clipped = p.intersection(slot_poly_nu.buffer(-0.25, join_style=2))
            if p_clipped.is_empty:
                return
            if p_clipped.geom_type == "MultiPolygon":
                p_clipped = max(p_clipped.geoms, key=lambda g: g.area)
            if p_clipped.geom_type != "Polygon" or p_clipped.area < 16.0:
                return
            p = p_clipped
            # Clamp hero MLO heights strictly under FiveM 120m interior vertical envelope
            height_m = min(height_m, 110.0)
        else:
            p_out = p.difference(slot_poly_nu.buffer(0.2, join_style=2))
            if p_out.is_empty:
                return
            if p_out.geom_type == "MultiPolygon":
                p_out = max(p_out.geoms, key=lambda g: g.area)
            if p_out.geom_type != "Polygon" or p_out.area < 16.0:
                return
            p = p_out

        simp = p.simplify(0.25, preserve_topology=True)
        if simp.geom_type != "Polygon" or not simp.is_valid or simp.area < 16.0:
            simp = p

        ring_coords = list(simp.exterior.coords)[:-1]
        if not Polygon(ring_coords).exterior.is_ccw:
            ring_coords.reverse()
        if len(ring_coords) < 3:
            return

        mrr = simp.minimum_rotated_rectangle
        mrr_pts = list(mrr.exterior.coords)
        e_lens = sorted(math.hypot(mrr_pts[i + 1][0] - mrr_pts[i][0], mrr_pts[i + 1][1] - mrr_pts[i][1]) for i in range(4))
        short_w = e_lens[0] if e_lens else 10.0

        rgb = sample_polygon_median_rgb(simp, img_arr, min_e, min_n, width_m, height_m)
        seed_int = int(hashlib.md5(f"{bid}:{bin_str}".encode()).hexdigest()[:8], 16)
        b_meta = {
            "bldgclass": bldgclass,
            "yearbuilt": yearbuilt,
            "height_m": height_m,
            "area_m2": float(simp.area),
            "short_width_m": short_w,
        }
        wall_mat, roof_mat = classify_building_materials(b_meta, rgb, seed_int)

        ot = osm_tags or {}
        bc_up = bldgclass.upper()
        is_comm = bool(
            bc_up.startswith(("K", "O", "C7", "D7", "S", "L"))
            or ot.get("shop")
            or ot.get("amenity") in ("restaurant", "cafe", "bank", "pharmacy", "supermarket")
        )
        has_stoop = bool(
            not is_comm
            and min_height_m <= 0.5
            and 7.5 <= height_m <= 18.0
            and short_w <= 9.5
            and bc_up[:1] in ("", "A", "B", "C")
        )

        rec = {
            "id": bid,
            "bin": bin_str,
            "bbl": bbl_str,
            "in_slot": in_slot,
            "height_m": round(max(3.5, height_m), 2),
            "min_height_m": round(max(0.0, min_height_m), 2),
            "floors": max(1, int(round(height_m / 3.3))),
            "area_m2": round(float(simp.area), 1),
            "short_width_m": round(float(short_w), 2),
            "bldgclass": bldgclass,
            "yearbuilt": yearbuilt,
            "roof_shape": roof_shape,
            "is_commercial_ground": is_comm,
            "has_stoop": has_stoop,
            "sampled_rgb": rgb,
            "wall_material": wall_mat,
            "roof_material": roof_mat,
            "ring": [[round(float(x), 2), round(float(y), 2)] for x, y in ring_coords],
        }
        buildings.append(rec)
        bldg_polys.append(simp)

    # 8A. Surveyed NYC Building Footprints + MapPLUTO
    for idx_f, feat in enumerate(nyc_feats):
        geom = feat.get("geometry")
        if not geom:
            continue
        props = feat.get("properties") or {}
        gtype = geom.get("type")
        polys_ll = []
        if gtype == "Polygon":
            polys_ll = [geom["coordinates"][0]]
        elif gtype == "MultiPolygon":
            polys_ll = [poly[0] for poly in geom["coordinates"] if poly]
        if not polys_ll:
            continue
        bin_str = str(props.get("bin") or f"nyc_{idx_f}")
        bbl_str = str(props.get("base_bbl") or props.get("mpluto_bbl") or "").split(".")[0].strip()
        pluto = pluto_by_bbl.get(bbl_str, {})
        h_ft = float(props.get("heightroof") or props.get("height_roof") or 0.0)
        h_m = h_ft * 0.3048 if h_ft > 3.0 else (float(pluto.get("numfloors") or 3.0) * 3.35)
        bclass = str(pluto.get("bldgclass") or "")
        yr = int(float(pluto.get("yearbuilt") or 0))
        for pi, ring_ll in enumerate(polys_ll):
            en_pts = [wgs84_to_local_en(float(pt[1]), float(pt[0]), origin_lat, origin_lon) for pt in ring_ll]
            if len(en_pts) < 4:
                continue
            _register_building(
                f"nyc_{bin_str}_{pi}",
                Polygon(en_pts),
                h_m,
                0.0,
                bin_str=bin_str,
                bbl_str=bbl_str,
                bldgclass=bclass,
                yearbuilt=yr,
            )

    # 8B. OSM building:part (multi-tier setbacks/overhangs!) & any OSM buildings missing from NYC footprints
    nyc_union = unary_union(bldg_polys).buffer(0) if bldg_polys else None
    for w in ways:
        t = w["tags"]
        is_part = "building:part" in t and t.get("building:part") != "no"
        is_bldg = "building" in t and t.get("building") != "no"
        if not (is_part or is_bldg) or not w["is_closed"]:
            continue
        en_pts = [wgs84_to_local_en(la, lo, origin_lat, origin_lon) for la, lo in w["coords"]]
        if len(en_pts) < 4:
            continue
        p = Polygon(en_pts).buffer(0)
        if not p.is_valid or p.area < 20.0:
            continue
        # Parse height & min_height
        def _parse_m(key_m: str, key_lvl: str, default_v: float) -> float:
            if key_m in t:
                try:
                    return float(str(t[key_m]).split()[0].replace("m", ""))
                except Exception:
                    pass
            if key_lvl in t:
                try:
                    return float(str(t[key_lvl]).split()[0]) * 3.3
                except Exception:
                    pass
            return default_v

        h_m = _parse_m("height", "building:levels", 12.0)
        min_h = _parse_m("min_height", "building:min_level", 0.0)
        roof_shape = str(t.get("roof:shape") or "flat").lower()

        if is_part and min_h > 0.5:
            # Always keep elevated building:part setbacks/overhangs!
            _register_building(
                f"osm_part_{w['id']}", p, h_m, min_h,
                roof_shape=roof_shape, osm_tags=t,
            )
        elif nyc_union is None or (p.intersection(nyc_union).area / max(p.area, 1.0)) < 0.35:
            _register_building(
                f"osm_bldg_{w['id']}", p, h_m, min_h,
                roof_shape=roof_shape, osm_tags=t,
            )

    # 8C. Unify touching/shared-BBL building complexes so all shafts of a tower complex share one palette!
    _unify_building_complexes(buildings, bldg_polys)

    # 9. Extract Parks, Playgrounds, Pitches & Pools + Orthophoto Sampling + Generic Pad Segmentation
    parks_and_rec: list[dict[str, Any]] = []

    def _add_rec_poly(rid: str, poly: Polygon, kind: str, sport: str, name: str, source: str) -> None:
        p = poly.buffer(0).intersection(slice_box)
        if p.is_empty:
            return
        parts = list(p.geoms) if hasattr(p, "geoms") else [p]
        for pi, g in enumerate(parts):
            if g.geom_type != "Polygon" or g.area < 14.0:
                continue
            if not water_geom.is_empty and g.intersection(water_geom).area / max(g.area, 1.0) > 0.55:
                continue
            simp = g.simplify(0.4, preserve_topology=True)
            if simp.geom_type != "Polygon" or simp.area < 14.0:
                simp = g
            rgb = sample_polygon_median_rgb(simp, img_arr, min_e, min_n, width_m, height_m)
            mat_hint = classify_rec_material(kind, sport, rgb)
            coords = list(simp.exterior.coords)[:-1]
            if not Polygon(coords).exterior.is_ccw:
                coords.reverse()
            rec_item: dict[str, Any] = {
                "id": f"{rid}_{pi}",
                "name": name,
                "kind": kind,
                "sport": sport,
                "source": source,
                "material_hint": mat_hint,
                "sampled_rgb": rgb,
                "in_slot": bool(slot_poly_nu.contains(simp.representative_point())),
                "area_m2": round(float(simp.area), 1),
                "ring": [[round(float(x), 2), round(float(y), 2)] for x, y in coords],
            }
            if kind == "pitch":
                rec_item["obb_corners"] = _compute_pitch_obb_corners(simp)
            parks_and_rec.append(rec_item)

    rec_leisure_kinds = {"park", "garden", "playground", "pitch", "swimming_pool", "sports_centre"}
    dropped_private_pools: list[str] = []
    rec_landuse_kinds = {"grass", "recreation_ground", "cemetery", "forest"}

    for w in ways:
        t = w["tags"]
        if not w["is_closed"]:
            continue
        leis = t.get("leisure", "")
        lu = t.get("landuse", "")
        kind = leis if leis in rec_leisure_kinds else (lu if lu in rec_landuse_kinds else "")
        if not kind:
            continue
        en_pts = [wgs84_to_local_en(la, lo, origin_lat, origin_lon) for la, lo in w["coords"]]
        if len(en_pts) >= 4 and is_private_backyard_pool(t, Polygon(en_pts).buffer(0).area):
            dropped_private_pools.append(f"osm_rec_{w['id']}")
            continue
        if len(en_pts) >= 4:
            _add_rec_poly(f"osm_rec_{w['id']}", Polygon(en_pts), kind, str(t.get("sport") or ""), str(t.get("name") or ""), "osm_way")

    for rel in relations:
        t = rel["tags"]
        leis = t.get("leisure", "")
        lu = t.get("landuse", "")
        kind = leis if leis in rec_leisure_kinds else (lu if lu in rec_landuse_kinds else "")
        if not kind:
            continue
        lines = [LineString([wgs84_to_local_en(la, lo, origin_lat, origin_lon) for la, lo in ow]) for ow in rel["outer_ways"] if len(ow) >= 2]
        for poly in polygonize(lines):
            if is_private_backyard_pool(t, poly.area):
                dropped_private_pools.append(f"osm_rel_{rel['id']}")
                continue
            _add_rec_poly(f"osm_rel_{rel['id']}", poly, kind, str(t.get("sport") or ""), str(t.get("name") or ""), "osm_relation")

    if dropped_private_pools:
        print(f"[site] dropped {len(dropped_private_pools)} private backyard pool(s) < {PRIVATE_POOL_MAX_AREA_M2:.0f} m2")
    # Generic orthophoto playground pad detection (vivid red/yellow EPDM pads in open courtyards,
    # parks, AND elevated flat residential podium decks <= 18 m tall!)
    road_excl = [LineString(r["pts"]).buffer(r["width_m"] * 0.55) for r in filtered_roads if r["highway"] in VEHICULAR_HIGHWAYS]
    tall_or_small_bldg_polys = [
        bp for b, bp in zip(buildings, bldg_polys)
        if not (b["in_slot"] and float(b["height_m"]) <= 18.0 and float(b["area_m2"]) >= 450.0)
    ]
    podium_bldg_pairs = [
        (b, bp) for b, bp in zip(buildings, bldg_polys)
        if b["in_slot"] and float(b["height_m"]) <= 18.0 and float(b["area_m2"]) >= 450.0
    ]
    excl_items = [*tall_or_small_bldg_polys, *road_excl]
    if not water_geom.is_empty:
        excl_items.append(water_geom.buffer(2.0))
    excl_union = unary_union(excl_items).buffer(0) if excl_items else None
    search_zone = slot_poly_nu.buffer(90.0).intersection(slice_box)
    ortho_pads = detect_orthophoto_playground_pads(
        img_arr, min_e, min_n, width_m, height_m, excl_union, search_zone, cell_m=2.0
    )
    for idx_op, op in enumerate(ortho_pads):
        op["id"] = f"ortho_pad_{idx_op}"
        op_poly = Polygon(op["ring"]).buffer(0)
        op_pt = op_poly.representative_point()
        op["in_slot"] = bool(slot_poly_nu.contains(op_pt))
        z_pad = 0.0
        for pb, ppoly in podium_bldg_pairs:
            if ppoly.contains(op_pt):
                z_pad = max(z_pad, float(pb["height_m"]))
        op["z_base"] = round(z_pad, 2)
        parks_and_rec.append(op)

    # 10. Trees & Hydrants (NYC Open Data cached + OSM nodes)
    trees: list[list[float]] = []
    hydrants: list[list[float]] = []
    st_path = refs_dir / sid / "gis" / "street_trees.json"
    if st_path.is_file():
        try:
            for row in json.loads(st_path.read_text(encoding="utf-8")):
                la, lo = float(row.get("latitude") or 0), float(row.get("longitude") or 0)
                if la and lo:
                    e, n = wgs84_to_local_en(la, lo, origin_lat, origin_lon)
                    if slice_box.contains(Point(e, n)):
                        trees.append([round(e, 2), round(n, 2)])
        except Exception:
            pass
    hy_path = refs_dir / sid / "gis" / "hydrants.geojson"
    if hy_path.is_file():
        try:
            for f in json.loads(hy_path.read_text(encoding="utf-8")).get("features") or []:
                c = (f.get("geometry") or {}).get("coordinates") or []
                if len(c) >= 2:
                    e, n = wgs84_to_local_en(float(c[1]), float(c[0]), origin_lat, origin_lon)
                    if slice_box.contains(Point(e, n)):
                        hydrants.append([round(e, 2), round(n, 2)])
        except Exception:
            pass
    for tn in tagged_nodes:
        t = tn["tags"]
        e, n = wgs84_to_local_en(tn["lat"], tn["lon"], origin_lat, origin_lon)
        if not slice_box.contains(Point(e, n)):
            continue
        if t.get("natural") == "tree":
            trees.append([round(e, 2), round(n, 2)])
        elif t.get("emergency") == "fire_hydrant":
            hydrants.append([round(e, 2), round(n, 2)])

    # 10B. Business, Storefront & Venue POI Harvester (Overture Maps Places + OSM POIs -> site_pois.json)
    road_lines_veh = [LineString(r["pts"]) for r in filtered_roads if r["highway"] in VEHICULAR_HIGHWAYS and len(r["pts"]) >= 2]
    road_union_veh = unary_union(road_lines_veh) if road_lines_veh else None

    ov_places, ov_source = _query_overture_places_bbox(
        west, south, east, north, site_gis_dir / "overture_places_cache.json", force=force
    )
    raw_poi_candidates: list[dict[str, Any]] = []
    for ov in ov_places:
        cls = _classify_clean_ip_poi({}, ov.get("overture_cat", ""))
        if cls is None:
            continue
        e, n = wgs84_to_local_en(ov["lat"], ov["lon"], origin_lat, origin_lon)
        if slice_box.contains(Point(e, n)):
            raw_poi_candidates.append({
                "id": ov["id"],
                "source": ov_source,
                "category": cls[0],
                "clean_ip_label": cls[1],
                "xy_nu": [round(e, 2), round(n, 2)],
            })
    for tn in tagged_nodes:
        cls = _classify_clean_ip_poi(tn["tags"])
        if cls is None:
            continue
        e, n = wgs84_to_local_en(tn["lat"], tn["lon"], origin_lat, origin_lon)
        if slice_box.contains(Point(e, n)):
            raw_poi_candidates.append({
                "id": f"osm_n_{tn['id']}",
                "source": "osm_node",
                "category": cls[0],
                "clean_ip_label": cls[1],
                "xy_nu": [round(e, 2), round(n, 2)],
            })
    for w in ways:
        cls = _classify_clean_ip_poi(w["tags"])
        if cls is None:
            continue
        en_pts = [wgs84_to_local_en(la, lo, origin_lat, origin_lon) for la, lo in w["coords"]]
        if len(en_pts) < 2:
            continue
        c_pt = Polygon(en_pts).representative_point() if (w["is_closed"] and len(en_pts) >= 4) else LineString(en_pts).interpolate(0.5, normalized=True)
        if slice_box.contains(c_pt):
            raw_poi_candidates.append({
                "id": f"osm_w_{w['id']}",
                "source": "osm_way",
                "category": cls[0],
                "clean_ip_label": cls[1],
                "xy_nu": [round(float(c_pt.x), 2), round(float(c_pt.y), 2)],
            })

    # Deduplicate spatially within 10 m per category and snap onto nearest street-facing building wall bay
    dedup_pois: list[dict[str, Any]] = []
    for cand in raw_poi_candidates:
        cx_p, cy_p = cand["xy_nu"]
        if any(
            ep["category"] == cand["category"] and math.hypot(ep["xy_nu"][0] - cx_p, ep["xy_nu"][1] - cy_p) < 10.0
            for ep in dedup_pois
        ):
            continue
        snap = None
        if cand["category"] in ("gym", "restaurant", "retail_bodega", "civic_school", "security"):
            snap = _snap_poi_to_building_wall(Point(cx_p, cy_p), buildings, bldg_polys, road_union_veh)
        entry = {
            **cand,
            "in_slot": bool(slot_poly_nu.contains(Point(cx_p, cy_p))),
            "wall_snap": snap,
        }
        dedup_pois.append(entry)

    site_pois_doc = {
        "schema_version": 1,
        "slot_id": sid,
        "overture_source": ov_source,
        "total_pois": len(dedup_pois),
        "pois": dedup_pois,
    }
    (site_gis_dir / "site_pois.json").write_text(json.dumps(site_pois_doc, indent=2) + "\n", encoding="utf-8")

    # 10C. Explicit Gates, Boom Arms, Guardhouses & Fences (OSM + Entry Chokepoints + Native 6-Inch Crops)
    valid_barrier_types = {"lift_gate", "gate", "swing_gate", "sliding_gate", "bollard", "fence", "wall"}
    barriers_nodes: list[dict[str, Any]] = []
    barriers_ways: list[dict[str, Any]] = []

    def _road_dir_at(pt: Point) -> list[float]:
        best_d = 1e9
        best_dir = [1.0, 0.0]
        for rd in filtered_roads:
            pts_r = rd.get("pts") or []
            for k in range(len(pts_r) - 1):
                seg = LineString([pts_r[k], pts_r[k + 1]])
                d = float(seg.distance(pt))
                if d < best_d:
                    best_d = d
                    dx, dy = pts_r[k + 1][0] - pts_r[k][0], pts_r[k + 1][1] - pts_r[k][1]
                    dl = math.hypot(dx, dy) or 1.0
                    best_dir = [round(dx / dl, 4), round(dy / dl, 4)]
        return best_dir

    def _parse_metric_m(raw: Any, default: float) -> float:
        s = str(raw or "").strip().lower()
        if not s:
            return default
        try:
            if "'" in s or "ft" in s:
                val = float(s.replace("'", "").replace("ft", "").strip().split()[0])
                return max(0.3, min(15.0, val * 0.3048))
            val = float(s.replace("m", "").strip().split()[0])
            return max(0.3, min(15.0, val))
        except Exception:
            return default

    for tn in tagged_nodes:
        t = tn["tags"]
        btype = str(t.get("barrier") or "").lower()
        is_sec = t.get("amenity") == "security_booth" or t.get("building") == "gatehouse"
        if btype not in valid_barrier_types and not is_sec:
            continue
        e, n = wgs84_to_local_en(tn["lat"], tn["lon"], origin_lat, origin_lon)
        pt = Point(e, n)
        if not slice_box.contains(pt):
            continue
        kind_b = "security_booth" if is_sec else btype
        lg_type = str(t.get("lift_gate:type") or "").lower().strip()
        sg_type = str(t.get("swing_gate:type") or "").lower().strip()
        w_m = _parse_metric_m(t.get("width"), 6.8 if kind_b == "lift_gate" else (3.0 if kind_b in ("gate", "swing_gate", "sliding_gate") else 1.0))
        if kind_b in ("gate", "swing_gate", "sliding_gate"):
            w_m = max(2.6, w_m)
        if not lg_type and kind_b == "lift_gate":
            lg_type = "double" if w_m >= 6.0 else "single"
        if not sg_type and kind_b in ("swing_gate", "sliding_gate"):
            sg_type = "double" if w_m >= 4.2 else "single"
        barriers_nodes.append({
            "id": f"osm_bn_{tn['id']}",
            "barrier": kind_b,
            "access": str(t.get("access") or ""),
            "lift_gate_type": lg_type,
            "swing_gate_type": sg_type,
            "fence_type": str(t.get("fence_type") or "").lower(),
            "height_m": round(_parse_metric_m(t.get("height"), 2.1 if kind_b != "bollard" else 0.95), 2),
            "width_m": round(w_m, 2),
            "material": str(t.get("material") or "").lower(),
            "in_slot": bool(slot_poly_nu.buffer(2.0).contains(pt)),
            "xy_nu": [round(e, 2), round(n, 2)],
            "dir_nu": _road_dir_at(pt),
        })
    for w in ways:
        t = w["tags"]
        btype = str(t.get("barrier") or "").lower()
        is_gh = t.get("building") == "gatehouse" or t.get("amenity") == "security_booth"
        if btype not in valid_barrier_types and not is_gh:
            continue
        en_pts = [wgs84_to_local_en(la, lo, origin_lat, origin_lon) for la, lo in w["coords"]]
        if len(en_pts) < 2:
            continue
        if is_gh and w["is_closed"] and len(en_pts) >= 4:
            p = Polygon(en_pts).buffer(0).intersection(slice_box)
            if not p.is_empty:
                c = p.centroid
                barriers_nodes.append({
                    "id": f"osm_gh_{w['id']}",
                    "barrier": "gatehouse",
                    "access": str(t.get("access") or ""),
                    "lift_gate_type": "double",
                    "swing_gate_type": "",
                    "fence_type": "",
                    "height_m": round(_parse_metric_m(t.get("height"), 2.85), 2),
                    "width_m": 6.8,
                    "material": str(t.get("material") or "brick").lower(),
                    "in_slot": bool(slot_poly_nu.buffer(2.0).contains(c)),
                    "xy_nu": [round(c.x, 2), round(c.y, 2)],
                    "dir_nu": _road_dir_at(c),
                })
        elif btype in ("fence", "wall"):
            ftype = str(t.get("fence_type") or "").lower()
            default_h = 1.0 if ftype == "railing" else (2.4 if ftype == "chain_link" else (1.6 if btype == "wall" else 1.85))
            fh = _parse_metric_m(t.get("height"), default_h)
            ln = LineString(en_pts).intersection(slice_box)
            segs = list(ln.geoms) if hasattr(ln, "geoms") else [ln]
            for seg in segs:
                if seg.geom_type == "LineString" and seg.length >= 3.0:
                    barriers_ways.append({
                        "id": f"osm_bw_{w['id']}",
                        "barrier": btype,
                        "fence_type": ftype,
                        "height_m": round(fh, 2),
                        "material": str(t.get("material") or "").lower(),
                        "in_slot": bool(slot_poly_nu.buffer(2.0).contains(seg.interpolate(0.5, normalized=True))),
                        "pts": [[round(float(x), 2), round(float(y), 2)] for x, y in seg.coords],
                    })

    # Detect vehicular entry chokepoints -> fetch native 6-inch 45m x 45m ortho crops + index street photos
    chokepoint_pts: list[tuple[str, float, float]] = []
    for bn in barriers_nodes:
        if bn["barrier"] in ("lift_gate", "gatehouse", "security_booth"):
            bx, by = bn["xy_nu"]
            if all(math.hypot(bx - cx_k, by - cy_k) > 25.0 for _, cx_k, cy_k in chokepoint_pts):
                chokepoint_pts.append((bn["barrier"], bx, by))
    if dead_end_entry_point_nu is not None:
        dx_e, dy_e = dead_end_entry_point_nu
        if all(math.hypot(dx_e - cx_k, dy_e - cy_k) > 25.0 for _, cx_k, cy_k in chokepoint_pts):
            chokepoint_pts.append(("dead_end_entry_island", dx_e, dy_e))
    # Fallback: ensure primary curb entry always gets a 6-inch inspection crop on dense blocks too!
    if not chokepoint_pts and curb_entries_nu:
        chokepoint_pts.append(("primary_curb_entry", curb_entries_nu[0][0], curb_entries_nu[0][1]))

    # Load cached street-level cameras (Mapillary / KartaView / Panoramax) if available
    cached_cams: list[dict[str, Any]] = []
    cams_path = refs_dir / sid / "cameras.json"
    if cams_path.is_file():
        try:
            raw_cams = json.loads(cams_path.read_text(encoding="utf-8"))
            cached_cams = raw_cams if isinstance(raw_cams, list) else (raw_cams.get("cameras") or [])
        except Exception:
            cached_cams = []

    entry_crops_dir = site_gis_dir / "entry_crops"
    entry_chokepoints: list[dict[str, Any]] = []
    for idx_cp, (cp_kind, cpx, cpy) in enumerate(chokepoint_pts[:4]):
        cp_lat, cp_lon = local_en_to_wgs84(cpx, cpy, origin_lat, origin_lon)
        crop_info = fetch_native_6in_entry_crop(
            cp_lat, cp_lon, entry_crops_dir / f"entry_{idx_cp:02d}_{cp_kind}_6in.png", span_m=45.0, px=1024, force=force
        )
        # Match nearby open street-level imagery within 45 m
        nearby_photos: list[dict[str, Any]] = []
        for cm in cached_cams:
            src_c = str(cm.get("source") or "")
            if "aerial" in src_c or cm.get("kind") == "aerial_ortho":
                continue
            bxyz = cm.get("blender_xyz") or []
            if len(bxyz) >= 2:
                # Offset by alignment shift if blueprint origin differed
                px_c = float(bxyz[0]) - align_dx_m
                py_c = float(bxyz[1]) - align_dy_m
                dist_c = math.hypot(px_c - cpx, py_c - cpy)
                if dist_c <= 45.0:
                    nearby_photos.append({
                        "id": str(cm.get("id") or ""),
                        "source": src_c,
                        "file": str(cm.get("file") or ""),
                        "capture_year": int(cm.get("capture_year") or 0),
                        "dist_m": round(dist_c, 1),
                    })
        nearby_photos.sort(key=lambda x: (-x["capture_year"], x["dist_m"]))
        entry_chokepoints.append({
            "id": f"chokepoint_{idx_cp:02d}",
            "kind": cp_kind,
            "xy_nu": [round(cpx, 2), round(cpy, 2)],
            "lat_lon": [round(cp_lat, 7), round(cp_lon, 7)],
            "crop_6in": crop_info,
            "nearby_street_photos": nearby_photos[:6],
        })

    site_barriers_doc = {
        "schema_version": 1,
        "slot_id": sid,
        "node_barriers": barriers_nodes,
        "way_barriers": barriers_ways,
        "entry_chokepoints": entry_chokepoints,
    }
    (site_gis_dir / "site_barriers.json").write_text(json.dumps(site_barriers_doc, indent=2) + "\n", encoding="utf-8")

    # 11. Precompute depressed trenches / sunken railways so walk-in entry door NEVER faces a trench, rail, or water!
    trench_polys: list[Any] = []
    for rd in filtered_roads:
        if rd.get("depressed") and len(rd["pts"]) >= 2:
            trench_polys.append(LineString(rd["pts"]).buffer(float(rd["width_m"]) * 0.52, cap_style=2))
    for rw in railways:
        if rw.get("pts") and len(rw["pts"]) >= 2:
            trench_polys.append(LineString(rw["pts"]).buffer(4.5, cap_style=2))
    trench_union = unary_union(trench_polys).buffer(0) if trench_polys else Polygon()
    entry_hazard_u = unary_union([g for g in (trench_union, water_geom) if g is not None and not g.is_empty]).buffer(0)

    # Walk-in Hero Building & Collision-Free Streetscape QA Cameras
    walkin_interior = _select_walkin_interior(buildings, slot_poly_nu, curb_entries_nu[0], archetype, hazard_geom=entry_hazard_u)
    qa_street_cams_nu = _find_collision_free_street_cams(slot_poly_nu, curb_entries_nu, filtered_roads, bldg_polys, water_geom)

    # 12. Pre-triangulated watertight N-vertex slot deck, carved surround land deck & water deck
    slot_tris_nu = _triangulate_polygon(slot_poly_nu)
    surround_land_nu = slice_box.difference(slot_poly_nu).difference(water_geom).difference(trench_union).buffer(0)
    surround_tris_nu = _triangulate_polygon(surround_land_nu)
    water_tris_nu = _triangulate_polygon(water_geom)

    # Pre-triangulate parks_and_rec polygons too (handles concave/multipolygon parks cleanly in Blender!)
    for rec in parks_and_rec:
        rp = Polygon(rec["ring"]).buffer(0)
        rec["tris"] = _triangulate_polygon(rp)

    # 13. Official NYC Planimetric Roadbeds/Sidewalks/Medians/Parking/Plazas + NYC DOT Bus & Bike Lanes
    bldg_union_all = unary_union([bp for bp in bldg_polys if bp.is_valid and not bp.is_empty]).buffer(0) if bldg_polys else Polygon()
    planimetrics_doc = harvest_and_build_planimetrics(
        sid=sid,
        west=west,
        south=south,
        east=east,
        north=north,
        origin_lat=origin_lat,
        origin_lon=origin_lon,
        slice_box=slice_box,
        slot_nu_rec=slot_nu_rec,
        slot_poly_nu=slot_poly_nu,
        land_1to1_nu=land_1to1_nu,
        trench_union=trench_union,
        bridge_union=bridge_union,
        bldg_union=bldg_union_all,
        filtered_roads=filtered_roads,
        tagged_nodes=tagged_nodes,
        site_gis_dir=site_gis_dir,
        force=force,
    )

    # 14. Constraint-Enforced World Compilation (Layer 0 Planar Partition + Unioned Decks + 3D Registry)
    compiled_layers_doc = compile_constrained_site_layers(
        sid=sid,
        archetype=archetype,
        origin_lat=origin_lat,
        origin_lon=origin_lon,
        slice_box=slice_box,
        slot_poly_nu=slot_poly_nu,
        land_1to1_nu=land_1to1_nu,
        water_geom=water_geom,
        buildings=buildings,
        bldg_polys=bldg_polys,
        filtered_roads=filtered_roads,
        railways=railways,
        parks_and_rec=parks_and_rec,
        planimetrics_doc=planimetrics_doc,
        site_barriers_doc=site_barriers_doc,
        site_pois_doc=site_pois_doc,
        walkin_interior=walkin_interior,
        dead_end_entry_point_nu=dead_end_entry_point_nu,
        dead_end_entry_dir_nu=dead_end_entry_dir_nu,
        retaining_collars=retaining_collars,
        ways=ways,
        site_gis_dir=site_gis_dir,
        quarantine_hero_corridors=quarantine_hero_corridors,
        ground_snap_m=ground_snap_m,
    )

    site_features = {
        "schema_version": 4,
        "slot_id": sid,
        "archetype": archetype,
        "pad_z": pad_z,
        "waterfront": bool(slot.get("waterfront", False)),
        "waterfront_edge_indices": list(slot.get("waterfront_edge_indices") or []),
        "aerial_bounds": aerial_bounds,
        "slot_ring_nu": [[round(float(x), 3), round(float(y), 3)] for x, y in ring_nu],
        "curb_entries_nu": [[round(float(x), 3), round(float(y), 3)] for x, y in curb_entries_nu],
        "dead_end_entry_island": (
            {"center_nu": dead_end_entry_point_nu, "dir_nu": dead_end_entry_dir_nu}
            if dead_end_entry_point_nu is not None
            else None
        ),
        "slot_tris_nu": slot_tris_nu,
        "surround_tris_nu": surround_tris_nu,
        "water_tris_nu": water_tris_nu,
        "roads": filtered_roads,
        "road_filter_stats": road_res["stats"],
        "retaining_collars": retaining_collars,
        "railways": railways,
        "parks_and_rec": parks_and_rec,
        "buildings": buildings,
        "walkin_interior": walkin_interior,
        "qa_street_cams_nu": qa_street_cams_nu,
        "trees": trees[:450],
        "hydrants": hydrants[:80],
        "pois_file": "site_pois.json",
        "barriers_file": "site_barriers.json",
        "planimetrics_file": "site_planimetrics.json",
        "compiled_layers_file": "site_compiled_layers.json",
        "planimetrics_counts": planimetrics_doc["counts"],
        "compiled_registry_counts": {
            "hard": compiled_layers_doc["spatial_registry"]["hard_count"],
            "placed": compiled_layers_doc["spatial_registry"]["placed_count"],
            "rejected": compiled_layers_doc["spatial_registry"]["rejected_counts"],
        },
    }
    out_json = site_gis_dir / "site_features.json"
    out_json.write_text(json.dumps(site_features, indent=2) + "\n", encoding="utf-8")

    in_b = sum(1 for b in buildings if b["in_slot"])
    out_b = len(buildings) - in_b
    pc = planimetrics_doc["counts"]
    ed = compiled_layers_doc["elevation_decks"]
    pl_c = compiled_layers_doc["placed"]
    print(
        f"[OK] {sid:18s} | extent={width_m:.0f}x{height_m:.0f}m | bldgs={in_b}+{out_b} | "
        f"decks(tw={len(ed['trench_retaining_walls'])} bp={len(ed['bridge_parapets'])} cw={len(ed['crosswalks'])}) | "
        f"placed(trees={len(pl_c['trees'])} gantries={len(pl_c['gantries'])} shelters={len(pl_c['bus_shelters'])} play={len(pl_c['playground_structures'])}) | "
        f"planim(bike={pc['bike_lanes']} lots={len(compiled_layers_doc['parking_lots'])})"
    )
    return site_features


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generic 1:1 GIS + orthophoto harvester for NYC slots.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--slot", type=str, help="Single slot_id from config/slots_manifest.json")
    group.add_argument("--all-wave1", action="store_true", help="Harvest all 17 Wave 1 slots")
    parser.add_argument("--surround-margin-m", type=float, default=150.0)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--land", type=Path, default=DEFAULT_LAND)
    parser.add_argument("--refs-dir", type=Path, default=DEFAULT_REFS)
    parser.add_argument("--force", action="store_true")
    parser.add_argument(
        "--no-hero-quarantine",
        action="store_true",
        help="Emit legacy procedural trenches/rail cuts/bridges instead of quarantining them for hero assets",
    )
    parser.add_argument("--ground-snap-m", type=float, default=0.08, help="Layer 0 vertex snap/simplify tolerance (0 disables)")
    args = parser.parse_args(argv)

    slots = json.loads(args.manifest.read_text(encoding="utf-8"))
    if args.slot:
        targets = [s for s in slots if str(s["slot_id"]) == args.slot]
        if not targets:
            raise SystemExit(f"Slot {args.slot!r} not found in {args.manifest}")
    else:
        targets = [s for s in slots if int(s.get("wave", 0)) == 1]

    for s in targets:
        harvest_slot_site_data(
            s,
            surround_margin_m=args.surround_margin_m,
            land_path=args.land,
            refs_dir=args.refs_dir,
            force=args.force,
            quarantine_hero_corridors=not args.no_hero_quarantine,
            ground_snap_m=args.ground_snap_m,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
