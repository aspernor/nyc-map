"""Seam-carved Liberty atlas: rigid 1:1 placement, coast shaping and street stitching."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import shapely
from shapely.geometry import LineString, Polygon, box

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.gis import world_atlas_seam as ws  # noqa: E402


def test_rigid_placement_is_1to1_non_overlapping_and_keeps_real_order():
    # four 300 m blocks stacked N-S 900 m apart in reality, squeezed onto a 1 km wide island
    real = [box(0, y, 300, y + 300) for y in (0, 900, 1800, 2700)]
    reals = np.array([[150.0, y + 150.0] for y in (0, 900, 1800, 2700)])
    rel = [[shapely.affinity.translate(p, -c[0], -c[1])] for p, c in zip(real, reals)]
    targets = reals * 0.2  # compressed: all four would overlap
    land = {"manhattan": box(-600, -400, 600, 1500)}
    pos, rep = ws.place_rigid_clusters(rel, targets, ["manhattan"] * 4, reals, landmass_layout=land, iters=400)
    placed = [shapely.affinity.translate(r[0], *p) for r, p in zip(rel, pos)]
    for a, p in zip(real, placed):
        assert abs(a.area - p.area) < 1e-6  # true 1:1, never scaled
    for i in range(4):
        for j in range(i + 1, 4):
            assert placed[i].distance(placed[j]) >= ws.ZONE_GAP_SAME_M - 1.0
    ys = [p[1] for p in pos]
    assert ys == sorted(ys)  # real south-to-north order kept
    assert rep["residual_overlap_pairs"] == 0 and rep["residual_order_violations"] == 0


def test_wobble_clip_is_deterministic_and_close_to_the_clip():
    a = ws._wobble_clip(ws._SI_CLIP_LL, 4)
    b = ws._wobble_clip(ws._SI_CLIP_LL, 4)
    base = ws._ll_poly(ws._SI_CLIP_LL)
    assert a.equals(b)
    assert a.is_valid and abs(a.area - base.area) / base.area < 0.15
    assert a.hausdorff_distance(base) <= ws.CLIP_WOBBLE_M + 60.0


def test_dangling_ends_snap_onto_coastal_ring_and_split_it():
    ring = [LineString([(0, 0), (200, 0)])]
    streets = {"tier_b_local": [LineString([(50, 100), (50, 20)]), LineString([(150, 100), (150, 25)])]}
    stats = ws._stitch(streets, ring, box(-50, -50, 250, 150), out_key="coastal_ring", link_key="ring_link",
                       snap=ws.RING_SNAP_M, link_expressways=False)
    assert stats["snaps"] == 2
    assert len(streets["coastal_ring"]) == 3  # ring cut at both T-junctions
    ends = {tuple(np.round(c, 3)) for ln in streets["coastal_ring"] for c in (ln.coords[0], ln.coords[-1])}
    assert (50.0, 0.0) in ends and (150.0, 0.0) in ends


def test_short_dead_end_stubs_are_pruned_but_connected_streets_stay():
    streets = {
        "tier_b_local": [LineString([(0, 0), (100, 0)]), LineString([(100, 0), (100, 20)]),
                         LineString([(100, 0), (200, 0)])],
    }
    removed = ws._prune_stubs(streets, ("tier_b_local",), ("tier_b_local",))
    # the 20 m stub hangs off a junction and is removed; the two 100 m streets keep their dead ends
    assert removed == 1
    assert len(streets["tier_b_local"]) == 2


def test_times_square_extends_the_midtown_hub_as_one_polygon():
    import src.gis.world_atlas as wa

    x, y = wa.latlon_to_utm(40.7535, -73.9885)  # ~38th St & 7th Ave: inside the 34th-42nd hub
    hub = box(x - 150, y - 200, x + 150, y + 200)
    out = ws.extend_zones({"hub_midtown": hub})
    tsq = shapely.Point(*wa.latlon_to_utm(*ws.TIMES_SQUARE_LL))
    assert isinstance(out["hub_midtown"], Polygon)
    assert out["hub_midtown"].contains(tsq)
    assert out["hub_midtown"].contains(hub.buffer(-1.0))


def test_aerial_chunk_bbox_and_mask_without_network():
    from src.gis import world_atlas_aerial as wae

    x0, y0, x1, y1 = wae._chunk_bbox3857(734, 6097)  # an 800 m chunk in Midtown (UTM 18N)
    assert x1 > x0 and y1 > y0
    assert 1000.0 < (x1 - x0) < 1200.0  # ~840 m real is ~1.3x that in web mercator at 40.7 N
    m = wae._rasterize(box(0, 0, 100, 50), 0.0, 50.0, 80, 40)
    assert m.shape == (40, 80) and 0.9 < m.sum() / (80 * 40) <= 1.0
