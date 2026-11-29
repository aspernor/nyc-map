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
    assert {"WallSurface_Brick", "WallSurface_Concrete", "Ground_Concrete", "Ground_Parking", "Ground_Grass", "Fence_Metal"} <= mats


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
