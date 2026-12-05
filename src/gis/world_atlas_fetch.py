"""Fetch + cache the citywide vector layers used by the Project ROME world atlas.

Everything comes from official public endpoints:

* NYC DCP ``NYC_Borough_Boundary`` (clipped to shoreline at mean high tide)
* NYC DCP ``LION`` single-line street base map (constructed roadways only,
  plus rail lines for zone snapping)
* NJ Office of GIS (NJOGIS) ``Tran_road`` NG9-1-1 road centerlines for the
  Hudson / Bergen / Arthur Kill waterfront
* NJOGIS ``Municipalities Clipped Coast`` for New Jersey land polygons

Results are cached as GeoJSON (EPSG:4326) under
``D:\\nyc-map-build\\cache\\nyc_vectors`` so the atlas renders offline once
fetched.  Each cache file is written atomically and re-used unless
``--refresh`` is passed.
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

CACHE_DIR = Path(os.environ.get("NYC_VECTOR_CACHE", r"D:\nyc-map-build\cache\nyc_vectors"))
USER_AGENT = "nyc-map-world-atlas/1.0 (public open-data client)"
MAX_WORKERS = 2

DCP_BOROUGHS = "https://services5.arcgis.com/GfwWNkhOj9bNBqoJ/arcgis/rest/services/NYC_Borough_Boundary/FeatureServer/0"
DCP_LION = "https://services5.arcgis.com/GfwWNkhOj9bNBqoJ/arcgis/rest/services/LION/FeatureServer/0"
NJ_ROADS = "https://services2.arcgis.com/XVOqAjTOJ5P6ngMu/ArcGIS/rest/services/Tran_road/FeatureServer/0"
NJ_MUNI_COAST = "https://maps.nj.gov/arcgis/rest/services/Framework/Government_Boundaries/MapServer/8"

# LION: constructed (Status 2) streets / private streets / "C" segments whose
# roadway type is street(1), highway(2), bridge(3), tunnel(4) or ramp(9).
# Roadbed (R), fake (F) and suppressed (S) segment types are dropped so divided
# streets are drawn once from their generic centerline.
LION_ROAD_WHERE = (
    "Status='2' AND FeatureTyp IN ('0','6','C') "
    "AND RW_TYPE IN (' 1',' 2',' 3',' 4',' 9') "
    "AND SegmentTyp NOT IN ('R','F','S')"
)
LION_ROAD_FIELDS = "OBJECTID,Street,FeatureTyp,SegmentTyp,RW_TYPE,NonPed,StreetWidth_Min,Number_Total_Lanes,LBoro"
# LION FeatureTyp 1 = railroad, 8 = subway (open-cut / elevated alignments).
LION_RAIL_WHERE = "FeatureTyp IN ('1','8')"
LION_RAIL_FIELDS = "OBJECTID,Street,FeatureTyp"

# Snap-only LION layer: constructed boardwalks(5), paths(6), step streets(7),
# driveways(8) and alleys(10).  Never drawn as roads; used only so superblocks
# and waterfront strips can be split along *real* LION centerlines instead of
# diagonal cuts when zone polygons are grown.
LION_SNAP_WHERE = "Status='2' AND FeatureTyp IN ('0','6','A','W','C') AND RW_TYPE IN (' 5',' 6',' 7',' 8','10')"
LION_SNAP_FIELDS = "OBJECTID,Street,FeatureTyp,RW_TYPE"

# NJ waterfront window: Bayonne / Elizabeth (Goethals, Outerbridge, Bayonne Br.)
# up through Hudson County to Fort Lee / Englewood Cliffs (GW Bridge).
NJ_BBOX = (-74.27, 40.50, -73.90, 40.93)
NJ_ROAD_WHERE = "ROADCLASS IN ('S1100','S1200','S1400','S1630') AND (STATUSTYP='A' OR STATUSTYP IS NULL)"
NJ_ROAD_FIELDS = "OBJECTID,PRIMENAME,ROADCLASS,COUNTY_L"
NJ_LAND_BBOX = (-74.32, 40.47, -73.88, 40.97)
NJ_LAND_FIELDS = "OBJECTID,MUN,COUNTY,MUN_LABEL"

LAYERS: dict[str, dict[str, Any]] = {
    "borough_boundaries": {"url": DCP_BOROUGHS, "where": "1=1", "fields": "*", "page": 10,
                           "source": "NYC DCP Borough Boundaries (clipped to shoreline)"},
    "lion_roads": {"url": DCP_LION, "where": LION_ROAD_WHERE, "fields": LION_ROAD_FIELDS, "page": 2000,
                   "source": "NYC DCP LION (constructed roadways, highways, bridges, tunnels, ramps)"},
    "lion_rail": {"url": DCP_LION, "where": LION_RAIL_WHERE, "fields": LION_RAIL_FIELDS, "page": 2000,
                  "source": "NYC DCP LION rail + subway alignments"},
    "lion_snap_extra": {"url": DCP_LION, "where": LION_SNAP_WHERE, "fields": LION_SNAP_FIELDS, "page": 2000,
                        "source": "NYC DCP LION constructed paths / driveways / step streets / alleys (zone snapping only)"},
    "nj_roads": {"url": NJ_ROADS, "where": NJ_ROAD_WHERE, "fields": NJ_ROAD_FIELDS, "page": 2000,
                 "bbox": NJ_BBOX, "source": "NJOGIS NG9-1-1 Road Centerlines (Hudson/Bergen/Union/Middlesex waterfront)"},
    "nj_land": {"url": NJ_MUNI_COAST, "where": "1=1", "fields": NJ_LAND_FIELDS, "page": 500,
                "bbox": NJ_LAND_BBOX, "source": "NJOGIS Municipalities Clipped Coast"},
}


def _http_json(url: str, params: dict[str, Any], *, retries: int = 5, timeout: int = 120) -> dict[str, Any]:
    body = urllib.parse.urlencode(params).encode("ascii")
    last: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, data=body, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                doc = json.loads(resp.read().decode("utf-8"))
            if isinstance(doc, dict) and doc.get("error"):
                raise RuntimeError(f"ArcGIS error: {doc['error']}")
            return doc
        except (urllib.error.URLError, TimeoutError, RuntimeError, json.JSONDecodeError) as exc:
            last = exc
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"request failed after {retries} tries: {url}: {last}")


def _base_params(spec: dict[str, Any]) -> dict[str, Any]:
    p: dict[str, Any] = {"where": spec["where"], "f": "json"}
    if "bbox" in spec:
        w, s, e, n = spec["bbox"]
        p.update({"geometry": f"{w},{s},{e},{n}", "geometryType": "esriGeometryEnvelope",
                  "inSR": 4326, "spatialRel": "esriSpatialRelIntersects"})
    return p


def _object_ids(spec: dict[str, Any]) -> list[int]:
    p = _base_params(spec)
    p["returnIdsOnly"] = "true"
    doc = _http_json(spec["url"] + "/query", p)
    return sorted(int(i) for i in (doc.get("objectIds") or []))


def _fetch_chunk(spec: dict[str, Any], ids: list[int]) -> list[dict[str, Any]]:
    p = {"objectIds": ",".join(str(i) for i in ids), "outFields": spec["fields"], "outSR": 4326,
         "returnGeometry": "true", "geometryPrecision": 6, "f": "geojson"}
    doc = _http_json(spec["url"] + "/query", p)
    feats = doc.get("features") or []
    for f in feats:
        f.pop("id", None)
    return feats


def fetch_layer(name: str, *, refresh: bool = False, log=print) -> Path:
    spec = LAYERS[name]
    out = CACHE_DIR / f"{name}.geojson"
    if out.is_file() and not refresh:
        log(f"[cache] {name}: {out}")
        return out
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    ids = _object_ids(spec)
    log(f"[fetch] {name}: {len(ids)} features from {spec['url']}")
    step = int(spec["page"])
    chunks = [ids[i:i + step] for i in range(0, len(ids), step)]
    feats: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        for i, part in enumerate(pool.map(lambda c: _fetch_chunk(spec, c), chunks)):
            feats.extend(part)
            if i % 10 == 0:
                log(f"  {name}: chunk {i + 1}/{len(chunks)} ({len(feats)} feats)")
    doc = {"type": "FeatureCollection", "name": name, "source": spec["source"], "endpoint": spec["url"],
           "where": spec["where"], "bbox_filter": spec.get("bbox"), "fetched_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "features": feats}
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
    tmp.replace(out)
    log(f"[done] {name}: {len(feats)} features -> {out} ({out.stat().st_size / 1e6:.1f} MB)")
    return out


def fetch_all(*, refresh: bool = False, only: list[str] | None = None, log=print) -> dict[str, Path]:
    names = only or list(LAYERS)
    paths = {n: fetch_layer(n, refresh=refresh, log=log) for n in names}
    manifest = {n: {"path": str(p), "source": LAYERS[n]["source"], "endpoint": LAYERS[n]["url"],
                    "where": LAYERS[n]["where"], "bytes": p.stat().st_size} for n, p in paths.items()}
    mpath = CACHE_DIR / "manifest.json"
    old = json.loads(mpath.read_text(encoding="utf-8")) if mpath.is_file() else {}
    old.update(manifest)
    mpath.write_text(json.dumps(old, indent=2), encoding="utf-8")
    return paths


# ---------------------------------------------------------------------------
# small bbox layers (per-zone): MapPLUTO tax lots + building footprints
# ---------------------------------------------------------------------------
DCP_MAPPLUTO = "https://services5.arcgis.com/GfwWNkhOj9bNBqoJ/arcgis/rest/services/MAPPLUTO/FeatureServer/0"
NYC_BUILDINGS = "https://data.cityofnewyork.us/resource/5zhs-2jue.geojson"


def fetch_bbox_lots(tag: str, bbox: tuple[float, float, float, float], *, refresh: bool = False, log=print) -> Path:
    """DCP MapPLUTO tax-lot polygons intersecting a WGS84 bbox (w, s, e, n)."""
    out = CACHE_DIR / "parcels" / f"mappluto_{tag}.geojson"
    if out.is_file() and not refresh:
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    spec = {"url": DCP_MAPPLUTO, "where": "1=1", "fields": "OBJECTID,BBL,Borough,Block,Lot,LandUse,BldgClass,NumBldgs", "bbox": bbox}
    ids = _object_ids(spec)
    feats: list[dict[str, Any]] = []
    for i in range(0, len(ids), 1000):
        feats.extend(_fetch_chunk(spec, ids[i:i + 1000]))
    doc = {"type": "FeatureCollection", "name": f"mappluto_{tag}", "source": "NYC DCP MapPLUTO", "endpoint": DCP_MAPPLUTO,
           "bbox_filter": bbox, "features": feats}
    out.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
    log(f"[done] MapPLUTO {tag}: {len(feats)} lots -> {out}")
    return out


def fetch_bbox_buildings(tag: str, bbox: tuple[float, float, float, float], *, refresh: bool = False, log=print) -> Path:
    """NYC Open Data building footprints (5zhs-2jue) intersecting a WGS84 bbox."""
    out = CACHE_DIR / "parcels" / f"buildings_{tag}.geojson"
    if out.is_file() and not refresh:
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    w, s, e, n = bbox
    feats: list[dict[str, Any]] = []
    offset = 0
    while True:
        q = urllib.parse.urlencode({"$where": f"intersects(the_geom, 'POLYGON(({w} {s}, {e} {s}, {e} {n}, {w} {n}, {w} {s}))')",
                                    "$select": "the_geom,bin,height_roof", "$limit": 5000, "$offset": offset, "$order": "bin"})
        req = urllib.request.Request(f"{NYC_BUILDINGS}?{q}", headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=120) as resp:
            part = json.loads(resp.read().decode("utf-8")).get("features") or []
        feats.extend(part)
        if len(part) < 5000:
            break
        offset += 5000
    doc = {"type": "FeatureCollection", "name": f"buildings_{tag}", "source": "NYC Open Data Building Footprints (5zhs-2jue)",
           "endpoint": NYC_BUILDINGS, "bbox_filter": bbox, "features": feats}
    out.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
    log(f"[done] buildings {tag}: {len(feats)} footprints -> {out}")
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--only", nargs="*", choices=list(LAYERS))
    a = ap.parse_args()
    fetch_all(refresh=a.refresh, only=a.only)


if __name__ == "__main__":
    main()
