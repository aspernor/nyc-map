r"""Phase 1: 512 m terrain sectors from the master heightfield -> CodeWalker XML (ydr / ybn / ytyp / ymap / ytd),
water.xml and fxmanifests.

Decimation is a right-triangulated irregular network (RTIN, the Martini scheme) on each 513 x 513 node sector,
vectorised per level in numpy. Error is the vertical error at hierarchy midpoints, propagated so the mesh is
conforming (no T-junctions); max vertical error at every grid node <= EPS. Tile-border midpoints, retaining walls,
coast edges and escarpments are forced to full resolution, so shared border vertices are identical in adjacent
tiles (exact same nodes and heights) and breaklines stay hard edges.

Vertices are welded (shared by every triangle that uses them); a vertex is split only where the material changes
or where incident faces differ by more than CREASE_DEG (smoothing groups).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from src.gis import phase0_cw_export as CW
from src.gis import phase1_grid as G

EPS = 0.12
CREASE_DEG = 40.0
AO_FLOOR = 0.45
COLL_CELL_M = 128.0          # collision child cell (m): int16 quantum ~ extent / 65535
LOD_DIST = 3000.0
TXD = "rome_terrain"
YTYP = "rome_terrain"
MATS = ["grass", "rock", "concrete", "sand", "mud", "pavers"]
MAT_COLLISION = {"grass": 47, "rock": 9, "concrete": 1, "sand": 19, "mud": 36, "pavers": 1}   # materials.dat indices (verified)
MAT_SOURCE = {"grass": "Ground_Grass", "rock": "Ground_Riprap_Shore", "concrete": "Ground_Concrete",
              "sand": "Ground_Sand", "mud": "Ground_Dirt_Mulch",
              "pavers": "Ground_YardPaving"}   # stone-paver esplanade walk
MAT_SPEC = {"grass": 0.08, "rock": 0.2, "concrete": 0.3, "sand": 0.12, "mud": 0.25, "pavers": 0.28}
ROCK_SLOPE_DEG = 35.0


# ================================================================================================ RTIN
def _levels(n: int):
    """All RTIN triangles per level for an n x n grid (n = 2^k + 1): arrays (T, 6) of ax, ay, bx, by, cx, cy
    (a-b hypotenuse, c right-angle corner)."""
    s = n - 1
    lv = [np.array([[0, 0, s, s, s, 0], [s, s, 0, 0, 0, s]], np.int32)]
    while True:
        t = lv[-1]
        ax, ay, bx, by, cx, cy = t.T
        if abs(int(ax[0]) - int(bx[0])) + abs(int(ay[0]) - int(by[0])) <= 1 or ((ax[0] + bx[0]) % 2) or ((ay[0] + by[0]) % 2):
            break
        mx, my = (ax + bx) // 2, (ay + by) // 2
        c1 = np.stack([cx, cy, ax, ay, mx, my], 1)
        c2 = np.stack([bx, by, cx, cy, mx, my], 1)
        nxt = np.empty((2 * len(t), 6), np.int32)
        nxt[0::2], nxt[1::2] = c1, c2
        lv.append(nxt)
    return lv


_LEVELS: dict[int, list[np.ndarray]] = {}


def rtin(Z: np.ndarray, force: np.ndarray, eps: float = EPS) -> np.ndarray:
    """Z (n x n, row = y, col = x), force (bool n x n). Returns triangles (T, 3, 2) of (x, y) node indices,
    counter-clockwise seen from +Z."""
    n = Z.shape[0]
    lv = _LEVELS.setdefault(n, _levels(n))
    err = np.zeros((n, n), np.float32)
    err[force] = np.inf
    # tile border: force every border midpoint
    err[0, :] = err[-1, :] = err[:, 0] = err[:, -1] = np.inf
    last = len(lv) - 1
    for li in range(last, -1, -1):
        t = lv[li]
        ax, ay, bx, by, cx, cy = t.T
        if (ax[0] + bx[0]) % 2 or (ay[0] + by[0]) % 2:
            continue    # finest level: hypotenuse midpoint is not a node
        mx, my = (ax + bx) // 2, (ay + by) // 2
        e = np.abs((Z[ay, ax] + Z[by, bx]) * 0.5 - Z[my, mx])
        if li + 1 <= last and not ((cx[0] + ax[0]) % 2 or (cy[0] + ay[0]) % 2):
            e = np.maximum(e, err[(cy + ay) // 2, (cx + ax) // 2])
            e = np.maximum(e, err[(by + cy) // 2, (bx + cx) // 2])
        np.maximum.at(err, (my, mx), e.astype(np.float32))
    out = []
    active = np.arange(len(lv[0]))
    for li in range(len(lv)):
        t = lv[li][active]
        ax, ay, bx, by, cx, cy = t.T
        can = (li < last) & ~((ax + bx) % 2).astype(bool) & ~((ay + by) % 2).astype(bool)
        split = np.zeros(len(t), bool)
        if can.any():
            mx, my = (ax + bx) // 2, (ay + by) // 2
            split = can & (err[my, mx] > eps)
        out.append(t[~split])
        if not split.any():
            break
        # children of triangle a at level li are 2a and 2a + 1 at level li + 1 (by construction in _levels)
        ch = active[split]
        active = np.empty(2 * len(ch), np.int64)
        active[0::2], active[1::2] = 2 * ch, 2 * ch + 1
    tri = np.concatenate(out)
    P = tri.reshape(-1, 3, 2)
    # orient counter-clockwise (x right, y up)
    a, b, c = P[:, 0], P[:, 1], P[:, 2]
    cross = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    P[cross < 0] = P[cross < 0][:, [0, 2, 1]]
    return P


def rtin_strict(Z: np.ndarray, force: np.ndarray, eps: float = EPS, max_iter: int = 4) -> np.ndarray:
    """RTIN whose linear interpolation is within eps of Z at EVERY node: the midpoint error metric is only
    approximate, so nodes still over eps after a pass are forced and the pass is repeated."""
    from src.gis.phase1_terrain_qa import raster_tris

    n = Z.shape[0]
    f = force.copy()
    for _ in range(max_iter):
        P = rtin(Z, f, eps)
        flat = P[..., 1] * n + P[..., 0]
        uv, inv = np.unique(flat.reshape(-1), return_inverse=True)
        V = np.c_[uv % n, uv // n, Z[uv // n, uv % n]].astype(np.float64)
        err = np.abs(raster_tris(V, inv.reshape(-1, 3), 0, 0, n) - Z)
        bad = ~(err <= eps + 1e-6)
        if not bad.any():
            break
        f |= bad
    return P


# ================================================================================================ per-tile mesh
def face_normals(V, T):
    n = np.cross(V[T[:, 1]] - V[T[:, 0]], V[T[:, 2]] - V[T[:, 0]])
    a = np.linalg.norm(n, axis=1)
    return n / np.maximum(a[:, None], 1e-12), 0.5 * a


def split_normals(V, T, M, crease_deg=CREASE_DEG):
    """Welded mesh -> render vertices: one per (vertex, material, smoothing group). Returns (src_vertex,
    normal, new triangle indices)."""
    fn, fa = face_normals(V, T)
    nT = len(T)
    corner_v = T.reshape(-1)
    corner_f = np.repeat(np.arange(nT), 3)
    order = np.argsort(corner_v, kind="stable")
    cv, cf = corner_v[order], corner_f[order]
    starts = np.searchsorted(cv, np.arange(len(V)))
    counts = np.bincount(cv, minlength=len(V))
    K = int(counts.max())
    slot = np.arange(len(cv)) - starts[cv]
    inc = np.full((len(V), K), -1, np.int64)
    inc[cv, slot] = cf
    valid = inc >= 0
    nrm = np.where(valid[..., None], fn[np.maximum(inc, 0)], 0.0)
    area = np.where(valid, fa[np.maximum(inc, 0)], 0.0)
    mat = np.where(valid, M[np.maximum(inc, 0)], -1)
    cosc = np.cos(np.radians(crease_deg))
    # for each corner (v, slot s): sum of area-weighted normals of incident faces within the crease angle
    dots = np.einsum("vsk,vtk->vst", nrm, nrm)
    ok = (dots >= cosc) & valid[:, None, :] & valid[:, :, None]
    acc = np.einsum("vst,vt,vtk->vsk", ok.astype(np.float64), area, nrm)
    acc /= np.maximum(np.linalg.norm(acc, axis=2, keepdims=True), 1e-12)
    cn = acc[cv, slot]                         # normal per sorted corner
    cm = mat[cv, slot]
    q = np.round(cn * 2000).astype(np.int64)
    key = np.c_[cv, cm, q]
    uk, inv = np.unique(key, axis=0, return_inverse=True)
    inv = inv.reshape(-1)
    src = uk[:, 0]
    nn = np.zeros((len(uk), 3))
    np.add.at(nn, inv, cn)
    nn /= np.maximum(np.linalg.norm(nn, axis=1, keepdims=True), 1e-12)
    newT = np.empty(len(corner_v), np.int64)
    newT[order] = inv
    return src, nn, newT.reshape(-1, 3)


def horizon_ao(Z: np.ndarray, margin: int) -> np.ndarray:
    """Heightfield ambient occlusion (8 directions, horizon sampled to 32 m); 1 = open. Clamped to AO_FLOOR."""
    dirs = [(1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1)]
    dists = [1, 2, 4, 8, 16, 32]
    occ = np.zeros(Z.shape, np.float32)
    for dx, dy in dirs:
        hmax = np.zeros(Z.shape, np.float32)
        L = np.hypot(dx, dy)
        for d in dists:
            sx, sy = dx * d, dy * d
            sh = np.full(Z.shape, -np.inf, np.float32)
            ys = slice(max(sy, 0), Z.shape[0] + min(sy, 0))
            yd = slice(max(-sy, 0), Z.shape[0] + min(-sy, 0))
            xs = slice(max(sx, 0), Z.shape[1] + min(sx, 0))
            xd = slice(max(-sx, 0), Z.shape[1] + min(-sx, 0))
            sh[yd, xd] = Z[ys, xs]
            np.maximum(hmax, (sh - Z) / (d * L), out=hmax)
        occ += np.sin(np.arctan(np.maximum(hmax, 0)))
    ao = 1.0 - 0.9 * occ / len(dirs)
    return np.clip(ao, AO_FLOOR, 1.0).astype(np.float32)


def tile_mesh(ti: int, tj: int, F: dict[str, np.ndarray], eps: float = EPS) -> dict[str, Any] | None:
    rs, cs = G.tile_slice(ti, tj)
    own = F["owner"][rs, cs]
    if not (own > 0).any():
        return None
    Z = F["Z"][rs, cs].astype(np.float64)
    P = rtin_strict(np.asarray(F["Z"][rs, cs], np.float32), np.asarray(F["force"][rs, cs], bool), eps)
    n = Z.shape[0]
    flat = P[..., 1] * n + P[..., 0]
    uv_, inv = np.unique(flat.reshape(-1), return_inverse=True)
    vy, vx = uv_ // n, uv_ % n
    T = inv.reshape(-1, 3)
    x0, y0 = ti * G.TILE, tj * G.TILE
    V = np.c_[vx + x0, vy + y0, Z[vy, vx]].astype(np.float64)
    # face material from the centroid node + face slope
    fn, _ = face_normals(V, T)
    cen = V[T].mean(axis=1)
    cr = np.clip(np.round(cen[:, 1] - y0).astype(int), 0, n - 1)
    cc = np.clip(np.round(cen[:, 0] - x0).astype(int), 0, n - 1)
    rs_, cs_ = rs.start, cs.start
    water = F["owner"][rs_ + cr, cs_ + cc] == 0
    B = F["B"][rs_ + cr, cs_ + cc].astype(np.float32)
    d_in = F["d_in"][rs_ + cr, cs_ + cc].astype(np.float32)
    wall = F["wall"][rs_ + cr, cs_ + cc]
    steep = fn[:, 2] < np.cos(np.radians(ROCK_SLOPE_DEG))
    coast = (d_in <= 2.5) & ~water
    M = np.full(len(T), MATS.index("grass"), np.int64)
    M[(B > 0.5) & ~water & (d_in < 40) & (cen[:, 2] < 4.0)] = MATS.index("sand")
    surf = F["wf_surface"][rs_ + cr, cs_ + cc] if "wf_surface" in F else np.zeros(len(T), np.uint8)
    M[~water & (surf == 1)] = MATS.index("pavers")          # waterfront esplanade walk
    M[~water & (surf == 2)] = MATS.index("concrete")        # port apron, pier decks
    M[steep & ~water] = MATS.index("rock")
    M[steep & (wall | coast)] = MATS.index("concrete")
    M[water] = np.where(B[water] > 0.5, MATS.index("sand"), MATS.index("mud"))
    M[water & steep] = MATS.index("concrete")       # bulkhead face below the waterline
    mr, mc = G.tile_slice(ti, tj, margin=33)
    aof = horizon_ao(F["Z"][mr, mc], 33)
    ao = aof[rs.start - mr.start + vy, cs.start - mc.start + vx]
    return {"name": G.tile_name(ti, tj), "ti": ti, "tj": tj, "V": V, "T": T, "M": M, "AO": ao,
            "origin": (x0 + G.TILE / 2.0, y0 + G.TILE / 2.0, 0.0)}


def drawable_parts(mesh) -> list[dict[str, Any]]:
    V, T, M = mesh["V"], mesh["T"], mesh["M"]
    src, N, T2 = split_normals(V, T, M)
    ox, oy, oz = mesh["origin"]
    parts = []
    for mi, name in enumerate(MATS):
        sel = np.nonzero(M == mi)[0]
        if not len(sel):
            continue
        Tm = T2[sel]
        for ch in CW.split_tris(V[src], Tm, CW.GEOM_MAX_TRIS, CW.GEOM_MAX_VERTS):
            used, inv = np.unique(Tm[ch], return_inverse=True)
            pv = V[src[used]] - np.array([ox, oy, oz])
            uv = np.c_[(V[src[used], 0] - (mesh["ti"] * G.TILE)) / CW.UV_TILE_M,
                       -(V[src[used], 1] - (mesh["tj"] * G.TILE)) / CW.UV_TILE_M]
            parts.append({"surface": name, "V": pv, "N": N[used], "UV": uv, "C": mesh["AO"][src[used]],
                          "I": inv.reshape(-1, 3)})
    return parts


def collision_parts(mesh) -> list[dict[str, Any]]:
    V, T, M = mesh["V"], mesh["T"], mesh["M"]
    coll = np.array([MAT_COLLISION[m] for m in MATS])[M]
    parts = []
    # BoundBVH stores vertices as int16 over each child's extent: a 512 m child has a 7.8 mm quantum, so the two
    # sides of a sector border land up to ~1 cm apart. Bucketing triangles into COLL_CELL_M cells first keeps
    # children small (quantum <= 2 mm) and the border polylines within the 5 mm crack tolerance.
    cen = V[T].mean(axis=1)
    key = np.floor(cen[:, 0] / COLL_CELL_M).astype(np.int64) * 100003 + np.floor(cen[:, 1] / COLL_CELL_M).astype(np.int64)
    order = np.argsort(key, kind="stable")
    ks = key[order]
    cut = np.r_[0, np.nonzero(np.diff(ks))[0] + 1, len(ks)]
    for a, b in zip(cut[:-1], cut[1:]):
        grp = order[a:b]
        for ch in CW.split_tris(V, T[grp], CW.COLL_MAX_TRIS, CW.COLL_MAX_VERTS):
            tri = grp[ch]
            used, inv = np.unique(T[tri], return_inverse=True)
            parts.append({"V": V[used], "I": inv.reshape(-1, 3), "M": coll[tri]})
    return parts


# ================================================================================================ XML
SURF_TEX = {m: f"rome_terr_{m}" for m in MATS}


def ydr_xml(name, parts, used):
    # reuse the Phase 0 writer with our surface -> texture table
    saved = (CW.SURFACE_TEXTURE, CW.SPEC_INTENSITY)
    CW.SURFACE_TEXTURE = {**CW.SURFACE_TEXTURE, **SURF_TEX}
    CW.SPEC_INTENSITY = {**CW.SPEC_INTENSITY, **MAT_SPEC}
    try:
        return CW.ydr_xml(name, parts, used)
    finally:
        CW.SURFACE_TEXTURE, CW.SPEC_INTENSITY = saved


def ytyp_xml(archs):
    saved = CW.TXD
    CW.TXD = TXD
    try:
        return CW.ytyp_xml(YTYP, archs)
    finally:
        CW.TXD = saved


def ymap_xml(name, arch, origin):
    x = CW.ymap_xml(name, [arch], origin)
    return x.replace("<name>bx_rpt_phase0</name>", f"<name>{name}</name>").replace(
        "nyc-map phase0_cw_export", "nyc-map phase1_terrain_mesh")


def write_txd(xml_dir: Path, size: int = 512) -> dict[str, Any]:
    saved = (CW.SURFACE_TEXTURE, CW.SURFACE_SOURCE, CW.TXD)
    CW.SURFACE_TEXTURE = {**CW.SURFACE_TEXTURE, **SURF_TEX}
    CW.SURFACE_SOURCE = {**CW.SURFACE_SOURCE, **MAT_SOURCE}
    CW.TXD = TXD
    try:
        return CW.write_texture_dictionary(xml_dir, MATS, size=size)
    finally:
        CW.SURFACE_TEXTURE, CW.SURFACE_SOURCE, CW.TXD = saved


def water_xml(bounds: tuple[float, float, float, float], step: int = G.TILE) -> str:
    """GTA water.xml: one Z = 0 ocean quad per 512 m sector over the whole world bounds."""
    x0, y0, x1, y1 = bounds
    L = ['<?xml version="1.0" encoding="UTF-8"?>', "<WaterData>", " <WaterQuads>"]
    for x in range(int(x0), int(x1), step):
        for y in range(int(y0), int(y1), step):
            L += ["  <Item>", f'   <minX value="{x}" />', f'   <maxX value="{x + step}" />', f'   <minY value="{y}" />',
                  f'   <maxY value="{y + step}" />', '   <Type value="0" />', '   <IsInvisible value="false" />',
                  '   <HasLimitedDepth value="false" />', '   <z value="0.0" />', '   <a1 value="26" />',
                  '   <a2 value="26" />', '   <a3 value="26" />', '   <a4 value="26" />', '   <NoStencil value="false" />',
                  "  </Item>"]
    L += [" </WaterQuads>", " <CalmingQuads />", " <WaveQuads />", "</WaterData>", ""]
    return "\n".join(L)


FXMANIFEST = """fx_version 'cerulean'
game 'gta5'
this_is_a_map 'yes'

-- Project ROME Phase 1 citywide terrain ({target}). Generated by src/gis/phase1_terrain_mesh.py.
-- 512 m sectors rome_terr_x*_y* (ydr + ybn + ymap), shared rome_terrain.ytyp / rome_terrain.ytd, sea level Z = 0.
files {{
  'water.xml',
}}
data_file 'WATER_FILE' 'water.xml'
data_file 'DLC_ITYP_REQUEST' 'stream/rome_terrain.ytyp'
"""


def export_xml(meshes: list[dict[str, Any]], xml_dir: Path, log=print) -> dict[str, Any]:
    xml_dir.mkdir(parents=True, exist_ok=True)
    archs, summ = [], {}
    for m in meshes:
        parts = drawable_parts(m)
        used = [s for s in MATS if any(p["surface"] == s for p in parts)]
        (xml_dir / f"{m['name']}.ydr.xml").write_text(ydr_xml(m["name"], parts, used), encoding="utf-8")
        cparts = collision_parts(m)
        (xml_dir / f"{m['name']}.ybn.xml").write_text(CW.ybn_xml(cparts), encoding="utf-8")
        b = CW.bounds_of([p["V"] for p in parts])
        arch = {"name": m["name"], "bounds": b, "lodDist": LOD_DIST}
        archs.append(arch)
        (xml_dir / f"{m['name']}.ymap.xml").write_text(ymap_xml(m["name"], arch, m["origin"]), encoding="utf-8")
        summ[m["name"]] = {"welded_vertices": int(len(m["V"])), "triangles": int(len(m["T"])),
                           "render_vertices": int(sum(len(p["V"]) for p in parts)), "geometries": len(parts),
                           "max_geometry_tris": int(max(len(p["I"]) for p in parts)),
                           "max_geometry_verts": int(max(len(p["V"]) for p in parts)),
                           "collision_children": len(cparts), "collision_tris": int(sum(len(p["I"]) for p in cparts)),
                           "max_child_tris": int(max(len(p["I"]) for p in cparts)),
                           "max_child_verts": int(max(len(p["V"]) for p in cparts)),
                           "materials": {s: int((m["M"] == i).sum()) for i, s in enumerate(MATS) if (m["M"] == i).any()},
                           "ao_min": round(float(m["AO"].min()), 3)}
        log(f"  {m['name']}: {len(m['T'])} tris, {len(parts)} geoms, {len(cparts)} coll children")
    (xml_dir / f"{YTYP}.ytyp.xml").write_text(ytyp_xml(archs), encoding="utf-8")
    txd = write_txd(xml_dir)
    return {"tiles": summ, "texture_dictionary": txd}
