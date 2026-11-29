import json
import re
from pathlib import Path

from src.orchestrator import build_districts as builder

ROOT = Path(__file__).resolve().parents[1]


def test_v1_plan_partitions_all_core_tiles():
    clusters = builder.plan_district_clusters()
    ids = [tid for c in clusters for tid in c["tile_ids"]]
    assert len(ids) >= 700
    assert len(ids) == len(set(ids))
    assert {c["district_id"] for c in clusters} == {"manhattan", "bronx", "brooklyn_core", "queens_west"}


def test_build_clusters_incremental_skip(tmp_path, monkeypatch):
    original_tiles = builder.DEFAULT_TILES
    monkeypatch.setattr(builder, "DEFAULT_TILES", original_tiles)
    calls = []

    def export(**kwargs):
        calls.append(("export", kwargs["slice_id"], kwargs["tiles_path"]))
        out = kwargs["out_dir"]
        out.mkdir(parents=True, exist_ok=True)
        (out / "slice_manifest.json").write_text(json.dumps({"slice_id": kwargs["slice_id"]}))

    def compile_slice(src, dst, *, game, generate_navmesh=True):
        # The navmesh is built once for the whole city (navmesh_compiler), never per cluster.
        assert generate_navmesh is False
        calls.append(("compile", src.name))
        dst.mkdir(parents=True, exist_ok=True)
        report = {"entity_count": 4, "streaming_sizes": {"bytes": 32}}
        (dst / "build_report.json").write_text(json.dumps(report))
        return report

    monkeypatch.setattr("src.gis.slice_exporter.export_district_slice", export)
    monkeypatch.setattr("targets.fivem_gtav.compiler.compile_fivem.compile_slice_to_fivem", compile_slice)
    clusters = builder.plan_district_clusters()[:2]
    first = builder.build_clusters(clusters, master_ir_root=tmp_path / "ir", fivem_out_root=tmp_path / "out" / "resources")
    assert first["built_clusters"] == 2
    second = builder.build_clusters(clusters, master_ir_root=tmp_path / "ir", fivem_out_root=tmp_path / "out" / "resources")
    assert second["skipped_cached_clusters"] == 2
    assert len([c for c in calls if c[0] == "compile"]) == 2
    assert json.loads((tmp_path / "out" / "v1_build_manifest.json").read_text())["skipped_cached_clusters"] == 2
    forced = builder.build_clusters(clusters, master_ir_root=tmp_path / "ir",
                                    fivem_out_root=tmp_path / "out" / "resources", force=True)
    assert forced["built_clusters"] == 2 and forced["skipped_cached_clusters"] == 0
    assert len([c for c in calls if c[0] == "compile"]) == 4


def test_build_cache_includes_generator_and_real_feature_inputs(tmp_path, monkeypatch):
    """A changed exporter/data input must never silently retain an old city."""
    trigger = tmp_path / "generator_or_feature_input.py"
    trigger.write_text("version = 1\n", encoding="utf-8")
    monkeypatch.setattr(builder, "BUILD_GENERATION_SOURCES",
                        (*builder.BUILD_GENERATION_SOURCES, trigger))
    calls = []

    def export(**kwargs):
        calls.append(kwargs["slice_id"])
        kwargs["out_dir"].mkdir(parents=True, exist_ok=True)
        (kwargs["out_dir"] / "slice_manifest.json").write_text("{}", encoding="utf-8")

    def compile_slice(src, dst, *, game, generate_navmesh=True):
        dst.mkdir(parents=True, exist_ok=True)
        return {"entity_count": 1, "streaming_sizes": {}}

    monkeypatch.setattr("src.gis.slice_exporter.export_district_slice", export)
    monkeypatch.setattr("targets.fivem_gtav.compiler.compile_fivem.compile_slice_to_fivem", compile_slice)
    clusters = builder.plan_district_clusters()[:1]
    roots = {"master_ir_root": tmp_path / "ir", "fivem_out_root": tmp_path / "out" / "resources"}
    first = builder.build_clusters(clusters, **roots)
    cached = builder.build_clusters(clusters, **roots)
    trigger.write_text("version = 2\n", encoding="utf-8")
    rebuilt = builder.build_clusters(clusters, **roots)

    assert first["built_clusters"] == 1
    assert cached["skipped_cached_clusters"] == 1
    assert rebuilt["built_clusters"] == 1
    assert calls == [clusters[0]["cluster_id"], clusters[0]["cluster_id"]]


def test_worker_limit_respects_build_host_memory(monkeypatch):
    monkeypatch.setattr(builder.os, "cpu_count", lambda: 64)
    assert builder.default_workers() == 2


def test_world_loader_has_clean_ambient_suppression():
    root = ROOT / "targets" / "fivem_gtav" / "resources" / "city_world_loader"
    config = (root / "config.lua").read_text(encoding="utf-8")
    client = (root / "client" / "main.lua").read_text(encoding="utf-8")
    all_text = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in root.rglob("*.*"))
    ipl_block = re.search(r"Config\.UnloadIpls\s*=\s*\{(.*?)\n\}", config, re.S).group(1)
    assert len(re.findall(r"'[^']+'", ipl_block)) >= 35
    assert "DistantCopCarSirens(false)" in client
    assert "SetGarbageTrucks(false)" in client
    for banned in ("ls-removed", "extra-map-tiles", "NYPD", "FDNY", "MetLife", "Empire State Building"):
        assert banned.lower() not in all_text.lower()
