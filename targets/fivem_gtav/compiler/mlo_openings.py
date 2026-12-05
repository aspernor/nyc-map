"""Walk-in MLO see-through audit.

Every hole in the walk-in building's exterior wall must be an MLO exterior portal whose `room_from` room sits
right behind it (inside the footprint), and the MLO instance must decode to the same world heading as the
exterior shell entity. Otherwise the player looks straight through a hollow, single-sided shell.

Frames: "MLO local" is the CMloArchetypeDef frame (x = facade U axis, y = inward V axis, z up, origin at the
walk-in door). Room GLBs are glTF Y-up: (gx, gy, gz) -> MLO local (gx, -gz, gy).
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

SCAN_STEP_M = 0.20
SCAN_REACH_M = 0.90
SCAN_Z_LEVELS_M = (0.90, 1.90)
CORNER_SKIP_M = 0.30
MIN_OPENING_M = 0.45
PORTAL_MATCH_TOL_M = 0.35


def glb_triangles_mlo_local(glb_path: str | Path) -> np.ndarray:
    """All triangles of a room GLB as an (N, 3, 3) array in the MLO local frame."""
    import trimesh

    scene = trimesh.load(str(glb_path), force="scene")
    mesh = scene.to_geometry() if hasattr(scene, "to_geometry") else scene.dump(concatenate=True)
    tris = np.asarray(mesh.triangles, dtype=np.float64)
    out = np.empty_like(tris)
    out[..., 0] = tris[..., 0]
    out[..., 1] = -tris[..., 2]
    out[..., 2] = tris[..., 1]
    return out


def ray_hits(tris: np.ndarray, origins: np.ndarray, dirs: np.ndarray, max_t: float, chunk: int = 64) -> np.ndarray:
    """Moller-Trumbore, double-sided: True where the ray hits any triangle within (0, max_t]."""
    hits = np.zeros(len(origins), dtype=bool)
    if len(tris) == 0 or len(origins) == 0:
        return hits
    v0, e1, e2 = tris[:, 0], tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
    for s in range(0, len(origins), chunk):
        o = origins[s:s + chunk, None, :]
        d = dirs[s:s + chunk, None, :]
        p = np.cross(d, e2[None])
        det = np.einsum("rtk,tk->rt", p, e1)
        ok = np.abs(det) > 1e-12
        inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
        tv = o - v0[None]
        u = np.einsum("rtk,rtk->rt", tv, p) * inv
        q = np.cross(tv, e1[None])
        v = np.einsum("rtk,rtk->rt", np.broadcast_to(d, q.shape), q) * inv
        t = np.einsum("rtk,tk->rt", q, e2) * inv
        hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-6) & (t <= max_t)
        hits[s:s + chunk] = hit.any(axis=1)
    return hits


def _ring_is_ccw(ring: Sequence[Sequence[float]]) -> bool:
    a = 0.0
    for i in range(len(ring)):
        x0, y0 = ring[i][:2]
        x1, y1 = ring[(i + 1) % len(ring)][:2]
        a += x0 * y1 - x1 * y0
    return a > 0


def scan_wall_openings(
    tris: np.ndarray,
    ring_xy: Sequence[Sequence[float]],
    *,
    z_levels: Iterable[float] = SCAN_Z_LEVELS_M,
    step_m: float = SCAN_STEP_M,
    reach_m: float = SCAN_REACH_M,
    min_opening_m: float = MIN_OPENING_M,
) -> list[dict[str, Any]]:
    """Cast rays inward across every footprint edge at each z level; return runs of misses (see-through holes)."""
    ring = [tuple(map(float, p[:2])) for p in ring_xy]
    if len(ring) >= 2 and ring[0] == ring[-1]:
        ring = ring[:-1]
    ccw = _ring_is_ccw(ring)
    z_levels = tuple(z_levels)
    openings: list[dict[str, Any]] = []
    for i in range(len(ring)):
        a = np.array(ring[i])
        b = np.array(ring[(i + 1) % len(ring)])
        seg = b - a
        length = float(np.hypot(*seg))
        if length < 2 * CORNER_SKIP_M + step_m:
            continue
        t_dir = seg / length
        out_n = np.array([t_dir[1], -t_dir[0]]) if ccw else np.array([-t_dir[1], t_dir[0]])
        ss = np.arange(CORNER_SKIP_M, length - CORNER_SKIP_M + 1e-9, step_m)
        pts = a[None] + ss[:, None] * t_dir[None]
        miss_any = np.zeros(len(ss), dtype=bool)
        for z in z_levels:
            origins = np.column_stack([pts + out_n[None] * reach_m, np.full(len(ss), z)])
            dirs = np.tile(np.array([-out_n[0], -out_n[1], 0.0]), (len(ss), 1))
            miss_any |= ~ray_hits(tris, origins, dirs, 2.0 * reach_m)
        j = 0
        while j < len(ss):
            if not miss_any[j]:
                j += 1
                continue
            k = j
            while k + 1 < len(ss) and miss_any[k + 1]:
                k += 1
            s0, s1 = float(ss[j]) - 0.5 * step_m, float(ss[k]) + 0.5 * step_m
            if s1 - s0 >= min_opening_m:
                p0, p1 = a + s0 * t_dir, a + s1 * t_dir
                openings.append({
                    "edge": i, "s0": round(s0, 2), "s1": round(s1, 2), "width_m": round(s1 - s0, 2),
                    "p0": [round(float(p0[0]), 3), round(float(p0[1]), 3)],
                    "p1": [round(float(p1[0]), 3), round(float(p1[1]), 3)],
                    "inward": [round(float(-out_n[0]), 4), round(float(-out_n[1]), 4)],
                })
            j = k + 1
    return openings


def _seg_dist(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> float:
    ab = b - a
    t = 0.0 if not ab.any() else float(np.clip(np.dot(p - a, ab) / np.dot(ab, ab), 0.0, 1.0))
    return float(np.hypot(*(p - (a + t * ab))))


def _point_in_room(p: Sequence[float], room: dict[str, Any], z: float) -> bool:
    lo, hi = room["bb_min"], room["bb_max"]
    return lo[0] - 1e-3 <= p[0] <= hi[0] + 1e-3 and lo[1] - 1e-3 <= p[1] <= hi[1] + 1e-3 and lo[2] - 1e-3 <= z <= hi[2] + 1e-3


def uncovered_openings(openings: list[dict[str, Any]], manifest: dict[str, Any], *, tol_m: float = PORTAL_MATCH_TOL_M) -> list[dict[str, Any]]:
    """Openings not spanned by an exterior portal whose inner room lies directly behind the opening."""
    rooms = {int(r["index"]): r for r in manifest.get("rooms") or []}
    ext = []
    for p in manifest.get("portals") or []:
        if not (p.get("exterior") or int(p["room_to"]) == 0 or int(p["room_from"]) == 0):
            continue
        cs = np.array(p["corners"], dtype=float)
        lo = cs[np.argmin(cs[:, 0] + 1e-6 * cs[:, 1])][:2]
        hi = cs[np.argmax(cs[:, 0] + 1e-6 * cs[:, 1])][:2]
        inner = int(p["room_from"]) if int(p["room_to"]) == 0 else int(p["room_to"])
        z_mid = float(cs[:, 2].mean())
        ext.append((lo, hi, rooms.get(inner), z_mid, p.get("name")))
    bad = []
    for op in openings:
        p0, p1 = np.array(op["p0"]), np.array(op["p1"])
        inward = np.array(op["inward"])
        covered = False
        for lo, hi, room, z_mid, name in ext:
            if _seg_dist(p0, lo, hi) <= tol_m and _seg_dist(p1, lo, hi) <= tol_m:
                probe = 0.5 * (p0 + p1) + inward * 0.6
                if room is not None and _point_in_room(probe, room, z_mid):
                    covered = True
                    op["portal"] = name
                    break
        if not covered:
            bad.append(op)
    return bad


def decoded_heading_deg(quat: Any, *, mlo_instance: bool) -> float:
    """World heading a RAGE placement quaternion decodes to (entity: stored inverted; MLO instance: as-is)."""
    x, y, z, w = (float(quat.x), float(quat.y), float(quat.z), float(quat.w))
    h = math.degrees(2.0 * math.atan2(z, w))
    if not mlo_instance:
        h = -h
    return h % 360.0


def walkin_ring_mlo_local(site_features: dict[str, Any]) -> list[list[float]] | None:
    """The walk-in building footprint in the MLO local frame (x along the facade U axis, y inward V)."""
    wi = site_features.get("walkin_interior") or {}
    bid = str(wi.get("walkin_building_id") or "")
    b = next((b for b in site_features.get("buildings") or [] if str(b.get("id")) == bid), None)
    if b is None or not wi.get("door_edge_center_nu"):
        return None
    dx, dy = map(float, wi["door_edge_center_nu"])
    ux, uy = map(float, wi["u_axis_nu"])
    vx, vy = map(float, wi["v_axis_nu"])
    return [[(px - dx) * ux + (py - dy) * uy, (px - dx) * vx + (py - dy) * vy] for px, py in (p[:2] for p in b["ring"])]
