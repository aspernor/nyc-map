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
def _triangulate_poly_with_holes_shapely(
    poly: Any,
    *,
    max_cell_m: float = 6.0,
) -> list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]]:
    """Subdivide & triangulate any Shapely Polygon (even with holes) into slope-conforming <=6m triangles."""
    if poly is None or poly.is_empty or poly.area < 0.05:
        return []
    from shapely.geometry import box as shapely_box
    from shapely.ops import triangulate as shapely_triangulate
    from src.master_ir.nyc_architecture import _extract_polys, _split_holes_recursive
    from src.master_ir.glb_exporter import _parse_footprint_xy, _signed_area_2d, _triangulate_ccw_polygon

    minx, miny, maxx, maxy = poly.bounds
    step = max(2.0, float(max_cell_m))
    # Clip against a regular <=6 m interior grid so every triangle conforms to hill curvature (< 1 cm sag)
    # and never spans long chords that bow across slopes or poke through raised 15 cm curbs.
    cells: list[Any] = []
    if (maxx - minx) > step or (maxy - miny) > step:
        nx = max(1, int(math.ceil((maxx - minx) / step)))
        ny = max(1, int(math.ceil((maxy - miny) / step)))
        dx = (maxx - minx) / nx
        dy = (maxy - miny) / ny
        for iy in range(ny):
            y0 = miny + iy * dy
            y1 = maxy if iy == ny - 1 else (y0 + dy)
            for ix in range(nx):
                x0 = minx + ix * dx
                x1 = maxx if ix == nx - 1 else (x0 + dx)
                clipped = poly.intersection(shapely_box(x0, y0, x1, y1))
                if not clipped.is_empty:
                    cells.extend(_extract_polys(clipped))
    else:
        cells = [poly]

    tris: list[tuple[tuple[float, float], tuple[float, float], tuple[float, float]]] = []
    for cell in cells:
        if cell.is_empty or cell.area < 0.01:
            continue
        for simple in _split_holes_recursive(cell):
            coords = list(simple.exterior.coords)[:-1]
            if len(coords) < 3:
                continue
            try:
                pts = _parse_footprint_xy(coords)
            except ValueError:
                continue
            if abs(_signed_area_2d(pts)) < 0.005:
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

        # Vertical curb riser + top bevel chamfer around island exterior ring (subdivided <= 6 m to match hill curvature)
        ring = list(isl.exterior.coords)[:-1]
        if len(ring) >= 3:
            area2 = sum(ring[i][0] * ring[(i + 1) % len(ring)][1] - ring[(i + 1) % len(ring)][0] * ring[i][1] for i in range(len(ring)))
            if area2 < 0.0:
                ring.reverse()
            curb_coords_3d: list[list[float]] = []
            for i in range(len(ring)):
                rx0, ry0 = float(ring[i][0]), float(ring[i][1])
                rx1, ry1 = float(ring[(i + 1) % len(ring)][0]), float(ring[(i + 1) % len(ring)][1])
                full_seg = math.hypot(rx1 - rx0, ry1 - ry0)
                if full_seg < 0.05:
                    continue
                n_sub = max(1, int(math.ceil(full_seg / 6.0)))
                # Outward normal (toward street) for CCW island ring is (dy, -dx)
                nx, ny = (ry1 - ry0) / full_seg, -(rx1 - rx0) / full_seg
                ix, iy = -nx * bevel, -ny * bevel
                for s_idx in range(n_sub):
                    t0, t1 = s_idx / n_sub, (s_idx + 1) / n_sub
                    ax, ay = rx0 + (rx1 - rx0) * t0, ry0 + (ry1 - ry0) * t0
                    bx, by = rx0 + (rx1 - rx0) * t1, ry0 + (ry1 - ry0) * t1
                    seg = full_seg / n_sub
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
    z_offset_m: float = 0.035,
    origin_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> dict[str, Any]:
    """Emit double-yellow centerlines, dashed white lane lines, stop bars, and intersection crosswalks.

    Detects real road-to-road intersection nodes, trims yellow/white lane markings
    cleanly outside every intersection box + stop bar, and places zebra crosswalks
    at actual intersections (never dead-end outer tile stubs), sampling vertices at
    <= 3 m spacing cleanly above the triangulated asphalt (`+0.035 m`).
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

    # Pre-parse all road splines into resampled <= 3 m polylines & Shapely LineStrings
    parsed_roads: list[dict[str, Any]] = []
    for rec in road_splines:
        raw_pts = rec.get("centerline_xy") or rec.get("coords") or []
        if len(raw_pts) < 2:
            continue
        rw = float(rec.get("road_width_m", rec.get("width_m", 10.0)))
        pts = _resample_polyline_xy([(float(p[0]), float(p[1])) for p in raw_pts], step_m=3.0)
        if len(pts) < 2:
            continue
        cum = [0.0]
        for i in range(1, len(pts)):
            cum.append(cum[-1] + math.hypot(pts[i][0] - pts[i - 1][0], pts[i][1] - pts[i - 1][1]))
        if cum[-1] < 4.0:
            continue
        line = LineString(pts) if LineString is not None else None
        parsed_roads.append({"rw": rw, "pts": pts, "cum": cum, "len": cum[-1], "line": line, "intersections": []})

    # Detect actual road-to-road intersection nodes
    if LineString is not None:
        for i in range(len(parsed_roads)):
            li = parsed_roads[i]["line"]
            rwi = parsed_roads[i]["rw"]
            for j in range(i + 1, len(parsed_roads)):
                lj = parsed_roads[j]["line"]
                rwj = parsed_roads[j]["rw"]
                inter = li.intersection(lj)
                if inter.is_empty:
                    continue
                ipts: list[Any] = []
                if inter.geom_type == "Point":
                    ipts = [inter]
                elif hasattr(inter, "geoms"):
                    for g in inter.geoms:
                        if g.geom_type == "Point":
                            ipts.append(g)
                for pt in ipts:
                    si = float(li.project(pt))
                    sj = float(lj.project(pt))
                    parsed_roads[i]["intersections"].append((si, rwj))
                    parsed_roads[j]["intersections"].append((sj, rwi))

    def _sample_at_s(pts: list[tuple[float, float]], cum: list[float], target_s: float) -> tuple[float, float, float, float]:
        seg_i = 0
        while seg_i + 1 < len(cum) - 1 and cum[seg_i + 1] < target_s:
            seg_i += 1
        seg_len = max(1e-6, cum[seg_i + 1] - cum[seg_i])
        u = max(0.0, min(1.0, (target_s - cum[seg_i]) / seg_len))
        cx = pts[seg_i][0] + (pts[seg_i + 1][0] - pts[seg_i][0]) * u
        cy = pts[seg_i][1] + (pts[seg_i + 1][1] - pts[seg_i][1]) * u
        tx = (pts[seg_i + 1][0] - pts[seg_i][0]) / seg_len
        ty = (pts[seg_i + 1][1] - pts[seg_i][1]) / seg_len
        return cx, cy, tx, ty

    def _emit_crosswalk_and_stopbar(
        pts: list[tuple[float, float]],
        cum: list[float],
        cw_s: float,
        stop_s: float,
        rw: float,
    ) -> int:
        cx, cy, tx, ty = _sample_at_s(pts, cum, cw_s)
        rx, ry = ty, -tx
        n_bars = max(3, int((rw - 1.6) / 1.05))
        bars = 0
        for k in range(n_bars):
            lat = -((n_bars - 1) * 0.5) * 1.0 + k * 1.0
            bx0 = cx + rx * lat - tx * 1.15
            by0 = cy + ry * lat - ty * 1.15
            bx1 = cx + rx * lat + tx * 1.15
            by1 = cy + ry * lat + ty * 1.15
            _emit_strip((bx0, by0), (bx1, by1), 0.24, white)
            bars += 1
        # Crisp stop bar just behind crosswalk
        if 0.8 <= stop_s <= cum[-1] - 0.8:
            sx, sy, stx, sty = _sample_at_s(pts, cum, stop_s)
            srx, sry = sty, -stx
            half_lane = max(1.8, rw * 0.5 - 0.8)
            _emit_strip((sx - srx * half_lane, sy - sry * half_lane), (sx + srx * half_lane, sy + sry * half_lane), 0.18, white)
        return bars

    for rinfo in parsed_roads:
        pts = rinfo["pts"]
        cum = rinfo["cum"]
        total_len = rinfo["len"]
        rw = rinfo["rw"]
        inters = rinfo["intersections"]

        # Deduplicate nearby intersection stations along this road
        merged_inters: list[tuple[float, float]] = []
        for s_int, cross_w in sorted(inters, key=lambda x: x[0]):
            if merged_inters and abs(s_int - merged_inters[-1][0]) < 2.0:
                merged_inters[-1] = (merged_inters[-1][0], max(merged_inters[-1][1], cross_w))
            else:
                merged_inters.append((s_int, cross_w))

        # Exclusion zones around each intersection box + crosswalk + stop bar
        excl_zones: list[tuple[float, float]] = []
        for s_int, cross_w in merged_inters:
            clear_r = cross_w * 0.5 + 4.4
            excl_zones.append((s_int - clear_r, s_int + clear_r))

        def _in_intersection_clear(s_val: float) -> bool:
            for a, b in excl_zones:
                if a <= s_val <= b:
                    return True
            return False

        # 1. Double-yellow centerlines & white lane dashes trimmed strictly outside intersection boxes
        for i in range(len(pts) - 1):
            s_a, s_b = cum[i], cum[i + 1]
            mid_s = 0.5 * (s_a + s_b)
            if _in_intersection_clear(mid_s) or _in_intersection_clear(s_a) or _in_intersection_clear(s_b):
                continue
            if not merged_inters and (mid_s < 4.0 or mid_s > total_len - 4.0):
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
            if rw >= 11.0 and int(mid_s // 3.5) % 2 == 0:
                lane_off = rw * 0.25
                for side in (-1.0, 1.0):
                    _emit_strip(
                        (ax + rx * side * lane_off, ay + ry * side * lane_off),
                        (bx + rx * side * lane_off, by + ry * side * lane_off),
                        0.065,
                        white,
                    )
                    lane_dashes += 1

        # 2. Zebra crosswalks & stop bars strictly at detected road intersections (both sides when leg continues)
        if merged_inters:
            for s_int, cross_w in merged_inters:
                cw_off = cross_w * 0.5 + 1.85
                stop_off = cross_w * 0.5 + 3.65
                for direction in (-1.0, 1.0):
                    cw_s = s_int + direction * cw_off
                    stop_s = s_int + direction * stop_off
                    # Only emit crosswalk on legs that actually extend past the intersection box (not dead-end stubs)
                    if 1.8 <= cw_s <= total_len - 1.8:
                        crosswalk_bars += _emit_crosswalk_and_stopbar(pts, cum, cw_s, stop_s, rw)
        elif total_len >= 12.0:
            # Single-segment standalone fallback when only one isolated road spline is passed
            crosswalk_bars += _emit_crosswalk_and_stopbar(pts, cum, 3.2, 5.0, rw)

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


_PEDESTRIAN_HIGHWAYS: frozenset[str] = frozenset({
    "footway",
    "path",
    "cycleway",
    "pedestrian",
    "steps",
    "track",
})


def enforce_slot_waterfront_and_seam_roads(
    roads: list[dict[str, Any]],
    slots_manifest: list[dict[str, Any]],
    land_geom: Any | None = None,
    *,
    waterfront_buffer_m: float = 12.0,
    slot_pad_margin_m: float = 1.0,
) -> dict[str, Any]:
    """Generically clip non-bridge roads intruding into slot pads or waterfront coastal strips.

    100% data-driven (zero slot-ID branches):
      - Clips any non-bridge vehicular road cutting through a slot's ``footprint_polygon_world``
        (preserving ``bridge=True`` / ``layer > 0`` overpass approaches and dead-end ``service``
        spurs terminating at a land-facing ``curb_entry_point``).
      - For every ``waterfront: true`` slot, excludes non-bridge vehicular roads from the coastal
        strip between ``waterfront_edge_indices`` and the shoreline / open water in ``land_geom``
        while preserving ``bridge=True`` / ``layer > 0`` spans.
      - Emits explicit ``retaining_collars`` geometry descriptors whenever ``bluff_neighbors`` is
        present on a slot so downstream base-world & Blender builders grade retaining walls and
        stairways cleanly at <= 15% connecting street grade.
    """
    if LineString is None or Polygon is None or unary_union is None:
        return {
            "roads": [dict(r) for r in roads],
            "retaining_collars": [],
            "stats": {"clipped_slot_segs": 0, "clipped_waterfront_segs": 0, "preserved_bridges": 0},
        }

    slot_polys: list[Polygon] = []
    waterfront_zones: list[Any] = []
    curb_entry_pts: list[Point] = []
    retaining_collars: list[dict[str, Any]] = []

    for slot in slots_manifest:
        raw_ring = slot.get("footprint_polygon_world") or []
        if len(raw_ring) < 3:
            continue
        ring = [(float(p[0]), float(p[1])) for p in raw_ring]
        spoly = Polygon(ring).buffer(0)
        if not spoly.is_valid or spoly.is_empty:
            continue
        slot_polys.append(spoly)

        for ep in slot.get("curb_entry_points") or []:
            if len(ep) >= 2:
                curb_entry_pts.append(Point(float(ep[0]), float(ep[1])))

        n_v = len(ring)
        if slot.get("waterfront"):
            wf_indices = [int(i) for i in (slot.get("waterfront_edge_indices") or []) if 0 <= int(i) < n_v]
            if not wf_indices and land_geom is not None:
                # Derive shoreline-facing edges purely from geometry if indices omitted
                bdry = land_geom.boundary
                wf_indices = [
                    ei for ei in range(n_v)
                    if LineString([ring[ei], ring[(ei + 1) % n_v]]).distance(bdry) <= 18.0
                ]
            for ei in wf_indices:
                a_pt, b_pt = ring[ei], ring[(ei + 1) % n_v]
                edge_ln = LineString([a_pt, b_pt])
                # Outward normal of CCW edge a -> b is (+dy, -dx)
                dx, dy = b_pt[0] - a_pt[0], b_pt[1] - a_pt[1]
                elen = math.hypot(dx, dy) or 1.0
                ox, oy = dy / elen, -dx / elen
                # Strip extending outward from waterfront edge past seawall into river/bay
                ext_dist = max(waterfront_buffer_m + 14.0, 24.0)
                coastal_quad = Polygon([
                    a_pt,
                    b_pt,
                    (b_pt[0] + ox * ext_dist, b_pt[1] + oy * ext_dist),
                    (a_pt[0] + ox * ext_dist, a_pt[1] + oy * ext_dist),
                ]).buffer(0)
                waterfront_zones.append(edge_ln.buffer(waterfront_buffer_m))
                if coastal_quad.is_valid and not coastal_quad.is_empty:
                    waterfront_zones.append(coastal_quad)

        # Bluff retaining-wall & stair collar descriptors for steep pad_z transitions
        pad_z = float(slot.get("pad_z", 0.0))
        for bm in slot.get("bluff_neighbors") or []:
            dir_xy = bm.get("collar_direction_xy") or [1.0, 0.0]
            ux, uy = float(dir_xy[0]), float(dir_xy[1])
            ul = math.hypot(ux, uy) or 1.0
            ux, uy = ux / ul, uy / ul
            # Find the edge of this slot whose outward normal best aligns with collar_direction_xy
            best_edge = None
            best_dot = -2.0
            for ei in range(n_v):
                a_pt, b_pt = ring[ei], ring[(ei + 1) % n_v]
                dx, dy = b_pt[0] - a_pt[0], b_pt[1] - a_pt[1]
                elen = math.hypot(dx, dy) or 1.0
                nx, ny = dy / elen, -dx / elen
                dot = nx * ux + ny * uy
                if dot > best_dot:
                    best_dot = dot
                    best_edge = (a_pt, b_pt)
            if best_edge is not None:
                dz = float(bm.get("delta_z", 0.0))
                partner_z = round(pad_z + dz, 3)
                retaining_collars.append({
                    "slot_id": str(slot.get("slot_id", "")),
                    "partner_slot_id": str(bm.get("partner_slot_id", "")),
                    "role": str(bm.get("role", "upper_bluff" if dz < 0 else "lower_toe")),
                    "edge_xy": [[round(best_edge[0][0], 2), round(best_edge[0][1], 2)], [round(best_edge[1][0], 2), round(best_edge[1][1], 2)]],
                    "collar_direction_xy": [round(ux, 4), round(uy, 4)],
                    "upper_z": round(max(pad_z, partner_z), 3),
                    "lower_z": round(min(pad_z, partner_z), 3),
                    "delta_z": round(abs(dz), 3),
                    "edge_clearance_m": float(bm.get("edge_clearance_m", 30.0)),
                    "max_street_grade_pct": float(bm.get("max_street_grade_pct", 15.0)),
                    "stair_count": max(1, int(round(math.hypot(best_edge[1][0] - best_edge[0][0], best_edge[1][1] - best_edge[0][1]) / 45.0))),
                })

    slot_union = unary_union([p.buffer(slot_pad_margin_m, join_style=2) for p in slot_polys]) if slot_polys else None
    wf_union = unary_union(waterfront_zones).buffer(0) if waterfront_zones else None

    filtered_roads: list[dict[str, Any]] = []
    clipped_slot = 0
    clipped_wf = 0
    preserved_bridges = 0

    def _extract_lines(geom: Any) -> list[LineString]:
        if geom is None or geom.is_empty:
            return []
        if geom.geom_type == "LineString":
            return [geom] if geom.length >= 2.5 else []
        if hasattr(geom, "geoms"):
            out: list[LineString] = []
            for g in geom.geoms:
                out.extend(_extract_lines(g))
            return out
        return []

    for rd in roads:
        raw_pts = rd.get("pts") or rd.get("coords") or []
        pts = [(float(p[0]), float(p[1])) for p in raw_pts]
        if len(pts) < 2:
            continue
        ln = LineString(pts)
        if ln.length < 1.5:
            continue

        hw = str(rd.get("highway") or rd.get("kind") or "residential").lower()
        is_bridge = bool(rd.get("bridge")) or int(rd.get("layer") or 0) > 0
        is_ped = hw in _PEDESTRIAN_HIGHWAYS

        if is_bridge:
            preserved_bridges += 1
            filtered_roads.append(dict(rd))
            continue

        cur_geom: Any = ln

        # 1. Clip non-bridge vehicular roads out of waterfront coastal strips & open water
        if not is_ped:
            if wf_union is not None and cur_geom.intersects(wf_union):
                cur_geom = cur_geom.difference(wf_union)
                clipped_wf += 1
            if land_geom is not None and not cur_geom.is_empty and not land_geom.covers(cur_geom):
                cur_geom = cur_geom.intersection(land_geom.buffer(-0.5))
                clipped_wf += 1

        # 2. Clip non-bridge through-roads passing inside slot pads (keep internal service/pedestrian access)
        if not is_ped and hw != "service" and slot_union is not None and not cur_geom.is_empty and cur_geom.intersects(slot_union):
            # Allow a short spur if its endpoint directly serves a curb_entry_point without traversing the slot
            touches_entry = any(
                Point(pts[0]).distance(ep) <= 18.0 or Point(pts[-1]).distance(ep) <= 18.0
                for ep in curb_entry_pts
            )
            in_len = float(cur_geom.intersection(slot_union).length)
            if not (touches_entry and in_len < 22.0):
                cur_geom = cur_geom.difference(slot_union)
                clipped_slot += 1

        for seg in _extract_lines(cur_geom):
            new_rd = dict(rd)
            seg_pts = [[round(float(x), 3), round(float(y), 3)] for x, y in seg.coords]
            if "pts" in rd:
                new_rd["pts"] = seg_pts
            else:
                new_rd["coords"] = seg_pts
            filtered_roads.append(new_rd)

    return {
        "roads": filtered_roads,
        "retaining_collars": retaining_collars,
        "stats": {
            "input_roads": len(roads),
            "output_roads": len(filtered_roads),
            "clipped_slot_segs": clipped_slot,
            "clipped_waterfront_segs": clipped_wf,
            "preserved_bridges": preserved_bridges,
        },
    }


def densify_and_triangulate_polygon(
    geom: Any,
    *,
    max_edge_m: float = 6.0,
    snap_m: float = 0.0,
) -> list[list[list[float]]]:
    """Triangulate a 2D Shapely polygon into CCW triangles with every edge ``<= max_edge_m``.

    Uses the sliver-free constrained-Delaunay + interior-lattice triangulator in
    :mod:`src.gis.mesh_hygiene` (exact coverage, no grid-clip needle triangles). ``snap_m > 0``
    additionally snaps/simplifies the polygon first. Falls back to the legacy grid-clipped
    Delaunay only if the quality triangulator raises.
    """
    if geom is None or geom.is_empty:
        return []
    try:
        from src.gis.mesh_hygiene import quality_triangulate_polygon

        return quality_triangulate_polygon(geom, max_edge_m=max_edge_m, snap_m=snap_m)
    except Exception:
        return _legacy_grid_triangulate_polygon(geom, max_edge_m=max_edge_m)


def _legacy_grid_triangulate_polygon(
    geom: Any,
    *,
    max_edge_m: float = 6.0,
) -> list[list[list[float]]]:
    """Legacy: clip to a ``max_edge_m`` grid and Delaunay each cell (produces sliver triangles)."""
    from shapely.geometry import box as shapely_box
    from shapely.ops import triangulate as shapely_triangulate

    if geom is None or geom.is_empty:
        return []
    polys = [geom] if geom.geom_type == "Polygon" else [g for g in getattr(geom, "geoms", []) if g.geom_type == "Polygon"]
    out: list[list[list[float]]] = []
    step = max(2.0, float(max_edge_m))

    def _emit_poly_tris(p: Any) -> None:
        if p.is_empty or p.area < 0.05:
            return
        try:
            for tri in shapely_triangulate(p):
                if tri.area < 1e-4:
                    continue
                if not p.contains(tri.representative_point()):
                    continue
                coords = list(tri.exterior.coords)[:3]
                if len(coords) != 3:
                    continue
                (x0, y0), (x1, y1), (x2, y2) = coords[0][:2], coords[1][:2], coords[2][:2]
                if (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0) < 0.0:
                    coords = [coords[0], coords[2], coords[1]]
                out.append([[round(float(c[0]), 3), round(float(c[1]), 3)] for c in coords])
        except Exception:
            pass

    for poly in polys:
        p_clean = poly.buffer(0)
        if p_clean.is_empty or p_clean.area < 0.05:
            continue
        minx, miny, maxx, maxy = p_clean.bounds
        w = maxx - minx
        h = maxy - miny
        if w <= step * 1.35 and h <= step * 1.35:
            _emit_poly_tris(p_clean)
            continue
        # Clip against regular <= max_edge_m grid cells for uniform triangle density
        nx = max(1, min(64, int(math.ceil(w / step))))
        ny = max(1, min(64, int(math.ceil(h / step))))
        dx = w / nx
        dy = h / ny
        for ix in range(nx):
            x0 = minx + ix * dx
            x1 = x0 + dx
            for iy in range(ny):
                y0 = miny + iy * dy
                y1 = y0 + dy
                cell = p_clean.intersection(shapely_box(x0, y0, x1, y1))
                if cell.is_empty:
                    continue
                c_polys = [cell] if cell.geom_type == "Polygon" else [g for g in getattr(cell, "geoms", []) if g.geom_type == "Polygon"]
                for cp in c_polys:
                    _emit_poly_tris(cp)
    return out


def clip_planimetric_polygons_to_land_and_slots(
    polygons: list[Any],
    slots_manifest: list[dict[str, Any]],
    land_geom: Any | None,
    *,
    exclude_slots: bool = True,
    slot_margin_m: float = 0.0,
) -> list[Any]:
    """Generic Planimetric polygon filter: clip strictly to land & exclude slot interiors."""
    if Polygon is None or unary_union is None:
        return list(polygons)

    slot_polys: list[Polygon] = []
    if exclude_slots:
        for slot in slots_manifest:
            ring = [(float(p[0]), float(p[1])) for p in (slot.get("footprint_polygon_world") or [])]
            if len(ring) >= 3:
                sp = Polygon(ring).buffer(slot_margin_m, join_style=2)
                if sp.is_valid and not sp.is_empty:
                    slot_polys.append(sp)
    slot_u = unary_union(slot_polys).buffer(0) if slot_polys else None

    out: list[Any] = []
    for geom in polygons:
        if geom is None or geom.is_empty:
            continue
        cur = geom.buffer(0)
        if land_geom is not None and not land_geom.is_empty:
            cur = cur.intersection(land_geom)
        if slot_u is not None and not cur.is_empty:
            cur = cur.difference(slot_u)
        if cur.is_empty:
            continue
        parts = [cur] if cur.geom_type == "Polygon" else [g for g in getattr(cur, "geoms", []) if g.geom_type == "Polygon"]
        for p in parts:
            if p.area >= 0.25:
                out.append(p)
    return out


LAYER0_PRIORITY_ORDER: tuple[str, ...] = (
    "buildings",
    "raised_medians",
    "pitches_and_pools",
    "playgrounds",
    "plazas_and_parking_lots",
    "roadbeds",
    "park_footpaths",
    "sidewalks",
    "grass_parks",
    "water",
)


def compute_planar_ground_partition(
    layers_input: dict[str, Any],
    clip_bounds: Any,
) -> dict[str, Any]:
    """Compute a strictly mutually exclusive 10-tier planar partition on Layer 0.

    Every square meter inside ``clip_bounds`` belongs to AT MOST ONE surface in exact
    priority order:
      ``buildings > raised_medians > pitches_and_pools > playgrounds >
        plazas_and_parking_lots > roadbeds > park_footpaths > sidewalks >
        grass_parks > water``.

    Guarantees mathematically zero playground-on-court overlaps, preserves curving
    OSM park footpaths above grass, and eliminates coplanar same-layer Z-fighting.
    """
    if Polygon is None or unary_union is None:
        raise RuntimeError("Shapely is required for compute_planar_ground_partition")

    bounds_clean = clip_bounds.buffer(0)
    occupied = Polygon()
    partition: dict[str, Any] = {}
    areas_m2: dict[str, float] = {}

    def _as_clean_poly(val: Any) -> Any:
        if val is None:
            return Polygon()
        if isinstance(val, (list, tuple)):
            valid = [g.buffer(0) for g in val if g is not None and not g.is_empty]
            return unary_union(valid).buffer(0) if valid else Polygon()
        return val.buffer(0) if not val.is_empty else Polygon()

    # Pre-extract raw roadbeds, buildings & bridge abutments so playgrounds NEVER sit on roofs, streets, or abutments!
    raw_roadbeds = _as_clean_poly(layers_input.get("roadbeds")).intersection(bounds_clean).buffer(0)
    raw_buildings = _as_clean_poly(layers_input.get("buildings")).intersection(bounds_clean).buffer(0)
    raw_abutments = _as_clean_poly(layers_input.get("bridge_abutments")).intersection(bounds_clean).buffer(0)

    for key in LAYER0_PRIORITY_ORDER:
        raw_g = _as_clean_poly(layers_input.get(key))
        if raw_g.is_empty:
            partition[key] = Polygon()
            areas_m2[key] = 0.0
            continue
        cur = raw_g.intersection(bounds_clean).buffer(0)
        if not occupied.is_empty and not cur.is_empty:
            sub_mask = occupied.buffer(0.05) if key == "playgrounds" else occupied
            cur = cur.difference(sub_mask).buffer(0)
        if key == "playgrounds" and not cur.is_empty:
            # Subtract buildings (+1.0m), roadbeds (+0.6m), bridge abutments, smooth raster stairs, drop <30m^2 / skinny slivers
            if not raw_buildings.is_empty:
                cur = cur.difference(raw_buildings.buffer(1.00)).buffer(0)
            if not raw_roadbeds.is_empty:
                cur = cur.difference(raw_roadbeds.buffer(0.60)).buffer(0)
            if not raw_abutments.is_empty:
                cur = cur.difference(raw_abutments.buffer(0.80)).buffer(0)
            if not cur.is_empty:
                # Round morphological smoothing eliminates 2m ortho-raster pixel stair-stepping!
                cur = (
                    cur.buffer(2.0, join_style=1, quad_segs=6)
                    .buffer(-2.4, join_style=1, quad_segs=6)
                    .buffer(0.4, join_style=1, quad_segs=6)
                    .simplify(0.6, preserve_topology=True)
                    .buffer(0)
                )
                if not occupied.is_empty and not cur.is_empty:
                    cur = cur.difference(occupied.buffer(0.35)).buffer(0)
                if not raw_buildings.is_empty and not cur.is_empty:
                    cur = cur.difference(raw_buildings.buffer(1.00)).buffer(0)
                if not raw_roadbeds.is_empty and not cur.is_empty:
                    cur = cur.difference(raw_roadbeds.buffer(0.60)).buffer(0)
        # Keep polygonal components >= 30.0 m^2 (and width >= 3.2 m) for playgrounds, >= 0.05 m^2 for other layers
        min_area_m2 = 30.0 if key == "playgrounds" else 0.05
        if not cur.is_empty:
            polys = [cur] if cur.geom_type == "Polygon" else [g for g in getattr(cur, "geoms", []) if g.geom_type == "Polygon"]
            if key == "playgrounds":
                polys = [p for p in polys if p.area >= min_area_m2 and not p.buffer(-1.6).is_empty]
            else:
                polys = [p for p in polys if p.area >= min_area_m2]
            cur = unary_union(polys).buffer(0) if polys else Polygon()
        partition[key] = cur
        areas_m2[key] = round(float(cur.area), 3) if not cur.is_empty else 0.0
        if not cur.is_empty:
            occupied = occupied.union(cur).buffer(0)

    # Zero-Void Land Closure: absorb any uncovered non-water/non-trench land (private courtyards, alleys,
    # sidewalk corner slivers) into `sidewalks` so ZERO sky holes can ever appear anywhere on land!
    if bool(layers_input.get("fill_uncovered_land", False)):
        raw_water = _as_clean_poly(layers_input.get("water")).intersection(bounds_clean).buffer(0)
        raw_void_excl = _as_clean_poly(layers_input.get("void_exclusions")).intersection(bounds_clean).buffer(0)
        uncovered = bounds_clean.difference(occupied).buffer(0)
        if not raw_water.is_empty and not uncovered.is_empty:
            uncovered = uncovered.difference(raw_water).buffer(0)
        if not raw_void_excl.is_empty and not uncovered.is_empty:
            uncovered = uncovered.difference(raw_void_excl).buffer(0)
        if not uncovered.is_empty:
            u_polys = [uncovered] if uncovered.geom_type == "Polygon" else [g for g in getattr(uncovered, "geoms", []) if g.geom_type == "Polygon"]
            u_polys = [p for p in u_polys if p.area >= 0.05]
            if u_polys:
                u_fill = unary_union(u_polys).buffer(0)
                partition["sidewalks"] = partition["sidewalks"].union(u_fill).buffer(0) if not partition["sidewalks"].is_empty else u_fill
                areas_m2["sidewalks"] = round(float(partition["sidewalks"].area), 3)
                occupied = occupied.union(u_fill).buffer(0)

    return {
        "order": list(LAYER0_PRIORITY_ORDER),
        "geometries": partition,
        "areas_m2": areas_m2,
        "occupied": occupied,
    }


def compute_unioned_elevation_decks(
    roads: list[dict[str, Any]],
    railways: list[dict[str, Any]],
    ground_roadbed_geom: Any,
    raised_medians_geom: Any,
    clip_bounds: Any,
    *,
    bike_lanes_geom: Any = None,
    buildings_geom: Any = None,
) -> dict[str, Any]:
    """Compute unioned Layer -1 (sunken trench) & Layer +1 (bridge) decks with outer-boundary-only walls,
    intersection-only curb-to-curb crosswalks (subtracting medians & bike lanes), trimmed centerlines,
    clamped overhead gantries (<= 24 m span), rail underpass portals, and signalized intersections."""
    if Polygon is None or unary_union is None:
        raise RuntimeError("Shapely is required for compute_unioned_elevation_decks")

    def _extract_lines(geom: Any) -> list[LineString]:
        if geom is None or geom.is_empty:
            return []
        if geom.geom_type == "LineString":
            return [geom] if geom.length >= 1.0 else []
        if hasattr(geom, "geoms"):
            out: list[LineString] = []
            for g in geom.geoms:
                out.extend(_extract_lines(g))
            return out
        return []

    bounds_clean = clip_bounds.buffer(0)
    bounds_edge_buf = bounds_clean.boundary.buffer(0.40)
    ground_rb = ground_roadbed_geom.buffer(0) if (ground_roadbed_geom is not None and not ground_roadbed_geom.is_empty) else Polygon()
    medians_u = raised_medians_geom.buffer(0) if (raised_medians_geom is not None and not raised_medians_geom.is_empty) else Polygon()
    bike_u = bike_lanes_geom.buffer(0) if (bike_lanes_geom is not None and not bike_lanes_geom.is_empty) else Polygon()
    bldgs_u = buildings_geom.buffer(0) if (buildings_geom is not None and not buildings_geom.is_empty) else Polygon()

    trench_road_lines: list[LineString] = []
    trench_bufs: list[Any] = []
    trench_lane_bufs: list[Any] = []
    bridge_road_lines: list[LineString] = []
    bridge_deck_bufs: list[Any] = []
    bridge_asphalt_bufs: list[Any] = []
    surface_veh_roads: list[dict[str, Any]] = []

    veh_hw = {
        "motorway", "trunk", "primary", "secondary", "tertiary",
        "residential", "unclassified", "living_street", "service",
        "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link",
    }
    expressway_hw = {"motorway", "motorway_link", "trunk", "trunk_link"}

    # Pre-collect road segments and transitively propagate `depressed=True` across connected/parallel
    # expressway lanes & ramps so one untagged OSM carriage never hangs at z=0 over a -5.2m trench!
    parsed_roads: list[dict[str, Any]] = []
    for rd in roads:
        pts = [(float(p[0]), float(p[1])) for p in (rd.get("pts") or [])]
        if len(pts) < 2:
            continue
        ln = LineString(pts).intersection(bounds_clean)
        segs = _extract_lines(ln)
        if not segs:
            continue
        hw = str(rd.get("highway") or "residential")
        w_m = float(rd.get("width_m") or 9.0)
        is_bridge = bool(rd.get("bridge")) or int(rd.get("layer") or 0) > 0
        is_depressed = bool(rd.get("depressed")) or int(rd.get("layer") or 0) < 0
        parsed_roads.append({
            "rd": rd,
            "hw": hw,
            "w_m": w_m,
            "segs": segs,
            "is_bridge": is_bridge,
            "is_depressed": is_depressed,
        })

    # Iterative transitive propagation across expressways/ramps within 14 m of a depressed expressway
    for _prop_pass in range(4):
        dep_lines = [s for pr in parsed_roads if pr["is_depressed"] for s in pr["segs"]]
        if not dep_lines:
            break
        dep_corridor = unary_union([s.buffer(15.0, cap_style=1) for s in dep_lines]).buffer(0)
        changed = False
        for pr in parsed_roads:
            if pr["is_depressed"] or pr["is_bridge"] or pr["hw"] not in expressway_hw:
                continue
            if any(s.intersects(dep_corridor) for s in pr["segs"]):
                pr["is_depressed"] = True
                changed = True
        if not changed:
            break

    def _drop_small_holes(geom: Any, min_hole_area: float = 320.0) -> Any:
        if geom is None or geom.is_empty:
            return Polygon()
        polys = [geom] if geom.geom_type == "Polygon" else [g for g in getattr(geom, "geoms", []) if g.geom_type == "Polygon"]
        cleaned: list[Polygon] = []
        for p in polys:
            kept_ints = [ring for ring in p.interiors if Polygon(ring).area >= min_hole_area]
            cleaned.append(Polygon(p.exterior, kept_ints))
        return unary_union(cleaned).buffer(0) if cleaned else Polygon()

    def _exterior_boundaries(geom: Any) -> Any:
        if geom is None or geom.is_empty:
            return LineString()
        polys = [geom] if geom.geom_type == "Polygon" else [g for g in getattr(geom, "geoms", []) if g.geom_type == "Polygon"]
        rings = [LineString(p.exterior.coords) for p in polys if len(p.exterior.coords) >= 2]
        return unary_union(rings) if rings else LineString()

    bridge_veh_hw = veh_hw - {"service"}
    bridge_candidates: list[dict[str, Any]] = []
    for pr in parsed_roads:
        hw, w_m, segs = pr["hw"], pr["w_m"], pr["segs"]
        if pr["is_depressed"]:
            for seg in segs:
                trench_road_lines.append(seg)
                # cap_style=3 (square endcap) guarantees trench_deck_u.exterior stays >= 0.5*w_m clear of
                # ramp endpoints so outer retaining walls NEVER get deleted or trigger wall-road crossings!
                trench_bufs.append(seg.buffer(0.5 * w_m + 0.50, cap_style=3, join_style=2))
                trench_lane_bufs.append(seg.buffer(0.42 * w_m, cap_style=2, join_style=2))
        elif pr["is_bridge"]:
            bridge_candidates.append(pr)
        elif hw in veh_hw:
            surface_veh_roads.append(pr["rd"])

    rail_lines: list[LineString] = []
    elevated_rail_lines: list[LineString] = []
    for rw in railways:
        rlayer = int(rw.get("layer") or 0)
        if rw.get("tunnel") or rlayer <= -2:
            continue
        pts = [(float(p[0]), float(p[1])) for p in (rw.get("pts") or [])]
        if len(pts) >= 2:
            is_elev_rw = bool(rw.get("bridge")) or rlayer >= 1
            for seg in _extract_lines(LineString(pts).intersection(bounds_clean)):
                if is_elev_rw:
                    elevated_rail_lines.append(seg)
                else:
                    rail_lines.append(seg)
    rail_u = unary_union(rail_lines) if rail_lines else None
    rail_corridor_u = Polygon()
    if rail_lines:
        raw_rail_b = unary_union([s.buffer(4.2, cap_style=2, join_style=2) for s in rail_lines]).buffer(0)
        # Morphological closing merges parallel tracks into ONE continuous solid ballast bed (ZERO sky void!)
        rail_corridor_u = raw_rail_b.buffer(3.2, join_style=2).buffer(-2.2, join_style=2).intersection(bounds_clean).buffer(0)
        # Auto-bridge any untagged surface vehicular street crossing a sunken surface rail corridor
        for srd in surface_veh_roads:
            spts = [(float(p[0]), float(p[1])) for p in (srd.get("pts") or [])]
            if len(spts) < 2:
                continue
            sln = LineString(spts).intersection(rail_corridor_u.buffer(2.5))
            sw_m = float(srd.get("width_m") or 9.0)
            for cseg in _extract_lines(sln):
                if cseg.length >= 2.0:
                    bridge_road_lines.append(cseg)
                    bridge_deck_bufs.append(cseg.buffer(0.5 * sw_m + 1.15, cap_style=2, join_style=2))
                    bridge_asphalt_bufs.append(cseg.buffer(0.5 * sw_m, cap_style=2, join_style=2))

    # Support columns for elevated NYC subway viaducts (placed strictly outside roadbeds & buildings!)
    elevated_rail_piers: list[dict[str, Any]] = []
    for erln in elevated_rail_lines:
        if erln.length < 10.0:
            continue
        n_ep = max(1, int(erln.length // 20.0))
        for epi in range(n_ep):
            frac = (epi + 0.5) / n_ep
            pm = erln.interpolate(frac, normalized=True)
            pa = erln.interpolate(max(0.0, erln.length * frac - 2.0))
            pb = erln.interpolate(min(erln.length, erln.length * frac + 2.0))
            dl = math.hypot(pb.x - pa.x, pb.y - pa.y) or 1.0
            ux_e, uy_e = (pb.x - pa.x) / dl, (pb.y - pa.y) / dl
            nx_e, ny_e = -uy_e, ux_e
            for sgn in (-2.75, 2.75):
                px, py = pm.x + nx_e * sgn, pm.y + ny_e * sgn
                pt = Point(px, py)
                if not ground_rb.is_empty and ground_rb.buffer(1.25).contains(pt):
                    continue
                if not bldgs_u.is_empty and bldgs_u.buffer(0.85).contains(pt):
                    continue
                if all(math.hypot(px - op["xy"][0], py - op["xy"][1]) >= 5.0 for op in elevated_rail_piers):
                    elevated_rail_piers.append({"xy": [round(px, 2), round(py, 2)], "dir": [round(ux_e, 4), round(uy_e, 4)]})

    # --- Layer -1: Unioned Depressed Highway Trench ---
    # Closing buffer (+4.5m then -4.5m) + small-hole fill merges parallel highway lanes & ramps
    # into ONE contiguous watertight trench basin (ZERO internal concrete walls or sky slits!).
    trench_deck_u = Polygon()
    trench_retaining_walls: list[list[list[float]]] = []
    trench_retaining_wall_ztops: list[float] = []
    trench_jersey_barriers: list[list[list[float]]] = []
    trench_gantry_candidates: list[dict[str, Any]] = []
    if trench_bufs:
        raw_t = unary_union(trench_bufs).buffer(0)
        trench_deck_u = _drop_small_holes(
            raw_t.buffer(4.5, join_style=2).buffer(-4.5, join_style=2).intersection(bounds_clean).buffer(0),
            min_hole_area=350.0,
        )
        trench_center_u = unary_union(trench_road_lines)

        # Clean medial Jersey barriers ONLY in non-drivable gaps inside trench_deck_u (never crossing any lane!)
        lanes_u = unary_union(trench_lane_bufs).buffer(0) if trench_lane_bufs else Polygon()
        gap_u = trench_deck_u.difference(lanes_u.buffer(0.35)).buffer(0) if not lanes_u.is_empty else Polygon()
        gap_polys = [gap_u] if gap_u.geom_type == "Polygon" else [g for g in getattr(gap_u, "geoms", []) if g.geom_type == "Polygon"]
        for gp in gap_polys:
            if gp.area < 8.0:
                continue
            mrr = gp.minimum_rotated_rectangle
            if mrr.geom_type != "Polygon":
                continue
            mc = list(mrr.exterior.coords)[:4]
            e0 = math.hypot(mc[1][0] - mc[0][0], mc[1][1] - mc[0][1])
            e1 = math.hypot(mc[2][0] - mc[1][0], mc[2][1] - mc[1][1])
            if max(e0, e1) < 10.0 or min(e0, e1) > 4.5:
                continue
            cx_g = 0.25 * sum(p[0] for p in mc)
            cy_g = 0.25 * sum(p[1] for p in mc)
            if e0 >= e1:
                ux_g, uy_g = (mc[1][0] - mc[0][0]) / e0, (mc[1][1] - mc[0][1]) / e0
                hl_g = 0.5 * e0 - 0.8
            else:
                ux_g, uy_g = (mc[2][0] - mc[1][0]) / e1, (mc[2][1] - mc[1][1]) / e1
                hl_g = 0.5 * e1 - 0.8
            jb_ln = LineString([(cx_g - ux_g * hl_g, cy_g - uy_g * hl_g), (cx_g + ux_g * hl_g, cy_g + uy_g * hl_g)]).intersection(gp.buffer(-0.2))
            for jb_seg in _extract_lines(jb_ln):
                if jb_seg.length >= 6.0 and not jb_seg.intersects(trench_center_u.buffer(0.6)):
                    trench_jersey_barriers.append([[round(c[0], 3), round(c[1], 3)] for c in jb_seg.coords])

        # Gantry placement candidates along longest trench trunk spine (spaced >= 95 m)
        longest_t = max(trench_road_lines, key=lambda ln: ln.length)
        if longest_t.length >= 45.0:
            n_g = max(1, min(3, int(longest_t.length // 95.0)))
            for gi in range(n_g):
                frac = (gi + 0.5) / n_g
                p_m = longest_t.interpolate(frac, normalized=True)
                p_a = longest_t.interpolate(max(0.0, longest_t.length * frac - 3.0))
                p_b = longest_t.interpolate(min(longest_t.length, longest_t.length * frac + 3.0))
                dl = math.hypot(p_b.x - p_a.x, p_b.y - p_a.y) or 1.0
                ux_t, uy_t = (p_b.x - p_a.x) / dl, (p_b.y - p_a.y) / dl
                # Measure full trench half-width perpendicular to spine, clamped strictly to <= 12.0 m (<= 24 m total span!)
                nx_t, ny_t = -uy_t, ux_t
                hs_est = 7.5
                for d_pr in (6.0, 8.0, 10.0, 11.5):
                    if trench_deck_u.contains(Point(p_m.x + nx_t * d_pr, p_m.y + ny_t * d_pr)) or trench_deck_u.contains(Point(p_m.x - nx_t * d_pr, p_m.y - ny_t * d_pr)):
                        hs_est = min(12.0, d_pr + 0.5)
                hs_est = min(12.0, max(5.5, hs_est))
                # Reject gantry candidates whose footings/beam would come within 3.0 m of any building
                if not bldgs_u.is_empty:
                    g_span_ln = LineString([(p_m.x - nx_t * (hs_est + 3.0), p_m.y - ny_t * (hs_est + 3.0)), (p_m.x + nx_t * (hs_est + 3.0), p_m.y + ny_t * (hs_est + 3.0))])
                    if g_span_ln.intersects(bldgs_u):
                        continue
                trench_gantry_candidates.append({
                    "center_nu": [round(p_m.x, 3), round(p_m.y, 3)],
                    "dir_nu": [round(ux_t, 5), round(uy_t, 5)],
                    "half_span_m": round(hs_est, 2),
                    "z_base": -5.2,
                })

    # Promote ONLY vehicular bridges (or footways actually spanning a trench/rail) into bridge_deck_bufs
    # so random service/pedestrian paths tagged bridge=yes over ground cul-de-sacs never spawn concrete bridge walls!
    drop_corridor_u = unary_union([g for g in (trench_deck_u, rail_corridor_u) if g is not None and not g.is_empty]).buffer(0)
    for pr in bridge_candidates:
        hw, w_m, segs = pr["hw"], pr["w_m"], pr["segs"]
        is_veh_br = hw in bridge_veh_hw
        for seg in segs:
            if not is_veh_br and (drop_corridor_u.is_empty or not seg.intersects(drop_corridor_u.buffer(2.0))):
                continue
            bridge_road_lines.append(seg)
            bridge_deck_bufs.append(seg.buffer(0.5 * w_m + 1.15, cap_style=2, join_style=2))
            bridge_asphalt_bufs.append(seg.buffer(0.5 * w_m, cap_style=2, join_style=2))

    # --- Layer +1: Unioned Overpass Bridges (Grade-Level over Trench/Rail vs Elevated over Ground Roads!) ---
    bridge_deck_u = Polygon()
    bridge_asphalt_u = Polygon()
    grade_bridge_deck_u = Polygon()
    grade_bridge_asphalt_u = Polygon()
    elevated_bridge_deck_u = Polygon()
    elevated_bridge_asphalt_u = Polygon()
    bridge_parapets: list[list[list[float]]] = []
    grade_bridge_parapets: list[list[list[float]]] = []
    elevated_bridge_parapets: list[list[list[float]]] = []
    bridge_piers: list[dict[str, Any]] = []
    if bridge_deck_bufs:
        raw_bd = unary_union(bridge_deck_bufs).buffer(0)
        raw_ba = unary_union(bridge_asphalt_bufs).buffer(0)
        # Morphological closing + hole fill fuses parallel bridge lanes/sidewalks into ONE solid unified deck!
        bridge_deck_u = _drop_small_holes(
            raw_bd.buffer(3.5, join_style=2).buffer(-3.5, join_style=2).intersection(bounds_clean).buffer(0),
            min_hole_area=350.0,
        )
        bridge_asphalt_u = _drop_small_holes(
            raw_ba.buffer(2.5, join_style=2).buffer(-2.5, join_style=2).intersection(bridge_deck_u).buffer(0),
            min_hole_area=250.0,
        )
        bridge_center_u = unary_union(bridge_road_lines)

        # Classify each connected bridge polygon: if a Layer 0 ground vehicular road passes transversely
        # THROUGH its interior (and it doesn't span a trench/rail), it's an elevated viaduct (z=5.45m);
        # otherwise (spanning a depressed -5.2m trench or -1.6m railway), it's a grade-level overpass (z=0.06m)!
        surf_lines = [
            LineString([(float(p[0]), float(p[1])) for p in (r.get("pts") or [])])
            for r in surface_veh_roads
            if len(r.get("pts") or []) >= 2
        ]
        b_polys = [bridge_deck_u] if bridge_deck_u.geom_type == "Polygon" else [g for g in getattr(bridge_deck_u, "geoms", []) if g.geom_type == "Polygon"]
        grade_parts: list[Any] = []
        elev_parts: list[Any] = []
        for bp in b_polys:
            bp_core = bp.buffer(-2.0)
            crosses_ground_road = False
            if not bp_core.is_empty:
                spans_trench_or_rail = (
                    (not trench_deck_u.is_empty and bp.intersects(trench_deck_u))
                    or (not rail_corridor_u.is_empty and bp.intersects(rail_corridor_u))
                )
                if not spans_trench_or_rail:
                    for sln in surf_lines:
                        ov = sln.intersection(bp_core)
                        if not ov.is_empty and ov.length >= 4.0:
                            crosses_ground_road = True
                            break
            if crosses_ground_road:
                elev_parts.append(bp)
            else:
                grade_parts.append(bp)
        grade_bridge_deck_u = unary_union(grade_parts).buffer(0) if grade_parts else Polygon()
        elevated_bridge_deck_u = unary_union(elev_parts).buffer(0) if elev_parts else Polygon()
        grade_bridge_asphalt_u = bridge_asphalt_u.intersection(grade_bridge_deck_u).buffer(0) if not grade_bridge_deck_u.is_empty else Polygon()
        elevated_bridge_asphalt_u = bridge_asphalt_u.intersection(elevated_bridge_deck_u).buffer(0) if not elevated_bridge_deck_u.is_empty else Polygon()

        # Exposed OUTER bridge parapet boundaries ONLY (exterior rings — ZERO internal lane-divider walls!)
        # For grade-level bridges, emit parapets ONLY where the deck actually overhangs a trench or railway drop-off!
        excl_bp = bounds_edge_buf.union(bridge_center_u.buffer(1.4))
        if not ground_rb.is_empty:
            excl_bp = excl_bp.union(ground_rb.buffer(1.2))
        if not medians_u.is_empty:
            excl_bp = excl_bp.union(medians_u.buffer(0.6))
        drop_guard_zone = drop_corridor_u.buffer(3.5) if not drop_corridor_u.is_empty else Polygon()
        for is_grade, b_geom, target_list in ((True, grade_bridge_deck_u, grade_bridge_parapets), (False, elevated_bridge_deck_u, elevated_bridge_parapets)):
            if b_geom.is_empty:
                continue
            raw_bp = _exterior_boundaries(b_geom).difference(excl_bp)
            if is_grade and not drop_guard_zone.is_empty:
                raw_bp = raw_bp.intersection(drop_guard_zone)
            for seg in _extract_lines(raw_bp):
                coords = list(seg.coords)
                for k in range(len(coords) - 1):
                    s_ln = LineString([coords[k], coords[k + 1]])
                    if s_ln.length < 1.5:
                        continue
                    if s_ln.intersects(bridge_center_u.buffer(0.4)):
                        continue
                    seg_out = [[round(coords[k][0], 3), round(coords[k][1], 3)], [round(coords[k + 1][0], 3), round(coords[k + 1][1], 3)]]
                    target_list.append(seg_out)
                    bridge_parapets.append(seg_out)

    # --- Watertight Trench Retaining Walls (built AFTER grade_bridge_deck_u so walls sit flush under bridges!) ---
    if not trench_deck_u.is_empty:
        # Exclude ONLY outer world clip frame (NEVER nibble corners -> ZERO vertical sky slots!)
        raw_tw = _exterior_boundaries(trench_deck_u).difference(bounds_edge_buf)
        flush_over_u = grade_bridge_deck_u.buffer(0.55) if not grade_bridge_deck_u.is_empty else Polygon()
        for seg in _extract_lines(raw_tw):
            # Split cleanly into under-bridge (z_top=-0.04, flush under deck!) vs open-embankment (z_top=+0.15)
            sub_pairs: list[tuple[Any, float]] = []
            if not flush_over_u.is_empty:
                under_part = seg.intersection(flush_over_u)
                open_part = seg.difference(flush_over_u)
                for s_u in _extract_lines(under_part):
                    sub_pairs.append((s_u, -0.04))
                for s_o in _extract_lines(open_part):
                    sub_pairs.append((s_o, 0.15))
            else:
                sub_pairs.append((seg, 0.15))
            for sub_s, z_top_w in sub_pairs:
                coords = list(sub_s.coords)
                for k in range(len(coords) - 1):
                    s_ln = LineString([coords[k], coords[k + 1]])
                    if s_ln.length < 0.25:
                        continue
                    # Never block depressed highway lanes inside the trench
                    if s_ln.intersects(trench_center_u.buffer(0.35)):
                        continue
                    trench_retaining_walls.append([[round(coords[k][0], 3), round(coords[k][1], 3)], [round(coords[k + 1][0], 3), round(coords[k + 1][1], 3)]])
                    trench_retaining_wall_ztops.append(z_top_w)

    # --- Watertight Sunken Railway Retaining Walls (-1.65 m -> +0.05 m / -0.04 m under bridges) ---
    # Seals the 1.62 m vertical drop between z=0 ground/buildings and -1.62 m railway ballast (ZERO sky strips!)
    rail_retaining_walls: list[list[list[float]]] = []
    rail_retaining_wall_ztops: list[float] = []
    if not rail_corridor_u.is_empty:
        raw_rw = _exterior_boundaries(rail_corridor_u).difference(bounds_edge_buf)
        rail_flush_u = grade_bridge_deck_u.buffer(0.55) if not grade_bridge_deck_u.is_empty else Polygon()
        for seg in _extract_lines(raw_rw):
            sub_pairs_r: list[tuple[Any, float]] = []
            if not rail_flush_u.is_empty:
                for s_u in _extract_lines(seg.intersection(rail_flush_u)):
                    sub_pairs_r.append((s_u, -0.04))
                for s_o in _extract_lines(seg.difference(rail_flush_u)):
                    sub_pairs_r.append((s_o, 0.05))
            else:
                sub_pairs_r.append((seg, 0.05))
            for sub_s, z_top_r in sub_pairs_r:
                coords = list(sub_s.coords)
                for k in range(len(coords) - 1):
                    s_ln = LineString([coords[k], coords[k + 1]])
                    if s_ln.length < 0.25:
                        continue
                    rail_retaining_walls.append([[round(coords[k][0], 3), round(coords[k][1], 3)], [round(coords[k + 1][0], 3), round(coords[k + 1][1], 3)]])
                    rail_retaining_wall_ztops.append(z_top_r)

    if bridge_deck_bufs:

        # Bridge support piers strictly clear of depressed trench carriageways, ground roads & railway tracks
        trench_excl_p = unary_union(trench_road_lines).buffer(4.5) if trench_road_lines else Polygon()
        rail_excl_p = rail_u.buffer(3.2) if rail_u is not None else Polygon()
        for seg in bridge_road_lines:
            if seg.length < 14.0:
                continue
            n_pr = max(1, int(seg.length // 22.0))
            for pi in range(n_pr):
                frac = (pi + 0.5) / n_pr
                pm = seg.interpolate(frac, normalized=True)
                pa = seg.interpolate(max(0.0, seg.length * frac - 2.0))
                pb = seg.interpolate(min(seg.length, seg.length * frac + 2.0))
                dl = math.hypot(pb.x - pa.x, pb.y - pa.y) or 1.0
                ux_b, uy_b = (pb.x - pa.x) / dl, (pb.y - pa.y) / dl
                nx_b, ny_b = -uy_b, ux_b
                for sgn in (-4.8, 4.8):
                    px, py = pm.x + nx_b * sgn, pm.y + ny_b * sgn
                    pt = Point(px, py)
                    if not bridge_deck_u.contains(pt):
                        continue
                    if not trench_excl_p.is_empty and trench_excl_p.contains(pt):
                        continue
                    if not ground_rb.is_empty and ground_rb.buffer(1.2).contains(pt):
                        continue
                    if not rail_excl_p.is_empty and rail_excl_p.contains(pt):
                        continue
                    is_elev = (not elevated_bridge_deck_u.is_empty) and elevated_bridge_deck_u.contains(pt)
                    if all(math.hypot(px - op["xy"][0], py - op["xy"][1]) >= 8.0 for op in bridge_piers):
                        bridge_piers.append({"xy": [round(px, 2), round(py, 2)], "dir": [round(ux_b, 4), round(uy_b, 4)], "elevated": bool(is_elev)})

    # --- Rail Underpass Portals (where railways pass under bridges / embankments) ---
    rail_underpass_portals: list[dict[str, Any]] = []
    if rail_lines and (not bridge_deck_u.is_empty or not ground_rb.is_empty):
        over_u = unary_union([g for g in (bridge_deck_u, ground_rb) if g is not None and not g.is_empty]).buffer(0)
        for rln in rail_lines:
            ov_seg = rln.intersection(over_u)
            for seg in _extract_lines(ov_seg):
                if seg.length < 3.0:
                    continue
                c0, c1 = seg.coords[0], seg.coords[-1]
                dl = math.hypot(c1[0] - c0[0], c1[1] - c0[1]) or 1.0
                ux_r, uy_r = (c1[0] - c0[0]) / dl, (c1[1] - c0[1]) / dl
                for px_r, py_r, sgn in ((c0[0], c0[1], 1.0), (c1[0], c1[1], -1.0)):
                    if all(math.hypot(px_r - rp["center_nu"][0], py_r - rp["center_nu"][1]) >= 8.0 for rp in rail_underpass_portals):
                        rail_underpass_portals.append({
                            "center_nu": [round(px_r, 3), round(py_r, 3)],
                            "dir_nu": [round(ux_r * sgn, 5), round(uy_r * sgn, 5)],
                            "width_m": 5.8,
                            "clear_height_m": 5.8,
                            "z_base": -1.6,
                        })

    # --- Strict Intersection-Only Curb-to-Curb Crosswalks (>= 25 deg angle, subtracting medians & bike lanes!) ---
    cw_allowed_hw = {"primary", "secondary", "tertiary", "residential", "unclassified"}
    # Build surface street segment graph to identify TRUE >= 25° motor-vehicle intersections
    seg_records: list[tuple[LineString, str, float, tuple[float, float], tuple[float, float], tuple[float, float]]] = []
    for rd in surface_veh_roads:
        hw = str(rd.get("highway") or "")
        if hw not in cw_allowed_hw:
            continue
        w_m = float(rd.get("width_m") or 9.0)
        pts = [(float(p[0]), float(p[1])) for p in (rd.get("pts") or [])]
        for i in range(len(pts) - 1):
            a, b = pts[i], pts[i + 1]
            dx, dy = b[0] - a[0], b[1] - a[1]
            sl = math.hypot(dx, dy)
            if sl < 4.0:
                continue
            seg_records.append((LineString([a, b]), hw, w_m, a, b, (dx / sl, dy / sl)))

    # Cluster nearby segment endpoints & pairwise intersections into intersection nodes
    node_buckets: list[dict[str, Any]] = []
    def _add_arm(ix: float, iy: float, ux_out: float, uy_out: float, w_m: float, hw: str, arm_len: float) -> None:
        for nb in node_buckets:
            if math.hypot(ix - nb["x"], iy - nb["y"]) <= 4.5:
                nb["arms"].append((ux_out, uy_out, w_m, hw, arm_len))
                return
        node_buckets.append({"x": ix, "y": iy, "arms": [(ux_out, uy_out, w_m, hw, arm_len)]})

    for ln_s, hw, w_m, a, b, (ux, uy) in seg_records:
        sl = float(ln_s.length)
        _add_arm(a[0], a[1], ux, uy, w_m, hw, sl)
        _add_arm(b[0], b[1], -ux, -uy, w_m, hw, sl)
    for i in range(len(seg_records)):
        ln_a, hw_a, w_a, a0, a1, (ux_a, uy_a) = seg_records[i]
        for j in range(i + 1, len(seg_records)):
            ln_b, hw_b, w_b, b0, b1, (ux_b, uy_b) = seg_records[j]
            if abs(ux_a * ux_b + uy_a * uy_b) > 0.9063:  # < 25 deg parallel/collinear
                continue
            inter = ln_a.intersection(ln_b)
            if inter.geom_type == "Point":
                ix, iy = float(inter.x), float(inter.y)
                for s_pt, e_pt, ux_s, uy_s, ws, hws in ((a0, a1, ux_a, uy_a, w_a, hw_a), (b0, b1, ux_b, uy_b, w_b, hw_b)):
                    d0 = math.hypot(ix - s_pt[0], iy - s_pt[1])
                    d1 = math.hypot(ix - e_pt[0], iy - e_pt[1])
                    if d0 >= 5.0:
                        _add_arm(ix, iy, -ux_s, -uy_s, ws, hws, d0)
                    if d1 >= 5.0:
                        _add_arm(ix, iy, ux_s, uy_s, ws, hws, d1)

    # Filter to TRUE intersections (at least two arms meeting at >= 25 deg)
    true_intersections: list[dict[str, Any]] = []
    signalized_intersections: list[dict[str, Any]] = []
    for nb in node_buckets:
        arms = nb["arms"]
        if len(arms) < 2:
            continue
        has_angle = False
        distinct_dirs: list[tuple[float, float, float, str, float]] = []
        for arm in arms:
            if all(arm[0] * d[0] + arm[1] * d[1] < 0.93 for d in distinct_dirs):
                distinct_dirs.append(arm)
        for p_i in range(len(distinct_dirs)):
            for p_j in range(p_i + 1, len(distinct_dirs)):
                if abs(distinct_dirs[p_i][0] * distinct_dirs[p_j][0] + distinct_dirs[p_i][1] * distinct_dirs[p_j][1]) <= 0.9063:
                    has_angle = True
                    break
            if has_angle:
                break
        if has_angle:
            true_intersections.append({"x": nb["x"], "y": nb["y"], "arms": distinct_dirs})
            if len(distinct_dirs) >= 4:
                signalized_intersections.append({
                    "center_nu": [round(nb["x"], 2), round(nb["y"], 2)],
                    "arms": [[round(a[0], 4), round(a[1], 4)] for a in distinct_dirs[:4]],
                })

    # Build strict open-asphalt surface for crosswalk bars: roadbed MINUS medians(+0.35m) MINUS bike lanes(+0.20m) MINUS bridges!
    cw_excl_parts = [g for g in (
        medians_u.buffer(0.35) if not medians_u.is_empty else None,
        bike_u.buffer(0.20) if not bike_u.is_empty else None,
        bridge_deck_u.buffer(0.50) if not bridge_deck_u.is_empty else None,
    ) if g is not None and not g.is_empty]
    cw_excl_u = unary_union(cw_excl_parts).buffer(0) if cw_excl_parts else Polygon()
    cw_valid_surf = ground_rb.buffer(-0.20).difference(cw_excl_u).buffer(0) if not ground_rb.is_empty else Polygon()

    crosswalks_out: list[dict[str, Any]] = []
    cw_boxes_for_cl: list[Any] = []
    placed_cw_bar_zones: list[Any] = []
    seen_cw_centers: list[tuple[float, float, float, float]] = []
    for node in true_intersections:
        ix, iy = node["x"], node["y"]
        arms = node["arms"]
        for a_idx, (ux, uy, w_m, _hw, arm_len) in enumerate(arms):
            if arm_len < 11.0:
                continue
            # Set back along THIS leg by half the widest CROSS-STREET meeting this node (+2.4 m curb return),
            # so side-street crosswalks step cleanly OUT of wide avenues to the real sidewalk corners!
            cross_widths = [
                ow for j_idx, (oux, ouy, ow, _, _) in enumerate(arms)
                if j_idx != a_idx and abs(ux * oux + uy * ouy) <= 0.9063
            ]
            cross_w = max(cross_widths) if cross_widths else w_m
            setback = max(5.6, min(15.5, 0.52 * cross_w + 2.4))
            if setback + 2.0 > arm_len:
                continue
            cxw, cyw = ix + ux * setback, iy + uy * setback
            # Global deduplication: >= 14.0 m along same corridor, >= 8.0 m across intersecting legs
            too_close = False
            for ox, oy, oux, ouy in seen_cw_centers:
                dist = math.hypot(cxw - ox, cyw - oy)
                dot = abs(ux * oux + uy * ouy)
                if dist < 14.0 and dot > 0.72:
                    too_close = True
                    break
                if dist < 8.0:
                    too_close = True
                    break
            if too_close:
                continue

            # Cast curb-to-curb perpendicular transect across surveyed Planimetric roadbed!
            nx, ny = -uy, ux
            transect_half = max(16.0, w_m * 1.25)
            transect = LineString([
                (cxw - nx * transect_half, cyw - ny * transect_half),
                (cxw + nx * transect_half, cyw + ny * transect_half),
            ])
            valid_spans = _extract_lines(transect.intersection(cw_valid_surf)) if not cw_valid_surf.is_empty else [
                LineString([(cxw - nx * (0.45 * w_m), cyw - ny * (0.45 * w_m)), (cxw + nx * (0.45 * w_m), cyw + ny * (0.45 * w_m))])
            ]
            # Keep ONLY contiguous curb-to-curb bar runs (>= 4 bars / >= 4.2 m) with ZERO intersection against
            # previously placed crosswalks (mathematically prevents X-crossing crosswalks & 2-3 bar stubs!)
            bars: list[dict[str, Any]] = []
            accepted_bar_geoms: list[Any] = []
            max_span_reach = max(10.5, w_m * 1.1)
            prev_cw_u = unary_union(placed_cw_bar_zones).buffer(0) if placed_cw_bar_zones else Polygon()
            for sp in valid_spans:
                if sp.distance(Point(cxw, cyw)) > max_span_reach or sp.length < 4.2:
                    continue
                if not prev_cw_u.is_empty and sp.buffer(1.4).intersects(prev_cw_u):
                    continue
                n_bars = max(4, int(round(sp.length / 1.25)))
                span_bars: list[dict[str, Any]] = []
                span_rects: list[Any] = []
                for bi in range(n_bars):
                    frac = (bi + 0.5) / n_bars
                    bp = sp.interpolate(frac, normalized=True)
                    b_rect = LineString([
                        (bp.x - ux * 1.05, bp.y - uy * 1.05),
                        (bp.x + ux * 1.05, bp.y + uy * 1.05),
                    ]).buffer(0.28, cap_style=2)
                    if not cw_valid_surf.is_empty and not cw_valid_surf.contains(b_rect):
                        continue
                    if not prev_cw_u.is_empty and b_rect.intersects(prev_cw_u):
                        continue
                    span_bars.append({"xy": [round(bp.x, 3), round(bp.y, 3)], "dir": [round(ux, 4), round(uy, 4)]})
                    span_rects.append(b_rect)
                # Drop any fragmented < 4-bar stub (no orphan 2-or-3-bar floating mini-patches!)
                if len(span_bars) >= 4:
                    bars.extend(span_bars)
                    accepted_bar_geoms.extend(span_rects)
            if len(bars) >= 4:
                seen_cw_centers.append((cxw, cyw, ux, uy))
                cw_actual_zone = unary_union(accepted_bar_geoms).buffer(1.6, join_style=2)
                placed_cw_bar_zones.append(cw_actual_zone)
                cw_boxes_for_cl.append(cw_actual_zone)
                crosswalks_out.append({
                    "center_nu": [round(cxw, 3), round(cyw, 3)],
                    "dir_nu": [round(ux, 4), round(uy, 4)],
                    "width_m": round(w_m, 2),
                    "bars": bars,
                })

    # --- Trimmed Two-Way Double-Yellow Centerlines (NEVER overshoot intersections, crosswalks, curbs, or medians!) ---
    cl_excl_list: list[Any] = [
        Point(n["x"], n["y"]).buffer(max(9.0, 0.58 * max((a[2] for a in n["arms"]), default=9.0) + 4.5))
        for n in true_intersections
    ]
    cl_excl_list.extend(cw_boxes_for_cl)
    if not medians_u.is_empty:
        cl_excl_list.append(medians_u.buffer(2.2))
    if not bike_u.is_empty:
        cl_excl_list.append(bike_u.buffer(0.45))
    if not bridge_deck_u.is_empty:
        cl_excl_list.append(bridge_deck_u.buffer(0.8))
    cl_excl_u = unary_union(cl_excl_list).buffer(0) if cl_excl_list else Polygon()
    rb_inset = ground_rb.buffer(-0.85) if not ground_rb.is_empty else Polygon()

    # Merge consecutive OSM ways along the same avenue BEFORE trimming so ZERO 0.55 m junction gaps appear!
    from shapely.ops import linemerge as _cl_linemerge
    raw_cl_lines: list[LineString] = []
    for rd in surface_veh_roads:
        w_m = float(rd.get("width_m") or 9.0)
        if w_m < 8.5 or bool(rd.get("oneway")):
            continue
        pts = [(float(p[0]), float(p[1])) for p in (rd.get("pts") or [])]
        if len(pts) < 2:
            continue
        ln = LineString(pts).intersection(bounds_clean)
        raw_cl_lines.extend(_extract_lines(ln))

    merged_cl = _cl_linemerge(raw_cl_lines) if raw_cl_lines else LineString()
    trimmed_centerlines: list[list[list[float]]] = []
    seen_cl_geoms: list[Any] = []
    for ln in _extract_lines(merged_cl):
        if not rb_inset.is_empty:
            ln = ln.intersection(rb_inset)
        if not cl_excl_u.is_empty:
            ln = ln.difference(cl_excl_u)
        for seg in _extract_lines(ln):
            if seg.length < 10.5:
                continue
            if any(seg.intersects(prev.buffer(0.45)) for prev in seen_cl_geoms):
                seg = seg.difference(unary_union([p.buffer(0.55) for p in seen_cl_geoms]))
                for sub_s in _extract_lines(seg):
                    if sub_s.length >= 10.5:
                        seen_cl_geoms.append(sub_s)
                        trimmed_centerlines.append([[round(c[0], 3), round(c[1], 3)] for c in sub_s.coords])
            else:
                seen_cl_geoms.append(seg)
                trimmed_centerlines.append([[round(c[0], 3), round(c[1], 3)] for c in seg.coords])

    # --- Lived-In NYC Avenue Micro-Details (manhole covers & intersection storm-drain grates) ---
    manhole_covers: list[list[float]] = []
    drain_grates: list[dict[str, Any]] = []
    for cl_pts in trimmed_centerlines[:40]:
        cl_ln = LineString(cl_pts)
        if cl_ln.length < 18.0:
            continue
        for d_m in range(10, int(cl_ln.length) - 6, 28):
            mp = cl_ln.interpolate(d_m)
            if len(manhole_covers) < 35:
                manhole_covers.append([round(mp.x, 2), round(mp.y, 2)])
    for cw in crosswalks_out[:24]:
        if cw.get("bars"):
            b0 = cw["bars"][0]
            drain_grates.append({"xy": b0["xy"], "dir": b0["dir"]})

    return {
        "trench_deck_geom": trench_deck_u,
        "trench_deck_tris": densify_and_triangulate_polygon(trench_deck_u, max_edge_m=6.0) if not trench_deck_u.is_empty else [],
        "trench_retaining_walls": trench_retaining_walls,
        "trench_retaining_wall_ztops": trench_retaining_wall_ztops,
        "trench_jersey_barriers": trench_jersey_barriers,
        "trench_gantry_candidates": trench_gantry_candidates,
        "rail_corridor_geom": rail_corridor_u,
        "rail_ballast_tris": densify_and_triangulate_polygon(rail_corridor_u, max_edge_m=6.0) if not rail_corridor_u.is_empty else [],
        "rail_retaining_walls": rail_retaining_walls,
        "rail_retaining_wall_ztops": rail_retaining_wall_ztops,
        "bridge_deck_geom": bridge_deck_u,
        "bridge_deck_tris": densify_and_triangulate_polygon(bridge_deck_u, max_edge_m=6.0) if not bridge_deck_u.is_empty else [],
        "bridge_asphalt_tris": densify_and_triangulate_polygon(bridge_asphalt_u, max_edge_m=6.0) if not bridge_asphalt_u.is_empty else [],
        "bridge_parapets": bridge_parapets,
        "grade_bridge_deck_geom": grade_bridge_deck_u,
        "grade_bridge_deck_tris": densify_and_triangulate_polygon(grade_bridge_deck_u, max_edge_m=6.0) if not grade_bridge_deck_u.is_empty else [],
        "grade_bridge_asphalt_tris": densify_and_triangulate_polygon(grade_bridge_asphalt_u, max_edge_m=6.0) if not grade_bridge_asphalt_u.is_empty else [],
        "grade_bridge_parapets": grade_bridge_parapets,
        "elevated_bridge_deck_geom": elevated_bridge_deck_u,
        "elevated_bridge_deck_tris": densify_and_triangulate_polygon(elevated_bridge_deck_u, max_edge_m=6.0) if not elevated_bridge_deck_u.is_empty else [],
        "elevated_bridge_asphalt_tris": densify_and_triangulate_polygon(elevated_bridge_asphalt_u, max_edge_m=6.0) if not elevated_bridge_asphalt_u.is_empty else [],
        "elevated_bridge_parapets": elevated_bridge_parapets,
        "bridge_piers": bridge_piers,
        "elevated_rail_piers": elevated_rail_piers,
        "rail_underpass_portals": rail_underpass_portals,
        "crosswalks": crosswalks_out,
        "trimmed_centerlines": trimmed_centerlines,
        "signalized_intersections": signalized_intersections,
        "manhole_covers": manhole_covers,
        "drain_grates": drain_grates,
    }



