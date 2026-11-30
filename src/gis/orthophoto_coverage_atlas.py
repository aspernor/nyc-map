"""Render source-coverage overlays on official orthophoto QA crops.

This is a Layer-1 diagnostic only: it draws what the compiler has authoritative
geometry for and marks every unclassified visible metre in red.  It does not
invent a render surface and it never moves aerial imagery into Master IR.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Iterable

from PIL import Image, ImageDraw
from shapely.geometry import Polygon
from shapely.ops import unary_union

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "pipeline" / "scripts"))
from common import from_uv, to_ll
from src.gis.nyc_orthophoto_qa import _world_pixel
from src.gis.real_block_features import CELL_LIMIT, load_tile_features_index
from src.gis.source_reliability_gate import _buildings, _feature_polygons, _unclassified_parcel_breakdown


SURFACE_KEYS = ("road_pavements", "sidewalks", "parking_lots", "athletic_courts", "grass_lawns", "water_bodies")
OUTLINE_COLORS = {
    "road_pavements": (0, 215, 255, 230),
    "sidewalks": (255, 226, 80, 230),
    "parking_lots": (84, 129, 255, 230),
    "athletic_courts": (255, 150, 50, 230),
    "grass_lawns": (70, 230, 115, 220),
    "water_bodies": (55, 135, 255, 240),
}
SPECIAL_GROUND_COLORS = {
    "cemetery": (205, 80, 255, 240),
    "recreation_ground": (255, 115, 205, 240),
    "vacant_land": (255, 175, 65, 240),
}


def _tile_window() -> Polygon:
    return Polygon([from_uv(a * CELL_LIMIT, b * CELL_LIMIT) for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))])


def _geometry_to_pixel_points(geometry: Any, *, origin_xy: tuple[float, float], bbox_ll: list[float], zoom: int) -> list[list[tuple[float, float]]]:
    """Map local source geometry to an uncropped XYZ pixel frame."""
    _, west, north, _ = (float(v) for v in bbox_ll)
    left, top = _world_pixel(north, west, zoom)
    ox, oy = origin_xy

    def ring(coords: Iterable[tuple[float, float]]) -> list[tuple[float, float]]:
        result = []
        for x, y in coords:
            lat, lon = to_ll(ox + float(x), oy + float(y))
            px, py = _world_pixel(lat, lon, zoom)
            result.append((px - left, py - top))
        return result

    if geometry.is_empty:
        return []
    if geometry.geom_type == "Polygon":
        return [ring(geometry.exterior.coords)]
    if geometry.geom_type == "MultiPolygon":
        return [ring(poly.exterior.coords) for poly in geometry.geoms]
    return []


def _draw_geometry(draw: ImageDraw.ImageDraw, geometry: Any, *, origin_xy: tuple[float, float], bbox_ll: list[float],
                   zoom: int, fill: tuple[int, int, int, int] | None = None,
                   outline: tuple[int, int, int, int] | None = None, width: int = 2) -> None:
    for points in _geometry_to_pixel_points(geometry, origin_xy=origin_xy, bbox_ll=bbox_ll, zoom=zoom):
        if len(points) < 3:
            continue
        if fill is not None:
            draw.polygon(points, fill=fill)
        if outline is not None:
            draw.line(points + [points[0]], fill=outline, width=width, joint="curve")


def render_tile_coverage(tile_id: int, tile: dict[str, Any], crop_path: Path, *, bbox_ll: list[float], zoom: int,
                         out_path: Path) -> dict[str, Any]:
    """Overlay source classes and unknown ground on one official crop."""
    source = Image.open(crop_path).convert("RGBA")
    overlay = Image.new("RGBA", source.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")
    origin = tuple(float(v) for v in tile["rc_win"])
    window = _tile_window()
    building_rows = list(_buildings(tile))
    pieces = [polygon.intersection(window) for _record, polygon in building_rows]
    for key in SURFACE_KEYS:
        rows = list(_feature_polygons(tile, key))
        for _record, polygon in rows:
            clipped = polygon.intersection(window)
            if not clipped.is_empty:
                _draw_geometry(draw, clipped, origin_xy=origin, bbox_ll=bbox_ll, zoom=zoom,
                               outline=OUTLINE_COLORS[key], width=2)
                pieces.append(clipped)
    accounted = unary_union([piece for piece in pieces if not piece.is_empty and piece.area > 0.001]) if pieces else Polygon()
    unknown = window.difference(accounted)
    _draw_geometry(draw, unknown, origin_xy=origin, bbox_ll=bbox_ll, zoom=zoom,
                   fill=(230, 35, 35, 90), outline=(255, 80, 80, 245), width=2)
    # A purple/orange boundary says the compiler knows *what place this is*,
    # while the red overlay correctly remains until its precise land cover is
    # classified.  These must not be mistaken for accepted grass/asphalt.
    semantic_regions: dict[str, float] = {}
    for record, polygon in _feature_polygons(tile, "surveyed_special_grounds"):
        clipped = polygon.intersection(window)
        if clipped.is_empty:
            continue
        kind = str(record.get("kind") or "other_surveyed_open_space")
        color = SPECIAL_GROUND_COLORS.get(kind, (255, 100, 255, 240))
        _draw_geometry(draw, clipped, origin_xy=origin, bbox_ll=bbox_ll, zoom=zoom,
                       outline=color, width=4)
        semantic_regions[kind] = semantic_regions.get(kind, 0.0) + clipped.area
    for _record, building in building_rows:
        _draw_geometry(draw, building.intersection(window), origin_xy=origin, bbox_ll=bbox_ll, zoom=zoom,
                       outline=(250, 250, 250, 240), width=2)
    _draw_geometry(draw, window, origin_xy=origin, bbox_ll=bbox_ll, zoom=zoom,
                   outline=(255, 255, 255, 255), width=3)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    Image.alpha_composite(source, overlay).convert("RGB").save(out_path, quality=92, optimize=True)
    private_m2, public_m2 = _unclassified_parcel_breakdown(window, building_rows=building_rows, tile=tile)
    return {
        "tile_id": int(tile_id), "file": out_path.name, "coverage_fraction": round(accounted.intersection(window).area / window.area, 6),
        "unclassified_m2": round(unknown.area, 3), "unclassified_inside_tax_lots_m2": private_m2,
        "unclassified_outside_tax_lots_m2": public_m2,
        "surveyed_semantic_regions_m2": {key: round(value, 3) for key, value in sorted(semantic_regions.items())},
    }


def write_coverage_atlas(features_path: Path, orthophoto_dir: Path, out_dir: Path) -> dict[str, Any]:
    """Write every tile's source-vs-aerial overlay plus a browser index."""
    index = load_tile_features_index(features_path)
    photo_manifest = json.loads((Path(orthophoto_dir) / "manifest.json").read_text(encoding="utf-8"))
    by_tid = {int(row["tile_id"]): row for row in photo_manifest["tiles"]}
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for tid, tile in sorted(index.items()):
        ref = by_tid.get(int(tid))
        if ref is None:
            raise ValueError(f"orthophoto manifest has no crop for tile {tid}")
        crop = Path(orthophoto_dir) / "tile_crops" / ref["file"]
        row = render_tile_coverage(tid, tile, crop, bbox_ll=ref["bbox_ll"], zoom=int(photo_manifest["zoom"]),
                                   out_path=out_dir / f"tile_{tid}_coverage.jpg")
        rows.append(row)
    rows.sort(key=lambda row: row["coverage_fraction"])
    manifest = {
        "schema_version": 1,
        "purpose": "visual source-coverage diagnosis; red is not accepted as a render surface",
        "reference_source": {key: photo_manifest[key] for key in ("provider", "license", "license_url", "capture_year", "service_page")},
        "legend": {"red": "visible ground missing an authoritative compiler surface class", "purple": "surveyed cemetery boundary, still unresolved land cover", "pink": "surveyed recreation-ground boundary, still unresolved land cover", "orange": "surveyed vacant-land boundary, still unresolved land cover", "white": "building footprint", "cyan": "roadbed", "yellow": "sidewalk", "blue": "parking", "green": "classified lawn"},
        "tiles": rows,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    cards = "\n".join(
        f'<figure><figcaption>Tile {row["tile_id"]}: {row["coverage_fraction"]:.1%} classified; {row["unclassified_m2"]:.0f} m² unresolved</figcaption><img src="{row["file"]}"></figure>'
        for row in rows
    )
    (out_dir / "index.html").write_text(
        "<!doctype html><meta charset=utf-8><title>NYC source coverage atlas</title>"
        "<style>body{margin:20px;background:#17191d;color:#eee;font:16px system-ui}figure{max-width:900px;margin:28px auto}img{max-width:100%}figcaption{margin:0 0 8px}</style>"
        "<h1>NYC source coverage atlas</h1><p>Red means unresolved—not grass, asphalt, or accepted geometry.</p>" + cards,
        encoding="utf-8",
    )
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Write official-orthophoto source coverage overlays.")
    parser.add_argument("--features", type=Path, required=True)
    parser.add_argument("--orthophotos", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    args = parser.parse_args()
    manifest = write_coverage_atlas(args.features, args.orthophotos, args.out_dir)
    print(json.dumps({"out_dir": str(args.out_dir), "tiles": len(manifest["tiles"])}))


if __name__ == "__main__":
    main()
