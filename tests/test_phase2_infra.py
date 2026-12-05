"""Phase 2 citywide infrastructure compiler tests + 2x2 bx_rpt v2 prototype export check."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from pipeline.scripts.phase2_build_infra import parse_sectors
from src.gis import phase0_profiles as pf
from src.gis import phase1_terrain_compiler as C1
from src.gis import phase2_infra_compiler as P2

PROTO_XML_V2 = Path(r"D:\nyc-map-build\tmp\mcp\phase2_proto\xml_v2")
BX_RPT_SECTORS = [(1, 3), (2, 3), (1, 4), (2, 4)]


def test_parse_sectors_formats():
    assert parse_sectors("x+01_y+03, rome_terr_x+02_y+03, rome_infra_x-01_y-02") == [
        (1, 3), (2, 3), (-1, -2)
    ]
    with pytest.raises(ValueError):
        parse_sectors("bad_token")


def test_mesh_to_triangles_quad_and_ngon():
    m = pf.Mesh()
    V = np.array([
        [0, 0, 1], [2, 0, 1], [2, 2, 1], [0, 2, 1],
        [4, 0, 1], [6, 0, 1], [7, 1, 1], [6, 2, 1], [4, 2, 1],
    ], dtype=np.float64)
    m.add(V, [(0, 1, 2, 3), (4, 5, 6, 7, 8)], [0, 1])
    td = P2.mesh_to_triangles(m, (1.0, 1.0, 0.0))
    assert td is not None
    assert len(td["T"]) == 2 + 3
    assert np.all(np.isfinite(td["V_local"]))
    assert np.allclose(td["N_face"][:, 2], 1.0)
    assert np.allclose(td["AO_face"], 0.96)


def test_bx_rpt_2x2_v2_prototype_export():
    if not (C1.MASTER / "Z.npy").is_file() or not (C1.CACHE / "world_geometry.pkl").is_file():
        pytest.skip("Phase 1 master cache not present")
    rep = P2.export_sectors(BX_RPT_SECTORS, PROTO_XML_V2)
    trep = P2.export_upgraded_terrain_sectors(BX_RPT_SECTORS, PROTO_XML_V2)
    assert rep["sectors_built"] == 4
    assert trep["terrain_sectors"] == 4
    assert rep["total_triangles"] > 5000
    assert (PROTO_XML_V2 / f"{P2.YTYP}.ytyp.xml").is_file()
    assert (PROTO_XML_V2 / f"{P2.TXD}.ytd.xml").is_file()
    assert (PROTO_XML_V2 / "rome_terrain.ytyp.xml").is_file()
    assert (PROTO_XML_V2 / "rome_terrain.ytd.xml").is_file()
    for ti, tj in BX_RPT_SECTORS:
        name = P2.tile_name(ti, tj)
        assert (PROTO_XML_V2 / f"{name}.ydr.xml").is_file()
        assert (PROTO_XML_V2 / f"{name}.ybn.xml").is_file()
        assert (PROTO_XML_V2 / f"{name}.ymap.xml").is_file()
