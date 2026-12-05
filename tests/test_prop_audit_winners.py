"""722-prop audit winners: socket table, brand traps, measured orientation / panel specs, native wiring."""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

import pytest
from shapely.geometry import LineString, box
from shapely.ops import unary_union

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.gis import ground_grammar as gg  # noqa: E402
from src.gis.panel_slots import PANEL_SLOT_M, fitted_panel_rows, gate_row  # noqa: E402
from targets.fivem_gtav.compiler.prop_orientation import (  # noqa: E402
    FACING_RULES,
    base_lift_m,
    centered_pivot_xy,
    load_orientation,
    panel_length_m,
    panel_pivot_xy,
)

PROP_MAP = json.loads((REPO / "targets" / "fivem_gtav" / "prop_map.json").read_text(encoding="utf-8"))
SOCKETS = PROP_MAP["sockets"]
BLOCK = PROP_MAP["orientation"]["archetypes"]
ORIENT = load_orientation(PROP_MAP)
BRAND_TRAP_RE = re.compile(r"^(prop_bench_05|prop_bench_09|prop_facgate_id1_27|prop_sec_gate_01c|prop_sec_gate_01d|prop_prlg_gravestone_.*)$")

UPGRADES = {
    "bike_rack_ny": "prop_bikerack_1a", "bike_rack_multi_ny": "prop_bikerack_2",
    "muni_meter_ny": "prop_parkingpay", "muni_meter_alt_ny": "prop_parknmeter_02",
    "plaza_planter_ny": "prop_pot_plant_05c", "plaza_planter_round_ny": "prop_pot_plant_02b",
    "plaza_planter_evergreen_ny": "prop_pot_plant_02d", "plaza_planter_trough_ny": "prop_pot_plant_04a",
    "bus_shelter_ny": "prop_busstop_04", "bus_shelter_green_ny": "prop_busstop_05",
    "bus_shelter_modern_ny": "prop_busstop_02", "bus_stop_sign_ny": "prop_bus_stop_sign",
    "bench_park_ny": "prop_bench_01c", "bench_park_black_ny": "prop_bench_01a", "bench_plaza_mesh_ny": "prop_bench_02",
    "bench_plaza_backless_ny": "prop_bench_07", "bench_playground_ny": "prop_bench_11",
    "interior_lobby_bench_ny": "prop_bench_07",
    "rooftop_satdish_ny": "prop_satdish_s_05a", "rooftop_cell_mast_b_ny": "prop_satdish_s_05b",
    "scaffold_frame_ny": "prop_scafold_frame1b", "scaffold_frame_wide_ny": "prop_scafold_frame2b",
    "scaffold_rail_med_ny": "prop_scafold_rail_02",
    "trash_bin_alt_ny": "prop_bin_05a", "trash_bin_wire_ny": "prop_bin_06a", "recycle_bin_ny": "prop_recyclebin_05_a",
    "donation_bin_ny": "prop_recyclebin_04_b", "dumpster_green_ny": "prop_dumpster_3a",
    "fire_hydrant_alt_ny": "prop_fire_hydrant_4",
}
# Directional archetypes the audit asked to measure from geometry
MEASURED = ("prop_parkingpay", "prop_bleachers_01", "prop_bleachers_02", "prop_bleachers_03", "prop_bus_stop_sign",
            "prop_busstop_04", "prop_busstop_05", "prop_lrggate_01c_l", "prop_lrggate_01c_r", "prop_sec_barier_02a",
            "prop_sec_barier_04a", "prop_traffic_03a", "prop_traffic_03b", "prop_parking_hut_2")


def test_audit_socket_table_and_custom_props():
    for sock, arch in UPGRADES.items():
        assert SOCKETS[sock] == arch, sock
    customs = {a for a in SOCKETS.values() if a.startswith("nyc_prop_")}
    assert customs == {"nyc_prop_basketball_hoop", "nyc_prop_keep_right"}  # custom bike rack retired
    assert "nyc_prop_bike_rack" not in SOCKETS.values()
    assert len(SOCKETS) >= 150


def test_zero_brand_trap_archetypes_and_no_hollow_or_tropical_planters():
    for sock, arch in SOCKETS.items():
        assert not BRAND_TRAP_RE.match(arch), f"{sock} -> brand-trap {arch}"
        assert not arch.startswith("prop_ld_planter"), sock  # hollow planters
        assert not re.match(r"^prop_pot_plant_(01[a-d]|05a)$", arch), sock  # tropical planters
    for arch in BLOCK:
        assert not BRAND_TRAP_RE.match(arch), arch
    assert not any(a.startswith("prop_prlg_gravestone") for a in SOCKETS.values())  # snow-covered


def test_every_native_socket_is_a_scanned_vanilla_model():
    idx = Path(PROP_MAP["vanilla_verification"]["index_file"])
    if not idx.is_file():
        pytest.skip("vanilla model index not present")
    doc = json.loads(idx.read_text(encoding="utf-8"))
    names = set(doc if isinstance(doc, list) else (doc.get("models") or doc.keys()))
    missing = sorted({a for a in SOCKETS.values() if not a.startswith("nyc_prop_") and a not in names})
    assert not missing, missing


def test_measured_orientation_covers_every_directional_audit_prop():
    axis_to_yaw = {"+Y": 0.0, "+X": 90.0, "-Y": 180.0, "-X": 270.0}
    for arch in MEASURED + tuple(a for a in SOCKETS.values() if re.match(r"^prop_(fnc|fire_driser_)", a)):
        assert arch in BLOCK, f"{arch} has no measured front"
        rec = BLOCK[arch]
        assert rec["facing"] in FACING_RULES and rec["facing"] != "any", arch
        assert rec["yaw_offset_deg"] == axis_to_yaw[rec["front_local"]], arch
        assert rec["evidence"], arch
    # spot checks of the measured fronts
    assert BLOCK["prop_parkingpay"]["front_local"] == "-Y" and BLOCK["prop_parkingpay"]["facing"] == "sidewalk"
    assert BLOCK["prop_traffic_03b"]["facing"] == "road"
    assert BLOCK["prop_sec_barier_02a"]["front_local"] == "-X"  # boom runs to local -X from the post
    assert BLOCK["prop_fire_driser_1b"]["facing"] == "site"
    # every socket's archetype that the placer orients has an entry (directional or explicitly 'any')
    for sock in UPGRADES:
        if not sock.startswith(("scaffold_", "interior_")):  # kit-placed frames / MLO interior keep their kit transforms
            assert SOCKETS[sock] in BLOCK, sock


def test_panel_slots_match_the_measured_panel_spans():
    for sock, slot in PANEL_SLOT_M.items():
        arch = SOCKETS[sock]
        L = panel_length_m(ORIENT, arch)
        assert L is not None, f"{sock} -> {arch} has no panel span"
        assert abs(L - slot) <= 0.05, (sock, L, slot)
    # gate leaves hinged above their feet are lifted onto the ground
    assert base_lift_m(ORIENT, "prop_lrggate_01c_l") == pytest.approx(1.157, abs=0.01)
    assert base_lift_m(ORIENT, "prop_fncres_02a") == 0.0


@pytest.mark.parametrize("arch,hdg", [("prop_fncres_02a", 0.0), ("prop_fncsec_01a", 90.0), ("prop_lrggate_01c_r", 213.0),
                                      ("prop_fnclink_01a", 30.0)])
def test_panel_pivot_puts_the_model_on_its_slot(arch, hdg):
    lo, hi = ORIENT[arch]["panel_span_local_x"]
    sx, sy = 10.0, -4.0
    px, py = panel_pivot_xy(ORIENT, arch, sx, sy, hdg)
    h = math.radians(hdg)
    # local x = lo lands on the slot start, local x = hi one panel further along the run
    assert (px + lo * math.cos(h), py + lo * math.sin(h)) == pytest.approx((sx, sy), abs=1e-9)
    ex, ey = px + hi * math.cos(h), py + hi * math.sin(h)
    assert math.hypot(ex - sx, ey - sy) == pytest.approx(hi - lo, abs=1e-9)


def test_off_centre_bench_and_bleachers_are_centred():
    for arch in ("prop_bench_07", "prop_bleachers_01"):
        ox, oy = ORIENT[arch]["center_offset_local"]
        px, py = centered_pivot_xy(ORIENT, arch, 0.0, 0.0, 0.0)
        assert (px + ox, py + oy) == pytest.approx((0.0, 0.0), abs=1e-9)


def test_fitted_panels_span_the_run_exactly():
    a, b = (0.0, 0.0), (9.0, 0.0)
    rows = fitted_panel_rows(a, b, "front_yard_iron_ny", source="t", z_offset_m=0.17)
    L = PANEL_SLOT_M["front_yard_iron_ny"]
    assert len(rows) == math.ceil(9.0 / L)
    assert rows[0]["xy_nu"] == [0.0, 0.0] and rows[-1]["xy_nu"][0] + L == pytest.approx(9.0, abs=0.01)
    assert all(r["panel"] and r["heading_deg"] == 0.0 for r in rows)
    # solid boards step off the line on alternate slots (no coplanar overlap)
    wood = fitted_panel_rows(a, b, "yard_privacy_wood_ny", source="t", z_offset_m=0.04)
    assert {round(r["xy_nu"][1], 3) for r in wood} == {0.0, 0.03}
    g = gate_row((5.0, 0.0), (1.0, 0.0), "front_yard_iron_gate_ny", source="t", z_offset_m=0.17)
    assert g["xy_nu"][0] == pytest.approx(5.0 - 0.5 * PANEL_SLOT_M["front_yard_iron_gate_ny"], abs=1e-3)


def _row_houses():
    street = box(-60, -10, 60, 7.4)
    lots, houses = [], []
    for i in range(4):
        x0 = 6.0 * i
        lots.append({"bbl": f"r{i}", "poly": box(x0, 7.4, x0 + 6.0, 30.0), "bldgclass": "B1"})
        houses.append(box(x0, 11.4, x0 + 6.0, 20.0))  # attached, 4 m front yards
    return street, lots, unary_union(houses)


def test_attached_front_yards_get_native_iron_fences_gates_and_hedges(monkeypatch):
    monkeypatch.setattr(gg, "HEDGE_LOT_SHARE", 1.0)
    street, lots, houses = _row_houses()
    res = gg.partition_lots(lots, buildings_u=houses, street_band_u=street, green_u=box(-60, 7.4, 60, 30))
    edges = gg.grammar_edges(res["kinds"], street, res["lot_styles"])
    rows = gg.native_front_fence_rows(edges, res["kinds"], res["lot_styles"], street)
    fences = [r for r in rows if r["socket"] in ("front_yard_iron_ny", "front_yard_green_iron_ny", "front_yard_iron_curb_ny")]
    gates = [r for r in rows if r["socket"].endswith("_gate_ny")]
    assert fences and len(gates) == 4  # one gate per walkway
    assert all(e["style"] != "low_iron_fence" for e in edges)  # converted edges keep only a curb (no mesh fence)
    assert any(e.get("native") == "low_iron_fence" for e in edges)
    hedges = [p for p in res["placements"] if p["socket"].startswith("front_hedge_")]
    assert hedges and all(gg.HEDGE_MIN_SCALE <= p["scale"] <= gg.HEDGE_SCALE for p in hedges)
    # gates sit in the walkway mouths, never on a fence panel's own slot start
    for g in gates:
        assert all(math.hypot(g["xy_nu"][0] - f["xy_nu"][0], g["xy_nu"][1] - f["xy_nu"][1]) > 0.05 for f in fences)


def test_street_furniture_rows_cover_every_registry_item():
    placed = {"bus_shelters": [{"xy": [1, 2], "dir": [1, 0]}], "benches": [{"xy": [3, 4], "front_dir": [0, 1]}],
              "bike_racks": [{"xy": [5, 6], "dir": [1, 0]}], "planters": [[7, 8], [9, 9]],
              "muni_meters": [{"xy": [1, 1], "dir": [0, 1]}], "hydrants": [{"xy": [2, 2]}]}
    rows = gg.street_furniture_rows(placed)
    socks = [r["socket"] for r in rows]
    assert socks == ["bus_shelter_ny", "bus_stop_sign_ny", "bench_park_ny", "bike_rack_ny", "plaza_planter_ny",
                     "plaza_planter_round_ny", "muni_meter_ny", "fire_hydrant_ny"]
    assert all(s in SOCKETS for s in socks)
    assert rows[2]["front_dir_nu"] == [0.0, 1.0] and all(r.get("auto_orient") for i, r in enumerate(rows) if i != 2)


def test_rear_privacy_fences_only_on_detached_lots():
    det = {"bbl": "d", "poly": box(0, 0, 10, 30), "bldgclass": "A1"}
    att = {"bbl": "a", "poly": box(20, 0, 30, 30), "bldgclass": "A5"}
    runs = [[[0.2, 15.0], [0.2, 28.0]], [[20.2, 15.0], [20.2, 28.0]]]
    rows = gg.rear_fence_rows(runs, [det, att], lambda rs: [{"socket": "yard_fence_ny", "run": r} for r in rs])
    att_rows = [r for r in rows if r.get("run") == runs[1]]
    assert len(att_rows) == 1  # attached (A5) keeps chain-link
    det_socks = {r["socket"] for r in rows if r.get("run") != runs[1]}
    assert det_socks and det_socks <= {s for s, _ in gg.REAR_PRIVACY_MIX}


def test_lot_line_fence_under_a_grammar_fence_is_dropped():
    # play-yard fence with a gate along y=0; the land-cover tiler traced the same lot line 0.7 m off it
    grammar = fitted_panel_rows((0.0, 0.0), (4.0, 0.0), "yard_fence_ny", source="g", z_offset_m=0.15)
    grammar.append(gate_row((5.7, 0.0), (1.0, 0.0), "court_gate_double_ny", source="gate", z_offset_m=0.15))
    shadow = fitted_panel_rows((7.4, 0.7), (0.0, 0.7), "yard_fence_ny", source="lc", z_offset_m=0.15)  # reversed run
    across = fitted_panel_rows((3.0, 0.5), (3.0, 6.0), "yard_fence_ny", source="lc_x", z_offset_m=0.15)
    far = fitted_panel_rows((0.0, 4.0), (6.0, 4.0), "yard_fence_ny", source="lc_far", z_offset_m=0.15)
    kept = gg.drop_shadowed_fence_rows(shadow + across + far, grammar)
    assert not any(r["source"].startswith("lc:") for r in kept)  # the doubled line (and the wall over the gate) goes
    assert sum(r["source"].startswith("lc_x:") for r in kept) == len(across)  # a crossing lot line stays
    assert sum(r["source"].startswith("lc_far:") for r in kept) == len(far)
    assert gg.drop_shadowed_fence_rows(shadow, []) == shadow


def _built_ymap_entities():
    res = REPO / "builds" / "fivem_wave1" / "[slots]" / "nyc_slot_bx_rpt_mlo"
    ymaps = sorted(res.glob("stream*/nyc_slot_bx_rpt_mlo_ext.ymap"))
    if not ymaps:
        pytest.skip("bx_rpt build not present")
    from fivefury import Ymap

    return Ymap.from_path(ymaps[0]).entities


def _joaat(s: str) -> int:
    h = 0
    for ch in s.lower().encode():
        h = (h + ch) & 0xFFFFFFFF
        h = (h + (h << 10)) & 0xFFFFFFFF
        h ^= h >> 6
    h = (h + (h << 3)) & 0xFFFFFFFF
    h ^= h >> 11
    return (h + (h << 15)) & 0xFFFFFFFF


def test_built_bx_rpt_uses_the_audit_winners_and_no_brand_traps():
    ents = _built_ymap_entities()
    by_hash = {_joaat(a): a for a in set(SOCKETS.values()) | set(BLOCK)}
    traps = {_joaat(a) for a in ("prop_bench_05", "prop_bench_09", "prop_facgate_id1_27", "prop_sec_gate_01c", "prop_sec_gate_01d")}
    traps |= {_joaat(f"prop_prlg_gravestone_{s}") for s in ("01a", "02a", "03a", "04a", "05a", "06a", "01a_l1", "02a_l1")}
    names, xy = [], {}
    for e in ents:
        a = e.archetype_name
        h = int(a) if isinstance(a, int) or hasattr(a, "uint") else _joaat(str(a))
        assert h not in traps, f"brand-trap archetype in the built ymap: {a}"
        names.append(by_hash.get(h))
        xy.setdefault(by_hash.get(h), []).append((float(e.position.x), float(e.position.y)))
    for arch in ("prop_fncres_02a", "prop_busstop_04", "prop_bench_01c", "prop_satdish_s_05a"):
        assert arch in names, f"{arch} never placed in bx_rpt"
    assert "prop_barriercrash_01" not in names  # highway gores only; bx_rpt has none
    assert "nyc_prop_bike_rack" not in names
    # one physical object per spot: no doubled shelters (Studio + registry rows) or court gates on shared fences
    for arch, rad in (("prop_busstop_04", 6.0), ("prop_busstop_05", 6.0), ("prop_busstop_02", 6.0), ("prop_fnclink_02gate3", 4.0)):
        pts = xy.get(arch, [])
        for i, (ax, ay) in enumerate(pts):
            assert all(math.hypot(ax - bx, ay - by) >= rad for bx, by in pts[i + 1:]), f"doubled {arch} at {ax:.1f},{ay:.1f}"
