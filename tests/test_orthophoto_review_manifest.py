from __future__ import annotations

from src.gis.orthophoto_review_manifest import metre_runs


def _square(x0: float, y0: float, size: float) -> list[list[float]]:
    return [[x0, y0], [x0 + size, y0], [x0 + size, y0 + size], [x0, y0 + size]]


def test_metre_review_runs_cover_unclassified_cells_and_keep_semantic_hint():
    # A 2x2 semantic region with no render material remains in the review
    # queue; a label such as cemetery must not make it accepted ground.
    tile = {
        "buildings": [], "road_pavements": [], "sidewalks": [], "parking_lots": [],
        "athletic_courts": [], "grass_lawns": [], "water_bodies": [],
        "surveyed_special_grounds": [{"outer": _square(-2, -2, 2), "kind": "cemetery"}],
    }
    report = metre_runs(7, tile, cell_size_m=1.0)
    assert report["review_cell_count"] > 0
    assert report["unresolved_m2_exact"] > 0
    assert any(row["semantic_hint"] == "cemetery" for row in report["runs"])


def test_metre_review_runs_exclude_an_authoritative_surface():
    tile = {
        "buildings": [], "road_pavements": [{"outer": _square(-68.8, -68.8, 137.6)}],
        "sidewalks": [], "parking_lots": [], "athletic_courts": [], "grass_lawns": [],
        "water_bodies": [], "surveyed_special_grounds": [],
    }
    report = metre_runs(8, tile, cell_size_m=2.0)
    assert report["review_cell_count"] == 0
    assert report["runs"] == []
