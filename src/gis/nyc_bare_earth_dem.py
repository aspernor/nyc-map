"""Official NYC 1-foot bare-earth DEM acquisition and sampling.

This source is intentionally separate from the legacy Terrarium preview tiles.
The latter are useful for a broad compressed city but cannot certify stairs,
retaining walls, waterfront grades, or a contiguous 1:1 rebuild.  The integer
raster is published by NYC Open Data and represents ground elevation in feet
above sea level.  The downloader only writes to D: and is resumable.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

DEM_ROOT = Path(r"D:\nyc-map-build\raw_data\nyc\dem_1ft")
DEM_ZIP = DEM_ROOT / "NYC_DEM_1ft_Int.zip"
DEM_URL = "https://sa-static-customer-assets-us-east-1-fedramp-prod.s3.amazonaws.com/data.cityofnewyork.us/NYC_DEM_1ft_Int.zip"
METADATA_URL = "https://data.cityofnewyork.us/City-Government/1-foot-Digital-Elevation-Model-DEM-Integer-Raster/7kuu-zah7"
FEET_TO_METRES = 0.3048


def find_raster(root: Path = DEM_ROOT) -> Path | None:
    """Find an extracted GeoTIFF/IMG without guessing its filename."""
    root = Path(root)
    for pattern in ("*.tif", "*.tiff", "*.img"):
        candidates = sorted(root.rglob(pattern), key=lambda path: path.stat().st_size, reverse=True)
        if candidates:
            return candidates[0]
    return None


def dem_preflight(path: Path | None = None) -> dict[str, Any]:
    """Return explicit readiness data; a missing source is never silently replaced."""
    raster = Path(path) if path else find_raster()
    result: dict[str, Any] = {
        "official_metadata": METADATA_URL,
        "download_url": DEM_URL,
        "raster": str(raster) if raster else None,
        "ready": False,
        "units": "feet_above_mean_sea_level",
        "target_units": "metres_above_mean_sea_level",
    }
    if raster is None or not raster.is_file():
        result["reason"] = "official_1ft_bare_earth_raster_not_present"
        return result
    try:
        import rasterio
    except ImportError:
        result["reason"] = "rasterio_not_installed"
        return result
    with rasterio.open(raster) as dataset:
        result.update({
            "ready": True,
            "shape": [dataset.width, dataset.height],
            "crs": str(dataset.crs),
            "resolution": [float(value) for value in dataset.res],
            "nodata": dataset.nodata,
        })
    return result


def download_official_dem(*, root: Path = DEM_ROOT, extract: bool = False) -> Path:
    """Resume the official integer-raster download on D:, optionally extract it.

    Extraction is deliberately opt-in because the archive is several GB.  A
    caller must inspect ``dem_preflight`` before treating a scope as ready.
    """
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    archive = root / DEM_ZIP.name
    cmd = ["curl.exe", "-L", "--fail", "--retry", "3", "--continue-at", "-", "-o", str(archive), DEM_URL]
    completed = subprocess.run(cmd, check=False)
    if completed.returncode != 0:
        raise RuntimeError(f"official DEM download failed with exit code {completed.returncode}")
    if extract:
        shutil.unpack_archive(str(archive), str(root))
    return archive


class NycBareEarthDem:
    """Bilinear source sampler returning metres above mean sea level.

    Rasterio and its CRS support remain optional until an actual high-fidelity
    scope is built, allowing ordinary unit tests and legacy city work to run
    without the heavy geospatial wheel.
    """

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self._dataset: Any | None = None

    def available(self) -> bool:
        return self.path.is_file()

    def _open(self):
        if self._dataset is None:
            try:
                import rasterio
            except ImportError as exc:
                raise RuntimeError("rasterio is required to sample the official 1-foot DEM") from exc
            self._dataset = rasterio.open(self.path)
        return self._dataset

    def elev(self, lat: float, lon: float) -> float | None:
        dataset = self._open()
        try:
            from rasterio.warp import transform

            xs, ys = transform("EPSG:4326", dataset.crs, [float(lon)], [float(lat)])
            value = next(dataset.sample([(xs[0], ys[0])], masked=True))[0]
        except Exception:  # raster sample outside bounds or an invalid source value
            return None
        if getattr(value, "mask", False):
            return None
        value = float(value)
        if dataset.nodata is not None and abs(value - float(dataset.nodata)) < 1e-6:
            return None
        return value * FEET_TO_METRES


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare the official NYC 1-foot bare-earth DEM on D:.")
    parser.add_argument("--root", type=Path, default=DEM_ROOT)
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--extract", action="store_true", help="Extract after download; requires --download.")
    parser.add_argument("--raster", type=Path, help="Inspect a known extracted raster path.")
    args = parser.parse_args()
    if args.extract and not args.download:
        parser.error("--extract requires --download")
    if args.download:
        archive = download_official_dem(root=args.root, extract=args.extract)
        print(json.dumps({"archive": str(archive)}, indent=2))
    print(json.dumps(dem_preflight(args.raster or find_raster(args.root)), indent=2))


if __name__ == "__main__":
    main()
