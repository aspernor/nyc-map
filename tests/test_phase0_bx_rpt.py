"""Phase 0 bx_rpt vertical slice: deck approaches, east-bank detection and our own CodeWalker XML writer.
Offline: synthetic terrain and meshes only (no downloads, no Blender, no CodeWalker)."""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest
from shapely.geometry import LineString

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.gis import phase0_bx_rpt as p0  # noqa: E402
from src.gis import phase0_cw_export as cx  # noqa: E402
from src.gis import phase0_profiles as pf  # noqa: E402


def _grid(z):
    ny, nx = z.shape
    return {"xs": np.arange(nx, dtype=float), "ys": np.arange(ny, dtype=float), "z": z}


def test_street_leaving_a_raised_deck_is_held_up_until_it_lands_on_the_bluff():
    # ground: 2.5 m cut under the deck for x < 40, bluff top at 8 m from x >= 40
    z = np.full((20, 120), 2.5)
    z[:, 40:] = 8.0
    terr = p0.Terrain(_grid(z))
    deck_xy = np.array([[0.0, 10.0], [20.0, 10.0]])
    chain = {"name": "TEST AVENUE", "xy": deck_xy, "zdeck": np.array([8.7, 8.7]), "zground": np.array([2.5, 2.5])}
    street = {"cls": "street", "props": {"Street": "TEST AVENUE", "SegmentID": "1"},
              "geom": LineString([(20.0, 10.0), (60.0, 10.0)])}
    lifted = p0.approach_ramps([street], [chain], terr)
    assert lifted == ["1"]
    s, _xy, zr, zg = p0.rec_profile(street, terr)
    assert zr[0] > 8.0 and np.all(zr >= zg - 1e-9)          # starts at the deck, never below ground
    grade = np.abs(np.diff(zr)) / np.diff(s)
    assert grade.max() <= p0.APPROACH_GRADE + 1e-6           # no 38 % drop into the cut
    assert abs(zr[-1] - 8.0) < 1e-6                          # lands on the bluff top


def test_east_bank_ignores_the_far_shore():
    z = np.full((10, 60), 5.0)
    z[:, 20:30] = -0.2                                      # river in columns 20-29
    d = p0.east_bank(_grid(z))
    assert np.isinf(d[:, :20]).all()                         # west (Manhattan) bank: not east of the river
    assert np.isinf(d[:, 20:30]).all()                       # water
    assert np.allclose(d[:, 30], 1.0) and np.allclose(d[:, 45], 16.0)


def _sheet(n=60):
    xs, ys = np.meshgrid(np.arange(n, dtype=float), np.arange(n, dtype=float))
    V = np.c_[xs.ravel(), ys.ravel(), 0.1 * np.sin(xs.ravel() / 7)]
    idx = np.arange(n * n).reshape(n, n)
    a, b, c, d = idx[:-1, :-1], idx[:-1, 1:], idx[1:, 1:], idx[1:, :-1]
    T = np.r_[np.stack([a, b, c], -1).reshape(-1, 3), np.stack([a, c, d], -1).reshape(-1, 3)]
    return V, T


def test_split_tris_respects_triangle_and_vertex_limits():
    V, T = _sheet()
    parts = cx.split_tris(V, T, 1000, 600)
    assert sum(len(p) for p in parts) == len(T)
    assert len(np.unique(np.concatenate(parts))) == len(T)
    for p in parts:
        assert len(p) <= 1000 and len(np.unique(T[p])) <= 600


def test_collision_parts_weld_drop_degenerates_and_move_to_world():
    V, T = _sheet(20)
    sliver = np.array([[0, 1, 2]])
    Vd = np.r_[V, [[0, 0, 0], [5, 0, 0], [10, 0.001, 0]]]
    Td = np.r_[T, sliver + len(V)]
    obj = {"name": "t", "collection": "bx_rpt_terrain", "smooth": True, "V": Vd, "T": Td, "M": np.zeros(len(Td), int)}
    parts, stats = cx.collision_parts([obj], ["terrain"], {"terrain": "GRASS"}, (1000.0, 2000.0))
    assert stats["dropped_small_or_sliver"] >= 1
    assert stats["output_tris"] == len(T)
    allv = np.concatenate([p["V"] for p in parts])
    assert allv[:, 0].min() >= 1000.0 and allv[:, 1].min() >= 2000.0     # world frame
    assert all(set(p["M"].tolist()) == {cx.COLLISION_INDEX["GRASS"]} for p in parts)
    for p in parts:
        a = cx.tri_areas(p["V"], p["I"])
        assert (a >= cx.DEGENERATE_AREA_M2).all()


def test_xml_documents_parse_and_ymap_extents_enclose_the_entities():
    V, T = _sheet(30)
    objs = [{"name": "bx_rpt_terrain", "collection": "bx_rpt_terrain", "smooth": True, "V": V, "T": T,
             "M": np.zeros(len(T), int)},
            {"name": "road", "collection": "bx_rpt_infra", "smooth": False, "V": V + [0, 0, 0.2], "T": T[:50],
             "M": np.full(50, 2)}]
    surfaces = ["terrain", "riverbed", "asphalt"]
    parts = cx.drawable_parts(objs, surfaces)
    used = [s for s in surfaces if any(p["surface"] == s for p in parts)]
    ydr = ET.fromstring(cx.ydr_xml("bx_rpt_test", parts, used))
    geos = ydr.findall("./DrawableModelsHigh/Item/Geometries/Item")
    assert len(geos) == len(parts)
    for g, p in zip(geos, parts):
        rows = [r for r in g.find("./VertexBuffer/Data").text.strip().splitlines() if r.strip()]
        assert len(rows) == len(p["V"]) and len(rows[0].split()) == 3 + 3 + 4 + 2 + 4     # + tangent
        idx = [int(v) for v in g.find("./IndexBuffer/Data").text.split()]
        assert len(idx) == 3 * len(p["I"]) and max(idx) < len(rows)
    shaders = ydr.findall("./ShaderGroup/Shaders/Item")
    assert [s.find("FileName").text for s in shaders] == ["normal_spec.sps"] * len(used)
    # vanilla parameter order (gen9 conversion maps by it): diffuse, depth buffer, bump, spec, then the vectors
    assert [i.get("name") for i in shaders[0].findall("./Parameters/Item")][:4] == [
        "DiffuseSampler", "depthbuffertex", "BumpSampler", "SpecSampler"]

    cparts, _ = cx.collision_parts(objs, surfaces, {"terrain": "GRASS", "riverbed": "MUD_HARD", "asphalt": "TARMAC"},
                                   (500.0, 600.0))
    ybn = ET.fromstring(cx.ybn_xml(cparts))
    kids = ybn.findall("./Bounds/Children/Item")
    assert len(kids) == len(cparts) and all(k.get("type") == "GeometryBVH" for k in kids)
    tris = kids[0].findall("./Polygons/Triangle")
    assert len(tris) == len(cparts[0]["I"])

    archs = [{"name": "bx_rpt_test", "bounds": cx.bounds_of([p["V"] for p in parts]), "lodDist": 300.0}]
    origin = (500.0, 600.0, 0.0)
    ymap = ET.fromstring(cx.ymap_xml("bx_rpt_test", archs, origin))
    ent_min = [float(ymap.find("entitiesExtentsMin").get(k)) for k in "xyz"]
    ent_max = [float(ymap.find("entitiesExtentsMax").get(k)) for k in "xyz"]
    b = archs[0]["bounds"]
    assert np.all(np.asarray(ent_min) <= b["min"] + origin + 1e-3)
    assert np.all(np.asarray(ent_max) >= b["max"] + origin - 1e-3)
    ytyp = ET.fromstring(cx.ytyp_xml("bx_rpt_test", archs))
    assert ytyp.find("./archetypes/Item/textureDictionary").text == cx.TXD


def _signed_volume(V, F):
    tot = 0.0
    for f in F:
        P = V[list(f)]
        for k in range(1, len(P) - 1):
            tot += np.dot(P[0], np.cross(P[k], P[k + 1])) / 6.0
    return tot


def test_bridge_deck_section_is_a_closed_solid_with_outward_faces_and_real_depth():
    p = np.array([[0.0, 0.0, 10.0], [20.0, 0.0, 10.0], [40.0, 0.0, 10.0]])
    pts, nrm, _s = pf.frames(p)
    m = pf.Mesh()
    prof, mats = pf.deck_profile(4.57, 0, 1)
    pf.sweep(m, pts, nrm, prof, mats, {"d": pts[:, 2]}, closed=True, caps=True)
    V, F, M = m.arrays()
    vol = _signed_volume(V, F)
    assert vol > 0                                   # outward normals (clockwise profile convention)
    assert V[:, 2].max() - V[:, 2].min() == pytest.approx(pf.DECK_DEPTH + pf.JERSEY_H, abs=1e-6)
    # running surface is asphalt and faces up; nothing else uses the asphalt slot
    for f, mm in zip(F, M):
        n = pf.newell(V[list(f)])
        if mm == 1:
            assert n[2] > 0 and abs(V[list(f)][:, 2] - 10.0).max() < 1e-9
    area = sum(pf.polygon_area(V[list(f)]) for f in F)
    assert area > 40 * (2 * 4.57)                    # far more than a plane: depth, parapets, webs


def test_street_kerb_collapses_to_a_curb_cut_where_switched_off():
    p = np.c_[np.arange(0.0, 30.0, 3.0), np.zeros(10), np.zeros(10)]
    pts, nrm, _s = pf.frames(p)
    on = np.ones(len(pts), bool)
    on[4:6] = False
    prof, mats = pf.street_profile(5.0, 0, 1, 2, on, on)
    road = pf.lin_ref(np.zeros(len(pts)), np.zeros(len(pts)), np.zeros(len(pts)), 5.0)
    m = pf.Mesh()
    R = pf.sweep(m, pts, nrm, prof, mats, {"c": road, "gb": lambda u: np.minimum(road(u) * 0 - 0.0, road(u))})
    kerb_top = R[:, 2, 2]                           # left kerb top point
    assert np.allclose(kerb_top[on], pf.KERB_H) and np.allclose(kerb_top[~on], 0.0)
    V, F, M = m.arrays()
    assert all(pf.polygon_area(V[list(f)]) > 0 for f in F)   # collapsed quads were dropped


def test_retaining_wall_has_coping_batter_and_footing():
    prof = pf.wall_profile(batter=np.array([0.5, 0.5]))
    us = [np.broadcast_to(u, (2,))[0] for u, _v, _r in prof]
    assert max(us) == pytest.approx(pf.WALL_T / 2 + 0.5 + pf.FOOT_TOE)
    assert min(us) == pytest.approx(-(pf.WALL_T / 2 + pf.COPING_OUT))
    refs = [r for _u, _v, r in prof]
    assert refs.count("top") == 8 and "low" in refs and "base" in refs


def test_export_writes_vertex_ao_tangents_and_skips_visual_only_collision():
    V, T = _sheet(10)
    C = np.linspace(0.2, 1.0, len(V))
    objs = [{"name": "rail", "collection": "bx_rpt_infra", "smooth": False, "V": V, "T": T, "C": C,
             "M": np.r_[np.zeros(len(T) // 2, int), np.ones(len(T) - len(T) // 2, int)]}]
    surfaces = ["railbed", "steel"]
    parts = cx.drawable_parts(objs, surfaces)
    assert all(p["C"] is not None and len(p["C"]) == len(p["V"]) for p in parts)
    b = cx.ao_bytes(parts[0]["C"], len(parts[0]["V"]))
    assert (b[:, 1] == 0).all() and (b[:, 0] == b[:, 2]).all() and (b[:, 3] == 255).all()
    tg = cx.tangents_for(parts[0]["N"])
    assert np.allclose((tg[:, :3] * parts[0]["N"]).sum(1), 0, atol=1e-9) and set(np.abs(tg[:, 3])) == {1.0}
    cparts, st = cx.collision_parts(objs, surfaces, {"railbed": "GRAVEL_TRAIN_TRACK", "steel": None}, (0.0, 0.0))
    assert st["visual_only_tris"] == len(T) - len(T) // 2
    assert st["output_tris"] + st["dropped_small_or_sliver"] == len(T) // 2
