"""Render an offline, AI-readable QA atlas for tile-geometry audit findings.

The atlas is intentionally a simple set of PNG contact sheets and a local HTML
index.  It is useful in a normal browser, and each page can also be inspected
directly by an image-capable agent.  No FiveM, game client, or Blender session
is required.
"""
from __future__ import annotations

import argparse
import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from src.gis.geometry_audit import DEFAULT_REPORT, _selected_buildings
from src.gis.real_block_features import OUT_PKL, load_tile_features_index


DEFAULT_ATLAS_DIR = Path(r"D:\nyc-map-build\qa\geometry_atlas")
TILE_PX = 420
GRID_COLUMNS = 4
GRID_ROWS = 4

_SITE_COLORS = {
    "sidewalks": (180, 180, 184, 125),
    "parking_lots": (80, 115, 190, 130),
    "athletic_courts": (224, 145, 51, 140),
    "grass_lawns": (77, 150, 86, 110),
}


def _feature_polygons(tile: dict[str, Any], key: str):
    from src.gis.geometry_audit import _site_polygons

    return list(_site_polygons(tile, key))


def _draw_polygon(draw: ImageDraw.ImageDraw, polygon: Any, transform, *, fill, outline, width: int = 1) -> None:
    if polygon.is_empty:
        return
    if polygon.geom_type == "MultiPolygon":
        for part in polygon.geoms:
            _draw_polygon(draw, part, transform, fill=fill, outline=outline, width=width)
        return
    if polygon.geom_type != "Polygon":
        return
    exterior = [transform(x, y) for x, y in polygon.exterior.coords]
    if len(exterior) >= 3:
        draw.polygon(exterior, fill=fill, outline=outline)
    for ring in polygon.interiors:
        coords = [transform(x, y) for x, y in ring.coords]
        if len(coords) >= 3:
            draw.polygon(coords, fill=(0, 0, 0, 0), outline=outline)


def _tile_bounds(tile: dict[str, Any]) -> tuple[float, float, float, float]:
    points: list[tuple[float, float]] = []
    for _, poly, _ in _selected_buildings(tile):
        if poly.is_valid:
            points.extend(poly.exterior.coords)
    for key in _SITE_COLORS:
        for _, poly in _feature_polygons(tile, key):
            points.extend(poly.exterior.coords)
    for socket in tile.get("prop_sockets_local", []):
        if isinstance(socket, dict) and "lx" in socket and "ly" in socket:
            points.append((float(socket["lx"]), float(socket["ly"])))
    if not points:
        return -75.0, -75.0, 75.0, 75.0
    xs, ys = zip(*points)
    margin = 5.0
    min_x, max_x = min(xs) - margin, max(xs) + margin
    min_y, max_y = min(ys) - margin, max(ys) + margin
    span = max(max_x - min_x, max_y - min_y, 20.0)
    cx, cy = (min_x + max_x) * 0.5, (min_y + max_y) * 0.5
    return cx - span * 0.5, cy - span * 0.5, cx + span * 0.5, cy + span * 0.5


def render_tile(tile_id: int, tile: dict[str, Any], issues: list[dict[str, Any]], size: int = TILE_PX) -> Image.Image:
    """Return a labelled top-down rendering of one source tile."""
    canvas = Image.new("RGBA", (size, size), (28, 31, 36, 255))
    draw = ImageDraw.Draw(canvas, "RGBA")
    min_x, min_y, max_x, max_y = _tile_bounds(tile)
    pad, usable = 10, size - 20
    scale = usable / max(max_x - min_x, max_y - min_y)

    def project(x: float, y: float) -> tuple[float, float]:
        return (pad + (x - min_x) * scale, size - pad - (y - min_y) * scale)

    # Site layers first; buildings are opaque enough to make collisions obvious.
    for key, color in _SITE_COLORS.items():
        for _, poly in _feature_polygons(tile, key):
            if poly.is_valid:
                _draw_polygon(draw, poly, project, fill=color, outline=color[:3] + (180,))

    building_by_label = {}
    for label, poly, _ in _selected_buildings(tile):
        building_by_label[label] = poly
        if poly.is_valid:
            _draw_polygon(draw, poly, project, fill=(150, 156, 166, 205), outline=(224, 228, 234, 245), width=1)

    # Red is reserved for collision/invalid geometry that needs a fix.
    for issue in issues:
        if issue["code"] == "building_overlap":
            labels = issue.get("buildings") or []
            if len(labels) == 2 and labels[0] in building_by_label and labels[1] in building_by_label:
                left, right = building_by_label[labels[0]], building_by_label[labels[1]]
                if left.is_valid and right.is_valid:
                    overlap = left.intersection(right)
                    _draw_polygon(draw, overlap, project, fill=(235, 70, 70, 225), outline=(255, 188, 188, 255), width=2)
        elif issue["code"] == "invalid_site_feature":
            key, index = issue.get("feature"), issue.get("index")
            if key in _SITE_COLORS:
                for candidate, poly in _feature_polygons(tile, key):
                    if candidate == index:
                        coords = [project(x, y) for x, y in poly.exterior.coords]
                        if len(coords) >= 2:
                            draw.line(coords, fill=(255, 74, 74, 255), width=3, joint="curve")

    for socket in tile.get("prop_sockets_local", []):
        if isinstance(socket, dict) and "lx" in socket and "ly" in socket:
            x, y = project(float(socket["lx"]), float(socket["ly"]))
            draw.ellipse((x - 2, y - 2, x + 2, y + 2), fill=(245, 216, 92, 255))

    by_code = Counter(issue["code"] for issue in issues)
    subtitle = ", ".join(f"{count} {code.replace('_', ' ')}" for code, count in sorted(by_code.items()))
    draw.rectangle((0, 0, size, 31), fill=(12, 14, 18, 235))
    draw.text((8, 6), f"Tile {tile_id}", fill=(255, 255, 255, 255))
    draw.text((8, 19), subtitle[:74], fill=(230, 190, 190, 255))
    return canvas


def _overview(feature_index: dict[int, dict[str, Any]], errors_by_tile: dict[int, list[dict[str, Any]]], out_path: Path) -> None:
    """Make a compact tile-status overview; locations are index order when no world grid is supplied."""
    ids = sorted(feature_index)
    cols = int(math.ceil(math.sqrt(len(ids))))
    cell = 14
    image = Image.new("RGBA", (cols * cell, int(math.ceil(len(ids) / cols)) * cell), (28, 31, 36, 255))
    draw = ImageDraw.Draw(image, "RGBA")
    for position, tid in enumerate(ids):
        x, y = (position % cols) * cell, (position // cols) * cell
        issues = errors_by_tile.get(tid, [])
        if any(item["code"] == "building_overlap" for item in issues):
            color = (225, 74, 74, 255)
        elif issues:
            color = (238, 148, 61, 255)
        else:
            color = (84, 122, 92, 255)
        draw.rectangle((x + 1, y + 1, x + cell - 2, y + cell - 2), fill=color)
    image.save(out_path)


def write_geometry_atlas(feature_index: dict[int, dict[str, Any]], report: dict[str, Any], out_dir: Path) -> dict[str, Any]:
    """Write PNG contact sheets, an overview, manifest, and a local-browser index."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    errors_by_tile: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for issue in report.get("issues", []):
        if issue.get("severity") == "error":
            errors_by_tile[int(issue["tile_id"])].append(issue)

    overview_path = out_dir / "overview.png"
    _overview(feature_index, errors_by_tile, overview_path)
    tiles = sorted(errors_by_tile)
    per_page = GRID_COLUMNS * GRID_ROWS
    pages = []
    for start in range(0, len(tiles), per_page):
        subset = tiles[start:start + per_page]
        sheet = Image.new("RGBA", (GRID_COLUMNS * TILE_PX, GRID_ROWS * TILE_PX), (17, 19, 22, 255))
        for offset, tile_id in enumerate(subset):
            image = render_tile(tile_id, feature_index[tile_id], errors_by_tile[tile_id])
            sheet.alpha_composite(image, ((offset % GRID_COLUMNS) * TILE_PX, (offset // GRID_COLUMNS) * TILE_PX))
        filename = f"error_tiles_{start // per_page + 1:02d}.png"
        sheet.save(out_dir / filename)
        pages.append({"file": filename, "tile_ids": subset})

    manifest = {
        "schema_version": 1,
        "overview": overview_path.name,
        "error_tile_count": len(tiles),
        "pages": pages,
        "legend": {
            "red": "cross-building collision or unrecoverable polygon",
            "gray": "emitted building footprint",
            "blue": "parking", "green": "grass", "orange": "court", "light_gray": "sidewalk", "yellow": "prop socket",
        },
    }
    (out_dir / "atlas_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    page_images = "\n".join(f'<figure><figcaption>{", ".join(str(i) for i in page["tile_ids"])}</figcaption><img src="{page["file"]}" alt="QA tiles {", ".join(str(i) for i in page["tile_ids"])}"></figure>' for page in pages)
    (out_dir / "index.html").write_text(
        "<!doctype html><meta charset=\"utf-8\"><title>NYC Geometry QA Atlas</title>"
        "<style>body{margin:20px;background:#16181c;color:#edf0f4;font:16px system-ui}img{max-width:100%;height:auto}figure{margin:24px 0}figcaption{margin:0 0 8px}</style>"
        f"<h1>NYC geometry QA atlas</h1><p>{len(tiles)} tiles with export-safety errors. Red marks require repair.</p>"
        "<h2>Tile status overview</h2><img src=\"overview.png\" alt=\"Tile status overview\"><h2>Error contact sheets</h2>" + page_images,
        encoding="utf-8",
    )
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Render an offline geometry-audit atlas.")
    parser.add_argument("--features", type=Path, default=OUT_PKL)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_ATLAS_DIR)
    args = parser.parse_args()
    index = load_tile_features_index(args.features)
    report = json.loads(args.report.read_text(encoding="utf-8"))
    manifest = write_geometry_atlas(index, report, args.out_dir)
    print(json.dumps({"out_dir": str(args.out_dir), "error_tiles": manifest["error_tile_count"], "pages": len(manifest["pages"])}))


if __name__ == "__main__":
    main()
