"""Contract tests for the non-destructive contiguous fidelity-rebuild path."""
from __future__ import annotations

import json
from pathlib import Path

from src.gis.contiguous_rebuild import load_scope, plan_scope_tiles, validate_contiguous_tiles, write_scope_plan


ROOT = Path(__file__).resolve().parents[1]


def test_sugar_hill_scope_is_contiguous_and_one_to_one():
    scope = load_scope("sugar_hill", ROOT / "config" / "districts.json")
    tiles = plan_scope_tiles(scope)

    assert len(tiles) == 25
    assert {tile["source_mode"] for tile in tiles} == {"contiguous_1to1"}
    assert {tile["tile_size_m"] for tile in tiles} == {140.0}
    assert float(scope["horizontal_scale"]) == 1.0
    assert float(scope["vertical_scale"]) == 1.0
    validate_contiguous_tiles(tiles, expected_tile_size_m=140.0)


def test_scope_plan_is_small_declarative_data_and_never_a_resource(tmp_path: Path):
    tiles_path, contract_path = write_scope_plan(
        "sugar_hill", config_path=ROOT / "config" / "districts.json", plan_root=tmp_path
    )
    tiles = json.loads(tiles_path.read_text(encoding="utf-8"))
    contract = json.loads(contract_path.read_text(encoding="utf-8"))

    assert tiles_path.name == "sugar_hill_tiles.json"
    assert len(tiles) == 25
    assert contract["status"] == "planned_not_deployed"
    assert contract["mode"] == "contiguous_1to1"
    assert "city_map_" not in str(tiles_path).lower()
    assert contract["required_paths"]["bare_earth_dem_root"].lower().startswith("d:\\nyc-map-build\\")
