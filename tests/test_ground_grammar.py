"""NYC Ground & Material Grammar (src/gis/ground_grammar.py): rule-based, no slot ids."""
from __future__ import annotations

import glob
import json
import math
from pathlib import Path

import pytest
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

from src.gis import ground_grammar as gg

REPO = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------------------------- streets

def _road(highway: str, y: float = 0.0, width: float = 10.0) -> dict:
    return {"highway": highway, "width_m": width, "pts": [[-100.0, y], [100.0, y]]}


def _bed(y: float = 0.0, width: float = 10.0):
    return box(-100, y - width / 2, 100, y + width / 2)


def _band_depth(band, x: float = 0.0, y0: float = 5.0) -> float:
    """How far the band reaches beyond the roadbed edge (y = 5) at x."""
    probe = LineString([(x, y0), (x, y0 + 20)])
    return probe.intersection(band).length


def test_road_class_and_lot_family():
    assert gg.road_class("residential") == "local"
    assert gg.road_class("secondary") == "arterial"
    assert gg.road_class("footway") is None
    fam = {c: gg.lot_family(c) for c in ("A1", "B2", "C0", "C3", "C1", "D6", "D3", "C4", "C7", "D1", "W1", "Q9", "M1",
                                         "G6", "G2", "E1", "F5", "V0", "K4", "S2", "U6", "")}
    assert fam["A1"] == fam["B2"] == fam["C0"] == fam["C3"] == fam["C1"] == "res_lowrise"
    assert fam["D6"] == fam["D3"] == "campus"
    assert fam["C4"] == fam["D1"] == "court" and fam["C7"] == "court"
    assert fam["W1"] == "school" and fam["Q9"] == fam["M1"] == "institutional"
    assert fam["G6"] == "parking" and fam["G2"] == fam["E1"] == fam["F5"] == "industrial"
    assert fam["V0"] == "vacant" and fam["K4"] == fam["S2"] == "commercial"
    assert fam["U6"] == fam[""] == "other"


def test_street_band_is_frontage_aware():
    bed = _bed()
    band_local, _ = gg.street_band([_road("residential")], bed, [])
    band_art, _ = gg.street_band([_road("secondary")], bed, [])
    assert _band_depth(band_local) == pytest.approx(2.4, abs=0.05)
    assert _band_depth(band_art) == pytest.approx(4.0, abs=0.05)
    # a local street fronted by storefront lots is a commercial corridor: concrete to the wall
    shops = [{"bbl": str(i), "poly": box(-100 + 20 * i, 5, -80 + 20 * i, 30), "bldgclass": "K4"} for i in range(10)]
    band_comm, st = gg.street_band([_road("residential")], bed, shops)
    assert st["commercial_corridors"] == 1
    assert _band_depth(band_comm) == pytest.approx(4.0, abs=0.05)
    # motorways never get a sidewalk band of their own
    band_hw, st_hw = gg.street_band([_road("motorway")], bed, [])
    assert "highway" not in st_hw["segments"]


# ---------------------------------------------------------------------------------------------- parcels

def _house_lot(x0: float, *, width: float = 12.0, depth: float = 30.0, setback: float = 5.0, house_w: float = 7.0,
               house_d: float = 10.0, left_gap: float = 1.0, cls: str = "A1", bbl: str = "1"):
    """Lot fronting a street at y = 5 (roadbed y < 5, band 2.4 m -> lot line at y = 7.4)."""
    lot = box(x0, 7.4, x0 + width, 7.4 + depth)
    house = box(x0 + left_gap, 7.4 + setback, x0 + left_gap + house_w, 7.4 + setback + house_d)
    return {"bbl": bbl, "poly": lot, "bldgclass": cls}, house


def _street():
    band, _ = gg.street_band([_road("residential")], _bed(), [])
    return band


def test_detached_house_front_yard_walkway_driveway_and_green_rear():
    street = _street()
    lot, house = _house_lot(0.0)
    green = box(-50, 20, 50, 60)  # land cover: the whole back of the block is grass
    res = gg.partition_lots([lot], buildings_u=house, street_band_u=street, green_u=green)
    k = res["kinds"]
    for kind in ("walkway", "driveway", "front_turf", "rear_turf", "patio"):
        assert kind in k, kind
    # walkway: 1.4 m wide, from the lot line to the door
    wb = k["walkway"].bounds
    assert wb[2] - wb[0] == pytest.approx(gg.WALKWAY_W_M, abs=0.05)
    assert wb[1] == pytest.approx(7.4, abs=0.1) and wb[3] >= 12.3
    # driveway: on the wide side (right gap = 4 m), 2.5..3.0 m wide, paved past the house
    db = k["driveway"].bounds
    assert gg.DRIVEWAY_MIN_W_M - 0.01 <= db[2] - db[0] <= gg.DRIVEWAY_MAX_W_M + 0.01
    assert db[0] >= 8.0 and db[3] > 7.4 + 5.0 + 10.0
    # detached on a deep setback: turf front yard (default landscaped), a yard tree, patio on the rear wall
    pb = k["patio"].bounds
    assert pb[1] == pytest.approx(7.4 + 5 + 10 - 0.2, abs=0.25) and pb[3] - pb[1] <= gg.PATIO_DEPTH_M + 0.25
    assert any(p["socket"] in (gg.SHRUB_SOCKET, gg.YARD_TREE_SOCKET) for p in res["placements"])
    # kinds are disjoint and never cover the house or the street band
    allk = list(k.values())
    for i in range(len(allk)):
        assert allk[i].intersection(house).area < 1e-6
        assert allk[i].intersection(street).area < 1e-6
        for j in range(i + 1, len(allk)):
            assert allk[i].intersection(allk[j]).area < 1e-6
    assert res["fence_keep_out"].contains(k["driveway"].representative_point())


def test_paved_rear_without_green_vote_and_attached_row_front_bed():
    street = _street()
    lot, house = _house_lot(0.0, width=6.0, house_w=6.0, left_gap=0.0, setback=2.0, cls="B1")
    res = gg.partition_lots([lot], buildings_u=house, street_band_u=street, green_u=Polygon())
    k = res["kinds"]
    assert "rear_paved" in k and "rear_turf" not in k and "driveway" not in k
    assert "front_bed" in k  # attached, no green vote, setback >= 1.2 m -> mulch / hedge bed
    assert res["lot_styles"][0][1] == "low_iron_fence"
    # C1 walk-ups: residential front, court rule behind (dark paving unless >= 35 % green)
    lot2, house2 = _house_lot(0.0, width=6.0, house_w=6.0, left_gap=0.0, setback=2.0, cls="C1")
    green_small = box(0, 25, 6, 28)  # ~25 % of the rear yard
    k2 = gg.partition_lots([lot2], buildings_u=house2, street_band_u=street, green_u=green_small)["kinds"]
    assert "court_paved" in k2 and "rear_turf" not in k2


def test_campus_school_parking_vacant_families():
    street = _street()
    camp = {"bbl": "c", "poly": box(0, 7.4, 60, 70), "bldgclass": "D6"}
    tower = box(20, 30, 40, 45)
    lawn = box(0, 7.4, 60, 25)
    r = gg.partition_lots([camp], buildings_u=tower, street_band_u=street, green_u=lawn, lawn_u=lawn)
    assert "campus_lawn" in r["kinds"] and "campus_walk" in r["kinds"]
    assert r["lot_styles"] == [(camp["poly"], "knee_rail")]
    assert not r["placements"]  # never a chain-link fence on a campus

    school = {"bbl": "s", "poly": box(0, 7.4, 40, 50), "bldgclass": "W1"}
    r = gg.partition_lots([school], buildings_u=box(5, 12, 35, 25), street_band_u=street, green_u=Polygon())
    assert "play_yard" in r["kinds"] and "entry_plaza" in r["kinds"]
    fence = [p for p in r["placements"] if p["socket"] == gg.LOT_FENCE_SOCKET]
    gates = [p for p in r["placements"] if p["socket"] == gg.SCHOOL_GATE_SOCKET]
    assert fence and len(gates) == 1 and len(fence) + len(gates) == len(r["placements"])
    # the double gate opens the run nearest the street and no chain-link panel stands in its opening
    g = gates[0]
    assert g["panel"] and all(math.hypot(p["xy_nu"][0] - g["xy_nu"][0], p["xy_nu"][1] - g["xy_nu"][1]) > 0.5 for p in fence)

    park = {"bbl": "p", "poly": box(0, 7.4, 30, 40), "bldgclass": "G7"}
    r = gg.partition_lots([park], buildings_u=Polygon(), street_band_u=street, green_u=Polygon())
    assert "lot_parking" in r["kinds"] and len(r["stall_lines"]) >= 6
    assert r["placements"]  # perimeter fence, with an entrance gap at the street
    entrance = Point(15, 7.6)
    assert all(math.hypot(p["xy_nu"][0] - entrance.x, p["xy_nu"][1] - entrance.y) > 1.0 for p in r["placements"])

    vac = {"bbl": "v", "poly": box(0, 7.4, 10, 30), "bldgclass": "V0"}
    r = gg.partition_lots([vac], buildings_u=Polygon(), street_band_u=street, green_u=box(0, 18, 10, 30))
    assert "vacant_gravel" in r["kinds"] and "vacant_dirt" in r["kinds"] and r["placements"]
    # fenced along the street only (never a cage round the whole parcel)
    assert all(p["xy_nu"][1] < 8.5 for p in r["placements"])

    # a big park parcel (Q1) follows the land cover: lawn stays lawn, only non-green ground is re-labelled
    parkq = {"bbl": "q", "poly": box(-90, 7.4, 90, 120), "bldgclass": "Q1"}
    lawn_q = box(-90, 30, 90, 120)
    r = gg.partition_lots([parkq], buildings_u=Polygon(), street_band_u=street, green_u=lawn_q, lawn_u=lawn_q)
    assert r["kinds"]["campus_lawn"].area == pytest.approx(lawn_q.area, rel=0.02)
    assert gg.GROUND_KINDS["grounds_paved"].get("on") == "paved"  # never paves existing park grass


def test_edges_are_deduplicated_across_neighbouring_yards():
    street = _street()
    a, ha = _house_lot(0.0, width=6.0, house_w=6.0, left_gap=0.0, setback=3.0, cls="B1", bbl="a")
    b, hb = _house_lot(6.0, width=6.0, house_w=6.0, left_gap=0.0, setback=3.0, cls="B1", bbl="b")
    green = box(-50, 7.4, 50, 60)
    res = gg.partition_lots([a, b], buildings_u=unary_union([ha, hb]), street_band_u=street, green_u=green)
    edges = gg.grammar_edges(res["kinds"], street, res["lot_styles"])
    assert edges
    # nothing runs along the shared side lot line x = 6 (it would be curbed twice / split one lawn)
    assert not any(abs(e["a"][0] - 6.0) < 0.2 and abs(e["b"][0] - 6.0) < 0.2 for e in edges)
    assert any(e["style"] == "low_iron_fence" for e in edges)  # attached rows: low iron fence on the street side
    assert any(e["style"] == "mow_curb" for e in edges)        # curb along the walkways


def test_tree_pit_is_1p2_by_1p8_along_the_curb():
    pit = Polygon(gg.tree_pit_rect(0.0, 0.0, 1.0, 0.0))
    minx, miny, maxx, maxy = pit.bounds
    assert maxx - minx == pytest.approx(1.8) and maxy - miny == pytest.approx(1.2)
    assert gg.GROUND_KINDS["vacant_dirt"]["material"] == "Ground_Dirt_Mulch"


# ---------------------------------------------------------------------------------------------- materials

def _census():
    p = REPO / "refs" / "studio_exports" / "all_18_mlos_building_colors.json"
    if not p.is_file():
        pytest.skip("studio census not present")
    rows = [b for m in json.loads(p.read_text(encoding="utf-8"))["mlos"] for b in m.get("buildings") or []]
    return rows


def test_every_facade_and_roof_name_is_mapped_and_key_families_stay_distinct():
    rows = _census()
    facades = {r["facade_color_name"] for r in rows}
    roofs = {r["roof_color_name"] for r in rows}
    assert len(facades) == 19 and len(roofs) == 9
    assert all(gg.facade_material(n) for n in facades)
    assert all(gg.roof_material(n) for n in roofs)
    distinct = ["Carved Brownstone Masonry", "Limestone / Cream Buff Masonry", "Cream / Warm Beige Vinyl Siding or Stucco",
                "Warm Tan Brick & Siding", "Warm Terracotta / Peach Stucco or Brick", "Dark Charcoal / Deep Slate Masonry"]
    mats = [gg.facade_material(n) for n in distinct]
    assert all(len(m) == 1 for m in mats)
    flat = [m[0] for m in mats]
    assert len(set(flat)) == len(flat)
    others = {m for n in facades - set(distinct) for m in gg.facade_material(n)}
    assert not set(flat) & others
    assert gg.roof_material("Bright White Reflective EPDM / Silicone Roof") == "RoofSurface_Membrane_Weathered"
    shingles = {gg.roof_material(n) for n in roofs if "Shingle" in n}
    assert len(shingles) == 3
    # the clamp: every grammar material stays inside the muted overcast envelope
    for name, rgb in gg.MATERIAL_MEAN_RGB.items():
        luma = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
        assert 0.10 <= luma <= 0.50, name


def test_studio_ingest_uses_the_grammar_tables():
    from src.gis.studio_ingest import nearest_bucket_material, roof_bucket_material

    assert nearest_bucket_material("dark_brown_brick", (0.3, 0.2, 0.15), "Carved Brownstone Masonry") == "WallSurface_Brownstone"
    assert nearest_bucket_material("tan_yellow_brick", None, "Limestone / Cream Buff Masonry") == "WallSurface_Limestone"
    # "... Stucco or Brick": a house is stucco, a 33-storey tower is brick (bx_rpt D6 tower regression)
    peach = "Warm Terracotta / Peach Stucco or Brick"
    assert nearest_bucket_material("red_brick", None, peach, height_m=8.8) == "WallSurface_Stucco_Peach"
    assert nearest_bucket_material("red_brick", None, peach, height_m=110.0) == "WallSurface_Brick_Plain"
    assert nearest_bucket_material("tan_yellow_brick", None, "Warm Tan Brick & Siding", height_m=21.0) == "WallSurface_TanBrick_Plain"
    assert nearest_bucket_material("tan_yellow_brick", None, "Warm Tan Brick & Siding", height_m=7.5) == "WallSurface_Siding_Tan"
    assert roof_bucket_material("sloped_shingle", "Terracotta / Red-Brown Architectural Shingle Roof") == "RoofSurface_Shingle_Terracotta"
    assert roof_bucket_material("dark_tar_membrane", "") == "RoofSurface_Tar"


def test_variants_share_parent_maps_in_the_rage_compiler():
    from targets.fivem_gtav.compiler.compile_fivem import _match_material_textures

    tex = ["WallSurface_Brownstone_albedo", "WallSurface_Concrete_Plain_albedo", "WallSurface_Concrete_Plain_normal",
           "WallSurface_Concrete_Plain_specular", "Ground_Lawn_albedo", "Ground_Grass_albedo", "Ground_Grass_normal"]
    assert _match_material_textures("WallSurface_Brownstone", tex) == (
        "WallSurface_Brownstone_albedo", "WallSurface_Concrete_Plain_normal", "WallSurface_Concrete_Plain_specular")
    d, n, _ = _match_material_textures("Ground_Lawn", tex)
    assert (d, n) == ("Ground_Lawn_albedo", "Ground_Grass_normal")
    for child, parent in gg.SHARED_MAP_PARENT.items():
        assert child in gg.MATERIAL_MEAN_RGB, child
        assert parent != child


KNOWN_SURFACE_KINDS = [
    ("court_sport", "Flush Acrylic Sport Court Coating on Flat Asphalt"),
    ("court_sport", "Inset Poured-in-Place EPDM Safety Rubber Pad"),
    ("surface_color", "Ground cover class 'paved' from 2 m ortho cells (leaf-off: texture + chroma, not greenness)"),
    ("surface_color", "Ground cover class 'shadow' from 2 m ortho cells (leaf-off: texture + chroma, not greenness)"),
    ("surface_color", "Ground cover class 'soil' from 2 m ortho cells (leaf-off: texture + chroma, not greenness)"),
    ("surface_color", "Ground cover class 'turf' from 2 m ortho cells (leaf-off: texture + chroma, not greenness)"),
    ("surface_color", "Raised (+15cm) Architectural Pedestrian Plaza Paving"),
    ("waterfront_pool", "Tidal Urban Waterfront Water Surface + Concrete Bulkhead"),
    ("waterfront_pool", "Recessed Painted Concrete Aquatic Basin"),
]


def test_no_atlas_surface_kind_falls_through_unstyled():
    for cat, kind in KNOWN_SURFACE_KINDS:
        assert gg.surface_kind_material(cat, kind), (cat, kind)
    files = glob.glob(r"D:\nyc-map-build\builds\*\qa_refs\atlas\*_full_slice_complete.json")
    if not files:
        return  # atlas exports live on the build drive; the frozen list above still guards the 9 known kinds
    missing = set()

    def walk(o):
        if isinstance(o, dict):
            if o.get("cat") in gg.STYLED_CATEGORIES and "surface_kind" in o:
                if not gg.surface_kind_material(o["cat"], o["surface_kind"]):
                    missing.add((o["cat"], o["surface_kind"]))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    for f in files:
        walk(json.loads(Path(f).read_text(encoding="utf-8")))
    assert not missing, sorted(missing)


def test_yard_planting_never_grows_inside_an_existing_tree():
    from targets.fivem_gtav.compiler.compile_mlo import ground_plant_crowded

    placed = {"tree": [(0.0, 0.0)]}
    assert ground_plant_crowded("tree_birch_ny", "tree", 3.5, 0.0, placed)  # bx_rpt: birch in a maple crown
    assert not ground_plant_crowded("tree_birch_ny", "tree", 6.5, 0.0, placed)
    assert ground_plant_crowded("bush_park_ny", "bush_park_ny", 1.0, 0.0, placed)
    assert not ground_plant_crowded("bush_park_ny", "bush_park_ny", 2.5, 0.0, placed)  # under the canopy is fine
    assert not ground_plant_crowded("yard_fence_ny", "yard_fence_ny", 0.5, 0.0, placed)


def test_street_fences_run_along_the_curb_even_inside_the_street_band():
    from shapely.geometry import box

    from src.gis.ground_grammar import _curb_parallel, _street_fence

    road = box(-50, -10, 50, 0)  # carriageway south of the lot
    assert _curb_parallel((0, 3), (10, 3), road)  # along the curb
    assert not _curb_parallel((0, 1), (0, 6), road)  # side lot line heading into the street (bx_rpt vacant lots)
    band = box(-50, -10, 50, 4.0)  # band overlaps the lot's front strip: both ends sit at 0 m from it
    runs = _street_fence(box(0, 1, 12, 20), None, band, road)
    assert runs and all(abs(a[1] - b[1]) < 1e-6 for a, b in runs), runs
