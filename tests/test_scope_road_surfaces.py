from src.gis.slice_exporter import RoadSurfaceIndex, SourcePolygonIndex


def test_source_road_surface_index_uses_local_coordinates_not_legacy_grid():
    roads = [{"coords": [[-10.0, 0.0], [10.0, 0.0]], "width_m": 8.0}]
    index = RoadSurfaceIndex.from_local_features(roads, (100.0, 200.0))

    assert index.contains(100.0, 203.9)
    assert not index.contains(100.0, 204.2)
    assert not index.contains(150.0, 200.0)


def test_source_polygon_surface_index_preserves_holes_and_tile_offset():
    water = SourcePolygonIndex.from_local_features(
        [{
            "outer": [[-8, -8], [8, -8], [8, 8], [-8, 8]],
            "holes": [[[-2, -2], [2, -2], [2, 2], [-2, 2]]],
        }],
        (100.0, 200.0),
    )

    assert water.contains(106.0, 206.0)
    assert not water.contains(100.0, 200.0)
    assert not water.contains(120.0, 200.0)
