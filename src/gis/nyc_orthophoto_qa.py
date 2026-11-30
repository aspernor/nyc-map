"""Fetch reproducible, official NYC orthophoto reference crops for GIS QA.

The images are *reference evidence only*.  They are deliberately stored under
``D:\\nyc-map-build\\qa_sources`` and are never passed to Master IR or copied to
a FiveM texture dictionary.  This lets an operator or a future classifier
resolve a planimetric ground-surface gap from the City's licensed source rather
than filling it with a plausible-looking generic lawn/asphalt plane.

NYC's published map-tile service licenses these map tiles under CC BY 4.0.  A
machine-readable attribution/URL record is written beside every downloaded
scope; a downstream classifier must carry its semantic decision and confidence
into the source-reliability gate before it can make a renderable surface.
"""
from __future__ import annotations

import argparse
import json
import math
import time
import urllib.request
from pathlib import Path
from typing import Any

from PIL import Image


# The legacy maps.nyc.gov XYZ endpoint now returns a rendered "service moved"
# notice with a 200 status.  Use the official NYC OTI ArcGIS-hosted 2022
# orthophoto cache instead.  Its coordinate order is z/y/x (unlike XYZ).
SERVICE_TEMPLATE = (
    "https://tiles.arcgis.com/tiles/yG5s3afENB5iO9fj/arcgis/rest/services/"
    "NYC_Orthos_2022/MapServer/tile/{z}/{y}/{x}"
)
LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/"
SERVICE_PAGE_URL = "https://maps.nyc.gov/tiles/"
DEFAULT_OUT = Path(r"D:\nyc-map-build\qa_sources\nyc_orthophoto")
DEFAULT_YEAR = 2022
DEFAULT_ZOOM = 20


def _world_pixel(lat: float, lon: float, zoom: int) -> tuple[float, float]:
    """Return Slippy-map pixel coordinates without a GIS runtime dependency."""
    lat = max(-85.05112878, min(85.05112878, float(lat)))
    scale = 256.0 * (2 ** int(zoom))
    x = (float(lon) + 180.0) / 360.0 * scale
    rad = math.radians(lat)
    y = (1.0 - math.asinh(math.tan(rad)) / math.pi) * 0.5 * scale
    return x, y


def _tile_range(bbox_ll: list[float], zoom: int) -> tuple[int, int, int, int]:
    """Return inclusive XYZ tile bounds for [south, west, north, east]."""
    if len(bbox_ll) != 4:
        raise ValueError("bbox_ll must be [south, west, north, east]")
    south, west, north, east = (float(v) for v in bbox_ll)
    if north <= south or east <= west:
        raise ValueError("bbox_ll must have increasing latitude/longitude")
    left, top = _world_pixel(north, west, zoom)
    # A tiny inset avoids fetching one extra tile where a window ends exactly
    # on a tile seam, while preserving the source area itself.
    right, bottom = _world_pixel(south, east, zoom)
    return int(left // 256), int(top // 256), int((right - 1e-6) // 256), int((bottom - 1e-6) // 256)


def _download_tile(path: Path, *, year: int, zoom: int, x: int, y: int) -> None:
    if path.is_file() and path.stat().st_size > 128:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    if int(year) != DEFAULT_YEAR:
        raise ValueError("the verified official ArcGIS QA service currently provides the 2022 NYC orthophoto only")
    url = SERVICE_TEMPLATE.format(z=zoom, x=x, y=y)
    req = urllib.request.Request(url, headers={"User-Agent": "nyc-map-compiler/1.0 source-QA"})
    tmp = path.with_suffix(".tmp")
    try:
        with urllib.request.urlopen(req, timeout=45) as response:
            payload = response.read()
        if len(payload) <= 128:
            raise RuntimeError(f"short orthophoto response for {url}")
        tmp.write_bytes(payload)
        # Verify both that the download is an image and that incomplete HTML
        # error output cannot become a valid cache entry.
        with Image.open(tmp) as image:
            image.verify()
        tmp.replace(path)
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def _crop_window(tile_root: Path, bbox_ll: list[float], *, year: int, zoom: int, out_path: Path) -> dict[str, Any]:
    min_x, min_y, max_x, max_y = _tile_range(bbox_ll, zoom)
    south, west, north, east = (float(v) for v in bbox_ll)
    left, top = _world_pixel(north, west, zoom)
    right, bottom = _world_pixel(south, east, zoom)
    origin_x, origin_y = min_x * 256, min_y * 256
    width, height = max(1, int(math.ceil(right - left))), max(1, int(math.ceil(bottom - top)))
    sheet = Image.new("RGB", ((max_x - min_x + 1) * 256, (max_y - min_y + 1) * 256))
    for ty in range(min_y, max_y + 1):
        for tx in range(min_x, max_x + 1):
            tile_path = tile_root / str(zoom) / str(tx) / f"{ty}.png"
            _download_tile(tile_path, year=year, zoom=zoom, x=tx, y=ty)
            with Image.open(tile_path) as image:
                sheet.paste(image.convert("RGB"), ((tx - min_x) * 256, (ty - min_y) * 256))
            time.sleep(0.02)
    crop = sheet.crop((int(math.floor(left - origin_x)), int(math.floor(top - origin_y)),
                       int(math.floor(left - origin_x)) + width, int(math.floor(top - origin_y)) + height))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    crop.save(out_path, optimize=True)
    return {"file": out_path.name, "bbox_ll": [south, west, north, east], "pixels": [width, height],
            "tiles": [min_x, min_y, max_x, max_y]}


def fetch_scope_orthophotos(windows_path: Path, out_dir: Path = DEFAULT_OUT, *, year: int = DEFAULT_YEAR,
                            zoom: int = DEFAULT_ZOOM) -> dict[str, Any]:
    """Download/crop an official aerial reference for every contiguous source tile."""
    windows = json.loads(Path(windows_path).read_text(encoding="utf-8"))
    if not isinstance(windows, dict) or not windows:
        raise ValueError("windows file must contain contiguous tile-window records")
    out_dir = Path(out_dir)
    tile_root, crops = out_dir / "xyz_cache", out_dir / "tile_crops"
    records: list[dict[str, Any]] = []
    for key, window in sorted(windows.items(), key=lambda pair: int(pair[0])):
        bbox = window.get("bbox_ll")
        if not isinstance(bbox, list):
            raise ValueError(f"tile {key} has no bbox_ll")
        crop = _crop_window(tile_root, bbox, year=int(year), zoom=int(zoom), out_path=crops / f"tile_{int(key)}.jpg")
        crop["tile_id"] = int(key)
        crop["source_rc_m"] = window.get("rc_win")
        records.append(crop)
        print(f"[orthophoto] tile={key} {crop['pixels'][0]}x{crop['pixels'][1]}", flush=True)
    manifest = {
        "schema_version": 1,
        "purpose": "source QA/reference only; never a distributable game texture",
        "provider": "City of New York",
        "license": "CC BY 4.0",
        "license_url": LICENSE_URL,
        "service_page": SERVICE_PAGE_URL,
        "service_template": SERVICE_TEMPLATE,
        "capture_year": int(year),
        "zoom": int(zoom),
        "tiles": records,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch official NYC orthophoto QA crops for a source scope.")
    parser.add_argument("--windows", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--year", type=int, default=DEFAULT_YEAR)
    parser.add_argument("--zoom", type=int, default=DEFAULT_ZOOM)
    args = parser.parse_args()
    result = fetch_scope_orthophotos(args.windows, args.out_dir, year=args.year, zoom=args.zoom)
    print(json.dumps({"out_dir": str(args.out_dir), "tiles": len(result["tiles"]), "purpose": result["purpose"]}))


if __name__ == "__main__":
    main()
