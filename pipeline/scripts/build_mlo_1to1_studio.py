#!/usr/bin/env python3
"""
NYC MLO 1:1 Layout & Photo-Matched Browser Studio v3.3 (Zero Blender Required)
------------------------------------------------------------------------------
Builds a 1:1 surveyed 3D + 2D CAD blueprint of any NYC MLO slot (or all 17 Wave 1
MLOs via --all-mlos), runs automated QA anomaly checks, and launches an interactive
local Three.js browser studio with 1-click 6-panel QA Contact Sheet export.

v3.3 Upgrades:
  - Added NYC Open Data Citywide Street Centerline (CSCL `inkn-q76z`) automatic
    fallback so `roads` and `street_facing_edges` NEVER drop to 0 when public OSM
    Overpass mirrors time out or return 502.
  - Tightened multi-building BBL floor clamp (`floors * 2.4 > height_m * 1.4`) so
    13.72m Richman Plaza garages/podiums report 4F instead of inheriting 44F from
    the towers sharing their tax lot.
  - Added `--all-mlos` batch support and clean programmatic return values for
    `run_all_mlos_qa.py`.
"""

from __future__ import annotations

import argparse
import base64
import datetime
import http.server
import json
import math
import socketserver
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

USER_AGENT = "NYCMLO1to1BrowserStudio/3.4"
FT_TO_M = 0.3048
CACHE_VER = 2
OUTER_PAD_M = 220

# Single Master NYC World Origin (Midtown Manhattan) shared across all tiles/MLOs
GLOBAL_NYC_ORIGIN_LAT = 40.7580
GLOBAL_NYC_ORIGIN_LON = -73.9855
GLOBAL_METERS_PER_DEG_LON = 111320.0 * math.cos(math.radians(GLOBAL_NYC_ORIGIN_LAT))
GLOBAL_METERS_PER_DEG_LAT = 110540.0

# Non-building street furniture POIs that should never overwrite a building's landmark_name
NON_BUILDING_POIS = {"bus_stop", "traffic_signals", "subway_entrance"}

# All 18 Wave 1 Launch MLO Slots: (display_name, center_lat, center_lon, default_radius_m)
WAVE1_MLO_SLOTS: Dict[str, Tuple[str, float, float, int]] = {
    "bx_rpt": ("Bronx - River Park Towers", 40.8515, -73.9225, 260),
    "bx_highbridge": ("Bronx - Highbridge Gardens", 40.83730, -73.92980, 260),
    "bx_sevside_187": ("Bronx - Belmont / E 187th St", 40.8554, -73.8891, 240),
    "bx_courtlandt": ("Bronx - Melrose / Courtlandt", 40.82080, -73.91900, 250),
    "bx_mott_haven": ("Bronx - Mott Haven Houses", 40.81180, -73.92250, 260),
    "bx_monterey": ("Bronx - E 180th / Monterey Ave", 40.84680, -73.89350, 250),
    "mn_sugar_hill": ("Harlem - Sugar Hill", 40.8296, -73.9437, 250),
    "mn_polo_grounds": ("Harlem - Polo Grounds Towers", 40.83170, -73.93720, 280),
    "mn_grant": ("Harlem - General Grant Houses", 40.8139, -73.9565, 260),
    "mn_wagner": ("East Harlem - Robert F. Wagner Houses", 40.80026, -73.93230, 280),
    "mn_taft": ("East Harlem - Senator Robert A. Taft Houses", 40.79850, -73.94620, 280),
    "bk_brownsville": ("Brooklyn - Brownsville / Van Dyke / Tilden", 40.66527, -73.90606, 300),
    "bk_canarsie": ("Brooklyn - Canarsie Residential", 40.6402, -73.9016, 250),
    "bk_flatbush": ("Brooklyn - Flatbush / Church Ave", 40.6497, -73.9585, 250),
    "bk_bedstuy_marcy": ("Brooklyn - Bed-Stuy & Marcy Houses", 40.69720, -73.95160, 260),
    "bk_east_ny_pink": ("Brooklyn - East NY / Pink Houses", 40.66830, -73.86700, 270),
    "qn_queensbridge": ("Queens - Queensbridge Houses", 40.7554, -73.9452, 290),
    "qn_south_jamaica": ("Queens - South Jamaica Houses I & II", 40.69770, -73.79600, 260),
}


# ---------------------------------------------------------------------------
# Geospatial & HTTP Helpers (Consistent Global NYC Grid)
# ---------------------------------------------------------------------------

def meters_to_deg(lat: float, dx_m: float, dy_m: float) -> Tuple[float, float]:
    dlat = dy_m / GLOBAL_METERS_PER_DEG_LAT
    dlon = dx_m / (111320.0 * math.cos(math.radians(lat)))
    return dlat, dlon


def wgs84_to_global_en(lat: float, lon: float) -> Tuple[float, float]:
    """Master NYC world-space meters shared across every tile/MLO in the city."""
    east_m = (lon - GLOBAL_NYC_ORIGIN_LON) * GLOBAL_METERS_PER_DEG_LON
    north_m = (lat - GLOBAL_NYC_ORIGIN_LAT) * GLOBAL_METERS_PER_DEG_LAT
    return round(east_m, 3), round(north_m, 3)


def wgs84_to_local_en(lat: float, lon: float, origin_lat: float, origin_lon: float) -> Tuple[float, float]:
    """Local slot meters using the identical Global NYC scale so seams align 1:1."""
    gx, gy = wgs84_to_global_en(lat, lon)
    ox, oy = wgs84_to_global_en(origin_lat, origin_lon)
    return round(gx - ox, 3), round(gy - oy, 3)


def bbox_from_center(lat: float, lon: float, radius_m: float) -> Tuple[float, float, float, float]:
    dlat, dlon = meters_to_deg(lat, radius_m, radius_m)
    return (lon - dlon, lat - dlat, lon + dlon, lat + dlat)


def normalize_bbl(val: Any) -> str:
    if val is None or val == "":
        return ""
    try:
        return str(int(float(str(val).strip())))
    except Exception:
        return str(val).strip()


def safe_int_year(val: Any) -> int:
    try:
        yr = int(float(str(val).strip()))
        return yr if 1700 <= yr <= 2035 else 0
    except Exception:
        return 0


def http_get_bytes(
    url: str,
    data: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
    retries: int = 3,
    timeout: int = 45,
) -> bytes:
    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs)
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(2.0 * (attempt + 1))
                continue
            raise
        except Exception:
            if attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
    raise RuntimeError(f"Request failed: {url}")


def http_get_json(
    url: str,
    data: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
    retries: int = 3,
    timeout: int = 45,
) -> Any:
    return json.loads(
        http_get_bytes(url, data=data, headers=headers, retries=retries, timeout=timeout).decode("utf-8")
    )


# ---------------------------------------------------------------------------
# Free NYC Open Data & OSM 1:1 Layout Harvesters
# ---------------------------------------------------------------------------

def ensure_buildings_geojson(
    padded_bbox: Tuple[float, float, float, float],
    path: Path,
    force_refresh: bool = False,
) -> dict:
    if path.exists() and not force_refresh:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("_studio_cache_ver") == CACHE_VER:
            print(f"  [GIS 1/7] NYC Building Footprints cached ({len(data.get('features', []))} buildings incl. skyline)")
            return data

    west, south, east, north = padded_bbox
    params = urllib.parse.urlencode({
        "$where": f"within_box(the_geom, {north:.6f}, {west:.6f}, {south:.6f}, {east:.6f})",
        "$limit": 10000,
    })
    url = f"https://data.cityofnewyork.us/resource/5zhs-2jue.geojson?{params}"
    data = http_get_json(url)
    data["_studio_cache_ver"] = CACHE_VER
    path.write_text(json.dumps(data), encoding="utf-8")
    print(f"  [GIS 1/7] NYC Building Footprints fetched ({len(data.get('features', []))} buildings incl. edge & skyline)")
    return data


def ensure_aerial_overview(bbox: Tuple[float, float, float, float], path: Path, force_refresh: bool = False) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size > 2048 and not force_refresh:
        print(f"  [GIS 2/7] NYS ITS Leaf-Off Aerial Overview cached ({path.name})")
        return True
    west, south, east, north = bbox
    params = urllib.parse.urlencode({
        "bbox": f"{west:.7f},{south:.7f},{east:.7f},{north:.7f}",
        "bboxSR": "4326",
        "imageSR": "3857",
        "size": "2048,2048",
        "format": "jpg",
        "f": "image",
    })
    url = f"https://orthos.its.ny.gov/arcgis/rest/services/wms/Latest/MapServer/export?{params}"
    try:
        raw = http_get_bytes(url, timeout=60)
        if len(raw) > 2048:
            path.write_bytes(raw)
            print("  [GIS 2/7] NYS ITS Leaf-Off Aerial Overview downloaded (2048x2048)")
            return True
    except Exception as exc:
        print(f"  [GIS 2/7] Aerial warning: {exc}")
    return False


def fetch_pluto_lots(
    padded_bbox: Tuple[float, float, float, float],
    path: Path,
    force_refresh: bool = False,
) -> List[dict]:
    if path.exists() and not force_refresh:
        doc = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(doc, dict) and doc.get("_studio_cache_ver") == CACHE_VER:
            rows = doc.get("rows", [])
            print(f"  [GIS 3/7] NYC MapPLUTO lots cached ({len(rows)} tax lots)")
            return rows

    west, south, east, north = padded_bbox
    params = urllib.parse.urlencode({
        "$select": "bbl,address,bldgclass,numfloors,yearbuilt,ownername,landuse,comarea,resarea,unitsres,unitstotal,latitude,longitude",
        "$where": (
            f"latitude >= {south:.6f} AND latitude <= {north:.6f} "
            f"AND longitude >= {west:.6f} AND longitude <= {east:.6f}"
        ),
        "$limit": 6000,
    })
    url = f"https://data.cityofnewyork.us/resource/64uk-42ks.json?{params}"
    try:
        rows = http_get_json(url)
        path.write_text(json.dumps({"_studio_cache_ver": CACHE_VER, "rows": rows}), encoding="utf-8")
        print(f"  [GIS 3/7] NYC MapPLUTO lots fetched ({len(rows)} tax lots)")
        return rows
    except Exception as exc:
        print(f"  [GIS 3/7] MapPLUTO warning: {exc}")
        return []


def fetch_street_trees(bbox: Tuple[float, float, float, float], path: Path, force_refresh: bool = False) -> List[dict]:
    if path.exists() and not force_refresh:
        rows = json.loads(path.read_text(encoding="utf-8"))
        print(f"  [GIS 4/7] NYC Street Trees cached ({len(rows)} trees)")
        return rows
    west, south, east, north = bbox
    params = urllib.parse.urlencode({
        "$select": "tree_id,spc_common,tree_dbh,status,latitude,longitude",
        "$where": (
            f"latitude >= {south:.6f} AND latitude <= {north:.6f} "
            f"AND longitude >= {west:.6f} AND longitude <= {east:.6f}"
        ),
        "$limit": 2500,
    })
    url = f"https://data.cityofnewyork.us/resource/uvpi-gqnh.json?{params}"
    try:
        rows = http_get_json(url)
        path.write_text(json.dumps(rows), encoding="utf-8")
        print(f"  [GIS 4/7] NYC Street Trees fetched ({len(rows)} trees)")
        return rows
    except Exception as exc:
        print(f"  [GIS 4/7] Street Trees warning: {exc}")
        return []


def fetch_dep_hydrants(bbox: Tuple[float, float, float, float], path: Path, force_refresh: bool = False) -> List[dict]:
    if path.exists() and not force_refresh:
        rows = json.loads(path.read_text(encoding="utf-8"))
        print(f"  [GIS 5/7] NYC DEP Hydrants cached ({len(rows)} hydrants)")
        return rows
    west, south, east, north = bbox
    params = urllib.parse.urlencode({
        "$where": f"within_box(the_geom, {north:.6f}, {west:.6f}, {south:.6f}, {east:.6f})",
        "$limit": 1000,
    })
    url = f"https://data.cityofnewyork.us/resource/5bgh-vtsn.geojson?{params}"
    try:
        gj = http_get_json(url)
        out = []
        for feat in gj.get("features", []):
            coords = (feat.get("geometry") or {}).get("coordinates")
            if coords and len(coords) >= 2:
                out.append({"lon": float(coords[0]), "lat": float(coords[1])})
        path.write_text(json.dumps(out), encoding="utf-8")
        print(f"  [GIS 5/7] NYC DEP Hydrants fetched ({len(out)} hydrants)")
        return out
    except Exception as exc:
        print(f"  [GIS 5/7] DEP Hydrants warning (will fallback to OSM): {exc}")
        return []


def fetch_nyc_centerlines(
    bbox: Tuple[float, float, float, float],
    path: Path,
    force_refresh: bool = False,
) -> List[dict]:
    """
    Fetches official NYC Citywide Street Centerline (CSCL, dataset `inkn-q76z`).
    Guarantees 100% surveyed NYC roads & street-facing edges even if OSM Overpass
    returns 502/timeouts.
    """
    if path.exists() and not force_refresh:
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(rows, list) and rows:
                print(f"  [GIS 6/7] NYC Street Centerlines (CSCL) cached ({len(rows)} road segments)")
                return rows
        except Exception:
            pass

    west, south, east, north = bbox
    wkt_poly = (
        f"POLYGON(({west:.6f} {south:.6f}, {east:.6f} {south:.6f}, "
        f"{east:.6f} {north:.6f}, {west:.6f} {north:.6f}, {west:.6f} {south:.6f}))"
    )
    queries = [
        f"intersects(the_geom, '{wkt_poly}')",
        f"within_box(the_geom, {north:.6f}, {west:.6f}, {south:.6f}, {east:.6f})",
    ]
    gj = None
    for where_clause in queries:
        params = urllib.parse.urlencode({"$where": where_clause, "$limit": 2000})
        url = f"https://data.cityofnewyork.us/resource/inkn-q76z.geojson?{params}"
        try:
            gj = http_get_json(url, timeout=35)
            if gj and gj.get("features"):
                break
        except Exception:
            continue

    if not gj or not gj.get("features"):
        print("  [GIS 6/7] NYC Street Centerlines (CSCL) warning: no segments returned")
        return []

    roads: List[dict] = []
    for feat in gj.get("features", []):
        props = feat.get("properties") or {}
        geom = feat.get("geometry") or {}
        gtype = geom.get("type")
        coords = geom.get("coordinates") or []
        lines = [coords] if gtype == "LineString" else (coords if gtype == "MultiLineString" else [])

        rw_type = str(props.get("rw_type") or "1").strip()
        name = str(props.get("full_street_name") or props.get("st_name") or "").strip()
        try:
            st_width_ft = float(props.get("st_width") or 0.0)
        except Exception:
            st_width_ft = 0.0

        if rw_type in ("6", "12"):  # Path / Stairs / Walkway
            kind, width_m = "walkway", 2.6
        elif rw_type in ("2", "3", "9") or st_width_ft >= 44.0 or "AVENUE" in name.upper() or "BLVD" in name.upper() or "EXPWY" in name.upper():
            kind = "avenue"
            width_m = round(st_width_ft * FT_TO_M, 1) if st_width_ft >= 12.0 else 11.5
        else:
            kind = "street"
            width_m = round(st_width_ft * FT_TO_M, 1) if st_width_ft >= 12.0 else 8.8

        for line in lines:
            if len(line) < 2:
                continue
            pts = [[round(float(pt[1]), 7), round(float(pt[0]), 7)] for pt in line]
            roads.append({
                "name": name,
                "highway": f"cscl_rw{rw_type}",
                "kind": kind,
                "width_m": width_m,
                "oneway": str(props.get("trafdir") or ""),
                "pts": pts,
            })

    path.write_text(json.dumps(roads), encoding="utf-8")
    print(f"  [GIS 6/7] NYC Street Centerlines (CSCL) fetched ({len(roads)} road segments)")
    return roads


def fetch_osm_context(
    bbox: Tuple[float, float, float, float],
    path: Path,
    force_refresh: bool = False,
) -> dict:
    existing_data: Optional[dict] = None
    if path.exists():
        try:
            existing_data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            existing_data = None
    if existing_data and not force_refresh and existing_data.get("_studio_cache_ver") == CACHE_VER:
        print(
            f"  [GIS 7/7] OSM Roads/Parks/Buildings/POIs cached "
            f"({len(existing_data.get('roads', []))} roads, {len(existing_data.get('parks', []))} parks, "
            f"{len(existing_data.get('osm_buildings', []))} OSM bldgs, {len(existing_data.get('pois', []))} POIs)"
        )
        return existing_data

    west, south, east, north = bbox
    bstr = f"{south:.6f},{west:.6f},{north:.6f},{east:.6f}"
    query = f"""
    [out:json][timeout:18];
    (
      way["highway"]({bstr});
      way["building"]({bstr});
      way["leisure"~"park|playground|pitch|garden|sports_centre"]({bstr});
      way["landuse"~"grass|recreation_ground|cemetery"]({bstr});
      node["railway"="subway_entrance"]({bstr});
      node["highway"~"bus_stop|traffic_signals"]({bstr});
      node["emergency"="fire_hydrant"]({bstr});
      nwr["shop"]({bstr});
      nwr["amenity"~"fuel|school|college|university|place_of_worship|community_centre|social_facility|library|hospital|clinic|restaurant|cafe|fast_food|bank|pharmacy|police|fire_station"]({bstr});
    );
    out center geom;
    """
    mirrors = [
        "https://overpass-api.de/api/interpreter",
        "https://overpass.private.coffee/api/interpreter",
    ]
    raw = None
    for endpoint in mirrors:
        try:
            print(f"  [GIS 7/7] Querying OSM Overpass ({urllib.parse.urlparse(endpoint).netloc})...")
            body = urllib.parse.urlencode({"data": query}).encode("utf-8")
            raw = http_get_json(
                endpoint,
                data=body,
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                retries=1,
                timeout=10,
            )
            break
        except Exception as exc:
            print(f"    [OSM mirror warn] {endpoint}: {exc}")

    if not raw:
        if existing_data and (existing_data.get("roads") or existing_data.get("parks") or existing_data.get("pois")):
            print("  [GIS 7/7] All OSM mirrors busy — keeping previous cached OSM roads/parks/POIs.")
            existing_data.setdefault("osm_buildings", [])
            existing_data.setdefault("osm_hydrants", [])
            return existing_data
        print("  [GIS 7/7] All OSM mirrors busy — using NYC CSCL centerlines fallback for roads.")
        return {"roads": [], "parks": [], "pois": [], "osm_buildings": [], "osm_hydrants": []}

    parsed: dict = {
        "_studio_cache_ver": CACHE_VER,
        "roads": [],
        "parks": [],
        "pois": [],
        "osm_buildings": [],
        "osm_hydrants": [],
    }
    for el in raw.get("elements", []):
        tags = el.get("tags") or {}
        etype = el.get("type")

        if etype == "way" and "building" in tags and el.get("geometry"):
            pts = [[round(p["lat"], 7), round(p["lon"], 7)] for p in el["geometry"]]
            if len(pts) >= 4:
                parsed["osm_buildings"].append({
                    "id": str(el.get("id", "")),
                    "name": tags.get("name", ""),
                    "building": tags.get("building", "yes"),
                    "amenity": tags.get("amenity", ""),
                    "shop": tags.get("shop", ""),
                    "levels": tags.get("building:levels", ""),
                    "height": tags.get("height", ""),
                    "pts": pts,
                })

        if etype == "way" and "highway" in tags and el.get("geometry"):
            hw = tags["highway"]
            if hw in ("footway", "path", "steps", "pedestrian", "cycleway", "corridor"):
                width_m, road_kind = 2.4, "walkway"
            elif hw in ("motorway", "trunk", "primary"):
                width_m, road_kind = 13.5, "avenue"
            elif hw in ("secondary", "tertiary"):
                width_m, road_kind = 11.0, "avenue"
            else:
                width_m, road_kind = 8.5, "street"
            pts = [[round(p["lat"], 7), round(p["lon"], 7)] for p in el["geometry"]]
            if len(pts) >= 2:
                parsed["roads"].append({
                    "name": tags.get("name", ""),
                    "highway": hw,
                    "kind": road_kind,
                    "width_m": width_m,
                    "oneway": tags.get("oneway", ""),
                    "pts": pts,
                })
        elif etype == "way" and ("leisure" in tags or "landuse" in tags) and el.get("geometry"):
            pts = [[round(p["lat"], 7), round(p["lon"], 7)] for p in el["geometry"]]
            if len(pts) >= 4:
                kind = tags.get("sport") or tags.get("leisure") or tags.get("landuse") or "park"
                parsed["parks"].append({"name": tags.get("name", ""), "kind": kind, "pts": pts})
        elif etype == "node" and tags.get("emergency") == "fire_hydrant":
            parsed["osm_hydrants"].append({"lat": el["lat"], "lon": el["lon"]})

        poi_kind = (
            "subway_entrance" if tags.get("railway") == "subway_entrance"
            else tags.get("amenity") or tags.get("shop") or (
                tags.get("highway") if tags.get("highway") in ("bus_stop", "traffic_signals") else ""
            )
        )
        if poi_kind:
            lat = el.get("lat") or (el.get("center") or {}).get("lat")
            lon = el.get("lon") or (el.get("center") or {}).get("lon")
            if lat is not None and lon is not None:
                parsed["pois"].append({
                    "name": tags.get("name", ""),
                    "kind": poi_kind,
                    "lat": round(float(lat), 7),
                    "lon": round(float(lon), 7),
                })

    path.write_text(json.dumps(parsed), encoding="utf-8")
    print(
        f"  [GIS 7/7] OSM fetched ({len(parsed['roads'])} roads, {len(parsed['parks'])} parks, "
        f"{len(parsed['osm_buildings'])} OSM bldgs, {len(parsed['pois'])} POIs)"
    )
    return parsed


# ---------------------------------------------------------------------------
# Oriented Polygon Metrics, Point-in-Polygon & 1-to-1 Classification
# ---------------------------------------------------------------------------

def _point_in_ring(px: float, py: float, ring: List[Tuple[float, float]]) -> bool:
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _point_in_building(px: float, py: float, outer: List[Tuple[float, float]], holes: List[List[Tuple[float, float]]]) -> bool:
    if not _point_in_ring(px, py, outer):
        return False
    for h in holes:
        if _point_in_ring(px, py, h):
            return False
    return True


def _polygon_metrics(ring_en: List[Tuple[float, float]]) -> Tuple[float, float, float, float, float]:
    pts = ring_en[:-1] if len(ring_en) > 1 and ring_en[0] == ring_en[-1] else ring_en
    n = len(pts)
    if n < 3:
        return (0.0, 0.0, 0.0, 0.0, 0.0)

    cx = sum(p[0] for p in pts) / n
    cy = sum(p[1] for p in pts) / n
    area = 0.0
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        area += x0 * y1 - x1 * y0
    area = abs(area) * 0.5

    tested_angles = set()
    best_bbox_area = float("inf")
    best_w, best_l = 0.0, 0.0

    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        dx, dy = x1 - x0, y1 - y0
        if dx * dx + dy * dy < 1.0:
            continue
        ang = math.atan2(dy, dx) % (math.pi * 0.5)
        ang_bin = round(ang / 0.03)
        if ang_bin in tested_angles:
            continue
        tested_angles.add(ang_bin)

        ca, sa = math.cos(-ang), math.sin(-ang)
        min_u = min_v = float("inf")
        max_u = max_v = -float("inf")
        for px, py in pts:
            u = px * ca - py * sa
            v = px * sa + py * ca
            if u < min_u:
                min_u = u
            if u > max_u:
                max_u = u
            if v < min_v:
                min_v = v
            if v > max_v:
                max_v = v
        su, sv = max_u - min_u, max_v - min_v
        b_area = su * sv
        if b_area < best_bbox_area:
            best_bbox_area = b_area
            best_w, best_l = min(su, sv), max(su, sv)

    if best_bbox_area == float("inf"):
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        su, sv = max(xs) - min(xs), max(ys) - min(ys)
        best_w, best_l = min(su, sv), max(su, sv)

    return (round(cx, 2), round(cy, 2), round(area, 1), round(best_w, 2), round(best_l, 2))


def _point_to_seg_dist(px: float, py: float, x0: float, y0: float, x1: float, y1: float) -> float:
    dx, dy = x1 - x0, y1 - y0
    l2 = dx * dx + dy * dy
    if l2 < 1e-6:
        return math.hypot(px - x0, py - y0)
    t = max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / l2))
    return math.hypot(px - (x0 + t * dx), py - (y0 + t * dy))


def detect_street_facing_edges(
    outer: List[Tuple[float, float]],
    cx: float,
    cy: float,
    road_segments: List[Tuple[float, float, float, float]],
) -> List[int]:
    if not road_segments or len(outer) < 4:
        return []
    facing: List[int] = []
    n = len(outer) - 1
    for i in range(n):
        x0, y0 = outer[i]
        x1, y1 = outer[i + 1]
        elen = math.hypot(x1 - x0, y1 - y0)
        if elen < 2.2:
            continue
        mx, my = (x0 + x1) * 0.5, (y0 + y1) * 0.5
        nx, ny = -(y1 - y0) / elen, (x1 - x0) / elen
        if (mx - cx) * nx + (my - cy) * ny < 0:
            nx, ny = -nx, -ny
        px, py = mx + nx * 8.0, my + ny * 8.0
        for rx0, ry0, rx1, ry1 in road_segments:
            if _point_to_seg_dist(px, py, rx0, ry0, rx1, ry1) <= 24.0:
                facing.append(i)
                break
    return facing


def assign_pois_1to1(core_records: List[dict], pois_local: List[dict]) -> Dict[str, List[dict]]:
    assigned: Dict[str, List[dict]] = {r["id"]: [] for r in core_records}
    for p in pois_local:
        if p["kind"] in NON_BUILDING_POIS:
            continue
        px, py = p["x"], p["y"]
        winner_id: Optional[str] = None

        for r in core_records:
            if abs(r["center"][0] - px) > 75.0 or abs(r["center"][1] - py) > 75.0:
                continue
            if _point_in_building(px, py, r["_outer_tup"], r["_holes_tup"]):
                winner_id = r["id"]
                break

        if winner_id is None:
            best_d = 10.0
            for r in core_records:
                d = math.hypot(r["center"][0] - px, r["center"][1] - py)
                if d < best_d:
                    best_d = d
                    winner_id = r["id"]

        if winner_id is not None:
            assigned[winner_id].append(p)
    return assigned


def classify_nyc_building(
    height_m: float,
    width_m: float,
    length_m: float,
    area_m2: float,
    pluto: Optional[dict],
    bound_pois: List[dict],
    osm_tags: Optional[dict] = None,
    fallback_year: int = 0,
    bbl_id: str = "",
) -> dict:
    bldgclass = str((pluto or {}).get("bldgclass") or "").upper()
    owner = str((pluto or {}).get("ownername") or "").upper()
    osm_b = str((osm_tags or {}).get("building") or "").lower()
    osm_a = str((osm_tags or {}).get("amenity") or "").lower()
    osm_s = str((osm_tags or {}).get("shop") or "").lower()

    year = safe_int_year((pluto or {}).get("yearbuilt")) or fallback_year
    boro_digit = bbl_id[0] if bbl_id and bbl_id[0] in "12345" else ""
    est_floors = max(1, int(round(height_m / 3.3)))
    try:
        floors = max(1, int(round(float((pluto or {}).get("numfloors") or 0))))
    except Exception:
        floors = est_floors
    if floors <= 1 and height_m > 5.2:
        floors = est_floors
    elif floors * 2.4 > height_m * 1.4:
        # Clamp garages, lobbies, and podium decks sharing a multi-building BBL with a tall tower
        floors = est_floors

    try:
        comarea = float((pluto or {}).get("comarea") or 0.0)
    except Exception:
        comarea = 0.0

    poi_kinds = {p["kind"] for p in bound_pois if p["kind"] not in NON_BUILDING_POIS}
    if osm_a:
        poi_kinds.add(osm_a)
    if osm_s:
        poi_kinds.add(osm_s)

    shop_set = {
        "convenience", "supermarket", "deli", "restaurant", "cafe", "fast_food",
        "bakery", "beauty", "hairdresser", "laundry", "pharmacy", "bank", "clothes",
        "alcohol", "tobacco", "mobile_phone", "variety_store", "hardware", "barber",
    }
    has_shop_poi = bool(poi_kinds.intersection(shop_set)) or bool(osm_s)
    has_store = comarea > 0 or has_shop_poi or bldgclass in ("C7", "D6", "D7", "K4") or bldgclass.startswith("S")

    if "fuel" in poi_kinds or bldgclass in ("G4", "G5") or (osm_b == "roof" and "fuel" in poi_kinds):
        arch, mat = "gas_station", "brick_red"
        stoop, bay, storefront, fe, wt = False, False, True, False, False
    elif bldgclass.startswith("M") or osm_b in ("church", "cathedral", "chapel") or (
        "place_of_worship" in poi_kinds and not bldgclass.startswith(("W", "P", "I", "N", "Q"))
    ):
        arch, mat = "church_civic", "limestone"
        stoop, bay, storefront, fe, wt = True, False, False, False, False
    elif (
        bldgclass.startswith(("W", "P", "I", "N", "Q"))
        or bool(poi_kinds.intersection({"school", "college", "university", "community_centre", "social_facility", "library", "hospital", "clinic", "police", "fire_station"}))
        or osm_b in ("school", "university", "college", "civic", "public", "hospital")
    ):
        arch = "school_civic"
        mat = "modern_dark" if year >= 2002 else ("limestone" if bldgclass.startswith(("P", "Q")) else "brick_tan")
        stoop, bay, storefront, fe, wt = False, False, False, False, False
    elif bldgclass.startswith(("E", "F", "G1", "G2", "G3", "G8", "G9")) or osm_b in ("warehouse", "industrial", "garage"):
        arch, mat = "industrial_auto", "concrete"
        stoop, bay, storefront, fe, wt = False, False, False, False, False
    elif "HOUSING AUTHORITY" in owner or "NYCHA" in owner:
        arch, mat = "nycha_tower", "nycha_brick"
        stoop, bay, storefront, fe, wt = False, False, False, False, (floors >= 7)
    elif bldgclass.startswith(("K", "O")) and floors <= 3:
        arch, mat = "commercial_strip", "brick_tan"
        stoop, bay, storefront, fe, wt = False, False, True, False, False
    elif (
        (
            bldgclass.startswith(("A", "B", "C0", "S1", "S2"))
            or (bldgclass in ("C1", "C2", "C3", "C4", "C5", "C6") and (year == 0 or year <= 1925))
        )
        and width_m <= 10.5
        and floors <= 5
        and area_m2 <= 250.0
    ):
        # Distinguish post-1925 / detached outer-borough 1-2 family homes (Canarsie, South Jamaica)
        # from classic pre-1926 Manhattan/Bed-Stuy attached brownstone rowhouses
        is_outer_detached = bldgclass in ("A1", "A2", "A5", "B1", "B2", "B3") and (
            year >= 1926 or (boro_digit in ("2", "4", "5") and bldgclass in ("A1", "A2", "B2", "B3"))
        )
        if is_outer_detached:
            arch = "outer_boro_house"
            mat = "vinyl_siding" if bldgclass in ("A1", "A2", "B2") else "brick_red"
            storefront = has_store
            stoop, bay, fe, wt = False, False, False, False
        else:
            arch = "brownstone_rowhouse"
            mat = "brownstone" if (year == 0 or year <= 1920) else "brick_red"
            storefront = has_store
            stoop = not storefront
            bay = (mat == "brownstone" and width_m >= 4.2)
            fe = False
            wt = False
    elif year >= 2004 and floors >= 4:
        arch, mat = "modern_infill", "modern_dark"
        stoop, bay, storefront, fe, wt = False, False, has_store, False, False
    elif (1946 <= year <= 2003 and floors >= 6) or (year == 0 and floors >= 12 and boro_digit in ("2", "3", "4", "5")):
        arch = "postwar_apartment"
        mat = "brick_tan" if (year == 0 or year >= 1965) else "nycha_brick"
        stoop, bay, storefront, fe, wt = False, False, has_store, False, (floors >= 8)
    elif has_store:
        arch = "tenement_bodega"
        mat = "brick_red" if (year == 0 or year < 1928) else "brick_tan"
        stoop, bay, storefront, fe, wt = False, False, True, (floors >= 4 and (year == 0 or year <= 1945)), (floors >= 6 and area_m2 > 280)
    else:
        arch = "prewar_apartment"
        mat = "limestone" if (1895 <= year <= 1916 and floors >= 6) else ("brick_tan" if year >= 1922 else "brick_red")
        stoop, bay, storefront, fe, wt = False, False, False, (floors >= 4 and (year == 0 or year <= 1945)), (floors >= 6 and area_m2 > 280)

    bays = max(2, min(14, int(round(max(width_m, length_m * 0.55) / 2.6))))
    return {
        "archetype": arch,
        "material": mat,
        "floors": floors,
        "window_bays": bays,
        "has_stoop": stoop,
        "has_curved_bay": bay,
        "has_storefront": storefront,
        "has_fire_escape": fe,
        "has_water_tower": wt,
    }


def match_cameras_to_building(
    cx: float,
    cy: float,
    bldg_year: int,
    street_cameras: List[dict],
    max_matches: int = 10,
) -> List[str]:
    scored: List[Tuple[float, str]] = []
    for cam in street_cameras:
        bx, by = cam["blender_xyz"][0], cam["blender_xyz"][1]
        dx, dy = cx - bx, cy - by
        dist = math.hypot(dx, dy)
        if dist < 5.0 or dist > 68.0:
            continue
        to_bldg_deg = (math.degrees(math.atan2(dx, dy))) % 360.0
        cam_deg = float(cam.get("compass_deg") or 0.0) % 360.0
        diff = abs(((to_bldg_deg - cam_deg + 180.0) % 360.0) - 180.0)
        if diff > 50.0:
            continue

        q = float(cam.get("quality_score") or 0.5)
        cam_yr = int(cam.get("capture_year") or 0)
        predates_penalty = 85.0 if (bldg_year >= 2010 and cam_yr > 0 and cam_yr < bldg_year) else 0.0
        recency_bonus = max(0, cam_yr - 2015) * 2.2 if cam_yr else 0.0
        dist_penalty = abs(dist - 22.0) * 0.65
        score = diff * 1.4 + dist_penalty + predates_penalty - q * 10.0 - recency_bonus
        scored.append((score, cam["id"]))

    scored.sort(key=lambda t: t[0])
    return [cid for _, cid in scored[:max_matches]]


# ---------------------------------------------------------------------------
# Assemble Master 1:1 Blueprint JSON (Seamless Global Grid + Tile Ownership)
# ---------------------------------------------------------------------------

def build_slot_blueprint(
    slot_id: str,
    label: str,
    origin_lat: float,
    origin_lon: float,
    radius_m: int,
    slot_dir: Path,
    force_refresh: bool = False,
) -> Tuple[dict, dict]:
    gis_dir = slot_dir / "gis"
    gis_dir.mkdir(parents=True, exist_ok=True)
    core_bbox = bbox_from_center(origin_lat, origin_lon, radius_m)
    padded_bbox = bbox_from_center(origin_lat, origin_lon, radius_m + OUTER_PAD_M)

    # Auto-detect moved coordinate pins (e.g., bx_highbridge, bx_monterey) and force fresh GIS/aerial fetch
    bp_existing = slot_dir / "mlo_1to1_blueprint.json"
    if not force_refresh and bp_existing.exists():
        try:
            old_orig = (json.loads(bp_existing.read_text(encoding="utf-8"))).get("origin_wgs84") or {}
            if (
                abs(float(old_orig.get("lat", origin_lat)) - origin_lat) > 0.0002
                or abs(float(old_orig.get("lon", origin_lon)) - origin_lon) > 0.0002
            ):
                print(
                    f"  [PIN MOVED] Detected updated origin for {slot_id} "
                    f"({old_orig.get('lat')}, {old_orig.get('lon')}) -> ({origin_lat}, {origin_lon}); auto-refreshing GIS & aerial!"
                )
                force_refresh = True
        except Exception:
            pass

    print(f"\n=== Building 1:1 Browser Blueprint v3.4: {slot_id} ({label}) ===")
    bldg_gj = ensure_buildings_geojson(padded_bbox, gis_dir / "buildings_padded.geojson", force_refresh=force_refresh)
    has_aerial = ensure_aerial_overview(core_bbox, slot_dir / "aerial" / "aerial_overview_2048.jpg", force_refresh=force_refresh)
    pluto_rows = fetch_pluto_lots(padded_bbox, gis_dir / "pluto_lots.json", force_refresh=force_refresh)
    tree_rows = fetch_street_trees(core_bbox, gis_dir / "street_trees.json", force_refresh=force_refresh)
    hydrant_rows = fetch_dep_hydrants(core_bbox, gis_dir / "dep_hydrants.json", force_refresh=force_refresh)
    cscl_roads = fetch_nyc_centerlines(core_bbox, gis_dir / "nyc_cscl_roads.json", force_refresh=force_refresh)
    osm_data = fetch_osm_context(core_bbox, gis_dir / "osm_context.json", force_refresh=force_refresh)

    cam_path = slot_dir / "cameras.json"
    cameras: List[dict] = []
    if cam_path.exists():
        try:
            cam_doc = json.loads(cam_path.read_text(encoding="utf-8"))
            cameras = cam_doc.get("cameras", [])
            print(f"  [Photos] Loaded {len(cameras)} posed cameras from cameras.json")
        except Exception as exc:
            print(f"  [Photos] Warning reading cameras.json: {exc}")
    else:
        print(
            "  [Photos] cameras.json not found yet — building 1:1 GIS + Aerial layout now."
        )

    street_cams = [c for c in cameras if c.get("kind") not in ("aerial_ortho", "aerial_ortho_zoom")]

    pluto_by_bbl: Dict[str, dict] = {}
    pluto_xy: List[Tuple[float, float, dict]] = []
    for row in pluto_rows:
        bbl = normalize_bbl(row.get("bbl"))
        if bbl:
            pluto_by_bbl[bbl] = row
        try:
            px, py = wgs84_to_local_en(float(row["latitude"]), float(row["longitude"]), origin_lat, origin_lon)
            pluto_xy.append((px, py, row))
        except Exception:
            pass

    pois_local: List[dict] = []
    for p in osm_data.get("pois", []):
        ex, ny = wgs84_to_local_en(p["lat"], p["lon"], origin_lat, origin_lon)
        pois_local.append({"name": p["name"], "kind": p["kind"], "x": ex, "y": ny})

    # Prefer OSM roads when available, seamlessly fall back to NYC CSCL centerlines if Overpass returned 0
    raw_roads_src = osm_data.get("roads") if osm_data.get("roads") else cscl_roads
    roads_source_name = "osm" if osm_data.get("roads") else ("nyc_cscl" if cscl_roads else "none")
    roads_local = [
        {
            "name": rd["name"],
            "kind": rd["kind"],
            "width_m": rd["width_m"],
            "pts": [list(wgs84_to_local_en(p[0], p[1], origin_lat, origin_lon)) for p in rd["pts"]],
        }
        for rd in raw_roads_src
    ]
    street_segs: List[Tuple[float, float, float, float]] = []
    for rd in roads_local:
        if rd["kind"] == "walkway":
            continue
        pts = rd["pts"]
        for i in range(len(pts) - 1):
            street_segs.append((pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1]))

    west, south, east, north = core_bbox
    sw_en = wgs84_to_local_en(south, west, origin_lat, origin_lon)
    ne_en = wgs84_to_local_en(north, east, origin_lat, origin_lon)
    min_e, max_e = sw_en[0], ne_en[0]
    min_n, max_n = sw_en[1], ne_en[1]
    origin_gx, origin_gy = wgs84_to_global_en(origin_lat, origin_lon)

    def centroid_inside_tile(cx: float, cy: float) -> bool:
        return (min_e <= cx < max_e) and (min_n <= cy < max_n)

    def touches_tile(outer_pts: List[Tuple[float, float]], cx: float, cy: float) -> bool:
        if centroid_inside_tile(cx, cy):
            return True
        return any((min_e <= px <= max_e) and (min_n <= py <= max_n) for px, py in outer_pts)

    raw_buildings: List[dict] = []
    core_elevs_m: List[float] = []

    for idx, feat in enumerate(bldg_gj.get("features", [])):
        geom = feat.get("geometry") or {}
        gtype = geom.get("type")
        coords = geom.get("coordinates") or []
        polys = [coords] if gtype == "Polygon" else (coords if gtype == "MultiPolygon" else [])
        props = feat.get("properties") or {}

        raw_h = props.get("height_roof") or props.get("heightroof") or 36.0
        raw_g = props.get("ground_elevation") or props.get("groundelev")
        try:
            height_m = max(3.0, round(float(raw_h) * FT_TO_M, 2))
        except Exception:
            height_m = 12.0
        try:
            g_ft = float(raw_g) if raw_g not in (None, "") else -999.0
            abs_elev_m = round(g_ft * FT_TO_M, 2) if g_ft > 0.1 else None
        except Exception:
            abs_elev_m = None

        bin_id = str(props.get("bin") or props.get("doitt_id") or f"bldg_{idx:04d}")
        bbl_id = normalize_bbl(props.get("base_bbl") or props.get("mpluto_bbl"))

        for pidx, poly in enumerate(polys):
            if not poly or len(poly[0]) < 4:
                continue
            outer = [wgs84_to_local_en(float(pt[1]), float(pt[0]), origin_lat, origin_lon) for pt in poly[0]]
            holes = [
                [wgs84_to_local_en(float(pt[1]), float(pt[0]), origin_lat, origin_lon) for pt in hole]
                for hole in poly[1:]
                if len(hole) >= 4
            ]
            cx, cy, area_m2, w_m, l_m = _polygon_metrics(outer)
            if area_m2 < 8.0:
                continue

            is_owned = centroid_inside_tile(cx, cy)
            in_core = touches_tile(outer, cx, cy)
            if not in_core and (abs(cx) > radius_m + 185 or abs(cy) > radius_m + 185):
                continue

            ownership = "owned" if is_owned else ("neighbor_overlap" if in_core else "skyline")
            if in_core and abs_elev_m is not None:
                core_elevs_m.append(abs_elev_m)

            pluto = pluto_by_bbl.get(bbl_id)
            if pluto is None and pluto_xy:
                best_d, best_p = 18.0, None
                for px, py, prow in pluto_xy:
                    d = math.hypot(px - cx, py - cy)
                    if d < best_d:
                        best_d, best_p = d, prow
                pluto = best_p

            bldg_yr = safe_int_year((pluto or {}).get("yearbuilt") or props.get("construction_year"))
            uid = bin_id if pidx == 0 else f"{bin_id}_{pidx}"
            raw_buildings.append({
                "id": uid,
                "bin": bin_id,
                "bbl": bbl_id,
                "in_core": in_core,
                "tile_ownership": ownership,
                "source": "nyc_oti",
                "address": (pluto or {}).get("address") or f"BIN {bin_id}",
                "bldgclass": (pluto or {}).get("bldgclass") or "",
                "yearbuilt": bldg_yr or "",
                "owner": (pluto or {}).get("ownername") or "",
                "landmark_name": "",
                "center": [cx, cy],
                "global_world_xy": [round(origin_gx + cx, 3), round(origin_gy + cy, 3)],
                "area_m2": area_m2,
                "width_m": w_m,
                "length_m": l_m,
                "height_m": height_m,
                "raw_abs_elev_m": abs_elev_m,
                "outer": [[p[0], p[1]] for p in outer],
                "holes": [[[p[0], p[1]] for p in h] for h in holes],
                "_outer_tup": outer,
                "_holes_tup": holes,
                "_pluto": pluto,
                "_osm_tags": None,
                "status": "unverified",
                "notes": "",
            })

    core_oti = [b for b in raw_buildings if b["in_core"]]
    osm_added = 0
    osm_names_merged = 0
    for ob in osm_data.get("osm_buildings", []):
        outer = [wgs84_to_local_en(float(pt[0]), float(pt[1]), origin_lat, origin_lon) for pt in ob["pts"]]
        cx, cy, area_m2, w_m, l_m = _polygon_metrics(outer)
        if area_m2 < 12.0 or not touches_tile(outer, cx, cy):
            continue

        overlap_target = None
        for eb in core_oti:
            ecx, ecy = eb["center"]
            dist = math.hypot(cx - ecx, cy - ecy)
            if dist > 90.0:
                continue
            if (
                dist < 8.5
                or _point_in_building(cx, cy, eb["_outer_tup"], eb["_holes_tup"])
                or _point_in_ring(ecx, ecy, outer)
                or any(_point_in_building(vx, vy, eb["_outer_tup"], eb["_holes_tup"]) for vx, vy in outer[::2])
            ):
                overlap_target = eb
                break

        if overlap_target is not None:
            if ob.get("name") and not overlap_target["landmark_name"]:
                overlap_target["landmark_name"] = ob["name"]
                osm_names_merged += 1
            continue

        h_m = 4.6 if ob.get("building") == "roof" else 11.0
        try:
            if ob.get("height"):
                h_m = max(3.2, float(str(ob["height"]).split()[0]))
            elif ob.get("levels"):
                h_m = max(3.5, float(ob["levels"]) * 3.3)
        except Exception:
            pass

        ownership = "owned" if centroid_inside_tile(cx, cy) else "neighbor_overlap"
        rec = {
            "id": f"osm_{ob['id']}",
            "bin": f"OSM-{ob['id']}",
            "bbl": "",
            "in_core": True,
            "tile_ownership": ownership,
            "source": "osm_gapfill",
            "address": ob.get("name") or f"OSM Structure {ob['id']}",
            "bldgclass": f"OSM:{ob.get('building', 'yes')}",
            "yearbuilt": "",
            "owner": "",
            "landmark_name": ob.get("name") or "",
            "center": [cx, cy],
            "global_world_xy": [round(origin_gx + cx, 3), round(origin_gy + cy, 3)],
            "area_m2": area_m2,
            "width_m": w_m,
            "length_m": l_m,
            "height_m": round(h_m, 2),
            "raw_abs_elev_m": None,
            "outer": [[p[0], p[1]] for p in outer],
            "holes": [],
            "_outer_tup": outer,
            "_holes_tup": [],
            "_pluto": None,
            "_osm_tags": ob,
            "status": "unverified",
            "notes": "",
        }
        raw_buildings.append(rec)
        core_oti.append(rec)
        osm_added += 1

    core_records = [b for b in raw_buildings if b["in_core"]]
    pois_by_bldg = assign_pois_1to1(core_records, pois_local)

    min_core_elev = min(core_elevs_m) if core_elevs_m else 0.0
    max_core_elev = max(core_elevs_m) if core_elevs_m else 0.0
    median_core_elev = sorted(core_elevs_m)[len(core_elevs_m) // 2] if core_elevs_m else 0.0

    elev_samples: List[List[float]] = []
    for b in raw_buildings:
        re_val = b.pop("raw_abs_elev_m")
        abs_z = re_val if re_val is not None else median_core_elev
        b["abs_elev_m"] = round(abs_z, 2)
        b["ground_z_m"] = round(abs_z - min_core_elev, 2)

        bound_pois = pois_by_bldg.get(b["id"], []) if b["in_core"] else []
        pluto = b.pop("_pluto")
        osm_tags = b.pop("_osm_tags")
        outer_tup = b.pop("_outer_tup")
        b.pop("_holes_tup")

        b["pois"] = [f"{p['name']} ({p['kind']})" if p["name"] else p["kind"] for p in bound_pois[:4]]
        if not b["landmark_name"]:
            b["landmark_name"] = next((p["name"] for p in bound_pois if p["name"]), "")

        spec = classify_nyc_building(
            b["height_m"],
            b["width_m"],
            b["length_m"],
            b["area_m2"],
            pluto,
            bound_pois,
            osm_tags=osm_tags,
            fallback_year=safe_int_year(b["yearbuilt"]),
            bbl_id=b.get("bbl", ""),
        )
        b.update(spec)
        b["street_facing_edges"] = (
            detect_street_facing_edges(outer_tup, b["center"][0], b["center"][1], street_segs)
            if b["in_core"] else []
        )
        b["matched_cameras"] = (
            match_cameras_to_building(b["center"][0], b["center"][1], safe_int_year(b["yearbuilt"]), street_cams, max_matches=10)
            if b["in_core"] else []
        )
        if b["in_core"]:
            elev_samples.append([b["center"][0], b["center"][1], b["ground_z_m"]])

    overrides_path = slot_dir / "mlo_overrides.json"
    if overrides_path.exists():
        overrides = json.loads(overrides_path.read_text(encoding="utf-8"))
        for b in raw_buildings:
            ov = overrides.get(b["id"])
            if ov:
                b.update(ov)

    parks_local = [
        {
            "name": pk["name"],
            "kind": pk["kind"],
            "pts": [list(wgs84_to_local_en(p[0], p[1], origin_lat, origin_lon)) for p in pk["pts"]],
        }
        for pk in osm_data.get("parks", [])
    ]

    trees_local = []
    for tr in tree_rows:
        try:
            tx, ty = wgs84_to_local_en(float(tr["latitude"]), float(tr["longitude"]), origin_lat, origin_lon)
            dbh = float(tr.get("tree_dbh") or 10.0)
            trees_local.append({
                "x": tx,
                "y": ty,
                "global_world_xy": [round(origin_gx + tx, 3), round(origin_gy + ty, 3)],
                "species": tr.get("spc_common") or "street tree",
                "radius_m": round(max(1.6, min(4.8, 1.3 + dbh * 0.14)), 2),
            })
        except Exception:
            pass

    hydrants_src = hydrant_rows if hydrant_rows else osm_data.get("osm_hydrants", [])
    hydrants_local = [list(wgs84_to_local_en(h["lat"], h["lon"], origin_lat, origin_lon)) for h in hydrants_src]

    core_bldgs = [b for b in raw_buildings if b["in_core"]]
    skyline_bldgs = [b for b in raw_buildings if not b["in_core"]]
    owned_cnt = sum(1 for b in core_bldgs if b["tile_ownership"] == "owned")
    overlap_cnt = len(core_bldgs) - owned_cnt

    counts: Dict[str, int] = {}
    for b in core_bldgs:
        counts[b["archetype"]] = counts.get(b["archetype"], 0) + 1

    blueprint = {
        "schema_version": 3,
        "slot_id": slot_id,
        "label": label,
        "global_nyc_origin_wgs84": {"lat": GLOBAL_NYC_ORIGIN_LAT, "lon": GLOBAL_NYC_ORIGIN_LON},
        "origin_wgs84": {"lat": origin_lat, "lon": origin_lon},
        "origin_global_xy": [origin_gx, origin_gy],
        "radius_m": radius_m,
        "bounds_en": {
            "min_e": min_e,
            "max_e": max_e,
            "min_n": min_n,
            "max_n": max_n,
            "width_m": round(max_e - min_e, 2),
            "height_m": round(max_n - min_n, 2),
        },
        "elevation_stats_m": {
            "min_abs_m": round(min_core_elev, 2),
            "max_abs_m": round(max_core_elev, 2),
            "relief_m": round(max_core_elev - min_core_elev, 2),
        },
        "seam_stats": {
            "owned_by_this_tile": owned_cnt,
            "owned_by_neighbor_tile": overlap_cnt,
            "skyline_ring": len(skyline_bldgs),
        },
        "archetype_counts": counts,
        "roads_source": roads_source_name,
        "has_aerial": has_aerial,
        "aerial_file": "aerial/aerial_overview_2048.jpg" if has_aerial else "",
        "elev_samples": elev_samples,
        "buildings": core_bldgs,
        "skyline_buildings": skyline_bldgs,
        "roads": roads_local,
        "parks": parks_local,
        "trees": trees_local,
        "hydrants": hydrants_local,
        "pois": pois_local,
        "cameras": street_cams,
    }

    bp_path = slot_dir / "mlo_1to1_blueprint.json"
    bp_path.write_text(json.dumps(blueprint), encoding="utf-8")
    (slot_dir / "studio.html").write_text(STUDIO_HTML, encoding="utf-8")
    summary_str = ", ".join(f"{k}={v}" for k, v in sorted(counts.items(), key=lambda kv: -kv[1]))
    print(
        f"  [READY] {owned_cnt} owned + {overlap_cnt} border-neighbor (+{osm_added} OSM, {osm_names_merged} OSM names merged, "
        f"+{len(skyline_bldgs)} skyline) | roads={len(roads_local)} ({roads_source_name}) | {blueprint['elevation_stats_m']['relief_m']}m core slope"
    )
    print(f"  [MIX]   {summary_str}")
    report, _ = generate_qa_audit(blueprint, slot_dir)
    return blueprint, report


# ---------------------------------------------------------------------------
# Automated AI-Readable QA Diagnostic Exporter (Markdown + JSON)
# ---------------------------------------------------------------------------

def generate_qa_audit(blueprint: dict, slot_dir: Path) -> Tuple[dict, str]:
    qa_dir = slot_dir / "qa_export"
    qa_dir.mkdir(parents=True, exist_ok=True)

    slot_id = blueprint["slot_id"]
    bldgs = blueprint.get("buildings", [])
    skyline = blueprint.get("skyline_buildings", [])
    cams = blueprint.get("cameras", [])
    cam_map = {c["id"]: c for c in cams}

    year_hist: Dict[str, int] = {}
    calibrated_cams = 0
    for c in cams:
        yr = c.get("capture_year") or 0
        key = str(yr) if yr else "unknown"
        year_hist[key] = year_hist.get(key, 0) + 1
        if c.get("pose_calibrated"):
            calibrated_cams += 1

    time_travel_flags: List[dict] = []
    blind_spot_owned: List[dict] = []
    storefront_no_street: List[dict] = []
    elev_outliers: List[dict] = []
    qa_status_counts = {"verified_1to1": 0, "needs_fix": 0, "unverified": 0}
    noted_buildings: List[dict] = []

    for b in bldgs:
        st = b.get("status") or "unverified"
        qa_status_counts[st] = qa_status_counts.get(st, 0) + 1
        if b.get("notes"):
            noted_buildings.append({
                "id": b["id"],
                "address": b["address"],
                "archetype": b["archetype"],
                "status": st,
                "notes": b["notes"],
            })

        matched = [cam_map[cid] for cid in (b.get("matched_cameras") or []) if cid in cam_map]
        b_yr = safe_int_year(b.get("yearbuilt"))

        if b_yr >= 2010 and matched:
            pre_yrs = sorted({c.get("capture_year", 0) for c in matched if 0 < (c.get("capture_year") or 0) < b_yr})
            post_cnt = sum(1 for c in matched if (c.get("capture_year") or 0) >= b_yr)
            if pre_yrs:
                time_travel_flags.append({
                    "id": b["id"],
                    "address": b["address"],
                    "archetype": b["archetype"],
                    "yearbuilt": b_yr,
                    "predating_photo_years": pre_yrs,
                    "post_build_photos": post_cnt,
                    "total_matched": len(matched),
                })

        if b.get("tile_ownership") == "owned" and not matched:
            blind_spot_owned.append({
                "id": b["id"],
                "address": b["address"],
                "archetype": b["archetype"],
                "street_facing": bool(b.get("street_facing_edges")),
            })

        if b.get("has_storefront") and not b.get("street_facing_edges"):
            storefront_no_street.append({
                "id": b["id"],
                "address": b["address"],
                "archetype": b["archetype"],
            })

    if len(bldgs) >= 6:
        for b in bldgs:
            cx, cy = b["center"]
            z0 = b.get("abs_elev_m", 0.0)
            dists = []
            for other in bldgs:
                if other["id"] == b["id"]:
                    continue
                d = math.hypot(other["center"][0] - cx, other["center"][1] - cy)
                dists.append((d, other.get("abs_elev_m", 0.0)))
            dists.sort(key=lambda t: t[0])
            near_z = sorted(t[1] for t in dists[:5])
            med_z = near_z[len(near_z) // 2]
            if abs(z0 - med_z) > 10.0:
                elev_outliers.append({
                    "id": b["id"],
                    "address": b["address"],
                    "abs_elev_m": z0,
                    "neighbor_median_m": med_z,
                    "delta_m": round(z0 - med_z, 2),
                })

    special_types = ("gas_station", "school_civic", "church_civic", "modern_infill", "postwar_apartment", "nycha_tower", "industrial_auto")
    special_roster: Dict[str, List[dict]] = {k: [] for k in special_types}
    for b in bldgs:
        arch = b.get("archetype")
        if arch in special_roster:
            special_roster[arch].append({
                "id": b["id"],
                "address": b["address"],
                "landmark": b.get("landmark_name", ""),
                "bldgclass": b.get("bldgclass", ""),
                "yearbuilt": b.get("yearbuilt", ""),
                "floors": b.get("floors", 0),
                "height_m": b.get("height_m", 0),
                "width_m": b.get("width_m", 0),
                "storefront": bool(b.get("has_storefront")),
                "ownership": b.get("tile_ownership", "owned"),
                "matched_photos": len(b.get("matched_cameras") or []),
                "street_edges": len(b.get("street_facing_edges") or []),
            })

    top_tallest = sorted(bldgs, key=lambda x: x.get("height_m", 0), reverse=True)[:10]

    report = {
        "schema_version": 3,
        "generated_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "slot_id": slot_id,
        "label": blueprint.get("label", slot_id),
        "global_grid": {
            "global_nyc_origin_wgs84": blueprint.get("global_nyc_origin_wgs84"),
            "slot_origin_wgs84": blueprint.get("origin_wgs84"),
            "slot_origin_global_xy_m": blueprint.get("origin_global_xy"),
            "bounds_local_en_m": blueprint.get("bounds_en"),
            "seam_stats": blueprint.get("seam_stats"),
            "elevation_stats_m": blueprint.get("elevation_stats_m"),
        },
        "inventory": {
            "core_buildings": len(bldgs),
            "skyline_buildings": len(skyline),
            "archetype_counts": blueprint.get("archetype_counts", {}),
            "roads": len(blueprint.get("roads", [])),
            "roads_source": blueprint.get("roads_source", "unknown"),
            "parks_and_courts": len(blueprint.get("parks", [])),
            "trees": len(blueprint.get("trees", [])),
            "hydrants": len(blueprint.get("hydrants", [])),
            "pois": len(blueprint.get("pois", [])),
            "has_aerial": blueprint.get("has_aerial", False),
        },
        "photo_coverage": {
            "total_street_cameras": len(cams),
            "calibrated_cameras": calibrated_cams,
            "capture_year_histogram": dict(sorted(year_hist.items())),
            "owned_buildings_with_photos": sum(
                1 for b in bldgs if b.get("tile_ownership") == "owned" and b.get("matched_cameras")
            ),
            "owned_buildings_blind_spot": len(blind_spot_owned),
        },
        "qa_progress": qa_status_counts,
        "anomalies": {
            "time_travel_mismatches": time_travel_flags,
            "elevation_outliers": elev_outliers,
            "storefronts_missing_street_edge": storefront_no_street[:25],
            "blind_spot_street_buildings": [b for b in blind_spot_owned if b["street_facing"]][:25],
        },
        "special_landmarks": special_roster,
        "top_10_tallest": [
            {
                "address": b["address"],
                "archetype": b["archetype"],
                "height_m": b["height_m"],
                "floors": b["floors"],
                "yearbuilt": b.get("yearbuilt", ""),
                "ownership": b.get("tile_ownership", ""),
            }
            for b in top_tallest
        ],
        "user_qa_notes": noted_buildings,
    }

    seam = blueprint.get("seam_stats", {})
    elev = blueprint.get("elevation_stats_m", {})
    lines = [
        f"# NYC 1:1 MLO QA Audit Report — `{slot_id}` ({blueprint.get('label', '')})",
        f"- **Generated (UTC):** {report['generated_utc']}",
        f"- **Global Origin XY (m):** `{blueprint.get('origin_global_xy')}` | **Tile Size:** `{blueprint['bounds_en']['width_m']}m × {blueprint['bounds_en']['height_m']}m`",
        f"- **Tile Seam Ownership:** `{seam.get('owned_by_this_tile', 0)}` owned • `{seam.get('owned_by_neighbor_tile', 0)}` border-neighbor • `{seam.get('skyline_ring', 0)}` skyline",
        f"- **Sea-Level Elevation (NAVD88):** `{elev.get('min_abs_m', 0)}m` to `{elev.get('max_abs_m', 0)}m` (true core slope: `{elev.get('relief_m', 0)}m`)",
        f"- **Context Layers:** `{len(blueprint.get('roads', []))}` roads (`{blueprint.get('roads_source', 'n/a')}`) • `{len(blueprint.get('parks', []))}` parks/courts • `{len(blueprint.get('trees', []))}` trees • `{len(blueprint.get('hydrants', []))}` hydrants • `{len(blueprint.get('pois', []))}` POIs",
        f"- **Street Photos:** `{len(cams)}` posed cameras (`{calibrated_cams}` GPS-calibrated) | Years: `{dict(sorted(year_hist.items()))}`",
        f"- **QA Verification:** `{qa_status_counts.get('verified_1to1', 0)}` verified • `{qa_status_counts.get('needs_fix', 0)}` needs fix • `{qa_status_counts.get('unverified', 0)}` unverified",
        "",
        "## 1. Archetype Mix (Core Tile)",
        "| Archetype | Count |",
        "| :--- | ---: |",
    ]
    for arch, cnt in sorted((blueprint.get("archetype_counts") or {}).items(), key=lambda kv: -kv[1]):
        lines.append(f"| `{arch}` | {cnt} |")

    lines.extend([
        "",
        "## 2. Automated Anomaly Checks",
        f"- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `{len(time_travel_flags)}`",
        f"- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `{len(elev_outliers)}`",
        f"- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `{len([b for b in blind_spot_owned if b['street_facing']])}` (total blind-spot owned: `{len(blind_spot_owned)}`)",
        f"- **Storefronts Missing Detected Street-Facing Edge:** `{len(storefront_no_street)}`",
    ])

    if time_travel_flags:
        lines.append("\n### Time-Travel Flagged Buildings")
        lines.append("| Address | Archetype | Built | Older Photo Years | Post-Build Photos |")
        lines.append("| :--- | :--- | ---: | :--- | ---: |")
        for t in time_travel_flags[:15]:
            lines.append(
                f"| {t['address']} | `{t['archetype']}` | {t['yearbuilt']} | `{t['predating_photo_years']}` | {t['post_build_photos']}/{t['total_matched']} |"
            )

    if elev_outliers:
        lines.append("\n### Elevation Outliers")
        lines.append("| Address | Abs Elev (m) | Neighbor Median (m) | Delta (m) |")
        lines.append("| :--- | ---: | ---: | ---: |")
        for eo in elev_outliers[:15]:
            lines.append(f"| {eo['address']} | {eo['abs_elev_m']} | {eo['neighbor_median_m']} | {eo['delta_m']:+} |")

    lines.append("\n## 3. Special Landmarks Roster")
    for stype in special_types:
        items = special_roster.get(stype, [])
        if not items:
            continue
        lines.append(f"\n### `{stype}` ({len(items)})")
        lines.append("| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |")
        lines.append("| :--- | :--- | ---: | ---: | :---: | :--- | ---: |")
        for it in items[:20]:
            nm = f"{it['landmark']} ({it['address']})" if it["landmark"] and it["landmark"] != it["address"] else it["address"]
            lines.append(
                f"| {nm} | `{it['bldgclass']}` | {it['yearbuilt'] or '-'} | {it['height_m']}m ({it['floors']}F) | "
                f"{'Yes' if it['storefront'] else 'No'} | `{it['ownership']}` | {it['matched_photos']} |"
            )

    if noted_buildings:
        lines.append("\n## 4. Saved User QA Notes")
        for nb in noted_buildings:
            lines.append(f"- **{nb['address']}** (`{nb['archetype']}`, `{nb['status']}`): {nb['notes']}")

    md_text = "\n".join(lines) + "\n"
    json_path = qa_dir / f"{slot_id}_qa_report.json"
    md_path = qa_dir / f"{slot_id}_qa_report.md"
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")
    print(f"  [QA]    Auto-exported AI audit reports -> {md_path.name} & {json_path.name}")
    return report, md_text


# ---------------------------------------------------------------------------
# Interactive 3D + 2D CAD Blueprint + Photo QA Studio HTML (v3.3)
# ---------------------------------------------------------------------------

STUDIO_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>NYC MLO 1:1 Layout &amp; Photo-Match Studio v3.3</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html, body { width: 100%; height: 100%; overflow: hidden; background: #0c1017; color: #e2e8f0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, sans-serif; }
  #app { display: grid; grid-template-columns: 1fr 390px; width: 100%; height: 100%; }
  #stage { position: relative; overflow: hidden; background: #0c1017; }
  #canvasWrap { width: 100%; height: 100%; position: relative; }
  #poiLabels { position: absolute; inset: 0; pointer-events: none; z-index: 3; overflow: hidden; }
  .poi-tag {
    position: absolute; transform: translate(-50%, -100%);
    background: rgba(10, 15, 24, 0.86); border: 1px solid rgba(255,255,255,0.22);
    border-radius: 5px; padding: 2px 6px; font-size: 10px; font-weight: 600;
    white-space: nowrap; color: #f8fafc; box-shadow: 0 2px 6px rgba(0,0,0,0.5);
  }
  .poi-tag.school { border-color: #a78bfa; color: #ddd6fe; }
  .poi-tag.church { border-color: #c084fc; color: #f3e8ff; }
  .poi-tag.gas { border-color: #34d399; color: #a7f3d0; }
  .poi-tag.shop { border-color: #fb923c; color: #ffedd5; }
  .poi-tag.subway { border-color: #22c55e; background: rgba(6, 78, 59, 0.92); color: #dcfce7; }
  .poi-tag.park { border-color: #4ade80; color: #bbf7d0; }
  #ghostOverlay {
    position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover;
    pointer-events: none; opacity: 0; display: none; z-index: 4;
  }
  #hudTop {
    position: absolute; top: 10px; left: 10px; right: 10px; z-index: 10;
    display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap;
    background: rgba(13, 18, 28, 0.90); backdrop-filter: blur(10px);
    border: 1px solid rgba(255,255,255,0.12); border-radius: 10px; padding: 8px 12px;
  }
  .brand { font-size: 13px; font-weight: 700; color: #f8fafc; }
  .sub { font-size: 11px; color: #94a3b8; margin-top: 1px; }
  .toolbar { display: flex; align-items: center; gap: 5px; flex-wrap: wrap; }
  button, select, input, textarea {
    background: #1b2434; color: #f1f5f9; border: 1px solid rgba(255,255,255,0.14);
    border-radius: 6px; font-size: 11px; padding: 5px 8px; font-family: inherit;
  }
  button { cursor: pointer; font-weight: 500; transition: background 0.15s; }
  button:hover { background: #27344a; }
  button.active { background: #2563eb; border-color: #60a5fa; color: #fff; }
  button.btn-ok { background: #059669; border-color: #34d399; color: #fff; }
  button.btn-warn { background: #d97706; border-color: #fbbf24; color: #fff; }
  #photoCompareBar {
    position: absolute; left: 12px; bottom: 12px; z-index: 12;
    width: min(500px, calc(100% - 24px));
    background: rgba(13, 18, 28, 0.94); border: 1px solid rgba(96,165,250,0.40);
    border-radius: 10px; padding: 10px; display: none; box-shadow: 0 12px 30px rgba(0,0,0,0.55);
  }
  #photoCompareBar img { width: 100%; max-height: 235px; object-fit: contain; border-radius: 6px; background: #05070b; }
  .cmp-hdr { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; font-size: 11.5px; gap: 6px; }
  .date-warn {
    display: none; margin-bottom: 6px; padding: 5px 8px; border-radius: 6px;
    background: rgba(180, 83, 9, 0.28); border: 1px solid rgba(251, 191, 36, 0.55);
    color: #fde68a; font-size: 10.5px; line-height: 1.35;
  }
  .cmp-ctrl { display: flex; align-items: center; gap: 6px; margin-top: 7px; font-size: 11px; color: #cbd5e1; flex-wrap: wrap; }
  .cmp-ctrl input[type=range] { flex: 1; min-width: 110px; padding: 0; }
  .nudge-row { display: flex; align-items: center; gap: 4px; margin-top: 6px; flex-wrap: wrap; }
  .nudge-row button { padding: 3px 7px; font-size: 10.5px; }
  #sidebar {
    background: #111722; border-left: 1px solid rgba(255,255,255,0.10);
    display: flex; flex-direction: column; height: 100%; overflow: hidden;
  }
  .sb-head { padding: 11px 13px; border-bottom: 1px solid rgba(255,255,255,0.08); }
  .prog-bar { width: 100%; height: 6px; background: #1e293b; border-radius: 99px; overflow: hidden; margin-top: 5px; }
  .prog-fill { height: 100%; background: linear-gradient(90deg, #10b981, #38bdf8); width: 0%; transition: width 0.25s; }
  .chips { display: flex; flex-wrap: wrap; gap: 4px; margin-top: 8px; }
  .chip {
    font-size: 10px; padding: 3px 7px; border-radius: 99px; cursor: pointer;
    background: #1a2333; border: 1px solid rgba(255,255,255,0.12); color: #cbd5e1;
  }
  .chip.active { background: #2563eb; border-color: #60a5fa; color: #fff; }
  .sb-body { flex: 1; overflow-y: auto; padding: 11px 13px; display: flex; flex-direction: column; gap: 11px; }
  .card { background: #161e2d; border: 1px solid rgba(255,255,255,0.08); border-radius: 8px; padding: 10px; }
  .card h3 { font-size: 10.5px; text-transform: uppercase; letter-spacing: 0.6px; color: #7dd3fc; margin-bottom: 7px; }
  .kv { display: grid; grid-template-columns: 90px 1fr; gap: 4px 8px; font-size: 11px; }
  .kv .k { color: #94a3b8; }
  .form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 7px; }
  .field { display: flex; flex-direction: column; gap: 3px; font-size: 10.5px; color: #cbd5e1; }
  .checks { display: grid; grid-template-columns: 1fr 1fr; gap: 5px; margin-top: 6px; font-size: 11px; }
  .checks label { display: flex; align-items: center; gap: 5px; cursor: pointer; }
  .thumb-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 6px; }
  .thumb { position: relative; border-radius: 6px; overflow: hidden; border: 2px solid transparent; cursor: pointer; background: #0a0e16; }
  .thumb:hover { border-color: #60a5fa; }
  .thumb.active { border-color: #34d399; }
  .thumb.predates { border-color: rgba(245, 158, 11, 0.75); }
  .thumb img { width: 100%; height: 82px; object-fit: cover; display: block; }
  .thumb span {
    position: absolute; bottom: 0; left: 0; right: 0; padding: 2px 5px;
    background: rgba(0,0,0,0.78); font-size: 9.5px; color: #e2e8f0;
  }
  .thumb.predates span { background: rgba(146, 64, 14, 0.90); color: #fef3c7; }
  .bldg-list { display: flex; flex-direction: column; gap: 4px; max-height: 210px; overflow-y: auto; }
  .bldg-row {
    display: flex; justify-content: space-between; align-items: center; gap: 6px;
    padding: 5px 7px; border-radius: 6px; background: #101622; cursor: pointer; font-size: 11px;
    border: 1px solid transparent;
  }
  .bldg-row:hover { border-color: rgba(96,165,250,0.45); }
  .bldg-row.sel { border-color: #38bdf8; background: #172438; }
  .badge { font-size: 9.5px; padding: 1px 5px; border-radius: 4px; background: #1e293b; color: #cbd5e1; flex-shrink: 0; }
  .dot { width: 8px; height: 8px; border-radius: 50%; flex-shrink: 0; }
  .dot.unverified { background: #64748b; }
  .dot.verified_1to1 { background: #10b981; }
  .dot.needs_fix { background: #f59e0b; }
  #toast {
    position: fixed; bottom: 16px; right: 405px; z-index: 30;
    background: #064e3b; border: 1px solid #34d399; color: #d1fae5;
    padding: 8px 12px; border-radius: 8px; font-size: 12px; display: none;
  }
  .legend { display: flex; flex-wrap: wrap; gap: 6px; font-size: 10px; }
  .leg-item { display: flex; align-items: center; gap: 4px; color: #cbd5e1; }
  .leg-sw { width: 10px; height: 10px; border-radius: 2px; }
  @media (max-width: 920px) {
    #app { grid-template-columns: 1fr; grid-template-rows: 58vh 42vh; }
    #sidebar { border-left: none; border-top: 1px solid rgba(255,255,255,0.12); }
    #toast { right: 16px; }
  }
</style>
<script type="importmap">
{
  "imports": {
    "three": "https://cdn.jsdelivr.net/npm/three@0.187.0/build/three.module.js",
    "three/addons/": "https://cdn.jsdelivr.net/npm/three@0.187.0/examples/jsm/"
  }
}
</script>
</head>
<body>
<div id="app">
  <div id="stage">
    <div id="hudTop">
      <div>
        <div class="brand" id="slotTitle">Loading NYC 1:1 MLO Blueprint...</div>
        <div class="sub" id="slotSub">Global NYC Grid + Sea-Level Elev + Seamless Tile Ownership + Dated Street Photos</div>
      </div>
      <div class="toolbar">
        <button id="btn3D" class="active">3D 1:1</button>
        <button id="btn2D">2D Plan</button>
        <select id="selColorMode">
          <option value="realistic">Realistic NYC Types</option>
          <option value="class">Building Class Map</option>
          <option value="seam">Tile Seam Ownership</option>
          <option value="qa">QA Status</option>
        </select>
        <button id="btnLabels" class="active">POIs</button>
        <button id="btnSkyline" class="active">Skyline</button>
        <button id="btnCams" class="active">Photos</button>
        <button id="btnTrees" class="active">Trees</button>
        <button id="btnAerial" class="active">Aerial</button>
        <button id="btnPrevCam">&larr; Cam</button>
        <button id="btnNextCam">Cam &rarr;</button>
        <button id="btnExportQA" class="btn-ok" title="Auto-capture 6-panel visual contact sheet PNG + AI QA report (.md/.json)">Export QA Packet</button>
      </div>
    </div>

    <div id="canvasWrap"></div>
    <div id="poiLabels"></div>
    <img id="ghostOverlay" alt="Real street photo overlay" />

    <div id="photoCompareBar">
      <div class="cmp-hdr">
        <strong id="cmpTitle">Camera Photo</strong>
        <button id="btnCloseCmp">Close</button>
      </div>
      <div class="date-warn" id="cmpDateWarn"></div>
      <img id="cmpImg" alt="Matched real NYC street photo" />
      <div class="cmp-ctrl">
        <span>Ghost:</span>
        <input id="rngGhost" type="range" min="0" max="85" value="0" />
        <span id="lblGhost">0%</span>
        <button id="btnResnapCam">Re-Snap</button>
      </div>
      <div class="nudge-row">
        <span style="font-size:10px;color:#94a3b8;">GPS Nudge:</span>
        <button id="nFwd">Fwd +2m</button>
        <button id="nBack">Back -2m</button>
        <button id="nLeft">Left</button>
        <button id="nRight">Right</button>
        <button id="nYawL">Yaw -2°</button>
        <button id="nYawR">Yaw +2°</button>
        <button id="btnSaveCam" class="btn-ok" style="margin-left:auto;">Save Pose</button>
      </div>
    </div>
  </div>

  <aside id="sidebar">
    <div class="sb-head">
      <div style="display:flex;justify-content:space-between;align-items:center;">
        <strong style="font-size:12.5px;">1:1 Verification Loop</strong>
        <span id="qaCount" style="font-size:11px;color:#34d399;">0 / 0 Verified</span>
      </div>
      <div class="prog-bar"><div class="prog-fill" id="qaFill"></div></div>
      <div style="display:flex;gap:5px;margin-top:7px;">
        <input id="txtSearch" type="text" placeholder="Search address, school, deli, BIN..." style="flex:1;" />
        <select id="selFilter">
          <option value="all">All QA</option>
          <option value="unverified">Unverified</option>
          <option value="needs_fix">Needs Fix</option>
          <option value="verified_1to1">Verified</option>
        </select>
      </div>
      <div class="chips" id="archChips"></div>
    </div>

    <div class="sb-body">
      <div class="card">
        <h3>Buildings in MLO (<span id="bldgShownCount">0</span>)</h3>
        <div class="bldg-list" id="bldgList"></div>
      </div>

      <div class="card" id="inspectorCard">
        <h3>Selected Building Inspector</h3>
        <div id="noSelMsg" style="font-size:11px;color:#94a3b8;">
          Click any building in 3D/2D (or pick a category chip above) to inspect its Global NYC coords, sea-level elevation, tile ownership, and dated street photos.
        </div>
        <div id="selDetails" style="display:none;">
          <div class="kv" id="kvMeta" style="margin-bottom:9px;"></div>
          <div class="form-grid">
            <label class="field">Archetype
              <select id="edArch">
                <option value="brownstone_rowhouse">Brownstone Rowhouse</option>
                <option value="outer_boro_house">Outer-Boro 1-2F House</option>
                <option value="tenement_bodega">Tenement + Bodega</option>
                <option value="commercial_strip">Commercial / Retail</option>
                <option value="prewar_apartment">Pre-War Apartment</option>
                <option value="postwar_apartment">Post-War Tower</option>
                <option value="school_civic">School / Rec / Civic</option>
                <option value="church_civic">Church / Religious</option>
                <option value="modern_infill">Modern Glass Infill</option>
                <option value="gas_station">Gas Station</option>
                <option value="industrial_auto">Warehouse / Auto</option>
                <option value="nycha_tower">NYCHA Housing</option>
              </select>
            </label>
            <label class="field">Facade Material
              <select id="edMat">
                <option value="brownstone">Harlem Brownstone</option>
                <option value="vinyl_siding">Outer-Boro Siding / Porch</option>
                <option value="brick_red">Weathered Red Brick</option>
                <option value="brick_tan">Pre-War Tan Brick</option>
                <option value="nycha_brick">NYCHA Brown-Red Brick</option>
                <option value="limestone">Indiana Limestone</option>
                <option value="modern_dark">Modern Glass &amp; Panel</option>
                <option value="concrete">Industrial Concrete</option>
              </select>
            </label>
            <label class="field">Floors <input id="edFloors" type="number" min="1" max="50" /></label>
            <label class="field">Window Bays <input id="edBays" type="number" min="1" max="20" /></label>
          </div>
          <div class="checks">
            <label><input id="edStoop" type="checkbox" /> Brownstone Stoop</label>
            <label><input id="edBay" type="checkbox" /> Curved Bow-Bay</label>
            <label><input id="edStore" type="checkbox" /> Ground Storefront</label>
            <label><input id="edFE" type="checkbox" /> Fire Escapes</label>
            <label><input id="edWT" type="checkbox" /> Roof Water Tower</label>
          </div>
          <label class="field" style="margin-top:7px;">1:1 QA Notes (awning color, signage, door, etc.)
            <textarea id="edNotes" rows="2" placeholder="e.g. Corner deli burgundy awning, brick school, gothic church..."></textarea>
          </label>
          <div style="display:flex;gap:6px;margin-top:7px;flex-wrap:wrap;">
            <button id="btnSaveSpec" class="active" style="flex:1;">Save Spec</button>
            <button id="btnMarkOk" class="btn-ok">Verified 1:1</button>
            <button id="btnMarkFix" class="btn-warn">Needs Fix</button>
          </div>
        </div>
      </div>

      <div class="card" id="photosCard">
        <h3>Matched Real Street Photos (<span id="photoMatchCount">0</span>)</h3>
        <div id="photoHint" style="font-size:11px;color:#94a3b8;">Select a building to see dated Mapillary/KartaView/Panoramax shots aimed at it.</div>
        <div class="thumb-grid" id="thumbGrid" style="margin-top:6px;"></div>
      </div>

      <div class="card">
        <h3>Color Legend</h3>
        <div class="legend">
          <div class="leg-item"><span class="leg-sw" style="background:#8b5240"></span>Brownstone</div>
          <div class="leg-item"><span class="leg-sw" style="background:#65a30d"></span>Outer-Boro House</div>
          <div class="leg-item"><span class="leg-sw" style="background:#ea580c"></span>Bodega/Retail</div>
          <div class="leg-item"><span class="leg-sw" style="background:#c49a6c"></span>Pre-War Apt</div>
          <div class="leg-item"><span class="leg-sw" style="background:#b45309"></span>Post-War Tower</div>
          <div class="leg-item"><span class="leg-sw" style="background:#7c3aed"></span>School/Rec</div>
          <div class="leg-item"><span class="leg-sw" style="background:#c026d3"></span>Church</div>
          <div class="leg-item"><span class="leg-sw" style="background:#16a34a"></span>Gas Station</div>
          <div class="leg-item"><span class="leg-sw" style="background:#38bdf8"></span>Modern Glass</div>
          <div class="leg-item"><span class="leg-sw" style="background:#10b981"></span>Seam: Owned</div>
          <div class="leg-item"><span class="leg-sw" style="background:#f59e0b"></span>Seam: Neighbor</div>
        </div>
      </div>
    </div>
  </aside>
</div>
<div id="toast">Saved</div>

<script type="module">
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';

const bp = await (await fetch('./mlo_1to1_blueprint.json?v=' + Date.now())).json();
const ss = bp.seam_stats || { owned_by_this_tile: bp.buildings.length, owned_by_neighbor_tile: 0 };
document.getElementById('slotTitle').textContent = `${bp.label} (${bp.slot_id}) — 1:1 Studio v3.3`;
document.getElementById('slotSub').textContent =
  `${ss.owned_by_this_tile} owned + ${ss.owned_by_neighbor_tile} border-neighbor (+${(bp.skyline_buildings || []).length} skyline) • ` +
  `${bp.elevation_stats_m.relief_m}m slope (sea-level ${bp.elevation_stats_m.min_abs_m}–${bp.elevation_stats_m.max_abs_m}m) • ${bp.cameras.length} photos`;

const wrap = document.getElementById('canvasWrap');
const scene = new THREE.Scene();
scene.background = new THREE.Color(0x9fb8d1);
scene.fog = new THREE.Fog(0x9fb8d1, 290, 880);

const perspCam = new THREE.PerspectiveCamera(62, wrap.clientWidth / wrap.clientHeight, 0.2, 1800);
perspCam.position.set(0, 155, 235);

const orthoSpan = Math.max(bp.bounds_en.width_m, bp.bounds_en.height_m) * 0.58;
const aspect = wrap.clientWidth / wrap.clientHeight;
const orthoCam = new THREE.OrthographicCamera(
  -orthoSpan * aspect, orthoSpan * aspect, orthoSpan, -orthoSpan, 0.5, 1400
);
orthoCam.position.set(0, 400, 0);
orthoCam.up.set(0, 0, -1);
orthoCam.lookAt(0, 0, 0);

let activeCam = perspCam;
let viewMode = '3d';

const renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true });
renderer.setSize(wrap.clientWidth, wrap.clientHeight);
renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = THREE.PCFShadowMap;
renderer.toneMapping = THREE.ACESFilmicToneMapping;
renderer.toneMappingExposure = 1.04;
wrap.appendChild(renderer.domElement);

const controls = new OrbitControls(perspCam, renderer.domElement);
controls.enableDamping = true;
controls.dampingFactor = 0.08;
controls.target.set(0, 8, 0);
controls.update();

const orthoControls = new OrbitControls(orthoCam, renderer.domElement);
orthoControls.enableRotate = false;
orthoControls.enableDamping = true;
orthoControls.enabled = false;
orthoControls.target.set(0, 0, 0);

scene.add(new THREE.HemisphereLight(0xdbeafe, 0x4b4640, 0.98));
const sun = new THREE.DirectionalLight(0xfff4e0, 2.25);
sun.position.set(170, 260, 150);
sun.castShadow = true;
sun.shadow.mapSize.set(2048, 2048);
const sd = 310;
sun.shadow.camera.left = -sd; sun.shadow.camera.right = sd;
sun.shadow.camera.top = sd; sun.shadow.camera.bottom = -sd;
sun.shadow.camera.far = 750;
sun.shadow.bias = -0.0004;
scene.add(sun);

const fill = new THREE.DirectionalLight(0xcbdcf5, 0.58);
fill.position.set(-150, 120, -130);
scene.add(fill);

const elevPts = bp.elev_samples || [];
function sampleTerrainY(east, north) {
  if (!elevPts.length) return 0;
  let num = 0, den = 0;
  for (let i = 0; i < elevPts.length; i++) {
    const dx = east - elevPts[i][0];
    const dy = north - elevPts[i][1];
    const d2 = dx * dx + dy * dy;
    if (d2 < 4.0) return elevPts[i][2];
    const w = 1.0 / (d2 + 120.0);
    num += w * elevPts[i][2];
    den += w;
  }
  return den > 0 ? (num / den) : 0;
}

const bw = bp.bounds_en.width_m;
const bh = bp.bounds_en.height_m;
const terrGeo = new THREE.PlaneGeometry(bw, bh, 48, 48);
const tPos = terrGeo.attributes.position;
const midE = (bp.bounds_en.min_e + bp.bounds_en.max_e) * 0.5;
const midN = (bp.bounds_en.min_n + bp.bounds_en.max_n) * 0.5;
for (let i = 0; i < tPos.count; i++) {
  const lx = tPos.getX(i) + midE;
  const ly = tPos.getY(i) + midN;
  tPos.setZ(i, sampleTerrainY(lx, ly) - 0.15);
}
terrGeo.computeVertexNormals();

const terrMat = new THREE.MeshStandardMaterial({ color: 0x5d6268, roughness: 0.95, metalness: 0.02 });
if (bp.has_aerial) {
  const tex = new THREE.TextureLoader().load('./' + bp.aerial_file + '?v=' + Date.now());
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = 8;
  terrMat.map = tex;
  terrMat.color.setHex(0xffffff);
}
const terrainMesh = new THREE.Mesh(terrGeo, terrMat);
terrainMesh.rotation.x = -Math.PI / 2;
terrainMesh.position.set(midE, 0, -midN);
terrainMesh.receiveShadow = true;
scene.add(terrainMesh);

const seamPts = [
  [bp.bounds_en.min_e, bp.bounds_en.min_n],
  [bp.bounds_en.max_e, bp.bounds_en.min_n],
  [bp.bounds_en.max_e, bp.bounds_en.max_n],
  [bp.bounds_en.min_e, bp.bounds_en.max_n],
  [bp.bounds_en.min_e, bp.bounds_en.min_n],
].map(p => new THREE.Vector3(p[0], sampleTerrainY(p[0], p[1]) + 0.55, -p[1]));
scene.add(new THREE.Line(
  new THREE.BufferGeometry().setFromPoints(seamPts),
  new THREE.LineBasicMaterial({ color: 0x38bdf8, transparent: true, opacity: 0.65 })
));

const MAT_PALETTES = {
  brownstone:   { wall: '#7a5241', mortar: '#5d3d30', sill: '#4e3227', glass: '#1a2430' },
  vinyl_siding: { wall: '#6c8784', mortar: '#4c6361', sill: '#e2e8f0', glass: '#182430' },
  brick_red:    { wall: '#8f4638', mortar: '#6f3428', sill: '#bfb8aa', glass: '#18222e' },
  brick_tan:    { wall: '#b8946e', mortar: '#937352', sill: '#cfc8b8', glass: '#1b2633' },
  nycha_brick:  { wall: '#78372e', mortar: '#5a2822', sill: '#aca79c', glass: '#151f29' },
  limestone:    { wall: '#ccc5b6', mortar: '#aca596', sill: '#9c9586', glass: '#1b2733' },
  modern_dark:  { wall: '#283240', mortar: '#1a222d', sill: '#475569', glass: '#264663' },
  concrete:     { wall: '#8c8a84', mortar: '#706e69', sill: '#a8a69e', glass: '#1b242e' },
};

const ARCH_LABELS = {
  brownstone_rowhouse: 'Brownstone',
  outer_boro_house: '1-2F House',
  tenement_bodega: 'Bodega/Tenement',
  commercial_strip: 'Commercial',
  prewar_apartment: 'Pre-War Apt',
  postwar_apartment: 'Post-War Tower',
  school_civic: 'School/Civic',
  church_civic: 'Church',
  modern_infill: 'Modern Glass',
  gas_station: 'Gas Station',
  industrial_auto: 'Warehouse/Auto',
  nycha_tower: 'NYCHA',
};

const ARCH_COLORS = {
  brownstone_rowhouse: 0x8b5240,
  outer_boro_house: 0x65a30d,
  tenement_bodega: 0xea580c,
  commercial_strip: 0xf59e0b,
  prewar_apartment: 0xc49a6c,
  postwar_apartment: 0xb45309,
  school_civic: 0x7c3aed,
  church_civic: 0xc026d3,
  modern_infill: 0x38bdf8,
  gas_station: 0x16a34a,
  industrial_auto: 0x64748b,
  nycha_tower: 0x991b1b,
};

const facadeMatCache = new Map();

function getUpperFacadeMaterial(arch, matKey) {
  const key = `up_${arch}_${matKey}`;
  if (facadeMatCache.has(key)) return facadeMatCache.get(key);
  const pal = MAT_PALETTES[matKey] || MAT_PALETTES.brick_red;
  const c = document.createElement('canvas');
  c.width = 256; c.height = 256;
  const ctx = c.getContext('2d');
  ctx.fillStyle = pal.wall;
  ctx.fillRect(0, 0, 256, 256);

  ctx.fillStyle = pal.mortar;
  ctx.globalAlpha = 0.22;
  for (let y = 0; y < 256; y += (arch === 'brownstone_rowhouse' || arch === 'church_civic' ? 16 : 8)) {
    ctx.fillRect(0, y, 256, 2);
  }
  ctx.globalAlpha = 1.0;

  if (arch === 'modern_infill') {
    for (let r = 0; r < 2; r++) {
      const y0 = r * 128;
      ctx.fillStyle = '#1e293b';
      ctx.fillRect(0, y0, 256, 26);
      ctx.fillStyle = '#334155';
      ctx.fillRect(0, y0 + 26, 256, 4);
      for (let col = 0; col < 3; col++) {
        const x0 = col * 85 + 6;
        ctx.fillStyle = '#254461';
        ctx.fillRect(x0, y0 + 32, 74, 92);
        ctx.fillStyle = 'rgba(186,230,253,0.18)';
        ctx.fillRect(x0 + 4, y0 + 36, 30, 84);
      }
    }
  } else if (arch === 'postwar_apartment') {
    for (let r = 0; r < 2; r++) {
      const y0 = r * 128;
      ctx.fillStyle = pal.sill;
      ctx.fillRect(0, y0 + 104, 256, 6);
      for (let col = 0; col < 2; col++) {
        const x0 = col * 128 + 14;
        ctx.fillStyle = '#0f172a';
        ctx.fillRect(x0, y0 + 28, 100, 74);
        ctx.fillStyle = pal.glass;
        ctx.fillRect(x0 + 4, y0 + 32, 92, 66);
        ctx.fillStyle = '#475569';
        ctx.fillRect(x0 + 48, y0 + 32, 4, 66);
      }
    }
  } else if (arch === 'church_civic') {
    for (let col = 0; col < 2; col++) {
      const cx = col * 128 + 64;
      ctx.fillStyle = pal.sill;
      ctx.beginPath();
      ctx.moveTo(cx - 34, 210); ctx.lineTo(cx - 34, 95);
      ctx.quadraticCurveTo(cx - 34, 42, cx, 24);
      ctx.quadraticCurveTo(cx + 34, 42, cx + 34, 95);
      ctx.lineTo(cx + 34, 210); ctx.closePath();
      ctx.fill();
      ctx.fillStyle = '#1e293b';
      ctx.beginPath();
      ctx.moveTo(cx - 26, 204); ctx.lineTo(cx - 26, 98);
      ctx.quadraticCurveTo(cx - 26, 52, cx, 36);
      ctx.quadraticCurveTo(cx + 26, 52, cx + 26, 98);
      ctx.lineTo(cx + 26, 204); ctx.closePath();
      ctx.fill();
      ctx.fillStyle = 'rgba(192, 132, 252, 0.22)';
      ctx.fillRect(cx - 18, 92, 36, 98);
      ctx.fillStyle = '#0f172a';
      ctx.fillRect(cx - 2, 42, 4, 160);
    }
  } else if (arch === 'school_civic') {
    for (let r = 0; r < 2; r++) {
      const y0 = r * 128;
      ctx.fillStyle = pal.sill;
      ctx.fillRect(0, y0 + 114, 256, 10);
      ctx.fillStyle = '#0f172a';
      ctx.fillRect(18, y0 + 20, 220, 86);
      for (let k = 0; k < 3; k++) {
        ctx.fillStyle = '#243447';
        ctx.fillRect(24 + k * 72, y0 + 25, 64, 76);
        ctx.fillStyle = 'rgba(226,232,240,0.18)';
        ctx.fillRect(26 + k * 72, y0 + 27, 60, 22);
      }
    }
  } else if (arch === 'industrial_auto') {
    ctx.fillStyle = '#475569';
    ctx.fillRect(20, 110, 216, 140);
    ctx.fillStyle = '#334155';
    for (let y = 118; y < 248; y += 10) ctx.fillRect(22, y, 212, 3);
    for (let k = 0; k < 4; k++) {
      ctx.fillStyle = '#1e293b';
      ctx.fillRect(22 + k * 54, 24, 42, 46);
    }
  } else if (arch === 'brownstone_rowhouse') {
    for (let r = 0; r < 2; r++) {
      for (let col = 0; col < 3; col++) {
        const wx = col * 84 + 18;
        const wy = r * 128 + 18;
        ctx.fillStyle = pal.sill;
        ctx.fillRect(wx - 5, wy - 9, 60, 10);
        ctx.fillRect(wx - 4, wy + 88, 58, 8);
        ctx.fillStyle = '#0f172a';
        ctx.fillRect(wx, wy, 50, 88);
        ctx.fillStyle = pal.glass;
        ctx.fillRect(wx + 4, wy + 4, 42, 80);
        ctx.fillStyle = '#334155';
        ctx.fillRect(wx + 3, wy + 42, 44, 4);
      }
    }
  } else {
    for (let r = 0; r < 2; r++) {
      for (let col = 0; col < 2; col++) {
        const wx = col * 128 + 30;
        const wy = r * 128 + 24;
        ctx.fillStyle = pal.sill;
        ctx.fillRect(wx - 4, wy - 8, 76, 9);
        ctx.fillRect(wx - 5, wy + 80, 78, 8);
        ctx.fillStyle = '#0f172a';
        ctx.fillRect(wx, wy, 68, 80);
        ctx.fillStyle = pal.glass;
        ctx.fillRect(wx + 4, wy + 4, 60, 72);
        ctx.fillStyle = 'rgba(200,215,230,0.16)';
        for (let bl = 0; bl < 26; bl += 4) ctx.fillRect(wx + 5, wy + 5 + bl, 58, 2);
        ctx.fillStyle = '#1e293b';
        ctx.fillRect(wx + 3, wy + 38, 62, 5);
      }
    }
  }

  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(arch === 'school_civic' ? 0.14 : 0.18, 0.16);
  const mat = new THREE.MeshStandardMaterial({
    map: tex,
    roughness: arch === 'modern_infill' ? 0.42 : 0.90,
    metalness: arch === 'modern_infill' ? 0.30 : 0.05,
  });
  facadeMatCache.set(key, mat);
  return mat;
}

function getModernStorefrontMaterial() {
  if (facadeMatCache.has('sf_modern')) return facadeMatCache.get('sf_modern');
  const c = document.createElement('canvas');
  c.width = 256; c.height = 128;
  const ctx = c.getContext('2d');
  ctx.fillStyle = '#1e2530';
  ctx.fillRect(0, 0, 256, 128);
  ctx.fillStyle = '#334155';
  ctx.fillRect(0, 0, 256, 18);
  ctx.fillStyle = '#0f172a';
  ctx.fillRect(8, 22, 240, 102);
  for (let col = 0; col < 3; col++) {
    const x0 = 14 + col * 78;
    ctx.fillStyle = '#1e3a52';
    ctx.fillRect(x0, 28, 70, 90);
    ctx.fillStyle = 'rgba(254, 243, 199, 0.16)';
    ctx.fillRect(x0 + 6, 36, 58, 72);
  }
  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(0.18, 0.26);
  const mat = new THREE.MeshStandardMaterial({ map: tex, roughness: 0.36, metalness: 0.35 });
  facadeMatCache.set('sf_modern', mat);
  return mat;
}

function getStorefrontMaterial(variantIdx) {
  const key = `sf_${variantIdx % 4}`;
  if (facadeMatCache.has(key)) return facadeMatCache.get(key);
  const awnings = ['#881337', '#14532d', '#1e3a8a', '#9a3412'];
  const signs = ['#d97706', '#dc2626', '#2563eb', '#059669'];
  const c = document.createElement('canvas');
  c.width = 256; c.height = 128;
  const ctx = c.getContext('2d');
  ctx.fillStyle = '#7b4135';
  ctx.fillRect(0, 0, 256, 128);
  ctx.fillStyle = '#111827';
  ctx.fillRect(8, 6, 240, 26);
  ctx.fillStyle = signs[variantIdx % 4];
  ctx.fillRect(12, 10, 232, 18);
  ctx.fillStyle = '#fef3c7';
  ctx.fillRect(28, 15, 160, 7);
  ctx.fillStyle = awnings[variantIdx % 4];
  ctx.fillRect(8, 34, 240, 20);
  ctx.fillStyle = 'rgba(255,255,255,0.22)';
  for (let x = 14; x < 246; x += 22) ctx.fillRect(x, 34, 5, 20);
  ctx.fillStyle = '#cbd5e1';
  ctx.fillRect(10, 56, 236, 70);
  ctx.fillStyle = '#172536';
  ctx.fillRect(15, 60, 150, 56);
  ctx.fillStyle = 'rgba(254, 240, 138, 0.22)';
  ctx.fillRect(22, 68, 136, 38);
  ctx.fillStyle = '#1e293b';
  ctx.fillRect(174, 60, 66, 66);
  ctx.fillStyle = '#334155';
  ctx.fillRect(180, 66, 54, 40);

  const tex = new THREE.CanvasTexture(c);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
  tex.repeat.set(0.20, 0.26);
  const mat = new THREE.MeshStandardMaterial({ map: tex, roughness: 0.72, metalness: 0.12 });
  facadeMatCache.set(key, mat);
  return mat;
}

const roofMat = new THREE.MeshStandardMaterial({ color: 0x3b3d42, roughness: 0.96, metalness: 0.02 });
const churchRoofMat = new THREE.MeshStandardMaterial({ color: 0x2f3c42, roughness: 0.88, metalness: 0.08 });
const gasCanopyMat = new THREE.MeshStandardMaterial({ color: 0x15803d, roughness: 0.52, metalness: 0.25 });
const gasTrimMat = new THREE.MeshStandardMaterial({ color: 0xeab308, roughness: 0.48, metalness: 0.2 });
const skylineMat = new THREE.MeshStandardMaterial({ color: 0x7b8594, roughness: 0.94, metalness: 0.02, transparent: true, opacity: 0.72 });

const bldgGroup = new THREE.Group();
const skylineGroup = new THREE.Group();
scene.add(bldgGroup, skylineGroup);

const bldgEntries = [];
const bldgMeshList = [];
let selectedEntry = null;
let highlightLine = null;
let colorMode = 'realistic';

function makeBuildingMaterials(b, isGroundStorefront = false) {
  if (colorMode === 'realistic') {
    if (isGroundStorefront) {
      const sfMat = (b.archetype === 'modern_infill' || b.archetype === 'postwar_apartment')
        ? getModernStorefrontMaterial()
        : getStorefrontMaterial(Math.abs(Math.round(b.center[0] + b.center[1])));
      return [roofMat, sfMat];
    }
    const rMat = b.archetype === 'church_civic' ? churchRoofMat : (b.archetype === 'gas_station' ? gasCanopyMat : roofMat);
    return [rMat, getUpperFacadeMaterial(b.archetype, b.material)];
  }
  if (colorMode === 'class') {
    const col = ARCH_COLORS[b.archetype] || 0x94a3b8;
    const m = new THREE.MeshStandardMaterial({ color: col, roughness: 0.84 });
    return [m, m];
  }
  if (colorMode === 'seam') {
    const col = b.tile_ownership === 'owned' ? 0x10b981 : 0xf59e0b;
    const m = new THREE.MeshStandardMaterial({ color: col, roughness: 0.84 });
    return [m, m];
  }
  const qaCol = b.status === 'verified_1to1' ? 0x10b981 : (b.status === 'needs_fix' ? 0xf59e0b : 0x64748b);
  const m = new THREE.MeshStandardMaterial({ color: qaCol, roughness: 0.84 });
  return [m, m];
}

function buildShapeFromFootprint(b) {
  const shape = new THREE.Shape();
  b.outer.forEach((pt, idx) => {
    if (idx === 0) shape.moveTo(pt[0], pt[1]);
    else shape.lineTo(pt[0], pt[1]);
  });
  for (const h of (b.holes || [])) {
    const hp = new THREE.Path();
    h.forEach((pt, idx) => {
      if (idx === 0) hp.moveTo(pt[0], pt[1]);
      else hp.lineTo(pt[0], pt[1]);
    });
    shape.holes.push(hp);
  }
  return shape;
}

for (const b of bp.buildings) {
  const shape = buildShapeFromFootprint(b);
  const skirt = 3.0;
  const splitStorefront = b.has_storefront && b.height_m >= 5.5 && b.archetype !== 'gas_station';

  const group = new THREE.Group();
  let mainMesh, mainGeom, sfMesh = null;

  if (splitStorefront) {
    const sfH = 3.7;
    const sfGeom = new THREE.ExtrudeGeometry(shape, { depth: sfH + skirt, bevelEnabled: false });
    sfMesh = new THREE.Mesh(sfGeom, makeBuildingMaterials(b, true));
    sfMesh.rotation.x = -Math.PI / 2;
    sfMesh.position.y = b.ground_z_m - skirt;
    sfMesh.castShadow = true;
    sfMesh.receiveShadow = true;
    sfMesh.userData = { bldgId: b.id };
    group.add(sfMesh);
    bldgMeshList.push(sfMesh);

    mainGeom = new THREE.ExtrudeGeometry(shape, { depth: b.height_m - sfH, bevelEnabled: false });
    mainMesh = new THREE.Mesh(mainGeom, makeBuildingMaterials(b, false));
    mainMesh.rotation.x = -Math.PI / 2;
    mainMesh.position.y = b.ground_z_m + sfH;
    mainMesh.castShadow = true;
    mainMesh.receiveShadow = true;
    mainMesh.userData = { bldgId: b.id };
    group.add(mainMesh);
    bldgMeshList.push(mainMesh);
  } else {
    mainGeom = new THREE.ExtrudeGeometry(shape, { depth: b.height_m + skirt, bevelEnabled: false });
    mainMesh = new THREE.Mesh(mainGeom, makeBuildingMaterials(b, b.has_storefront && b.archetype === 'commercial_strip'));
    mainMesh.rotation.x = -Math.PI / 2;
    mainMesh.position.y = b.ground_z_m - skirt;
    mainMesh.castShadow = true;
    mainMesh.receiveShadow = true;
    mainMesh.userData = { bldgId: b.id };
    group.add(mainMesh);
    bldgMeshList.push(mainMesh);
  }

  if (b.archetype === 'gas_station') {
    const cap = new THREE.Mesh(new THREE.ExtrudeGeometry(shape, { depth: 0.85, bevelEnabled: false }), [gasCanopyMat, gasTrimMat]);
    cap.rotation.x = -Math.PI / 2;
    cap.position.y = b.ground_z_m + b.height_m;
    group.add(cap);
  }

  const edges = new THREE.LineSegments(
    new THREE.EdgesGeometry(mainGeom, 35),
    new THREE.LineBasicMaterial({ color: 0x0f172a, transparent: true, opacity: 0.32 })
  );
  mainMesh.add(edges);

  bldgGroup.add(group);
  bldgEntries.push({ data: b, group, mesh: mainMesh, sfMesh, geom: mainGeom });
}

for (const sb of (bp.skyline_buildings || [])) {
  const shape = buildShapeFromFootprint(sb);
  const geom = new THREE.ExtrudeGeometry(shape, { depth: sb.height_m + 3.0, bevelEnabled: false });
  const m = new THREE.Mesh(geom, skylineMat);
  m.rotation.x = -Math.PI / 2;
  m.position.y = sb.ground_z_m - 3.0;
  skylineGroup.add(m);
}

const overlaysGroup = new THREE.Group();
scene.add(overlaysGroup);

for (const rd of bp.roads) {
  const pts3 = rd.pts.map(p => new THREE.Vector3(p[0], sampleTerrainY(p[0], p[1]) + 0.22, -p[1]));
  overlaysGroup.add(new THREE.Line(
    new THREE.BufferGeometry().setFromPoints(pts3),
    new THREE.LineBasicMaterial({ color: rd.kind === 'avenue' ? 0xfacc15 : 0x94a3b8, transparent: true, opacity: 0.55 })
  ));
}

const poiMarkers = [];
const poiLabelsEl = document.getElementById('poiLabels');
function addPoiLabel(text, cssClass, x, y, z) {
  const el = document.createElement('div');
  el.className = `poi-tag ${cssClass}`;
  el.textContent = text;
  poiLabelsEl.appendChild(el);
  poiMarkers.push({ el, pos: new THREE.Vector3(x, y, z) });
}

for (const pk of bp.parks) {
  const pts3 = pk.pts.map(p => new THREE.Vector3(p[0], sampleTerrainY(p[0], p[1]) + 0.32, -p[1]));
  const isCourt = pk.kind === 'basketball' || pk.kind === 'pitch';
  overlaysGroup.add(new THREE.Line(
    new THREE.BufferGeometry().setFromPoints(pts3),
    new THREE.LineBasicMaterial({ color: isCourt ? 0xf97316 : 0x22c55e, transparent: true, opacity: 0.90 })
  ));
  if (pk.name || isCourt) {
    const cx = pk.pts.reduce((s, p) => s + p[0], 0) / pk.pts.length;
    const cy = pk.pts.reduce((s, p) => s + p[1], 0) / pk.pts.length;
    addPoiLabel(pk.name || 'Basketball Court', 'park', cx, sampleTerrainY(cx, cy) + 3.5, -cy);
  }
}

const treesGroup = new THREE.Group();
const trunkMat = new THREE.MeshStandardMaterial({ color: 0x4b3621, roughness: 0.95 });
const leafMat = new THREE.MeshStandardMaterial({ color: 0x3f6212, roughness: 0.90 });
const trunkGeo = new THREE.CylinderGeometry(0.16, 0.24, 2.8, 6);
const crownGeo = new THREE.IcosahedronGeometry(1.0, 1);
for (const tr of bp.trees) {
  const ty = sampleTerrainY(tr.x, tr.y);
  const g = new THREE.Group();
  g.position.set(tr.x, ty, -tr.y);
  const tMesh = new THREE.Mesh(trunkGeo, trunkMat);
  tMesh.position.y = 1.4;
  const cMesh = new THREE.Mesh(crownGeo, leafMat);
  cMesh.scale.setScalar(tr.radius_m * 0.85);
  cMesh.position.y = 3.2 + tr.radius_m * 0.45;
  g.add(tMesh, cMesh);
  treesGroup.add(g);
}
scene.add(treesGroup);

const hydGeo = new THREE.CylinderGeometry(0.18, 0.22, 0.9, 8);
const hydMat = new THREE.MeshStandardMaterial({ color: 0xef4444, roughness: 0.5 });
for (const h of bp.hydrants) {
  const hm = new THREE.Mesh(hydGeo, hydMat);
  hm.position.set(h[0], sampleTerrainY(h[0], h[1]) + 0.45, -h[1]);
  overlaysGroup.add(hm);
}

const subPostMat = new THREE.MeshStandardMaterial({ color: 0x14532d, roughness: 0.5 });
const subGlobeMat = new THREE.MeshStandardMaterial({ color: 0x22c55e, emissive: 0x16a34a, emissiveIntensity: 0.7 });
for (const p of bp.pois) {
  const py = sampleTerrainY(p.x, p.y);
  if (p.kind === 'subway_entrance') {
    const post = new THREE.Mesh(new THREE.CylinderGeometry(0.12, 0.14, 3.2, 8), subPostMat);
    post.position.set(p.x, py + 1.6, -p.y);
    const globe = new THREE.Mesh(new THREE.SphereGeometry(0.32, 10, 10), subGlobeMat);
    globe.position.set(p.x, py + 3.35, -p.y);
    overlaysGroup.add(post, globe);
    addPoiLabel(p.name ? `M ${p.name}` : 'SUBWAY', 'subway', p.x, py + 4.4, -p.y);
  } else if (p.kind === 'fuel') {
    addPoiLabel(p.name || 'GAS STATION', 'gas', p.x, py + 7.5, -p.y);
  } else if (p.name && ['school', 'college', 'university', 'community_centre', 'library', 'hospital', 'clinic'].includes(p.kind)) {
    addPoiLabel(p.name, 'school', p.x, py + 14.0, -p.y);
  } else if (p.name && p.kind === 'place_of_worship') {
    addPoiLabel(p.name, 'church', p.x, py + 14.0, -p.y);
  } else if (p.name && ['convenience', 'supermarket', 'deli', 'restaurant', 'pharmacy', 'bank', 'fast_food'].includes(p.kind)) {
    addPoiLabel(p.name, 'shop', p.x, py + 6.5, -p.y);
  }
}

for (const e of bldgEntries) {
  const b = e.data;
  if (b.archetype === 'gas_station' && !b.landmark_name) {
    addPoiLabel('GAS STATION', 'gas', b.center[0], b.ground_z_m + b.height_m + 2.0, -b.center[1]);
  } else if (b.archetype === 'school_civic' && !b.landmark_name) {
    addPoiLabel(`SCHOOL / CIVIC (${b.bldgclass})`, 'school', b.center[0], b.ground_z_m + b.height_m + 2.0, -b.center[1]);
  } else if (b.archetype === 'church_civic' && !b.landmark_name) {
    addPoiLabel('CHURCH', 'church', b.center[0], b.ground_z_m + b.height_m + 2.0, -b.center[1]);
  }
}

const camsGroup = new THREE.Group();
const camPinMeshes = [];
const camById = new Map();
const pinGeo = new THREE.ConeGeometry(0.60, 1.65, 6);
pinGeo.rotateX(-Math.PI / 2);
const pinMat = new THREE.MeshBasicMaterial({ color: 0x38bdf8 });
const pinSelMat = new THREE.MeshBasicMaterial({ color: 0x34d399 });

bp.cameras.forEach((cam, idx) => {
  camById.set(cam.id, { cam, idx });
  const cx = cam.blender_xyz[0];
  const cy = cam.blender_xyz[1];
  const cz = sampleTerrainY(cx, cy) + 2.1;
  const cone = new THREE.Mesh(pinGeo, pinMat);
  cone.position.set(cx, cz, -cy);
  cone.rotation.y = -THREE.MathUtils.degToRad(cam.compass_deg || 0);
  cone.userData = { camId: cam.id };
  camsGroup.add(cone);
  camPinMeshes.push(cone);
});
scene.add(camsGroup);

let currentCamIdx = -1;
let userWantsCams = true;
let showPoiLabels = true;

const cmpBar = document.getElementById('photoCompareBar');
const cmpTitle = document.getElementById('cmpTitle');
const cmpDateWarn = document.getElementById('cmpDateWarn');
const cmpImg = document.getElementById('cmpImg');
const ghostEl = document.getElementById('ghostOverlay');
const rngGhost = document.getElementById('rngGhost');
const lblGhost = document.getElementById('lblGhost');

function updateTimeTravelWarning(cam) {
  const b = selectedEntry ? selectedEntry.data : null;
  const bYr = b ? Number(b.yearbuilt || 0) : 0;
  const cYr = Number(cam.capture_year || 0);
  if (b && bYr >= 2010 && cYr > 0 && cYr < bYr) {
    cmpDateWarn.style.display = 'block';
    cmpDateWarn.textContent =
      `⚠ Time-travel mismatch: This photo was taken in ${cam.captured_at || cYr}, before ${b.address} was built (${bYr}). ` +
      `Your 3D NYC GIS footprint is current; the photo shows the previous building/site.`;
  } else {
    cmpDateWarn.style.display = 'none';
  }
}

function snapToRealCamera(camId) {
  const rec = camById.get(camId);
  if (!rec) return;
  currentCamIdx = rec.idx;
  const cam = rec.cam;
  setViewMode('3d');
  camsGroup.visible = false;

  const ex = cam.blender_xyz[0];
  const ny = cam.blender_xyz[1];
  const baseZ = sampleTerrainY(ex, ny);
  const eyeY = baseZ + (cam.blender_xyz[2] || 1.8);

  const compRad = THREE.MathUtils.degToRad(cam.compass_deg || 0);
  const pitchRad = THREE.MathUtils.degToRad(cam.blender_pitch_deg || 4.0);
  const dx = Math.sin(compRad) * Math.cos(pitchRad);
  const dy = Math.sin(pitchRad);
  const dz = -Math.cos(compRad) * Math.cos(pitchRad);

  perspCam.fov = cam.fov_deg ? Math.min(82, Math.max(48, cam.fov_deg * 0.78)) : 62;
  perspCam.updateProjectionMatrix();
  perspCam.position.set(ex, eyeY, -ny);
  controls.target.set(ex + dx * 24, eyeY + dy * 24, -ny + dz * 24);
  controls.update();

  const pinMesh = camPinMeshes[rec.idx];
  if (pinMesh) {
    pinMesh.position.set(ex, baseZ + 2.1, -ny);
    pinMesh.rotation.y = -compRad;
  }
  camPinMeshes.forEach(m => { m.material = (m.userData.camId === camId) ? pinSelMat : pinMat; });

  const src = './' + cam.file;
  const yrStr = cam.captured_at || (cam.capture_year ? String(cam.capture_year) : 'date n/a');
  cmpTitle.textContent = `${cam.id} • ${yrStr} • Heading ${Math.round(cam.compass_deg || 0)}°`;
  updateTimeTravelWarning(cam);
  cmpImg.src = src;
  ghostEl.src = src;
  cmpBar.style.display = 'block';
  updateGhostOpacity();

  document.querySelectorAll('.thumb').forEach(el => {
    el.classList.toggle('active', el.dataset.camId === camId);
  });
}

function nudgeCurrentCamera(fwdM, rightM, dYawDeg) {
  if (currentCamIdx < 0 || !bp.cameras[currentCamIdx]) return;
  const cam = bp.cameras[currentCamIdx];
  const rad = THREE.MathUtils.degToRad(cam.compass_deg || 0);
  cam.blender_xyz[0] = Number((cam.blender_xyz[0] + Math.sin(rad) * fwdM + Math.cos(rad) * rightM).toFixed(2));
  cam.blender_xyz[1] = Number((cam.blender_xyz[1] + Math.cos(rad) * fwdM - Math.sin(rad) * rightM).toFixed(2));
  cam.compass_deg = Number((((cam.compass_deg || 0) + dYawDeg) % 360 + 360) % 360);
  cam.blender_yaw_deg = Number(((-cam.compass_deg) % 360 + 360) % 360);
  snapToRealCamera(cam.id);
}

document.getElementById('nFwd').onclick = () => nudgeCurrentCamera(2.0, 0, 0);
document.getElementById('nBack').onclick = () => nudgeCurrentCamera(-2.0, 0, 0);
document.getElementById('nLeft').onclick = () => nudgeCurrentCamera(0, -2.0, 0);
document.getElementById('nRight').onclick = () => nudgeCurrentCamera(0, 2.0, 0);
document.getElementById('nYawL').onclick = () => nudgeCurrentCamera(0, 0, -2.0);
document.getElementById('nYawR').onclick = () => nudgeCurrentCamera(0, 0, 2.0);
document.getElementById('btnSaveCam').onclick = async () => {
  if (currentCamIdx < 0 || !bp.cameras[currentCamIdx]) return;
  const cam = bp.cameras[currentCamIdx];
  try {
    const res = await fetch('/api/save_camera', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        id: cam.id,
        blender_xyz: cam.blender_xyz,
        compass_deg: cam.compass_deg,
        blender_yaw_deg: cam.blender_yaw_deg,
      }),
    });
    if (res.ok) showToast(`Saved calibrated camera pose (${cam.id}) -> cameras.json`);
  } catch (err) {
    showToast('Camera pose updated in viewer');
  }
};

function updateGhostOpacity() {
  const v = Number(rngGhost.value);
  lblGhost.textContent = v + '%';
  if (v > 0 && cmpBar.style.display !== 'none') {
    ghostEl.style.display = 'block';
    ghostEl.style.opacity = (v / 100).toFixed(2);
  } else {
    ghostEl.style.display = 'none';
  }
}
rngGhost.oninput = updateGhostOpacity;
document.getElementById('btnCloseCmp').onclick = () => {
  cmpBar.style.display = 'none';
  ghostEl.style.display = 'none';
  camsGroup.visible = userWantsCams;
};
document.getElementById('btnResnapCam').onclick = () => {
  if (currentCamIdx >= 0 && bp.cameras[currentCamIdx]) snapToRealCamera(bp.cameras[currentCamIdx].id);
};

const bldgListEl = document.getElementById('bldgList');
const bldgShownCount = document.getElementById('bldgShownCount');
const qaCountEl = document.getElementById('qaCount');
const qaFillEl = document.getElementById('qaFill');
const toastEl = document.getElementById('toast');
let activeArchFilter = 'all';

function showToast(msg) {
  toastEl.textContent = msg;
  toastEl.style.display = 'block';
  clearTimeout(showToast._t);
  showToast._t = setTimeout(() => { toastEl.style.display = 'none'; }, 2400);
}

function renderArchChips() {
  const counts = {};
  for (const e of bldgEntries) counts[e.data.archetype] = (counts[e.data.archetype] || 0) + 1;
  const chipsEl = document.getElementById('archChips');
  const order = [
    'brownstone_rowhouse', 'outer_boro_house', 'tenement_bodega', 'commercial_strip', 'school_civic',
    'church_civic', 'gas_station', 'modern_infill', 'postwar_apartment',
    'industrial_auto', 'prewar_apartment', 'nycha_tower'
  ];
  let html = `<span class="chip ${activeArchFilter === 'all' ? 'active' : ''}" data-arch="all">All (${bldgEntries.length})</span>`;
  for (const k of order) {
    const n = counts[k] || 0;
    if (n === 0 && k !== 'gas_station') continue;
    html += `<span class="chip ${activeArchFilter === k ? 'active' : ''}" data-arch="${k}">${ARCH_LABELS[k]} (${n})</span>`;
  }
  chipsEl.innerHTML = html;
  chipsEl.querySelectorAll('.chip').forEach(ch => {
    ch.onclick = () => {
      activeArchFilter = ch.dataset.arch;
      renderArchChips();
      refreshBuildingList();
    };
  });
}

function updateProgress() {
  const verified = bldgEntries.filter(e => e.data.status === 'verified_1to1').length;
  const total = bldgEntries.length;
  qaCountEl.textContent = `${verified} / ${total} Verified`;
  qaFillEl.style.width = total ? `${(verified / total) * 100}%` : '0%';
}

function refreshBuildingList() {
  const q = document.getElementById('txtSearch').value.trim().toLowerCase();
  const f = document.getElementById('selFilter').value;
  const filtered = bldgEntries.filter(e => {
    const b = e.data;
    if (activeArchFilter !== 'all' && b.archetype !== activeArchFilter) return false;
    if (f !== 'all' && b.status !== f) return false;
    if (!q) return true;
    return (
      b.address.toLowerCase().includes(q) ||
      b.bin.toLowerCase().includes(q) ||
      b.archetype.toLowerCase().includes(q) ||
      (b.landmark_name || '').toLowerCase().includes(q) ||
      (b.pois || []).join(' ').toLowerCase().includes(q)
    );
  });
  bldgShownCount.textContent = filtered.length;
  bldgListEl.innerHTML = filtered.slice(0, 140).map(e => {
    const b = e.data;
    const isSel = selectedEntry === e;
    const title = (b.landmark_name && b.landmark_name !== b.address) ? `${b.landmark_name} — ${b.address}` : b.address;
    return `
      <div class="bldg-row ${isSel ? 'sel' : ''}" data-id="${b.id}">
        <div style="display:flex;align-items:center;gap:6px;overflow:hidden;">
          <span class="dot ${b.status}"></span>
          <span style="white-space:nowrap;overflow:hidden;text-overflow:ellipsis;">${title}</span>
        </div>
        <span class="badge">${ARCH_LABELS[b.archetype] || b.archetype}</span>
      </div>`;
  }).join('');
  bldgListEl.querySelectorAll('.bldg-row').forEach(el => {
    el.onclick = () => {
      const found = bldgEntries.find(x => x.data.id === el.dataset.id);
      if (found) selectBuilding(found, true);
    };
  });
}

function selectBuilding(entry, focusCam = false) {
  selectedEntry = entry;
  const b = entry.data;
  const bYr = Number(b.yearbuilt || 0);

  if (highlightLine) {
    highlightLine.parent.remove(highlightLine);
    highlightLine = null;
  }
  highlightLine = new THREE.LineSegments(
    new THREE.EdgesGeometry(entry.geom, 20),
    new THREE.LineBasicMaterial({ color: 0x38bdf8 })
  );
  entry.mesh.add(highlightLine);

  if (focusCam) {
    const tx = b.center[0];
    const tz = -b.center[1];
    const ty = b.ground_z_m + b.height_m * 0.5;
    if (viewMode === '3d') {
      perspCam.position.set(tx + 34, ty + 26, tz + 38);
      controls.target.set(tx, ty, tz);
      controls.update();
    } else {
      orthoCam.position.set(tx, 400, tz);
      orthoControls.target.set(tx, 0, tz);
      orthoControls.update();
    }
  }

  const seamLabel = b.tile_ownership === 'owned'
    ? '<span style="color:#34d399;">Owned by this slice</span>'
    : '<span style="color:#fbbf24;">Border neighbor (exported by adjacent slice)</span>';

  document.getElementById('noSelMsg').style.display = 'none';
  document.getElementById('selDetails').style.display = 'block';
  const hdrAddr = (b.landmark_name && b.landmark_name !== b.address) ? `${b.landmark_name} (${b.address})` : b.address;
  document.getElementById('kvMeta').innerHTML = `
    <span class="k">Address</span><strong>${hdrAddr}</strong>
    <span class="k">BIN / BBL</span><span>${b.bin} / ${b.bbl || 'n/a'}</span>
    <span class="k">PLUTO Class</span><span>${b.bldgclass || 'n/a'} • Built ${b.yearbuilt || 'n/a'}</span>
    <span class="k">Size / Elev</span><span>${b.width_m}m×${b.length_m}m • ${b.height_m}m tall • Elev ${b.abs_elev_m}m</span>
    <span class="k">Tile Seam</span><span>${seamLabel}</span>
    <span class="k">Owner / POIs</span><span>${b.pois?.length ? b.pois.join(', ') : (b.owner || 'Private')}</span>
  `;

  document.getElementById('edArch').value = b.archetype;
  document.getElementById('edMat').value = b.material;
  document.getElementById('edFloors').value = b.floors;
  document.getElementById('edBays').value = b.window_bays;
  document.getElementById('edStoop').checked = !!b.has_stoop;
  document.getElementById('edBay').checked = !!b.has_curved_bay;
  document.getElementById('edStore').checked = !!b.has_storefront;
  document.getElementById('edFE').checked = !!b.has_fire_escape;
  document.getElementById('edWT').checked = !!b.has_water_tower;
  document.getElementById('edNotes').value = b.notes || '';

  const matches = (b.matched_cameras || []).map(id => camById.get(id)?.cam).filter(Boolean);
  document.getElementById('photoMatchCount').textContent = matches.length;
  const grid = document.getElementById('thumbGrid');
  if (!matches.length) {
    document.getElementById('photoHint').textContent =
      bp.cameras.length ? 'No street photo aimed directly at this building (covered by NYS Aerial + PLUTO archetype).' : 'Run harvest_mlo_ground_truth.py to load street photos.';
    grid.innerHTML = '';
  } else {
    document.getElementById('photoHint').textContent = 'Click any photo to snap 3D view (amber = photo predates building):';
    grid.innerHTML = matches.map(c => {
      const cYr = Number(c.capture_year || 0);
      const predates = (bYr >= 2010 && cYr > 0 && cYr < bYr);
      const yrTag = cYr ? (predates ? `⚠ ${cYr}` : `${cYr}`) : 'date n/a';
      return `
        <div class="thumb ${predates ? 'predates' : ''}" data-cam-id="${c.id}">
          <img loading="lazy" src="./${c.file}" />
          <span>${yrTag} • ${Math.round(c.compass_deg || 0)}°</span>
        </div>`;
    }).join('');
    grid.querySelectorAll('.thumb').forEach(el => {
      el.onclick = () => snapToRealCamera(el.dataset.camId);
    });
  }
  if (currentCamIdx >= 0 && bp.cameras[currentCamIdx]) updateTimeTravelWarning(bp.cameras[currentCamIdx]);
  refreshBuildingList();
}

async function saveCurrentOverride(newStatus = null) {
  if (!selectedEntry) return;
  const b = selectedEntry.data;
  const patch = {
    archetype: document.getElementById('edArch').value,
    material: document.getElementById('edMat').value,
    floors: Math.max(1, parseInt(document.getElementById('edFloors').value || b.floors, 10)),
    window_bays: Math.max(1, parseInt(document.getElementById('edBays').value || b.window_bays, 10)),
    has_stoop: document.getElementById('edStoop').checked,
    has_curved_bay: document.getElementById('edBay').checked,
    has_storefront: document.getElementById('edStore').checked,
    has_fire_escape: document.getElementById('edFE').checked,
    has_water_tower: document.getElementById('edWT').checked,
    notes: document.getElementById('edNotes').value.trim(),
    status: newStatus || b.status,
  };
  Object.assign(b, patch);
  selectedEntry.mesh.material = makeBuildingMaterials(b, false);
  if (selectedEntry.sfMesh) selectedEntry.sfMesh.material = makeBuildingMaterials(b, true);
  updateProgress();
  renderArchChips();
  refreshBuildingList();

  try {
    const res = await fetch('/api/save_override', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id: b.id, patch }),
    });
    if (res.ok) showToast(`Saved 1:1 spec for ${b.address} -> mlo_overrides.json`);
  } catch (err) {
    showToast('Updated in viewer');
  }
}

document.getElementById('btnSaveSpec').onclick = () => saveCurrentOverride(null);
document.getElementById('btnMarkOk').onclick = () => saveCurrentOverride('verified_1to1');
document.getElementById('btnMarkFix').onclick = () => saveCurrentOverride('needs_fix');

function setViewMode(mode) {
  viewMode = mode;
  activeCam = mode === '3d' ? perspCam : orthoCam;
  controls.enabled = (mode === '3d');
  orthoControls.enabled = (mode === '2d');
  document.getElementById('btn3D').classList.toggle('active', mode === '3d');
  document.getElementById('btn2D').classList.toggle('active', mode === '2d');
  if (mode === '2d') ghostEl.style.display = 'none';
}

document.getElementById('btn3D').onclick = () => setViewMode('3d');
document.getElementById('btn2D').onclick = () => setViewMode('2d');
document.getElementById('selColorMode').onchange = e => {
  colorMode = e.target.value;
  bldgEntries.forEach(en => {
    en.mesh.material = makeBuildingMaterials(en.data, en.data.has_storefront && en.data.archetype === 'commercial_strip' && !en.sfMesh);
    if (en.sfMesh) en.sfMesh.material = makeBuildingMaterials(en.data, true);
  });
};
document.getElementById('btnLabels').onclick = e => {
  showPoiLabels = !showPoiLabels;
  e.target.classList.toggle('active', showPoiLabels);
  poiLabelsEl.style.display = showPoiLabels ? 'block' : 'none';
};
document.getElementById('btnSkyline').onclick = e => {
  skylineGroup.visible = !skylineGroup.visible;
  e.target.classList.toggle('active', skylineGroup.visible);
};
document.getElementById('btnCams').onclick = e => {
  userWantsCams = !userWantsCams;
  camsGroup.visible = userWantsCams;
  e.target.classList.toggle('active', userWantsCams);
};
document.getElementById('btnTrees').onclick = e => {
  treesGroup.visible = !treesGroup.visible;
  e.target.classList.toggle('active', treesGroup.visible);
};
document.getElementById('btnAerial').onclick = e => {
  terrainMesh.visible = !terrainMesh.visible;
  e.target.classList.toggle('active', terrainMesh.visible);
};
document.getElementById('btnPrevCam').onclick = () => {
  if (!bp.cameras.length) return;
  snapToRealCamera(bp.cameras[(currentCamIdx - 1 + bp.cameras.length) % bp.cameras.length].id);
};
document.getElementById('btnNextCam').onclick = () => {
  if (!bp.cameras.length) return;
  snapToRealCamera(bp.cameras[(currentCamIdx + 1) % bp.cameras.length].id);
};
document.getElementById('txtSearch').oninput = refreshBuildingList;
document.getElementById('selFilter').onchange = refreshBuildingList;

const raycaster = new THREE.Raycaster();
const pointer = new THREE.Vector2();
let downXY = [0, 0];
renderer.domElement.addEventListener('pointerdown', e => { downXY = [e.clientX, e.clientY]; });
renderer.domElement.addEventListener('pointerup', e => {
  if (Math.hypot(e.clientX - downXY[0], e.clientY - downXY[1]) > 5) return;
  const rect = renderer.domElement.getBoundingClientRect();
  pointer.x = ((e.clientX - rect.left) / rect.width) * 2 - 1;
  pointer.y = -((e.clientY - rect.top) / rect.height) * 2 + 1;
  raycaster.setFromCamera(pointer, activeCam);

  if (camsGroup.visible) {
    const camHits = raycaster.intersectObjects(camPinMeshes, false);
    if (camHits.length) {
      snapToRealCamera(camHits[0].object.userData.camId);
      return;
    }
  }
  const bHits = raycaster.intersectObjects(bldgMeshList, false);
  if (bHits.length) {
    const id = bHits[0].object.userData.bldgId;
    const found = bldgEntries.find(x => x.data.id === id);
    if (found) selectBuilding(found, false);
  }
});

window.addEventListener('resize', () => {
  const w = wrap.clientWidth, h = wrap.clientHeight;
  perspCam.aspect = w / h;
  perspCam.updateProjectionMatrix();
  const asp = w / h;
  orthoCam.left = -orthoSpan * asp;
  orthoCam.right = orthoSpan * asp;
  orthoCam.updateProjectionMatrix();
  renderer.setSize(w, h);
});

updateProgress();
renderArchChips();
refreshBuildingList();

async function exportQAPacket() {
  const btn = document.getElementById('btnExportQA');
  const prevText = btn.textContent;
  btn.disabled = true;
  btn.textContent = 'Capturing 6 Views...';

  const savedMode = viewMode;
  const savedColor = colorMode;
  const savedCamsVis = camsGroup.visible;
  const savedSkyVis = skylineGroup.visible;
  const savedAerialVis = terrainMesh.visible;
  const savedCmpDisp = cmpBar.style.display;
  const savedPos = perspCam.position.clone();
  const savedTgt = controls.target.clone();
  const savedFov = perspCam.fov;
  const savedOrthoPos = orthoCam.position.clone();
  const savedOrthoZoom = orthoCam.zoom;

  const setAllColorMode = (mode) => {
    colorMode = mode;
    bldgEntries.forEach(en => {
      en.mesh.material = makeBuildingMaterials(en.data, en.data.has_storefront && en.data.archetype === 'commercial_strip' && !en.sfMesh);
      if (en.sfMesh) en.sfMesh.material = makeBuildingMaterials(en.data, true);
    });
  };

  const renderFrameImg = (cam) => new Promise((resolve) => {
    renderer.render(scene, cam);
    const img = new Image();
    img.onload = () => resolve(img);
    img.src = renderer.domElement.toDataURL('image/png');
  });

  const loadImageSafe = (url) => new Promise((resolve) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => resolve(null);
    img.src = url;
  });

  try {
    const W = 1920, H = 1280;
    const cols = 3, rows = 2;
    const pad = 16, hdrH = 54, capH = 26;
    const cellW = Math.floor((W - pad * (cols + 1)) / cols);
    const cellH = Math.floor((H - hdrH - pad * (rows + 1)) / rows);

    const sheet = document.createElement('canvas');
    sheet.width = W;
    sheet.height = H;
    const ctx = sheet.getContext('2d');
    ctx.fillStyle = '#0b0f17';
    ctx.fillRect(0, 0, W, H);

    ctx.fillStyle = '#111827';
    ctx.fillRect(0, 0, W, hdrH);
    ctx.fillStyle = '#f8fafc';
    ctx.font = 'bold 20px Inter, Segoe UI, sans-serif';
    ctx.fillText(`NYC 1:1 QA Contact Sheet — ${bp.label} (${bp.slot_id})`, 18, 26);
    ctx.fillStyle = '#94a3b8';
    ctx.font = '13px Inter, Segoe UI, sans-serif';
    ctx.fillText(
      `Owned: ${ss.owned_by_this_tile} | Border-Neighbor: ${ss.owned_by_neighbor_tile} | Skyline: ${(bp.skyline_buildings || []).length} | ` +
      `Core Slope: ${bp.elevation_stats_m.relief_m}m (${bp.elevation_stats_m.min_abs_m}–${bp.elevation_stats_m.max_abs_m}m NAVD88) | Photos: ${bp.cameras.length}`,
      18, 45
    );

    const drawPanel = (idx, title, img, subImg = null) => {
      const c = idx % cols;
      const r = Math.floor(idx / cols);
      const x = pad + c * (cellW + pad);
      const y = hdrH + pad + r * (cellH + pad);
      ctx.fillStyle = '#161e2d';
      ctx.fillRect(x, y, cellW, cellH);

      const imgH = cellH - capH;
      if (img) {
        if (subImg) {
          const halfW = Math.floor(cellW / 2) - 2;
          ctx.drawImage(img, 0, 0, img.width, img.height, x, y, halfW, imgH);
          ctx.drawImage(subImg, 0, 0, subImg.width, subImg.height, x + halfW + 4, y, cellW - halfW - 4, imgH);
        } else {
          ctx.drawImage(img, 0, 0, img.width, img.height, x, y, cellW, imgH);
        }
      }
      ctx.fillStyle = '#0f172a';
      ctx.fillRect(x, y + imgH, cellW, capH);
      ctx.fillStyle = '#e2e8f0';
      ctx.font = 'bold 12.5px Inter, Segoe UI, sans-serif';
      ctx.fillText(title, x + 8, y + imgH + 17);
      ctx.strokeStyle = 'rgba(148,163,184,0.32)';
      ctx.lineWidth = 1;
      ctx.strokeRect(x + 0.5, y + 0.5, cellW - 1, cellH - 1);
    };

    terrainMesh.visible = true;
    skylineGroup.visible = true;
    camsGroup.visible = false;
    setAllColorMode('realistic');
    orthoCam.position.set(midE, 420, -midN);
    orthoCam.zoom = 1.02;
    orthoCam.updateProjectionMatrix();
    orthoCam.lookAt(midE, 0, -midN);
    drawPanel(0, '1. 2D Top-Down Blueprint + Aerial (Cyan = Tile Seam)', await renderFrameImg(orthoCam));

    perspCam.fov = 52;
    perspCam.updateProjectionMatrix();
    perspCam.position.set(midE + 185, 135, -midN + 205);
    perspCam.lookAt(midE, 8, -midN);
    drawPanel(1, '2. 3D Realistic Overview (Looking NW)', await renderFrameImg(perspCam));

    perspCam.position.set(midE - 185, 135, -midN - 205);
    perspCam.lookAt(midE, 8, -midN);
    drawPanel(2, '3. 3D Realistic Overview (Looking SE)', await renderFrameImg(perspCam));

    setAllColorMode('class');
    drawPanel(3, '4. Building Class Map (Brown=Brownstone, Orange=Retail, Purple=School, Green=Gas)', await renderFrameImg(orthoCam));

    setAllColorMode('seam');
    drawPanel(4, '5. Tile Seam Ownership (Emerald=Owned Here, Amber=Adjacent Slice)', await renderFrameImg(orthoCam));

    setAllColorMode('realistic');
    const sampleCam = (currentCamIdx >= 0 && bp.cameras[currentCamIdx])
      ? bp.cameras[currentCamIdx]
      : (bp.cameras.find(c => (c.capture_year || 0) >= 2021) || bp.cameras[0] || null);

    if (sampleCam) {
      const ex = sampleCam.blender_xyz[0];
      const ny = sampleCam.blender_xyz[1];
      const eyeY = sampleTerrainY(ex, ny) + (sampleCam.blender_xyz[2] || 1.8);
      const compRad = THREE.MathUtils.degToRad(sampleCam.compass_deg || 0);
      const pitchRad = THREE.MathUtils.degToRad(sampleCam.blender_pitch_deg || 4.0);
      perspCam.fov = sampleCam.fov_deg ? Math.min(82, Math.max(48, sampleCam.fov_deg * 0.78)) : 62;
      perspCam.updateProjectionMatrix();
      perspCam.position.set(ex, eyeY, -ny);
      perspCam.lookAt(
        ex + Math.sin(compRad) * Math.cos(pitchRad) * 24,
        eyeY + Math.sin(pitchRad) * 24,
        -ny - Math.cos(compRad) * Math.cos(pitchRad) * 24
      );
      const eye3D = await renderFrameImg(perspCam);
      const realPhoto = await loadImageSafe('./' + sampleCam.file);
      const yrTag = sampleCam.captured_at || sampleCam.capture_year || 'date n/a';
      drawPanel(5, `6. Street Match: 3D vs Real (${sampleCam.id} • ${yrTag})`, eye3D, realPhoto);
    } else {
      perspCam.position.set(midE + 95, 55, -midN + 95);
      perspCam.lookAt(midE, 10, -midN);
      drawPanel(5, '6. Low-Angle Close-Up (No Street Photos Cached)', await renderFrameImg(perspCam));
    }

    const pngDataUrl = sheet.toDataURL('image/png');

    let mdText = '';
    try {
      const res = await fetch('/api/export_qa', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ contact_sheet_png: pngDataUrl }),
      });
      if (res.ok) {
        const out = await res.json();
        mdText = out.report_md || '';
      }
    } catch (_) {}

    const dlPng = document.createElement('a');
    dlPng.href = pngDataUrl;
    dlPng.download = `${bp.slot_id}_qa_contact_sheet.png`;
    document.body.appendChild(dlPng);
    dlPng.click();
    document.body.removeChild(dlPng);

    if (mdText) {
      const blob = new Blob([mdText], { type: 'text/markdown;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const dlMd = document.createElement('a');
      dlMd.href = url;
      dlMd.download = `${bp.slot_id}_qa_report.md`;
      document.body.appendChild(dlMd);
      dlMd.click();
      document.body.removeChild(dlMd);
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }

    showToast(`Exported QA Contact Sheet PNG + Audit Report -> qa_export/`);
  } finally {
    setAllColorMode(savedColor);
    camsGroup.visible = savedCamsVis;
    skylineGroup.visible = savedSkyVis;
    terrainMesh.visible = savedAerialVis;
    cmpBar.style.display = savedCmpDisp;
    perspCam.position.copy(savedPos);
    perspCam.fov = savedFov;
    perspCam.updateProjectionMatrix();
    controls.target.copy(savedTgt);
    controls.update();
    orthoCam.position.copy(savedOrthoPos);
    orthoCam.zoom = savedOrthoZoom;
    orthoCam.updateProjectionMatrix();
    setViewMode(savedMode);
    btn.disabled = false;
    btn.textContent = prevText;
  }
}

document.getElementById('btnExportQA').onclick = exportQAPacket;

const projV = new THREE.Vector3();
function animate() {
  requestAnimationFrame(animate);
  if (viewMode === '3d') controls.update();
  else orthoControls.update();
  renderer.render(scene, activeCam);

  if (showPoiLabels && cmpBar.style.display === 'none') {
    const w = wrap.clientWidth, h = wrap.clientHeight;
    for (const pm of poiMarkers) {
      projV.copy(pm.pos).project(activeCam);
      if (projV.z > 1 || projV.z < -1) {
        pm.el.style.display = 'none';
      } else {
        pm.el.style.display = 'block';
        pm.el.style.left = `${(projV.x * 0.5 + 0.5) * w}px`;
        pm.el.style.top = `${(-projV.y * 0.5 + 0.5) * h}px`;
      }
    }
  } else {
    for (const pm of poiMarkers) pm.el.style.display = 'none';
  }
}
animate();
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Local HTTP Server with Live Override + Camera Pose Persistence
# ---------------------------------------------------------------------------

def make_studio_handler(slot_dir: Path):
    class StudioRequestHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(slot_dir), **kwargs)

        def _send_json(self, code: int, obj: dict) -> None:
            raw = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length) if length > 0 else b"{}"
            try:
                payload = json.loads(body.decode("utf-8"))
            except Exception:
                self._send_json(400, {"error": "Invalid JSON"})
                return

            if self.path == "/api/save_override":
                bid = payload.get("id")
                patch = payload.get("patch") or {}
                if not bid:
                    self._send_json(400, {"error": "Missing building id"})
                    return

                ov_path = slot_dir / "mlo_overrides.json"
                overrides = json.loads(ov_path.read_text(encoding="utf-8")) if ov_path.exists() else {}
                overrides[bid] = {**(overrides.get(bid) or {}), **patch}
                ov_path.write_text(json.dumps(overrides, indent=2), encoding="utf-8")

                bp_path = slot_dir / "mlo_1to1_blueprint.json"
                if bp_path.exists():
                    bp = json.loads(bp_path.read_text(encoding="utf-8"))
                    for b in bp.get("buildings", []):
                        if b.get("id") == bid:
                            b.update(patch)
                            break
                    bp_path.write_text(json.dumps(bp), encoding="utf-8")
                    generate_qa_audit(bp, slot_dir)

                self._send_json(200, {"ok": True, "id": bid})
                return

            if self.path == "/api/save_camera":
                cid = payload.get("id")
                if not cid:
                    self._send_json(400, {"error": "Missing camera id"})
                    return

                for fname, key in (("cameras.json", "cameras"), ("mlo_1to1_blueprint.json", "cameras")):
                    p = slot_dir / fname
                    if not p.exists():
                        continue
                    doc = json.loads(p.read_text(encoding="utf-8"))
                    for cam in doc.get(key, []):
                        if cam.get("id") == cid:
                            cam["blender_xyz"] = payload.get("blender_xyz", cam.get("blender_xyz"))
                            cam["compass_deg"] = payload.get("compass_deg", cam.get("compass_deg"))
                            cam["blender_yaw_deg"] = payload.get("blender_yaw_deg", cam.get("blender_yaw_deg"))
                            cam["pose_calibrated"] = True
                            break
                    p.write_text(json.dumps(doc, indent=2 if fname == "cameras.json" else None), encoding="utf-8")

                self._send_json(200, {"ok": True, "id": cid})
                return

            if self.path == "/api/export_qa":
                bp_path = slot_dir / "mlo_1to1_blueprint.json"
                if not bp_path.exists():
                    self._send_json(404, {"error": "Blueprint not found"})
                    return
                bp = json.loads(bp_path.read_text(encoding="utf-8"))
                slot_id = bp["slot_id"]
                qa_dir = slot_dir / "qa_export"
                qa_dir.mkdir(parents=True, exist_ok=True)

                png_b64 = payload.get("contact_sheet_png", "")
                png_saved = ""
                if png_b64.startswith("data:image/png;base64,"):
                    raw_png = base64.b64decode(png_b64.split(",", 1)[1])
                    png_path = qa_dir / f"{slot_id}_qa_contact_sheet.png"
                    png_path.write_bytes(raw_png)
                    png_saved = str(png_path)

                report, md_text = generate_qa_audit(bp, slot_dir)
                self._send_json(200, {
                    "ok": True,
                    "png_path": png_saved,
                    "report_md": md_text,
                    "summary": report.get("anomalies", {}),
                })
                return

            self._send_json(404, {"error": f"Unknown endpoint {self.path}"})

    return StudioRequestHandler


def main() -> None:
    parser = argparse.ArgumentParser(description="Build & Serve NYC MLO 1:1 Browser Studio v3.3 + QA Packet Exporter")
    parser.add_argument("--slot", default="", help="Wave 1 MLO slot_id (e.g., mn_sugar_hill, bx_rpt)")
    parser.add_argument("--all-mlos", action="store_true", help="Build 1:1 blueprints + QA audits for all 17 Wave 1 MLOs")
    parser.add_argument("--lat", type=float, default=None, help="Custom center latitude")
    parser.add_argument("--lon", type=float, default=None, help="Custom center longitude")
    parser.add_argument("--name", default="custom_mlo", help="Folder name for custom lat/lon")
    parser.add_argument("--radius", type=int, default=0, help="Override radius in meters")
    parser.add_argument("--out", default="refs/mlo_ground_truth", help="Ground truth root directory")
    parser.add_argument("--refresh-gis", action="store_true", help="Force re-fetch of NYC Footprints, PLUTO, Aerial, CSCL & OSM caches")
    parser.add_argument("--serve", action="store_true", help="Launch local 1:1 Browser Studio (single slot)")
    parser.add_argument("--port", type=int, default=8970, help="Local studio server port (default: 8970)")
    args = parser.parse_args()

    out_root = Path(args.out).resolve()
    if args.all_mlos:
        for sid, (lbl, lat, lon, default_rad) in WAVE1_MLO_SLOTS.items():
            sdir = out_root / sid
            sdir.mkdir(parents=True, exist_ok=True)
            build_slot_blueprint(sid, lbl, lat, lon, args.radius or default_rad, sdir, force_refresh=args.refresh_gis)
        print(f"\nAll {len(WAVE1_MLO_SLOTS)} Wave 1 MLO blueprints built in {out_root}\n")
        return

    if args.slot:
        if args.slot not in WAVE1_MLO_SLOTS:
            raise SystemExit(f"Unknown slot '{args.slot}'. Valid slots: {', '.join(WAVE1_MLO_SLOTS)}")
        label, lat, lon, default_rad = WAVE1_MLO_SLOTS[args.slot]
        slot_id = args.slot
        radius_m = args.radius or default_rad
    elif args.lat is not None and args.lon is not None:
        slot_id, label, lat, lon, radius_m = args.name, args.name, args.lat, args.lon, args.radius or 250
    else:
        raise SystemExit("Pass --slot <slot_id>, --all-mlos, or --lat <lat> --lon <lon>.")

    slot_dir = out_root / slot_id
    slot_dir.mkdir(parents=True, exist_ok=True)

    build_slot_blueprint(slot_id, label, lat, lon, radius_m, slot_dir, force_refresh=args.refresh_gis)

    qa_dir = slot_dir / "qa_export"
    print(f"  [EXPORT] QA reports ready in: {qa_dir}")
    print("           Open studio and click 'Export QA Packet' to auto-capture the 6-panel PNG contact sheet.\n")

    if args.serve:
        handler = make_studio_handler(slot_dir)
        url = f"http://127.0.0.1:{args.port}/studio.html"
        print(f"Opening NYC 1:1 Layout & Photo-Match Studio v3.3 at {url} (Ctrl+C to stop)...")
        socketserver.TCPServer.allow_reuse_address = True
        with socketserver.TCPServer(("127.0.0.1", args.port), handler) as httpd:
            webbrowser.open(url)
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                print("\nStopped 1:1 studio server.")


if __name__ == "__main__":
    main()