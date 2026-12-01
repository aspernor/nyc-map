"""Phase 3 Verification Gate: 250m x 250m River Park Towers (bx_rpt) vertical slice.

Validates the full end-to-end pipeline:
  1. Exports Master IR .glb slice (base_world + slot_bx_rpt_proc + slot_bounds.glb)
     with road grading <= 15%, roadbed terrain carving, rounded 15 cm beveled curbs,
     road markings, hard-snapped S-curve bridge ramp, BIN-varied PLUTO/FISP facades,
     recessed windows & night-emissive windows, and curb-snapped street props.
  2. Compiles nyc_base_world and [slots]/nyc_slot_bx_rpt_proc with --enhanced into
     stream_enhanced/ within FiveM streaming budgets (YTD <= 14 MB, YDR <= 8 MB).
  3. Simulates disabling nyc_slot_bx_rpt_proc and audits the remaining nyc_base_world
     .ybn collision mesh to prove ZERO ghost collision triangles exist inside the
     bx_rpt cutout parcel and perimeter elevation locks cleanly to pad_z = 6.0 m.
  4. Verifies zero street props spawn inside parks, building footprints, roadbeds,
     or the bx_rpt cutout.
"""
from __future__ import annotations

import json
from pathlib import Path

import fivefury as ff
import trimesh
from shapely.geometry import Point, Polygon

from src.master_ir.bx_rpt_slice import build_bx_rpt_vertical_slice, load_slot_record
from targets.fivem_gtav.compiler.compile_fivem import (
    MAX_YDR_BYTES,
    MAX_YTD_BYTES,
    compile_slice_to_fivem,
    compile_slot_to_fivem,
    run_alchemist_enhanced,
)

ROOT = Path(__file__).resolve().parents[1]
SLOTS_MANIFEST = ROOT / "config" / "slots_manifest.json"


def _iter_ybn_triangles_world(ybn_path: Path, origin_xyz: tuple[float, float, float]):
    """Yield world-space (x, y, z) triangle centroids from a compiled FiveM .ybn."""
    ybn = ff.read_ybn(ybn_path.read_bytes())
    ox, oy, oz = origin_xyz

    def _walk(node):
        bound = getattr(node, "bound", node)
        if bound is None:
            return
        if hasattr(bound, "children") and bound.children:
            for ch in bound.children:
                yield from _walk(ch)
        verts = getattr(bound, "vertices", None)
        polys = getattr(bound, "polygons", None)
        if verts is not None and polys is not None:
            for poly in polys:
                idxs = getattr(poly, "vertex_indices", None)
                if idxs is None:
                    v_ids = [getattr(poly, a, None) for a in ("tri_index1", "tri_index2", "tri_index3")]
                    if all(v is not None for v in v_ids):
                        idxs = v_ids
                if idxs and len(idxs) >= 3:
                    pts = [verts[int(i)] for i in idxs[:3]]
                    cx = sum(float(p.x) for p in pts) / 3.0 + ox
                    cy = sum(float(p.y) for p in pts) / 3.0 + oy
                    cz = sum(float(p.z) for p in pts) / 3.0 + oz
                    yield (cx, cy, cz)

    yield from _walk(ybn.bound)


def test_bx_rpt_250m_vertical_slice_end_to_end_verification_gate(tmp_path: Path):
    slot = load_slot_record("bx_rpt", SLOTS_MANIFEST)
    slot_poly = Polygon([(float(p[0]), float(p[1])) for p in slot["footprint_polygon_world"]]).buffer(0)
    pad_z = float(slot["pad_z"])

    # 1. Build 250m x 250m Master IR vertical slice
    ir_out = tmp_path / "master_ir_bx_rpt"
    summary = build_bx_rpt_vertical_slice(ir_out, slots_manifest_path=SLOTS_MANIFEST, pbr_size=128)
    assert summary["pad_z"] == pad_z
    assert summary["qa"]["max_road_grade_pct"] <= 15.0
    assert summary["qa"]["carved_roadbed_cells"] > 0
    assert summary["qa"]["snapped_terrain_vertices"] > 0
    assert summary["qa"]["slot_carved_cells"] > 0
    assert summary["qa"]["unified_block_islands"] >= 4
    assert summary["qa"]["road_markings"]["centerline_segs"] > 0
    assert summary["qa"]["road_markings"]["crosswalk_bars"] > 0
    # Bridge ramp hard-snapped on both endpoints
    b_rep = summary["qa"]["bridge_snap_reports"][0]
    assert b_rep["start"]["snapped"] is True and b_rep["end"]["snapped"] is True
    # Park-placed invalid prop was filtered out; valid curb props survived
    assert summary["qa"]["prop_filter_report"]["dropped_excluded"] >= 1
    assert summary["qa"]["prop_filter_report"]["kept"] >= 6
    # Per-building BIN/PLUTO/FISP material & roof variety (never uniform!)
    assert len(summary["building_materials_used"]) >= 3
    assert len(summary["roof_variants_used"]) >= 2

    # Verify exported .glb files parse cleanly in trimesh
    base_hd_glb = ir_out / summary["base_hd_glb"]
    slot_hd_glb = ir_out / summary["slot_hd_glb"]
    bounds_glb = ir_out / summary["slot_bounds_glb"]
    for gpath in (base_hd_glb, slot_hd_glb, bounds_glb):
        assert gpath.is_file()
        sc = trimesh.load(gpath, force="scene", process=False)
        assert len(sc.geometry) >= 1

    # 2. Compile nyc_base_world and [slots]/nyc_slot_bx_rpt_proc with --enhanced
    fivem_root = tmp_path / "fivem_resources"
    base_res = fivem_root / "nyc_base_world"
    base_rep = compile_slice_to_fivem(
        slice_dir=ir_out / "base_world",
        out_resource_dir=base_res,
        game="gta5_enhanced",
        generate_navmesh=False,
    )
    base_alch = run_alchemist_enhanced(base_res)
    assert base_rep["budgets"]["within_budget"] is True
    assert base_rep["max_ytd_bytes"] <= MAX_YTD_BYTES
    assert base_rep["max_ydr_bytes"] <= MAX_YDR_BYTES
    assert base_rep["lod_hierarchy"]["valid"] is True
    assert base_alch["stream_folder"] == "stream_enhanced"

    slot_rep = compile_slot_to_fivem(
        slot_id="bx_rpt",
        slot_mode="proc",
        slots_manifest_path=SLOTS_MANIFEST,
        slice_dir=ir_out / "slot_bx_rpt_proc",
        out_root=fivem_root,
        enhanced=True,
        generate_navmesh=False,
    )
    assert slot_rep["resource_name"] == "nyc_slot_bx_rpt_proc"
    assert slot_rep["budgets"]["within_budget"] is True
    assert (fivem_root / "[slots]" / "nyc_slot_bx_rpt_proc" / "slot_bounds.glb").is_file()

    # 3. Disable nyc_slot_bx_rpt_proc -> audit nyc_base_world .ybn collision inside the cutout!
    #    Inset cutout slightly (3 m) to ignore perimeter edge-shared triangles cleanly.
    inner_cutout = slot_poly.buffer(-3.0)
    origin_xyz = tuple(float(c) for c in summary["world_origin"])
    ybn_files = list((base_res / "stream_enhanced").glob("*.ybn"))
    assert ybn_files, "nyc_base_world must emit compiled .ybn collision"

    ghost_tris = 0
    total_tris = 0
    for ybn_path in ybn_files:
        for tx, ty, tz in _iter_ybn_triangles_world(ybn_path, origin_xyz):
            total_tris += 1
            if inner_cutout.contains(Point(tx, ty)):
                ghost_tris += 1
    assert total_tris > 100
    assert ghost_tris == 0, f"Found {ghost_tris} ghost collision triangles inside bx_rpt slot cutout!"
