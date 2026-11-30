import json

from targets.fivem_gtav.qa_capture_suite import build_capture_plan, write_review_index


def _slice(root, slice_id, origins):
    directory = root / slice_id
    directory.mkdir(parents=True)
    (directory / "slice_manifest.json").write_text(json.dumps({"slice_id": slice_id, "tiles": [
        {"tile_id": index + 1, "world_origin": origin} for index, origin in enumerate(origins)
    ]}))


def test_survey_plan_covers_every_deployed_tile_with_fixed_views(tmp_path):
    master, resources = tmp_path / "master", tmp_path / "resources"
    _slice(master, "deployed", [(0, 0, 4), (140, 0, 5)])
    _slice(master, "archived", [(900, 0, 3)])
    (resources / "city_map_deployed" / "stream").mkdir(parents=True)
    plan = build_capture_plan(master, resources, profile="survey")
    assert plan["summary"] == {"slices": 1, "tiles": 2, "views": 7}
    assert {view["kind"] for view in plan["views"][:5]} == {"overview_top", "overview_north", "overview_east", "overview_south", "overview_west"}
    tops = [view for view in plan["views"] if view["kind"] == "tile_top"]
    assert [view["tile_id"] for view in tops] == [1, 2]
    assert all("/" not in view["screenshot"] for view in plan["views"])


def test_full_plan_adds_opposing_tile_obliques_and_writes_index(tmp_path):
    master, resources = tmp_path / "master", tmp_path / "resources"
    _slice(master, "deployed", [(12, 25, 1)])
    (resources / "city_map_deployed" / "stream_enhanced").mkdir(parents=True)
    plan = build_capture_plan(master, resources, profile="full")
    assert plan["summary"]["views"] == 8
    assert {view["kind"] for view in plan["views"]} >= {"tile_top", "tile_ne", "tile_sw"}
    out = tmp_path / "qa"
    write_review_index(plan, out)
    assert (out / "capture_plan.json").is_file()
    assert "FiveM visual QA" in (out / "index.html").read_text()


def test_inspection_plan_has_overlapping_ground_grid_and_low_obliques(tmp_path):
    master, resources = tmp_path / "master", tmp_path / "resources"
    _slice(master, "deployed", [(12, 25, 1)])
    (resources / "city_map_deployed" / "stream_enhanced").mkdir(parents=True)
    plan = build_capture_plan(master, resources, profile="inspection")
    # Five overview + one context nadir + two medium obliques + nine ground
    # cells + four low obliques.  This gives every tile explicit, fixed
    # coverage rather than relying on one cloud-level aerial capture.
    assert plan["summary"]["views"] == 21
    assert sum(view["kind"] == "tile_ground_cell" for view in plan["views"]) == 9
    assert {view["kind"] for view in plan["views"]} >= {"tile_low_ne", "tile_low_nw", "tile_low_se", "tile_low_sw"}
    assert plan["capture_baseline"] == "clear_noon"
    assert plan["inspection"]["cell_resolution_m"] < 0.1
