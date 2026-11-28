"""Layer 1 city-agnostic block slicer + HD/LOD/SLOD Master IR exporter.

Selects the ``k`` tiles nearest a centre point, gathers buildings and landmark
parts per 140 m rotated block cell, and writes block-local glTF (.glb) meshes
via ``master_ir.glb_exporter.export_block_glb``. Every mesh is centred at
(0, 0, 0) with its true world position stored in ``world_origin`` so float32
precision stays at millimetre level.
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "pipeline" / "scripts"))
from common import PITCH, from_uv, to_uv  # noqa: E402

from src.gis.infrastructure_slicer import build_infrastructure, infrastructure_for_tile  # noqa: E402
from src.master_ir.glb_exporter import export_block_glb  # noqa: E402

HALF = PITCH / 2.0                 # 70 m half-cell
SOCKET_INSET = 58.0                # sidewalk perimeter inset from block centre
LOD_MIN_HEIGHT = 12.0
SLOD_MIN_HEIGHT = 28.0
ZONE_RADIUS_M = 600.0
DEFAULT_PALETTE = "northeast_brick_limestone_glass"
DEFAULT_OUT = Path(r"D:\nyc-map-build\master_ir\nyc_midtown_3x3")
DEFAULT_PBR_DIR = Path(r"D:\nyc-map-build\master_ir\textures") / DEFAULT_PALETTE
_CORNERS = [(-1, -1), (1, -1), (1, 1), (-1, 1)]


# --------------------------------------------------------------------------- terrain
class TerrainGrid:
    """Bilinear sampler matching ``gridH`` in preview/index.html (h is tenths of metres)."""

    def __init__(self, rec: dict[str, Any]):
        self.x0, self.y0, self.step = rec["x0"], rec["y0"], rec["step"]
        self.nx, self.ny, self.h = rec["nx"], rec["ny"], rec["h"]
        self.k = 0.1

    def height_m(self, x: float, y: float) -> float:
        fi, fj = (x - self.x0) / self.step, (y - self.y0) / self.step
        if fi < 0 or fj < 0 or fi > self.nx - 1.001 or fj > self.ny - 1.001:
            return 0.0
        i, j = int(fi), int(fj)
        fx, fy, n, h = fi - i, fj - j, self.nx, self.h
        v = (h[j * n + i] * (1 - fx) * (1 - fy) + h[j * n + i + 1] * fx * (1 - fy)
             + h[(j + 1) * n + i] * (1 - fx) * fy + h[(j + 1) * n + i + 1] * fx * fy)
        return v * self.k


# --------------------------------------------------------------------------- geometry
def _pairs(flat: list[float]) -> list[tuple[float, float]]:
    return [(flat[i], flat[i + 1]) for i in range(0, len(flat) - 1, 2)]


def _centroid(pts: list[tuple[float, float]]) -> tuple[float, float]:
    return sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)


def _oriented_box(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """4-vertex bounding box aligned to the city street grid (UV frame)."""
    uv = [to_uv(x, y) for x, y in pts]
    u0, u1 = min(p[0] for p in uv), max(p[0] for p in uv)
    v0, v1 = min(p[1] for p in uv), max(p[1] for p in uv)
    if u1 - u0 < 0.5:
        u0, u1 = u0 - 0.25, u1 + 0.25
    if v1 - v0 < 0.5:
        v0, v1 = v0 - 0.25, v1 + 0.25
    return [from_uv(u0, v0), from_uv(u1, v0), from_uv(u1, v1), from_uv(u0, v1)]


def _pad_corners(cu: float, cv: float) -> list[tuple[float, float]]:
    return [from_uv(cu + a * HALF, cv + b * HALF) for a, b in _CORNERS]


def _gather_buildings(tile_uv: tuple[float, float], buildings: list[list[float]],
                      base: list[dict[str, Any]], terrain: TerrainGrid) -> list[dict[str, Any]]:
    """Absolute-coordinate building records inside one 140 m UV cell."""
    cu, cv = tile_uv
    out: list[dict[str, Any]] = []
    for rec in buildings:
        pts = _pairs(rec[2:])
        if len(pts) < 3:
            continue
        u, v = to_uv(*_centroid(pts))
        if abs(u - cu) <= HALF and abs(v - cv) <= HALF:
            out.append({"pts": pts, "height": float(rec[0]), "btype": str(rec[1]),
                        "base_z": terrain.height_m(*_centroid(pts))})
    for r in base:
        if r.get("k") != "lm":
            continue
        parts = r.get("parts") or [{"h": r["h"], "mh": 0, "o": r["o"]}]
        terrain_z = terrain.height_m(r["x"], r["y"])
        btype = "glass" if r.get("style") == "glass" else "concrete"
        for p in parts:
            pts = _pairs(p["o"])
            if len(pts) < 3:
                continue
            u, v = to_uv(*_centroid(pts))
            mh = float(p.get("mh", 0) or 0)
            height = float(p["h"]) - mh
            if abs(u - cu) <= HALF and abs(v - cv) <= HALF and height > 0:
                out.append({"pts": pts, "height": height, "btype": btype,
                            "base_z": terrain_z + mh})
    return out


def _local_building(b: dict[str, Any], origin: list[float], simplify: bool) -> dict[str, Any]:
    infra = bool(b.get("infra_kind"))
    pts = _oriented_box(b["pts"]) if simplify and not infra else b["pts"]  # decks are rotated: keep exact
    out = {
        "footprint_xy": [[round(x - origin[0], 3), round(y - origin[1], 3)] for x, y in pts],
        "base_z": round(b["base_z"] - origin[2], 3),
        "height": round(b["height"], 3),
        "btype": b["btype"],
    }
    if infra:
        out["infra"] = True
    return out


def _fit_budget(spec: dict[str, Any], max_tris: int) -> int:
    """Drop the lowest buildings until the spec fits; returns number dropped."""
    from src.master_ir.glb_exporter import extrude_footprint_mesh  # local: avoid cycles
    bld = spec["buildings"]
    valid, tris = [], []
    for b in bld:
        try:
            m = extrude_footprint_mesh(b["footprint_xy"], b["base_z"], b["height"])
        except ValueError:
            continue
        valid.append(b)
        tris.append((len(m["wall_surface"]["indices"]) + len(m["roof_surface"]["indices"])) // 3)
    ground = 2 + 2  # pad quad, generous
    order = sorted(range(len(valid)), key=lambda i: (not valid[i].get("infra"), -valid[i]["height"]))
    keep, total = [], ground
    for i in order:
        if total + tris[i] <= max_tris:
            keep.append(i)
            total += tris[i]
    spec["buildings"] = [valid[i] for i in sorted(keep)]
    return len(bld) - len(spec["buildings"])


def _sockets(cu: float, cv: float, origin_xy: tuple[float, float]) -> list[dict[str, Any]]:
    s = SOCKET_INSET
    layout = [
        ("streetlight_double_ny", -s, -s, 29.0), ("streetlight_double_ny", s, -s, 29.0),
        ("streetlight_double_ny", s, s, 209.0), ("streetlight_double_ny", -s, s, 209.0),
        ("fire_hydrant_ny", -s, 0.0, 29.0), ("fire_hydrant_ny", s, 0.0, 209.0),
        ("traffic_signal_ny", -s, s * 0.5, 119.0), ("traffic_signal_ny", s, -s * 0.5, 299.0),
        ("trash_dumpster_ny", 0.0, -s, 29.0),
    ]
    out = []
    for name, du, dv, heading in layout:
        x, y = from_uv(cu + du, cv + dv)
        out.append({"socket": name, "x": round(x - origin_xy[0], 3), "y": round(y - origin_xy[1], 3),
                    "z": 0.0, "heading_deg": heading})
    return out


def _export(spec: dict[str, Any], glb: Path, meta: Path, extra: dict[str, Any],
            max_tris: int) -> dict[str, Any]:
    dropped = _fit_budget(spec, max_tris)
    info = export_block_glb(spec, glb, meta, max_tris=max_tris)
    info.update(extra)
    info["dropped_buildings"] = dropped
    meta.write_text(json.dumps(info, indent=2, ensure_ascii=True) + "\n", encoding="utf-8")
    return info


def _hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


# --------------------------------------------------------------------------- public API
def export_district_slice(
    slice_id: str = "nyc_midtown_3x3",
    center_xy: tuple[float, float] = (-240.0, 140.7),
    k_tiles: int = 9,
    preview_dir: Path | None = None,
    tiles_path: Path | None = None,
    out_dir: Path | None = None,
    cache_dir: Path = Path(r"D:\nyc-map-build\tile_cache"),
    *,
    facade_palette: str = DEFAULT_PALETTE,
    pbr_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Export a HD/LOD/SLOD Master IR slice of the ``k_tiles`` nearest tiles."""
    preview_dir = Path(preview_dir) if preview_dir else REPO / "preview"
    tiles_path = Path(tiles_path) if tiles_path else REPO / "pipeline" / "work" / "tiles_v6.json"
    out_dir = Path(out_dir) if out_dir else DEFAULT_OUT
    cache_dir = Path(cache_dir)
    blocks = out_dir / "blocks"
    blocks.mkdir(parents=True, exist_ok=True)
    cache_dir.mkdir(parents=True, exist_ok=True)

    tiles = json.loads(tiles_path.read_text(encoding="utf-8"))
    base = json.loads((preview_dir / "city-base.json").read_text(encoding="utf-8"))
    buildings = json.loads((preview_dir / "city-buildings.json").read_text(encoding="utf-8"))
    terrain = TerrainGrid(json.loads((preview_dir / "city-terrain.json").read_text(encoding="utf-8"))[0])

    cx0, cy0 = center_xy
    chosen = sorted(tiles, key=lambda t: math.hypot(t["gc"][0] - cx0, t["gc"][1] - cy0))[:k_tiles]
    chosen.sort(key=lambda t: t["id"])

    cache_file = cache_dir / f"{slice_id}_cache.json"
    try:
        cache = json.loads(cache_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}

    tile_entries: list[dict[str, Any]] = []
    all_blds: list[dict[str, Any]] = []
    all_pad_pts: list[tuple[float, float]] = []
    origins: list[list[float]] = []
    infra_all = build_infrastructure(base, terrain.height_m)
    total_infra_spans = 0
    slod_infra: list[dict[str, Any]] = []

    for t in chosen:
        tid = t["id"]
        cx, cy = t["gc"]
        cu, cv = to_uv(cx, cy)
        cz = round(terrain.height_m(cx, cy), 2)
        world_origin = [round(cx, 2), round(cy, 2), cz]
        origins.append(world_origin)
        blds = _gather_buildings((cu, cv), buildings, base, terrain)
        all_blds.extend(blds)
        infra = infrastructure_for_tile(infra_all, cu, cv)
        infra_decks = [p for p in infra if p["part"] == "deck"]
        slod_infra.extend(infra_decks)
        total_infra_spans += len(infra_decks)
        pad = _pad_corners(cu, cv)
        all_pad_pts.extend(pad)

        hd_glb, hd_meta = blocks / f"block_{tid}_hd.glb", blocks / f"block_{tid}_hd.json"
        lod_glb, lod_meta = blocks / f"block_{tid}_lod.glb", blocks / f"block_{tid}_lod.json"
        ground = {"footprint_xy": [[round(x - cx, 3), round(y - cy, 3)] for x, y in pad], "z": 0.0}
        hd_spec = {
            "block_id": f"block_{tid}_hd", "district_id": slice_id,
            "buildings": [_local_building(b, [cx, cy, cz], False) for b in blds + infra],
            "ground_quad": ground, "prop_sockets": _sockets(cu, cv, (cx, cy)),
        }
        lod_spec = {
            "block_id": f"block_{tid}_lod", "district_id": slice_id,
            "buildings": [_local_building(b, [cx, cy, cz], True) for b in blds if b["height"] >= LOD_MIN_HEIGHT]
                         + [_local_building(b, [cx, cy, cz], True) for b in infra],
            "ground_quad": ground, "prop_sockets": [],
        }
        chash = _hash({"hd": hd_spec, "lod": lod_spec, "origin": world_origin})
        files = (hd_glb, hd_meta, lod_glb, lod_meta)
        if cache.get(str(tid)) != chash or not all(f.exists() for f in files):
            _export(hd_spec, hd_glb, hd_meta,
                    {"world_origin": world_origin, "lod_level": "HD", "tile_id": tid,
                     "infra_span_count": len(infra_decks),
                     "infra_pillar_count": len(infra) - len(infra_decks)}, 20000)
            _export(lod_spec, lod_glb, lod_meta,
                    {"world_origin": world_origin, "lod_level": "LOD", "tile_id": tid}, 20000)
            cache[str(tid)] = chash
        tile_entries.append({
            "tile_id": tid, "world_origin": world_origin,
            "hd_glb": f"blocks/{hd_glb.name}", "hd_meta": f"blocks/{hd_meta.name}",
            "lod_glb": f"blocks/{lod_glb.name}", "lod_meta": f"blocks/{lod_meta.name}",
            "content_hash": chash, "infra_span_count": len(infra_decks),
        })

    # ---- SLOD: one combined mesh for the whole slice
    n = len(origins)
    cluster_origin = [round(sum(o[i] for o in origins) / n, 2) for i in range(3)]
    uvs = [to_uv(x, y) for x, y in all_pad_pts]
    u0, u1 = min(p[0] for p in uvs), max(p[0] for p in uvs)
    v0, v1 = min(p[1] for p in uvs), max(p[1] for p in uvs)
    slod_ground = {"footprint_xy": [[round(x - cluster_origin[0], 3), round(y - cluster_origin[1], 3)]
                                    for x, y in (from_uv(u0, v0), from_uv(u1, v0), from_uv(u1, v1), from_uv(u0, v1))],
                   "z": 0.0}
    slod_spec = {
        "block_id": f"{slice_id}_slod", "district_id": slice_id,
        "buildings": [_local_building(b, cluster_origin, True) for b in all_blds if b["height"] >= SLOD_MIN_HEIGHT]
                     + [_local_building(b, cluster_origin, True) for b in slod_infra],
        "ground_quad": slod_ground, "prop_sockets": [],
    }
    slod_glb, slod_meta = blocks / f"{slice_id}_slod.glb", blocks / f"{slice_id}_slod.json"
    _export(slod_spec, slod_glb, slod_meta, {"world_origin": cluster_origin, "lod_level": "SLOD"}, 20000)

    cache_file.write_text(json.dumps(cache, indent=2) + "\n", encoding="utf-8")

    zones = sorted(
        ({"name": r["n"], "x": r["x"], "y": r["y"], "dist_m": round(math.hypot(r["x"] - cx0, r["y"] - cy0), 1)}
         for r in base if r.get("k") == "place" and math.hypot(r["x"] - cx0, r["y"] - cy0) <= ZONE_RADIUS_M),
        key=lambda z: z["dist_m"])

    manifest = {
        "schema_version": 1, "slice_id": slice_id, "facade_palette": facade_palette,
        "pbr_dir": str(pbr_dir if pbr_dir is not None else DEFAULT_PBR_DIR.parent / facade_palette),
        "center_xy": list(center_xy), "cluster_origin": cluster_origin,
        "slod_block": {"glb": f"blocks/{slod_glb.name}", "meta": f"blocks/{slod_meta.name}"},
        "tiles": tile_entries, "zones": zones, "total_infra_spans": total_infra_spans,
    }
    (out_dir / "slice_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    m = export_district_slice()
    print(f"exported {len(m['tiles'])} tiles + SLOD to {DEFAULT_OUT}")
