"""Phase 2: Layer 0 sliver hygiene + hero-corridor quarantine."""
from __future__ import annotations

import math
import sys
from pathlib import Path

from shapely import affinity
from shapely.geometry import LineString, Polygon, box
from shapely.ops import unary_union

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.gis.hero_infrastructure import (  # noqa: E402
    QUARANTINED_DECK_KEYS,
    build_corridor_placeholders,
    build_hero_infrastructure_manifest,
    quarantine_elevation_decks,
    quarantined_railway_ids,
)
from src.gis.mesh_hygiene import (  # noqa: E402
    build_crack_seal_underlay,
    clean_ground_polygon,
    quality_triangulate_polygon,
    sanitize_layer0_partition,
    sliver_report,
    triangle_area_and_aspect,
)
from src.gis.road_graph import _legacy_grid_triangulate_polygon, densify_and_triangulate_polygon  # noqa: E402


def _tri_area_sum(tris):
    return sum(triangle_area_and_aspect(t)[0] for t in tris)


def _assert_ccw_and_edges(tris, max_edge):
    for t in tris:
        (x0, y0), (x1, y1), (x2, y2) = t
        assert (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0) > 0.0
        for i in range(3):
            a, b = t[i], t[(i + 1) % 3]
            assert math.hypot(b[0] - a[0], b[1] - a[1]) <= max_edge + 0.01


def test_quality_triangulation_exact_coverage_bounded_edges_and_no_slivers():
    # Rotated (Manhattan-grid-like 29 deg) block with a courtyard hole and an L-shaped notch
    outer = Polygon([(0, 0), (80, 0), (80, 30), (50, 30), (50, 60), (0, 60)], holes=[[(10, 10), (25, 10), (25, 25), (10, 25)]])
    poly = affinity.rotate(outer, 29.0, origin=(0, 0))
    tris = quality_triangulate_polygon(poly, max_edge_m=6.0)
    assert abs(_tri_area_sum(tris) - poly.area) < 1e-3 * poly.area
    _assert_ccw_and_edges(tris, 6.0)
    assert sliver_report(tris)["slivers"] == 0
    # Triangles must stay inside the polygon (never bridge the courtyard hole)
    hole = affinity.rotate(Polygon([(10, 10), (25, 10), (25, 25), (10, 25)]), 29.0, origin=(0, 0)).buffer(-1e-3)
    assert all(Polygon(t).intersection(hole).area < 1e-6 for t in tris)


def test_quality_triangulation_beats_legacy_grid_on_grazing_geometry():
    # A sidewalk ribbon nearly parallel to the legacy grid: the grid clip leaves needle fragments
    ribbon = LineString([(0.0, 3.02), (120.0, 3.31), (180.0, 40.0)]).buffer(1.6, cap_style=2, join_style=2)
    legacy = sliver_report(_legacy_grid_triangulate_polygon(ribbon, max_edge_m=6.0))
    new_tris = densify_and_triangulate_polygon(ribbon, max_edge_m=6.0)
    new = sliver_report(new_tris)
    assert new["slivers"] < legacy["slivers"]
    assert new["max_sliver_aspect"] < 60.0
    assert abs(_tri_area_sum(new_tris) - ribbon.area) < 1e-3 * ribbon.area


def test_clean_ground_polygon_strips_spikes_and_never_drops_a_pad():
    # 20 m pad with a 2 cm wide, 3 m long needle spike and a run of near-duplicate vertices
    pad = Polygon([(0, 0), (20, 0), (20, 10), (10.01, 10), (10.01, 13), (10.0, 13), (10.0, 10.0), (5.0, 10.0), (5.004, 10.003), (0, 10)])
    cleaned = clean_ground_polygon(pad, snap_m=0.08)
    assert cleaned.geom_type == "Polygon"
    assert abs(cleaned.area - 200.0) < 0.5
    assert cleaned.bounds[3] <= 10.01  # spike gone
    # A thin-but-real pad (40 cm wide strip) must survive (only sub-snap necks are removed)
    strip = box(0, 0, 30, 0.4)
    assert abs(clean_ground_polygon(strip, snap_m=0.08).area - strip.area) < 0.05


def test_sanitized_partition_stays_exclusive_and_underlay_seals_cracks():
    # Two layers sharing a jagged boundary (as left by the priority difference chain)
    jag = [(x * 0.5, 10.0 + (0.03 if x % 2 else -0.03)) for x in range(0, 81)]
    road = Polygon([(0, 0), (40, 0)] + list(reversed(jag)))
    walk = Polygon(jag + [(40, 20), (0, 20)])
    bldg = box(15, 14, 25, 20.5)  # untouched higher-priority layer (not in keys) poking into the walk
    layers = {"buildings": bldg, "roadbeds": road, "sidewalks": walk.difference(road).difference(bldg)}
    order = ("buildings", "roadbeds", "sidewalks")
    clean = sanitize_layer0_partition(layers, ("roadbeds", "sidewalks"), order=order, snap_m=0.08)
    assert clean["buildings"] is bldg
    # Strictly exclusive (the geometry linter gate allows < 0.5 m^2 per pair)
    assert clean["roadbeds"].intersection(clean["sidewalks"]).area < 1e-3
    assert clean["sidewalks"].intersection(bldg).area < 1e-3
    # Any crack between the snapped layers is covered by the underlay
    gap = unary_union([road, walk]).difference(unary_union([clean["roadbeds"], clean["sidewalks"]]))
    underlay = build_crack_seal_underlay([road, walk])
    assert gap.difference(underlay).area < 1e-6
    for k in ("roadbeds", "sidewalks"):
        assert sliver_report(quality_triangulate_polygon(clean[k], max_edge_m=6.0))["slivers"] == 0


def _fake_corridor_scene():
    rail_ln = LineString([(0, 50), (200, 50)])
    trench_ln = LineString([(0, 80), (200, 80)])
    bridge_ln = LineString([(100, 30), (100, 100)])
    railways = [
        {"id": "osm_rw_1", "railway": "rail", "name": "Test Line", "layer": 0, "bridge": False, "pts": [[0, 50], [120, 50]]},
        {"id": "osm_rw_1", "railway": "rail", "name": "Test Line", "layer": 0, "bridge": False, "pts": [[120, 50], [200, 50]]},
        {"id": "osm_rw_2", "railway": "platform", "name": "", "layer": 0, "ring": [[20, 56], [60, 56], [60, 60], [20, 60]]},
    ]
    roads = [
        {"id": "osm_w_10", "name": "Test Expressway", "highway": "motorway", "width_m": 20.0, "depressed": True, "pts": [[0, 80], [200, 80]]},
        {"id": "osm_w_11", "name": "Test Avenue", "highway": "residential", "width_m": 9.5, "bridge": True, "layer": 1, "pts": [[100, 30], [100, 100]]},
        {"id": "osm_w_12", "name": "", "highway": "residential", "width_m": 9.5, "pts": [[0, 10], [200, 10]]},
    ]
    rail_geom = rail_ln.buffer(4.2, cap_style=2)
    trench_geom = trench_ln.buffer(10.55, cap_style=2)
    bridge_geom = bridge_ln.buffer(5.9, cap_style=2)
    elev_decks = {
        "bridge_deck_geom": bridge_geom,
        "grade_bridge_deck_geom": bridge_geom,
        "elevated_bridge_deck_geom": Polygon(),
        "rail_underpass_portals": [{"center_nu": [94.1, 50.0], "dir_nu": [1.0, 0.0], "width_m": 5.8, "clear_height_m": 5.8, "z_base": -1.6}],
    }
    return roads, railways, elev_decks, rail_geom, trench_geom, bridge_geom


def test_hero_manifest_lists_corridors_and_preserves_hand_authored_overrides():
    roads, railways, elev_decks, rail_geom, trench_geom, _ = _fake_corridor_scene()
    kwargs = dict(
        slot_id="t_slot",
        roads=roads,
        railways=railways,
        elev_decks=elev_decks,
        rail_corridor_geom=rail_geom,
        trench_corridor_geom=trench_geom,
        water_geom=Polygon(),
        slot_poly_nu=box(80, 40, 120, 90),
    )
    man = build_hero_infrastructure_manifest(**kwargs)
    ids = {e["id"]: e for e in man["entries"]}
    assert man["counts"] == {"rail_line": 1, "rail_platform": 1, "depressed_roadway": 1, "road_bridge": 1, "rail_underpass_portal": 1}
    rail = ids["rail_line:osm_rw_1"]
    assert rail["status"] == "quarantined" and abs(rail["length_m"] - 200.0) < 0.1 and len(rail["centerlines_nu"]) == 2
    bridge = ids["road_bridge:osm_w_11"]
    assert bridge["grade"] == "grade_overpass" and set(bridge["spans"]) == {"rail_corridor", "depressed_roadway"}
    assert "road_bridge:osm_w_12" not in ids  # plain ground street is not hero infrastructure
    assert quarantined_railway_ids(man) == ["osm_rw_1", "osm_rw_2"]

    # Hand-authored per-slot override survives a procedural regeneration; a released corridor
    # (status changed by hand) is no longer quarantined
    man["entries"][[e["id"] for e in man["entries"]].index("rail_line:osm_rw_1")].update(
        {"status": "hero_ready", "hero_asset": "nyc_hero_rail_cut_01", "notes": "kitbash v2"}
    )
    regen = build_hero_infrastructure_manifest(**kwargs, existing=man)
    r2 = {e["id"]: e for e in regen["entries"]}["rail_line:osm_rw_1"]
    assert (r2["status"], r2["hero_asset"], r2["notes"]) == ("hero_ready", "nyc_hero_rail_cut_01", "kitbash v2")
    assert quarantined_railway_ids(regen) == ["osm_rw_2"]


def test_quarantine_withholds_procedural_decks_and_fills_corridors_flat():
    _, _, _, rail_geom, trench_geom, bridge_geom = _fake_corridor_scene()
    decks = {k: [[0, 0]] * 3 for k in QUARANTINED_DECK_KEYS}
    decks["crosswalks"] = [{"center_nu": [0, 0]}]
    out, removed = quarantine_elevation_decks(decks)
    assert all(out[k] == [] for k in QUARANTINED_DECK_KEYS)
    assert out["crosswalks"] == decks["crosswalks"] and removed["rail_ballast_tris"] == 3

    water = box(90, 60, 110, 75)
    ph = build_corridor_placeholders(rail_corridor_geom=rail_geom, trench_corridor_geom=trench_geom, bridge_deck_geom=bridge_geom, water_geom=water)
    by_kind = {p["kind"]: p for p in ph}
    assert set(by_kind) == {"rail_corridor", "depressed_roadway", "bridge_over_water"}
    for p in ph:
        assert sliver_report(p["tris"])["slivers"] == 0
    assert abs(_tri_area_sum(by_kind["rail_corridor"]["tris"]) - rail_geom.area) < 0.01 * rail_geom.area
    assert by_kind["rail_corridor"]["material"] == "Surface_Rail_Ballast"
    assert abs(_tri_area_sum(by_kind["bridge_over_water"]["tris"]) - bridge_geom.intersection(water).area) < 0.5
