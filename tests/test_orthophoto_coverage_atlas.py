from __future__ import annotations

from shapely.geometry import Polygon

from src.gis.orthophoto_coverage_atlas import _geometry_to_pixel_points
from common import to_xy


def test_local_geometry_projects_inside_its_orthophoto_bbox():
    origin = to_xy(40.8303, -73.9437)
    points = _geometry_to_pixel_points(
        Polygon([(0, 0), (1, 0), (1, 1), (0, 1)]),
        origin_xy=origin,
        bbox_ll=[40.82, -73.95, 40.84, -73.93], zoom=20,
    )
    assert len(points) == 1
    assert all(x >= 0.0 and y >= 0.0 for x, y in points[0])
