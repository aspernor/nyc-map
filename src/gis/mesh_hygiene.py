"""Polygon hygiene + sliver-free triangulation for flat Layer 0 ground surfaces.

Two problems produced thousands of sliver triangles in the compiled ground mesh:

1. Unconstrained ``shapely.ops.triangulate`` (plain Delaunay of the ring vertices) filtered by a
   centroid-in-polygon test, run per clipped ``max_edge`` grid cell. Grid lines that graze a
   polygon edge leave hair-thin cell fragments, and Delaunay of concave fragments creates
   needle triangles (aspect up to 1e12 on ``sidewalks``).
2. Raw partition rings carry near-duplicate vertices, centimetre spikes and sub-snap necks left
   behind by the priority ``difference`` chain.

``quality_triangulate_polygon`` replaces (1): constrained Delaunay of the exact boundary,
incremental insertion of a world-aligned triangular lattice of interior Steiner points with
Lawson flips (boundary edges are constraints and never flip), then longest-edge splitting for any
edge still longer than ``max_edge_m``. Coverage is exact and edges stay ``<= max_edge_m``.

``clean_ground_polygon`` handles (2): grid snapping, a morphological opening that only ever removes
area (never invents it), and topology-preserving simplification with an area guard so a bad
simplification can never silently drop a whole pad (the old ``simplify().buffer(0)`` pattern can).
"""
from __future__ import annotations

import math
from typing import Any, Iterable

try:  # pragma: no cover - import guard mirrors road_graph.py
    import numpy as np
    import shapely
    from shapely.geometry import MultiPolygon, Polygon
    from shapely.ops import unary_union
except Exception:  # pragma: no cover
    np = None  # type: ignore[assignment]
    shapely = None  # type: ignore[assignment]
    Polygon = None  # type: ignore[assignment]
    MultiPolygon = None  # type: ignore[assignment]
    unary_union = None  # type: ignore[assignment]

# Audit thresholds (shared with the Phase 2 sliver audit): a triangle is a sliver when its
# longest-edge / altitude ratio exceeds 18 or its area is below 0.05 m^2.
SLIVER_ASPECT_MAX = 18.0
SLIVER_AREA_MIN_M2 = 0.05
DEFAULT_SNAP_M = 0.08
DEFAULT_GRID_M = 0.01
# Grow-then-cut reach (x snap_m): far enough that simplification can never pull a cleaned edge back
# across the higher-priority boundary it is about to be cut by.
GROW_FACTOR = 2.0

Tri = list[list[float]]


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------
def triangle_area_and_aspect(tri: Iterable[Iterable[float]]) -> tuple[float, float]:
    """Return ``(area_m2, aspect)`` where aspect = longest edge / altitude onto it (``inf`` if flat)."""
    (x0, y0), (x1, y1), (x2, y2) = [tuple(p)[:2] for p in tri]
    area = abs((x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)) * 0.5
    longest = max(math.hypot(x1 - x0, y1 - y0), math.hypot(x2 - x1, y2 - y1), math.hypot(x0 - x2, y0 - y2))
    if area <= 1e-12:
        return area, math.inf
    return area, (longest * longest) / (2.0 * area)


def is_sliver_triangle(tri: Iterable[Iterable[float]], *, aspect_max: float = SLIVER_ASPECT_MAX, area_min: float = SLIVER_AREA_MIN_M2) -> bool:
    area, aspect = triangle_area_and_aspect(tri)
    return area < area_min or aspect > aspect_max


def sliver_report(tris: list[Tri], *, aspect_max: float = SLIVER_ASPECT_MAX, area_min: float = SLIVER_AREA_MIN_M2) -> dict[str, Any]:
    """Count sliver triangles; ``max_aspect`` is capped at 1e12 so the report stays JSON-safe."""
    n_sl = 0
    max_aspect = 0.0
    area_sum = 0.0
    for t in tris:
        area, aspect = triangle_area_and_aspect(t)
        area_sum += area
        if area < area_min or aspect > aspect_max:
            n_sl += 1
            max_aspect = max(max_aspect, min(aspect, 1e12))
    return {"tris": len(tris), "slivers": n_sl, "max_sliver_aspect": round(max_aspect, 2), "area_m2": round(area_sum, 3)}


# ---------------------------------------------------------------------------
# Polygon hygiene
# ---------------------------------------------------------------------------
def iter_polygons(geom: Any) -> list[Any]:
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "Polygon":
        return [geom]
    out: list[Any] = []
    for g in getattr(geom, "geoms", []):
        out.extend(iter_polygons(g))
    return out


def _polygonal(geom: Any) -> Any:
    polys = [p for p in iter_polygons(geom) if not p.is_empty]
    if not polys:
        return Polygon()
    return polys[0] if len(polys) == 1 else MultiPolygon(polys)


def clean_ground_polygon(geom: Any, *, snap_m: float = DEFAULT_SNAP_M, grid_m: float = DEFAULT_GRID_M, min_area_m2: float = SLIVER_AREA_MIN_M2) -> Any:
    """Snap to a ``grid_m`` precision grid, strip sub-``snap_m`` necks/spikes and simplify at ``snap_m``.

    * The opening is intersected with the input, so it can only remove area (never extrude spikes).
    * Each part is simplified independently; if simplification moves its area by more than 2 %
      (or 0.5 m^2) the unsimplified part is kept instead of being dropped.
    """
    if shapely is None:
        raise RuntimeError("Shapely is required for clean_ground_polygon")
    if geom is None or geom.is_empty:
        return Polygon()
    g = _polygonal(shapely.make_valid(geom))
    if grid_m > 0:
        g = _polygonal(shapely.make_valid(shapely.set_precision(g, grid_m)))
    if g.is_empty:
        return Polygon()
    if snap_m > 0:
        e = 0.5 * snap_m
        opened = g.buffer(-e, join_style=2, mitre_limit=5.0).buffer(e, join_style=2, mitre_limit=5.0).intersection(g)
        g = _polygonal(opened)
    kept: list[Any] = []
    for p in iter_polygons(g):
        if p.area < min_area_m2:
            continue
        if snap_m > 0:
            simp = iter_polygons(shapely.make_valid(p.simplify(snap_m, preserve_topology=True)))
            s_area = sum(q.area for q in simp)
            if simp and abs(s_area - p.area) <= max(0.02 * p.area, 0.5):
                kept.extend(q for q in simp if q.area >= min_area_m2)
                continue
        kept.append(p)
    if not kept:
        return Polygon()
    out = unary_union(kept)
    if grid_m > 0:
        out = shapely.set_precision(out, grid_m * 0.5)
    return _polygonal(shapely.make_valid(out))


# ---------------------------------------------------------------------------
# Quality triangulation
# ---------------------------------------------------------------------------
def _orient(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _in_circle(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float], d: tuple[float, float]) -> float:
    """> 0 when ``d`` lies inside the circumcircle of CCW triangle ``a, b, c``."""
    adx, ady = a[0] - d[0], a[1] - d[1]
    bdx, bdy = b[0] - d[0], b[1] - d[1]
    cdx, cdy = c[0] - d[0], c[1] - d[1]
    return (
        (adx * adx + ady * ady) * (bdx * cdy - cdx * bdy)
        - (bdx * bdx + bdy * bdy) * (adx * cdy - cdx * ady)
        + (cdx * cdx + cdy * cdy) * (adx * bdy - bdx * ady)
    )


class _TriMesh:
    """CCW triangle mesh keyed by directed edges; constrained (boundary) edges are never flipped."""

    def __init__(self) -> None:
        self.pts: list[tuple[float, float]] = []
        self._key: dict[tuple[float, float], int] = {}
        self.tris: list[tuple[int, int, int]] = []
        self.alive: list[bool] = []
        self.edge: dict[tuple[int, int], int] = {}
        self.constrained: set[tuple[int, int]] = set()

    def pid(self, p: Iterable[float]) -> int:
        x, y = tuple(p)[:2]
        k = (round(float(x), 6), round(float(y), 6))
        i = self._key.get(k)
        if i is None:
            i = self._key[k] = len(self.pts)
            self.pts.append(k)
        return i

    def add(self, a: int, b: int, c: int) -> int:
        if _orient(self.pts[a], self.pts[b], self.pts[c]) < 0:
            b, c = c, b
        ti = len(self.tris)
        self.tris.append((a, b, c))
        self.alive.append(True)
        self.edge[(a, b)] = ti
        self.edge[(b, c)] = ti
        self.edge[(c, a)] = ti
        return ti

    def kill(self, ti: int) -> None:
        a, b, c = self.tris[ti]
        self.alive[ti] = False
        for e in ((a, b), (b, c), (c, a)):
            if self.edge.get(e) == ti:
                del self.edge[e]

    def _opp(self, ti: int, u: int, v: int) -> int:
        for x in self.tris[ti]:
            if x != u and x != v:
                return x
        raise ValueError("degenerate triangle")

    @staticmethod
    def _ukey(u: int, v: int) -> tuple[int, int]:
        return (u, v) if u < v else (v, u)

    def mark_boundary_constraints(self) -> None:
        for (u, v) in list(self.edge):
            if (v, u) not in self.edge:
                self.constrained.add(self._ukey(u, v))

    def legalize(self, stack: list[tuple[int, int]]) -> None:
        P = self.pts
        guard = 0
        while stack and guard < 200000:
            guard += 1
            u, v = stack.pop()
            t1 = self.edge.get((u, v))
            t2 = self.edge.get((v, u))
            if t1 is None or t2 is None or self._ukey(u, v) in self.constrained:
                continue
            p = self._opp(t1, u, v)
            q = self._opp(t2, v, u)
            if _in_circle(P[u], P[v], P[p], P[q]) <= 1e-12:
                continue
            if _orient(P[p], P[u], P[q]) <= 1e-12 or _orient(P[q], P[v], P[p]) <= 1e-12:
                continue
            self.kill(t1)
            self.kill(t2)
            self.add(u, q, p)
            self.add(q, v, p)
            stack.extend(((u, q), (q, v), (v, p), (p, u)))

    def locate(self, x: tuple[float, float], start: int) -> int | None:
        P = self.pts
        t: int | None = start
        steps = 0
        while t is not None and steps < 4096 and 0 <= t < len(self.tris) and self.alive[t]:
            steps += 1
            a, b, c = self.tris[t]
            nxt: int | None = -1
            for u, v in ((a, b), (b, c), (c, a)):
                if _orient(P[u], P[v], x) < 0:
                    nxt = self.edge.get((v, u))
                    break
            if nxt == -1:
                return t
            t = nxt
        for ti, alive in enumerate(self.alive):  # walk left the domain (holes / concavities): scan
            if alive:
                a, b, c = self.tris[ti]
                if _orient(P[a], P[b], x) >= 0 and _orient(P[b], P[c], x) >= 0 and _orient(P[c], P[a], x) >= 0:
                    return ti
        return None

    def insert(self, x: tuple[float, float], start: int) -> int:
        t = self.locate(x, start)
        if t is None:
            return start
        a, b, c = self.tris[t]
        P = self.pts
        if min(abs(_orient(P[a], P[b], x)), abs(_orient(P[b], P[c], x)), abs(_orient(P[c], P[a], x))) < 1e-6:
            return t  # on (or numerically on) an existing edge: skip, the lattice is only a density hint
        i = self.pid(x)
        self.kill(t)
        first = self.add(a, b, i)
        self.add(b, c, i)
        self.add(c, a, i)
        self.legalize([(a, b), (b, c), (c, a)])
        return first

    def split_long_edges(self, max_edge_m: float, max_rounds: int = 16) -> None:
        P = self.pts
        lim2 = max_edge_m * max_edge_m * 1.0001
        for _ in range(max_rounds):
            long_edges: set[tuple[int, int]] = set()
            for ti, alive in enumerate(self.alive):
                if not alive:
                    continue
                a, b, c = self.tris[ti]
                for u, v in ((a, b), (b, c), (c, a)):
                    if (P[u][0] - P[v][0]) ** 2 + (P[u][1] - P[v][1]) ** 2 > lim2:
                        long_edges.add(self._ukey(u, v))
            if not long_edges:
                return
            for (u, v) in sorted(long_edges):
                t1 = self.edge.get((u, v))
                t2 = self.edge.get((v, u))
                if t1 is None and t2 is None:
                    continue  # already flipped away this round
                m = self.pid(((P[u][0] + P[v][0]) * 0.5, (P[u][1] + P[v][1]) * 0.5))
                stack: list[tuple[int, int]] = []
                for tt, a, b in ((t1, u, v), (t2, v, u)):
                    if tt is None:
                        continue
                    c = self._opp(tt, a, b)
                    self.kill(tt)
                    self.add(a, m, c)
                    self.add(m, b, c)
                    stack.extend(((b, c), (c, a)))
                key = self._ukey(u, v)
                if key in self.constrained:
                    self.constrained.discard(key)
                    self.constrained.add(self._ukey(u, m))
                    self.constrained.add(self._ukey(m, v))
                self.legalize(stack)

    def output(self, ndigits: int = 3) -> list[Tri]:
        out: list[Tri] = []
        for ti, alive in enumerate(self.alive):
            if not alive:
                continue
            tri = [[round(self.pts[i][0], ndigits), round(self.pts[i][1], ndigits)] for i in self.tris[ti]]
            (x0, y0), (x1, y1), (x2, y2) = tri
            if abs((x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)) <= 2e-6:
                continue  # collapsed by output rounding
            out.append(tri)
        return out


def _triangulate_one_polygon(p: Any, max_edge_m: float | None) -> list[Tri]:
    mesh = _TriMesh()
    pb = shapely.segmentize(p, 0.6 * 0.85 * max_edge_m) if max_edge_m else p
    for t in shapely.constrained_delaunay_triangles(pb).geoms:
        c = list(t.exterior.coords)[:3]
        ids = [mesh.pid(q) for q in c]
        if len(set(ids)) < 3 or abs(_orient(mesh.pts[ids[0]], mesh.pts[ids[1]], mesh.pts[ids[2]])) <= 1e-12:
            continue
        mesh.add(*ids)
    mesh.mark_boundary_constraints()
    if max_edge_m:
        sp = 0.85 * max_edge_m
        inner = p.buffer(-0.5 * sp)
        if not inner.is_empty:
            minx, miny, maxx, maxy = p.bounds
            hx, hy = sp, sp * math.sqrt(3.0) / 2.0
            ox, oy = 0.0137 * sp, 0.0071 * sp  # irrational-ish offset: lattice never sits exactly on CDT edges
            xs: list[float] = []
            ys: list[float] = []
            for iy in range(math.floor(miny / hy), math.ceil(maxy / hy) + 1):
                off = 0.5 * hx if iy % 2 else 0.0
                row = list(range(math.floor(minx / hx) - 1, math.ceil(maxx / hx) + 2))
                if iy % 2:
                    row.reverse()  # boustrophedon order keeps point-location walks short
                for ix in row:
                    xs.append(ix * hx + off + ox)
                    ys.append(iy * hy + oy)
            if xs:
                pts = shapely.points(np.asarray(xs), np.asarray(ys))
                shapely.prepare(inner)
                mask = shapely.contains(inner, pts)
                start = 0
                for i in np.nonzero(mask)[0]:
                    start = mesh.insert((xs[int(i)], ys[int(i)]), start)
        mesh.split_long_edges(max_edge_m)
    return mesh.output()


def quality_triangulate_polygon(geom: Any, *, max_edge_m: float | None = 6.0, snap_m: float = 0.0, grid_m: float = 0.001) -> list[Tri]:
    """Triangulate a Polygon/MultiPolygon into CCW, exactly-covering, near-sliver-free triangles.

    ``max_edge_m`` bounds every triangle edge (``None`` = boundary-only constrained Delaunay).
    ``snap_m > 0`` first runs :func:`clean_ground_polygon` (which moves boundaries by up to ``snap_m``).
    """
    if shapely is None:
        raise RuntimeError("Shapely is required for quality_triangulate_polygon")
    if geom is None or geom.is_empty:
        return []
    if snap_m > 0:
        g = clean_ground_polygon(geom, snap_m=snap_m, grid_m=max(grid_m, DEFAULT_GRID_M))
    else:
        g = _polygonal(shapely.make_valid(geom))
        if grid_m > 0 and not g.is_empty:
            g = _polygonal(shapely.make_valid(shapely.set_precision(g, grid_m)))
    step = max(2.0, float(max_edge_m)) if max_edge_m else None
    out: list[Tri] = []
    for p in iter_polygons(g):
        if p.area < SLIVER_AREA_MIN_M2:
            continue
        try:
            out.extend(_triangulate_one_polygon(p, step))
        except Exception:
            out.extend(_fallback_triangulate(p))
    return out


def _fallback_triangulate(p: Any) -> list[Tri]:
    """Last resort: plain constrained Delaunay of the boundary (always exact coverage)."""
    out: list[Tri] = []
    try:
        for t in shapely.constrained_delaunay_triangles(p).geoms:
            c = [list(q)[:2] for q in list(t.exterior.coords)[:3]]
            if _orient(c[0], c[1], c[2]) < 0:
                c = [c[0], c[2], c[1]]
            out.append([[round(float(x), 3), round(float(y), 3)] for x, y in c])
    except Exception:
        pass
    return out


# ---------------------------------------------------------------------------
# Layer 0 partition hygiene (snap + crack-sealing underlay)
# ---------------------------------------------------------------------------
def _open_only(geom: Any, width_m: float) -> Any:
    """Morphological opening clipped to the input: removes sub-``width_m`` crumbs, never adds area."""
    if geom is None or geom.is_empty or width_m <= 0:
        return geom
    e = 0.5 * width_m
    opened = geom.buffer(-e, join_style=2, mitre_limit=5.0).buffer(e, join_style=2, mitre_limit=5.0)
    try:
        opened = opened.intersection(geom)
    except shapely.errors.GEOSException:
        # Degenerate (zero-length) mitre segments can defeat exact noding; a 0.1 mm snap-rounded overlay
        # nodes robustly and changes nothing at mesh scale.
        opened = shapely.intersection(shapely.make_valid(opened), shapely.make_valid(geom), grid_size=1e-4)
    polys = [p for p in iter_polygons(shapely.make_valid(opened)) if p.area >= SLIVER_AREA_MIN_M2]
    return _polygonal(unary_union(polys)) if polys else Polygon()


def sanitize_layer0_partition(
    geometries: dict[str, Any],
    keys: Iterable[str],
    *,
    order: Iterable[str] | None = None,
    snap_m: float = DEFAULT_SNAP_M,
    grid_m: float = DEFAULT_GRID_M,
) -> dict[str, Any]:
    """Clean the Layer 0 surfaces named in ``keys`` while keeping the partition strictly exclusive.

    ``order`` is the full priority order (defaults to ``keys``); layers in it but not in ``keys``
    (buildings, medians, courts, plazas...) are left untouched but still win over lower layers.

    Grow-snap-cut: each layer is grown by ``GROW_FACTOR * snap_m`` *into* the higher-priority area,
    cleaned, vertex-snapped onto the higher-priority boundary and then cut by it exactly. Shared
    edges therefore coincide (no overlaps, no needle tips where two independently simplified edges
    would cross) and ground a higher layer gave up while being cleaned is reclaimed. A final clipped
    opening removes sub-``snap_m`` crumbs; the area that removes is backed by
    :func:`build_crack_seal_underlay`. Clean *every* layer whose rings are serialized (pass the
    full priority order as ``keys``) so untouched raw edges never leak their micro-detail back in.
    """
    keys = list(keys)
    keyset = set(keys)
    order = list(order) if order is not None else keys
    order += [k for k in keys if k not in order]
    out = dict(geometries)
    claimed = Polygon()
    for k in order:
        g = geometries.get(k)
        if g is None or g.is_empty:
            if k in keyset:
                out[k] = Polygon()
            continue
        if k not in keyset:
            claimed = g if claimed.is_empty else claimed.union(g)
            continue
        if claimed.is_empty or snap_m <= 0:
            c = clean_ground_polygon(g, snap_m=snap_m, grid_m=grid_m)
            if not claimed.is_empty and not c.is_empty:
                c = _polygonal(shapely.make_valid(c.difference(claimed)))
        else:
            reach = GROW_FACTOR * snap_m
            grow = g.buffer(reach, join_style=2, mitre_limit=2.0).intersection(claimed)
            grown = unary_union([g, grow]) if not grow.is_empty else g
            c = clean_ground_polygon(grown, snap_m=snap_m, grid_m=grid_m)
            if not c.is_empty:
                # Snap onto the higher-priority boundary first so near-coincident edges become exactly
                # coincident: the cut then leaves neither crumbs nor shallow-crossing needle tips.
                c = _polygonal(shapely.make_valid(shapely.snap(c, claimed, reach)))
                c = _open_only(_polygonal(shapely.make_valid(c.difference(claimed))), snap_m)
        out[k] = c
        if not c.is_empty:
            claimed = c if claimed.is_empty else claimed.union(c)
    return out


def build_crack_seal_underlay(
    original_layers: Iterable[Any],
    *,
    exclude: Iterable[Any] = (),
    pad_m: float = 0.15,
    simplify_m: float = 0.04,
) -> Any:
    """Union of the *unsnapped* ground layers, padded by ``pad_m`` and minus ``exclude`` (water, voids).

    Rendered a few centimetres under every Layer 0 surface, it hides any hairline crack between
    independently-snapped layers (and float T-junction sparkles) without being visible itself.
    """
    parts = [g for g in original_layers if g is not None and not g.is_empty]
    if not parts:
        return Polygon()
    u = unary_union(parts).buffer(pad_m, join_style=2, mitre_limit=3.0)
    for ex in exclude:
        if ex is not None and not ex.is_empty:
            u = u.difference(ex)
    return clean_ground_polygon(u, snap_m=simplify_m, grid_m=DEFAULT_GRID_M)
