"""Phase 1 citywide terrain compiler: numeric building blocks (no network, no game files)."""
from __future__ import annotations

import numpy as np
import pytest

from src.gis import phase1_grid as G


def test_edt_exact_and_feature_transform():
    F = np.zeros((60, 70), bool)
    F[10, 20] = F[45, 5] = F[30, 66] = True
    d, br, bc = G.edt(F, 40, feature=True)
    r, c = np.mgrid[0:60, 0:70]
    pts = np.argwhere(F)
    ex = np.min([np.hypot(r - a, c - b) for a, b in pts], axis=0)
    assert np.abs(np.minimum(ex, 41) - d).max() < 1e-4
    near = d <= 40
    assert np.allclose(np.hypot(r - br, c - bc)[near], d[near], atol=1e-4)


def test_rasterize_is_south_up_on_nodes():
    from shapely.geometry import box

    a = G.rasterize([(box(G.X0 + 4.5, G.Y0 + 1.5, G.X0 + 9.5, G.Y0 + 3.5), 1)], slice(0, 20), slice(0, 20), dtype=np.uint8)
    rows, cols = np.nonzero(a)
    assert (rows.min(), rows.max(), cols.min(), cols.max()) == (2, 3, 5, 9)


def test_harmonic_fill_reproduces_a_plane():
    y, x = np.mgrid[0:40, 0:50]
    Z = (0.3 * x - 0.2 * y + 5).astype(np.float32)
    hole = np.zeros(Z.shape, bool)
    hole[10:30, 15:35] = True
    Zf = G.harmonic_fill(np.where(hole, -50, Z).astype(np.float32), hole, iters=800)
    assert np.abs(Zf - Z)[hole].max() < 0.05


def test_rtin_conforming_bounded_and_border_locked():
    from src.gis import phase1_terrain_mesh as PM
    from src.gis import phase1_terrain_qa as Q

    n = 129
    y, x = np.mgrid[0:n, 0:n]
    Z = (6 * np.sin(x / 13.0) * np.cos(y / 17.0) + np.where(x > 70, 2.5, 0)).astype(np.float32)
    force = np.zeros((n, n), bool)
    P = PM.rtin_strict(Z, force, 0.1)
    E = np.concatenate([P[:, [0, 1]], P[:, [1, 2]], P[:, [2, 0]]])
    k = np.sort(E[..., 1] * n + E[..., 0], axis=1)
    u, cnt = np.unique(k, axis=0, return_counts=True)
    assert cnt.max() == 2                                   # manifold, no T-junction overlaps
    b = u[cnt == 1]
    by, bx = b // n, b % n
    assert ((bx == 0) | (bx == n - 1) | (by == 0) | (by == n - 1)).all(1).all()
    assert len(b) == 4 * (n - 1)                             # every border node is a vertex
    flat = P[..., 1] * n + P[..., 0]
    uv, inv = np.unique(flat.reshape(-1), return_inverse=True)
    V = np.c_[uv % n, uv // n, Z[uv // n, uv % n]].astype(np.float64)
    Zr = Q.raster_tris(V, inv.reshape(-1, 3), 0, 0, n)
    assert np.isfinite(Zr).all()
    assert np.abs(Zr - Z).max() <= 0.1 + 1e-5
    assert len(P) < 0.6 * 2 * (n - 1) ** 2


def test_split_normals_creases_only_past_threshold():
    from src.gis import phase1_terrain_mesh as PM

    # a ridge folded by 60 deg (split) and a 20 deg fold (welded)
    V = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0], [2, 0, 1.73], [2, 1, 1.73]], float)
    T = np.array([[0, 1, 3], [0, 3, 2], [1, 4, 5], [1, 5, 3]])
    src, N, T2 = PM.split_normals(V, T, np.zeros(len(T), int))
    assert len(src) == 8                                     # shared edge 1-3 split into two smoothing groups
    V2 = V.copy()
    V2[4:, 2] = 0.36
    src2, _, _ = PM.split_normals(V2, T, np.zeros(len(T), int))
    assert len(src2) == 6
    src3, _, _ = PM.split_normals(V2, T, np.array([0, 0, 1, 1]))
    assert len(src3) == 8                                    # material seam splits


def test_label_components_and_cluster_link():
    from src.gis import phase1_terrain_qa as Q

    m = np.zeros((30, 30), bool)
    m[2:5, 2:5] = True
    m[20:22, 20:28] = True
    lab = Q.label_components(m)
    assert lab.max() == 2
    v = np.zeros((200, 200), bool)
    v[10, 10] = v[10, 40] = v[150, 150] = True              # 30 m apart -> one cluster; 140 m away -> another
    cl = Q.cluster(v, link_m=40.0)
    assert cl[10, 10] == cl[10, 40] != cl[150, 150] > 0


def test_water_xml_matches_vanilla_schema():
    import xml.etree.ElementTree as ET

    from src.gis import phase1_terrain_mesh as PM

    root = ET.fromstring(PM.water_xml((-1024, -512, 1024, 512)))
    items = root.find("WaterQuads").findall("Item")
    assert len(items) == 8
    tags = [c.tag for c in items[0]]
    assert tags == ["minX", "maxX", "minY", "maxY", "Type", "IsInvisible", "HasLimitedDepth", "z", "a1", "a2", "a3",
                    "a4", "NoStencil"]
    assert all(float(i.find("z").get("value")) == 0.0 for i in items)


def test_coast_pass_bulkhead_beach_and_inland_floor():
    from src.gis import phase1_terrain_compiler as C

    H, W = 80, 120
    owner = np.zeros((H, W), np.int8)
    owner[:, 40:] = 1
    Z = np.where(owner > 0, 0.2, np.nan).astype(np.float32)          # low land: must be lifted
    Z[:, 90:] = 25.0                                                  # a hill cut by the coast further in
    land = owner > 0
    d_in = G.distance_m(~land, 200.0)
    d_out = G.distance_m(land, 200.0)
    d_in[~land] = 0
    d_out[land] = 0
    B = np.zeros((H, W), np.float32)
    B[:40] = 1.0                                                      # the south half is a natural beach
    cf = {"d_in": d_in, "d_out": d_out, "B": B, "N": np.zeros((H, W), np.float32),
          "h_edge": np.full((H, W), 1.5, np.float32)}
    Zc = C.coast_pass(Z, owner, cf)
    water = ~land
    assert Zc[water].max() <= 0.01 and Zc[water & (B == 0)].max() <= C.WATER_SHALLOW + 1e-6
    assert Zc[water].min() >= C.WATER_DEEP - 1e-6
    bulk_edge = land & (d_in <= 1.0) & (B == 0)
    assert Zc[bulk_edge].min() >= C.BULKHEAD_MIN - 1e-4 and Zc[bulk_edge].max() <= C.BULKHEAD_MAX + 1e-4
    assert Zc[land & (B == 0)].min() >= C.INLAND_MIN - 1e-4
    beach_edge = land & (d_in <= 1.0) & (B == 1)
    assert Zc[beach_edge].max() < 0.6
    # lip at the bulkhead stays <= 6 m
    assert (Zc[bulk_edge].max() - C.WATER_SHALLOW) <= 6.0


@pytest.mark.parametrize("dz", [0.0, 3.0, 16.0, 30.0, 60.0])
def test_seam_half_width_rule(dz):
    from src.gis import phase1_terrain_compiler as C

    hw = np.clip(abs(dz) / C.SEAM_GRADE, C.SEAM_HW_MIN, C.SEAM_HW_MAX)
    assert C.SEAM_HW_MIN <= hw <= C.SEAM_HW_MAX
    peak = 1.0 / (1.0 - C.SEAM_EASE)
    need = peak * abs(dz) / (2 * 0.115)
    if need > C.SEAM_HW_MAX:                     # Tier-B extension only where the brief's cap cannot hold 12 %
        hw = min(need, C.SEAM_HW_EXT)
    if need <= C.SEAM_HW_EXT:
        assert peak * abs(dz) / (2 * hw) <= 0.12
    # the eased ramp's measured peak slope is 1 / (1 - e)
    x = np.linspace(0, 1, 20001)
    f = G.ease_ramp(x, C.SEAM_EASE)
    assert f[0] == 0 and abs(f[-1] - 1) < 1e-9 and np.all(np.diff(f) >= 0)
    assert abs(np.diff(f).max() / (x[1] - x[0]) - peak) < 1e-3


def test_lipschitz_cut_removes_cliffs_cut_only():
    H, W = 120, 160
    Z = np.zeros((H, W), np.float32)
    Z[:, 80:] = 25.0
    Z[30:40, 20:30] = np.inf                                      # water: imposes nothing
    mov = np.zeros((H, W), bool)
    mov[:, 70:] = True
    out = G.lipschitz_cut(Z, mov, 0.7)
    assert (out <= Z).all()                                       # never fills
    assert (out[~mov] == Z[~mov]).all()                           # fixed nodes keep their height
    gx, gy = G.gradient(np.where(np.isfinite(out), out, 0)[:, 60:])
    assert np.hypot(gx, gy).max() <= 0.7 * 1.09                   # 8-neighbour chamfer overshoot <= 8.2 %
    assert out[:, -1].min() == 25.0                               # cut reaches only as far as needed


def test_cluster_splits_chained_lines():
    from src.gis import phase1_terrain_qa as Q

    v = np.zeros((40, 1200), bool)
    v[20, ::30] = True                                            # a 1.2 km chain of nodes 30 m apart
    cl = Q.cluster(v, link_m=40.0, max_extent_m=256.0, split_m=128.0)
    ids = np.unique(cl[v])
    assert len(ids) >= 1200 // 128
    for i in ids:
        c = np.nonzero((cl == i).any(0))[0]
        assert c.max() - c.min() <= 256


def test_crack_metric_is_distance_between_edge_polylines():
    from src.gis import phase1_terrain_qa as Q

    s = np.arange(0, 20, 1.0)
    z = np.where(s < 10, -4.0, 2.0)                               # a 6 m bulkhead between s = 9 and 10
    a = np.c_[s, z]
    b = np.c_[s + 0.008, z]                                       # same polyline, shifted by one XY quantum
    assert Q._pt_poly(a, b).max() < 0.01 and Q._pt_poly(b, a).max() < 0.01
    c = np.c_[s, z + 0.05]                                        # a true 5 cm crack
    assert abs(Q._pt_poly(c, a).max() - 0.05) < 1e-6


def test_junction_pins_make_crossing_roads_meet():
    from shapely.geometry import LineString

    from src.gis import phase1_terrain_compiler as C

    H = W = 240
    y, x = np.mgrid[0:H, 0:W]
    Z = np.pad((0.06 * x + 0.03 * y).astype(np.float32), ((0, G.NY - H), (0, G.NX - W)), mode="edge")
    own = np.pad(np.ones((H, W), np.int8), ((0, G.NY - H), (0, G.NX - W)))
    lines = [("arterial", LineString([(G.X0 + 10, G.Y0 + 120), (G.X0 + 230, G.Y0 + 120)])),
             ("expressway", LineString([(G.X0 + 120, G.Y0 + 10), (G.X0 + 120, G.Y0 + 230)]))]
    J = C.road_junctions(lines)
    assert len(J) == 1
    profs = C.road_profiles(Z, own, lines)
    for _ in range(C.JUNCTION_ROUNDS):
        profs = C.road_profiles(Z, own, lines, pins=C.junction_pins(lines, profs, J))
    a, sa, b, sb = J[0]
    assert abs(np.interp(sa, *profs[a]) - np.interp(sb, *profs[b])) < 0.05
    for s_, z_ in profs:
        assert (np.abs(np.diff(z_)) / np.diff(s_)).max() <= C.ROAD_GRADE + 1e-4


def test_ring_plane_ignores_slopes_but_finds_bowls():
    from src.gis import phase1_terrain_qa as Q

    y, x = np.mgrid[0:120, 0:120]
    ramp = (0.1 * x + 0.04 * y).astype(np.float32)
    m = np.ones(ramp.shape, bool)
    m[:, :40] = False                                              # a waterfront: the ring only sees the uphill side
    a, S = Q.ring_plane(ramp, m)
    assert np.abs(a - ramp)[50:85, 60:85].max() < 1e-3
    bowl = (0.01 * ((x - 60.0) ** 2 + (y - 60.0) ** 2)).astype(np.float32)
    a2, _ = Q.ring_plane(bowl, np.ones(bowl.shape, bool))
    assert a2[60, 60] - bowl[60, 60] > 1.5


def test_waterfront_runs_and_smoothing():
    from src.gis import phase1_waterfront as W

    tt = np.array([1] * 20 + [2] * 3 + [1] * 10 + [2] * 15, np.int8)      # a 75 m port blip and a 375 m port run
    runs = W._runs(tt)
    assert sum(ln for _a, ln in runs) == len(tt)
    sm = W.smooth_ring_types(tt)
    lens = [ln for _a, ln in W._runs(sm)]
    assert min(lens) * W.SEG_M >= W.RUN_MIN_M                              # no run shorter than the minimum
    assert (sm[23:33] == 1).all() and (sm[36:46] == 2).all()              # blip absorbed, long run kept


def test_waterfront_coast_profile_flat_zone_and_bank():
    from src.gis import phase1_terrain_compiler as C

    H, W_ = 40, 300
    owner = np.zeros((H, W_), np.int8)
    owner[:, 20:] = 1
    land = owner > 0
    Z = np.where(land, 8.0, np.nan).astype(np.float32)                    # a plateau right behind the coast
    Z[:, 20:40] = 0.4                                                     # low fill at the edge
    d_in = G.distance_m(~land, 400.0)
    d_out = G.distance_m(land, 400.0)
    d_in[~land] = 0
    d_out[land] = 0
    z0 = np.zeros((H, W_), np.float32)
    cf = {"d_in": d_in, "d_out": d_out, "B": z0, "N": z0, "h_edge": z0 + 1.5,
          "hq": z0 + 2.0, "flat": z0 + 44.0, "edge_water": z0 - 12.0}
    Zc = C.coast_pass(Z, owner, cf)
    row = Zc[20]
    flat = land[20] & (d_in[20] <= 44.0)
    assert np.allclose(row[flat], 2.0, atol=0.05)                         # flat quay / esplanade + road zone
    bank = land[20] & (d_in[20] > 46) & (d_in[20] < 100)
    assert np.all(np.diff(row[bank]) <= C.BANK_SLOPE + 0.02)              # wooded slope a road can climb
    assert row[-1] == pytest.approx(8.0, abs=0.05)                        # real ground kept beyond the slope
    assert Zc[~land].min() == pytest.approx(-12.0, abs=1e-4)             # deep quay berth


def test_waterfront_railing_opens_at_piers():
    from shapely.geometry import LineString, box
    from src.gis import phase1_waterfront as W

    ring = np.array([[0, 0], [400, 0], [400, 300], [0, 300], [0, 0]], float)
    main = box(0, 0, 400, 300)
    segs = [{"ring": 0, "s": 12.5 + 25 * i, "xy": np.array([12.5 + 25 * i, 0.0]), "n": np.array([0.0, 1.0]),
             "t": np.array([1.0, 0.0]), "type": "esplanade"} for i in range(16)]
    pier = box(190, -80, 210, 2)
    plan = {"segments": segs, "rings": [ring], "main": main,
            "runs": [{"ring": 0, "type": "esplanade", "seg_idx": list(range(16)), "length_m": 400.0, "closed": False}],
            "piers": [{"geom": pier}]}
    f = W.edge_features(plan, [], [("coastal_ring", LineString([(0, 31), (400, 31)]))], log=lambda m: None)
    rail = f["railings"]
    assert len(rail) == 2 and all(not g.intersects(pier.buffer(W.PIER_LANDING_GAP - 0.01)) for g in rail)
    T = f["trees"]
    assert len(T) and np.allclose(T[:, 1], W.PAVED_M + W.PLANT_M / 2)   # one row in the planted strip
    assert (np.abs(T[:, 0] - 200) > 10).all()                              # none at the pier landing
