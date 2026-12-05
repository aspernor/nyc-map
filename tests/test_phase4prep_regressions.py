"""Phase 3 QA regressions: nycaura persistence wiring, light-trim grime, private pools, grass cap, footpaths."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
for p in (REPO, REPO / "pipeline" / "scripts"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

RES = REPO / "targets" / "fivem_gtav" / "resources"
AURA = RES / "nyc_atmosphere" / "client.lua"


def _lua(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_nycaura_presets_only_use_real_timecycle_vars():
    game = json.loads((REPO / "tests" / "data" / "gtav_timecycle_vars.json").read_text(encoding="utf-8"))
    valid = set(game["modifier_vars"]) | set(game["keyframe_vars"])
    src = _lua(AURA)
    names = set(re.findall(r"^\s+([a-z_0-9]+)\s*=\s*\{\s*-?[0-9.]+\s*,", src, re.M))
    assert len(names) >= 12
    assert not (names - valid), f"unknown timecycle vars: {sorted(names - valid)}"
    assert "light_amb_col_r" not in valid  # the old preset var that silently never applied


def test_nycaura_applies_after_spawn_and_has_watchdog_and_status():
    src = _lua(AURA)
    assert "WATCHDOG_MS = 1000" in src
    assert "GetTimecycleModifierIndex()" in src and "SetOverrideWeather" in src
    assert "NetworkIsSessionStarted" in src and "playerSpawned" in src
    assert "'status'" in src or '"status"' in src
    # `/nycaura off` must not be fought by the watchdog
    assert re.search(r"state\.enabled\s*=\s*false", src)
    assert "ClearTimecycleModifier" in src  # only inside nyc_atmosphere


def test_weather_overriding_qa_resources_pause_and_resume_the_aura():
    qa_cam = _lua(REPO / "qa_resources" / "nyc_qa_cam" / "client.lua")
    assert "nyc_atmosphere:pause" in qa_cam and "nyc_atmosphere:resume" in qa_cam
    assert "SetWeatherTypeNowPersist('EXTRASUNNY')" not in qa_cam
    remote = _lua(RES / "city_qa_remote" / "client.lua")
    assert "nyc_atmosphere:pause" in remote and "nyc_atmosphere:resume" in remote
    spawn = _lua(RES / "city_spawn" / "client" / "main.lua")
    assert "nyc_atmosphere:pause" in spawn and "nyc_atmosphere:resume" in spawn
    assert "nyc_atmosphere:pause" in _lua(REPO / "qa_resources" / "nyc_qa_tools" / "client.lua")
    # Nothing but nyc_atmosphere clears the timecycle modifier
    for lua in [*RES.rglob("*.lua"), *(REPO / "qa_resources").rglob("*.lua")]:
        if "nyc_atmosphere" in lua.parts:
            continue
        assert "ClearTimecycleModifier" not in _lua(lua), lua


def test_light_trim_gets_faint_fine_grime_but_walls_keep_full_grime():
    from targets.fivem_gtav.compiler.compile_fivem import TRIM_DETAIL_SETTINGS, _calibrate_ydr_materials

    def mat(diffuse):
        return SimpleNamespace(shader="normal_spec.sps", parameters={}, name=diffuse,
                               textures={"DiffuseSampler": diffuse, "BumpSampler": diffuse + "_n",
                                         "SpecSampler": diffuse + "_s"})

    trim, wall = mat("WallSurface_Concrete_Plain"), mat("WallSurface_Concrete")
    _calibrate_ydr_materials(SimpleNamespace(materials=[trim, wall]), has_detail_noise=True)
    assert trim.parameters["detailSettings"] == TRIM_DETAIL_SETTINGS
    assert TRIM_DETAIL_SETTINGS[0] < 0.5 and TRIM_DETAIL_SETTINGS[2] > 0.16
    assert wall.parameters["detailSettings"] == (0.88, 0.32, 0.16, 0.16)
    assert trim.shader == wall.shader == "normal_spec_detail.sps"


def test_private_backyard_pools_are_dropped():
    from fetch_slot_site_data import is_private_backyard_pool

    assert is_private_backyard_pool({"leisure": "swimming_pool"}, 32.0)
    assert is_private_backyard_pool({"leisure": "swimming_pool", "access": "private"}, 80.0)
    assert not is_private_backyard_pool({"leisure": "swimming_pool"}, 300.0)
    assert not is_private_backyard_pool({"leisure": "swimming_pool", "access": "yes"}, 30.0)
    assert not is_private_backyard_pool({"leisure": "swimming_pool", "operator": "Parks Dept"}, 30.0)
    assert not is_private_backyard_pool({"leisure": "pitch"}, 20.0)


def test_bx_rpt_grass_cap_and_footpath_exclusion_wiring():
    from targets.fivem_gtav.compiler import compile_mlo

    assert compile_mlo.slot_grass_instance_cap("bx_rpt", {}) == 90000  # config/slots_manifest.json
    assert compile_mlo.slot_grass_instance_cap("bx_rpt", {"grass_max_instances": 1234}) == 1234
    assert compile_mlo.slot_grass_instance_cap("no_such_slot", {}) == 40000
    src = Path(compile_mlo.__file__).read_text(encoding="utf-8")
    # footpaths stay grass blockers (Phase 5 adds land-cover bare soil, the ground grammar its mulch / gravel)
    assert 'blockers_nu=unary_union([g for g in (_union("park_footpaths"), _ground_cover_union(cl, "bare_soil_rings"),' in src
    assert '_ground_cover_union(cl, "no_grass_rings")) if not g.is_empty])' in src
    assert "safe_sw.difference(footpath_u.buffer(0.6))" in src


def test_linear_waterfront_promenades_get_no_centreline_planters():
    from fetch_slot_site_data import is_linear_walkway

    assert is_linear_walkway(85.2, 5.5)  # bx_rpt waterfront promenade (planters sat in the walking line)
    assert is_linear_walkway(60.0, 12.0)  # long greenway strip
    assert not is_linear_walkway(16.1, 13.0)  # a real square plaza keeps its planters
