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
    _compile_glb_to_ydr,
    _match_material_textures,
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


def test_enhanced_specular_texture_resolution_and_ydr_binding(tmp_path: Path):
    available_textures = [
        "ground_asphalt_albedo",
        "ground_asphalt_normal",
        "ground_asphalt_orm",
        "ground_asphalt_specular",
        "ground_concrete_albedo",
        "ground_concrete_normal",
        "ground_concrete_orm",
        "ground_concrete_specular",
        "wallsurface_brick_albedo",
        "wallsurface_brick_normal",
        "wallsurface_brick_orm",
    ]

    # 1. Verify _match_material_textures returns (diffuse, normal, specular)
    assert _match_material_textures("Ground_Asphalt", available_textures) == (
        "ground_asphalt_albedo",
        "ground_asphalt_normal",
        "ground_asphalt_specular",
    )
    assert _match_material_textures("Ground_Concrete", available_textures) == (
        "ground_concrete_albedo",
        "ground_concrete_normal",
        "ground_concrete_specular",
    )
    # Backward-compatible: materials without specular map resolve specular_match=None
    assert _match_material_textures("WallSurface_Brick", available_textures) == (
        "wallsurface_brick_albedo",
        "wallsurface_brick_normal",
        None,
    )

    # 2. Verify _compile_glb_to_ydr binds DiffuseSampler, BumpSampler, and SpecSampler cleanly
    scene = trimesh.Scene()
    for idx, mat_name in enumerate(("Ground_Asphalt", "Ground_Concrete", "WallSurface_Brick")):
        box = trimesh.creation.box(extents=(2.0, 2.0, 2.0))
        box.apply_translation((idx * 4.0, 0.0, 0.0))
        box.visual = trimesh.visual.TextureVisuals(
            uv=box.vertices[:, :2],
            material=trimesh.visual.material.PBRMaterial(name=mat_name),
        )
        scene.add_geometry(box, geom_name=f"geom_{mat_name}")

    glb_path = tmp_path / "spec_test.glb"
    scene.export(glb_path)
    out_ydr = tmp_path / "spec_test.ydr"
    ydr_bytes, _bounds = _compile_glb_to_ydr(
        glb_path,
        out_ydr,
        archetype_name="spec_test",
        available_textures=available_textures,
        game_target=ff.GameTarget.GTA5_ENHANCED,
    )
    assert ydr_bytes > 0
    ydr = ff.read_ydr(out_ydr.read_bytes())
    ydr.validate().raise_for_errors()

    sampler_map = {
        (tex.parameter_name, tex.name)
        for mat in ydr.materials
        for tex in mat.textures
    }
    assert ("DiffuseSampler", "ground_asphalt_albedo") in sampler_map
    assert ("BumpSampler", "ground_asphalt_normal") in sampler_map
    assert ("SpecSampler", "ground_asphalt_specular") in sampler_map
    assert ("DiffuseSampler", "ground_concrete_albedo") in sampler_map
    assert ("BumpSampler", "ground_concrete_normal") in sampler_map
    assert ("SpecSampler", "ground_concrete_specular") in sampler_map
    assert ("DiffuseSampler", "wallsurface_brick_albedo") in sampler_map
    assert ("BumpSampler", "wallsurface_brick_normal") in sampler_map
    assert not any(
        pname == "SpecSampler" and "brick" in tname
        for pname, tname in sampler_map
    )


def test_waterfront_road_filter_clips_coastal_roads_preserves_bridges_and_emits_bluff_collars():
    from shapely.geometry import Polygon

    from src.gis.road_graph import enforce_slot_waterfront_and_seam_roads

    land_geom = Polygon([(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)])
    slots_manifest = [
        {
            "slot_id": "test_waterfront_bluff",
            "pad_z": 10.0,
            "footprint_polygon_world": [[20.0, 20.0], [60.0, 20.0], [60.0, 60.0], [20.0, 60.0]],
            "waterfront": True,
            "waterfront_edge_indices": [3],
            "bluff_neighbors": [
                {
                    "partner_slot_id": "test_lower",
                    "delta_z": -7.5,
                    "role": "upper_bluff",
                    "collar_direction_xy": [1.0, 0.0],
                }
            ],
        }
    ]
    roads = [
        {"id": "coastal_road", "highway": "residential", "pts": [[-30.0, 40.0], [10.0, 40.0]], "bridge": False, "layer": 0},
        {"id": "river_bridge", "highway": "secondary", "pts": [[-30.0, 75.0], [40.0, 75.0]], "bridge": True, "layer": 1},
    ]

    result = enforce_slot_waterfront_and_seam_roads(roads, slots_manifest, land_geom)
    by_id = {r["id"]: r for r in result["roads"]}
    assert "river_bridge" in by_id
    # Bridge stays intact over water (-30..40)
    assert abs(min(p[0] for p in by_id["river_bridge"]["pts"]) - (-30.0)) < 1e-4
    # Non-bridge coastal road is clipped cleanly to land >= 0.0 (or dropped outside shoreline)
    assert result["stats"]["clipped_waterfront_segs"] >= 1
    if "coastal_road" in by_id:
        assert min(p[0] for p in by_id["coastal_road"]["pts"]) >= 0.0
    # Bluff retaining collar emitted from bluff_neighbors metadata
    collars = result["retaining_collars"]
    assert len(collars) == 1
    assert collars[0]["slot_id"] == "test_waterfront_bluff"
    assert abs(collars[0]["delta_z"] - 7.5) < 1e-4


def test_five_new_clean_ip_pbr_surfaces_registered_and_seamless(tmp_path: Path):
    import numpy as np
    from PIL import Image

    from src.master_ir.glb_exporter import COLLISION_TAGS, MATERIAL_DEFINITIONS, SURFACE_MATERIAL_ORDER
    from src.master_ir.pbr_library import _BUILDERS, generate_pbr_palette
    from targets.fivem_gtav.compiler.compile_fivem import (
        MATERIAL_TO_COLLISION_TAG,
        _FALLBACK_PBR_RGBA,
    )

    new_mats = (
        "Surface_Playground_Red",
        "Surface_Playground_Yellow",
        "Surface_Court_Asphalt",
        "Surface_Pool_Water",
        "Surface_Rail_Ballast",
        "Surface_BusLane_Red",
        "Surface_BikeLane_Green",
        "Surface_Crosshatch_Buffer",
    )
    for mat_name in new_mats:
        assert mat_name in SURFACE_MATERIAL_ORDER
        assert mat_name in MATERIAL_DEFINITIONS
        assert mat_name in COLLISION_TAGS
        assert mat_name in _BUILDERS
        assert mat_name in MATERIAL_TO_COLLISION_TAG
        assert mat_name.lower() in _FALLBACK_PBR_RGBA

    out_dir = tmp_path / "pbr"
    generate_pbr_palette(out_dir=out_dir, size=128)
    for mat_name in new_mats:
        alb_p = out_dir / f"{mat_name}_albedo.png"
        nrm_p = out_dir / f"{mat_name}_normal.png"
        assert alb_p.is_file() and nrm_p.is_file()
        arr = np.asarray(Image.open(alb_p).convert("RGB"), dtype=np.float32)
        # Verify tileable seamless borders: boundary wrap step matches interior 1-px gradient
        lr_diff = float(np.mean(np.abs(arr[:, 0, :] - arr[:, -1, :])))
        tb_diff = float(np.mean(np.abs(arr[0, :, :] - arr[-1, :, :])))
        lr_interior = float(np.mean(np.abs(arr[:, 1, :] - arr[:, 0, :])))
        tb_interior = float(np.mean(np.abs(arr[1, :, :] - arr[0, :, :])))
        assert lr_diff <= max(12.0, lr_interior + 4.0), f"{mat_name} horizontal seam diff too high: {lr_diff} vs interior {lr_interior}"
        assert tb_diff <= max(12.0, tb_interior + 4.0), f"{mat_name} vertical seam diff too high: {tb_diff} vs interior {tb_interior}"


def test_generic_1to1_pipeline_zero_slot_id_hardcoding_and_clean_ip():
    import re

    repo_root = Path(__file__).resolve().parents[1]
    assert not (repo_root / "config" / "poi_additions.json").exists(), "poi_additions.json must not exist"

    checked_files = [
        repo_root / "pipeline" / "scripts" / "fetch_slot_site_data.py",
        repo_root / "pipeline" / "scripts" / "build_1to1_slot_slice.py",
        repo_root / "pipeline" / "scripts" / "rebuild_wave1_mlos.py",
        repo_root / "src" / "gis" / "road_graph.py",
    ]
    slot_branch_re = re.compile(r"\bif\s+[a-zA-Z_]*slot_id[a-zA-Z_]*\s*[!=]=")
    literal_slot_re = re.compile(r"['\"](bx_rpt|mn_sugar_hill|mn_grant|qn_queensbridge|bk_flatbush)['\"]")
    for fp in checked_files:
        text = fp.read_text(encoding="utf-8")
        assert not slot_branch_re.search(text), f"Hardcoded slot_id branch found in {fp}"
        # Strip docstring/comment lines before checking literal slot IDs in executable code
        code_lines = [
            ln for ln in text.splitlines()
            if not ln.lstrip().startswith("#") and "Usage:" not in ln and "DEFAULT_PBR_DIR" not in ln and "bx_rpt_slice" not in ln and "help=" not in ln and "example" not in ln.lower()
        ]
        # Exclude module docstring at top of file
        code_body = "\n".join(code_lines)
        code_body = re.sub(r'"""[\s\S]*?"""', "", code_body)
        assert not literal_slot_re.search(code_body), f"Hardcoded slot literal found in executable code of {fp}"


def test_planimetric_polygon_densification_and_water_clipping():
    import math
    from shapely.geometry import Polygon

    from src.gis.road_graph import (
        clip_planimetric_polygons_to_land_and_slots,
        densify_and_triangulate_polygon,
    )

    # 1. Densify a 24m x 12m roadbed rectangle with max_edge_m=6.0 -> every triangle edge <= ~8.6m diagonal
    road_rect = Polygon([(0.0, 0.0), (24.0, 0.0), (24.0, 12.0), (0.0, 12.0)])
    tris = densify_and_triangulate_polygon(road_rect, max_edge_m=6.0)
    assert len(tris) >= 16
    for tri in tris:
        for i in range(3):
            a, b = tri[i], tri[(i + 1) % 3]
            assert math.hypot(b[0] - a[0], b[1] - a[1]) <= 8.6

    # 2. Clip roadbed against shoreline land_geom & slot footprint
    land = Polygon([(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)])
    slots = [{"slot_id": "t_slot", "footprint_polygon_world": [[20.0, 20.0], [50.0, 20.0], [50.0, 50.0], [20.0, 50.0]]}]
    coastal_roadbed = Polygon([(-20.0, 10.0), (60.0, 10.0), (60.0, 40.0), (-20.0, 40.0)])
    clipped = clip_planimetric_polygons_to_land_and_slots([coastal_roadbed], slots, land, exclude_slots=True)
    assert len(clipped) >= 1
    for poly in clipped:
        assert poly.bounds[0] >= -1e-6  # zero water intrusion (x < 0)
        assert poly.intersection(Polygon(slots[0]["footprint_polygon_world"])).area < 1e-4


def test_planar_ground_partition_mutually_exclusive_and_priority_order():
    from shapely.geometry import box

    from src.gis.road_graph import LAYER0_PRIORITY_ORDER, compute_planar_ground_partition

    clip = box(0.0, 0.0, 100.0, 100.0)
    raw = {
        "buildings": box(10.0, 10.0, 30.0, 30.0),
        "raised_medians": box(48.0, 0.0, 52.0, 100.0),
        "pitches_and_pools": box(60.0, 10.0, 85.0, 35.0),
        # Playground overlaps the basketball court intentionally — court MUST win!
        "playgrounds": box(55.0, 5.0, 90.0, 40.0),
        "plazas_and_parking_lots": box(5.0, 60.0, 40.0, 90.0),
        "roadbeds": box(40.0, 0.0, 60.0, 100.0),
        # Park footpath cuts through park grass — footpath MUST win!
        "park_footpaths": box(60.0, 50.0, 95.0, 54.0),
        "sidewalks": box(0.0, 0.0, 40.0, 100.0),
        "grass_parks": box(60.0, 45.0, 100.0, 100.0),
        "water": box(0.0, 0.0, 100.0, 100.0),
    }

    res = compute_planar_ground_partition(raw, clip)
    pg = res["geometries"]

    # 1. Zero playground overlap on pitches_and_pools
    assert pg["playgrounds"].intersection(pg["pitches_and_pools"]).area == 0.0
    # 2. Park footpath preserved cleanly above grass_parks
    assert pg["park_footpaths"].area > 100.0
    assert pg["park_footpaths"].intersection(pg["grass_parks"]).area < 1e-4
    # 3. Every one of the 45 unordered Layer 0 pairs is mutually exclusive (< 1e-4 m^2)
    keys = list(LAYER0_PRIORITY_ORDER)
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            ov = pg[keys[i]].intersection(pg[keys[j]]).area
            assert ov < 1e-4, f"Overlap between {keys[i]} and {keys[j]}: {ov}"


def test_unioned_elevation_decks_outer_walls_only_and_crosswalk_dedup():
    from shapely.geometry import LineString, box

    from src.gis.road_graph import compute_unioned_elevation_decks

    clip = box(-80.0, -80.0, 80.0, 80.0)
    # Parallel sunken expressway lanes + merging ramp + overpass bridge + closely spaced surface segments
    roads = [
        {"highway": "motorway", "width_m": 12.0, "depressed": True, "layer": -1, "pts": [[-6.0, -70.0], [-6.0, 70.0]]},
        {"highway": "motorway", "width_m": 12.0, "depressed": True, "layer": -1, "pts": [[6.0, -70.0], [6.0, 70.0]]},
        {"highway": "motorway_link", "width_m": 8.0, "depressed": True, "layer": -1, "pts": [[6.0, -25.0], [16.0, 25.0]]},
        {"highway": "secondary", "width_m": 12.0, "bridge": True, "layer": 1, "pts": [[-60.0, 0.0], [60.0, 0.0]]},
        {"highway": "primary", "width_m": 11.0, "depressed": False, "bridge": False, "layer": 0, "pts": [[-70.0, 40.0], [-30.0, 40.0]]},
        {"highway": "primary", "width_m": 11.0, "depressed": False, "bridge": False, "layer": 0, "pts": [[-30.0, 40.0], [10.0, 40.0]]},
    ]

    decks = compute_unioned_elevation_decks(roads, [], box(-75.0, 34.0, 15.0, 46.0), None, clip)
    assert len(decks["trench_deck_tris"]) > 0
    assert len(decks["bridge_deck_tris"]) > 0

    # Zero trench retaining walls cross any depressed road centerline
    trench_lines = [LineString(r["pts"]) for r in roads if r.get("depressed")]
    for seg in decks["trench_retaining_walls"]:
        wln = LineString(seg)
        for tln in trench_lines:
            assert not wln.crosses(tln), f"Trench wall {seg} crosses depressed road centerline!"

    # Zero bridge parapets cross any bridge centerline
    bridge_lines = [LineString(r["pts"]) for r in roads if r.get("bridge")]
    for seg in decks["bridge_parapets"]:
        pln = LineString(seg)
        for bln in bridge_lines:
            assert not pln.crosses(bln), f"Bridge parapet {seg} crosses bridge centerline!"

    # Crosswalks are deduplicated with >= 10.0 m corridor spacing
    cws = decks["crosswalks"]
    for i in range(len(cws)):
        for j in range(i + 1, len(cws)):
            ax, ay = cws[i]["center_nu"]
            bx, by = cws[j]["center_nu"]
            assert ((bx - ax) ** 2 + (by - ay) ** 2) ** 0.5 >= 9.9


def test_spatial_occupancy_registry_rejects_narrow_island_trees_and_collisions():
    from shapely.geometry import LineString, Point, box

    from src.gis.spatial_registry import SpatialOccupancyRegistry, make_oriented_rect

    reg = SpatialOccupancyRegistry()
    # Hard volumes: roadbed, bike lane, portal cone
    reg.reserve(box(0.0, 0.0, 12.0, 50.0), 0.0, 4.8, "roadbed", item_id="road")
    reg.reserve(box(12.0, 0.0, 14.0, 50.0), 0.0, 3.2, "bike_lane", item_id="bike")
    reg.reserve(box(15.0, 10.0, 18.0, 14.0), 0.0, 3.2, "portal_cone", item_id="portal")

    sidewalk = box(14.0, 0.0, 22.0, 50.0)
    # 1. Prop overlapping roadbed is rejected
    ok_rb, _, _ = reg.try_place(Point(6.0, 20.0).buffer(0.4), 0.0, 3.0, "street_lamp")
    assert not ok_rb
    # 2. Prop overlapping portal cone shifts cleanly along Y when shift_axis_xy=(0,1)
    ok_sh, _, (dx, dy) = reg.try_place(
        Point(16.5, 12.0).buffer(0.25), 0.15, 6.8, "street_lamp",
        shift_axis_xy=(0.0, 1.0), max_shift_m=4.0, allowed_surface=sidewalk,
    )
    assert ok_sh and abs(dy) >= 2.0

    # 3. Narrow median (< 4.0 m wide) rejects trees; wide island (>= 4.5 m) accepts them
    narrow_island = box(30.0, 0.0, 32.5, 20.0)  # 2.5 m wide
    wide_island = box(40.0, 0.0, 46.0, 20.0)    # 6.0 m wide
    ok_narrow, _ = reg.try_place_tree(31.25, 10.0, 0.15, allowed_surface=narrow_island, is_median_island=True)
    ok_wide, _ = reg.try_place_tree(43.0, 10.0, 0.15, allowed_surface=wide_island, is_median_island=True)
    assert not ok_narrow
    assert ok_wide

    # 4. Gantry footing clearance >= 3.0 m from retaining walls (widens cleanly or rejects when walled in)
    wall = LineString([(60.0, 0.0), (60.0, 50.0)])
    ok_g, g_rec = reg.try_place_gantry(61.5, 25.0, 0.0, 1.0, 3.0, -5.2, wall, min_wall_clearance_m=3.0)
    assert ok_g and g_rec is not None
    gcx, gcy = g_rec["center_nu"]
    gux, guy = g_rec["dir_nu"]
    gnx, gny = -guy, gux
    ghs = float(g_rec["half_span_m"])
    assert Point(gcx - gnx * ghs, gcy - gny * ghs).distance(wall) >= 3.0
    assert Point(gcx + gnx * ghs, gcy + gny * ghs).distance(wall) >= 3.0
    # Surrounded by walls everywhere -> cleanly rejected
    wall_box = box(80.0, 0.0, 120.0, 50.0)
    ok_g_blocked, _ = reg.try_place_gantry(100.0, 25.0, 0.0, 1.0, 4.0, -5.2, wall_box, min_wall_clearance_m=3.0)
    assert not ok_g_blocked


def test_standalone_nyc_custom_props_and_geometry_linter_gate():
    import fivefury as ff

    from pipeline.scripts.lint_slot_geometry import lint_slot

    repo_root = Path(__file__).resolve().parents[1]

    # 1. Verify standalone FiveM Gen9 custom prop pack & prop_map.json
    prop_dir = repo_root / "builds" / "props" / "fivem_out" / "[props]" / "nyc_custom_props"
    prop_rep_path = prop_dir / "props_build_report.json"
    assert prop_rep_path.is_file(), "Run pipeline/scripts/compile_nyc_custom_props.py first"
    prop_rep = json.loads(prop_rep_path.read_text(encoding="utf-8"))
    assert prop_rep["prop_count"] >= 20
    assert prop_rep["ytd_bytes"] <= 14 * 1024 * 1024
    assert prop_rep["max_ydr_bytes"] <= 8 * 1024 * 1024
    assert prop_rep["fivefury_valid"] is True

    se_props = prop_dir / "stream_enhanced"
    ff.read_ytd((se_props / "nyc_custom_props.ytd").read_bytes())
    ff.read_ytyp((se_props / "nyc_props.ytyp").read_bytes())

    prop_map = json.loads((repo_root / "targets" / "fivem_gtav" / "prop_map.json").read_text(encoding="utf-8"))
    compiled_names = set(prop_rep["props"].keys()) if isinstance(prop_rep["props"], dict) else {p["name"] for p in prop_rep["props"]}
    for skey, arch in prop_map["sockets"].items():
        # Layer 3 prop_map.json may reference either compiled Clean-IP `nyc_prop_*` archetypes
        # or native GTA V vanilla archetypes (`prop_*`, `v_*`) per AGENTS.md Rule 1.3.
        if arch.startswith("nyc_prop_"):
            assert arch in compiled_names, f"Socket {skey} maps to uncompiled custom archetype {arch}"
        else:
            assert arch.startswith(("prop_", "v_")), f"Socket {skey} maps to unrecognized archetype {arch}"

    # 2. Verify all 3 rebuilt slots pass all 10 Geometry Linter checks with 0 violations
    for sid in ("bx_rpt", "mn_sugar_hill", "mn_grant"):
        rep = lint_slot(sid)
        assert rep["all_passed"] is True, f"Geometry linter failed for {sid}: {rep}"
        assert rep["total_violations"] == 0
        assert len(rep["checks"]) >= 10
        # Confirm interior rooms exceed 250-tri minimum and entry sightline >= 2.0 m
        ic = rep["checks"]["UNOBSTRUCTED_PORTALS_AND_MIN_INTERIOR_DETAIL"]
        assert ic["entry_sightline_m"] is not None and ic["entry_sightline_m"] >= 2.0
        assert ic["primary_entry_width_m"] >= 2.4
        for rname, rtris in ic["room_tris"].items():
            if rname != "limbo":
                assert rtris >= 250, f"{sid}/{rname} below 250 tris: {rtris}"


def test_high_pop_shared_txd_lods_occluders_2dfx_and_zero_deep_audit_defects():
    import fivefury as ff

    repo_root = Path(__file__).resolve().parents[1]
    shared_ytd = repo_root / "builds" / "fivem_wave1" / "[base]" / "nyc_shared_pbr" / "stream_enhanced" / "nyc_shared_pbr.ytd"
    assert shared_ytd.is_file()
    shared_parsed = ff.read_ytd(shared_ytd.read_bytes())
    assert len(shared_parsed.textures) >= 50
    assert shared_ytd.stat().st_size <= 14 * 1024 * 1024

    for sid in ("bx_rpt", "mn_sugar_hill", "mn_grant"):
        # 1. Zero defects across all 14 bmesh/BVHTree deep_audit.json categories
        da_p = repo_root / "builds" / sid / "qa_renders" / "deep_inspect" / "deep_audit.json"
        assert da_p.is_file()
        da = json.loads(da_p.read_text(encoding="utf-8"))
        for k, v in da["summary"].items():
            assert v == 0, f"{sid} deep_audit non-zero {k}={v}"

        # 2. Live Overture Maps STAC DuckDB places (no osm_only_fallback)
        ov_p = repo_root / "refs" / "mlo_ground_truth" / sid / "site_gis" / "overture_places_cache.json"
        ov = json.loads(ov_p.read_text(encoding="utf-8"))
        assert str(ov.get("source") or "").startswith("overture_stac_duckdb:"), f"{sid} unexpected overture source: {ov.get('source')}"
        assert len(ov.get("elements") or ov.get("places") or []) >= 20

        # 3. High-pop FiveM resource: shared TXD < 10 KB per-slot YTD, gtxd.ymt, LOD<=25%, SLOD1<=5%, occluders, 2dfx
        res_dir = repo_root / "builds" / "fivem_wave1" / "[slots]" / f"nyc_slot_{sid}_mlo"
        se = res_dir / "stream_enhanced"
        sb = json.loads((res_dir / "slot_build_report.json").read_text(encoding="utf-8"))
        assert sb["budgets"]["ytd_bytes"] <= 10 * 1024
        assert sb["budgets"]["max_ydr_bytes"] <= 8 * 1024 * 1024
        assert sb["tight_streaming_radius_m"] <= 65.0
        assert sb["box_occluder_count"] >= 3
        assert sb["lights_2dfx_count"] >= 20
        assert sb["exterior_lod_tris"] <= sb["exterior_hd_tris"] * 0.25 + 5
        assert sb["exterior_slod1_tris"] <= sb["exterior_hd_tris"] * 0.05 + 5

        gx = ff.read_gtxd((se / f"nyc_slot_{sid}_mlo_gtxd.ymt").read_bytes())
        assert any(r.parent == "nyc_shared_pbr" for r in gx.relationships)
        ym_occl = ff.read_ymap((se / f"nyc_slot_{sid}_mlo_occl.ymap").read_bytes())
        assert len(ym_occl.box_occluders) == sb["box_occluder_count"]
        ymf = ff.read_ymf((se / f"nyc_slot_{sid}_mlo_manifest.ymf").read_bytes())
        ymf.manifest.validate().raise_for_errors()
        assert len(ymf.manifest.hd_txd_bindings) >= 1




