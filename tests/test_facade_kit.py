"""Phase 4C modular facade kit: wall cutting, recessed windows, gable roofs, garage decks, Tier 2 modules."""
from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.arch.facade_kit import (  # noqa: E402
    Edge,
    build_building,
    build_tier2_module,
    gable_plan,
    gable_z,
    stoop_steps,
    storefront_bay_layout,
    wall_with_openings,
)


class Sink:
    def __init__(self):
        self.quads, self.tris, self.boxes = [], [], []

    def add_quad(self, p0, p1, p2, p3, mat):
        self.quads.append(((p0, p1, p2, p3), mat))

    def add_tri(self, p0, p1, p2, mat):
        self.tris.append(((p0, p1, p2), mat))

    def add_oriented_box(self, cx, cy, z0, z1, hu, hv, ux, uy, mat):
        self.boxes.append((cx, cy, z0, z1, hu, hv, ux, uy, mat))

    def add_face_uv(self, pts, mat, uvs):
        (self.quads if len(pts) == 4 else self.tris).append((tuple(pts), mat))


def _area(q):
    (a, b, c, d) = q
    import math
    w = math.dist(a[:2], b[:2]) or math.dist(b[:2], c[:2])
    return w * abs(c[2] - b[2]) if abs(c[2] - b[2]) > 1e-9 else 0.0


def test_stacked_openings_in_one_column_leave_exact_wall_area():
    mb = Sink()
    e = Edge((0.0, 0.0), (10.0, 0.0))
    ops = [(2, 3, 1, 2.5), (2, 3, 4, 5.5), (6, 7.5, 1, 2.5)]
    wall_with_openings(mb, e, 0.0, 7.0, "W", ops)
    solid = sum(_area(q) for q, _ in mb.quads)
    assert abs(solid - (70.0 - 1.5 - 1.5 - 2.25)) < 1e-6
    # every face points outward (-y for an edge running +x on a CCW ring)
    for (a, b, c, _d), _ in mb.quads:
        nx = (b[1] - a[1]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[1] - a[1])
        ny = (b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2])
        assert ny < 0 and abs(nx) < 1e-9


def test_gable_walls_follow_roof_and_ridge_faces_the_street():
    ring = [(0, 0), (7, 0), (7, 12), (0, 12)]  # front on y=0 (7 m), deep lot
    g = gable_plan(ring, 0.0, 9.0, (0.0, -1.0))
    assert g is not None and abs(abs(g["r"][1]) - 1.0) < 1e-9  # ridge runs back from the street
    assert abs(gable_z(g, 3.5, 6.0) - 9.0) < 1e-6 and abs(gable_z(g, 0.0, 6.0) - g["z_eave"]) < 1e-6
    mb = Sink()
    st = build_building(mb, ring, {"z_bot": 0.0, "z_top": 9.0, "floors": 2, "wall_mat": "WallSurface_Siding_SlateBlue",
                                    "roof_mat": "RoofSurface_Shingle", "typology": "detached_house",
                                    "roof_style": "sloped_shingle", "year_built": 1925},
                        roles=["front", "party", "rear", "street_side"], entry={"edge": 0, "s": 2.0, "z0": 1.05, "stoop": True})
    assert st["roof"] == "gable" and st["windows"] > 0
    assert any(m == "RoofSurface_Shingle" for _, m in mb.quads)
    assert max(p[2] for q, _ in mb.quads for p in q) <= 9.0 + 0.08
    assert not mb.tris or all(m != "RoofSurface_Shingle" for _, m in mb.tris)  # no flat cap on a gable


def test_irregular_or_big_footprints_fall_back_to_flat_parapet():
    big = [(0, 0), (30, 0), (30, 25), (0, 25)]
    assert gable_plan(big, 0.0, 12.0, (0.0, -1.0)) is None
    mb = Sink()
    st = build_building(mb, big, {"z_bot": 0, "z_top": 18, "floors": 5, "typology": "walkup_prewar", "year_built": 1915,
                                  "roof_style": "flat_parapet"}, roles=["front", "street_side", "rear", "party"])
    assert st["roof"] == "flat" and st["windows"] > 20
    assert any(abs(b[3] - (18 + 0.85 + 0.06)) < 0.2 and b[8] == "Fence_Metal" for b in mb.boxes)  # bracketed cornice
    assert mb.tris  # flat roof cap


def test_garage_gets_open_deck_levels_and_ramp_bay_not_windows():
    ring = [(0, 0), (40, 0), (40, 30), (0, 30)]
    mb = Sink()
    st = build_building(mb, ring, {"z_bot": 0, "z_top": 13.72, "floors": 4, "typology": "parking_garage",
                                   "roof_style": "flat_parapet"}, roles=["front", "street_side", "rear", "street_side"],
                        entry={"edge": 0, "s": 20.0})
    assert st["windows"] == 0 and st["ground"] == "garage"
    deck_floor = [q for q, m in mb.quads if m == "Ground_Parking"]
    assert len(deck_floor) >= 4 * 6
    assert any(m == "Ground_Parking" for _, m in mb.tris)  # roof deck


def test_layout_rules_and_tier2_modules():
    assert [round(t, 3) for t, _ in storefront_bay_layout(22.0, 0.5)] == [0.125, 0.375, 0.625, 0.875]
    assert len(storefront_bay_layout(11.0, 0.25)) == 1
    assert stoop_steps(1.26, None) == 7 and stoop_steps(1.26, 2.0) == 0 and stoop_steps(1.26, 3.6) == 4
    for kit, params in (("stoop_ny", {"n_steps": 6}), ("fire_escape_bay_ny", {"floors": 5, "floor_h_m": 3.1, "width_m": 4.5}),
                        ("sidewalk_shed_ny", {"width_m": 12.0}), ("storefront_awning_ny", {"width_m": 3.6, "z_m": 2.3}),
                        ("stepped_bleachers_ny", {"width_m": 9.0, "depth_m": 3.0})):
        mb = Sink()
        assert build_tier2_module(mb, kit, 5.0, 5.0, 0.0, -1.0, params)
        assert mb.boxes or mb.quads
        zs = [b[2] for b in mb.boxes]
        if kit == "fire_escape_bay_ny":
            assert min(zs) >= 0.15 + 2.4 - 1e-6  # nothing hangs into the pedestrian clearance
    assert not build_tier2_module(Sink(), "gooseneck_hoop_ny", 0, 0, 0, 1, {})
