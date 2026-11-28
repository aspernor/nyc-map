"""Download NYC MapPLUTO lot land-use & building-class points from NYC Open Data (Socrata API)
into D:\\nyc-map-build\\raw_data\\nyc\\pluto_lots.csv.

Used by Phase 0 to classify the 86.4% untagged OpenStreetMap buildings (building=yes)
into accurate residential, commercial, storefront, industrial, and civic archetypes.
"""
from __future__ import annotations

import csv
import json
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path

SOCRATA_CSV_URL = "https://data.cityofnewyork.us/resource/64uk-42ks.csv"
OUT_DIR = Path(r"D:\nyc-map-build\raw_data\nyc")
OUT_CSV = OUT_DIR / "pluto_lots.csv"

# Covers Manhattan, Bronx, Brooklyn, Western Queens, Staten Island North Shore, Coney Island, Rockaways
LAT_MIN, LAT_MAX = 40.540, 40.915
LON_MIN, LON_MAX = -74.175, -73.730
PAGE_SIZE = 50000


def fetch_page(offset: int) -> str:
    where = (
        f"latitude IS NOT NULL AND longitude IS NOT NULL "
        f"AND latitude >= {LAT_MIN} AND latitude <= {LAT_MAX} "
        f"AND longitude >= {LON_MIN} AND longitude <= {LON_MAX}"
    )
    params = urllib.parse.urlencode(
        {
            "$select": "bbl,borough,zipcode,landuse,bldgclass,numfloors,comarea,resarea,latitude,longitude",
            "$where": where,
            "$order": "bbl ASC",
            "$limit": str(PAGE_SIZE),
            "$offset": str(offset),
        }
    )
    url = f"{SOCRATA_CSV_URL}?{params}"
    # Use curl.exe on Windows to avoid Python Microsoft Store SSL cert store quirks
    proc = subprocess.run(
        ["curl.exe", "-sSL", "--retry", "3", "--max-time", "60", url],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        req = urllib.request.Request(url, headers={"User-Agent": "modular-city-compiler/1.0"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.read().decode("utf-8", errors="replace")
    return proc.stdout


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if OUT_CSV.exists() and OUT_CSV.stat().st_size > 5_000_000:
        print(f"PLUTO CSV already cached: {OUT_CSV} ({OUT_CSV.stat().st_size / 1e6:.1f} MB)")
        return 0

    total_rows = 0
    offset = 0
    with OUT_CSV.open("w", encoding="utf-8", newline="") as out_fh:
        while True:
            text = fetch_page(offset)
            lines = [ln for ln in text.splitlines() if ln.strip()]
            if not lines or (offset > 0 and len(lines) <= 1):
                break
            if lines[0].lstrip().startswith("{") and "error" in lines[0].lower():
                raise RuntimeError(f"Socrata error at offset {offset}: {lines[0][:240]}")
            to_write = lines if offset == 0 else lines[1:]
            for ln in to_write:
                out_fh.write(ln + "\n")
            batch_count = len(lines) - 1
            total_rows += max(0, batch_count)
            print(f"Fetched offset={offset} rows={batch_count} total={total_rows}", flush=True)
            if batch_count < PAGE_SIZE:
                break
            offset += PAGE_SIZE

    print(f"Saved {total_rows} PLUTO lots to {OUT_CSV} ({OUT_CSV.stat().st_size / 1e6:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
