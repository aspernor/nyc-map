"""City-wide pedestrian navmesh: welding, one file per cell, and removal of per-cluster copies."""
from pathlib import Path

import fivefury as ff
import trimesh

from targets.fivem_gtav import navmesh_compiler as nc


def _two_tiles_with_a_seam_gap():
    # Two 140 m ground quads in glTF Y-up space whose shared edge is off by 3 mm (unwelded).
    a = trimesh.Trimesh(vertices=[[0, 0, 0], [140, 0, 0], [140, 0, -140], [0, 0, -140]], faces=[[0, 1, 2], [0, 2, 3]], process=False)
    b = trimesh.Trimesh(vertices=[[140.003, 0, 0], [280, 0, 0], [280, 0, -140], [140.003, 0, -140]], faces=[[0, 1, 2], [0, 2, 3]], process=False)
    return trimesh.util.concatenate([a, b])


def test_weld_merges_near_duplicate_vertices():
    mesh = _two_tiles_with_a_seam_gap()
    assert len(mesh.vertices) == 8
    welded = nc.weld(mesh)
    assert len(welded.vertices) == 6 and len(welded.faces) == 4


def test_build_writes_one_file_per_cell(tmp_path):
    report = nc.build_navmesh_resource(_two_tiles_with_a_seam_gap(), tmp_path / nc.RESOURCE_NAME)
    files = sorted((tmp_path / nc.RESOURCE_NAME / "stream_enhanced").glob("navmesh*.ynv"))
    assert report["cells"] == len(files) >= 1
    assert len({f.name for f in files}) == len(files)
    for f in files:
        assert ff.read_ynv(Path(f)) is not None
    assert "fx_version 'cerulean'" in (tmp_path / nc.RESOURCE_NAME / "fxmanifest.lua").read_text(encoding="utf-8")


def test_strip_and_slice_discovery(tmp_path):
    out, ir = tmp_path / "out", tmp_path / "ir"
    for name in ("city_map_nyc_a_c01", "city_map_nyc_b_c01"):
        (out / name / "stream_enhanced").mkdir(parents=True)
        (out / name / "stream_enhanced" / "navmesh[1][2].ynv").write_bytes(b"x")
        (out / name / "stream_enhanced" / "block_1_hd.ydr").write_bytes(b"x")
    (ir / "nyc_a_c01").mkdir(parents=True)
    (ir / "nyc_a_c01" / "slice_manifest.json").write_text("{}", encoding="utf-8")
    (ir / "nyc_orphan").mkdir(parents=True)
    (ir / "nyc_orphan" / "slice_manifest.json").write_text("{}", encoding="utf-8")
    assert [p.name for p in nc.compiled_slices(ir, out)] == ["nyc_a_c01"]
    assert nc.strip_cluster_navmesh(out) == 2
    assert not list(out.rglob("navmesh*.ynv")) and len(list(out.rglob("block_1_hd.ydr"))) == 2
