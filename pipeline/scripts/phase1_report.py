r"""Phase 1 deliverable printout: DEM/datum audit, compiler iteration log, RAGE compile summary, QA scorecard.

    python -B pipeline/scripts/phase1_report.py   -> D:\nyc-map-build\atlas\phase1_terrain\PHASE1_REPORT.md (+ stdout)
"""
from __future__ import annotations

import json
from pathlib import Path

OUT = Path(r"D:\nyc-map-build\atlas\phase1_terrain")
QA = OUT / "qa"
CACHE = Path(r"D:\nyc-map-build\cache\phase1_terrain")


def mb(n):
    return f"{n / 1e6:,.1f} MB"


def main() -> int:
    audit = json.loads((QA / "phase1_dem_datum_audit.json").read_text(encoding="utf-8"))
    cw = json.loads((QA / "phase1_codewalker_report.json").read_text(encoding="utf-8"))
    qa = json.loads((QA / "phase1_terrain_qa_report.json").read_text(encoding="utf-8"))
    comp = json.loads((CACHE / "master" / "compiler_report.json").read_text(encoding="utf-8"))
    itlog = json.loads((QA / "phase1_compiler_iteration_log.json").read_text(encoding="utf-8")) \
        if (QA / "phase1_compiler_iteration_log.json").is_file() else []
    man = json.loads((QA / "atlas_manifest.json").read_text(encoding="utf-8")) if (QA / "atlas_manifest.json").is_file() else {}
    L = ["# Phase 1 report: citywide 3D terrain compiler + blind QA atlas", ""]

    L += ["## 1. DEM sources and datum audit", ""]
    for k, s in audit["sources"].items():
        L.append(f"- **{k.upper()}**: {s['service']} ({s['crs']}, {s['pixel']}, {s['tiles']} tiles)")
    L += ["", "| Landmass | Primary | Shoreline Z median (p10-p90) | 5 m inland | 30 m offshore | primary-other median | "
          "high-ground ratio | ft_m_bug | shoreline ok |", "|---|---|---|---|---|---|---|---|---|"]
    for lm, r in audit["landmasses"].items():
        s = r.get("shoreline_z_m") or {}
        li = r.get("land_5m_inland_z_m") or {}
        w = r.get("water_30m_offshore_z_m") or {}
        L.append(f"| {lm} | {r['primary_source']} | {s.get('median')} ({s.get('p10')}-{s.get('p90')}) | {li.get('median')} | "
                 f"{w.get('median')} | {r.get('primary_minus_other_median_m')} | {r.get('high_ground_ratio')} | "
                 f"{r['ft_m_bug']} | {r['shoreline_check_ok']} |")

    L += ["", "## 2. Compiler iteration log", ""]
    for it in itlog:
        L.append(f"### Iteration {it['iteration']}: {it['title']}")
        for f in it.get("findings", []):
            L.append(f"- Found: {f}")
        for f in it.get("fixes", []):
            L.append(f"- General fix: {f}")
        if it.get("scorecard"):
            L.append("- Result: " + ", ".join(f"{k} {v}" for k, v in it["scorecard"].items()))
        L.append("")
    L.append("No pass is keyed to a neighbourhood, coordinate or probe: every rule is a function of the DEM, the "
             "territory/zone polygons, the shoreline distance fields, LION / Planimetric vectors and footprints.")
    P = comp.get("pieces", [])
    L += ["", f"Pieces: {len(P)}; pit blocks filled {sum(p['pits']['pit_blocks'] for p in P)}, "
          f"ghost cells {sum(p['ghosts_spikes']['ghost_cells'] for p in P)}, spike cells {sum(p['ghosts_spikes']['spike_cells'] for p in P)}, "
          f"hole cells {sum(p['ghosts_spikes']['hole_cells'] for p in P)}; seam pairs {len(comp.get('seams', []))}; "
          f"corridors {comp.get('P5_corridors')}; coast {comp.get('P4_coast')}; breaklines {comp.get('P6_breaklines')}"]

    wfp = QA / "phase1_waterfront_plan.json"
    if wfp.is_file():
        wf = json.loads(wfp.read_text(encoding="utf-8"))
        kinds: dict[str, int] = {}
        for p in wf["piers"]:
            kinds[f"{p['source']}:{p['kind']}"] = kinds.get(f"{p['source']}:{p['kind']}", 0) + 1
        L += ["", "## 2b. Waterfront design", "",
              f"- Edge km by type (from the real land use behind each 25 m of coast): {wf['km_by_type']}",
              f"- Runs: {len(wf['runs'])}; piers: {kinds}",
              "  (outline = real piers already in the land outline; osm = real pier at its real spot; osm_transplant = "
              "a real pier footprint from the same landmass's real waterfront, planted on a map edge of its type)",
              f"- Perimeter road / streets: {wf['roads']}",
              f"- Edge features: {wf.get('features', {})}",
              f"- Rules: {json.dumps(wf['rules'])}",
              f"- Map: `{QA / 'map_waterfront.png'}`"]

    L += ["", "## 3. RAGE compile summary", ""]
    ms = cw["mesh_summary"]
    L += [f"- Sectors: {ms['sectors']} (512 m, ocean-only sectors skipped), RTIN eps {ms['eps_m']} m",
          f"- ydr: {ms['triangles']:,} tris, {ms['welded_vertices']:,} welded vertices ({ms['render_vertices']:,} render "
          f"vertices after material / > 40 deg crease splits), {ms['geometries']} geometries, max {ms['max_geometry_tris']:,} tris "
          f"/ {ms['max_geometry_verts']:,} verts per geometry",
          f"- ybn: {ms['collision_tris']:,} tris, max {ms['max_bvh_child_tris']:,} tris / {ms['max_bvh_child_verts']:,} verts per "
          f"BoundBVH child",
          f"- Materials (faces): {ms['materials']}; AO floor {ms['ao_min']}",
          f"- Gen9 vs Legacy reloaded geometry max diff: {cw['gen9_vs_legacy_max_vertex_diff_m']} m"]
    for t, c in cw["targets"].items():
        L.append(f"- **{t}**: ok={c['ok']}, files {c['files']} (all ok {c['all_files_ok']}), degenerate collision tris "
                 f"{c['degenerate_collision_tris']}, NaN verts {c['nan_vertices']}, max geometry verts {c['max_geometry_vertices']}, "
                 f"BVH children {c['bvh_children']} full leaf coverage {c['bvh_full_leaf_coverage']}, ymap extents ok "
                 f"{c['ymap_extents_ok']}, water.xml {c['water_xml']}, stream {mb(c['stream_bytes_total'])} "
                 f"({', '.join(f'{k} {mb(v)}' for k, v in c['stream_bytes_by_type'].items())})")
    a = qa["accuracy"]
    L += [f"- Accuracy (compiled vs clean DEM): ydr mean {a['ydr_vs_master']['mean_m']} m, p99 {a['ydr_vs_master']['p99_m']} m, "
          f"max {a['ydr_vs_master']['max_m']} m; ybn mean {a['ybn_vs_master']['mean_m']} m, p99 {a['ybn_vs_master']['p99_m']} m",
          f"- Tile borders: max gap ydr {qa['tile_cracks']['max_gap_ydr_m']} m, ybn {qa['tile_cracks']['max_gap_ybn_m']} m over "
          f"{qa['tile_cracks']['edges_checked']} edge checks"]

    L += ["", "## 4. QA scorecard", "", "| Class | Clusters | Compiler failures | Real geology | Violating nodes |",
          "|---|---|---|---|---|"]
    for k, v in qa["scorecard"].items():
        L.append(f"| {k} | {v['clusters']} | {v['compiler_failures']} | {v['real_geology']} | {v['violating_nodes']} |")
    npass = sum(p["status"].startswith("PASS") for p in qa["probes"])
    L += ["", f"Probes: {npass}/{len(qa['probes'])} pass.", "",
          "| Probe | Landmass | XY | Z min-max | Max slope | Road cross-slope | Status |", "|---|---|---|---|---|---|---|"]
    for p in qa["probes"]:
        L.append(f"| {p['id']} | {p['landmass']} | {p['xy']} | {p['z_min_m']}-{p['z_max_m']} | {p['max_slope_deg']} | "
                 f"{p['road_cross_slope_pct']} | {p['status']} |")
    L += ["", "Road stats: " + json.dumps(qa.get("road_stats", {})), "",
          "Paths:", f"- QA report: `{QA / 'phase1_terrain_qa_report.json'}`",
          f"- CodeWalker report: `{QA / 'phase1_codewalker_report.json'}`",
          f"- Datum audit: `{QA / 'phase1_dem_datum_audit.json'}`",
          f"- Atlas: `{man.get('atlas', QA / 'phase1_terrain_qa_atlas.pdf')}`" + (f" + parts {man['parts']}" if man.get("parts") else ""),
          f"- Maps: `{QA / 'map_hillshade.png'}`, `{QA / 'map_slope_crossslope.png'}`, `{QA / 'map_index.png'}`",
          f"- Streams: `{OUT / 'stream'}` (Legacy), `{OUT / 'stream_enhanced'}` (Gen9)"]
    txt = "\n".join(L) + "\n"
    (OUT / "PHASE1_REPORT.md").write_text(txt, encoding="utf-8")
    print(txt)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
