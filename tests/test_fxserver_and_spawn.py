"""Regression checks for the standalone FiveM QA resources and local server setup."""
import json
import math
import re
from pathlib import Path

from targets.fivem_gtav.fxserver_setup import setup_fxserver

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


def test_setup_fxserver_populates_requested_resources():
    fxroot = Path(r"D:\nyc-map-build\fxserver")
    server_data = fxroot / "server-data"
    prior_cfg = (server_data / "server.cfg").read_text(encoding="utf-8") if (server_data / "server.cfg").is_file() else ""
    had_key = any(line.strip().startswith("sv_licenseKey ") for line in prior_cfg.splitlines())
    result = setup_fxserver(fxroot, ROOT)
    cfg = (server_data / "server.cfg").read_text(encoding="utf-8")
    assert 'endpoint_add_tcp "0.0.0.0:30120"' in cfg
    assert 'endpoint_add_udp "0.0.0.0:30120"' in cfg
    assert "sv_devMode true" in cfg
    if had_key:
        assert any(line.strip().startswith("sv_licenseKey ") for line in cfg.splitlines())
    for name in ("chat", "sessionmanager", "city_world_loader", "city_postals", "city_spawn", "city_devreload"):
        assert f"ensure {name}" in cfg
    assert "add_ace resource.city_devreload command allow" in cfg
    assert "set city_devreload_enabled 1" in cfg
    assert "changed_resources" in result
    bat = (fxroot / "start_server_gen9.bat").read_text(encoding="utf-8")
    assert ('cfx-server.exe" +exec server.cfg' in bat) or ('FXServer.exe" +exec server.cfg' in bat)
    for name in ("city_world_loader", "city_postals", "city_spawn"):
        assert (server_data / "resources" / "[city]" / name).is_dir()
    assert result["server_data"] == server_data


def test_water_quads_use_native_schema_and_tile_bounds():
    xml = (ROOT / "targets" / "fivem_gtav" / "resources" / "city_world_loader" / "data" / "water.xml").read_text(encoding="utf-8")
    for tag in ("minX", "maxX", "minY", "maxY", "Type", "IsInvisible", "HasLimitedDepth", "z", "a1", "a2", "a3", "a4", "NoStencil"):
        assert f"<{tag}" in xml
    assert len(re.findall(r"<Item>", xml)) == 64
    assert '<minX value="-4000.0" />' in xml and '<maxX value="4000.0" />' in xml
    assert '<minY value="-4000.0" />' in xml and '<maxY value="4000.0" />' in xml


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
