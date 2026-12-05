r"""Phase 1 step 1: fetch + cache every DEM tile and vector input the citywide terrain compiler needs, then run the
CRS / vertical datum / shoreline audit.

    python -B pipeline/scripts/phase1_fetch_sources.py

Reads  D:\nyc-map-build\cache\phase1_terrain\world_geometry.pkl (export_world_geometry.py)
Writes D:\nyc-map-build\cache\phase1_terrain\{dem_nyc2017,dem_3dep,footprints}\..., sources.pkl
       D:\nyc-map-build\atlas\phase1_terrain\qa\phase1_dem_datum_audit.json
"""
from __future__ import annotations

import json
import pickle
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from shapely import affinity  # noqa: E402
from shapely.geometry import shape  # noqa: E402
from shapely.ops import transform as stf, unary_union  # noqa: E402

from src.gis import phase1_terrain_sources as S  # noqa: E402

AOI_BUFFER_M = 340.0          # seam blend reach: max half-width 160 m + max band shift 160 m + margin
OUT_QA = Path(r"D:\nyc-map-build\atlas\phase1_terrain\qa")


def main() -> int:
    t0 = time.time()

    def log(m):
        print(f"[{time.time() - t0:7.1f}s] {m}", flush=True)

    world = pickle.load(open(S.CACHE / "world_geometry.pkl", "rb"))
    pieces = world["pieces"]
    aois = []
    tiles = []
    for k, p in enumerate(pieces):
        real = affinity.translate(p["geom"], -p["off"][0], -p["off"][1])
        aoi = real.buffer(AOI_BUFFER_M, join_style=2)
        aois.append({"k": k, "lm": p["lm"], "real": real, "aoi": aoi})
        tiles += [("nyc", i, j) for i, j in S.tiles_for_polygon(aoi, "nyc")]
        tiles += [("nj", i, j) for i, j in S.tiles_for_polygon(aoi, "nj")]
    tiles = sorted(set(tiles))
    log(f"{len(pieces)} pieces; {sum(t[0] == 'nyc' for t in tiles)} NYC 2017 tiles + "
        f"{sum(t[0] == 'nj' for t in tiles)} 3DEP tiles")
    paths = S.fetch_tiles(tiles, log=log)
    log("dem tiles cached")

    # footprints (real UTM) per piece: NYC Open Data for NYC landmasses, OSM for NJ
    foot = {}
    for a in aois:
        b = a["real"].buffer(30.0).bounds
        lon, lat = S.utm_to_ll(np.array([b[0], b[2]]), np.array([b[1], b[3]]))
        bll = (round(float(lon.min()), 6), round(float(lat.min()), 6), round(float(lon.max()), 6), round(float(lat.max()), 6))
        tag = f"piece{a['k']:02d}"
        if a["lm"] in S.NYC_LANDMASSES:
            fp = S.fetch_nyc_footprints(tag, bll, log=log)
            polys = S.load_polys_utm(fp)
            src = "NYC Open Data Building Footprints (5zhs-2jue)"
        else:
            fp = S.fetch_osm_footprints(tag, bll, log=log)
            polys = S.load_polys_utm(fp)
            src = "OpenStreetMap building=* (mask only)"
        rb = a["real"].buffer(30.0)
        polys = [g for g in polys if g.intersects(rb)]
        foot[a["k"]] = {"source": src, "polys": polys}
        log(f"  footprints piece {a['k']:02d} {a['lm']}: {len(polys)} ({src.split(' (')[0]})")
    walls = S.load_retaining_walls_utm([a["aoi"].bounds for a in aois])
    log(f"retaining walls in AOIs: {len(walls)}")

    # LION (cached citywide by world_atlas_fetch) -> UTM, keep segments touching any AOI
    aoi_union = unary_union([a["aoi"] for a in aois])
    lion = []
    f_ll = lambda x, y, z=None: tuple(S.ll_to_utm(x, y))  # noqa: E731
    for name in ("lion_roads", "lion_rail"):
        d = json.loads(Path(rf"D:\nyc-map-build\cache\nyc_vectors\{name}.geojson").read_text(encoding="utf-8"))
        b = aoi_union.bounds
        lo, la = S.utm_to_ll(np.array([b[0], b[2]]), np.array([b[1], b[3]]))
        for f in d["features"]:
            g = f.get("geometry")
            if not g:
                continue
            c = g["coordinates"]
            xs = [q[0] for q in (c if g["type"] == "LineString" else [q for part in c for q in part])]
            ys = [q[1] for q in (c if g["type"] == "LineString" else [q for part in c for q in part])]
            if max(xs) < lo.min() or min(xs) > lo.max() or max(ys) < la.min() or min(ys) > la.max():
                continue
            gg = stf(f_ll, shape(g))
            if gg.intersects(aoi_union):
                pr = f["properties"]
                lion.append({"geom": gg, "rw_type": str(pr.get("RW_TYPE", "")).strip(),
                             "feature": str(pr.get("FeatureTyp", "")).strip(), "layer": name,
                             "width_ft": pr.get("StreetWidth_Min"), "street": pr.get("Street")})
    log(f"LION segments in AOIs: {len(lion)}")

    # ------------------------------------------------------------------ datum + shoreline audit
    samplers = {"nyc": S.TileSampler("nyc", {(i, j): p for (s_, i, j), p in paths.items() if s_ == "nyc"}),
                "nj": S.TileSampler("nj", {(i, j): p for (s_, i, j), p in paths.items() if s_ == "nj"})}
    boro = json.loads(Path(r"D:\nyc-map-build\cache\nyc_vectors\borough_boundaries.geojson").read_text(encoding="utf-8"))
    njl = json.loads(Path(r"D:\nyc-map-build\cache\nyc_vectors\nj_land.geojson").read_text(encoding="utf-8"))
    land_real = unary_union([stf(f_ll, shape(f["geometry"])) for f in boro["features"] + njl["features"]
                             if f.get("geometry")]).buffer(0)

    def sample(src, x, y):
        if src == "nyc":
            qm = S.QuadMap(S.utm_to_sp, (x.min() - 10, y.min() - 10, x.max() + 10, y.max() + 10), n=13)
            return samplers["nyc"](*qm(x, y))
        return samplers["nj"](x, y)

    audit = {"sources": {"nyc": {"service": S.NYC_DEM, "crs": "EPSG:2263 (US ft) horizontal, NAVD88 metres vertical",
                                 "pixel": "1 m (3.2808333 US ft)", "tiles": sum(t[0] == "nyc" for t in tiles)},
                         "nj": {"service": S.USGS_3DEP, "crs": "EPSG:32618 horizontal, NAVD88 metres vertical",
                                "pixel": "1 m", "tiles": sum(t[0] == "nj" for t in tiles)}},
             "landmasses": {}}
    by_lm: dict[str, list] = {}
    for a in aois:
        by_lm.setdefault(a["lm"], []).append(a)
    rng = np.random.default_rng(0)
    for lm, al in by_lm.items():
        prim = "nyc" if lm in S.NYC_LANDMASSES else "nj"
        other = "nj" if prim == "nyc" else "nyc"
        reg = unary_union([a["real"].buffer(60.0) for a in al])
        shore = land_real.boundary.intersection(reg)
        pts, nrm = [], []
        for ln in getattr(shore, "geoms", [shore]):
            if ln.length < 4 or ln.geom_type != "LineString":
                continue
            d = np.arange(0, ln.length, 2.0)
            P = np.array([ln.interpolate(t).coords[0] for t in d])
            Q = np.array([ln.interpolate(min(t + 0.5, ln.length)).coords[0] for t in d])
            tvec = Q - P
            tvec /= np.maximum(np.linalg.norm(tvec, axis=1, keepdims=True), 1e-9)
            pts.append(P)
            nrm.append(np.c_[-tvec[:, 1], tvec[:, 0]])
        rec = {"primary_source": prim}
        if pts:
            P, N = np.concatenate(pts), np.concatenate(nrm)
            import shapely
            side = shapely.contains_xy(land_real, P[:, 0] + 3 * N[:, 0], P[:, 1] + 3 * N[:, 1])
            N[~side] *= -1          # N now points inland
            land_pt = P + 5 * N
            water_pt = P - 30 * N
            zs = sample(prim, P[:, 0], P[:, 1])
            zl = sample(prim, land_pt[:, 0], land_pt[:, 1])
            zw = sample(prim, water_pt[:, 0], water_pt[:, 1])
            def st(v):
                v = v[np.isfinite(v)]
                return None if not len(v) else {"n": int(len(v)), "p10": round(float(np.percentile(v, 10)), 3),
                                                "median": round(float(np.median(v)), 3),
                                                "p90": round(float(np.percentile(v, 90)), 3)}
            rec.update({"shoreline_samples": int(len(P)), "shoreline_z_m": st(zs), "land_5m_inland_z_m": st(zl),
                        "water_30m_offshore_z_m": st(zw)})
        # cross-source check on land pixels in this landmass (same units / datum?)
        xs, ys = [], []
        for a in al:
            b = a["real"].bounds
            n = 4000
            x = rng.uniform(b[0], b[2], n)
            y = rng.uniform(b[1], b[3], n)
            import shapely
            m = shapely.contains_xy(a["real"], x, y)
            xs.append(x[m])
            ys.append(y[m])
        x, y = np.concatenate(xs), np.concatenate(ys)
        za, zb = sample(prim, x, y), sample(other, x, y)
        ok = np.isfinite(za) & np.isfinite(zb)
        d = (za - zb)[ok]
        hi = ok & (zb > 5.0)
        ratio = float(np.median(za[hi] / zb[hi])) if hi.sum() > 20 else None
        rec.update({"primary_nodata_fraction_on_land": round(float(1 - np.isfinite(za).mean()), 4),
                    "cross_source_pairs": int(ok.sum()),
                    "primary_minus_other_median_m": round(float(np.median(d)), 3) if len(d) else None,
                    "primary_minus_other_mad_m": round(float(np.median(np.abs(d - np.median(d)))), 3) if len(d) else None,
                    "high_ground_ratio": None if ratio is None else round(ratio, 4)})
        sh = (rec.get("shoreline_z_m") or {}).get("median")
        wat = (rec.get("water_30m_offshore_z_m") or {}).get("median")
        rec["ft_m_bug"] = bool(ratio is not None and abs(ratio - 1) > 0.2)
        rec["shoreline_check_ok"] = bool(sh is not None and -1.5 <= sh <= 3.0 and (wat is None or wat <= 1.0))
        audit["landmasses"][lm] = rec
        log(f"  audit {lm}: {json.dumps(rec)}")
    OUT_QA.mkdir(parents=True, exist_ok=True)
    (OUT_QA / "phase1_dem_datum_audit.json").write_text(json.dumps(audit, indent=1), encoding="utf-8")

    with open(S.CACHE / "sources.pkl", "wb") as f:
        pickle.dump({"tiles": {f"{s_}_{i}_{j}": str(p) for (s_, i, j), p in paths.items()},
                     "footprints": foot, "walls": walls, "lion": lion, "land_real": land_real,
                     "aoi_buffer_m": AOI_BUFFER_M}, f)
    log("wrote sources.pkl + datum audit")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
