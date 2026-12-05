"""Planned transit for the Liberty atlas: street-following routing, train-friendly curves, typed segments."""
from __future__ import annotations

import math
import sys
from pathlib import Path

from shapely.geometry import LineString, Point, box

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.gis import world_atlas_transit as wt  # noqa: E402


def test_fillet_rounds_a_right_angle_with_the_requested_radius():
    coords, corners = wt.fillet([(0, 0), (300, 0), (300, 300)], 60.0)
    assert len(corners) == 1 and abs(corners[0][0] - 60.0) < 1e-6
    ln = LineString(coords)
    # the arc cuts the corner by r*(sqrt2-1) and keeps both straight ends
    assert abs(ln.distance(Point(300, 0)) - 60.0 * (math.sqrt(2) - 1)) < 0.5
    assert coords[0] == (0.0, 0.0) and coords[-1] == (300.0, 300.0)


def test_spurs_into_a_stop_are_cut_out():
    path = [(1, True), (2, True), (7, True), (7, False), (3, True)]
    assert wt.cancel_spurs(path) == [(1, True), (2, True), (3, True)]


def test_smooth_track_removes_a_short_jog_but_stays_near_the_street():
    # an avenue with a 12 m jog at a seam: the train should run straight through it
    raw = [(0, 0), (400, 0), (400, 12), (800, 12)]
    track, corners, dev = wt.smooth_track(raw)
    assert all(r >= wt.MIN_CURVE_R_M for r, _ in corners)
    assert dev <= wt.MAX_DEVIATION_M


def test_platform_slides_off_a_curve_onto_a_straight():
    coords, _ = wt.fillet([(0, 0), (400, 0), (400, 400)], 60.0)
    line = LineString(coords)
    s_corner = line.project(Point(400, 0))
    s, straight = wt.straight_platform_at(line, s_corner)
    assert straight and abs(s - s_corner) <= wt.STATION_SLIDE_M
    assert wt._sag(line, s - wt.PLATFORM_M / 2, s + wt.PLATFORM_M / 2) <= wt.PLATFORM_DEV_M


def test_routing_prefers_avenues_and_types_water_as_bridge():
    # two blocks of land joined by a bridge; an avenue loop and a cheaper-looking diagonal local street
    land = box(-50, -50, 450, 250).union(box(550, -50, 1050, 250))
    roads = {
        "arterial": [LineString([(0, 0), (400, 0)]), LineString([(0, 0), (0, 200)]), LineString([(0, 200), (400, 200)]),
                     LineString([(600, 0), (1000, 0)])],
        "tier_b_local": [LineString([(0, 200), (400, 0)])],
        "bridge": [LineString([(400, 0), (600, 0)])],
    }
    g = wt.RoadGraph(roads)
    path = g.route(g.snap((0, 200)), g.snap((1000, 0)), {})
    used = {str(g.seg_cls[si]) for si, _ in path}
    assert "bridge" in used
    line = LineString(g.coords(path))
    segs = wt._segment_types(line, [0.0, line.length], ["underground"], land, roads["bridge"])
    kinds = [t for t, _ in segs]
    assert "bridge" in kinds
    # an underground line meeting a bridge climbs onto an elevated approach first
    i = kinds.index("bridge")
    assert kinds[i - 1] == "elevated"
