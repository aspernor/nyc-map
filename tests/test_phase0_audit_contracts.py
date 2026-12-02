"""Phase 0 audit & stabilization contract tests.

Verifies:
1. Non-uniform borough compression & cut-region contracts in layout_v6.py & designed_v6.json.
2. config/slots_manifest.json schema completeness (34 slots, 5 canonical MLO archetypes, GPS invariants).
3. East River & Harlem River road bridge endpoints snapped cleanly to real road nodes with zero gaps.
4. Signature and round-trip smoke checks for ground, ground_topology, road_graph, road_grading,
   nyc_architecture, pbr_library, glb_exporter, and Layer 3 prop_map socket coverage.
"""
from __future__ import annotations

import importlib.util
import json
import math
from pathlib import Path

from shapely.geometry import Polygon

from src.gis import ground, ground_topology, road_grading, road_graph
from src.master_ir import glb_exporter, nyc_architecture, pbr_library

REPO = Path(__file__).resolve().parents[1]
CANONICAL_MLO_ARCHETYPES = frozenset({
    "highrise_tower",
    "nycha_6story",
    "cruciform_slab",
    "brownstone_walkup",
    "canarsie_detached",
})
EAST_AND_HARLEM_RIVER_BRIDGES = frozenset({
    "Brooklyn Bridge",
    "Manhattan Bridge",
    "Williamsburg Bridge",
    "Queensboro Bridge",
    "Roosevelt Island Bridge",
    "Robert F. Kennedy Bridge",
    "Third Avenue Bridge",
    "Madison Avenue Bridge",
})


def _load_layout_v6():
    spec = importlib.util.spec_from_file_location(
        "layout_v6_module",
        REPO / "pipeline" / "scripts" / "layout_v6.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_layout_v6_imports_cleanly_and_enforces_non_uniform_compression():
    mod = _load_layout_v6()
    assert mod.CUT_REGIONS == frozenset({"upstate", "rockaways", "city_island"})
    assert mod.STADIUM == set()
    assert math.isclose(mod.BOROUGH_SCALE_TARGETS["manhattan"], 0.25, abs_tol=1e-6)
    assert math.isclose(mod.BOROUGH_SCALE_TARGETS["bronx"], 0.25, abs_tol=1e-6)
    assert math.isclose(mod.BOROUGH_SCALE_TARGETS["brooklyn"], 1.0 / 6.0, abs_tol=1e-6)
    assert math.isclose(mod.BOROUGH_SCALE_TARGETS["queens"], 1.0 / 7.5, abs_tol=1e-6)
    assert mod.is_cut_region_xy(0.0, 3800.0) is True      # Upstate
    assert mod.is_cut_region_xy(3100.0, 1500.0) is True   # City Island
    assert mod.is_cut_region_xy(1600.0, -3800.0) is True  # Rockaways
    assert mod.is_cut_region_xy(0.0, 0.0) is False        # Midtown Manhattan
    # Manhattan stays 1:4 while Queens compresses tighter than Brooklyn
    assert mod.compress_borough_xy(0.0, 0.0) == (0.0, 0.0)
    bk_x, _ = mod.compress_borough_xy(1200.0, -1800.0)
    qn_x, _ = mod.compress_borough_xy(1600.0, 0.0)
    assert bk_x < 1200.0
    assert qn_x < 1600.0


def test_designed_v6_manifest_non_uniform_and_cut_regions():
    d6 = json.loads((REPO / "pipeline" / "work" / "designed_v6.json").read_text(encoding="utf-8"))
    assert d6["schema_version"] == 2
    assert set(d6["cut_regions"]) == {"upstate", "rockaways", "city_island"}
    cp = d6["compression_profile"]
    assert cp["manhattan"]["target_ratio"] == "1:4"
    assert cp["bronx"]["target_ratio"] == "1:4"
    assert cp["brooklyn"]["target_ratio"] == "1:6"
    assert cp["queens"]["target_ratio"] == "1:7.5"
    assert cp["new_jersey"]["turf_slots"] == 0
    assert cp["staten_island"]["mode"] == "compact_north_shore_civilian_ferry"
    assert d6["north_bronx_parkway_cap"]["open_water_north"] is True
    assert d6["stadium"] is None and d6["arena"] is None and d6["lots"] == []
    island_names = {i["n"] for i in d6.get("islands", [])}
    assert "City Island" not in island_names and "Rockaways" not in island_names
    snapped_river = {b["n"] for b in d6.get("snapped_river_bridges", [])}
    assert EAST_AND_HARLEM_RIVER_BRIDGES <= snapped_river


def test_slots_manifest_complete_canonical_and_gps_accurate():
    slots = json.loads((REPO / "config" / "slots_manifest.json").read_text(encoding="utf-8"))
    total_slots = len(slots)
    wave1 = [s for s in slots if s["wave"] == 1]
    wave2 = [s for s in slots if s["wave"] == 2]
    wave1_count, wave2_count = len(wave1), len(wave2)
    assert wave1_count == 18 and wave2_count == 16 and total_slots == 34

    seen_ids: set[str] = set()
    by_centroid: dict[str, tuple[float, float]] = {}
    for slot in slots:
        sid = slot["slot_id"]
        assert sid not in seen_ids
        seen_ids.add(sid)
        assert slot["borough"] not in {"new_jersey", "nj"}
        assert slot["archetype"] in CANONICAL_MLO_ARCHETYPES, f"{sid} has non-canonical archetype {slot['archetype']}"
        poly_pts = slot["footprint_polygon_world"]
        assert isinstance(poly_pts, list) and len(poly_pts) >= 4
        poly = Polygon(poly_pts)
        assert poly.is_valid and poly.area > 500.0
        assert isinstance(slot["pad_z"], (int, float)) and slot["pad_z"] >= 1.0
        entries = slot["curb_entry_points"]
        assert isinstance(entries, list) and len(entries) >= 2
        for ep in entries:
            assert len(ep) == 3 and math.isclose(ep[2], slot["pad_z"], abs_tol=1e-3)
        assert isinstance(slot["streaming_radius_m"], (int, float)) and slot["streaming_radius_m"] >= 120.0
        by_centroid[sid] = (poly.centroid.x, poly.centroid.y)

    # All 5 canonical MLO archetypes are represented across the 34 slots
    assert {s["archetype"] for s in slots} == CANONICAL_MLO_ARCHETYPES

    # GPS-relative spatial invariants
    central_park_y = 769.8
    assert by_centroid["bx_rpt"][0] > by_centroid["mn_sugar_hill"][0]
    assert by_centroid["bx_highbridge"][0] > by_centroid["mn_polo_grounds"][0]
    for harlem_slot in ("mn_sugar_hill", "mn_polo_grounds", "mn_grant", "mn_wagner", "mn_taft"):
        assert by_centroid[harlem_slot][1] > central_park_y


def test_after_preview_road_bridges_snap_cleanly_to_road_nodes():
    base = json.loads((REPO / "preview" / "after" / "city-base.json").read_text(encoding="utf-8"))
    streets = json.loads((REPO / "preview" / "after" / "city-streets.json").read_text(encoding="utf-8"))
    road_nodes = [
        (float(s[i]), float(s[i + 1]))
        for s in streets
        for i in range(1, len(s) - 1, 2)
    ] + [
        (float(r["c"][i]), float(r["c"][i + 1]))
        for r in base
        if r.get("k") == "xway" and isinstance(r.get("c"), list)
        for i in range(0, len(r["c"]) - 1, 2)
    ]
    assert road_nodes

    road_bridges = [r for r in base if r.get("k") == "bridge" and not r.get("r")]
    names = {b["n"] for b in road_bridges}
    assert EAST_AND_HARLEM_RIVER_BRIDGES <= names
    assert "City Island Bridge" not in names and "Marine Parkway Bridge" not in names

    for b in road_bridges:
        c = b["c"]
        p0 = (float(c[0]), float(c[1]))
        p1 = (float(c[-2]), float(c[-1]))
        assert math.hypot(p1[0] - p0[0], p1[1] - p0[1]) > 15.0, f"{b['n']} collapsed during snapping"
        d0 = min(math.hypot(p0[0] - nx, p0[1] - ny) for nx, ny in road_nodes)
        d1 = min(math.hypot(p1[0] - nx, p1[1] - ny) for nx, ny in road_nodes)
        assert d0 <= 0.15, f"{b['n']} start endpoint gap {d0:.2f}m"
        assert d1 <= 0.15, f"{b['n']} end endpoint gap {d1:.2f}m"


def test_phase0_gis_and_master_ir_helper_contracts():
    # 1. ground_topology slot cutout & pad_z lock
    slot_ring = [[10.0, 10.0], [30.0, 10.0], [30.0, 30.0], [10.0, 30.0]]
    slot_rec = {"slot_id": "test_slot", "footprint_polygon_world": slot_ring, "pad_z": 7.5}
    base_features = {
        "road_pavements": [
            {"outer": [[0.0, 0.0], [50.0, 0.0], [50.0, 50.0], [0.0, 50.0]], "holes": []},
        ],
    }
    cut = ground_topology.subtract_slot_cutouts(base_features, [slot_rec])
    cut_polys = [Polygon(rec["outer"], rec.get("holes", [])) for rec in cut["road_pavements"]]
    assert cut_polys and abs(sum(p.area for p in cut_polys) - (2500.0 - 400.0)) < 1e-3
    snapped_verts, locked = ground_topology.snap_boundary_vertices_to_slot_pad_z(
        [(10.0, 15.0, 2.0), (0.0, 0.0, 2.0)],
        [slot_rec],
    )
    assert locked == 1
    assert math.isclose(snapped_verts[0][2], 7.5, abs_tol=1e-6)
    assert math.isclose(snapped_verts[1][2], 2.0, abs_tol=1e-6)

    # 2. road_grading spline & bridge profile helpers
    pts3d = road_grading.grade_spline_profile(
        [(0.0, 0.0, 0.0), (50.0, 0.0, 20.0), (100.0, 0.0, 20.0)],
        max_grade=0.15,
    )
    assert len(pts3d) == 3
    assert abs(pts3d[1][2] - pts3d[0][2]) / 50.0 <= 0.151
    deck_pts = road_grading.smooth_bridge_deck_profile(
        [(0.0, 0.0), (100.0, 0.0), (200.0, 0.0)],
        start_z=4.0,
        end_z=4.0,
        clearance_h=18.0,
    )
    assert math.isclose(deck_pts[0][2], 4.0, abs_tol=1e-3)
    assert math.isclose(deck_pts[-1][2], 4.0, abs_tol=1e-3)
    assert max(p[2] for p in deck_pts) > 15.0

    # 3. road_graph spline sweep & curb prop socket mapping coverage
    swept = road_graph.sweep_road_spline_3d([(0.0, 0.0), (80.0, 0.0)], 12.0, lambda x, y: 3.0)
    assert swept["asphalt"]["indices"] and swept["curb_sidewalk"]["indices"] and len(swept["curb_polylines"]) == 2
    sockets = road_graph.filter_curb_prop_sockets(swept["curb_polylines"], spacing_m=25.0)
    assert sockets
    prop_map = json.loads((REPO / "targets" / "fivem_gtav" / "prop_map.json").read_text(encoding="utf-8"))["sockets"]
    for sock in sockets:
        assert sock["socket"] in prop_map, f"Unmapped Layer 2 socket: {sock['socket']}"

    # 4. nyc_architecture BIN variety + tiered 3D facade + parametric bridge + RAGE vertex colors
    bldg = nyc_architecture.enrich_building_from_nyc_records(
        {"bin": "2014512", "yearbuilt": 1938, "bldgclass": "D1", "height_roof": 24.0, "gr_area": 0.0}
    )
    variety = nyc_architecture.resolve_building_material_variety(bldg)
    assert variety["wall_material"] in glb_exporter.MATERIAL_DEFINITIONS
    assert variety["roof_material"] in glb_exporter.MATERIAL_DEFINITIONS
    for mat in tuple(glb_exporter.MATERIAL_ORDER) + tuple(glb_exporter.LANDSCAPE_MATERIAL_ORDER):
        assert mat in pbr_library._BUILDERS
    bridge_geo = nyc_architecture.build_parametric_bridge_3d(
        [(0.0, 0.0), (60.0, 0.0), (120.0, 0.0)],
        start_z=4.0,
        end_z=4.0,
        clearance_h=14.0,
        deck_width_m=16.0,
    )
    assert bridge_geo["deck"]["indices"] and bridge_geo["rails"]["indices"] and bridge_geo["structure"]["indices"]
    assert len(ground.load_slots_manifest()) == 34
