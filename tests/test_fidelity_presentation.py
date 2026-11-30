from src.gis.fidelity_presentation import _presentation_content_hash, clip_source_buildings


def test_presentation_hash_is_stable_and_changes_with_source_geometry():
    common = {
        "scope_id": "sugar_hill",
        "tile_id": 1480611,
        "local_center_xy": (20.0, 20.0),
        "span_m": 50.0,
        "gate": {"geometry_status": "source_geometry_ready"},
    }
    features = {"sidewalks": [{"outer": [[0, 0], [1, 0], [1, 1]]}]}
    first = _presentation_content_hash(real_features=features, **common)
    second = _presentation_content_hash(real_features=features, **common)
    changed = _presentation_content_hash(
        real_features={"sidewalks": [{"outer": [[0, 0], [2, 0], [1, 1]]}]}, **common
    )

    assert first == second
    assert len(first) == 64
    assert first != changed


class _Ground:
    def height_m(self, x, y):
        return x + y


def test_source_massing_keeps_exact_footprint_and_only_uses_roof_when_unclipped():
    buildings = [
        {"pts": [[-2, -2], [2, -2], [2, 2], [-2, 2]], "height": 12, "btype": "0", "source_id": "inside"},
        {"pts": [[4, -1], [8, -1], [8, 1], [4, 1]], "height": 9, "btype": "0", "source_id": "edge"},
    ]
    result = clip_source_buildings(
        buildings, center_xy=(0, 0), span_m=10, ground=_Ground(),
        world_tile_origin_xy=(100, 200), origin_z=300,
        citygml_massing={"inside": {"roof_faces": [[[0, 0, 12], [1, 0, 12], [0, 1, 12]]]},
                         "edge": {"roof_faces": [[[0, 0, 9], [1, 0, 9], [0, 1, 9]]]}},
    )
    assert len(result) == 2
    assert result[0]["height"] == 12
    assert result[0]["citygml_massing"]["roof_faces"]
    assert "citygml_massing" not in result[1]
