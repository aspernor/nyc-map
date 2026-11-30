"""The GIS fetcher must preserve explicit scope centres without legacy cropping."""
from __future__ import annotations

import json
from pathlib import Path

from src.gis.contiguous_rebuild import load_scope, plan_scope_tiles
from src.gis.fetch_nyc_planimetric import (
    _stable_row_key,
    _valid_checkpoint_rows,
    _valid_window_cache,
    _window_request_key,
    _write_window_cache_key,
    compute_tile_real_windows,
)


ROOT = Path(__file__).resolve().parents[1]


def test_contiguous_plan_windows_keep_every_declared_source_centre(tmp_path: Path):
    tiles = plan_scope_tiles(load_scope("sugar_hill", ROOT / "config" / "districts.json"))
    plan_path = tmp_path / "scope_tiles.json"
    plan_path.write_text(json.dumps(tiles), encoding="utf-8")

    windows = compute_tile_real_windows(tiles_path=plan_path, out_path=tmp_path / "windows.json")

    assert len(windows) == len(tiles)
    for tile in tiles:
        window = windows[str(tile["id"])]
        assert window["rc_win"] == tile["rc"]
        assert window["gc"] == tile["gc"]
        assert window["is_project"] is False
        assert window["scope_id"] == "sugar_hill"


def test_contiguous_window_contains_rotated_tile_corners(tmp_path: Path):
    """The request bbox must contain all four corners of the U/V-aligned cell."""
    scope = load_scope("sugar_hill")
    tiles = plan_scope_tiles(scope)
    plan_path = tmp_path / "tiles.json"
    plan_path.write_text(json.dumps(tiles), encoding="utf-8")
    windows = compute_tile_real_windows(tiles_path=plan_path, out_path=tmp_path / "windows.json")

    from src.gis.contiguous_rebuild import _common

    from_uv, to_ll, to_uv, _to_xy = _common()
    tile = tiles[0]
    ru, rv = to_uv(*tile["rc"])
    lat_min, lon_min, lat_max, lon_max = windows[str(tile["id"])]["bbox_ll"]
    for du in (-70.0, 70.0):
        for dv in (-70.0, 70.0):
            lat, lon = to_ll(*from_uv(ru + du, rv + dv))
            assert lat_min <= lat <= lat_max
            assert lon_min <= lon <= lon_max


def test_window_cache_key_rejects_old_source_coverage_and_preserves_it(tmp_path: Path):
    current = [{"tid": 1, "bbox_ll": [40.0, -74.0, 40.1, -73.9], "rc_win": [0, 0], "tile_size_m": 140}]
    changed = [{"tid": 1, "bbox_ll": [40.0, -74.0, 40.2, -73.8], "rc_win": [0, 0], "tile_size_m": 140}]
    old_key, new_key = _window_request_key(current), _window_request_key(changed)
    assert old_key != new_key
    cache = tmp_path / "sidewalks.jsonl"
    cache.write_text(json.dumps({"geometry": "x" * 1200}) + "\n", encoding="utf-8")
    _write_window_cache_key(cache, old_key)
    assert _valid_window_cache(cache, old_key) is True
    assert _valid_window_cache(cache, new_key) is False
    assert not cache.exists()
    assert list(tmp_path.glob("sidewalks.jsonl.stale_*"))


def test_stable_row_key_is_independent_of_json_field_order():
    assert _stable_row_key({"the_geom": {"a": [1, 2]}, "physicalid": "7"}) == _stable_row_key(
        {"physicalid": "7", "the_geom": {"a": [1, 2]}}
    )


def test_invalid_api_text_cache_archives_its_checkpoints(tmp_path: Path):
    """An API error object must never become reusable JSONL source geometry."""
    cache = tmp_path / "plazas.jsonl"
    checkpoints = tmp_path / ".ckpt_plazas"
    checkpoints.mkdir()
    (checkpoints / "b_0000.jsonl").write_text('"message"\n"errorCode"\n', encoding="utf-8")
    cache.write_text('"message"\n"errorCode"\n', encoding="utf-8")

    assert _valid_checkpoint_rows(checkpoints / "b_0000.jsonl") is False
    assert _valid_window_cache(cache, "scope-key", checkpoint_dir=checkpoints) is False
    assert not checkpoints.exists()
    assert list(tmp_path.glob(".ckpt_plazas.stale_invalid*"))
