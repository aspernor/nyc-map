from shapely.geometry import Polygon

from src.gis.ground_topology import canonicalize_ground_features


def _area(rows, *, athletic=False):
    total = 0.0
    for row in rows:
        data = row["poly"] if athletic else row
        total += Polygon(data["outer"], data.get("holes", [])).area
    return total


def test_canonicalizer_unions_overlapping_court_source_rows():
    features = {
        "athletic_courts": [
            {"poly": {"outer": [[0, 0], [4, 0], [4, 4], [0, 4]]}, "sport": "bkb"},
            {"poly": {"outer": [[2, 0], [6, 0], [6, 4], [2, 4]]}, "sport": "hdb"},
        ]
    }
    result = canonicalize_ground_features(features)

    assert _area(result["athletic_courts"], athletic=True) == 24.0
    assert len(result["athletic_courts"]) == 1


def test_canonicalizer_prevents_lawn_from_returning_under_a_sidewalk():
    features = {
        "sidewalks": [{"outer": [[0, 0], [4, 0], [4, 2], [0, 2]]}],
        "grass_lawns": [{"outer": [[0, 0], [4, 0], [4, 4], [0, 4]]}],
    }
    result = canonicalize_ground_features(features)

    assert _area(result["sidewalks"]) == 8.0
    assert _area(result["grass_lawns"]) == 8.0
    sidewalk = Polygon(result["sidewalks"][0]["outer"])
    lawn = Polygon(result["grass_lawns"][0]["outer"], result["grass_lawns"][0]["holes"])
    assert sidewalk.intersection(lawn).area == 0.0
