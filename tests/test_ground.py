"""Continuous city ground: neighbouring blocks meet without steps, real New York slopes inside blocks,
the regional surface at block edges, graded roads, buildings on foundations, roads on the same surface."""
import math
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "pipeline" / "scripts"))

from common import PITCH, SCALE, from_uv, to_ll, to_uv, to_xy  # noqa: E402

from src.gis import slice_exporter as se  # noqa: E402
from src.gis.ground import DETAIL_OUTER, LAND_MIN, GroundField  # noqa: E402
from src.gis.road_grading import MAX_GRADE, corridor_corrections, limit_grades  # noqa: E402
from src.gis.road_graph import RoadNode  # noqa: E402
from src.gis.road_graph import TileGround  # noqa: E402
from src.master_ir.glb_exporter import _build_ground_submesh  # noqa: E402


class SlopedTerrain:
    def height_m(self, x, y):
        return 5.0 + 0.04 * x - 0.03 * y


class BumpyDem:
    """Real elevation with bumps (lat/lon based), always available."""

    def elev(self, lat, lon):
        return 10.0 + 4.0 * math.sin(lat * 9000.0) * math.cos(lon * 7000.0)


def _tile(i, j, real_offset=(800.0, -400.0)):
    gx, gy = from_uv(i * PITCH, j * PITCH)
    return {"gc": [gx, gy], "rc": [gx + real_offset[0], gy + real_offset[1]]}


def _field(**kw):
    tiles = [_tile(0, 0), _tile(1, 0), _tile(0, 1)]
    return GroundField(SlopedTerrain(), tiles, dem=BumpyDem(), to_uv=to_uv, to_ll=to_ll, pitch=PITCH, **kw)


def _world_vertices(sub, origin):
    return [(x + origin[0], -gz + origin[1], y + origin[2]) for x, y, gz in sub["positions"]]


def test_neighbouring_block_grounds_share_their_edge_heights():
    field = _field()
    o0 = [*from_uv(0.0, 0.0), field.height_m(*from_uv(0.0, 0.0))]
    o1 = [*from_uv(PITCH, 0.0), field.height_m(*from_uv(PITCH, 0.0))]
    s0 = _build_ground_submesh(se._ground_grid(0.0, 0.0, o0, field, 8))
    s1 = _build_ground_submesh(se._ground_grid(PITCH, 0.0, o1, field, 8))
    w0, w1 = _world_vertices(s0, o0), _world_vertices(s1, o1)
    n = 8
    right_edge = [w0[b * (n + 1) + n] for b in range(n + 1)]   # u = +70 of block (0, 0)
    left_edge = [w1[b * (n + 1)] for b in range(n + 1)]        # u = -70 of block (1, 0)
    for a, b in zip(right_edge, left_edge):
        assert math.isclose(a[0], b[0], abs_tol=2e-3) and math.isclose(a[1], b[1], abs_tol=2e-3)
        assert math.isclose(a[2], b[2], abs_tol=2e-3)
    # a sloped grid, not a flat slab, and every normal points up
    assert max(v[2] for v in w0) - min(v[2] for v in w0) > 3.0
    assert all(nrm[1] > 0.5 for nrm in s0["normals"])
    assert len(s0["indices"]) == 3 * 2 * n * n


def test_block_ground_meets_the_regional_surface_at_block_edges():
    field = _field()
    inside = []
    for k in range(-6, 7):
        x, y = from_uv(k * 10.0, 0.0)
        inside.append(abs(field.height_m(x, y) - field.regional_m(x, y)))
        ex, ey = from_uv(PITCH / 2, k * 10.0)          # on the block edge
        assert math.isclose(field.height_m(ex, ey), field.regional_m(ex, ey), abs_tol=1e-9)
        ex, ey = from_uv(DETAIL_OUTER + 0.5, k * 10.0)   # past the fade
        assert math.isclose(field.height_m(ex, ey), field.regional_m(ex, ey), abs_tol=1e-9)
    assert max(inside) > 0.2


class RealHill:
    """Real New York on a steady 6% slope towards real east, and the city terrain grid that
    ``city_terrain.py`` would make from it (real elevation x0.5 at the real place a game point shows)."""

    def elev(self, lat, lon):
        rx, _ = to_xy(lat, lon)
        return 20.0 + 0.06 * rx

    def height_m(self, x, y):
        return 0.5 * (20.0 + 0.06 * (x / SCALE))


def test_slopes_are_new_yorks_real_slopes_inside_and_between_blocks():
    hill = RealHill()
    tiles = []
    for i in range(-1, 2):
        gx, gy = from_uv(i * PITCH, 0.0)
        tiles.append({"gc": [gx, gy], "rc": [gx / SCALE, gy / SCALE]})
    field = GroundField(hill, tiles, dem=hill, to_uv=to_uv, to_ll=to_ll, pitch=PITCH)
    # inside the middle block, 20 m along real east: the real rise
    a, b = (-10.0, 3.0), (10.0, 3.0)
    assert math.isclose((field.height_m(*b) - field.height_m(*a)) / 20.0, 0.06, abs_tol=0.004)
    # between block centres the regional surface climbs at the same real slope
    c0, c1 = tiles[0]["gc"], tiles[2]["gc"]
    rise = field.regional_m(*c1) - field.regional_m(*c0)
    assert math.isclose(rise / (c1[0] - c0[0]), 0.06, abs_tol=1e-6)


def test_highway_blocks_keep_the_regional_surface_and_land_stays_above_the_sea():
    field = _field(no_detail={(0, 0)})
    for k in range(-6, 7):
        x, y = from_uv(k * 10.0, k * 5.0)
        assert field.height_m(x, y) == field.regional_m(x, y)

    class LowLand:
        def height_m(self, x, y):
            return LAND_MIN + 0.01

    class DeepDem:
        def elev(self, lat, lon):
            return -50.0 if math.sin(lon * 40000.0) > 0 else 30.0

    low = GroundField(LowLand(), [_tile(0, 0)], dem=DeepDem(), to_uv=to_uv, to_ll=to_ll, pitch=PITCH)
    assert min(low.height_m(*from_uv(k * 3.0, 0.0)) for k in range(-12, 13)) >= LAND_MIN


def test_buildings_sit_on_a_foundation_and_keep_their_roof_height():
    terrain = SlopedTerrain()
    pts = [from_uv(-10.0, -10.0), from_uv(10.0, -10.0), from_uv(10.0, 10.0), from_uv(-10.0, 10.0)]
    centre = terrain.height_m(*from_uv(0.0, 0.0))
    base, height = se._seated(pts, centre, 20.0, terrain)
    assert math.isclose(base, min(terrain.height_m(x, y) for x, y in pts))
    assert math.isclose(base + height, centre + 20.0)


def test_road_heights_follow_the_same_ground_surface():
    field = _field()
    tiles = [{"id": 1, **_tile(0, 0)}, {"id": 2, **_tile(1, 0)}]
    ground = TileGround(tiles, {1, 2}, SlopedTerrain(), field)
    x, y = from_uv(12.0, -7.0)
    assert ground.z_at(x, y) == round(field.height_m(x, y), 2)
    far_x, far_y = from_uv(5 * PITCH, 0.0)
    assert ground.z_at(far_x, far_y) is None


def _node(key, x, y, z, kind="street"):
    return RoadNode(key=key, x=x, y=y, z=z, width=12.0, kind=kind)


def test_road_grading_limits_grades_and_lays_smooth_ramps():
    # streets along the street grid: a 9 m step between u = 25 and 35 makes link 1-2 rise 30%;
    # node 4 is a fixed bridge deck end
    pos = {1: 0.0, 2: 30.0, 3: 60.0, 4: 90.0}
    zs = {1: 0.0, 2: 9.0, 3: 9.0, 4: 9.0}
    nodes = {k: _node(k, *from_uv(u, 0.0), zs[k], kind="bridge" if k == 4 else "street") for k, u in pos.items()}
    for a, b in ((1, 2), (2, 3), (3, 4)):
        nodes[a].links[b] = 12.0
        nodes[b].links[a] = 12.0
    graded = limit_grades(nodes)
    assert graded[4] == 9.0                                 # the deck end does not move
    for a, b in ((1, 2), (2, 3), (3, 4)):
        assert abs(graded[b] - graded[a]) <= MAX_GRADE * 30.0 + 1e-3

    def base_h(x, y):                                       # the natural ground with the step
        u = to_uv(x, y)[0]
        return 9.0 * min(1.0, max(0.0, (u - 25.0) / 10.0))

    corr = corridor_corrections(nodes, graded, base_h, to_uv=to_uv, from_uv=from_uv)
    assert corr
    # along the street centre the corrected ground never rises faster than the limit
    prev = None
    for i in range(0, 13):                                  # u = 0 .. 60 m on the 5 m lattice
        z = base_h(*from_uv(i * 5.0, 0.0)) + corr.get((i, 0), 0.0)
        if prev is not None:
            assert abs(z - prev) / 5.0 <= MAX_GRADE + 0.02
        prev = z
    # and it reaches the graded heights at the street's nodes
    assert math.isclose(base_h(*from_uv(30.0, 0.0)) + corr.get((6, 0), 0.0), graded[2], abs_tol=0.3)


def test_only_real_water_dips_below_the_sea():
    """Near the shore the regional surface is low; a block's full-size real dip must not push real land
    below the sea plane (it showed as puddles on dry streets), but real water may go below it."""

    class Shore:
        def height_m(self, x, y):
            return 0.2                                       # the terrain grid's sea/shore minimum

    class Window:
        def elev(self, lat, lon):
            rx, ry = to_xy(lat, lon)
            return -10.0 if rx > 820.0 else 30.0 if rx < 790.0 else 3.0   # sea / high ground / low land

    field = GroundField(Shore(), [_tile(0, 0)], dem=Window(), to_uv=to_uv, to_ll=to_ll, pitch=PITCH)
    seen_land = seen_water = False
    for k in range(-12, 13):
        x, y = k * 3.0, 0.0                                  # along real east, across all three zones
        e = Window().elev(*to_ll(800.0 + x, -400.0 + y))
        h = field.height_m(x, y)
        if e >= 0.5:
            assert h >= LAND_MIN
            seen_land = True
        elif field.local(x, y) is not None and field.local(x, y)[0] > 0.9:
            assert h < 0.0
            seen_water = True
    assert seen_land and seen_water


def test_direct_official_dem_mode_preserves_source_elevation_without_legacy_scaling():
    """A contiguous scope cannot inherit the compressed city's terrain scale."""

    class RegionalTerrain:
        def height_m(self, _x, _y):
            return 2.0

    class OfficialDem:
        def elev(self, _lat, _lon):
            return 31.75

    x, y = from_uv(0.0, 0.0)
    field = GroundField(
        RegionalTerrain(), [{"gc": [x, y], "rc": [2600.0, 8200.0]}], dem=OfficialDem(),
        to_uv=to_uv, to_ll=to_ll, pitch=PITCH, direct_dem=True,
    )
    assert field.height_m(x, y) == 31.75
