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


def test_world_loader_replaces_level_meta_for_the_base_map():
    manifest = (RESOURCES / "city_world_loader" / "fxmanifest.lua").read_text(encoding="utf-8")
    code = "\n".join(line for line in manifest.splitlines() if not line.strip().startswith("--"))
    assert "replace_level_meta 'data/gta5'" in code
    assert "'data/gta5.meta'" in code and "'data/water.xml'" in code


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
