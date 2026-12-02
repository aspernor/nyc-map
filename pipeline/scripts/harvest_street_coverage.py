#!/usr/bin/env python3
"""
Harvest hundreds/thousands of geo-pinned NYC street-level frames per slot from
Mapillary v4, KartaView 2.0 (keyless), and Panoramax STAC (keyless), deduplicate
by spatial grid + compass quadrant, and pack labeled 3x3 contact sheets for
Google AI Studio vision extraction.

Usage:
  python pipeline/scripts/harvest_street_coverage.py --slot bx_rpt --radius 280
  python pipeline/scripts/harvest_street_coverage.py --slot bx_rpt --lat 40.8557 --lon -73.9228 --radius 300
"""

from __future__ import annotations

import argparse
import json
import math
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import requests
from PIL import Image, ImageDraw

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "NYC-1to1-Map-Harvester/1.0"})


# ---------------------------------------------------------------------------
# Env & Slot Coordinate Helpers
# ---------------------------------------------------------------------------

def load_dotenv_token(repo_root: Path) -> str | None:
    for key in ("MAPILLARY_TOKEN", "MAPILLARY_ACCESS_TOKEN", "MAPILLARY_CLIENT_TOKEN"):
        if os.environ.get(key):
            return os.environ[key].strip()
    env_file = repo_root / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() in ("MAPILLARY_TOKEN", "MAPILLARY_ACCESS_TOKEN", "MAPILLARY_CLIENT_TOKEN"):
                return v.strip().strip('"').strip("'")
    return None


def _extract_nyc_latlon(obj: Any) -> tuple[float, float] | None:
    """Recursively find any NYC-range (lat ~40.4..41.0, lon ~-74.3..-73.6) pair or polygon centroid."""
    if isinstance(obj, dict):
        # Direct key pairs
        for lat_k, lon_k in (
            ("lat", "lon"), ("lat", "lng"), ("latitude", "longitude"),
            ("center_lat", "center_lon"), ("center_lat", "center_lng"),
            ("origin_lat", "origin_lon"), ("wgs84_lat", "wgs84_lon"),
        ):
            if lat_k in obj and lon_k in obj:
                return float(obj[lat_k]), float(obj[lon_k])
        # Bounding box dicts
        if all(k in obj for k in ("min_lat", "max_lat", "min_lon", "max_lon")):
            return (float(obj["min_lat"]) + float(obj["max_lat"])) * 0.5, (float(obj["min_lon"]) + float(obj["max_lon"])) * 0.5
        for v in obj.values():
            found = _extract_nyc_latlon(v)
            if found:
                return found
    elif isinstance(obj, (list, tuple)) and obj:
        # Flat [lat, lon] or [lon, lat]
        if len(obj) == 2 and all(isinstance(x, (int, float)) for x in obj):
            a, b = float(obj[0]), float(obj[1])
            if 40.3 <= a <= 41.1 and -74.5 <= b <= -73.5:
                return a, b
            if -74.5 <= a <= -73.5 and 40.3 <= b <= 41.1:
                return b, a
        # 4-element bbox [min_lon, min_lat, max_lon, max_lat]
        if len(obj) == 4 and all(isinstance(x, (int, float)) for x in obj):
            if -74.5 <= obj[0] <= -73.5 and 40.3 <= obj[1] <= 41.1:
                return (obj[1] + obj[3]) * 0.5, (obj[0] + obj[2]) * 0.5
        # Polygon / ring of coordinate pairs
        pts = [p for p in (_extract_nyc_latlon(item) for item in obj) if p is not None]
        if pts:
            return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
    return None


def resolve_slot_latlon(repo_root: Path, slot_id: str) -> tuple[float, float]:
    manifest = repo_root / "config" / "slots_manifest.json"
    if not manifest.exists():
        raise FileNotFoundError(f"Missing {manifest}; pass --lat and --lon explicitly.")
    data = json.loads(manifest.read_text(encoding="utf-8"))
    entries = data.get("slots", data) if isinstance(data, dict) else data
    if isinstance(entries, dict):
        entry = entries.get(slot_id)
    else:
        entry = next((s for s in entries if isinstance(s, dict) and s.get("slot_id") == slot_id), None)
    if not entry:
        raise ValueError(f"Slot '{slot_id}' not found in {manifest}; pass --lat and --lon.")
    found = _extract_nyc_latlon(entry)
    if found:
        return found
    raise ValueError(f"Could not parse lat/lon for '{slot_id}' (keys: {list(entry.keys())}); pass --lat and --lon.")


def make_bbox(lat: float, lon: float, radius_m: float) -> tuple[float, float, float, float]:
    dlat = radius_m / 111320.0
    dlon = radius_m / (111320.0 * max(math.cos(math.radians(lat)), 0.1))
    return (lon - dlon, lat - dlat, lon + dlon, lat + dlat)


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


# ---------------------------------------------------------------------------
# Source 1: Mapillary v4 (recursive bbox subdivision if saturated at 2000)
# ---------------------------------------------------------------------------

def fetch_mapillary_bbox(
    bbox: tuple[float, float, float, float],
    token: str,
    min_year: int,
    depth: int = 0,
) -> list[dict[str, Any]]:
    min_lon, min_lat, max_lon, max_lat = bbox
    url = "https://graph.mapillary.com/images"
    params = {
        "bbox": f"{min_lon:.6f},{min_lat:.6f},{max_lon:.6f},{max_lat:.6f}",
        "fields": (
            "id,computed_geometry,geometry,computed_compass_angle,"
            "compass_angle,captured_at,is_pano,quality_score,"
            "thumb_1024_url,thumb_2048_url,sequence"
        ),
        "start_captured_at": f"{min_year}-01-01T00:00:00Z",
        "limit": 2000,
    }
    resp = SESSION.get(url, params=params, headers={"Authorization": f"OAuth {token}"}, timeout=30)
    resp.raise_for_status()
    rows = resp.json().get("data", [])

    # Subdivide into 2x2 tiles if we hit the 2000-item ceiling
    if len(rows) >= 1995 and depth < 2:
        mid_lon = (min_lon + max_lon) * 0.5
        mid_lat = (min_lat + max_lat) * 0.5
        sub_boxes = [
            (min_lon, min_lat, mid_lon, mid_lat),
            (mid_lon, min_lat, max_lon, mid_lat),
            (min_lon, mid_lat, mid_lon, max_lat),
            (mid_lon, mid_lat, max_lon, max_lat),
        ]
        merged: dict[str, dict[str, Any]] = {}
        for sb in sub_boxes:
            for item in fetch_mapillary_bbox(sb, token, min_year, depth + 1):
                merged[item["frame_id"]] = item
        return list(merged.values())

    out: list[dict[str, Any]] = []
    for r in rows:
        geom = r.get("computed_geometry") or r.get("geometry") or {}
        coords = geom.get("coordinates")
        img_url = r.get("thumb_2048_url") or r.get("thumb_1024_url")
        if not coords or not img_url:
            continue
        hdg = r.get("computed_compass_angle")
        if hdg is None:
            hdg = r.get("compass_angle", 0.0)
        ts_ms = r.get("captured_at")
        year = int(1970 + (ts_ms / 1000.0) / 31557600.0) if isinstance(ts_ms, (int, float)) else min_year
        out.append({
            "frame_id": f"mly_{r['id']}",
            "source": "mapillary",
            "lat": float(coords[1]),
            "lon": float(coords[0]),
            "heading_deg": round(float(hdg or 0.0) % 360.0, 1),
            "year": year,
            "is_pano": bool(r.get("is_pano", False)),
            "quality_score": float(r.get("quality_score") or 0.6),
            "sequence_id": str(r.get("sequence", "")),
            "image_url": img_url,
        })
    return out


# ---------------------------------------------------------------------------
# Source 2: KartaView API 2.0 (Keyless)
# ---------------------------------------------------------------------------

def fetch_kartaview(lat: float, lon: float, radius_m: float, min_year: int, max_pages: int = 8) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for page in range(1, max_pages + 1):
        params = {
            "lat": f"{lat:.6f}",
            "lng": f"{lon:.6f}",
            "radius": int(radius_m),
            "itemsPerPage": 200,
            "page": page,
        }
        try:
            resp = SESSION.get("https://api.openstreetcam.org/2.0/photo/", params=params, timeout=25)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:
            print(f"[WARN] KartaView page {page} failed: {exc}")
            break

        items = payload.get("result", {}).get("data", [])
        if not items:
            break
        for it in items:
            pid = str(it.get("id", ""))
            if not pid or pid in seen:
                continue
            seen.add(pid)
            img_url = it.get("fileurlProc") or it.get("fileurlLTh") or it.get("fileurlTh")
            if not img_url:
                continue
            shot = str(it.get("shotDate") or "")
            year = int(shot[:4]) if len(shot) >= 4 and shot[:4].isdigit() else min_year
            if year < min_year:
                continue
            out.append({
                "frame_id": f"kv_{pid}",
                "source": "kartaview",
                "lat": float(it.get("lat", lat)),
                "lon": float(it.get("lng", lon)),
                "heading_deg": round(float(it.get("heading") or 0.0) % 360.0, 1),
                "year": year,
                "is_pano": str(it.get("projection", "")).upper() == "EQUIRECTANGULAR",
                "quality_score": 0.55,
                "sequence_id": str(it.get("sequenceId", "")),
                "image_url": img_url,
            })
        if len(items) < 200:
            break
    return out


# ---------------------------------------------------------------------------
# Source 3: Panoramax STAC API (Keyless)
# ---------------------------------------------------------------------------

def fetch_panoramax(bbox: tuple[float, float, float, float], min_year: int, max_pages: int = 6) -> list[dict[str, Any]]:
    min_lon, min_lat, max_lon, max_lat = bbox
    next_url: str | None = "https://api.panoramax.xyz/api/search"
    params: dict[str, Any] | None = {
        "bbox": f"{min_lon:.6f},{min_lat:.6f},{max_lon:.6f},{max_lat:.6f}",
        "limit": 500,
    }
    out: list[dict[str, Any]] = []
    seen: set[str] = set()

    for _ in range(max_pages):
        if not next_url:
            break
        try:
            resp = SESSION.get(next_url, params=params, timeout=25)
            resp.raise_for_status()
            fc = resp.json()
        except Exception as exc:
            print(f"[WARN] Panoramax query failed: {exc}")
            break
        params = None  # subsequent next links already embed query params

        for feat in fc.get("features", []):
            fid = str(feat.get("id", ""))
            if not fid or fid in seen:
                continue
            seen.add(fid)
            coords = (feat.get("geometry") or {}).get("coordinates")
            props = feat.get("properties") or {}
            assets = feat.get("assets") or {}
            img_url = (assets.get("sd") or assets.get("hd") or assets.get("thumb") or {}).get("href")
            if not coords or not img_url:
                continue
            dt = str(props.get("datetime") or "")
            year = int(dt[:4]) if len(dt) >= 4 and dt[:4].isdigit() else min_year
            if year < min_year:
                continue
            hdg = props.get("view:azimuth", 0.0)
            fov = (props.get("pers:interior_orientation") or {}).get("field_of_view", 90)
            out.append({
                "frame_id": f"pmx_{fid[:12]}",
                "source": "panoramax",
                "lat": float(coords[1]),
                "lon": float(coords[0]),
                "heading_deg": round(float(hdg or 0.0) % 360.0, 1),
                "year": year,
                "is_pano": float(fov or 90) >= 300.0,
                "quality_score": 0.65,
                "sequence_id": str(feat.get("collection", "")),
                "image_url": img_url,
            })

        next_url = next((lk["href"] for lk in fc.get("links", []) if lk.get("rel") == "next"), None)
    return out


# ---------------------------------------------------------------------------
# Spatial Deduplication & Labeled 3x3 Contact Sheets for Google AI Studio
# ---------------------------------------------------------------------------

def select_representative_frames(
    frames: list[dict[str, Any]],
    center_lat: float,
    center_lon: float,
    grid_m: float,
    max_frames: int,
) -> list[dict[str, Any]]:
    buckets: dict[tuple[int, int, int], dict[str, Any]] = {}
    cos_lat = max(math.cos(math.radians(center_lat)), 0.1)

    for fr in frames:
        dx = (fr["lon"] - center_lon) * 111320.0 * cos_lat
        dy = (fr["lat"] - center_lat) * 111320.0
        gx = int(math.floor(dx / grid_m))
        gy = int(math.floor(dy / grid_m))
        quad = int(((fr["heading_deg"] + 45.0) % 360.0) // 90.0)  # 0=N,1=E,2=S,3=W
        fr["local_xy_m"] = [round(dx, 2), round(dy, 2)]
        fr["dist_from_center_m"] = round(math.hypot(dx, dy), 1)
        key = (gx, gy, quad)

        score = (fr["year"] * 10.0) + (fr["quality_score"] * 5.0) + (1.5 if not fr["is_pano"] else 0.0)
        prev = buckets.get(key)
        if prev is None or score > prev["_rank_score"]:
            fr["_rank_score"] = score
            buckets[key] = fr

    selected = sorted(buckets.values(), key=lambda x: (x["dist_from_center_m"], -x["_rank_score"]))
    for s in selected:
        s.pop("_rank_score", None)
    return selected[:max_frames]


def download_frame(fr: dict[str, Any], frames_dir: Path) -> Path | None:
    out_path = frames_dir / f"{fr['frame_id']}.jpg"
    if out_path.exists() and out_path.stat().st_size > 2000:
        return out_path
    try:
        r = SESSION.get(fr["image_url"], timeout=25)
        r.raise_for_status()
        out_path.write_bytes(r.content)
        return out_path
    except Exception:
        return None


def build_studio_contact_sheets(
    frames: list[dict[str, Any]],
    frames_dir: Path,
    batches_dir: Path,
    slot_id: str,
    per_sheet: int = 9,
) -> list[str]:
    batches_dir.mkdir(parents=True, exist_ok=True)
    tw, th = 640, 400
    label_h = 28
    pad = 8
    header_h = 36
    cols, rows = 3, 3
    sheet_paths: list[str] = []

    valid = [f for f in frames if (frames_dir / f"{f['frame_id']}.jpg").exists()]
    for b_idx in range(0, len(valid), per_sheet):
        chunk = valid[b_idx : b_idx + per_sheet]
        sheet_num = (b_idx // per_sheet) + 1
        canvas_w = cols * tw + (cols + 1) * pad
        canvas_h = header_h + rows * (th + label_h + pad) + pad
        canvas = Image.new("RGB", (canvas_w, canvas_h), (16, 20, 26))
        draw = ImageDraw.Draw(canvas)
        draw.text(
            (12, 10),
            f"{slot_id.upper()} GEO-PINNED STREET COVERAGE — BATCH {sheet_num:02d} ({len(chunk)} FRAMES)",
            fill=(235, 242, 250),
        )

        for idx, fr in enumerate(chunk):
            r, c = divmod(idx, cols)
            x0 = pad + c * (tw + pad)
            y0 = header_h + r * (th + label_h + pad)
            try:
                im = Image.open(frames_dir / f"{fr['frame_id']}.jpg").convert("RGB")
                # Center-crop equirectangular panos slightly so street horizon stays crisp
                if fr["is_pano"] and im.width >= im.height * 1.8:
                    cw = int(im.width * 0.55)
                    ch = int(im.height * 0.65)
                    left = (im.width - cw) // 2
                    top = int(im.height * 0.22)
                    im = im.crop((left, top, left + cw, top + ch))
                im = im.resize((tw, th), Image.Resampling.LANCZOS)
                canvas.paste(im, (x0, y0))
            except Exception:
                continue

            draw.rectangle([x0, y0 + th, x0 + tw, y0 + th + label_h], fill=(24, 30, 38))
            tag = (
                f"{fr['frame_id']} | ({fr['lat']:.5f},{fr['lon']:.5f}) | "
                f"XY=({fr['local_xy_m'][0]:.0f},{fr['local_xy_m'][1]:.0f}) | "
                f"HDG={fr['heading_deg']:.0f}deg | {fr['year']}"
            )
            draw.text((x0 + 8, y0 + th + 7), tag, fill=(225, 235, 245))

        out_file = batches_dir / f"batch_{sheet_num:02d}.jpg"
        canvas.save(out_file, quality=90)
        sheet_paths.append(str(out_file))
    return sheet_paths


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(description="Harvest geo-pinned street coverage for AI Studio extraction")
    parser.add_argument("--slot", required=True, help="Slot ID (e.g. bx_rpt)")
    parser.add_argument("--repo-root", default=".")
    parser.add_argument("--lat", type=float, default=None)
    parser.add_argument("--lon", type=float, default=None)
    parser.add_argument("--radius", type=float, default=260.0, help="Search radius in meters")
    parser.add_argument("--min-year", type=int, default=2021)
    parser.add_argument("--grid-m", type=float, default=12.0, help="Deduplication grid size in meters")
    parser.add_argument("--max-selected", type=int, default=90, help="Max deduplicated frames to download & pack")
    args = parser.parse_args()

    repo_root = Path(args.repo_root).resolve()
    lat, lon = (args.lat, args.lon) if (args.lat is not None and args.lon is not None) else resolve_slot_latlon(repo_root, args.slot)
    bbox = make_bbox(lat, lon, args.radius)

    out_dir = repo_root / "refs" / "mlo_ground_truth" / args.slot / "street_coverage"
    frames_dir = out_dir / "frames"
    batches_dir = out_dir / "studio_batches"
    frames_dir.mkdir(parents=True, exist_ok=True)

    all_frames: list[dict[str, Any]] = []
    token = load_dotenv_token(repo_root)
    if token:
        print(f"[1/3] Querying Mapillary v4 ({args.radius:.0f}m radius)...")
        mly = fetch_mapillary_bbox(bbox, token, args.min_year)
        print(f"      -> {len(mly)} Mapillary frames")
        all_frames.extend(mly)
    else:
        print("[1/3] Skipping Mapillary (set MAPILLARY_TOKEN in env or .env to include Mapillary v4)")

    print("[2/3] Querying KartaView 2.0 (keyless)...")
    kv = fetch_kartaview(lat, lon, args.radius, args.min_year)
    print(f"      -> {len(kv)} KartaView frames")
    all_frames.extend(kv)

    print("[3/3] Querying Panoramax STAC (keyless)...")
    pmx = fetch_panoramax(bbox, args.min_year)
    print(f"      -> {len(pmx)} Panoramax frames")
    all_frames.extend(pmx)

    # Filter strictly within circular radius
    all_frames = [f for f in all_frames if haversine_m(lat, lon, f["lat"], f["lon"]) <= args.radius]
    (out_dir / "all_frames_raw.json").write_text(json.dumps(all_frames, indent=2), encoding="utf-8")

    selected = select_representative_frames(all_frames, lat, lon, args.grid_m, args.max_selected)
    print(f"\nHarvested {len(all_frames)} raw geo-pinned frames -> selected {len(selected)} non-redundant viewpoints.")

    with ThreadPoolExecutor(max_workers=12) as pool:
        futs = [pool.submit(download_frame, fr, frames_dir) for fr in selected]
        ok = sum(1 for fut in as_completed(futs) if fut.result() is not None)
    print(f"Downloaded {ok}/{len(selected)} frames into {frames_dir}")

    sheets = build_studio_contact_sheets(selected, frames_dir, batches_dir, args.slot)
    index_data = {
        "slot_id": args.slot,
        "center_lat": lat,
        "center_lon": lon,
        "radius_m": args.radius,
        "raw_frames_count": len(all_frames),
        "selected_frames_count": len(selected),
        "studio_contact_sheets": sheets,
        "selected_frames": selected,
    }
    (out_dir / "coverage_index.json").write_text(json.dumps(index_data, indent=2), encoding="utf-8")
    print(f"Created {len(sheets)} Google AI Studio contact sheets in {batches_dir}")


if __name__ == "__main__":
    main()