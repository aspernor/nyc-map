from __future__ import annotations

import json

from targets.fivem_gtav.codewalker_preflight import build_preflight, build_server_preflight, write_preflight


def _resource(root, *, complete: bool = True):
    resource = root / "city_map_sample"
    stream = resource / "stream_enhanced"
    stream.mkdir(parents=True)
    for suffix in (".ymap", ".ytyp", ".ydr", ".ybn", ".ytd"):
        if complete or suffix != ".ybn":
            (stream / f"sample{suffix}").write_bytes(b"fixture")
    (resource / "build_report.json").write_text(json.dumps({
        "budgets": {"within_budget": True}, "lod_hierarchy": {"valid": True}, "unmapped_sockets": [],
    }))
    return resource


def test_codewalker_preflight_prepares_complete_compiled_resource(tmp_path):
    preflight = build_preflight(_resource(tmp_path))
    assert preflight["status"] == "ready_for_codewalker"
    assert preflight["files"]["ymap"] == ["sample.ymap"]
    paths = write_preflight(preflight, tmp_path / "qa")
    assert paths["manifest"].is_file()
    assert paths["checklist"].is_file()


def test_codewalker_preflight_rejects_missing_collision_binary(tmp_path):
    preflight = build_preflight(_resource(tmp_path, complete=False))
    assert preflight["status"] == "rejected"
    assert "missing_ybn" in {item["code"] for item in preflight["issues"]}


def test_codewalker_preflight_rejects_embedded_map_navmesh(tmp_path):
    resource = _resource(tmp_path)
    (resource / "stream_enhanced" / "navmesh[1][2].ynv").write_bytes(b"fixture")
    preflight = build_preflight(resource)
    assert preflight["status"] == "rejected"
    assert "embedded_map_navmesh" in {item["code"] for item in preflight["issues"]}


def test_server_preflight_rejects_enabled_map_pool_overflow(tmp_path):
    resources = tmp_path / "resources" / "[city]"
    resource = resources / "city_overflow"
    stream = resource / "stream_enhanced"
    stream.mkdir(parents=True)
    (resource / "fxmanifest.lua").write_text("this_is_a_map 'yes'\n", encoding="utf-8")
    for index in range(5001):
        (stream / f"map_{index}.ymap").write_bytes(b"fixture")
    cfg = tmp_path / "server.cfg"
    cfg.write_text("ensure city_overflow\n", encoding="utf-8")

    preflight = build_server_preflight(cfg, resources.parent)

    assert preflight["status"] == "rejected"
    assert preflight["pool_counts"]["MapDataStore"] == 5001
    assert "pool_limit_exceeded" in {item["code"] for item in preflight["issues"]}
