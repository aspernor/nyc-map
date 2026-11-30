"""Unit tests for Layer 2 Clean-IP glTF 2.0 (.glb) Master IR block exporter."""
from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import pytest

from src.master_ir.glb_exporter import (
    CHUNK_BIN,
    CHUNK_JSON,
    COMPONENT_FLOAT,
    COMPONENT_UNSIGNED_INT,
    COMPONENT_UNSIGNED_SHORT,
    GLTF_MAGIC,
    GLTF_VERSION,
    MATERIAL_ORDER,
    export_block_glb,
    extrude_footprint_mesh,
)


def _unpack_glb(glb_path: Path) -> tuple[bytes, dict, bytes]:
    raw = glb_path.read_bytes()
    assert len(raw) >= 28

    magic, version, total_len = struct.unpack_from("<III", raw, 0)
    assert raw[:4] == b"glTF"
    assert magic == GLTF_MAGIC
    assert version == GLTF_VERSION
    assert total_len == len(raw)

    json_len, json_type = struct.unpack_from("<II", raw, 12)
    assert json_type == CHUNK_JSON
    assert json_len % 4 == 0
    json_chunk = raw[20 : 20 + json_len]
    json_doc = json.loads(json_chunk.decode("utf-8"))

    bin_header_off = 20 + json_len
    bin_len, bin_type = struct.unpack_from("<II", raw, bin_header_off)
    assert bin_type == CHUNK_BIN
    assert bin_len % 4 == 0
    bin_chunk = raw[bin_header_off + 8 : bin_header_off + 8 + bin_len]
    assert len(bin_chunk) == bin_len
    assert bin_header_off + 8 + bin_len == len(raw)

    return raw, json_doc, bin_chunk


def test_extrude_footprint_mesh_coords_normals_and_4m_uvs():
    # 8m x 12m rectangle at base_z=2.0, height=16.0 (passed clockwise to test auto-CCW)
    cw_rect = [0.0, 0.0, 0.0, 12.0, 8.0, 12.0, 8.0, 0.0]
    mesh = extrude_footprint_mesh(cw_rect, base_z=2.0, height=16.0)

    wall = mesh["wall_surface"]
    roof = mesh["roof_surface"]

    # 4 walls * 4 verts = 16 verts, 8 tris (24 indices)
    assert len(wall["positions"]) == 16
    assert len(wall["normals"]) == 16
    assert len(wall["uvs"]) == 16
    assert len(wall["indices"]) == 24

    # 4 roof verts, 2 tris (6 indices), normal == [0, 1, 0]
    assert len(roof["positions"]) == 4
    assert len(roof["indices"]) == 6
    assert all(n == [0.0, 1.0, 0.0] for n in roof["normals"])

    # Verify Y-up glTF coordinate mapping: (game_x, z_up, -game_y)
    roof_ys = {p[1] for p in roof["positions"]}
    roof_zs = {p[2] for p in roof["positions"]}
    assert roof_ys == {18.0}
    assert roof_zs == {0.0, -12.0}

    # Verify wall normals point outward (unit length, horizontal, matching each face)
    for n in wall["normals"]:
        assert n[1] == 0.0
        assert math.isclose(math.hypot(n[0], n[2]), 1.0, rel_tol=1e-6)
    unique_normals = {(round(n[0], 3), round(n[2], 3)) for n in wall["normals"]}
    assert unique_normals == {(0.0, 1.0), (1.0, 0.0), (0.0, -1.0), (-1.0, 0.0)}

    # Verify 4m x 4m UV tiling scale: perimeter = 2*(8+12)=40m -> U goes 0..10, height=16m -> V span = 4
    wall_us = [uv[0] for uv in wall["uvs"]]
    wall_vs = [uv[1] for uv in wall["uvs"]]
    assert math.isclose(min(wall_us), 0.0)
    assert math.isclose(max(wall_us), 10.0)
    assert math.isclose(max(wall_vs) - min(wall_vs), 4.0)

    roof_us = [uv[0] for uv in roof["uvs"]]
    roof_vs = [uv[1] for uv in roof["uvs"]]
    assert math.isclose(max(roof_us) - min(roof_us), 2.0)  # 8m / 4m
    assert math.isclose(max(roof_vs) - min(roof_vs), 3.0)  # 12m / 4m


def test_extrude_concave_l_shaped_footprint():
    # L-shaped 6-vertex concave polygon
    l_shape = [
        0.0, 0.0,
        12.0, 0.0,
        12.0, 4.0,
        4.0, 4.0,
        4.0, 12.0,
        0.0, 12.0,
    ]
    mesh = extrude_footprint_mesh(l_shape, base_z=0.0, height=8.0)
    assert len(mesh["wall_surface"]["indices"]) == 6 * 6  # 12 tris
    assert len(mesh["roof_surface"]["indices"]) == (6 - 2) * 3  # 4 tris

    # Verify all roof triangles are front-facing (+Y in glTF)
    pos = mesh["roof_surface"]["positions"]
    idx = mesh["roof_surface"]["indices"]
    for t in range(0, len(idx), 3):
        a, b, c = pos[idx[t]], pos[idx[t + 1]], pos[idx[t + 2]]
        e1 = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
        e2 = (c[0] - a[0], c[1] - a[1], c[2] - a[2])
        ny = e1[2] * e2[0] - e1[0] * e2[2]
        assert ny > 0.0


def test_export_block_glb_spec_compliance_and_clean_ip(tmp_path: Path):
    block_spec = {
        "block_id": "harlem_125_04",
        "district_id": "manhattan",
        "buildings": [
            {
                "btype": "brick",
                "base_z": 0.0,
                "height": 18.0,
                "footprint_xy": [0.0, 0.0, 16.0, 0.0, 16.0, 12.0, 0.0, 12.0],
            },
            {
                "btype": "glass",
                "base_z": 0.0,
                "height": 42.0,
                "footprint_xy": [20.0, 0.0, 38.0, 0.0, 38.0, 16.0, 20.0, 16.0],
            },
            {
                "btype": "concrete",
                "base_z": 1.0,
                "height": 24.0,
                "footprint_xy": [4.0, 18.0, 22.0, 18.0, 22.0, 30.0, 12.0, 30.0, 12.0, 24.0, 4.0, 24.0],
            },
        ],
        "ground_quad": {
            "min_x": -4.0,
            "min_y": -4.0,
            "max_x": 42.0,
            "max_y": 34.0,
            "z": 0.0,
        },
        "prop_sockets": [
            {"socket": "streetlight_double_ny", "x": 18.0, "y": -2.0, "z": 0.0, "heading_deg": 90.0},
            {"socket": "fire_hydrant_ny", "x": 2.0, "y": -1.5, "z": 0.0, "heading_deg": 0.0},
            {"socket": "traffic_signal_ny", "x": 40.0, "y": -2.0, "z": 0.0, "heading_deg": 180.0},
        ],
    }

    out_glb = tmp_path / "harlem_125_04.glb"
    out_meta = tmp_path / "harlem_125_04.meta.json"
    summary = export_block_glb(block_spec, out_glb, out_meta)

    assert out_glb.is_file()
    assert out_meta.is_file()

    # 1. Verify binary GLB header, chunk alignment, and exact size
    raw, gltf, bin_chunk = _unpack_glb(out_glb)
    assert summary["glb_bytes"] == len(raw)
    assert gltf["asset"]["version"] == "2.0"
    assert gltf["buffers"][0]["byteLength"] == len(bin_chunk)

    # Verify JSON padding bytes (if any) are ASCII space 0x20
    json_len = struct.unpack_from("<I", raw, 12)[0]
    json_raw = raw[20 : 20 + json_len]
    stripped_len = len(json_raw.rstrip(b" "))
    assert json_raw[stripped_len:] == b" " * (json_len - stripped_len)

    # 2. Verify all 5 PBR materials are present
    mat_names = [m["name"] for m in gltf["materials"]]
    assert mat_names == list(MATERIAL_ORDER)
    for mat in gltf["materials"]:
        pbr = mat["pbrMetallicRoughness"]
        assert len(pbr["baseColorFactor"]) == 4
        assert 0.0 <= pbr["metallicFactor"] <= 1.0
        assert 0.0 <= pbr["roughnessFactor"] <= 1.0

    # 3. Verify primitives cover wall, roof, and ground, all non-empty
    prims = gltf["meshes"][0]["primitives"]
    prim_mats = {gltf["materials"][p["material"]]["name"] for p in prims}
    assert prim_mats == {
        "WallSurface_Brick",
        "WallSurface_Glass",
        "WallSurface_Concrete",
        "RoofSurface_Tar",
        "Ground_Asphalt",
    }

    # 4. Verify every bufferView alignment and every accessor min/max against binary buffer
    for bv in gltf["bufferViews"]:
        assert bv["byteOffset"] % 4 == 0
        assert bv["byteOffset"] + bv["byteLength"] <= len(bin_chunk)

    total_tris_from_glb = 0
    for prim in prims:
        pos_acc = gltf["accessors"][prim["attributes"]["POSITION"]]
        nrm_acc = gltf["accessors"][prim["attributes"]["NORMAL"]]
        uv_acc = gltf["accessors"][prim["attributes"]["TEXCOORD_0"]]
        idx_acc = gltf["accessors"][prim["indices"]]

        assert pos_acc["count"] > 0
        assert pos_acc["count"] == nrm_acc["count"] == uv_acc["count"]
        assert idx_acc["count"] > 0 and idx_acc["count"] % 3 == 0
        total_tris_from_glb += idx_acc["count"] // 3

        # Exact min/max check on POSITION binary floats
        assert len(pos_acc["min"]) == 3 and len(pos_acc["max"]) == 3
        bv = gltf["bufferViews"][pos_acc["bufferView"]]
        assert pos_acc["componentType"] == COMPONENT_FLOAT
        xs, ys, zs = [], [], []
        for v_i in range(pos_acc["count"]):
            x, y, z = struct.unpack_from("<fff", bin_chunk, bv["byteOffset"] + v_i * 12)
            xs.append(x)
            ys.append(y)
            zs.append(z)
        assert pos_acc["min"] == [min(xs), min(ys), min(zs)]
        assert pos_acc["max"] == [max(xs), max(ys), max(zs)]

        # Verify index bounds are valid
        idx_bv = gltf["bufferViews"][idx_acc["bufferView"]]
        fmt_char = "H" if idx_acc["componentType"] == COMPONENT_UNSIGNED_SHORT else "I"
        assert idx_acc["componentType"] in (COMPONENT_UNSIGNED_SHORT, COMPONENT_UNSIGNED_INT)
        indices = struct.unpack_from(f"<{idx_acc['count']}{fmt_char}", bin_chunk, idx_bv["byteOffset"])
        assert min(indices) >= 0
        assert max(indices) < pos_acc["count"]
        assert idx_acc["min"] == [min(indices)]
        assert idx_acc["max"] == [max(indices)]

    # Building 1 (4-gon): 8 wall + 2 roof = 10 tris
    # Building 2 (4-gon): 8 wall + 2 roof = 10 tris
    # Building 3 (6-gon): 12 wall + 4 roof = 16 tris
    # Ground quad (4-gon): 2 tris
    # Total = 38 tris
    assert total_tris_from_glb == 38
    assert summary["stats"]["total_tris"] == 38

    # 5. Verify semantic metadata JSON has zero GTA V prop names or server branding
    meta_text = out_meta.read_text(encoding="utf-8")
    meta_data = json.loads(meta_text)
    assert meta_data["engine_agnostic"] is True
    assert meta_data["stats"]["total_tris"] == 38
    assert len(meta_data["prop_sockets"]) == 3
    assert set(meta_data["collision_tags"]) == {
        "collision_masonry_wall",
        "collision_glass_curtain",
        "collision_concrete_wall",
        "collision_roof_tar",
        "collision_ground_asphalt",
    }

    low = meta_text.lower()
    for forbidden in (
        "prop_streetlight",
        "prop_fire_hydrant",
        "prop_traffic",
        "prop_bench",
        "prop_dumpster",
        "hei_prop_",
        "the" + " towns",
        "towns" + " rp",
        "windy" + " city",
        "gtav",
        "fivem",
    ):
        assert forbidden not in low
    for sock in meta_data["prop_sockets"]:
        assert not sock["socket"].lower().startswith("prop_")


def test_source_water_cells_emit_water_not_asphalt(tmp_path: Path):
    """A source water cell must survive Master IR as a semantic, non-solid surface."""
    grid = {
        "n": 2,
        "z": [0.0] * 9,
        # Row-major cells: the upper-right cell is source-backed water.
        "surface": ["land", "land", "land", "water"],
    }
    spec = {
        "block_id": "shoreline_test_hd",
        "district_id": "city",
        "buildings": [],
        "ground_quad": {
            "footprint_xy": [[0.0, 0.0], [20.0, 0.0], [20.0, 20.0], [0.0, 20.0]],
            "grid": grid,
        },
        "prop_sockets": [],
    }
    out_glb, out_meta = tmp_path / "shoreline.glb", tmp_path / "shoreline.json"
    summary = export_block_glb(spec, out_glb, out_meta)
    _raw, gltf, _bin = _unpack_glb(out_glb)
    materials = [m["name"] for m in gltf["materials"]]
    primitive_materials = {materials[p["material"]] for p in gltf["meshes"][0]["primitives"]}

    assert "WaterSurface" in materials
    assert {"Ground_Asphalt", "WaterSurface"} <= primitive_materials
    assert any(p["material"] == "WaterSurface" and p["collision_tag"] == "collision_none"
               for p in summary["primitives"])


def test_sampler_only_ground_patch_is_not_rendered(tmp_path: Path):
    """QA terrain samplers may drape overlays without leaking a second base surface."""
    hidden = {
        "footprint_xy": [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0], [0.0, 10.0]],
        "grid": {"n": 1, "z": [0.0, 0.0, 0.0, 0.0], "surface": ["asphalt"]},
        "render_surface": False,
    }
    backdrop = {
        "footprint_xy": [[-20.0, -20.0], [20.0, -20.0], [20.0, 20.0], [-20.0, 20.0]],
        "grid": {"n": 1, "z": [-0.5, -0.5, -0.5, -0.5], "surface": ["concrete"]},
    }
    out = tmp_path / "sampler_only.glb"
    export_block_glb({"block_id": "sampler_only", "district_id": "qa", "buildings": [],
                      "ground_quad": [hidden, backdrop], "prop_sockets": []}, out)
    _raw, gltf, _bin = _unpack_glb(out)
    materials = [m["name"] for m in gltf["materials"]]
    primitive_materials = {materials[p["material"]] for p in gltf["meshes"][0]["primitives"]}
    assert primitive_materials == {"Ground_Concrete"}


def test_export_block_glb_enforces_triangle_budget_and_clean_ip(tmp_path: Path):
    spec = {
        "block_id": "budget_test",
        "district_id": "manhattan",
        "buildings": [
            {
                "btype": "brick",
                "base_z": 0.0,
                "height": 10.0,
                "footprint_xy": [0.0, 0.0, 10.0, 0.0, 10.0, 10.0, 0.0, 10.0],
            }
        ],
    }

    with pytest.raises(ValueError, match="exceeds triangle budget"):
        export_block_glb(spec, tmp_path / "over_budget.glb", max_tris=5)

    dirty_ip_spec = {
        **spec,
        "prop_sockets": [
            {"socket": "prop_streetlight_01", "x": 1.0, "y": 1.0, "z": 0.0, "heading_deg": 0.0}
        ],
    }
    with pytest.raises(ValueError, match="Clean-IP violation"):
        export_block_glb(dirty_ip_spec, tmp_path / "dirty_ip.glb")
