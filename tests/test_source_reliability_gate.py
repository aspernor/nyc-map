from __future__ import annotations

from src.gis.source_reliability_gate import evaluate_sample


def _square(x0: float, y0: float, size: float) -> list[list[float]]:
    return [[x0, y0], [x0 + size, y0], [x0 + size, y0 + size], [x0, y0 + size]]


def _street_tile(*, pavement: bool = True, sidewalk: bool = True, socket_source: str | None = "surveyed_tree_inventory"):
    tile = {
        "rc_win": [100.0, 200.0],
        "buildings": [{"pts": _square(-20, -20, 8), "source_id": "building-a"}],
        "roads": [{"coords": [[-25, 0], [25, 0]], "width_m": 10}],
        "road_pavements": [{"outer": [[-25, -5], [25, -5], [25, 5], [-25, 5]]}] if pavement else [],
        "sidewalks": [{"outer": [[-25, 5], [25, 5], [25, 10], [-25, 10]]}] if sidewalk else [],
        "parking_lots": [], "athletic_courts": [],
        # The fixture has an explicitly classified public green verge around
        # the road/building sample.  A bare unclassified remainder is now a
        # deliberate rejection case rather than a silent fallback plane.
        "grass_lawns": [{"outer": _square(-25, -25, 50)}], "water_bodies": [],
        "prop_sockets_local": [{"socket": "tree_street_maple_ny", "lx": 0, "ly": 8, **({"source_layer": socket_source} if socket_source else {})}],
    }
    return {12: tile}


def test_urban_street_gate_accepts_only_source_backed_geometry():
    report = evaluate_sample(
        _street_tile(), tile_id=12, center_xy=(0, 0), span_m=50, elevation_samples=[12.0] * 9,
        reference_manifest={"buildings": [{"source_id": "building-a", "rights_status": "cleared", "coverage": "street_level"}]},
    )
    assert report["geometry_status"] == "source_geometry_ready"
    assert report["visual_reference_status"] == "reference_ready_not_yet_art_validated"
    assert report["release_status"] == "hold_for_rendered_qa"
    assert report["coverage"]["road_pavements"]["area_m2"] == 500.0
    assert report["issues"] == []


def test_gate_rejects_centerline_buffer_as_a_guessed_road():
    report = evaluate_sample(
        _street_tile(pavement=False), tile_id=12, center_xy=(0, 0), span_m=50, elevation_samples=[12.0] * 9,
    )
    assert report["geometry_status"] == "rejected"
    assert "road_boundary_unverified" in {item["code"] for item in report["issues"]}


def test_gate_rejects_unprovenanced_placement_and_missing_elevation():
    report = evaluate_sample(
        _street_tile(socket_source=None), tile_id=12, center_xy=(0, 0), span_m=50, elevation_samples=[],
    )
    codes = {item["code"] for item in report["issues"]}
    assert report["geometry_status"] == "rejected"
    assert {"prop_without_source_provenance", "elevation_source_unavailable"} <= codes


def test_gate_rejects_an_urban_sample_with_generic_ground_remainder():
    features = _street_tile()
    features[12]["grass_lawns"] = []
    report = evaluate_sample(features, tile_id=12, center_xy=(0, 0), span_m=50, elevation_samples=[12.0] * 9,
                             reference_manifest={"buildings": [{"source_id": "building-a", "rights_status": "cleared", "coverage": "street_level"}]})
    codes = {item["code"] for item in report["issues"]}
    assert report["geometry_status"] == "rejected"
    assert "unclassified_ground_surface" in codes


def test_gate_labels_unknown_ground_inside_a_tax_lot_without_accepting_it():
    features = _street_tile()
    features[12]["grass_lawns"] = []
    # A lot boundary improves diagnosis, not visual material certainty.
    features[12]["tax_lot_boundaries"] = [{"outer": _square(-25, -25, 50)}]
    report = evaluate_sample(features, tile_id=12, center_xy=(0, 0), span_m=50, elevation_samples=[12.0] * 9)
    ground = report["coverage"]["source_ground_coverage"]
    assert report["geometry_status"] == "rejected"
    assert ground["unclassified_inside_tax_lots_m2"] > 0.0
    assert ground["unclassified_outside_tax_lots_m2"] == 0.0


def test_gate_reports_a_surveyed_cemetery_without_accepting_it_as_lawn():
    features = _street_tile()
    features[12]["grass_lawns"] = []
    features[12]["surveyed_special_grounds"] = [{
        "outer": _square(-25, -25, 50),
        "kind": "cemetery",
        "name": "Example Cemetery",
        "render_surface": False,
    }]
    report = evaluate_sample(features, tile_id=12, center_xy=(0, 0), span_m=50, elevation_samples=[12.0] * 9)
    assert report["geometry_status"] == "rejected"
    assert report["coverage"]["surveyed_semantic_ground_regions"]["cemetery"] == {"count": 1, "area_m2": 2500.0}
    assert "unclassified_ground_surface" in {item["code"] for item in report["issues"]}


def test_gate_records_missing_facade_reference_without_claiming_visual_acceptance():
    report = evaluate_sample(
        _street_tile(), tile_id=12, center_xy=(0, 0), span_m=30, elevation_samples=[10.0] * 9,
    )
    assert report["geometry_status"] == "source_geometry_ready"
    assert report["visual_reference_status"] == "reference_pending"
    assert report["acceptance"]["visual_fidelity"] == "not_accepted_by_this_report"
    assert "facade_reference_pending" in {item["code"] for item in report["issues"]}
