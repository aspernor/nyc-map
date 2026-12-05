"""Project ROME Option A v6 world atlas spec, POI & Liberty 1:1 layout tests."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon, box

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

SPEC = REPO / "docs" / "world_atlas_spec.json"

EXPECTED_IDS = [
    "bx_rpt", "bx_highbridge", "bx_mott_haven", "bx_courtlandt", "bx_morrisania", "bx_soundview", "bx_gunhill",
    "mn_wash_heights", "mn_sugar_hill", "mn_st_nicholas", "mn_wagner", "mn_baruch", "mn_two_bridges",
    "bk_marcy", "bk_bushwick", "bk_red_hook", "bk_crown_heights", "bk_brownsville", "bk_east_ny", "bk_flatbush", "bk_coney_island",
    "qn_astoria", "qn_queensbridge", "qn_sunnyside", "qn_woodside", "qn_jackson_hts", "qn_corona_lefrak", "qn_ridgewood",
    "hub_fordham", "hub_125th", "hub_midtown", "hub_midtown_civic", "hub_fulton_atlantic", "hub_steinway",
    "si_st_george", "si_mariners_harbor", "nj_jersey_city", "nj_fort_lee",
]


def _spec() -> dict:
    return json.loads(SPEC.read_text(encoding="utf-8"))


def test_all_38_zone_ids_present_in_roster_order():
    zones = _spec()["zones"]
    assert [z["id"] for z in zones] == EXPECTED_IDS
    assert [z["n"] for z in zones] == list(range(1, 39))
    assert len(set(EXPECTED_IDS)) == 38


def test_zone_types_and_groups():
    zones = _spec()["zones"]
    types = [z["type"] for z in zones]
    assert types.count("turf") == 28 and types.count("hub") == 6 and types.count("safe_zone") == 4
    expected_counts = (("bronx", "bx_", 7), ("manhattan", "mn_", 6), ("brooklyn", "bk_", 8), ("queens", "qn_", 7))
    for grp, prefix, cnt in expected_counts:
        members = [z for z in zones if z["group"] == grp]
        assert len(members) == cnt and all(z["id"].startswith(prefix) and z["type"] == "turf" for z in members)
    assert any(z["id"] == "hub_midtown" for z in zones)
    for z in zones:
        assert z["name"] and z["map_label"] and z["focal_points"], z["id"]
        a = z["anchor"]
        assert ("nycha" in a) or ("latlon" in a) or ("corridor_latlon" in a and a.get("corridor_streets")), z["id"]


def test_all_26_city_pois_configured():
    pois = _spec()["pois"]
    assert len(pois) == 26
    kinds = [p["kind"] for p in pois]
    assert kinds.count("hospital") == 4
    assert kinds.count("police") == 5
    assert kinds.count("prison") == 1
    assert kinds.count("industrial") == 3
    assert kinds.count("helipad") == 3
    assert kinds.count("subway") == 10
    assert any(p["landmass"] == "rikers" and p["kind"] == "prison" for p in pois)


def test_map_labels_are_geographic_only():
    banned = ("HOUSES", "TOWERS", "NYCHA", "NYPD", "LEFRAK", "POLO GROUNDS", "EBBETS", "RIVER PARK", "QUEENSBRIDGE")
    for z in _spec()["zones"]:
        assert not any(b in z["map_label"].upper() for b in banned), z["id"]


def test_option_a_landmass_mapping_covers_all_38_zones():
    from src.gis import world_atlas_compress as wc

    assert set(wc.LANDMASS_OF_ZONE.keys()) == set(EXPECTED_IDS)
    assert set(wc.LANDMASS_OF_ZONE.values()) == {"bronx", "manhattan", "bk_qn", "staten_island", "new_jersey"}
    assert "rikers" in wc.LANDMASS_ORDER


def test_v6_rigid_1to1_packing_is_fold_free_and_order_preserving():
    from src.gis import world_atlas_compress as wc

    polys = {
        f"z{i}": box(585000 + i * 350.0, 4505000 + i * 900.0, 585300 + i * 350.0, 4505300 + i * 900.0)
        for i in range(5)
    }
    lay = wc.build_layout(polys, (580000.0, 4500000.0, 595000.0, 4520000.0))
    st = lay.stats
    assert st["compression_mode"] == "liberty_8km2_1to1_seam_carved_nyc_silhouette"
    assert st["inverted_triangles"] == 0 and st["hull_overlaps"] == 0 and st["fold_fraction"] == 0.0
    assert st["rigid_zone_scale"] == 1.0 and st["rigid_zone_rotation_deg"] == 0.0
    for z, p in polys.items():
        pts = np.asarray(p.exterior.coords)
        w = wc.warp_points(lay, pts)
        assert np.abs(w - (pts + np.array(lay.offsets[z]))).max() < 1e-6
    ys = [lay.zone_layout_poly(f"z{i}").centroid.y for i in range(5)]
    assert ys == sorted(ys), f"North-South order inverted: {ys}"


def test_v6_fill_holes_closes_inland_puddles():
    from src.gis import world_atlas_network as wn

    outer = [(0, 0), (500, 0), (500, 500), (0, 500)]
    hole = [(200, 200), (260, 200), (260, 260), (200, 260)]
    p = Polygon(outer, [hole])
    assert len(p.interiors) == 1
    filled = wn._fill_holes(p)
    assert len(filled.interiors) == 0
    assert abs(filled.area - 250000.0) < 1.0


def test_layout_relax_separates_overlapping_clusters():
    from src.gis import world_atlas_compress as wc

    boxes = np.array([[-150, -150, 150, 150]] * 4, dtype=float)
    targets = np.array([[0, 0], [10, 0], [0, 10], [5, 5]], dtype=float)
    pos = wc._relax(boxes, targets, gap=100.0, half=3200.0, iters=3000)
    placed = [box(x - 150, y - 150, x + 150, y + 150) for x, y in pos]
    for i in range(4):
        for j in range(i + 1, 4):
            assert placed[i].intersection(placed[j]).area < 1.0


def test_mrr_dims_rotated_rectangle():
    from shapely import affinity
    from src.gis.world_atlas import mrr_dims

    r = affinity.rotate(box(0, 0, 300, 120), 29, origin="centroid")
    s, l = mrr_dims(r)
    assert abs(s - 120) < 0.5 and abs(l - 300) < 0.5
