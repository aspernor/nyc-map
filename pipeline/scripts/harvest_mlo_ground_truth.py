#!/usr/bin/env python3
"""
Automated Multi-Source NYC MLO Ground-Truth Harvester v3.1 (100% Open-Licensed & Zero Manual Photos)
----------------------------------------------------------------------------------------------------
Pulls exhaustive, camera-posed visual & GIS ground truth for any NYC MLO slot
(or all 17 Wave 1 MLOs) so a Headless Blender + VLM QA loop can reconstruct
every building, courtyard, park, school, and gas station 1:1 to real life.

v3.1 Fixes:
  - Re-centered `bx_rpt` directly on River Park Towers (10-40 Richman Plaza:
    40.8515, -73.9225) instead of 500m north in the Harlem River / Clemente Park.
  - 100% ToS-safe open stack: NYC Building Footprints + NYS ITS Leaf-Off Aerials
    + Mapillary Micro-Grid + KartaView 2.0 + Panoramax STAC.
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from PIL import Image
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

USER_AGENT = "NYCMLOGroundTruthHarvester/3.1"
GLOBAL_NYC_ORIGIN_LAT = 40.7580
GLOBAL_NYC_ORIGIN_LON = -73.9855
GLOBAL_METERS_PER_DEG_LON = 111320.0 * math.cos(math.radians(GLOBAL_NYC_ORIGIN_LAT))
GLOBAL_METERS_PER_DEG_LAT = 110540.0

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
# Geospatial, Date & Coordinate Helpers
# ---------------------------------------------------------------------------

def meters_to_deg(lat: float, dx_m: float, dy_m: float) -> Tuple[float, float]:
    dlat = dy_m / GLOBAL_METERS_PER_DEG_LAT
    dlon = dx_m / (111320.0 * math.cos(math.radians(lat)))
    return dlat, dlon


def wgs84_to_global_xy(lat: float, lon: float) -> Tuple[float, float]:
    """Master NYC world-space meters (shared across all 5 boroughs for seamless tiling)."""
    gx = (lon - GLOBAL_NYC_ORIGIN_LON) * GLOBAL_METERS_PER_DEG_LON
    gy = (lat - GLOBAL_NYC_ORIGIN_LAT) * GLOBAL_METERS_PER_DEG_LAT
    return round(gx, 3), round(gy, 3)


def wgs84_to_blender_xy(lat: float, lon: float, origin_lat: float, origin_lon: float) -> Tuple[float, float]:
    """Local slot meters using the global NYC projection scale so tile edges match 1:1."""
    gx, gy = wgs84_to_global_xy(lat, lon)
    ox, oy = wgs84_to_global_xy(origin_lat, origin_lon)
    return round(gx - ox, 3), round(gy - oy, 3)


def compass_to_blender_yaw_deg(compass_deg: float) -> float:
    return round((-compass_deg) % 360.0, 2)


def bbox_from_center(lat: float, lon: float, radius_m: float) -> Tuple[float, float, float, float]:
    dlat, dlon = meters_to_deg(lat, radius_m, radius_m)
    return (lon - dlon, lat - dlat, lon + dlon, lat + dlat)


def parse_capture_date(val: Any) -> Tuple[str, int]:
    """Returns (ISO date string 'YYYY-MM-DD', integer year) from epoch ms/s or date strings."""
    if val is None or val == "":
        return ("", 0)
    if isinstance(val, (int, float)):
        ts = float(val)
        if ts > 1e11:  # milliseconds
            ts /= 1000.0
        if ts > 946684800:  # >= year 2000
            dt = datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc)
            return (dt.strftime("%Y-%m-%d"), dt.year)
        return ("", 0)
    s = str(val).strip()
    if s.isdigit():
        return parse_capture_date(int(s))
    m = re.search(r"(20\d{2}|19\d{2})(?:[-/](\d{1,2})(?:[-/](\d{1,2}))?)?", s)
    if m:
        yr = int(m.group(1))
        mo = int(m.group(2)) if m.group(2) else 1
        dy = int(m.group(3)) if m.group(3) else 1
        return (f"{yr:04d}-{mo:02d}-{dy:02d}", yr)
    return ("", 0)


# ---------------------------------------------------------------------------
# Resilient HTTP Helpers
# ---------------------------------------------------------------------------

def http_get_bytes(url: str, headers: Optional[Dict[str, str]] = None, retries: int = 3, timeout: int = 45) -> bytes:
    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise
            if e.code in (429, 500, 502, 503, 504) and attempt < retries - 1:
                time.sleep(2.0 * (attempt + 1))
                continue
            raise
        except Exception:
            if attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
    raise RuntimeError(f"Failed GET {url}")


def http_get_json(url: str, headers: Optional[Dict[str, str]] = None, timeout: int = 45) -> dict:
    return json.loads(http_get_bytes(url, headers=headers, timeout=timeout).decode("utf-8"))


# ---------------------------------------------------------------------------
# Source 1: NYC OTI Building Footprints (5zhs-2jue GeoJSON — Free, No Key)
# ---------------------------------------------------------------------------

def harvest_nyc_buildings(bbox: Tuple[float, float, float, float], out_path: Path, force: bool = False) -> dict:
    if out_path.exists() and not force:
        data = json.loads(out_path.read_text(encoding="utf-8"))
        print(f"  [1/5 NYC Footprints] cached ({len(data.get('features', []))} buildings)")
        return data

    west, south, east, north = bbox
    params = urllib.parse.urlencode({
        "$where": f"within_box(the_geom, {north:.6f}, {west:.6f}, {south:.6f}, {east:.6f})",
        "$limit": 5000,
    })
    url = f"https://data.cityofnewyork.us/resource/5zhs-2jue.geojson?{params}"
    try:
        data = http_get_json(url)
        out_path.write_text(json.dumps(data), encoding="utf-8")
        print(f"  [1/5 NYC Footprints] fetched {len(data.get('features', []))} surveyed NYC buildings")
        return data
    except Exception as exc:
        print(f"  [1/5 NYC Footprints] warning: failed to fetch ({exc})")
        return {"type": "FeatureCollection", "features": []}


# ---------------------------------------------------------------------------
# Source 2: NYS ITS Latest Leaf-Off Aerial Orthos (2022-2025 — Free, No Key)
# ---------------------------------------------------------------------------

def harvest_nys_aerials(
    bbox: Tuple[float, float, float, float],
    origin_lat: float,
    origin_lon: float,
    out_dir: Path,
    grid_n: int = 3,
    force: bool = False,
) -> List[dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    west, south, east, north = bbox
    base_url = "https://orthos.its.ny.gov/arcgis/rest/services/wms/Latest/MapServer/export"
    cameras: List[dict] = []

    def fetch_ortho(w: float, s: float, e: float, n: float, px: int, dst: Path) -> bool:
        if not force and dst.exists() and dst.stat().st_size > 2048:
            return True
        params = urllib.parse.urlencode({
            "bbox": f"{w:.7f},{s:.7f},{e:.7f},{n:.7f}",
            "bboxSR": "4326",
            "imageSR": "3857",
            "size": f"{px},{px}",
            "format": "jpg",
            "f": "image",
        })
        try:
            raw = http_get_bytes(f"{base_url}?{params}", timeout=60)
            if len(raw) < 2048:
                return False
            dst.write_bytes(raw)
            time.sleep(0.15)
            return True
        except Exception as exc:
            print(f"    [aerial warn] {dst.name}: {exc}")
            return False

    ov_path = out_dir / "aerial_overview_2048.jpg"
    if fetch_ortho(west, south, east, north, 2048, ov_path):
        gx, gy = wgs84_to_global_xy(origin_lat, origin_lon)
        cameras.append({
            "id": "aerial_overview",
            "source": "nys_its_ortho_latest",
            "kind": "aerial_ortho",
            "file": f"aerial/{ov_path.name}",
            "captured_at": "2024-04-01",
            "capture_year": 2024,
            "bbox_wgs84": [round(west, 6), round(south, 6), round(east, 6), round(north, 6)],
            "global_world_xy": [gx, gy],
            "blender_xyz": [0.0, 0.0, 220.0],
            "blender_pitch_deg": -90.0,
            "blender_yaw_deg": 0.0,
        })

    saved_tiles = 0
    for r in range(grid_n):
        for c in range(grid_n):
            tw0 = west + (east - west) * (c / grid_n)
            tw1 = west + (east - west) * ((c + 1) / grid_n)
            ts0 = south + (north - south) * (r / grid_n)
            ts1 = south + (north - south) * ((r + 1) / grid_n)
            tpath = out_dir / f"aerial_tile_r{r}_c{c}_1536.jpg"
            if fetch_ortho(tw0, ts0, tw1, ts1, 1536, tpath):
                saved_tiles += 1
                clat, clon = (ts0 + ts1) * 0.5, (tw0 + tw1) * 0.5
                bx, by = wgs84_to_blender_xy(clat, clon, origin_lat, origin_lon)
                gx, gy = wgs84_to_global_xy(clat, clon)
                cameras.append({
                    "id": f"aerial_r{r}_c{c}",
                    "source": "nys_its_ortho_latest",
                    "kind": "aerial_ortho_zoom",
                    "file": f"aerial/{tpath.name}",
                    "captured_at": "2024-04-01",
                    "capture_year": 2024,
                    "bbox_wgs84": [round(tw0, 6), round(ts0, 6), round(tw1, 6), round(ts1, 6)],
                    "global_world_xy": [gx, gy],
                    "blender_xyz": [bx, by, 90.0],
                    "blender_pitch_deg": -90.0,
                    "blender_yaw_deg": 0.0,
                })

    print(f"  [2/5 NYS Aerial Orthos] ready (1 overview + {saved_tiles}/{grid_n * grid_n} leaf-off courtyard/roof tiles)")
    return cameras


# ---------------------------------------------------------------------------
# Source 3: Mapillary Exhaustive Micro-Grid Sweep (Recency + Quality Ranked)
# ---------------------------------------------------------------------------

def _slice_pano_into_4_views(
    src_path: Path,
    out_dir: Path,
    img_id: str,
    base_compass: float,
    prefix: str = "mly",
) -> List[Tuple[Path, float]]:
    """Slices a 360-degree equirectangular panorama into 4 flat 90-degree perspective views."""
    if not HAS_PIL:
        return [(src_path, base_compass)]
    results: List[Tuple[Path, float]] = []
    try:
        with Image.open(src_path) as im:
            im = im.convert("RGB")
            w, h = im.size
            y0, y1 = int(h * 0.22), int(h * 0.74)
            qw = w // 4
            for k, deg_off in enumerate((0.0, 90.0, 180.0, 270.0)):
                out_p = out_dir / f"{prefix}_pano_{img_id}_d{int(deg_off):03d}.jpg"
                if not out_p.exists():
                    crop = im.crop((k * qw, y0, (k + 1) * qw, y1))
                    crop.save(out_p, format="JPEG", quality=88)
                heading = (base_compass + deg_off) % 360.0
                results.append((out_p, heading))
    except Exception:
        return [(src_path, base_compass)]
    return results


def harvest_mapillary_exhaustive(
    bbox: Tuple[float, float, float, float],
    origin_lat: float,
    origin_lon: float,
    token: str,
    out_dir: Path,
    max_images: int = 800,
    spacing_m: float = 9.0,
    angle_bin_deg: float = 30.0,
    subgrid_n: int = 3,
    slice_panos: bool = True,
    min_year: int = 0,
) -> List[dict]:
    if not token:
        print("  [3/5 Mapillary] skipped (no --mapillary-token / MAPILLARY_TOKEN provided)")
        return []

    out_dir.mkdir(parents=True, exist_ok=True)
    west, south, east, north = bbox
    raw_by_id: Dict[str, dict] = {}
    headers = {"Authorization": f"OAuth {token}"}

    for r in range(subgrid_n):
        for c in range(subgrid_n):
            cw0 = west + (east - west) * (c / subgrid_n)
            cw1 = west + (east - west) * ((c + 1) / subgrid_n)
            cs0 = south + (north - south) * (r / subgrid_n)
            cs1 = south + (north - south) * ((r + 1) / subgrid_n)
            params = urllib.parse.urlencode({
                "bbox": f"{cw0:.6f},{cs0:.6f},{cw1:.6f},{cs1:.6f}",
                "fields": "id,thumb_1024_url,quality_score,compass_angle,captured_at,is_pano,sequence,geometry",
                "limit": 500,
            })
            try:
                resp = http_get_json(f"https://graph.mapillary.com/images?{params}", headers=headers)
                for item in resp.get("data", []):
                    if item.get("thumb_1024_url") and item.get("id"):
                        raw_by_id[item["id"]] = item
                time.sleep(0.08)
            except urllib.error.HTTPError as e:
                if e.code == 401:
                    raise SystemExit("Mapillary returned 401 Unauthorized. Check your Client Token (MLY|...).")
                print(f"    [mapillary warn] cell ({r},{c}) HTTP {e.code}")
            except Exception as exc:
                print(f"    [mapillary warn] cell ({r},{c}): {exc}")

    candidates: List[dict] = []
    for item in raw_by_id.values():
        iso_dt, yr = parse_capture_date(item.get("captured_at"))
        if min_year and yr and yr < min_year:
            continue
        item["_iso_date"] = iso_dt
        item["_year"] = yr
        candidates.append(item)

    candidates.sort(
        key=lambda d: (
            0 if d.get("is_pano") else 1,
            1 if d["_year"] >= 2022 else (0 if d["_year"] >= 2019 else -1),
            d["_year"],
            float(d.get("quality_score") or 0.0),
        ),
        reverse=True,
    )

    occupied_bins = set()
    selected: List[dict] = []
    for item in candidates:
        coords = (item.get("geometry") or {}).get("coordinates")
        if not coords or len(coords) < 2:
            continue
        lon, lat = float(coords[0]), float(coords[1])
        bx, by = wgs84_to_blender_xy(lat, lon, origin_lat, origin_lon)
        gx, gy = int(math.floor(bx / spacing_m)), int(math.floor(by / spacing_m))
        compass = float(item.get("compass_angle") or 0.0) % 360.0
        ab = int(compass // angle_bin_deg)

        if item.get("is_pano"):
            if any((gx, gy, k) in occupied_bins for k in range(int(360 // angle_bin_deg))):
                continue
            for k in range(int(360 // angle_bin_deg)):
                occupied_bins.add((gx, gy, k))
        else:
            if (gx, gy, ab) in occupied_bins:
                continue
            occupied_bins.add((gx, gy, ab))

        selected.append(item)
        if len(selected) >= max_images:
            break

    cameras: List[dict] = []
    downloaded = 0
    for item in selected:
        img_id = str(item["id"])
        coords = item["geometry"]["coordinates"]
        lon, lat = float(coords[0]), float(coords[1])
        bx, by = wgs84_to_blender_xy(lat, lon, origin_lat, origin_lon)
        gwx, gwy = wgs84_to_global_xy(lat, lon)
        compass = float(item.get("compass_angle") or 0.0) % 360.0
        is_pano = bool(item.get("is_pano"))
        iso_dt, yr = item["_iso_date"], item["_year"]

        raw_dst = out_dir / f"mly_{'rawpano' if is_pano else 'persp'}_{img_id}.jpg"
        if not raw_dst.exists():
            try:
                raw_dst.write_bytes(http_get_bytes(item["thumb_1024_url"], timeout=35))
                downloaded += 1
                time.sleep(0.04)
            except Exception:
                continue

        if is_pano and slice_panos and HAS_PIL:
            views = _slice_pano_into_4_views(raw_dst, out_dir, img_id, compass)
            for vpath, vhead in views:
                cameras.append({
                    "id": vpath.stem,
                    "source": "mapillary_pano_slice",
                    "kind": "street_perspective",
                    "file": f"street_mapillary/{vpath.name}",
                    "captured_at": iso_dt,
                    "capture_year": yr,
                    "lat": round(lat, 7),
                    "lon": round(lon, 7),
                    "global_world_xy": [gwx, gwy],
                    "compass_deg": round(vhead, 2),
                    "blender_xyz": [bx, by, 1.75],
                    "blender_yaw_deg": compass_to_blender_yaw_deg(vhead),
                    "blender_pitch_deg": 4.0,
                    "fov_deg": 78.0,
                    "quality_score": item.get("quality_score"),
                })
        else:
            cameras.append({
                "id": f"mly_{img_id}",
                "source": "mapillary_perspective",
                "kind": "street_pano" if is_pano else "street_perspective",
                "file": f"street_mapillary/{raw_dst.name}",
                "captured_at": iso_dt,
                "capture_year": yr,
                "lat": round(lat, 7),
                "lon": round(lon, 7),
                "global_world_xy": [gwx, gwy],
                "compass_deg": round(compass, 2),
                "blender_xyz": [bx, by, 1.75],
                "blender_yaw_deg": compass_to_blender_yaw_deg(compass),
                "blender_pitch_deg": 4.0,
                "fov_deg": 75.0,
                "quality_score": item.get("quality_score"),
            })

    yrs = [c["capture_year"] for c in cameras if c.get("capture_year")]
    yr_span = f"{min(yrs)}-{max(yrs)}" if yrs else "unknown"
    print(
        f"  [3/5 Mapillary] {len(cameras)} camera views ready (years: {yr_span}; "
        f"{len(candidates)} candidates across {subgrid_n}x{subgrid_n} grid; {downloaded} newly downloaded)"
    )
    return cameras


# ---------------------------------------------------------------------------
# Source 4: KartaView Public Street-Level Gap Filler (Free, No Key Needed)
# ---------------------------------------------------------------------------

def _build_occupied_grid(cameras: List[dict], spacing_m: float, angle_bin_deg: float) -> set:
    covered = set()
    for cam in cameras:
        bx, by = cam["blender_xyz"][0], cam["blender_xyz"][1]
        ab = int(((cam.get("compass_deg") or 0.0) % 360.0) // angle_bin_deg)
        covered.add((int(math.floor(bx / spacing_m)), int(math.floor(by / spacing_m)), ab))
    return covered


def harvest_kartaview_gapfill(
    bbox: Tuple[float, float, float, float],
    origin_lat: float,
    origin_lon: float,
    out_dir: Path,
    existing_cameras: List[dict],
    max_images: int = 250,
    spacing_m: float = 11.0,
    slice_panos: bool = True,
    min_year: int = 0,
) -> List[dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    west, south, east, north = bbox
    angle_bin_deg = 45.0
    covered = _build_occupied_grid(existing_cameras, spacing_m, angle_bin_deg)

    raw_rows: List[dict] = []
    for page in range(1, 5):
        params = urllib.parse.urlencode({
            "lat": f"{origin_lat:.6f}",
            "lng": f"{origin_lon:.6f}",
            "zoomLevel": 16,
            "nwLat": f"{north:.6f}",
            "nwLng": f"{west:.6f}",
            "seLat": f"{south:.6f}",
            "seLng": f"{east:.6f}",
            "itemsPerPage": 150,
            "page": page,
        })
        url = f"https://api.kartaview.org/2.0/photo/?{params}"
        try:
            resp = http_get_json(url, timeout=30)
            batch = (resp.get("result") or {}).get("data") or []
            if not batch:
                break
            raw_rows.extend(batch)
            if len(batch) < 150:
                break
            time.sleep(0.12)
        except Exception as exc:
            if page == 1:
                print(f"  [4/5 KartaView] skipped ({exc})")
                return []
            break

    candidates: List[Tuple[int, str, dict]] = []
    seen_ids = set()
    for item in raw_rows:
        pid = str(item.get("id") or "")
        if not pid or pid in seen_ids:
            continue
        seen_ids.add(pid)
        iso_dt, yr = parse_capture_date(item.get("shotDate") or item.get("shot_date") or item.get("dateAdded"))
        if min_year and yr and yr < min_year:
            continue
        candidates.append((yr, iso_dt, item))
    candidates.sort(key=lambda t: t[0], reverse=True)

    cameras: List[dict] = []
    downloaded = 0
    for yr, iso_dt, item in candidates:
        img_url = item.get("fileurlProc") or item.get("fileurl") or item.get("fileurlLTh")
        if not img_url:
            continue
        try:
            lat = float(item.get("matchLat") or item["lat"])
            lon = float(item.get("matchLng") or item["lng"])
        except Exception:
            continue
        if not (south <= lat <= north and west <= lon <= east):
            continue

        compass = float(item.get("heading") or 0.0) % 360.0
        bx, by = wgs84_to_blender_xy(lat, lon, origin_lat, origin_lon)
        gx, gy = int(math.floor(bx / spacing_m)), int(math.floor(by / spacing_m))
        ab = int(compass // angle_bin_deg)

        proj = str(item.get("projection") or "").upper()
        try:
            fov_raw = float(item.get("fieldOfView") or 0.0)
        except Exception:
            fov_raw = 0.0
        is_pano = (proj == "SPHERE") or (fov_raw >= 300.0)

        if is_pano:
            if any((gx, gy, k) in covered for k in range(int(360 // angle_bin_deg))):
                continue
            for k in range(int(360 // angle_bin_deg)):
                covered.add((gx, gy, k))
        else:
            if (gx, gy, ab) in covered:
                continue
            covered.add((gx, gy, ab))

        pid = str(item["id"])
        raw_dst = out_dir / f"kv_{'rawpano_' if is_pano else ''}{pid}.jpg"
        if not raw_dst.exists():
            try:
                raw_bytes = http_get_bytes(img_url, timeout=30)
                if len(raw_bytes) < 2048:
                    continue
                raw_dst.write_bytes(raw_bytes)
                downloaded += 1
                time.sleep(0.05)
            except Exception:
                continue

        gwx, gwy = wgs84_to_global_xy(lat, lon)
        if is_pano and slice_panos and HAS_PIL:
            views = _slice_pano_into_4_views(raw_dst, out_dir, pid, compass, prefix="kv")
            for vpath, vhead in views:
                cameras.append({
                    "id": vpath.stem,
                    "source": "kartaview_pano_slice",
                    "kind": "street_perspective",
                    "license": "CC-BY-SA-4.0",
                    "file": f"street_kartaview/{vpath.name}",
                    "captured_at": iso_dt,
                    "capture_year": yr,
                    "lat": round(lat, 7),
                    "lon": round(lon, 7),
                    "global_world_xy": [gwx, gwy],
                    "compass_deg": round(vhead, 2),
                    "blender_xyz": [bx, by, 1.75],
                    "blender_yaw_deg": compass_to_blender_yaw_deg(vhead),
                    "blender_pitch_deg": 4.0,
                    "fov_deg": 78.0,
                })
        else:
            cameras.append({
                "id": f"kv_{pid}",
                "source": "kartaview",
                "kind": "street_pano" if is_pano else "street_perspective",
                "license": "CC-BY-SA-4.0",
                "file": f"street_kartaview/{raw_dst.name}",
                "captured_at": iso_dt,
                "capture_year": yr,
                "lat": round(lat, 7),
                "lon": round(lon, 7),
                "global_world_xy": [gwx, gwy],
                "compass_deg": round(compass, 2),
                "blender_xyz": [bx, by, 1.75],
                "blender_yaw_deg": compass_to_blender_yaw_deg(compass),
                "blender_pitch_deg": 4.0,
                "fov_deg": 75.0,
            })

        if len(cameras) >= max_images:
            break

    print(
        f"  [4/5 KartaView] {len(cameras)} blind-spot street views ready "
        f"(from {len(candidates)} candidates; {downloaded} newly downloaded)"
    )
    return cameras


# ---------------------------------------------------------------------------
# Source 5: Panoramax Federated STAC API Gap Filler (Free, Keyless, Open-Licensed)
# ---------------------------------------------------------------------------

def harvest_panoramax_gapfill(
    bbox: Tuple[float, float, float, float],
    origin_lat: float,
    origin_lon: float,
    out_dir: Path,
    existing_cameras: List[dict],
    max_images: int = 300,
    spacing_m: float = 11.0,
    slice_panos: bool = True,
    min_year: int = 0,
) -> List[dict]:
    out_dir.mkdir(parents=True, exist_ok=True)
    west, south, east, north = bbox
    angle_bin_deg = 45.0
    covered = _build_occupied_grid(existing_cameras, spacing_m, angle_bin_deg)

    next_url: Optional[str] = "https://api.panoramax.xyz/api/search?" + urllib.parse.urlencode({
        "bbox": f"{west:.6f},{south:.6f},{east:.6f},{north:.6f}",
        "limit": 500,
    })

    raw_features: List[dict] = []
    for page in range(3):
        if not next_url:
            break
        try:
            resp = http_get_json(next_url, timeout=35)
            feats = resp.get("features") or []
            raw_features.extend(feats)
            next_link = next(
                (lk.get("href") for lk in (resp.get("links") or []) if lk.get("rel") == "next" and lk.get("href")),
                None,
            )
            next_url = next_link if len(feats) > 0 else None
            time.sleep(0.12)
        except Exception as exc:
            if page == 0:
                print(f"  [5/5 Panoramax] skipped ({exc})")
                return []
            break

    if not raw_features:
        print("  [5/5 Panoramax] 0 captures indexed in this bounding box yet")
        return []

    candidates: List[Tuple[int, str, dict]] = []
    seen_ids = set()
    for feat in raw_features:
        fid = str(feat.get("id") or "")
        if not fid or fid in seen_ids:
            continue
        seen_ids.add(fid)
        props = feat.get("properties") or {}
        iso_dt, yr = parse_capture_date(props.get("datetimetz") or props.get("datetime"))
        if min_year and yr and yr < min_year:
            continue
        candidates.append((yr, iso_dt, feat))

    candidates.sort(key=lambda t: t[0], reverse=True)

    cameras: List[dict] = []
    downloaded = 0
    for yr, iso_dt, feat in candidates:
        coords = (feat.get("geometry") or {}).get("coordinates")
        if not coords or len(coords) < 2:
            continue
        lon, lat = float(coords[0]), float(coords[1])
        props = feat.get("properties") or {}
        assets = feat.get("assets") or {}

        img_url = (
            (assets.get("sd") or {}).get("href")
            or (assets.get("hd") or {}).get("href")
            or (assets.get("thumb") or {}).get("href")
        )
        if not img_url:
            continue

        compass = float(props.get("view:azimuth") or 0.0) % 360.0
        ior = props.get("pers:interior_orientation") or {}
        try:
            fov_raw = float(ior.get("field_of_view") or 0.0)
        except Exception:
            fov_raw = 0.0
        is_pano = fov_raw >= 300.0
        lic = str(props.get("license") or "open-licensed")

        bx, by = wgs84_to_blender_xy(lat, lon, origin_lat, origin_lon)
        gx, gy = int(math.floor(bx / spacing_m)), int(math.floor(by / spacing_m))
        ab = int(compass // angle_bin_deg)

        if is_pano:
            if any((gx, gy, k) in covered for k in range(int(360 // angle_bin_deg))):
                continue
            for k in range(int(360 // angle_bin_deg)):
                covered.add((gx, gy, k))
        else:
            if (gx, gy, ab) in covered:
                continue
            covered.add((gx, gy, ab))

        short_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(feat["id"]))[:24]
        raw_dst = out_dir / f"pmx_{'rawpano_' if is_pano else ''}{short_id}.jpg"
        if not raw_dst.exists():
            try:
                raw_bytes = http_get_bytes(img_url, timeout=35)
                if len(raw_bytes) < 2048:
                    continue
                raw_dst.write_bytes(raw_bytes)
                downloaded += 1
                time.sleep(0.05)
            except Exception:
                continue

        gwx, gwy = wgs84_to_global_xy(lat, lon)
        if is_pano and slice_panos and HAS_PIL:
            views = _slice_pano_into_4_views(raw_dst, out_dir, short_id, compass, prefix="pmx")
            for vpath, vhead in views:
                cameras.append({
                    "id": vpath.stem,
                    "source": "panoramax_pano_slice",
                    "kind": "street_perspective",
                    "license": lic,
                    "file": f"street_panoramax/{vpath.name}",
                    "captured_at": iso_dt,
                    "capture_year": yr,
                    "lat": round(lat, 7),
                    "lon": round(lon, 7),
                    "global_world_xy": [gwx, gwy],
                    "compass_deg": round(vhead, 2),
                    "blender_xyz": [bx, by, 1.75],
                    "blender_yaw_deg": compass_to_blender_yaw_deg(vhead),
                    "blender_pitch_deg": 4.0,
                    "fov_deg": 78.0,
                })
        else:
            cameras.append({
                "id": f"pmx_{short_id}",
                "source": "panoramax",
                "kind": "street_pano" if is_pano else "street_perspective",
                "license": lic,
                "file": f"street_panoramax/{raw_dst.name}",
                "captured_at": iso_dt,
                "capture_year": yr,
                "lat": round(lat, 7),
                "lon": round(lon, 7),
                "global_world_xy": [gwx, gwy],
                "compass_deg": round(compass, 2),
                "blender_xyz": [bx, by, 1.75],
                "blender_yaw_deg": compass_to_blender_yaw_deg(compass),
                "blender_pitch_deg": 4.0,
                "fov_deg": round(fov_raw, 1) if 40.0 <= fov_raw <= 110.0 else 75.0,
            })

        if len(cameras) >= max_images:
            break

    print(
        f"  [5/5 Panoramax] {len(cameras)} blind-spot street views ready "
        f"(from {len(candidates)} STAC items; {downloaded} newly downloaded)"
    )
    return cameras


# ---------------------------------------------------------------------------
# Main Orchestrator
# ---------------------------------------------------------------------------

def harvest_slot(
    slot_id: str,
    label: str,
    lat: float,
    lon: float,
    radius_m: float,
    out_root: Path,
    args: argparse.Namespace,
) -> dict:
    slot_dir = out_root / slot_id
    slot_dir.mkdir(parents=True, exist_ok=True)
    bbox = bbox_from_center(lat, lon, radius_m)

    force_refresh = bool(getattr(args, "force", False))
    print(f"\n=== Harvesting 1:1 Ground Truth v3.1 (Open Stack): {slot_id} ({label}) | radius={radius_m}m ===")
    buildings = harvest_nyc_buildings(bbox, slot_dir / "buildings.geojson", force=force_refresh)
    aerial_cams = harvest_nys_aerials(bbox, lat, lon, slot_dir / "aerial", grid_n=args.aerial_grid, force=force_refresh)
    mly_cams = harvest_mapillary_exhaustive(
        bbox, lat, lon, args.mapillary_token, slot_dir / "street_mapillary",
        max_images=args.max_mapillary, spacing_m=args.spacing,
        angle_bin_deg=args.angle_bin, subgrid_n=args.subgrid,
        slice_panos=not args.no_slice_panos, min_year=args.min_year,
    )
    kv_cams = harvest_kartaview_gapfill(
        bbox, lat, lon, slot_dir / "street_kartaview", mly_cams,
        max_images=args.max_kartaview, spacing_m=max(args.spacing, 11.0),
        slice_panos=not args.no_slice_panos, min_year=args.min_year,
    )
    pmx_cams = harvest_panoramax_gapfill(
        bbox, lat, lon, slot_dir / "street_panoramax", mly_cams + kv_cams,
        max_images=args.max_panoramax, spacing_m=max(args.spacing, 11.0),
        slice_panos=not args.no_slice_panos, min_year=args.min_year,
    )

    prev_poses: Dict[str, dict] = {}
    cam_path = slot_dir / "cameras.json"
    if cam_path.exists():
        try:
            old_doc = json.loads(cam_path.read_text(encoding="utf-8"))
            for c in old_doc.get("cameras", []):
                if c.get("pose_calibrated"):
                    prev_poses[c["id"]] = c
        except Exception:
            pass

    all_cameras = aerial_cams + mly_cams + kv_cams + pmx_cams
    for c in all_cameras:
        if c["id"] in prev_poses:
            p = prev_poses[c["id"]]
            c["blender_xyz"] = p["blender_xyz"]
            c["compass_deg"] = p["compass_deg"]
            c["blender_yaw_deg"] = p["blender_yaw_deg"]
            c["pose_calibrated"] = True

    ox, oy = wgs84_to_global_xy(lat, lon)
    cameras_doc = {
        "schema_version": 3,
        "tos_safe_open_sources_only": True,
        "slot_id": slot_id,
        "label": label,
        "global_nyc_origin_wgs84": {"lat": GLOBAL_NYC_ORIGIN_LAT, "lon": GLOBAL_NYC_ORIGIN_LON},
        "origin_wgs84": {"lat": lat, "lon": lon},
        "origin_global_xy": [ox, oy],
        "radius_m": radius_m,
        "bbox_wgs84": [round(v, 6) for v in bbox],
        "blender_coord_convention": "Z-up meters: X=East, Y=North, Z=Up (yaw 0=+Y North, -90=+X East)",
        "building_count": len(buildings.get("features", [])),
        "camera_count": len(all_cameras),
        "cameras": all_cameras,
    }
    cam_path.write_text(json.dumps(cameras_doc, indent=2), encoding="utf-8")

    summary = {
        "slot_id": slot_id,
        "label": label,
        "buildings": len(buildings.get("features", [])),
        "aerial_images": len(aerial_cams),
        "mapillary_views": len(mly_cams),
        "kartaview_views": len(kv_cams),
        "panoramax_views": len(pmx_cams),
        "total_images": len(all_cameras),
    }
    (slot_dir / "harvest_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(
        f"  [DONE] {slot_id}: {summary['buildings']} buildings + {summary['total_images']} total posed images "
        f"(Mapillary={len(mly_cams)}, KartaView={len(kv_cams)}, Panoramax={len(pmx_cams)}, Aerial={len(aerial_cams)}) -> {slot_dir}"
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Automated Open-Licensed NYC MLO Ground-Truth Harvester v3.1")
    parser.add_argument("--slot", default="", help="Single Wave 1 MLO slot_id (e.g., mn_sugar_hill, bx_rpt)")
    parser.add_argument("--all-mlos", action="store_true", help="Harvest all 18 Wave 1 MLO slots")
    parser.add_argument("--force", action="store_true", help="Force re-fetch of buildings.geojson and aerial orthos")
    parser.add_argument("--lat", type=float, default=None, help="Custom center latitude (if not using --slot)")
    parser.add_argument("--lon", type=float, default=None, help="Custom center longitude (if not using --slot)")
    parser.add_argument("--name", default="custom_mlo", help="Folder name for custom lat/lon harvest")
    parser.add_argument("--radius", type=int, default=0, help="Override radius in meters (default: slot radius ~250m)")
    parser.add_argument("--out", default="refs/mlo_ground_truth", help="Output root directory")
    parser.add_argument("--mapillary-token", default=os.environ.get("MAPILLARY_TOKEN", ""), help="Mapillary Client Token (MLY|...)")
    parser.add_argument("--max-mapillary", type=int, default=800, help="Max Mapillary base images per MLO (default: 800)")
    parser.add_argument("--max-kartaview", type=int, default=250, help="Max KartaView blind-spot views per MLO (default: 250)")
    parser.add_argument("--max-panoramax", type=int, default=300, help="Max Panoramax blind-spot views per MLO (default: 300)")
    parser.add_argument("--min-year", type=int, default=0, help="Optional minimum street photo capture year (e.g., 2020)")
    parser.add_argument("--spacing", type=float, default=9.0, help="Spatial deduplication grid in meters (default: 9m)")
    parser.add_argument("--angle-bin", type=float, default=30.0, help="Compass angle bucket in degrees (default: 30 deg)")
    parser.add_argument("--subgrid", type=int, default=3, help="NxN Mapillary micro-grid (3 = 9 queries)")
    parser.add_argument("--aerial-grid", type=int, default=3, help="NxN high-res NYS ITS aerial tile grid (default: 3x3)")
    parser.add_argument("--no-slice-panos", action="store_true", help="Keep 360-degree panos intact instead of 4 flat views")
    args = parser.parse_args()

    out_root = Path(args.out).resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    targets: List[Tuple[str, str, float, float, int]] = []
    if args.all_mlos:
        for sid, (lbl, la, lo, rad) in WAVE1_MLO_SLOTS.items():
            targets.append((sid, lbl, la, lo, args.radius or rad))
    elif args.slot:
        if args.slot not in WAVE1_MLO_SLOTS:
            raise SystemExit(f"Unknown slot '{args.slot}'. Valid slots: {', '.join(WAVE1_MLO_SLOTS)}")
        lbl, la, lo, rad = WAVE1_MLO_SLOTS[args.slot]
        targets.append((args.slot, lbl, la, lo, args.radius or rad))
    elif args.lat is not None and args.lon is not None:
        targets.append((args.name, args.name, args.lat, args.lon, args.radius or 250))
    else:
        raise SystemExit("Pass --slot <slot_id>, --all-mlos, or --lat <lat> --lon <lon>.")

    summaries = []
    for sid, lbl, la, lo, rad in targets:
        summaries.append(harvest_slot(sid, lbl, la, lo, rad, out_root, args))

    grand_imgs = sum(s["total_images"] for s in summaries)
    grand_bldgs = sum(s["buildings"] for s in summaries)
    print(f"\nAll done: harvested {grand_bldgs} NYC buildings + {grand_imgs} posed street/aerial images across {len(summaries)} MLO(s).")
    print(f"Ready for 1:1 Browser Studio & Headless Blender QA -> {out_root}\n")


if __name__ == "__main__":
    main()