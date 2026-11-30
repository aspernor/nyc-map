"""Source-first acceptance gate for a 30--50 metre fidelity sample.

This is deliberately a Layer 1 diagnostic.  It does *not* create a game
mesh, fill missing data with plausible geometry, or claim that a source
footprint is a finished facade.  Its job is to make a small streetscape prove
that it has authoritative geometry before Master IR or FiveM work begins.

The output distinguishes three states:

``geometry_status``
    Whether source-backed ground/building/placement data is sufficient for
    the selected sample profile.
``visual_reference_status``
    Whether lawful street-level references are recorded for visible facades.
``release_status``
    Always remains ``hold_for_rendered_qa`` until an in-game QA workflow
    accepts the resulting capture.  A GIS report can never accept visual
    fidelity on its own.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any, Iterable

from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

from src.gis.nyc_bare_earth_dem import NycBareEarthDem
from src.gis.real_block_features import load_tile_features_index


DEFAULT_OUT = Path(r"D:\nyc-map-build\qa\source_reliability")
MIN_SAMPLE_SPAN_M = 30.0
MAX_SAMPLE_SPAN_M = 50.0
_CLEAR_REFERENCE_STATUSES = frozenset({"cleared", "open", "commissioned"})
# A fidelity sample must not hide an arbitrary ground plane under an otherwise
# valid road/sidewalk subset.  There is a little numerical tolerance for the
# clipped edges of independently surveyed layers, but not enough to turn a
# yard, parcel, or park into procedural grass.
MAX_UNCLASSIFIED_GROUND_M2 = 20.0
MAX_UNCLASSIFIED_GROUND_FRACTION = 0.025


def _issue(severity: str, code: str, message: str, **details: Any) -> dict[str, Any]:
    return {"severity": severity, "code": code, "message": message, **details}


def _polygon(record: dict[str, Any], *, key: str = "outer") -> Polygon | None:
    raw = record.get(key)
    if not isinstance(raw, list) or len(raw) < 3:
        return None
    try:
        outer = [(float(point[0]), float(point[1])) for point in raw]
        holes = [
            [(float(point[0]), float(point[1])) for point in ring]
            for ring in record.get("holes", [])
            if isinstance(ring, list) and len(ring) >= 3
        ]
    except (IndexError, TypeError, ValueError):
        return None
    result = Polygon(outer, holes)
    if not result.is_valid:
        result = result.buffer(0)
    return result if isinstance(result, Polygon) and not result.is_empty else None


def _feature_polygons(tile: dict[str, Any], key: str) -> Iterable[tuple[dict[str, Any], Polygon]]:
    for record in tile.get(key, []):
        if not isinstance(record, dict):
            continue
        data = record.get("poly") if key == "athletic_courts" else record
        if not isinstance(data, dict):
            continue
        polygon = _polygon(data)
        if polygon is not None:
            yield record, polygon


def _buildings(tile: dict[str, Any]) -> Iterable[tuple[dict[str, Any], Polygon]]:
    for record in tile.get("buildings", []):
        if not isinstance(record, dict):
            continue
        polygon = _polygon(record, key="pts")
        if polygon is not None:
            yield record, polygon


def _roads(tile: dict[str, Any]) -> Iterable[LineString]:
    for record in tile.get("roads", []):
        if not isinstance(record, dict):
            continue
        try:
            coords = [(float(point[0]), float(point[1])) for point in record.get("coords", [])]
        except (IndexError, TypeError, ValueError):
            continue
        if len(coords) >= 2:
            line = LineString(coords)
            if not line.is_empty and line.length > 0:
                yield line


def _area_in_window(features: Iterable[tuple[dict[str, Any], Polygon]], window: Polygon) -> tuple[int, float]:
    count, area = 0, 0.0
    for _record, polygon in features:
        clipped = polygon.intersection(window)
        if not clipped.is_empty and clipped.area > 0.001:
            count += 1
            area += clipped.area
    return count, round(area, 3)


def _covered_ground(window: Polygon, *, building_rows: Iterable[tuple[dict[str, Any], Polygon]],
                    tile: dict[str, Any]) -> tuple[float, float]:
    """Return source-accounted and unknown visible-plan area in one sample.

    This deliberately treats building footprints as accounted plan area: ground
    below an emitted building is not a surface a player can see.  Every other
    square metre must be covered by a declared official ground class.  A
    count-only check cannot catch the former generic-grass fallback.
    """
    classes = ("road_pavements", "sidewalks", "parking_lots", "athletic_courts", "grass_lawns", "water_bodies")
    pieces = [polygon.intersection(window) for _record, polygon in building_rows]
    for key in classes:
        pieces.extend(polygon.intersection(window) for _record, polygon in _feature_polygons(tile, key))
    valid = [piece for piece in pieces if not piece.is_empty and piece.area > 0.001]
    covered = window.intersection(unary_union(valid)).area if valid else 0.0
    unknown = max(0.0, window.area - covered)
    return round(covered, 3), round(unknown, 3)


def _unclassified_parcel_breakdown(window: Polygon, *, building_rows: Iterable[tuple[dict[str, Any], Polygon]],
                                   tile: dict[str, Any]) -> tuple[float, float]:
    """Split the remaining visible gap into private-parcel and public-realm area.

    Tax lots are deliberately diagnostic only.  They do not turn an unknown
    lawn, driveway, or yard into an accepted rendered material.
    """
    classes = ("road_pavements", "sidewalks", "parking_lots", "athletic_courts", "grass_lawns", "water_bodies")
    accounted = [polygon.intersection(window) for _record, polygon in building_rows]
    for key in classes:
        accounted.extend(polygon.intersection(window) for _record, polygon in _feature_polygons(tile, key))
    covered = unary_union([piece for piece in accounted if not piece.is_empty and piece.area > 0.001]) if accounted else Polygon()
    unknown = window.difference(covered)
    lots = [polygon.intersection(window) for _record, polygon in _feature_polygons(tile, "tax_lot_boundaries")]
    lot_union = unary_union([piece for piece in lots if not piece.is_empty and piece.area > 0.001]) if lots else Polygon()
    in_lots = unknown.intersection(lot_union).area if not lot_union.is_empty else 0.0
    return round(in_lots, 3), round(max(0.0, unknown.area - in_lots), 3)


def _probe_elevation(
    tile: dict[str, Any], window: Polygon, *, dem_path: Path | None, samples: list[float | None] | None,
) -> dict[str, Any]:
    """Check that a bare-earth source is actually readable over this sample.

    Feature coordinates are local to the tile.  The tile's ``rc_win`` records
    the corresponding NYC projected-world origin, allowing a small set of
    deterministic elevation probes without fabricating a terrain plane.
    """
    if samples is None:
        if dem_path is None or not dem_path.is_file():
            return {"available": False, "sample_count": 0, "valid_samples": 0,
                    "reason": "official_bare_earth_dem_not_present"}
        try:
            from common import to_ll

            origin = tile.get("rc_win") or []
            ox, oy = float(origin[0]), float(origin[1])
            dem = NycBareEarthDem(dem_path)
            min_x, min_y, max_x, max_y = window.bounds
            # Nine probes expose a missing/tile-edge DEM before it turns into
            # a generated flat or vertical terrain slab.
            samples = []
            for y_fraction in (0.0, 0.5, 1.0):
                for x_fraction in (0.0, 0.5, 1.0):
                    lat, lon = to_ll(ox + min_x + (max_x - min_x) * x_fraction,
                                     oy + min_y + (max_y - min_y) * y_fraction)
                    samples.append(dem.elev(lat, lon))
        except Exception as exc:  # Never turn unavailable terrain into a flat fallback.
            return {"available": False, "sample_count": 0, "valid_samples": 0,
                    "reason": "official_bare_earth_dem_unreadable", "detail": str(exc)[:180]}
    valid = [float(value) for value in samples if value is not None and math.isfinite(float(value))]
    return {
        "available": bool(valid),
        "sample_count": len(samples),
        "valid_samples": len(valid),
        "min_m": round(min(valid), 3) if valid else None,
        "max_m": round(max(valid), 3) if valid else None,
    }


def _reference_status(
    building_source_ids: set[str], reference_manifest: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Report facade-reference readiness without treating imagery as an asset."""
    references = [] if reference_manifest is None else reference_manifest.get("buildings", [])
    cleared: set[str] = set()
    if isinstance(references, list):
        for item in references:
            if not isinstance(item, dict):
                continue
            source_id = str(item.get("source_id") or "")
            status = str(item.get("rights_status") or "").lower()
            coverage = str(item.get("coverage") or "").lower()
            if source_id and status in _CLEAR_REFERENCE_STATUSES and coverage in {"street_level", "facade", "scan"}:
                cleared.add(source_id)
    missing = sorted(building_source_ids - cleared)
    result = {
        "visible_building_source_ids": sorted(building_source_ids),
        "cleared_facade_references": sorted(cleared & building_source_ids),
        "missing_facade_references": missing,
        "status": "reference_ready_not_yet_art_validated" if not missing else "reference_pending",
    }
    issues = []
    if missing:
        issues.append(_issue(
            "medium", "facade_reference_pending",
            "Visible building massing has no recorded lawful street-level facade reference; do not claim visual 1:1.",
            missing_source_ids=missing,
        ))
    return result, issues


def evaluate_sample(
    feature_index: dict[int, dict[str, Any]], *, tile_id: int, center_xy: tuple[float, float], span_m: float,
    profile: str = "urban_street", dem_path: Path | None = None,
    elevation_samples: list[float | None] | None = None, reference_manifest: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate one small, source-only fidelity sample.

    ``urban_street`` requires authoritative road boundary, sidewalk and terrain
    evidence.  ``open_space`` requires terrain evidence but leaves road and
    sidewalk absence neutral.  Neither profile permits generic placement.
    """
    if not MIN_SAMPLE_SPAN_M <= float(span_m) <= MAX_SAMPLE_SPAN_M:
        raise ValueError(f"sample span must be {MIN_SAMPLE_SPAN_M:g}--{MAX_SAMPLE_SPAN_M:g} metres")
    if profile not in {"urban_street", "open_space"}:
        raise ValueError("profile must be urban_street or open_space")
    tile = feature_index.get(int(tile_id))
    cx, cy = (float(center_xy[0]), float(center_xy[1]))
    half = float(span_m) / 2.0
    window = box(cx - half, cy - half, cx + half, cy + half)
    issues: list[dict[str, Any]] = []
    if not isinstance(tile, dict):
        issues.append(_issue("blocker", "missing_tile_source", "Selected tile is absent from the source feature index.", tile_id=int(tile_id)))
        return {
            "schema_version": 1, "sample": {"tile_id": int(tile_id), "center_local_xy_m": [cx, cy], "span_m": span_m},
            "geometry_status": "rejected", "visual_reference_status": "not_evaluated", "release_status": "hold_for_rendered_qa",
            "issues": issues,
        }

    building_rows = [(record, polygon) for record, polygon in _buildings(tile) if polygon.intersects(window)]
    building_ids = {str(record.get("source_id") or "") for record, _polygon in building_rows if record.get("source_id")}
    missing_building_ids = sum(1 for record, _polygon in building_rows if not record.get("source_id"))
    road_lines = [line for line in _roads(tile) if line.intersects(window)]
    road_length = round(sum(line.intersection(window).length for line in road_lines), 3)
    coverage: dict[str, Any] = {
        "buildings": {"count": len(building_rows), "area_m2": round(sum(poly.intersection(window).area for _, poly in building_rows), 3)},
        "roads": {"centerline_count": len(road_lines), "centerline_length_m": road_length},
    }
    for key in ("road_pavements", "sidewalks", "parking_lots", "athletic_courts", "grass_lawns", "water_bodies"):
        count, area = _area_in_window(_feature_polygons(tile, key), window)
        coverage[key] = {"count": count, "area_m2": area}
    covered_m2, unclassified_m2 = _covered_ground(window, building_rows=building_rows, tile=tile)
    coverage["source_ground_coverage"] = {
        "covered_m2": covered_m2,
        "unclassified_m2": unclassified_m2,
        "unclassified_fraction": round(unclassified_m2 / window.area, 6),
    }
    unknown_in_lots, unknown_public = _unclassified_parcel_breakdown(
        window, building_rows=building_rows, tile=tile,
    )
    coverage["source_ground_coverage"]["unclassified_inside_tax_lots_m2"] = unknown_in_lots
    coverage["source_ground_coverage"]["unclassified_outside_tax_lots_m2"] = unknown_public
    # Semantic regions are deliberately reported separately from classified
    # ground.  A surveyed cemetery boundary is useful correction evidence,
    # but cannot make its unobserved paths/turf/graves count as a valid render
    # surface.
    semantic_regions: dict[str, dict[str, float | int]] = {}
    for record, polygon in _feature_polygons(tile, "surveyed_special_grounds"):
        area = polygon.intersection(window).area
        if area <= 0.001:
            continue
        kind = str(record.get("kind") or "other_surveyed_open_space")
        entry = semantic_regions.setdefault(kind, {"count": 0, "area_m2": 0.0})
        entry["count"] = int(entry["count"]) + 1
        entry["area_m2"] = round(float(entry["area_m2"]) + area, 3)
    if semantic_regions:
        coverage["surveyed_semantic_ground_regions"] = semantic_regions

    socket_count = 0
    unprovenanced_sockets: list[dict[str, Any]] = []
    for socket in tile.get("prop_sockets_local", []):
        if not isinstance(socket, dict):
            continue
        try:
            point = Point(float(socket["lx"]), float(socket["ly"]))
        except (KeyError, TypeError, ValueError):
            continue
        if not window.covers(point):
            continue
        socket_count += 1
        if not str(socket.get("source_layer") or ""):
            unprovenanced_sockets.append({"socket": str(socket.get("socket") or ""), "lx": point.x, "ly": point.y})
    coverage["prop_sockets"] = {"count": socket_count, "without_source_provenance": len(unprovenanced_sockets)}

    elevation = _probe_elevation(tile, window, dem_path=Path(dem_path) if dem_path else None, samples=elevation_samples)
    coverage["elevation"] = elevation
    if missing_building_ids:
        issues.append(_issue("high", "building_without_source_identifier",
                             "A visible building has no source identifier and cannot be traced for correction.",
                             count=missing_building_ids))
    if unprovenanced_sockets:
        issues.append(_issue("high", "prop_without_source_provenance",
                             "A prop is present without a recorded source layer; it must be removed or documented.",
                             sockets=unprovenanced_sockets))
    if not elevation["available"]:
        issues.append(_issue("blocker", "elevation_source_unavailable",
                             "Bare-earth terrain is unavailable for this sample; do not generate a flat fallback.",
                             reason=elevation.get("reason")))
    if profile == "urban_street":
        if not road_lines:
            issues.append(_issue("high", "missing_road_topology", "Urban-street sample has no official centreline evidence."))
        if coverage["road_pavements"]["area_m2"] <= 0.01:
            issues.append(_issue("blocker", "road_boundary_unverified",
                                 "Road centreline exists without surveyed pavement polygons; do not buffer a guessed asphalt road."))
        if coverage["sidewalks"]["area_m2"] <= 0.01:
            issues.append(_issue("blocker", "sidewalk_boundary_unverified",
                                 "Urban-street sample has no authoritative sidewalk polygon; do not invent a walking surface."))
        unknown = coverage["source_ground_coverage"]
        if (unknown["unclassified_m2"] > MAX_UNCLASSIFIED_GROUND_M2
                and unknown["unclassified_fraction"] > MAX_UNCLASSIFIED_GROUND_FRACTION):
            issues.append(_issue(
                "blocker", "unclassified_ground_surface",
                "Urban-street sample leaves visible ground without an authoritative surface class; do not emit a generic grass/asphalt fallback.",
                **unknown,
            ))

    reference, reference_issues = _reference_status(building_ids, reference_manifest)
    issues.extend(reference_issues)
    geometry_failed = any(item["severity"] in {"blocker", "high"} for item in issues)
    # Medium facade-reference findings intentionally hold visual acceptance,
    # but a source-valid sample remains useful for the one-hour geometry pass.
    return {
        "schema_version": 1,
        "purpose": "30-50m source-reliability gate; no procedural fallback is accepted",
        "timebox_minutes": 60,
        "sample": {
            "tile_id": int(tile_id), "profile": profile, "center_local_xy_m": [round(cx, 3), round(cy, 3)],
            "span_m": float(span_m), "bounds_local_xy_m": [round(value, 3) for value in window.bounds],
        },
        "coverage": coverage,
        "geometry_status": "rejected" if geometry_failed else "source_geometry_ready",
        "visual_reference_status": reference["status"],
        "release_status": "hold_for_rendered_qa",
        "acceptance": {
            "source_geometry": "pass" if not geometry_failed else "fail",
            "visual_fidelity": "not_accepted_by_this_report",
            "next_required_step": "create_playable_sample_then_capture_and_triage_in_fivem",
        },
        "facade_reference": reference,
        "issues": sorted(issues, key=lambda item: ({"blocker": 0, "high": 1, "medium": 2, "low": 3}[item["severity"]], item["code"])),
    }


def write_sample_report(report: dict[str, Any], path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def _read_json(path: Path | None) -> dict[str, Any] | None:
    if path is None:
        return None
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Reject unverified 30-50m NYC source samples before export.")
    parser.add_argument("--features", type=Path, required=True, help="Scoped tile_features.pkl")
    parser.add_argument("--tile-id", type=int, required=True)
    parser.add_argument("--center-x", type=float, required=True, help="Tile-local X metres")
    parser.add_argument("--center-y", type=float, required=True, help="Tile-local Y metres")
    parser.add_argument("--span-m", type=float, default=50.0)
    parser.add_argument("--profile", choices=("urban_street", "open_space"), default="urban_street")
    parser.add_argument("--dem", type=Path, help="Official NYC bare-earth raster; no terrain fallback is used.")
    parser.add_argument("--facade-references", type=Path, help="Optional lawful-reference manifest; metadata only, never image content.")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT / "sample_gate.json")
    parser.add_argument("--fail-on-reject", action="store_true")
    args = parser.parse_args()
    report = evaluate_sample(
        load_tile_features_index(args.features), tile_id=args.tile_id, center_xy=(args.center_x, args.center_y),
        span_m=args.span_m, profile=args.profile, dem_path=args.dem,
        reference_manifest=_read_json(args.facade_references),
    )
    path = write_sample_report(report, args.out)
    summary = {"out": str(path), "geometry_status": report["geometry_status"],
               "visual_reference_status": report["visual_reference_status"], "issues": len(report["issues"])}
    print(json.dumps(summary, sort_keys=True))
    if args.fail_on_reject and report["geometry_status"] != "source_geometry_ready":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
