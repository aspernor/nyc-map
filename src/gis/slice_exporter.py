"""Layer 1 city-agnostic block slicer + HD/LOD/SLOD Master IR exporter.

Selects the ``k`` tiles nearest a centre point, gathers buildings and landmark
parts per 140 m rotated block cell, and writes block-local glTF (.glb) meshes
via ``master_ir.glb_exporter.export_block_glb``. Every mesh is centred at
(0, 0, 0) with its true world position stored in ``world_origin`` so float32
precision stays at millimetre level.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
from pathlib import Path
from typing import Any

from shapely.geometry import LineString, Point, Polygon
from shapely.strtree import STRtree

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "pipeline" / "scripts"))
from common import PITCH, from_uv, to_uv  # noqa: E402

from src.gis.infrastructure_slicer import build_infrastructure, infrastructure_for_tile  # noqa: E402
from src.master_ir.glb_exporter import export_block_glb  # noqa: E402

HALF = PITCH / 2.0                 # 70 m half-cell
SOCKET_INSET = 58.0                # sidewalk perimeter inset from block centre
# Every building goes into the LOD and SLOD models as a simple box (~10 triangles each). They used to
# keep only buildings >= 12 m (LOD) and >= 28 m (SLOD), which dropped 71.5% / 97.8% of the city past
# 180 m / 550 m and left most clusters' SLOD a flat rectangle.
LOD_MIN_HEIGHT = 0.0
SLOD_MIN_HEIGHT = 0.0
# Terrain-following ground grids (cells per 140 m block side). The LOD and SLOD lattices are subsets
# of the HD one, so all three agree where they meet.
HD_GROUND_N = 28                   # 5 m
LOD_GROUND_N = 7                   # 20 m
SLOD_GROUND_N = 2                  # 70 m
ZONE_RADIUS_M = 600.0
DEFAULT_PALETTE = "northeast_brick_limestone_glass"
DEFAULT_OUT = Path(r"D:\nyc-map-build\master_ir\nyc_midtown_3x3")
DEFAULT_PBR_DIR = Path(r"D:\nyc-map-build\master_ir\textures") / DEFAULT_PALETTE
_CORNERS = [(-1, -1), (1, -1), (1, 1), (-1, 1)]
_GRASS_LAND_COVER = frozenset({1, 2, 3, 5, 6})  # park, wood, cemetery, beach, lawn
_CLEAR_FACADE_REFERENCE_STATUSES = frozenset({"cleared", "open", "commissioned"})


class RoadSurfaceIndex:
    """Fast source-backed road-surface lookup for emitted ground cells.

    ``city-streets.json`` contains source road centre lines as
    ``[width_m, x1, y1, ...]``. Buffering them once per slice gives the
    generator a real road footprint instead of painting every unclassified
    square metre of a tile as asphalt.
    """

    def __init__(self, streets: list[list[float]]):
        surfaces = []
        for rec in streets:
            if len(rec) < 5:
                continue
            try:
                width = float(rec[0])
                points = [(float(rec[idx]), float(rec[idx + 1])) for idx in range(1, len(rec) - 1, 2)]
            except (TypeError, ValueError):
                continue
            if width <= 0.0 or len(points) < 2:
                continue
            line = LineString(points)
            if not line.is_empty and line.length > 0.01:
                surfaces.append(line.buffer(width * 0.5))
        self._tree = STRtree(surfaces) if surfaces else None

    @classmethod
    def from_path(cls, streets_path: Path) -> "RoadSurfaceIndex":
        try:
            rows = json.loads(streets_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            rows = []
        return cls(rows if isinstance(rows, list) else [])

    @classmethod
    def from_local_features(cls, roads: list[dict[str, Any]], origin_xy: tuple[float, float]) -> "RoadSurfaceIndex":
        """Build a source-road index from tile-local official centreline records."""
        surfaces = []
        ox, oy = origin_xy
        for road in roads:
            try:
                points = [(ox + float(x), oy + float(y)) for x, y in road.get("coords", [])]
                width = float(road.get("width_m", 0.0))
            except (TypeError, ValueError):
                continue
            if len(points) >= 2 and width > 0.0:
                surfaces.append(LineString(points).buffer(width * 0.5))
        result = cls([])
        result._tree = STRtree(surfaces) if surfaces else None
        return result

    def contains(self, x: float, y: float) -> bool:
        return self._tree is not None and len(self._tree.query(Point(x, y), predicate="intersects")) > 0


class SourcePolygonIndex:
    """Source-polygon surface lookup in the target's world coordinates.

    A contiguous scope's game anchor is intentionally independent of its
    geographic source location.  This index translates a tile-local official
    polygon exactly once, so water classification can never fall back to the
    unrelated legacy preview terrain.
    """

    def __init__(self, polygons: list[Polygon] | None = None):
        valid = [poly for poly in (polygons or []) if not poly.is_empty and poly.area >= 0.01]
        self._tree = STRtree(valid) if valid else None

    @property
    def has_surfaces(self) -> bool:
        """Whether this index contains any source geometry.

        An empty but explicitly constructed index is meaningful for an inland
        or roadless source tile.  Callers use this to decide whether a
        centreline-width fallback is necessary at a scope boundary.
        """
        return self._tree is not None

    @classmethod
    def from_local_features(
        cls, features: list[dict[str, Any]], origin_xy: tuple[float, float],
    ) -> "SourcePolygonIndex":
        ox, oy = origin_xy
        polygons: list[Polygon] = []
        for feature in features:
            try:
                outer = [(ox + float(x), oy + float(y)) for x, y in feature.get("outer", [])]
                holes = [
                    [(ox + float(x), oy + float(y)) for x, y in ring]
                    for ring in feature.get("holes", [])
                ]
            except (AttributeError, TypeError, ValueError):
                continue
            if len(outer) < 3:
                continue
            polygon = Polygon(outer, holes)
            if not polygon.is_valid:
                polygon = polygon.buffer(0)
            if isinstance(polygon, Polygon):
                polygons.append(polygon)
        return cls(polygons)

    def contains(self, x: float, y: float) -> bool:
        return self._tree is not None and len(self._tree.query(Point(x, y), predicate="intersects")) > 0


# --------------------------------------------------------------------------- terrain
class TerrainGrid:
    """Bilinear sampler matching ``gridH`` in preview/index.html (h is tenths of metres)."""

    def __init__(self, rec: dict[str, Any]):
        self.x0, self.y0, self.step = rec["x0"], rec["y0"], rec["step"]
        self.nx, self.ny, self.h = rec["nx"], rec["ny"], rec["h"]
        # ``city_terrain.py`` records a source land-cover class at every grid
        # point.  Class 4 is real water; retaining it through Master IR keeps
        # rivers/harbours from being emitted as asphalt.
        self.land_cover = [int(v) for v in rec.get("lc", [])]
        self.k = 0.1

    def height_m(self, x: float, y: float) -> float:
        fi, fj = (x - self.x0) / self.step, (y - self.y0) / self.step
        if fi < 0 or fj < 0 or fi > self.nx - 1.001 or fj > self.ny - 1.001:
            return 0.0
        i, j = int(fi), int(fj)
        fx, fy, n, h = fi - i, fj - j, self.nx, self.h
        v = (h[j * n + i] * (1 - fx) * (1 - fy) + h[j * n + i + 1] * fx * (1 - fy)
             + h[(j + 1) * n + i] * (1 - fx) * fy + h[(j + 1) * n + i + 1] * fx * fy)
        return v * self.k

    def land_cover_at(self, x: float, y: float) -> int:
        """Return nearest source land-cover class (4 means open water).

        Land cover is intentionally sampled, not interpolated: a shoreline is
        a categorical boundary.  A source grid without ``lc`` remains dry
        land, which preserves backwards compatibility for synthetic fixtures.
        """
        if len(self.land_cover) != self.nx * self.ny:
            return 0
        i = round((x - self.x0) / self.step)
        j = round((y - self.y0) / self.step)
        if i < 0 or j < 0 or i >= self.nx or j >= self.ny:
            return 0
        return self.land_cover[j * self.nx + i]


# --------------------------------------------------------------------------- geometry
def _pairs(flat: list[float]) -> list[tuple[float, float]]:
    return [(flat[i], flat[i + 1]) for i in range(0, len(flat) - 1, 2)]


def _centroid(pts: list[tuple[float, float]]) -> tuple[float, float]:
    return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)


def _oriented_box(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """4-vertex bounding box aligned to the city street grid (UV frame)."""
    uv = [to_uv(x, y) for x, y in pts]
    u0, u1 = min(p[0] for p in uv), max(p[0] for p in uv)
    v0, v1 = min(p[1] for p in uv), max(p[1] for p in uv)
    if u1 - u0 < 0.5:
        u0, u1 = u0 - 0.25, u1 + 0.25
    if v1 - v0 < 0.5:
        v0, v1 = v0 - 0.25, v1 + 0.25
    return [from_uv(u0, v0), from_uv(u1, v0), from_uv(u1, v1), from_uv(u0, v1)]


def _pad_corners(cu: float, cv: float) -> list[tuple[float, float]]:
    return [from_uv(cu + a * HALF, cv + b * HALF) for a, b in _CORNERS]


def _ground_grid(cu: float, cv: float, origin: list[float], ground: Any, n: int,
                 road_surfaces: RoadSurfaceIndex | None = None,
                 water_surfaces: SourcePolygonIndex | None = None,
                 *, source_surface_mode: bool = False) -> dict[str, Any]:
    """The block's ground as an ``n x n`` grid following the city ground field (local to ``origin``).

    Every block samples the same field on the same 140 m lattice, so neighbours share their edge
    heights exactly: no steps and no cracks between blocks.
    """
    zs = []
    for b in range(n + 1):
        for a in range(n + 1):
            x, y = from_uv(cu - HALF + 2 * HALF * a / n, cv - HALF + 2 * HALF * b / n)
            zs.append(round(ground.height_m(x, y) - origin[2], 3))
    terrain = getattr(ground, "terrain", ground)
    land_cover_at = getattr(terrain, "land_cover_at", None)
    surface = []
    for b in range(n):
        for a in range(n):
            # A categorical sample at the centre of each emitted ground cell
            # yields a shore aligned to the source terrain grid, without
            # inventing water where no source calls for it.
            x, y = from_uv(cu - HALF + 2 * HALF * (a + 0.5) / n,
                           cv - HALF + 2 * HALF * (b + 0.5) / n)
            land_cover = land_cover_at(x, y) if callable(land_cover_at) else 0
            # For a contiguous scope this is the only acceptable water test:
            # the official hydrography polygon, transformed from the same
            # source window as roads/buildings.  ``water_surfaces`` may be an
            # intentionally empty index for an inland tile.
            if water_surfaces is not None and water_surfaces.contains(x, y):
                surface.append("water")
            elif not source_surface_mode and land_cover == 4:
                # Do not invent a road across source water; bridges are emitted
                # separately by the infrastructure slicer.
                surface.append("water")
            elif road_surfaces is None:
                # Synthetic/legacy export retains its former all-asphalt base.
                surface.append("asphalt")
            elif road_surfaces.contains(x, y):
                surface.append("asphalt")
            elif source_surface_mode:
                # Exact sidewalks/lots/courts are draped from their source
                # polygons above this neutral underlying land.  Do not borrow
                # a park/asphalt class from the compressed preview city.
                surface.append("grass")
            elif land_cover in _GRASS_LAND_COVER:
                surface.append("grass")
            elif land_cover == 7:
                surface.append("concrete")
            elif land_cover == 8:
                surface.append("asphalt")
            else:
                # Non-road ground inside a real tile is a yard/open parcel,
                # not an invented 140 m asphalt slab. Planimetric sidewalks,
                # lots and building footprints layer over this base precisely.
                surface.append("grass")
    result = {
        "footprint_xy": [[round(x - origin[0], 3), round(y - origin[1], 3)] for x, y in _pad_corners(cu, cv)],
        "z": 0.0,
        "grid": {"n": n, "z": zs, "surface": surface},
        "uv_origin": [origin[0], origin[1]],
    }
    if source_surface_mode:
        # The grid is still the authoritative elevation sampler for source
        # polygons, collision and curbs.  It must not be rendered, though:
        # painting its unclassified cells as grass beneath exact pavement made
        # real sidewalks/courts look like stacked slabs on a lawn.  Accepted
        # fidelity tiles draw only their canonical source polygons instead.
        result["render_surface"] = False
    return result


def _seated(pts: list[tuple[float, float]], top_ref: float, height: float, ground: Any) -> tuple[float, float]:
    """Base and height for a building on sloped ground: the base goes down to the lowest ground under its
    footprint (a foundation, so no side floats) and the roof stays ``height`` above the ground at its centre."""
    lowest = min([ground.height_m(x, y) for x, y in pts] + [top_ref])
    return lowest, height + (top_ref - lowest)


def _gather_buildings(tile_uv: tuple[float, float], buildings: list[list[float]],
                      base: list[dict[str, Any]], terrain: Any) -> list[dict[str, Any]]:
    """Absolute-coordinate building records inside one 140 m UV cell (``terrain``: any ``height_m``)."""
    cu, cv = tile_uv
    out: list[dict[str, Any]] = []
    for rec in buildings:
        pts = _pairs(rec[2:])
        if len(pts) < 3:
            continue
        u, v = to_uv(*_centroid(pts))
        if abs(u - cu) <= HALF and abs(v - cv) <= HALF:
            base_z, height = _seated(pts, terrain.height_m(*_centroid(pts)), float(rec[0]), terrain)
            out.append({"pts": pts, "height": height, "btype": str(rec[1]), "base_z": base_z})
    for r in base:
        if r.get("k") != "lm":
            continue
        parts = r.get("parts") or [{"h": r["h"], "mh": 0, "o": r["o"]}]
        terrain_z = terrain.height_m(r["x"], r["y"])
        btype = "glass" if r.get("style") == "glass" else "concrete"
        for p in parts:
            pts = _pairs(p["o"])
            if len(pts) < 3:
                continue
            u, v = to_uv(*_centroid(pts))
            mh = float(p.get("mh", 0) or 0)
            height = float(p["h"]) - mh
            if abs(u - cu) <= HALF and abs(v - cv) <= HALF and height > 0:
                if mh > 0:
                    base_z = terrain_z + mh
                else:
                    base_z, height = _seated(pts, terrain_z, height, terrain)
                out.append({"pts": pts, "height": height, "btype": btype, "base_z": base_z})
    return out


def _gather_real_feature_buildings(tile_uv: tuple[float, float], feature: dict[str, Any] | None,
                                  base: list[dict[str, Any]], terrain: Any,
                                  tile_origin_xy: tuple[float, float]) -> list[dict[str, Any]]:
    """Return only source-backed buildings for a real-data tile.

    A missing (or deliberately empty) DoITT feature list is meaningful: parks,
    plazas, water edges and vacant parcels legitimately contain no building.
    Replacing it with the legacy synthetic building list makes those places
    look occupied and prevents visual QA from detecting the missing source
    coverage.  Landmark records are retained where their own ``city-base``
    footprint is explicitly available; ordinary buildings come solely from the
    real feature index.
    """
    lm_blds = _gather_buildings(tile_uv, [], base, terrain)
    if not feature:
        return lm_blds

    from shapely.geometry import Polygon as _ShPoly

    lm_polys = [_ShPoly(b["pts"]).buffer(1.5) for b in lm_blds if len(b.get("pts", [])) >= 3]
    out = list(lm_blds)
    tile_x, tile_y = tile_origin_xy
    for rb in feature.get("buildings") or []:
        parts = rb.get("parts") or []
        outer_area = _ShPoly(rb["pts"]).area if len(rb.get("pts", [])) >= 3 else 0.0
        parts_area = sum(_ShPoly(p["pts"]).area for p in parts if len(p.get("pts", [])) >= 3)
        sub_items = parts if (len(parts) >= 2 and parts_area >= 0.65 * outer_area) else [rb]
        for item in sub_items:
            # The feature index deliberately stores compact tile-local
            # coordinates; Master IR building meshes are world-space here.
            abs_pts = [(tile_x + float(px), tile_y + float(py)) for px, py in item.get("pts", [])]
            if len(abs_pts) < 3:
                continue
            poly_g = _ShPoly(abs_pts)
            if lm_polys and any(lp.intersects(poly_g) for lp in lm_polys):
                continue
            top_ref = terrain.height_m(*_centroid(abs_pts))
            bz, bh = _seated(abs_pts, top_ref, float(item["height"]), terrain)
            out.append({
                "pts": abs_pts,
                "height": bh,
                "btype": str(item["btype"]),
                "base_z": bz,
                "has_parts": item is not rb,
                "source_id": item.get("source_id"),
                "facade_recipe": item.get("facade_recipe"),
            })
    return out


def _load_citygml_massing(path: Path | str | None) -> dict[str, dict[str, Any]]:
    """Load an optional compact, scope-only CityGML-derived massing index."""
    if path is None:
        return {}
    source = Path(path)
    if not source.is_file():
        return {}
    try:
        payload = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    records = payload.get("massing_records") if isinstance(payload, dict) else None
    if not isinstance(records, dict):
        return {}
    return {str(key): value for key, value in records.items() if isinstance(value, dict)}


def _load_cleared_facade_sources(path: Path | str | None) -> set[str]:
    """Return only building IDs with lawful facade-reference clearance.

    Footprints, height and CityGML roofs are authoritative physical geometry.
    They are not evidence for a building's window rhythm, stoop, storefront,
    or ornament.  This gate prevents the old generic ``facade_recipe`` from
    being emitted until an explicit metadata-only reference record authorizes
    the design work for that individual source building.
    """
    if path is None or not Path(path).is_file():
        return set()
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return set()
    rows = payload.get("buildings") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        return set()
    cleared: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        source_id = str(row.get("source_id") or "").strip()
        status = str(row.get("rights_status") or "").strip().lower()
        coverage = str(row.get("coverage") or "").strip().lower()
        if source_id and status in _CLEAR_FACADE_REFERENCE_STATUSES and coverage in {"street_level", "facade", "scan"}:
            cleared.add(source_id)
    return cleared


def _gate_source_facade_details(buildings: list[dict[str, Any]], cleared_source_ids: set[str]) -> int:
    """Mark real-source buildings that may receive bespoke facade geometry.

    The function removes classification-only recipes for unreferenced source
    buildings.  Their exact shell and CityGML roof remain in the Master IR;
    only invented visual decoration is withheld.
    """
    allowed = 0
    for building in buildings:
        source_id = str(building.get("source_id") or "").strip()
        is_allowed = bool(source_id and source_id in cleared_source_ids)
        building["facade_details_allowed"] = is_allowed
        if not is_allowed:
            building.pop("facade_recipe", None)
        else:
            allowed += 1
    return allowed


def _local_building(b: dict[str, Any], origin: list[float], simplify: bool) -> dict[str, Any]:
    infra = bool(b.get("infra_kind"))
    pts = _oriented_box(b["pts"]) if simplify and not infra else b["pts"]  # decks are rotated: keep exact
    out = {
        "footprint_xy": [[round(x - origin[0], 3), round(y - origin[1], 3)] for x, y in pts],
        "base_z": round(b["base_z"] - origin[2], 3),
        "height": round(b["height"], 3),
        "btype": b["btype"],
    }
    if infra:
        out["infra"] = True
    if b.get("source_id"):
        out["source_id"] = str(b["source_id"])
    if isinstance(b.get("facade_recipe"), dict):
        out["facade_recipe"] = b["facade_recipe"]
    # Full CityGML roof faces are HD-only.  LOD/SLOD intentionally retain the
    # exact footprint/height but omit detailed roof facets to preserve their
    # streaming budgets.
    if not simplify and isinstance(b.get("citygml_massing"), dict):
        out["citygml_massing"] = b["citygml_massing"]
    return out


def _ground_tris(ground_quad: Any) -> int:
    patches = ground_quad if isinstance(ground_quad, list) else [ground_quad]
    total = 0
    for g in patches:
        if isinstance(g, dict) and g.get("grid"):
            total += 2 * int(g["grid"]["n"]) ** 2
        elif g is not None:
            total += 4  # flat pad, generous
    return total


def _fit_budget(spec: dict[str, Any], max_tris: int) -> int:
    """Drop the lowest buildings until the spec fits; returns number dropped."""
    from src.master_ir.glb_exporter import extrude_footprint_mesh  # local: avoid cycles
    bld = spec["buildings"]
    valid, tris = [], []
    for b in bld:
        try:
            m = extrude_footprint_mesh(b["footprint_xy"], b["base_z"], b["height"])
        except ValueError:
            continue
        valid.append(b)
        tris.append((len(m["wall_surface"]["indices"]) + len(m["roof_surface"]["indices"])) // 3)
    ground = _ground_tris(spec.get("ground_quad"))
    order = sorted(range(len(valid)), key=lambda i: (not valid[i].get("infra"), -valid[i]["height"]))
    keep, total = [], ground
    for i in order:
        if total + tris[i] <= max_tris:
            keep.append(i)
            total += tris[i]
    spec["buildings"] = [valid[i] for i in sorted(keep)]
    return len(bld) - len(spec["buildings"])


def _sockets(cu: float, cv: float, origin_xy: tuple[float, float], ground: Any = None,
             origin_z: float = 0.0, *, include_placeholder_sockets: bool = True) -> list[dict[str, Any]]:
    """Return legacy placeholder sockets only when no surveyed source is in use.

    A repeated fixed street-furniture layout is a useful synthetic-city
    fallback, but it is not permissible in a real-location build: it puts
    traffic signals in parks and trees/sidewalks/roads in the wrong place.  In
    real-feature mode, sockets must come from a surveyed/open-data source or a
    documented source override; absent data means absent props.
    """
    if not include_placeholder_sockets:
        return []
    s = SOCKET_INSET
    layout = [
        ("streetlight_double_ny", -s, -s, 29.0), ("streetlight_double_ny", s, -s, 29.0),
        ("streetlight_double_ny", s, s, 209.0), ("streetlight_double_ny", -s, s, 209.0),
        ("fire_hydrant_ny", -s, 0.0, 29.0), ("fire_hydrant_ny", s, 0.0, 209.0),
        ("traffic_signal_ny", -s, s * 0.5, 119.0), ("traffic_signal_ny", s, -s * 0.5, 299.0),
        ("trash_dumpster_ny", 0.0, -s, 29.0),
    ]
    out = []
    for name, du, dv, heading in layout:
        x, y = from_uv(cu + du, cv + dv)
        z = round(ground.height_m(x, y) - origin_z, 3) if ground is not None else 0.0  # on the ground
        out.append({"socket": name, "x": round(x - origin_xy[0], 3), "y": round(y - origin_xy[1], 3),
                    "z": z, "heading_deg": heading})
    return out


def _export(spec: dict[str, Any], glb: Path, meta: Path, extra: dict[str, Any],
            max_tris: int) -> dict[str, Any]:
    dropped = _fit_budget(spec, max_tris)
    info = export_block_glb(spec, glb, meta, max_tris=max_tris)
    info.update(extra)
    info["dropped_buildings"] = dropped
    meta.write_text(json.dumps(info, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    return info


def _hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


# --------------------------------------------------------------------------- public API
def export_district_slice(
    slice_id: str = "nyc_midtown_3x3",
    center_xy: tuple[float, float] = (-240.0, 140.7),
    k_tiles: int = 9,
    preview_dir: Path | None = None,
    tiles_path: Path | None = None,
    out_dir: Path | None = None,
    cache_dir: Path = (
        Path(r"D:\nyc-map-build\tile_cache") if os.name == "nt" else Path("/tmp/nyc-map-build/tile_cache")
    ),
    *,
    facade_palette: str = DEFAULT_PALETTE,
    pbr_dir: Path | str | None = None,
    city_tiles_path: Path | str | None = None,
    real_nyc_features: bool = False,
    feature_index_path: Path | str | None = None,
    official_dem_path: Path | str | None = None,
    direct_dem: bool = False,
    hd_ground_n: int | None = None,
    citygml_massing_path: Path | str | None = None,
    facade_reference_manifest_path: Path | str | None = None,
    asset_namespace: str | None = None,
) -> dict[str, Any]:
    """Export a HD/LOD/SLOD Master IR slice of the ``k_tiles`` nearest tiles.

    ``tiles_path`` may list only this slice's tiles; ``city_tiles_path`` (default: the city's
    ``tiles_v6.json``) lists the whole city, which the ground field needs (road grading spans the
    whole network and every slice must see the same ground at its borders).
    """
    preview_dir = Path(preview_dir) if preview_dir else REPO / "preview"
    tiles_path = Path(tiles_path) if tiles_path else REPO / "pipeline" / "work" / "tiles_v6.json"
    out_dir = Path(out_dir) if out_dir else DEFAULT_OUT
    cache_dir = Path(cache_dir)
    blocks = out_dir / "blocks"
    blocks.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    tiles = json.loads(tiles_path.read_text(encoding="utf-8"))
    base = json.loads((preview_dir / "city-base.json").read_text(encoding="utf-8"))
    buildings = json.loads((preview_dir / "city-buildings.json").read_text(encoding="utf-8"))
    terrain = TerrainGrid(json.loads((preview_dir / "city-terrain.json").read_text(encoding="utf-8"))[0])
    # One continuous ground height for the whole city with New York's real slopes and graded roads;
    # see src/gis/ground.py and src/gis/road_grading.py. Everything that sits on the ground uses it.
    from src.gis.ground import load_ground_field
    city_tiles = Path(city_tiles_path) if city_tiles_path else REPO / "pipeline" / "work" / "tiles_v6.json"
    contiguous = any(str(t.get("source_mode", "")).lower() == "contiguous_1to1" for t in tiles)
    if contiguous:
        from src.gis.contiguous_rebuild import validate_contiguous_tiles

        validate_contiguous_tiles(tiles, expected_tile_size_m=PITCH)
        if not direct_dem or official_dem_path is None:
            raise ValueError("a contiguous 1:1 export requires an official bare-earth DEM in direct_dem mode")
        # Legacy landmark/deck placements are in the compressed-world frame;
        # retaining them would contaminate the standalone real-world scope.
        base, buildings = [], []
    ground_field = load_ground_field(
        preview_dir, city_tiles if city_tiles.is_file() else tiles_path, terrain=terrain,
        official_dem_path=official_dem_path, require_official_dem=contiguous, direct_dem=direct_dem,
        graded=not contiguous,
    )
    road_surfaces = RoadSurfaceIndex.from_path(preview_dir / "city-streets.json") if real_nyc_features else None

    cx0, cy0 = center_xy
    chosen = sorted(tiles, key=lambda t: math.hypot(t["gc"][0] - cx0, t["gc"][1] - cy0))[:k_tiles]
    chosen.sort(key=lambda t: t["id"])

    cache_file = cache_dir / f"{slice_id}_cache.json"
    try:
        cache = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}

    tile_entries: list[dict[str, Any]] = []
    all_blds: list[dict[str, Any]] = []
    origins: list[list[float]] = []
    infra_all = build_infrastructure(base, ground_field.regional_m) if not contiguous else []
    total_infra_spans = 0
    slod_infra: list[dict[str, Any]] = []
    real_feat_index: dict[int, dict[str, Any]] = {}
    if real_nyc_features:
        from src.gis.real_block_features import load_tile_features_index

        real_feat_index = load_tile_features_index(Path(feature_index_path) if feature_index_path else None)
    citygml_massing = _load_citygml_massing(citygml_massing_path)
    cleared_facade_sources = _load_cleared_facade_sources(facade_reference_manifest_path)
    facade_detail_buildings = 0

    for t in chosen:
        tid = t["id"]
        cx, cy = t["gc"]
        cu, cv = to_uv(cx, cy)
        cz = round(ground_field.height_m(cx, cy), 2)
        world_origin = [round(cx, 2), round(cy, 2), cz]
        origins.append(world_origin)

        feat = real_feat_index.get(int(tid)) if real_nyc_features else None
        if contiguous and feat is None:
            raise ValueError(f"contiguous fidelity tile {tid} has no source feature record")
        if real_nyc_features:
            blds = _gather_real_feature_buildings((cu, cv), feat, base, ground_field, (cx, cy))
        else:
            blds = _gather_buildings((cu, cv), buildings, base, ground_field)
        for bld in blds:
            source_id = bld.get("source_id")
            if source_id is not None and str(source_id) in citygml_massing:
                bld["citygml_massing"] = citygml_massing[str(source_id)]
        if real_nyc_features:
            facade_detail_buildings += _gate_source_facade_details(blds, cleared_facade_sources)

        all_blds.extend(blds)
        infra = infrastructure_for_tile(infra_all, cu, cv)
        infra_decks = [p for p in infra if p["part"] == "deck"]
        slod_infra.extend(infra_decks)
        total_infra_spans += len(infra_decks)

        hd_glb, hd_meta = blocks / f"block_{tid}_hd.glb", blocks / f"block_{tid}_hd.json"
        lod_glb, lod_meta = blocks / f"block_{tid}_lod.glb", blocks / f"block_{tid}_lod.json"
        sockets = _sockets(cu, cv, (cx, cy), ground_field, cz,
                           include_placeholder_sockets=not real_nyc_features)
        if feat and feat.get("prop_sockets_local"):
            for ps in feat["prop_sockets_local"]:
                lx, ly = float(ps["lx"]), float(ps["ly"])
                sz = round(ground_field.height_m(cx + lx, cy + ly) - cz, 3)
                sockets.append({
                    "socket": str(ps["socket"]),
                    "x": round(lx, 3),
                    "y": round(ly, 3),
                    "z": sz,
                    "heading_deg": float(ps.get("heading_deg", 0.0)),
                })

        hd_buildings = []
        for b in blds + infra:
            lb = _local_building(b, [cx, cy, cz], False)
            if b.get("has_parts"):
                lb["has_parts"] = True
            hd_buildings.append(lb)

        tile_pavement = (SourcePolygonIndex.from_local_features(feat.get("road_pavements", []), (cx, cy))
                         if feat else None)
        tile_roads = (tile_pavement if tile_pavement is not None and tile_pavement.has_surfaces
                      else RoadSurfaceIndex.from_local_features(feat["roads"], (cx, cy))
                      if feat and feat.get("roads") else road_surfaces)
        tile_water = (SourcePolygonIndex.from_local_features(feat.get("water_bodies", []), (cx, cy))
                      if contiguous and feat is not None else None)
        tile_real_features = ({
            k: feat[k]
            for k in ("road_pavements", "sidewalks", "parking_lots", "athletic_courts", "grass_lawns", "fences")
            if feat and feat.get(k)
        } if real_nyc_features else {})
        hd_spec: dict[str, Any] = {
            "block_id": f"block_{tid}_hd", "district_id": slice_id,
            "buildings": hd_buildings,
            "ground_quad": _ground_grid(
                cu, cv, world_origin, ground_field, hd_ground_n or HD_GROUND_N, tile_roads, tile_water,
                source_surface_mode=contiguous,
            ),
            "prop_sockets": sockets,
        }
        if real_nyc_features:
            # Do not let public footprint/height classifications silently turn
            # into generic apartment fronts.  Individual cleared facade
            # references are required for decorative geometry.
            hd_spec["arch_details"] = any(b.get("facade_details_allowed") for b in blds)
            hd_spec["real_features"] = tile_real_features

        lod_spec = {
            "block_id": f"block_{tid}_lod", "district_id": slice_id,
            "buildings": [_local_building(b, [cx, cy, cz], True) for b in blds if b["height"] >= LOD_MIN_HEIGHT]
                         + [_local_building(b, [cx, cy, cz], True) for b in infra],
            "ground_quad": _ground_grid(
                cu, cv, world_origin, ground_field, LOD_GROUND_N, tile_roads, tile_water,
                source_surface_mode=contiguous,
            ), "prop_sockets": [],
        }
        if real_nyc_features:
            # LOD retains the same canonical surfaces as HD.  The render grid
            # is sampler-only for both, so it can never resurrect the old
            # tile-wide generic grass plane at distance.
            lod_spec["real_features"] = tile_real_features
        chash = _hash({"hd": hd_spec, "lod": lod_spec, "origin": world_origin, "real_nyc": real_nyc_features,
                       "facade_reference_ids": sorted(cleared_facade_sources)})
        files = (hd_glb, hd_meta, lod_glb, lod_meta)
        if cache.get(str(tid)) != chash or not all(f.exists() for f in files):
            _export(hd_spec, hd_glb, hd_meta,
                    {"world_origin": world_origin, "lod_level": "HD", "tile_id": tid,
                     "infra_span_count": len(infra_decks),
                     "infra_pillar_count": len(infra) - len(infra_decks)}, 20000)
            _export(lod_spec, lod_glb, lod_meta,
                    {"world_origin": world_origin, "lod_level": "LOD", "tile_id": tid}, 20000)
            cache[str(tid)] = chash
        tile_entries.append({
            "tile_id": tid, "world_origin": world_origin,
            "hd_glb": f"blocks/{hd_glb.name}", "hd_meta": f"blocks/{hd_meta.name}",
            "lod_glb": f"blocks/{lod_glb.name}", "lod_meta": f"blocks/{lod_meta.name}",
            "content_hash": chash, "infra_span_count": len(infra_decks),
        })

    # ---- SLOD: one combined mesh for the whole slice
    n = len(origins)
    cluster_origin = [round(sum(o[i] for o in origins) / n, 2) for i in range(3)]
    # The SLOD ground covers exactly the slice's own blocks (a coarse grid per block), not its bounding
    # rectangle, which overlapped neighbouring slices and water.
    slod_ground = []
    for t in chosen:
        feature = real_feat_index.get(int(t["id"])) if real_nyc_features else None
        if contiguous and feature is None:
            raise ValueError(f"contiguous fidelity tile {t['id']} has no source feature record")
        pavement = (SourcePolygonIndex.from_local_features(feature.get("road_pavements", []), tuple(t["gc"]))
                    if feature else None)
        roads = (pavement if pavement is not None and pavement.has_surfaces
                 else RoadSurfaceIndex.from_local_features(feature["roads"], tuple(t["gc"]))
                 if feature and feature.get("roads") else road_surfaces)
        water = (SourcePolygonIndex.from_local_features(feature.get("water_bodies", []), tuple(t["gc"]))
                 if contiguous and feature is not None else None)
        slod_ground.append(_ground_grid(
            *to_uv(*t["gc"]), cluster_origin, ground_field, SLOD_GROUND_N, roads, water,
            source_surface_mode=contiguous,
        ))
    slod_spec = {
        "block_id": f"{slice_id}_slod", "district_id": slice_id,
        "buildings": [_local_building(b, cluster_origin, True) for b in all_blds if b["height"] >= SLOD_MIN_HEIGHT]
                     + [_local_building(b, cluster_origin, True) for b in slod_infra],
        "ground_quad": slod_ground, "prop_sockets": [],
    }
    slod_glb, slod_meta = blocks / f"{slice_id}_slod.glb", blocks / f"{slice_id}_slod.json"
    _export(slod_spec, slod_glb, slod_meta, {"world_origin": cluster_origin, "lod_level": "SLOD"}, 20000)

    cache_file.write_text(json.dumps(cache, indent=2) + "\n", encoding="utf-8")

    zones = sorted(
        ({"name": r["n"], "x": r["x"], "y": r["y"], "dist_m": round(math.hypot(r["x"] - cx0, r["y"] - cy0), 1)}
         for r in base if r.get("k") == "place" and math.hypot(r["x"] - cx0, r["y"] - cy0) <= ZONE_RADIUS_M),
        key=lambda z: z["dist_m"])

    manifest = {
        "schema_version": 1, "slice_id": slice_id, "facade_palette": facade_palette,
        "pbr_dir": str(pbr_dir if pbr_dir is not None else DEFAULT_PBR_DIR.parent / facade_palette),
        "center_xy": list(center_xy), "cluster_origin": cluster_origin,
        "slod_block": {"glb": f"blocks/{slod_glb.name}", "meta": f"blocks/{slod_meta.name}"},
        "tiles": tile_entries, "zones": zones, "total_infra_spans": total_infra_spans,
        "facade_detail_policy": {
            "mode": "individual_source_reference_required" if real_nyc_features else "legacy_export",
            "cleared_source_count": len(cleared_facade_sources),
            "detail_building_count": facade_detail_buildings,
        },
    }
    # Preserve a content-addressed identity for Layer 3.  FiveM can retain a
    # previous drawable by its archetype hash after a resource restart; a new
    # namespace lets a rebuilt cluster register fresh art without changing the
    # stable, server-agnostic resource name.
    if asset_namespace:
        clean_namespace = "".join(ch for ch in str(asset_namespace).lower() if ch.isalnum() or ch == "_")[:12]
        if clean_namespace:
            manifest["asset_namespace"] = clean_namespace
    (out_dir / "slice_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    m = export_district_slice()
    print(f"exported {len(m['tiles'])} tiles + SLOD to {DEFAULT_OUT}")
