"""Build a bounded, source-gated FiveM presentation sample for map QA.

This is deliberately not a shipping district exporter.  It turns one accepted
30--50 m source window into an isolated QA scene.  It never fills missing
coverage with a generic concrete surround: the sampled source geometry is the
only high-detail surface rendered.
The default ground-only pass deliberately withholds buildings until lawful
facade evidence exists; it must never turn missing facade data into generic
apartments.  An explicit ``include_source_massing`` pass is also available for
physical QA: it emits only the exact source footprint, measured height and
official CityGML-derived roof form.  It still emits no invented façades,
windows, storefronts or signs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pickle
from pathlib import Path
from typing import Any

from shapely.geometry import GeometryCollection, MultiPolygon, Polygon, box

from src.gis.contiguous_rebuild import load_scope, plan_scope_tiles
from src.gis.curb_edges import derive_curb_edges
from src.gis.ground_topology import canonicalize_ground_features
from src.gis.ground import load_ground_field
from src.gis.source_reliability_gate import evaluate_sample, write_sample_report
from src.master_ir.glb_exporter import export_block_glb


# Increment when the generated QA surface semantics change.  The value feeds
# the artifact namespace so connected clients cannot retain stale geometry.
PRESENTATION_FORMAT_VERSION = 3


def _polygons(geometry: Any) -> list[Polygon]:
    if isinstance(geometry, Polygon):
        return [geometry] if not geometry.is_empty else []
    if isinstance(geometry, (MultiPolygon, GeometryCollection)):
        return [p for p in geometry.geoms if isinstance(p, Polygon) and not p.is_empty]
    return []


def _raw_polygon(record: dict[str, Any]) -> Polygon | None:
    outer = record.get("outer") or record.get("pts") or record.get("footprint_xy") or []
    holes = record.get("holes") or []
    if len(outer) < 3:
        return None
    poly = Polygon(outer, holes).buffer(0)
    return poly if isinstance(poly, Polygon) and poly.area > 0.01 else None


def clip_feature_polygons(records: list[dict[str, Any]], *, center_xy: tuple[float, float], span_m: float) -> list[dict[str, Any]]:
    """Clip local-source polygons to a QA window and shift them to its origin."""
    cx, cy = center_xy
    window = box(cx - span_m / 2, cy - span_m / 2, cx + span_m / 2, cy + span_m / 2)
    result: list[dict[str, Any]] = []
    for record in records:
        poly = _raw_polygon(record)
        if poly is None:
            continue
        for part in _polygons(poly.intersection(window)):
            if part.area < 0.01:
                continue
            clean = dict(record)
            clean["outer"] = [[round(x - cx, 4), round(y - cy, 4)] for x, y in list(part.exterior.coords)[:-1]]
            clean["holes"] = [
                [[round(x - cx, 4), round(y - cy, 4)] for x, y in list(ring.coords)[:-1]]
                for ring in part.interiors
            ]
            clean.pop("pts", None)
            clean.pop("footprint_xy", None)
            result.append(clean)
    return result


def _load_citygml_massing(path: Path | None) -> dict[str, dict[str, Any]]:
    """Load the compact, source-derived massing index without exporting it raw."""
    if path is None or not Path(path).is_file():
        return {}
    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    records = payload.get("massing_records") if isinstance(payload, dict) else None
    return {str(key): value for key, value in records.items() if isinstance(value, dict)} if isinstance(records, dict) else {}


def clip_source_buildings(
    records: list[dict[str, Any]], *, center_xy: tuple[float, float], span_m: float,
    ground: Any, world_tile_origin_xy: tuple[float, float], origin_z: float,
    citygml_massing: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Emit a physical-only building QA spec from actual footprint records.

    A clipped shell is retained at the inspection boundary so a road/sidewalk
    check still sees the real obstruction.  CityGML roof rings are only used
    where the *entire* source footprint lies inside the window: applying a
    whole roof to a clipped building would itself introduce a false overlap.
    """
    cx, cy = center_xy
    tx, ty = world_tile_origin_xy
    window = box(cx - span_m / 2, cy - span_m / 2, cx + span_m / 2, cy + span_m / 2)
    massing = citygml_massing or {}
    result: list[dict[str, Any]] = []
    for record in records:
        poly = _raw_polygon(record)
        if poly is None:
            continue
        clipped = poly.intersection(window)
        for part in _polygons(clipped):
            if part.area < 0.01:
                continue
            centroid = part.centroid
            base_z = float(ground.height_m(tx + centroid.x, ty + centroid.y)) - origin_z
            building = {
                "footprint_xy": [[round(x - cx, 4), round(y - cy, 4)] for x, y in list(part.exterior.coords)[:-1]],
                "base_z": round(base_z, 4),
                "height": round(float(record.get("height", 0.0)), 4),
                "btype": str(record.get("btype", "0")),
                "source_id": str(record.get("source_id", "")),
            }
            source_id = building["source_id"]
            if source_id and window.covers(poly) and isinstance(massing.get(source_id), dict):
                building["citygml_massing"] = massing[source_id]
            result.append(building)
    return result


def _surface_at(tile: dict[str, Any], x: float, y: float) -> str:
    """Classify only source-covered ground; unknown cells are visible QA markers."""
    point = box(x - 0.001, y - 0.001, x + 0.001, y + 0.001)
    for key, surface in (("road_pavements", "asphalt"), ("sidewalks", "concrete"),
                         ("parking_lots", "parking"), ("grass_lawns", "grass")):
        for row in tile.get(key, []):
            polygon = _raw_polygon(row)
            if polygon is not None and polygon.intersects(point):
                return surface
    # The neutral backing remains visible here.  This is a QA coverage marker,
    # not a procedural landscape/asphalt fallback.
    return "concrete"


def _ground_patch(*, ground: Any, world_center: tuple[float, float], origin_z: float,
                  span_m: float, n: int) -> dict[str, Any]:
    cx, cy = world_center
    half = span_m / 2.0
    heights = []
    surfaces = []
    for row in range(n + 1):
        for col in range(n + 1):
            x = cx - half + span_m * col / n
            y = cy - half + span_m * row / n
            heights.append(round(float(ground.height_m(x, y)) - origin_z, 4))
    # The caller overwrites surfaces after it has local source coordinates.
    return {
        "footprint_xy": [[-half, -half], [half, -half], [half, half], [-half, half]],
        "z": 0.0,
        "grid": {"n": n, "z": heights, "surface": surfaces},
        "uv_origin": [cx, cy],
    }


def _backdrop_patch(*, span_m: float, z: float) -> dict[str, Any]:
    half = span_m / 2.0
    return {
        "footprint_xy": [[-half, -half], [half, -half], [half, half], [-half, half]],
        "z": z,
        "grid": {"n": 1, "z": [z, z, z, z], "surface": ["concrete"]},
    }


def _presentation_content_hash(
    *,
    scope_id: str,
    tile_id: int,
    local_center_xy: tuple[float, float],
    span_m: float,
    gate: dict[str, Any],
    real_features: dict[str, list[dict[str, Any]]],
    source_massing_buildings: list[dict[str, Any]] | None = None,
) -> str:
    """Return a stable revision id for streamed QA assets.

    FiveM can retain an archetype with the same name after a resource restart.
    The source presentation therefore gives every materially different sample a
    new, deterministic asset namespace.  This avoids asking a connected QA
    client to disconnect just to see the latest source geometry.
    """
    payload = {
        "schema": 2,
        "presentation_format_version": PRESENTATION_FORMAT_VERSION,
        "scope_id": scope_id,
        "tile_id": int(tile_id),
        "local_center_xy": [round(float(v), 4) for v in local_center_xy],
        "span_m": round(float(span_m), 4),
        "gate": gate,
        "real_features": real_features,
        "source_massing_buildings": source_massing_buildings or [],
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_presentation_sample(
    *, scope_id: str, tile_id: int, local_center_xy: tuple[float, float], span_m: float,
    out_dir: Path, plan_path: Path, feature_index_path: Path, dem_path: Path,
    backdrop_span_m: float = 360.0,
    include_source_massing: bool = False,
    citygml_massing_path: Path | None = None,
) -> dict[str, Any]:
    """Export one accepted source window as Layer-2 QA-only Master IR."""
    out_dir = Path(out_dir)
    with Path(feature_index_path).open("rb") as handle:
        features: dict[int, dict[str, Any]] = pickle.load(handle)
    tile_source = features.get(int(tile_id))
    if not isinstance(tile_source, dict):
        raise ValueError(f"tile {tile_id} is missing from {feature_index_path}")
    gate = evaluate_sample(features, tile_id=int(tile_id), center_xy=local_center_xy,
                           span_m=span_m, profile="urban_street", dem_path=Path(dem_path))
    if gate["geometry_status"] != "source_geometry_ready":
        raise ValueError(f"source gate rejected tile {tile_id}: {gate['issues']}")

    tiles = json.loads(Path(plan_path).read_text(encoding="utf-8"))
    chosen = next((row for row in tiles if int(row["id"]) == int(tile_id)), None)
    if chosen is None:
        raise ValueError(f"tile {tile_id} is absent from plan {plan_path}")
    gx, gy = (float(v) for v in chosen["gc"])
    ox, oy = (float(v) for v in local_center_xy)
    world_center = (gx + ox, gy + oy)
    field = load_ground_field(Path("preview"), Path(plan_path), official_dem_path=Path(dem_path),
                              require_official_dem=True, direct_dem=True, graded=False)
    origin_z = round(float(field.height_m(*world_center)), 4)
    grid_n = max(1, int(round(span_m)))  # 1m visual/collision sampling for this bounded QA surface.
    source_patch = _ground_patch(ground=field, world_center=world_center, origin_z=origin_z,
                                 span_m=span_m, n=grid_n)
    half = span_m / 2.0
    # Keep the sampled base neutral.  Exact clipped Planimetric polygons below
    # draw the real pavement/sidewalk/lawn boundaries; categorising one-metre
    # base cells visibly stair-stepped those boundaries and hid the vector data
    # we are trying to inspect.
    source_patch["grid"]["surface"] = ["concrete"] * (grid_n * grid_n)
    source_patch["render_surface"] = False

    real_features = {
        key: clip_feature_polygons(tile_source.get(key, []), center_xy=local_center_xy, span_m=span_m)
        for key in ("road_pavements", "sidewalks", "parking_lots", "grass_lawns", "athletic_courts", "fences")
    }
    real_features = {key: rows for key, rows in real_features.items() if rows}
    real_features = canonicalize_ground_features(real_features)
    # Curbs are the shared boundary of the surveyed roadbed and sidewalk polygons (after the
    # precedence pass, so they follow what is actually drawn).
    curb_edges = derive_curb_edges(real_features.get("road_pavements", []), real_features.get("sidewalks", []),
                                   window_half_m=span_m / 2.0)
    if curb_edges:
        real_features["curb_edges"] = curb_edges
    source_massing_buildings = clip_source_buildings(
        tile_source.get("buildings", []), center_xy=local_center_xy, span_m=span_m,
        ground=field, world_tile_origin_xy=(gx, gy), origin_z=origin_z,
        citygml_massing=_load_citygml_massing(citygml_massing_path),
    ) if include_source_massing else []
    content_hash = _presentation_content_hash(
        scope_id=scope_id,
        tile_id=tile_id,
        local_center_xy=local_center_xy,
        span_m=span_m,
        gate=gate,
        real_features=real_features,
        source_massing_buildings=source_massing_buildings,
    )
    # A bounded fidelity sample must never include a large invented surround.
    # The prior 360 m neutral patch was exported into every LOD and visibly
    # became a slab beneath the source road/sidewalk/lawn polygons.  Keep the
    # QA window itself exact; unclassified area remains an explicit source
    # coverage issue rather than fake concrete.
    del backdrop_span_m
    sample_id = f"nyc_{scope_id}_{tile_id}_sample_{int(span_m)}m"
    blocks = out_dir / "blocks"
    blocks.mkdir(parents=True, exist_ok=True)

    def export(level: str, patch: dict[str, Any], max_tris: int) -> tuple[str, str]:
        glb = blocks / f"{sample_id}_{level}.glb"
        meta = blocks / f"{sample_id}_{level}.json"
        export_block_glb({"block_id": f"{sample_id}_{level}", "district_id": scope_id,
                          "buildings": source_massing_buildings if level == "hd" else [],
                          "ground_quad": [patch],
                          # Surface vectors are HD-only.  Duplicating them in
                          # every hierarchy level makes road, lawn, and walk
                          # meshes visibly stack in FiveM during transitions.
                          "real_features": real_features if level == "hd" else None,
                          "arch_details": False,
                          "prop_sockets": []}, glb, meta, max_tris=max_tris)
        return f"blocks/{glb.name}", f"blocks/{meta.name}"

    hd_glb, hd_meta = export("hd", source_patch, 20_000)
    lod_patch = _ground_patch(ground=field, world_center=world_center, origin_z=origin_z,
                              span_m=span_m, n=10)
    lod_patch["grid"]["surface"] = ["concrete"] * 100
    lod_patch["grid"]["z"] = [z - 0.25 for z in lod_patch["grid"]["z"]]
    lod_glb, lod_meta = export("lod", lod_patch, 5_000)
    slod_patch = _ground_patch(ground=field, world_center=world_center, origin_z=origin_z,
                               span_m=span_m, n=2)
    slod_patch["grid"]["surface"] = ["concrete"] * 4
    slod_patch["grid"]["z"] = [z - 0.50 for z in slod_patch["grid"]["z"]]
    slod_glb, slod_meta = export("slod", slod_patch, 2_000)
    manifest = {
        "schema_version": 1, "slice_id": sample_id, "qa_only": True,
        "qa_note": (
            "Neutral surround and invented facades are intentionally omitted; this is not a shipping map resource. "
            + ("HD source massing uses actual footprint/height and official CityGML roof geometry only."
               if include_source_massing else "This pass intentionally omits all building massing.")
        ),
        "center_xy": list(world_center), "cluster_origin": [world_center[0], world_center[1], origin_z],
        # 12 chars is the exporter limit.  Keep a source tile hint plus enough
        # hash entropy that a fresh hot-reloaded archetype is guaranteed for a
        # changed sample while the user remains in the server.
        "asset_namespace": f"q{tile_id % 10_000_000:07d}{content_hash[:4]}",
        "slod_block": {"glb": slod_glb, "meta": slod_meta},
        "tiles": [{"tile_id": int(tile_id), "world_origin": [world_center[0], world_center[1], origin_z],
                   "hd_glb": hd_glb, "hd_meta": hd_meta, "lod_glb": lod_glb, "lod_meta": lod_meta,
                   "content_hash": content_hash, "infra_span_count": 0}],
        "zones": [], "total_infra_spans": 0,
        "source_gate": gate,
    }
    (out_dir / "slice_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    write_sample_report(gate, out_dir / "source_gate.json")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a source-gated, neutral-surround FiveM QA sample.")
    parser.add_argument("--scope", default="sugar_hill")
    parser.add_argument("--tile-id", type=int, required=True)
    parser.add_argument("--center-x", type=float, required=True)
    parser.add_argument("--center-y", type=float, required=True)
    parser.add_argument("--span-m", type=float, default=50.0)
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--backdrop-span-m", type=float, default=360.0)
    parser.add_argument("--include-source-massing", action="store_true",
                        help="Include physical source footprint/height/CityGML roofs, never generated facades.")
    parser.add_argument("--citygml-massing", type=Path,
                        help="Optional compact official-CityGML-derived massing index for the HD pass.")
    args = parser.parse_args()
    scope = load_scope(args.scope)
    manifest = build_presentation_sample(
        scope_id=args.scope, tile_id=args.tile_id, local_center_xy=(args.center_x, args.center_y),
        span_m=args.span_m, out_dir=args.out_dir, plan_path=args.plan,
        feature_index_path=Path(scope["feature_index_path"]), dem_path=Path(scope["bare_earth_dem_path"]),
        backdrop_span_m=args.backdrop_span_m,
        include_source_massing=args.include_source_massing,
        citygml_massing_path=args.citygml_massing,
    )
    print(json.dumps({"out": str(args.out_dir), "slice_id": manifest["slice_id"],
                      "world_origin": manifest["cluster_origin"]}, indent=2))


if __name__ == "__main__":
    main()
