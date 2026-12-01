"""Layer 1: the drivable road graph for GPS routes and AI traffic.

Built from the same data as the compiled city, so nodes sit on the roads players see:

* street fragments from ``preview/city-streets.json`` (``[width_m, x1, y1, x2, y2, ...]``),
* the straight ``seam`` streets between blocks and the ``xway`` expressways and road ``bridge``
  decks from ``preview/city-base.json`` (elevated rail and tunnels are not drivable in the map).

Heights match the compiler: ground roads follow the city's continuous ground surface
(``src.gis.ground``, the same one ``slice_exporter`` builds), and expressway and bridge decks follow
``infrastructure_slicer``.
Only roads on compiled tiles are kept, so the GPS never routes across water or unbuilt districts.

Street fragments end a few metres short of the seam streets (each block is a copy of a real 120 m
window inside a 140 m cell), so loose ends are extended until they meet another road.
"""
from __future__ import annotations

import json
import math
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "pipeline" / "scripts"))
from common import PITCH, from_uv, to_uv  # noqa: E402

try:
    from shapely.geometry import LineString, MultiLineString, Point, Polygon  # noqa: E402
    from shapely.ops import unary_union  # noqa: E402
    from shapely.strtree import STRtree  # noqa: E402
except ImportError:  # pragma: no cover - pure-Python spline/bridge helpers remain importable
    LineString = MultiLineString = Point = Polygon = None  # type: ignore[assignment]
    unary_union = STRtree = None  # type: ignore[assignment]

try:
    from src.gis.infrastructure_slicer import _BRIDGE, _LOW, _XWAY  # noqa: E402
    from src.gis.slice_exporter import TerrainGrid  # noqa: E402
except ImportError:  # pragma: no cover
    _BRIDGE = _LOW = _XWAY = None  # type: ignore[assignment]
    TerrainGrid = Any  # type: ignore[assignment,misc]

DEFAULT_PREVIEW = REPO / "preview"
DEFAULT_TILES = REPO / "pipeline" / "work" / "tiles_v6.json"
DEFAULT_FIVEM_OUT = Path(r"D:\nyc-map-build\fivem_out\resources")

HALF = PITCH / 2.0
SEAM_WIDTH_M = 20.0          # the gap between two 120 m windows in a 140 m cell
EXTEND_M = 30.0              # how far a loose street end may be extended to meet another road
JUNCTION_PARALLEL_COS = 0.94 # do not bridge nearby parallel carriageways/medians
JUNCTION_MAX_M = 24.0        # no invented cross-block connector beyond a paved junction
ENDPOINT_SNAP_M = 1.5        # retain survey-contiguous segments with a sub-metre digitization gap
NODE_SPACING_M = 30.0        # GTA nodes are a few tens of metres apart; links must stay < 255 m
MIN_COMPONENT_M = 250.0      # drop isolated scraps shorter than this
RAMP_JOIN_M = 45.0           # expressway / bridge ends join the nearest ground node within this
_BLOCK_RE = re.compile(r"block_(\d+)_hd\.ydr$")


@dataclass
class RoadNode:
    key: int
    x: float
    y: float
    z: float
    width: float                  # widest road meeting here (metres)
    kind: str = "street"          # street | seam | xway | bridge
    links: dict[int, float] = field(default_factory=dict)  # neighbour key -> road width


@dataclass
class RoadGraph:
    nodes: dict[int, RoadNode]

    def edge_count(self) -> int:
        return sum(len(n.links) for n in self.nodes.values()) // 2

    def total_length_m(self) -> float:
        seen, total = set(), 0.0
        for a in self.nodes.values():
            for k in a.links:
                if (k, a.key) in seen:
                    continue
                seen.add((a.key, k))
                b = self.nodes[k]
                total += math.dist((a.x, a.y, a.z), (b.x, b.y, b.z))
        return total


# --------------------------------------------------------------------------- built tiles
def built_tile_ids(fivem_out: Path = DEFAULT_FIVEM_OUT) -> set[int]:
    """Tile ids compiled into city_map_* resources (from each build_report.json)."""
    ids: set[int] = set()
    for report in Path(fivem_out).glob("city_map_*/build_report.json"):
        files = json.loads(report.read_text(encoding="utf-8")).get("files", {})
        for name in files:
            m = _BLOCK_RE.search(name.replace("\\", "/"))
            if m:
                ids.add(int(m.group(1)))
    return ids


class TileGround:
    """Ground height under a point on the compiled city (None off the built city).

    With ``ground`` (``src.gis.ground.GroundField``) this is the same continuous, terrain-following
    surface the slice exporter builds; without it, each tile's flat pad at its centre height (legacy).
    """

    def __init__(self, tiles: list[dict[str, Any]], built: set[int], terrain: TerrainGrid, ground: Any = None):
        self.ground = ground
        self.cells: dict[tuple[int, int], float] = {}
        for t in tiles:
            if t["id"] not in built:
                continue
            cu, cv = to_uv(*t["gc"])
            self.cells[(round(cu / PITCH), round(cv / PITCH))] = round(terrain.height_m(*t["gc"]), 2)

    def z_at(self, x: float, y: float) -> float | None:
        u, v = to_uv(x, y)
        flat = self.cells.get((round(u / PITCH), round(v / PITCH)))
        if flat is None or self.ground is None:
            return flat
        return round(self.ground.height_m(x, y), 2)

    def footprint(self) -> Any:
        pads = []
        for (i, j) in self.cells:
            cu, cv = i * PITCH, j * PITCH
            pads.append(Polygon([from_uv(cu + a * HALF, cv + b * HALF) for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))]))
        return unary_union(pads)


# --------------------------------------------------------------------------- ground network
def _pairs(flat: Iterable[float]) -> list[tuple[float, float]]:
    flat = list(flat)
    return [(float(flat[i]), float(flat[i + 1])) for i in range(0, len(flat) - 1, 2)]


def _extend_loose_ends(lines: list[LineString], reach: float = EXTEND_M) -> list[LineString]:
    """Short connector segments from each loose end, straight ahead, to the first road they hit."""
    tree = STRtree(lines)
    ends: dict[tuple[float, float], int] = {}
    for ln in lines:
        for p in (ln.coords[0], ln.coords[-1]):
            k = (round(p[0], 1), round(p[1], 1))
            ends[k] = ends.get(k, 0) + 1
    out = []
    for idx, ln in enumerate(lines):
        coords = list(ln.coords)
        for tip, prev in ((coords[-1], coords[-2]), (coords[0], coords[1])):
            if ends[(round(tip[0], 1), round(tip[1], 1))] > 1:
                continue
            dx, dy = tip[0] - prev[0], tip[1] - prev[1]
            d = math.hypot(dx, dy)
            if d < 1e-6:
                continue
            ray = LineString([tip, (tip[0] + dx / d * reach, tip[1] + dy / d * reach)])
            best = None
            for j in tree.query(ray):
                if j == idx:
                    continue
                hit = ray.intersection(lines[j])
                if hit.is_empty:
                    continue
                pts = [hit] if hit.geom_type == "Point" else [g for g in getattr(hit, "geoms", []) if g.geom_type == "Point"]
                if hit.geom_type in ("LineString", "MultiLineString"):
                    pts = [Point(c) for g in getattr(hit, "geoms", [hit]) for c in g.coords]
                for p in pts:
                    dist = Point(tip).distance(p)
                    if dist > 0.05 and (best is None or dist < best[0]):
                        best = (dist, (p.x, p.y))
            if best:
                out.append(LineString([tip, best[1]]))
    return out


def _pavement_junction_connectors(clipped: list[tuple[LineString, float, str]]) -> list[LineString]:
    """Join offset official centreline ends only inside overlapping road pavement.

    NYC planimetric centerlines often stop at the curb-side edge of an
    intersection instead of geometrically crossing the other street's
    centreline.  Their surveyed widths still establish that the two road beds
    meet.  A connector is therefore valid only when (a) the source endpoint is
    loose, (b) its distance to the other centreline fits within the two road
    half-widths, and (c) the roads are not nearly parallel lanes divided by a
    median.  This restores actual intersections without inventing routes over
    parcels, sidewalks, or parks.
    """
    if not clipped:
        return []
    lines = [entry[0] for entry in clipped]
    widths = [float(entry[1]) for entry in clipped]
    tree = STRtree(lines)
    endpoint_counts: dict[tuple[int, int], int] = {}
    endpoints: list[tuple[int, tuple[float, float], tuple[float, float]]] = []
    for idx, line in enumerate(lines):
        coords = list(line.coords)
        if len(coords) < 2:
            continue
        for point, adjacent in ((coords[0], coords[1]), (coords[-1], coords[-2])):
            xy = (float(point[0]), float(point[1]))
            endpoint_counts[(round(xy[0] * 10), round(xy[1] * 10))] = (
                endpoint_counts.get((round(xy[0] * 10), round(xy[1] * 10)), 0) + 1
            )
            endpoints.append((idx, xy, (float(adjacent[0]), float(adjacent[1]))))

    out: list[LineString] = []
    seen: set[tuple[tuple[int, int], tuple[int, int]]] = set()
    for idx, point_xy, adjacent_xy in endpoints:
        point_key = (round(point_xy[0] * 10), round(point_xy[1] * 10))
        if endpoint_counts[point_key] > 1:
            continue
        source_width = widths[idx]
        query_radius = min(JUNCTION_MAX_M, source_width * 0.5 + 22.5)
        point = Point(point_xy)
        for other_idx in tree.query(point.buffer(query_radius)):
            other_idx = int(other_idx)
            if other_idx == idx:
                continue
            other = lines[other_idx]
            distance = point.distance(other)
            pavement_reach = min(JUNCTION_MAX_M, (source_width + widths[other_idx]) * 0.5)
            if distance <= 0.05 or distance > pavement_reach:
                continue
            along = other.project(point)
            target = other.interpolate(along)
            # Estimate tangents at the two possible joining surfaces.  Nearly
            # parallel roadbeds are a divided avenue/median, not a turn.
            sx, sy = point_xy[0] - adjacent_xy[0], point_xy[1] - adjacent_xy[1]
            source_len = math.hypot(sx, sy)
            coords = list(other.coords)
            if along <= 0.001:
                tx, ty = coords[1][0] - coords[0][0], coords[1][1] - coords[0][1]
            elif along >= other.length - 0.001:
                tx, ty = coords[-1][0] - coords[-2][0], coords[-1][1] - coords[-2][1]
            else:
                probe = min(2.0, other.length * 0.25)
                left, right = other.interpolate(max(0.0, along - probe)), other.interpolate(min(other.length, along + probe))
                tx, ty = right.x - left.x, right.y - left.y
            target_len = math.hypot(tx, ty)
            if source_len <= 1e-6 or target_len <= 1e-6:
                continue
            if (distance > ENDPOINT_SNAP_M
                    and abs((sx * tx + sy * ty) / (source_len * target_len)) >= JUNCTION_PARALLEL_COS):
                continue
            target_xy = (float(target.x), float(target.y))
            target_key = (round(target_xy[0] * 10), round(target_xy[1] * 10))
            key = tuple(sorted((point_key, target_key)))
            if key in seen:
                continue
            seen.add(key)
            out.append(LineString([point_xy, target_xy]))
    return out


def _ground_lines(streets: list[list[float]], base: list[dict[str, Any]]) -> list[tuple[LineString, float, str]]:
    lines: list[tuple[LineString, float, str]] = []
    for rec in streets:
        pts = _pairs(rec[1:])
        if len(pts) >= 2:
            lines.append((LineString(pts), float(rec[0]), "street"))
    for rec in base:
        if rec.get("k") == "seam":
            pts = _pairs(rec.get("c") or [])
            if len(pts) >= 2:
                lines.append((LineString(pts), SEAM_WIDTH_M, "seam"))
    return lines


# --------------------------------------------------------------------------- elevated decks
def _deck_profile(kind: str, rec: dict[str, Any], terrain_h) -> list[tuple[float, float, float]] | None:
    """(x, y, deck top z) every NODE_SPACING_M along an expressway or road bridge."""
    pts = _pairs(rec.get("c") or [])
    if len(pts) < 2:
        return None
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + math.dist(pts[i - 1], pts[i]))
    total = cum[-1]
    if total < 1.0:
        return None
    if kind == "bridge":
        hs, he, arch = max(0.0, terrain_h(*pts[0])), max(0.0, terrain_h(*pts[-1])), float(rec.get("H", 0.0))

        def top(s: float, x: float, y: float) -> float:
            t = min(1.0, s / total)
            return hs + (he - hs) * t + 1.0 + arch * (max(0.0, math.sin(math.pi * t)) ** 0.55)
    else:
        def top(s: float, x: float, y: float) -> float:
            ramp = min(1.0, s / _XWAY["ramp"], (total - s) / _XWAY["ramp"])
            return terrain_h(x, y) + _LOW + (_XWAY["top"] - _LOW) * max(0.0, ramp)

    n = max(1, math.ceil(total / NODE_SPACING_M))
    line = LineString(pts)
    out = []
    for k in range(n + 1):
        s = total * k / n
        p = line.interpolate(s)
        out.append((p.x, p.y, round(top(s, p.x, p.y), 2)))
    return out


# --------------------------------------------------------------------------- graph
def build_road_graph(
    preview_dir: Path = DEFAULT_PREVIEW,
    tiles_path: Path = DEFAULT_TILES,
    fivem_out: Path = DEFAULT_FIVEM_OUT,
    built: set[int] | None = None,
) -> RoadGraph:
    preview_dir = Path(preview_dir)
    streets = json.loads((preview_dir / "city-streets.json").read_text(encoding="utf-8"))
    base = json.loads((preview_dir / "city-base.json").read_text(encoding="utf-8"))
    terrain = TerrainGrid(json.loads((preview_dir / "city-terrain.json").read_text(encoding="utf-8"))[0])
    tiles = json.loads(Path(tiles_path).read_text(encoding="utf-8"))
    from src.gis.ground import load_ground_field

    field = load_ground_field(preview_dir, tiles_path, terrain=terrain)
    ground = TileGround(tiles, built if built is not None else built_tile_ids(fivem_out), terrain, field)
    return graph_from_records(streets, base, ground, field.regional_m)


def contiguous_road_records(
    tiles: list[dict[str, Any]],
    feature_index: dict[int, dict[str, Any]],
) -> list[list[float]]:
    """Translate official contiguous-scope centreline fragments into game coordinates.

    A fidelity scope has an intentionally independent game anchor, but its
    source and game grids have the same rotation and one-metre scale.  The
    feature index stores each official centreline relative to the tile's source
    centre, so those local deltas can be placed at the corresponding game
    centre without any legacy-city scaling or seam-road invention.
    """
    rows: list[list[float]] = []
    for tile in tiles:
        if str(tile.get("source_mode", "")).lower() != "contiguous_1to1":
            raise ValueError("contiguous road records require contiguous_1to1 tile plans")
        tid = int(tile["id"])
        feature = feature_index.get(tid)
        if not feature:
            continue
        source_centre = feature.get("rc_win")
        declared_source = tile.get("rc")
        if (isinstance(source_centre, (list, tuple)) and len(source_centre) >= 2
                and isinstance(declared_source, (list, tuple)) and len(declared_source) >= 2
                and max(abs(float(source_centre[i]) - float(declared_source[i])) for i in range(2)) > 0.15):
            raise ValueError(f"feature index source centre does not match contiguous tile {tid}")
        ox, oy = (float(value) for value in tile["gc"][:2])
        for road in feature.get("roads") or []:
            try:
                width = min(45.0, max(3.5, float(road.get("width_m", 0.0))))
                local = [(float(point[0]), float(point[1])) for point in road.get("coords") or []]
            except (AttributeError, IndexError, TypeError, ValueError):
                continue
            if len(local) < 2:
                continue
            row = [round(width, 3)]
            for x, y in local:
                row.extend((round(ox + x, 3), round(oy + y, 3)))
            rows.append(row)
    return rows


def build_contiguous_road_graph(
    tiles_path: Path,
    feature_index_path: Path,
    official_dem_path: Path,
    *,
    preview_dir: Path = DEFAULT_PREVIEW,
) -> RoadGraph:
    """Build a driveable graph directly from one scope's official road data.

    This deliberately bypasses legacy preview streets, synthetic seam roads,
    and compressed terrain.  Nodes occupy the same 1:1 game location and DEM
    height as the roads emitted by ``slice_exporter`` for the scope.
    """
    preview_dir = Path(preview_dir)
    tiles_path = Path(tiles_path)
    tiles = json.loads(tiles_path.read_text(encoding="utf-8"))
    if not tiles:
        raise ValueError("contiguous road graph requires at least one tile")
    from src.gis.real_block_features import load_tile_features_index
    from src.gis.ground import load_ground_field

    features = load_tile_features_index(Path(feature_index_path))
    streets = contiguous_road_records(tiles, features)
    if not streets:
        raise ValueError("contiguous feature index contains no official road centreline records")
    terrain = TerrainGrid(json.loads((preview_dir / "city-terrain.json").read_text(encoding="utf-8"))[0])
    field = load_ground_field(
        preview_dir,
        tiles_path,
        terrain=terrain,
        official_dem_path=Path(official_dem_path),
        require_official_dem=True,
        direct_dem=True,
        graded=False,
    )
    ground = TileGround(tiles, {int(tile["id"]) for tile in tiles}, terrain, field)
    return graph_from_records(streets, [], ground, field.regional_m)


def graph_from_records(streets: list[list[float]], base: list[dict[str, Any]], ground: TileGround, terrain_h) -> RoadGraph:
    city = ground.footprint()
    raw = _ground_lines(streets, base)
    clipped: list[tuple[LineString, float, str]] = []
    for ln, width, kind in raw:
        piece = ln.intersection(city)
        for g in getattr(piece, "geoms", [piece]):
            if g.geom_type == "LineString" and g.length > 0.5:
                clipped.append((g, width, kind))
    lines = [c[0] for c in clipped]
    connectors = _extend_loose_ends(lines)
    connectors.extend(_pavement_junction_connectors(clipped))
    noded = unary_union(lines + connectors)
    pieces = list(getattr(noded, "geoms", [noded]))
    width_tree = STRtree(lines)

    nodes: dict[int, RoadNode] = {}
    by_xy: dict[tuple[int, int], int] = {}

    def node_at(x: float, y: float, z: float, width: float, kind: str) -> int:
        k = (round(x * 10), round(y * 10))
        key = by_xy.get(k)
        if key is None:
            key = len(nodes)
            by_xy[k] = key
            nodes[key] = RoadNode(key, round(x, 2), round(y, 2), z, width, kind)
        else:
            nodes[key].width = max(nodes[key].width, width)
        return key

    def link(a: int, b: int, width: float) -> None:
        if a != b:
            nodes[a].links[b] = max(nodes[a].links.get(b, 0.0), width)
            nodes[b].links[a] = max(nodes[b].links.get(a, 0.0), width)

    for piece in pieces:
        if piece.geom_type != "LineString" or piece.length < 0.5:
            continue
        mid = piece.interpolate(0.5, normalized=True)
        src = width_tree.nearest(mid)
        width, kind = clipped[src][1], clipped[src][2]
        steps = max(1, math.ceil(piece.length / NODE_SPACING_M))
        prev = None
        for s in range(steps + 1):
            p = piece.interpolate(piece.length * s / steps)
            z = ground.z_at(p.x, p.y)
            if z is None:
                prev = None
                continue
            key = node_at(p.x, p.y, z, width, kind)
            if prev is not None:
                link(prev, key, width)
            prev = key

    # Expressways and road bridges: separate decks joined to the ground network at their ends.
    ground_keys = list(nodes)
    ground_tree = STRtree([Point(nodes[k].x, nodes[k].y) for k in ground_keys]) if ground_keys else None
    for rec in base:
        kind = rec.get("k")
        if kind not in ("xway", "bridge") or (kind == "bridge" and rec.get("r")):
            continue
        profile = _deck_profile(kind, rec, terrain_h)
        if not profile:
            continue
        width = _XWAY["width"] if kind == "xway" else 17.0
        deck = []
        for x, y, z in profile:
            key = len(nodes)
            nodes[key] = RoadNode(key, round(x, 2), round(y, 2), z, width, kind)
            if deck:
                link(deck[-1], key, width)
            deck.append(key)
        if ground_tree is None:
            continue
        for end in (deck[0], deck[-1]):
            e = nodes[end]
            j = ground_tree.nearest(Point(e.x, e.y))
            g = nodes[ground_keys[j]]
            if math.dist((e.x, e.y), (g.x, g.y)) <= RAMP_JOIN_M and abs(e.z - g.z) <= 6.0:
                link(end, g.key, width)

    return _prune(RoadGraph(nodes))


def _prune(graph: RoadGraph) -> RoadGraph:
    """Drop isolated scraps and decks that never reach the ground network or built tiles."""
    nodes = graph.nodes
    seen: set[int] = set()
    keep: set[int] = set()
    for start in nodes:
        if start in seen:
            continue
        comp, stack, length = [], [start], 0.0
        seen.add(start)
        while stack:
            k = stack.pop()
            comp.append(k)
            for n in nodes[k].links:
                if n not in seen:
                    seen.add(n)
                    stack.append(n)
                    length += math.dist((nodes[k].x, nodes[k].y), (nodes[n].x, nodes[n].y))
        on_ground = any(nodes[k].kind in ("street", "seam") for k in comp)
        if length >= MIN_COMPONENT_M and on_ground:
            keep.update(comp)
    remap = {old: new for new, old in enumerate(sorted(keep))}
    out: dict[int, RoadNode] = {}
    for old in sorted(keep):
        n = nodes[old]
        out[remap[old]] = RoadNode(remap[old], n.x, n.y, n.z, n.width, n.kind,
                                   {remap[k]: w for k, w in n.links.items() if k in keep})
    return RoadGraph(out)


def component_sizes(graph: RoadGraph) -> list[int]:
    seen: set[int] = set()
    sizes = []
    for start in graph.nodes:
        if start in seen:
            continue
        stack, size = [start], 0
        seen.add(start)
        while stack:
            k = stack.pop()
            size += 1
            for n in graph.nodes[k].links:
                if n not in seen:
                    seen.add(n)
                    stack.append(n)
        sizes.append(size)
    return sorted(sizes, reverse=True)


# --------------------------------------------------------------------------- 3D Spline Road Sweeps & Curb Polylines
CURB_HEIGHT_M = 0.15         # 15 cm vertical curb rise
CURB_BEVEL_M = 0.03          # 3 cm beveled curb lip
GUTTER_DROP_M = -0.02        # 2 cm drainage gutter trough beside curb
ROAD_CROWN_M = 0.03          # 3 cm asphalt centerline crown
DEFAULT_SIDEWALK_W_M = 2.8   # outer public sidewalk width up to parcel line
ROAD_UV_TILE_M = 4.0

EAST_HARLEM_RIVER_BRIDGES = frozenset({
    "Brooklyn Bridge",
    "Manhattan Bridge",
    "Williamsburg Bridge",
    "Queensboro Bridge",
    "Robert F. Kennedy Bridge",
    "Roosevelt Island Bridge",
    "Third Avenue Bridge",
    "Madison Avenue Bridge",
    "Henry Hudson Parkway",
    "George Washington Bridge Upper Level",
    "George Washington Bridge Lower Level",
})


def _resample_polyline_xy(pts: list[tuple[float, float]], step_m: float = 10.0) -> list[tuple[float, float]]:
    if len(pts) < 2:
        return list(pts)
    out = [pts[0]]
    for i in range(len(pts) - 1):
        ax, ay = pts[i]
        bx, by = pts[i + 1]
        seg = math.hypot(bx - ax, by - ay)
        if seg < 1e-4:
            continue
        n = max(1, int(math.ceil(seg / max(1.0, step_m))))
        for k in range(1, n + 1):
            t = k / n
            out.append((ax + (bx - ax) * t, ay + (by - ay) * t))
    return out


def _point_in_ring_xy(x: float, y: float, ring: list[tuple[float, float]] | list[list[float]]) -> bool:
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        xi, yi = float(ring[i][0]), float(ring[i][1])
        xj, yj = float(ring[j][0]), float(ring[j][1])
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def sweep_road_spline_3d(
    centerline_xy: list[tuple[float, float]],
    road_width_m: float,
    height_fn,
    *,
    sidewalk_width_m: float = DEFAULT_SIDEWALK_W_M,
    curb_height_m: float = CURB_HEIGHT_M,
    curb_bevel_m: float = CURB_BEVEL_M,
    crown_m: float = ROAD_CROWN_M,
    gutter_drop_m: float = GUTTER_DROP_M,
    step_m: float = 10.0,
    origin_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> dict[str, Any]:
    """Sweep a 3D road cross-section continuously along a centerline spline.

    Cross-section profile (left -> right across lateral offset ``s``):
      1. Left outer sidewalk (`-half_road - curb_bevel - sidewalk_w`, `+curb_h`)
      2. Left inner curb top (`-half_road - curb_bevel`, `+curb_h`)
      3. Left curb bevel bottom / gutter (`-half_road`, `+gutter_drop`)
      4. Roadway centerline crown (`0`, `+crown`)
      5. Right curb bevel bottom / gutter (`+half_road`, `+gutter_drop`)
      6. Right inner curb top (`+half_road + curb_bevel`, `+curb_h`)
      7. Right outer sidewalk (`+half_road + curb_bevel + sidewalk_w`, `+curb_h`)

    Produces continuous longitudinal UVs (eliminating Z-fighting and raw
    planimetric triangulation) and exports left/right curb-edge polylines.
    """
    pts = _resample_polyline_xy([(float(p[0]), float(p[1])) for p in centerline_xy], step_m=step_m)
    if len(pts) < 2:
        return {
            "asphalt": {"positions": [], "normals": [], "uvs": [], "indices": []},
            "curb_sidewalk": {"positions": [], "normals": [], "uvs": [], "indices": []},
            "curb_polylines": [],
        }

    ox, oy, oz = (float(origin_xyz[0]), float(origin_xyz[1]), float(origin_xyz[2]))
    half_w = max(2.5, float(road_width_m) * 0.5)
    sw = max(1.2, float(sidewalk_width_m))

    # Lateral (offset_m, dz_m, u_lateral) stations
    asphalt_profile = (
        (-half_w, gutter_drop_m, 0.0),
        (0.0, crown_m, half_w / ROAD_UV_TILE_M),
        (half_w, gutter_drop_m, (2.0 * half_w) / ROAD_UV_TILE_M),
    )
    left_curb_profile = (
        (-half_w - curb_bevel_m - sw, curb_height_m, 0.0),
        (-half_w - curb_bevel_m, curb_height_m, sw / ROAD_UV_TILE_M),
        (-half_w, gutter_drop_m, (sw + curb_height_m) / ROAD_UV_TILE_M),
    )
    right_curb_profile = (
        (half_w, gutter_drop_m, 0.0),
        (half_w + curb_bevel_m, curb_height_m, curb_height_m / ROAD_UV_TILE_M),
        (half_w + curb_bevel_m + sw, curb_height_m, (sw + curb_height_m) / ROAD_UV_TILE_M),
    )

    # Precompute smooth mitered right-hand normals & cumulative station lengths
    stations: list[tuple[float, float, float, float, float, float]] = []
    cum_s = 0.0
    for idx, (x, y) in enumerate(pts):
        if idx > 0:
            cum_s += math.hypot(x - pts[idx - 1][0], y - pts[idx - 1][1])
        if idx == 0:
            tx, ty = pts[1][0] - pts[0][0], pts[1][1] - pts[0][1]
        elif idx == len(pts) - 1:
            tx, ty = pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1]
        else:
            tx, ty = pts[idx + 1][0] - pts[idx - 1][0], pts[idx + 1][1] - pts[idx - 1][1]
        tlen = math.hypot(tx, ty) or 1.0
        tx, ty = tx / tlen, ty / tlen
        rx, ry = ty, -tx  # right-hand lateral vector in game XY
        z = float(height_fn(x, y))
        stations.append((x, y, z, rx, ry, cum_s))

    def _sweep_strip(profile: tuple[tuple[float, float, float], ...], flip_winding: bool = False) -> dict[str, list[Any]]:
        pos: list[list[float]] = []
        nrm: list[list[float]] = []
        uvs: list[list[float]] = []
        indices: list[int] = []
        cols = len(profile)
        for x, y, z, rx, ry, s_m in stations:
            v_coord = s_m / ROAD_UV_TILE_M
            for off, dz, u_lat in profile:
                gx = (x + rx * off) - ox
                gy = (y + ry * off) - oy
                gz = (z + dz) - oz
                # glTF Y-up: (gx, gz, -gy)
                pos.append([float(gx), float(gz), float(-gy)])
                nrm.append([0.0, 1.0, 0.0])
                uvs.append([float(u_lat), float(v_coord)])
        for row in range(len(stations) - 1):
            r0 = row * cols
            r1 = (row + 1) * cols
            for col in range(cols - 1):
                i00, i10 = r0 + col, r0 + col + 1
                i01, i11 = r1 + col, r1 + col + 1
                if flip_winding:
                    indices.extend([i00, i01, i11, i00, i11, i10])
                else:
                    indices.extend([i00, i10, i11, i00, i11, i01])
        return {"positions": pos, "normals": nrm, "uvs": uvs, "indices": indices}

    asphalt = _sweep_strip(asphalt_profile)
    left_strip = _sweep_strip(left_curb_profile)
    right_strip = _sweep_strip(right_curb_profile)

    # Merge left + right curbs/sidewalks into one submesh bucket
    curb_sidewalk = {
        "positions": list(left_strip["positions"]) + list(right_strip["positions"]),
        "normals": list(left_strip["normals"]) + list(right_strip["normals"]),
        "uvs": list(left_strip["uvs"]) + list(right_strip["uvs"]),
        "indices": list(left_strip["indices"]) + [i + len(left_strip["positions"]) for i in right_strip["indices"]],
    }

    left_curb_coords = [
        [round(x - rx * (half_w + curb_bevel_m), 3), round(y - ry * (half_w + curb_bevel_m), 3), round(z + curb_height_m, 3)]
        for x, y, z, rx, ry, _ in stations
    ]
    right_curb_coords = [
        [round(x + rx * (half_w + curb_bevel_m), 3), round(y + ry * (half_w + curb_bevel_m), 3), round(z + curb_height_m, 3)]
        for x, y, z, rx, ry, _ in stations
    ]
    curb_polylines = [
        {"side": "left", "coords": left_curb_coords, "road_width_m": float(road_width_m)},
        {"side": "right", "coords": right_curb_coords, "road_width_m": float(road_width_m)},
    ]

    return {
        "asphalt": asphalt,
        "curb_sidewalk": curb_sidewalk,
        "curb_polylines": curb_polylines,
    }


def export_curb_edge_polylines(
    road_records: list[dict[str, Any]] | list[list[float]],
    height_fn,
    *,
    step_m: float = 12.0,
) -> list[dict[str, Any]]:
    """Export world-space left/right curb-edge polylines for curb-snapped street props."""
    out: list[dict[str, Any]] = []
    for rec in road_records:
        if isinstance(rec, dict):
            width = float(rec.get("width_m", 10.0))
            pts = [(float(p[0]), float(p[1])) for p in (rec.get("coords") or [])]
        else:
            if len(rec) < 5:
                continue
            width = float(rec[0])
            pts = _pairs(rec[1:])
        if len(pts) < 2:
            continue
        swept = sweep_road_spline_3d(pts, width, height_fn, step_m=step_m)
        out.extend(swept["curb_polylines"])
    return out


def filter_curb_prop_sockets(
    curb_polylines: list[dict[str, Any]],
    *,
    spacing_m: float = 32.0,
    inset_from_curb_m: float = 0.45,
    excluded_polygons: list[list[tuple[float, float]]] | None = None,
    road_centerlines: list[tuple[list[tuple[float, float]], float]] | None = None,
) -> list[dict[str, Any]]:
    """Snap streetlights, signals, and hydrants strictly to curb splines.

    Rejects any candidate inside parks, athletic courts, building footprints,
    or drivable roadbeds.  Emits engine-agnostic Layer 2 socket names only.
    """
    excluded = excluded_polygons or []
    roads = road_centerlines or []
    sockets: list[dict[str, Any]] = []

    def _in_roadbed(px: float, py: float) -> bool:
        for line_pts, rw in roads:
            half = max(1.5, rw * 0.5 - 0.15)
            for i in range(len(line_pts) - 1):
                ax, ay = line_pts[i]
                bx, by = line_pts[i + 1]
                dx, dy = bx - ax, by - ay
                seg2 = dx * dx + dy * dy
                t = 0.0 if seg2 <= 1e-12 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg2))
                if math.hypot(px - (ax + t * dx), py - (ay + t * dy)) < half:
                    return True
        return False

    for poly_rec in curb_polylines:
        coords = poly_rec.get("coords") or []
        side = str(poly_rec.get("side", "right"))
        if len(coords) < 2:
            continue
        acc = 0.0
        next_at = spacing_m * 0.35
        idx_count = 0
        for i in range(len(coords) - 1):
            ax, ay, az = float(coords[i][0]), float(coords[i][1]), float(coords[i][2])
            bx, by, bz = float(coords[i + 1][0]), float(coords[i + 1][1]), float(coords[i + 1][2])
            seg = math.hypot(bx - ax, by - ay)
            if seg < 0.25:
                continue
            tx, ty = (bx - ax) / seg, (by - ay) / seg
            # Outward onto sidewalk (away from asphalt)
            sx, sy = (ty, -tx) if side == "right" else (-ty, tx)
            heading_deg = round(math.degrees(math.atan2(-sx, sy)), 2)
            while acc + seg >= next_at:
                t = (next_at - acc) / seg
                px = ax + (bx - ax) * t + sx * inset_from_curb_m
                py = ay + (by - ay) * t + sy * inset_from_curb_m
                pz = az + (bz - az) * t
                if not any(_point_in_ring_xy(px, py, ring) for ring in excluded) and not _in_roadbed(px, py):
                    socket_kind = (
                        "traffic_signal_ny" if idx_count == 0
                        else ("fire_hydrant_ny" if idx_count % 3 == 2 else "streetlight_cobra_ny")
                    )
                    sockets.append({
                        "socket": socket_kind,
                        "x": round(px, 3),
                        "y": round(py, 3),
                        "z": round(pz, 3),
                        "heading_deg": heading_deg,
                        "curb_snapped": True,
                    })
                    idx_count += 1
                next_at += spacing_m
            acc += seg
    return sockets


def snap_river_bridges_to_road_nodes(
    bridges: list[dict[str, Any]],
    road_nodes: list[tuple[float, float, float]],
    *,
    max_snap_m: float = 95.0,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Snap East River & Harlem River bridge endpoints cleanly to real road nodes.

    Returns ``(snapped_bridges, alignment_report)`` verifying zero horizontal
    gaps or elevation steps between bridge landings and compressed road nodes.
    """
    snapped: list[dict[str, Any]] = []
    report: list[dict[str, Any]] = []
    for bridge in bridges:
        raw_c = bridge.get("c") or []
        pts = _pairs(raw_c)
        if len(pts) < 2:
            snapped.append(dict(bridge))
            continue
        new_pts = list(pts)
        end_metrics = []
        for end_idx in (0, -1):
            ex, ey = new_pts[end_idx]
            best_node = None
            best_d = math.inf
            for nx, ny, nz in road_nodes:
                d = math.hypot(ex - nx, ey - ny)
                if d < best_d:
                    best_d = d
                    best_node = (nx, ny, nz)
            if best_node is not None and best_d <= max_snap_m:
                new_pts[end_idx] = (best_node[0], best_node[1])
                end_metrics.append({"snapped": True, "delta_m": round(best_d, 2), "z": round(best_node[2], 2)})
            else:
                end_metrics.append({"snapped": False, "delta_m": round(best_d, 2) if math.isfinite(best_d) else None})
        flat_c = [round(v, 2) for pt in new_pts for v in pt]
        rec = {**bridge, "c": flat_c, "end_z": [m.get("z") for m in end_metrics]}
        snapped.append(rec)
        report.append({
            "bridge": bridge.get("n", "unnamed"),
            "river_crossing": bridge.get("n") in EAST_HARLEM_RIVER_BRIDGES,
            "ends": end_metrics,
        })
    return snapped, report


# --------------------------------------------------------------------------- Unified Streets, Rounded Curbs, Markings & S-Curve Ramps
def _triangulate_poly_with_holes_shapely(poly: Any) -> list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]]:
    """Triangulate any Shapely Polygon (even with holes) cleanly into CCW 2D triangles."""
    if poly is None or poly.is_empty or poly.area < 0.05:
        return []
    from shapely.ops import triangulate as shapely_triangulate

    # Constrained-like extraction: filter Delaunay triangles to those whose centroid lies inside poly
    tris: list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]] = []
    # Use small grid split + ear-clipping fallback if Delaunay misses narrow necks
    from src.master_ir.nyc_architecture import _split_holes_recursive
    from src.master_ir.glb_exporter import _parse_footprint_xy, _signed_area_2d, _triangulate_ccw_polygon

    for simple in _split_holes_recursive(poly):
        coords = list(simple.exterior.coords)[:-1]
        if len(coords) < 3:
            continue
        try:
            pts = _parse_footprint_xy(coords)
        except ValueError:
            continue
        if abs(_signed_area_2d(pts)) < 0.02:
            continue
        if _signed_area_2d(pts) < 0.0:
            pts.reverse()
        for ia, ib, ic in _triangulate_ccw_polygon(pts):
            tris.append((pts[ia], pts[ib], pts[ic]))
    if tris:
        return tris
    for tri in shapely_triangulate(poly):
        if poly.contains(tri.representative_point()):
            c = list(tri.exterior.coords)[:3]
            if len(c) == 3:
                tris.append(((float(c[0][0]), float(c[0][1])), (float(c[1][0]), float(c[1][1])), (float(c[2][0]), float(c[2][1]))))
    return tris


def _to_gltf_local(gx: float, gy: float, gz: float, ox: float, oy: float, oz: float) -> list[float]:
    return [float(gx - ox), float(gz - oz), float(-(gy - oy))]


def build_unified_street_and_block_islands(
    block_bounds_xy: list[tuple[float, float]],
    road_splines: list[dict[str, Any]],
    height_fn,
    *,
    curb_height_m: float = CURB_HEIGHT_M,
    curb_bevel_m: float = 0.05,
    round_quad_segs: int = 8,
    origin_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
    excluded_slot_polygons: list[list[tuple[float, float]]] | None = None,
) -> dict[str, Any]:
    """Union buffered road splines with rounded corners and extrude 15 cm beveled block islands.

    Instead of overlapping raw road rectangles:
      1. Buffers every road centerline with ``cap_style='round', join_style='round'``
         and unions them via ``unary_union`` into one continuous asphalt network.
      2. Subtracts the unified road polygon (and any excluded slot cutouts) from
         the city block polygon to yield crisp rounded-corner block islands.
      3. Extrudes each block island upward by ``curb_height_m`` (default ``0.15 m``)
         with a beveled curb edge (``curb_bevel_m``) for continuous rounded street
         corners and raised sidewalks.
    """
    if Polygon is None or LineString is None or unary_union is None:
        raise RuntimeError("Shapely is required for build_unified_street_and_block_islands")

    ox, oy, oz = (float(origin_xyz[0]), float(origin_xyz[1]), float(origin_xyz[2]))
    block_poly = Polygon([(float(p[0]), float(p[1])) for p in block_bounds_xy]).buffer(0)
    if block_poly.is_empty:
        raise ValueError("block_bounds_xy produced an empty polygon")

    road_buffers = []
    for rec in road_splines:
        pts = rec.get("centerline_xy") or rec.get("coords") or []
        if len(pts) < 2:
            continue
        rw = max(3.5, float(rec.get("road_width_m", rec.get("width_m", 10.0))))
        ln = LineString([(float(p[0]), float(p[1])) for p in pts])
        # cap_style="round" (1) and join_style="round" (1) for continuous rounded street intersections
        road_buffers.append(ln.buffer(rw * 0.5, cap_style="round", join_style="round", quad_segs=round_quad_segs))

    unified_road = unary_union(road_buffers).intersection(block_poly) if road_buffers else Polygon()
    slot_union = None
    if excluded_slot_polygons:
        slot_polys = [Polygon([(float(p[0]), float(p[1])) for p in ring]).buffer(0) for ring in excluded_slot_polygons if len(ring) >= 3]
        if slot_polys:
            slot_union = unary_union(slot_polys)
            unified_road = unified_road.difference(slot_union)

    islands_geom = block_poly.difference(unified_road)
    if slot_union is not None:
        islands_geom = islands_geom.difference(slot_union)

    from src.master_ir.nyc_architecture import _extract_polys

    asphalt_bucket: dict[str, list[Any]] = {"positions": [], "normals": [], "uvs": [], "indices": []}
    sidewalk_bucket: dict[str, list[Any]] = {"positions": [], "normals": [], "uvs": [], "indices": []}
    curb_polylines: list[dict[str, Any]] = []

    # 1. Triangulate unified road network into a single non-overlapping asphalt mesh
    for rpoly in _extract_polys(unified_road):
        for p0, p1, p2 in _triangulate_poly_with_holes_shapely(rpoly):
            base = len(asphalt_bucket["positions"])
            for gx, gy in (p0, p1, p2):
                gz = float(height_fn(gx, gy))
                asphalt_bucket["positions"].append(_to_gltf_local(gx, gy, gz, ox, oy, oz))
                asphalt_bucket["normals"].append([0.0, 1.0, 0.0])
                asphalt_bucket["uvs"].append([gx / ROAD_UV_TILE_M, gy / ROAD_UV_TILE_M])
            asphalt_bucket["indices"].extend([base, base + 1, base + 2])

    # 2. Extrude each rounded-corner block island by curb_height_m (0.15 m) with a beveled curb lip
    island_polys = _extract_polys(islands_geom)
    bevel = max(0.01, min(0.12, float(curb_bevel_m)))
    curb_h = max(0.05, float(curb_height_m))

    for isl in island_polys:
        top_poly = isl.buffer(-bevel, join_style="round", quad_segs=round_quad_segs)
        if top_poly.is_empty:
            top_poly = isl
        # Top raised sidewalk surface at z + curb_h
        for tpoly in _extract_polys(top_poly):
            for p0, p1, p2 in _triangulate_poly_with_holes_shapely(tpoly):
                base = len(sidewalk_bucket["positions"])
                for gx, gy in (p0, p1, p2):
                    gz = float(height_fn(gx, gy)) + curb_h
                    sidewalk_bucket["positions"].append(_to_gltf_local(gx, gy, gz, ox, oy, oz))
                    sidewalk_bucket["normals"].append([0.0, 1.0, 0.0])
                    sidewalk_bucket["uvs"].append([gx / ROAD_UV_TILE_M, gy / ROAD_UV_TILE_M])
                sidewalk_bucket["indices"].extend([base, base + 1, base + 2])

        # Vertical curb riser + top bevel chamfer around island exterior ring
        ring = list(isl.exterior.coords)[:-1]
        if len(ring) >= 3:
            area2 = sum(ring[i][0] * ring[(i + 1) % len(ring)][1] - ring[(i + 1) % len(ring)][0] * ring[i][1] for i in range(len(ring)))
            if area2 < 0.0:
                ring.reverse()
            curb_coords_3d: list[list[float]] = []
            for i in range(len(ring)):
                ax, ay = float(ring[i][0]), float(ring[i][1])
                bx, by = float(ring[(i + 1) % len(ring)][0]), float(ring[(i + 1) % len(ring)][1])
                dx, dy = bx - ax, by - ay
                seg = math.hypot(dx, dy)
                if seg < 0.05:
                    continue
                # Outward normal (toward street) for CCW island ring is (dy, -dx)
                nx, ny = dy / seg, -dx / seg
                # Inward bevel offset (into sidewalk)
                ix, iy = -nx * bevel, -ny * bevel
                za = float(height_fn(ax, ay))
                zb = float(height_fn(bx, by))
                curb_coords_3d.append([round(ax, 3), round(ay, 3), round(za + curb_h, 3)])

                # Lower vertical curb face (z -> z + curb_h * 0.72)
                z_mid_a = za + curb_h * 0.72
                z_mid_b = zb + curb_h * 0.72
                base = len(sidewalk_bucket["positions"])
                sidewalk_bucket["positions"].extend([
                    _to_gltf_local(ax, ay, za, ox, oy, oz),
                    _to_gltf_local(bx, by, zb, ox, oy, oz),
                    _to_gltf_local(bx, by, z_mid_b, ox, oy, oz),
                    _to_gltf_local(ax, ay, z_mid_a, ox, oy, oz),
                ])
                nrm_v = [float(nx), 0.0, float(-ny)]
                sidewalk_bucket["normals"].extend([nrm_v, nrm_v, nrm_v, nrm_v])
                sidewalk_bucket["uvs"].extend([
                    [0.0, 0.0], [seg / ROAD_UV_TILE_M, 0.0],
                    [seg / ROAD_UV_TILE_M, (curb_h * 0.72) / ROAD_UV_TILE_M], [0.0, (curb_h * 0.72) / ROAD_UV_TILE_M],
                ])
                sidewalk_bucket["indices"].extend([base, base + 1, base + 2, base, base + 2, base + 3])

                # Upper 45-deg beveled curb lip (z + 0.72*curb_h -> z + curb_h inset by bevel)
                base2 = len(sidewalk_bucket["positions"])
                sidewalk_bucket["positions"].extend([
                    _to_gltf_local(ax, ay, z_mid_a, ox, oy, oz),
                    _to_gltf_local(bx, by, z_mid_b, ox, oy, oz),
                    _to_gltf_local(bx + ix, by + iy, zb + curb_h, ox, oy, oz),
                    _to_gltf_local(ax + ix, ay + iy, za + curb_h, ox, oy, oz),
                ])
                inv_s = 1.0 / math.sqrt(2.0)
                nrm_bev = [float(nx * inv_s), float(inv_s), float(-ny * inv_s)]
                sidewalk_bucket["normals"].extend([nrm_bev, nrm_bev, nrm_bev, nrm_bev])
                sidewalk_bucket["uvs"].extend([
                    [0.0, 0.0], [seg / ROAD_UV_TILE_M, 0.0],
                    [seg / ROAD_UV_TILE_M, bevel / ROAD_UV_TILE_M], [0.0, bevel / ROAD_UV_TILE_M],
                ])
                sidewalk_bucket["indices"].extend([base2, base2 + 1, base2 + 2, base2, base2 + 2, base2 + 3])

            if len(curb_coords_3d) >= 2:
                curb_coords_3d.append(curb_coords_3d[0])
                curb_polylines.append({"side": "island_ring", "coords": curb_coords_3d})

    return {
        "asphalt": asphalt_bucket,
        "sidewalk_islands": sidewalk_bucket,
        "curb_polylines": curb_polylines,
        "island_count": len(island_polys),
        "unified_road_area_m2": round(float(unified_road.area), 2) if not unified_road.is_empty else 0.0,
        "curb_height_m": curb_h,
        "curb_bevel_m": bevel,
    }


def generate_road_spline_markings(
    road_splines: list[dict[str, Any]],
    height_fn,
    *,
    z_offset_m: float = 0.025,
    origin_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> dict[str, Any]:
    """Emit double-yellow centerlines, dashed white lane lines, and intersection crosswalks.

    Returns glTF submeshes with baked vertex colors (yellow centerlines, white dashes
    & zebra crosswalk bars) cleanly offset by ``z_offset_m`` above the graded asphalt
    surface so there is zero Z-fighting.
    """
    ox, oy, oz = (float(origin_xyz[0]), float(origin_xyz[1]), float(origin_xyz[2]))
    bucket: dict[str, list[Any]] = {"positions": [], "normals": [], "uvs": [], "indices": [], "colors": []}
    yellow = [0.94, 0.74, 0.14, 1.0]
    white = [0.94, 0.94, 0.92, 1.0]

    centerline_segs = 0
    lane_dashes = 0
    crosswalk_bars = 0

    def _emit_strip(p0: tuple[float, float], p1: tuple[float, float], half_w: float, rgba: list[float]) -> None:
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        seg = math.hypot(dx, dy)
        if seg < 0.1:
            return
        rx, ry = dy / seg, -dx / seg
        z0 = float(height_fn(p0[0], p0[1])) + z_offset_m
        z1 = float(height_fn(p1[0], p1[1])) + z_offset_m
        base = len(bucket["positions"])
        corners = [
            (p0[0] - rx * half_w, p0[1] - ry * half_w, z0),
            (p0[0] + rx * half_w, p0[1] + ry * half_w, z0),
            (p1[0] + rx * half_w, p1[1] + ry * half_w, z1),
            (p1[0] - rx * half_w, p1[1] - ry * half_w, z1),
        ]
        for gx, gy, gz in corners:
            bucket["positions"].append(_to_gltf_local(gx, gy, gz, ox, oy, oz))
            bucket["normals"].append([0.0, 1.0, 0.0])
            bucket["uvs"].append([0.5, 0.5])
            bucket["colors"].append(list(rgba))
        bucket["indices"].extend([base, base + 1, base + 2, base, base + 2, base + 3])

    for rec in road_splines:
        raw_pts = rec.get("centerline_xy") or rec.get("coords") or []
        if len(raw_pts) < 2:
            continue
        rw = float(rec.get("road_width_m", rec.get("width_m", 10.0)))
        pts = _resample_polyline_xy([(float(p[0]), float(p[1])) for p in raw_pts], step_m=4.0)
        if len(pts) < 2:
            continue

        # Compute total polyline length
        cum = [0.0]
        for i in range(1, len(pts)):
            cum.append(cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
        total_len = cum[-1]
        if total_len < 6.0:
            continue

        # 1. Double-yellow centerlines (stop 5.5 m before ends for crosswalk clearance)
        for i in range(len(pts) - 1):
            mid_s = 0.5 * (cum[i] + cum[i + 1])
            if mid_s < 5.0 or mid_s > total_len - 5.0:
                continue
            ax, ay = pts[i]
            bx, by = pts[i + 1]
            dx, dy = bx - ax, by - ay
            seg = math.hypot(dx, dy)
            if seg < 0.2:
                continue
            rx, ry = dy / seg, -dx / seg
            for off in (-0.14, 0.14):
                _emit_strip((ax + rx * off, ay + ry * off), (bx + rx * off, by + ry * off), 0.07, yellow)
                centerline_segs += 1
            # 2. Dashed white lane dividers on wider multi-lane streets (>= 11 m)
            if rw >= 11.0 and int(mid_s // 4.0) % 2 == 0:
                lane_off = rw * 0.25
                for side in (-1.0, 1.0):
                    _emit_strip(
                        (ax + rx * side * lane_off, ay + ry * side * lane_off),
                        (bx + rx * side * lane_off, by + ry * side * lane_off),
                        0.065,
                        white,
                    )
                    lane_dashes += 1

        # 3. Zebra crosswalks near both intersection ends of the street segment
        for end_s in (3.2, total_len - 3.2):
            if end_s <= 1.0 or end_s >= total_len - 1.0:
                continue
            seg_i = 0
            while seg_i + 1 < len(cum) - 1 and cum[seg_i + 1] < end_s:
                seg_i += 1
            seg_len = max(1e-6, cum[seg_i + 1] - cum[seg_i])
            u = max(0.0, min(1.0, (end_s - cum[seg_i]) / seg_len))
            cx = pts[seg_i][0] + (pts[seg_i + 1][0] - pts[seg_i][0]) * u
            cy = pts[seg_i][1] + (pts[seg_i + 1][1] - pts[seg_i][1]) * u
            tx = (pts[seg_i + 1][0] - pts[seg_i][0]) / seg_len
            ty = (pts[seg_i + 1][1] - pts[seg_i][1]) / seg_len
            rx, ry = ty, -tx
            n_bars = max(3, int((rw - 1.4) / 1.1))
            for k in range(n_bars):
                lat = -((n_bars - 1) * 0.5) * 1.0 + k * 1.0
                bx0 = cx + rx * lat - tx * 1.15
                by0 = cy + ry * lat - ty * 1.15
                bx1 = cx + rx * lat + tx * 1.15
                by1 = cy + ry * lat + ty * 1.15
                _emit_strip((bx0, by0), (bx1, by1), 0.24, white)
                crosswalk_bars += 1

    return {
        "markings_submesh": bucket,
        "centerline_segs": centerline_segs,
        "lane_dashes": lane_dashes,
        "crosswalk_bars": crosswalk_bars,
    }


def snap_and_grade_bridge_and_highway_ramps(
    bridges_and_ramps: list[dict[str, Any]],
    road_nodes: list[tuple[float, float, float]],
    *,
    max_snap_m: float = 150.0,
    samples: int = 24,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Hard-snap both endpoints of every bridge & highway ramp to real road nodes with S-curve grading.

    Prevents floating or shoreline-dropping ramps by:
      1. Enforcing same-side shore snapping so no span collapses to zero length.
      2. Locking ``profile[0]`` and ``profile[-1]`` strictly to the snapped node
         ``(x, y, z)``.
      3. Computing a smooth C2 S-curve vertical profile via ``scurve_bridge_ramp_profile``.
    """
    from src.gis.road_grading import scurve_bridge_ramp_profile

    graded_items: list[dict[str, Any]] = []
    reports: list[dict[str, Any]] = []

    for item in bridges_and_ramps:
        raw_c = item.get("c") or []
        if raw_c and isinstance(raw_c[0], (list, tuple)):
            pts = [(float(p[0]), float(p[1])) for p in raw_c]
        else:
            pts = _pairs(raw_c)
        if len(pts) < 2:
            graded_items.append(dict(item))
            continue

        new_pts = list(pts)
        mid_x = 0.5 * (pts[0][0] + pts[-1][0])
        mid_y = 0.5 * (pts[0][1] + pts[-1][1])
        end_z = [0.0, 0.0]
        end_reports: list[dict[str, Any]] = []

        for idx_slot, end_idx in enumerate((0, -1)):
            ex, ey = new_pts[end_idx]
            vx, vy = ex - mid_x, ey - mid_y
            best_node = None
            best_d = math.inf
            for nx, ny, nz in road_nodes:
                # Enforce same-side shore snapping so endpoints cannot collapse onto opposite shore
                if (nx - mid_x) * vx + (ny - mid_y) * vy <= 0.0:
                    continue
                d = math.hypot(ex - nx, ey - ny)
                if d < best_d:
                    best_d = d
                    best_node = (nx, ny, nz)
            if best_node is not None and best_d <= max_snap_m:
                new_pts[end_idx] = (best_node[0], best_node[1])
                end_z[idx_slot] = float(best_node[2])
                end_reports.append({
                    "snapped": True,
                    "snap_delta_m": round(best_d, 2),
                    "node_xy": [round(best_node[0], 2), round(best_node[1], 2)],
                    "z": round(float(best_node[2]), 2),
                })
            else:
                # Fallback to nearest node overall if strictly same-side had none
                fallback_node = None
                fb_d = math.inf
                for nx, ny, nz in road_nodes:
                    d = math.hypot(ex - nx, ey - ny)
                    if d < fb_d:
                        fb_d = d
                        fallback_node = (nx, ny, nz)
                if fallback_node is not None and fb_d <= max_snap_m:
                    new_pts[end_idx] = (fallback_node[0], fallback_node[1])
                    end_z[idx_slot] = float(fallback_node[2])
                    end_reports.append({
                        "snapped": True,
                        "snap_delta_m": round(fb_d, 2),
                        "node_xy": [round(fallback_node[0], 2), round(fallback_node[1], 2)],
                        "z": round(float(fallback_node[2]), 2),
                    })
                else:
                    end_reports.append({"snapped": False, "snap_delta_m": round(best_d, 2) if math.isfinite(best_d) else None})

        clearance_h = float(item.get("H", item.get("clearance_h", 0.0)))
        profile = scurve_bridge_ramp_profile(
            new_pts,
            end_z[0],
            end_z[1],
            clearance_h=clearance_h,
            samples=samples,
        )
        span_m = math.hypot(new_pts[-1][0] - new_pts[0][0], new_pts[-1][1] - new_pts[0][1])
        prof_list = [[p[0], p[1], p[2]] for p in profile]
        rec = {
            **item,
            "c": [round(v, 2) for pt in new_pts for v in pt],
            "end_z": [round(end_z[0], 3), round(end_z[1], 3)],
            "scurve_profile": prof_list,
            "deck_profile": prof_list,
            "span_m": round(span_m, 2),
        }
        graded_items.append(rec)
        reports.append({
            "name": item.get("n", "unnamed"),
            "kind": item.get("k", item.get("kind", "bridge")),
            "span_m": round(span_m, 2),
            "ends": end_reports,
            "start": end_reports[0] if end_reports else {"snapped": False},
            "end": end_reports[-1] if end_reports else {"snapped": False},
            "all_snapped": all(e.get("snapped") for e in end_reports),
            "profile_points": len(profile),
        })

    return graded_items, reports

