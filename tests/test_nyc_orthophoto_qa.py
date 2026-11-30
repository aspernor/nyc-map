from __future__ import annotations

from src.gis.nyc_orthophoto_qa import _tile_range, _world_pixel


def test_tile_range_contains_both_corners_of_a_nyc_source_window():
    bbox = [40.8300, -73.9440, 40.8305, -73.9432]
    z = 20
    min_x, min_y, max_x, max_y = _tile_range(bbox, z)
    for lat, lon in ((bbox[0], bbox[1]), (bbox[2], bbox[3])):
        x, y = _world_pixel(lat, lon, z)
        assert min_x <= x // 256 <= max_x
        assert min_y <= y // 256 <= max_y
