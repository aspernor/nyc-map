from __future__ import annotations

import json

from src.master_ir.glb_exporter import export_block_glb
from targets.fivem_gtav.compiler.compiled_collision_audit import (
    _compiled_hd_ybn_path,
    _resource_asset_namespace,
    audit_compiled_slice,
    compare_bounds,
    expected_ybn_bounds,
)


def test_compare_bounds_allows_small_rounding_error():
    assert compare_bounds((1, 2, 3), (4, 5, 6), (1.02, 1.99, 3), (4, 5.01, 6), tolerance_m=0.05) is None


def test_compare_bounds_reports_world_offset_mismatch():
    result = compare_bounds((100, 200, 4), (220, 340, 40), (0, 0, 4), (120, 140, 40), tolerance_m=0.05)
    assert result is not None
    assert result["delta_min"] == [-100, -200, 0]
    assert result["max_delta_m"] == 200


def test_expected_ybn_bounds_reads_exporter_accessor_extrema(tmp_path):
    glb = tmp_path / "block.glb"
    export_block_glb({
        "block_id": "bounds_test",
        "district_id": "test",
        "buildings": [{"footprint_xy": [[-2, -4], [6, -4], [6, 8], [-2, 8]], "base_z": 3, "height": 11, "btype": "brick"}],
        "ground_quad": None,
    }, glb)
    low, high = expected_ybn_bounds(glb, (100, 200, 7))
    assert low == (98.0, 196.0, 10.0)
    assert high == (106.0, 208.0, 21.0)


def test_resource_asset_namespace_is_optional_and_sanitized(tmp_path):
    assert _resource_asset_namespace(tmp_path) == ""
    (tmp_path / "build_report.json").write_text(
        json.dumps({"asset_namespace": "Fresh-Change_123456"}),
        encoding="utf-8",
    )
    assert _resource_asset_namespace(tmp_path) == "fresh_change"


def test_collision_audit_uses_descriptive_hd_glb_stem_for_qa_slices(tmp_path):
    path = _compiled_hd_ybn_path(
        tmp_path,
        {"hd_glb": "blocks/nyc_sugar_hill_1480611_sample_50m_hd.glb"},
        1480611,
        "qa1480611",
    )
    assert path.name == "nyc_sugar_hill_1480611_sample_50m_hd_qa1480611.ybn"


def test_explicit_slice_audit_does_not_assume_a_resource_directory_name(tmp_path):
    manifest = tmp_path / "slice" / "slice_manifest.json"
    manifest.parent.mkdir()
    manifest.write_text(json.dumps({"slice_id": "stable_slice_name", "tiles": []}), encoding="utf-8")
    resource = tmp_path / "cache_busted_qa_resource"
    (resource / "stream_enhanced").mkdir(parents=True)

    report = audit_compiled_slice(manifest, resource)

    assert report["resource"] == str(resource)
    assert report["scope"] == "explicit_master_ir_hd_glb_vs_fivem_ybn"
    assert report["summary"] == {"errors": 0, "warnings": 0, "issues": 0}
