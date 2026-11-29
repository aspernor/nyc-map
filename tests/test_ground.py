"""Continuous city ground: neighbouring blocks meet without steps, local relief fades to the terrain
at block edges, buildings sit on foundations, and roads use the same surface."""
import math
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "pipeline" / "scripts"))

from common import PITCH, from_uv, to_ll, to_uv  # noqa: E402

from src.gis import slice_exporter as se  # noqa: E402
from src.gis.ground import DETAIL_OUTER, LAND_MIN, GroundField  # noqa: E402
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


def test_local_relief_is_zero_at_block_edges_and_present_inside():
    field = _field()
    terrain = SlopedTerrain()
    inside = []
    for k in range(-6, 7):
        x, y = from_uv(k * 10.0, 0.0)
        inside.append(abs(field.height_m(x, y) - terrain.height_m(x, y)))
        ex, ey = from_uv(PITCH / 2, k * 10.0)          # on the block edge
        assert math.isclose(field.height_m(ex, ey), terrain.height_m(ex, ey), abs_tol=1e-9)
        ex, ey = from_uv(DETAIL_OUTER + 0.5, k * 10.0)   # past the fade
        assert math.isclose(field.height_m(ex, ey), terrain.height_m(ex, ey), abs_tol=1e-9)
    assert max(inside) > 0.2


def test_highway_blocks_keep_the_smooth_terrain_and_land_stays_above_the_sea():
    terrain = SlopedTerrain()
    field = _field(no_detail={(0, 0)})
    for k in range(-6, 7):
        x, y = from_uv(k * 10.0, k * 5.0)
        assert field.height_m(x, y) == terrain.height_m(x, y)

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
