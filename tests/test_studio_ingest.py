"""Phase 4A Studio ingestion guards: origin normalization, BIN-first dedup, dark East Coast palette."""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.gis.studio_ingest import (  # noqa: E402
    address_street,
    clamp_to_palette,
    is_shadow_tainted,
    luma,
    match_buildings,
    normalize_item,
    project_gps,
    roof_bucket,
    street_key,
    wall_bucket,
    WALL_LUMA_RANGE,
)

ORIGIN = (40.8519074, -73.922369)


def test_hero_items_are_reanchored_from_gps():
    gps = [40.8515, -73.9225]
    px, py = project_gps(*gps, ORIGIN)
    # hero export frame is offset ~(-11, -45.7) m from the canonical origin
    item = {"gps_latlon": gps, "blender_xy_m": [px + 11.03, py + 45.7],
            "blender_poly_m": [[px + 11.03, py + 45.7], [px + 12.03, py + 45.7], [px + 12.03, py + 46.7]]}
    g = normalize_item(item, ORIGIN)
    assert abs(g["xy"][0] - round(px, 2)) < 0.01 and abs(g["xy"][1] - round(py, 2)) < 0.01
    assert abs(g["poly"][0][0] - px) < 0.02 and abs(g["poly"][2][1] - (py + 1.0)) < 0.02
    assert normalize_item({"blender_xy_m": [0, 0]}, ORIGIN) is None


def test_bin_first_match_and_empty_bin_duplicates_dropped():
    sq = [[0, 0], [10, 0], [10, 10], [0, 10]]
    site = [{"id": "nyc_1_0", "bin": "1", "ring": sq}, {"id": "nyc_x", "bin": "", "ring": [[20, 0], [30, 0], [30, 10], [20, 10]]}]
    studio = [
        {"building_id": "a", "bin": "1", "footprint_en_m": sq},
        {"building_id": "b", "bin": "", "footprint_en_m": [[0.2, 0], [10, 0], [10, 10], [0.2, 10]]},  # dup of BIN 1
        {"building_id": "c", "bin": "", "footprint_en_m": [[20, 0], [30, 0], [30, 10], [20, 10]]},
    ]
    pairs, stats = match_buildings(studio, site)
    assert stats["bin_matched"] == 1 and stats["dropped_duplicate"] == 1 and stats["iou_matched"] == 1
    assert {(r["building_id"], s["id"]) for r, s in pairs} == {("a", "nyc_1_0"), ("c", "nyc_x")}


def test_shadow_filter_and_palette_clamps():
    assert is_shadow_tainted("#031C3B") and is_shadow_tainted("#00001e")
    assert not is_shadow_tainted("#8B4A3A")
    b, rgb, key = wall_bucket({"hex": "#031C3B", "trim_hex": "#9A5A44", "color_name": "Warm Ochre / Rust Brick"})
    assert key == "trim_hex" and b == "red_brick"
    lo, hi = WALL_LUMA_RANGE
    assert lo - 1e-3 <= luma(clamp_to_palette((1.0, 1.0, 1.0), WALL_LUMA_RANGE, 0.48)) <= hi + 1e-3
    # "weathered" must not read as red brick
    assert wall_bucket({"color_name": "Medium Charcoal / Weathered Gray Masonry"})[0] == "precast_concrete"
    rb, rrgb = roof_bucket({"hex": "#F4F4F2", "color_name": "Bright White Reflective EPDM", "style": "flat_parapet"})
    assert rb == "silver_coated_muted" and luma(rrgb) <= 0.441
    assert roof_bucket({"style": "sloped_shingle", "color_name": "Terracotta Shingle"})[0] == "sloped_shingle"


def test_address_street_keys_match_osm_names():
    assert address_street("67 WEST 176 STREET") == street_key("West 176th Street")
    assert address_street("1786 UNDERCLIFF AVENUE") == street_key("Undercliff Avenue")


def test_loaders_pass_phase4_fields_and_respect_available_materials(tmp_path):
    import json

    from src.gis.tier_placements import (
        apply_material_buckets,
        load_building_enrichment,
        load_building_material_buckets,
        load_tier1_native_placements,
        load_tier2_modular_kit_placements,
    )

    (tmp_path / "tier1_native_placements.json").write_text(json.dumps({"placements": [
        {"socket": "streetlight_cobra_ny", "xy_nu": [1, 2], "auto_orient": True}], "linear_features": []}), encoding="utf-8")
    (tmp_path / "tier2_modular_kit_placements.json").write_text(json.dumps({"placements": [
        {"kit": "stoop_ny", "xy_nu": [1, 2], "heading_deg": 90, "building_id": "b1", "n_steps": 6}]}), encoding="utf-8")
    (tmp_path / "building_material_buckets.json").write_text(json.dumps({"buildings": {
        "b1": {"wall": "painted_stucco", "roof": "silver_coated_muted", "wall_material": "WallSurface_Siding_SlateBlue",
               "roof_material": "RoofSurface_SilverCoat"}}}), encoding="utf-8")
    (tmp_path / "studio_building_enrichment.json").write_text(json.dumps({"buildings": {"b1": {"typology": "detached_house"}}}), encoding="utf-8")
    t1, _ = load_tier1_native_placements(tmp_path)
    assert t1[0]["auto_orient"] is True
    t2, _ = load_tier2_modular_kit_placements(tmp_path, known_kits={"stoop_ny"})
    assert t2[0]["params"] == {"building_id": "b1", "n_steps": 6}
    enr, st = load_building_enrichment(tmp_path)
    assert st["state"] == "loaded" and enr["b1"]["typology"] == "detached_house"
    bk, _ = load_building_material_buckets(tmp_path, [])
    b = [{"id": "b1"}]
    apply_material_buckets(b, bk, available_materials={"WallSurface_Siding_SlateBlue", "RoofSurface_SilverCoat"})
    assert b[0]["wall_material"] == "WallSurface_Siding_SlateBlue" and b[0]["roof_material"] == "RoofSurface_SilverCoat"
    b = [{"id": "b1"}]
    apply_material_buckets(b, bk, available_materials={"WallSurface_Concrete_Plain", "RoofSurface_Tar"})
    assert b[0]["wall_material"] == "WallSurface_Concrete_Plain" and b[0]["roof_material"] == "RoofSurface_Tar"


def test_tier1_auto_orient_points_cobra_arm_at_the_road():
    import json

    from shapely.geometry import box

    from targets.fivem_gtav.compiler.compile_mlo import tier1_auto_heading, tier1_family
    from targets.fivem_gtav.compiler.prop_orientation import front_vector, load_orientation

    orient = load_orientation(json.loads((REPO / "targets" / "fivem_gtav" / "prop_map.json").read_text(encoding="utf-8")))
    road = box(-50, -20, 50, 0)
    h = tier1_auto_heading(orient, "prop_streetlight_03", 3.0, 1.8, road, 0.0)
    assert front_vector(orient, "prop_streetlight_03", h)[1] < -0.99
    assert tier1_auto_heading(orient, "prop_streetlight_03", 3.0, 40.0, road, 33.0) == 33.0  # too far: keep row heading
    assert tier1_family("streetlight_double_ny") == tier1_family("streetlight_cobra_ny") == "streetlight"
    assert tier1_family("tree_street_maple_ny") == tier1_family("urban_tree_ny") == "tree"


def test_ingest_finds_atlas_generator_output_under_builds(tmp_path, monkeypatch):
    import importlib.util

    spec = importlib.util.spec_from_file_location("ingest_studio_exports", REPO / "pipeline" / "scripts" / "ingest_studio_exports.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    site_gis = tmp_path / "refs" / "slot_x" / "site_gis"
    atlas = tmp_path / "builds" / "slot_x" / "qa_refs" / "atlas"
    site_gis.mkdir(parents=True)
    atlas.mkdir(parents=True)
    monkeypatch.setattr(mod, "ATLAS_BUILDS_DIR", tmp_path / "builds")
    assert mod.studio_slot_file("slot_x", site_gis, "full_slice_complete.json") is None
    (atlas / "slot_x_full_slice_complete.json").write_text("{}", encoding="utf-8")
    assert mod.studio_slot_file("slot_x", site_gis, "full_slice_complete.json") == atlas / "slot_x_full_slice_complete.json"
    (site_gis / "slot_x_full_slice_complete.json").write_text("{}", encoding="utf-8")  # curated site_gis copy wins
    assert mod.studio_slot_file("slot_x", site_gis, "full_slice_complete.json") == site_gis / "slot_x_full_slice_complete.json"
