r"""Build the Project ROME Option A v6 Liberty-City-sized (~8.5 km^2) 1:1 seam-carved world atlas.

Usage:
    D:\nyc-map-build\.venv\Scripts\python.exe -B pipeline/scripts/build_world_atlas.py [--out D:\nyc-map-build\atlas] [--skip-real]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.gis import world_atlas as wa  # noqa: E402
from src.gis import world_atlas_compress as wc  # noqa: E402
from src.gis import world_atlas_fetch as wf  # noqa: E402
from src.gis import world_atlas_network as wn  # noqa: E402
from src.gis import world_atlas_render as wr  # noqa: E402
from src.gis import world_atlas_seam as ws  # noqa: E402
from src.gis import world_atlas_transit as wt  # noqa: E402

DEFAULT_OUT = Path(r"D:\nyc-map-build\atlas")
MAP1 = "01_nyc_real_gis_gta_map.png"
MAP2_CLEAN = "02_project_rome_liberty_gta_map_clean.png"
MAP3_ZONES = "03_project_rome_liberty_gta_map_zones.png"
MAP4_AERIAL = "04_project_rome_aerial_check.jpg"


def main() -> int:
    ap = argparse.ArgumentParser(description="Project ROME Option A v6 world atlas (2D only)")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--refresh", action="store_true", help="re-download vectors and rebuild projected caches")
    ap.add_argument("--skip-render", action="store_true")
    ap.add_argument("--skip-real", action="store_true", help="skip re-rendering 01_nyc_real_gis_gta_map.png")
    ap.add_argument("--aerial", action="store_true",
                    help="also render 04 aerial check (real orthophoto under every 1:1 area; downloads/caches imagery)")
    a = ap.parse_args()
    out: Path = a.out
    out.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{time.time() - t0:7.1f}s] {msg}", flush=True)

    wf.fetch_all(refresh=a.refresh, log=log)
    data = wa.load_atlas_data(refresh=a.refresh, log=log)
    spec = wa.load_spec()
    results, _faces = wa.build_zones(data, spec, refresh=a.refresh, log=log)
    missing = [z["id"] for z in spec["zones"] if results.get(z["id"]) is None or results[z["id"]].polygon is None]
    if missing:
        raise SystemExit(
            f"zones without polygons: {missing} "
            "(if you switched from an older spec, delete atlas_faces_v2.pkl once and re-run)"
        )
    summary = wa.zone_summary(data, results, spec)
    (out / "world_zones_real.geojson").write_text(json.dumps(wa.zones_geojson(results, spec, summary)), encoding="utf-8")
    log(f"{len(summary)} zones built")

    polys = {k: r.polygon for k, r in results.items()}
    frame = wr.real_frame(data, polys)
    lay = ws.build_layout(polys, data, log=log)  # seam-carved: 1:1 zones + 1:1 real filler
    log(f"layout packed: {lay.stats}")
    if lay.stats.get("inverted_triangles") != 0 or lay.stats.get("fold_fraction") != 0.0:
        raise SystemExit(f"layout is not fold-free: {lay.stats}")

    world = ws.compose_world(data, lay, spec=spec, log=log)
    world["transit"] = wt.build_transit(world, lay, spec, log=log)  # planned rail; moves subway POIs onto platforms
    world["checks"]["transit"] = world["transit"]["checks"]
    checks = world["checks"]
    log(f"world checks: {json.dumps(checks)}")

    layout_doc = {
        "schema": "project_rome_world_layout/6_option_a_v6_seam",
        "units": "metres; zones and filler territories are exact UTM18N + per-zone offset (1:1, 0 deg); silhouette = uniform scale + Manhattan/NJ cross-axis widening + landmass shift",
        "manhattan_widen": lay.stats.get("manhattan_widen"),
        "landmass_shifts_m": lay.stats.get("landmass_shifts_m"),
        "real_crs": wa.UTM,
        "half_extent_m": wc.HALF_EXTENT_M,
        "silhouette_scale": round(lay.silhouette_scale, 6),
        "real_center_utm": [round(v, 2) for v in lay.real_center],
        "stats": dict(lay.stats),
        "world_checks": checks,
        "landmasses": {lm: [lay.clusters[ci] for ci in cis] for lm, cis in lay.landmasses.items()},
        "clusters": lay.clusters,
        "zones": [],
        "pois": world.get("pois") or [],
        "transit": wt.export(world["transit"]),
    }
    by_id = {s["id"]: s for s in summary}
    for z in spec["zones"]:
        zid = z["id"]
        lp = lay.zone_layout_poly(zid)
        ci = lay.cluster_of[zid]
        terr = world["territories"].get(ci)
        layout_doc["zones"].append({
            **by_id[zid],
            "group": z["group"],
            "landmass": ws.landmass_of(zid),
            "map_label": z["map_label"],
            "offset_m": [round(v, 2) for v in lay.offsets[zid]],
            "layout_bounds_m": [round(v, 1) for v in lp.bounds],
            "tier_b_bounds_m": [round(v, 1) for v in terr.bounds] if (terr is not None and not terr.is_empty) else None,
        })
    (out / "world_layout_liberty.json").write_text(json.dumps(layout_doc, indent=1), encoding="utf-8")
    (REPO / "docs" / "world_atlas_layout.json").write_text(json.dumps(layout_doc, indent=1), encoding="utf-8")

    report: dict = {"zones": summary, "pois": world.get("pois") or [], "layout": lay.stats, "world_checks": checks}
    if not a.skip_render:
        if not a.skip_real:
            report["map01"] = wr.render_real(data, spec, polys, out / MAP1, log=log)
            log(f"wrote {out / MAP1}")
        pair = wr.render_liberty_pair(
            data, spec, lay, out / MAP2_CLEAN, out / MAP3_ZONES, world=world, log=log
        )
        report.update(pair)
        log(f"wrote {out / MAP2_CLEAN} and {out / MAP3_ZONES}")
        if a.aerial:
            from src.gis import world_atlas_aerial as wae

            report["map04_aerial"] = wae.render_aerial_check(lay, world, out / MAP4_AERIAL, log=log)
    (out / "atlas_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")

    ha = checks["highway_audit"]
    log(
        f"SUMMARY | extent={checks['landmass_extent_km'][0]}x{checks['landmass_extent_km'][1]} km | "
        f"land={checks['playable_land_km2']} km^2 | overhang={checks['tier_a_overhang_water_m2']} m^2 | "
        f"parks={checks['parks_count']} | POIs={checks['pois']['on_land']}/{checks['pois']['total']} | "
        f"holes={checks['landmass_interior_holes']} | fold={lay.stats['fold_fraction']} | "
        f"connected={checks['network']['zones_connected']}/{checks['network']['zones_total']} | "
        f"bayonne_loop={checks['bayonne_loop']['closed']} | rikers={checks['rikers_island']['bridge_linked']} | "
        f"exp_over_water={ha['synth_expressway_over_water_m']}m | "
        f"overlaps={len(lay.stats['cross_cluster_overlaps'])} | order_flips={len(checks['real_order']['flips'])} | "
        f"unsourced={checks['unsourced_land_km2']} km^2 | seams={checks['seam_km']} km | "
        f"transit={checks['transit']['total_km']} km, {checks['transit']['subway_pois_served']}/"
        f"{checks['transit']['subway_pois_total']} stations"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
