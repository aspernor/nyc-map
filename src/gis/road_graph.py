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
    return graph_from_records(streets, base, ground, terrain.height_m)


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
