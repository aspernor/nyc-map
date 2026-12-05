r"""Phase 1: citywide 3D terrain compiler (all 6 landmasses) -> unified 1 m master heightfield in layout space.

Every pass is a general rule applied to the whole world; nothing is keyed to a place, coordinate or probe.

Inputs  D:\nyc-map-build\cache\phase1_terrain\world_geometry.pkl  (pieces = territory polygons + 1:1 offsets,
        zones = Tier A, roads by class, seam lines) and sources.pkl (DEM tiles, footprints, LION, walls).
Output  D:\nyc-map-build\cache\phase1_terrain\master\*.npy + compiler_report.json

Per piece (in its own real frame, sampled straight onto the layout grid: real = layout - offset):
  P0  sample the landmass's primary DEM (NYC TopoBathy 2017 / USGS 3DEP), fall back to the other source.
      Real-water continuation outside the piece is masked and inpainted from the piece's own land (so seam blends
      never pull land toward a river bed), and natural-beach candidates are found from the raw topobathy.
  P2  building-pit inpainting: footprint blocks whose cells sit > 0.6 m under the block's perimeter p25 are
      filled harmonically from the perimeter (blocks touching LION highway/rail trenches or retaining walls are
      left alone).
  P3  bridge-ghost suppression (cells > 1 m above the harmonic surface across LION bridge / highway / elevated
      rail corridors are pulled down to it) and narrow spike / hole removal (grey opening / closing, 5 x 5 m,
      > 1 m, away from retaining walls and trenches).
World (layout):
  P1  seam stitching: partition-of-unity blend of adjacent pieces' real terrain. Per seam pair the half-width
      is clamp(|dZ| / 0.10, 20, 160) m from the smoothed jump along the seam, and the band is shifted into
      whichever side has more Tier-B (filler) room before that piece's Tier-A zone, compressed only when both
      zones crowd the seam.
  P4  coast: water carved to -4..-8 m (a shoaling ramp off natural beaches); land edge = bulkhead with
      +1.2 <= Z <= +1.95 m (lip <= 6 m over -4 m water) except natural beaches, which slope to 0; inland
      Z >= +0.5 m (except beach strips within 15 m of shore). Artificial coast cuts (a piece edge that is real
      inland terrain) get a 4 m shelf and a 1:2 cut batter; natural coasts keep their real bluffs past 12 m.
  P5  corridor grading of the coastal ring, seam avenues and major roads (arterial / expressway / ramp):
      smoothed, grade-limited (<= 10 %) longitudinal profile, level cross-section, 1:2-limited shoulders that
      stop at retaining walls.
  P6  breaklines: retaining walls, coast edges and escarpments (> 35 deg) are exported as a force-split mask so the
      decimator keeps them as full-resolution hard edges.
"""
from __future__ import annotations

import json
import pickle
import time
from pathlib import Path
from typing import Any

import numpy as np

from src.gis import phase1_grid as G
from src.gis import phase1_terrain_sources as S
from src.gis import phase1_waterfront as WFM

CACHE = S.CACHE
MASTER = CACHE / "master"
PIECES = CACHE / "pieces"     # per-piece P0/P2/P3 results, keyed by the piece and the code + constants that made it
AOI = 340.0

# P1
SEAM_GRADE = 0.11
SEAM_HW_MIN, SEAM_HW_MAX = 20.0, 140.0
SEAM_HW_EXT = 220.0          # balanced seam blend bandwidth between narrow (Iter 13) and wide (Iter 14) extremes
SEAM_CUT_GRADE = 0.105       # P1b ramp for seams too large to blend (chamfer overshoot <= 8 % -> < 12 % QA)
SEAM_EASE = 0.2              # eased-linear blend (peak grade 1.25x mean) instead of smoothstep (1.5x)
SEAM_SMOOTH_M = 40.0
# P2
PIT_DEPTH = 0.6
PIT_MIN_CELLS = 4
RING_IN, RING_OUT = 1.0, 4.0
# P3
GHOST_M = 1.0
SPIKE_M = 1.0
SPIKE_R = 2
# P4
WATER_SHALLOW, WATER_DEEP = -4.0, -8.0
BULKHEAD_MIN, BULKHEAD_MAX = 1.2, 1.95
INLAND_MIN = 0.5
SHELF_M = 4.0
NATURAL_BATTER = 0.5         # natural bluffs keep their face; only the first 12 m are dressed at 1:2
NATURAL_BLUFF_KEEP_M = 12.0
BEACH_Z0 = 0.3                # sand at the waterline
BEACH_SLOPE = 1.0 / 15.0
BEACH_SAND_M = 35.0
BANK_SLOPE = 0.10             # higher ground behind the flat waterfront zone: a 1:10 wooded slope. Steeper banks
                              # keep plateaus the layout's coast cuts through, and every road climbing from the
                              # waterfront at <= 9 % then runs in a 30-40 m trench (iteration 7: pits 160 -> 334)
TRANSITION_GRADE = 0.06       # flat waterfront zone -> lower real ground behind it
# P5
ROAD_CLASSES = {"coastal_ring": 9.0, "seam_arterial": 9.0, "expressway": 12.0, "arterial": 7.0, "ramp": 5.0}
ROAD_GRADE = 0.09            # 1 % under the 10 % design grade: road surface |grad| stays < 12 % with cross-fall
ROAD_SMOOTH_M = 30.0
SHOULDER_MIN, SHOULDER_MAX = 3.0, 80.0
SHOULDER_SLOPE = 0.095       # eased drape back to terrain (peak 1.25x = 11.9 % < 12 % seam limit, no trench pits)
WALL_PROTECT_M = 2.0
OVERLAP_PIN_M = 10.0         # pin spacing along side-by-side corridors whose cores overlap or run closely parallel
PARALLEL_GAP_M = 30.0        # pin nearby parallel roads whose core edges are within this gap (verge <= 12 %)
JUNCTION_M = 12              # relax radius around nearest-road switches inside graded cores
JUNCTION_ROUNDS = 12         # pin -> re-grade iterations; crossing and parallel roads converge cleanly
# P6
ESCARP_DEG = 35.0
COMPILER_SLOPE_DEG = 35.0     # chamfer metric overshoots by <= 8.2 % -> <= 37.2 deg true (safe under QA 42 deg + RTIN)
SLOPE_LIMIT_REACH_M = 60      # the cut may extend this far into untouched ground to relieve a compiler cliff
MODIFIED_M = 0.3


def log_default(m):
    print(m, flush=True)


# ================================================================================================ inputs
def load_inputs():
    world = pickle.load(open(CACHE / "world_geometry.pkl", "rb"))
    src = pickle.load(open(CACHE / "sources.pkl", "rb"))
    return world, src


def samplers_from(src) -> dict[str, S.TileSampler]:
    out = {}
    for s_ in ("nyc", "nj"):
        paths = {}
        for key, p in src["tiles"].items():
            a, i, j = key.split("_")
            if a == s_:
                paths[(int(i), int(j))] = Path(p)
        out[s_] = S.TileSampler(s_, paths)
    return out


def piece_windows(p) -> tuple[slice, slice, slice, slice]:
    """Coarse-aligned window: fine (rs, cs) and coarse (crs, ccs) slices covering piece bounds + AOI."""
    x0, y0, x1, y1 = p["geom"].bounds
    c = G.COARSE
    ccs = slice(max(int(np.floor((x0 - AOI - G.X0) / c)), 0), min(int(np.ceil((x1 + AOI - G.X0) / c)) + 1, (G.NX - 1) // c + 1))
    crs = slice(max(int(np.floor((y0 - AOI - G.Y0) / c)), 0), min(int(np.ceil((y1 + AOI - G.Y0) / c)) + 1, (G.NY - 1) // c + 1))
    rs = slice(crs.start * c, (crs.stop - 1) * c + 1)
    cs = slice(ccs.start * c, (ccs.stop - 1) * c + 1)
    return rs, cs, crs, ccs


# ================================================================================================ P0 / P2 / P3
def _translate(g, dx, dy):
    from shapely import affinity
    return affinity.translate(g, dx, dy)


def _piece_key(p) -> str:
    """Hash of everything the per-piece stage depends on: its geometry and offset, the grid, its constants and the
    source of every function it runs (so a code change invalidates the cache, a seam / coast / road change does not)."""
    import hashlib
    import inspect

    h = hashlib.sha1()
    for fn in (piece_windows, sample_piece, pit_pass, ghost_spike_pass, _trench_walls, _lion_in, _translate):
        h.update(inspect.getsource(fn).encode())
    h.update(Path(G.__file__).read_bytes())
    h.update(repr((AOI, PIT_DEPTH, PIT_MIN_CELLS, RING_IN, RING_OUT, GHOST_M, SPIKE_M, SPIKE_R)).encode())
    h.update(p["geom"].wkb)
    h.update(repr((p["lm"], tuple(np.round(np.asarray(p["off"], float), 4)))).encode())
    src_pkl = CACHE / "sources.pkl"
    h.update(repr(src_pkl.stat().st_mtime_ns if src_pkl.is_file() else 0).encode())
    return h.hexdigest()[:16]


def sample_piece(k: int, p: dict, samplers, src, log=log_default) -> dict[str, Any]:
    from shapely.ops import unary_union

    rs, cs, crs, ccs = piece_windows(p)
    xs, ys = G.node_xy(rs, cs)
    X, Y = np.meshgrid(xs.astype(np.float64), ys.astype(np.float64))
    ox, oy = p["off"]
    rx, ry = X - ox, Y - oy
    prim = "nyc" if p["lm"] in S.NYC_LANDMASSES else "nj"
    qm = S.QuadMap(S.utm_to_sp, (rx.min() - 5, ry.min() - 5, rx.max() + 5, ry.max() + 5), n=17)

    def get(s_):
        if s_ == "nyc":
            sx, sy = qm(rx.ravel(), ry.ravel())
            return samplers["nyc"](sx, sy).reshape(X.shape)
        return samplers["nj"](rx.ravel(), ry.ravel()).reshape(X.shape)

    z = get(prim)
    miss = ~np.isfinite(z)
    fb = 0
    if miss.any():
        z2 = get("nj" if prim == "nyc" else "nyc")
        use = miss & np.isfinite(z2)
        z[use] = z2[use]
        fb = int(use.sum())
    raw = z.copy()

    # real land in this crop (all components) and the components connected to the piece
    real = _translate(p["geom"], -ox, -oy)
    land_real = src["land_real"]
    from shapely.geometry import box as sbox
    crop_real = sbox(rx.min(), ry.min(), rx.max(), ry.max())
    lr = land_real.intersection(crop_real)
    parts = list(getattr(lr, "geoms", [lr]))
    conn = unary_union([g for g in parts if g.intersects(real.buffer(1.0))] + [real])
    land_any = G.rasterize([(_translate(lr, ox, oy), 1)], rs, cs, dtype=np.uint8) > 0
    valid = G.rasterize([(_translate(conn, ox, oy), 1)], rs, cs, dtype=np.uint8) > 0
    inpiece = G.rasterize([(p["geom"], 1)], rs, cs, dtype=np.uint8) > 0

    # natural-beach candidates from the raw topobathy (real shoreline, low and gently shoaling)
    water_real = ~land_any
    d_rw = G.edt(water_real, 16)
    zl = np.where(land_any & np.isfinite(raw), raw, -1e9).astype(np.float32)
    zw = np.where(water_real & np.isfinite(raw), raw, 1e9).astype(np.float32)
    beach = (land_any & (d_rw <= 3) & np.isfinite(raw) & (raw <= 2.0)
             & (G.window_max(zl, 15) <= 3.0) & (G.window_min(zw, 15) >= -2.5))

    # land-ify: real water (and unrelated land across water) outside the piece -> inpaint from the piece's land
    hole = ~(valid | inpiece) | ~np.isfinite(z)
    n_hole = int(hole.sum())
    z = G.harmonic_fill(z, hole, iters=120, search=AOI + 200)
    rec = {"k": k, "lm": p["lm"], "rs": rs, "cs": cs, "crs": crs, "ccs": ccs, "source": prim,
           "fallback_cells": fb, "landified_cells": n_hole, "inpiece": inpiece}

    # ---------------------------------------------------------------- P2 pits
    z, st2 = pit_pass(z, k, p, src, rs, cs)
    rec["pits"] = st2
    # ---------------------------------------------------------------- P3 ghosts + spikes
    z, st3 = ghost_spike_pass(z, k, p, src, rs, cs)
    rec["ghosts_spikes"] = st3
    rec["Z"] = z.astype(np.float32)
    rec["beach"] = beach
    rec["d_real_water"] = d_rw.astype(np.float32)
    return rec


def _lion_in(src, real_box):
    out = []
    for f in src["lion"]:
        if f["geom"].intersects(real_box):
            out.append(f)
    return out


def _trench_walls(k, p, src, rs, cs):
    """Layout-frame exclusion geometry for this crop: LION highway/ramp/rail corridors (possible trenches) and
    retaining walls."""
    from shapely.geometry import box as sbox
    from shapely.ops import unary_union

    ox, oy = p["off"]
    xs, ys = G.node_xy(rs, cs)
    rb = sbox(xs[0] - ox, ys[0] - oy, xs[-1] - ox, ys[-1] - oy)
    lion = _lion_in(src, rb)
    tr = [f["geom"].buffer(15.0) for f in lion if f["rw_type"] in ("2", "9") or f["layer"] == "lion_rail"]
    walls = [w for w in src["walls"] if w.intersects(rb)]
    trench = _translate(unary_union(tr), ox, oy) if tr else None
    wall = _translate(unary_union([w.buffer(3.0) for w in walls]), ox, oy) if walls else None
    return lion, walls, trench, wall


def pit_pass(z, k, p, src, rs, cs):
    from shapely import STRtree
    from shapely.ops import unary_union

    ox, oy = p["off"]
    polys = src["footprints"].get(k, {}).get("polys", [])
    st = {"footprints": len(polys), "blocks": 0, "excluded_trench_or_wall": 0, "pit_blocks": 0, "filled_cells": 0,
          "max_pit_depth_m": 0.0}
    if not polys:
        return z, st
    blocks = unary_union([_translate(g, ox, oy).buffer(0.3) for g in polys])
    blocks = [b for b in getattr(blocks, "geoms", [blocks]) if b.area > 4.0]
    _lion, _walls, trench, wall = _trench_walls(k, p, src, rs, cs)
    excl = [g for g in (trench, wall) if g is not None]
    keep = []
    if excl:
        tree = STRtree(excl)
        for b in blocks:
            hit = tree.query(b, predicate="intersects")
            if len(hit):
                st["excluded_trench_or_wall"] += 1
            else:
                keep.append(b)
    else:
        keep = blocks
    st["blocks"] = len(blocks)
    if not keep:
        return z, st
    lab = G.rasterize([(b, i + 1) for i, b in enumerate(keep)], rs, cs)
    ring = G.rasterize([(b.buffer(RING_OUT).difference(b.buffer(RING_IN)), i + 1) for i, b in enumerate(keep)], rs, cs)
    ring[lab > 0] = 0
    n = len(keep) + 1
    rm = (ring > 0) & np.isfinite(z)
    rl, rv = ring[rm], z[rm]
    order = np.lexsort((rv, rl))
    rl, rv = rl[order], rv[order]
    cnt = np.bincount(rl, minlength=n)
    start = np.concatenate([[0], np.cumsum(cnt)[:-1]])
    p25 = np.full(n, np.nan, np.float32)
    has = cnt > 0
    p25[has] = rv[start[has] + np.floor(0.25 * (cnt[has] - 1)).astype(int)]
    thr = p25 - PIT_DEPTH
    inside = lab > 0
    deep = np.zeros_like(inside)
    deep[inside] = z[inside] < thr[lab[inside]]
    pc = np.bincount(lab[deep], minlength=n)
    pit_ids = np.nonzero(pc >= PIT_MIN_CELLS)[0]
    pit_ids = pit_ids[pit_ids > 0]
    st["pit_blocks"] = int(len(pit_ids))
    if not len(pit_ids):
        return z, st
    isp = np.zeros(n, bool)
    isp[pit_ids] = True
    fm = isp[lab] & inside
    depth = np.where(fm, thr[lab] + PIT_DEPTH - z, 0)
    st["max_pit_depth_m"] = round(float(np.nanmax(depth)), 2)
    fm = G.window_max(fm.astype(np.uint8), 1) > 0
    st["filled_cells"] = int(fm.sum())
    z = G.harmonic_fill(z, fm, iters=300)
    return z, st


def ghost_spike_pass(z, k, p, src, rs, cs):
    ox, oy = p["off"]
    lion, walls, trench, wall = _trench_walls(k, p, src, rs, cs)
    st = {"corridors": 0, "ghost_cells": 0, "spike_cells": 0, "hole_cells": 0}
    cor = []
    for f in lion:
        elevated = f["rw_type"] in ("2", "3") or (f["layer"] == "lion_rail" and f["feature"] == "8")
        if not elevated:
            continue
        try:
            wm = float(f["width_ft"] or 0) * 0.3048
        except (TypeError, ValueError):
            wm = 0.0
        hw = max(wm / 2.0, 5.0) + 2.0
        cor.append((_translate(f["geom"].buffer(hw), ox, oy), 1))
    near_wall = (G.rasterize([(wall, 1)], rs, cs, dtype=np.uint8) > 0) if wall is not None else np.zeros(z.shape, bool)
    in_trench = (G.rasterize([(trench, 1)], rs, cs, dtype=np.uint8) > 0) if trench is not None else np.zeros(z.shape, bool)
    if cor:
        C = G.rasterize(cor, rs, cs, dtype=np.uint8) > 0
        st["corridors"] = len(cor)
        if C.any():
            zh = G.harmonic_fill(z, C, iters=300)
            ghost = C & (z - zh > GHOST_M)
            if ghost.any():
                near = G.window_max(ghost.astype(np.uint8), 10) > 0
                fix = C & near & (z - zh > 0.3) & ~near_wall
                st["ghost_cells"] = int(fix.sum())
                z = np.where(fix, zh, z).astype(np.float32)
    op = G.window_max(G.window_min(z, SPIKE_R), SPIKE_R)
    sp = (z - op > SPIKE_M) & ~near_wall
    st["spike_cells"] = int(sp.sum())
    z = np.where(sp, op, z).astype(np.float32)
    cl = G.window_min(G.window_max(z, SPIKE_R), SPIKE_R)
    ho = (z - cl < -SPIKE_M) & ~near_wall & ~in_trench
    st["hole_cells"] = int(ho.sum())
    z = np.where(ho, cl, z).astype(np.float32)
    return z, st


# ================================================================================================ P1 seams
def adjacency(pieces) -> dict[tuple[int, int], Any]:
    from shapely import STRtree
    from shapely.ops import linemerge

    geoms = [p["geom"] for p in pieces]
    tree = STRtree(geoms)
    out = {}
    for i, g in enumerate(geoms):
        for j in tree.query(g.buffer(2.0), predicate="intersects"):
            j = int(j)
            if j <= i:
                continue
            sh = g.boundary.intersection(geoms[j].buffer(1.5))
            if sh.is_empty or sh.length < 8.0:
                continue
            try:
                sh = linemerge(sh) if sh.geom_type == "MultiLineString" else sh
            except Exception:  # noqa: BLE001
                pass
            out[(i, j)] = sh
    return out


def _crop_value(rec, x, y):
    r = np.round(y - G.Y0).astype(int) - rec["rs"].start
    c = np.round(x - G.X0).astype(int) - rec["cs"].start
    ok = (r >= 0) & (c >= 0) & (r < rec["Z"].shape[0]) & (c < rec["Z"].shape[1])
    v = np.full(len(x), np.nan, np.float32)
    v[ok] = rec["Z"][r[ok], c[ok]]
    return v


def seam_weights(pieces, recs, zones_by_piece, adj, log=log_default) -> tuple[dict[int, np.ndarray], list[dict]]:
    """Coarse partition-of-unity weights W_i (piece coarse window) = prod over adjacent j of w_ij."""
    import shapely
    from shapely import STRtree

    c = G.COARSE
    cap = int(np.ceil((AOI + 80) / c))
    sd, zd = {}, {}
    for k, p in enumerate(pieces):
        r = recs[k]
        m = G.rasterize([(p["geom"], 1)], r["crs"], r["ccs"], step=c, dtype=np.uint8) > 0
        din = G.edt(~m, cap)
        dout = G.edt(m, cap)
        sd[k] = (np.where(m, din * c - c / 2, -(dout * c - c / 2))).astype(np.float32)
        zs = zones_by_piece.get(k, [])
        if zs:
            zm = G.rasterize([(z_, 1) for z_ in zs], r["crs"], r["ccs"], step=c, dtype=np.uint8) > 0
            zd[k] = (G.edt(zm, cap) * c).astype(np.float32)
        else:
            zd[k] = np.full(m.shape, cap * c, np.float32)
    W = {k: np.ones_like(sd[k]) for k in sd}
    seam_log = []
    for (i, j), line in adj.items():
        ri, rj = recs[i], recs[j]
        crs = slice(max(ri["crs"].start, rj["crs"].start), min(ri["crs"].stop, rj["crs"].stop))
        ccs = slice(max(ri["ccs"].start, rj["ccs"].start), min(ri["ccs"].stop, rj["ccs"].stop))
        if crs.stop <= crs.start or ccs.stop <= ccs.start:
            continue

        def sub(a, r):
            return a[crs.start - r["crs"].start: crs.stop - r["crs"].start, ccs.start - r["ccs"].start: ccs.stop - r["ccs"].start]

        sdi, sdj, zdi, zdj = sub(sd[i], ri), sub(sd[j], rj), sub(zd[i], ri), sub(zd[j], rj)
        t = 0.5 * (sdi - sdj)
        # jump and Tier-A room along the seam, smoothed along each seam polyline
        def _zd_at(arr, rec, x, y):
            rr = np.clip(np.round((y - G.Y0) / c).astype(int) - rec["crs"].start, 0, arr.shape[0] - 1)
            cc_ = np.clip(np.round((x - G.X0) / c).astype(int) - rec["ccs"].start, 0, arr.shape[1] - 1)
            return arr[rr, cc_]

        pts, dz, rmi, rmj = [], [], [], []
        for ln in getattr(line, "geoms", [line]):
            if ln.geom_type != "LineString" or ln.length < 2:
                continue
            d = np.arange(0.0, ln.length + 1e-6, float(c))
            P = shapely.get_coordinates(shapely.line_interpolate_point(ln, d))
            a = _crop_value(ri, P[:, 0], P[:, 1])
            b = _crop_value(rj, P[:, 0], P[:, 1])
            v = b - a
            v = np.where(np.isfinite(v), v, 0.0)
            ri_s = _zd_at(zd[i], ri, P[:, 0], P[:, 1])
            rj_s = _zd_at(zd[j], rj, P[:, 0], P[:, 1])
            kw = max(1, int(SEAM_SMOOTH_M / c / 2))
            ker = np.ones(2 * kw + 1) / (2 * kw + 1)
            vs = np.convolve(np.pad(v, kw, mode="edge"), ker, mode="valid")
            ri_s = np.convolve(np.pad(ri_s, kw, mode="edge"), ker, mode="valid")
            rj_s = np.convolve(np.pad(rj_s, kw, mode="edge"), ker, mode="valid")
            pts.append(P)
            dz.append(vs)
            rmi.append(ri_s)
            rmj.append(rj_s)
        if not pts:
            continue
        P = np.concatenate(pts)
        dz = np.concatenate(dz)
        room_i_s = np.concatenate(rmi)
        room_j_s = np.concatenate(rmj)
        hs = np.clip(np.abs(dz) / SEAM_GRADE, SEAM_HW_MIN, SEAM_HW_MAX)
        # the eased ramp peaks at 1.25x the mean grade; keep total half-width bounded by SEAM_HW_EXT
        need = 1.0 / (1.0 - SEAM_EASE) * np.abs(dz) / (2 * 0.115)
        hs = np.where(need > SEAM_HW_MAX, np.minimum(need, SEAM_HW_EXT), hs)
        if float(np.median(need)) > SEAM_HW_EXT:
            # relief too large to blend (a blend would raise the low piece by up to half the jump and the coast
            # would then carve that fill into terraces): leave unblended in compose() (no coarse-grid smear onto
            # the low piece), and P1b grades the HIGH side down to a SEAM_CUT_GRADE ramp from the real low side
            seam_log.append({"pair": [i, j], "lm": [pieces[i]["lm"], pieces[j]["lm"]], "seam_m": round(line.length, 1),
                             "jump_abs_median_m": round(float(np.median(np.abs(dz))), 2),
                             "jump_abs_max_m": round(float(np.max(np.abs(dz))), 2), "mode": "cut_high_side"})
            continue
        # compute (h2, cc) continuously along the seam polyline so wij is strictly monotonic in t and never teleports:
        # bias the blend center onto the higher piece (dz > 0 -> j is higher -> t < 0) so pinched low basins stay open
        h_grade_s = np.clip(need, SEAM_HW_MIN / 2, SEAM_HW_EXT)
        avail_s = room_i_s + room_j_s
        h2_s = np.clip(0.5 * avail_s, h_grade_s, hs)
        mid_s = 0.5 * (room_i_s - room_j_s)
        slack_s = np.maximum(0.0, 0.5 * avail_s - h2_s)
        intr_s = np.maximum(0.0, h2_s - 0.5 * avail_s)
        c_pref_s = -0.45 * h2_s * np.tanh(dz / 4.0)
        span_s = slack_s + 0.5 * intr_s
        cc_s = np.clip(c_pref_s, mid_s - span_s, mid_s + span_s)
        h2_s = np.minimum(h2_s, np.maximum(AOI - 20.0 - np.abs(cc_s), SEAM_HW_MIN / 2))
        fits_s = avail_s >= 2.0 * hs
        cy, cx = np.mgrid[crs, ccs]
        Xc = (G.X0 + cx * c).ravel().astype(float)
        Yc = (G.Y0 + cy * c).ravel().astype(float)
        near = np.abs(t.ravel()) <= (2 * SEAM_HW_EXT + 20)
        h2 = np.full(t.size, SEAM_HW_MIN, np.float32)
        cc = np.zeros(t.size, np.float32)
        if near.any():
            tree = STRtree(shapely.points(P))
            q = shapely.points(np.c_[Xc[near], Yc[near]])
            idx = tree.query_nearest(q)
            nn = np.full(near.sum(), 0, int)
            nn[idx[0]] = idx[1]
            h2[near] = h2_s[nn]
            cc[near] = cc_s[nn]
        h2 = h2.reshape(t.shape)
        cc = cc.reshape(t.shape)
        ones = np.ones_like(h2)
        h2, _ = G.masked_mean(h2, ones, 5)
        cc, _ = G.masked_mean(cc, ones, 5)
        # never blend past the sampled AOI of either piece (partition of unity must stay inside both windows)
        h2 = np.minimum(h2, np.maximum(AOI - 20.0 - np.abs(cc), SEAM_HW_MIN / 2))
        wij = G.ease_ramp((t - cc + h2) / (2 * h2), SEAM_EASE).astype(np.float32)
        sub(W[i], ri)[...] *= wij
        sub(W[j], rj)[...] *= (1.0 - wij)
        seam_log.append({"pair": [i, j], "lm": [pieces[i]["lm"], pieces[j]["lm"]], "seam_m": round(line.length, 1),
                         "jump_abs_median_m": round(float(np.median(np.abs(dz))), 2),
                         "jump_abs_max_m": round(float(np.max(np.abs(dz))), 2),
                         "half_width_median_m": round(float(np.median(hs)), 1),
                         "half_width_max_m": round(float(np.max(hs)), 1),
                         "band_compressed_fraction": round(float((~fits_s).mean()), 3),
                         "band_shift_median_m": round(float(np.median(np.abs(cc_s))), 1)})
    log(f"  P1 seams: {len(seam_log)} adjacent pairs")
    return W, seam_log


def _extrapolate_halo(Z: np.ndarray, inpiece: np.ndarray) -> np.ndarray:
    """Fast harmonic extrapolation of Z into ~inpiece: solve Laplace on the 4 m coarse grid (16x fewer cells,
    64x faster than 1 m GDAL FillNodata), upsample, then run 8 fine Jacobi passes so the polygon boundary matches."""
    hole = ~inpiece
    if not hole.any() or not inpiece.any():
        return Z
    c = G.COARSE
    H, W = Z.shape
    hc, wc = -(-H // c), -(-W // c)
    pz = np.zeros((hc * c, wc * c), np.float64)
    pm = np.zeros((hc * c, wc * c), np.float64)
    ok = inpiece & np.isfinite(Z)
    pz[:H, :W] = np.where(ok, Z, 0.0)
    pm[:H, :W] = ok
    sz = pz.reshape(hc, c, wc, c).sum(axis=(1, 3))
    sm = pm.reshape(hc, c, wc, c).sum(axis=(1, 3))
    has = sm > 0
    zc = np.where(has, sz / np.maximum(sm, 1e-9), np.nan).astype(np.float32)
    zc = G.harmonic_fill(zc, ~has, iters=120, search=float(int(AOI // c) + 60))
    zup = G.upsample(zc, H, W, c)
    out = np.where(ok, Z, np.where(np.isfinite(zup), zup, Z)).astype(np.float32)
    for _ in range(8):
        p = np.pad(out, 1, mode="edge")
        avg = 0.25 * (p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:])
        out = np.where(hole, avg, out).astype(np.float32)
    return out


# ================================================================================================ compose
def compose(pieces, recs, W, adj, cut_pairs=(), log=log_default):
    n = len(pieces)
    cut = {tuple(sorted((int(a), int(b)))) for a, b in cut_pairs}
    A = np.eye(n + 1, dtype=bool)          # index 0 = water
    for (i, j) in adj:
        if tuple(sorted((i, j))) not in cut:
            A[i + 1, j + 1] = A[j + 1, i + 1] = True
    Z = np.full((G.NY, G.NX), np.nan, np.float32)
    Zsrc = np.full((G.NY, G.NX), np.nan, np.float32)
    owner = np.zeros((G.NY, G.NX), np.int8)
    beach = np.zeros((G.NY, G.NX), bool)
    natural = np.zeros((G.NY, G.NX), bool)
    Wf = {}
    Zext = {}
    for k in range(n):
        r = recs[k]
        H, Wd = r["Z"].shape
        Wf[k] = G.upsample_nodes(W[k], H, Wd, G.COARSE)
        # extrapolate each piece's out-of-polygon halo harmonically from its own boundary so compressed-out
        # real terrain outside the piece never injects phantom cliffs or valleys across seam blends
        if A[k + 1].sum() > 1 and "inpiece" in r:
            Zext[k] = _extrapolate_halo(r["Z"], r["inpiece"])
        else:
            Zext[k] = r["Z"]
    for ti in G.TI:
        for tj in G.TJ:
            rs, cs = G.tile_slice(ti, tj)
            own = G.rasterize([(p["geom"], k + 1) for k, p in enumerate(pieces)
                               if p["geom"].intersects(_tile_box(ti, tj))], rs, cs, dtype=np.int16)
            owner[rs, cs] = own.astype(np.int8)
    # close <= 4 m polygon-edge rasterization slivers between adjacent pieces so they never become inland water pits
    land0 = owner > 0
    closed = G.window_min(G.window_max(land0.astype(np.uint8), 2), 2) > 0
    max_o = G.window_max(owner.astype(np.int16), 2)
    min_o = G.window_min(np.where(land0, owner.astype(np.int16), 32000), 2)
    sliver = closed & (~land0) & (max_o > 0) & (min_o < 32000) & (max_o != min_o)
    if sliver.any():
        owner[sliver] = max_o[sliver].astype(np.int8)
        log(f"  closed {int(sliver.sum())} inter-piece seam sliver nodes")
    del land0, closed, max_o, min_o, sliver
    for ti in G.TI:
        for tj in G.TJ:
            rs, cs = G.tile_slice(ti, tj)
            own = owner[rs, cs].astype(np.int16)
            if not (own > 0).any():
                continue
            num = np.zeros(own.shape, np.float64)
            den = np.zeros(own.shape, np.float64)
            zs = np.full(own.shape, np.nan, np.float32)
            for k in range(n):
                r = recs[k]
                ir = slice(max(rs.start, r["rs"].start), min(rs.stop, r["rs"].stop))
                ic = slice(max(cs.start, r["cs"].start), min(cs.stop, r["cs"].stop))
                if ir.stop <= ir.start or ic.stop <= ic.start:
                    continue
                a = (slice(ir.start - rs.start, ir.stop - rs.start), slice(ic.start - cs.start, ic.stop - cs.start))
                b = (slice(ir.start - r["rs"].start, ir.stop - r["rs"].start), slice(ic.start - r["cs"].start, ic.stop - r["cs"].start))
                o = own[a]
                use = A[o, k + 1] & (o > 0)
                w = np.where(use, Wf[k][b], 0.0)
                zk = Zext[k][b]
                num[a] += w * zk
                den[a] += w
                mine = o == k + 1
                zs[a][mine] = zk[mine]
                beach[rs, cs][a][mine] = r["beach"][b][mine]
                natural[rs, cs][a][mine] = (r["d_real_water"][b] <= 10)[mine]
            land = own > 0
            z = np.where(den > 1e-6, num / np.maximum(den, 1e-12), zs).astype(np.float32)
            Z[rs, cs] = np.where(land, z, np.nan)
            Zsrc[rs, cs] = np.where(land, zs, np.nan)
    log(f"  composed master: land nodes {int((owner > 0).sum())}")
    return Z, Zsrc, owner, beach, natural


def _tile_box(ti, tj):
    from shapely.geometry import box
    return box(ti * G.TILE - 1, tj * G.TILE - 1, (ti + 1) * G.TILE + 1, (tj + 1) * G.TILE + 1)


# ================================================================================================ P4 coast
def coast_fields(owner, beach, natural, Z, log=log_default):
    import hashlib
    import inspect

    land = owner > 0
    use_cache = (owner.shape == (G.NY, G.NX))
    cached = False
    if use_cache:
        key_h = hashlib.sha1()
        for arr in (owner, beach, natural):
            key_h.update(np.ascontiguousarray(arr).view(np.uint8))
        key_h.update(inspect.getsource(spread).encode("utf-8"))
        key_h.update(b"coast_geom_v1")
        key = key_h.hexdigest()
        cpath = CACHE / "coast_geom_cache.npz"
        kpath = CACHE / "coast_geom_cache.key"
        if cpath.is_file() and kpath.is_file() and kpath.read_text(encoding="utf-8").strip() == key:
            with np.load(cpath) as cg:
                d_in = cg["d_in"]
                d_out = cg["d_out"]
                edge = cg["edge"]
                B = cg["B"]
                N = cg["N"]
            cached = True
    if not cached:
        d_in = G.distance_m(~land, 400.0)       # land node -> nearest water node
        d_out = G.distance_m(land, 400.0)       # water node -> nearest land node
        d_in[~land] = 0
        d_out[land] = 0
        edge = land & (d_in <= 1.5)
        # beach + natural fractions along the shore (25 m windows), on the shared edge set
        bf, wb = G.masked_mean(np.where(edge & beach, 1.0, 0.0), edge, 25)
        nf, _ = G.masked_mean(np.where(edge & natural, 1.0, 0.0), edge, 25)
        near = wb > 0
        B = np.where(near, G.smoothstep((bf - 0.3) / 0.4), 0.0).astype(np.float32)
        N = np.where(near, G.smoothstep((nf - 0.3) / 0.4), 0.0).astype(np.float32)
        # spread the shore-edge fields over land and water (40 m smooth near the shore, 400 m coarse beyond) so every
        # node is governed by the shore it faces
        B = spread(B, edge)
        N = spread(N, edge)
        if use_cache:
            CACHE.mkdir(parents=True, exist_ok=True)
            np.savez(cpath, d_in=d_in, d_out=d_out, edge=edge, B=B, N=N)
            kpath.write_text(key, encoding="utf-8")
    he, _w = G.masked_mean(np.where(edge, Z, 0.0), edge & np.isfinite(Z), 20)
    he = np.clip(np.where(np.isfinite(he), he, BULKHEAD_MIN), BULKHEAD_MIN, BULKHEAD_MAX)
    h_edge = np.clip(spread(he, edge, default=BULKHEAD_MIN), BULKHEAD_MIN, BULKHEAD_MAX).astype(np.float32)
    log(f"  P4 coast fields{' (cached)' if cached else ''}: edge nodes {int(edge.sum())}, beach-influenced {int((B > 0.5).sum())}, "
        f"natural-edge fraction {float(N[edge].mean()):.2f}")
    return {"d_in": d_in, "d_out": d_out, "edge": edge, "B": B, "N": N, "h_edge": h_edge}


def spread(val, mask, *, r_near: int = 40, r_far: int = 400, default: float = 0.0) -> np.ndarray:
    """Smooth nearest-shore extension of val over mask on the coarse grid: every node takes the value of the shore
    it faces (Voronoi EDT up to r_far), smoothed with two box passes over r_near so waterfront type transitions
    (esplanade / port / beach) are C1-continuous with no step discontinuity at r_near."""
    c = G.COARSE
    H, W = val.shape
    hc, wc = -(-H // c), -(-W // c)
    pv = np.zeros((hc * c, wc * c), np.float64)
    pm = np.zeros((hc * c, wc * c), np.float64)
    pv[:H, :W] = np.where(mask, val, 0.0)
    pm[:H, :W] = mask
    sv = pv.reshape(hc, c, wc, c).sum(axis=(1, 3))
    sm = pm.reshape(hc, c, wc, c).sum(axis=(1, 3))
    has = sm > 0
    if not has.any():
        return np.full((H, W), default, np.float32)
    vc = np.where(has, sv / np.maximum(sm, 1e-9), default).astype(np.float32)
    cap_c = max(1, int(np.ceil(r_far / c)))
    _d, br, bc = G.edt(has, cap_c, feature=True)
    ok = br >= 0
    vor = np.where(ok, vc[np.maximum(br, 0), np.maximum(bc, 0)], default).astype(np.float32)
    r_sm = max(1, int(round(r_near / c / 2)))
    ones = np.ones(vor.shape, bool)
    for _ in range(2):
        vor, _ = G.masked_mean(vor, ones, r_sm)
    return G.upsample(vor, H, W, c)


def _softmin(a, b, k=0.3):
    m = np.minimum(a, b)
    return (m - k * np.log1p(np.exp(-np.abs(a - b) / k))).astype(np.float32)


def coast_limits(cf, Z=None):
    """(U, L): the coast's ceiling and floor for every land node, from the typed waterfront fields
    (phase1_waterfront.edge_fields: quay height hq, flat zone width, beach weight B) - or, without them, a
    bulkhead at h_edge with a SHELF_M flat zone.

      artificial  flat at hq out to the flat zone (band + road zone), then a 1:10 wooded slope (BANK_SLOPE) - real
                  ground below it is kept, higher ground is cut to the slope; the floor holds the flat zone at hq
                  and lets lower ground behind it fall back at TRANSITION_GRADE
      beach       sand from BEACH_Z0 at 1:15 (graded exactly) up to the boardwalk at hq, then as artificial
      natural     the first NATURAL_BLUFF_KEEP_M dressed at 1:2 from hq, the real face kept beyond

    The three are combined as OUTCOMES (blend of what each would leave), never as a weighted mean of ceilings - an
    unbounded natural ceiling at 1 % weight would switch the cut off for whole plateaus. Without Z, natural nodes
    fall back to the artificial ceiling (used for the road-profile ceiling)."""
    d_in, B, N = cf["d_in"], cf["B"], cf["N"]
    if "w_port" in cf:
        N = (N * (1.0 - cf["w_port"])).astype(np.float32)
    hq = cf["hq"] if "hq" in cf else cf["h_edge"]
    flat = cf["flat"] if "flat" in cf else np.float32(SHELF_M)
    x = np.maximum(0.0, d_in - flat)
    u_art = (hq + BANK_SLOPE * x).astype(np.float32)
    L_art = np.where(d_in <= flat, hq, np.maximum(INLAND_MIN, hq - TRANSITION_GRADE * x)).astype(np.float32)
    sand_raw = BEACH_Z0 + BEACH_SLOPE * d_in
    sand = np.minimum(sand_raw, hq)
    on_sand = sand_raw < hq
    u_beach = np.where(on_sand, sand, u_art)
    L_beach = np.where(on_sand, sand, L_art)
    e = np.maximum(0.0, d_in - SHELF_M)
    dress = hq + NATURAL_BATTER * np.minimum(e, NATURAL_BLUFF_KEEP_M - SHELF_M)
    u_nat = u_art if Z is None else np.where(d_in <= NATURAL_BLUFF_KEEP_M, dress, np.maximum(Z, dress))
    L_nat = np.where(d_in <= SHELF_M, hq, np.maximum(INLAND_MIN, hq - 0.05 * e))
    U = ((1 - B) * ((1 - N) * u_art + N * u_nat) + B * u_beach).astype(np.float32)
    L = ((1 - B) * ((1 - N) * L_art + N * L_nat) + B * L_beach).astype(np.float32)
    return U, np.minimum(L, U)


def coast_pass(Z, owner, cf, *, water_only: bool = False, floor_only=None):
    """Water: carved bathymetry from the typed edge water (deep quay berths at ports, shallow elsewhere, a shoaling
    ramp off beaches). Land: soft-min to the ceiling U, then the floor L.
    floor_only: nodes (graded road cores) that only get the floor L - their profiles already sit under U."""
    land = owner > 0
    d_out, B = cf["d_out"], cf["B"]
    ew = cf["edge_water"] if "edge_water" in cf else np.float32(WATER_SHALLOW)
    deep = np.minimum(WATER_DEEP, ew)
    zb = ew + (deep - ew) * G.smoothstep(d_out / 60.0)
    zbeach = -np.minimum(4.0, 0.12 * d_out) + (WATER_DEEP - WATER_SHALLOW) * G.smoothstep((d_out - 35.0) / 60.0)
    zw = ((1 - B) * zb + B * zbeach).astype(np.float32)
    Z = np.where(land, Z, zw).astype(np.float32)
    if water_only:
        return Z
    U, L = coast_limits(cf, np.where(land, Z, 0.0))
    zl = np.maximum(_softmin(Z, U), L).astype(np.float32)
    if floor_only is not None:
        zl = np.where(floor_only, np.maximum(Z, L), zl).astype(np.float32)
    return np.where(land, zl, Z).astype(np.float32)


# ================================================================================================ P5 corridors
def road_lines(world) -> list[tuple[str, Any]]:
    from shapely.geometry import MultiLineString
    from shapely.ops import linemerge

    out = []
    seen = set()
    for cls in ROAD_CLASSES:
        lines = []
        for g in world["roads"].get(cls, []):
            key = tuple(np.round(np.asarray(g.coords), 1).ravel().tolist())
            if key in seen:
                continue
            seen.add(key)
            lines.append(g)
        if not lines:
            continue
        m = linemerge(MultiLineString(lines))
        for g in getattr(m, "geoms", [m]):
            if g.length >= 6.0:
                out.append((cls, g))
    return out


def _bilinear(Z, x, y):
    fx, fy = x - G.X0, y - G.Y0
    c0 = np.clip(np.floor(fx).astype(int), 0, G.NX - 2)
    r0 = np.clip(np.floor(fy).astype(int), 0, G.NY - 2)
    tx, ty = fx - c0, fy - r0
    return (Z[r0, c0] * (1 - tx) * (1 - ty) + Z[r0, c0 + 1] * tx * (1 - ty) + Z[r0 + 1, c0] * (1 - tx) * ty
            + Z[r0 + 1, c0 + 1] * tx * ty)


def road_profiles(Z, owner, lines, ceil=None, pins=None):
    """Centreline profiles: 30 m smoothing, +-10 % grade clamp, then (if ceil is given) held under the coast
    ceiling across the whole core width and re-limited by the lower Lipschitz envelope (cut-only), so the coast
    never has to re-cut a graded road."""
    import shapely

    profs = []
    for cls, g in lines:
        n = max(2, int(np.ceil(g.length / 2.0)) + 1)
        s = np.linspace(0, g.length, n)
        P = shapely.get_coordinates(shapely.line_interpolate_point(g, s))
        z = _bilinear(Z, P[:, 0], P[:, 1]).astype(np.float64)
        r = np.clip(np.round(P[:, 1] - G.Y0).astype(int), 0, G.NY - 1)
        c = np.clip(np.round(P[:, 0] - G.X0).astype(int), 0, G.NX - 1)
        on = (owner[r, c] > 0) & np.isfinite(z)
        if on.sum() < 2:
            profs.append(None)
            continue
        z = np.interp(s, s[on], z[on])
        ds = s[1] - s[0] if n > 1 else 1.0
        kw = max(1, int(ROAD_SMOOTH_M / ds / 2))
        ker = np.ones(2 * kw + 1) / (2 * kw + 1)
        z = np.convolve(np.pad(z, kw, mode="edge"), ker, mode="valid")
        lim = ROAD_GRADE * ds
        for i in range(1, n):
            z[i] = min(max(z[i], z[i - 1] - lim), z[i - 1] + lim)
        for i in range(n - 2, -1, -1):
            z[i] = min(max(z[i], z[i + 1] - lim), z[i + 1] + lim)
        if pins is not None and pins.get(len(profs)):
            # junction pins: hard heights (s, z) or band bounds (s, z_lo, z_hi); every pin bounds the profile by a
            # +-lim cone so the grade limit holds through it
            raw = pins[len(profs)]
            sp = np.array([p_[0] for p_ in raw])
            zlo = np.array([p_[1] for p_ in raw])
            zhi = np.array([p_[2] if len(p_) > 2 else p_[1] for p_ in raw])
            D = np.abs(s[:, None] - sp[None, :]) * ROAD_GRADE
            lo = (zlo[None, :] - D).max(1)
            hi = (zhi[None, :] + D).min(1)
            z = np.where(lo <= hi, np.clip(z, lo, hi), 0.5 * (lo + hi))
        if ceil is not None:
            w = ROAD_CLASSES[cls]
            Q = shapely.get_coordinates(shapely.line_interpolate_point(g, np.minimum(s + 0.5, g.length)))
            Q0 = shapely.get_coordinates(shapely.line_interpolate_point(g, np.maximum(s - 0.5, 0)))
            tv = Q - Q0
            tv /= np.maximum(np.linalg.norm(tv, axis=1, keepdims=True), 1e-9)
            nv = np.c_[-tv[:, 1], tv[:, 0]]
            cu = _bilinear(ceil, P[:, 0], P[:, 1])
            for sgn in (-1.0, 1.0):
                cu = np.minimum(cu, _bilinear(ceil, P[:, 0] + sgn * w * nv[:, 0], P[:, 1] + sgn * w * nv[:, 1]))
            z = np.minimum(z, np.where(on, cu, np.inf))
            for i in range(1, n):
                z[i] = min(z[i], z[i - 1] + lim)
            for i in range(n - 2, -1, -1):
                z[i] = min(z[i], z[i + 1] + lim)
        profs.append((s, z.astype(np.float32)))
    return profs


ROAD_RANK = {"expressway": 4.0, "coastal_ring": 3.0, "seam_arterial": 3.0, "arterial": 2.0, "ramp": 1.0}


def road_junctions(lines) -> list[tuple[int, float, int, float]]:
    """At-grade junctions between graded roads: crossings (line intersections) and T-joins (an end of one road
    within the other's half-width + 2 m). Returns (road a, station on a, road b, station on b)."""
    import shapely
    from shapely import STRtree
    from shapely.geometry import Point

    geoms = [g for _, g in lines]
    hw = [ROAD_CLASSES[c] for c, _ in lines]
    tree = STRtree(geoms)
    out = []
    for a, g in enumerate(geoms):
        for b in tree.query(g.buffer(hw[a] + max(hw) + PARALLEL_GAP_M)):
            b = int(b)
            if b <= a:
                continue
            gb = geoms[b]
            pts = []
            inter = g.intersection(gb)
            for q in getattr(inter, "geoms", [inter]):
                if q.is_empty:
                    continue
                pts.append(q if q.geom_type == "Point" else q.representative_point())
            for e in (Point(g.coords[0]), Point(g.coords[-1])):
                if e.distance(gb) <= hw[b] + 2.0:
                    pts.append(e)
            for e in (Point(gb.coords[0]), Point(gb.coords[-1])):
                if e.distance(g) <= hw[a] + 2.0:
                    pts.append(e)
            kept = []
            for q in pts:
                if all(q.distance(k) > 4.0 for k in kept):
                    kept.append(q)
            for q in kept:
                out.append((a, float(g.project(q)), b, float(gb.project(q))))
            # side-by-side corridors (service road beside an expressway, parallel avenues across a narrow verge):
            # wherever the two cores are within PARALLEL_GAP_M and run parallel, couple them every OVERLAP_PIN_M
            st = np.arange(0.0, g.length, OVERLAP_PIN_M)
            if len(st) < 1:
                continue
            P = shapely.line_interpolate_point(g, st)
            dd = shapely.distance(P, gb)
            near = dd < (hw[a] + hw[b] + PARALLEL_GAP_M)
            if not near.any():
                continue
            for s_a, q in zip(st[near], np.asarray(P)[near]):
                s_b = float(gb.project(q))
                ta = np.subtract(*shapely.get_coordinates(shapely.line_interpolate_point(g, [min(s_a + 2, g.length), max(s_a - 2, 0)])))
                tb = np.subtract(*shapely.get_coordinates(shapely.line_interpolate_point(gb, [min(s_b + 2, gb.length), max(s_b - 2, 0)])))
                cosang = abs(float(ta @ tb)) / max(float(np.linalg.norm(ta) * np.linalg.norm(tb)), 1e-9)
                if cosang > 0.85 and all(q.distance(k) > 4.0 for k in kept):
                    out.append((a, float(s_a), b, s_b))
    return out


def junction_pins(lines, profs, J) -> dict[int, list[tuple]]:
    """Height pins for crossings / overlaps (exact rank-weighted mean) and nearby parallel corridors separated by a
    verge (band bounds keeping |za - zb| <= 0.12 * verge_gap so shoulders never collide into a cliff)."""
    import shapely

    pins: dict[int, list[tuple]] = {}
    valid = [(a, sa, b, sb) for a, sa, b, sb in J if profs[a] is not None and profs[b] is not None]
    if not valid:
        return pins
    pa = shapely.line_interpolate_point([lines[a][1] for a, _, _, _ in valid], [sa for _, sa, _, _ in valid])
    pb = shapely.line_interpolate_point([lines[b][1] for _, _, b, _ in valid], [sb for _, _, _, sb in valid])
    dists = shapely.distance(pa, pb)
    for (a, sa, b, sb), dist in zip(valid, dists):
        za = float(np.interp(sa, *profs[a]))
        zb = float(np.interp(sb, *profs[b]))
        wa, wb = ROAD_RANK[lines[a][0]], ROAD_RANK[lines[b][0]]
        gap = max(0.0, float(dist) - ROAD_CLASSES[lines[a][0]] - ROAD_CLASSES[lines[b][0]])
        tol = gap * 0.12
        if tol <= 1e-6:
            zj = (wa * za + wb * zb) / (wa + wb)
            pins.setdefault(a, []).append((sa, zj))
            pins.setdefault(b, []).append((sb, zj))
        else:
            d = za - zb
            if abs(d) > tol:
                ex = abs(d) - tol
                sgn = 1.0 if d > 0 else -1.0
                za_t = za - sgn * ex * wb / (wa + wb)
                zb_t = zb + sgn * ex * wa / (wa + wb)
            else:
                za_t, zb_t = za, zb
            pins.setdefault(a, []).append((sa, zb_t - tol, zb_t + tol))
            pins.setdefault(b, []).append((sb, za_t - tol, za_t + tol))
    return pins


def corridor_pass(Z, owner, lines, profs, wall_mask, log=log_default):
    """Grade every road corridor: core (<= half-width) = the road profile at the nearest centreline station,
    shoulders blend back to the terrain over b = clip(|dz| / SHOULDER_SLOPE, SHOULDER_MIN, SHOULDER_MAX).
    Nearest centreline is found on the raster (exact EDT feature transform over 0.5 m centreline samples), not by
    per-node vector queries. Returns (Z, class id raster, road index raster (1-based, core only), stats)."""
    import shapely

    keep = [(k, cls, g) for k, ((cls, g), pr) in enumerate(zip(lines, profs)) if pr is not None]
    if not keep:
        return Z, np.zeros(Z.shape, np.int8), np.zeros(Z.shape, np.int16), {}
    hw = np.array([ROAD_CLASSES[cls] for _, cls, _ in keep], np.float32)
    cls_id = {c: i + 1 for i, c in enumerate(ROAD_CLASSES)}
    cid_of = np.array([cls_id[cls] for _, cls, _ in keep], np.int8)
    reach = int(np.ceil(hw.max() + SHOULDER_MAX)) + 2
    # centreline samples -> cells
    F = np.zeros(Z.shape, bool)
    px = np.zeros(Z.shape, np.float32)
    py = np.zeros(Z.shape, np.float32)
    pz = np.zeros(Z.shape, np.float32)
    pu = np.zeros(Z.shape, np.int32)
    for u, (k, cls, g) in enumerate(keep):
        s_, z_ = profs[k]
        st = np.arange(0.0, g.length + 1e-6, 0.5)
        P = shapely.get_coordinates(shapely.line_interpolate_point(g, st))
        r = np.round(P[:, 1] - G.Y0).astype(int)
        c = np.round(P[:, 0] - G.X0).astype(int)
        ok = (r >= 0) & (r < G.NY) & (c >= 0) & (c < G.NX)
        r, c = r[ok], c[ok]
        F[r, c] = True
        px[r, c] = P[ok, 0]
        py[r, c] = P[ok, 1]
        pz[r, c] = np.interp(st[ok], s_, z_)
        pu[r, c] = u
    rows, cols = np.nonzero(F)
    r0, r1 = max(rows.min() - reach, 0), min(rows.max() + reach + 1, G.NY)
    c0, c1 = max(cols.min() - reach, 0), min(cols.max() + reach + 1, G.NX)
    win = (slice(r0, r1), slice(c0, c1))
    _d, br, bc = G.edt(F[win], reach, feature=True)
    del _d, F
    has = br >= 0
    brc, bcc = np.where(has, br, 0) + r0, np.where(has, bc, 0) + c0
    xs, ys = G.node_xy(slice(r0, r1), slice(c0, c1))
    dist = np.hypot(xs[None, :] - px[brc, bcc], ys[:, None] - py[brc, bcc]).astype(np.float32)
    zr = pz[brc, bcc]
    u = pu[brc, bcc]
    del px, py, pz, pu, brc, bcc
    w = hw[u]
    Zw = Z[win]
    zt = Zw.copy()
    land = owner[win] > 0
    core = has & land & (dist <= w)
    b = np.clip(np.abs(zt - zr) / SHOULDER_SLOPE, SHOULDER_MIN, SHOULDER_MAX)
    sh = has & land & ~core & (dist < w + b)
    wm = wall_mask[win]
    if wm.any():
        # block road shoulders from jumping across retaining walls onto lower/higher ground behind the wall
        near_w = sh & (G.distance_m(wm, float(reach)) <= reach)
        rr, cc = np.nonzero(near_w)
        if len(rr):
            tr, tc = br[rr, cc], bc[rr, cc]
            dr, dc = (tr - rr).astype(np.float32), (tc - cc).astype(np.float32)
            L = np.hypot(dr, dc)
            d_max = np.maximum(0.0, L - w[rr, cc] + 1.0)
            blocked = np.zeros(len(rr), bool)
            n_steps = int(np.ceil(float(d_max.max()) / 1.5))
            H_w, W_w = wm.shape
            for stp in range(n_steps + 1):
                d_cur = stp * 1.5
                active = (~blocked) & (d_max >= max(0.0, d_cur - 1.5))
                if not active.any():
                    break
                frac = np.minimum(d_cur, d_max[active]) / np.maximum(L[active], 1e-6)
                sr = np.clip(np.round(rr[active] + dr[active] * frac).astype(int), 0, H_w - 1)
                sc = np.clip(np.round(cc[active] + dc[active] * frac).astype(int), 0, W_w - 1)
                hit = wm[sr, sc]
                if hit.any():
                    blocked[np.nonzero(active)[0][hit]] = True
            if blocked.any():
                sh[rr[blocked], cc[blocked]] = False
    del br, bc, wm
    t = G.ease_ramp((dist - w) / b, 0.2)
    znew = np.where(core, zr, np.where(sh, zr + (zt - zr) * t, zt))
    znew = np.where(wall_mask[win] & ~core, zt, znew).astype(np.float32)
    corr = np.zeros(Z.shape, np.int8)
    rid = np.zeros(Z.shape, np.int16)
    corr[win] = np.where(core, cid_of[u], 0)
    rid[win] = np.where(core, u + 1, 0)
    Z = Z.copy()
    Z[win] = znew
    st = {"graded_nodes": int(core.sum()), "shoulder_nodes": int(sh.sum()),
          "max_cut_fill_m": round(float(np.abs(zt - zr)[core].max()) if core.any() else 0.0, 2)}
    del dist, zr, u, w, zt, b, t, znew, core, sh
    # junctions: where the nearest road switches inside the graded core, relax the surface over a wider window
    # so crossing roads meet on one plane instead of a step between two profiles
    m = rid > 0
    sw = np.zeros(Z.shape, bool)
    sw[:, 1:] |= m[:, 1:] & m[:, :-1] & (rid[:, 1:] != rid[:, :-1])
    sw[1:] |= m[1:] & m[:-1] & (rid[1:] != rid[:-1])
    junc = m & (G.window_max(sw.astype(np.uint8), JUNCTION_M) > 0)
    for _ in range(3):
        zm, _w = G.masked_mean(np.where(m, Z, 0), m, 4)
        Z = np.where(junc, zm, Z).astype(np.float32)
    for _ in range(2):
        zm, _w = G.masked_mean(np.where(m, Z, 0), m, 2)
        Z = np.where(m, zm, Z).astype(np.float32)
    # relax narrow non-wall shoulder wedges (V-crotches) immediately adjacent to relaxed junctions
    land_all = owner > 0
    junc_sh = land_all & (~wall_mask) & (~m) & (G.window_max(junc.astype(np.uint8), 6) > 0)
    for _ in range(2):
        zm, _w = G.masked_mean(np.where(land_all, Z, 0), land_all, 3)
        Z = np.where(junc_sh, zm, Z).astype(np.float32)
    st["junction_nodes"] = int(junc.sum())
    log(f"  P5 corridors: {len(keep)} polylines, graded {st['graded_nodes']} nodes, shoulders {st['shoulder_nodes']}, "
        f"junction nodes {st['junction_nodes']}")
    return Z, corr, rid, st


def _same_owner_slope_deg(A, owner):
    """Slope (deg) computed strictly from same-owner land neighbours (never crosses seams or coast edges)."""
    A0 = np.where(owner > 0, A, 0.0).astype(np.float32)
    gs = []
    for ax in (0, 1):
        f = np.zeros_like(A0)
        b = np.zeros_like(A0)
        vf = np.zeros(A0.shape, bool)
        vb = np.zeros(A0.shape, bool)
        if ax == 1:
            same = (owner[:, 1:] == owner[:, :-1]) & (owner[:, 1:] > 0)
            d = A0[:, 1:] - A0[:, :-1]
            f[:, :-1], vf[:, :-1] = d, same
            b[:, 1:], vb[:, 1:] = d, same
        else:
            same = (owner[1:] == owner[:-1]) & (owner[1:] > 0)
            d = A0[1:] - A0[:-1]
            f[:-1], vf[:-1] = d, same
            b[1:], vb[1:] = d, same
        n = vf.astype(np.float32) + vb
        gs.append(np.where(n > 0, (np.where(vf, f, 0.0) + np.where(vb, b, 0.0)) / np.maximum(n, 1.0), 0.0))
    return np.degrees(np.arctan(np.hypot(gs[0], gs[1])))


def slope_limit(Z, Zsrc, owner, corr, wall_mask, cf, log=log_default):
    land = owner > 0
    modified = land & (np.abs(Z - np.where(land, Zsrc, Z)) > MODIFIED_M)
    reach = G.window_max(modified.astype(np.uint8), SLOPE_LIMIT_REACH_M) > 0
    # detect real escarpments from same-owner Zsrc only, so compiler-created cut edges never freeze themselves
    real_escarp = (_same_owner_slope_deg(Zsrc, owner) > ESCARP_DEG) & ~modified
    gx, gy = G.gradient(Z)
    movable = reach & land & (cf["d_in"] > SHELF_M) & (corr == 0) & ~wall_mask & ~real_escarp
    over = movable & (np.degrees(np.arctan(np.hypot(gx, gy))) > COMPILER_SLOPE_DEG)
    del gx, gy
    Zl = np.where(land, Z, np.inf).astype(np.float32)
    Zl = G.lipschitz_cut(Zl, movable, float(np.tan(np.radians(COMPILER_SLOPE_DEG))))
    Zn = np.where(land, np.minimum(Z, Zl), Z).astype(np.float32)
    d = Z - Zn
    st = {"movable_nodes": int(movable.sum()), "over_limit_nodes_before": int(over.sum()),
          "lowered_nodes": int((d > 0.01).sum()), "max_cut_m": round(float(d.max()), 2)}
    log(f"  P5b slope limit: {st}")
    return Zn, st


def _ring_plane_fast(Z: np.ndarray, land: np.ndarray, r_in: int = 15, r_out: int = 35, tile: int = 1024) -> tuple[np.ndarray, np.ndarray]:
    """Tiled 15-35 m least-squares ring plane over land nodes (same geometry as QA's ring_plane_tiled)."""
    H, W = Z.shape
    pad = r_out + 1
    out = np.full((H, W), np.nan, np.float32)
    wt = np.zeros((H, W), np.float32)
    for r0 in range(0, H, tile):
        for c0 in range(0, W, tile):
            rs = slice(max(r0 - pad, 0), min(r0 + tile + pad, H))
            cs = slice(max(c0 - pad, 0), min(c0 + tile + pad, W))
            mm = land[rs, cs]
            if not mm.any():
                continue
            ht, wt_ = mm.shape
            rr, cc = np.mgrid[0:ht, 0:wt_].astype(np.float64)
            mw = mm.astype(np.float64)
            Am = np.where(mm, Z[rs, cs], 0.0).astype(np.float64)
            S = G.box_sum(mw, r_out) - G.box_sum(mw, r_in)
            Sx = G.box_sum(cc * mw, r_out) - G.box_sum(cc * mw, r_in)
            Sy = G.box_sum(rr * mw, r_out) - G.box_sum(rr * mw, r_in)
            Sxx = G.box_sum(cc * cc * mw, r_out) - G.box_sum(cc * cc * mw, r_in)
            Sxy = G.box_sum(cc * rr * mw, r_out) - G.box_sum(cc * rr * mw, r_in)
            Syy = G.box_sum(rr * rr * mw, r_out) - G.box_sum(rr * rr * mw, r_in)
            Sz = G.box_sum(Am, r_out) - G.box_sum(Am, r_in)
            Sxz = G.box_sum(cc * Am, r_out) - G.box_sum(cc * Am, r_in)
            Syz = G.box_sum(rr * Am, r_out) - G.box_sum(rr * Am, r_in)
            sx, sy = Sx - cc * S, Sy - rr * S
            sxx = Sxx - 2 * cc * Sx + cc * cc * S
            syy = Syy - 2 * rr * Sy + rr * rr * S
            sxy = Sxy - cc * Sy - rr * Sx + cc * rr * S
            sxz, syz = Sxz - cc * Sz, Syz - rr * Sz
            det = S * (sxx * syy - sxy * sxy) - sx * (sx * syy - sxy * sy) + sy * (sx * sxy - sxx * sy)
            na = Sz * (sxx * syy - sxy * sxy) - sx * (sxz * syy - sxy * syz) + sy * (sxz * sxy - sxx * syz)
            ok = np.abs(det) > 1e-6 * np.maximum(S, 1) ** 3
            a = np.where(ok, na / np.where(ok, det, 1.0), Sz / np.maximum(S, 1))
            ir = slice(r0 - rs.start, r0 - rs.start + min(tile, H - r0))
            ic = slice(c0 - cs.start, c0 - cs.start + min(tile, W - c0))
            out[r0:r0 + tile, c0:c0 + tile] = a[ir, ic].astype(np.float32)
            wt[r0:r0 + tile, c0:c0 + tile] = S[ir, ic].astype(np.float32)
    return out, wt


def concavity_fill(Z, Zsrc, owner, corr, wall_mask, cf, log=log_default):
    """P5c: fill compiler-created concave bowls/troughs (formed where seam blends, road shoulders, and walls meet)
    on inland non-road non-wall land so no compiler-modified basin sits > 1.15 m below its 15-35 m ring plane."""
    land = owner > 0
    modified = land & (np.abs(Z - np.where(land, Zsrc, Z)) > MODIFIED_M)
    # only ground whose 15-35 m ring touches compiler edits can be a compiler-created pit (untouched geology stays raw)
    mod_near = G.distance_m(modified, 45.0) <= 45.0
    trench = G.window_max((corr == list(ROAD_CLASSES).index("expressway") + 1).astype(np.uint8), 10) > 0
    wall3 = G.window_max(wall_mask.astype(np.uint8), 2) > 0
    movable = land & mod_near & (cf["d_in"] > 12.0) & ~wall3 & ~trench
    Zn = Z.copy()
    # 1) fast 4 m coarse iterations to lift broad concave bowls smoothly
    c = G.COARSE
    H, W = Z.shape
    hc, wc = -(-H // c), -(-W // c)
    pad_l = np.zeros((hc * c, wc * c), bool)
    pad_m = np.zeros((hc * c, wc * c), bool)
    pad_l[:H, :W] = land
    pad_m[:H, :W] = movable
    lc = pad_l.reshape(hc, c, wc, c).any(axis=(1, 3))
    mc = pad_m.reshape(hc, c, wc, c).all(axis=(1, 3))
    if mc.any():
        pad_z = np.zeros((hc * c, wc * c), np.float64)
        pad_z[:H, :W] = np.where(land, Zn, 0.0)
        cnt = pad_l.reshape(hc, c, wc, c).sum(axis=(1, 3))
        zc = np.where(cnt > 0, pad_z.reshape(hc, c, wc, c).sum(axis=(1, 3)) / np.maximum(cnt, 1), 0.0).astype(np.float32)
        zc0 = zc.copy()
        for _ in range(10):
            rg, wg = _ring_plane_fast(zc, lc, r_in=4, r_out=9, tile=1024)
            excess = np.where(mc & (wg > 12) & np.isfinite(rg), np.maximum(0.0, (rg - zc) - 0.90), 0.0).astype(np.float32)
            if float(excess.max()) < 0.03:
                break
            zc = (zc + 0.75 * excess).astype(np.float32)
            zm, _ = G.masked_mean(np.where(lc, zc, 0.0), lc, 1)
            zc = np.where(mc & (zc > zc0 + 0.01), np.maximum(zc0, zm), zc).astype(np.float32)
        dz_up = G.upsample(np.maximum(0.0, zc - zc0), H, W, c)
        Zn = np.where(movable, Zn + dz_up, Zn).astype(np.float32)
    # 2) exact 1 m fine passes to catch narrow/residual pockets with margin below the 1.5 m QA threshold
    for _ in range(5):
        rg, wg = _ring_plane_fast(Zn, land, r_in=15, r_out=35, tile=1024)
        excess = np.where(movable & (wg > 200) & np.isfinite(rg), np.maximum(0.0, (rg - Zn) - 0.95), 0.0).astype(np.float32)
        if float(excess.max()) < 0.03:
            break
        Zn = (Zn + 0.85 * excess).astype(np.float32)
        touched = movable & (G.window_max((excess > 0.015).astype(np.uint8), 4) > 0)
        zm, _ = G.masked_mean(np.where(land, Zn, 0.0), land, 2)
        Zn = np.where(touched, np.maximum(Z, zm), Zn).astype(np.float32)
    dz = np.where(land, Zn - Z, 0.0)
    st = {"raised_nodes": int((dz > 0.01).sum()), "max_fill_m": round(float(dz.max()), 2)}
    log(f"  P5c concavity fill: {st}")
    return Zn, st


def seam_relax(Z, Zsrc, owner, adj, wall_mask, cf, log=log_default):
    """P5d: locally relax any residual seam-band grade (> 9.5 %) or 2 m step (> 0.16 m) after corridors and fills."""
    land = owner > 0
    adj_lines = list(adj.values())
    if not adj_lines:
        return Z, {"relaxed_nodes": 0, "max_delta_m": 0.0}
    seam = G.rasterize([(g.buffer(4.0), 1) for g in adj_lines], slice(0, G.NY), slice(0, G.NX), dtype=np.uint8) > 0
    wall3 = G.window_max(wall_mask.astype(np.uint8), 2) > 0
    grade_s = np.tan(np.radians(_same_owner_slope_deg(Zsrc, owner)))
    real_steep = G.window_max((grade_s > 0.12).astype(np.uint8), 3) > 0
    Zn = Z.copy()
    band = seam & land & (cf["d_in"] > 4.0) & ~wall3
    for _ in range(6):
        gx, gy = G.gradient(Zn)
        grade = np.hypot(gx, gy)
        st_m = np.zeros(Zn.shape, np.float32)
        for ax in (0, 1):
            d = np.zeros(Zn.shape, np.float32)
            if ax == 0:
                d[:, 1:-1] = Zn[:, 2:] - Zn[:, :-2]
                tr = np.zeros_like(d)
                tr[:, 3:-3] = 0.5 * (d[:, 1:-5] + d[:, 5:-1])
            else:
                d[1:-1] = Zn[2:] - Zn[:-2]
                tr = np.zeros_like(d)
                tr[3:-3] = 0.5 * (d[1:-5] + d[5:-1])
            st_m = np.maximum(st_m, np.abs(d - tr))
        bad = band & ((st_m > 0.16) | ((grade > 0.095) & ~real_steep))
        if not bad.any():
            break
        patch = land & (cf["d_in"] > 4.0) & ~wall3 & (G.window_max(bad.astype(np.uint8), 10) > 0)
        for _k in range(8):
            zm, _ = G.masked_mean(np.where(land, Zn, 0.0), land, 2)
            Zn = np.where(patch, zm, Zn).astype(np.float32)
    delta = np.where(land, np.abs(Zn - Z), 0.0)
    st = {"relaxed_nodes": int((delta > 0.005).sum()), "max_delta_m": round(float(delta.max()), 3)}
    log(f"  P5d seam relax: {st}")
    return Zn, st


# ================================================================================================ walls
def wall_lines_layout(pieces, src):
    from shapely import STRtree

    walls = src["walls"]
    tree = STRtree(walls)
    out = []
    for p in pieces:
        real = _translate(p["geom"], -p["off"][0], -p["off"][1])
        for i in tree.query(real, predicate="intersects"):
            g = walls[int(i)].intersection(real)
            if not g.is_empty:
                out.append(_translate(g, p["off"][0], p["off"][1]))
    return out


# ================================================================================================ driver
def compile_master(log=log_default, *, resume_compose: bool = False) -> dict[str, Any]:
    """resume_compose=True reuses the per-piece + seam-blend stage saved by the last full run (world passes only)."""
    t0 = time.time()

    def lg(m):
        log(f"[{time.time() - t0:7.1f}s] {m}")

    world, src = load_inputs()
    pieces = world["pieces"]
    stage = MASTER / "stage_compose.npz"
    if resume_compose and stage.is_file():
        d = np.load(stage)
        Z, Zsrc, owner, beach, natural = d["Z"], d["Zsrc"], d["owner"], d["beach"], d["natural"]
        report = json.loads((MASTER / "stage_compose_report.json").read_text(encoding="utf-8"))
        adj = adjacency(pieces)
        lg("  resumed per-piece + seam stage")
        return _world_passes(world, src, pieces, Z, Zsrc, owner, beach, natural, adj, report, lg, t0)
    samplers = samplers_from(src)
    report: dict[str, Any] = {"grid": {"x0": G.X0, "y0": G.Y0, "nx": G.NX, "ny": G.NY, "step_m": 1.0,
                                       "tile_m": G.TILE}, "pieces": []}
    recs = {}
    PIECES.mkdir(parents=True, exist_ok=True)
    hits = 0
    for k, p in enumerate(pieces):
        f = PIECES / f"piece_{k:02d}_{_piece_key(p)}.pkl"
        if f.is_file():
            r = pickle.load(open(f, "rb"))
            hits += 1
        else:
            for old in PIECES.glob(f"piece_{k:02d}_*.pkl"):
                old.unlink()
            r = sample_piece(k, p, samplers, src)
            with open(f, "wb") as fh:
                pickle.dump(r, fh, protocol=pickle.HIGHEST_PROTOCOL)
        recs[k] = r
        report["pieces"].append({kk: r[kk] for kk in ("k", "lm", "source", "fallback_cells", "landified_cells",
                                                       "pits", "ghosts_spikes")})
        lg(f"  piece {k:02d} {p['lm']:<13} {r['Z'].shape} pits {r['pits']['pit_blocks']} "
           f"ghost {r['ghosts_spikes']['ghost_cells']} spikes {r['ghosts_spikes']['spike_cells']}")
    lg(f"  per-piece stage: {hits}/{len(pieces)} reused from cache")
    # zones -> pieces
    zones_by_piece: dict[int, list] = {}
    for zid, z in world["zones"].items():
        g = z["layout"]
        best = max(range(len(pieces)), key=lambda k: pieces[k]["geom"].intersection(g).area)
        if pieces[best]["geom"].intersection(g).area > 0:
            zones_by_piece.setdefault(best, []).append(g)
    adj = adjacency(pieces)
    W, seam_log = seam_weights(pieces, recs, zones_by_piece, adj, log=lg)
    report["seams"] = seam_log
    cut_pairs = [tuple(sd["pair"]) for sd in seam_log if sd.get("mode") == "cut_high_side"]
    Z, Zsrc, owner, beach, natural = compose(pieces, recs, W, adj, cut_pairs=cut_pairs, log=lg)
    del W, recs
    MASTER.mkdir(parents=True, exist_ok=True)
    np.savez(stage, Z=Z, Zsrc=Zsrc, owner=owner, beach=beach, natural=natural)
    (MASTER / "stage_compose_report.json").write_text(json.dumps(report, default=str), encoding="utf-8")
    return _world_passes(world, src, pieces, Z, Zsrc, owner, beach, natural, adj, report, lg, t0)


def seam_cut_pass(Z, owner, adj, seams, log=log_default):
    """P1b: for seams whose relief is too large to blend, keep the low side real and cut the high side down to a
    SEAM_CUT_GRADE ramp rising from the seam (cut-only chamfer envelope; the low piece is the fixed source).
    Which side is high is decided per seam point (the relief can flip along a long seam)."""
    import shapely
    from shapely import STRtree

    cut_pairs = [tuple(sd["pair"]) for sd in seams if sd.get("mode") == "cut_high_side"]
    if not cut_pairs:
        return Z, {"pairs": 0}
    land = owner > 0
    movable = np.zeros(Z.shape, bool)
    st = {"pairs": len(cut_pairs), "movable_nodes": 0}
    for (i, j) in cut_pairs:
        line = adj.get((i, j)) or adj.get((j, i))
        pts, vz = [], []
        for ln in getattr(line, "geoms", [line]):
            if ln.geom_type != "LineString" or ln.length < 4:
                continue
            d = np.arange(0.0, ln.length + 1e-6, 4.0)
            P = shapely.get_coordinates(shapely.line_interpolate_point(ln, d))
            Q = shapely.get_coordinates(shapely.line_interpolate_point(ln, np.minimum(d + 1, ln.length)))
            Q0 = shapely.get_coordinates(shapely.line_interpolate_point(ln, np.maximum(d - 1, 0)))
            tv = Q - Q0
            tv /= np.maximum(np.linalg.norm(tv, axis=1, keepdims=True), 1e-9)
            nv = np.c_[-tv[:, 1], tv[:, 0]]
            za = np.full(len(P), np.nan)
            zb = np.full(len(P), np.nan)
            for sgn in (1.0, -1.0):
                for off in (3.0, 6.0):
                    X, Y = P[:, 0] + sgn * off * nv[:, 0], P[:, 1] + sgn * off * nv[:, 1]
                    r = np.clip(np.round(Y - G.Y0).astype(int), 0, G.NY - 1)
                    c = np.clip(np.round(X - G.X0).astype(int), 0, G.NX - 1)
                    o, z = owner[r, c], Z[r, c]
                    za = np.where(np.isnan(za) & (o == i + 1), z, za)
                    zb = np.where(np.isnan(zb) & (o == j + 1), z, zb)
            v = zb - za                                   # > 0: j is the high side here
            v = np.where(np.isfinite(v), v, 0.0)
            kw = max(1, int(SEAM_SMOOTH_M / 4 / 2))
            v = np.convolve(np.pad(v, kw, mode="edge"), np.ones(2 * kw + 1) / (2 * kw + 1), mode="valid")
            pts.append(P)
            vz.append(v)
        if not pts:
            continue
        P = np.concatenate(pts)
        v = np.concatenate(vz)
        reach = float(np.abs(v).max() / SEAM_CUT_GRADE + 40.0)
        x0, y0 = P.min(0) - reach
        x1, y1 = P.max(0) + reach
        rs = slice(max(int(y0 - G.Y0), 0), min(int(y1 - G.Y0) + 1, G.NY))
        cs = slice(max(int(x0 - G.X0), 0), min(int(x1 - G.X0) + 1, G.NX))
        o = owner[rs, cs]
        cand = (o == i + 1) | (o == j + 1)
        rr, cc = np.nonzero(cand)
        xs, ys = G.node_xy(rs, cs)
        q = shapely.points(xs[cc].astype(float), ys[rr].astype(float))
        tree = STRtree(shapely.points(P))
        idx, dist = tree.query_nearest(q, return_distance=True, all_matches=False)
        nn = np.zeros(len(q), int)
        dd = np.full(len(q), np.inf)
        nn[idx[0]] = idx[1]
        dd[idx[0]] = dist
        vn = v[nn]
        high = np.where(vn > 0, o[rr, cc] == j + 1, o[rr, cc] == i + 1)
        need = np.abs(vn) / SEAM_CUT_GRADE + 40.0
        mv = high & (dd <= need) & (np.abs(vn) > 0.5)
        sub = movable[rs, cs]
        sub[rr[mv], cc[mv]] = True
    st["movable_nodes"] = int(movable.sum())
    Zl = np.where(land, Z, np.inf).astype(np.float32)
    Zl = G.lipschitz_cut(Zl, movable, SEAM_CUT_GRADE)
    Zn = np.where(land, np.minimum(Z, Zl), Z).astype(np.float32)
    dz = np.where(land, Z - Zn, 0.0)
    st["lowered_nodes"] = int((dz > 0.01).sum())
    st["max_cut_m"] = round(float(dz.max()), 2)
    log(f"  P1b seam cut: {st}")
    return Zn, st


def _world_passes(world, src, pieces, Z, Zsrc, owner, beach, natural, adj, report, lg, t0):
    Z, report["P1b_seam_cut"] = seam_cut_pass(Z, owner, adj, report.get("seams", []), log=lg)
    walls = wall_lines_layout(pieces, src)
    wall_mask = G.rasterize([(w.buffer(WALL_PROTECT_M), 1) for w in walls], slice(0, G.NY), slice(0, G.NX),
                            dtype=np.uint8) > 0 if walls else np.zeros(Z.shape, bool)
    cf = coast_fields(owner, beach, natural, Z, log=lg)
    # P4a waterfront design: typed edges (port / promenade / beach) from the land use behind them, piers, the
    # perimeter road moved behind the waterfront band; the typed fields drive the coast pass
    plan = WFM.waterfront_plan(world, Zsrc, owner, cf["B"], log=lg)
    ef = WFM.edge_fields(plan, owner, cf["d_in"], spread)
    cf.update(ef)
    cf["B"] = ef["w_beach"]
    Zc = coast_pass(Z, owner, cf)
    U, _L = coast_limits(cf)
    U = np.where(owner > 0, U, np.inf).astype(np.float32)
    lines0 = road_lines(world)
    lines, st_wf = WFM.reroute_roads(lines0, cf["d_in"], cf["setback"], cf["band"], owner, log=lg)
    feats = WFM.edge_features(plan, lines0, lines, log=lg)
    del lines0
    J = road_junctions(lines)
    profs = road_profiles(Zc, owner, lines, ceil=U)
    for rnd in range(JUNCTION_ROUNDS):
        pins = junction_pins(lines, profs, J)
        profs = road_profiles(Zc, owner, lines, ceil=U, pins=pins)
    mis = []
    for a, sa, b, sb in J:
        if profs[a] is None or profs[b] is None:
            continue
        pa = lines[a][1].interpolate(sa)
        pb = lines[b][1].interpolate(sb)
        tol = max(0.0, pa.distance(pb) - ROAD_CLASSES[lines[a][0]] - ROAD_CLASSES[lines[b][0]]) * 0.12
        mis.append(max(0.0, abs(float(np.interp(sa, *profs[a])) - float(np.interp(sb, *profs[b]))) - tol))
    lg(f"  P5 junctions: {len(J)}, excess mismatch after pinning p50 {np.median(mis) if mis else 0:.2f} m "
       f"p99 {np.percentile(mis, 99) if mis else 0:.2f} m max {max(mis) if mis else 0:.2f} m")
    Zg, corr, rid, st5 = corridor_pass(Zc, owner, lines, profs, wall_mask, log=lg)
    st5["junctions"] = len(J)
    st5["junction_mismatch_p99_m"] = round(float(np.percentile(mis, 99)), 3) if mis else 0.0
    del U, _L
    Z = coast_pass(Zg, owner, cf, floor_only=corr > 0)
    del Zc, Zg
    # P5c compiler concavity fill: lift compiler-created inland bowls/troughs before final slope limiting
    Z, st5c = concavity_fill(Z, Zsrc, owner, corr, wall_mask, cf, log=lg)
    st5["concavity_fill"] = st5c
    # P5b compiler slope limit: no compiler-modified ground steeper than COMPILER_SLOPE_DEG (cut-only, reaching up
    # to SLOPE_LIMIT_REACH_M into untouched ground); graded road cores, walls, real escarpments and water are fixed
    Z, st5b = slope_limit(Z, Zsrc, owner, corr, wall_mask, cf, log=lg)
    st5["slope_limit"] = st5b
    # P5d seam-band relaxation: smooth any residual > 10.2 % grade or > 0.20 m 2 m step across piece seams
    Z, st5d = seam_relax(Z, Zsrc, owner, adj, wall_mask, cf, log=lg)
    st5["seam_relax"] = st5d
    # Zsrc water = the same carved bathymetry (water is synthetic in both)
    Zsrc = coast_pass(Zsrc, owner, cf, water_only=True)
    # P6 breaklines
    gx, gy = G.gradient(Z)
    slope = np.degrees(np.arctan(np.hypot(gx, gy)))
    escarp = (slope > ESCARP_DEG) & (owner > 0)
    wall_core = G.rasterize([(w.buffer(1.5), 1) for w in walls], slice(0, G.NY), slice(0, G.NX),
                            dtype=np.uint8) > 0 if walls else np.zeros(Z.shape, bool)
    coast_edge = ((owner > 0) & (cf["d_in"] <= 1.5)) | ((owner == 0) & (cf["d_out"] <= 1.5))
    force = escarp | wall_core | coast_edge
    report["P5_corridors"] = st5
    report["P4a_waterfront"] = {"km_by_type": plan["km"], "runs": len(plan["runs"]),
                                "piers": {k: sum(p_["kind"] == k for p_ in plan["piers"]) for k in
                                          sorted({p_["kind"] for p_ in plan["piers"]})},
                                "roads": st_wf, "features": feats["stats"]}
    report["P6_breaklines"] = {"wall_lines": len(walls), "wall_nodes": int(wall_core.sum()),
                               "escarpment_nodes": int(escarp.sum()), "coast_edge_nodes": int(coast_edge.sum())}
    report["P4_coast"] = {"edge_nodes": int(cf["edge"].sum()), "beach_edge_nodes": int((cf["edge"] & (cf["B"] > 0.5)).sum()),
                          "natural_edge_nodes": int((cf["edge"] & (cf["N"] > 0.5)).sum()),
                          "land_min_z": round(float(np.nanmin(Z[owner > 0])), 3),
                          "water_z_range": [round(float(np.nanmin(Z[owner == 0])), 3), round(float(np.nanmax(Z[owner == 0])), 3)]}
    assert np.isfinite(Z).all(), "NaN in master heightfield"
    MASTER.mkdir(parents=True, exist_ok=True)
    def _save_npy(path: Path, arr: np.ndarray) -> None:
        try:
            np.save(path, arr)
        except OSError:
            # Windows forbids truncating ("wb") a file that another reader (e.g. map-mcp) has memory-mapped;
            # overwrite in-place without truncation when shape/dtype are unchanged.
            with open(path, "r+b") as fh:
                np.save(fh, arr)
    _save_npy(MASTER / "Z.npy", Z)
    _save_npy(MASTER / "Zsrc.npy", Zsrc.astype(np.float32))
    _save_npy(MASTER / "owner.npy", owner)
    _save_npy(MASTER / "force.npy", force)
    _save_npy(MASTER / "wall.npy", wall_core)
    _save_npy(MASTER / "corridor.npy", corr)
    _save_npy(MASTER / "road_id.npy", rid)
    _save_npy(MASTER / "B.npy", cf["B"].astype(np.float16))
    _save_npy(MASTER / "d_in.npy", cf["d_in"].astype(np.float16))
    _save_npy(MASTER / "d_out.npy", cf["d_out"].astype(np.float16))
    with open(MASTER / "waterfront.pkl", "wb") as f:
        pickle.dump({"plan": plan, "roads": st_wf, "features": feats}, f)
    _save_npy(MASTER / "wf_surface.npy", cf["surface"])
    qa_dir = CACHE.parent.parent / "atlas" / "phase1_terrain" / "qa"
    qa_dir.mkdir(parents=True, exist_ok=True)
    (qa_dir / "phase1_waterfront_plan.json").write_text(json.dumps(WFM.plan_report(plan, st_wf, feats), indent=1),
                                                         encoding="utf-8")
    with open(MASTER / "lines.pkl", "wb") as f:
        pickle.dump({"roads": [(c_, g) for (c_, g), pr in zip(lines, profs) if pr is not None],
                     "walls": walls, "adjacency": {k: v for k, v in adj.items()}}, f)
    report["elapsed_s"] = round(time.time() - t0, 1)
    (MASTER / "compiler_report.json").write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")
    lg("master heightfield written")
    return report
