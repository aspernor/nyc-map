from __future__ import annotations

from src.gis.geometry_audit import audit_feature_index, write_audit_report
from src.gis.geometry_atlas import write_geometry_atlas


def _square(x0: float, y0: float, size: float) -> list[list[float]]:
    return [[x0, y0], [x0 + size, y0], [x0 + size, y0 + size], [x0, y0 + size]]


def test_audit_accepts_disjoint_emitted_geometry(tmp_path):
    index = {
        1: {
            "buildings": [{"pts": _square(-30, -30, 10), "height": 12, "btype": "0"}],
            "sidewalks": [{"outer": _square(10, 10, 12)}],
            "parking_lots": [{"outer": _square(25, 25, 12)}],
            "athletic_courts": [],
            "grass_lawns": [],
            "prop_sockets_local": [{"socket": "tree_street_maple_ny", "lx": 5, "ly": 5}],
        }
    }
    report = write_audit_report(index, tmp_path / "audit.json")
    assert report["summary"] == {"errors": 0, "warnings": 0, "issues": 0}
    assert (tmp_path / "audit.json").is_file()


def test_audit_finds_collision_sources_and_replays_part_selection():
    index = {
        7: {
            # The outer shell is intentionally ignored because two parts cover >=65% of it.
            "buildings": [
                {"pts": _square(-10, -10, 20), "height": 20, "btype": "1", "parts": [
                    {"pts": _square(-10, -10, 7), "height": 20},
                    {"pts": _square(3, -10, 7), "height": 20},
                ]},
                # This one is in the deliberately omitted central setback, so it is valid.
                {"pts": _square(-2, -8, 4), "height": 15, "btype": "0"},
                # This one really intersects the selected west part.
                {"pts": _square(-8, -8, 4), "height": 15, "btype": "0"},
            ],
            "sidewalks": [{"outer": _square(-7, -7, 3)}],
            "parking_lots": [], "athletic_courts": [], "grass_lawns": [],
            "prop_sockets_local": [
                {"socket": "tree_street_maple_ny", "lx": -6, "ly": -6},
                {"socket": "tree_street_maple_ny", "lx": -6.1, "ly": -6.1},
            ],
        }
    }
    report = audit_feature_index(index)
    codes = {issue["code"] for issue in report["issues"]}
    assert {"building_overlap", "site_overlaps_building", "socket_inside_building", "duplicate_socket"} <= codes


def test_audit_rejects_invalid_buildings_and_reports_repaired_site_geometry():
    index = {
        9: {
            "buildings": [{"pts": [[0, 0], [2, 2], [0, 2], [2, 0]], "height": 0, "btype": "0"}],
            "sidewalks": [{"outer": [[0, 0], [2, 2], [0, 2], [2, 0]]}],
            "parking_lots": [], "athletic_courts": [], "grass_lawns": [],
            "prop_sockets_local": [],
        }
    }
    report = audit_feature_index(index)
    codes = {issue["code"] for issue in report["issues"]}
    assert "invalid_building" in codes
    assert "site_feature_repaired" in codes


def test_audit_reports_overlapping_rows_within_one_ground_class():
    index = {
        12: {
            "buildings": [], "sidewalks": [], "parking_lots": [], "grass_lawns": [], "prop_sockets_local": [],
            "athletic_courts": [
                {"poly": {"outer": _square(0, 0, 10)}, "sport": "basketball"},
                {"poly": {"outer": _square(5, 0, 10)}, "sport": "handball"},
            ],
        }
    }
    report = audit_feature_index(index)
    finding = next(issue for issue in report["issues"] if issue["code"] == "site_feature_self_overlap")
    assert finding["feature"] == "athletic_courts"
    assert finding["overlap_m2"] == 50.0


def test_atlas_writes_contact_sheet_for_error_tiles(tmp_path):
    index = {
        1: {
            "buildings": [
                {"pts": _square(-8, -8, 8), "height": 10, "btype": "0"},
                {"pts": _square(-6, -6, 8), "height": 10, "btype": "0"},
            ],
            "sidewalks": [], "parking_lots": [], "athletic_courts": [], "grass_lawns": [], "prop_sockets_local": [],
        }
    }
    manifest = write_geometry_atlas(index, audit_feature_index(index), tmp_path / "atlas")
    assert manifest["error_tile_count"] == 1
    assert (tmp_path / "atlas" / "overview.png").is_file()
    assert (tmp_path / "atlas" / manifest["pages"][0]["file"]).is_file()
    assert (tmp_path / "atlas" / "index.html").is_file()
