"""Phase 3: grime calibration helpers, rooftop/streetlight/vestibule glitch rules, tier loaders, grass batches."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
from shapely.geometry import Polygon, box

REPO = Path(__file__).resolve().parents[1]
for p in (REPO, REPO / "pipeline" / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from build_cc0_shared_pbr import (  # noqa: E402
    _wrapped_disc_mask,
    add_asphalt_wear,
    add_sidewalk_stains,
    build_tire_lane_decal,
    periodic_noise,
)
from src.gis.street_furniture import nudge_pole_off_wall, wall_clearance_violations  # noqa: E402
from src.gis.tier_placements import (  # noqa: E402
    apply_material_buckets,
    expand_kit_native_sockets,
    load_building_material_buckets,
    load_tier1_native_placements,
    load_tier2_modular_kit_placements,
)
from targets.fivem_gtav.compiler.compile_fivem import vertical_contact_ao  # noqa: E402
from targets.fivem_gtav.compiler.compile_mlo import (  # noqa: E402
    rooftop_fallback_chain,
    rooftop_prop_inset_m,
    sky_prop_violations,
    tire_lane_offsets,
)
from targets.fivem_gtav.compiler.grass_batches import (  # noqa: E402
    GrassSettings,
    plan_grass_batches,
    to_fivefury_batches,
)


def _edge_jump(img: np.ndarray) -> float:
    """Mean wrap-around discontinuity relative to the mean neighbour step inside the image."""
    inner = np.abs(np.diff(img, axis=1)).mean()
    wrap = np.abs(img[:, 0] - img[:, -1]).mean()
    return float(wrap / max(inner, 1e-9))


def test_grime_textures_tile_seamlessly():
    n = periodic_noise(128, 128, seed=3, max_freq=10)
    assert 0.0 <= n.min() and n.max() <= 1.0
    assert _edge_jump(n) < 1.5 and _edge_jump(n.T) < 1.5
    m = _wrapped_disc_mask(64, 64, np.array([[2.0, 62.0]]), np.array([5.0]))
    assert m[2, 1] > 0.9 and m[2, 63] > 0.9 and m[1, 2] > 0.9  # disc wraps across both edges
    base = np.full((128, 128, 3), 0.40, dtype=np.float32)
    sw = add_sidewalk_stains(base, seed=1, px_per_m=32.0)
    assert sw.mean() < 0.40 and _edge_jump(sw[..., 0]) < 1.5
    asph, rgh = add_asphalt_wear(np.full((128, 128, 3), 0.2, np.float32), np.full((128, 128), 0.8, np.float32), px_per_m=32.0)
    assert asph.shape == (128, 128, 3) and rgh.min() >= 0.30 and _edge_jump(asph[..., 0]) < 2.0
    tl = build_tire_lane_decal(64, 128)
    a = tl[..., 3]
    assert a[:, :].max() <= 0.62 and a[0].max() < 0.05 and a[-1].max() < 0.05  # transparent at the lane edges
    assert a[int(0.22 * 63)].mean() > a[int(0.36 * 63)].mean()  # wheel track darker than between tracks


def test_vertical_ground_contact_band_darkest_in_bottom_1_2_m():
    z = np.array([0.0, 0.15, 0.6, 1.2, 2.0, 4.0])
    zeros = np.zeros_like(z)
    r = vertical_contact_ao(z, zeros, zeros, zeros)
    assert np.all(np.diff(r) >= -1e-9)
    assert r[0] < 0.36 and r[1] < 0.40  # curb faces & wall base
    assert 0.55 < r[3] < 0.62  # top of the contact band
    assert r[-1] > 0.75


def test_tire_lanes_skip_parking_lane_and_split_travel_lanes():
    assert tire_lane_offsets(5.0) == []
    one = tire_lane_offsets(9.0)
    assert len(one) == 1 and one[0][0] == 0.35
    two = tire_lane_offsets(20.0)
    assert len(two) == 2 and two[0][0] == 2.4 and abs(two[-1][1] - 9.8) < 1e-6


def test_rooftop_insets_and_sky_guard():
    assert rooftop_prop_inset_m("rooftop_hvac_large_ny") == 2.8
    assert rooftop_prop_inset_m("rooftop_hvac_med_ny") == 2.2
    assert rooftop_prop_inset_m("rooftop_vent_ny") == rooftop_prop_inset_m("rooftop_satdish_ny") == 1.8
    assert rooftop_fallback_chain("rooftop_hvac_large_ny")[1:] == ("rooftop_hvac_med_ny", "rooftop_vent_ny")
    roof = box(0, 0, 20, 12)
    fps = [(roof, 21.0), (box(20, 0, 30, 12), 12.0)]
    ok = ("rooftop_hvac_large_ny", 10.0, 6.0, 21.0)
    overhang = ("rooftop_hvac_large_ny", 18.5, 6.0, 21.0)  # 1.5 m from the edge < 2.8 m inset
    over_neighbour = ("rooftop_vent_ny", 25.0, 6.0, 21.0)  # on the 12 m neighbour at 21 m -> floating
    low = ("trash_bin_ny", 40.0, 40.0, 0.15)
    bad = sky_prop_violations([ok, overhang, over_neighbour, low], fps)
    assert [b["xy_nu"] for b in bad] == [[18.5, 6.0], [25.0, 6.0]]


def test_streetlight_wall_clearance_nudges_or_skips():
    bldg = box(-10, -50, 0, 50)
    road = box(4.0, -50, 20, 50)
    walk = box(0, -50, 4.0, 50)
    nx, ny = nudge_pole_off_wall(0.6, 0.0, buildings=bldg, roadbeds=road, sidewalks=walk)
    assert 1.2 <= nx <= 1.3 and ny == 0.0
    assert nudge_pole_off_wall(2.5, 0.0, buildings=bldg, roadbeds=road, sidewalks=walk) == (2.5, 0.0)
    narrow_road = box(1.4, -50, 20, 50)  # 1.4 m alley sidewalk cannot keep 1.2 m + 0.45 m
    assert nudge_pole_off_wall(0.7, 0.0, buildings=bldg, roadbeds=narrow_road, sidewalks=box(0, -50, 1.4, 50)) is None
    assert len(wall_clearance_violations([(0.6, 0.0), (1.25, 0.0)], bldg)) == 1


def test_tier_loaders_are_optional_and_validated(tmp_path: Path):
    rows, st = load_tier1_native_placements(tmp_path)
    assert rows == [] and st["state"] == "absent"
    rows2, st2 = load_tier2_modular_kit_placements(tmp_path)
    assert rows2 == [] and st2["state"] == "absent"
    (tmp_path / "tier1_native_placements.json").write_text("{not json", encoding="utf-8")
    assert load_tier1_native_placements(tmp_path)[1]["state"] == "invalid"
    (tmp_path / "tier1_native_placements.json").write_text(json.dumps({"placements": [
        {"socket": "fire_hydrant_ny", "xy_nu": [1, 2], "heading_deg": 450},
        {"socket": "made_up_ny", "xy_nu": [1, 2]},
        {"socket": "bollard_ny", "xy_nu": ["x", 2]},
    ]}), encoding="utf-8")
    rows, st = load_tier1_native_placements(tmp_path, known_sockets={"fire_hydrant_ny", "bollard_ny"})
    assert [r["socket"] for r in rows] == ["fire_hydrant_ny"] and rows[0]["heading_deg"] == 90.0
    assert rows[0]["z_offset_m"] == 0.15 and st["rejected"] == {"bad_row": 1, "unknown_socket": 1}

    (tmp_path / "tier2_modular_kit_placements.json").write_text(json.dumps({"placements": [
        {"kit": "rooftop_hvac_bulkhead", "xy_nu": [10, 0], "heading_deg": 90, "z_m": 20.0}]}), encoding="utf-8")
    kits, _ = load_tier2_modular_kit_placements(tmp_path, known_kits={"rooftop_hvac_bulkhead"})
    inst = expand_kit_native_sockets(kits, {"rooftop_hvac_bulkhead": [
        {"archetype": "prop_aircon_m_01", "local_pos": [1.0, 0.5, 2.0], "rot_z_deg": 0.0}]})
    # glTF (x=1, y_up=0.5, z=2) -> plan (1, -2), rotated 90 deg CCW -> (2, 1), height 20.5
    assert len(inst) == 1 and np.allclose(inst[0]["xy_nu"], (12.0, 1.0)) and abs(inst[0]["z_m"] - 20.5) < 1e-9

    buildings = [
        {"id": "a", "wall_material": "WallSurface_Brick", "wall_material_bucket": "tan_brick"},
        {"id": "b", "wall_material": "WallSurface_Brick", "roof_material": "RoofSurface_Tar"},
        {"id": "c", "wall_material": "WallSurface_Brick"},
    ]
    (tmp_path / "building_material_buckets.json").write_text(json.dumps({"buildings": {
        "b": {"roof": "green"}, "c": {"wall": "mystery_stone"}}}), encoding="utf-8")
    buckets, bst = load_building_material_buckets(tmp_path, buildings)
    stats = apply_material_buckets(buildings, buckets)
    assert bst["state"] == "loaded" and stats == {"wall_applied": 1, "roof_applied": 1, "unknown_bucket": 1}
    assert buildings[0]["wall_material"] == "WallSurface_TanBrick_Plain"
    assert buildings[1]["roof_material"] == "RoofSurface_Green" and buildings[2]["wall_material"] == "WallSurface_Brick"


def test_grass_batches_capped_bounded_and_serializable():
    from fivefury import Ymap

    lawn = Polygon([(0, 0), (70, 0), (70, 40), (0, 40)])
    bldg = box(30, 15, 40, 25)
    st = GrassSettings(max_instances_per_batch=600, max_instances_total=5000)
    specs, stats = plan_grass_batches(lawn, nu_to_world=lambda x, y: (x + 1000.0, y - 500.0), ground_z=30.04,
                                      buildings_nu=bldg, settings=st)
    assert stats["batches"] == len(specs) > 0 and stats["instances"] <= 5000
    assert all(len(s.positions) <= 600 for s in specs)
    for s in specs:
        assert np.all(s.positions[:, 0] >= s.aabb_min[0]) and np.all(s.positions[:, 0] <= s.aabb_max[0])
        assert s.aabb_max[0] - s.aabb_min[0] <= st.cell_m + 1.0
        # nothing planted on/against the building
        local = s.positions[:, :2] - np.array([1000.0, -500.0])
        assert not np.any((local[:, 0] > 29.5) & (local[:, 0] < 40.5) & (local[:, 1] > 14.5) & (local[:, 1] < 25.5))
    ym = Ymap(name="t_grass")
    ym.ensure_instanced_data().grass_instance_list.extend(to_fivefury_batches(specs[:2]))
    ym.recalculate_extents(streaming_margin=120.0, include_lod_distance=False)
    back = Ymap.from_bytes(ym.to_bytes())
    got = back.instanced_data.grass_instance_list
    assert len(got) == 2 and len(got[0].instances) == len(specs[0].positions)
    p0 = got[0].instances[0].position
    assert abs(p0.x - specs[0].positions[0][0]) < 0.01 and abs(p0.y - specs[0].positions[0][1]) < 0.01
