"""Optional hand/ML-authored placement inputs for a slot (`refs/mlo_ground_truth/<slot>/site_gis/`).

Standard library only, so Blender's bundled Python can import it from `build_1to1_slot_slice.py`.
Every loader is backward compatible: a missing or malformed file yields an empty result plus a
status record, never an exception, so slots without these files build exactly as before.

File formats (coordinates in the slot's local `nu` metres; `heading_deg` is a counter-clockwise
rotation about +Z in the `nu` frame, 0 = the archetype's/kit's native orientation):

`tier1_native_placements.json`
    {"schema_version": 1, "placements": [
        {"socket": "fire_hydrant_ny", "xy_nu": [x, y], "heading_deg": 90.0, "z_offset_m": 0.15}]}
    `socket` must be a Layer 3 `prop_map.json` socket; `z_offset_m` is height above the pad (default 0.15).

`tier2_modular_kit_placements.json`
    {"schema_version": 1, "placements": [
        {"kit": "rooftop_hvac_bulkhead", "xy_nu": [x, y], "heading_deg": 0.0, "z_m": 21.4}]}
    `kit` names a kit in `assets/kit_of_parts/kit_manifest.json`; `z_m` is height above the pad.

Per-building material buckets: optional `wall_material_bucket` / `roof_material_bucket` fields on the
`buildings` records of `site_features.json`, or a `building_material_buckets.json` file
    {"schema_version": 1, "buildings": {"<building_id>": {"wall": "brown_brick", "roof": "tar"}}}
(the file wins over inline fields). Buckets map onto shared PBR materials below; unknown buckets keep
the building's existing material.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

TIER1_FILENAME = "tier1_native_placements.json"
# Phase 5A: native props derived from public ground data (lot-line fences); same row schema as Tier 1
GROUND_NATIVE_FILENAME = "ground_native_placements.json"
TIER2_FILENAME = "tier2_modular_kit_placements.json"
MATERIAL_BUCKETS_FILENAME = "building_material_buckets.json"
ENRICHMENT_FILENAME = "studio_building_enrichment.json"
TIER1_CORE_KEYS = ("socket", "xy_nu", "heading_deg", "z_offset_m")
TIER2_CORE_KEYS = ("kit", "xy_nu", "heading_deg", "z_m")

WALL_BUCKET_TO_MATERIAL: dict[str, str] = {
    "red_brick": "WallSurface_Brick_Plain",
    "red_brick_textured": "WallSurface_Brick",
    "brown_brick": "WallSurface_BrownBrick_Plain",
    "tan_brick": "WallSurface_TanBrick_Plain",
    "buff_brick": "WallSurface_TanBrick_Plain",
    "concrete": "WallSurface_Concrete",
    "precast_concrete": "WallSurface_Concrete_Plain",
    "limestone": "WallSurface_Concrete_Plain",
    "stucco": "WallSurface_Concrete_Plain",
    "glass_curtain": "WallSurface_Glass",
    # Phase 4 Studio palette buckets (src/gis/studio_ingest.py); the buckets file may also pin an exact
    # `wall_material` chosen by nearest measured colour within the bucket.
    "dark_brown_brick": "WallSurface_BrownBrick_Plain",
    "tan_yellow_brick": "WallSurface_TanBrick_Plain",
    "painted_stucco": "WallSurface_Concrete_Plain",
    "limestone_stone": "WallSurface_Concrete_Plain",
    "glass_metal_tower": "WallSurface_Concrete",
}
ROOF_BUCKET_TO_MATERIAL: dict[str, str] = {
    "tar": "RoofSurface_Tar",
    "membrane": "RoofSurface_Tar",
    "gravel": "RoofSurface_Tar",
    "shingle": "RoofSurface_Shingle",
    "slate": "RoofSurface_Shingle",
    "green": "RoofSurface_Green",
    "dark_tar_membrane": "RoofSurface_Tar",
    "gravel_ballast": "Surface_Rail_Ballast",
    "weathered_concrete": "WallSurface_Concrete",
    "sloped_shingle": "RoofSurface_Shingle",
    "silver_coated_muted": "RoofSurface_SilverCoat",
}


def _status(path: Path, state: str, count: int = 0, **extra: Any) -> dict[str, Any]:
    return {"file": path.name, "state": state, "count": count, **extra}


def _read_json(path: Path) -> tuple[Any, str | None]:
    if not path.is_file():
        return None, "absent"
    try:
        return json.loads(path.read_text(encoding="utf-8")), None
    except (OSError, ValueError) as exc:
        return None, f"unreadable: {exc.__class__.__name__}"


def _finite_xy(v: Any) -> tuple[float, float] | None:
    if not isinstance(v, (list, tuple)) or len(v) < 2:
        return None
    try:
        x, y = float(v[0]), float(v[1])
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(x) and math.isfinite(y)):
        return None
    return (x, y)


def _num(v: Any, default: float) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def load_tier1_native_placements(
    site_gis_dir: Path, *, known_sockets: set[str] | None = None, filename: str = TIER1_FILENAME
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Validated Tier 1 native-prop placements and a status record (`state`: absent/loaded/invalid).
    `filename=GROUND_NATIVE_FILENAME` reads the Phase 5A ground-derived rows with the same validation."""
    path = Path(site_gis_dir) / filename
    doc, err = _read_json(path)
    if err:
        return [], _status(path, "absent" if err == "absent" else "invalid", error=None if err == "absent" else err)
    rows = doc.get("placements") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        return [], _status(path, "invalid", error="missing `placements` list")
    out: list[dict[str, Any]] = []
    rejected = {"bad_row": 0, "unknown_socket": 0}
    for row in rows:
        if not isinstance(row, dict):
            rejected["bad_row"] += 1
            continue
        sock = str(row.get("socket") or "").strip()
        xy = _finite_xy(row.get("xy_nu"))
        if not sock or xy is None:
            rejected["bad_row"] += 1
            continue
        if known_sockets is not None and sock not in known_sockets:
            rejected["unknown_socket"] += 1
            continue
        out.append({
            "socket": sock,
            "xy_nu": xy,
            "heading_deg": _num(row.get("heading_deg"), 0.0) % 360.0,
            "z_offset_m": _num(row.get("z_offset_m"), 0.15),
            "auto_orient": bool(row.get("auto_orient")),
        })
    return out, _status(path, "loaded", len(out), rejected=rejected)


def load_tier2_modular_kit_placements(
    site_gis_dir: Path, *, known_kits: set[str] | None = None
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Validated Tier 2 modular-kit placements and a status record."""
    path = Path(site_gis_dir) / TIER2_FILENAME
    doc, err = _read_json(path)
    if err:
        return [], _status(path, "absent" if err == "absent" else "invalid", error=None if err == "absent" else err)
    rows = doc.get("placements") if isinstance(doc, dict) else None
    if not isinstance(rows, list):
        return [], _status(path, "invalid", error="missing `placements` list")
    out: list[dict[str, Any]] = []
    rejected = {"bad_row": 0, "unknown_kit": 0}
    for row in rows:
        if not isinstance(row, dict):
            rejected["bad_row"] += 1
            continue
        kit = str(row.get("kit") or "").strip()
        xy = _finite_xy(row.get("xy_nu"))
        if not kit or xy is None:
            rejected["bad_row"] += 1
            continue
        if known_kits is not None and kit not in known_kits:
            rejected["unknown_kit"] += 1
            continue
        out.append({
            "kit": kit,
            "xy_nu": xy,
            "heading_deg": _num(row.get("heading_deg"), 0.0) % 360.0,
            "z_m": _num(row.get("z_m"), 0.0),
            "params": {k: v for k, v in row.items() if k not in TIER2_CORE_KEYS},
        })
    return out, _status(path, "loaded", len(out), rejected=rejected)


def load_building_material_buckets(
    site_gis_dir: Path, buildings: list[dict[str, Any]] | None = None
) -> tuple[dict[str, dict[str, str]], dict[str, Any]]:
    """`building_id -> {"wall": bucket, "roof": bucket}` from the buckets file and/or inline fields."""
    path = Path(site_gis_dir) / MATERIAL_BUCKETS_FILENAME
    out: dict[str, dict[str, str]] = {}
    inline = 0
    for b in buildings or []:
        if not isinstance(b, dict):
            continue
        rec = {}
        if b.get("wall_material_bucket"):
            rec["wall"] = str(b["wall_material_bucket"]).strip().lower()
        if b.get("roof_material_bucket"):
            rec["roof"] = str(b["roof_material_bucket"]).strip().lower()
        if rec:
            out[str(b.get("id") or "")] = rec
            inline += 1
    doc, err = _read_json(path)
    from_file = 0
    if err is None:
        rows = doc.get("buildings") if isinstance(doc, dict) else None
        if isinstance(rows, dict):
            for bid, rec in rows.items():
                if not isinstance(rec, dict):
                    continue
                cur = out.setdefault(str(bid), {})
                for key in ("wall", "roof"):
                    if rec.get(key):
                        cur[key] = str(rec[key]).strip().lower()
                for key in ("wall_material", "roof_material"):
                    if rec.get(key):
                        cur[key] = str(rec[key]).strip()
                from_file += 1
    state = "loaded" if out else ("invalid" if err not in (None, "absent") else "absent")
    return out, {
        "file": path.name,
        "state": state,
        "count": len(out),
        "inline_records": inline,
        "file_records": from_file,
        "error": err if err not in (None, "absent") else None,
    }


def apply_material_buckets(
    buildings: list[dict[str, Any]],
    buckets: dict[str, dict[str, str]],
    available_materials: set[str] | None = None,
) -> dict[str, int]:
    """Override `wall_material` / `roof_material` in place from buckets; unknown buckets are left alone.

    A record's explicit `wall_material` / `roof_material` (nearest measured colour within the bucket) wins
    over the bucket default when it is in `available_materials` (or when no set is given)."""
    stats = {"wall_applied": 0, "roof_applied": 0, "unknown_bucket": 0}
    for b in buildings:
        rec = buckets.get(str(b.get("id") or ""))
        if not rec:
            continue
        wall = rec.get("wall")
        if wall:
            mat = WALL_BUCKET_TO_MATERIAL.get(wall)
            exact = rec.get("wall_material")
            if mat and exact and (available_materials is None or exact in available_materials):
                mat = exact
            if mat:
                b["wall_material"] = mat
                stats["wall_applied"] += 1
            else:
                stats["unknown_bucket"] += 1
        roof = rec.get("roof")
        if roof:
            mat = ROOF_BUCKET_TO_MATERIAL.get(roof)
            exact = rec.get("roof_material")
            if mat and exact and (available_materials is None or exact in available_materials):
                mat = exact
            if mat and available_materials is not None and mat not in available_materials:
                mat = "RoofSurface_Tar"
            if mat:
                b["roof_material"] = mat
                stats["roof_applied"] += 1
            else:
                stats["unknown_bucket"] += 1
    return stats


def expand_kit_native_sockets(
    placements: list[dict[str, Any]], kit_sockets: dict[str, list[dict[str, Any]]]
) -> list[dict[str, Any]]:
    """Turn Tier 2 kit placements into native GTA V prop instances via `native_prop_sockets.json`.

    Kit-local socket positions are glTF Y-up (`local_pos` = [x, y_up, z] metres, as written by the kit
    builders); they map to Z-up plan space as (x, -z) with height y_up, are rotated by the kit heading
    and offset from the kit origin. Returns `{"archetype", "xy_nu", "z_m", "heading_deg", "kit"}` rows.
    """
    out: list[dict[str, Any]] = []
    for pl in placements:
        sockets = kit_sockets.get(pl["kit"]) or []
        if not sockets:
            continue
        h = math.radians(pl["heading_deg"])
        c, s = math.cos(h), math.sin(h)
        ox, oy = pl["xy_nu"]
        for sk in sockets:
            arch = str(sk.get("archetype") or "")
            lp = sk.get("local_pos") or [0.0, 0.0, 0.0]
            if not arch or len(lp) < 3:
                continue
            lx, ly, lz = float(lp[0]), -float(lp[2]), float(lp[1])  # glTF Y-up -> Z-up
            out.append({
                "archetype": arch,
                "kit": pl["kit"],
                "xy_nu": (ox + c * lx - s * ly, oy + s * lx + c * ly),
                "z_m": pl["z_m"] + lz,
                "heading_deg": (pl["heading_deg"] + float(sk.get("rot_z_deg") or 0.0)) % 360.0,
            })
    return out


def load_building_enrichment(site_gis_dir: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    """Per-building Studio enrichment (typology, floors, roof style, edge roles) keyed by building id."""
    path = Path(site_gis_dir) / ENRICHMENT_FILENAME
    doc, err = _read_json(path)
    if err:
        return {}, _status(path, "absent" if err == "absent" else "invalid", error=None if err == "absent" else err)
    rows = doc.get("buildings") if isinstance(doc, dict) else None
    if not isinstance(rows, dict):
        return {}, _status(path, "invalid", error="missing `buildings` object")
    out = {str(k): v for k, v in rows.items() if isinstance(v, dict)}
    return out, _status(path, "loaded", len(out))
