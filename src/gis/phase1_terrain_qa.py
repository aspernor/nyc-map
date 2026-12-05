r"""Phase 1 QA: exhaustive scan of the COMPILED terrain (CodeWalker-reloaded ydr + ybn of every sector).

The compiled meshes are dumped by cw_compile.exe dump, re-rasterised onto the 1 m layout grid and scanned for:
  CLIFF_WATERFALL   non-wall slope > 42 deg with > 5 m drop within 6 m (or > 2 m within 2 m across a seam)
  PIT_CRATER        > 1.5 m below the mean of its 15-35 m ring (LION trench / rail corridors and walls excluded)
  INLAND_FLOOD      land Z < +0.4 m (beach strips within 15 m of shore excepted)
  SEAM_STEP         seam band: step > 0.30 m across 2 m (vs the local trend) or grade > 12 %
  ROAD_SLANT_OR_GRADE  ring / seam avenues / major roads: cross-slope > 8 % or grade > 13 %
  TILE_CRACK        shared sector border: vertical gap > 0.005 m (ydr and ybn)
  COAST_CLIFF       coastal edge within 40 m of the ring road: lip > 6 m
  MESH_ERROR_SPIKE  |compiled mesh - clean master DEM| > 0.5 m (ydr and ybn)
Violations are clustered per class (links within 40 m). Each cluster is checked against the owner piece's own
cleaned real terrain (Zsrc, no seam / coast / corridor edits): if the same defect is present there it is real
geology (irreducible) rather than a compiler failure.
"""
from __future__ import annotations

import json
import pickle
import struct
from pathlib import Path
from typing import Any

import numpy as np

from src.gis import phase1_grid as G
from src.gis import phase1_terrain_compiler as C

PROBES = {
    1: (664, 2040), 2: (530, 1980), 3: (600, 1865), 4: (740, 1650), 5: (550, 1456), 6: (380, 1250), 7: (450, 785),
    8: (980, 820), 9: (200, 480), 10: (-50, 260), 11: (-410, -100), 12: (180, -340), 13: (-180, -570), 14: (220, -700),
    15: (-365, -1120), 16: (1080, 1930), 17: (1170, 1840), 18: (890, 1450), 19: (1020, 1130), 20: (1530, 1820),
    21: (1680, 1480), 22: (1540, 1260), 23: (1920, 1120), 24: (1400, 920), 25: (1335, 645), 26: (760, 240),
    27: (640, -20), 28: (1420, 500), 29: (1210, -750), 30: (1350, -935), 31: (310, -880), 32: (820, -1160),
    33: (1590, -1080), 34: (130, -1250), 35: (260, -1720), 36: (340, -2230), 37: (60, 1420), 38: (-320, 750),
    39: (-460, 260), 40: (-620, -80), 41: (-1046, -848), 42: (-1520, -1180), 43: (-920, -1450), 44: (-1320, -1520),
    45: (-1580, -1410)}

TH = {"CLIFF_WATERFALL": 5.0, "PIT_CRATER": 1.5, "INLAND_FLOOD": 0.4, "SEAM_STEP": 0.30, "ROAD_SLANT_OR_GRADE": 8.0,
      "TILE_CRACK": 0.005, "COAST_CLIFF": 6.0, "MESH_ERROR_SPIKE": 0.5}
CLASSES = list(TH)


# ================================================================================================ dumps
def read_dump(path: Path) -> tuple[int, list[dict[str, np.ndarray]]]:
    b = path.read_bytes()
    kind, nparts = struct.unpack_from("<ii", b, 0)
    o = 8
    parts = []
    for _ in range(nparts):
        tag, nv, nt = struct.unpack_from("<iii", b, o)
        o += 12
        V = np.frombuffer(b, "<f4", nv * 3, o).reshape(-1, 3).astype(np.float64)
        o += nv * 12
        T = np.frombuffer(b, "<i4", nt * 3, o).reshape(-1, 3).astype(np.int64)
        o += nt * 12
        M = np.frombuffer(b, "<i4", nt, o).astype(np.int64)
        o += nt * 4
        parts.append({"tag": tag, "V": V, "T": T, "M": M})
    return kind, parts


def merged(parts, offset=(0.0, 0.0, 0.0)):
    Vs, Ts, Ms, base = [], [], [], 0
    for p in parts:
        Vs.append(p["V"] + np.asarray(offset))
        Ts.append(p["T"] + base)
        Ms.append(p["M"])
        base += len(p["V"])
    return np.concatenate(Vs), np.concatenate(Ts), np.concatenate(Ms)


def raster_tris(V: np.ndarray, T: np.ndarray, x0: int, y0: int, n: int, chunk: int = 4_000_000) -> np.ndarray:
    """Linear interpolation of a triangle mesh at the n x n nodes (x0 + c, y0 + r). NaN where uncovered."""
    out = np.full((n, n), np.nan, np.float32)
    P = V[T]
    xmin = np.ceil(P[..., 0].min(1) - x0 - 1e-4).astype(np.int64)
    xmax = np.floor(P[..., 0].max(1) - x0 + 1e-4).astype(np.int64)
    ymin = np.ceil(P[..., 1].min(1) - y0 - 1e-4).astype(np.int64)
    ymax = np.floor(P[..., 1].max(1) - y0 + 1e-4).astype(np.int64)
    span = np.maximum(xmax - xmin, ymax - ymin) + 1
    bucket = np.ceil(np.log2(np.maximum(span, 1))).astype(int)
    for bk in np.unique(bucket):
        s = 2 ** bk
        idx = np.nonzero(bucket == bk)[0]
        per = max(1, chunk // (s * s))
        oy, ox = np.mgrid[0:s, 0:s]
        ox, oy = ox.ravel(), oy.ravel()
        for k in range(0, len(idx), per):
            ii = idx[k:k + per]
            cx = xmin[ii][:, None] + ox[None, :]
            cy = ymin[ii][:, None] + oy[None, :]
            a, b, c = P[ii, 0], P[ii, 1], P[ii, 2]
            px, py = cx + x0, cy + y0
            v0x, v0y = (b[:, 0] - a[:, 0])[:, None], (b[:, 1] - a[:, 1])[:, None]
            v1x, v1y = (c[:, 0] - a[:, 0])[:, None], (c[:, 1] - a[:, 1])[:, None]
            v2x, v2y = px - a[:, 0][:, None], py - a[:, 1][:, None]
            den = v0x * v1y - v1x * v0y
            den = np.where(np.abs(den) < 1e-12, 1e-12, den)
            l1 = (v2x * v1y - v1x * v2y) / den
            l2 = (v0x * v2y - v2x * v0y) / den
            l0 = 1 - l1 - l2
            ins = (l0 >= -1e-6) & (l1 >= -1e-6) & (l2 >= -1e-6) & (cx >= 0) & (cy >= 0) & (cx < n) & (cy < n) \
                & (cx <= xmax[ii][:, None]) & (cy <= ymax[ii][:, None])
            z = l0 * a[:, 2][:, None] + l1 * b[:, 2][:, None] + l2 * c[:, 2][:, None]
            out[cy[ins], cx[ins]] = z[ins]
    return out


# ================================================================================================ helpers
def label_components(mask: np.ndarray) -> np.ndarray:
    """8-connected component labels (0 = background) by min-label propagation with pointer jumping."""
    H, W = mask.shape
    lab = np.where(mask, np.arange(H * W, dtype=np.int64).reshape(H, W), -1)
    big = np.int64(H * W + 1)
    while True:
        cur = np.where(mask, lab, big)
        p = np.pad(cur, 1, constant_values=big)
        m = cur.copy()
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy or dx:
                    np.minimum(m, p[1 + dy:1 + dy + H, 1 + dx:1 + dx + W], out=m)
        m = np.where(mask, m, -1)
        flat = m.ravel()
        ok = flat >= 0
        for _ in range(8):  # pointer jumping
            j = flat.copy()
            j[ok] = flat[flat[ok]]
            flat = j
        m = flat.reshape(H, W)
        if np.array_equal(m, lab):
            break
        lab = m
    out = np.zeros((H, W), np.int64)
    u, inv = np.unique(lab[mask], return_inverse=True)
    out[mask] = inv + 1
    return out


def cluster(viol: np.ndarray, link_m: float = 40.0, step: int = G.COARSE, max_extent_m: float = 256.0,
            split_m: float = 128.0) -> np.ndarray:
    """Cluster ids (per fine node, 0 = none) for violation nodes; nodes within link_m share a cluster."""
    H, W = viol.shape
    hc, wc = -(-H // step), -(-W // step)
    pad = np.zeros((hc * step, wc * step), bool)
    pad[:H, :W] = viol
    vc = pad.reshape(hc, step, wc, step).any(axis=(1, 3))
    if not vc.any():
        return np.zeros((H, W), np.int64)
    r = int(np.ceil(link_m / 2 / step))
    dil = G.window_max(vc.astype(np.uint8), r) > 0
    rows, cols = np.nonzero(dil)
    r0, r1, c0, c1 = rows.min(), rows.max() + 1, cols.min(), cols.max() + 1
    lab = np.zeros((hc, wc), np.int64)
    lab[r0:r1, c0:c1] = label_components(dil[r0:r1, c0:c1])
    # single linkage chains along long batter / road / seam lines: split any cluster wider than max_extent_m
    # into split_m grid cells so every anomaly is a locatable, renderable place
    if max_extent_m:
        ids = np.unique(lab[lab > 0])
        rr, cc = np.nonzero(lab)
        lv = lab[rr, cc]
        o = np.argsort(lv, kind="stable")
        rr, cc, lv = rr[o], cc[o], lv[o]
        cut = np.r_[0, np.nonzero(np.diff(lv))[0] + 1, len(lv)]
        nxt = int(ids.max()) + 1 if len(ids) else 1
        cells = int(split_m // step)
        for a, b in zip(cut[:-1], cut[1:]):
            r_, c_ = rr[a:b], cc[a:b]
            if max(r_.max() - r_.min(), c_.max() - c_.min()) * step <= max_extent_m:
                continue
            key = (r_ // cells) * 100000 + (c_ // cells)
            _, sub = np.unique(key, return_inverse=True)
            lab[r_, c_] = nxt + sub
            nxt += int(sub.max()) + 1
    fine = np.repeat(np.repeat(lab, step, 0), step, 1)[:H, :W]
    return np.where(viol, fine, 0)


# ================================================================================================ scan
def load_master():
    M = C.MASTER
    F = {k: np.load(M / f"{k}.npy") for k in ("Z", "Zsrc", "owner", "force", "wall", "corridor", "B", "d_in", "d_out")}
    F["road_id"] = np.load(M / "road_id.npy") if (M / "road_id.npy").is_file() else None
    lines = pickle.load(open(M / "lines.pkl", "rb"))
    return F, lines


def compiled_rasters(dump_dir: Path, tiles: list[dict[str, Any]], log=print):
    """Global 1 m rasters of the compiled drawable (Zd) and collision (Zc) + per-tile border vertices."""
    import hashlib

    Zd = np.full((G.NY, G.NX), np.nan, np.float32)
    Zc = np.full((G.NY, G.NX), np.nan, np.float32)
    border = {}
    rcache = C.CACHE / "qa_raster_cache"
    rcache.mkdir(parents=True, exist_ok=True)
    reused = 0
    for t in tiles:
        rs, cs = G.tile_slice(t["ti"], t["tj"])
        n = rs.stop - rs.start
        x0, y0 = t["ti"] * G.TILE, t["tj"] * G.TILE
        p_ydr = dump_dir / f"{t['name']}.ydr.bin"
        p_ybn = dump_dir / f"{t['name']}.ybn.bin"
        _, pd = read_dump(p_ydr)
        Vd, Td, _ = merged(pd, t["origin"])
        _, pc = read_dump(p_ybn)
        Vc, Tc, _ = merged(pc)
        h = hashlib.sha1()
        h.update(f"{t['origin']}:{x0}:{y0}:{n}:r1".encode("ascii"))
        h.update(p_ydr.read_bytes())
        h.update(p_ybn.read_bytes())
        key = h.hexdigest()
        cf = rcache / f"{t['name']}.npz"
        kf = rcache / f"{t['name']}.key"
        if cf.is_file() and kf.is_file() and kf.read_text(encoding="utf-8").strip() == key:
            with np.load(cf) as d:
                zd, zc = d["zd"], d["zc"]
            reused += 1
        else:
            zd = raster_tris(Vd, Td, x0, y0, n)
            zc = raster_tris(Vc, Tc, x0, y0, n)
            np.savez(cf, zd=zd, zc=zc)
            kf.write_text(key, encoding="utf-8")
        sub = Zd[rs, cs]
        np.copyto(sub, zd, where=np.isfinite(zd))
        sub = Zc[rs, cs]
        np.copyto(sub, zc, where=np.isfinite(zc))
        border[t["name"]] = {"ydr": Vd, "ybn": Vc, "ti": t["ti"], "tj": t["tj"]}
    log(f"  rasterised {len(tiles)} compiled sectors ({len(tiles) - reused} rasterised, {reused} cached)")
    return Zd, Zc, border


def _pt_poly(P, Q):
    """Distance from every point of P (n,2) to the polyline Q (m,2), chunked."""
    A, B = Q[:-1], Q[1:]
    d = B - A
    L2 = np.maximum((d ** 2).sum(1), 1e-12)
    out = np.empty(len(P))
    for i in range(0, len(P), 256):
        p = P[i:i + 256, None, :]
        t = np.clip(((p - A) * d).sum(-1) / L2, 0, 1)
        q = A + t[..., None] * d
        out[i:i + 256] = np.sqrt(((p - q) ** 2).sum(-1)).min(1)
    return out


def tile_cracks(border: dict, log=print) -> list[dict[str, Any]]:
    """For every shared sector edge: max vertical gap between the two sides' edge polylines (ydr and ybn)."""
    by = {(b["ti"], b["tj"]): b for b in border.values()}
    out = []
    for (ti, tj), a in by.items():
        for di, dj, axis in ((1, 0, 0), (0, 1, 1)):
            b = by.get((ti + di, tj + dj))
            if b is None:
                continue
            line = (ti + 1) * G.TILE if axis == 0 else (tj + 1) * G.TILE
            for kind in ("ydr", "ybn"):
                tol = 0.02 if kind == "ybn" else 1e-3
                Va, Vb = a[kind], b[kind]
                ea = Va[np.abs(Va[:, axis] - line) <= tol]
                eb = Vb[np.abs(Vb[:, axis] - line) <= tol]
                if len(ea) < 2 or len(eb) < 2:
                    continue
                o = 1 - axis
                ea = ea[np.argsort(ea[:, o])]
                eb = eb[np.argsort(eb[:, o])]
                # crack = Hausdorff distance between the two edge polylines in the border plane (over their common
                # span): a vertical difference at equal s would read the 0.008 m collision XY quantum as a gap of
                # quantum x slope across every steep bulkhead
                lo, hi = max(ea[0, o], eb[0, o]) + 0.05, min(ea[-1, o], eb[-1, o]) - 0.05
                pa, pb = ea[:, [o, 2]], eb[:, [o, 2]]
                qa_ = pa[(pa[:, 0] >= lo) & (pa[:, 0] <= hi)]
                qb_ = pb[(pb[:, 0] >= lo) & (pb[:, 0] <= hi)]
                if not len(qa_) or not len(qb_):
                    continue
                gap, s = _pt_poly(qa_, pb), qa_[:, 0]
                gap2 = _pt_poly(qb_, pa)
                if gap2.max() > gap.max():
                    gap, s = gap2, qb_[:, 0]
                xy_off = max(float(np.abs(ea[:, axis] - line).max()), float(np.abs(eb[:, axis] - line).max()))
                k = int(np.argmax(gap)) if len(gap) else 0
                rec = {"a": G.tile_name(ti, tj), "b": G.tile_name(ti + di, tj + dj), "mesh": kind,
                       "edge_vertices": [int(len(ea)), int(len(eb))], "max_gap_m": round(float(gap.max()), 5),
                       "max_xy_offset_m": round(xy_off, 5)}
                if len(gap):
                    rec["at"] = [float(line if axis == 0 else s[k]), float(s[k] if axis == 0 else line)]
                out.append(rec)
    return out


def road_samples(Z, owner, roads, step=2.0, road_id=None):
    """Per graded road: centreline samples with grade (10 m base) and cross-slope (+-0.6 half-width). With the
    road index raster, a sample counts only where its centre and both cross-slope points lie in THIS road's own
    graded core: inside a junction box the cross-fall belongs to the crossing road's grade."""
    import shapely

    out = []
    for u, (cls, g) in enumerate(roads):
        hw = C.ROAD_CLASSES[cls]
        n = max(3, int(g.length / step) + 1)
        s = np.linspace(0, g.length, n)
        P = shapely.get_coordinates(shapely.line_interpolate_point(g, s))
        Q = shapely.get_coordinates(shapely.line_interpolate_point(g, np.minimum(s + 0.5, g.length)))
        Q0 = shapely.get_coordinates(shapely.line_interpolate_point(g, np.maximum(s - 0.5, 0)))
        tv = Q - Q0
        tv /= np.maximum(np.linalg.norm(tv, axis=1, keepdims=True), 1e-9)
        nv = np.c_[-tv[:, 1], tv[:, 0]]
        off = 0.6 * hw
        zc = C._bilinear(Z, P[:, 0], P[:, 1])
        zl = C._bilinear(Z, P[:, 0] + off * nv[:, 0], P[:, 1] + off * nv[:, 1])
        zr = C._bilinear(Z, P[:, 0] - off * nv[:, 0], P[:, 1] - off * nv[:, 1])
        cross = np.abs(zl - zr) / (2 * off) * 100
        base = max(1, int(round(10.0 / (s[1] - s[0]))))
        gr = np.full(n, 0.0)
        if n > base:
            d = np.abs(zc[base:] - zc[:-base]) / (s[base:] - s[:-base]) * 100
            gr[base // 2: base // 2 + len(d)] = d
        r = np.clip(np.round(P[:, 1] - G.Y0).astype(int), 0, G.NY - 1)
        c = np.clip(np.round(P[:, 0] - G.X0).astype(int), 0, G.NX - 1)
        rl = np.clip(np.round(P[:, 1] + off * nv[:, 1] - G.Y0).astype(int), 0, G.NY - 1)
        cl = np.clip(np.round(P[:, 0] + off * nv[:, 0] - G.X0).astype(int), 0, G.NX - 1)
        rr = np.clip(np.round(P[:, 1] - off * nv[:, 1] - G.Y0).astype(int), 0, G.NY - 1)
        cr = np.clip(np.round(P[:, 0] - off * nv[:, 0] - G.X0).astype(int), 0, G.NX - 1)
        oc = owner[r, c] > 0
        # the centre's bilinear stencil too: at a ramp's quay-edge end (bridge abutment) it would reach the berth
        c0c = np.clip(np.floor(P[:, 0] - G.X0).astype(int), 0, G.NX - 2)
        r0c = np.clip(np.floor(P[:, 1] - G.Y0).astype(int), 0, G.NY - 2)
        oc &= (owner[r0c, c0c] > 0) & (owner[r0c + 1, c0c] > 0) & (owner[r0c, c0c + 1] > 0) & (owner[r0c + 1, c0c + 1] > 0)
        if road_id is not None:
            oc &= road_id[r, c] == u + 1
        on = oc & (owner[rl, cl] > 0) & (owner[rr, cr] > 0)
        # every bilinear corner of both cross-slope points must be land: at a bulkhead the stencil would
        # otherwise interpolate toward the -4 m bed and read the quay edge as cross-fall
        for sgn in (1.0, -1.0):
            fx = P[:, 0] + sgn * off * nv[:, 0] - G.X0
            fy = P[:, 1] + sgn * off * nv[:, 1] - G.Y0
            c0_ = np.clip(np.floor(fx).astype(int), 0, G.NX - 2)
            r0_ = np.clip(np.floor(fy).astype(int), 0, G.NY - 2)
            on &= (owner[r0_, c0_] > 0) & (owner[r0_ + 1, c0_] > 0) & (owner[r0_, c0_ + 1] > 0) & (owner[r0_ + 1, c0_ + 1] > 0)
        if road_id is not None:
            on &= (road_id[rl, cl] == u + 1) & (road_id[rr, cr] == u + 1)
        # grade over the 10 m base only where both ends are on this road's own graded core on land (an end on the
        # water side of a bridge abutment or inside another road's junction box is not this road's grade)
        if n > base:
            ok = np.zeros(n, bool)
            ok[base // 2: base // 2 + n - base] = oc[base:] & oc[:-base]
            gr = np.where(ok, gr, 0.0)
        out.append({"cls": cls, "P": P, "grade": gr, "cross": cross, "on": on, "r": r, "c": c})
    return out


def ring_plane(A, m, r_in: int = 15, r_out: int = 35):
    """Height at each node of the least-squares plane through the masked nodes of its 15-35 m ring (box annulus),
    and the ring weight. 'Below the ring' is measured against this plane, so a uniform slope (including a
    half-ring that only sees the uphill side at a waterfront) scores 0, while bowls and V-troughs still score."""
    H, W = A.shape
    rr, cc = np.mgrid[0:H, 0:W].astype(np.float64)
    mw = np.asarray(m, np.float64)
    Am = np.where(m, A, 0.0).astype(np.float64)

    def ann(X):
        return G.box_sum(X, r_out) - G.box_sum(X, r_in)

    S, Sx, Sy = ann(mw), ann(cc * mw), ann(rr * mw)
    Sxx, Sxy, Syy = ann(cc * cc * mw), ann(cc * rr * mw), ann(rr * rr * mw)
    Sz, Sxz, Syz = ann(Am), ann(cc * Am), ann(rr * Am)
    sx, sy = Sx - cc * S, Sy - rr * S
    sxx = Sxx - 2 * cc * Sx + cc * cc * S
    syy = Syy - 2 * rr * Sy + rr * rr * S
    sxy = Sxy - cc * Sy - rr * Sx + cc * rr * S
    sxz, syz = Sxz - cc * Sz, Syz - rr * Sz
    det = S * (sxx * syy - sxy * sxy) - sx * (sx * syy - sxy * sy) + sy * (sx * sxy - sxx * sy)
    na = Sz * (sxx * syy - sxy * sxy) - sx * (sxz * syy - sxy * syz) + sy * (sxz * sxy - sxx * syz)
    ok = np.abs(det) > 1e-6 * np.maximum(S, 1) ** 3
    a = np.where(ok, na / np.where(ok, det, 1.0), Sz / np.maximum(S, 1))
    return a.astype(np.float32), S


def ring_plane_tiled(Z, m, tile: int = 1024, pad: int = 36):
    H, W = Z.shape
    out = np.full((H, W), np.nan, np.float32)
    wt = np.zeros((H, W), np.float32)
    for r0 in range(0, H, tile):
        for c0 in range(0, W, tile):
            rs = slice(max(r0 - pad, 0), min(r0 + tile + pad, H))
            cs = slice(max(c0 - pad, 0), min(c0 + tile + pad, W))
            mm = m[rs, cs]
            if not mm.any():
                continue
            a, S = ring_plane(Z[rs, cs], mm)
            ir = slice(r0 - rs.start, r0 - rs.start + min(tile, H - r0))
            ic = slice(c0 - cs.start, c0 - cs.start + min(tile, W - c0))
            out[r0:r0 + tile, c0:c0 + tile] = a[ir, ic]
            wt[r0:r0 + tile, c0:c0 + tile] = S[ir, ic]
    return out, wt


def own_src_fields(Zsrc, owner, pad: int = 40):
    """Per piece, on the owner's own cleaned real DEM: slope (deg), 6 m drop, 15-35 m ring mean, grade - all
    computed from same-owner nodes only."""
    import hashlib

    H, W = owner.shape
    use_cache = (H == G.NY and W == G.NX)
    if use_cache:
        h = hashlib.sha1()
        h.update(f"own_src_v1:{pad}".encode("ascii"))
        h.update(np.ascontiguousarray(Zsrc).view(np.uint8))
        h.update(np.ascontiguousarray(owner).view(np.uint8))
        key = h.hexdigest()
        cpath = C.CACHE / "qa_own_src.npz"
        kpath = C.CACHE / "qa_own_src.key"
        if cpath.is_file() and kpath.is_file() and kpath.read_text(encoding="utf-8").strip() == key:
            with np.load(cpath) as d:
                return d["sl"], d["drop"], d["ring"], d["grade"]
    sl = np.zeros((H, W), np.float32)
    drop = np.zeros((H, W), np.float32)
    ring = np.full((H, W), np.nan, np.float32)
    grade = np.zeros((H, W), np.float32)
    rows_any = {}
    for k in np.unique(owner[owner > 0]):
        mk = owner == k
        rr = np.nonzero(mk.any(1))[0]
        cc = np.nonzero(mk.any(0))[0]
        rs = slice(max(rr[0] - pad, 0), min(rr[-1] + pad + 1, H))
        cs = slice(max(cc[0] - pad, 0), min(cc[-1] + pad + 1, W))
        m = mk[rs, cs]
        A = np.where(m, Zsrc[rs, cs], 0).astype(np.float32)
        gs = []
        for ax in (0, 1):
            f = np.zeros_like(A)
            b = np.zeros_like(A)
            vf = np.zeros(A.shape, bool)
            vb = np.zeros(A.shape, bool)
            if ax == 1:
                f[:, :-1] = A[:, 1:] - A[:, :-1]
                vf[:, :-1] = m[:, 1:] & m[:, :-1]
                b[:, 1:] = A[:, 1:] - A[:, :-1]
                vb[:, 1:] = m[:, 1:] & m[:, :-1]
            else:
                f[:-1] = A[1:] - A[:-1]
                vf[:-1] = m[1:] & m[:-1]
                b[1:] = A[1:] - A[:-1]
                vb[1:] = m[1:] & m[:-1]
            n = vf.astype(np.float32) + vb
            gs.append(np.where(n > 0, (np.where(vf, f, 0) + np.where(vb, b, 0)) / np.maximum(n, 1), 0))
        g = np.hypot(gs[0], gs[1])
        d = G.window_max(np.where(m, A, -1e9), 6) - G.window_min(np.where(m, A, 1e9), 6)
        rg, wn = ring_plane(A, m)
        rg = np.where(wn > 200, rg, np.nan)
        sl[rs, cs][m] = np.degrees(np.arctan(g))[m]
        grade[rs, cs][m] = g[m]
        drop[rs, cs][m] = d[m]
        ring[rs, cs][m] = rg[m]
    if use_cache:
        C.CACHE.mkdir(parents=True, exist_ok=True)
        np.savez(cpath, sl=sl, drop=drop, ring=ring, grade=grade)
        kpath.write_text(key, encoding="utf-8")
    return sl, drop, ring, grade


def scan(Zd, Zc, F, lines, cracks, log=print) -> dict[str, Any]:
    Z, Zsrc, owner = F["Z"], F["Zsrc"], F["owner"]
    land = owner > 0
    covered = np.isfinite(Zd)
    Zm = np.where(covered, Zd, Z)
    d_in = F["d_in"].astype(np.float32)
    d_out = F["d_out"].astype(np.float32)
    B = F["B"].astype(np.float32)
    wall3 = G.window_max(F["wall"].astype(np.uint8), 2) > 0
    viol: dict[str, np.ndarray] = {}
    sev: dict[str, np.ndarray] = {}
    geo: dict[str, np.ndarray] = {}

    def slope_drop(A):
        gx, gy = G.gradient(A)
        sl = np.degrees(np.arctan(np.hypot(gx, gy)))
        drop = G.window_max(A, 6) - G.window_min(A, 6)
        return sl, drop

    sl, drop = slope_drop(Zm)
    # real-geology reference: each node's OWN piece DEM only (no differences across seams - a seam jump is the
    # compiler's to resolve, never geology)
    sls, drops, rings, grade_s = own_src_fields(Zsrc, owner)
    # seam band
    adj_lines = [g for g in lines["adjacency"].values()]
    seam = G.rasterize([(g.buffer(3.0), 1) for g in adj_lines], slice(0, G.NY), slice(0, G.NX), dtype=np.uint8) > 0
    inland = land & (d_in > 2.0)
    # CLIFF_WATERFALL
    d2 = G.window_max(Zm, 1) - G.window_min(Zm, 1)
    cliff = inland & ~wall3 & (((sl > 42) & (drop > 5.0)) | (seam & (d2 > 2.0)))
    viol["CLIFF_WATERFALL"] = cliff
    sev["CLIFF_WATERFALL"] = np.where(seam & (d2 > 2.0), np.maximum(drop, 5.0 * d2 / 2.0), drop)
    geo["CLIFF_WATERFALL"] = G.window_max(((sls > 42) & (drops > 5.0)).astype(np.uint8), 6) > 0
    # PIT_CRATER (ring mean over land, 15-35 m)
    ring, wring = ring_plane_tiled(Zm, land)
    rail = [g for c_, g in lines.get("rail", [])]
    trench = (F["corridor"] == list(C.ROAD_CLASSES).index("expressway") + 1)
    trench = G.window_max(trench.astype(np.uint8), 10) > 0
    depth = (ring - Zm).astype(np.float32)
    pit = land & (d_in > 15) & (wring > 200) & (depth > 1.5) & ~trench & ~wall3
    viol["PIT_CRATER"] = pit
    sev["PIT_CRATER"] = depth
    geo["PIT_CRATER"] = G.window_max((land & ((rings - np.where(land, Zsrc, 0)) > 1.5)).astype(np.uint8), 4) > 0
    del ring, rings
    # INLAND_FLOOD
    beach_strip = (B > 0.5) & (d_in < 15)
    fl = land & (Zm < 0.4) & ~beach_strip
    viol["INLAND_FLOOD"] = fl
    sev["INLAND_FLOOD"] = (0.4 - Zm)
    geo["INLAND_FLOOD"] = np.zeros_like(fl)          # the compiler owns every inland height floor
    # SEAM_STEP
    gx, gy = G.gradient(Zm)
    grade = np.hypot(gx, gy)
    st = np.zeros(Zm.shape, np.float32)
    for ax in (0, 1):
        d = np.zeros(Zm.shape, np.float32)
        if ax == 0:
            d[:, 1:-1] = Zm[:, 2:] - Zm[:, :-2]
            tr = np.zeros_like(d)
            tr[:, 3:-3] = 0.5 * (d[:, 1:-5] + d[:, 5:-1])
        else:
            d[1:-1] = Zm[2:] - Zm[:-2]
            tr = np.zeros_like(d)
            tr[3:-3] = 0.5 * (d[1:-5] + d[5:-1])
        st = np.maximum(st, np.abs(d - tr))
    # the 2 m step stencil reaches 3 nodes: keep it on land-only differences (no reading the bulkhead drop)
    ss = seam & land & (d_in > 4.0) & ~wall3 & ((st > 0.30) | (grade > 0.12))
    viol["SEAM_STEP"] = ss
    sev["SEAM_STEP"] = np.maximum(st / 0.30, grade / 0.12) * 0.30
    geo["SEAM_STEP"] = (G.window_max((grade_s > 0.12).astype(np.uint8), 3) > 0) & (st <= 0.30)
    # ROAD_SLANT_OR_GRADE (sampled on the graded centrelines)
    rd = np.zeros(Zm.shape, bool)
    rsev = np.zeros(Zm.shape, np.float32)
    road_stats = {}
    samples = road_samples(Zm, owner, lines["roads"], road_id=F.get("road_id"))
    for smp in samples:
        bad = smp["on"] & ((smp["cross"] > 8.0) | (smp["grade"] > 13.0))
        rd[smp["r"][bad], smp["c"][bad]] = True
        v = np.maximum(smp["cross"], smp["grade"] * 8.0 / 13.0)
        np.maximum.at(rsev, (smp["r"][bad], smp["c"][bad]), v[bad].astype(np.float32))
        rs_ = road_stats.setdefault(smp["cls"], {"samples": 0, "max_cross_pct": 0.0, "max_grade_pct": 0.0,
                                                  "p99_cross_pct": [], "p99_grade_pct": []})
        on = smp["on"]
        rs_["samples"] += int(on.sum())
        if on.any():
            rs_["max_cross_pct"] = max(rs_["max_cross_pct"], float(smp["cross"][on].max()))
            rs_["max_grade_pct"] = max(rs_["max_grade_pct"], float(smp["grade"][on].max()))
            rs_["p99_cross_pct"].append(smp["cross"][on])
            rs_["p99_grade_pct"].append(smp["grade"][on])
    for k, v in road_stats.items():
        v["p99_cross_pct"] = round(float(np.percentile(np.concatenate(v["p99_cross_pct"]), 99)), 2) if v["p99_cross_pct"] else 0
        v["p99_grade_pct"] = round(float(np.percentile(np.concatenate(v["p99_grade_pct"]), 99)), 2) if v["p99_grade_pct"] else 0
        v["max_cross_pct"] = round(v["max_cross_pct"], 2)
        v["max_grade_pct"] = round(v["max_grade_pct"], 2)
    viol["ROAD_SLANT_OR_GRADE"] = rd
    sev["ROAD_SLANT_OR_GRADE"] = rsev
    geo["ROAD_SLANT_OR_GRADE"] = np.zeros_like(rd)
    # TILE_CRACK
    tc = np.zeros(Zm.shape, bool)
    tsev = np.zeros(Zm.shape, np.float32)
    for c_ in cracks:
        if c_["max_gap_m"] > TH["TILE_CRACK"] and "at" in c_:
            r = int(round(c_["at"][1] - G.Y0))
            c2 = int(round(c_["at"][0] - G.X0))
            tc[r, c2] = True
            tsev[r, c2] = max(tsev[r, c2], c_["max_gap_m"])
    viol["TILE_CRACK"] = tc
    sev["TILE_CRACK"] = tsev
    geo["TILE_CRACK"] = np.zeros_like(tc)
    # COAST_CLIFF on the ring
    ring_lines = [g for c_, g in lines["roads"] if c_ == "coastal_ring"]
    near_ring = G.rasterize([(g.buffer(40.0), 1) for g in ring_lines], slice(0, G.NY), slice(0, G.NX), dtype=np.uint8) > 0
    edge = land & (d_in <= 1.5)
    # lip = highest ground within 6 m of the edge above the water surface (Z = 0); the carved bed below the
    # bulkhead is under water and is not part of the visible drop
    lmax = G.window_max(np.where(land, Zm, -1e9).astype(np.float32), 6)
    lip = np.where(edge, lmax, 0).astype(np.float32)
    cc_ = edge & near_ring & (lip > 6.0)
    viol["COAST_CLIFF"] = cc_
    sev["COAST_CLIFF"] = lip
    geo["COAST_CLIFF"] = np.zeros_like(cc_)
    # MESH_ERROR_SPIKE (drawable and collision)
    ed = np.where(covered, np.abs(Zd - Z), 0)
    ec = np.where(np.isfinite(Zc), np.abs(Zc - Z), 0)
    me = np.maximum(ed, ec)
    viol["MESH_ERROR_SPIKE"] = me > 0.5
    sev["MESH_ERROR_SPIKE"] = me
    geo["MESH_ERROR_SPIKE"] = np.zeros(me.shape, bool)
    acc = {"ydr_vs_master": {"mean_m": round(float(ed[covered].mean()), 4), "p99_m": round(float(np.percentile(ed[covered], 99)), 4),
                             "max_m": round(float(ed[covered].max()), 4)},
           "ybn_vs_master": {"mean_m": round(float(ec[np.isfinite(Zc)].mean()), 4),
                             "p99_m": round(float(np.percentile(ec[np.isfinite(Zc)], 99)), 4),
                             "max_m": round(float(ec[np.isfinite(Zc)].max()), 4)},
           "uncovered_nodes_in_compiled_tiles": int((~covered & tile_mask(F)).sum())}
    log(f"  accuracy {acc}")

    # ---------------------------------------------------------------- clusters
    anomalies = []
    lm_names = _landmass_names()
    for cls in CLASSES:
        v = viol[cls]
        if not v.any():
            continue
        lab = cluster(v)
        ids = lab[v]
        rr, cc = np.nonzero(v)
        sv = sev[cls][v]
        gg = geo[cls][v]
        order = np.argsort(ids, kind="stable")
        ids, rr, cc, sv, gg = ids[order], rr[order], cc[order], sv[order], gg[order]
        cut = np.nonzero(np.diff(ids))[0] + 1
        for a, b in zip(np.r_[0, cut], np.r_[cut, len(ids)]):
            k = a + int(np.argmax(sv[a:b]))
            x, y = int(cc[k] + G.X0), int(rr[k] + G.Y0)
            o = int(owner[rr[k], cc[k]])
            anomalies.append({"class": cls, "nodes": int(b - a), "worst_xy": [x, y],
                              "bbox": [int(cc[a:b].min() + G.X0), int(rr[a:b].min() + G.Y0),
                                       int(cc[a:b].max() + G.X0), int(rr[a:b].max() + G.Y0)],
                              "severity": round(float(sv[k]), 3), "score": round(float(sv[k]) / TH[cls], 3),
                              "geology_fraction": round(float(gg[a:b].mean()), 3),
                              "landmass": lm_names.get(o, "water"),
                              "z_m": round(float(Zm[rr[k], cc[k]]), 2), "z_src_m": round(float(Zsrc[rr[k], cc[k]]), 2)
                              if np.isfinite(Zsrc[rr[k], cc[k]]) else None,
                              "_n": (rr[a:b].astype(np.int32), cc[a:b].astype(np.int32))})
    for a in anomalies:
        a["status"] = "REAL_GEOLOGY" if a["geology_fraction"] >= 0.5 else "COMPILER_FAILURE"
    anomalies.sort(key=lambda a: (a["status"] != "COMPILER_FAILURE", -a["score"]))
    for i, a in enumerate(anomalies, 1):
        a["id"] = f"ANOM_{i:04d}"
    score = {cls: {"clusters": sum(a["class"] == cls for a in anomalies),
                   "compiler_failures": sum(a["class"] == cls and a["status"] == "COMPILER_FAILURE" for a in anomalies),
                   "real_geology": sum(a["class"] == cls and a["status"] == "REAL_GEOLOGY" for a in anomalies),
                   "violating_nodes": int(viol[cls].sum())} for cls in CLASSES}
    probes = probe_table(Zm, F, samples, viol, geo, anomalies)
    for a in anomalies:
        a.pop("_n", None)
    return {"accuracy": acc, "scorecard": score, "anomalies": anomalies, "probes": probes, "road_stats": road_stats,
            "tile_cracks": {"edges_checked": len(cracks), "max_gap_ydr_m": max([c_["max_gap_m"] for c_ in cracks if c_["mesh"] == "ydr"] or [0]),
                            "max_gap_ybn_m": max([c_["max_gap_m"] for c_ in cracks if c_["mesh"] == "ybn"] or [0]),
                            "edges": cracks},
            "_fields": {"slope": sl.astype(np.float32), "viol": viol, "Zm": Zm}}


def tile_mask(F):
    m = np.zeros(F["owner"].shape, bool)
    for ti in G.TI:
        for tj in G.TJ:
            rs, cs = G.tile_slice(ti, tj)
            if (F["owner"][rs, cs] > 0).any():
                m[rs, cs] = True
    return m


def _landmass_names():
    world = pickle.load(open(C.CACHE / "world_geometry.pkl", "rb"))
    return {k + 1: p["lm"] for k, p in enumerate(world["pieces"])}


def probe_table(Zm, F, samples, viol, geo, anomalies, r=60):
    owner = F["owner"]
    gx, gy = G.gradient(Zm)
    sl = np.degrees(np.arctan(np.hypot(gx, gy)))
    lm_names = _landmass_names()
    out = []
    for pid, (x, y) in PROBES.items():
        rr, cc = int(y - G.Y0), int(x - G.X0)
        win = (slice(max(rr - r, 0), rr + r + 1), slice(max(cc - r, 0), cc + r + 1))
        o = owner[win]
        land = o > 0
        z = Zm[win]
        o0 = int(owner[rr, cc])
        if o0 == 0 and land.any():
            vals, cnt = np.unique(o[land], return_counts=True)
            o0 = int(vals[np.argmax(cnt)])
        zz = z[land] if land.any() else z.ravel()
        cross = 0.0
        for smp in samples:
            m = smp["on"] & (np.abs(smp["P"][:, 0] - x) <= r) & (np.abs(smp["P"][:, 1] - y) <= r)
            if m.any():
                cross = max(cross, float(smp["cross"][m].max()))
        # an anomaly touches the probe when any of its violating nodes lies inside the probe window
        hits = [a for a in anomalies if a["bbox"][0] - r <= x <= a["bbox"][2] + r and a["bbox"][1] - r <= y <= a["bbox"][3] + r
                and ((np.abs(a["_n"][0] - rr) <= r) & (np.abs(a["_n"][1] - cc) <= r)).any()]
        fails = sorted({a["class"] for a in hits if a["status"] == "COMPILER_FAILURE"})
        geos = sorted({a["class"] for a in hits if a["status"] == "REAL_GEOLOGY"})
        status = "FAIL " + "+".join(fails) if fails else ("PASS (real geology: " + "+".join(geos) + ")" if geos else "PASS")
        out.append({"id": f"PROBE_{pid:03d}", "xy": [x, y], "landmass": lm_names.get(o0, "water"),
                    "z_min_m": round(float(zz.min()), 2), "z_max_m": round(float(zz.max()), 2),
                    "max_slope_deg": round(float(sl[win][land].max()) if land.any() else 0.0, 1),
                    "road_cross_slope_pct": round(cross, 2), "status": status,
                    "anomalies": [a["id"] for a in hits]})
    return out
