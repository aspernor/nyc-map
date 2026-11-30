"""Road graph (GPS / AI traffic) and its compiled nodesN.ynd path files, on a small synthetic city."""
from pathlib import Path

import fivefury as ff

from src.gis import road_graph as rg
from targets.fivem_gtav import paths_compiler as pc

GROUND_Z = 7.5


class FlatTerrain:
    def height_m(self, x, y):
        return GROUND_Z


def _uv_line(*uv):
    """city-base style flat coordinate list from UV points."""
    flat = []
    for u, v in uv:
        flat.extend(rg.from_uv(u, v))
    return flat


def _city():
    # 3 x 3 built tiles around the origin; the tile column at u = 280 is not built.
    tiles, built = [], set()
    for n, (i, j) in enumerate([(i, j) for i in (-1, 0, 1, 2) for j in (-1, 0, 1)]):
        tiles.append({"id": n, "gc": list(rg.from_uv(i * rg.PITCH, j * rg.PITCH))})
        if i <= 1:
            built.add(n)
    ground = rg.TileGround(tiles, built, FlatTerrain())
    streets = [
        [10.0, *_uv_line((-200, 0), (50, 0))],          # ends 10 m short of the cross street
        [18.0, *_uv_line((60, -200), (60, 200))],
        [10.0, *_uv_line((150, -60), (330, -60))],      # runs off the built city at u = 210
    ]
    base = [{"k": "xway", "c": _uv_line((-180, 20), (40, 20))},
            {"k": "el", "c": _uv_line((-180, -40), (40, -40))}]
    return rg.graph_from_records(streets, base, ground, FlatTerrain().height_m)


def test_loose_ends_join_and_roads_stay_on_built_tiles():
    g = _city()
    assert rg.component_sizes(g)[0] == len(g.nodes)  # one connected network
    kinds = {n.kind for n in g.nodes.values()}
    assert "xway" in kinds and "el" not in kinds      # elevated rail is not drivable
    for n in g.nodes.values():
        u, _ = rg.to_uv(n.x, n.y)
        assert u <= 210.5                                 # nothing on the unbuilt tile column
        if n.kind in ("street", "seam"):
            assert n.z == GROUND_Z                        # flat tile pad height, like the compiler
    assert max(n.z for n in g.nodes.values() if n.kind == "xway") > GROUND_Z + 5.0
    for n in g.nodes.values():
        for k in n.links:
            assert ((n.x - g.nodes[k].x) ** 2 + (n.y - g.nodes[k].y) ** 2) ** 0.5 <= rg.NODE_SPACING_M + 0.5


def test_offset_official_centerlines_join_only_when_their_road_pavement_overlaps():
    tiles = []
    for n, (i, j) in enumerate([(i, j) for i in (-1, 0, 1) for j in (-1, 0, 1)]):
        tiles.append({"id": n, "gc": list(rg.from_uv(i * rg.PITCH, j * rg.PITCH))})
    ground = rg.TileGround(tiles, {tile["id"] for tile in tiles}, FlatTerrain())
    # The horizontal street stops before the vertical street's centreline; the
    # 18 m official road widths still overlap in the physical intersection.
    streets = [
        [18.0, *_uv_line((-200, 0), (-4, 0))],
        [18.0, *_uv_line((4, 7), (4, 220))],
    ]
    graph = rg.graph_from_records(streets, [], ground, FlatTerrain().height_m)
    assert len(graph.nodes) > 5
    assert rg.component_sizes(graph) == [len(graph.nodes)]


def test_sub_metre_collinear_source_gap_snaps_but_does_not_need_a_fake_crossing():
    tiles = []
    for n, (i, j) in enumerate([(i, j) for i in (-1, 0, 1) for j in (-1, 0, 1)]):
        tiles.append({"id": n, "gc": list(rg.from_uv(i * rg.PITCH, j * rg.PITCH))})
    ground = rg.TileGround(tiles, {tile["id"] for tile in tiles}, FlatTerrain())
    streets = [
        [10.0, *_uv_line((-200, 0), (-0.6, 0))],
        [10.0, *_uv_line((0.6, 0), (200, 0))],
    ]
    graph = rg.graph_from_records(streets, [], ground, FlatTerrain().height_m)
    assert rg.component_sizes(graph) == [len(graph.nodes)]


def test_lanes_and_speeds_by_road_type():
    assert pc.lanes_for(10.0, "street") == 1 and pc.lanes_for(20.0, "seam") == 2 and pc.lanes_for(22.0, "xway") == 3
    assert pc.speed_for(10.0, "street") == ff.YndNodeSpeed.SLOW
    assert pc.speed_for(22.0, "xway") == ff.YndNodeSpeed.FAST


def test_compiled_path_files_read_back_with_resolved_links(tmp_path):
    g = _city()
    report = pc.build_paths_resource(g, tmp_path / pc.RESOURCE_NAME)
    stream = tmp_path / pc.RESOURCE_NAME / "stream_enhanced"
    files = sorted(stream.glob("nodes*.ynd"))
    assert report["nodes"] == len(g.nodes) and len(files) == report["areas"] >= 1
    by_area = {}
    for f in files:
        ynd = ff.read_ynd(Path(f).read_bytes())
        assert f.name == f"nodes{ynd.area_id}.ynd"
        by_area[int(ynd.area_id)] = ynd
    assert sum(len(y.nodes) for y in by_area.values()) == len(g.nodes)
    for ynd in by_area.values():
        for node in ynd.nodes:
            for link in node.links:
                assert int(link.area_id) in by_area and int(link.node_id) < len(by_area[int(link.area_id)].nodes)
                assert 1 <= link.distance <= 255 and link.lanes_to_other_node >= 1
    manifest = (tmp_path / pc.RESOURCE_NAME / "fxmanifest.lua").read_text(encoding="utf-8")
    assert "fx_version 'cerulean'" in manifest and "game 'gta5'" in manifest


def test_contiguous_road_records_keep_official_local_offsets_at_one_to_one_scale():
    first = {"id": 501, "gc": [100.0, 200.0], "rc": [1000.0, 2000.0], "source_mode": "contiguous_1to1"}
    second = {"id": 502, "gc": [240.0, 200.0], "rc": [1140.0, 2000.0], "source_mode": "contiguous_1to1"}
    feature_index = {
        501: {"rc_win": [1000.0, 2000.0], "roads": [{"width_m": 12.0, "coords": [[-20, 0], [70, 0]]}]},
        502: {"rc_win": [1140.0, 2000.0], "roads": [{"width_m": 9.0, "coords": [[-70, 0], [20, 0]]}]},
    }
    rows = rg.contiguous_road_records([first, second], feature_index)
    assert rows == [[12.0, 80.0, 200.0, 170.0, 200.0], [9.0, 170.0, 200.0, 260.0, 200.0]]


def test_contiguous_road_records_reject_misaligned_feature_index():
    tile = {"id": 501, "gc": [0.0, 0.0], "rc": [1000.0, 2000.0], "source_mode": "contiguous_1to1"}
    bad_features = {501: {"rc_win": [1001.0, 2000.0], "roads": []}}
    try:
        rg.contiguous_road_records([tile], bad_features)
    except ValueError as exc:
        assert "source centre" in str(exc)
    else:
        raise AssertionError("misaligned source data must fail closed")
