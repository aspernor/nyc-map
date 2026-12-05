"""Post-build audit of a compiled slot resource (no game needed).

Checks: walk-in MLO instance vs exterior shell alignment + every walk-in wall opening portal-backed; street trees
vs lamp poles; lot-fence panels on roads/buildings/open paving; grass ymap extents covering every batch;
Road_Markings texture present in the shared TXD; double-yellow decal dedupe stats.

Usage: python -B qa_shots/phase5/audit_slot_build.py [slot_id]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from fivefury import MetaHash, read_ymap  # noqa: E402
from shapely.geometry import Point, Polygon  # noqa: E402
from shapely.ops import unary_union  # noqa: E402

from targets.fivem_gtav.compiler import mlo_openings as mo  # noqa: E402
from targets.fivem_gtav.compiler.compile_mlo import _fit_nu_to_world_transform  # noqa: E402

SLOT = sys.argv[1] if len(sys.argv) > 1 else "bx_rpt"
MLO_ID = f"nyc_slot_{SLOT}_mlo"
RES = REPO / "builds" / "fivem_wave1" / "[slots]" / MLO_ID
STREAM = RES / "stream_enhanced"
MAN_P = REPO / "builds" / SLOT / "master_ir_mlo" / "mlo_manifest.json"
GIS = REPO / "refs" / "mlo_ground_truth" / SLOT / "site_gis"


def main() -> int:
    out: dict = {"slot": SLOT}
    man = json.loads(MAN_P.read_text(encoding="utf-8"))
    sf = json.loads((GIS / "site_features.json").read_text(encoding="utf-8"))
    cl = json.loads((GIS / "site_compiled_layers.json").read_text(encoding="utf-8"))
    rep = json.loads((RES / "slot_build_report.json").read_text(encoding="utf-8"))

    # 1. Walk-in MLO
    inst = read_ymap((STREAM / f"{MLO_ID}_milo_.ymap").read_bytes()).entities[0]
    ext = read_ymap((STREAM / f"{MLO_ID}_ext.ymap").read_bytes())
    shell = next(e for e in ext.entities if int(e.archetype_name) == int(MetaHash.from_value(f"{MLO_ID}_limbo")))
    h_inst = mo.decoded_heading_deg(inst.rotation, mlo_instance=True)
    h_shell = mo.decoded_heading_deg(shell.rotation, mlo_instance=False)
    tris = mo.glb_triangles_mlo_local(MAN_P.parent / man["rooms"][0]["glb"])
    openings = mo.scan_wall_openings(tris, mo.walkin_ring_mlo_local(sf))
    out["walkin"] = {
        "mlo_heading": round(h_inst, 3), "shell_heading": round(h_shell, 3),
        "aligned": abs((h_inst - h_shell + 180) % 360 - 180) < 0.01,
        "exterior_portals": [p["name"] for p in man["portals"] if p.get("exterior")],
        "wall_openings": len(openings), "uncovered_openings": mo.uncovered_openings(openings, man),
        "num_exit_portals": int(inst.num_exit_portals),
    }

    # 2. Props in world -> nu
    tx0, ty0, co, sn, _ = _fit_nu_to_world_transform(cl, man, man.get("exterior_world_position") or man["world_position"],
                                                     float(man.get("exterior_heading_deg", 0.0)))

    def to_nu(x, y):
        dx, dy = x - tx0, y - ty0
        return co * dx + sn * dy, -sn * dx + co * dy

    def h(n):
        return int(MetaHash.from_value(n))

    trees, lamps, fences = [], [], []
    for f in STREAM.glob("*.ymap"):
        for e in read_ymap(f.read_bytes()).entities:
            a = int(e.archetype_name)
            p = to_nu(float(e.position.x), float(e.position.y))
            if a in (h("prop_tree_maple_02"), h("prop_tree_maple_03"), h("prop_tree_eng_oak_01")):
                trees.append(p)
            elif a in (h("prop_streetlight_01"), h("prop_streetlight_01b"), h("prop_streetlight_03"), h("prop_streetlight_05")):
                lamps.append(p)
            elif a == h("prop_fnclink_03a"):
                fences.append(p)
    T, L = np.array(trees), np.array(lamps)
    dmin = np.sqrt(((L[:, None] - T[None]) ** 2).sum(-1)).min(1) if len(T) and len(L) else np.array([])
    out["trees_vs_lamps"] = {"trees": len(T), "lamps": len(L), "lamps_with_tree_lt_2_5m": int((dmin < 2.5).sum())}

    def layer(key):
        ps = []
        for it in (cl.get("layer0_partition_rings") or {}).get(key) or []:
            ext_r = it.get("ext") if isinstance(it, dict) else it
            if ext_r and len(ext_r) >= 3:
                g = Polygon(ext_r, it.get("holes", []) if isinstance(it, dict) else [])
                ps.append(g if g.is_valid else g.buffer(0))
        return unary_union(ps) if ps else Polygon()

    road, bldg = layer("roadbeds"), layer("buildings")
    paved = unary_union([layer(k) for k in ("sidewalks", "plazas_and_parking_lots", "park_footpaths")])
    lawn = layer("grass_parks")
    gn = json.loads((GIS / "ground_native_placements.json").read_text(encoding="utf-8")).get("placements") or []
    lot_pts = [tuple(r["xy_nu"]) for r in gn]
    on_road = sum(1 for p in lot_pts if road.contains(Point(p)))
    in_bldg = sum(1 for p in lot_pts if bldg.buffer(-0.2).contains(Point(p)))
    off_lawn = sum(1 for p in lot_pts if Point(p).distance(lawn) > 2.0 and paved.contains(Point(p)))
    out["lot_fences"] = {"panels": len(lot_pts), "on_roadbed": on_road, "inside_building": in_bldg, "on_open_paving_gt2m_from_lawn": off_lawn,
                         "runs": len((cl.get("ground_cover") or {}).get("lot_fence_runs") or [])}

    # 3. Grass extents
    gy = read_ymap((STREAM / f"{MLO_ID}_grass.ymap").read_bytes())
    bmin = np.min([[b.bounds.minimum.x, b.bounds.minimum.y] for b in gy.instanced_data.grass_instance_list], axis=0)
    bmax = np.max([[b.bounds.maximum.x, b.bounds.maximum.y] for b in gy.instanced_data.grass_instance_list], axis=0)
    emn, emx = gy.entities_extents_min, gy.entities_extents_max
    out["grass"] = {**{k: rep["dressing_qa"]["grass_batches"].get(k) for k in ("batches", "instances", "plantable_area_m2", "path_clear_m")},
                    "extents_cover_batches": bool(emn.x <= bmin[0] + 0.01 and emn.y <= bmin[1] + 0.01 and emx.x >= bmax[0] - 0.01 and emx.y >= bmax[1] - 0.01),
                    "batch_bounds": [bmin.round(1).tolist(), bmax.round(1).tolist()],
                    "entities_extents": [[round(emn.x, 1), round(emn.y, 1)], [round(emx.x, 1), round(emx.y, 1)]]}

    # 4. Shared TXD + decals
    pbr = json.loads((REPO / "builds" / "fivem_wave1" / "[base]" / "nyc_shared_pbr" / "shared_pbr_report.json").read_text(encoding="utf-8"))
    out["shared_pbr"] = {"textures": pbr["texture_count"], "mb": round(pbr["ytd_bytes"] / 1048576, 2),
                         "road_markings": sorted(n for n in pbr["texture_names"] if n.startswith("road_markings"))}
    dq = rep.get("dressing_qa") or {}
    out["decals"] = dq.get("decals") or dq.get("decal_stats")
    out["tier1"] = dq.get("tier1_native_placements")
    print(json.dumps(out, indent=1, default=str))
    ok = (out["walkin"]["aligned"] and not out["walkin"]["uncovered_openings"] and out["walkin"]["wall_openings"] == len(out["walkin"]["exterior_portals"])
          and out["trees_vs_lamps"]["lamps_with_tree_lt_2_5m"] == 0 and out["lot_fences"]["on_roadbed"] == 0
          and out["lot_fences"]["inside_building"] == 0 and out["grass"]["extents_cover_batches"] and out["shared_pbr"]["road_markings"])
    print("AUDIT", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
