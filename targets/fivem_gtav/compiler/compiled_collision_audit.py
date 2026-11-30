"""Offline QA that compares Master-IR HD GLBs to compiled static YBN collision.

The FiveM runtime is not required.  Each HD GLB is measured in its local
game-space coordinates, shifted by the tile's manifest world origin, and then
compared with the bounds stored in the compiled YBN.  This catches the class of
bug that previously stacked every tile's collision at the world origin.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import struct
from pathlib import Path
from typing import Any

from fivefury.resource import split_rsc7_sections


DEFAULT_MASTER_IR = Path(r"D:\nyc-map-build\master_ir")
DEFAULT_FIVEM_OUT = Path(r"D:\nyc-map-build\fivem_out\resources")
DEFAULT_REPORT = Path(r"D:\nyc-map-build\qa\compiled_collision_audit.json")


def _origin(raw: Any) -> tuple[float, float, float]:
    if not isinstance(raw, (list, tuple)) or len(raw) < 2:
        raise ValueError(f"Invalid tile world origin: {raw!r}")
    return float(raw[0]), float(raw[1]), float(raw[2]) if len(raw) >= 3 else 0.0


def read_ybn_root_bounds(path: Path) -> tuple[tuple[float, float, float], tuple[float, float, float], int]:
    """Read the root YBN AABB without materializing its often-large triangle BVH.

    The root phBound stores max at system offset ``0x20``, min at ``0x30``, and the composite
    active-child count at ``0xA2``.  ``split_rsc7_sections`` still validates/decompresses the
    RSC7 resource, but avoids parsing every collision vertex and triangle as ``read_ybn`` does.
    """
    _header, system_data, _graphics = split_rsc7_sections(Path(path).read_bytes())
    if len(system_data) < 0xA4:
        raise ValueError(f"YBN system data is too short: {path}")
    actual_max = struct.unpack_from("<3f", system_data, 0x20)
    actual_min = struct.unpack_from("<3f", system_data, 0x30)
    child_count = struct.unpack_from("<H", system_data, 0xA2)[0]
    return tuple(float(v) for v in actual_min), tuple(float(v) for v in actual_max), int(child_count)


def _identity() -> tuple[float, ...]:
    return (1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)


def _matmul(left: tuple[float, ...], right: tuple[float, ...]) -> tuple[float, ...]:
    return tuple(sum(left[row * 4 + k] * right[k * 4 + col] for k in range(4)) for row in range(4) for col in range(4))


def _node_matrix(node: dict[str, Any]) -> tuple[float, ...]:
    """glTF node transform as a compact row-major matrix."""
    raw = node.get("matrix")
    if isinstance(raw, list) and len(raw) == 16:
        # glTF stores matrices column-major.
        return tuple(float(raw[col * 4 + row]) for row in range(4) for col in range(4))
    tx, ty, tz = (float(v) for v in (node.get("translation") or (0.0, 0.0, 0.0)))
    sx, sy, sz = (float(v) for v in (node.get("scale") or (1.0, 1.0, 1.0)))
    qx, qy, qz, qw = (float(v) for v in (node.get("rotation") or (0.0, 0.0, 0.0, 1.0)))
    norm = math.sqrt(qx * qx + qy * qy + qz * qz + qw * qw) or 1.0
    qx, qy, qz, qw = qx / norm, qy / norm, qz / norm, qw / norm
    return (
        (1 - 2 * (qy * qy + qz * qz)) * sx, 2 * (qx * qy - qz * qw) * sy, 2 * (qx * qz + qy * qw) * sz, tx,
        2 * (qx * qy + qz * qw) * sx, (1 - 2 * (qx * qx + qz * qz)) * sy, 2 * (qy * qz - qx * qw) * sz, ty,
        2 * (qx * qz - qy * qw) * sx, 2 * (qy * qz + qx * qw) * sy, (1 - 2 * (qx * qx + qy * qy)) * sz, tz,
        0.0, 0.0, 0.0, 1.0,
    )


def _transform(matrix: tuple[float, ...], point: tuple[float, float, float]) -> tuple[float, float, float]:
    x, y, z = point
    return (
        matrix[0] * x + matrix[1] * y + matrix[2] * z + matrix[3],
        matrix[4] * x + matrix[5] * y + matrix[6] * z + matrix[7],
        matrix[8] * x + matrix[9] * y + matrix[10] * z + matrix[11],
    )


def _read_glb_json(path: Path) -> dict[str, Any]:
    raw = Path(path).read_bytes()
    if len(raw) < 20:
        raise ValueError(f"GLB is truncated: {path}")
    magic, version, _length = struct.unpack_from("<III", raw, 0)
    if magic != 0x46546C67 or version != 2:
        raise ValueError(f"Not a glTF 2.0 binary: {path}")
    json_len, chunk_type = struct.unpack_from("<II", raw, 12)
    if chunk_type != 0x4E4F534A:
        raise ValueError(f"GLB JSON chunk missing: {path}")
    return json.loads(raw[20:20 + json_len])


def _mesh_nodes(document: dict[str, Any]) -> list[tuple[int, tuple[float, ...]]]:
    nodes = document.get("nodes") or []
    scenes = document.get("scenes") or []
    scene_index = int(document.get("scene", 0) or 0)
    roots = scenes[scene_index].get("nodes", []) if scenes and scene_index < len(scenes) else list(range(len(nodes)))
    output: list[tuple[int, tuple[float, ...]]] = []

    def visit(index: int, parent: tuple[float, ...]) -> None:
        node = nodes[index]
        world = _matmul(parent, _node_matrix(node))
        if "mesh" in node:
            output.append((int(node["mesh"]), world))
        for child in node.get("children") or []:
            visit(int(child), world)

    for root in roots:
        visit(int(root), _identity())
    return output


def expected_ybn_bounds(glb_path: Path, world_origin: tuple[float, float, float]) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Return expected world-space GTA Z-up bounds without decoding every GLB vertex.

    Our exporter writes accessor POSITION extrema for every primitive.  Transforming the eight
    extrema corners gives an exact bounding box after any node transform, while avoiding the
    multi-minute general-purpose mesh loader path for a 1,260-tile city audit.
    """
    document = _read_glb_json(glb_path)
    meshes, accessors = document.get("meshes") or [], document.get("accessors") or []
    gta_points: list[tuple[float, float, float]] = []
    for mesh_index, matrix in _mesh_nodes(document):
        for primitive in meshes[mesh_index].get("primitives") or []:
            position_index = (primitive.get("attributes") or {}).get("POSITION")
            if position_index is None:
                continue
            accessor = accessors[int(position_index)]
            low, high = accessor.get("min"), accessor.get("max")
            if not (isinstance(low, list) and isinstance(high, list) and len(low) == len(high) == 3):
                raise ValueError(f"POSITION accessor has no extrema: {glb_path}")
            for x in (float(low[0]), float(high[0])):
                for y in (float(low[1]), float(high[1])):
                    for z in (float(low[2]), float(high[2])):
                        gx, gy, gz = _transform(matrix, (x, y, z))
                        gta_points.append((gx, -gz, gy))  # glTF Y-up -> GTA Z-up
    if not gta_points:
        raise ValueError(f"GLB has no POSITION primitives: {glb_path}")
    ox, oy, oz = world_origin
    return (
        (min(p[0] for p in gta_points) + ox, min(p[1] for p in gta_points) + oy, min(p[2] for p in gta_points) + oz),
        (max(p[0] for p in gta_points) + ox, max(p[1] for p in gta_points) + oy, max(p[2] for p in gta_points) + oz),
    )


def compare_bounds(
    expected_min: tuple[float, float, float], expected_max: tuple[float, float, float],
    actual_min: tuple[float, float, float], actual_max: tuple[float, float, float],
    *, tolerance_m: float = 0.05,
) -> dict[str, Any] | None:
    """Return a serializable mismatch, or ``None`` when compiled collision matches."""
    deltas_min = [actual_min[i] - expected_min[i] for i in range(3)]
    deltas_max = [actual_max[i] - expected_max[i] for i in range(3)]
    max_delta = max(abs(value) for value in (*deltas_min, *deltas_max))
    if max_delta <= tolerance_m:
        return None
    return {
        "expected_min": [round(value, 3) for value in expected_min],
        "expected_max": [round(value, 3) for value in expected_max],
        "actual_min": [round(value, 3) for value in actual_min],
        "actual_max": [round(value, 3) for value in actual_max],
        "delta_min": [round(value, 3) for value in deltas_min],
        "delta_max": [round(value, 3) for value in deltas_max],
        "max_delta_m": round(max_delta, 4),
    }


def _stream_dir(resource_dir: Path) -> Path | None:
    for name in ("stream_enhanced", "stream"):
        candidate = resource_dir / name
        if candidate.is_dir():
            return candidate
    return None


def _resource_asset_namespace(resource_dir: Path) -> str:
    """Return the bounded content namespace recorded by the FiveM compiler.

    Fresh hot-reload builds deliberately version every RAGE asset identity,
    including static HD collision.  The audit must resolve the exact emitted
    YBN filename rather than assuming legacy ``block_<id>_hd.ybn`` names.
    Missing or malformed reports are treated as an unnamespaced legacy build.
    """
    report_path = Path(resource_dir) / "build_report.json"
    if not report_path.is_file():
        return ""
    try:
        raw = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    value = raw.get("asset_namespace") if isinstance(raw, dict) else None
    if not isinstance(value, str):
        return ""
    return re.sub(r"[^a-z0-9_]+", "_", value.strip().lower()).strip("_")[:12]


def _compiled_hd_ybn_path(
    stream_dir: Path,
    tile: dict[str, Any],
    tile_id: int,
    asset_namespace: str,
) -> Path:
    """Resolve the HD collision filename using the compiler's primary naming rule.

    Normal city tiles use ``block_<tile_id>_hd``.  QA slices can deliberately
    preserve a descriptive GLB stem instead, so the audit must use the emitted
    HD archetype convention rather than inventing a legacy block name.
    ``hd_archetype`` is an explicit override when a manifest supplies one.
    """
    raw_name = str(tile.get("hd_archetype") or Path(str(tile.get("hd_glb") or "")).stem)
    stem = re.sub(r"[^a-z0-9_]+", "_", raw_name.strip().lower()).strip("_")
    if not stem or stem in {"hd", "block"}:
        stem = f"block_{tile_id}_hd"
    if asset_namespace:
        stem = f"{stem}_{asset_namespace}"
    return Path(stream_dir) / f"{stem}.ybn"


def audit_compiled_slice(
    manifest_path: Path,
    resource_dir: Path,
    *,
    tolerance_m: float = 0.05,
) -> dict[str, Any]:
    """Audit one explicit Master-IR slice/resource pair.

    QA candidates intentionally use unique resource-directory names to avoid
    FiveM's retained-art cache.  The older root scanner inferred a resource
    name from the slice ID and therefore could not prove collision for those
    candidates.  This explicit pairing validates the exact bytes that will be
    staged, before a client needs to join.
    """
    manifest_path, resource_dir = Path(manifest_path), Path(resource_dir)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise ValueError(f"slice manifest must be a JSON object: {manifest_path}")
    slice_id = str(manifest.get("slice_id") or manifest_path.parent.name)
    stream_dir = _stream_dir(resource_dir)
    issues: list[dict[str, Any]] = []
    checked = 0
    if stream_dir is None:
        issues.append({"severity": "error", "code": "missing_stream_dir", "slice_id": slice_id,
                       "message": "Compiled resource has no stream directory.", "resource": str(resource_dir)})
    else:
        asset_namespace = _resource_asset_namespace(resource_dir)
        for tile in manifest.get("tiles", []):
            if not isinstance(tile, dict):
                continue
            tile_id = int(tile.get("tile_id"))
            glb_path = manifest_path.parent / str(tile.get("hd_glb") or "")
            ybn_path = _compiled_hd_ybn_path(stream_dir, tile, tile_id, asset_namespace)
            common = {"slice_id": slice_id, "tile_id": tile_id, "glb": str(glb_path), "ybn": str(ybn_path)}
            if not glb_path.is_file():
                issues.append({"severity": "error", "code": "missing_glb", "message": "HD GLB is missing.", **common})
                continue
            if not ybn_path.is_file():
                issues.append({"severity": "error", "code": "missing_ybn", "message": "Compiled HD collision is missing.", **common})
                continue
            try:
                expected_min, expected_max = expected_ybn_bounds(glb_path, _origin(tile.get("world_origin")))
                actual_min, actual_max, child_count = read_ybn_root_bounds(ybn_path)
                if child_count < 1:
                    issues.append({"severity": "error", "code": "empty_ybn", "message": "Compiled collision has no child bounds.", **common})
                    continue
            except Exception as exc:
                issues.append({"severity": "error", "code": "unreadable_artifact", "message": str(exc), **common})
                continue
            checked += 1
            mismatch = compare_bounds(expected_min, expected_max, actual_min, actual_max, tolerance_m=tolerance_m)
            if mismatch is not None:
                issues.append({"severity": "error", "code": "collision_bounds_mismatch",
                               "message": "Compiled collision bounds do not match the world-space HD GLB.", **common, **mismatch})
    issues.sort(key=lambda issue: (issue["slice_id"], int(issue.get("tile_id", -1)), issue["code"]))
    return {
        "schema_version": 1,
        "scope": "explicit_master_ir_hd_glb_vs_fivem_ybn",
        "manifest": str(manifest_path),
        "resource": str(resource_dir),
        "tolerance_m": tolerance_m,
        "slices": 1,
        "checked_tiles": checked,
        "summary": {
            "errors": sum(issue["severity"] == "error" for issue in issues),
            "warnings": sum(issue["severity"] == "warning" for issue in issues),
            "issues": len(issues),
        },
        "issues": issues,
    }


def audit_compiled_collision(
    master_ir_root: Path = DEFAULT_MASTER_IR,
    fivem_resources_root: Path = DEFAULT_FIVEM_OUT,
    *, tolerance_m: float = 0.05,
) -> dict[str, Any]:
    """Audit every currently exported Master-IR slice against its compiled YBNs."""
    master_ir_root, fivem_resources_root = Path(master_ir_root), Path(fivem_resources_root)
    issues: list[dict[str, Any]] = []
    checked = 0
    slices = 0
    for manifest_path in sorted(master_ir_root.glob("*/slice_manifest.json")):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        slice_id = str(manifest.get("slice_id") or manifest_path.parent.name)
        resource_dir = fivem_resources_root / f"city_map_{slice_id}"
        stream_dir = _stream_dir(resource_dir)
        if stream_dir is None:
            # Master IR can retain local proof/test slices after their FiveM
            # resources have been deliberately archived (for example the old
            # overlapping Midtown/DUMBO smoke-test chunks).  They are not a
            # collision failure for the deployed city.
            issues.append({"severity": "warning", "code": "not_deployed_slice", "slice_id": slice_id,
                           "message": "Master-IR slice has no deployed FiveM resource, so it was not collision-audited."})
            continue
        slices += 1
        asset_namespace = _resource_asset_namespace(resource_dir)
        for tile in manifest.get("tiles", []):
            if not isinstance(tile, dict):
                continue
            tile_id = int(tile.get("tile_id"))
            glb_raw = tile.get("hd_glb")
            glb_path = manifest_path.parent / str(glb_raw)
            ybn_path = _compiled_hd_ybn_path(stream_dir, tile, tile_id, asset_namespace)
            common = {"slice_id": slice_id, "tile_id": tile_id, "glb": str(glb_path), "ybn": str(ybn_path)}
            if not glb_path.is_file():
                issues.append({"severity": "error", "code": "missing_glb", "message": "HD GLB is missing.", **common})
                continue
            if not ybn_path.is_file():
                issues.append({"severity": "error", "code": "missing_ybn", "message": "Compiled HD collision is missing.", **common})
                continue
            try:
                expected_min, expected_max = expected_ybn_bounds(glb_path, _origin(tile.get("world_origin")))
                actual_min, actual_max, child_count = read_ybn_root_bounds(ybn_path)
                if child_count < 1:
                    issues.append({"severity": "error", "code": "empty_ybn", "message": "Compiled collision has no child bounds.", **common})
                    continue
            except Exception as exc:  # report corrupt source/target files without stopping the city scan
                issues.append({"severity": "error", "code": "unreadable_artifact", "message": str(exc), **common})
                continue
            checked += 1
            mismatch = compare_bounds(expected_min, expected_max, actual_min, actual_max, tolerance_m=tolerance_m)
            if mismatch is not None:
                issues.append({"severity": "error", "code": "collision_bounds_mismatch",
                               "message": "Compiled collision bounds do not match the world-space HD GLB.", **common, **mismatch})

    issues.sort(key=lambda issue: (issue["slice_id"], int(issue.get("tile_id", -1)), issue["code"]))
    return {
        "schema_version": 1,
        "scope": "master_ir_hd_glb_vs_fivem_ybn",
        "tolerance_m": tolerance_m,
        "slices": slices,
        "checked_tiles": checked,
        "summary": {
            "errors": sum(issue["severity"] == "error" for issue in issues),
            "warnings": sum(issue["severity"] == "warning" for issue in issues),
            "issues": len(issues),
        },
        "issues": issues,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit compiled YBN collision against Master-IR GLBs without FiveM.")
    parser.add_argument("--master-ir", type=Path, default=DEFAULT_MASTER_IR)
    parser.add_argument("--resources", type=Path, default=DEFAULT_FIVEM_OUT)
    parser.add_argument("--slice-manifest", type=Path,
                        help="Explicit Master-IR slice_manifest.json for a cache-busted QA candidate.")
    parser.add_argument("--resource", type=Path,
                        help="Explicit compiled city_map_* resource paired with --slice-manifest.")
    parser.add_argument("--out", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--tolerance-m", type=float, default=0.05)
    parser.add_argument("--fail-on-error", action="store_true")
    args = parser.parse_args()
    if bool(args.slice_manifest) != bool(args.resource):
        parser.error("--slice-manifest and --resource must be provided together")
    report = (audit_compiled_slice(args.slice_manifest, args.resource, tolerance_m=args.tolerance_m)
              if args.slice_manifest else audit_compiled_collision(args.master_ir, args.resources, tolerance_m=args.tolerance_m))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"out": str(args.out), **report["summary"], "checked_tiles": report["checked_tiles"]}, sort_keys=True))
    if args.fail_on_error and report["summary"]["errors"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
