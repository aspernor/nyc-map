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


def test_incremental_tile_diff_and_v1_filter():
    from src.gis.tile_manifest import active_districts, compute_tile_hash, diff_dirty_tiles, load_districts_config

    cfg = load_districts_config(ROOT / "config" / "districts.json")
    v1_ids = [d["id"] for d in active_districts(cfg, v1_only=True)]
    all_enabled_ids = [d["id"] for d in active_districts(cfg, v1_only=False)]
    assert v1_ids == ["manhattan", "bronx", "brooklyn_core", "queens_west"]
    assert "nj_waterfront_estates" in all_enabled_ids
    assert "city_island" not in all_enabled_ids

    t1 = {"id": "manhattan_10_12", "grid_deg": 29.0, "buildings": [[24.0, 1, 0, 0, 10, 0, 10, 10]]}
    t2 = {"id": "bronx_04_08", "grid_deg": 24.0, "buildings": [[18.0, 0, 0, 0, 8, 0, 8, 8]]}
    prev = {"manhattan_10_12": compute_tile_hash(t1), "bronx_04_08": compute_tile_hash(t2), "old_tile": "deadbeef00000000"}

    # Modify only bronx_04_08 and drop old_tile; manhattan_10_12 must NOT be marked dirty
    t2_edited = {**t2, "buildings": [[22.0, 0, 0, 0, 8, 0, 8, 8]]}
    cur, dirty, removed = diff_dirty_tiles({"manhattan_10_12": t1, "bronx_04_08": t2_edited}, prev)
    assert dirty == {"bronx_04_08"}
    assert removed == {"old_tile"}
    assert cur["manhattan_10_12"] == prev["manhattan_10_12"]


def test_zero_server_branding_leaks():
    """Ensure zero server-specific branding strings exist anywhere in the repo."""
    banned = ("the" + " towns", "towns" + " rp", "thetowns" + "rp", "windy" + " city")
    skip_dirs = {".git", "dl_osm", "dl_census", "dl_water", "dl_terrain", "dl_research", "__pycache__", ".pytest_cache"}
    offenders = []
    for p in ROOT.rglob("*"):
        if any(part in skip_dirs for part in p.parts) or not p.is_file():
            continue
        if p.suffix.lower() in {".png", ".jpg", ".shp", ".shx", ".dbf", ".pyc"}:
            continue
        txt = p.read_text(encoding="utf-8", errors="ignore").lower()
        for term in banned:
            if term in txt:
                offenders.append((str(p.relative_to(ROOT)), term))
    assert not offenders, f"Found banned server-specific branding: {offenders}"


