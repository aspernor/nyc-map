from pathlib import Path

import xml.etree.ElementTree as ET

from src.gis.nyc_3d_buildings import _building_bin, _numeric_poslists, preflight


def test_missing_citygml_source_is_explicit(tmp_path: Path):
    report = preflight(tmp_path)
    assert report["ready"] is False
    assert report["citygml_files"] == 0
    assert report["archive"] is None


def test_citygml_helpers_keep_bin_and_relative_roof_geometry():
    root = ET.fromstring(
        """<Building><stringAttribute name="BIN"><value>1234567</value></stringAttribute>
        <RoofSurface><posList>1 2 10  4 2 10  4 5 13  1 2 10</posList></RoofSurface></Building>"""
    )
    assert _building_bin(root) == "1234567"
    rings = _numeric_poslists(root)
    assert rings == [[(1.0, 2.0, 10.0), (4.0, 2.0, 10.0), (4.0, 5.0, 13.0), (1.0, 2.0, 10.0)]]
