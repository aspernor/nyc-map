"""Checks for generated postal data and standalone FiveM resources."""
import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path

from src.gis.postal_generator import generate_postals


ROOT = Path(__file__).resolve().parents[1]


def test_postal_generator_preview_output(tmp_path):
    output = tmp_path / "postals.json"
    records = generate_postals(ROOT / "preview" / "city-base.json", output)
    assert len(records) >= 150
    assert len({record["code"] for record in records}) == len(records)
    assert all(len(record["code"]) == 4 and record["code"].isdigit() for record in records)
    assert all(isinstance(record["x"], float) and isinstance(record["y"], float) for record in records)
    assert all(math.isfinite(record["x"]) and math.isfinite(record["y"]) for record in records)
    assert json.loads(output.read_text(encoding="utf-8")) == records


def test_fivem_resource_files_and_sanity():
    loader = ROOT / "targets" / "fivem_gtav" / "resources" / "city_world_loader"
    postals = ROOT / "targets" / "fivem_gtav" / "resources" / "city_postals"
    for path in (loader / "fxmanifest.lua", loader / "config.lua", loader / "data" / "water.xml", postals / "fxmanifest.lua"):
        assert path.is_file(), path
    loader_manifest = (loader / "fxmanifest.lua").read_text(encoding="utf-8")
    assert "fx_version 'cerulean'" in loader_manifest and "game 'gta5'" in loader_manifest
    config = (loader / "config.lua").read_text(encoding="utf-8")
    for setting in ("Config.HideVanillaMap = true", "Config.DisableVanillaDispatch = true", "Config.DisableVanillaTrains = true", "Config.UnloadIpls"):
        assert setting in config
    water = ET.parse(loader / "data" / "water.xml").getroot()
    assert water.tag == "WaterData"
    assert water.find(".//z[@value='0.0']") is not None
    postal_manifest = (postals / "fxmanifest.lua").read_text(encoding="utf-8")
    assert "files { 'data/postals.json' }" in postal_manifest
