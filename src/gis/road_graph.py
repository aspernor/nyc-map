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

from shapely.geometry import LineString, MultiLineString, Point, Polygon  # noqa: E402
from shapely.ops import unary_union  # noqa: E402
from shapely.strtree import STRtree  # noqa: E402

from src.gis.infrastructure_slicer import _BRIDGE, _LOW, _XWAY  # noqa: E402
from src.gis.slice_exporter import TerrainGrid  # noqa: E402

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
