"""Round-trip binary unit tests for Layer 3 FiveM Gen9 & Gen8 RAGE Map Compiler."""
from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import fivefury
from fivefury import (
    ArchetypeAssetType,
    BoundMaterialType,
    TextureFormat,
    YmapLodLevel,
    hash_matches,
    read_gxt2,
    read_ybn,
    read_ydr,
    read_ymap,
    read_ynv,
    read_ytd,
    read_ytyp,
)
import numpy as np
from PIL import Image
import pytest

from src.master_ir.glb_exporter import MATERIAL_ORDER, export_block_glb
from targets.fivem_gtav.compiler import audit_fivem_resources
from targets.fivem_gtav.compiler.compile_fivem import (
    MAX_YDR_BYTES,
    MAX_YTD_BYTES,
    compile_slice_to_fivem,
    gltf_yup_to_gta_zup,
)

_PBR_TEST_COLOURS: dict[str, tuple[int, int, int, int]] = {
    "WallSurface_Brick": (148, 71, 56, 255),
    "WallSurface_Glass": (89, 133, 158, 255),
    "WallSurface_Concrete": (158, 156, 148, 255),
    "RoofSurface_Tar": (46, 48, 51, 255),
    "Ground_Asphalt": (36, 36, 38, 255),
}


def _build_synthetic_2tile_slice(slice_dir: Path) -> Path:
    """Create a clean-IP 2-tile Master IR slice fixture with 5 64x64 PBR PNGs."""
    slice_dir.mkdir(parents=True, exist_ok=True)
    pbr_dir = slice_dir / "pbr"
    pbr_dir.mkdir(parents=True, exist_ok=True)
    blocks_dir = slice_dir / "blocks"
    blocks_dir.mkdir(parents=True, exist_ok=True)

    # 5 small 64x64 PBR PNG textures (deterministic patterned pixels for BC7 mipmaps)
    assert tuple(_PBR_TEST_COLOURS.keys()) == MATERIAL_ORDER
    for mat_name, rgba in _PBR_TEST_COLOURS.items():
        img = Image.new("RGBA", (64, 64), rgba)
        # Add subtle variation so mip levels compress non-trivially
        img.putpixel((0, 0), (min(rgba[0] + 20, 255), rgba[1], rgba[2], 255))
        img.save(pbr_dir / f"{mat_name.lower()}.png")

    # Tile 0 HD & LOD specs
    tile0_hd_spec = {
        "block_id": "harlem_w125_t0_hd",
        "district_id": "manhattan",
        "buildings": [
            {
                "btype": "brick",
                "base_z": 0.0,
                "height": 22.0,
                "footprint_xy": [0.0, 0.0, 18.0, 0.0, 18.0, 14.0, 0.0, 14.0],
            },
            {
                "btype": "glass",
                "base_z": 0.0,
                "height": 38.0,
                "footprint_xy": [24.0, 0.0, 42.0, 0.0, 42.0, 18.0, 24.0, 18.0],
            },
        ],
        "ground_quad": {"min_x": -4.0, "min_y": -4.0, "max_x": 46.0, "max_y": 24.0, "z": 0.0},
        "prop_sockets": [
            {"socket": "streetlight_double_ny", "x": 10.0, "y": -2.0, "z": 0.0, "heading_deg": 90.0},
            {"socket": "fire_hydrant_ny", "x": 3.0, "y": -1.5, "z": 0.0, "heading_deg": 0.0},
        ],
    }
    tile0_lod_spec = {
        "block_id": "harlem_w125_t0_lod",
        "district_id": "manhattan",
        "buildings": [
            {
                "btype": "brick",
                "base_z": 0.0,
                "height": 22.0,
                "footprint_xy": [0.0, 0.0, 18.0, 0.0, 18.0, 14.0, 0.0, 14.0],
            },
            {
                "btype": "glass",
                "base_z": 0.0,
                "height": 38.0,
                "footprint_xy": [24.0, 0.0, 42.0, 0.0, 42.0, 18.0, 24.0, 18.0],
            },
        ],
    }

    # Tile 1 HD & LOD specs
    tile1_hd_spec = {
        "block_id": "harlem_w125_t1_hd",
        "district_id": "manhattan",
        "buildings": [
            {
                "btype": "concrete",
                "base_z": 1.0,
                "height": 28.0,
                "footprint_xy": [2.0, 2.0, 26.0, 2.0, 26.0, 20.0, 2.0, 20.0],
            },
        ],
        "ground_quad": {"min_x": -4.0, "min_y": -4.0, "max_x": 30.0, "max_y": 24.0, "z": 1.0},
        "prop_sockets": [
            {"socket": "streetlight_double_ny", "x": 14.0, "y": -2.0, "z": 1.0, "heading_deg": 270.0},
            {"socket": "traffic_signal_ny", "x": 28.0, "y": -2.0, "z": 1.0, "heading_deg": 180.0},
        ],
    }
    tile1_lod_spec = {
        "block_id": "harlem_w125_t1_lod",
        "district_id": "manhattan",
        "buildings": [
            {
                "btype": "concrete",
                "base_z": 1.0,
                "height": 28.0,
                "footprint_xy": [2.0, 2.0, 26.0, 2.0, 26.0, 20.0, 2.0, 20.0],
            },
        ],
    }

    # Cluster SLOD spec (coarse proxy spanning both tiles relative to cluster_origin [100, 200, 0])
    slod_spec = {
        "block_id": "harlem_slice_slod",
        "district_id": "manhattan",
        "buildings": [
            {
                "btype": "brick",
                "base_z": 0.0,
                "height": 38.0,
                "footprint_xy": [0.0, 0.0, 42.0, 0.0, 42.0, 18.0, 0.0, 18.0],
            },
            {
                "btype": "concrete",
                "base_z": 1.0,
                "height": 28.0,
                "footprint_xy": [142.0, 2.0, 166.0, 2.0, 166.0, 20.0, 142.0, 20.0],
            },
        ],
    }

    export_block_glb(tile0_hd_spec, blocks_dir / "harlem_w125_t0_hd.glb", blocks_dir / "harlem_w125_t0_hd.meta.json")
    export_block_glb(tile0_lod_spec, blocks_dir / "harlem_w125_t0_lod.glb", blocks_dir / "harlem_w125_t0_lod.meta.json")
    export_block_glb(tile1_hd_spec, blocks_dir / "harlem_w125_t1_hd.glb", blocks_dir / "harlem_w125_t1_hd.meta.json")
    export_block_glb(tile1_lod_spec, blocks_dir / "harlem_w125_t1_lod.glb", blocks_dir / "harlem_w125_t1_lod.meta.json")
    export_block_glb(slod_spec, blocks_dir / "harlem_slice_slod.glb", blocks_dir / "harlem_slice_slod.meta.json")

    manifest = {
        "slice_id": "harlem_slice",
        "pbr_dir": "pbr",
        "cluster_origin": [100.0, 200.0, 0.0],
        "slod_block": {
            "glb": "blocks/harlem_slice_slod.glb",
            "meta": "blocks/harlem_slice_slod.meta.json",
        },
        "tiles": [
            {
                "tile_id": "harlem_w125_t0",
                "world_origin": [100.0, 200.0, 0.0],
                "hd_glb": "blocks/harlem_w125_t0_hd.glb",
                "hd_meta": "blocks/harlem_w125_t0_hd.meta.json",
                "lod_glb": "blocks/harlem_w125_t0_lod.glb",
                "lod_meta": "blocks/harlem_w125_t0_lod.meta.json",
            },
            {
                "tile_id": "harlem_w125_t1",
                "world_origin": [240.0, 200.0, 0.0],
                "hd_glb": "blocks/harlem_w125_t1_hd.glb",
                "hd_meta": "blocks/harlem_w125_t1_hd.meta.json",
                "lod_glb": "blocks/harlem_w125_t1_lod.glb",
                "lod_meta": "blocks/harlem_w125_t1_lod.meta.json",
            },
        ],
        "zones": {
            "HARLEM": "Harlem",
            "W125ST": "West 125th Street",
        },
    }
    (slice_dir / "slice_manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )
    return slice_dir


def test_gltf_yup_to_gta_zup_preserves_right_handed_det_and_roundtrips():
    # export_block_glb maps game (x, y, z_up) -> glTF (x, z_up, -y)
    game_pts = np.array([
        [-4.0, -4.0, 0.0],
        [46.0, 24.0, 38.0],
        [10.0, -2.0, 1.5],
    ])
    gltf_pts = np.column_stack([game_pts[:, 0], game_pts[:, 2], -game_pts[:, 1]])
    recovered = gltf_yup_to_gta_zup(gltf_pts)
    assert np.allclose(recovered, game_pts)

    # Basis matrix determinant == +1 (preserves outward normals & CCW winding)
    basis = gltf_yup_to_gta_zup(np.eye(3))
    assert math.isclose(float(np.linalg.det(basis)), 1.0, rel_tol=1e-9)


@pytest.mark.parametrize(
    ("game_target", "expected_ydr_version"),
    [
        ("gta5_enhanced", 159),
        ("gta5", 165),
    ],
)
def test_compile_slice_to_fivem_gen9_and_gen8_roundtrip(
    tmp_path: Path,
    game_target: str,
    expected_ydr_version: int,
):
    slice_dir = _build_synthetic_2tile_slice(tmp_path / f"slice_{game_target}")
    out_dir = tmp_path / f"res_{game_target}"

    report = compile_slice_to_fivem(
        slice_dir,
        out_dir,
        game=game_target,
        generate_navmesh=True,
    )

    # 1. Verify top-level files & fxmanifest.lua
    fxmanifest = out_dir / "fxmanifest.lua"
    report_file = out_dir / "build_report.json"
    stream_folder = "stream_enhanced" if game_target == "gta5_enhanced" else "stream"
    stream_dir = out_dir / stream_folder
    assert fxmanifest.is_file()
    assert report_file.is_file()
    assert not (out_dir / ".tmp_texconv").exists()

    fx_text = fxmanifest.read_text(encoding="utf-8")
    assert "fx_version 'cerulean'" in fx_text
    assert "game 'gta5'" in fx_text
    assert "this_is_a_map 'yes'" in fx_text
    assert f"data_file 'DLC_ITYP_REQUEST' '{stream_folder}/harlem_slice.ytyp'" in fx_text

    # 2. Verify streaming budget gates & report consistency
    saved_report = json.loads(report_file.read_text(encoding="utf-8"))
    assert saved_report == report
    assert report["game"] == game_target
    assert report["tile_count"] == 2
    assert report["budgets"]["ytd_within_budget"] is True
    assert report["budgets"]["ydr_within_budget"] is True
    assert report["budgets"]["within_budget"] is True
    assert 0 < report["max_ytd_bytes"] <= MAX_YTD_BYTES
    assert 0 < report["max_ydr_bytes"] <= MAX_YDR_BYTES
    assert report["lod_hierarchy"]["valid"] is True

    # 3. Verify BC7 .ytd round-trip via fivefury.read_ytd
    ytd_path = stream_dir / "harlem_slice_pbr.ytd"
    assert ytd_path.is_file()
    assert ytd_path.stat().st_size <= MAX_YTD_BYTES
    ytd = read_ytd(ytd_path)
    assert ytd.game == game_target
    assert set(ytd.names()) == {m.lower() for m in MATERIAL_ORDER}
    for tex in ytd.textures:
        assert tex.format == TextureFormat.BC7
        assert tex.width == 64 and tex.height == 64
        assert tex.mip_count > 1

    # 4. Verify all 5 .ydr drawables (2 HD + 2 LOD + 1 SLOD) round-trip via fivefury.read_ydr
    expected_ydrs = (
        "harlem_slice_slod",
        "harlem_w125_t0_lod",
        "harlem_w125_t0_hd",
        "harlem_w125_t1_lod",
        "harlem_w125_t1_hd",
    )
    for arch in expected_ydrs:
        ydr_path = stream_dir / f"{arch}.ydr"
        assert ydr_path.is_file()
        assert ydr_path.stat().st_size <= MAX_YDR_BYTES
        ydr = read_ydr(ydr_path)
        assert ydr.version == expected_ydr_version
        assert ydr.embedded_textures is None  # References external harlem_slice_pbr.ytd cleanly
        assert len(ydr.materials) >= 1
        for mat in ydr.materials:
            diffuse_refs = [t for t in mat.textures if t.parameter_name == "DiffuseSampler"]
            assert len(diffuse_refs) == 1
            assert diffuse_refs[0].name in set(ytd.names())

    # Check exact GTA Z-up coordinate bounds on tile 0 HD YDR:
    # ground_quad min=(-4, -4, 0), max=(46, 24, 0) + glass tower height=38 -> max_z=38
    ydr_t0 = read_ydr(stream_dir / "harlem_w125_t0_hd.ydr")
    assert math.isclose(ydr_t0.bounding_box_min.x, -4.0, abs_tol=1e-4)
    assert math.isclose(ydr_t0.bounding_box_min.y, -4.0, abs_tol=1e-4)
    assert math.isclose(ydr_t0.bounding_box_min.z, 0.0, abs_tol=1e-4)
    assert math.isclose(ydr_t0.bounding_box_max.x, 46.0, abs_tol=1e-4)
    assert math.isclose(ydr_t0.bounding_box_max.y, 24.0, abs_tol=1e-4)
    assert math.isclose(ydr_t0.bounding_box_max.z, 38.0, abs_tol=1e-4)

    # 5. Verify both HD .ybn collisions round-trip via fivefury.read_ybn with mapped materials
    for hd_arch in ("harlem_w125_t0_hd", "harlem_w125_t1_hd"):
        ybn_path = stream_dir / f"{hd_arch}.ybn"
        assert ybn_path.is_file()
        ybn = read_ybn(ybn_path)
        assert ybn.game.value == game_target
        assert ybn.bound.child_count >= 1

    # Collision is static map collision at its real world position: tile 0's local box
    # (-4, -4, 0)..(46, 24, 38) shifted by its world origin (100, 200, 0). In local coordinates
    # every tile's collision stacked on the world origin in game.
    ybn_t0 = read_ybn(stream_dir / "harlem_w125_t0_hd.ybn")
    assert math.isclose(ybn_t0.bound.box_min.x, 96.0, abs_tol=1e-3)
    assert math.isclose(ybn_t0.bound.box_min.y, 196.0, abs_tol=1e-3)
    assert math.isclose(ybn_t0.bound.box_min.z, 0.0, abs_tol=1e-3)
    assert math.isclose(ybn_t0.bound.box_max.x, 146.0, abs_tol=1e-3)
    assert math.isclose(ybn_t0.bound.box_max.y, 224.0, abs_tol=1e-3)
    assert math.isclose(ybn_t0.bound.box_max.z, 38.0, abs_tol=1e-3)
    ybn_t1 = read_ybn(stream_dir / "harlem_w125_t1_hd.ybn")
    assert ybn_t1.bound.box_min.x > 200.0  # tile 1 sits at world x = 240
    child_mats = {
        BoundMaterialType(int(m.type))
        for child in ybn_t0.bound.active_children
        for m in getattr(child.bound, "materials", ())
    }
    assert BoundMaterialType.TARMAC in child_mats
    assert BoundMaterialType.CONCRETE in child_mats

    # 6. Verify .ytyp round-trip via fivefury.read_ytyp
    ytyp_path = stream_dir / "harlem_slice.ytyp"
    assert ytyp_path.is_file()
    ytyp = read_ytyp(ytyp_path.read_bytes())
    assert len(ytyp.archetypes) == 5
    by_arch = {}
    for arch_def in ytyp.archetypes:
        for candidate in expected_ydrs:
            if hash_matches(arch_def.name, candidate):
                by_arch[candidate] = arch_def
                break
        assert hash_matches(arch_def.texture_dictionary, "harlem_slice_pbr")
        assert arch_def.asset_type == ArchetypeAssetType.DRAWABLE
        assert math.isclose(arch_def.hd_texture_dist, 120.0, abs_tol=1e-4)
        assert arch_def.bs_radius > 0.0

    assert set(by_arch.keys()) == set(expected_ydrs)
    assert math.isclose(by_arch["harlem_slice_slod"].lod_dist, 4000.0, abs_tol=1e-4)
    # Block LODs must reach across the whole slice once the SLOD hands over (550 m from the slice
    # centre): 550 + farthest block (tile 1, 140 m away) + 100 m block radius = 790 m.
    assert math.isclose(by_arch["harlem_w125_t0_lod"].lod_dist, 790.0, abs_tol=1e-4)
    assert math.isclose(by_arch["harlem_w125_t1_lod"].lod_dist, 790.0, abs_tol=1e-4)
    assert math.isclose(by_arch["harlem_w125_t0_hd"].lod_dist, 180.0, abs_tol=1e-4)
    # The HD .ybn is static world collision, not an archetype physics dictionary (a link would
    # place it a second time relative to the entity).
    assert int(by_arch["harlem_w125_t0_hd"].physics_dictionary) == 0
    assert int(by_arch["harlem_w125_t1_hd"].physics_dictionary) == 0

    # 7. Verify 3-file RAGE parent-linked .ymap chain (_slod <- _lod <- harlem_slice) + props
    slod_ymap_path = stream_dir / "harlem_slice_slod.ymap"
    lod_ymap_path = stream_dir / "harlem_slice_lod.ymap"
    ymap_path = stream_dir / "harlem_slice.ymap"
    assert slod_ymap_path.is_file()
    assert lod_ymap_path.is_file()
    assert ymap_path.is_file()

    slod_ymap = read_ymap(slod_ymap_path.read_bytes())
    lod_ymap = read_ymap(lod_ymap_path.read_bytes())
    ymap = read_ymap(ymap_path.read_bytes())

    # 1 SLOD + 2 LOD + (2 HD + 4 props) = 9 total entities across the 3 linked YMAPs
    assert len(slod_ymap.entities) == 1
    assert len(lod_ymap.entities) == 2
    assert len(ymap.entities) == 6
    assert report["entity_count"] == 9
    assert hash_matches(lod_ymap.parent, "harlem_slice_slod")
    assert hash_matches(ymap.parent, "harlem_slice_lod")

    slod_ent = slod_ymap.entities[0]
    assert slod_ent.lod_level == YmapLodLevel.DEPTH_SLOD1
    assert slod_ent.parent_index == -1
    assert hash_matches(slod_ent.archetype_name, "harlem_slice_slod")
    assert slod_ent.position == fivefury.Vector3(100.0, 200.0, 0.0)
    assert math.isclose(slod_ent.lod_dist, 4000.0, abs_tol=1e-4)
    assert math.isclose(slod_ent.child_lod_dist, 550.0, abs_tol=1e-4)

    t0_lod, t1_lod = lod_ymap.entities[0], lod_ymap.entities[1]
    assert t0_lod.lod_level == YmapLodLevel.DEPTH_LOD
    assert t0_lod.parent_index == 0
    assert hash_matches(t0_lod.archetype_name, "harlem_w125_t0_lod")
    assert t1_lod.lod_level == YmapLodLevel.DEPTH_LOD
    assert t1_lod.parent_index == 0
    assert hash_matches(t1_lod.archetype_name, "harlem_w125_t1_lod")
    assert math.isclose(t0_lod.lod_dist, 790.0, abs_tol=1e-4) and math.isclose(t1_lod.lod_dist, 790.0, abs_tol=1e-4)

    t0_hd, t1_hd = ymap.entities[0], ymap.entities[1]
    assert t0_hd.lod_level == YmapLodLevel.DEPTH_HD
    assert t0_hd.parent_index == 0
    assert hash_matches(t0_hd.archetype_name, "harlem_w125_t0_hd")
    assert t1_hd.lod_level == YmapLodLevel.DEPTH_HD
    assert t1_hd.parent_index == 1
    assert hash_matches(t1_hd.archetype_name, "harlem_w125_t1_hd")
    assert t1_hd.position == fivefury.Vector3(240.0, 200.0, 0.0)

    prop_ents = ymap.entities[2:]
    assert len(prop_ents) == 4
    expected_streetlight_arch = json.loads(
        (Path(__file__).resolve().parents[1] / "targets" / "fivem_gtav" / "prop_map.json").read_text(encoding="utf-8")
    )["sockets"]["streetlight_double_ny"]
    streetlight_ents = [e for e in prop_ents if hash_matches(e.archetype_name, expected_streetlight_arch)]
    assert len(streetlight_ents) == 2
    for pe in prop_ents:
        assert pe.lod_level == YmapLodLevel.DEPTH_ORPHANHD
        assert pe.parent_index == -1
        assert math.isclose(pe.lod_dist, 90.0, abs_tol=1e-4)

    # First streetlight socket: tile0 origin (100, 200, 0) + local (10, -2, 0), heading 90 deg
    sl0 = streetlight_ents[0]
    assert sl0.position == fivefury.Vector3(110.0, 198.0, 0.0)
    assert math.isclose(math.degrees(sl0.world_rotation().to_euler_xyz().z), 90.0, abs_tol=1e-2)

    # 8. Verify .gxt2 round-trip via fivefury.read_gxt2
    gxt2_path = stream_dir / "harlem_slice.gxt2"
    assert gxt2_path.is_file()
    gxt = read_gxt2(gxt2_path)
    assert gxt.entry_count == 2
    assert gxt.get("HARLEM") == "Harlem"
    assert gxt.get("W125ST") == "West 125th Street"

    # 9. Verify pedestrian navmesh (.ynv) output & binary round-trip via fivefury.read_ynv
    assert report["ynv_count"] >= 1
    ynv_files = sorted(stream_dir.glob("*.ynv"))
    assert len(ynv_files) == report["ynv_count"]
    for ynv_path in ynv_files:
        rel_key = f"{stream_folder}/{ynv_path.name}"
        assert rel_key in report["files"]
        assert report["files"][rel_key] == ynv_path.stat().st_size > 0
        ynv = read_ynv(ynv_path)
        assert ynv.game.value == game_target
        assert len(ynv.polys) >= 1
        assert len(ynv.vertices) >= 3
        for v in ynv.vertices:
            assert 95.0 <= v.x <= 275.0
            assert 195.0 <= v.y <= 225.0
            assert -0.1 <= v.z <= 39.0


def test_cli_entrypoint_and_flexible_manifest_keys(tmp_path: Path):
    slice_dir = _build_synthetic_2tile_slice(tmp_path / "cli_slice")
    # Exercise alternate top-level slod_glb/slod_meta + list-form zones + world_origin in block meta
    manifest_path = slice_dir / "slice_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    slod_info = manifest.pop("slod_block")
    manifest["slod_glb"] = slod_info["glb"]
    manifest["slod_meta"] = slod_info["meta"]
    t1_origin = manifest["tiles"][1].pop("world_origin")
    t1_meta_path = slice_dir / manifest["tiles"][1]["hd_meta"]
    t1_meta = json.loads(t1_meta_path.read_text(encoding="utf-8"))
    t1_meta["world_origin"] = t1_origin
    t1_meta_path.write_text(json.dumps(t1_meta, indent=2) + "\n", encoding="utf-8")
    manifest["zones"] = [
        {"key": "HARLEM", "label": "Harlem"},
        {"key": "FORDHAM", "label": "Fordham Road"},
    ]
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    out_dir = tmp_path / "cli_out"
    compiler_script = Path(__file__).resolve().parents[1] / "targets" / "fivem_gtav" / "compiler" / "compile_fivem.py"
    proc = subprocess.run(
        [
            sys.executable,
            "-B",
            str(compiler_script),
            "--slice-dir",
            str(slice_dir),
            "--out-dir",
            str(out_dir),
            "--game",
            "gta5_enhanced",
            "--no-navmesh",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"CLI failed:\n{proc.stdout}\n{proc.stderr}"

    cli_report = json.loads((out_dir / "build_report.json").read_text(encoding="utf-8"))
    assert cli_report["ynv_count"] == 0
    assert list((out_dir / "stream_enhanced").glob("*.ynv")) == []

    ymap = read_ymap((out_dir / "stream_enhanced" / "harlem_slice.ymap").read_bytes())
    assert ymap.entities[1].position == fivefury.Vector3(240.0, 200.0, 0.0)
    gxt = read_gxt2(out_dir / "stream_enhanced" / "harlem_slice.gxt2")
    assert gxt.get("FORDHAM") == "Fordham Road"


def test_content_namespace_busts_rage_asset_names_for_hot_reload(tmp_path: Path):
    slice_dir = _build_synthetic_2tile_slice(tmp_path / "namespaced_slice")
    manifest_path = slice_dir / "slice_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["asset_namespace"] = "source_change_123456"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    out_dir = tmp_path / "namespaced_out"
    report = compile_slice_to_fivem(slice_dir, out_dir, game="gta5_enhanced", generate_navmesh=False)
    stream = out_dir / "stream_enhanced"
    suffix = "source_chang"

    assert report["asset_namespace"] == suffix
    assert (stream / f"harlem_slice_pbr_{suffix}.ytd").is_file()
    assert (stream / f"harlem_w125_t0_hd_{suffix}.ydr").is_file()
    assert (stream / f"harlem_w125_t0_hd_{suffix}.ybn").is_file()
    assert (stream / f"harlem_slice_{suffix}.ytyp").is_file()
    assert (stream / f"harlem_slice_{suffix}.ymap").is_file()
    assert (stream / f"harlem_slice_lod_{suffix}.ymap").is_file()
    assert (stream / f"harlem_slice_slod_{suffix}.ymap").is_file()
    assert f"stream_enhanced/harlem_slice_{suffix}.ytyp" in (out_dir / "fxmanifest.lua").read_text(encoding="utf-8")
    ytyp = read_ytyp((stream / f"harlem_slice_{suffix}.ytyp").read_bytes())
    assert any(hash_matches(entry.name, f"harlem_w125_t0_hd_{suffix}") for entry in ytyp.archetypes)
    ymap = read_ymap((stream / f"harlem_slice_{suffix}.ymap").read_bytes())
    assert hash_matches(ymap.name, f"harlem_slice_{suffix}")
    assert hash_matches(ymap.parent, f"harlem_slice_lod_{suffix}")


def test_audit_fivem_resources_passes_single_slice_and_catches_duplicates(tmp_path: Path):
    slice_dir = _build_synthetic_2tile_slice(tmp_path / "audit_slice")
    res_a = tmp_path / "nyc_harlem_a"
    compile_slice_to_fivem(slice_dir, res_a, game="gta5_enhanced", generate_navmesh=True)

    # 1. Single compiled resource passes audit cleanly
    single_audit = audit_fivem_resources([res_a])
    assert single_audit["healthy"] is True
    assert single_audit["duplicate_files"] == []
    assert single_audit["oversized_files"] == []
    assert single_audit["missing_manifests"] == []
    assert single_audit["total_stream_files"] >= 11
    assert single_audit["total_bytes"] > 0

    # 2. Second resource with intentional duplicate .ydr filename is flagged
    res_b = tmp_path / "nyc_harlem_b"
    (res_b / "stream").mkdir(parents=True, exist_ok=True)
    (res_b / "fxmanifest.lua").write_text(
        "fx_version 'cerulean'\ngame 'gta5'\nthis_is_a_map 'yes'\n",
        encoding="utf-8",
    )
    dup_src = res_a / "stream_enhanced" / "harlem_w125_t0_hd.ydr"
    dup_dst = res_b / "stream" / "harlem_w125_t0_hd.ydr"
    dup_dst.write_bytes(dup_src.read_bytes())

    collision_audit = audit_fivem_resources([res_a, res_b])
    assert collision_audit["healthy"] is False
    assert len(collision_audit["duplicate_files"]) == 1
    dup_entry = collision_audit["duplicate_files"][0]
    assert dup_entry["filename"] == "harlem_w125_t0_hd.ydr"
    assert dup_entry["count"] == 2
    assert set(dup_entry["resources"]) == {"nyc_harlem_a", "nyc_harlem_b"}

    # 3. Verify asset_audit.py CLI returns 0 on clean resource and non-zero on collision
    audit_script = Path(__file__).resolve().parents[1] / "targets" / "fivem_gtav" / "compiler" / "asset_audit.py"
    clean_proc = subprocess.run(
        [sys.executable, "-B", str(audit_script), str(res_a)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert clean_proc.returncode == 0, clean_proc.stderr
    assert json.loads(clean_proc.stdout)["healthy"] is True

    dup_proc = subprocess.run(
        [sys.executable, "-B", str(audit_script), str(res_a), str(res_b)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert dup_proc.returncode == 1
    assert json.loads(dup_proc.stdout)["healthy"] is False

    # 4. Verify missing declared .ytyp in fxmanifest.lua is caught
    res_c = tmp_path / "nyc_missing_ytyp"
    (res_c / "stream").mkdir(parents=True, exist_ok=True)
    (res_c / "fxmanifest.lua").write_text(
        "fx_version 'cerulean'\ngame 'gta5'\ndata_file 'DLC_ITYP_REQUEST' 'stream/nonexistent.ytyp'\n",
        encoding="utf-8",
    )
    missing_audit = audit_fivem_resources([res_c])
    assert missing_audit["healthy"] is False
    assert len(missing_audit["missing_manifests"]) == 1
    assert missing_audit["missing_manifests"][0]["ytyp"] == "stream/nonexistent.ytyp"


def test_no_navmesh_rebuild_removes_cells_left_by_standalone_compile(tmp_path: Path):
    """A production rebuild must not ship stale per-slice cells from QA."""
    slice_dir = _build_synthetic_2tile_slice(tmp_path / "navmesh_cleanup_slice")
    out_dir = tmp_path / "navmesh_cleanup_resource"

    first = compile_slice_to_fivem(slice_dir, out_dir, game="gta5_enhanced", generate_navmesh=True)
    stream = out_dir / "stream_enhanced"
    assert first["ynv_count"] >= 1
    assert list(stream.glob("*.ynv"))

    rebuilt = compile_slice_to_fivem(slice_dir, out_dir, game="gta5_enhanced", generate_navmesh=False)
    assert rebuilt["ynv_count"] == 0
    assert list(stream.glob("*.ynv")) == []
