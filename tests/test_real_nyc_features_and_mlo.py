"""Tests for 1:1 NYC Planimetric & OSM block draping, 9 seamless PBR materials, and standalone MLOs."""
from __future__ import annotations

from pathlib import Path

from fivefury import MetaHash, collision_room_ids, read_ybn, read_ymap, read_ymf, read_ytyp
from fivefury.ymf.enums import ManifestFlags
import numpy as np
from PIL import Image
import pytest

from src.master_ir.glb_exporter import LANDSCAPE_MATERIAL_ORDER, export_block_glb
from src.master_ir.mlo_builder import (
    _cruciform_tower_ring,
    build_corner_bodega_mlo_ir,
    build_housing_project_mlo_ir,
    build_public_school_mlo_ir,
)
from src.master_ir.pbr_library import generate_pbr_palette
from targets.fivem_gtav.compiler.compile_mlo import compile_mlo_to_fivem


def test_official_centerline_street_width_is_converted_from_feet_to_metres():
    """A common 40 ft NYC roadbed must not become a 40 m asphalt slab."""
    from src.gis.real_block_features import _centerline_width_m

    assert _centerline_width_m("40") == pytest.approx(12.192)
    assert _centerline_width_m(None) == 7.0
    assert _centerline_width_m("1") == 3.5


def test_matching_pavement_edges_make_a_roadbed_without_a_width_guess():
    from shapely.geometry import LineString, Point
    from src.gis.real_block_features import _roadbed_between_edges

    centre = LineString([(0.0, 0.0), (0.0, 20.0)])
    left = LineString([(-4.0, 0.0), (-4.0, 20.0)])
    # Opposite curb is digitized in the other direction, as it commonly is in
    # the source data.  The construction must choose the low-cost join order.
    right = LineString([(4.0, 20.0), (4.0, 0.0)])
    faces = _roadbed_between_edges(centre, left, right)

    assert len(faces) == 1
    assert faces[0].area == pytest.approx(160.0)
    assert faces[0].contains(Point(0.0, 10.0))


def test_surveyed_tree_requires_a_surveyed_sidewalk_or_lawn_surface():
    """A tree census point alone must not create a prop in a road/void."""
    from shapely.geometry import Point, Polygon
    from src.gis.real_block_features import _tree_point_has_supported_surface

    sidewalk = Polygon([(0, 0), (4, 0), (4, 8), (0, 8)])
    lawn = Polygon([(8, 0), (14, 0), (14, 8), (8, 8)])
    support = sidewalk.union(lawn)
    assert _tree_point_has_supported_surface(Point(2.0, 3.0), support)
    # A normal census/GPS offset remains valid at a curb-tree pit edge.
    assert _tree_point_has_supported_surface(Point(4.5, 3.0), support)
    assert not _tree_point_has_supported_surface(Point(6.0, 3.0), support)


def test_source_jsonl_reader_ignores_non_record_api_text(tmp_path: Path):
    """A failed API object must not crash a later feature-index rebuild."""
    from src.gis.real_block_features import _load_jsonl_rows

    path = tmp_path / "rows.jsonl"
    path.write_text('"message"\n{"feat_code":"3800"}\n', encoding="utf-8")
    assert list(_load_jsonl_rows(path)) == [{"feat_code": "3800"}]


def test_extended_landscape_pbr_maps_seamless(tmp_path: Path):
    res = generate_pbr_palette("northeast_brick_limestone_glass", tmp_path, 128)
    assert "Ground_Parking" in LANDSCAPE_MATERIAL_ORDER
    assert "WaterSurface" in LANDSCAPE_MATERIAL_ORDER
    for mat in LANDSCAPE_MATERIAL_ORDER:
        assert mat in res["materials"]
        for kind in ("albedo", "normal", "orm"):
            img = Image.open(tmp_path / res["materials"][mat][kind])
            assert img.size == (128, 128)
            arr = np.asarray(img, dtype=float)
            for axis in (0, 1):
                wrap = np.abs(np.take(arr, 0, axis=axis) - np.take(arr, -1, axis=axis)).mean()
                interior = np.abs(np.diff(arr, axis=axis)).mean()
                assert wrap <= 1.5 * interior + 2.5, f"{mat}_{kind} axis={axis} seam {wrap:.2f} vs {interior:.2f}"


def test_sloped_real_nyc_features_drape_within_budget(tmp_path: Path):
    # Synthetic 4x4 sloped ground grid + concave courtyard grass/sidewalk/parking/fence
    n = 4
    zs = [round(0.08 * a + 0.05 * b, 3) for b in range(n + 1) for a in range(n + 1)]
    ground_quad = {
        "footprint_xy": [[-70.0, -70.0], [70.0, -70.0], [70.0, 70.0], [-70.0, 70.0]],
        "z": 0.0,
        "uv_origin": [1000.0, 1200.0],
        "grid": {"n": n, "z": zs},
    }
    ring = [[round(x, 2), round(y, 2)] for x, y in _cruciform_tower_ring(4.8, 11.5)]
    spec = {
        "block_id": "wagner_sloped_test_hd",
        "district_id": "manhattan",
        "buildings": [
            {"footprint_xy": ring, "base_z": 0.0, "height": 42.5, "btype": "5"},
        ],
        "ground_quad": ground_quad,
        "arch_details": True,
        "real_features": {
            "road_pavements": [
                {
                    "outer": [[-66.0, 54.0], [66.0, 54.0], [66.0, 66.0], [-66.0, 66.0]],
                    "holes": [],
                }
            ],
            "sidewalks": [
                {
                    "outer": [[-66.0, -66.0], [66.0, -66.0], [66.0, 66.0], [-66.0, 66.0]],
                    "holes": [[[-56.0, -56.0], [56.0, -56.0], [56.0, 56.0], [-56.0, 56.0]]],
                }
            ],
            "parking_lots": [
                {
                    "outer": [[-52.0, -52.0], [-24.0, -52.0], [-24.0, -30.0], [-52.0, -30.0]],
                    "heading_deg": 29.0,
                }
            ],
            "grass_lawns": [
                {
                    "outer": [[-20.0, -50.0], [52.0, -50.0], [52.0, 50.0], [-20.0, 50.0]],
                    "holes": [ring],
                }
            ],
            "athletic_courts": [
                {
                    "poly": {"outer": [[22.0, -44.0], [44.0, -44.0], [44.0, -30.0], [22.0, -30.0]]},
                    "sport": "basketball",
                }
            ],
            "fences": [
                {"coords": [[-20.0, -50.0], [20.0, -50.0], [20.0, -30.0]], "kind": "fence", "height": 1.15},
                {"coords": [[22.0, -44.0], [44.0, -44.0], [44.0, -30.0], [22.0, -30.0], [22.0, -44.0]], "kind": "court_fence", "height": 3.2},
            ],
        },
        "prop_sockets": [
            {"socket": "tree_courtyard_oak_ny", "x": 30.0, "y": 24.0, "z": 2.1, "heading_deg": 45.0},
            {"socket": "basketball_hoop_ny", "x": 23.5, "y": -37.0, "z": 1.2, "heading_deg": 90.0},
        ],
    }
    out_glb = tmp_path / "wagner_sloped.glb"
    out_meta = tmp_path / "wagner_sloped.json"
    summary = export_block_glb(spec, out_glb, out_meta)

    assert summary["stats"]["within_budget"] is True
    assert summary["stats"]["total_tris"] < 20_000
    mats = {p["material"] for p in summary["primitives"]}
    assert {"WallSurface_Brick", "WallSurface_Concrete", "Ground_Asphalt", "Ground_Concrete", "Ground_Parking", "Ground_Grass", "Fence_Metal"} <= mats


def test_real_tile_features_index_when_present():
    from src.gis.real_block_features import OUT_PKL, load_tile_features_index

    if not OUT_PKL.is_file():
        pytest.skip("tile_features_v1.pkl not yet generated on D:")
    idx = load_tile_features_index(OUT_PKL)
    assert len(idx) == 1260
    wagner = idx[701]
    assert wagner["is_project"] is True
    assert len(wagner["buildings"]) >= 4
    assert any(b["btype"] == "5" and b["height"] >= 35.0 for b in wagner["buildings"])
    assert len(wagner["sidewalks"]) >= 1
    assert len(wagner["grass_lawns"]) >= 1
    assert len(wagner["prop_sockets_local"]) >= 5


def test_empty_real_feature_tile_never_receives_a_legacy_filler_building():
    """An empty surveyed tile is meaningful (park, plaza, water, vacant land)."""
    from src.gis.slice_exporter import _gather_real_feature_buildings

    class FlatGround:
        def height_m(self, _x, _y):
            return 4.0

    result = _gather_real_feature_buildings((0.0, 0.0), {"buildings": []}, [], FlatGround(), (100.0, 200.0))
    assert result == []


def test_source_lawn_repair_keeps_all_valid_pieces_instead_of_dropping_it():
    from shapely.geometry import Polygon
    from src.gis.real_block_features import _polys_to_dicts

    # A self-touching source ring can split while being repaired.  Both pieces
    # must survive so a real courtyard/park is not erased from the map.
    bow_tie = Polygon([(0, 0), (6, 6), (0, 6), (6, 0), (0, 0)])
    records = _polys_to_dicts([bow_tie], simplify_tol=0.0)
    assert len(records) == 2
    assert all(len(record["outer"]) >= 3 for record in records)


def test_real_feature_building_points_are_shifted_from_tile_local_to_world_coordinates():
    from src.gis.slice_exporter import _gather_real_feature_buildings

    class FlatGround:
        def height_m(self, _x, _y):
            return 4.0

    feature = {"buildings": [{"pts": [[-2, -3], [2, -3], [2, 3], [-2, 3]], "height": 12, "btype": "0"}]}
    result = _gather_real_feature_buildings((0.0, 0.0), feature, [], FlatGround(), (100.0, 200.0))
    assert len(result) == 1
    assert result[0]["pts"] == [(98.0, 197.0), (102.0, 197.0), (102.0, 203.0), (98.0, 203.0)]


def test_source_facade_recipe_and_citygml_roof_replace_generic_box_cap(tmp_path: Path):
    """A source recipe gives a narrow parcel a real stoop rhythm and a non-flat roof."""
    base = {
        "block_id": "facade_source_test",
        "district_id": "sugar_hill",
        "ground_quad": {"footprint_xy": [[-8, -8], [8, -8], [8, 8], [-8, 8]], "z": 0.0},
        "arch_details": True,
        "prop_sockets": [],
    }
    plain = {**base, "buildings": [{"footprint_xy": [[-3, -5], [3, -5], [3, 5], [-3, 5]], "base_z": 0, "height": 12, "btype": "0"}]}
    source = {**base, "buildings": [{
        "footprint_xy": [[-3, -5], [3, -5], [3, 5], [-3, 5]], "base_z": 0, "height": 12, "btype": "0",
        "facade_recipe": {"family": "rowhouse_brownstone", "variant": 2, "floor_count": 3},
        "citygml_massing": {"roof_faces": [[[-3, -5, 11], [3, -5, 11], [0, 5, 14], [-3, -5, 11]]]},
    }]}
    plain_summary = export_block_glb(plain, tmp_path / "plain.glb")
    source_summary = export_block_glb(source, tmp_path / "source.glb")
    assert source_summary["stats"]["total_tris"] > plain_summary["stats"]["total_tris"]


def test_compile_all_three_modular_mlos_roundtrip(tmp_path: Path):
    pbr_dir = tmp_path / "pbr"
    generate_pbr_palette("northeast_brick_limestone_glass", pbr_dir, 64)

    builders = [
        ("pleasant_towers_mlo", build_housing_project_mlo_ir, 4, 4),
        ("harlem_bodega_mlo", build_corner_bodega_mlo_ir, 3, 3),
        ("harlem_school_mlo", build_public_school_mlo_ir, 4, 3),
    ]
    for mlo_id, fn, expected_rooms, expected_portals in builders:
        ir_dir = tmp_path / f"ir_{mlo_id}"
        out_dir = tmp_path / f"res_{mlo_id}"
        fn(ir_dir, mlo_id=mlo_id, pbr_dir=pbr_dir)
        rep = compile_mlo_to_fivem(ir_dir, out_dir, game="gta5_enhanced")

        assert rep["room_count"] == expected_rooms
        assert rep["portal_count"] == expected_portals
        assert rep["exit_portal_count"] >= 1
        assert rep["unmapped_sockets"] == []
        assert rep["budgets"]["within_budget"] is True

        stream_dir = out_dir / "stream_enhanced"
        ytyp = read_ytyp((stream_dir / f"{mlo_id}.ytyp").read_bytes())
        ymap = read_ymap((stream_dir / f"{mlo_id}_milo_.ymap").read_bytes())
        ybn = read_ybn((stream_dir / f"{mlo_id}.ybn").read_bytes())

        assert len(ymap.entities) == 1
        assert ymap.entities[0].num_exit_portals >= 1
        assert collision_room_ids(ybn) == set(range(expected_rooms))
        assert len(ytyp.archetypes) >= expected_rooms + 1

        # The pack manifest links the interior to its collision and flags it as interior data, as the
        # vanilla interior archives do; without it the game crashed when the interior streamed in.
        manifest = read_ymf((stream_dir / f"{mlo_id}_manifest.ymf").read_bytes()).manifest
        mlo_hash = int(MetaHash.from_value(mlo_id))
        assert [(int(i.name), [int(b) for b in i.bounds]) for i in manifest.interiors] == [(mlo_hash, [mlo_hash])]
        imaps = {int(d.imap_name): d for d in manifest.imap_dependencies_2}
        placement = imaps[int(MetaHash.from_value(f"{mlo_id}_milo_"))]
        assert [int(t) for t in placement.ityp_dependencies] == [int(MetaHash.from_value(mlo_id))]
        assert placement.flags & ManifestFlags.INTERIOR_DATA
        assert any(int(d.ityp_name) == int(MetaHash.from_value(mlo_id)) and d.flags & ManifestFlags.INTERIOR_DATA
                   for d in manifest.ityp_dependencies_2)


def test_drape_polygons_respects_hard_triangle_cap():
    from src.master_ir.nyc_architecture import GridHeightSampler, drape_polygons_to_bucket

    bucket = {"positions": [], "normals": [], "uvs": [], "indices": []}
    curbs = {"positions": [], "normals": [], "uvs": [], "indices": []}
    big = {"outer": [[-65.0, -65.0], [65.0, -65.0], [65.0, 65.0], [-65.0, 65.0]]}
    n = drape_polygons_to_bucket(
        bucket, [big], GridHeightSampler(None), 0.1,
        grid_step_m=2.0, curb_bucket=curbs, curb_h=0.14, max_tris=500,
    )
    assert 0 < n <= 500
    assert (len(bucket["indices"]) + len(curbs["indices"])) // 3 <= 500
    assert len(bucket["positions"]) == len(bucket["normals"]) == len(bucket["uvs"])


def test_curb_edges_follow_road_sidewalk_boundary_only():
    from src.gis.curb_edges import derive_curb_edges
    from src.master_ir.nyc_architecture import GridHeightSampler, drape_curb_edges_to_bucket

    road = {"outer": [[-25.0, -6.0], [25.0, -6.0], [25.0, 6.0], [-25.0, 6.0]]}
    walk = {"outer": [[-25.0, 6.0], [25.0, 6.0], [25.0, 12.0], [-25.0, 12.0]]}
    far_lawn_walk = {"outer": [[-25.0, 18.0], [25.0, 18.0], [25.0, 24.0], [-25.0, 24.0]]}
    edges = derive_curb_edges([road], [walk, far_lawn_walk], window_half_m=25.0)
    assert edges, "touching road/sidewalk must produce curbs"
    for e in edges:
        (x0, y0), (x1, y1) = e["coords"]
        assert abs(y0 - 6.0) < 0.05 and abs(y1 - 6.0) < 0.05  # only the shared boundary
        assert e["ny"] < -0.9  # faces the roadway (towards -y)
    # a sidewalk that does not touch the road yields no curb
    assert derive_curb_edges([road], [far_lawn_walk], window_half_m=25.0) == []

    bucket = {"positions": [], "normals": [], "uvs": [], "indices": []}
    n = drape_curb_edges_to_bucket(bucket, edges, GridHeightSampler(None), road_lift_m=0.04, walk_lift_m=0.19)
    assert n == 2 * len(edges)
    zs = sorted({round(p[1], 3) for p in bucket["positions"]})  # glTF Y is up
    assert zs == [0.04, 0.19]
