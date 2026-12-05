r"""Rebuild the Project ROME world (same deterministic steps as build_world_atlas.py, no rendering) and pickle the
geometry the 3D terrain compiler needs: landmasses, territory pieces (layout polygon + 1:1 offset), zones (Tier A),
seam avenues, coastal rings, roads by class, crossings.

    python -B pipeline/scripts/export_world_geometry.py [--out D:\nyc-map-build\cache\phase1_terrain\world_geometry.pkl]
"""
from __future__ import annotations

import argparse
import json
import pickle
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.gis import world_atlas as wa  # noqa: E402
from src.gis import world_atlas_fetch as wf  # noqa: E402
from src.gis import world_atlas_seam as ws  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path(r"D:\nyc-map-build\cache\phase1_terrain\world_geometry.pkl"))
    a = ap.parse_args()
    t0 = time.time()

    def log(m):
        print(f"[{time.time() - t0:7.1f}s] {m}", flush=True)

    wf.fetch_all(refresh=False, log=log)
    data = wa.load_atlas_data(refresh=False, log=log)
    spec = wa.load_spec()
    results, _ = wa.build_zones(data, spec, refresh=False, log=log)
    polys = {k: r.polygon for k, r in results.items()}
    lay = ws.build_layout(polys, data, log=log)
    world = ws.compose_world(data, lay, spec=spec, log=log)
    zones = {z: {"layout": lay.zone_layout_poly(z), "offset": tuple(lay.offsets[z]), "landmass": ws.landmass_of(z)}
             for z in lay.zone_polys}
    doc = {"landmasses": world["landmasses"], "island": world["island"], "pieces": world["pieces"],
           "zones": zones, "roads": world["roads"], "road_origin": world["road_origin"],
           "seam_lines": world["seam_lines"], "checks": world["checks"], "real_crs": wa.UTM}
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "wb") as f:
        pickle.dump(doc, f)
    log(f"wrote {a.out}: {len(doc['pieces'])} pieces, {len(zones)} zones, "
        f"land {world['checks']['playable_land_km2']} km2, seams {world['checks']['seam_km']} km, "
        f"ring {world['checks']['coastal_ring_km']} km")
    print(json.dumps({k: world["checks"][k] for k in ("landmass_bounds_m", "land_km2_by_landmass", "territory_pieces")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
