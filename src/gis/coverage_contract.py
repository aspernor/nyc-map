"""Build a deterministic, exhaustive visual-QA coverage contract.

This module does not pretend that a handful of cluster screenshots is enough
to validate a city.  It produces a compact *proof plan* for every compiled
140 m tile: source checks, broad aerial views, and low camera sweeps whose
sample footprints cover the entire tile at a declared ground resolution.

The sweep representation is deliberately line based rather than one JSON row
per frame.  A one-metre review of a city can contain millions of frames;
recording those as individual records would make the planner itself the
bottleneck.  A capture worker expands a line to frames or video samples and
must mark the line complete before the tile can be accepted.
"""
from __future__ import annotations

import argparse
import json
import math
import pickle
from pathlib import Path
from typing import Any


DEFAULT_MASTER_IR = Path(r"D:\nyc-map-build\master_ir")
DEFAULT_OUT = Path(r"D:\nyc-map-build\qa\coverage_contract")
DEFAULT_REFERENCE_FEATURES = Path(r"D:\nyc-map-build\raw_data\nyc\tile_features_v1.pkl")
TILE_SPAN_M = 140.0


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _tile_meta(manifest_path: Path, raw_tile: dict[str, Any]) -> dict[str, Any]:
    rel = str(raw_tile.get("hd_meta") or "")
    path = manifest_path.parent / rel
    if not rel or not path.is_file():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _load_reference_features(path: Path | None) -> dict[int, dict[str, Any]]:
    """Load the project's locally generated, open-data feature index.

    The source index contains Planimetric/OSM-derived building, sidewalk,
    parking, grass, court, tree, and street-furniture geometry.  It is trusted
    project build data, not a user-supplied pickle.  A missing index leaves a
    clear ``unavailable`` marker in the contract rather than inventing a
    reference layout.
    """
    if path is None or not Path(path).is_file():
        return {}
    try:
        with Path(path).open("rb") as handle:
            raw = pickle.load(handle)
    except (OSError, ValueError, pickle.UnpicklingError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _polygon_area(item: Any) -> float:
    """Return a simple ring area in square metres for compact reference rows."""
    if not isinstance(item, dict) or not isinstance(item.get("outer"), list):
        return 0.0
    points = item["outer"]
    if len(points) < 3:
        return 0.0
    try:
        pairs = [(float(point[0]), float(point[1])) for point in points if len(point) >= 2]
    except (TypeError, ValueError):
        return 0.0
    if len(pairs) < 3:
        return 0.0
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(pairs, pairs[1:] + pairs[:1]))) / 2.0


def _reference_expectations(reference: dict[str, Any] | None) -> dict[str, Any]:
    """Turn 1:1 source geometry into explicit render-comparison obligations."""
    if not isinstance(reference, dict):
        return {"available": False, "reason": "reference feature index unavailable"}
    area_keys = ("sidewalks", "parking_lots", "athletic_courts", "grass_lawns")
    reference_sockets = [item for item in (reference.get("prop_sockets_local") or []) if isinstance(item, dict)]
    tree_sockets = [item for item in reference_sockets if str(item.get("socket", "")).startswith("tree_")]
    counts = {
        "buildings": len(reference.get("buildings") or []),
        "trees": len(reference.get("trees") or []) + len(tree_sockets),
        "street_furniture": len(reference_sockets) - len(tree_sockets),
    }
    area_m2 = {key: round(sum(_polygon_area(item) for item in (reference.get(key) or [])), 2) for key in area_keys}
    required_classes = [key for key, area in area_m2.items() if area > 0.25]
    if counts["buildings"]:
        required_classes.append("buildings")
    if counts["trees"]:
        required_classes.append("trees")
    if counts["street_furniture"]:
        required_classes.append("street_furniture")
    return {
        "available": True,
        "counts": counts,
        "area_m2": area_m2,
        "required_visible_classes": required_classes,
        "comparison_rule": "For every ground cell covered by a capture footprint, AI must compare rendered class/placement against these open-data reference geometries and report deviations with a coordinate.",
    }


def _source_reference_findings(meta: dict[str, Any], reference: dict[str, Any]) -> list[dict[str, str]]:
    """Flag compiler output that cannot represent its real-data target.

    These checks are intentionally conservative.  They do not guess where a
    missing feature belongs; they prevent a generic tile fallback from being
    mistaken for an inspected, faithful map.  The rendered screenshot in the
    QA loop is then evidence for the precise repair.
    """
    if not reference.get("available"):
        return []
    materials = {str(item).lower() for item in meta.get("materials", [])}
    sockets = [item for item in meta.get("prop_sockets", []) if isinstance(item, dict)]
    counts = reference.get("counts", {})
    areas = reference.get("area_m2", {})
    findings: list[dict[str, str]] = []
    required_materials = (
        ("sidewalks", "ground_concrete", "missing_reference_sidewalk_surface"),
        ("parking_lots", "ground_parking", "missing_reference_parking_surface"),
        ("grass_lawns", "ground_grass", "missing_reference_grass_surface"),
    )
    for feature, material_hint, code in required_materials:
        if float(areas.get(feature, 0.0)) > 0.25 and not any(material_hint in item for item in materials):
            findings.append({
                "severity": "high", "code": code,
                "message": f"Reference contains {areas[feature]:.1f} m² of {feature}, but emitted materials have no {material_hint} surface.",
            })
    if int(counts.get("trees", 0)) and not any(str(item.get("socket", "")).startswith("tree_") for item in sockets):
        findings.append({
            "severity": "high", "code": "missing_reference_tree_sockets",
            "message": f"Reference contains {counts['trees']} surveyed trees, but the emitted tile has no tree sockets.",
        })
    signal_count = sum(1 for item in sockets if item.get("socket") == "traffic_signal_ny")
    # The current reference index deliberately does not fabricate signal data.
    # A fixed count generated on every tile is therefore not defensible as an
    # intersection placement and must be visually/data reviewed.
    if signal_count:
        findings.append({
            "severity": "high", "code": "traffic_signals_without_intersection_reference",
            "message": f"Tile emits {signal_count} traffic signals without an intersection-level source placement.",
        })
    return findings


def _aerial_views(slice_id: str, tile_id: int, origin: tuple[float, float, float]) -> list[dict[str, Any]]:
    """Five stable wide views that reveal land-use and gross mesh defects."""
    x, y, z = origin
    key = f"{slice_id}__tile_{tile_id}"
    return [
        {"id": f"{key}__aerial_top", "kind": "aerial_top", "camera": {"x": x, "y": y, "z": z + 250.0, "pitch": -90.0, "heading": 0.0, "fov": 34.0}},
        *[
            {
                "id": f"{key}__aerial_{name}",
                "kind": f"aerial_{name}",
                "camera": {"x": x + dx * 170.0, "y": y + dy * 170.0, "z": z + 115.0,
                           "pitch": -25.0, "heading": heading, "fov": 56.0},
            }
            for name, dx, dy, heading in (
                ("north", 0.0, 1.0, 180.0), ("east", 1.0, 0.0, 270.0),
                ("south", 0.0, -1.0, 0.0), ("west", -1.0, 0.0, 90.0),
            )
        ],
    ]


def _sweep_lines(
    slice_id: str,
    tile_id: int,
    origin: tuple[float, float, float],
    *,
    span_m: float,
    swath_m: float,
    sample_spacing_m: float,
    eye_height_m: float,
) -> list[dict[str, Any]]:
    """Return alternating X/Y pedestrian-camera sweeps covering a tile.

    X sweeps inspect north/south-facing detail and Y sweeps inspect east/west
    detail.  Alternating travel directions make the generated footage useful
    even when the capture client has only a forward-looking camera.
    """
    if swath_m <= 0 or sample_spacing_m <= 0:
        raise ValueError("swath_m and sample_spacing_m must be positive")
    x, y, z = origin
    half = span_m / 2.0
    # Centre the coverage bands; the outermost footprint extends beyond tile
    # edges, ensuring there is no uncovered edge strip.
    band_count = max(1, math.ceil(span_m / swath_m))
    bands = [(-half + (index + 0.5) * span_m / band_count) for index in range(band_count)]
    samples_per_line = math.ceil(span_m / sample_spacing_m) + 1
    key = f"{slice_id}__tile_{tile_id}"
    lines: list[dict[str, Any]] = []
    for axis, heading_forward, heading_reverse in (("x", 90.0, 270.0), ("y", 0.0, 180.0)):
        for index, offset in enumerate(bands):
            forward = index % 2 == 0
            if axis == "x":
                start = (x - half, y + offset, z + eye_height_m)
                end = (x + half, y + offset, z + eye_height_m)
            else:
                start = (x + offset, y - half, z + eye_height_m)
                end = (x + offset, y + half, z + eye_height_m)
            if not forward:
                start, end = end, start
            lines.append({
                "id": f"{key}__street_{axis}_{index:02d}",
                "kind": "pedestrian_sweep",
                "axis": axis,
                "start": [round(v, 3) for v in start],
                "end": [round(v, 3) for v in end],
                "heading_deg": heading_forward if forward else heading_reverse,
                "pitch_deg": -4.0,
                "fov_deg": 78.0,
                "sample_spacing_m": sample_spacing_m,
                "sample_count": samples_per_line,
                "ground_swath_m": span_m / band_count,
                "coverage": "full_tile_ground_axis_pass",
            })
    return lines


def build_coverage_contract(
    master_ir_root: Path = DEFAULT_MASTER_IR,
    *,
    tile_span_m: float = TILE_SPAN_M,
    ground_resolution_m: float = 1.0,
    sweep_swath_m: float = 20.0,
    eye_height_m: float = 1.7,
    reference_features_path: Path | None = DEFAULT_REFERENCE_FEATURES,
) -> dict[str, Any]:
    """Build a city-wide review contract without starting FiveM.

    ``ground_resolution_m`` is the required spacing between observations along
    each sweep.  ``sweep_swath_m`` is the camera's certified cross-track
    footprint.  Together they give a measurable coverage promise rather than
    an informal claim that the city was "looked over".
    """
    if tile_span_m <= 0 or ground_resolution_m <= 0 or sweep_swath_m <= 0:
        raise ValueError("coverage dimensions must be positive")
    root = Path(master_ir_root)
    reference_features = _load_reference_features(reference_features_path)
    tiles: list[dict[str, Any]] = []
    aerial: list[dict[str, Any]] = []
    sweeps: list[dict[str, Any]] = []

    # Callers commonly QA one standalone scope directly.  Accept both that
    # slice directory and a parent containing many slices; silently producing
    # an empty "coverage" report for the former defeats the whole audit.
    manifest_paths = ([root / "slice_manifest.json"] if (root / "slice_manifest.json").is_file()
                      else sorted(root.glob("*/slice_manifest.json")))
    for manifest_path in manifest_paths:
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(manifest, dict):
            continue
        slice_id = str(manifest.get("slice_id") or manifest_path.parent.name)
        for raw in manifest.get("tiles", []):
            if not isinstance(raw, dict) or "tile_id" not in raw:
                continue
            origin_raw = raw.get("world_origin") or (0.0, 0.0, 0.0)
            origin = tuple(_number(origin_raw[index] if len(origin_raw) > index else 0.0) for index in range(3))
            tile_id = int(raw["tile_id"])
            meta = _tile_meta(manifest_path, raw)
            reference = _reference_expectations(reference_features.get(tile_id))
            preflight_findings = _source_reference_findings(meta, reference)
            tile_aerial = _aerial_views(slice_id, tile_id, origin)
            tile_sweeps = _sweep_lines(slice_id, tile_id, origin, span_m=tile_span_m, swath_m=sweep_swath_m,
                                       sample_spacing_m=ground_resolution_m, eye_height_m=eye_height_m)
            sockets = meta.get("prop_sockets") if isinstance(meta.get("prop_sockets"), list) else []
            stats = meta.get("stats") if isinstance(meta.get("stats"), dict) else {}
            priority = 1
            if int(raw.get("infra_span_count") or 0) > 0:
                priority += 3
            if any(isinstance(item, dict) and item.get("socket") == "traffic_signal_ny" for item in sockets):
                priority += 2
            if int(stats.get("building_count") or 0) >= 8:
                priority += 1
            record = {
                "id": f"{slice_id}__tile_{tile_id}",
                "slice_id": slice_id,
                "tile_id": tile_id,
                "world_origin": [round(value, 3) for value in origin],
                "ground_bounds_xy": [round(origin[0] - tile_span_m / 2, 3), round(origin[1] - tile_span_m / 2, 3),
                                     round(origin[0] + tile_span_m / 2, 3), round(origin[1] + tile_span_m / 2, 3)],
                "required_ground_cells": math.ceil(tile_span_m / ground_resolution_m) ** 2,
                "aerial_view_ids": [view["id"] for view in tile_aerial],
                "sweep_ids": [line["id"] for line in tile_sweeps],
                "required_street_samples": sum(int(line["sample_count"]) for line in tile_sweeps),
                "priority": priority,
                "semantic_risks": {
                    "building_count": int(stats.get("building_count") or 0),
                    "has_ground_quad": bool(stats.get("has_ground_quad")),
                    "infrastructure_spans": int(raw.get("infra_span_count") or 0),
                    "prop_socket_count": len(sockets),
                    "traffic_signal_count": sum(1 for item in sockets if isinstance(item, dict) and item.get("socket") == "traffic_signal_ny"),
                },
                "real_world_reference": reference,
                "preflight_findings": preflight_findings,
                "acceptance": {
                    "source_geometry_audit": "pass_or_documented_exception",
                    "compiled_collision_audit": "pass_or_documented_exception",
                    "aerial_views": "all_captured_and_triaged",
                    "pedestrian_sweeps": "all_samples_captured_and_triaged",
                    "unaccepted_high_or_blocker": 0,
                },
            }
            tiles.append(record)
            aerial.extend(tile_aerial)
            sweeps.extend(tile_sweeps)

    tiles.sort(key=lambda item: (-item["priority"], item["slice_id"], item["tile_id"]))
    high_findings = sum(sum(1 for finding in item["preflight_findings"] if finding["severity"] == "high") for item in tiles)
    return {
        "schema_version": 1,
        "title": "City AI Visual QA Coverage Contract",
        "coordinate_system": "FiveM world metres; camera coordinates are explicit",
        "coverage_policy": {
            "tile_span_m": tile_span_m,
            "required_ground_resolution_m": ground_resolution_m,
            "sweep_ground_swath_m": sweep_swath_m,
            "camera_eye_height_m": eye_height_m,
            "rule": "A tile is not accepted until every scheduled aerial view and pedestrian-sweep sample is captured, triaged, and has no unaccepted blocker/high finding.",
        },
        "reference_data": {
            "available": bool(reference_features),
            "path": str(reference_features_path) if reference_features_path else None,
            "scope": "Open-data Planimetric/OSM-derived per-tile geometry. It is an explicit target for visual comparison, not a claim that an unlicensed image source was used.",
        },
        "tiles": tiles,
        "aerial_views": aerial,
        "pedestrian_sweeps": sweeps,
        "summary": {
            "tiles": len(tiles),
            "aerial_frames": len(aerial),
            "ground_cells_at_required_resolution": sum(item["required_ground_cells"] for item in tiles),
            "pedestrian_frame_samples": sum(item["required_street_samples"] for item in tiles),
            "high_priority_tiles": sum(item["priority"] >= 4 for item in tiles),
            "source_reference_high_findings": high_findings,
        },
    }


def write_coverage_contract(contract: dict[str, Any], out_dir: Path = DEFAULT_OUT) -> Path:
    """Write the compact contract consumed by capture and AI-triage workers."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "coverage_contract.json"
    path.write_text(json.dumps(contract, indent=2) + "\n", encoding="utf-8")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a deterministic AI visual-QA coverage contract.")
    parser.add_argument("--master-ir", type=Path, default=DEFAULT_MASTER_IR)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--tile-span-m", type=float, default=TILE_SPAN_M)
    parser.add_argument("--ground-resolution-m", type=float, default=1.0)
    parser.add_argument("--sweep-swath-m", type=float, default=20.0)
    parser.add_argument("--eye-height-m", type=float, default=1.7)
    parser.add_argument("--reference-features", type=Path, default=DEFAULT_REFERENCE_FEATURES,
                        help="Trusted local per-tile open-data feature index; omit with --no-reference-features.")
    parser.add_argument("--no-reference-features", action="store_true")
    args = parser.parse_args()
    contract = build_coverage_contract(args.master_ir, tile_span_m=args.tile_span_m,
                                       ground_resolution_m=args.ground_resolution_m,
                                       sweep_swath_m=args.sweep_swath_m, eye_height_m=args.eye_height_m,
                                       reference_features_path=None if args.no_reference_features else args.reference_features)
    path = write_coverage_contract(contract, args.out_dir)
    print(json.dumps({"path": str(path), **contract["summary"]}, indent=2))


if __name__ == "__main__":
    main()
