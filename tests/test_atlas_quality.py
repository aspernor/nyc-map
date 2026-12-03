"""Atlas quality layer (scripts/atlas_quality.py) + feature routing in the Studio ingest."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))
sys.path.insert(0, str(REPO / "pipeline" / "scripts"))

import atlas_quality as aq  # noqa: E402
import ingest_studio_exports as ing  # noqa: E402


def _tile(tmp_path, draw):
    im = Image.new("RGB", (200, 200), (150, 148, 144))  # sunlit concrete
    draw(ImageDraw.Draw(im))
    p = tmp_path / "t.png"
    im.save(p)
    return aq.ShadowAwareImage(p, 200, 200)


def test_shadow_mask_and_sunlit_sampling(tmp_path):
    img = _tile(tmp_path, lambda d: d.rectangle((0, 0, 99, 199), fill=(52, 56, 70)))  # blue-shifted cast shadow
    assert img.shadow[100, 20] and not img.shadow[100, 160]
    # A patch straddling the shadow edge samples the sunlit side, not an average of both
    hx, rgb = img.sample_patch(101, 100, radius=4)
    assert rgb[0] > 130 and img.last_meta["method"].startswith("sunlit")
    # Entirely inside the shadow: corrected with the tile's measured sun/shadow gain, flagged as such
    hx, rgb = img.sample_patch(40, 100, radius=3)
    assert img.last_meta["method"] == "shadow_corrected" and rgb[0] > 100


def test_dark_roof_is_not_shadow(tmp_path):
    # Neutral dark tar roof (no blue shift) in a bright tile must stay "sunlit"
    img = _tile(tmp_path, lambda d: d.rectangle((60, 60, 140, 140), fill=(70, 70, 68)))
    assert not img.shadow[100, 100]


def test_ground_cover_classes():
    assert aq._cell_class(np.array([82, 65, 75]), 8.0, 0.0) == "soil"       # leaf-off woodland floor
    assert aq._cell_class(np.array([181, 171, 153]), 3.4, 0.0) == "paved"   # parking lot
    assert aq._cell_class(np.array([172, 102, 102]), 4.8, 0.0) == "paved"   # terracotta pavers
    assert aq._cell_class(np.array([96, 118, 70]), 9.0, 0.0) == "turf"      # spring grass
    assert aq._cell_class(np.array([140, 138, 104]), 8.0, 0.0) == "turf"    # dormant olive-tan turf
    assert aq._cell_class(np.array([150, 150, 150]), 3.0, 0.8) == "shadow"


def test_classify_ground_cover_excludes_buildings(tmp_path):
    img = _tile(tmp_path, lambda d: d.rectangle((0, 0, 199, 99), fill=(96, 118, 70)))
    gc = aq.classify_ground_cover(img, [[[0, 100], [199, 100], [199, 199], [0, 199]]], [], (0, 0, 200, 200), 0.5)
    assert gc["fractions"]["turf"] == 1.0 and gc["fractions"]["paved"] == 0.0
    assert gc["components"][0]["class"] == "turf" and gc["components"][0]["area_m2"] > 2000


def _item(tid, iid, cat, name, xy, **kw):
    return {"id": iid, "cat": cat, "name": name, "blender_xy_m": list(xy), **kw}


def test_dedupe_buildings_by_bin_and_props_by_radius():
    ring = [[0, 0], [20, 0], [20, 10], [0, 10]]
    tiles = [
        {"tile_id": "R1C1", "items": [
            _item("R1C1", "B1", "building_structure", "A — Tar Roof", (5, 5), src_key="bin:1", blender_poly_m=[[0, 0], [8, 0], [8, 10], [0, 10]]),
            _item("R1C1", "L1", "light_pole", "NYC Cobra-Head Streetlight Pole (~9m)", (30, 30))]},
        {"tile_id": "R1C2", "items": [
            _item("R1C2", "B1", "building_structure", "A — Light Roof", (12, 5), src_key="bin:1", blender_poly_m=[[4, 0], [20, 0], [20, 10], [4, 10]]),
            _item("R1C2", "L1", "light_pole", "NYC Cobra-Head Streetlight Pole (~9m)", (31.5, 30)),
            _item("R1C2", "L2", "light_pole", "NYC Cobra-Head Streetlight Pole (~9m)", (60, 30))]},
    ]
    feats, st = aq.dedupe_atlas_tiles(tiles, {"bin:1": ring})
    assert st == {"tile_items": 5, "unique_features": 3, "duplicates_marked": 2}
    b = next(f for f in feats if f["cat"] == "building_structure")
    assert b["uid"] == "R1C2:B1" and b["footprint"] == "full" and b["tiles"] == ["R1C1", "R1C2"]
    assert tiles[0]["items"][0]["duplicate_of"] == "R1C2:B1"


def test_building_label_and_named_road_index():
    lab = aq.building_label("WEST 176 STREET", 6, 21.4, "D1", "2009226", 1931)
    assert lab.startswith("West 176 Street — 6-Story Elevator Apartments") and "1931" in lab
    assert aq.building_label("", 3, 10, "", "123", None).startswith("BIN 123")
    idx = aq.NamedRoadIndex([{"name": "Test Avenue", "highway": "residential", "pts": [[0, 0], [100, 0]]},
                             {"name": "", "highway": "footway", "pts": [[0, 5], [10, 5]]}],
                            [{"name": "Sample Park", "ring": [[0, 50], [40, 50], [40, 90], [0, 90]]}])
    assert idx.label(20, 8, "Footway") == "Footway off Test Avenue"
    assert idx.label(20, 70, "Footway") == "Sample Park Footway"
    assert idx.label(20, 500, "Footway") is None


def test_relabel_merged_atlas_from_catalog(tmp_path):
    merged = tmp_path / "m.json"
    it = {"id": "B1", "cat": "building_structure", "name": "6-Story Residential/Civic Building (6F, 21m) — Tar + Brick",
          "src_key": "bin:77", "blender_xy_m": [1, 1],
          "layers": [{"part": "1. Roof Deck (Top)", "hex": "#111111"}, {"part": "2. Exterior Facade Walls", "hex": "#222222"}]}
    merged.write_text(json.dumps({"atlas_tiles": [{"items": [it]}], "features": [dict(it)]}), encoding="utf-8")
    cat = {"77": {"bin": "77", "address": "1 TEST PLACE", "floors": 6, "height_m": 21.0, "bldg_class": "C4",
                  "year_built": 1925, "facade": {"hex": "#8A4B3C", "color_name": "Deep Red / Burgundy Brick", "source": "street_photo_raycast"}}}
    assert aq.relabel_atlas_with_catalog(merged, cat) == {"relabelled": 2, "unmatched": 0}
    out = json.loads(merged.read_text(encoding="utf-8"))["atlas_tiles"][0]["items"][0]
    assert out["name"].startswith("1 Test Place — 6-Story Walk-Up Apartments")
    assert out["layers"][1]["hex"] == "#8A4B3C" and out["layers"][0]["hex"] == "#111111"


def test_native_raw_px():
    assert aq.native_raw_px(70.88, 960) == 466
    assert aq.native_raw_px(500.0, 960) == 960


def test_route_features_covers_every_bucket():
    items = [
        {"src": "atlas", "id": "R1C1:L1", "cat": "light_pole", "name": "NYC Sidewalk Cobra-Head Streetlight Pole (~9m)", "xy": [0, 0]},
        {"src": "atlas", "id": "R1C1:B1", "cat": "building_structure", "name": "1 Test Place — 6-Story", "xy": [5, 5]},
        {"src": "atlas", "id": "R1C1:G1", "cat": "surface_color", "name": "Ground Cover: Turf / Lawn (Leaf-Off) (90 m²)", "xy": [9, 9]},
        {"src": "atlas", "id": "R1C1:F1", "cat": "fence_gate", "name": "Perimeter Fence Line (1.9m High)", "xy": [3, 3], "line": [[0, 0], [9, 0]]},
        {"src": "hero", "id": "H1", "cat": "court_sport", "name": "Basketball Hoop #1", "xy": [1, 1]},
        {"src": "atlas", "id": "R1C1:Z1", "cat": "bench_prop", "name": "Mystery Object", "xy": [2, 2]},
        {"src": "atlas", "id": "R1C1:W1", "cat": "fence_gate", "name": "Perimeter Wall Line (1.6m High)", "xy": [4, 4]},
        {"src": "atlas", "id": "R1C1:Q1", "cat": "fence_gate", "name": "Perimeter Security Bollard (0.9m High)", "xy": [6, 6]},
    ]
    tier1 = [{"source": "studio:atlas:R1C1:L1"}]
    linear = [{"source": "studio:atlas:R1C1:F1", "kind": "fence"}]
    tier2 = [{"source": "studio:hero:H1", "kit": "gooseneck_hoop_ny"}]
    rows, summ = ing.route_features(items, tier1, linear, tier2)
    got = {r["source"].split(":", 2)[2]: (r["bucket"], r["target"]) for r in rows}
    assert got["R1C1:L1"] == ("tier1", "streetlight_cobra_ny")
    assert got["R1C1:B1"] == ("base_world", "buildings")
    assert got["R1C1:G1"] == ("base_world", "ground:cover")
    assert got["R1C1:F1"] == ("tier1_linear", "fence")
    assert got["H1"] == ("tier2", "kit")
    assert not any(r["bucket"] == "tier3" for r in rows)
    assert got["R1C1:W1"] == ("base_world", "terrain:walls")
    assert got["R1C1:Q1"][1] == "bollard_ny"
    assert got["R1C1:Z1"][0] == "unrouted" and summ["unrouted"] == 1 and summ["features"] == 8


def test_extract_items_skips_generator_duplicates():
    doc = {"atlas_tiles": [{"zone_id": "tile_r1_c1", "items": [
        {"id": "L1", "uid": "R1C1:L1", "cat": "light_pole", "name": "Pole", "blender_xy_m": [0, 0], "gps_latlon": [0.0, 0.0]},
        {"id": "L1", "uid": "R1C2:L1", "cat": "light_pole", "name": "Pole", "blender_xy_m": [0, 0], "gps_latlon": [0.0, 0.0],
         "duplicate_of": "R1C1:L1"}]}]}
    items, st = ing.extract_items(doc, (0.0, 0.0))
    assert [i["id"] for i in items] == ["R1C1:L1"] and st["generator_duplicates_skipped"] == 1
