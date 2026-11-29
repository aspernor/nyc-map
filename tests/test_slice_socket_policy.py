from src.gis.slice_exporter import _sockets


class _FlatGround:
    def height_m(self, x, y):
        return 4.0


def test_real_location_export_does_not_emit_invented_placeholder_street_furniture():
    assert _sockets(0.0, 0.0, (0.0, 0.0), _FlatGround(), 4.0, include_placeholder_sockets=False) == []


def test_synthetic_fallback_remains_available_when_no_real_feature_mode_is_requested():
    sockets = _sockets(0.0, 0.0, (0.0, 0.0), _FlatGround(), 4.0)
    assert len(sockets) == 9
    assert sum(item["socket"] == "traffic_signal_ny" for item in sockets) == 2
    assert all(item["z"] == 0.0 for item in sockets)
