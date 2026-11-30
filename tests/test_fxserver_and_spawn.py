"""Regression checks for the standalone FiveM QA resources and local server setup."""
import json
import math
import re
from pathlib import Path

import pytest

from targets.fivem_gtav.fxserver_setup import setup_fxserver
from targets.fivem_gtav.stage_qa_server import stage_candidate

ROOT = Path(__file__).resolve().parents[1]
SPAWN = ROOT / "targets" / "fivem_gtav" / "resources" / "city_spawn"


def test_city_spawn_resource_contract():
    manifest = (SPAWN / "fxmanifest.lua").read_text(encoding="utf-8")
    for expected in ("fx_version 'cerulean'", "game 'gta5'", "lua54 'yes'", "files { 'data/spawns.json' }", "shared_script 'config.lua'", "client_script 'client/main.lua'", "server_script 'server/main.lua'"):
        assert expected in manifest
    config = (SPAWN / "config.lua").read_text(encoding="utf-8")
    for expected in ("Config.DefaultSpawn", "Config.EnableNoclipCommand = true", "Config.EnableTpCommand = true", "Config.Model = 'a_m_y_hipster_01'", "Config.CustomTextEntries"):
        assert expected in config
    client = (SPAWN / "client" / "main.lua").read_text(encoding="utf-8")
    for expected in ("RequestCollisionAtCoord", "HasCollisionLoadedAroundEntity", "RegisterCommand('tp'", "RegisterCommand('noclip'", "AddTextEntry", "playerSpawned", "NetworkIsSessionStarted"):
        assert expected in client
    presets = json.loads((SPAWN / "data" / "spawns.json").read_text(encoding="utf-8"))
    assert len(presets) >= 12
    assert {"midtown", "fidi", "harlem", "dumbo", "bronx", "astoria", "coney", "rockaways", "rikers", "airport", "hoboken", "estates"} <= {p["id"] for p in presets}
    for preset in presets:
        assert all(math.isfinite(preset[k]) for k in ("x", "y", "z", "heading"))
        assert {"id", "label", "x", "y", "z", "heading"} <= preset.keys()
    assert (SPAWN / "LICENSE").is_file()


def test_qa_capture_transport_stays_within_reliable_event_budget():
    """A detailed JPEG must not disconnect the FiveM QA client while uploading."""
    client = (ROOT / "targets" / "fivem_gtav" / "resources" / "city_qa_remote" / "client.lua").read_text(
        encoding="utf-8"
    )
    match = re.search(r"local chunkSize = (\d+)", client)
    assert match, "city_qa_remote must split image payloads before TriggerServerEvent"
    # The payload also carries event metadata, so retain a substantial margin
    # below FiveM's reliable-event ceiling instead of relying on a limit edge.
    assert int(match.group(1)) <= 6_000
    assert "Wait(40)" in client


def test_setup_fxserver_populates_requested_resources(tmp_path: Path):
    fxroot = tmp_path / "fxserver"
    (fxroot / "artifacts_gen9" / "system_resources" / "chat").mkdir(parents=True)
    (fxroot / "artifacts_gen9" / "cfx-server.exe").write_bytes(b"MZ")
    (fxroot / "artifacts_gen9" / "system_resources" / "chat" / "fxmanifest.lua").write_text(
        "fx_version 'cerulean'\n", encoding="utf-8"
    )
    for core_name in ("mapmanager", "spawnmanager", "sessionmanager", "basic-gamemode", "hardcap"):
        core_dir = fxroot / "cfx-server-data" / "resources" / core_name
        core_dir.mkdir(parents=True)
        (core_dir / "fxmanifest.lua").write_text("fx_version 'cerulean'\n", encoding="utf-8")

    server_data = fxroot / "server-data"
    server_data.mkdir(parents=True)
    (server_data / "server.cfg").write_text('sv_licenseKey "test_key_preserved"\n', encoding="utf-8")
    blank_world = tmp_path / "city_blank_world"
    blank_world.mkdir()
    (blank_world / "fxmanifest.lua").write_text("fx_version 'cerulean'\n", encoding="utf-8")

    result = setup_fxserver(
        fxroot,
        ROOT,
        compiled_map_dirs=[],
        retire_resources=["city_map_previous_qa"],
        blank_world_dir=blank_world,
    )
    cfg = (server_data / "server.cfg").read_text(encoding="utf-8")
    assert 'endpoint_add_tcp "0.0.0.0:30120"' in cfg
    assert 'endpoint_add_udp "0.0.0.0:30120"' in cfg
    assert "sv_devMode true" in cfg
    assert 'sv_licenseKey "test_key_preserved"' in cfg
    for name in ("chat", "sessionmanager", "city_world_loader", "city_postals", "city_spawn", "city_blank_world", "city_devreload"):
        assert f"ensure {name}" in cfg
    assert "add_ace resource.city_devreload command allow" in cfg
    assert "set city_devreload_enabled 1" in cfg
    assert "changed_resources" in result
    assert "city_devreload" in result["changed_resources"]
    assert result["retired_resources"] == ["city_map_previous_qa"]
    stamp = json.loads((server_data / "resources" / "[city]" / "city_devreload" / "reload_stamp.json").read_text(encoding="utf-8"))
    assert stamp["retire"] == ["city_map_previous_qa"]
    bat = (fxroot / "start_server_gen9.bat").read_text(encoding="utf-8")
    assert 'cfx-server.exe" +exec server.cfg' in bat
    for name in ("city_world_loader", "city_postals", "city_spawn"):
        assert (server_data / "resources" / "[city]" / name).is_dir()
    assert result["server_data"] == server_data


def test_setup_fxserver_can_stage_a_minimal_qa_map_without_blank_world(tmp_path: Path):
    fxroot = tmp_path / "fxserver"
    (fxroot / "artifacts_gen9" / "system_resources" / "chat").mkdir(parents=True)
    (fxroot / "artifacts_gen9" / "cfx-server.exe").write_bytes(b"MZ")
    (fxroot / "artifacts_gen9" / "system_resources" / "chat" / "fxmanifest.lua").write_text(
        "fx_version 'cerulean'\n", encoding="utf-8"
    )
    for core_name in ("mapmanager", "spawnmanager", "sessionmanager", "basic-gamemode", "hardcap"):
        core_dir = fxroot / "cfx-server-data" / "resources" / core_name
        core_dir.mkdir(parents=True)
        (core_dir / "fxmanifest.lua").write_text("fx_version 'cerulean'\n", encoding="utf-8")

    result = setup_fxserver(fxroot, ROOT, compiled_map_dirs=[], include_blank_world=False)
    cfg = (fxroot / "server-data" / "server.cfg").read_text(encoding="utf-8")
    assert "ensure city_blank_world" not in cfg
    assert "city_blank_world" not in result["resources"]


def test_setup_fxserver_crash_isolation_excludes_optional_qa_resources(tmp_path: Path):
    fxroot = tmp_path / "fxserver"
    (fxroot / "artifacts_gen9" / "system_resources" / "chat").mkdir(parents=True)
    (fxroot / "artifacts_gen9" / "cfx-server.exe").write_bytes(b"MZ")
    (fxroot / "artifacts_gen9" / "system_resources" / "chat" / "fxmanifest.lua").write_text(
        "fx_version 'cerulean'\n", encoding="utf-8"
    )
    for core_name in ("mapmanager", "spawnmanager", "sessionmanager", "basic-gamemode", "hardcap"):
        core_dir = fxroot / "cfx-server-data" / "resources" / core_name
        core_dir.mkdir(parents=True)
        (core_dir / "fxmanifest.lua").write_text("fx_version 'cerulean'\n", encoding="utf-8")

    result = setup_fxserver(fxroot, ROOT, compiled_map_dirs=[], include_blank_world=False, include_dev_tools=False)
    cfg = (fxroot / "server-data" / "server.cfg").read_text(encoding="utf-8")

    assert "city_qa_remote" not in result["resources"]
    assert "city_devreload" not in result["resources"]
    assert "city_devreload_enabled" not in cfg


def test_setup_fxserver_writes_an_explicit_qa_spawn_override(tmp_path: Path):
    fxroot = tmp_path / "fxserver"
    (fxroot / "artifacts_gen9" / "system_resources" / "chat").mkdir(parents=True)
    (fxroot / "artifacts_gen9" / "cfx-server.exe").write_bytes(b"MZ")
    (fxroot / "artifacts_gen9" / "system_resources" / "chat" / "fxmanifest.lua").write_text(
        "fx_version 'cerulean'\n", encoding="utf-8"
    )
    for core_name in ("mapmanager", "spawnmanager", "sessionmanager", "basic-gamemode", "hardcap"):
        core_dir = fxroot / "cfx-server-data" / "resources" / core_name
        core_dir.mkdir(parents=True)
        (core_dir / "fxmanifest.lua").write_text("fx_version 'cerulean'\n", encoding="utf-8")

    setup_fxserver(
        fxroot, ROOT, compiled_map_dirs=[], include_blank_world=False,
        spawn_override=(6452.126, 7897.554, 42.0, 180.0, "QA sample"),
    )
    cfg = (fxroot / "server-data" / "server.cfg").read_text(encoding="utf-8")

    assert 'setr city_spawn_x "6452.126"' in cfg
    assert 'setr city_spawn_label "QA sample"' in cfg


def test_setup_fxserver_omits_missing_optional_sessionmanager(tmp_path: Path):
    fxroot = tmp_path / "fxserver"
    (fxroot / "artifacts_gen9" / "system_resources" / "chat").mkdir(parents=True)
    (fxroot / "artifacts_gen9" / "cfx-server.exe").write_bytes(b"MZ")
    (fxroot / "artifacts_gen9" / "system_resources" / "chat" / "fxmanifest.lua").write_text(
        "fx_version 'cerulean'\n", encoding="utf-8"
    )
    for core_name in ("mapmanager", "spawnmanager", "basic-gamemode", "hardcap"):
        core_dir = fxroot / "cfx-server-data" / "resources" / core_name
        core_dir.mkdir(parents=True)
        (core_dir / "fxmanifest.lua").write_text("fx_version 'cerulean'\n", encoding="utf-8")

    setup_fxserver(fxroot, ROOT, compiled_map_dirs=[], include_blank_world=False)
    cfg = (fxroot / "server-data" / "server.cfg").read_text(encoding="utf-8")
    assert "ensure sessionmanager" not in cfg


def test_stage_candidate_supports_an_isolated_map_without_blank_world(tmp_path: Path):
    fxroot = tmp_path / "fxserver"
    (fxroot / "artifacts_gen9" / "system_resources" / "chat").mkdir(parents=True)
    (fxroot / "artifacts_gen9" / "cfx-server.exe").write_bytes(b"MZ")
    (fxroot / "artifacts_gen9" / "system_resources" / "chat" / "fxmanifest.lua").write_text(
        "fx_version 'cerulean'\n", encoding="utf-8"
    )
    for core_name in ("mapmanager", "spawnmanager", "sessionmanager", "basic-gamemode", "hardcap"):
        core_dir = fxroot / "cfx-server-data" / "resources" / core_name
        core_dir.mkdir(parents=True)
        (core_dir / "fxmanifest.lua").write_text("fx_version 'cerulean'\n", encoding="utf-8")
    candidate = tmp_path / "candidate"
    for name in ("city_map_probe",):
        resource = candidate / name
        resource.mkdir(parents=True)
        (resource / "fxmanifest.lua").write_text(
            "fx_version 'cerulean'\nthis_is_a_map 'yes'\n" if name.startswith("city_map_") else "fx_version 'cerulean'\n",
            encoding="utf-8",
        )

    result = stage_candidate(candidate, fxroot, ROOT, include_blank_world=False)

    cfg = (fxroot / "server-data" / "server.cfg").read_text(encoding="utf-8")
    assert "ensure city_map_probe" in cfg
    assert "ensure city_blank_world" not in cfg
    assert "city_blank_world" not in result["resources"]


def test_stage_candidate_rejects_embedded_navmesh_cells(tmp_path: Path):
    fxroot = tmp_path / "fxserver"
    (fxroot / "artifacts_gen9" / "system_resources" / "chat").mkdir(parents=True)
    (fxroot / "artifacts_gen9" / "cfx-server.exe").write_bytes(b"MZ")
    (fxroot / "artifacts_gen9" / "system_resources" / "chat" / "fxmanifest.lua").write_text(
        "fx_version 'cerulean'\n", encoding="utf-8"
    )
    for core_name in ("mapmanager", "spawnmanager", "sessionmanager", "basic-gamemode", "hardcap"):
        core_dir = fxroot / "cfx-server-data" / "resources" / core_name
        core_dir.mkdir(parents=True)
        (core_dir / "fxmanifest.lua").write_text("fx_version 'cerulean'\n", encoding="utf-8")
    resource = tmp_path / "candidate" / "city_map_probe"
    stream = resource / "stream_enhanced"
    stream.mkdir(parents=True)
    (resource / "fxmanifest.lua").write_text("fx_version 'cerulean'\nthis_is_a_map 'yes'\n", encoding="utf-8")
    (stream / "navmesh[1][2].ynv").write_bytes(b"fixture")

    with pytest.raises(ValueError, match="per-resource .ynv"):
        stage_candidate(resource, fxroot, ROOT, include_blank_world=False)


def test_water_quads_use_native_schema_and_tile_bounds():
    xml = (ROOT / "targets" / "fivem_gtav" / "resources" / "city_world_loader" / "data" / "water.xml").read_text(encoding="utf-8")
    for tag in ("minX", "maxX", "minY", "maxY", "Type", "IsInvisible", "HasLimitedDepth", "z", "a1", "a2", "a3", "a4", "NoStencil"):
        assert f"<{tag}" in xml
    # The sea covers the world loader's whole playable area, regenerated by water_generator.py.
    from targets.fivem_gtav.water_generator import build_water_xml, world_bounds

    min_x, min_y, max_x, max_y = world_bounds()
    assert xml == build_water_xml(min_x, min_y, max_x, max_y)
    assert len(re.findall(r"<Item>", xml)) == 288
    assert f'<minX value="{min_x:.1f}" />' in xml and f'<maxX value="{max_x:.1f}" />' in xml
    assert f'<minY value="{min_y:.1f}" />' in xml and f'<maxY value="{max_y:.1f}" />' in xml
    # The city's southern beaches (Coney Island, the Rockaways, y ~ -4,240) sit well inside it.
    assert min_y <= -5000.0 and max_x >= 4500.0


def test_new_resources_have_no_forbidden_server_or_brand_terms():
    extra = [
        ROOT / "targets" / "fivem_gtav" / "fxserver_setup.py",
        ROOT / "targets" / "fivem_gtav" / "blank_world.py",
        *(ROOT / "targets" / "fivem_gtav" / "resources" / "city_devreload").rglob("*"),
    ]
    contents = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in [*SPAWN.rglob("*"), *extra] if p.is_file())
    # Tokens are assembled to keep this regression list independent of exported assets.
    forbidden = ("towns" + " " + "rp", "windy" + " " + "city", "ls" + "-" + "removed", "extra" + "-" + "map" + "-" + "tiles")
    folded = contents.casefold()
    assert all(term not in folded for term in forbidden)
