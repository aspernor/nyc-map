"""Checks for the blank-world generator, the dev live-reload resource and the resource sync."""
import json
from pathlib import Path
from types import SimpleNamespace

import fivefury as ff

from targets.fivem_gtav import blank_world as bw
from targets.fivem_gtav.fxserver_setup import RELOAD_STAMP, _sync_resource

ROOT = Path(__file__).resolve().parents[1]
RESOURCES = ROOT / "targets" / "fivem_gtav" / "resources"


def test_map_collision_classification():
    assert bw.is_map_collision("x64i.rpf/levels/gta5/_citye/downtown_01/dt1_01.rpf/dt1_01_0.ybn")
    assert bw.is_map_collision("update/x64/dlcpacks/mpheist/dlc.rpf/x64/levels/gta5/_hills/ch2_04.rpf/hi@ch2_04_1.ybn")
    assert not bw.is_map_collision("x64e.rpf/levels/gta5/props/industrial/v_ind.rpf/prop_box_01.ybn")
    assert not bw.is_map_collision("x64e.rpf/levels/gta5/interiors/int_props/int_retail.rpf/v_ret_shelf.ybn")
    assert not bw.is_map_collision("x64e.rpf/levels/gta5/vehicles.rpf/adder.ybn")
    assert not bw.is_map_collision("x64e.rpf/models/cdimages/weapons.rpf/w_pi_pistol.ybn")


def test_select_keeps_props_and_our_own_streamed_files():
    files = {
        "ymap": {"dt1_01": "x64i.rpf/levels/gta5/_citye/a.rpf/dt1_01.ymap", "nyc_midtown_3x3": "x/nyc_midtown_3x3.ymap"},
        "ybn": {
            "dt1_01_0": "x64i.rpf/levels/gta5/_citye/a.rpf/dt1_01_0.ybn",
            "prop_box_01": "x64e.rpf/levels/gta5/props/p.rpf/prop_box_01.ybn",
        },
        "ynd": {"nodes1": "x64e.rpf/levels/gta5/paths.rpf/nodes1.ynd", "nodes2": "x64e.rpf/levels/gta5/paths.rpf/nodes2.ynd"},
    }
    names = bw.select_blank_names(files, exclude={"NYC_MIDTOWN_3X3.ymap", "nodes2.ynd"})
    assert names == {"ymap": ["dt1_01"], "ybn": ["dt1_01_0"], "ynd": ["nodes1"]}


def test_record_never_blanks_collision_a_prop_also_uses():
    index = {ext: {} for ext in bw.BLANK_TYPES}
    bw._record(index, "ybn", "shared", "x64i.rpf/levels/gta5/_citye/a.rpf/shared.ybn")
    bw._record(index, "ybn", "shared", "x64e.rpf/levels/gta5/props/p.rpf/shared.ybn")
    bw._record(index, "ybn", "shared", "x64j.rpf/levels/gta5/_cityw/b.rpf/shared.ybn")
    assert not bw.is_map_collision(index["ybn"]["shared"])
    assert bw.select_blank_names(index)["ybn"] == []


def test_scan_reads_names_from_nested_archives(monkeypatch, tmp_path):
    def entry(path):
        return SimpleNamespace(name=path.rsplit("/", 1)[-1], path=path)

    root_dir = tmp_path / "game"
    child = SimpleNamespace(
        source_path=str(root_dir / "x64i.rpf") + "/levels/gta5/_citye/dt1.rpf",
        nested_errors=[],
        iter_entries=lambda: [entry("dt1_01.ymap"), entry("dt1_01_0.ybn"), entry("dt1_01.ydr")],
    )
    closed = []
    top = SimpleNamespace(
        source_path=str(root_dir / "x64i.rpf"),
        nested_errors=["bad nested"],
        iter_entries=lambda: [entry("levels/gta5/paths.rpf"), entry("levels/gta5/NODES7.YND")],
        load_nested_archives=lambda recursive, strict: [child],
        close=lambda: closed.append(True),
    )
    monkeypatch.setattr(bw.ff.RpfArchive, "from_path", staticmethod(lambda path: top))
    index = bw.scan_game_files(root_dir, archives=[root_dir / "x64i.rpf"])
    assert index["counts"] == {"ymap": 1, "ybn": 1, "ynd": 1}
    assert index["files"]["ybn"]["dt1_01_0"] == "x64i.rpf/levels/gta5/_citye/dt1.rpf/dt1_01_0.ybn"
    assert "nodes7" in index["files"]["ynd"]
    assert index["errors"] == ["x64i.rpf: bad nested"]
    assert closed == [True]


def test_streamed_names_skips_the_blank_world_itself(tmp_path):
    (tmp_path / "city_map_a" / "stream" / "sub").mkdir(parents=True)
    (tmp_path / "city_map_a" / "stream" / "sub" / "Block_1.ydr").write_bytes(b"x")
    (tmp_path / "city_map_a" / "stream_enhanced").mkdir()
    (tmp_path / "city_map_a" / "stream_enhanced" / "nodes5.ynd").write_bytes(b"x")
    (tmp_path / bw.RESOURCE_NAME / "stream_enhanced").mkdir(parents=True)
    (tmp_path / bw.RESOURCE_NAME / "stream_enhanced" / "dt1_01.ymap").write_bytes(b"x")
    assert bw.streamed_names(tmp_path) == {"block_1.ydr", "nodes5.ynd"}


def test_build_blank_world_writes_valid_empty_files(tmp_path):
    out = tmp_path / bw.RESOURCE_NAME
    names = {"ymap": ["dt1_01", "lodlights_medium001"], "ybn": ["dt1_01_0"], "ynd": ["nodes7"]}
    report = bw.build_blank_world(names, out, game="gta5_enhanced")
    stream = out / "stream_enhanced"
    assert report["counts"] == {"ymap": 2, "ybn": 1, "ynd": 1}
    ymap = ff.read_ymap((stream / "ymap" / "dt1_01.ymap").read_bytes())
    assert len(ymap.entities) == 0 and not ymap.car_generators and not ymap.box_occluders
    # Parked far below the world so the game never streams blank files in (origin boxes crashed it).
    for corner in (ymap.streaming_extents_min, ymap.streaming_extents_max):
        assert corner.z == bw.PARKED_EXTENTS_Z
    ybn = ff.read_ybn((stream / "ybn" / "dt1_01_0.ybn").read_bytes())
    assert isinstance(ybn.bound, ff.BoundComposite)
    assert ybn.bound.box_max.z <= bw.PLACEHOLDER_COLLISION_Z + 1.0
    ynd = ff.read_ynd((stream / "ynd" / "nodes7.ynd").read_bytes())
    assert not ynd.nodes
    manifest = (out / "fxmanifest.lua").read_text(encoding="utf-8")
    for expected in ("fx_version 'cerulean'", "game 'gta5'", "this_is_a_map 'yes'"):
        assert expected in manifest
    assert "replace_level_meta" not in manifest
    assert json.loads((out / "blank_world_report.json").read_text(encoding="utf-8"))["counts"]["ymap"] == 2

    # A second build with the same names rewrites nothing; dropping a name removes its blank file.
    again = bw.build_blank_world(names, out, game="gta5_enhanced")
    assert again["files_written"] == 0 and again["files_removed"] == 0
    names["ymap"] = ["dt1_01"]
    dropped = bw.build_blank_world(names, out, game="gta5_enhanced")
    assert dropped["files_removed"] == 1
    assert not (stream / "ymap" / "lodlights_medium001.ymap").exists()


def test_legacy_target_uses_plain_stream_folder(tmp_path):
    bw.build_blank_world({"ymap": ["dt1_01"]}, tmp_path / "res", game="gta5")
    assert (tmp_path / "res" / "stream" / "ymap" / "dt1_01.ymap").is_file()
    assert not (tmp_path / "res" / "stream_enhanced").exists()


def test_world_loader_avoids_crashing_level_meta_and_ships_ipl_list():
    manifest = (RESOURCES / "city_world_loader" / "fxmanifest.lua").read_text(encoding="utf-8")
    code = "\n".join(line for line in manifest.splitlines() if not line.strip().startswith("--"))
    assert "replace_level_meta" not in code
    assert "'data/ipls.json'" in code and "'data/water.xml'" in code
    client = (RESOURCES / "city_world_loader" / "client" / "main.lua").read_text(encoding="utf-8")
    assert "RemoveIpl" in client
    assert "OnEnterSp" not in client
    assert "SetArtificialLightsState(true)" not in client


def test_spatial_and_ipl_pruning_filters_distant_and_ipl_entries():
    files = {
        "ymap": {
            "dt1_01_strm_0": "x64i.rpf/levels/gta5/_citye/dt1.rpf/dt1_01_strm_0.ymap",
            "apa_bt1_01": "update/x64/dlcpacks/mpapartment/dlc.rpf/apa_bt1_01.ymap",
            "cs1_01": "x64h.rpf/levels/gta5/_hills/cs1.rpf/cs1_01.ymap",
            "cs1_01_strm_0": "x64h.rpf/levels/gta5/_hills/cs1.rpf/cs1_01_strm_0.ymap",
            "cs1_slod3": "x64h.rpf/levels/gta5/_hills/cs1.rpf/cs1_slod3.ymap",
            "hei_carrier": "update/x64/dlcpacks/mpheist/dlc.rpf/hei_carrier.ymap",
            "lodlights_small001": "x64e.rpf/levels/gta5/lodlights.rpf/lodlights_small001.ymap",
            "lodlights_paleto": "x64e.rpf/levels/gta5/lodlights.rpf/lodlights_paleto.ymap",
        },
        "ybn": {
            "dt1_01_0": "x64i.rpf/levels/gta5/_citye/dt1.rpf/dt1_01_0.ybn",
            "apa_ch2_04_10": "update/x64/dlcpacks/mpapartment/dlc.rpf/x64/levels/gta5/_hills/apa_ch2_04_10.ybn",
            "cs1_01_0": "x64h.rpf/levels/gta5/_hills/cs1.rpf/cs1_01_0.ybn",
            "ma@dt1_01_0": "x64i.rpf/levels/gta5/_citye/dt1.rpf/ma@dt1_01_0.ybn",
        },
        "ynd": {"nodes1": "x64e.rpf/levels/gta5/paths.rpf/nodes1.ynd"},
    }
    meta = {
        "ymap": {
            "dt1_01_strm_0": {"flags": 0, "cflags": 65, "ebox": [-300.0, 0.0, -150.0, 200.0], "sbox": [-500.0, -100.0, 50.0, 400.0]},
            "apa_bt1_01": {"flags": 2, "cflags": 18, "ebox": [-400.0, 0.0, -100.0, 300.0], "sbox": [-2000.0, -1500.0, 1500.0, 2000.0]},
            "cs1_01": {"flags": 2, "cflags": 18, "ebox": [-500.0, 5200.0, 500.0, 6200.0], "sbox": [-8000.0, -2000.0, 8000.0, 14000.0]},
            "cs1_01_strm_0": {"flags": 0, "cflags": 65, "ebox": [-500.0, 6200.0, -200.0, 6500.0], "sbox": [-700.0, 6000.0, 0.0, 6700.0]},
            "cs1_slod3": {"flags": 0, "cflags": 4, "ebox": [-2000.0, 4000.0, 2000.0, 7500.0], "sbox": None},
            "hei_carrier": {"flags": 1, "cflags": 65, "ebox": [-250.0, 50.0, -100.0, 150.0], "sbox": None},
            "lodlights_small001": {"flags": 0, "cflags": 128, "ebox": [-500.0, -500.0, 500.0, 500.0], "sbox": [-900.0, -900.0, 900.0, 900.0]},
            "lodlights_paleto": {"flags": 0, "cflags": 128, "ebox": [-500.0, 6200.0, 0.0, 6600.0], "sbox": [-900.0, 5800.0, 400.0, 7000.0]},
        },
        "ybn": {
            "dt1_01_0": {"bbox": [-300.0, 0.0, -150.0, 200.0]},
            "apa_ch2_04_10": {"bbox": [444.0, 582.0, 734.0, 801.0]},
            "cs1_01_0": {"bbox": [-500.0, 6200.0, -200.0, 6500.0]},
            "ma@dt1_01_0": {"bbox": [-300.0, 0.0, -150.0, 200.0]},
        },
    }
    selected = bw.select_blank_names(files, meta=meta, tile_coords=[(-244.9, 135.8), (650.0, 650.0)])
    # LOD lights far from the city are blanked too (visible on the night horizon), but they are the
    # first thing a tight budget drops.
    assert selected["ymap"] == ["apa_bt1_01", "cs1_01", "cs1_slod3", "dt1_01_strm_0", "lodlights_paleto",
                                "lodlights_small001"]
    capped = bw.select_blank_names(files, meta=meta, tile_coords=[(-244.9, 135.8), (650.0, 650.0)], ymap_budget=5)
    assert "lodlights_paleto" not in capped["ymap"] and "dt1_01_strm_0" in capped["ymap"]
    assert selected["ybn"] == ["apa_ch2_04_10", "dt1_01_0"]
    assert bw.extract_ipl_names({"files": files, "meta": meta}) == ["hei_carrier"]


def test_occluders_near_the_city_are_blanked():
    # Vanilla occluders are invisible, but they stop the renderer drawing our buildings behind them.
    files = {"ymap": {
        "bh1_occl_00": "x64i.rpf/levels/gta5/_citye/bh1.rpf/bh1_occl_00.ymap",
        "cs6_occl_02": "x64h.rpf/levels/gta5/_hills/cs6.rpf/cs6_occl_02.ymap",
    }}
    meta = {"ymap": {
        "bh1_occl_00": {"flags": 0, "cflags": 32, "ebox": [-300.0, 0.0, -150.0, 200.0], "sbox": [-400.0, -100.0, -50.0, 300.0]},
        "cs6_occl_02": {"flags": 0, "cflags": 32, "ebox": [5000.0, 7000.0, 5200.0, 7200.0], "sbox": [4900.0, 6900.0, 5300.0, 7300.0]},
    }}
    selected = bw.select_blank_names(files, meta=meta, tile_coords=[(-244.9, 135.8)])
    assert selected["ymap"] == ["bh1_occl_00"]


def test_level_meta_keeps_original_structure_and_disables_map_geometry():
    from targets.fivem_gtav.level_meta_generator import build_level_meta

    gta5 = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<CDataFileMgr__ContentsOfDataFileXml>\n  <disabledFiles/>\n'
        '  <includedXmlFiles><Item><xi:include href="commoncrc:/data/levels/gta5/images.meta" '
        'xpointer="xpointer(/dataFiles)"/></Item></includedXmlFiles>\n  <dataFiles>\n'
        "    <Item><filename>platform:/levels/gta5/props/prop_a.rpf</filename></Item>\n"
        "    <Item><filename>platform:/levels/gta5/_cityw/venice_01/vb_01.rpf</filename></Item>\n"
        "  </dataFiles>\n</CDataFileMgr__ContentsOfDataFileXml>\n"
    )
    images = (
        "<dataFiles>\n<Item><filename>platform:/levels/gta5/_citye/downtown_01/dt1_01.rpf</filename></Item>\n"
        "<Item><filename>platform:/levels/gta5/navmeshes0.rpf</filename></Item>\n</dataFiles>\n"
    )
    out = build_level_meta(gta5, images)
    disabled = out.split("<disabledFiles>")[1].split("</disabledFiles>")[0]
    assert "_citye/downtown_01/dt1_01.rpf" in disabled and "_cityw/venice_01/vb_01.rpf" in disabled
    assert "navmeshes0.rpf" not in disabled and "prop_a.rpf" not in disabled
    # Everything outside <disabledFiles> is the original text, include and data files untouched.
    assert out.replace("<disabledFiles>" + disabled + "</disabledFiles>", "<disabledFiles/>") == gta5


def test_budget_keeps_room_for_the_city():
    small = {"ymap": ["a"] * 100, "ybn": ["b"] * 100}
    assert bw.check_budget(small) == []
    too_many = {"ymap": ["a"] * (bw.POOL_LIMITS["ymap"] - bw.CITY_RESERVE["ymap"] + 1), "ybn": []}
    problems = bw.check_budget(too_many)
    assert len(problems) == 1 and ".ymap" in problems[0]


def test_dlc_scope_skips_base_archives(tmp_path):
    for rel in ("x64a.rpf", "x64i.rpf", "update/update.rpf", "update/x64/dlcpacks/mpheist/dlc.rpf"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b"")
    names = lambda scope: sorted(p.relative_to(tmp_path).as_posix() for p in bw.iter_game_archives(tmp_path, scope))
    assert names("all") == ["update/update.rpf", "update/x64/dlcpacks/mpheist/dlc.rpf", "x64a.rpf", "x64i.rpf"]
    assert names("dlc") == ["update/update.rpf", "update/x64/dlcpacks/mpheist/dlc.rpf"]


def test_devreload_resource_contract():
    manifest = (RESOURCES / "city_devreload" / "fxmanifest.lua").read_text(encoding="utf-8")
    assert "server_script 'server.lua'" in manifest and "client_script" not in manifest
    server = (RESOURCES / "city_devreload" / "server.lua").read_text(encoding="utf-8")
    for expected in (
        "RegisterCommand('cityreload'",
        "GetConvarInt('city_devreload_enabled', 0) == 1",
        "ExecuteCommand('refresh')",
        "ExecuteCommand('restart ' .. name)",
        "ExecuteCommand('ensure ' .. name)",
        "ExecuteCommand('stop ' .. name)",
        "if not names then",
        "LoadResourceFile(SELF, STAMP_FILE)",
        "'city_blank_world'",
    ):
        assert expected in server


def test_sync_resource_only_touches_changed_files(tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    (src / "stream").mkdir(parents=True)
    (src / "fxmanifest.lua").write_text("fx_version 'cerulean'\n", encoding="utf-8")
    (src / "stream" / "a.ymap").write_bytes(b"a")
    assert _sync_resource(src, dst) is True
    assert _sync_resource(src, dst) is False
    (dst / RELOAD_STAMP).write_text("{}", encoding="utf-8")
    (dst / "stream" / "stale.ymap").write_bytes(b"old")
    assert _sync_resource(src, dst) is True
    assert not (dst / "stream" / "stale.ymap").exists()
    assert (dst / RELOAD_STAMP).is_file()
    (src / "stream" / "a.ymap").write_bytes(b"changed")
    assert _sync_resource(src, dst) is True
    assert (dst / "stream" / "a.ymap").read_bytes() == b"changed"
