"""Invariant tests for the Phase 0 compiler upgrade (src/gis/phase0_fix.py).

All checks run against the generated files in D:\\nyc-map-build\\phase0_v7 (generated on demand
if missing).
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import Point, Polygon

from src.gis import phase0_fix as p0

OUT = p0.DEFAULT_OUT
FILES = ("base", "buildings", "streets", "terrain", "country", "layers")


def _active_out() -> Path:
    if all((OUT / f"city-{f}.json").exists() for f in FILES):
        return OUT
    if p0.DEFAULT_PLUTO.exists():
        p0.run()
        return OUT
    preview_dir = p0.REPO / "preview"
    if all((preview_dir / f"city-{f}.json").exists() for f in FILES):
        return preview_dir
    pytest.skip(f"Phase 0 v7 outputs and PLUTO dataset unavailable ({p0.DEFAULT_PLUTO})")


def _load(name: str):
    return json.loads((_active_out() / f"city-{name}.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def data():
    _active_out()
    return {f: _load(f) for f in FILES}


@pytest.fixture(scope="session")
def land(data):
    return p0.Landmass(data["base"])


def _kind(recs, k):
    return [r for r in recs if r["k"] == k]


# ---------------------------------------------------------------- unit helpers
def test_pluto_lookup_uses_compact_tuple_grid():
    grid = {(int(40.7 * 500), int(-73.9 * 500)): [(40.7, -73.9, 5, 1, 0)]}
    assert p0.pluto_lookup(grid, 40.70001, -73.90001) == (40.7, -73.9, 5, 1, 0)
    assert p0.pluto_lookup(grid, 40.7010, -73.9) is None          # ~110 m away


def test_dedupe_bridges_keeps_one_per_crossing_and_gwb_levels():
    mk = lambda n, r, c, H=10: {"k": "bridge", "n": n, "r": r, "H": H, "c": c}  # noqa: E731
    bs = [mk("A Bridge", False, [0, 0, 100, 0]), mk("A Bridge", False, [0, 5, 100, 5]),
          mk("Other", False, [2, 2, 98, 3]), mk("Rail", True, [0, 0, 100, 0]),
          mk("George Washington Bridge Upper Level", False, [0, 0, 400, 0]),
          mk("George Washington Bridge Lower Level", False, [0, 0, 400, 0])]
    out = p0.dedupe_bridges(bs)
    assert len(out) == 4
    gw = {b["n"]: b["H"] for b in out if "George" in b["n"]}
    assert gw == {"George Washington Bridge Upper Level": 52.0, "George Washington Bridge Lower Level": 40.0}


def test_scrub_name_strips_site_hints_and_renames():
    assert p0.scrub_name("NYU") == "Washington Square University"
    assert p0.scrub_name("Cemetery (Green-Wood site)") == "Cemetery"


# ---------------------------------------------------------------- 1. PLUTO
def test_untagged_buildings_below_ten_percent(data):
    assert p0.untagged_pct(data["buildings"]) < 10.0


def test_building_type_mix_is_plausible(data):
    c = Counter(b[1] for b in data["buildings"])
    assert c[0] > 5000 and c[1] > 500 and c[2] > 100 and c[3] > 50


# ---------------------------------------------------------------- 2. bridges
def test_bridges_deduplicated(data):
    bridges = _kind(data["base"], "bridge")
    assert 1 <= len(bridges) <= 20
    road = Counter(b["n"] for b in bridges if not b["r"])
    assert all(n <= 1 for n in road.values())


def test_gwb_levels_separated(data):
    gw = {b["n"]: b["H"] for b in _kind(data["base"], "bridge") if "George Washington" in b["n"]}
    assert sorted(gw.values()) == [40.0, 52.0]
    assert abs(max(gw.values()) - min(gw.values())) >= 12.0


def test_marine_parkway_reaches_brooklyn_mainland(data, land):
    mp = next(b for b in _kind(data["base"], "bridge") if b["n"] == "Marine Parkway Bridge")
    (x0, y0), (x1, y1) = (mp["c"][0], mp["c"][1]), (mp["c"][-2], mp["c"][-1])
    north, south = sorted([(x0, y0), (x1, y1)], key=lambda p: -p[1])
    assert north[1] > -3600                                        # not Coney Island
    mainland = land.polys[land.id(*north)]
    assert mainland.contains(Point(1500, -3100))                   # Canarsie landmass
    assert mainland.contains(Point(344, -2997))                    # Flatbush landmass
    rock = land.polys[land.id(*south)]
    assert rock.contains(Point(*south)) and rock.bounds[3] < -3000
    assert land.id(*south) != land.id(*north)


# ---------------------------------------------------------------- 3. hoods / stores / blocks
def test_new_places_exist_on_expected_landmass(data, land):
    places = {r["n"]: r for r in _kind(data["base"], "place")}
    for n in ("Rockaway Park", "Far Rockaway", "Hunts Point"):
        assert n in places and "tile" in places[n]
    assert land.id(places["Rockaway Park"]["x"], places["Rockaway Park"]["y"]) == land.id(places["Far Rockaway"]["x"], places["Far Rockaway"]["y"])
    assert land.id(places["Hunts Point"]["x"], places["Hunts Point"]["y"]) == land.id(places["Mott Haven"]["x"], places["Mott Haven"]["y"])
    assert land.id(places["Hunts Point"]["x"], places["Hunts Point"]["y"]) != land.id(places["City Island"]["x"], places["City Island"]["y"])


def test_blocks_are_island_aware(data, land):
    layers = data["layers"]
    names = layers[0]["n"]
    places = {r["n"]: r for r in _kind(data["base"], "place")}
    rock_land = land.id(places["Rockaway Park"]["x"], places["Rockaway Park"]["y"])
    bronx_land = land.id(places["Mott Haven"]["x"], places["Mott Haven"]["y"])
    rock = [b for b in _kind(layers, "block") if land.id(*Polygon(list(zip(b["o"][0::2], b["o"][1::2]))).centroid.coords[0]) == rock_land]
    bronx = [b for b in _kind(layers, "block") if land.id(*Polygon(list(zip(b["o"][0::2], b["o"][1::2]))).centroid.coords[0]) == bronx_land]
    assert rock and bronx
    assert {names[b["nb"]] for b in rock} <= {"Rockaway Park", "Far Rockaway"}
    assert {names[b["nb"]] for b in rock} == {"Rockaway Park", "Far Rockaway"}
    assert "City Island" not in {names[b["nb"]] for b in bronx}
    assert "Hunts Point" in {names[b["nb"]] for b in bronx}
    for p in _kind(data["base"], "proj"):
        if p["boro"] == "Queens" and p["y"] < -3000:
            assert p["hood"] in {"Rockaway Park", "Far Rockaway"}


def test_storefront_counts(data):
    layers = data["layers"]
    names = layers[0]["n"]
    stores = _kind(layers, "store")
    assert 1200 <= len(stores) <= 4000
    per = Counter(names[s["nb"]] for s in stores)
    assert per["Financial District"] > 0 and per["Harlem"] >= 12
    assert per["Coney Island"] > 0 and per["DUMBO"] > 0


def test_storefront_block_cap(data):
    cells = [Polygon(list(zip(b["o"][0::2], b["o"][1::2]))) for b in _kind(data["layers"], "block")]
    from shapely.strtree import STRtree
    tree = STRtree(cells)
    per = Counter()
    for s in _kind(data["layers"], "store"):
        hit = tree.query(Point(s["x"], s["y"]).buffer(25))
        if len(hit):
            per[int(min(hit, key=lambda i: cells[i].distance(Point(s["x"], s["y"]))))] += 1
    assert max(per.values()) <= 6 + 6                              # neighbouring-block bleed from the 25 m probe


def test_commercial_buildings_are_not_housing(data):
    layers, blds = data["layers"], data["buildings"]
    cls = next(r for r in layers if r["k"] == "cls")["v"]
    mixed = set(next(r for r in layers if r["k"] == "mixed")["v"])
    assert len(cls) == len(blds)
    assert all(cls[i] == 0 for i, b in enumerate(blds) if b[1] == 1 and i not in mixed)
    assert all(blds[i][1] == 0 for i in mixed)


def test_midtown_and_fidi_have_commercial_blocks(data):
    names = data["layers"][0]["n"]
    types = {n: Counter() for n in ("Midtown", "Financial District")}
    for b in _kind(data["layers"], "block"):
        if names[b["nb"]] in types:
            types[names[b["nb"]]][b["t"]] += 1
    for n, c in types.items():
        assert c["com"] > c["res"], (n, c)


# ---------------------------------------------------------------- 4. terrain / country
def test_terrain_scaled_and_smoothed(data):
    if not p0._BASELINE_V6.exists():
        pytest.skip("v6 baseline directory not mounted on this host")
    orig = json.loads((p0.DEFAULT_SRC / "city-terrain.json").read_text(encoding="utf-8"))[0]
    new = data["terrain"][0]
    assert new["elevation_scale"] == 0.5
    assert max(new["h"]) <= max(orig["h"]) * 0.5 + 1
    assert new["linkH"] == pytest.approx(orig["linkH"] * 0.5, abs=0.1)
    ny, nx = orig["ny"], orig["nx"]
    seams = p0.seam_lines(data["base"])
    mask = p0.near_seam_mask(orig, seams, 40.0)
    g0 = p0.grade_map(np.array(orig["h"], float).reshape(ny, nx) / 10.0, orig["step"])
    g1 = p0.grade_map(np.array(new["h"], float).reshape(ny, nx) / 10.0, new["step"])
    before, after = int(((g0 >= 0.25) & mask).sum()), int(((g1 >= 0.25) & mask).sum())
    assert before > 0 and after < before / 2


def test_country_heights_scaled_and_summit_fixed(data):
    if not p0._BASELINE_V6.exists():
        pytest.skip("v6 baseline directory not mounted on this host")
    orig = json.loads((p0.DEFAULT_SRC / "city-country.json").read_text(encoding="utf-8"))
    og, ng = _kind(orig, "grid")[0], _kind(data["country"], "grid")[0]
    assert max(ng["h"]) == pytest.approx(max(og["h"]) * 0.5, abs=0.02)
    assert _kind(orig, "cbld")[0]["b"][1] * 0.5 == pytest.approx(_kind(data["country"], "cbld")[0]["b"][1], abs=0.1)
    assert _kind(orig, "croad")[0]["c"][2] * 0.5 == pytest.approx(_kind(data["country"], "croad")[0]["c"][2], abs=0.1)
    pois = {r["n"]: r for r in _kind(data["country"], "poi")}
    summit = pois["Mountain overlook (Bear Mountain summit)"]
    assert summit["z"] > 150
    assert summit["z"] > pois["Lake and fishing spot (Hessian Lake)"]["z"]


def test_country_pois_complete_and_inside_outline(data):
    cj = json.loads((p0.WORK / "country.json").read_text(encoding="utf-8"))
    outline = Polygon(list(zip(cj["o"][0::2], cj["o"][1::2])))
    pois = _kind(data["country"], "poi")
    names = [r["n"] for r in pois]
    assert len(names) >= 11 and len(set(names)) == len(names)
    for n in ("Hunting grounds", "Dirt trails", "Scenic mountain road", "Lakefront beach", "Highway diner and gas"):
        assert n in names
    assert all(outline.contains(Point(r["x"], r["y"])) for r in pois)


# ---------------------------------------------------------------- 5. clean-IP
BANNED = ["Empire State", "Chrysler", "One World Trade", "Yankee", "MetLife", "Goldman Sachs", "New York Times",
          "Bank of America", "Bellevue", "Mount Sinai", "Lincoln Hospital", "Columbia University", "NYU",
          "Fordham University", "Pratt Institute", "Juilliard", "MoMA", "Barclays", "Madison Square Garden",
          "Grand Central", "Woolworth", "Flatiron", "Rockefeller", "Hudson Yards", "Chelsea Piers", "CUNY",
          "NYPD", "FDNY"]


def test_no_trademarks_in_exported_json(data):
    out_dir = _active_out()
    blob = "\n".join((out_dir / f"city-{f}.json").read_text(encoding="utf-8") for f in FILES)
    hits = [w for w in BANNED if re.search(r"(?<![A-Za-z])" + re.escape(w) + r"(?![a-z])", blob, re.I)]
    assert hits == []
    assert '"real"' not in blob


def test_real_field_removed_everywhere(data):
    meta = _kind(data["base"], "meta")[0]
    assert all("real" not in t for t in meta["tallest"])
    assert all("real" not in r for r in _kind(data["base"], "lm"))


def test_housing_projects_use_lore_safe_names(data):
    projs = _kind(data["base"], "proj")
    assert len(projs) == 40
    names = [r["n"] for r in projs]
    assert len(set(names)) == 40
    for old_nycha in p0.PROJECT_RENAME:
        assert old_nycha not in names


def test_poi_renames_and_additions(data):
    pois = _kind(data["base"], "poi")
    names = {r["n"] for r in pois}
    for n in ("Bronx Ballpark events", "East Side Medical Center", "Uptown Medical Center", "South Bronx Hospital",
              "Morningside University", "Washington Square University", "Bronx Hill University",
              "Clinton Hill Art Institute", "Lincoln Performing Arts School", "Garment District Fashion School",
              "Midtown Modern Art Museum", "Fifth Avenue Art Museum"):
        assert n in names, n
    count = lambda s: [r for r in pois if r["n"].lower().startswith(s)]  # noqa: E731
    assert len(count("clothing shop")) == 3
    assert len(count("tattoo parlor")) == 3
    assert len(count("sneaker shop")) == 2
    assert len(count("pawn shop")) == 2
    assert len(count("bail bonds")) == 1
    assert len(count("car wash")) == 2
    assert len(count("police academy")) == 1
    assert len(count("precinct, astoria")) == 1
    assert len(count("queens hospital, elmhurst")) == 1
    for r in count("police academy") + count("precinct, astoria") + count("queens hospital") + count("bail bonds"):
        assert r["safe"] is True


def test_new_pois_on_land(data, land):
    for r in _kind(data["base"], "poi"):
        if r["n"].split(",")[0].lower() in ("clothing shop", "tattoo parlor", "sneaker shop", "pawn shop", "car wash",
                                              "police academy", "queens hospital", "uptown medical center"):
            assert land.polys[land.id(r["x"], r["y"])].buffer(5).contains(Point(r["x"], r["y"])), r["n"]


# ---------------------------------------------------------------- 6. meta
def test_meta_counts_match(data):
    meta = _kind(data["base"], "meta")[0]
    assert meta["version"] == 7
    assert meta["buildings"] == len(data["buildings"])
    assert meta["pois"] == len(_kind(data["base"], "poi"))
    assert meta["bridges"] == len(_kind(data["base"], "bridge"))
    assert meta["places"] == len(_kind(data["base"], "place"))
    assert meta["landmarks"] == len(_kind(data["base"], "lm"))
    assert meta["storefronts"] == len(_kind(data["layers"], "store"))
    assert meta["countryPois"] == len(_kind(data["country"], "poi"))
    assert meta["elevationScale"] == 0.5
