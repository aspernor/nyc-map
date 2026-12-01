"""Phase 1 tests: road spline grading, terrain carving, rounded curbs, bridge S-curve snapping,
3D facades/setbacks/materials, Enhanced PBR specular maps, and the 5 parameterized MLO archetypes."""
from __future__ import annotations

import json
import math
from pathlib import Path

import pytest
import trimesh

from src.gis.ground import carve_roadbed_corridors_and_snap_terrain
from src.gis.road_grading import scurve_bridge_ramp_profile, smooth_road_centerline_spline_z
from src.gis.road_graph import (
    build_unified_street_and_block_islands,
    generate_road_spline_markings,
    snap_and_grade_bridge_and_highway_ramps,
)
from src.master_ir.glb_exporter import export_block_glb
from src.master_ir.mlo_builder import CANONICAL_MLO_ARCHETYPES, build_slot_mlo_ir
from src.master_ir.nyc_architecture import (
    build_parametric_bridge_3d,
    enrich_building_from_nyc_records,
    resolve_building_material_variety,
)
from src.master_ir.pbr_library import generate_pbr_palette

ROOT = Path(__file__).resolve().parents[1]
SLOTS_MANIFEST = ROOT / "config" / "slots_manifest.json"


def test_road_spline_z_smoothing_eliminates_stair_stepping_and_clamps_grade():
    # Jagged stair-stepped elevation profile with steep 35% jumps
    raw_xy = [(0.0, 0.0), (10.0, 0.0), (20.0, 0.0), (30.0, 0.0), (40.0, 0.0), (60.0, 0.0)]
    z_lookup = {0.0: 4.0, 10.0: 7.5, 20.0: 7.5, 30.0: 11.2, 40.0: 11.2, 60.0: 12.0}
    smoothed = smooth_road_centerline_spline_z(
        raw_xy,
        lambda x, y: z_lookup.get(round(x, 1), 8.0),
        samples_per_seg=3,
        max_grade=0.15,
        smoothing_passes=5,
    )
    assert len(smoothed) > len(raw_xy)
    assert smoothed[0] == pytest.approx((0.0, 0.0, 4.0), abs=1e-2)
    assert smoothed[-1] == pytest.approx((60.0, 0.0, 12.0), abs=1e-2)
    max_grade_pct = max(
        abs(smoothed[i + 1][2] - smoothed[i][2])
        / max(1e-6, math.hypot(smoothed[i + 1][0] - smoothed[i][0], smoothed[i + 1][1] - smoothed[i][1]))
        * 100.0
        for i in range(len(smoothed) - 1)
    )
    assert max_grade_pct <= 15.15


def test_carve_roadbed_corridors_eliminates_poke_through_and_snaps_perimeter():
    n = 16
    pts = []
    zs = []
    for b in range(n + 1):
        y = -80.0 + 160.0 * (b / n)
        for a in range(n + 1):
            x = -80.0 + 160.0 * (a / n)
            pts.append((x, y))
            # Deliberately higher terrain ridge crossing right through the roadbed at y=0
            zs.append(8.5 if abs(y) < 12.0 else 5.0)

    road_corridors = [
        {
            "centerline_xyz": [(-80.0, 0.0, 5.0), (80.0, 0.0, 5.0)],
            "road_width_m": 12.0,
            "sidewalk_width_m": 3.0,
        }
    ]
    res = carve_roadbed_corridors_and_snap_terrain(pts, zs, n, road_corridors, curb_height_m=0.15)
    assert res["carved_cell_count"] > 0
    assert res["snapped_vertex_count"] > 0

    # Every cell whose center is inside road_half_width + sidewalk_width (9.0 m) MUST be carved out
    stride = n + 1
    for b in range(n):
        for a in range(n):
            i0 = b * stride + a
            cy = 0.25 * (pts[i0][1] + pts[i0 + 1][1] + pts[i0 + stride][1] + pts[i0 + stride + 1][1])
            if abs(cy) < 9.0:
                assert res["cell_keep_mask"][b * n + a] is False

    # Snapped perimeter vertices on the edge of carved cells must sit flush at 5.0 + 0.15 = 5.15 m
    snapped_near_edge = [
        res["snapped_zs"][i]
        for i, (_, vy) in enumerate(pts)
        if 8.0 <= abs(vy) <= 10.5
    ]
    assert snapped_near_edge
    assert all(abs(z - 5.15) < 1e-3 for z in snapped_near_edge)


def test_unified_rounded_streets_raised_curbs_and_road_markings():
    bounds = [(-60.0, -60.0), (60.0, -60.0), (60.0, 60.0), (-60.0, 60.0)]
    splines = [
        {"centerline_xy": [(-60.0, 0.0), (60.0, 0.0)], "road_width_m": 12.0},
        {"centerline_xy": [(0.0, -60.0), (0.0, 60.0)], "road_width_m": 12.0},
    ]
    unified = build_unified_street_and_block_islands(
        bounds, splines, lambda x, y: 4.0, curb_height_m=0.15, curb_bevel_m=0.05
    )
    assert unified["island_count"] == 4
    assert unified["unified_road_area_m2"] > 1000.0
    assert len(unified["asphalt"]["indices"]) > 0
    assert len(unified["sidewalk_islands"]["indices"]) > 0
    # Verify sidewalks rise by +0.15 m above asphalt (glTF Y-up)
    asphalt_ys = [p[1] for p in unified["asphalt"]["positions"]]
    sidewalk_ys = [p[1] for p in unified["sidewalk_islands"]["positions"]]
    assert max(sidewalk_ys) - max(asphalt_ys) == pytest.approx(0.15, abs=1e-3)

    markings = generate_road_spline_markings(splines, lambda x, y: 4.0)
    assert markings["centerline_segs"] > 0
    assert markings["lane_dashes"] > 0
    assert markings["crosswalk_bars"] > 0
    assert len(markings["markings_submesh"]["colors"]) == len(markings["markings_submesh"]["positions"])


def test_bridge_and_ramp_snapping_with_scurve_profile_and_parametric_3d():
    prof = scurve_bridge_ramp_profile([(0.0, 0.0), (100.0, 0.0)], start_z=5.0, end_z=11.0, clearance_h=8.0, samples=20)
    assert prof[0] == pytest.approx((0.0, 0.0, 5.0), abs=1e-4)
    assert prof[-1] == pytest.approx((100.0, 0.0, 11.0), abs=1e-4)
    assert max(p[2] for p in prof) > 12.0

    road_nodes = [(0.0, 0.0, 5.5), (120.0, 0.0, 7.2)]
    raw_ramps = [{"n": "Test Ramp", "c": [(4.5, 2.0), (60.0, 0.0), (116.0, -3.0)], "clearance_h": 6.0}]
    graded, reports = snap_and_grade_bridge_and_highway_ramps(raw_ramps, road_nodes, max_snap_m=25.0)
    assert reports[0]["start"]["snapped"] and reports[0]["end"]["snapped"]
    assert graded[0]["deck_profile"][0] == pytest.approx((0.0, 0.0, 5.5), abs=1e-3)
    assert graded[0]["deck_profile"][-1] == pytest.approx((120.0, 0.0, 7.2), abs=1e-3)

    bridge_mesh = build_parametric_bridge_3d(
        [(p[0], p[1]) for p in graded[0]["deck_profile"]],
        start_z=5.5,
        end_z=7.2,
        clearance_h=6.0,
        deck_width_m=12.0,
    )
    assert len(bridge_mesh["deck"]["indices"]) > 0
    assert len(bridge_mesh["rails"]["indices"]) > 0
    assert len(bridge_mesh["structure"]["indices"]) > 0


def test_per_building_pluto_fisp_variety_setbacks_stoops_and_night_windows(tmp_path: Path):
    b1 = enrich_building_from_nyc_records(
        {"id": "b1", "bin": "1001001", "footprint_xy": [[-25, -10], [-10, -10], [-10, 10], [-25, 10]], "base_z": 0.0, "height": 22.0, "family": "tenement"},
        pluto_row={"yearbuilt": 1924, "bldgclass": "D1", "landuse": "02", "numfloors": 6},
        green_roof_row={"gr_area": 140.0},
        fisp_row={"exterior_wall_material": "buff brick"},
    )
    b1["building_parts"] = [
        {"footprint_xy": b1["footprint_xy"], "min_height": 0.0, "height": 14.0},
        {"footprint_xy": [[-22, -7], [-13, -7], [-13, 7], [-22, 7]], "min_height": 14.0, "height": 22.0},
    ]
    b2 = enrich_building_from_nyc_records(
        {"id": "b2", "bin": "1001002", "footprint_xy": [[0, -10], [14, -10], [14, 10], [0, 10]], "base_z": 0.0, "height": 12.0, "family": "brownstone_walkup"},
        pluto_row={"yearbuilt": 1904, "bldgclass": "B2", "landuse": "01", "numfloors": 3},
        fisp_row={"exterior_wall_material": "brownstone"},
    )
    b3 = enrich_building_from_nyc_records(
        {"id": "b3", "bin": "1001003", "footprint_xy": [[20, -8], [32, -8], [32, 8], [20, 8]], "base_z": 0.0, "height": 8.0, "family": "detached"},
        pluto_row={"yearbuilt": 1935, "bldgclass": "A1", "landuse": "01", "numfloors": 2},
        osm_tags={"building:colour": "#c49a74"},
    )

    v1 = resolve_building_material_variety(b1)
    v2 = resolve_building_material_variety(b2)
    v3 = resolve_building_material_variety(b3)
    assert v1["roof_material"] == "RoofSurface_Green"
    assert v3["roof_style"] == "sloped_gable"
    assert v1["wall_rgb"] != v2["wall_rgb"]

    glb_path = tmp_path / "variety_block.glb"
    meta = export_block_glb(
        {
            "block_id": "variety_block",
            "district_id": "bronx",
            "buildings": [b1, b2, b3],
            "arch_details": True,
            "bake_vertex_ao": True,
            "emit_night_windows": True,
        },
        glb_path,
        tmp_path / "variety_block.json",
    )
    assert meta["total_triangles"] > 100
    scene = trimesh.load(glb_path, force="scene", process=False)
    mat_names = {getattr(g.visual.material, "name", "") for g in scene.geometry.values()}
    assert "WallSurface_WindowEmissive" in mat_names
    assert "RoofSurface_Green" in mat_names


def test_pbr_library_emits_enhanced_specular_maps(tmp_path: Path):
    manifest = generate_pbr_palette("northeast_brick_limestone_glass", tmp_path / "pbr", size=128)
    assert "Ground_Asphalt" in manifest["enhanced_specular_materials"]
    assert "Ground_Concrete" in manifest["enhanced_specular_materials"]
    assert (tmp_path / "pbr" / "Ground_Asphalt_specular.png").is_file()
    assert (tmp_path / "pbr" / "Ground_Concrete_specular.png").is_file()


def test_all_five_canonical_mlo_archetypes_build_clean_ip_and_under_16mb(tmp_path: Path):
    slots = json.loads(SLOTS_MANIFEST.read_text(encoding="utf-8"))
    by_arch = {}
    for s in slots:
        by_arch.setdefault(s["archetype"], s)
    assert set(CANONICAL_MLO_ARCHETYPES) <= set(by_arch.keys())

    shared_pbr = tmp_path / "shared_pbr"
    for arch in CANONICAL_MLO_ARCHETYPES:
        slot = by_arch[arch]
        rep = build_slot_mlo_ir(slot, tmp_path / f"mlo_{arch}", shared_pbr_dir=shared_pbr, pbr_size=128)
        assert rep["archetype"] == arch
        assert rep["room_count"] >= 3
        assert rep["portal_count"] >= 2
        assert rep["shared_pbr_bytes"] < 16 * 1024 * 1024
        manifest = json.loads((tmp_path / f"mlo_{arch}" / "mlo_manifest.json").read_text(encoding="utf-8"))
        # Zero vanilla GTA V prop IDs in Layer 2 Master IR
        for sock in manifest["prop_sockets"]:
            assert not str(sock["socket"]).lower().startswith(("prop_", "v_ilev_", "hei_prop_"))
