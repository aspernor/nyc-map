import json

from src.gis.coverage_contract import build_coverage_contract, write_coverage_contract


def _tile(root, *, tile_id=7, spans=0, sockets=None, buildings=2):
    district = root / "sample"
    blocks = district / "blocks"
    blocks.mkdir(parents=True)
    (blocks / "block_7_hd.json").write_text(json.dumps({
        "stats": {"building_count": buildings, "has_ground_quad": True},
        "prop_sockets": sockets or [],
    }))
    (district / "slice_manifest.json").write_text(json.dumps({
        "slice_id": "sample", "tiles": [{"tile_id": tile_id, "world_origin": [10, 20, 3],
        "hd_meta": "blocks/block_7_hd.json", "infra_span_count": spans}],
    }))


def test_contract_covers_ground_with_compact_one_metre_sweeps(tmp_path):
    _tile(tmp_path, spans=2, sockets=[{"socket": "traffic_signal_ny"}], buildings=9)
    contract = build_coverage_contract(tmp_path, tile_span_m=20, ground_resolution_m=1, sweep_swath_m=5,
                                       reference_features_path=None)
    tile = contract["tiles"][0]
    assert contract["summary"] == {
        "tiles": 1, "aerial_frames": 5, "ground_cells_at_required_resolution": 400,
        "pedestrian_frame_samples": 168, "high_priority_tiles": 1, "source_reference_high_findings": 0,
    }
    assert tile["required_ground_cells"] == 400
    assert len(tile["sweep_ids"]) == 8  # four X and four Y strips
    assert tile["priority"] == 7
    assert all(line["sample_spacing_m"] == 1 for line in contract["pedestrian_sweeps"])
    assert {line["axis"] for line in contract["pedestrian_sweeps"]} == {"x", "y"}


def test_contract_accepts_a_standalone_slice_directory(tmp_path):
    _tile(tmp_path)
    contract = build_coverage_contract(tmp_path / "sample", reference_features_path=None)
    assert contract["summary"]["tiles"] == 1


def test_contract_output_is_compact_and_serializable(tmp_path):
    _tile(tmp_path)
    contract = build_coverage_contract(tmp_path, tile_span_m=10, ground_resolution_m=2, sweep_swath_m=20)
    output = write_coverage_contract(contract, tmp_path / "qa")
    raw = json.loads(output.read_text())
    assert raw["coverage_policy"]["required_ground_resolution_m"] == 2
    assert raw["tiles"][0]["acceptance"]["pedestrian_sweeps"] == "all_samples_captured_and_triaged"


def test_contract_carries_real_feature_comparison_obligations(tmp_path):
    _tile(tmp_path, tile_id=9)
    features = {9: {
        "buildings": [{"outer": [[0, 0], [2, 0], [2, 2], [0, 2]]}],
        "sidewalks": [{"outer": [[0, 0], [4, 0], [4, 2], [0, 2]]}],
        "parking_lots": [], "athletic_courts": [], "grass_lawns": [],
        "trees": [{"lx": 1, "ly": 1}], "prop_sockets_local": [{"socket": "traffic_signal_ny"}],
    }}
    reference = tmp_path / "features.pkl"
    with reference.open("wb") as handle:
        import pickle
        pickle.dump(features, handle)
    contract = build_coverage_contract(tmp_path, reference_features_path=reference)
    comparison = contract["tiles"][0]["real_world_reference"]
    assert comparison["available"] is True
    assert comparison["area_m2"]["sidewalks"] == 8.0
    assert comparison["counts"] == {"buildings": 1, "trees": 1, "street_furniture": 1}
    assert "buildings" in comparison["required_visible_classes"]


def test_contract_flags_generic_surfaces_props_that_cannot_match_reference(tmp_path):
    _tile(tmp_path, tile_id=9, sockets=[{"socket": "traffic_signal_ny"}])
    features = {9: {
        "buildings": [], "trees": [{"lx": 1, "ly": 1}], "prop_sockets_local": [],
        "sidewalks": [{"outer": [[0, 0], [4, 0], [4, 2], [0, 2]]}],
        "parking_lots": [{"outer": [[0, 0], [3, 0], [3, 3], [0, 3]]}],
        "athletic_courts": [], "grass_lawns": [{"outer": [[0, 0], [2, 0], [2, 2], [0, 2]]}],
    }}
    reference = tmp_path / "features.pkl"
    with reference.open("wb") as handle:
        import pickle
        pickle.dump(features, handle)
    contract = build_coverage_contract(tmp_path, reference_features_path=reference)
    codes = {item["code"] for item in contract["tiles"][0]["preflight_findings"]}
    assert codes == {
        "missing_reference_sidewalk_surface", "missing_reference_parking_surface",
        "missing_reference_grass_surface", "missing_reference_tree_sockets",
        "traffic_signals_without_intersection_reference",
    }
    assert contract["summary"]["source_reference_high_findings"] == 5
