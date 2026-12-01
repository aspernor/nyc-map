"""Tests for the procedural PBR library and the district slice exporter."""
from __future__ import annotations

import json
import os
import re
import struct
import sys
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from src.gis.slice_exporter import (  # noqa: E402
    RoadSurfaceIndex,
    _ground_grid,
    _gate_source_facade_details,
    _load_cleared_facade_sources,
    export_district_slice,
)
from src.master_ir.glb_exporter import MATERIAL_ORDER  # noqa: E402
from src.master_ir.pbr_library import PALETTES, generate_pbr_palette  # noqa: E402

BUILD = Path(r"D:\nyc-map-build\master_ir") if os.name == "nt" else Path("/tmp/nyc-map-build/master_ir")
TEX_DIR = BUILD / "textures" / "northeast_brick_limestone_glass"
SLICE_DIR = BUILD / "nyc_midtown_3x3"


@pytest.fixture(scope="module")
def pbr_manifest() -> dict:
    generate_pbr_palette("northeast_brick_limestone_glass", TEX_DIR, 512)
    return json.loads((TEX_DIR / "palette_manifest.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def slice_manifest(pbr_manifest) -> dict:
    export_district_slice(out_dir=SLICE_DIR)
    return json.loads((SLICE_DIR / "slice_manifest.json").read_text(encoding="utf-8"))


def _read_glb(path: Path) -> tuple[dict, bytes]:
    raw = path.read_bytes()
    magic, version, length = struct.unpack_from("<III", raw, 0)
    assert magic == 0x46546C67 and version == 2 and length == len(raw)
    jlen, jtype = struct.unpack_from("<II", raw, 12)
    assert jtype == 0x4E4F534A
    return json.loads(raw[20:20 + jlen]), raw


def test_pbr_maps_exist_sized_seamless_and_listed(pbr_manifest):
    assert len(MATERIAL_ORDER) == 5
    for mat in MATERIAL_ORDER:
        entry = pbr_manifest["materials"][mat]
        for kind in ("albedo", "normal", "orm"):
            fname = entry[kind]
            assert fname == f"{mat}_{kind}.png"
            assert len(entry["sha256"][kind]) == 64
            img = Image.open(TEX_DIR / fname)
            assert img.size == (512, 512) and img.mode == "RGB"
            a = np.asarray(img).astype(float)
            for axis in (0, 1):
                wrap = np.abs(np.take(a, 0, axis=axis) - np.take(a, -1, axis=axis)).mean()
                interior = np.abs(np.diff(a, axis=axis)).mean()
                assert wrap <= 1.5 * interior + 2.0, f"{fname} axis {axis} seam {wrap:.1f} vs {interior:.1f}"
            if kind == "normal":
                assert abs(a[..., 0].mean() - 128) < 6 and abs(a[..., 1].mean() - 128) < 6
                assert a[..., 2].mean() > 200


def test_regional_palettes_differ(tmp_path):
    assert len(PALETTES) >= 3
    hashes = {}
    for name in PALETTES:
        res = generate_pbr_palette(name, tmp_path / name, 128)
        hashes[name] = res["materials"]["WallSurface_Brick"]["sha256"]["albedo"]
    assert len(set(hashes.values())) == len(PALETTES)
    with pytest.raises(ValueError):
        generate_pbr_palette("nonexistent", tmp_path / "x")


def test_real_street_surface_index_does_not_paint_open_ground_as_asphalt():
    roads = RoadSurfaceIndex([[10.0, 0.0, 0.0, 100.0, 0.0]])
    assert roads.contains(50.0, 4.9)
    assert not roads.contains(50.0, 5.2)


def test_contiguous_ground_grid_is_an_elevation_sampler_not_a_generic_grass_mesh():
    class _Ground:
        def height_m(self, _x, _y):
            return 12.0

    result = _ground_grid(0.0, 0.0, [0.0, 0.0, 12.0], _Ground(), 2, source_surface_mode=True)
    assert result["render_surface"] is False
    assert result["grid"]["z"] == [0.0] * 9


def test_source_facade_details_require_an_individual_cleared_reference(tmp_path):
    manifest = tmp_path / "facades.json"
    manifest.write_text(json.dumps({"buildings": [
        {"source_id": "allowed", "rights_status": "cleared", "coverage": "street_level"},
        {"source_id": "wrong_coverage", "rights_status": "cleared", "coverage": "aerial"},
    ]}), encoding="utf-8")
    buildings = [
        {"source_id": "allowed", "facade_recipe": {"family": "rowhouse_brownstone"}},
        {"source_id": "blocked", "facade_recipe": {"family": "mixed_use_streetfront"}},
        {"source_id": "wrong_coverage", "facade_recipe": {"family": "prewar_apartment"}},
    ]

    cleared = _load_cleared_facade_sources(manifest)
    assert cleared == {"allowed"}
    assert _gate_source_facade_details(buildings, cleared) == 1
    assert buildings[0]["facade_details_allowed"] is True
    assert buildings[1]["facade_details_allowed"] is False and "facade_recipe" not in buildings[1]
    assert buildings[2]["facade_details_allowed"] is False and "facade_recipe" not in buildings[2]


def test_slice_manifest_structure(slice_manifest):
    m = slice_manifest
    assert m["slice_id"] == "nyc_midtown_3x3"
    assert len(m["tiles"]) == 9
    assert 401 in {t["tile_id"] for t in m["tiles"]}
    assert m["zones"] and m["slod_block"]
    hd = list((SLICE_DIR / "blocks").glob("block_*_hd.glb"))
    lod = list((SLICE_DIR / "blocks").glob("block_*_lod.glb"))
    assert len(hd) == 9 and len(lod) == 9
    assert (SLICE_DIR / "blocks" / "nyc_midtown_3x3_slod.glb").exists()
    lod_sum = hd_sum = 0
    for t in m["tiles"]:
        hm = json.loads((SLICE_DIR / t["hd_meta"]).read_text(encoding="utf-8"))
        lm = json.loads((SLICE_DIR / t["lod_meta"]).read_text(encoding="utf-8"))
        assert hm["tile_id"] == t["tile_id"] and hm["lod_level"] == "HD"
        assert lm["lod_level"] == "LOD"
        assert hm["world_origin"] == t["world_origin"] == lm["world_origin"]
        assert lm["stats"]["total_tris"] <= hm["stats"]["total_tris"]
        lod_sum += lm["stats"]["total_tris"]
        hd_sum += hm["stats"]["total_tris"]
        assert len(hm["prop_sockets"]) == 9 and lm["prop_sockets"] == []
    assert lod_sum < hd_sum


def test_glbs_valid_local_and_clean_ip(slice_manifest):
    glbs = sorted((SLICE_DIR / "blocks").glob("*.glb"))
    assert len(glbs) == 19
    for g in glbs:
        doc, _ = _read_glb(g)
        meta = json.loads(g.with_suffix(".json").read_text(encoding="utf-8"))
        assert meta["stats"]["within_budget"] is True
        if g.name.endswith("_hd.glb"):
            for acc in doc["accessors"]:
                if acc["type"] == "VEC3" and "min" in acc:
                    assert max(abs(acc["min"][0]), abs(acc["max"][0]),
                               abs(acc["min"][2]), abs(acc["max"][2])) < 250.0
    slod = json.loads((SLICE_DIR / "blocks" / "nyc_midtown_3x3_slod.json").read_text(encoding="utf-8"))
    assert slod["lod_level"] == "SLOD" and slod["world_origin"] == slice_manifest["cluster_origin"]

    for f in SLICE_DIR.rglob("*"):
        if f.is_file():
            assert not re.search(rb"prop_(?!sockets)", f.read_bytes()), f"GTA V prop name in {f.name}"


# --------------------------------------------------------------------------- Phase 2 infrastructure
from src.gis.infrastructure_slicer import build_infrastructure, slice_polyline  # noqa: E402

DUMBO_DIR = BUILD / "nyc_dumbo_bridges_3x3"


def test_infrastructure_slicer_synthetic():
    flat = lambda x, y: 0.0  # noqa: E731
    xway = slice_polyline("xway", {"k": "xway", "c": [0, 0, 300, 0]}, flat)
    decks = [p for p in xway if p["part"] == "deck"]
    pillars = [p for p in xway if p["part"] == "pillar"]
    assert len(decks) >= 9 and pillars
    assert all(p["btype"] == "concrete" and len(p["pts"]) == 4 and p["height"] > 0 for p in xway)
    assert all(abs(d["height"] - 1.8) < 1e-9 for d in decks)
    assert max(d["base_z"] + d["height"] for d in decks) == pytest.approx(8.0, abs=0.1)
    bridge = slice_polyline("bridge", {"k": "bridge", "r": True, "H": 20.0, "c": [0, 0, 400, 0]}, flat)
    assert [p for p in bridge if p["part"] == "deck"] and [p for p in bridge if p["part"] == "pillar"]
    assert all(p["base_z"] == -2.0 for p in bridge if p["part"] == "pillar")
    el = slice_polyline("el", {"k": "el", "c": [0, 0, 200, 0]}, flat)
    assert [p for p in el if p["part"] == "pillar"]
    assert slice_polyline("road", {"c": [0, 0, 10, 0]}, flat) == []


def test_infrastructure_slicer_real_data():
    base = json.loads((REPO / "preview" / "city-base.json").read_text(encoding="utf-8"))
    kinds = {k: [r for r in base if r.get("k") == k] for k in ("bridge", "xway")}
    for k, recs in kinds.items():
        prisms = build_infrastructure(recs, lambda x, y: 0.0)
        assert any(p["part"] == "deck" for p in prisms), k
        assert any(p["part"] == "pillar" for p in prisms), k


@pytest.fixture(scope="module")
def dumbo_manifest(pbr_manifest) -> dict:
    export_district_slice(slice_id="nyc_dumbo_bridges_3x3", center_xy=(-420.0, -1550.0), out_dir=DUMBO_DIR)
    return json.loads((DUMBO_DIR / "slice_manifest.json").read_text(encoding="utf-8"))


def test_dumbo_bridges_slice(dumbo_manifest):
    assert dumbo_manifest["total_infra_spans"] > 0
    assert dumbo_manifest["total_infra_spans"] == sum(t["infra_span_count"] for t in dumbo_manifest["tiles"])
    glbs = sorted((DUMBO_DIR / "blocks").glob("*.glb"))
    assert len(glbs) == 19
    for g in glbs:
        _read_glb(g)
        meta = json.loads(g.with_suffix(".json").read_text(encoding="utf-8"))
        assert meta["stats"]["within_budget"] is True
    hd_spans = sum(json.loads((DUMBO_DIR / t["hd_meta"]).read_text(encoding="utf-8"))["infra_span_count"]
                   for t in dumbo_manifest["tiles"])
    assert hd_spans == dumbo_manifest["total_infra_spans"]


def test_midtown_records_infra_total(slice_manifest):
    assert "total_infra_spans" in slice_manifest
