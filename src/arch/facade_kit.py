"""Modular NYC facade / roof / ground-floor kit (Phase 4C).

Standard library only (Blender's bundled Python imports it from `build_1to1_slot_slice.py`). Geometry is
emitted into any *sink* with the `MeshBuilder` surface: `add_quad(p0, p1, p2, p3, mat)`,
`add_tri(p0, p1, p2, mat)`, `add_oriented_box(cx, cy, z0, z1, half_u, half_v, ux, uy, mat)` and, when it
exists, `add_face_uv(pts, mat, uvs)`. Every module shares the `nyc_shared_pbr` materials, so the kit adds
no textures of its own.

Frames: a footprint ring is a list of (x, y) in the slice's local metres. Edges run counter-clockwise; an
edge's outward normal is `(uy, -ux)`. Along an edge a point is addressed by `(s, z, d)`: `s` metres from the
edge start, height `z`, and `d` metres along the outward normal (negative = recessed into the wall).

Kit pieces:
* walls cut by a column grid, so windows can stack in the same column (`wall_with_openings`);
* recessed windows with jambs, head, sill ledge, lintel / trim casing and meeting rail;
* tower vertical glazing strips with recessed spandrels;
* typology ground floors: recessed double-door lobbies, storefront bays with sign band, stoop doors,
  open-deck parking garage levels with a vehicle ramp entry bay;
* flat roofs with parapet, coping and bracketed / stone / metal cornices; true gable roofs (eaves,
  rakes, fascia, ridge cap) whose gable walls follow the actual footprint;
* Tier 2 street silhouettes: stoops, fire escapes, sidewalk sheds, storefront awnings, stepped bleachers.
"""
from __future__ import annotations

import hashlib
import math
from typing import Any, Iterable

GLASS = "WallSurface_Glass"
GLASS_LIT = "WallSurface_WindowEmissive"
METAL = "Fence_Metal"
STONE = "WallSurface_Concrete_Plain"
CONCRETE = "WallSurface_Concrete"
DECK = "Ground_Parking"
LOBBY_FLOOR = "Interior_Tile"  # vestibule floor: never a loose sidewalk-concrete edge at grade
SIDING_TRIM = "WallSurface_Siding_White"
SIDEWALK_Z = 0.15

# Facade rhythm per typology: bay pitch, window width/height ratio, recess depth, cornice family, lobby
PROFILES: dict[str, dict[str, Any]] = {
    "rowhouse_stoop": {"bay": 2.45, "win_w": 1.0, "win_hf": 0.58, "recess": 0.16, "cornice": "bracketed", "ground": "stoop"},
    "detached_house": {"bay": 2.6, "win_w": 0.95, "win_hf": 0.52, "recess": 0.12, "cornice": "eave", "ground": "stoop"},
    "walkup_prewar": {"bay": 2.8, "win_w": 1.05, "win_hf": 0.56, "recess": 0.18, "cornice": "bracketed", "ground": "lobby"},
    "apartment_midrise": {"bay": 3.2, "win_w": 1.3, "win_hf": 0.52, "recess": 0.18, "cornice": "stone", "ground": "lobby"},
    "highrise_tower": {"bay": 3.6, "win_w": 1.7, "win_hf": 0.55, "recess": 0.24, "cornice": "metal", "ground": "lobby"},
    "commercial_podium": {"bay": 3.4, "win_w": 1.4, "win_hf": 0.52, "recess": 0.18, "cornice": "stone", "ground": "storefront"},
    "parking_garage": {"bay": 6.0, "win_w": 0.0, "win_hf": 0.0, "recess": 2.6, "cornice": "deck", "ground": "garage"},
    "nyc_school": {"bay": 3.8, "win_w": 2.3, "win_hf": 0.56, "recess": 0.2, "cornice": "stone", "ground": "lobby_wide"},
    "park_rec_center": {"bay": 3.8, "win_w": 2.0, "win_hf": 0.5, "recess": 0.2, "cornice": "metal", "ground": "lobby_wide"},
    "civic_other": {"bay": 3.4, "win_w": 1.3, "win_hf": 0.5, "recess": 0.18, "cornice": "stone", "ground": "lobby"},
}
GABLE_PITCH_DEG = 32.0
GABLE_MAX_HALF_SPAN_M = 9.0
GABLE_MIN_FILL = 0.78
EAVE_OVERHANG_M = 0.35


# ---------------------------------------------------------------------------------------------------
# Small geometry helpers
# ---------------------------------------------------------------------------------------------------

def stable_seed(key: str) -> int:
    return int(hashlib.md5(str(key).encode()).hexdigest()[:8], 16)


def ccw(ring: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
    pts = [(float(p[0]), float(p[1])) for p in ring]
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    return pts if signed_area(pts) >= 0 else list(reversed(pts))


def signed_area(pts: list[tuple[float, float]]) -> float:
    n = len(pts)
    return 0.5 * sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))


class Edge:
    """A footprint edge with its (s, z, d) frame."""

    def __init__(self, a: tuple[float, float], b: tuple[float, float]):
        self.a, self.b = a, b
        dx, dy = b[0] - a[0], b[1] - a[1]
        self.L = math.hypot(dx, dy)
        L = self.L or 1.0
        self.ux, self.uy = dx / L, dy / L
        self.nx, self.ny = self.uy, -self.ux

    def p(self, s: float, z: float, d: float = 0.0) -> tuple[float, float, float]:
        return (self.a[0] + self.ux * s + self.nx * d, self.a[1] + self.uy * s + self.ny * d, z)

    def xy(self, s: float, d: float = 0.0) -> tuple[float, float]:
        return (self.a[0] + self.ux * s + self.nx * d, self.a[1] + self.uy * s + self.ny * d)

    def box(self, mb, s0: float, s1: float, z0: float, z1: float, d0: float, d1: float, mat: str) -> None:
        """Axis-aligned box in the edge frame spanning s0..s1, z0..z1, d0..d1."""
        if s1 - s0 < 1e-3 or z1 - z0 < 1e-3 or d1 - d0 < 1e-3:
            return
        cx, cy = self.xy(0.5 * (s0 + s1), 0.5 * (d0 + d1))
        mb.add_oriented_box(cx, cy, z0, z1, 0.5 * (s1 - s0), 0.5 * (d1 - d0), self.ux, self.uy, mat)

    def face(self, mb, s0: float, s1: float, z0: float, z1: float, d: float, mat: str, *, inward: bool = False) -> None:
        """Rectangle in the wall plane at depth `d`, facing out (or in)."""
        if s1 - s0 < 1e-3 or z1 - z0 < 1e-3:
            return
        if inward:
            mb.add_quad(self.p(s1, z0, d), self.p(s0, z0, d), self.p(s0, z1, d), self.p(s1, z1, d), mat)
        else:
            mb.add_quad(self.p(s0, z0, d), self.p(s1, z0, d), self.p(s1, z1, d), self.p(s0, z1, d), mat)


def wall_with_openings(mb, e: Edge, z0: float, z1: float, mat: str, openings: list[tuple[float, float, float, float]]) -> int:
    """Solid wall over s in [0, L], z in [z0, z1] minus rectangular openings (any number per column).

    Columns are cut at every opening edge, so each column is either fully inside an opening's s-range or
    not; within a column the solid z-intervals are the complement of the openings it holds."""
    if e.L < 1e-3 or z1 - z0 < 1e-3:
        return 0
    ops = [(max(0.0, a), min(e.L, b), max(z0, c), min(z1, d)) for a, b, c, d in openings if b - a > 1e-3 and d - c > 1e-3]
    ops = [o for o in ops if o[1] > o[0] and o[3] > o[2]]
    cuts = sorted({0.0, e.L, *[o[0] for o in ops], *[o[1] for o in ops]})
    n = 0
    for s0, s1 in zip(cuts, cuts[1:]):
        if s1 - s0 < 1e-4:
            continue
        sm = 0.5 * (s0 + s1)
        holes = sorted((o[2], o[3]) for o in ops if o[0] <= sm <= o[1])
        z = z0
        for h0, h1 in holes:
            if h0 > z:
                e.face(mb, s0, s1, z, h0, 0.0, mat)
                n += 1
            z = max(z, h1)
        if z < z1:
            e.face(mb, s0, s1, z, z1, 0.0, mat)
            n += 1
    return n


def recess(mb, e: Edge, s0: float, s1: float, z0: float, z1: float, depth: float, *, side_mat: str, floor_mat: str,
           head_mat: str, back_mat: str | None) -> None:
    """Reveal of an opening cut `depth` deep into the wall: jambs, floor/sill face, head soffit, back plane."""
    d = -abs(depth)
    # left jamb faces +u, right jamb faces -u
    mb.add_quad(e.p(s0, z0, 0.0), e.p(s0, z0, d), e.p(s0, z1, d), e.p(s0, z1, 0.0), side_mat)
    mb.add_quad(e.p(s1, z0, d), e.p(s1, z0, 0.0), e.p(s1, z1, 0.0), e.p(s1, z1, d), side_mat)
    mb.add_quad(e.p(s0, z0, 0.0), e.p(s1, z0, 0.0), e.p(s1, z0, d), e.p(s0, z0, d), floor_mat)  # faces up
    mb.add_quad(e.p(s0, z1, d), e.p(s1, z1, d), e.p(s1, z1, 0.0), e.p(s0, z1, 0.0), head_mat)  # faces down
    if back_mat:
        e.face(mb, s0, s1, z0, z1, d, back_mat)


def triangulate(pts: list[tuple[float, float]]) -> list[tuple[int, int, int]]:
    """Ear clipping for a simple CCW polygon (indices into `pts`)."""
    n = len(pts)
    if n < 3:
        return []
    idx = list(range(n))
    tris: list[tuple[int, int, int]] = []

    def inside(p, a, b, c) -> bool:
        def sg(p1, p2, p3):
            return (p1[0] - p3[0]) * (p2[1] - p3[1]) - (p2[0] - p3[0]) * (p1[1] - p3[1])
        d1, d2, d3 = sg(p, a, b), sg(p, b, c), sg(p, c, a)
        return not ((d1 < 0 or d2 < 0 or d3 < 0) and (d1 > 0 or d2 > 0 or d3 > 0))

    guard = 0
    while len(idx) > 3 and guard < n * n:
        guard += 1
        m = len(idx)
        for k in range(m):
            ia, ib, ic = idx[(k - 1) % m], idx[k], idx[(k + 1) % m]
            a, b, c = pts[ia], pts[ib], pts[ic]
            if (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]) <= 1e-9:
                continue
            if any(inside(pts[j], a, b, c) for j in idx if j not in (ia, ib, ic)):
                continue
            tris.append((ia, ib, ic))
            idx.pop(k)
            break
        else:
            break
    if len(idx) == 3:
        tris.append((idx[0], idx[1], idx[2]))
    elif len(idx) > 3:
        tris.extend((idx[0], idx[k], idx[k + 1]) for k in range(1, len(idx) - 1))
    return tris


def min_rotated_rect(pts: list[tuple[float, float]]) -> tuple[tuple[float, float], tuple[float, float], float, float]:
    """(centre, unit axis u, half length along u, half length along v) of the minimum-area enclosing rectangle."""
    hull = convex_hull(pts)
    best = None
    for i in range(len(hull)):
        ax, ay = hull[i]
        bx, by = hull[(i + 1) % len(hull)]
        L = math.hypot(bx - ax, by - ay)
        if L < 1e-6:
            continue
        ux, uy = (bx - ax) / L, (by - ay) / L
        us = [p[0] * ux + p[1] * uy for p in hull]
        vs = [-p[0] * uy + p[1] * ux for p in hull]
        area = (max(us) - min(us)) * (max(vs) - min(vs))
        if best is None or area < best[0] - 1e-9:
            cu, cv = 0.5 * (max(us) + min(us)), 0.5 * (max(vs) + min(vs))
            best = (area, (cu * ux - cv * uy, cu * uy + cv * ux), (ux, uy), 0.5 * (max(us) - min(us)), 0.5 * (max(vs) - min(vs)))
    if best is None:
        return (pts[0], (1.0, 0.0), 0.0, 0.0)
    return best[1], best[2], best[3], best[4]


def convex_hull(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    p = sorted(set(pts))
    if len(p) <= 2:
        return p

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lo: list[tuple[float, float]] = []
    for q in p:
        while len(lo) >= 2 and cross(lo[-2], lo[-1], q) <= 0:
            lo.pop()
        lo.append(q)
    up: list[tuple[float, float]] = []
    for q in reversed(p):
        while len(up) >= 2 and cross(up[-2], up[-1], q) <= 0:
            up.pop()
        up.append(q)
    return lo[:-1] + up[:-1]


# ---------------------------------------------------------------------------------------------------
# Layout rules shared with the Studio ingest (single source of truth for door / bay positions)
# ---------------------------------------------------------------------------------------------------

def entry_t(edge_len: float, typology: str) -> float:
    """Door position along the front edge (0..1): small houses keep the door off-centre like the real stock."""
    if typology in ("rowhouse_stoop", "detached_house") and edge_len < 9.0:
        return 0.28
    return 0.5


def storefront_bay_layout(edge_len: float, t_door: float) -> list[tuple[float, float]]:
    """(t centre, width m) of the storefront bays on a commercial front, skipping the lobby door bay."""
    n_bays = max(1, min(6, int(edge_len // 5.5)))
    out = []
    for i in range(n_bays):
        t = (i + 0.5) / n_bays
        if abs(t - t_door) * edge_len < 2.0:
            continue
        out.append((t, min(4.6, edge_len / n_bays - 0.6)))
    return out


def stoop_steps(rise_m: float, sidewalk_m: float | None, *, riser: float = 0.18, tread: float = 0.28,
                landing: float = 1.0, clear_path_m: float = 1.5) -> int:
    """Number of risers for a stoop that leaves `clear_path_m` of sidewalk (0 = no room for a stoop)."""
    n = max(1, int(round(rise_m / riser)))
    if sidewalk_m is not None:
        max_depth = float(sidewalk_m) - clear_path_m
        n_max = int((max_depth - landing) // tread) + 1 if max_depth > landing else 0
        n = min(n, n_max)
    return n if n >= 3 else 0


# ---------------------------------------------------------------------------------------------------
# Building facade
# ---------------------------------------------------------------------------------------------------

def gable_plan(pts: list[tuple[float, float]], z_bot: float, z_top: float,
               front_normal: tuple[float, float] | None) -> dict[str, Any] | None:
    """Gable roof frame for a footprint, or None when the footprint is too big/irregular for one gable."""
    c, u, hu, hv = min_rotated_rect(pts)
    if hu <= 0 or hv <= 0:
        return None
    if abs(signed_area(pts)) / (4.0 * hu * hv) < GABLE_MIN_FILL:
        return None
    v = (-u[1], u[0])
    # Front-gable: ridge runs perpendicular to the street front (gable end faces the street)
    if front_normal is not None and abs(front_normal[0] * v[0] + front_normal[1] * v[1]) > abs(front_normal[0] * u[0] + front_normal[1] * u[1]):
        r, q, Lr, w = v, u, hv, hu
    elif front_normal is None and hv > hu:
        r, q, Lr, w = v, u, hv, hu
    else:
        r, q, Lr, w = u, v, hu, hv
    if w > GABLE_MAX_HALF_SPAN_M:
        return None
    rise = min(math.tan(math.radians(GABLE_PITCH_DEG)) * w, 0.45 * (z_top - z_bot))
    z_eave = z_top - rise
    if z_eave - z_bot < 2.6 or rise < 0.8:
        return None
    return {"c": c, "r": r, "q": q, "Lr": Lr, "w": w, "rise": rise, "z_eave": z_eave, "z_ridge": z_top}


def gable_z(g: dict[str, Any], x: float, y: float) -> float:
    dq = abs((x - g["c"][0]) * g["q"][0] + (y - g["c"][1]) * g["q"][1])
    return g["z_eave"] + g["rise"] * max(0.0, 1.0 - dq / g["w"])


def _face_uv(mb, pts, mat, uvs) -> None:
    f = getattr(mb, "add_face_uv", None)
    if f is not None:
        f(pts, mat, uvs)
    elif len(pts) == 4:
        mb.add_quad(*pts, mat)
    else:
        mb.add_tri(*pts, mat)


def quad_facing(mb, quad, direction: tuple[float, float, float], mat: str, uvs=None) -> None:
    """Emit `quad` with its winding flipped, if needed, so its normal points along `direction`."""
    (ax, ay, az), (bx, by, bz), (cx, cy, cz) = quad[0], quad[1], quad[2]
    ux, uy, uz = bx - ax, by - ay, bz - az
    vx, vy, vz = cx - ax, cy - ay, cz - az
    nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    if nx * direction[0] + ny * direction[1] + nz * direction[2] < 0:
        quad = list(reversed(quad))
        uvs = list(reversed(uvs)) if uvs else None
    if uvs:
        _face_uv(mb, quad, mat, uvs)
    else:
        mb.add_quad(*quad, mat)


def build_gable_roof(mb, g: dict[str, Any], roof_mat: str, trim_mat: str) -> None:
    o = EAVE_OVERHANG_M
    cx, cy = g["c"]
    rx, ry = g["r"]
    qx, qy = g["q"]
    Lr, w, rise = g["Lr"] + o, g["w"], g["rise"]
    zr = g["z_ridge"]
    ze = g["z_eave"] - rise * o / w
    R0 = (cx - rx * Lr, cy - ry * Lr, zr)
    R1 = (cx + rx * Lr, cy + ry * Lr, zr)
    slope_len = math.hypot(w + o, zr - ze)
    for sgn in (1.0, -1.0):
        E0 = (R0[0] + qx * sgn * (w + o), R0[1] + qy * sgn * (w + o), ze)
        E1 = (R1[0] + qx * sgn * (w + o), R1[1] + qy * sgn * (w + o), ze)
        quad = [E0, E1, R1, R0]
        uvs = [((p[0] * rx + p[1] * ry) / 2.5, (slope_len if p[2] > ze + 1e-6 else 0.0) / 2.5) for p in quad]
        up = (qx * sgn * rise, qy * sgn * rise, w)  # outward-up normal of this plane
        quad_facing(mb, quad, up, roof_mat, uvs)
        quad_facing(mb, quad, (-up[0], -up[1], -up[2]), trim_mat)  # soffit / underside
        fz = ze - 0.2
        quad_facing(mb, [(E0[0], E0[1], fz), (E1[0], E1[1], fz), E1, E0], (qx * sgn, qy * sgn, 0.0), trim_mat)
        for Rk, Ek, out in ((R0, E0, -1.0), (R1, E1, 1.0)):
            quad_facing(mb, [(Ek[0], Ek[1], Ek[2] - 0.2), (Rk[0], Rk[1], Rk[2] - 0.2), Rk, Ek], (rx * out, ry * out, 0.0), trim_mat)
    mb.add_oriented_box(cx, cy, zr - 0.05, zr + 0.07, Lr, 0.13, rx, ry, roof_mat)


def build_building(
    mb,
    ring: list[tuple[float, float]],
    spec: dict[str, Any],
    *,
    roles: list[str] | None = None,
    entry: dict[str, Any] | None = None,
    portals: list[dict[str, Any]] | None = None,
    reserved_by_edge: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Facade, ground floor and roof for one building.

    `spec`: z_bot, z_top, floors, wall_mat, roof_mat, trim_mat, typology, roof_style, year_built, seed.
    `roles`: per CCW edge `front` / `street_side` / `rear` / `party` (None -> all `street_side`).
    `entry`: {"edge": index, "s": metres along the edge, "z0": door sill, "stoop": bool}.
    `portals`: walk-in MLO doors ({"door_center_local", "door_w", "door_h", "door_z0"}) kept exactly open.
    """
    pts = ccw(ring)
    n = len(pts)
    stats = {"edges": n, "windows": 0, "roof": "flat", "ground": "", "wall_faces": 0}
    if n < 3:
        return stats
    typ = str(spec.get("typology") or "apartment_midrise")
    prof = PROFILES.get(typ, PROFILES["apartment_midrise"])
    z_bot = float(spec.get("z_bot") or 0.0)
    z_top = max(z_bot + 3.5, float(spec.get("z_top") or 10.0))
    wall_mat = str(spec.get("wall_mat") or "WallSurface_Brick_Plain")
    roof_mat = str(spec.get("roof_mat") or "RoofSurface_Tar")
    trim = str(spec.get("trim_mat") or STONE)
    seed = int(spec.get("seed") or 0)
    year = int(spec.get("year_built") or 0)
    roles = list(roles) if roles and len(roles) == n else ["street_side"] * n
    edges = [Edge(pts[i], pts[(i + 1) % n]) for i in range(n)]
    entry = dict(entry or {})
    e_idx = entry.get("edge")
    if e_idx is None:
        fronts = [i for i in range(n) if roles[i] == "front"] or [max(range(n), key=lambda i: edges[i].L)]
        e_idx = max(fronts, key=lambda i: edges[i].L)
    stats["ground"] = prof["ground"]

    # Roof form
    g = None
    if str(spec.get("roof_style")) == "sloped_shingle" and typ not in ("parking_garage", "highrise_tower"):
        g = gable_plan(pts, z_bot, z_top, (edges[e_idx].nx, edges[e_idx].ny))
    z_wall = g["z_eave"] if g else z_top
    if g:
        stats["roof"] = "gable"
    garage = prof["ground"] == "garage"
    par_h = 0.0 if g else (1.05 if garage else (0.3 if z_top < 5.2 else 0.85))
    z_par = z_wall + par_h

    floors = int(spec.get("floors") or 0) or max(1, round((z_wall - z_bot) / 3.2))
    fh = (z_wall - z_bot) / floors
    if fh < 2.7 or fh > 4.6:
        floors = max(1, round((z_wall - z_bot) / 3.2))
        fh = (z_wall - z_bot) / floors
    stats["floors"] = floors
    prewar = 0 < year < 1945
    is_siding = "Siding" in wall_mat
    tower = typ == "highrise_tower"

    for i, e in enumerate(edges):
        role = roles[i]
        if e.L < 0.3:
            continue
        openings: list[tuple[float, float, float, float]] = []
        gf_block: list[tuple[float, float]] = []  # s-intervals where ground-floor windows are suppressed

        # 1. Walk-in MLO portals (kept exactly as authored: opening + flush stone surround)
        portal_here = False
        for pc in portals or []:
            pcx, pcy = pc["door_center_local"]
            t = ((pcx - e.a[0]) * e.ux + (pcy - e.a[1]) * e.uy)
            if not (0.0 <= t <= e.L):
                continue
            px, py = e.xy(t)
            if math.hypot(pcx - px, pcy - py) > 1.2 or z_bot > 0.5:
                continue
            portal_here = True
            pw, ph, pz0 = float(pc["door_w"]), float(pc["door_h"]), float(pc["door_z0"])
            openings.append((t - 0.5 * pw, t + 0.5 * pw, pz0, pz0 + ph))
            gf_block.append((t - 0.5 * pw - 0.65, t + 0.5 * pw + 0.65))
            for sj in (t - 0.5 * pw - 0.28, t + 0.5 * pw):
                e.box(mb, sj, sj + 0.28, pz0, pz0 + ph + 0.15, 0.0, 0.08, STONE)
            e.box(mb, t - 0.5 * pw - 0.28, t + 0.5 * pw + 0.28, pz0 + ph + 0.04, pz0 + ph + 0.36, 0.0, 0.08, STONE)
        for eb in (reserved_by_edge or {}).get(str(i)) or []:
            gf_block.append((float(eb["u_start"]) - 0.6, float(eb["u_end"]) + 0.6))

        # 2. Ground floor by typology (entry edge)
        if garage and role != "party":
            _garage_levels(mb, e, z_bot, z_wall, floors, fh, openings, ramp_s=entry.get("s") if i == e_idx else None)
        elif i == e_idx and z_bot <= 0.5:
            _ground_floor(mb, e, prof["ground"], typ, entry, z_bot, fh, wall_mat, trim, seed, openings, gf_block,
                          has_portal=portal_here or bool(portals))
        elif role in ("front", "street_side") and typ == "commercial_podium" and z_bot <= 0.5 and e.L >= 6.0:
            for t, w in storefront_bay_layout(e.L, -1.0):
                _storefront_bay(mb, e, t * e.L, w, z_bot, openings, gf_block)

        # 3. Upper-floor windows
        if not garage and role != "party":
            stats["windows"] += _windows(mb, e, role, prof, tower, z_bot, z_wall, floors, fh, wall_mat, trim,
                                         is_siding, seed + i * 31, openings, gf_block, entry if i == e_idx else None)

        # 4. Wall (with all openings), gable fill above the eave, parapet
        stats["wall_faces"] += wall_with_openings(mb, e, z_bot, z_par, wall_mat, openings)
        if g:
            _gable_wall_top(mb, e, g, wall_mat)
        elif par_h > 0.0:
            e.face(mb, 0.0, e.L, z_wall, z_par, -0.3, wall_mat, inward=True)
            e.box(mb, -0.05, e.L + 0.05, z_par, z_par + 0.07, -0.36, 0.05, CONCRETE if garage else trim)

        # 5. Belt course and cornice (street faces of masonry buildings)
        street_face = role in ("front", "street_side")
        if street_face and not g and not garage and not is_siding and floors >= 2 and e.L >= 3.0:
            if prewar or typ in ("walkup_prewar", "rowhouse_stoop", "apartment_midrise", "nyc_school"):
                e.box(mb, 0.0, e.L, z_bot + fh - 0.12, z_bot + fh + 0.1, 0.0, 0.07, trim)
            _cornice(mb, e, prof["cornice"] if (prewar or prof["cornice"] != "bracketed") else "stone", z_par, trim)
        if g:
            pass  # eaves/rakes come with the gable roof
    # 6. Roof
    if g:
        build_gable_roof(mb, g, roof_mat, trim if not is_siding else SIDING_TRIM)
    else:
        rm = DECK if garage else roof_mat
        for a, b, c in triangulate(pts):
            mb.add_tri((pts[a][0], pts[a][1], z_wall), (pts[b][0], pts[b][1], z_wall), (pts[c][0], pts[c][1], z_wall), rm)
    stats["z_wall"] = round(z_wall, 3)
    return stats


def _gable_wall_top(mb, e: Edge, g: dict[str, Any], mat: str) -> None:
    za, zb = gable_z(g, *e.a), gable_z(g, *e.b)
    qa = (e.a[0] - g["c"][0]) * g["q"][0] + (e.a[1] - g["c"][1]) * g["q"][1]
    qb = (e.b[0] - g["c"][0]) * g["q"][0] + (e.b[1] - g["c"][1]) * g["q"][1]
    ze = g["z_eave"]
    segs = [(0.0, e.L, za, zb)]
    if qa * qb < 0:
        t = qa / (qa - qb)
        sm = t * e.L
        segs = [(0.0, sm, za, g["z_ridge"]), (sm, e.L, g["z_ridge"], zb)]
    for s0, s1, z0, z1 in segs:
        if s1 - s0 < 1e-3 or max(z0, z1) - ze < 0.02:
            continue
        mb.add_quad(e.p(s0, ze), e.p(s1, ze), e.p(s1, max(z1, ze)), e.p(s0, max(z0, ze)), mat)


def _cornice(mb, e: Edge, kind: str, z_par: float, trim: str) -> None:
    if kind == "bracketed":
        e.box(mb, -0.3, e.L + 0.3, z_par - 0.28, z_par + 0.06, -0.05, 0.55, METAL)
        e.box(mb, 0.0, e.L, z_par - 0.95, z_par - 0.28, 0.0, 0.07, METAL)
        nb = max(2, int(e.L // 0.95))
        for k in range(nb):
            s = (k + 0.5) / nb * e.L
            e.box(mb, s - 0.07, s + 0.07, z_par - 0.72, z_par - 0.28, 0.0, 0.38, METAL)
    elif kind == "stone":
        e.box(mb, -0.15, e.L + 0.15, z_par - 0.4, z_par + 0.05, -0.05, 0.28, trim)
        e.box(mb, 0.0, e.L, z_par - 0.75, z_par - 0.4, 0.0, 0.06, trim)
    elif kind in ("metal", "eave"):
        e.box(mb, -0.05, e.L + 0.05, z_par - 0.14, z_par + 0.05, -0.05, 0.08, METAL)


def _windows(mb, e: Edge, role: str, prof: dict[str, Any], tower: bool, z_bot: float, z_wall: float, floors: int,
             fh: float, wall_mat: str, trim: str, is_siding: bool, seed: int, openings: list, gf_block: list,
             entry: dict[str, Any] | None) -> int:
    pitch = prof["bay"] * (1.45 if role == "rear" else 1.0)
    margin = 0.6
    n_bays = int((e.L - 2 * margin) // pitch)
    if n_bays < 1:
        return 0
    win_w = min(prof["win_w"], (e.L - 2 * margin) / n_bays * 0.62)
    rec = prof["recess"]
    count = 0
    if tower:
        # Vertical recessed glazing strips between brick piers ("ribbed" tower), spandrel per floor
        zg0 = z_bot + (fh if z_bot <= 0.5 else 0.8)
        zg1 = z_wall - 1.0
        if zg1 - zg0 < 3.0:
            return 0
        for bi in range(n_bays):
            sc = margin + (bi + 0.5) * (e.L - 2 * margin) / n_bays
            s0, s1 = sc - 0.5 * win_w, sc + 0.5 * win_w
            openings.append((s0, s1, zg0, zg1))
            recess(mb, e, s0, s1, zg0, zg1, rec, side_mat=wall_mat, floor_mat=trim, head_mat=trim, back_mat=None)
            z = zg0
            fl = 0
            while z < zg1 - 0.2:
                z_sp = min(zg1, z + 0.95)
                glass = GLASS_LIT if (seed + fl * 7 + bi * 13) % 9 == 0 else GLASS
                e.face(mb, s0, s1, z, z_sp, -rec, wall_mat)  # recessed masonry spandrel (ribbed tower)
                e.face(mb, s0, s1, z_sp, min(zg1, z + fh), -rec, glass)
                z += fh
                fl += 1
                count += 1
        return count
    win_h = min(2.0, prof["win_hf"] * fh)
    sill_h = 0.85 if fh < 3.6 else 1.0
    entry_lift = float(entry.get("z0", 0.0) - SIDEWALK_Z) if entry and entry.get("stoop") else 0.0
    for fl in range(floors):
        wz0 = z_bot + fl * fh + sill_h + (entry_lift if fl == 0 else 0.0)
        wz1 = wz0 + win_h
        if wz1 > z_wall - 0.45:
            continue
        for bi in range(n_bays):
            sc = margin + (bi + 0.5) * (e.L - 2 * margin) / n_bays
            s0, s1 = sc - 0.5 * win_w, sc + 0.5 * win_w
            if fl == 0 and any(not (s1 <= a or s0 >= b) for a, b in gf_block):
                continue
            if any(not (s1 + 0.15 <= o[0] or s0 - 0.15 >= o[1] or wz1 <= o[2] or wz0 >= o[3]) for o in openings):
                continue
            openings.append((s0, s1, wz0, wz1))
            glass = GLASS_LIT if (fl >= 1 and (seed + fl * 7 + bi * 13) % 8 == 0) else GLASS
            recess(mb, e, s0, s1, wz0, wz1, rec, side_mat=wall_mat if not is_siding else SIDING_TRIM,
                   floor_mat=trim, head_mat=wall_mat if not is_siding else SIDING_TRIM, back_mat=glass)
            mid = 0.5 * (wz0 + wz1)
            e.box(mb, s0, s1, mid - 0.03, mid + 0.03, -rec, -rec + 0.05, SIDING_TRIM if is_siding else METAL)
            if is_siding:
                # painted trim casing
                e.box(mb, s0 - 0.1, s1 + 0.1, wz1, wz1 + 0.12, 0.0, 0.03, SIDING_TRIM)
                e.box(mb, s0 - 0.1, s0, wz0, wz1, 0.0, 0.03, SIDING_TRIM)
                e.box(mb, s1, s1 + 0.1, wz0, wz1, 0.0, 0.03, SIDING_TRIM)
                e.box(mb, s0 - 0.12, s1 + 0.12, wz0 - 0.06, wz0, -0.02, 0.06, SIDING_TRIM)
            else:
                e.box(mb, s0 - 0.1, s1 + 0.1, wz0 - 0.09, wz0, -0.04, 0.09, trim)  # projecting stone sill
                e.box(mb, s0 - 0.12, s1 + 0.12, wz1, wz1 + 0.2, 0.0, 0.045, trim)  # lintel
            count += 1
    return count


def _ground_floor(mb, e: Edge, kind: str, typ: str, entry: dict[str, Any], z_bot: float, fh: float, wall_mat: str,
                  trim: str, seed: int, openings: list, gf_block: list, *, has_portal: bool) -> None:
    s_door = float(entry.get("s", entry_t(e.L, typ) * e.L))
    s_door = min(max(s_door, 1.2), max(1.2, e.L - 1.2))
    z0 = z_bot + SIDEWALK_Z
    if kind == "storefront" or typ == "commercial_podium":
        for t, w in storefront_bay_layout(e.L, s_door / e.L):
            if any(not (t * e.L + 0.5 * w <= a or t * e.L - 0.5 * w >= b) for a, b in gf_block):
                continue
            _storefront_bay(mb, e, t * e.L, w, z_bot, openings, gf_block)
        if not has_portal:
            _lobby(mb, e, s_door, z0, 2.4, min(2.9, fh - 0.45), 1.3, wall_mat, trim, openings, gf_block)
        e.box(mb, 0.0, e.L, z_bot + 3.25, z_bot + 3.85, 0.0, 0.12, METAL)  # plain sign band (no branding)
        return
    if has_portal:
        return
    if kind == "stoop":
        door_z = float(entry.get("z0", z0)) if entry.get("stoop") else z0
        w, h = 1.15, min(2.4, fh - 0.6)
        openings.append((s_door - 0.5 * w, s_door + 0.5 * w, door_z, door_z + h + 0.45))
        gf_block.append((s_door - 0.5 * w - 0.5, s_door + 0.5 * w + 0.5))
        recess(mb, e, s_door - 0.5 * w, s_door + 0.5 * w, door_z, door_z + h + 0.45, 0.3, side_mat=trim,
               floor_mat=trim, head_mat=trim, back_mat=None)
        e.face(mb, s_door - 0.5 * w, s_door + 0.5 * w, door_z, door_z + h, -0.3, METAL)  # painted door leaf
        e.face(mb, s_door - 0.5 * w, s_door + 0.5 * w, door_z + h + 0.05, door_z + h + 0.45, -0.3, GLASS)  # transom
        e.box(mb, s_door - 0.5 * w, s_door + 0.5 * w, door_z + h, door_z + h + 0.05, -0.3, -0.24, METAL)
        e.box(mb, s_door - 0.5 * w - 0.22, s_door + 0.5 * w + 0.22, door_z + h + 0.45, door_z + h + 0.7, 0.0, 0.16, trim)  # hood
        for sj in (s_door - 0.5 * w - 0.2, s_door + 0.5 * w):
            e.box(mb, sj, sj + 0.2, door_z, door_z + h + 0.45, 0.0, 0.06, trim)
        return
    wide = kind == "lobby_wide"
    _lobby(mb, e, s_door, z0, 3.4 if wide else 2.4, min(3.1 if wide else 2.9, fh - 0.4), 1.4, wall_mat, trim,
           openings, gf_block, canopy=1.9 if wide else 1.4)


def _lobby(mb, e: Edge, s: float, z0: float, w: float, h: float, depth: float, wall_mat: str, trim: str,
           openings: list, gf_block: list, *, canopy: float = 1.4) -> None:
    """Recessed vestibule with glazed double doors, transom, stone surround and a projecting canopy."""
    s0, s1 = s - 0.5 * w, s + 0.5 * w
    openings.append((s0, s1, z0, z0 + h))
    gf_block.append((s0 - 0.6, s1 + 0.6))
    recess(mb, e, s0, s1, z0, z0 + h, depth, side_mat=trim, floor_mat=LOBBY_FLOOR, head_mat=trim, back_mat=None)
    d = -depth
    door_h = min(2.35, h - 0.35)
    leaf = 0.5 * (w - 0.5)
    for a, b in ((s - leaf, s), (s, s + leaf)):
        e.face(mb, a + 0.05, b - 0.05, z0, z0 + door_h, d, GLASS)
        e.box(mb, a, a + 0.05, z0, z0 + door_h, d, d + 0.06, METAL)
        e.box(mb, b - 0.05, b, z0, z0 + door_h, d, d + 0.06, METAL)
        e.box(mb, a + 0.1, b - 0.1, z0 + 1.0, z0 + 1.05, d, d + 0.1, METAL)  # push bar
    e.face(mb, s0, s - leaf, z0, z0 + door_h, d, METAL)
    e.face(mb, s + leaf, s1, z0, z0 + door_h, d, METAL)
    e.face(mb, s0, s1, z0 + door_h + 0.06, z0 + h, d, GLASS)  # transom
    e.box(mb, s0, s1, z0 + door_h, z0 + door_h + 0.06, d, d + 0.08, METAL)
    for sj in (s0 - 0.3, s1):
        e.box(mb, sj, sj + 0.3, z0 - 0.02, z0 + h + 0.2, 0.0, 0.1, trim)
    e.box(mb, s0 - 0.6, s1 + 0.6, z0 + h + 0.2, z0 + h + 0.4, 0.0, canopy, METAL)


def _storefront_bay(mb, e: Edge, s: float, w: float, z_bot: float, openings: list, gf_block: list) -> None:
    s0, s1 = s - 0.5 * w, s + 0.5 * w
    z0, z1 = z_bot + 0.6, z_bot + 3.05
    if any(not (s1 + 0.1 <= o[0] or s0 - 0.1 >= o[1]) and o[2] < z1 for o in openings):
        return
    openings.append((s0, s1, z0, z1))
    gf_block.append((s0 - 0.3, s1 + 0.3))
    recess(mb, e, s0, s1, z0, z1, 0.3, side_mat=METAL, floor_mat=STONE, head_mat=METAL, back_mat=GLASS)
    e.box(mb, s - 0.04, s + 0.04, z0, z1, -0.3, -0.22, METAL)  # centre mullion
    e.box(mb, s0, s1, z0 + 1.95, z0 + 2.0, -0.3, -0.22, METAL)  # transom bar


def _garage_levels(mb, e: Edge, z_bot: float, z_wall: float, floors: int, fh: float, openings: list,
                   *, ramp_s: float | None) -> None:
    """Open parking-deck levels: piers every ~6 m, 1.05 m spandrels, slab edges, dark deep void behind."""
    depth = PROFILES["parking_garage"]["recess"]
    n_bays = max(1, int((e.L - 0.6) // 6.0))
    pier = 0.45
    for k in range(floors):
        lz = z_bot + k * fh
        za = lz + (SIDEWALK_Z if k == 0 else 1.05)
        zb = lz + fh - 0.35
        if zb - za < 1.0:
            continue
        for j in range(n_bays):
            s0 = 0.3 + j * (e.L - 0.6) / n_bays + 0.5 * pier
            s1 = 0.3 + (j + 1) * (e.L - 0.6) / n_bays - 0.5 * pier
            if s1 - s0 < 1.5:
                continue
            ramp = k == 0 and ramp_s is not None and s0 - 1.0 <= ramp_s <= s1 + 1.0
            d = 6.0 if ramp else depth
            openings.append((s0, s1, za, zb))
            recess(mb, e, s0, s1, za, zb, d, side_mat=CONCRETE, floor_mat=DECK, head_mat=CONCRETE, back_mat=METAL)
            if k == 0 and not ramp:
                # ground level: low curb wall + guard rail instead of a walk-in gap
                e.box(mb, s0, s1, za, za + 0.45, -0.25, 0.0, CONCRETE)
                e.box(mb, s0, s1, za + 0.95, za + 1.02, -0.2, -0.12, METAL)
            if ramp:
                e.box(mb, s0 + 0.2, s1 - 0.2, za - 0.02, za + 0.04, 0.0, 0.5, "Road_Markings")  # painted entry threshold
        # slab edge band between levels
        if k > 0:
            e.box(mb, 0.0, e.L, lz - 0.35, lz + 0.05, 0.0, 0.06, CONCRETE)


# ---------------------------------------------------------------------------------------------------
# Tier 2 procedural modules (local frame: origin at the facade point, f = outward/forward, r = right)
# ---------------------------------------------------------------------------------------------------

class Frame:
    def __init__(self, x: float, y: float, fx: float, fy: float):
        L = math.hypot(fx, fy) or 1.0
        self.x, self.y = x, y
        self.fx, self.fy = fx / L, fy / L
        self.rx, self.ry = self.fy, -self.fx  # local +X

    def box(self, mb, x0: float, x1: float, y0: float, y1: float, z0: float, z1: float, mat: str) -> None:
        if x1 - x0 < 1e-3 or y1 - y0 < 1e-3 or z1 - z0 < 1e-3:
            return
        cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
        wx = self.x + self.rx * cx + self.fx * cy
        wy = self.y + self.ry * cx + self.fy * cy
        mb.add_oriented_box(wx, wy, z0, z1, 0.5 * (x1 - x0), 0.5 * (y1 - y0), self.rx, self.ry, mat)

    def p(self, x: float, y: float, z: float) -> tuple[float, float, float]:
        return (self.x + self.rx * x + self.fx * y, self.y + self.ry * x + self.fy * y, z)


def build_stoop(mb, fr: Frame, *, n_steps: int, width: float = 1.7, riser: float = 0.18, tread: float = 0.28,
                landing: float = 1.0, mat: str = STONE) -> dict[str, float]:
    rise = n_steps * riser
    zt = SIDEWALK_Z + rise
    hw = 0.5 * width
    fr.box(mb, -hw, hw, 0.0, landing, SIDEWALK_Z - 0.05, zt, mat)
    for k in range(1, n_steps):
        y0 = landing + (k - 1) * tread
        fr.box(mb, -hw, hw, y0, y0 + tread, SIDEWALK_Z - 0.05, zt - k * riser, mat)
    depth = landing + (n_steps - 1) * tread
    for sx in (-hw - 0.22, hw):
        fr.box(mb, sx, sx + 0.22, 0.0, landing, SIDEWALK_Z - 0.05, zt + 0.12, mat)
        for k in range(1, n_steps):
            y0 = landing + (k - 1) * tread
            fr.box(mb, sx, sx + 0.22, y0, y0 + tread, SIDEWALK_Z - 0.05, zt - k * riser + 0.12, mat)
        # wrought-iron rail: newel posts + stepped top rail
        cx = sx + 0.11
        fr.box(mb, cx - 0.03, cx + 0.03, depth - 0.1, depth - 0.04, SIDEWALK_Z + 0.1, SIDEWALK_Z + 1.05, METAL)
        fr.box(mb, cx - 0.03, cx + 0.03, 0.05, 0.11, zt, zt + 0.95, METAL)
        for k in range(n_steps):
            y0 = landing + (k - 1) * tread if k else 0.0
            y1 = landing + k * tread if k else landing
            zr = zt - k * riser + 0.92
            fr.box(mb, cx - 0.025, cx + 0.025, y0, y1, zr, zr + 0.04, METAL)
    return {"depth_m": depth, "rise_m": rise}


def build_fire_escape(mb, fr: Frame, *, floors: int, floor_h: float, width: float, depth: float = 1.05,
                      first_floor: int = 2, z_bot: float = 0.0) -> int:
    hw = 0.5 * width
    n = 0
    plat_z = [z_bot + (k - 1) * floor_h + 0.12 for k in range(first_floor, floors + 1)]
    for li, z in enumerate(plat_z):
        fr.box(mb, -hw, hw, 0.05, depth, z - 0.05, z, METAL)  # grated platform
        for yy, xa, xb in ((depth - 0.03, -hw, hw),):
            fr.box(mb, xa, xb, yy - 0.025, yy + 0.025, z + 0.92, z + 0.97, METAL)
            fr.box(mb, xa, xb, yy - 0.02, yy + 0.02, z + 0.45, z + 0.49, METAL)
        for xs in (-hw, hw - 0.04):
            fr.box(mb, xs, xs + 0.04, 0.05, depth, z + 0.92, z + 0.97, METAL)
            fr.box(mb, xs, xs + 0.04, 0.05, depth, z + 0.45, z + 0.49, METAL)
        npost = max(2, int(width // 1.2) + 1)
        for k in range(npost):
            xp = -hw + k * (width - 0.04) / (npost - 1)
            fr.box(mb, xp, xp + 0.04, depth - 0.05, depth, z, z + 0.97, METAL)
        # balusters every 0.3 m on the front rail
        nb = int(width // 0.3)
        for k in range(1, nb):
            xp = -hw + k * width / nb
            fr.box(mb, xp - 0.008, xp + 0.008, depth - 0.035, depth - 0.02, z, z + 0.92, METAL)
        n += 1
        # stair to the next platform, alternating direction
        if li + 1 < len(plat_z):
            z2 = plat_z[li + 1]
            steps = 12
            run = min(width - 1.0, 3.2)
            sgn = 1.0 if li % 2 == 0 else -1.0
            x_start = -sgn * 0.5 * run
            for k in range(steps):
                xk = x_start + sgn * (k + 0.5) * run / steps
                zk = z + (k + 1) * (z2 - z) / (steps + 1)
                fr.box(mb, xk - 0.13, xk + 0.13, depth - 0.65, depth - 0.1, zk - 0.03, zk, METAL)
    if plat_z:
        # counter-balanced drop ladder kept >= 2.4 m above the sidewalk
        z0 = plat_z[0]
        bottom = max(SIDEWALK_Z + 2.4, z0 - 2.4)
        if z0 - bottom > 0.3:
            for xs in (hw - 0.55, hw - 0.12):
                fr.box(mb, xs, xs + 0.04, depth - 0.12, depth - 0.06, bottom, z0, METAL)
            zr = bottom + 0.15
            while zr < z0 - 0.1:
                fr.box(mb, hw - 0.55, hw - 0.08, depth - 0.11, depth - 0.07, zr, zr + 0.03, METAL)
                zr += 0.3
    return n


def build_sidewalk_shed(mb, fr: Frame, *, width: float, depth: float = 2.4, clear_h: float = 3.0,
                        board_mat: str = "Surface_BikeLane_Green") -> None:
    hw = 0.5 * width
    npost = max(2, int(width // 2.4) + 1)
    for k in range(npost):
        x = -hw + k * width / (npost - 1)
        for y in (0.35, depth - 0.1):
            fr.box(mb, x - 0.06, x + 0.06, y - 0.06, y + 0.06, SIDEWALK_Z, clear_h, METAL)
    for y in (0.35, depth - 0.1):
        fr.box(mb, -hw, hw, y - 0.08, y + 0.08, clear_h, clear_h + 0.25, METAL)
    fr.box(mb, -hw - 0.05, hw + 0.05, 0.05, depth + 0.05, clear_h + 0.25, clear_h + 0.35, board_mat)  # deck
    fr.box(mb, -hw - 0.05, hw + 0.05, depth + 0.02, depth + 0.07, clear_h + 0.35, clear_h + 1.35, board_mat)
    for x in (-hw - 0.05, hw):
        fr.box(mb, x, x + 0.05, 0.05, depth + 0.07, clear_h + 0.35, clear_h + 1.35, board_mat)
    for k in range(npost - 1):  # under-deck light boxes
        x = -hw + (k + 0.5) * width / (npost - 1)
        fr.box(mb, x - 0.3, x + 0.3, 0.5 * depth - 0.08, 0.5 * depth + 0.08, clear_h - 0.06, clear_h, METAL)


def build_awning(mb, fr: Frame, *, width: float, depth: float = 1.1, z_m: float = 2.75, mat: str = "Surface_BusLane_Red") -> None:
    hw = 0.5 * width
    zt, zf = z_m + 0.9, z_m + 0.35
    A, B = fr.p(-hw, 0.03, zt), fr.p(hw, 0.03, zt)
    C, D = fr.p(hw, depth, zf), fr.p(-hw, depth, zf)
    mb.add_quad(D, C, B, A, mat)  # top slope (faces up/out)
    mb.add_quad(A, B, C, D, mat)  # underside
    V0, V1 = fr.p(-hw, depth, zf - 0.28), fr.p(hw, depth, zf - 0.28)
    mb.add_quad(V0, V1, C, D, mat)  # valance
    mb.add_quad(D, C, V1, V0, mat)
    for sx in (-hw, hw):
        P0, P1, P2 = fr.p(sx, 0.03, zt), fr.p(sx, depth, zf), fr.p(sx, depth, zf - 0.28)
        mb.add_tri(P0, P1, P2, mat)
        mb.add_tri(P2, P1, P0, mat)
        fr.box(mb, sx - 0.02, sx + 0.02, 0.03, depth, zf - 0.04, zf, METAL)


def build_bleachers(mb, fr: Frame, *, width: float, depth: float, tiers: int = 4, bays: int = 3,
                    tier_h: float = 0.42, mat: str = STONE) -> None:
    hw, hd = 0.5 * width, 0.5 * depth
    step = depth / max(1, tiers)
    for k in range(tiers):
        fr.box(mb, -hw, hw, -hd + k * step, hd, SIDEWALK_Z - 0.05, SIDEWALK_Z + (k + 1) * tier_h, mat)
    for k in range(1, bays):
        x = -hw + k * width / bays
        fr.box(mb, x - 0.04, x + 0.04, -hd, -hd + 0.06, SIDEWALK_Z + tier_h, SIDEWALK_Z + tier_h + 0.9, METAL)


def build_tier2_module(mb, kit: str, x: float, y: float, fx: float, fy: float, params: dict[str, Any],
                       *, stoop_mat: str = STONE, z_bot: float = 0.0, seed: int = 0) -> bool:
    """Dispatch one procedural Tier 2 placement; False for kits this module does not build."""
    fr = Frame(x, y, fx, fy)
    if kit == "stoop_ny":
        n = int(params.get("n_steps") or 0) or stoop_steps(float(params.get("rise_m") or 1.2), None)
        if n < 3:
            return False
        build_stoop(mb, fr, n_steps=n, width=float(params.get("width_m") or 1.7), mat=stoop_mat)
    elif kit == "fire_escape_bay_ny":
        build_fire_escape(mb, fr, floors=int(params.get("floors") or 5), floor_h=float(params.get("floor_h_m") or 3.2),
                          width=float(params.get("width_m") or 4.5), depth=float(params.get("depth_m") or 1.05),
                          first_floor=int(params.get("first_platform_floor") or 2), z_bot=z_bot)
    elif kit == "sidewalk_shed_ny":
        build_sidewalk_shed(mb, fr, width=float(params.get("width_m") or 8.0), depth=float(params.get("depth_m") or 2.4),
                            clear_h=float(params.get("clear_h_m") or 3.0))
    elif kit == "storefront_awning_ny":
        mats = ("Surface_BusLane_Red", "Surface_BikeLane_Green", METAL)
        build_awning(mb, fr, width=float(params.get("width_m") or 3.5), depth=float(params.get("depth_m") or 1.1),
                     z_m=float(params.get("z_m") or 2.75), mat=mats[seed % len(mats)])
    elif kit == "stepped_bleachers_ny":
        build_bleachers(mb, fr, width=float(params.get("width_m") or 10.0), depth=float(params.get("depth_m") or 3.0),
                        tiers=int(params.get("tiers") or 4), bays=int(params.get("bays") or 3))
    else:
        return False
    return True
