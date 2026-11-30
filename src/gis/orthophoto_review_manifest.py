"""Create a compact, metre-by-metre source-review queue for orthophoto QA.

This is deliberately not a colour classifier and never adds a game surface.
It makes the remaining uncertain ground enumerable: every one-metre cell that
intersects an unresolved source region is represented by a row-run linked to
its official orthophoto tile.  A vision reviewer can then inspect the actual
source image at native resolution, classify a region, and feed a reviewed
polygon back into the compiler with provenance.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from shapely.geometry import Polygon, box
from shapely.ops import unary_union
from shapely.prepared import prep

from src.gis.real_block_features import CELL_LIMIT, load_tile_features_index
from src.gis.source_reliability_gate import _buildings, _feature_polygons


GROUND_KEYS = (
    "road_pavements", "sidewalks", "parking_lots", "athletic_courts",
    "grass_lawns", "water_bodies",
)


def _tile_window() -> Polygon:
    return box(-CELL_LIMIT, -CELL_LIMIT, CELL_LIMIT, CELL_LIMIT)


def _unclassified_ground(tile: dict[str, Any]) -> Polygon:
    """Return only ground still lacking a declared render material."""
    window = _tile_window()
    covered = [polygon.intersection(window) for _record, polygon in _buildings(tile)]
    for key in GROUND_KEYS:
        covered.extend(polygon.intersection(window) for _record, polygon in _feature_polygons(tile, key))
    valid = [polygon for polygon in covered if not polygon.is_empty and polygon.area > 0.001]
    return window.difference(unary_union(valid)) if valid else window


def _semantic_kind_at(tile: dict[str, Any], cell: Polygon) -> str:
    """Report a surveyed use boundary without promoting it to land cover."""
    best_kind = "unclassified"
    best_area = 0.0
    for record, polygon in _feature_polygons(tile, "surveyed_special_grounds"):
        area = polygon.intersection(cell).area
        if area > best_area:
            best_area = area
            best_kind = str(record.get("kind") or "other_surveyed_open_space")
    return best_kind


def metre_runs(tile_id: int, tile: dict[str, Any], *, cell_size_m: float = 1.0) -> dict[str, Any]:
    """Compress every unresolved metre into contiguous x-runs per y row.

    The runs cover all cells that have any unresolved area; they do not claim
    that the whole one-metre cell is the same material.  ``cell_size_m`` is
    configurable solely for coarse diagnostics; release QA must use 1 metre.
    """
    if cell_size_m <= 0.0:
        raise ValueError("cell_size_m must be positive")
    unknown = _unclassified_ground(tile)
    prepared_unknown = prep(unknown)
    start, end = -CELL_LIMIT, CELL_LIMIT
    steps = int(round((end - start) / cell_size_m))
    rows: list[dict[str, Any]] = []
    covered_cells = 0
    for yi in range(steps):
        y0 = start + yi * cell_size_m
        y1 = y0 + cell_size_m
        active: list[tuple[int, str]] = []
        for xi in range(steps):
            x0 = start + xi * cell_size_m
            cell = box(x0, y0, x0 + cell_size_m, y1)
            if not prepared_unknown.intersects(cell):
                continue
            # Boundary-only contacts do not require visual classification.
            if unknown.intersection(cell).area <= 0.001:
                continue
            active.append((xi, _semantic_kind_at(tile, cell)))
            covered_cells += 1
        if not active:
            continue
        run_start, kind = active[0]
        prev = run_start
        for xi, next_kind in active[1:] + [(None, "")]:
            if xi is not None and xi == prev + 1 and next_kind == kind:
                prev = xi
                continue
            rows.append({
                "y_m": round(y0, 3),
                "x_start_m": round(start + run_start * cell_size_m, 3),
                "x_end_m": round(start + (prev + 1) * cell_size_m, 3),
                "cell_count": prev - run_start + 1,
                "semantic_hint": kind,
            })
            if xi is None:
                break
            run_start, prev, kind = xi, xi, next_kind
    return {
        "tile_id": int(tile_id),
        "cell_size_m": cell_size_m,
        "unresolved_m2_exact": round(unknown.area, 3),
        "review_cell_count": covered_cells,
        "runs": rows,
    }


def write_review_manifest(features_path: Path, out_path: Path, *, cell_size_m: float = 1.0) -> dict[str, Any]:
    """Write a deterministic AI/human review queue.  No game data is changed."""
    index = load_tile_features_index(features_path)
    tiles = [metre_runs(tid, tile, cell_size_m=cell_size_m) for tid, tile in sorted(index.items())]
    manifest = {
        "schema_version": 1,
        "purpose": "metre-by-metre unresolved-ground review; not a render input",
        "cell_size_m": cell_size_m,
        "review_instructions": [
            "Inspect the matching official orthophoto crop at native resolution.",
            "Treat semantic_hint as a use boundary, not a material label.",
            "Return reviewed polygons with evidence and confidence; do not fill unknown cells generically.",
        ],
        "totals": {
            "tile_count": len(tiles),
            "review_cell_count": sum(tile["review_cell_count"] for tile in tiles),
            "unresolved_m2_exact": round(sum(tile["unresolved_m2_exact"] for tile in tiles), 3),
        },
        "tiles": tiles,
    }
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Write metre-by-metre unresolved-ground review runs.")
    parser.add_argument("--features", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cell-size-m", type=float, default=1.0)
    args = parser.parse_args()
    report = write_review_manifest(args.features, args.out, cell_size_m=args.cell_size_m)
    print(json.dumps(report["totals"]))


if __name__ == "__main__":
    main()
