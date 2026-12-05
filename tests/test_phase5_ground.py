"""Phase 5: land-cover lawns, tax-lot yards + fences, linear-run resolution, decal exclusion, grass falloff."""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon, box

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "pipeline" / "scripts"))

from src.gis import land_cover as lc  # noqa: E402


def test_mode_downsample_and_canopy_resolution():
    a = np.full((8, 8), lc.IMPERVIOUS, np.uint8)
    a[:4, :4] = lc.GRASS
    assert lc.mode_downsample(a, 4).tolist() == [[lc.GRASS, lc.IMPERVIOUS], [lc.IMPERVIOUS, lc.IMPERVIOUS]]
    g = np.full((5, 9), lc.CANOPY, np.uint8)
    g[:, 0] = lc.GRASS
    g[:, 8] = lc.IMPERVIOUS
    r = lc.resolve_canopy(g, iters=10)
    assert r[2, 1] == lc.GRASS and r[2, 7] == lc.IMPERVIOUS and not (r == lc.CANOPY).any()
    lone = np.full((3, 3), lc.CANOPY, np.uint8)
    assert (lc.resolve_canopy(lone, iters=2) == lc.GRASS).all()  # woodland floor -> lawn


def test_yard_canopy_resolves_to_yard_floor_not_driveway_paving():
    """Backyard canopy next to a driveway: only the overhang strip may become paving (bx_rpt yards were 65% grey)."""
    g = np.full((6, 20), lc.CANOPY, np.uint8)
    g[:, 0] = lc.IMPERVIOUS  # driveway / sidewalk edge, no lawn visible anywhere (leaf-on canopy)
    free = lc.resolve_canopy(g, iters=24)
    assert (free[:, 1:] == lc.IMPERVIOUS).all()  # old behaviour: the whole yard became concrete
    planted = np.zeros_like(g, dtype=bool)
    planted[:, 1:] = True
    yard = lc.resolve_canopy(g, iters=24, planted=planted, paved_reach=2)
    assert (yard[:, 1:3] == lc.IMPERVIOUS).all() and (yard[:, 3:] == lc.GRASS).all()
    # outside the yard mask the nearest-surface rule is unchanged
    assert (lc.resolve_canopy(g, iters=24, planted=np.zeros_like(planted), paved_reach=2) == free).all()


def test_rasterize_nu_matches_polygonize_frame():
    aff = (0.5, 0.0, 0.0, -0.5, 10.0, 20.0)  # 0.5 m cells, origin (10, 20), rows go south
    m = lc._rasterize_nu(box(11.0, 17.0, 12.0, 19.0), aff, (10, 10))
    assert m.sum() == 2 * 4 and m[2:6, 2:4].all()


def test_dev_reload_parses_qa_shot_tables():
    import importlib.util

    spec = importlib.util.spec_from_file_location("dev_reload", REPO / "qa_shots" / "dev_reload.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    lua = (REPO / "qa_resources" / "nyc_p4_qa_cam" / "client.lua").read_text(encoding="utf-8")
    shots = mod.parse_shots(lua)
    assert shots["p4"] and shots["p5"] and all(f.startswith("p5_") for f, *_ in shots["p5"])
    assert "RegisterCommand('p4shot'" in lua


def test_land_cover_ground_projects_into_local_metres(tmp_path):
    import rasterio
    from rasterio.transform import from_origin
    from rasterio.warp import transform as warp

    # 120 ft x 120 ft crop (0.5 ft pixels) in NY State Plane; west half grass, east half impervious
    lon0, lat0 = -73.92, 40.85
    (x0,), (y0,) = warp("EPSG:4326", "EPSG:2263", [lon0], [lat0])
    arr = np.full((240, 240), lc.IMPERVIOUS, np.uint8)
    arr[:, :120] = lc.GRASS
    p = tmp_path / "lc.tif"
    with rasterio.open(p, "w", driver="GTiff", height=240, width=240, count=1, dtype="uint8", crs="EPSG:2263",
                       transform=from_origin(x0 - 60, y0 + 60, 0.5, 0.5)) as dst:
        dst.write(arr, 1)
    g = lc.land_cover_ground(p, lat0, lon0)
    half = (120 * 0.3048) * (60 * 0.3048)  # 36.6 m x 18.3 m
    assert abs(g["lawn"].area - half) / half < 0.05
    c = g["lawn"].centroid
    assert -12.0 < c.x < -6.0 and abs(c.y) < 2.0  # west of the origin, centred north-south
    assert g["source_fractions"]["grass"] == 0.5


def _lot(bbl, x0, y0, x1, y1):
    return {"bbl": bbl, "poly": box(x0, y0, x1, y1)}


def test_lot_classes_split_lawns_and_fences():
    street = box(-50, -10, 50, 0)  # roadbed + sidewalk south of the lots
    lots = [_lot("1", 0, 0, 10, 30), _lot("2", 10, 0, 20, 30), _lot("3", 20, 0, 60, 30)]
    bldgs = [{"ring": [[1, 2], [9, 2], [9, 12], [1, 12]], "bbl": "1", "bldgclass": "A1"},
             {"ring": [[11, 2], [19, 2], [19, 12], [11, 12]], "bbl": "2", "bldgclass": "B2"},
             {"ring": [[22, 2], [58, 2], [58, 25], [22, 25]], "bbl": "3", "bldgclass": "D4"}]
    lots = lc.lot_classes(lots, bldgs)
    assert [x["yard"] for x in lots] == [True, True, False]
    lawn = box(0, 14, 60, 30)
    campus, yard = lc.split_lawns(lawn, lots)
    assert abs(yard.area - 20 * 16) < 1e-6 and abs(campus.area - 40 * 16) < 1e-6
    runs = lc.lot_fence_runs(lots, street_u=street, buildings_u=None)
    pts = [tuple(p) for r in runs for p in r]
    assert pts and all(y >= 5.0 for _, y in pts)  # never along the street front
    # with houses set back 8 m from the street, the front yards stay unfenced
    from shapely.ops import unary_union
    houses = unary_union([box(1, 8, 9, 14), box(11, 8, 19, 14)])
    runs_b = lc.lot_fence_runs(lots, street_u=street, buildings_u=houses)
    assert runs_b and all(y >= 8.4 for r in runs_b for _, y in r)
    assert any(abs(x - 10.0) < 1e-6 for x, _ in pts)  # shared side line between the two yards
    panels = lc.fence_panel_placements(runs)
    assert panels and all(r["socket"] == lc.FENCE_SOCKET == "yard_fence_ny" for r in panels)
    total = sum(LineLen(r) for r in runs)
    assert len(panels) <= total / lc.FENCE_PANEL_M + len(runs)


def LineLen(run):
    return sum(math.dist(run[i], run[i + 1]) for i in range(len(run) - 1))


def test_fence_panel_heading_runs_along_the_line():
    # vanilla chain-link panels pivot at one END: xy_nu is each panel's start, not its centre
    rows = lc.fence_panel_placements([[[0.0, 0.0], [0.0, 9.15]]], panel_m=3.05)
    assert len(rows) == 3 and all(abs(r["xy_nu"][1] - e) < 0.011 for r, e in zip(rows, (0.0, 3.05, 6.10)))
    # local +X (panel length) along +Y: heading_of(+Y)=0, + yaw 90
    assert rows[0]["heading_deg"] == 90.0


def test_voronoi_lot_fallback():
    bldgs = [{"ring": [[0, 0], [5, 0], [5, 5], [0, 5]], "bbl": "a"}, {"ring": [[20, 0], [25, 0], [25, 5], [20, 5]], "bbl": "b"}]
    lots = lc.voronoi_lots(bldgs, box(-10, -10, 40, 20), None)
    assert len(lots) == 2 and all(lt["source"] == "voronoi" for lt in lots)


def test_resolve_linear_runs(tmp_path):
    import ingest_studio_exports as ing

    (tmp_path / "site_barriers.json").write_text(json.dumps({
        "way_barriers": [{"barrier": "fence", "pts": [[0, 0], [20, 0]]}],
        "node_barriers": [{"barrier": "gate", "xy_nu": [50, 50]}]}), encoding="utf-8")
    (tmp_path / "site_compiled_layers.json").write_text(json.dumps({"bike_lanes": [{"pts": [[0, 100], [80, 100]]}]}), encoding="utf-8")
    linear = [
        {"kind": "fence", "line_nu": [[1, 0.5], [19, 0.5]], "source": "a:1"},          # on the OSM fence
        {"kind": "fence", "line_nu": [[0, 40], [12, 40]], "source": "a:2"},            # new
        {"kind": "wall", "line_nu": [[0, 60], [8, 60]], "height_m": 1.6, "source": "a:3"},
        {"kind": "bike_lane", "line_nu": [[0, 103], [70, 103]], "source": "a:4"},
        {"kind": "bike_lane", "line_nu": [[0, 300], [70, 300]], "source": "a:5"},
        {"kind": "gate", "xy_nu": [51, 52], "source": "a:6"},
    ]
    panels, st = ing.resolve_linear_runs(linear, tmp_path)
    res = [lf["resolution"] for lf in linear]
    assert res == ["covered:osm_or_site_fence", "emit:native_chainlink_panels", "emit:masonry_wall_mesh",
                   "covered:dot_bike_lane", "skipped:centerline_without_side_or_width", "covered:osm_gate_node"]
    assert len(panels) == 3 and all(p["z_offset_m"] == ing.FENCE_PANEL_Z_M for p in panels)
    assert st["fence_panels"] == 3


def test_mesh_marking_exclusion_blocks_decals_on_mesh_markings():
    from targets.fivem_gtav.compiler.compile_mlo import mesh_marking_exclusion_nu

    cl = {"bike_lane_surface_tris": [[[0, 0, 0], [10, 0, 0], [10, 2, 0]]],
          "elevation_decks": {"crosswalks": [{"bars": [{"xy": [50, 50], "dir": [1, 0]}]}],
                              "trimmed_centerlines": [[[0, 20], [40, 20]]]}}
    ex = mesh_marking_exclusion_nu(cl)
    assert ex.intersects(box(4, 0.2, 5, 0.5)) and ex.intersects(box(49.5, 49.5, 50.5, 50.5))
    assert ex.intersects(box(10, 19.9, 11, 20.1)) and not ex.intersects(box(60, 60, 61, 61))
    assert mesh_marking_exclusion_nu({}).is_empty


def test_grass_keep_fraction_spreads_the_cap():
    from targets.fivem_gtav.compiler.grass_batches import GrassSettings, grass_keep_fraction

    st = GrassSettings()
    assert grass_keep_fraction(50, st) == 1.0 and grass_keep_fraction(1000, st) == st.falloff_min_keep
    mid = grass_keep_fraction(0.5 * (st.falloff_start_m + st.falloff_end_m), st)
    assert abs(mid - 0.5 * (1.0 + st.falloff_min_keep)) < 1e-9


def test_rings_of_roundtrip():
    rings = lc.rings_of(Polygon([(0, 0), (4, 0), (4, 4), (0, 4)], [[(1, 1), (2, 1), (2, 2)]]))
    assert len(rings) == 1 and len(rings[0]["holes"]) == 1


def test_load_pluto_classes_accepts_rows_wrapper(tmp_path):
    p = tmp_path / "pluto_lots.json"
    p.write_text(json.dumps({"_studio_cache_ver": 2, "rows": [{"bbl": "2028800211.0", "bldgclass": "B2"}]}), encoding="utf-8")
    assert lc.load_pluto_classes(p)["2028800211"]["bldgclass"] == "B2"
    p.write_text(json.dumps([{"bbl": "1", "bldgclass": "A1"}]), encoding="utf-8")
    assert lc.load_pluto_classes(p)["1"]["bldgclass"] == "A1"


# --- Phase 5 polish -------------------------------------------------------------------------------------

def test_smooth_polygons_removes_raster_staircase_and_small_holes():
    from shapely.geometry import Polygon

    # 0.61 m staircase along a diagonal edge + a 2 m^2 patio pixel hole
    step = 0.61
    pts = [(0.0, 0.0), (20.0, 0.0)]
    x, y = 20.0, 0.0
    while x > 0.0:
        y += step
        pts.append((x, y))
        x -= step
        pts.append((x, y))
    stair = Polygon(pts).buffer(0).difference(Polygon([(5, 2), (6.4, 2), (6.4, 3.4), (5, 3.4)]))
    sm = lc.smooth_polygons(stair)
    assert abs(sm.area - stair.area) / stair.area < 0.08  # small 45-deg triangle: its two sharp tips round off
    assert sum(len(p.interiors) for p in getattr(sm, "geoms", [sm])) == 0
    ext = list(sm.geoms[0].exterior.coords) if hasattr(sm, "geoms") else list(sm.exterior.coords)
    # no right-angle stair steps left along the diagonal: every turn is gentle away from the two real corners
    turns = []
    for i in range(1, len(ext) - 1):
        (ax, ay), (bx, by), (cx, cy) = ext[i - 1], ext[i], ext[i + 1]
        t = abs((math.degrees(math.atan2(cy - by, cx - bx) - math.atan2(by - ay, bx - ax)) + 180) % 360 - 180)
        turns.append(t)
    assert sum(1 for t in turns if t > 60.0) <= 3
    assert lc.smooth_polygons(Polygon([(0, 0), (2, 0), (2, 2), (0, 2)])).is_empty  # < 6 m^2 sliver dropped


def test_lot_fences_stay_off_paving_and_drop_hairpin_spurs():
    from shapely.geometry import box

    street = box(-50, -10, 50, 0)
    lots = [{"bbl": "1", "poly": box(0, 0, 10, 30), "yard": True}, {"bbl": "2", "poly": box(10, 0, 20, 30), "yard": True}]
    lawn = box(0, 20, 20, 30)  # only the rear 10 m is lawn; the rest is a paved yard/driveway
    runs = lc.lot_fence_runs(lots, street_u=street, buildings_u=None, lawn_u=lawn)
    assert runs and all(y >= 20.0 - lc.FENCE_LAWN_REACH_M - 1e-6 for r in runs for _, y in r)
    from shapely.geometry import LineString

    pieces = lc._split_hairpins(LineString([(0, 0), (10, 0), (1, 0.5)]), lc.FENCE_SPUR_MAX_TURN_DEG)
    assert len(pieces) == 2


def test_centerline_candidates_drop_offset_copies_and_stubs():
    from targets.fivem_gtav.compiler.compile_mlo import filter_centerline_candidates

    main = [((0.0, 0.0), (10.0, 0.0)), ((10.0, 0.0), (20.0, 0.0)), ((20.0, 0.0), (30.0, 0.0))]
    offset_copy = [((12.0, 0.9), (16.0, 0.9))]  # opposite-curb copy 0.9 m off the line
    stub = [((60.0, 40.0), (63.0, 40.0))]  # isolated 3 m piece
    keep = filter_centerline_candidates(main + offset_copy + stub)
    assert keep == [0, 1, 2]


def test_tier1_trees_keep_clear_of_lamp_poles():
    from targets.fivem_gtav.compiler.compile_mlo import tier1_cross_conflict

    placed = {"streetlight": [(0.0, 0.0)], "hydrant": [(10.0, 0.0)]}
    assert tier1_cross_conflict("tree", 0.65, 0.0, placed) == "streetlight"
    assert tier1_cross_conflict("tree", 3.0, 0.0, placed) is None
    assert tier1_cross_conflict("tree", 10.5, 0.0, placed) == "hydrant"
    assert tier1_cross_conflict("streetlight", 1.0, 0.0, {"tree": [(0.0, 0.0)]}) == "tree"
    assert tier1_cross_conflict("bench", 50.0, 0.0, placed) is None


def test_grass_keeps_clear_of_paving():
    from shapely.geometry import box
    from targets.fivem_gtav.compiler.grass_batches import GrassSettings, plan_grass_batches

    lawn = box(0, 0, 20, 20)
    path = box(9, -1, 11, 21)  # 2 m concrete path crossing the lawn
    specs, st = plan_grass_batches(lawn.difference(path), nu_to_world=lambda x, y: (x, y), ground_z=0.0, paved_nu=path)
    pts = np.vstack([s.positions for s in specs])
    assert st["path_clear_m"] == GrassSettings().path_clear_m
    assert (np.abs(pts[:, 0] - 10.0) >= 1.0 + GrassSettings().path_clear_m - 1e-6).all()


def test_road_marking_paint_is_weathered_off_white():
    sys.path.insert(0, str(REPO / "pipeline" / "scripts"))
    import build_cc0_shared_pbr as b

    rng = np.random.default_rng(0)
    asph = np.clip(0.18 + 0.05 * rng.standard_normal((64, 64, 3)), 0, 1).astype(np.float32)
    nrm = np.full((64, 64, 3), 0.5, np.float32)
    nrm[..., 2] = 1.0
    rgh = np.full((64, 64), 0.8, np.float32)
    a, _, _ = b.build_road_marking_paint(asph, nrm, rgh)
    mean = a.reshape(-1, 3).mean(0) * 255
    assert (np.array([0xC8, 0xC4, 0xBA]) - 6 <= mean).all() and (mean <= np.array([0xD4, 0xD0, 0xC6]) + 6).all()
    assert a.std() > 0.01  # asphalt grain shows through the worn paint


def test_road_markings_material_resolves_to_its_own_texture():
    from targets.fivem_gtav.compiler.compile_fivem import _match_material_textures

    tex = ["ground_asphalt_albedo", "road_markings_albedo", "road_markings_normal"]
    assert _match_material_textures("Road_Markings", tex)[0] == "road_markings_albedo"


def test_yard_paving_material_is_registered_and_distinct_from_sidewalk():
    """Backyard patios/driveways get their own warm aggregate material instead of the street sidewalk slab."""
    import build_cc0_shared_pbr as pbr
    from targets.fivem_gtav.compiler.compile_fivem import MATERIAL_TO_COLLISION_TAG

    rng = np.random.default_rng(0)
    alb = rng.uniform(0.3, 0.6, (64, 64, 3)).astype(np.float32)
    nrm = np.dstack([np.full((64, 64), 0.5), np.full((64, 64), 0.5), np.ones((64, 64))]).astype(np.float32)
    a, n, r = pbr.build_yard_paving(alb, nrm, np.full((64, 64), 0.8, np.float32), px_per_m=16.0)
    mean = a.reshape(-1, 3).mean(axis=0)
    assert np.allclose(mean, pbr.YARD_PAVING_TARGET_RGB, atol=0.01) and mean[0] > mean[2]  # warm, darker than 0.375 sidewalk
    assert MATERIAL_TO_COLLISION_TAG["Ground_YardPaving"] == "collision_ground_concrete"
    src = (REPO / "pipeline" / "scripts" / "build_1to1_slot_slice.py").read_text(encoding="utf-8")
    assert '_get_uni("yard_paving")' in src and '"Ground_YardPaving"' in src



def test_yard_fence_panels_stay_inside_their_run_and_are_low_residential_chainlink():
    """In-game QA: tall 3.4 m panels centred on an end-pivot model overshot each run by half a panel."""
    import json

    prop_map = json.loads((REPO / "targets" / "fivem_gtav" / "prop_map.json").read_text(encoding="utf-8"))
    arch = prop_map["sockets"][lc.FENCE_SOCKET]
    assert arch == "prop_fnclink_01a" and lc.FENCE_SOCKET in prop_map["tier1_sockets"]
    assert prop_map["orientation"]["archetypes"][arch]["front_local"] == "+X"
    run = [[2.0, 1.0], [2.0 + 0.6 * 11.0, 1.0 + 0.8 * 11.0]]  # 11 m diagonal run
    rows = lc.fence_panel_placements([run])
    assert len(rows) == int(11.0 // lc.FENCE_PANEL_M)
    for r in rows:
        h = math.radians(r["heading_deg"])
        far = (r["xy_nu"][0] + math.cos(h) * lc.FENCE_PANEL_M, r["xy_nu"][1] + math.sin(h) * lc.FENCE_PANEL_M)
        for x, y in (r["xy_nu"], far):  # local +X (panel length) maps to (cos h, sin h)
            t = ((x - run[0][0]) * 0.6 + (y - run[0][1]) * 0.8)
            assert -0.02 <= t <= 11.02 and abs((x - run[0][0]) * 0.8 - (y - run[0][1]) * 0.6) < 0.02
