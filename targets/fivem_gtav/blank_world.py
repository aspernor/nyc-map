"""Build a clean-room "blank world" FiveM resource that hides vanilla GTA V map pieces.

How it works
------------
GTA V loads Los Santos from thousands of named files:
  * ``.ymap``: what is placed where (buildings, roads, trees, LOD models, lights, interiors);
  * ``.ybn``: static collision for those pieces;
  * ``.ynd``: traffic path nodes (``nodes0.ynd`` .. ``nodes1023.ynd``).

FiveM lets a resource stream a file with the same name, which replaces the game's copy. This
module reads only the *file names* and lightweight bounding-box/flag headers from the local GTA V
install, then writes an empty file for each selected name. Nothing is copied out of Rockstar's
files: every output file is generated empty by fivefury.

Pool-safe spatial & semantic pruning
------------------------------------
FiveM caps how far a server may grow RAGE pools (`MapDataStore` +5,000 ymaps, `StaticBounds` +10,000
ybns). Blanking all ~11,045 ymaps and ~13,479 ybns overflows both pools and drops the city's own
collision. Instead, when spatial metadata is available (`INDEX_SCHEMA == 2`), `select_blank_names`:
  1. Unloads script-controlled IPL `.ymap`s (`MANUAL_STREAM_ONLY`, bit 0) at runtime via `RemoveIpl`
     (`data/ipls.json` in `city_world_loader`) at **zero** pool cost;
  2. Includes both base and GTA Online MP replacement packs (`mpheist` `hei_*`, `mpapartment` `apa_*`,
     `mplowrider*` `lr_*`, `mpbiker` `bkr_*`), skipping only unloaded Cayo Perico (`mph4_*`), North
     Yankton (`_prologue`), MLO interior definitions (`YmapContentFlags.MLO`), pure occluders, and
     `ma@*` / `INSTANCE_LIST` procedural grass;
  3. Blanks **100%** of `YmapContentFlags.MASK_LODS` (`ENTITIES_LOD | ENTITIES_CONTAINER_LOD`) `.ymap`s
     island-wide (removing Mount Chiliad, Vinewood Hills, distant terrain, and Los Santos skyline),
     blanks `LOD_LIGHTS | DISTANT_LOD_LIGHTS` `.ymap`s covering the active city view (without using the
     global `SetArtificialLightsState` blackout), blanks HD `.ymap`s by `streamingExtents` proximity
     within the `MapDataStore` budget, and blanks static map `.ybn`s across the convex hull of the
     city (covering rivers/harbors with no collision holes).
"""
from __future__ import annotations

import argparse
import json
import re
import struct
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

import fivefury as ff
from fivefury import GameTarget, Vector3
from fivefury.meta import read_meta

DEFAULT_GTA_ROOT = Path(r"D:\Program Files (x86)\Epic Games\GTAVEnhanced")
DEFAULT_OUT_ROOT = Path(r"D:\nyc-map-build\fivem_out\resources")
DEFAULT_INDEX = Path(r"D:\nyc-map-build\blank_world\vanilla_index.json")
DEFAULT_DLC_INDEX = Path(r"D:\nyc-map-build\blank_world\dlc_index.json")
DEFAULT_SPATIAL_CACHE = Path(r"D:\nyc-map-build\blank_world\spatial_scan.json")
DEFAULT_HEISTISLAND_CACHE = Path(r"D:\nyc-map-build\blank_world\heistisland_hashes.json")
DEFAULT_TILES_JSON = Path(__file__).resolve().parents[2] / "pipeline" / "work" / "tiles_v6.json"
DEFAULT_IPLS_OUT = (
    Path(__file__).resolve().parent / "resources" / "city_world_loader" / "data" / "ipls.json"
)

RESOURCE_NAME = "city_blank_world"
BLANK_TYPES = ("ymap", "ybn", "ynd")
INDEX_SCHEMA = 2

POOL_LIMITS = {"ymap": 5000, "ybn": 10000}
# Each compiled cluster streams 3 .ymap and up to ~16 .ybn files. The 81 Core V1 clusters use
# 243 .ymap / ~1,280 .ybn; the planned expansion packs add roughly 40 clusters (~120 .ymap,
# ~640 .ybn). 450 .ymap slots cover that with margin while leaving room to blank every vanilla
# map piece the city can see (about 4,300 .ymap plus ~200 occluders).
CITY_RESERVE = {"ymap": 450, "ybn": 3000}

DEFAULT_SKIP_SOURCES = (
    "mph4_",
    "/levels/mpheist4/",
    "/_prologue/",
)

KEEP_COLLISION_FOLDERS = frozenset({
    "props",
    "int_props",
    "vehiclemods",
    "vehicles",
    "weapons",
    "peds",
    "componentpeds",
    "streamedpeds",
})

PLACEHOLDER_COLLISION_Z = -4000.0
PARKED_EXTENTS_Z = -9000.0

YBN_PAD_M = 180.0
HD_YMAP_PAD_M = 240.0
LIGHT_YMAP_PAD_M = 0.0

_CF_MASK_LODS = int(ff.YmapContentFlags.MASK_LODS)            # 6 (ENTITIES_LOD=2 | ENTITIES_CONTAINER_LOD=4)
_CF_MLO = int(ff.YmapContentFlags.MLO)                        # 8
_CF_OCCLUDER = int(ff.YmapContentFlags.OCCLUDER)              # 32
_CF_MASK_LOD_LIGHTS = int(ff.YmapContentFlags.MASK_LOD_LIGHTS)  # 384 (LOD_LIGHTS=128 | DISTANT_LOD_LIGHTS=256)
_CF_INSTANCE_LIST = int(ff.YmapContentFlags.INSTANCE_LIST)    # 1024
_CF_GRASS_PHYSICS = _CF_INSTANCE_LIST | int(ff.YmapContentFlags.ENTITIES_USING_PHYSICS)  # 1088

_YND_AREA_RE = re.compile(r"^nodes(\d+)$")


def check_budget(names: dict[str, list[str]], freed: dict[str, int] | None = None,
                 island_wide: bool = False) -> list[str]:
    """Problems when the blank set would leave less than CITY_RESERVE free in a pool. ``freed``: vanilla
    slots the level swap unmounted (they hold no file any more, so the pool has that much more room).
    ``island_wide`` (level swap): map files are not checked; see ``select_blank_names``."""
    problems = []
    for ext, limit in POOL_LIMITS.items():
        if island_wide and ext == "ymap":
            continue
        budget = limit + (freed or {}).get(ext, 0) - CITY_RESERVE[ext]
        if len(names.get(ext, [])) > budget:
            problems.append(
                f"{len(names[ext])} blank .{ext} files exceed the budget of {budget} "
                f"(pool limit {limit} minus {CITY_RESERVE[ext]} kept for the city)"
            )
    return problems


def iter_game_archives(gta_root: Path, scope: str = "all") -> list[Path]:
    """Return the top-level archives that can carry map files."""
    root = Path(gta_root)
    archives = sorted(root.glob("x64*.rpf")) if scope == "all" else []
    archives += sorted((root / "update").glob("update*.rpf"))
    for dlc_root in (root / "update" / "x64" / "dlcpacks", root / "x64" / "dlcpacks"):
        if dlc_root.is_dir():
            archives += sorted(dlc_root.glob("*/dlc*.rpf"))
    return archives


def is_map_collision(source_path: str) -> bool:
    """True when a .ybn path is static map collision (under a levels folder, not a prop/vehicle)."""
    parts = [part.removesuffix(".rpf") for part in source_path.replace("\\", "/").lower().split("/")]
    if "levels" not in parts:
        return False
    return not any(part in KEEP_COLLISION_FOLDERS for part in parts)


def _record(index: dict[str, dict[str, str]], ext: str, stem: str, source: str) -> None:
    bucket = index[ext]
    if ext == "ybn":
        # Keep the name if *any* copy is prop/vehicle collision: blanking it would break that prop.
        if stem not in bucket or (is_map_collision(bucket[stem]) and not is_map_collision(source)):
            bucket[stem] = source
    else:
        bucket.setdefault(stem, source)


def scan_game_files(
    gta_root: Path = DEFAULT_GTA_ROOT,
    *,
    archives: Iterable[Path] | None = None,
    progress: Callable[[str], None] | None = None,
) -> dict:
    """Read the names and lightweight spatial/flag headers of every .ymap/.ybn/.ynd in game archives."""
    gta_root = Path(gta_root)
    root_text = str(gta_root).replace("\\", "/").rstrip("/") + "/"
    index: dict[str, dict[str, str]] = {ext: {} for ext in BLANK_TYPES}
    meta: dict[str, dict[str, dict[str, Any]]] = {"ymap": {}, "ybn": {}}
    errors: list[str] = []
    archive_list = list(archives) if archives is not None else iter_game_archives(gta_root)
    started = time.time()
    for n, archive_path in enumerate(archive_list, 1):
        archive = ff.RpfArchive.from_path(archive_path)
        try:
            nested = archive.load_nested_archives(recursive=True, strict=False)
            for arc in [archive, *nested]:
                where = str(arc.source_path or archive_path).replace("\\", "/")
                if where.lower().startswith(root_text.lower()):
                    where = where[len(root_text):]
                can_read_raw = hasattr(arc, "read_entry_bytes")
                can_read_sa = hasattr(arc, "read_entry_standalone")
                for entry in arc.iter_entries():
                    name = str(entry.name).lower()
                    stem, dot, ext = name.rpartition(".")
                    if not (dot and ext in index):
                        continue
                    src = f"{where}/{entry.path}"
                    _record(index, ext, stem, src)
                    if ext == "ybn" and is_map_collision(index["ybn"][stem]) and can_read_raw:
                        try:
                            raw = arc.read_entry_bytes(entry)
                            if len(raw) >= 0x40:
                                mx0, my0, _ = struct.unpack_from("<3f", raw, 0x20)
                                mn0, mn1, _ = struct.unpack_from("<3f", raw, 0x30)
                                meta["ybn"][stem] = {"bbox": [round(mn0, 1), round(mn1, 1), round(mx0, 1), round(my0, 1)]}
                        except Exception:
                            pass
                    elif ext == "ymap" and can_read_sa:
                        try:
                            root_doc = read_meta(arc.read_entry_standalone(entry)).decoded_root
                            emin = root_doc.get("entitiesExtentsMin", (0.0, 0.0, 0.0))
                            emax = root_doc.get("entitiesExtentsMax", (0.0, 0.0, 0.0))
                            smin = root_doc.get("streamingExtentsMin", (0.0, 0.0, 0.0))
                            smax = root_doc.get("streamingExtentsMax", (0.0, 0.0, 0.0))
                            meta["ymap"][stem] = {
                                "flags": int(root_doc.get("flags", 0)),
                                "cflags": int(root_doc.get("contentFlags", 0)),
                                "ebox": [round(emin[0], 1), round(emin[1], 1), round(emax[0], 1), round(emax[1], 1)],
                                "sbox": [round(smin[0], 1), round(smin[1], 1), round(smax[0], 1), round(smax[1], 1)],
                            }
                        except Exception:
                            pass
                errors.extend(f"{where}: {err}" for err in (arc.nested_errors or []))
        finally:
            archive.close()
        if progress:
            counts = ", ".join(f"{len(index[e])} {e}" for e in BLANK_TYPES)
            progress(f"[{n}/{len(archive_list)}] {archive_path.name}: {counts} ({time.time() - started:.0f}s)")
    return {
        "schema": INDEX_SCHEMA,
        "game_root": str(gta_root),
        "archives": len(archive_list),
        "scanned_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "counts": {ext: len(index[ext]) for ext in BLANK_TYPES},
        "errors": errors,
        "files": index,
        "meta": meta,
    }


def _hydrate_from_spatial_cache(gta_root: Path, cache_path: Path) -> dict | None:
    if not cache_path.is_file():
        return None
    raw = json.loads(cache_path.read_text(encoding="utf-8"))
    if not all(k in raw for k in ("ymap", "ybn", "ynd")):
        return None
    files: dict[str, dict[str, str]] = {"ymap": {}, "ybn": {}, "ynd": {}}
    meta: dict[str, dict[str, dict[str, Any]]] = {"ymap": {}, "ybn": {}}
    for stem, info in raw["ymap"].items():
        files["ymap"][stem] = info["src"]
        meta["ymap"][stem] = {
            "flags": int(info.get("flags", 0)),
            "cflags": int(info.get("cflags", 0)),
            "ebox": info.get("ebox"),
            "sbox": info.get("sbox"),
        }
    for stem, info in raw["ybn"].items():
        # Preserve prop/vehicle exclusion encoded in `map == False`
        files["ybn"][stem] = info["src"] if info.get("map", True) else "x64e.rpf/levels/gta5/props/keep.rpf/" + stem + ".ybn"
        if info.get("bbox"):
            meta["ybn"][stem] = {"bbox": info["bbox"]}
    for stem, info in raw["ynd"].items():
        files["ynd"][stem] = info["src"]
    return {
        "schema": INDEX_SCHEMA,
        "game_root": str(gta_root),
        "archives": 122,
        "scanned_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "counts": {ext: len(files[ext]) for ext in BLANK_TYPES},
        "errors": [],
        "files": files,
        "meta": meta,
    }


def load_or_scan_index(
    gta_root: Path = DEFAULT_GTA_ROOT,
    index_path: Path = DEFAULT_INDEX,
    *,
    scope: str = "all",
    rescan: bool = False,
    progress: Callable[[str], None] | None = None,
) -> dict:
    index_path = Path(index_path)
    if not rescan and index_path.is_file():
        cached = json.loads(index_path.read_text(encoding="utf-8"))
        if cached.get("schema") == INDEX_SCHEMA and cached.get("game_root") == str(gta_root):
            return cached
    if not rescan and scope == "all":
        hydrated = _hydrate_from_spatial_cache(Path(gta_root), DEFAULT_SPATIAL_CACHE)
        if hydrated is not None:
            index_path.parent.mkdir(parents=True, exist_ok=True)
            index_path.write_text(json.dumps(hydrated, indent=0, sort_keys=True), encoding="utf-8")
            return hydrated
    index = scan_game_files(gta_root, archives=iter_game_archives(gta_root, scope), progress=progress)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text(json.dumps(index, indent=0, sort_keys=True), encoding="utf-8")
    return index


def streamed_names(resources_root: Path, *, skip: Iterable[str] = (RESOURCE_NAME,)) -> set[str]:
    """Lower-case file names streamed by the other resources (so the blank world never hides them)."""
    names: set[str] = set()
    resources_root = Path(resources_root)
    if not resources_root.is_dir():
        return names
    skipped = {s.lower() for s in skip}
    for resource in resources_root.iterdir():
        if not resource.is_dir() or resource.name.lower() in skipped:
            continue
        for stream_dir in resource.glob("stream*"):
            if stream_dir.is_dir():
                names.update(p.name.lower() for p in stream_dir.rglob("*") if p.is_file())
    return names


def load_city_tile_coords(tiles_path: Path = DEFAULT_TILES_JSON) -> list[tuple[float, float]]:
    """Load `(x, y)` centres of all 140 m city blocks from `tiles_v6.json`."""
    tiles_path = Path(tiles_path)
    if not tiles_path.is_file():
        return []
    raw = json.loads(tiles_path.read_text(encoding="utf-8"))
    return [(float(t["gc"][0]), float(t["gc"][1])) for t in raw if isinstance(t, dict) and "gc" in t]


def load_compiled_focus_coords(out_root: Path = DEFAULT_OUT_ROOT) -> list[tuple[float, float]]:
    """Load `(x, y)` anchor points from compiled map/slot resources in `out_root` plus harbor QA points."""
    out_root = Path(out_root)
    pts: list[tuple[float, float]] = [(-245.0, 136.0), (-245.0, -900.0), (600.0, 600.0)]
    if not out_root.is_dir():
        return pts
    candidates: list[Path] = sorted(out_root.glob("city_map_*"))
    base_world = out_root / "nyc_base_world"
    if base_world.is_dir():
        candidates.append(base_world)
    slots_root = out_root / "[slots]"
    if slots_root.is_dir():
        candidates.extend(sorted(slots_root.glob("nyc_slot_*")))
    for res_dir in candidates:
        for sdir in (res_dir / "stream_enhanced", res_dir / "stream"):
            if not sdir.is_dir():
                continue
            for ymap_path in sorted(sdir.glob("*_lod.ymap")):
                try:
                    ymap = ff.read_ymap(ymap_path.read_bytes())
                    for ent in ymap.entities:
                        pts.append((float(ent.position.x), float(ent.position.y)))
                except Exception:
                    continue
    return pts


def verify_compressed_bounds_suppression(
    index_files: dict[str, dict[str, str]],
    meta: dict[str, dict[str, dict[str, Any]]],
    tile_coords: Sequence[tuple[float, float]],
    *,
    exclude: set[str] | None = None,
    freed: dict[str, int] | None = None,
    island_wide: bool = False,
) -> dict[str, Any]:
    """Verify vanilla Los Santos rooftops, peds/traffic paths, and minimap LODs are suppressed across compressed NYC bounds."""
    selected = select_blank_names(
        index_files,
        exclude=exclude,
        meta=meta,
        tile_coords=tile_coords,
        island_wide=island_wide,
        freed=freed,
    )
    budget_problems = check_budget(selected, freed=freed, island_wide=island_wide)

    ymap_sel = set(selected.get("ymap", []))
    ybn_sel = set(selected.get("ybn", []))
    ynd_sel = set(selected.get("ynd", []))
    exclude_low = {e.lower() for e in (exclude or set())}

    # Verify 100% of active vanilla LOD skyline ymaps (rooftops/minimap horizon) are suppressed
    leaked_lods: list[str] = []
    for stem, src in (index_files.get("ymap") or {}).items():
        if f"{stem}.ymap" in exclude_low or _is_inactive_cayo_or_prologue(stem, src):
            continue
        m = (meta.get("ymap") or {}).get(stem) or {}
        if (int(m.get("flags", 0)) & 1) != 0:
            continue
        if (int(m.get("cflags", 0)) & _CF_MASK_LODS) != 0 and stem not in ymap_sel:
            leaked_lods.append(stem)

    # Verify all vanilla traffic/ped path .ynd files are blanked (unless excluded as ours)
    leaked_ynd = [
        stem
        for stem in (index_files.get("ynd") or {})
        if f"{stem}.ynd" not in exclude_low and stem not in ynd_sel
    ]

    return {
        "valid": not budget_problems and not leaked_lods and not leaked_ynd,
        "selected_counts": {k: len(v) for k, v in selected.items()},
        "budget_problems": budget_problems,
        "leaked_lods": sorted(leaked_lods),
        "leaked_ynd": sorted(leaked_ynd),
        "ybn_suppressed_count": len(ybn_sel),
    }


def extract_ipl_names(index: dict) -> list[str]:
    """Return sorted script-controlled IPL `.ymap` stems (`MANUAL_STREAM_ONLY`, bit 0) to unload via `RemoveIpl`."""
    ymap_meta = (index.get("meta") or {}).get("ymap") or {}
    ymap_files = (index.get("files") or {}).get("ymap") or {}
    ipls: set[str] = set()
    for stem, m in ymap_meta.items():
        src = str(ymap_files.get(stem, "")).lower()
        if "mph4" in stem or "mpheist4" in src or stem.startswith("h4_"):
            continue
        if (int(m.get("flags", 0)) & 1) != 0:
            ipls.add(stem)
    return sorted(ipls)


def _is_inactive_cayo_or_prologue(stem: str, source: str) -> bool:
    low = source.lower()
    return (
        "mph4" in stem
        or "mpheist4" in low
        or "/_prologue/" in low
        or stem.startswith(("plg_", "prologue", "h4_"))
    )


def _valid_box(b: Any) -> bool:
    return bool(b and len(b) == 4 and b[2] >= b[0] and b[3] >= b[1] and b != [0.0, 0.0, 0.0, 0.0])


def _joaat(text: str) -> int:
    h = 0
    for b in text.lower().encode("ascii", errors="ignore"):
        h = (h + b) & 0xFFFFFFFF
        h = (h + ((h << 10) & 0xFFFFFFFF)) & 0xFFFFFFFF
        h ^= h >> 6
    h = (h + ((h << 3) & 0xFFFFFFFF)) & 0xFFFFFFFF
    h ^= h >> 11
    return (h + ((h << 15) & 0xFFFFFFFF)) & 0xFFFFFFFF


def load_heistisland_hashes(
    gta_root: Path = DEFAULT_GTA_ROOT,
    cache_path: Path = DEFAULT_HEISTISLAND_CACHE,
) -> set[int]:
    """Return container/ymap hashes already culled at zero pool cost by `SetMapdatacullboxEnabled('HeistIsland', true)`."""
    cache_path = Path(cache_path)
    if cache_path.is_file():
        return set(json.loads(cache_path.read_text(encoding="utf-8")))
    update_rpf = Path(gta_root) / "update" / "update.rpf"
    if not update_rpf.is_file():
        return set()
    hashes: list[int] = []
    arc = ff.RpfArchive.from_path(update_rpf)
    try:
        for entry in arc.iter_entries():
            if "mapdatacullboxes" in entry.name.lower():
                ymt = ff.read_ymt(arc.read_entry_standalone(entry))
                hi_hash = _joaat("heistisland")
                for node in ymt.pso.root.fields.get("hash_37B8D303", ()):
                    if int(node.fields["name"].hash) == hi_hash:
                        hashes = sorted(int(c) for c in node.fields.get("hash_EFC0E923", ()))
                        break
                break
    finally:
        arc.close()
    if hashes:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(hashes), encoding="utf-8")
    return set(hashes)


def select_blank_names(
    index_files: dict[str, dict[str, str]],
    exclude: set[str] | None = None,
    *,
    meta: dict[str, dict[str, dict[str, Any]]] | None = None,
    tile_coords: Sequence[tuple[float, float]] | None = None,
    focus_coords: Sequence[tuple[float, float]] | None = None,
    culled_hashes: set[int] | None = None,
    ymap_budget: int | None = None,
    ybn_budget: int | None = None,
    island_wide: bool = False,
    freed: dict[str, int] | None = None,
) -> dict[str, list[str]]:
    """Pick the vanilla names to blank, applying pool-safe spatial & IPL pruning when metadata is provided.

    ``island_wide`` (with the level swap, which unmounts Los Santos itself): also blank what is left
    elsewhere on the island -- DLC map pieces outside the city, interiors, grass, occluders, and all map
    collision -- nearest to the city first, as far as the pools allow (``freed`` slots included).
    """
    exclude_set = {e.lower() for e in (exclude or set())}
    use_spatial = bool(meta and tile_coords)

    z_ybn_hull = z_ymap_hull = z_focus = z_lights = None
    sbox_fn = None
    if use_spatial:
        from shapely import box as sbox_fn
        from shapely.ops import unary_union

        r_ybn = 75.0 + YBN_PAD_M
        z_ybn_hull = unary_union([sbox_fn(x - r_ybn, y - r_ybn, x + r_ybn, y + r_ybn) for x, y in tile_coords]).convex_hull
        z_ymap_hull = z_ybn_hull.buffer(HD_YMAP_PAD_M)
        f_pts = list(focus_coords) if focus_coords else list(tile_coords)
        z_focus = unary_union([sbox_fn(x - 25.0, y - 25.0, x + 25.0, y + 25.0) for x, y in f_pts])
        z_lights = z_focus.buffer(650.0)

    selected: dict[str, list[str]] = {}
    for ext in BLANK_TYPES:
        ext_meta = (meta or {}).get(ext) or {}
        if ext == "ymap" and use_spatial:
            tier_lods: list[str] = []
            tier_lights: list[tuple[float, str]] = []
            tier_far_lights: list[tuple[float, str]] = []
            tier_hd_candidates: list[tuple[float, str]] = []
            tier_far: list[tuple[float, str]] = []      # island-wide: outside the city hull
            tier_maybe_culled: list[tuple[float, str]] = []
            for stem, source in index_files.get("ymap", {}).items():
                if f"{stem}.ymap" in exclude_set:
                    continue
                if _is_inactive_cayo_or_prologue(stem, source):
                    continue
                low = source.lower()
                m = ext_meta.get(stem)
                if m is None:
                    tier_lods.append(stem)
                    continue
                fl = int(m.get("flags", 0))
                cf = int(m.get("cflags", 0))
                if (fl & 1) != 0:
                    # Script-controlled IPL -> unloaded at runtime by RemoveIpl in city_world_loader
                    continue
                box_coords = m.get("sbox") if _valid_box(m.get("sbox")) else m.get("ebox")
                geom = sbox_fn(*box_coords) if _valid_box(box_coords) else None
                dist = round(float(z_focus.distance(geom)), 2) if geom is not None else 0.0
                if (cf & _CF_MLO) != 0 or "/interiors/" in low or "milo" in stem:
                    if island_wide:
                        tier_far.append((dist, stem))   # interiors (apartments, garages...)
                    continue

                if (cf & _CF_OCCLUDER) != 0 or "_occl_" in stem:
                    # Vanilla occluders are invisible boxes the renderer uses to skip whatever is
                    # behind them; left in, they hide parts of our city where Los Santos stood.
                    if geom is None or z_ymap_hull.intersects(geom):
                        tier_lods.append(stem)
                    elif island_wide:
                        tier_far.append((dist, stem))
                    continue
                if cf in (0, _CF_INSTANCE_LIST, _CF_GRASS_PHYSICS) or "_grass_" in stem:
                    if island_wide:
                        tier_far.append((dist, stem))   # grass batches on the old hills
                    continue

                if (cf & _CF_MASK_LODS) != 0 or stem.endswith(("_slod", "_slod2", "_slod3", "_slod4")):
                    # Blank 100% of LOD & SLOD container ymaps island-wide (Mount Chiliad, hills, skyline)
                    tier_lods.append(stem)
                elif (cf & _CF_MASK_LOD_LIGHTS) != 0:
                    eb = m.get("ebox")
                    ldist = round(float(z_focus.distance(sbox_fn(*eb))), 2) if _valid_box(eb) else 0.0
                    if geom is None or z_ymap_hull.intersects(geom):
                        tier_lights.append((ldist, stem))
                    else:
                        # LOD lights show for kilometres at night. Blank the ones far from the city too,
                        # but last, so a tight budget drops these before any HD ymap.
                        tier_far_lights.append((ldist, stem))
                else:
                    # Skip HD ymaps strictly inside HeistIsland's [-1000..8000, -8000..6200] cullbox when already culled
                    if culled_hashes and box_coords and box_coords[0] >= -950.0 and box_coords[2] <= 7950.0:
                        base_st = stem.split("_strm_")[0].split("_long_")[0].split("_critical_")[0]
                        rpf_st = low.replace("\\", "/").rsplit("/", 2)[-2].removesuffix(".rpf") if "/" in low else ""
                        if _joaat(stem) in culled_hashes or _joaat(base_st) in culled_hashes or _joaat(rpf_st) in culled_hashes:
                            # Only the parent name is in the cull box list; whether the game culls the
                            # child is unproven, so island-wide these are blanked last.
                            if island_wide:
                                tier_maybe_culled.append((dist, stem))
                            continue
                    if geom is None:
                        tier_hd_candidates.append((0.0, stem))
                    elif z_ymap_hull.intersects(geom):
                        tier_hd_candidates.append((dist, stem))
                    elif island_wide:
                        tier_far.append((dist, stem))

            cap = ymap_budget if ymap_budget is not None else (
                POOL_LIMITS["ymap"] + (freed or {}).get("ymap", 0) - CITY_RESERVE["ymap"] - 50)
            if island_wide and ymap_budget is None:
                # Do not let a level swap exceed the client-side MapDataStore growth cap.
                # name reuses its pool slot (verified 2026-11-29: 10,317 streamed map files against a +5,000
                # growth cap left the city intact), and fxserver_setup starts the blank world after the
                # city, so a shortfall could only leave far-away blanks unregistered.
                cap = min(cap, POOL_LIMITS["ymap"] - CITY_RESERVE["ymap"] - 50)
            tier_lights.sort()
            tier_far_lights.sort()
            tier_hd_candidates.sort()
            tier_far.sort()
            tier_maybe_culled.sort()
            tier_hd_zero = [st for d, st in tier_hd_candidates if d == 0.0]
            tier_hd_rest = [st for d, st in tier_hd_candidates if d > 0.0]
            ordered = [*tier_lods, *tier_hd_zero, *(st for _, st in tier_lights), *tier_hd_rest,
                       *(st for _, st in tier_far_lights), *(st for _, st in tier_far),
                       *(st for _, st in tier_maybe_culled)]
            selected["ymap"] = sorted(ordered[:cap])
            continue

        if ext == "ybn" and use_spatial:
            ybn_candidates: list[tuple[float, str]] = []
            for stem, source in index_files.get("ybn", {}).items():
                if f"{stem}.ybn" in exclude_set or not is_map_collision(source):
                    continue
                low = source.lower()
                if stem.startswith("ma@") or _is_inactive_cayo_or_prologue(stem, source):
                    continue
                if not island_wide and ("/interiors/" in low or "_int" in stem or "milo" in stem):
                    continue
                bb = (ext_meta.get(stem) or {}).get("bbox")
                if _valid_box(bb):
                    geom = sbox_fn(*bb)
                    if not island_wide and not z_ybn_hull.intersects(geom):
                        continue
                    dist = round(float(z_focus.distance(geom)), 2)
                else:
                    dist = 0.0
                ybn_candidates.append((dist, stem))
            ybn_candidates.sort()
            ybn_cap = ybn_budget
            if ybn_cap is None and island_wide:
                ybn_cap = POOL_LIMITS["ybn"] - CITY_RESERVE["ybn"] - 50
            if ybn_cap is not None:
                ybn_candidates = ybn_candidates[:ybn_cap]
            selected["ybn"] = sorted(st for _, st in ybn_candidates)
            continue

        names: list[str] = []
        for stem, source in index_files.get(ext, {}).items():
            if f"{stem}.{ext}" in exclude_set:
                continue
            if ext == "ybn" and not is_map_collision(source):
                continue
            names.append(stem)
        selected[ext] = sorted(names)
    return selected


def _game_target(game: str | GameTarget) -> GameTarget:
    if isinstance(game, GameTarget):
        return game
    return GameTarget.GTA5_ENHANCED if "enhanced" in str(game).lower() or "gen9" in str(game).lower() else GameTarget.GTA5


def blank_ymap_bytes(stem: str) -> bytes:
    parked = Vector3(0.0, 0.0, PARKED_EXTENTS_Z)
    ymap = ff.Ymap(
        name=stem,
        streaming_extents_min=parked,
        streaming_extents_max=parked,
        entities_extents_min=parked,
        entities_extents_max=parked,
    )
    return ymap.to_bytes()


def blank_ybn_bytes(game: GameTarget) -> bytes:
    z = PLACEHOLDER_COLLISION_Z
    triangle = [(Vector3(0.0, 0.0, z), Vector3(0.01, 0.0, z), Vector3(0.0, 0.01, z))]
    bound = ff.build_bound_from_triangles(triangle)
    return ff.build_ybn_bytes(ff.Ybn.from_bound(bound, game=game), game=game)


def blank_ynd_bytes(stem: str, game: GameTarget) -> bytes:
    match = _YND_AREA_RE.match(stem)
    area = int(match.group(1)) if match else None
    return ff.build_ynd_bytes(ff.Ynd(area_id=area, game=game), game=game)


def _write_if_changed(path: Path, data: bytes) -> bool:
    if path.is_file() and path.stat().st_size == len(data) and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return True


FXMANIFEST = """-- Generated by targets/fivem_gtav/blank_world.py. Do not edit by hand.
-- Streams an empty file in place of active vanilla map placements, map collisions and traffic path
-- files overlapping the city, keeping well within MapDataStore (+5000) and StaticBounds (+10000).
fx_version 'cerulean'
game 'gta5'
lua54 'yes'
this_is_a_map 'yes'
"""


def build_blank_world(
    names: dict[str, list[str]],
    out_dir: Path,
    *,
    game: str | GameTarget = GameTarget.GTA5_ENHANCED,
) -> dict:
    """Write the resource: empty files under stream_enhanced/ (Gen9) or stream/ (Gen8), plus manifest."""
    target = _game_target(game)
    out_dir = Path(out_dir)
    stream_dir = out_dir / ("stream_enhanced" if target is GameTarget.GTA5_ENHANCED else "stream")
    wanted: dict[Path, bytes] = {}
    ybn_data = blank_ybn_bytes(target)
    for stem in names.get("ymap", []):
        wanted[stream_dir / "ymap" / f"{stem}.ymap"] = blank_ymap_bytes(stem)
    for stem in names.get("ybn", []):
        wanted[stream_dir / "ybn" / f"{stem}.ybn"] = ybn_data
    for stem in names.get("ynd", []):
        wanted[stream_dir / "ynd" / f"{stem}.ynd"] = blank_ynd_bytes(stem, target)
    wanted[out_dir / "fxmanifest.lua"] = FXMANIFEST.encode("utf-8")
    stale_client = out_dir / "client.lua"
    if stale_client.is_file():
        stale_client.unlink()

    written = sum(_write_if_changed(path, data) for path, data in wanted.items())
    removed = 0
    for stale_root in (out_dir / "stream", out_dir / "stream_enhanced"):
        if stale_root.is_dir():
            for path in stale_root.rglob("*"):
                if path.is_file() and path not in wanted:
                    path.unlink()
                    removed += 1
    report = {
        "resource": out_dir.name,
        "game": target.value,
        "counts": {ext: len(names.get(ext, [])) for ext in BLANK_TYPES},
        "files_written": written,
        "files_removed": removed,
    }
    (out_dir / "blank_world_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gta-root", type=Path, default=DEFAULT_GTA_ROOT)
    parser.add_argument("--out-root", type=Path, default=DEFAULT_OUT_ROOT)
    parser.add_argument(
        "--scope",
        choices=("all", "dlc"),
        default="all",
        help="all: base + update + DLC filtered spatially to city budget (default); dlc: update + DLC only",
    )
    parser.add_argument("--index", type=Path, default=None, help="scan cache (defaults per scope)")
    parser.add_argument("--tiles", type=Path, default=DEFAULT_TILES_JSON, help="city block coordinates JSON")
    parser.add_argument("--ipls-out", type=Path, default=DEFAULT_IPLS_OUT, help="output ipls.json for city_world_loader")
    parser.add_argument("--ymap-budget", type=int, default=None, help="optional cap on blank .ymap files")
    parser.add_argument("--ybn-budget", type=int, default=None, help="optional cap on blank .ybn files")
    parser.add_argument("--no-spatial", action="store_true", help="disable spatial/IPL pruning (overflows pools)")
    parser.add_argument("--game", default="gta5_enhanced")
    parser.add_argument("--rescan", action="store_true", help="scan the game files again instead of using the cache")
    parser.add_argument("--types", default=",".join(BLANK_TYPES), help="file types to blank, e.g. ymap or ymap,ybn,ynd")
    parser.add_argument(
        "--skip-sources",
        default=",".join(DEFAULT_SKIP_SOURCES),
        help="comma-separated path fragments; vanilla files whose source path contains one are left alone",
    )
    args = parser.parse_args()

    index_path = args.index or (DEFAULT_DLC_INDEX if args.scope == "dlc" else DEFAULT_INDEX)
    index = load_or_scan_index(
        args.gta_root,
        index_path,
        scope=args.scope,
        rescan=args.rescan,
        progress=lambda m: print(m, flush=True),
    )
    ipl_list = extract_ipl_names(index)
    if ipl_list and args.ipls_out:
        args.ipls_out.parent.mkdir(parents=True, exist_ok=True)
        args.ipls_out.write_text(json.dumps(ipl_list, indent=2) + "\n", encoding="utf-8")

    exclude = streamed_names(args.out_root)
    # With the level swap (city_level), Los Santos's map archives are not mounted at all: their names no
    # longer exist in the game, so blanking them would only spend pool slots.
    from targets.fivem_gtav.level_swap import freed_slots, removed_names
    swapped = removed_names(args.out_root)
    exclude |= swapped
    island_wide = bool(swapped)
    freed = freed_slots(args.out_root) if island_wide else {}
    types = {t.strip().lower() for t in args.types.split(",") if t.strip()}
    skips = [s.strip().lower() for s in args.skip_sources.split(",") if s.strip()]
    files = {
        ext: {stem: src for stem, src in index["files"].get(ext, {}).items() if not any(s in src.lower() for s in skips)}
        for ext in BLANK_TYPES
        if ext in types
    }
    tile_coords = [] if args.no_spatial else load_city_tile_coords(args.tiles)
    focus_coords = [] if args.no_spatial else load_compiled_focus_coords(args.out_root)
    culled_hashes = set() if args.no_spatial else load_heistisland_hashes(args.gta_root)
    names = select_blank_names(
        files,
        exclude,
        meta=None if args.no_spatial else index.get("meta"),
        tile_coords=tile_coords,
        focus_coords=focus_coords,
        culled_hashes=culled_hashes,
        ymap_budget=args.ymap_budget,
        ybn_budget=args.ybn_budget,
        island_wide=island_wide,
        freed=freed,
    )
    problems = check_budget(names, freed, island_wide)
    if problems and not args.no_spatial:
        raise SystemExit("Blank world exceeds pool budget:\n  " + "\n  ".join(problems))
    report = build_blank_world(names, args.out_root / RESOURCE_NAME, game=args.game)
    print(
        json.dumps(
            {
                "scope": args.scope,
                "index_counts": index["counts"],
                "ipls_exported": len(ipl_list),
                "scan_errors": len(index["errors"]),
                "budget_warnings": problems,
                **report,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
