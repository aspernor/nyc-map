"""Layer 2 Clean-IP 1:1 NYC Architecture, Sloped-Terrain Draping & Streetscape Builder.

Converts real 1:1 NYC Planimetric & OSM features (sidewalks, parking lots with
aligned stall markings, athletic courts, grass lawns, fences/retaining walls,
courtyard/street canopies, parapets, and elevator bulkheads) into sloped-terrain
glTF geometry that sits flush on Claude's continuous ``GroundField`` without
exceeding the 20,000-triangle per-block streaming budget.
"""
from __future__ import annotations

import math
from typing import Any

from shapely.geometry import GeometryCollection, MultiPolygon, Polygon, box

UV_TILE_METRES = 4.0


def _to_gltf(gx: float, gy: float, gz: float) -> list[float]:
    return [float(gx), float(gz), float(-gy)]


def _nrm_gltf(nx: float, ny: float, nz: float) -> list[float]:
    return [float(nx), float(nz), float(-ny)]


def _ensure_ccw(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    area2 = sum(
        pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1]
        for i in range(len(pts))
    )
    return list(reversed(pts)) if area2 < 0.0 else list(pts)


def _point_in_poly(px: float, py: float, pts: list[tuple[float, float]]) -> bool:
    inside = False
    n = len(pts)
    j = n - 1
    for i in range(n):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def _interior_anchor(pts: list[tuple[float, float]]) -> tuple[float, float]:
    """Find a point guaranteed inside concave/cruciform footprints for rooftop bulkheads."""
    cx = sum(p[0] for p in pts) / len(pts)
    cy = sum(p[1] for p in pts) / len(pts)
    if _point_in_poly(cx, cy, pts):
        return cx, cy
    min_x, max_x = min(p[0] for p in pts), max(p[0] for p in pts)
    min_y, max_y = min(p[1] for p in pts), max(p[1] for p in pts)
    best_pt = (cx, cy)
    best_clear = -1.0
    for gx in range(7):
        for gy in range(7):
            tx = min_x + (max_x - min_x) * (gx + 1) / 8.0
            ty = min_y + (max_y - min_y) * (gy + 1) / 8.0
            if not _point_in_poly(tx, ty, pts):
                continue
            d = min(math.hypot(tx - vx, ty - vy) for vx, vy in pts)
            if d > best_clear:
                best_clear = d
                best_pt = (tx, ty)
    return best_pt


class GridHeightSampler:
    """Exact height interpolator matching ``glb_exporter._build_ground_grid_submesh``."""

    def __init__(self, ground_quad: Any):
        self.patches: list[dict[str, Any]] = []
        self.default_z = 0.0
        self.uv_origin = (0.0, 0.0)

        if ground_quad is None:
            return
        raw_list = list(ground_quad) if isinstance(ground_quad, (list, tuple)) and ground_quad and isinstance(ground_quad[0], dict) else ([ground_quad] if isinstance(ground_quad, dict) else [])
        for g in raw_list:
            if not isinstance(g, dict):
                continue
            if "uv_origin" in g and isinstance(g["uv_origin"], (list, tuple)) and len(g["uv_origin"]) >= 2:
                self.uv_origin = (float(g["uv_origin"][0]), float(g["uv_origin"][1]))
            grid = g.get("grid")
            fp = g.get("footprint_xy")
            if grid and fp and len(fp) == 4:
                p0 = (float(fp[0][0]), float(fp[0][1]))
                p1 = (float(fp[1][0]), float(fp[1][1]))
                p3 = (float(fp[3][0]), float(fp[3][1]))
                ex = (p1[0] - p0[0], p1[1] - p0[1])
                ey = (p3[0] - p0[0], p3[1] - p0[1])
                det = ex[0] * ey[1] - ex[1] * ey[0]
                if abs(det) > 1e-8:
                    self.patches.append({
                        "p0": p0,
                        "ex": ex,
                        "ey": ey,
                        "det": det,
                        "n": int(grid["n"]),
                        "zs": [float(v) for v in grid["z"]],
                    })
            else:
                self.default_z = float(g.get("z", g.get("base_z", 0.0)))

    def z_at(self, lx: float, ly: float) -> float:
        for pat in self.patches:
            dx = lx - pat["p0"][0]
            dy = ly - pat["p0"][1]
            ex, ey, det = pat["ex"], pat["ey"], pat["det"]
            s = (dx * ey[1] - dy * ey[0]) / det
            t = (ex[0] * dy - ex[1] * dx) / det
            if -0.05 <= s <= 1.05 and -0.05 <= t <= 1.05:
                n = pat["n"]
                fa = min(float(n), max(0.0, s * n))
                fb = min(float(n), max(0.0, t * n))
                ia = min(n - 1, max(0, int(math.floor(fa))))
                ib = min(n - 1, max(0, int(math.floor(fb))))
                u = min(1.0, max(0.0, fa - ia))
                v = min(1.0, max(0.0, fb - ib))
                zs = pat["zs"]
                stride = n + 1
                z00 = zs[ib * stride + ia]
                z10 = zs[ib * stride + ia + 1]
                z01 = zs[(ib + 1) * stride + ia]
                z11 = zs[(ib + 1) * stride + ia + 1]
                # Exact match to glb_exporter triangles: (i0,i1,i2) when v <= u, (i0,i2,i3) when v > u
                if v <= u:
                    return z00 + u * (z10 - z00) + v * (z11 - z10)
                return z00 + v * (z01 - z00) + u * (z11 - z01)
        return self.default_z


def _append_quad(
    bucket: dict[str, list[Any]],
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    p3: tuple[float, float, float],
    normal_game: tuple[float, float, float],
    u_span: float,
    v_span: float,
) -> None:
    base = len(bucket["positions"])
    bucket["positions"].extend([_to_gltf(*p0), _to_gltf(*p1), _to_gltf(*p2), _to_gltf(*p3)])
    n = _nrm_gltf(*normal_game)
    bucket["normals"].extend([n, n, n, n])
    bucket["uvs"].extend([
        [0.0, 0.0],
        [float(u_span), 0.0],
        [float(u_span), float(v_span)],
        [0.0, float(v_span)],
    ])
    bucket["indices"].extend([base, base + 1, base + 2, base, base + 2, base + 3])


def append_oriented_box(
    wall_bucket: dict[str, list[Any]],
    top_bucket: dict[str, list[Any]],
    cx: float,
    cy: float,
    len_u: float,
    wid_v: float,
    z0: float,
    height: float,
    ux: float = 1.0,
    uy: float = 0.0,
) -> None:
    """Append a 5-face (4 walls + top) oriented 3D box aligned to unit vector (ux, uy)."""
    if height <= 0.0 or len_u <= 0.0 or wid_v <= 0.0:
        return
    vx, vy = -uy, ux
    hu, hv = len_u * 0.5, wid_v * 0.5
    z1 = z0 + height

    c0 = (cx - ux * hu - vx * hv, cy - uy * hu - vy * hv)
    c1 = (cx + ux * hu - vx * hv, cy + uy * hu - vy * hv)
    c2 = (cx + ux * hu + vx * hv, cy + uy * hu + vy * hv)
    c3 = (cx - ux * hu + vx * hv, cy - uy * hu + vy * hv)
    corners = (c0, c1, c2, c3)
    normals = ((-vx, -vy, 0.0), (ux, uy, 0.0), (vx, vy, 0.0), (-ux, -uy, 0.0))
    lengths = (len_u, wid_v, len_u, wid_v)

    for i in range(4):
        a = corners[i]
        b = corners[(i + 1) % 4]
        _append_quad(
            wall_bucket,
            (a[0], a[1], z0),
            (b[0], b[1], z0),
            (b[0], b[1], z1),
            (a[0], a[1], z1),
            normals[i],
            lengths[i] / UV_TILE_METRES,
            height / UV_TILE_METRES,
        )

    _append_quad(
        top_bucket,
        (c0[0], c0[1], z1),
        (c1[0], c1[1], z1),
        (c2[0], c2[1], z1),
        (c3[0], c3[1], z1),
        (0.0, 0.0, 1.0),
        len_u / UV_TILE_METRES,
        wid_v / UV_TILE_METRES,
    )


def _append_sloped_beam(
    bucket: dict[str, list[Any]],
    x0: float,
    y0: float,
    z0_bot: float,
    x1: float,
    y1: float,
    z1_bot: float,
    thickness: float,
    height: float,
) -> None:
    """Append a sloped 3D rail/wall prism between `(x0, y0, z0_bot)` and `(x1, y1, z1_bot)`."""
    dx, dy = x1 - x0, y1 - y0
    seg_len = math.hypot(dx, dy)
    if seg_len < 0.08 or height <= 0.0:
        return
    ux, uy = dx / seg_len, dy / seg_len
    vx, vy = -uy * (thickness * 0.5), ux * (thickness * 0.5)
    nx, ny = -uy, ux

    # Two side faces + top cap (keeps fence tri count tiny while visible from all angles)
    b0 = (x0 - vx, y0 - vy, z0_bot)
    b1 = (x1 - vx, y1 - vy, z1_bot)
    b2 = (x1 + vx, y1 + vy, z1_bot)
    b3 = (x0 + vx, y0 + vy, z0_bot)

    t0 = (b0[0], b0[1], b0[2] + height)
    t1 = (b1[0], b1[1], b1[2] + height)
    t2 = (b2[0], b2[1], b2[2] + height)
    t3 = (b3[0], b3[1], b3[2] + height)

    u_s = seg_len / UV_TILE_METRES
    v_h = height / UV_TILE_METRES
    _append_quad(bucket, b0, b1, t1, t0, (-nx, -ny, 0.0), u_s, v_h)
    _append_quad(bucket, b2, b3, t3, t2, (nx, ny, 0.0), u_s, v_h)
    _append_quad(bucket, t0, t1, t2, t3, (0.0, 0.0, 1.0), u_s, thickness / UV_TILE_METRES)


def _extract_polys(geom: Any) -> list[Polygon]:
    if geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [geom] if geom.area >= 0.4 else []
    if isinstance(geom, (MultiPolygon, GeometryCollection)):
        out: list[Polygon] = []
        for g in geom.geoms:
            out.extend(_extract_polys(g))
        return out
    return []


def _split_holes_recursive(poly: Polygon, depth: int = 0) -> list[Polygon]:
    """Recursively cut a Shapely Polygon with interior holes into simple hole-free Polygons."""
    if not poly.interiors or depth > 7:
        return [poly] if poly.area >= 0.4 else []

    ring = Polygon(poly.interiors[0])
    minx, miny, maxx, maxy = poly.bounds
    hx, hy = ring.representative_point().coords[0]
    cut_vertical = (maxx - minx) >= (maxy - miny)

    if cut_vertical and minx + 0.05 < hx < maxx - 0.05:
        a = poly.intersection(box(minx - 1.0, miny - 1.0, hx, maxy + 1.0))
        b = poly.intersection(box(hx, miny - 1.0, maxx + 1.0, maxy + 1.0))
    elif miny + 0.05 < hy < maxy - 0.05:
        a = poly.intersection(box(minx - 1.0, miny - 1.0, maxx + 1.0, hy))
        b = poly.intersection(box(minx - 1.0, hy, maxx + 1.0, maxy + 1.0))
    else:
        mx, my = (minx + maxx) * 0.5, (miny + maxy) * 0.5
        a = poly.intersection(box(minx - 1.0, miny - 1.0, mx, maxy + 1.0))
        b = poly.intersection(box(mx, miny - 1.0, maxx + 1.0, maxy + 1.0))

    pieces: list[Polygon] = []
    for sub in _extract_polys(a) + _extract_polys(b):
        pieces.extend(_split_holes_recursive(sub, depth + 1))
    return pieces


def _slice_on_grid(poly: Polygon, step_m: float = 14.0) -> list[Polygon]:
    """Slice a simple polygon across a regular world-XY grid so sloped draping is smooth."""
    minx, miny, maxx, maxy = poly.bounds
    if maxx - minx <= step_m * 1.1 and maxy - miny <= step_m * 1.1:
        return [poly]
    gx0 = math.floor(minx / step_m) * step_m
    gy0 = math.floor(miny / step_m) * step_m
    out: list[Polygon] = []
    x = gx0
    while x < maxx - 1e-4:
        nx = x + step_m
        y = gy0
        while y < maxy - 1e-4:
            ny = y + step_m
            piece = poly.intersection(box(x, y, nx, ny))
            for sub in _extract_polys(piece):
                out.extend(_split_holes_recursive(sub))
            y = ny
        x = nx
    return out


def _poly_from_raw(raw: Any) -> Polygon | None:
    if isinstance(raw, dict):
        ext = raw.get("outer") or raw.get("pts") or raw.get("footprint_xy") or []
        holes = raw.get("holes") or []
    elif isinstance(raw, (list, tuple)):
        if raw and isinstance(raw[0], (list, tuple)) and isinstance(raw[0][0], (list, tuple)):
            ext, holes = raw[0], raw[1:]
        else:
            ext, holes = raw, []
    else:
        return None
    if len(ext) < 3:
        return None
    clean_holes = [[(float(p[0]), float(p[1])) for p in h] for h in holes if len(h) >= 3]
    p = Polygon([(float(p[0]), float(p[1])) for p in ext], clean_holes).buffer(0)
    return p if isinstance(p, Polygon) and p.area >= 0.5 else None


def _emit_ring_curbs(
    curb_bucket: dict[str, list[Any]],
    ring_coords: list[tuple[float, float]],
    sampler: GridHeightSampler,
    lift_m: float,
    curb_h: float,
    is_outer: bool,
    step_m: float = 12.0,
) -> int:
    """Emit crisp vertical sidewalk curb skirts along ring edges inside the block interior."""
    pts = list(ring_coords[:-1])
    if len(pts) < 3:
        return 0
    # Ensure outward normal matches exterior (CCW) vs hole (CW)
    area2 = sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts)))
    if (is_outer and area2 < 0) or (not is_outer and area2 > 0):
        pts.reverse()

    added_tris = 0
    for i in range(len(pts)):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % len(pts)]
        dx, dy = x1 - x0, y1 - y0
        seg_len = math.hypot(dx, dy)
        if seg_len < 0.35:
            continue
        nx, ny = dy / seg_len, -dx / seg_len
        n_sub = max(1, int(math.ceil(seg_len / step_m)))
        for s in range(n_sub):
            t0, t1 = s / n_sub, (s + 1) / n_sub
            ax, ay = x0 + dx * t0, y0 + dy * t0
            bx, by = x0 + dx * t1, y0 + dy * t1
            zt0 = sampler.z_at(ax, ay) + lift_m
            zt1 = sampler.z_at(bx, by) + lift_m
            _append_quad(
                curb_bucket,
                (ax, ay, zt0 - curb_h),
                (bx, by, zt1 - curb_h),
                (bx, by, zt1),
                (ax, ay, zt0),
                (nx, ny, 0.0),
                (seg_len / n_sub) / UV_TILE_METRES,
                curb_h / UV_TILE_METRES,
            )
            added_tris += 2
    return added_tris


def drape_polygons_to_bucket(
    bucket: dict[str, list[Any]],
    poly_items: list[Any],
    sampler: GridHeightSampler,
    lift_m: float,
    *,
    grid_step_m: float = 14.0,
    curb_bucket: dict[str, list[Any]] | None = None,
    curb_h: float = 0.0,
    max_tris: int | None = None,
) -> int:
    """Drape real Planimetric/OSM polygons onto the sloped ground grid.

    ``max_tris`` is a hard cap on triangles emitted by this call (curbs included).
    """
    from .glb_exporter import _parse_footprint_xy, _signed_area_2d, _triangulate_ccw_polygon

    ox, oy = sampler.uv_origin
    tris_added = 0

    for item in poly_items:
        if max_tris is not None and tris_added >= max_tris:
            break
        heading_deg = float(item.get("heading_deg", 0.0)) if isinstance(item, dict) else None
        poly = _poly_from_raw(item)
        if poly is None:
            continue

        ca = sa = None
        if heading_deg is not None and abs(heading_deg) > 1e-3:
            rad = math.radians(-heading_deg)
            ca, sa = math.cos(rad), math.sin(rad)

        if curb_bucket is not None and curb_h > 0.0:
            perim = poly.exterior.length + sum(h.length for h in poly.interiors)
            n_verts = len(poly.exterior.coords) + sum(len(h.coords) for h in poly.interiors)
            curb_cost = 2 * (int(math.ceil(perim / 12.0)) + n_verts)
            if max_tris is None or tris_added + curb_cost <= max_tris:
                tris_added += _emit_ring_curbs(curb_bucket, list(poly.exterior.coords), sampler, lift_m, curb_h, True)
                for hole in poly.interiors:
                    tris_added += _emit_ring_curbs(curb_bucket, list(hole.coords), sampler, lift_m, curb_h, False)

        for simple in _split_holes_recursive(poly):
            for cell_poly in _slice_on_grid(simple, step_m=grid_step_m):
                raw_coords = list(cell_poly.exterior.coords)[:-1]
                if len(raw_coords) < 3:
                    continue
                try:
                    pts = _parse_footprint_xy(raw_coords)
                except ValueError:
                    continue
                if abs(_signed_area_2d(pts)) < 0.08:
                    continue
                if _signed_area_2d(pts) < 0.0:
                    pts.reverse()
                tri_list = _triangulate_ccw_polygon(pts)
                if not tri_list:
                    continue
                if max_tris is not None and tris_added + len(tri_list) > max_tris:
                    return tris_added

                base_idx = len(bucket["positions"])
                g_pts = [(x, y, sampler.z_at(x, y) + lift_m) for x, y in pts]

                # Compute smooth triangle-averaged vertex normals
                acc = [[0.0, 0.0, 0.0] for _ in g_pts]
                for ia, ib, ic in tri_list:
                    pa, pb, pc = g_pts[ia], g_pts[ib], g_pts[ic]
                    ux, uy, uz = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
                    vx, vy, vz = pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]
                    nx = uy * vz - uz * vy
                    ny = uz * vx - ux * vz
                    nz = ux * vy - uy * vx
                    for idx in (ia, ib, ic):
                        acc[idx][0] += nx
                        acc[idx][1] += ny
                        acc[idx][2] += nz

                for idx, (gx, gy, gz) in enumerate(g_pts):
                    nx, ny, nz = acc[idx]
                    nlen = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
                    bucket["positions"].append(_to_gltf(gx, gy, gz))
                    bucket["normals"].append(_nrm_gltf(nx / nlen, ny / nlen, nz / nlen))
                    wx, wy = gx + ox, gy + oy
                    if ca is not None and sa is not None:
                        rx = wx * ca - wy * sa
                        ry = wx * sa + wy * ca
                        bucket["uvs"].append([rx / UV_TILE_METRES, ry / UV_TILE_METRES])
                    else:
                        bucket["uvs"].append([wx / UV_TILE_METRES, wy / UV_TILE_METRES])

                for ia, ib, ic in tri_list:
                    bucket["indices"].extend([base_idx + ia, base_idx + ib, base_idx + ic])
                    tris_added += 1

    return tris_added


def drape_curb_edges_to_bucket(
    bucket: dict[str, list[Any]],
    curb_edges: list[dict[str, Any]],
    sampler: GridHeightSampler,
    *,
    road_lift_m: float,
    walk_lift_m: float,
    max_tris: int | None = None,
) -> int:
    """Emit a vertical curb face on every derived road/sidewalk boundary segment.

    Each face runs from the roadway surface up to the sidewalk surface and faces the road
    (``nx, ny`` from ``src.gis.curb_edges``), so the step height is exactly the lift difference.
    """
    tris = 0
    for rec in curb_edges:
        if max_tris is not None and tris + 2 > max_tris:
            break
        coords = rec.get("coords") or []
        if len(coords) < 2:
            continue
        (x0, y0), (x1, y1) = (float(coords[0][0]), float(coords[0][1])), (float(coords[-1][0]), float(coords[-1][1]))
        nx, ny = float(rec.get("nx", 0.0)), float(rec.get("ny", 0.0))
        seg = math.hypot(x1 - x0, y1 - y0)
        if seg < 0.05:
            continue
        # _append_quad's front face is (p1 - p0) x +Z; flip the run if that points away from the road.
        dx, dy = x1 - x0, y1 - y0
        if dy * nx - dx * ny < 0.0:
            x0, y0, x1, y1 = x1, y1, x0, y0
        z0, z1 = sampler.z_at(x0, y0), sampler.z_at(x1, y1)
        _append_quad(
            bucket,
            (x0, y0, z0 + road_lift_m),
            (x1, y1, z1 + road_lift_m),
            (x1, y1, z1 + walk_lift_m),
            (x0, y0, z0 + walk_lift_m),
            (nx, ny, 0.0),
            seg / UV_TILE_METRES,
            max(0.01, walk_lift_m - road_lift_m) / UV_TILE_METRES,
        )
        tris += 2
    return tris


def drape_fences_to_bucket(
    metal_bucket: dict[str, list[Any]],
    concrete_bucket: dict[str, list[Any]],
    grass_bucket: dict[str, list[Any]],
    fences: list[dict[str, Any]],
    sampler: GridHeightSampler,
    max_tris: int = 2400,
) -> int:
    """Emit sloped 3D real fences, retaining walls, hedges, and athletic-court cages."""
    tris = 0
    for rec in fences:
        if tris >= max_tris:
            break
        coords = rec.get("coords") or []
        if len(coords) < 2:
            continue
        kind = str(rec.get("kind", "fence")).lower()
        height = float(rec.get("height", 3.2 if kind == "court_fence" else (1.45 if "wall" in kind else 1.15)))
        is_wall = "wall" in kind
        is_hedge = kind == "hedge"
        bucket = concrete_bucket if is_wall else (grass_bucket if is_hedge else metal_bucket)
        step_m = 6.0 if (is_wall or is_hedge) else 3.4
        thick = 0.28 if is_wall else (0.55 if is_hedge else 0.08)

        for i in range(len(coords) - 1):
            x0, y0 = float(coords[i][0]), float(coords[i][1])
            x1, y1 = float(coords[i + 1][0]), float(coords[i + 1][1])
            seg_len = math.hypot(x1 - x0, y1 - y0)
            if seg_len < 0.3:
                continue
            n_sub = max(1, int(math.ceil(seg_len / step_m)))
            for s in range(n_sub):
                if tris >= max_tris:
                    break
                t0, t1 = s / n_sub, (s + 1) / n_sub
                ax, ay = x0 + (x1 - x0) * t0, y0 + (y1 - y0) * t0
                bx, by = x0 + (x1 - x0) * t1, y0 + (y1 - y0) * t1
                za = sampler.z_at(ax, ay) + 0.06
                zb = sampler.z_at(bx, by) + 0.06

                if is_wall or is_hedge:
                    _append_sloped_beam(bucket, ax, ay, za, bx, by, zb, thick, height)
                    tris += 6
                else:
                    # Top rail + bottom rail (+ mid rail for 3.2m basketball court fences)
                    rail_offsets = [0.14, height - 0.08]
                    if height >= 2.3:
                        rail_offsets.append(height * 0.52)
                    for ro in rail_offsets:
                        _append_sloped_beam(bucket, ax, ay, za + ro, bx, by, zb + ro, thick, 0.07)
                        tris += 6
                    # Start post (+ closing post at end of polyline)
                    append_oriented_box(bucket, bucket, ax, ay, 0.09, 0.09, za, height + 0.04)
                    tris += 10
            if not is_wall and not is_hedge and tris < max_tris:
                ex, ey = float(coords[-1][0]), float(coords[-1][1])
                append_oriented_box(bucket, bucket, ex, ey, 0.09, 0.09, sampler.z_at(ex, ey) + 0.06, height + 0.04)
                tris += 10
    return tris


def emit_building_arch_details(
    buckets: dict[str, dict[str, list[Any]]],
    pts_raw: list[tuple[float, float]],
    base_z: float,
    height: float,
    btype: Any,
    wall_mat: str,
    *,
    sampler: GridHeightSampler | None = None,
    has_parts: bool = False,
    allow_parapet: bool = True,
    is_mlo_open: bool = False,
    facade_recipe: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Emit source-derived clean-IP facade/roof details for one building.

    ``facade_recipe`` is a classification made from the building's public
    footprint, height and land-use attributes.  It never contains copied
    signs, address text, a logo, or a photographic facade.  It gives a narrow
    rowhouse a stoop and vertical window rhythm, a mixed-use building a
    transparent ground-floor bay, and a larger apartment house a denser
    regular facade -- instead of assigning every source building the same
    brick box treatment.
    """
    if len(pts_raw) < 3 or height < 7.0:
        return {}
    pts = _ensure_ccw(pts_raw)
    top_z = base_z + height
    btype_str = str(btype).strip().lower()
    is_project = btype_str in ("5", "project", "project_tower", "nycha")

    concrete_bucket = buckets["WallSurface_Concrete"]
    wall_bucket = buckets[wall_mat]
    glass_bucket = buckets["WallSurface_Glass"]
    metal_bucket = buckets.get("Fence_Metal", concrete_bucket)
    sidewalk_bucket = buckets.get("Ground_Concrete", concrete_bucket)

    longest_edge: tuple[float, float, float, float, float] | None = None
    for i in range(len(pts)):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % len(pts)]
        elen = math.hypot(x1 - x0, y1 - y0)
        if elen >= 0.8 and (longest_edge is None or elen > longest_edge[4]):
            longest_edge = (x0, y0, x1, y1, elen)
        if allow_parapet and elen >= 1.2:
            ux, uy = (x1 - x0) / elen, (y1 - y0) / elen
            nx, ny = uy, -ux
            mx, my = (x0 + x1) * 0.5 - nx * 0.16, (y0 + y1) * 0.5 - ny * 0.16
            parapet_h = 0.85 if is_project else 0.55
            # Concrete top cap (NOT RoofSurface_Tar, keeping navmesh compilation fast)
            append_oriented_box(wall_bucket, concrete_bucket, mx, my, elen, 0.34, top_z, parapet_h, ux, uy)

    recipe = facade_recipe or {}
    family = str(recipe.get("family") or "").strip().lower()
    try:
        variant = int(recipe.get("variant", 0))
    except (TypeError, ValueError):
        variant = 0
    try:
        floor_count = max(1, min(120, int(recipe.get("floor_count", round(height / 3.25)))))
    except (TypeError, ValueError):
        floor_count = max(1, min(120, round(height / 3.25)))

    # The longest public-footprint edge is an intentionally conservative
    # facade proxy.  A dedicated frontage source can replace it later, but it
    # yields visible, deterministic architecture now without inventing a real
    # shop name or copying a photographed elevation.
    if longest_edge is not None and family:
        x0, y0, x1, y1, elen = longest_edge
        ux, uy = (x1 - x0) / elen, (y1 - y0) / elen
        nx, ny = uy, -ux  # exterior/right normal of a CCW perimeter
        floor_h = max(2.55, height / floor_count)
        facade_z = (sampler.z_at((x0 + x1) * 0.5, (y0 + y1) * 0.5) if sampler is not None else base_z) + 0.10

        # A shallow clean-IP glass inset layer establishes actual window
        # placement at street level.  It is geometry, not a deceptive texture
        # or a claimed replica of a particular address.  Cap panels hard so a
        # dense block stays inside the tile's streaming triangle budget.
        if family not in ("industrial_lowrise", "campus_tower") and elen >= 4.2:
            cols = min(5, max(2, int(elen / (3.0 if family == "rowhouse_brownstone" else 3.8))))
            shown_floors = min(4, max(1, floor_count - (1 if family == "mixed_use_streetfront" else 0)))
            panel_w = min(1.35, max(0.68, (elen / cols) * 0.46))
            panel_h = min(1.65, max(1.05, floor_h * 0.53))
            for level in range(shown_floors):
                z = facade_z + floor_h * (level + 0.34)
                # Reserve the ground floor of a mixed-use building for bays.
                if family == "mixed_use_streetfront" and level == 0:
                    continue
                for col in range(cols):
                    t = (col + 0.5) / cols
                    px, py = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
                    append_oriented_box(
                        glass_bucket, metal_bucket,
                        px + nx * 0.045, py + ny * 0.045,
                        panel_w, 0.09, z, panel_h, ux, uy,
                    )

        if family == "mixed_use_streetfront" and elen >= 5.0:
            bays = min(4, max(2, int(elen / 3.2)))
            bay_w = min(2.25, (elen / bays) * 0.72)
            bay_h = min(3.6, max(2.6, floor_h * 1.05))
            for col in range(bays):
                t = (col + 0.5) / bays
                px, py = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
                append_oriented_box(glass_bucket, metal_bucket, px + nx * 0.06, py + ny * 0.06,
                                    bay_w, 0.12, facade_z + 0.08, bay_h, ux, uy)
            # A plain awning/cornice is intentionally unbranded.
            append_oriented_box(metal_bucket, metal_bucket, (x0 + x1) * 0.5 + nx * 0.42,
                                (y0 + y1) * 0.5 + ny * 0.42, min(elen * 0.88, 14.0), 0.85,
                                facade_z + bay_h - 0.12, 0.14, ux, uy)

        if family == "rowhouse_brownstone" and elen >= 4.5:
            # Small stacked stoop placed outside the inferred frontage; unlike
            # an arbitrary plaza it is tied to this individual narrow parcel.
            stair_w = min(3.2, max(1.7, elen * 0.38))
            for step in range(4):
                depth = 0.48 + step * 0.30
                append_oriented_box(
                    concrete_bucket, concrete_bucket,
                    (x0 + x1) * 0.5 + nx * (0.34 + depth * 0.5),
                    (y0 + y1) * 0.5 + ny * (0.34 + depth * 0.5),
                    stair_w, depth, facade_z, 0.16 * (step + 1), ux, uy,
                )
            append_oriented_box(glass_bucket, metal_bucket, (x0 + x1) * 0.5 + nx * 0.055,
                                (y0 + y1) * 0.5 + ny * 0.055, 1.15, 0.10,
                                facade_z + 0.62, min(2.25, floor_h * 0.72), ux, uy)

        # Cornice changes the skyline and breaks the repeated flat brick-box
        # silhouette.  Its small depth is suitable for clean generated art and
        # does not copy a distinctive protected facade ornament.
        if family in ("rowhouse_brownstone", "tenement_midrise", "prewar_apartment", "mixed_use_streetfront"):
            cornice_d = 0.30 + 0.05 * (variant % 3)
            append_oriented_box(wall_bucket, concrete_bucket,
                                (x0 + x1) * 0.5 + nx * cornice_d * 0.5,
                                (y0 + y1) * 0.5 + ny * cornice_d * 0.5,
                                elen + 0.18, cornice_d, top_z - 0.55, 0.34, ux, uy)

    # Central brick/concrete elevator bulkhead & stair penthouse (skip if real OSM building:part tiers already exist)
    min_x, max_x = min(p[0] for p in pts), max(p[0] for p in pts)
    min_y, max_y = min(p[1] for p in pts), max(p[1] for p in pts)
    span = min(max_x - min_x, max_y - min_y)
    if (not has_parts) and height >= 14.0 and span >= 8.0 and longest_edge is not None:
        ax, ay = _interior_anchor(pts)
        ux = (longest_edge[2] - longest_edge[0]) / longest_edge[4]
        uy = (longest_edge[3] - longest_edge[1]) / longest_edge[4]
        bh_u = min(5.4, span * 0.35) if is_project else min(4.2, span * 0.28)
        bh_v = min(4.6, span * 0.31) if is_project else min(3.6, span * 0.26)
        bh_h = 4.4 if is_project else 3.1
        bulk_mat = wall_bucket if is_project else concrete_bucket
        append_oriented_box(bulk_mat, concrete_bucket, ax, ay, bh_u, bh_v, top_z, bh_h, ux, uy)
        if height >= 26.0:
            append_oriented_box(
                bulk_mat, concrete_bucket, ax, ay, bh_u * 0.56, bh_v * 0.56, top_z + bh_h, 2.2, ux, uy
            )

    # Ground-floor lobby entrance canopy seated accurately at sloped door ground_z
    portal_info: dict[str, Any] = {}
    if longest_edge is not None and longest_edge[4] >= 6.5 and height >= 8.5 and (is_project or height >= 16.0):
        x0, y0, x1, y1, elen = longest_edge
        ux, uy = (x1 - x0) / elen, (y1 - y0) / elen
        nx, ny = uy, -ux
        ex, ey = (x0 + x1) * 0.5, (y0 + y1) * 0.5
        door_z = (sampler.z_at(ex, ey) if sampler is not None else base_z) + 0.14
        canopy_w = min(3.8, elen * 0.42)
        canopy_d = 1.55
        append_oriented_box(
            concrete_bucket, concrete_bucket, ex + nx * (canopy_d * 0.5), ey + ny * (canopy_d * 0.5),
            canopy_w, canopy_d, door_z + 3.15, 0.24, ux, uy
        )
        if not is_mlo_open:
            append_oriented_box(
                metal_bucket, metal_bucket, ex + nx * 0.07, ey + ny * 0.07, 2.3, 0.14, door_z, 2.65, ux, uy
            )
            append_oriented_box(
                glass_bucket, glass_bucket, ex + nx * 0.12, ey + ny * 0.12, 1.9, 0.08, door_z + 0.12, 2.35, ux, uy
            )
        portal_info = {
            "x": round(ex, 3),
            "y": round(ey, 3),
            "z": round(door_z, 3),
            "heading_deg": round(math.degrees(math.atan2(-nx, ny)), 2),
        }
    return portal_info


def emit_real_nyc_block_details(
    buckets: dict[str, dict[str, list[Any]]],
    buildings: list[dict[str, Any]],
    *,
    ground_quad: Any = None,
    real_features: dict[str, Any] | None = None,
    arch_details: bool = False,
    max_tris: int = 20_000,
) -> None:
    """Drapes 1:1 NYC sidewalks, parking lots, lawns, courts, fences & arch details within `max_tris`."""
    from .glb_exporter import _parse_footprint_xy, _resolve_wall_material

    sampler = GridHeightSampler(ground_quad)

    def current_tris() -> int:
        return sum(len(b["indices"]) // 3 for b in buckets.values())

    # Priority 2: Real 1:1 ground overlays.  Road pavement comes first so
    # the exact surveyed roadway silhouette replaces the coarse ground grid;
    # sidewalks, parking and landscape are subsequently layered at their
    # proper elevations.
    if real_features:
        # Source layers can contain overlapping rows for one physical surface
        # (notably multi-sport courts).  Canonicalize them once before
        # tessellation so the renderer never emits stacked ground triangles.
        from src.gis.ground_topology import canonicalize_ground_features
        real_features = canonicalize_ground_features(real_features)
        est_rem = max_tris - current_tris()
        # Use finer 14m draping grid unless a dense skyscraper block needs 24m grid to fit budget
        grid_step = 14.0 if est_rem > 10_500 else 26.0
        curb_bucket = buckets["WallSurface_Concrete"] if est_rem > 8_500 else None

        if real_features.get("road_pavements") and current_tris() < max_tris - 2200:
            drape_polygons_to_bucket(
                buckets["Ground_Asphalt"],
                real_features["road_pavements"],
                sampler,
                lift_m=0.04,
                grid_step_m=grid_step,
                max_tris=max(0, max_tris - current_tris() - 250),
            )

        if real_features.get("parking_lots") and current_tris() < max_tris - 1800:
            drape_polygons_to_bucket(
                buckets["Ground_Parking"],
                real_features["parking_lots"],
                sampler,
                lift_m=0.06,
                grid_step_m=grid_step,
                max_tris=max(0, max_tris - current_tris() - 250),
            )

        if real_features.get("grass_lawns") and current_tris() < max_tris - 1400:
            drape_polygons_to_bucket(
                buckets["Ground_Grass"],
                real_features["grass_lawns"],
                sampler,
                lift_m=0.08,
                grid_step_m=grid_step,
                max_tris=max(0, max_tris - current_tris() - 250),
            )

        if real_features.get("athletic_courts") and current_tris() < max_tris - 1200:
            court_polys = [c["poly"] if isinstance(c, dict) and "poly" in c else c for c in real_features["athletic_courts"]]
            drape_polygons_to_bucket(
                buckets["Ground_Concrete"],
                court_polys,
                sampler,
                lift_m=0.11,
                grid_step_m=grid_step,
                max_tris=max(0, max_tris - current_tris() - 250),
            )

        # Curbs come from the surveyed road/sidewalk boundary when it was derived; the legacy
        # "every sidewalk edge" skirt is only a fallback for callers without curb_edges.
        curb_edges = real_features.get("curb_edges") or []
        walk_lift = 0.19 if curb_edges else 0.14
        if real_features.get("sidewalks") and current_tris() < max_tris - 900:
            drape_polygons_to_bucket(
                buckets["Ground_Concrete"],
                real_features["sidewalks"],
                sampler,
                lift_m=walk_lift,
                grid_step_m=grid_step,
                curb_bucket=None if curb_edges else curb_bucket,
                curb_h=0.14 if (curb_bucket is not None and not curb_edges) else 0.0,
                max_tris=max(0, max_tris - current_tris() - 250),
            )
        if curb_edges and current_tris() < max_tris - 300:
            drape_curb_edges_to_bucket(
                buckets["Ground_Concrete"],
                curb_edges,
                sampler,
                road_lift_m=0.04,
                walk_lift_m=walk_lift,
                max_tris=max(0, max_tris - current_tris() - 250),
            )

        # Priority 3: Real fences, retaining walls & court cages
        rem_for_fence = max_tris - current_tris() - 400
        if real_features.get("fences") and rem_for_fence > 180:
            drape_fences_to_bucket(
                buckets["Fence_Metal"],
                buckets["WallSurface_Concrete"],
                buckets["Ground_Grass"],
                real_features["fences"],
                sampler,
                max_tris=min(2400, rem_for_fence),
            )

    # Priority 4: Architectural bulkheads, canopies & parapets (guard budget closely!)
    if arch_details:
        allow_parapets = (max_tris - current_tris()) > 3500 and len(buildings) <= 32
        # Prioritize tall/project buildings first so landmark & project towers always get bulkheads/canopies
        ranked = sorted(
            buildings,
            key=lambda b: (str(b.get("btype")) == "5", float(b.get("height", 0.0))),
            reverse=True,
        )
        for bld in ranked:
            if bld.get("infra") or bld.get("skip_shell"):
                continue
            # Source-fidelity exports explicitly mark buildings whose facade
            # is not covered by a lawful individual reference.  Retain their
            # exact massing, but never fill the data gap with generic windows,
            # stoops, canopies, or storefronts.
            if bld.get("facade_details_allowed") is False:
                continue
            rem = max_tris - current_tris()
            if rem < 280:
                break
            try:
                pts_clean = _parse_footprint_xy(bld["footprint_xy"])
            except ValueError:
                continue
            wall_mat = _resolve_wall_material(bld.get("btype"))
            emit_building_arch_details(
                buckets,
                pts_clean,
                base_z=float(bld.get("base_z", 0.0)),
                height=float(bld["height"]),
                btype=bld.get("btype"),
                wall_mat=wall_mat,
                sampler=sampler,
                has_parts=bool(bld.get("has_parts")),
                allow_parapet=allow_parapets and rem > 1600,
                is_mlo_open=bool(bld.get("mlo_open_portal")),
                facade_recipe=bld.get("facade_recipe") if isinstance(bld.get("facade_recipe"), dict) else None,
            )
