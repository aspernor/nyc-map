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


def test_slots_manifest_34_seam_clearance_waterfront_and_bluff_contracts():
    """Verify all 34 Wave 1 + Wave 2 slots satisfy clearance, landmass, waterfront, bluff & curb contracts."""
    import math
    from shapely.geometry import LineString, Point, Polygon, shape
    from shapely.ops import unary_union

    slots = json.loads((ROOT / "config" / "slots_manifest.json").read_text(encoding="utf-8"))
    wave1_count = sum(1 for s in slots if s["wave"] == 1)
    wave2_count = sum(1 for s in slots if s["wave"] == 2)
    total_slots = len(slots)
    assert wave1_count == 18
    assert wave2_count == 16
    assert total_slots == 34

    land_doc = json.loads((ROOT / "pipeline" / "work" / "land_game_v6.geojson").read_text(encoding="utf-8"))
    land = shape(land_doc).buffer(0)
    parts = list(land.geoms) if hasattr(land, "geoms") else [land]
    coast = unary_union([LineString(p.exterior.coords) for p in parts if p.area > 20_000.0])

    by_id = {s["slot_id"]: s for s in slots}
    polys: dict[str, Polygon] = {}
    seen_dims: set[tuple[float, float]] = set()

    required_waterfront = {
        "bx_rpt",
        "mn_polo_grounds",
        "qn_queensbridge",
        "qn_ravenswood",
        "qn_astoria",
        "mn_wagner",
        "mn_jefferson",
        "mn_smith",
        "mn_baruch",
        "bk_red_hook",
        "bk_coney_island_surfside",
        "si_stapleton",
    }
    dense_blocks = {"mn_sugar_hill", "bx_sevside_187", "bk_flatbush", "bk_canarsie"}

    for s in slots:
        sid = s["slot_id"]
        ring = [(float(p[0]), float(p[1])) for p in s["footprint_polygon_world"]]
        poly = Polygon(ring)
        assert poly.is_valid and not poly.is_empty, f"{sid} invalid polygon"
        polys[sid] = poly

        # 1. Zero vertices or polygon area outside land_game_v6.geojson
        assert poly.difference(land).area < 1e-6, f"{sid} extends outside land_game_v6.geojson"
        assert land.covers(poly), f"{sid} not fully covered by land_game_v6.geojson"
        for vx, vy in ring:
            assert land.covers(Point(vx, vy)), f"{sid} vertex ({vx}, {vy}) outside land"

        # 2. Unique parcel sizing (no uniform box stamping)
        w_m = round(math.hypot(ring[1][0] - ring[0][0], ring[1][1] - ring[0][1]), 1)
        d_m = round(math.hypot(ring[2][0] - ring[1][0], ring[2][1] - ring[1][1]), 1)
        assert (w_m, d_m) not in seen_dims, f"Duplicate stamped size ({w_m}x{d_m}) on {sid}"
        seen_dims.add((w_m, d_m))
        if sid == "bx_rpt":
            assert 180.0 <= w_m <= 195.0 and 125.0 <= d_m <= 140.0, f"bx_rpt size {w_m}x{d_m} out of target range"
        if sid in dense_blocks:
            assert 95.0 <= w_m <= 130.0 and 75.0 <= d_m <= 100.0, f"Dense block {sid} size {w_m}x{d_m} out of range"

        # 3. Waterfront shoreline snapping & tagging
        d_coast = float(poly.distance(coast))
        if sid in required_waterfront or d_coast <= 80.0:
            assert s.get("waterfront") is True, f"{sid} within {d_coast:.1f}m of coast must set waterfront=True"
            wf_edges = s.get("waterfront_edge_indices")
            assert isinstance(wf_edges, list) and len(wf_edges) >= 1
            assert 0 not in wf_edges, f"{sid} primary inland street edge 0 must not be marked waterfront"
            assert 4.0 <= d_coast <= 12.0, f"{sid} shoreline collar {d_coast:.2f}m out of [4.0, 12.0]m"
        else:
            assert not s.get("waterfront"), f"Inland slot {sid} ({d_coast:.1f}m from coast) marked waterfront"

        # 4. Valid curb_entry_points at pad_z strictly on land (never in water)
        entries = s.get("curb_entry_points") or []
        assert len(entries) >= 2, f"{sid} must have >= 2 curb_entry_points"
        pad_z = float(s["pad_z"])
        wf_set = set(s.get("waterfront_edge_indices") or [])
        n_v = len(ring)
        for ep in entries:
            assert len(ep) == 3 and math.isclose(float(ep[2]), pad_z, abs_tol=1e-3)
            pt = Point(float(ep[0]), float(ep[1]))
            assert land.covers(pt), f"{sid} curb entry {ep} lies in water"
            # Must not sit on any waterfront edge
            for ei in wf_set:
                wf_edge = LineString([ring[ei], ring[(ei + 1) % n_v]])
                assert wf_edge.distance(pt) > 0.5, f"{sid} curb entry {ep} sits on waterfront edge {ei}"

    # 5. Zero overlaps and >= 18.0 m minimum street-corridor clearance across all 496 pairs
    sids = list(polys.keys())
    for i in range(len(sids)):
        for j in range(i + 1, len(sids)):
            a, b = sids[i], sids[j]
            assert not polys[a].intersects(polys[b]), f"Slots {a} and {b} overlap"
            dist = float(polys[a].distance(polys[b]))
            assert dist >= 18.0, f"Slots {a} <-> {b} clearance {dist:.2f}m < 18.0m"

    assert polys["bk_canarsie"].distance(polys["bk_breukelen"]) >= 18.0
    assert polys["qn_queensbridge"].distance(polys["qn_ravenswood"]) >= 18.0

    # 6. Symmetric steep-bluff retaining-collar metadata on Coogan's Bluff & Staten Island North Shore
    for upper, lower in (("mn_sugar_hill", "mn_polo_grounds"), ("si_park_hill", "si_stapleton")):
        u_bluffs = {b["partner_slot_id"]: b for b in (by_id[upper].get("bluff_neighbors") or [])}
        l_bluffs = {b["partner_slot_id"]: b for b in (by_id[lower].get("bluff_neighbors") or [])}
        assert lower in u_bluffs and upper in l_bluffs
        assert u_bluffs[lower]["role"] == "upper_bluff" and l_bluffs[upper]["role"] == "lower_toe"
        assert u_bluffs[lower]["abs_delta_z"] >= 3.0
        assert u_bluffs[lower]["direct_grade_pct"] <= 15.0



