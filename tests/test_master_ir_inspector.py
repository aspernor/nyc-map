import json

from src.gis.master_ir_inspector import build_inspector_manifest, write_master_ir_inspector


def test_writes_actual_asset_paths_and_reports(tmp_path):
    master = tmp_path / "master"
    slice_dir = master / "sample"
    blocks = slice_dir / "blocks"
    blocks.mkdir(parents=True)
    (blocks / "sample_slod.glb").write_bytes(b"glb")
    (blocks / "block_7_hd.glb").write_bytes(b"glb")
    (blocks / "block_7_lod.glb").write_bytes(b"glb")
    (blocks / "block_7_hd.json").write_text(json.dumps({"prop_sockets": [{"socket": "traffic_signal_ny", "x": 1, "y": 2, "z": 3}]}))
    (slice_dir / "slice_manifest.json").write_text(json.dumps({"slice_id": "sample", "cluster_origin": [1, 2, 3], "slod_block": {"glb": "blocks/sample_slod.glb"}, "tiles": [{"tile_id": 7, "world_origin": [4, 5, 6], "hd_glb": "blocks/block_7_hd.glb", "hd_meta": "blocks/block_7_hd.json", "lod_glb": "blocks/block_7_lod.glb", "infra_span_count": 2}]}))
    geometry = tmp_path / "geometry.json"
    geometry.write_text(json.dumps({"issues": [{"tile_id": 7, "severity": "error", "code": "building_overlap"}]}))
    out = tmp_path / "qa" / "inspector"
    manifest = write_master_ir_inspector(master_ir_root=master, resources_root=tmp_path / "resources", out_dir=out, geometry_report_path=geometry, collision_report_path=tmp_path / "missing.json")
    assert manifest["summary"] == {"slices": 1, "deployed_slices": 0, "tiles": 1, "infra_tiles": 1, "source_error_tiles": 1}
    tile = manifest["tiles"][0]
    assert tile["hd_glb"].endswith("master/sample/blocks/block_7_hd.glb")
    assert tile["source_issues"][0]["code"] == "building_overlap"
    assert tile["prop_sockets"] == [{"socket": "traffic_signal_ny", "x": 1.0, "y": 2.0, "z": 3.0}]
    assert (out / "index.html").is_file()
    assert json.loads((out / "inspector_manifest.json").read_text())["tiles"][0]["tile_id"] == 7


def test_marks_deployed_slice_when_stream_exists(tmp_path):
    master = tmp_path / "master"
    slice_dir = master / "sample"
    slice_dir.mkdir(parents=True)
    (slice_dir / "slice_manifest.json").write_text(json.dumps({"slice_id": "sample", "slod_block": {}, "tiles": []}))
    (tmp_path / "resources" / "city_map_sample" / "stream").mkdir(parents=True)
    manifest = build_inspector_manifest(master_ir_root=master, resources_root=tmp_path / "resources", out_dir=tmp_path / "out", geometry_report_path=tmp_path / "none", collision_report_path=tmp_path / "none2")
    assert manifest["slices"][0]["deployed"] is True
