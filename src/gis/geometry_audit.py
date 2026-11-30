"""Offline geometry QA for the real-NYC tile-feature index.

This deliberately audits the *inputs* to the Master IR exporter, before a
broken footprint becomes visual geometry and a FiveM collision mesh.  It does
not need Blender, FiveM, or a running server.

The feature builder already removes most conflicts while it constructs a tile.
This module is the independent release gate: it replays the exporter choice of
outer building versus building parts and reports geometry that would create
intersecting solids, z-fighting ground overlays, or props embedded in walls.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

from shapely.geometry import Point, Polygon
from shapely.ops import unary_union
from shapely.strtree import STRtree

from src.gis.real_block_features import OUT_PKL, load_tile_features_index


DEFAULT_REPORT = Path(r"D:\nyc-map-build\qa\geometry_audit.json")
BUILDING_OVERLAP_M2 = 1.0
SITE_OVERLAP_M2 = 0.25
SOCKET_BUILDING_MARGIN_M = 0.15


def _issue(tile_id: int, severity: str, code: str, message: str, **details: Any) -> dict[str, Any]:
    return {
        "tile_id": int(tile_id),
        "severity": severity,
        "code": code,
        "message": message,
        **details,
    }


def _polygon(record: dict[str, Any], *, points_key: str = "outer") -> Polygon | None:
    """Read one feature-index polygon without repairing invalid source data."""
    raw = record.get(points_key)
    if not isinstance(raw, list) or len(raw) < 3:
        return None
    try:
        outer = [(float(p[0]), float(p[1])) for p in raw]
        holes = [
            [(float(p[0]), float(p[1])) for p in ring]
            for ring in record.get("holes", [])
            if isinstance(ring, list) and len(ring) >= 3
        ]
    except (IndexError, TypeError, ValueError):
        return None
    return Polygon(outer, holes)


def _site_polygons(tile: dict[str, Any], key: str) -> Iterable[tuple[int, Polygon]]:
    for index, record in enumerate(tile.get(key, [])):
        if not isinstance(record, dict):
            continue
        # Athletic courts retain their polygon below a small metadata wrapper.
        data = record.get("poly") if key == "athletic_courts" else record
        if isinstance(data, dict):
            poly = _polygon(data)
            if poly is not None:
                yield index, poly


def _selected_buildings(tile: dict[str, Any]) -> Iterable[tuple[str, Polygon, float]]:
    """Yield exactly the building solids that ``slice_exporter`` will emit."""
    for index, record in enumerate(tile.get("buildings", [])):
        if not isinstance(record, dict):
            continue
        outer = _polygon(record, points_key="pts")
        parts = []
        for part_index, part in enumerate(record.get("parts") or []):
            if not isinstance(part, dict):
                continue
            poly = _polygon(part, points_key="pts")
            if poly is not None:
                parts.append((part_index, poly, float(part.get("height", 0.0) or 0.0)))
        parts_area = sum(poly.area for _, poly, _ in parts)
        if outer is not None and len(parts) >= 2 and parts_area >= 0.65 * outer.area:
            for part_index, poly, height in parts:
                yield f"{index}.part.{part_index}", poly, height
        elif outer is not None:
            yield str(index), outer, float(record.get("height", 0.0) or 0.0)


def audit_feature_index(
    feature_index: dict[int, dict[str, Any]],
    *,
    building_overlap_m2: float = BUILDING_OVERLAP_M2,
    site_overlap_m2: float = SITE_OVERLAP_M2,
) -> dict[str, Any]:
    """Return a deterministic citywide source-geometry report.

    Errors describe geometry that is unsafe to compile.  Warnings describe
    residual visual conflicts that may be intentional but must be reviewed.
    """
    issues: list[dict[str, Any]] = []
    counts: Counter[str] = Counter()
    tiles_with_issues: set[int] = set()

    def add(tile_id: int, severity: str, code: str, message: str, **details: Any) -> None:
        issues.append(_issue(tile_id, severity, code, message, **details))
        counts[severity] += 1
        tiles_with_issues.add(tile_id)

    for tile_id in sorted(feature_index):
        tile = feature_index[tile_id]
        if not isinstance(tile, dict):
            add(tile_id, "error", "invalid_tile_record", "Tile feature record is not an object.")
            continue

        building_rows = list(_selected_buildings(tile))
        building_geoms: list[Polygon] = []
        building_labels: list[str] = []
        building_heights: list[float] = []
        for label, poly, height in building_rows:
            if poly.is_empty or not poly.is_valid or poly.area <= 0.01:
                add(tile_id, "error", "invalid_building", "Building footprint is invalid.", building=label)
                continue
            if height <= 0.05:
                add(tile_id, "error", "invalid_building_height", "Building has no positive emitted height.", building=label, height=height)
            building_geoms.append(poly)
            building_labels.append(label)
            building_heights.append(height)

        # An STRtree avoids a quadratic citywide scan while retaining exact
        # polygon intersections for the final decision.
        if building_geoms:
            tree = STRtree(building_geoms)
            for left, poly in enumerate(building_geoms):
                for right_raw in tree.query(poly):
                    right = int(right_raw)
                    if right <= left:
                        continue
                    # OSM building parts are deliberately nested/overlapped to
                    # make stepped roofs.  They become one architectural
                    # mass, rather than separate neighbouring buildings.
                    if building_labels[left].split(".", 1)[0] == building_labels[right].split(".", 1)[0]:
                        continue
                    area = poly.intersection(building_geoms[right]).area
                    if area > building_overlap_m2:
                        smaller_area = min(poly.area, building_geoms[right].area)
                        add(tile_id, "error", "building_overlap", "Two emitted building solids overlap.",
                            buildings=[building_labels[left], building_labels[right]],
                            building_heights_m=[round(building_heights[left], 3), round(building_heights[right], 3)],
                            building_areas_m2=[round(poly.area, 3), round(building_geoms[right].area, 3)],
                            overlap_m2=round(area, 3), overlap_fraction_of_smaller=round(area / smaller_area, 4))

        sites: dict[str, list[tuple[int, Polygon]]] = {}
        for key in ("sidewalks", "parking_lots", "athletic_courts", "grass_lawns"):
            rows = list(_site_polygons(tile, key))
            valid_rows: list[tuple[int, Polygon]] = []
            for index, poly in rows:
                if poly.is_empty:
                    add(tile_id, "error", "invalid_site_feature", "Site-feature polygon is empty.", feature=key, index=index)
                    continue
                if not poly.is_valid:
                    # ``drape_polygons_to_bucket`` intentionally applies this
                    # same repair before tessellation.  Keep it in the report
                    # because the loss/change of area merits human review, but
                    # audit the geometry that will really be emitted.
                    repaired = poly.buffer(0)
                    if not isinstance(repaired, Polygon) or repaired.is_empty or repaired.area < 0.5:
                        add(tile_id, "error", "invalid_site_feature", "Site-feature polygon cannot be repaired for export.",
                            feature=key, index=index)
                        continue
                    add(tile_id, "warning", "site_feature_repaired", "Exporter will repair a self-intersecting site feature.",
                        feature=key, index=index, area_before_m2=round(poly.area, 3), area_after_m2=round(repaired.area, 3))
                    poly = repaired
                if poly.area <= 0.01:
                    add(tile_id, "error", "invalid_site_feature", "Site-feature polygon has no usable area.", feature=key, index=index)
                    continue
                valid_rows.append((index, poly))
            sites[key] = valid_rows

            # A source dataset may model one physical court/plaza using
            # several overlapping classification polygons.  The exporter
            # canonicalizes those rows, but record the raw overdraw so QA can
            # distinguish a corrected source conflict from separate features.
            if len(valid_rows) > 1:
                raw_area = sum(poly.area for _, poly in valid_rows)
                union_area = unary_union([poly for _, poly in valid_rows]).area
                overlap_area = raw_area - union_area
                if overlap_area > site_overlap_m2:
                    add(tile_id, "warning", "site_feature_self_overlap",
                        "Multiple source rows overlap within one ground class; exporter will union them before rendering.",
                        feature=key, raw_area_m2=round(raw_area, 3), union_area_m2=round(union_area, 3),
                        overlap_m2=round(overlap_area, 3))

        # The feature builder promises these priority relationships.  A
        # residual overlap becomes two colliding ground surfaces in the output.
        for feature, rows in sites.items():
            for index, poly in rows:
                for b_label, b_poly, _ in building_rows:
                    if not b_poly.is_valid:
                        continue
                    area = poly.intersection(b_poly).area
                    if area > site_overlap_m2:
                        add(tile_id, "warning", "site_overlaps_building", "Ground overlay intersects an emitted building.",
                            feature=feature, index=index, building=b_label, overlap_m2=round(area, 3))

        priority_pairs = (("parking_lots", "sidewalks"), ("grass_lawns", "sidewalks"),
                          ("grass_lawns", "parking_lots"), ("grass_lawns", "athletic_courts"))
        for first, second in priority_pairs:
            for first_index, first_poly in sites[first]:
                for second_index, second_poly in sites[second]:
                    area = first_poly.intersection(second_poly).area
                    if area > site_overlap_m2:
                        add(tile_id, "warning", "site_feature_overlap", "Two ground overlays occupy the same surface.",
                            features=[first, second], indexes=[first_index, second_index], overlap_m2=round(area, 3))

        sockets: list[tuple[int, str, Point]] = []
        for index, socket in enumerate(tile.get("prop_sockets_local", [])):
            if not isinstance(socket, dict):
                add(tile_id, "error", "invalid_socket", "Prop socket is not an object.", index=index)
                continue
            try:
                point = Point(float(socket["lx"]), float(socket["ly"]))
            except (KeyError, TypeError, ValueError):
                add(tile_id, "error", "invalid_socket", "Prop socket has no numeric local position.", index=index)
                continue
            name = str(socket.get("socket") or "")
            if not name:
                add(tile_id, "error", "invalid_socket", "Prop socket has no socket name.", index=index)
            for b_label, b_poly, _ in building_rows:
                if b_poly.is_valid and b_poly.buffer(SOCKET_BUILDING_MARGIN_M).contains(point):
                    add(tile_id, "error", "socket_inside_building", "Prop socket would spawn inside a building collision solid.",
                        index=index, socket=name, building=b_label)
                    break
            sockets.append((index, name, point))

        for left, (left_index, left_name, left_point) in enumerate(sockets):
            for right_index, right_name, right_point in sockets[left + 1:]:
                if left_name == right_name and left_point.distance(right_point) < 0.25:
                    add(tile_id, "warning", "duplicate_socket", "Duplicate prop sockets occupy the same position.",
                        indexes=[left_index, right_index], socket=left_name)

    issues.sort(key=lambda item: (item["severity"] != "error", item["tile_id"], item["code"], json.dumps(item, sort_keys=True)))
    return {
        "schema_version": 1,
        "scope": "real_nyc_tile_features",
        "tile_count": len(feature_index),
        "tiles_with_issues": len(tiles_with_issues),
        "thresholds": {
            "building_overlap_m2": building_overlap_m2,
            "site_overlap_m2": site_overlap_m2,
            "socket_building_margin_m": SOCKET_BUILDING_MARGIN_M,
        },
        "summary": {"errors": counts["error"], "warnings": counts["warning"], "issues": len(issues)},
        "issues": issues,
    }


def write_audit_report(feature_index: dict[int, dict[str, Any]], out_path: Path) -> dict[str, Any]:
    """Audit and write a stable, reviewable JSON report."""
    report = audit_feature_index(feature_index)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit offline tile geometry before Master IR export.")
    parser.add_argument("--features", type=Path, default=OUT_PKL, help="tile_features_v1.pkl path")
    parser.add_argument("--out", type=Path, default=DEFAULT_REPORT, help="JSON report destination")
    parser.add_argument("--fail-on-error", action="store_true", help="exit non-zero when unsafe geometry is found")
    args = parser.parse_args()
    features = load_tile_features_index(args.features)
    if not features:
        raise SystemExit(f"No tile-feature index found at {args.features}")
    report = write_audit_report(features, args.out)
    print(json.dumps({"out": str(args.out), **report["summary"], "tiles": report["tile_count"]}, sort_keys=True))
    if args.fail_on_error and report["summary"]["errors"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
