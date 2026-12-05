"""Cache all citywide NYC + NJ Phase 2 engineering datasets (zero hardcoding):

  1. OSM Transport Topology (roads, rails, bridges, tunnels, signals, crossings) for all 6 landmasses
     -> D:\\nyc-map-build\\cache\\phase2_infra\\osm_transport\\osm_transport_<lm>.json
  2. NYC Planimetrics 2022 Bridge Elevation Points (9uxf-ng6q, FEAT_CODE = 300020)
     -> D:\\nyc-map-build\\cache\\phase2_infra\\nyc_bridge_elev_points.json + nyc_bridge_elev_layout.npz
  3. NYC Planimetrics 2022 Transportation Structures (r9cu-9r7b)
     -> D:\\nyc-map-build\\cache\\phase2_infra\\nyc_transport_structures.json
  4. FHWA National Bridge Inventory (NJ bridges)
     -> D:\\nyc-map-build\\cache\\phase2_infra\\nj_nbi_bridges.json
"""
from __future__ import annotations

import json
import pickle
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

REPO = Path(r"C:\Users\Joshua\nyc-map")
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.gis import phase1_terrain_compiler as C1
from src.gis import phase1_terrain_sources as S
from src.gis import phase2_transport_graph as TG

OUT_DIR = Path(r"D:\nyc-map-build\cache\phase2_infra")
US_FT = 1200.0 / 3937.0


def _http_json(url: str, timeout: int = 120, retries: int = 5) -> dict | list:
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "rome-atlas-phase2/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            last_err = exc
            if attempt + 1 < retries:
                time.sleep(min(25, 4 * (attempt + 1)))
    raise RuntimeError(f"HTTP fetch failed after {retries} retries ({url[:80]}...): {last_err}")


def cache_all_osm_landmasses(world: dict, log=print) -> dict:
    from shapely.affinity import translate
    from shapely.ops import unary_union

    by_lm: dict[str, list] = {}
    for p in world["pieces"]:
        by_lm.setdefault(p["lm"], []).append(p)

    stats = {}
    for lm, ps in sorted(by_lm.items()):
        reals = unary_union([translate(p["geom"], -p["off"][0], -p["off"][1]) for p in ps])
        b = reals.bounds
        lon, lat = S.utm_to_ll(np.array([b[0], b[2]]), np.array([b[1], b[3]]))
        bb = (float(lon.min()) - 0.003, float(lat.min()) - 0.003, float(lon.max()) + 0.003, float(lat.max()) + 0.003)
        try:
            doc = TG.fetch_landmass_osm_transport(lm, bb, log=log)
            stats[lm] = len(doc.get("elements", []))
            log(f"  OSM {lm}: {stats[lm]} elements cached")
        except Exception as exc:
            stats[lm] = f"ERROR: {exc}"
            log(f"  OSM {lm} FAILED: {exc}")
    return stats


def cache_nyc_bridge_elev_points(world: dict, log=print) -> dict:
    """Fetch NYC Planimetrics 2022 Bridge Elevation Points (feat_code=300020) and project into layout NPZ."""
    raw_path = OUT_DIR / "nyc_bridge_elev_points.json"
    npz_path = OUT_DIR / "nyc_bridge_elev_layout.npz"

    rows: list[dict] = []
    if raw_path.is_file() and raw_path.stat().st_size > 1000:
        rows = json.loads(raw_path.read_text(encoding="utf-8"))
        log(f"  NYC bridge elev points (cached): {len(rows)} rows")
    else:
        offset = 0
        limit = 10000
        base = "https://data.cityofnewyork.us/resource/9uxf-ng6q.json"
        while True:
            qs = urllib.parse.urlencode({
                "$select": "the_geom,elevation,feat_code,sub_code",
                "$where": "feat_code=300020",
                "$limit": limit,
                "$offset": offset,
            })
            batch = _http_json(f"{base}?{qs}", timeout=120)
            if not batch:
                break
            rows.extend(batch)
            log(f"    fetched NYC 300020 bridge elev batch offset={offset}: +{len(batch)} (total {len(rows)})")
            if len(batch) < limit:
                break
            offset += limit
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_text(json.dumps(rows), encoding="utf-8")

    if not rows:
        return {"raw_rows": 0, "layout_points": 0}

    lons, lats, zs = [], [], []
    for r in rows:
        g = r.get("the_geom") or {}
        coords = g.get("coordinates")
        ev = r.get("elevation")
        if coords and len(coords) >= 2 and ev is not None:
            try:
                lons.append(float(coords[0]))
                lats.append(float(coords[1]))
                zs.append(float(ev) * US_FT)  # NYC Planimetrics elevations are NAVD88 feet -> metres
            except (TypeError, ValueError):
                pass

    if not lons:
        return {"raw_rows": len(rows), "layout_points": 0}

    ux, uy = S.ll_to_utm(np.asarray(lons, dtype=np.float64), np.asarray(lats, dtype=np.float64))
    z_arr = np.asarray(zs, dtype=np.float64)

    from shapely.geometry import Point

    out_xy, out_z = [], []
    for p in world["pieces"]:
        if p["lm"] not in S.NYC_LANDMASSES:
            continue
        ox, oy = float(p["off"][0]), float(p["off"][1])
        pgeom = p["geom"].buffer(25.0)
        pb = pgeom.bounds
        rx0, ry0, rx1, ry1 = pb[0] - ox, pb[1] - oy, pb[2] - ox, pb[3] - oy
        m = (ux >= rx0) & (ux <= rx1) & (uy >= ry0) & (uy <= ry1)
        if not m.any():
            continue
        for x, y, z in zip(ux[m] + ox, uy[m] + oy, z_arr[m]):
            if pgeom.contains(Point(float(x), float(y))):
                out_xy.append((float(x), float(y)))
                out_z.append(float(z))

    xy_np = np.asarray(out_xy, dtype=np.float64) if out_xy else np.zeros((0, 2), dtype=np.float64)
    z_np = np.asarray(out_z, dtype=np.float64) if out_z else np.zeros((0,), dtype=np.float64)
    np.savez(npz_path, xy=xy_np, z=z_np)
    log(f"  NYC bridge elev projected into layout: {len(xy_np)} points -> {npz_path.name}")
    return {"raw_rows": len(rows), "layout_points": int(len(xy_np))}


def cache_nyc_transport_structures(log=print) -> dict:
    """Fetch NYC Planimetrics 2022 Transportation Structures (r9cu-9r7b) polygons."""
    raw_path = OUT_DIR / "nyc_transport_structures.geojson"
    if raw_path.is_file() and raw_path.stat().st_size > 1000:
        d = json.loads(raw_path.read_text(encoding="utf-8"))
        n = len(d.get("features", []))
        log(f"  NYC transport structures (cached): {n} features")
        return {"features": n}

    features = []
    offset = 0
    limit = 20000
    base = "https://data.cityofnewyork.us/resource/r9cu-9r7b.geojson"
    while True:
        qs = urllib.parse.urlencode({"$limit": limit, "$offset": offset})
        batch = _http_json(f"{base}?{qs}", timeout=120)
        feats = batch.get("features", []) if isinstance(batch, dict) else []
        if not feats:
            break
        features.extend(feats)
        log(f"    fetched NYC transport structures offset={offset}: +{len(feats)} (total {len(features)})")
        if len(feats) < limit:
            break
        offset += limit
    raw_path.write_text(json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf-8")
    return {"features": len(features)}


def cache_nj_nbi_bridges(log=print) -> dict:
    """Fetch FHWA NBI New Jersey bridges (ArcGIS public FeatureServer / FHWA JSON)."""
    raw_path = OUT_DIR / "nj_nbi_bridges.geojson"
    if raw_path.is_file() and raw_path.stat().st_size > 1000:
        d = json.loads(raw_path.read_text(encoding="utf-8"))
        n = len(d.get("features", []))
        log(f"  NJ NBI bridges (cached): {n} features")
        return {"features": n}

    # Query FHWA / USDOT BTS National Bridge Inventory FeatureServer filtered to Hudson + Bergen NJ bbox
    url = (
        "https://services.arcgis.com/xOi1kZaI0eWDREZv/arcgis/rest/services/NTAD_National_Bridge_Inventory/FeatureServer/0/query?"
        + urllib.parse.urlencode({
            "where": "STATE_CODE_001='34'",
            "geometry": "-74.16,40.63,-73.93,40.92",
            "geometryType": "esriGeometryEnvelope",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "STRUCTURE_NUMBER_008,FACILITY_CARRIED_007,FEATURES_DESC_006A,STRUCTURE_LEN_MT_049,ROADWAY_WIDTH_MT_051,DECK_WIDTH_MT_052,MIN_VERT_CLR_010,VERT_CLR_UND_054B,TRAFFIC_LANES_ON_028A,TRAFFIC_LANES_UND_028B",
            "outSR": "4326",
            "f": "geojson",
            "resultRecordCount": "2000",
        })
    )
    try:
        doc = _http_json(url, timeout=120)
        feats = doc.get("features", []) if isinstance(doc, dict) else []
        raw_path.write_text(json.dumps(doc), encoding="utf-8")
        log(f"  NJ NBI bridges (Hudson/Bergen): {len(feats)} features cached")
        return {"features": len(feats)}
    except Exception as exc:
        log(f"  NJ NBI bridges fetch warning: {exc}")
        return {"error": str(exc)}


def main() -> int:
    t0 = time.time()
    log = lambda m: print(f"[{time.time() - t0:6.1f}s] {m}", flush=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(C1.CACHE / "world_geometry.pkl", "rb") as f:
        world = pickle.load(f)

    def _safe(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except Exception as exc:
            log(f"  WARN {fn.__name__}: {exc}")
            return {"error": str(exc)}

    summary = {
        "osm_landmasses": _safe(cache_all_osm_landmasses, world, log=log),
        "nyc_bridge_elev_points": _safe(cache_nyc_bridge_elev_points, world, log=log),
        "nyc_transport_structures": _safe(cache_nyc_transport_structures, log=log),
        "nj_nbi_bridges": _safe(cache_nj_nbi_bridges, log=log),
        "elapsed_s": round(time.time() - t0, 2),
    }
    (OUT_DIR / "engineering_cache_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
