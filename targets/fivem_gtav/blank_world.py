"""Build a clean-room "blank world" FiveM resource that hides vanilla GTA V map pieces.

How it works
------------
GTA V loads Los Santos from thousands of named files:
  * ``.ymap``: what is placed where (buildings, roads, trees, LOD models, lights, interiors);
  * ``.ybn``: static collision for those pieces;
  * ``.ynd``: traffic path nodes (``nodes0.ynd`` .. ``nodes1023.ynd``).

FiveM lets a resource stream a file with the same name, which replaces the game's copy. This
module reads only the *file names* from the local GTA V install, then writes an empty file for each
name. Nothing is copied out of Rockstar's files: every output file is generated empty by fivefury.

Scope: DLC and title-update pieces only (default)
-------------------------------------------------
Every streamed file takes a slot in a game pool, and FiveM caps how far a server may grow them
(MapDataStore +5,000 ymaps, StaticBounds +10,000 ybns). Blanking the whole base map needs ~11,000
ymaps and ~13,500 ybns: the pools overflow and the city's own files no longer load. So the base map
is removed by city_world_loader's level file (``replace_level_meta``, which costs no slots) and this
resource blanks only what DLC packs and title-update patches add back. ``--scope all`` blanks the
base map too (for tests only; it overflows the pools).

Names that the city's own resources stream are left out, so the blank world never hides our map.

Usage (from the repo root)::

    D:\\nyc-map-build\\.venv\\Scripts\\python.exe -B -m targets.fivem_gtav.blank_world
    ... --rescan            # force a fresh scan of the game files (cached otherwise)
"""
from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path
from typing import Callable, Iterable

import fivefury as ff
from fivefury import GameTarget, Vector3

DEFAULT_GTA_ROOT = Path(r"D:\Program Files (x86)\Epic Games\GTAVEnhanced")
DEFAULT_OUT_ROOT = Path(r"D:\nyc-map-build\fivem_out\resources")
DEFAULT_INDEX = Path(r"D:\nyc-map-build\blank_world\vanilla_index.json")
DEFAULT_DLC_INDEX = Path(r"D:\nyc-map-build\blank_world\dlc_index.json")
RESOURCE_NAME = "city_blank_world"
BLANK_TYPES = ("ymap", "ybn", "ynd")
INDEX_SCHEMA = 1

# How far FiveM lets a server grow these pools (from the client log: "Size increase for pool
# MapDataStore exceeds limit ... limit: 5000", StaticBounds limit 10000). Every streamed file
# counts, the city's included, so the blank world keeps well under them.
POOL_LIMITS = {"ymap": 5000, "ybn": 10000}
CITY_RESERVE = {"ymap": 1500, "ybn": 3000}

# DLC map content that only loads when a script asks for it (islands far outside the city).
DEFAULT_SKIP_SOURCES = ("mph4_", "/levels/mpheist4/")

# Collision files under these folders or archives belong to props, vehicles, weapons or peds, not
# to the map. They stay, so any vanilla prop or vehicle keeps its collision.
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

# The placeholder collision is one tiny triangle far below anything a player can reach.
PLACEHOLDER_COLLISION_Z = -4000.0
# Blank map files get a point-sized streaming box this far below the world, so the game never
# streams them in. Zero-sized boxes at the origin made the game try to load all ~11,000 blank
# files at once near the world centre, which crashed it a few seconds after spawning.
PARKED_EXTENTS_Z = -9000.0

_YND_AREA_RE = re.compile(r"^nodes(\d+)$")


def check_budget(names: dict[str, list[str]]) -> list[str]:
    """Problems when the blank set would leave less than CITY_RESERVE free in a pool."""
    problems = []
    for ext, limit in POOL_LIMITS.items():
        budget = limit - CITY_RESERVE[ext]
        if len(names.get(ext, [])) > budget:
            problems.append(f"{len(names[ext])} blank .{ext} files exceed the budget of {budget} "
                            f"(pool limit {limit} minus {CITY_RESERVE[ext]} kept for the city)")
    return problems


def iter_game_archives(gta_root: Path, scope: str = "all") -> list[Path]:
    """Return the top-level archives that can carry map files.

    scope "all": base archives, title update and DLC packs; scope "dlc": title update and DLC only.
    """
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
    """Read the names of every .ymap/.ybn/.ynd in the game's archives (nested archives included)."""
    gta_root = Path(gta_root)
    root_text = str(gta_root).replace("\\", "/").rstrip("/") + "/"
    index: dict[str, dict[str, str]] = {ext: {} for ext in BLANK_TYPES}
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
                for entry in arc.iter_entries():
                    name = str(entry.name).lower()
                    stem, dot, ext = name.rpartition(".")
                    if dot and ext in index:
                        _record(index, ext, stem, f"{where}/{entry.path}")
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


def select_blank_names(index_files: dict[str, dict[str, str]], exclude: set[str] | None = None) -> dict[str, list[str]]:
    """Pick the vanilla names to blank: every map placement and path file, and map-only collision."""
    exclude = {e.lower() for e in (exclude or set())}
    selected: dict[str, list[str]] = {}
    for ext in BLANK_TYPES:
        names = []
        for stem, source in index_files.get(ext, {}).items():
            if f"{stem}.{ext}" in exclude:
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
-- Streams an empty file in place of every vanilla map placement, map collision and traffic path
-- file, so only the city's own resources are visible.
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
    # Remove blank files for names that are no longer selected (for example newly excluded ones).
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
    parser.add_argument("--scope", choices=("dlc", "all"), default="dlc",
                        help="dlc: only pieces DLC packs and patches add (default); all: the base map too")
    parser.add_argument("--index", type=Path, default=None, help="scan cache (defaults per scope)")
    parser.add_argument("--game", default="gta5_enhanced")
    parser.add_argument("--rescan", action="store_true", help="scan the game files again instead of using the cache")
    parser.add_argument("--types", default=",".join(BLANK_TYPES), help="file types to blank, e.g. ymap or ymap,ybn")
    parser.add_argument(
        "--skip-sources",
        default=",".join(DEFAULT_SKIP_SOURCES),
        help="comma-separated path fragments; vanilla files whose source path contains one are left alone",
    )
    args = parser.parse_args()

    index_path = args.index or (DEFAULT_DLC_INDEX if args.scope == "dlc" else DEFAULT_INDEX)
    index = load_or_scan_index(args.gta_root, index_path, scope=args.scope, rescan=args.rescan,
                               progress=lambda m: print(m, flush=True))
    exclude = streamed_names(args.out_root)
    types = {t.strip().lower() for t in args.types.split(",") if t.strip()}
    skips = [s.strip().lower() for s in args.skip_sources.split(",") if s.strip()]
    files = {
        ext: {stem: src for stem, src in index["files"].get(ext, {}).items() if not any(s in src.lower() for s in skips)}
        for ext in BLANK_TYPES
        if ext in types
    }
    names = select_blank_names(files, exclude)
    problems = check_budget(names)
    if problems and args.scope != "all":
        raise SystemExit("Blank world not built:\n  " + "\n  ".join(problems))
    report = build_blank_world(names, args.out_root / RESOURCE_NAME, game=args.game)
    print(json.dumps({"scope": args.scope, "index_counts": index["counts"], "scan_errors": len(index["errors"]),
                      "budget_warnings": problems, **report}, indent=2))


if __name__ == "__main__":
    main()
