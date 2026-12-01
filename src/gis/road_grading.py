"""Grade the city's roads so no street is steeper than 15% (``AGENTS.md`` Layer 1 rule).

The ground (``src.gis.ground``) follows New York's real slopes. A few hundred road links still came out
steeper than 15% (0.8%), almost all where a block's own real ground eases into the regional surface
near the block edge, not on real steep streets. This lays those streets as smooth ramps:

1. On the road graph (nodes every ~30 m, at ground height), limit the grade of every ground link to
   ``TARGET_GRADE`` by moving node heights as little as possible (both ends share the change; deck
   nodes of expressways and bridges stay fixed).
2. Every link whose ends moved, or whose ground rises faster than ``MAX_GRADE`` between its ends, is laid
   as a straight ramp between its graded ends across the road width plus a shoulder, eased back into
   the natural ground over ``BLEND_M``.
3. The result is a correction on one city-wide lattice (``LATTICE_M`` in the street grid frame) that
   the ground field adds by bilinear interpolation, so every block reads the same values and
   neighbouring blocks still share their edges.
"""
from __future__ import annotations

import math
from typing import Any, Callable

MAX_GRADE = 0.15
TARGET_GRADE = 0.12     # under the limit, so blending and lattice interpolation stay within it
LATTICE_M = 5.0         # the HD ground grid spacing
SHOULDER_M = 3.0        # sidewalk beyond half the road width, graded with the road
BLEND_M = 12.0          # natural ground again this far beyond the shoulder
GROUND_KINDS = ("street", "seam")


def _smoothstep(e0: float, e1: float, x: float) -> float:
    t = min(1.0, max(0.0, (x - e0) / (e1 - e0)))
    return t * t * (3.0 - 2.0 * t)


def limit_grades(nodes: dict[int, Any], *, target: float = TARGET_GRADE, iterations: int = 400) -> dict[int, float]:
    """Node heights with every ground link at most ``target`` steep (deck nodes fixed)."""
    z = {k: float(n.z) for k, n in nodes.items()}
    movable = {k for k, n in nodes.items() if n.kind in GROUND_KINDS}
    links = []
    for a, n in nodes.items():
        for b in n.links:
            if b > a and b in nodes and (a in movable or b in movable):
                m = nodes[b]
                d = math.hypot(m.x - n.x, m.y - n.y)
                if d > 0.5:
                    links.append((a, b, d))
    for _ in range(iterations):
        worst = 0.0
        for a, b, d in links:
            dz = z[b] - z[a]
            excess = abs(dz) - target * d
            if excess <= 1e-4:
                continue
            worst = max(worst, excess)
            step = math.copysign(excess, dz)   # positive: b is too high relative to a
            if a in movable and b in movable:
                z[a] += step / 2.0
                z[b] -= step / 2.0
            elif a in movable:
                z[a] += step
            else:
                z[b] -= step
        if worst < 0.005:
            break
    return z


def corridor_corrections(nodes: dict[int, Any], graded: dict[int, float], base_h: Callable[[float, float], float], *,
                         to_uv: Callable, from_uv: Callable, max_grade: float = MAX_GRADE) -> dict[tuple[int, int], float]:
    """Lattice corrections that lay the affected links as ramps between their graded ends.

    Where corridors overlap (intersections, the wide seam streets) their ramps are blended by weight,
    so neighbouring lattice points never follow different roads.
    """
    acc: dict[tuple[int, int], list[float]] = {}   # lattice point -> [sum w, sum w*ramp, max w, base]
    for a, n in nodes.items():
        if n.kind not in GROUND_KINDS:
            continue
        for b, width in n.links.items():
            if b <= a or b not in nodes or nodes[b].kind not in GROUND_KINDS:
                continue
            m = nodes[b]
            za, zb = graded[a], graded[b]
            d = math.hypot(m.x - n.x, m.y - n.y)
            if d < 0.5:
                continue
            moved = abs(za - n.z) > 0.02 or abs(zb - m.z) > 0.02
            if not moved:
                steps = max(1, int(d // LATTICE_M))
                prev = base_h(n.x, n.y)
                for s in range(1, steps + 1):
                    t = s / steps
                    cur = base_h(n.x + (m.x - n.x) * t, n.y + (m.y - n.y) * t)
                    if abs(cur - prev) > max_grade * d / steps:
                        moved = True
                        break
                    prev = cur
            if not moved:
                continue
            half = max(float(width), 6.0) / 2.0 + SHOULDER_M
            reach = half + BLEND_M
            ua, va = to_uv(n.x, n.y)
            ub, vb = to_uv(m.x, m.y)
            du, dv = ub - ua, vb - va
            seg2 = du * du + dv * dv
            i0, i1 = math.floor((min(ua, ub) - reach) / LATTICE_M), math.ceil((max(ua, ub) + reach) / LATTICE_M)
            j0, j1 = math.floor((min(va, vb) - reach) / LATTICE_M), math.ceil((max(va, vb) + reach) / LATTICE_M)
            for i in range(i0, i1 + 1):
                for j in range(j0, j1 + 1):
                    u, v = i * LATTICE_M, j * LATTICE_M
                    t_raw = ((u - ua) * du + (v - va) * dv) / seg2
                    t = max(0.0, min(1.0, t_raw))
                    dist = math.hypot(u - (ua + t * du), v - (va + t * dv))
                    overrun = abs(t_raw - t) * math.sqrt(seg2)
                    if dist >= reach or overrun >= half:
                        continue
                    # Past its ends a corridor reaches only half the road width, fading out, and keeps
                    # its own slope there (a flat end cap leaked into the next street as a bump), so
                    # bends and intersections are covered and links meeting at a node blend smoothly.
                    w = 1.0 if dist <= half else 1.0 - _smoothstep(half, reach, dist)
                    w *= 1.0 - _smoothstep(0.0, half, overrun)
                    if w <= 0.0:
                        continue
                    ramp = za + (zb - za) * t_raw
                    slot = acc.get((i, j))
                    if slot is None:
                        x, y = from_uv(u, v)
                        slot = acc[(i, j)] = [0.0, 0.0, 0.0, base_h(x, y)]
                    slot[0] += w
                    slot[1] += w * ramp
                    slot[2] = max(slot[2], w)
    out = {}
    for key, (sw, swr, wmax, base) in acc.items():
        c = wmax * (swr / sw - base)   # blended ramp, eased in by the strongest corridor's weight
        if abs(c) > 0.005:
            out[key] = c
    return out


def grade_field(field: Any, graph: Any, *, to_uv: Callable, from_uv: Callable, rounds: int = 6) -> dict[str, Any]:
    """Compute and install road-grading corrections on ``field`` from a graph built on its ungraded ground.

    Runs a few rounds, each on the previous result: easing one graded street back into the natural
    ground can tilt a neighbouring street, which the next round then grades too.
    """
    total: dict[tuple[int, int], float] = {}
    moved: set[int] = set()
    used = 0
    for _ in range(rounds):
        for n in graph.nodes.values():
            if n.kind in GROUND_KINDS:
                n.z = field.height_m(n.x, n.y)
        graded = limit_grades(graph.nodes)
        moved |= {k for k, n in graph.nodes.items() if abs(graded[k] - n.z) > 0.02}
        add = corridor_corrections(graph.nodes, graded, field.height_m, to_uv=to_uv, from_uv=from_uv)
        used += 1
        if not add:
            break
        for key, c in add.items():
            total[key] = total.get(key, 0.0) + c
        field.set_corrections(total, LATTICE_M)
    for n in graph.nodes.values():
        if n.kind in GROUND_KINDS:
            n.z = field.height_m(n.x, n.y)
    return {"rounds": used, "nodes_moved": len(moved), "lattice_points": len(total),
            "max_change_m": round(max((abs(c) for c in total.values()), default=0.0), 2)}


def grade_spline_profile(
    points_xyz: list[tuple[float, float, float]],
    *,
    max_grade: float = MAX_GRADE,
    iterations: int = 120,
) -> list[tuple[float, float, float]]:
    """Clamp longitudinal elevation profile of a 3D road spline to ``<= max_grade``."""
    if len(points_xyz) < 2:
        return list(points_xyz)
    xs = [float(p[0]) for p in points_xyz]
    ys = [float(p[1]) for p in points_xyz]
    zs = [float(p[2]) for p in points_xyz]
    segs = [math.hypot(xs[i + 1] - xs[i], ys[i + 1] - ys[i]) for i in range(len(xs) - 1)]
    for _ in range(iterations):
        changed = False
        for i, d in enumerate(segs):
            if d < 1e-4:
                continue
            dz = zs[i + 1] - zs[i]
            excess = abs(dz) - max_grade * d
            if excess > 1e-4:
                step = math.copysign(excess * 0.5, dz)
                zs[i] += step
                zs[i + 1] -= step
                changed = True
        if not changed:
            break
    return [(xs[i], ys[i], round(zs[i], 3)) for i in range(len(xs))]


def smooth_bridge_deck_profile(
    centerline_xy: list[tuple[float, float]],
    start_z: float,
    end_z: float,
    clearance_h: float,
    *,
    samples: int = 24,
) -> list[tuple[float, float, float]]:
    """Compute a smooth parametric elevation profile for a bridge roadway deck spline.

    Endpoints lock strictly to ``start_z`` and ``end_z`` (the snapped real road
    node elevations) so bridge landings have zero vertical step.
    """
    if len(centerline_xy) < 2:
        return []
    cum = [0.0]
    for i in range(1, len(centerline_xy)):
        cum.append(cum[-1] + math.hypot(centerline_xy[i][0] - centerline_xy[i - 1][0],
                                        centerline_xy[i][1] - centerline_xy[i - 1][1]))
    total = cum[-1]
    if total < 1.0:
        return []
    n = max(4, int(samples))
    out: list[tuple[float, float, float]] = []
    for k in range(n + 1):
        t = k / n
        dist = total * t
        seg_i = 0
        while seg_i + 1 < len(cum) - 1 and cum[seg_i + 1] < dist:
            seg_i += 1
        seg_len = max(1e-6, cum[seg_i + 1] - cum[seg_i])
        u = max(0.0, min(1.0, (dist - cum[seg_i]) / seg_len))
        x = centerline_xy[seg_i][0] + (centerline_xy[seg_i + 1][0] - centerline_xy[seg_i][0]) * u
        y = centerline_xy[seg_i][1] + (centerline_xy[seg_i + 1][1] - centerline_xy[seg_i][1]) * u
        arch = float(clearance_h) * (math.sin(math.pi * t) ** 1.35)
        z = float(start_z) + (float(end_z) - float(start_z)) * t + arch
        out.append((round(x, 3), round(y, 3), round(z, 3)))
    return out


def _catmull_rom_scalar(p0: float, p1: float, p2: float, p3: float, t: float) -> float:
    """Evaluate a centripetal-safe uniform Catmull-Rom cubic spline at t in [0, 1]."""
    t2 = t * t
    t3 = t2 * t
    return 0.5 * (
        (2.0 * p1)
        + (-p0 + p2) * t
        + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
        + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3
    )


def smooth_road_centerline_spline_z(
    centerline_xy: list[tuple[float, float]],
    height_fn: Callable[[float, float], float],
    *,
    samples_per_seg: int = 4,
    max_grade: float = MAX_GRADE,
    smoothing_passes: int = 6,
    lock_endpoints: bool = True,
) -> list[tuple[float, float, float]]:
    """Smooth a road centerline's elevation (z) with a cubic spline so streets flow gently over hills.

    Steps:
      1. Sample terrain heights at the polyline vertices.
      2. Apply Laplacian smoothing passes (preserving endpoints when ``lock_endpoints=True``)
         to eliminate stair-stepping from discrete terrain grids.
      3. Clamp control-point grades to ``<= max_grade``.
      4. Upsample each span using a Catmull-Rom cubic spline and perform a final
         longitudinal grade clamp so no road segment ever exceeds ``max_grade``.
    """
    pts = [(float(p[0]), float(p[1])) for p in centerline_xy]
    if len(pts) < 2:
        return [(p[0], p[1], round(float(height_fn(p[0], p[1])), 3)) for p in pts]

    zs = [float(height_fn(x, y)) for x, y in pts]
    z_start, z_end = zs[0], zs[-1]

    # Smooth control elevations to kill grid stair-stepping before spline interpolation
    for _ in range(max(0, int(smoothing_passes))):
        nxt = list(zs)
        for i in range(1, len(zs) - 1):
            nxt[i] = 0.25 * zs[i - 1] + 0.50 * zs[i] + 0.25 * zs[i + 1]
        if lock_endpoints:
            nxt[0], nxt[-1] = z_start, z_end
        zs = nxt

    ctrl_graded = grade_spline_profile(
        [(pts[i][0], pts[i][1], zs[i]) for i in range(len(pts))],
        max_grade=max_grade,
    )
    ctrl_zs = [p[2] for p in ctrl_graded]
    if lock_endpoints and len(ctrl_zs) >= 2:
        ctrl_zs[0], ctrl_zs[-1] = round(z_start, 3), round(z_end, 3)

    # Upsample with Catmull-Rom cubic spline
    sub = max(1, int(samples_per_seg))
    dense: list[tuple[float, float, float]] = []
    n = len(pts)
    for i in range(n - 1):
        p0_z = ctrl_zs[max(0, i - 1)]
        p1_z = ctrl_zs[i]
        p2_z = ctrl_zs[i + 1]
        p3_z = ctrl_zs[min(n - 1, i + 2)]
        x0, y0 = pts[i]
        x1, y1 = pts[i + 1]
        steps = sub if i < n - 2 else sub
        for k in range(steps):
            t = k / steps
            x = x0 + (x1 - x0) * t
            y = y0 + (y1 - y0) * t
            z = _catmull_rom_scalar(p0_z, p1_z, p2_z, p3_z, t)
            dense.append((round(x, 3), round(y, 3), round(z, 3)))
    dense.append((round(pts[-1][0], 3), round(pts[-1][1], 3), round(ctrl_zs[-1], 3)))

    # Bidirectional (forward + backward) grade clamping keeps locked endpoints exact
    # while guaranteeing every single spline segment obeys <= max_grade.
    zs_out = [p[2] for p in dense]
    if lock_endpoints and len(zs_out) >= 2:
        zs_out[0] = z_start
        zs_out[-1] = z_end
    for _ in range(4):
        for i in range(1, len(zs_out) - (1 if lock_endpoints else 0)):
            dx = dense[i][0] - dense[i - 1][0]
            dy = dense[i][1] - dense[i - 1][1]
            max_dz = max_grade * math.hypot(dx, dy)
            dz = zs_out[i] - zs_out[i - 1]
            if dz > max_dz:
                zs_out[i] = zs_out[i - 1] + max_dz
            elif dz < -max_dz:
                zs_out[i] = zs_out[i - 1] - max_dz
        for i in range(len(zs_out) - 2, (0 if lock_endpoints else -1), -1):
            dx = dense[i + 1][0] - dense[i][0]
            dy = dense[i + 1][1] - dense[i][1]
            max_dz = max_grade * math.hypot(dx, dy)
            dz = zs_out[i] - zs_out[i + 1]
            if dz > max_dz:
                zs_out[i] = zs_out[i + 1] + max_dz
            elif dz < -max_dz:
                zs_out[i] = zs_out[i + 1] - max_dz
    return [(dense[i][0], dense[i][1], round(zs_out[i], 3)) for i in range(len(dense))]


def scurve_bridge_ramp_profile(
    centerline_xy: list[tuple[float, float]],
    start_z: float,
    end_z: float,
    *,
    clearance_h: float = 0.0,
    samples: int = 24,
) -> list[tuple[float, float, float]]:
    """Compute a smooth S-curve vertical profile for a bridge or highway ramp.

    Uses a C2 quintic/cubic S-curve ``s(t) = t*t*t*(t*(6*t - 15) + 10)`` between
    ``start_z`` and ``end_z`` plus an optional smooth river-clearance arch
    ``clearance_h * sin(pi * t)^1.5`` whose derivative is zero at both ends.
    Both endpoints lock strictly to ``(centerline_xy[0], start_z)`` and
    ``(centerline_xy[-1], end_z)`` so no ramp floats or drops off at a shoreline.
    """
    pts = [(float(p[0]), float(p[1])) for p in centerline_xy]
    if len(pts) < 2:
        return []
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
    total = cum[-1]
    if total < 0.5:
        return []

    n = max(4, int(samples))
    out: list[tuple[float, float, float]] = []
    z0, z1 = float(start_z), float(end_z)
    arch_h = max(0.0, float(clearance_h))

    for k in range(n + 1):
        t = k / n
        if k == 0:
            x, y, z = pts[0][0], pts[0][1], z0
        elif k == n:
            x, y, z = pts[-1][0], pts[-1][1], z1
        else:
            dist = total * t
            seg_i = 0
            while seg_i + 1 < len(cum) - 1 and cum[seg_i + 1] < dist:
                seg_i += 1
            seg_len = max(1e-6, cum[seg_i + 1] - cum[seg_i])
            u = max(0.0, min(1.0, (dist - cum[seg_i]) / seg_len))
            x = pts[seg_i][0] + (pts[seg_i + 1][0] - pts[seg_i][0]) * u
            y = pts[seg_i][1] + (pts[seg_i + 1][1] - pts[seg_i][1]) * u
            # Smooth C2 S-curve blend between start_z and end_z + smooth zero-slope arch
            s_curve = t * t * t * (t * (6.0 * t - 15.0) + 10.0)
            arch = arch_h * (math.sin(math.pi * t) ** 1.5)
            z = z0 + (z1 - z0) * s_curve + arch
        out.append((round(x, 3), round(y, 3), round(z, 3)))
    return out

