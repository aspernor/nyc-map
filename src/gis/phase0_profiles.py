"""Cross-section profiles and sweeps for the Phase 0 infrastructure, built to the construction grammar measured
from vanilla GTA V map pieces (tools/mapstudy; numbers in the gta_construction_spec note):

* real structural depth: bridge decks are a slab + fascia + box girder (1.4 m), never a plane;
* chamfered arrises (30-50 mm) so edges catch light;
* human-scale steps: 0.15 m kerbs, 0.86 m Jersey parapets, rails 0.16 m proud of the sleepers;
* walls with relief: coping band, pilasters, battered face, footing toe;
* every edge drops a skirt into the ground, nothing floats.

Pure numpy (no bpy), so the Blender script and the tests share it.

Profile convention: a list of points ``(u, v, ref)``. ``u`` is metres across the centreline, positive to the
LEFT of the direction of travel; ``v`` is metres added to ``ref``, which names an entry of the ``refs`` dict given
to :func:`sweep`: an array with one z per station, or a callable ``f(u) -> z per station`` (ground under the
point, the road plane at that offset, ...). ``u`` may also be an array (one value per station). Faces come out
with their normals on the left of the profile's direction of travel in a (u right, v up) plot, so a profile
walked clockwise in that plot has outward normals.
"""
from __future__ import annotations

from typing import Callable

import numpy as np

CHAMFER = 0.03

# Jersey (New Jersey shape) safety barrier, traffic face at u=0, outward = +u: 75 mm toe, 55 deg face to 0.33 m,
# 84 deg face to 0.81 m, chamfered 0.86 m top, vertical back at 0.61 m.
JERSEY = [(0.0, 0.0), (0.0, 0.075), (0.18, 0.33), (0.255, 0.81), (0.285, 0.86), (0.58, 0.86), (0.61, 0.83)]
JERSEY_W, JERSEY_H = 0.61, 0.86

DECK_DEPTH = 1.4          # deck top to box-girder bottom
FASCIA_DEPTH = 0.8        # deck top to the cantilever soffit / fascia bottom
CANTILEVER = 1.4          # fascia outer face to the top of the web
KERB_H, KERB_TOP = 0.15, 0.30
SIDEWALK_W = 2.0
SKIRT = 0.3               # skirts reach this far below the ground
WALL_T, COPING_H, COPING_OUT = 0.45, 0.6, 0.08
FOOT_H, FOOT_TOE, WALL_BURY = 0.35, 0.35, 0.8
PILASTER_EVERY, PILASTER_W, PILASTER_OUT = 6.0, 0.6, 0.15
TRACK_SPACING, GAUGE_C = 4.0, 1.505   # track centres; rail centre-to-centre
BALLAST_H, BALLAST_CREST, BALLAST_SHOULDER = 0.25, 1.2, 1.6
SLEEPER = (2.6, 0.24, 0.10)           # length across, width along, height (top 0.05 m proud of the ballast)
SLEEPER_EVERY = 0.65
RAIL = [(-0.075, 0.0), (-0.075, 0.02), (-0.012, 0.04), (-0.012, 0.115), (-0.036, 0.125), (-0.036, 0.16),
        (0.036, 0.16), (0.036, 0.125), (0.012, 0.115), (0.012, 0.04), (0.075, 0.02), (0.075, 0.0)]


# ------------------------------------------------------------------------------------------------ frames
def frames(pts) -> tuple[np.ndarray | None, np.ndarray | None, np.ndarray | None]:
    """Stations (duplicates removed), left normals and arc length of a polyline (x, y[, z])."""
    p = np.asarray(pts, float)
    if p.ndim != 2 or len(p) < 2:
        return None, None, None
    keep = np.r_[True, np.hypot(*np.diff(p[:, :2], axis=0).T) > 0.05]
    p = p[keep]
    if len(p) < 2:
        return None, None, None
    d = np.zeros((len(p), 2))
    d[1:-1] = p[2:, :2] - p[:-2, :2]
    d[0] = p[1, :2] - p[0, :2]
    d[-1] = p[-1, :2] - p[-2, :2]
    d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-9)
    s = np.r_[0.0, np.cumsum(np.hypot(*np.diff(p[:, :2], axis=0).T))]
    return p, np.c_[-d[:, 1], d[:, 0]], s


def resample(pts, step: float) -> np.ndarray:
    """Polyline resampled to <= step spacing (keeps the original vertices)."""
    p = np.asarray(pts, float)
    out = [p[0]]
    for a, b in zip(p[:-1], p[1:]):
        n = max(1, int(np.ceil(np.hypot(*(b[:2] - a[:2])) / step)))
        out += [a + (b - a) * k / n for k in range(1, n + 1)]
    return np.asarray(out)


# ------------------------------------------------------------------------------------------------ mesh
class Mesh:
    """Vertex/face/material accumulator (faces are vertex index tuples: quads, tris or n-gons)."""

    def __init__(self):
        self.v: list[np.ndarray] = []
        self.f: list[tuple[int, ...]] = []
        self.m: list[int] = []
        self._n = 0

    def add(self, verts, faces, mats):
        verts = np.asarray(verts, float).reshape(-1, 3)
        if np.isscalar(mats):
            mats = [int(mats)] * len(faces)
        self.v.append(verts)
        self.f.extend(tuple(self._n + int(i) for i in f) for f in faces)
        self.m.extend(int(x) for x in mats)
        self._n += len(verts)

    def arrays(self, min_area: float = 1e-6) -> tuple[np.ndarray, list[tuple[int, ...]], list[int]]:
        """Vertices, faces and materials with zero-area faces (collapsed profile points) dropped."""
        V = np.concatenate(self.v) if self.v else np.zeros((0, 3))
        F, M = [], []
        for f, m in zip(self.f, self.m):
            if polygon_area(V[list(f)]) >= min_area:
                F.append(f)
                M.append(m)
        return V, F, M


def polygon_area(P: np.ndarray) -> float:
    return 0.5 * float(np.linalg.norm(newell(P)))


def newell(P: np.ndarray) -> np.ndarray:
    """Un-normalised polygon normal (Newell's method): its length is twice the area."""
    Q = np.roll(P, -1, axis=0)
    return np.array([np.sum((P[:, 1] - Q[:, 1]) * (P[:, 2] + Q[:, 2])),
                     np.sum((P[:, 2] - Q[:, 2]) * (P[:, 0] + Q[:, 0])),
                     np.sum((P[:, 0] - Q[:, 0]) * (P[:, 1] + Q[:, 1]))])


def sweep(mesh: Mesh, p: np.ndarray, nrm: np.ndarray, profile, mats, refs: dict, *, closed=False, caps=False):
    """Extrude ``profile`` along stations ``p`` (n, >=2) with left normals ``nrm``. ``mats[k]`` is the material
    of the profile segment k -> k+1 (the closing segment of a closed profile is ``mats[-1]``). Returns the ring
    vertices (n, m, 3)."""
    n, m = len(p), len(profile)
    R = np.zeros((n, m, 3))
    for j, (u, v, ref) in enumerate(profile):
        u = np.broadcast_to(np.asarray(u, float), (n,))
        R[:, j, :2] = p[:, :2] + nrm * u[:, None]
        r = refs[ref]
        base = r(u) if callable(r) else np.broadcast_to(np.asarray(r, float), (n,))
        R[:, j, 2] = base + v
    segs = m if closed else m - 1
    idx = np.arange(n * m).reshape(n, m)
    faces, fm = [], []
    for k in range(segs):
        k2 = (k + 1) % m
        for i in range(n - 1):
            faces.append((idx[i, k], idx[i + 1, k], idx[i + 1, k2], idx[i, k2]))
            fm.append(mats[k])
    mesh.add(R.reshape(-1, 3), faces, fm)
    if caps:
        start = mesh._n - n * m
        tang = p[-1, :2] - p[0, :2]
        for i, want in ((0, -1.0), (n - 1, 1.0)):
            ring = [start + idx[i, j] for j in range(m)]
            nn = newell(R[i])
            if np.dot(nn[:2], tang) * want < 0:
                ring = ring[::-1]
            mesh.f.append(tuple(ring))
            mesh.m.append(mats[-1])
    return R


def prism(mesh: Mesh, center, radius: float, z0, z1, mat: int, sides: int = 12, top_chamfer: float = 0.0):
    """Vertical n-gon column (no bottom: it is buried), optional chamfered top."""
    a = np.linspace(0, 2 * np.pi, sides, endpoint=False) + np.pi / sides
    ring = np.c_[np.cos(a), np.sin(a)]
    levels = [(radius, z0), (radius, z1 - top_chamfer)]
    if top_chamfer > 0:
        levels.append((radius - top_chamfer, z1))
    V = [np.c_[center[0] + r * ring[:, 0], center[1] + r * ring[:, 1], np.full(sides, z)] for r, z in levels]
    V = np.concatenate(V)
    faces = []
    for L in range(len(levels) - 1):
        for k in range(sides):
            k2 = (k + 1) % sides
            faces.append((L * sides + k, L * sides + k2, (L + 1) * sides + k2, (L + 1) * sides + k))
    faces.append(tuple((len(levels) - 1) * sides + k for k in range(sides)))
    mesh.add(V, faces, mat)


def box(mesh: Mesh, center, along, half_l: float, half_w: float, z0: float, z1: float, mat: int, bottom=False):
    """Box with its length axis along ``along`` (unit xy vector)."""
    a = np.asarray(along, float) / max(np.linalg.norm(along), 1e-12)
    c = np.array([-a[1], a[0]])
    corners = [center - a * half_l - c * half_w, center + a * half_l - c * half_w,
               center + a * half_l + c * half_w, center - a * half_l + c * half_w]
    V = [(x, y, z0) for x, y in corners] + [(x, y, z1) for x, y in corners]
    faces = [(4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    if bottom:
        faces.append((3, 2, 1, 0))
    mesh.add(V, faces, mat)


# ------------------------------------------------------------------------------------------------ profiles
def _jersey_right(hw: float, ref: str = "d"):
    """Right-hand barrier (u > 0), walked from the road edge outward (clockwise order)."""
    return [(hw + ju, v, ref) for ju, v in JERSEY]


def _jersey_left(hw: float, ref: str = "d"):
    """Left-hand barrier (u < 0), walked from its back toward the road edge (clockwise order)."""
    return [(-(hw + ju), v, ref) for ju, v in JERSEY[::-1]]


def deck_profile(hw: float, conc: int, asph: int, parapet_l=None, parapet_r=None, depth_scale=None):
    """Closed bridge-deck section (v = 0 at the running surface): Jersey parapets on a fascia/edge beam, cantilever
    soffit, 45 deg webs, box bottom at DECK_DEPTH. Optional per-station bool masks `parapet_l`/`parapet_r` collapse
    a parapet flush to deck level (v = 0) at elevated bridge junctions or flush ground touchdowns; `depth_scale`
    smoothly tapers box-girder depth down at ground touchdowns so blunt concrete boxes never protrude."""
    out = hw + JERSEY_W
    web_top = out - CANTILEVER
    drop = DECK_DEPTH - FASCIA_DEPTH
    bot = max(web_top - drop, 0.6)
    ds = 1.0 if depth_scale is None else np.asarray(depth_scale, dtype=np.float64)
    if parapet_l is None:
        jl = _jersey_left(hw)
    else:
        wl = np.where(np.asarray(parapet_l, bool), 1.0, 0.0)
        jl = [(-(hw + ju), v * wl, "d") for ju, v in JERSEY[::-1]]
    if parapet_r is None:
        jr = _jersey_right(hw)
    else:
        wr = np.where(np.asarray(parapet_r, bool), 1.0, 0.0)
        jr = [(hw + ju, v * wr, "d") for ju, v in JERSEY]
    pts = [(-out, (-FASCIA_DEPTH + CHAMFER) * ds, "d")]
    pts += jl
    pts += jr
    pts += [(out, (-FASCIA_DEPTH + CHAMFER) * ds, "d"), (out - CHAMFER, -FASCIA_DEPTH * ds, "d"),
            (web_top, -FASCIA_DEPTH * ds, "d"), (bot, -DECK_DEPTH * ds, "d"),
            (-bot, -DECK_DEPTH * ds, "d"), (-web_top, -FASCIA_DEPTH * ds, "d"), (-(out - CHAMFER), -FASCIA_DEPTH * ds, "d")]
    mats = [conc] * len(pts)
    road = 1 + len(JERSEY) - 1                     # segment from the left toe (-hw, 0) to the right toe (hw, 0)
    mats[road] = asph
    return pts, mats


def fill_profile(hw: float, conc: int, asph: int, parapet_l=None, parapet_r=None):
    """Raised approach on retained fill: deck-style parapets with the fascia running down into the ground."""
    out = hw + JERSEY_W
    if parapet_l is None:
        jl = _jersey_left(hw)
    else:
        wl = np.where(np.asarray(parapet_l, bool), 1.0, 0.0)
        jl = [(-(hw + ju), v * wl, "d") for ju, v in JERSEY[::-1]]
    if parapet_r is None:
        jr = _jersey_right(hw)
    else:
        wr = np.where(np.asarray(parapet_r, bool), 1.0, 0.0)
        jr = [(hw + ju, v * wr, "d") for ju, v in JERSEY]
    pts = [(-out, -SKIRT, "gb")] + jl + jr + [(out, -SKIRT, "gb")]
    mats = [conc] * (len(pts) - 1)
    mats[len(JERSEY)] = asph
    return pts, mats


def street_profile(hw: float, conc: int, asph: int, paving: int, kerb_l=None, kerb_r=None):
    """Roadway + 0.15 m kerbs (20 mm chamfer, 0.3 m top) + sidewalks + back skirts. ``kerb_l``/``kerb_r`` (bool per
    station) switch a side off (junctions): its points collapse onto the road edge (curb cut)."""
    def side(sign, on):
        on = np.ones(1, bool) if on is None else np.asarray(on, bool)
        w = np.where(on, 1.0, 0.0)
        e = sign * hw
        u_sw = e + sign * SIDEWALK_W * w
        u_k = e + sign * KERB_TOP * w
        u_c = e + sign * 0.02 * w
        return [(u_sw, -SKIRT, "gb"), (u_sw, KERB_H * w, "c"), (u_k, KERB_H * w, "c"),
                (u_c, KERB_H * w, "c"), (e, (KERB_H - 0.02) * w, "c")]
    L = side(-1.0, kerb_l)
    Rr = side(1.0, kerb_r)[::-1]
    pts = L + [(-hw, 0.0, "c"), (hw, 0.0, "c")] + Rr
    mats = [conc, paving, conc, conc, conc, asph, conc, conc, conc, paving, conc]
    return pts, mats


def highway_profile(hw: float, conc: int, asph: int, bar_l=None, bar_r=None):
    """Carriageway with Jersey barriers on both edges and skirts into the ground; barriers collapse where off."""
    def side(sign, on):
        on = np.ones(1, bool) if on is None else np.asarray(on, bool)
        w = np.where(on, 1.0, 0.0)
        pts = [(sign * (hw + ju * w), v * w, "c") for ju, v in JERSEY]
        pts = pts + [(sign * (hw + JERSEY_W * w), -SKIRT, "gb")]
        return pts
    L = side(-1.0, bar_l)[::-1]
    Rr = side(1.0, bar_r)
    pts = L + Rr
    mats = [conc] * (len(pts) - 1)
    mats[len(JERSEY)] = asph
    return pts, mats


def path_profile(hw: float, conc: int, paving: int):
    c = 0.05
    pts = [(-hw, -SKIRT, "gb"), (-hw, -c, "c"), (-hw + c, 0.0, "c"), (hw - c, 0.0, "c"), (hw, -c, "c"),
           (hw, -SKIRT, "gb")]
    return pts, [conc, conc, paving, conc, conc]


def ballast_profile(n_tracks: int, ballast: int):
    w = (n_tracks - 1) * TRACK_SPACING / 2 + BALLAST_CREST
    pts = [(-(w + BALLAST_SHOULDER), -0.2, "gb"), (-w, BALLAST_H, "d"), (w, BALLAST_H, "d"),
           (w + BALLAST_SHOULDER, -0.2, "gb")]
    return pts, [ballast] * 3


def rail_profile(u0: float, base_v: float):
    return [(u0 + u, base_v + v, "d") for u, v in RAIL]


def wall_profile(top_ref="top", low_ref="low", base_ref="base", batter=None):
    """Retaining wall, exposed (low) face at +u. Back face, coping (0.6 m band, 0.08 m projection, chamfered),
    battered exposed face, footing toe. ``batter`` (per station) shifts the exposed face foot outward."""
    t = WALL_T / 2
    b = 0.0 if batter is None else np.asarray(batter, float)
    out = t + COPING_OUT
    return [(-t, 0.0, base_ref), (-t, -COPING_H, top_ref), (-out, -COPING_H, top_ref), (-out, -CHAMFER, top_ref),
            (-out + CHAMFER, 0.0, top_ref), (out - CHAMFER, 0.0, top_ref), (out, -CHAMFER, top_ref),
            (out, -COPING_H, top_ref), (t, -COPING_H, top_ref), (t + b, FOOT_H, low_ref),
            (t + b + FOOT_TOE, FOOT_H, low_ref), (t + b + FOOT_TOE, -WALL_BURY, low_ref)]


def tracks(width_m: float) -> int:
    return max(1, int(round(width_m / TRACK_SPACING)))


def lin_ref(p_z_l, p_z_c, p_z_r, hw: float) -> Callable[[np.ndarray], np.ndarray]:
    """Road plane across a section: piecewise linear left edge -> centre -> right edge, flat beyond the edges."""
    zl, zc, zr = (np.asarray(a, float) for a in (p_z_l, p_z_c, p_z_r))

    def f(u):
        t = np.clip(np.asarray(u, float) / max(hw, 1e-6), -1.0, 1.0)
        return np.where(t >= 0, zc + t * (zl - zc), zc - t * (zr - zc))
    return f
