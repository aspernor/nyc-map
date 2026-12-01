"""Phase 2 tests: isolated --slot compiler (proc & mlo), block merging, --enhanced Alchemist
adapter, fxserver_setup.py Enhanced convars, and blank_world.py compressed bounds suppression."""
from __future__ import annotations

import json
from pathlib import Path

import fivefury as ff
import trimesh

from targets.fivem_gtav import blank_world as bw
from targets.fivem_gtav.compiler.compile_fivem import (
    AlchemistAdapter,
    compile_slot_to_fivem,
    main as compile_fivem_main,
    merge_static_block_buildings,
)
from targets.fivem_gtav.compiler.compile_mlo import main as compile_mlo_main
from targets.fivem_gtav.fxserver_setup import setup_fxserver

ROOT = Path(__file__).resolve().parents[1]
SLOTS_MANIFEST = ROOT / "config" / "slots_manifest.json"


def test_compile_slot_proc_and_mlo_with_enhanced_and_clamped_extents(tmp_path: Path):
    # 1. Procedural slot mode via CLI (--slot bx_rpt --slot-mode proc --enhanced)
    rc_proc = compile_fivem_main([
        "--slot", "bx_rpt",
        "--slot-mode", "proc",
        "--slots-manifest", str(SLOTS_MANIFEST),
        "--out-dir", str(tmp_path),
        "--enhanced",
        "--no-navmesh",
    ])
    assert rc_proc == 0

    proc_dir = tmp_path / "[slots]" / "nyc_slot_bx_rpt_proc"
    assert (proc_dir / "fxmanifest.lua").is_file()
    assert (proc_dir / "slot_bounds.glb").is_file()
    assert (proc_dir / "alchemist_report.json").is_file()
    stream_enh = proc_dir / "stream_enhanced"
    assert stream_enh.is_dir()
    assert list(stream_enh.glob("*.ydr"))
    assert list(stream_enh.glob("*.ybn"))
    assert list(stream_enh.glob("*.ytd"))
    assert list(stream_enh.glob("*.ytyp"))
    ymaps = list(stream_enh.glob("*.ymap"))
    assert ymaps

    # Verify slot_bounds.glb loads cleanly via trimesh
    bounds_scene = trimesh.load(proc_dir / "slot_bounds.glb", force="scene", process=False)
    assert len(bounds_scene.geometry) >= 1

    # Verify tightly clamped streamingExtents & entitiesExtents
    slot_rec = next(s for s in json.loads(SLOTS_MANIFEST.read_text(encoding="utf-8")) if s["slot_id"] == "bx_rpt")
    xs = [p[0] for p in slot_rec["footprint_polygon_world"]]
    ys = [p[1] for p in slot_rec["footprint_polygon_world"]]
    rad = float(slot_rec["streaming_radius_m"])
    for ym_path in ymaps:
        ym = ff.read_ymap(ym_path.read_bytes())
        assert ym.entities_extents_min.x >= min(xs) - 10.0
        assert ym.entities_extents_max.x <= max(xs) + 10.0
        assert ym.streaming_extents_min.x >= min(xs) - rad - 1.0
        assert ym.streaming_extents_max.x <= max(xs) + rad + 1.0

    # Verify Alchemist report recorded validated Gen9 output
    alch = json.loads((proc_dir / "alchemist_report.json").read_text(encoding="utf-8"))
    assert alch["stream_folder"] == "stream_enhanced"
    assert alch["game"] == "gta5_enhanced"
    assert alch["file_count"] >= 5

    # 2. Parameterized MLO slot mode via compile_mlo.py CLI (--slot bx_rpt --enhanced)
    rc_mlo = compile_mlo_main([
        "--slot", "bx_rpt",
        "--slots-manifest", str(SLOTS_MANIFEST),
        "--out-dir", str(tmp_path),
        "--enhanced",
    ])
    assert rc_mlo == 0

    mlo_dir = tmp_path / "[slots]" / "nyc_slot_bx_rpt_mlo"
    assert (mlo_dir / "fxmanifest.lua").is_file()
    assert (mlo_dir / "slot_bounds.glb").is_file()
    mlo_stream = mlo_dir / "stream_enhanced"
    assert list(mlo_stream.glob("*.ymf"))
    assert list(mlo_stream.glob("*.ybn"))
    assert list(mlo_stream.glob("*.ytyp"))
    assert list(mlo_stream.glob("*.ymap"))
    rep_mlo = json.loads((mlo_dir / "slot_build_report.json").read_text(encoding="utf-8"))
    assert rep_mlo["room_count"] >= 3
    assert rep_mlo["portal_count"] >= 2
    assert rep_mlo["archetype"] == "highrise_tower"


def test_merge_static_block_buildings_batches_non_slot_buildings_into_one_drawable(tmp_path: Path):
    slot_poly = [(0.0, 0.0), (40.0, 0.0), (40.0, 40.0), (0.0, 40.0)]
    buildings = [
        # Inside slot -> MUST be excluded from static block merge
        {"id": "inside_slot", "bin": "9001", "footprint_xy": [[10, 10], [25, 10], [25, 25], [10, 25]], "base_z": 0.0, "height": 20.0},
        # Three static neighbors outside slot -> MUST merge into 1 archetype drawable
        {"id": "static_1", "bin": "9002", "footprint_xy": [[50, 0], [65, 0], [65, 18], [50, 18]], "base_z": 0.0, "height": 16.0},
        {"id": "static_2", "bin": "9003", "footprint_xy": [[70, 0], [88, 0], [88, 20], [70, 20]], "base_z": 0.0, "height": 24.0},
        {"id": "static_3", "bin": "9004", "footprint_xy": [[-35, 0], [-15, 0], [-15, 22], [-35, 22]], "base_z": 0.0, "height": 12.0},
    ]
    out_glb = tmp_path / "block_merged.glb"
    res = merge_static_block_buildings(
        buildings,
        block_id="bx_morris_block_01",
        district_id="bronx",
        excluded_slot_polygons=[slot_poly],
        out_glb_path=out_glb,
    )
    assert res["archetype_count"] == 1
    assert res["merged_building_count"] == 3
    assert res["excluded_slot_building_count"] == 1
    assert out_glb.is_file()


def test_fxserver_setup_emits_enhanced_convars_and_orders_base_world_before_slots(tmp_path: Path):
    fxroot = tmp_path / "fxserver"
    (fxroot / "artifacts_gen9" / "system_resources" / "chat").mkdir(parents=True)
    (fxroot / "artifacts_gen9" / "cfx-server.exe").write_bytes(b"MZ")
    (fxroot / "artifacts_gen9" / "system_resources" / "chat" / "fxmanifest.lua").write_text("fx_version 'cerulean'\n", encoding="utf-8")
    for core_name in ("mapmanager", "spawnmanager", "sessionmanager", "basic-gamemode", "hardcap"):
        d = fxroot / "cfx-server-data" / "resources" / core_name
        d.mkdir(parents=True)
        (d / "fxmanifest.lua").write_text("fx_version 'cerulean'\n", encoding="utf-8")

    # Stage a mock nyc_base_world and [slots]/nyc_slot_bx_rpt_proc
    base_dir = tmp_path / "build" / "nyc_base_world"
    base_dir.mkdir(parents=True)
    (base_dir / "fxmanifest.lua").write_text("fx_version 'cerulean'\nthis_is_a_map 'yes'\n", encoding="utf-8")
    slots_dir = tmp_path / "build" / "[slots]"
    slot_proc = slots_dir / "nyc_slot_bx_rpt_proc"
    slot_proc.mkdir(parents=True)
    (slot_proc / "fxmanifest.lua").write_text("fx_version 'cerulean'\nthis_is_a_map 'yes'\n", encoding="utf-8")

    result = setup_fxserver(
        fxroot,
        ROOT,
        compiled_map_dirs=[base_dir, slots_dir],
        include_blank_world=False,
    )
    cfg = (fxroot / "server-data" / "server.cfg").read_text(encoding="utf-8")
    assert "sv_enforceGameBuild 1" in cfg
    assert "set sv_syncTickRate 60" in cfg
    assert "ensure nyc_base_world" in cfg
    assert "ensure nyc_slot_bx_rpt_proc" in cfg
    assert cfg.index("ensure nyc_base_world") < cfg.index("ensure nyc_slot_bx_rpt_proc")
    assert "ensure nyc_slot_bx_rpt_mlo" in cfg  # commented swap hint
    assert (fxroot / "server-data" / "resources" / "[slots]" / "nyc_slot_bx_rpt_proc").is_dir()
    assert "nyc_slot_bx_rpt_proc" in result["resources"]


def test_blank_world_verifies_compressed_bounds_suppression():
    files = {
        "ymap": {
            "dt1_lod": "x64i.rpf/levels/gta5/_citye/dt1.rpf/dt1_lod.ymap",
            "dt1_01_strm_0": "x64i.rpf/levels/gta5/_citye/dt1.rpf/dt1_01_strm_0.ymap",
            "cs1_slod3": "x64h.rpf/levels/gta5/_hills/cs1.rpf/cs1_slod3.ymap",
        },
        "ybn": {
            "dt1_01_0": "x64i.rpf/levels/gta5/_citye/dt1.rpf/dt1_01_0.ybn",
        },
        "ynd": {
            "nodes0": "x64e.rpf/levels/gta5/paths.rpf/nodes0.ynd",
            "nodes1": "x64e.rpf/levels/gta5/paths.rpf/nodes1.ynd",
        },
    }
    meta = {
        "ymap": {
            "dt1_lod": {"flags": 0, "cflags": 2, "ebox": [-400.0, -400.0, 400.0, 400.0], "sbox": [-1000.0, -1000.0, 1000.0, 1000.0]},
            "dt1_01_strm_0": {"flags": 0, "cflags": 65, "ebox": [1100.0, 2600.0, 1400.0, 2900.0], "sbox": [900.0, 2400.0, 1600.0, 3100.0]},
            "cs1_slod3": {"flags": 0, "cflags": 4, "ebox": [-2000.0, 4000.0, 2000.0, 7500.0], "sbox": None},
        },
        "ybn": {
            "dt1_01_0": {"bbox": [1100.0, 2600.0, 1400.0, 2900.0]},
        },
    }
    verdict = bw.verify_compressed_bounds_suppression(
        files,
        meta,
        tile_coords=[(1233.3, 2758.8), (0.0, 0.0)],
    )
    assert verdict["valid"] is True
    assert verdict["leaked_lods"] == []
    assert verdict["leaked_ynd"] == []
    assert verdict["ybn_suppressed_count"] == 1
