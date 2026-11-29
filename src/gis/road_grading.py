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
