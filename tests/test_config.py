"""Smoke tests for modular district configuration and Clean-IP architecture rules."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_districts_config_valid():
    cfg = json.loads((ROOT / "config" / "districts.json").read_text(encoding="utf-8"))
    assert cfg["world"]["distance_scale"] == 0.25
    assert cfg["world"]["elevation_scale"] <= 0.55
    assert cfg["world"]["max_road_grade_pct"] <= 15.0
    assert cfg["world"]["fivem_mode"] == "hide_los_santos_native_bounds"
    assert cfg["world"]["export_master_format"] in ("glb", "usd")

    ids = [d["id"] for d in cfg["districts"]]
    assert len(ids) == len(set(ids)), "Duplicate district IDs"

    v1 = {d["id"] for d in cfg["districts"] if d.get("v1_launch") and d.get("enabled")}
    assert v1 == {"manhattan", "bronx", "brooklyn_core", "queens_west"}

    # Ensure Rockaways bridges to Brooklyn, not Coney Island
    rock = next(d for d in cfg["districts"] if d["id"] == "rockaways")
    assert rock["bridge_target"] == "brooklyn_core"


def test_streaming_budget_caps():
    cfg = json.loads((ROOT / "config" / "districts.json").read_text(encoding="utf-8"))
    b = cfg["streaming_budget_per_block"]
    assert b["hd_max_tris"] <= 25000
    assert b["lod_max_tris"] <= 3000
    assert b["slod_max_tris"] <= 500
    assert b["ytd_max_mb"] <= 12.0
    assert b["max_texture_res"] <= 1024
