"""Create and validate contiguous, source-faithful city rebuild scopes.

The legacy city plan is a compressed *sampling* layout: the game cells and
their source windows are deliberately separated.  It is useful for a rough
preview but cannot represent each real block between samples.  This module is
the clean break for the fidelity rebuild.  A scope has 140 m cells whose game
and real-world centres are both exactly 140 m apart, with no filler cells.

It only writes small declarative plans under ``D:\\nyc-map-build``.  It never
modifies a deployed FiveM resource and never writes generated art in the repo.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = REPO / "config" / "districts.json"
DEFAULT_PLAN_ROOT = Path(r"D:\nyc-map-build\rebuild_20261129\plans")
DEFAULT_MASTER_IR_ROOT = Path(r"D:\nyc-map-build\rebuild_20261129\master_ir")


def _common():
    import sys

    script_dir = REPO / "pipeline" / "scripts"
    if str(script_dir) not in sys.path:
        sys.path.insert(0, str(script_dir))
    from common import from_uv, to_ll, to_uv, to_xy

    return from_uv, to_ll, to_uv, to_xy


def load_scope(scope_id: str, config_path: Path = DEFAULT_CONFIG) -> dict[str, Any]:
    """Load one enabled contiguous-rebuild scope by stable ID."""
    doc = json.loads(Path(config_path).read_text(encoding="utf-8"))
    profile = doc.get("fidelity_rebuild") or {}
    if not profile.get("enabled") or profile.get("mode") != "contiguous_1to1":
        raise ValueError("contiguous fidelity rebuild is not enabled")
    for raw in doc.get("fidelity_scopes") or []:
        if raw.get("id") == scope_id:
            if not raw.get("enabled", False):
                raise ValueError(f"fidelity scope {scope_id!r} is disabled")
            return {**profile, **raw}
    raise KeyError(f"unknown fidelity scope: {scope_id}")


def plan_scope_tiles(scope: dict[str, Any]) -> list[dict[str, Any]]:
    """Return a contiguous, rotated 140 m grid for a scope.

    The game origin is deliberately independent of the source centre.  The
    *offsets* are identical in both frames, which keeps every metre of the
    scope at 1:1 scale while allowing a later target adapter to choose a safe
    world anchor.  Generated rows retain ``i``/``j`` and the usual tile fields
    so the existing GIS/index/export layers can consume them unchanged.
    """
    try:
        lat, lon = (float(v) for v in scope["center_latlon"])
        cols, rows = (int(v) for v in scope["grid_tiles"])
        tile_size = float(scope.get("source_tile_size_m", 140.0))
        anchor_u, anchor_v = (float(v) for v in scope.get("game_anchor_uv_m", (0.0, 0.0)))
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"invalid fidelity scope {scope.get('id', '<unknown>')!r}") from exc
    if cols < 1 or rows < 1 or tile_size <= 0:
        raise ValueError("grid_tiles and source_tile_size_m must be positive")
    if not math.isclose(float(scope.get("source_tile_spacing_m", tile_size)), tile_size, abs_tol=1e-6):
        raise ValueError("contiguous scopes require source_tile_spacing_m == source_tile_size_m")
    if not math.isclose(float(scope.get("game_tile_spacing_m", tile_size)), tile_size, abs_tol=1e-6):
        raise ValueError("contiguous scopes require game_tile_spacing_m == source_tile_size_m")

    from_uv, to_ll, to_uv, to_xy = _common()
    source_x, source_y = to_xy(lat, lon)
    scope_id = str(scope["id"])
    # Keep IDs deterministic and disjoint from the existing ~1k legacy tiles.
    id_base = 900_000 + (sum((n + 1) * ord(ch) for n, ch in enumerate(scope_id)) % 10_000) * 100
    tiles: list[dict[str, Any]] = []
    for row in range(rows):
        for col in range(cols):
            du = (col - (cols - 1) * 0.5) * tile_size
            dv = (row - (rows - 1) * 0.5) * tile_size
            dx, dy = from_uv(du, dv)
            gc_x, gc_y = from_uv(anchor_u + du, anchor_v + dv)
            rc_x, rc_y = source_x + dx, source_y + dy
            # A tile is aligned to the NYC avenue/cross-street grid, not to
            # the local east/north axes.  Its geographic request envelope must
            # therefore be the bounding box of the *rotated* source square.
            # The previous axis-aligned shortcut clipped both corners of every
            # cell, exactly the sort of gap a "contiguous" rebuild must not
            # create.
            ru, rv = to_uv(rc_x, rc_y)
            corners = [to_ll(*from_uv(ru + sx * tile_size * 0.5, rv + sy * tile_size * 0.5))
                       for sx in (-1.0, 1.0) for sy in (-1.0, 1.0)]
            tiles.append({
                "id": id_base + row * cols + col,
                "i": col,
                "j": row,
                "gc": [round(gc_x, 3), round(gc_y, 3)],
                "rc": [round(rc_x, 3), round(rc_y, 3)],
                "bbox": [round(min(p[0] for p in corners), 9), round(min(p[1] for p in corners), 9),
                         round(max(p[0] for p in corners), 9), round(max(p[1] for p in corners), 9)],
                "scope_id": scope_id,
                "tile_size_m": tile_size,
                "source_mode": "contiguous_1to1",
            })
    validate_contiguous_tiles(tiles, expected_tile_size_m=tile_size)
    return tiles


def validate_contiguous_tiles(tiles: list[dict[str, Any]], *, expected_tile_size_m: float) -> None:
    """Fail closed when a proposed fidelity grid has gaps, overlaps, or scaling."""
    if not tiles:
        raise ValueError("a fidelity scope must contain at least one tile")
    from_uv, _to_ll, to_uv, _to_xy = _common()
    by_ij = {(int(t["i"]), int(t["j"])): t for t in tiles}
    if len(by_ij) != len(tiles):
        raise ValueError("fidelity scope has duplicate grid coordinates")
    tolerance = 0.02
    for (col, row), tile in by_ij.items():
        gu, gv = to_uv(*tile["gc"])
        ru, rv = to_uv(*tile["rc"])
        for neighbour_key, axis in (((col + 1, row), 0), ((col, row + 1), 1)):
            neighbour = by_ij.get(neighbour_key)
            if neighbour is None:
                continue
            ngu, ngv = to_uv(*neighbour["gc"])
            nru, nrv = to_uv(*neighbour["rc"])
            game_delta = (ngu - gu, ngv - gv)
            source_delta = (nru - ru, nrv - rv)
            expected = (expected_tile_size_m, 0.0) if axis == 0 else (0.0, expected_tile_size_m)
            if any(abs(actual - want) > tolerance for actual, want in zip(game_delta, expected)):
                raise ValueError(f"game grid is not contiguous between {(col, row)} and {neighbour_key}")
            if any(abs(actual - want) > tolerance for actual, want in zip(source_delta, expected)):
                raise ValueError(f"source grid is not contiguous between {(col, row)} and {neighbour_key}")
            if any(abs(a - b) > tolerance for a, b in zip(game_delta, source_delta)):
                raise ValueError(f"source/game scale differs between {(col, row)} and {neighbour_key}")


def write_scope_plan(scope_id: str, *, config_path: Path = DEFAULT_CONFIG,
                     plan_root: Path = DEFAULT_PLAN_ROOT) -> tuple[Path, Path]:
    """Write a small reusable source-tile plan and its provenance contract on D:."""
    scope = load_scope(scope_id, config_path)
    tiles = plan_scope_tiles(scope)
    plan_root = Path(plan_root)
    plan_root.mkdir(parents=True, exist_ok=True)
    tiles_path = plan_root / f"{scope_id}_tiles.json"
    contract_path = plan_root / f"{scope_id}_source_contract.json"
    tiles_path.write_text(json.dumps(tiles, indent=2) + "\n", encoding="utf-8")
    contract = {
        "schema_version": 1,
        "scope_id": scope_id,
        "mode": "contiguous_1to1",
        "tile_plan": str(tiles_path),
        "tile_count": len(tiles),
        "tile_size_m": float(scope["source_tile_size_m"]),
        "horizontal_scale": float(scope["horizontal_scale"]),
        "vertical_scale": float(scope["vertical_scale"]),
        "required_paths": {
            "raw_source_dir": scope["raw_source_dir"],
            "feature_index": scope["feature_index_path"],
            "bare_earth_dem_root": scope["bare_earth_dem_root"],
            "bare_earth_dem": scope["bare_earth_dem_path"],
            "building_massing_root": scope["building_massing_root"],
            "building_massing_index": scope["building_massing_index_path"],
        },
        "clean_ip": {
            "rule": "Use public geometry as source evidence only; generated facade/storefront kits contain no real logos, brands, addresses, agency marks, or copied textures.",
        },
        "status": "planned_not_deployed",
    }
    contract_path.write_text(json.dumps(contract, indent=2) + "\n", encoding="utf-8")
    return tiles_path, contract_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Plan a contiguous 1:1 city fidelity scope; no FiveM resource is changed.")
    parser.add_argument("--scope", default="sugar_hill")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--plan-root", type=Path, default=DEFAULT_PLAN_ROOT)
    parser.add_argument(
        "--master-ir-root",
        type=Path,
        default=DEFAULT_MASTER_IR_ROOT,
        help="D: root for a new standalone Master-IR candidate; existing evidence is never overwritten by default.",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=Path(r"D:\nyc-map-build\rebuild_20261129\tile_cache"),
        help="D: content-hash cache used only by this Master-IR export.",
    )
    parser.add_argument("--fetch", action="store_true",
                        help="Fetch this scope's public GIS inputs to its D: raw-source directory.")
    parser.add_argument("--build-feature-index", action="store_true",
                        help="Build this scope's separate tile_features.pkl after its GIS inputs exist.")
    parser.add_argument("--build-massing-index", action="store_true",
                        help="Stream the extracted official CityGML into a compact scope-only roof/massing index.")
    parser.add_argument("--export-master-ir", action="store_true",
                        help="Build standalone HD/LOD/SLOD Master IR on D:; never deploys it to FiveM.")
    args = parser.parse_args()
    tiles, contract = write_scope_plan(args.scope, config_path=args.config, plan_root=args.plan_root)
    scope = load_scope(args.scope, args.config)
    result: dict[str, Any] = {"tiles": str(tiles), "contract": str(contract), "deployed": False}
    if args.fetch:
        from src.gis.fetch_nyc_planimetric import fetch_all

        fetched = fetch_all(Path(scope["raw_source_dir"]), tiles_path=tiles)
        result["fetched"] = {name: str(path) for name, path in fetched.items()}
    if args.build_feature_index:
        from src.gis.real_block_features import build_tile_features_index

        index = build_tile_features_index(
            raw_dir=Path(scope["raw_source_dir"]), out_pkl=Path(scope["feature_index_path"]), tiles_path=tiles,
        )
        result["feature_index"] = str(index)
    if args.build_massing_index:
        from src.gis.nyc_3d_buildings import build_scope_massing_index

        index = build_scope_massing_index(
            tiles_path=tiles,
            out_path=Path(scope["building_massing_index_path"]),
            root=Path(scope["building_massing_root"]),
        )
        result["building_massing_index"] = str(index)
    if args.export_master_ir:
        from src.gis.slice_exporter import export_district_slice

        out_dir = Path(args.master_ir_root) / f"nyc_{args.scope}_c01"
        manifest = export_district_slice(
            slice_id=f"nyc_{args.scope}_c01",
            center_xy=tuple(float(v) for v in scope.get("game_anchor_uv_m", (0.0, 0.0))),
            k_tiles=len(plan_scope_tiles(scope)),
            tiles_path=tiles,
            city_tiles_path=tiles,
            out_dir=out_dir,
            cache_dir=Path(args.cache_dir),
            real_nyc_features=True,
            feature_index_path=Path(scope["feature_index_path"]),
            official_dem_path=Path(scope["bare_earth_dem_path"]),
            direct_dem=True,
            hd_ground_n=int(scope.get("hd_ground_grid_n", 70)),
            citygml_massing_path=Path(scope["building_massing_index_path"]),
            facade_reference_manifest_path=(Path(scope["facade_reference_manifest_path"])
                                            if scope.get("facade_reference_manifest_path") else None),
            asset_namespace=f"{args.scope}_c01",
        )
        result["master_ir"] = str(out_dir)
        result["master_ir_tiles"] = len(manifest["tiles"])
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
