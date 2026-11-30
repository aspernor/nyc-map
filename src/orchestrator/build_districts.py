"""Plan and build deterministic, exact-tile district batches."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Iterable

REPO = Path(__file__).resolve().parents[2]
DEFAULT_DISTRICTS = REPO / "config" / "districts.json"
DEFAULT_TILES = REPO / "pipeline" / "work" / "tiles_v6.json"
DEFAULT_BASE = REPO / "preview"
DEFAULT_MASTER = Path(r"D:\nyc-map-build\master_ir")
DEFAULT_FIVEM = Path(r"D:\nyc-map-build\fivem_out\resources")
# A compiler worker can hold multiple world meshes and RAGE conversion buffers
# at once.  This must remain compatible with the 16 GB development machine.
MAX_WORKERS = 2
RAW_FEATURE_INDEX = Path(r"D:\nyc-map-build\raw_data\nyc\tile_features_v1.pkl")

# The cluster cache is an *output* cache, so it must be invalidated whenever an
# input that can affect generated geometry, materials, sockets, or target
# conversion changes.  Leaving these out made it possible to retain an old
# placeholder city after improving the generator unless every caller happened
# to remember ``--force``.  Keep this list intentionally small and explicit:
# editing a QA-only utility should not rebuild the city, while every build-time
# module is a cache input.
BUILD_GENERATION_SOURCES = (
    REPO / "pipeline" / "scripts" / "common.py",
    REPO / "src" / "gis" / "slice_exporter.py",
    REPO / "src" / "gis" / "ground.py",
    REPO / "src" / "gis" / "road_grading.py",
    REPO / "src" / "gis" / "road_graph.py",
    REPO / "src" / "gis" / "infrastructure_slicer.py",
    REPO / "src" / "gis" / "real_block_features.py",
    REPO / "src" / "master_ir" / "glb_exporter.py",
    REPO / "src" / "master_ir" / "nyc_architecture.py",
    REPO / "src" / "master_ir" / "pbr_library.py",
    REPO / "targets" / "fivem_gtav" / "compiler" / "compile_fivem.py",
    REPO / "targets" / "fivem_gtav" / "prop_map.json",
)

AREA_DISTRICT = {
    "manhattan": "manhattan", "the bronx": "bronx", "bronx": "bronx",
    "brooklyn": "brooklyn_core", "brooklyn-east": "brooklyn_core",
    "queens": "queens_west", "queens-west": "queens_west",
}


def _district_for(tile: dict[str, Any], places: list[dict[str, Any]]) -> str | None:
    area = str(tile.get("area", "")).strip().lower()
    if area in AREA_DISTRICT:
        return AREA_DISTRICT[area]
    gc = tile.get("gc") or (0, 0)
    try:
        sys.path.insert(0, str(REPO / "pipeline" / "scripts"))
        from common import to_ll
        lat, lon = to_ll(*gc)
    except (ImportError, TypeError):
        lat = lon = None
    # Project/place polygons provide a data-driven fallback when tiles lack area.
    borough_points: dict[str, list[tuple[float, float]]] = {}
    for rec in places:
        district = AREA_DISTRICT.get(str(rec.get("boro", "")).lower())
        if not district:
            continue
        if rec.get("x") is not None and rec.get("y") is not None:
            borough_points.setdefault(district, []).append((float(rec["x"]), float(rec["y"])))
    if lat is not None and borough_points:
        from common import to_ll
        nearest = min(((district, sum(math.hypot(to_ll(x, y)[0] - lat, to_ll(x, y)[1] - lon) for x, y in points) / len(points))
                       for district, points in borough_points.items()), key=lambda item: item[1])
        return nearest[0] if nearest[1] < 0.08 else None
    return None


def plan_district_clusters(
    districts_path: Path = DEFAULT_DISTRICTS,
    tiles_path: Path = DEFAULT_TILES,
    base_path: Path = DEFAULT_BASE,
    *, v1_only: bool = True, tiles_per_cluster: int = 16,
) -> list[dict[str, Any]]:
    if tiles_per_cluster < 1:
        raise ValueError("tiles_per_cluster must be positive")
    districts_doc = json.loads(Path(districts_path).read_text(encoding="utf-8"))
    allowed = {d["id"] for d in districts_doc["districts"] if d.get("enabled", True) and (not v1_only or d.get("v1_launch"))}
    if v1_only:
        allowed &= {"manhattan", "bronx", "brooklyn_core", "queens_west"}
    tiles = json.loads(Path(tiles_path).read_text(encoding="utf-8"))
    base_file = Path(base_path) / "city-base.json" if Path(base_path).is_dir() else Path(base_path)
    base = json.loads(base_file.read_text(encoding="utf-8")) if base_file.exists() else []
    places = [r for r in base if r.get("k") in {"place", "proj"}]
    assigned: dict[str, list[dict[str, Any]]] = {d: [] for d in allowed}
    for tile in tiles:
        district = _district_for(tile, places)
        if district in assigned:
            assigned[district].append(tile)
    city = str(districts_doc.get("city_id", "city")).lower()
    result = []
    for district in sorted(allowed):
        ordered = sorted(assigned[district], key=lambda t: (int(t.get("j", 0)), int(t.get("i", 0)), int(t["id"])))
        for offset in range(0, len(ordered), tiles_per_cluster):
            batch = ordered[offset:offset + tiles_per_cluster]
            coords = [t["gc"] for t in batch]
            result.append({"cluster_id": f"{city}_{district}_c{offset // tiles_per_cluster + 1:02d}",
                           "district_id": district, "tile_ids": [t["id"] for t in batch],
                           "center_xy": [sum(p[0] for p in coords) / len(coords), sum(p[1] for p in coords) / len(coords)]})
    flattened = [tid for c in result for tid in c["tile_ids"]]
    if len(flattened) != len(set(flattened)):
        raise RuntimeError("planner produced duplicate tile assignments")
    return result


def _hash_cluster(cluster: dict[str, Any], game: str, source_hash: str) -> str:
    payload = {"cluster": cluster, "game": game, "source_hash": source_hash}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _build_hash_inputs() -> tuple[Path, ...]:
    """Return every stable file that can change a built cluster's contents.

    The plan data is deliberately included alongside the generator source.
    ``tile_features_v1.pkl`` is the local, open-data-derived feature index used
    for real sidewalks, parking, lawns, trees and courts; it belongs in the
    hash even though it lives under the D: build volume rather than the repo.
    Missing optional inputs are harmless and are omitted by ``_source_hash``.
    """
    return (
        DEFAULT_DISTRICTS,
        DEFAULT_TILES,
        DEFAULT_BASE / "city-base.json",
        DEFAULT_BASE / "city-buildings.json",
        DEFAULT_BASE / "city-streets.json",
        DEFAULT_BASE / "city-terrain.json",
        RAW_FEATURE_INDEX,
        *BUILD_GENERATION_SOURCES,
    )


def _source_hash(inputs: Iterable[Path] | None = None) -> str:
    """Content hash build inputs with their stable paths, not timestamps."""
    digest = hashlib.sha256()
    for source in inputs if inputs is not None else _build_hash_inputs():
        path = Path(source)
        if not path.is_file():
            continue
        try:
            label = path.resolve().relative_to(REPO.resolve()).as_posix()
        except ValueError:
            label = str(path.resolve()).replace("\\", "/").lower()
        digest.update(label.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def _build_one(cluster: dict[str, Any], exact: list[dict[str, Any]], cluster_hash: str, game: str,
               master_ir_root: str, fivem_out_root: str) -> dict[str, Any]:
    """Export + compile one cluster (top level, so parallel workers can run it)."""
    # Imports stay local so planning works without compiler runtime dependencies.
    from src.gis.slice_exporter import export_district_slice
    from targets.fivem_gtav.compiler.compile_fivem import compile_slice_to_fivem

    cluster_id = cluster["cluster_id"]
    ir_dir = Path(master_ir_root) / cluster_id
    out_dir = Path(fivem_out_root) / f"city_map_{cluster_id}"
    ir_dir.mkdir(parents=True, exist_ok=True)
    exact_path = ir_dir / "_cluster_tiles.json"
    exact_path.write_text(json.dumps(exact), encoding="utf-8")
    export_district_slice(slice_id=cluster_id, center_xy=tuple(cluster["center_xy"]),
                         k_tiles=len(exact), tiles_path=exact_path, out_dir=ir_dir,
                         real_nyc_features=True, asset_namespace=cluster_hash[:10])
    # Pedestrian navmesh is compiled once for the whole city by targets.fivem_gtav.navmesh_compiler
    # (per-cluster navmeshes clashed on shared cells and failed on unwelded geometry).
    report = compile_slice_to_fivem(ir_dir, out_dir, game=game, generate_navmesh=False)
    report.update({"cluster_id": cluster_id, "cluster_hash": cluster_hash, "incremental_skip": False})
    (out_dir / "build_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def default_workers() -> int:
    """Use at most two heavyweight compiler workers on the 16 GB build host."""
    return max(1, min(MAX_WORKERS, (os.cpu_count() or 2) // 2))


def build_clusters(clusters: list[dict[str, Any]], *, max_clusters: int | None = None,
                   game: str = "gta5_enhanced", master_ir_root: Path = DEFAULT_MASTER,
                   fivem_out_root: Path = DEFAULT_FIVEM, force: bool = False, workers: int = 1) -> dict[str, Any]:
    """Export + compile each cluster using content-addressed source inputs.

    ``workers > 1`` builds clusters in parallel processes (``--workers``; the CLI defaults to
    ``default_workers()``).  It is bounded by ``MAX_WORKERS`` to protect the
    build host. The city ground field is built once first and shared through
    its disk cache.
    """
    master_ir_root, fivem_out_root = Path(master_ir_root), Path(fivem_out_root)
    workers = max(1, min(int(workers), MAX_WORKERS))
    tiles = json.loads(DEFAULT_TILES.read_text(encoding="utf-8"))
    by_id = {t["id"]: t for t in tiles}
    source_hash = _source_hash()
    selected = clusters[:max_clusters] if max_clusters is not None else clusters

    results: list[dict[str, Any] | None] = [None] * len(selected)
    todo: list[tuple[int, dict[str, Any], list[dict[str, Any]], str]] = []
    for idx, cluster in enumerate(selected):
        cluster_hash = _hash_cluster(cluster, game, source_hash)
        report_path = fivem_out_root / f"city_map_{cluster['cluster_id']}" / "build_report.json"
        if report_path.exists() and not force:
            try:
                previous = json.loads(report_path.read_text(encoding="utf-8"))
                if previous.get("cluster_hash") == cluster_hash:
                    previous["incremental_skip"] = True
                    results[idx] = previous
                    continue
            except (OSError, ValueError):
                pass
        todo.append((idx, cluster, [by_id[i] for i in cluster["tile_ids"]], cluster_hash))

    started = time.time()
    if workers > 1 and len(todo) > 1:
        from concurrent.futures import ProcessPoolExecutor, as_completed

        from src.gis.ground import load_ground_field

        load_ground_field(DEFAULT_BASE, DEFAULT_TILES)   # once here; the workers read its disk cache
        with ProcessPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_build_one, cluster, exact, chash, game, str(master_ir_root), str(fivem_out_root)): idx
                       for idx, cluster, exact, chash in todo}
            for n, fut in enumerate(as_completed(futures), 1):
                idx = futures[fut]
                results[idx] = fut.result()
                print(f"[build] {n}/{len(todo)} {selected[idx]['cluster_id']} ({time.time() - started:.0f}s)", flush=True)
    else:
        for n, (idx, cluster, exact, chash) in enumerate(todo, 1):
            results[idx] = _build_one(cluster, exact, chash, game, str(master_ir_root), str(fivem_out_root))
            print(f"[build] {n}/{len(todo)} {cluster['cluster_id']} ({time.time() - started:.0f}s)", flush=True)

    done = [r for r in results if r is not None]
    manifest = {"total_v1_clusters": len(clusters), "built_clusters": sum(not r.get("incremental_skip") for r in done),
                "skipped_cached_clusters": sum(bool(r.get("incremental_skip")) for r in done),
                "total_entities": sum(int(r.get("entity_count", r.get("entities", 0)) or 0) for r in done),
                "streaming_sizes": [r.get("streaming_sizes", r.get("file_sizes", {})) for r in done], "clusters": done}
    manifest_path = fivem_out_root.parent / "v1_build_manifest.json"
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--district")
    parser.add_argument("--max-clusters", type=int)
    parser.add_argument("--game", default="gta5_enhanced")
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--force", action="store_true", help="rebuild even if the cache says unchanged")
    parser.add_argument("--workers", type=int, default=default_workers(),
                        help="clusters built in parallel (default: up to 2; capped at 2 for 16 GB RAM)")
    args = parser.parse_args()
    clusters = plan_district_clusters()
    if args.district:
        clusters = [c for c in clusters if c["district_id"] == args.district]
    if args.plan_only:
        print(json.dumps(clusters, indent=2))
    else:
        print(json.dumps(build_clusters(clusters, max_clusters=args.max_clusters, game=args.game, force=args.force,
                                        workers=args.workers), indent=2))


if __name__ == "__main__":
    main()
