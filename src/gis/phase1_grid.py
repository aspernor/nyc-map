"""Phase 1 terrain: the unified 1 m layout grid + numpy-only raster helpers (no scipy in the build venv).

Grid: nodes at integer layout metres, x in [X0, X0 + NX - 1], y in [Y0, Y0 + NY - 1]; array row r is y = Y0 + r
(south -> north), column c is x = X0 + c. 512 m sectors: tile (i, j) spans x in [512 i, 512 (i + 1)],
y in [512 j, 512 (j + 1)] and owns the 513 x 513 nodes on and inside its border (border nodes are shared).
"""
from __future__ import annotations

from typing import Iterable

import numpy as np

TILE = 512
TI = range(-4, 5)          # x tiles: [-2048, 2560]
TJ = range(-5, 6)          # y tiles: [-2560, 3072]
X0, Y0 = TI[0] * TILE, TJ[0] * TILE
NX = len(TI) * TILE + 1
NY = len(TJ) * TILE + 1
COARSE = 4                 # coarse grid step (m) for wide, smooth fields


def tile_name(i: int, j: int) -> str:
    return f"rome_terr_x{i:+03d}_y{j:+03d}"


def tile_slice(i: int, j: int, margin: int = 0) -> tuple[slice, slice]:
    """Row/col slices of the master grid for tile (i, j) incl. both borders, grown by margin nodes (clipped)."""
    c0 = i * TILE - X0 - margin
    r0 = j * TILE - Y0 - margin
    return (slice(max(r0, 0), min(r0 + TILE + 1 + 2 * margin, NY)),
            slice(max(c0, 0), min(c0 + TILE + 1 + 2 * margin, NX)))


def node_xy(rs: slice, cs: slice) -> tuple[np.ndarray, np.ndarray]:
    return np.arange(cs.start, cs.stop) + X0, np.arange(rs.start, rs.stop) + Y0


def window_slices(bounds: tuple[float, float, float, float], margin: float = 0.0) -> tuple[slice, slice]:
    x0, y0, x1, y1 = bounds
    c0 = int(np.floor(x0 - margin)) - X0
    c1 = int(np.ceil(x1 + margin)) - X0 + 1
    r0 = int(np.floor(y0 - margin)) - Y0
    r1 = int(np.ceil(y1 + margin)) - Y0 + 1
    return slice(max(r0, 0), min(r1, NY)), slice(max(c0, 0), min(c1, NX))


# ------------------------------------------------------------------------------------------------ rasterize
def rasterize(shapes: Iterable, rs: slice, cs: slice, *, step: float = 1.0, fill: int = 0, dtype=np.int32,
              all_touched: bool = False) -> np.ndarray:
    """Burn (geometry, value) pairs at node centres of the (rs, cs) window of a grid with spacing `step`
    whose node (0, 0) is at (X0, Y0). Returns a south-up array (row 0 = southmost)."""
    from affine import Affine
    from rasterio.features import rasterize as rr

    h, w = rs.stop - rs.start, cs.stop - cs.start
    shapes = [(g, v) for g, v in shapes if g is not None and not g.is_empty]
    if not shapes or h <= 0 or w <= 0:
        return np.full((max(h, 0), max(w, 0)), fill, dtype)
    x_left = X0 + cs.start * step - step / 2
    y_top = Y0 + (rs.stop - 1) * step + step / 2
    tf = Affine(step, 0, x_left, 0, -step, y_top)
    a = rr(shapes, out_shape=(h, w), transform=tf, fill=fill, dtype=dtype, all_touched=all_touched)
    return a[::-1].copy()


# ------------------------------------------------------------------------------------------------ filters
def box_sum(a: np.ndarray, r: int) -> np.ndarray:
    """Sum over a (2r+1)^2 window, zero padded, same shape (integral image)."""
    a = np.asarray(a, np.float64)
    p = np.pad(a, ((r + 1, r), (r + 1, r)))
    s = p.cumsum(0).cumsum(1)
    k = 2 * r + 1
    return (s[k:, k:] - s[:-k, k:] - s[k:, :-k] + s[:-k, :-k])


def masked_mean(a: np.ndarray, m: np.ndarray, r: int) -> tuple[np.ndarray, np.ndarray]:
    """Mean of a over mask m in a (2r+1)^2 window; returns (mean, weight)."""
    m = m.astype(np.float64)
    w = box_sum(m, r)
    s = box_sum(np.where(m > 0, a, 0.0), r)
    return (s / np.maximum(w, 1e-9)).astype(np.float32), w


def window_max(a: np.ndarray, r: int) -> np.ndarray:
    out = a.copy()
    for ax in (0, 1):
        b = out.copy()
        for k in range(1, r + 1):
            sl_a = [slice(None)] * 2
            sl_b = [slice(None)] * 2
            sl_a[ax], sl_b[ax] = slice(k, None), slice(None, -k)
            np.maximum(b[tuple(sl_a)], out[tuple(sl_b)], out=b[tuple(sl_a)])
            np.maximum(b[tuple(sl_b)], out[tuple(sl_a)], out=b[tuple(sl_b)])
        out = b
    return out


def window_min(a: np.ndarray, r: int) -> np.ndarray:
    return -window_max(-a, r)


def smoothstep(x):
    x = np.clip(x, 0.0, 1.0)
    return x * x * (3 - 2 * x)


def ease_ramp(x, e: float = 0.2):
    """C1 ramp 0 -> 1 on [0, 1]: linear middle with parabolic ease-in/out over a fraction e at each end.
    Peak slope 1 / (1 - e) (1.25 for e = 0.2) against smoothstep's 1.5, so a blend band of a given width
    bridges a 20 % larger jump at the same maximum grade."""
    x = np.clip(x, 0.0, 1.0)
    k = 1.0 / (2.0 * e * (1.0 - e))
    return np.where(x < e, k * x * x, np.where(x > 1.0 - e, 1.0 - k * (1.0 - x) ** 2, (x - e / 2.0) / (1.0 - e)))


def lipschitz_cut(Z: np.ndarray, movable: np.ndarray, g: float, *, sweeps: int = 3) -> np.ndarray:
    """Largest surface <= Z whose movable nodes rise at most g per metre above any 8-neighbour (chamfer
    forward/backward sweeps; fixed nodes keep their height and act as sources; +inf nodes impose nothing).
    Cut-only: it removes compiler-made cliffs by lowering their high side, never by filling."""
    Z = np.array(Z, np.float32, copy=True)
    if not movable.any():
        return Z
    rows, cols = np.nonzero(movable)
    r0, r1 = max(rows.min() - 1, 0), min(rows.max() + 2, Z.shape[0])
    c0, c1 = max(cols.min() - 1, 0), min(cols.max() + 2, Z.shape[1])
    A = Z[r0:r1, c0:c1]
    M = movable[r0:r1, c0:c1]
    H, W = A.shape
    gd = np.float32(g * np.sqrt(2.0))
    g = np.float32(g)
    ramp = np.arange(W, dtype=np.float32) * g

    def row_update(r, nb):
        cand = nb + g
        np.minimum(cand[1:], nb[:-1] + gd, out=cand[1:])
        np.minimum(cand[:-1], nb[1:] + gd, out=cand[:-1])
        return cand

    for _ in range(sweeps):
        for order in (range(H), range(H - 1, -1, -1)):
            prev = None
            fwd = order.step > 0
            for r in order:
                m = M[r]
                if not m.any():
                    prev = A[r]
                    continue
                row = A[r]
                if prev is not None:
                    row = np.where(m, np.minimum(row, row_update(r, prev)), row)
                if fwd:
                    acc = np.minimum.accumulate(row - ramp) + ramp
                else:
                    acc = (np.minimum.accumulate((row + ramp)[::-1]))[::-1] - ramp
                row = np.where(m, np.minimum(row, acc), row).astype(np.float32)
                A[r] = row
                prev = row
    Z[r0:r1, c0:c1] = A
    return Z


# ------------------------------------------------------------------------------------------------ distance
def edt(F: np.ndarray, cap: int, *, feature: bool = False):
    """Exact Euclidean distance (in cells) from every cell to the nearest True cell of F, capped at cap + 1.
    Row pass by running index scans, column pass over a +-cap window. With feature=True also returns the
    (row, col) of that nearest feature cell (-1 where none within cap)."""
    F = np.asarray(F, bool)
    H, W = F.shape
    big = cap + 1
    idx = np.arange(W)
    last = np.where(F, idx[None, :], -10 ** 7)
    last = np.maximum.accumulate(last, axis=1)
    nxt = np.where(F, idx[None, :], 10 ** 7)
    nxt = np.minimum.accumulate(nxt[:, ::-1], axis=1)[:, ::-1]
    dl, dn = idx[None, :] - last, nxt - idx[None, :]
    g = np.minimum(np.minimum(dl, dn), big).astype(np.float32)
    best = g * g
    if feature:
        fc = np.where(dl <= dn, last, nxt).astype(np.int32)
        fc[g >= big] = -1
        br = np.where(g < big, np.arange(H)[:, None], -1).astype(np.int32)
        bc = fc.copy()
    g2 = g * g
    for k in range(1, min(cap, H - 1) + 1):
        kk = float(k * k)
        # candidate from row r + k for rows [0, H - k)
        cand = g2[k:] + kk
        m = cand < best[:-k]
        if m.any():
            best[:-k][m] = cand[m]
            if feature:
                rr_ = np.broadcast_to(np.arange(k, H)[:, None], m.shape)
                br[:-k][m] = rr_[m]
                bc[:-k][m] = fc[k:][m]
        cand = g2[:-k] + kk
        m = cand < best[k:]
        if m.any():
            best[k:][m] = cand[m]
            if feature:
                rr_ = np.broadcast_to(np.arange(0, H - k)[:, None], m.shape)
                br[k:][m] = rr_[m]
                bc[k:][m] = fc[:-k][m]
    d = np.sqrt(best)
    d = np.minimum(d, big)
    if feature:
        far = d >= big
        br[far] = -1
        bc[far] = -1
        return d, br, bc
    return d


def distance_m(F: np.ndarray, cap_m: float, *, fine_cap: int = 10, coarse: int = COARSE) -> np.ndarray:
    """Distance in metres (1 m grid) to the nearest True node: exact up to fine_cap, then from a coarse
    (coarse x coarse block-any) exact EDT, bilinearly upsampled. Capped at cap_m."""
    F = np.asarray(F, bool)
    H, W = F.shape
    d = edt(F, fine_cap)
    if cap_m <= fine_cap:
        return np.minimum(d, cap_m).astype(np.float32)
    hc, wc = -(-H // coarse), -(-W // coarse)
    pad = np.zeros((hc * coarse, wc * coarse), bool)
    pad[:H, :W] = F
    Fc = pad.reshape(hc, coarse, wc, coarse).any(axis=(1, 3))
    dc = edt(Fc, int(np.ceil(cap_m / coarse)) + 1) * coarse
    up = upsample(dc, H, W, coarse)
    out = np.where(d <= fine_cap, d, np.maximum(up, fine_cap))
    return np.minimum(out, cap_m).astype(np.float32)


def upsample(a: np.ndarray, H: int, W: int, step: int) -> np.ndarray:
    """Bilinear upsample of a coarse array whose cell k centre sits at fine index k*step + (step-1)/2."""
    hc, wc = a.shape
    fy = (np.arange(H) - (step - 1) / 2) / step
    fx = (np.arange(W) - (step - 1) / 2) / step
    y0 = np.clip(np.floor(fy).astype(int), 0, hc - 1)
    x0 = np.clip(np.floor(fx).astype(int), 0, wc - 1)
    y1, x1 = np.minimum(y0 + 1, hc - 1), np.minimum(x0 + 1, wc - 1)
    ty = np.clip(fy - y0, 0, 1)[:, None]
    tx = np.clip(fx - x0, 0, 1)[None, :]
    a = a.astype(np.float32)
    top = a[y0][:, x0] * (1 - tx) + a[y0][:, x1] * tx
    bot = a[y1][:, x0] * (1 - tx) + a[y1][:, x1] * tx
    return (top * (1 - ty) + bot * ty).astype(np.float32)


def upsample_nodes(a: np.ndarray, H: int, W: int, step: int) -> np.ndarray:
    """Bilinear upsample of a coarse *node* array (coarse node k at fine node k*step) to H x W fine nodes."""
    hc, wc = a.shape
    fy = np.arange(H) / step
    fx = np.arange(W) / step
    y0 = np.clip(np.floor(fy).astype(int), 0, hc - 1)
    x0 = np.clip(np.floor(fx).astype(int), 0, wc - 1)
    y1, x1 = np.minimum(y0 + 1, hc - 1), np.minimum(x0 + 1, wc - 1)
    ty = np.clip(fy - y0, 0, 1)[:, None].astype(np.float32)
    tx = np.clip(fx - x0, 0, 1)[None, :].astype(np.float32)
    a = a.astype(np.float32)
    top = a[y0][:, x0] * (1 - tx) + a[y0][:, x1] * tx
    bot = a[y1][:, x0] * (1 - tx) + a[y1][:, x1] * tx
    return (top * (1 - ty) + bot * ty).astype(np.float32)


# ------------------------------------------------------------------------------------------------ inpainting
def harmonic_fill(Z: np.ndarray, hole: np.ndarray, *, iters: int = 400, search: float = 400.0) -> np.ndarray:
    """Fill hole cells: inverse-distance seed (GDAL FillNodata) then Jacobi relaxation of Laplace's equation
    with the non-hole cells as Dirichlet boundary (multigrid-free; the seed makes few iterations enough)."""
    from rasterio.fill import fillnodata

    hole = np.asarray(hole, bool)
    if not hole.any():
        return Z
    Z = Z.astype(np.float32).copy()
    valid = ~hole & np.isfinite(Z)
    seed = fillnodata(np.where(valid, Z, 0).astype(np.float32), mask=valid.astype(np.uint8),
                      max_search_distance=search, smoothing_iterations=0)
    Z[hole] = seed[hole]
    rows, cols = np.nonzero(hole)
    r0, r1 = max(rows.min() - 1, 0), min(rows.max() + 2, Z.shape[0])
    c0, c1 = max(cols.min() - 1, 0), min(cols.max() + 2, Z.shape[1])
    sub = Z[r0:r1, c0:c1]
    h = hole[r0:r1, c0:c1]
    for _ in range(iters):
        p = np.pad(sub, 1, mode="edge")
        avg = 0.25 * (p[:-2, 1:-1] + p[2:, 1:-1] + p[1:-1, :-2] + p[1:-1, 2:])
        sub = np.where(h, avg, sub)
    Z[r0:r1, c0:c1] = sub
    return Z


def gradient(Z: np.ndarray, step: float = 1.0) -> tuple[np.ndarray, np.ndarray]:
    """Central differences (one-sided at the edges): dZ/dx (along columns), dZ/dy (along rows)."""
    gy, gx = np.gradient(Z.astype(np.float32), step)
    return gx, gy
