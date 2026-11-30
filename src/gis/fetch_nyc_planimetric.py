"""Download and cache official 1:1 NYC Open Data Planimetric, Building, Tree & OSM micro-features.

All caches are written to ``D:\\nyc-map-build\\raw_data\\nyc\\planimetric_v1\\`` (never C:).
Running this module is idempotent: already-downloaded datasets are reused.

Usage::

    D:\\nyc-map-build\\.venv\\Scripts\\python.exe -B -m src.gis.fetch_nyc_planimetric
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import math
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any

from shapely.geometry import LineString, Polygon, shape
from shapely.ops import unary_union
from shapely.prepared import prep
from shapely.strtree import STRtree

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "pipeline" / "scripts"))
from common import DL_OSM, PITCH, WINDOW, WORK, from_uv, to_ll, to_uv, to_xy  # noqa: E402

from src.orchestrator.build_districts import plan_district_clusters  # noqa: E402

OUT_DIR = Path(r"D:\nyc-map-build\raw_data\nyc\planimetric_v1")
TILES_PATH = WORK / "tiles_v6.json"
PROJECTS_CHOSEN_PATH = WORK / "projects_chosen.json"
BASE_PATH = REPO / "preview" / "city-base.json"

# Covers Manhattan, Bronx, Brooklyn, Queens, Staten Island North Shore
LAT_MIN, LAT_MAX = 40.540, 41.050
LON_MIN, LON_MAX = -74.180, -73.730

SOCRATA_HOST = "https://data.cityofnewyork.us/resource"
OVERPASS_URLS = (
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass-api.de/api/interpreter",
)


def _curl_json(url: str, *, post_data: str | None = None, timeout_s: int = 30) -> Any:
    cmd = ["curl.exe", "-sSL", "-A", "Mozilla/5.0 (compatible; nyc-map-compiler/1.0)", "--max-time", str(timeout_s)]
    if post_data is not None:
        cmd.extend(["--data-urlencode", f"data={post_data}"])
    cmd.append(url)
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError(f"curl failed ({proc.returncode}) for {url[:90]}: {proc.stderr[:120]}")
    txt = proc.stdout.lstrip()
    if not (txt.startswith("[") or txt.startswith("{")):
        raise RuntimeError(f"non-JSON response from {url[:90]}: {txt[:140]}")
    data = json.loads(txt)
    if isinstance(data, dict) and (
        data.get("error") is True
        # Socrata commonly returns {"message", "errorCode", "data"}
        # rather than a boolean ``error``.  Treat that as a failed request,
        # never as iterable records (which otherwise writes the three JSON
        # object keys into a .jsonl cache and corrupts the next build).
        or ("message" in data and "elements" not in data)
    ):
        raise RuntimeError(f"API error from {url[:90]}: {str(data.get('message', ''))[:160]}")
    return data


def _proj_num(v: Any) -> float | None:
    if v is None:
        return None
    import re
    m = re.match(r"\s*([0-9]+(?:\.[0-9]+)?)", str(v))
    return float(m.group(1)) if m else None


def _proj_snap_xy(rx: float, ry: float, tiles: list[dict[str, Any]]) -> tuple[float, float]:
    best = min(tiles, key=lambda t: (t["rc"][0] - rx) ** 2 + (t["rc"][1] - ry) ** 2)
    du, dv = to_uv(rx - best["rc"][0], ry - best["rc"][1])
    lim = PITCH / 2.0 - 4.0
    du, dv = max(-lim, min(lim, du)), max(-lim, min(lim, dv))
    cu, cv = to_uv(*best["gc"])
    return from_uv(cu + du, cv + dv)


def _rect(cu: float, cv: float, hu: float, hv: float) -> Polygon:
    return Polygon([from_uv(cu + a * hu, cv + b * hv) for a, b in [(-1, -1), (1, -1), (1, 1), (-1, 1)]])


def _contiguous_windows(tiles: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Build fetch windows for an explicit contiguous-rebuild tile plan.

    These records deliberately bypass the legacy project-placement crop logic:
    a fidelity plan already provides the exact source centre for every cell.
    Applying a synthetic/project crop here would break its 1:1 adjacency.
    """
    windows: dict[str, dict[str, Any]] = {}
    for tile in tiles:
        try:
            tid = int(tile["id"])
            rx, ry = (float(v) for v in tile["rc"])
            size = float(tile.get("tile_size_m", PITCH))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("invalid contiguous tile record") from exc
        if size <= 0.0:
            raise ValueError("contiguous tile_size_m must be positive")
        pad = size * 0.5 + 6.0
        # The source cell is a rotated U/V square.  Query its full geographic
        # bounding box so source geometry at its diagonal corners is retained;
        # ``real_block_features`` subsequently clips it to the exact polygon.
        ru, rv = to_uv(rx, ry)
        corners = [to_ll(*from_uv(ru + sx * pad, rv + sy * pad))
                   for sx in (-1.0, 1.0) for sy in (-1.0, 1.0)]
        windows[str(tid)] = {
            "tid": tid,
            "gc": tile["gc"],
            "rc": tile["rc"],
            "rc_win": [round(rx, 3), round(ry, 3)],
            "bbox_ll": [
                round(min(p[0] for p in corners), 6), round(min(p[1] for p in corners), 6),
                round(max(p[0] for p in corners), 6), round(max(p[1] for p in corners), 6),
            ],
            "is_project": False,
            "scope_id": tile.get("scope_id"),
            "tile_size_m": size,
        }
    return windows


def compute_tile_real_windows(
    tiles_path: Path = TILES_PATH,
    projects_path: Path = PROJECTS_CHOSEN_PATH,
    base_path: Path = BASE_PATH,
    out_path: Path | None = None,
) -> dict[str, dict[str, Any]]:
    """Recover exact real-world ``[rx, ry]`` sample centers for all v1 cluster tiles.

    Replicates the deterministic placement of ``pipeline/scripts/projects_place.py``
    so each housing-project block (and 2-block development) pulls official Planimetric
    sidewalks, parking lots, open space, athletic courts, trees, and DoITT buildings
    from the exact same real-world coordinates as its towers.
    """
    tiles = json.loads(Path(tiles_path).read_text(encoding="utf-8"))
    if any(str(tile.get("source_mode", "")).lower() == "contiguous_1to1" for tile in tiles):
        windows = _contiguous_windows(tiles)
        if out_path is not None:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(windows, indent=2) + "\n", encoding="utf-8")
        return windows
    by_id = {int(t["id"]): t for t in tiles}
    cells = {(int(t["i"]), int(t["j"])): t for t in tiles}
    base = json.loads(Path(base_path).read_text(encoding="utf-8"))

    v1_tids = {int(tid) for c in plan_district_clusters() for tid in c["tile_ids"]}

    # Recover placed project chunks deterministically using preview/city-base.json 'proj' records
    # combined with pipeline/scripts/projects_place.py's best-crop orientation search.
    project_overrides: dict[int, dict[str, Any]] = {}
    proj_recs = [r for r in base if r.get("k") == "proj"]
    if Path(projects_path).is_file() and proj_recs:
        projects = json.loads(Path(projects_path).read_text(encoding="utf-8"))
        # Load proj_b_* building polygons if available to run exact crop alignment
        rpolys: list[Polygon] = []
        seen: set[int] = set()
        for f in sorted(DL_OSM.glob("proj_b_*.json")):
            for el in json.loads(f.read_text(encoding="utf-8")).get("elements", []):
                if el.get("type") != "way" or el["id"] in seen:
                    continue
                seen.add(el["id"])
                c = [to_xy(p["lat"], p["lon"]) for p in el.get("geometry", []) if p]
                if len(c) >= 4:
                    q = Polygon(c).buffer(0)
                    if q.geom_type == "Polygon" and q.area >= 25:
                        rpolys.append(q)
        rtree = STRtree(rpolys) if rpolys else None

        land_path = WORK / "land_game_v6.geojson"
        land = shape(json.loads(land_path.read_text(encoding="utf-8"))).buffer(0) if land_path.is_file() else None
        obst = []
        for r in base:
            if r["k"] in ("pad", "plaza"):
                c = r["o"]
                obst.append(Polygon(list(zip(c[0::2], c[1::2]))))
            elif r["k"] == "xway":
                obst.append(LineString(list(zip(r["c"][0::2], r["c"][1::2]))).buffer(13))
            elif r["k"] == "lm":
                c = r["o"]
                obst.append(Polygon(list(zip(c[0::2], c[1::2]))).buffer(4))
        obstacle = unary_union(obst) if obst else Polygon()

        used: set[tuple[int, int]] = set()
        HALF = (PITCH - 8.0) / 2.0
        for p in projects:
            P = unary_union([Polygon([to_xy(la, lo) for la, lo in ring]).buffer(0) for ring in p["rings"]])
            rx_c, ry_c = P.centroid.x, P.centroid.y
            two = P.area >= 110000
            if rtree is not None:
                inside = [i for i in rtree.query(P) if P.contains(rpolys[i].representative_point())]
                if not inside:
                    continue
                pu, pv = to_uv(rx_c, ry_c)
                best = None
                for orient in (("u", "v") if two else ("u",)):
                    hu = (PITCH - 4.0) if (two and orient == "u") else HALF
                    hv = (PITCH - 4.0) if (two and orient == "v") else HALF
                    for du in range(-220, 221, 20):
                        for dv in range(-220, 221, 20):
                            crop = prep(_rect(pu + du, pv + dv, hu, hv))
                            score = sum(rpolys[i].area for i in inside if crop.contains(rpolys[i].representative_point()))
                            if best is None or score > best[0]:
                                best = (score, pu + du, pv + dv, hu, hv, orient)
                _, cu_r, cv_r, hu, hv, orient = best
                rx_crop, ry_crop = from_uv(cu_r, cv_r)
            else:
                rx_crop, ry_crop = rx_c, ry_c
                hu, hv, orient = HALF, HALF, "u"

            gx, gy = _proj_snap_xy(rx_crop, ry_crop, tiles)
            gu, gv = to_uv(gx, gy)
            ci, cj = round(gu / PITCH), round(gv / PITCH)
            ring = sorted(
                {(ci + a, cj + b) for a in range(-3, 4) for b in range(-3, 4)},
                key=lambda k: math.hypot(k[0] - ci, k[1] - cj),
            )
            placed = None
            for i0, j0 in ring:
                group = [(i0, j0)] + ([(i0 + 1, j0)] if two and orient == "u" else [(i0, j0 + 1)] if two else [])
                if any(g not in cells or g in used for g in group):
                    continue
                tu = sum(g[0] for g in group) / len(group) * PITCH
                tv = sum(g[1] for g in group) / len(group) * PITCH
                chunk = _rect(tu, tv, hu, hv)
                if land is not None and (chunk.intersection(land).area < 0.75 * chunk.area or chunk.intersects(obstacle)):
                    continue
                placed = (group, tu, tv)
                break
            if placed is None:
                continue
            group, tu, tv = placed
            used.update(group)
            tx, ty = from_uv(tu, tv)
            # Match lore name stored at (tx, ty) in preview/city-base.json
            lore_match = min(proj_recs, key=lambda r: math.hypot(r["x"] - tx, r["y"] - ty))
            lore_name = lore_match["n"] if math.hypot(lore_match["x"] - tx, lore_match["y"] - ty) < 5.0 else p["name"]
            for gij in group:
                tile = cells[gij]
                tgx, tgy = tile["gc"]
                # Preserve exact translation offset: real(p) = rc_win + (p - gc) = (rx_crop, ry_crop) + (p - (tx, ty))
                rc_win_x = rx_crop + (tgx - tx)
                rc_win_y = ry_crop + (tgy - ty)
                project_overrides[int(tile["id"])] = {
                    "is_project": True,
                    "project_real_name": p["name"],
                    "project_lore_name": lore_name,
                    "project_boro": p["boro"],
                    "rc_win": [round(rc_win_x, 3), round(rc_win_y, 3)],
                }

    windows: dict[str, dict[str, Any]] = {}
    pad_half_real = (PITCH / 2.0) + 6.0  # 76 m real margin so street edges & sidewalks are fully covered
    for tid in sorted(v1_tids):
        t = by_id[tid]
        ov = project_overrides.get(tid)
        rc_win = ov["rc_win"] if ov else [round(t["rc"][0], 3), round(t["rc"][1], 3)]
        rx, ry = rc_win
        c_lls = [
            to_ll(rx + sx * pad_half_real, ry + sy * pad_half_real)
            for sx in (-1.0, 1.0)
            for sy in (-1.0, 1.0)
        ]
        windows[str(tid)] = {
            "tid": tid,
            "gc": t["gc"],
            "rc": t["rc"],
            "rc_win": rc_win,
            "bbox_ll": [
                round(min(p[0] for p in c_lls), 6),
                round(min(p[1] for p in c_lls), 6),
                round(max(p[0] for p in c_lls), 6),
                round(max(p[1] for p in c_lls), 6),
            ],
            "is_project": bool(ov),
            "project_lore_name": ov["project_lore_name"] if ov else None,
            "project_real_name": ov["project_real_name"] if ov else None,
        }

    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(windows, indent=2) + "\n", encoding="utf-8")
    return windows


def _fetch_socrata_paginated(
    name: str,
    rid: str,
    geom_col: str,
    select_cols: str,
    out_jsonl: Path,
    *,
    where_extra: str = "",
    page_size: int = 12000,
    max_pages: int = 20,
) -> Path:
    if out_jsonl.is_file() and out_jsonl.stat().st_size > 1000:
        print(f"[cache] {out_jsonl.name} ({out_jsonl.stat().st_size / 1e6:.2f} MB)", flush=True)
        return out_jsonl

    out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_jsonl.with_suffix(".tmp.jsonl")
    where = f"within_box({geom_col}, {LAT_MAX}, {LON_MIN}, {LAT_MIN}, {LON_MAX})"
    if where_extra:
        where += f" AND ({where_extra})"

    total = 0
    with tmp_path.open("w", encoding="utf-8") as fh:
        for page in range(max_pages):
            offset = page * page_size
            params = urllib.parse.urlencode({
                "$select": select_cols,
                "$where": where,
                "$limit": str(page_size),
                "$offset": str(offset),
            })
            url = f"{SOCRATA_HOST}/{rid}.json?{params}"
            rows = None
            for attempt in range(4):
                try:
                    rows = _curl_json(url, timeout_s=60)
                    break
                except Exception as exc:  # noqa: BLE001
                    print(f"[retry {name} off={offset} try={attempt+1}] {exc}", flush=True)
                    time.sleep(2.5 * (attempt + 1))
            if rows is None:
                raise RuntimeError(f"Failed downloading {name} at offset {offset}")
            if not rows:
                break
            for row in rows:
                fh.write(json.dumps(row, separators=(",", ":")) + "\n")
            total += len(rows)
            print(f"[{name}] page={page+1} rows={len(rows)} total={total}", flush=True)
            if len(rows) < page_size:
                break
    tmp_path.replace(out_jsonl)
    return out_jsonl


def _multipolygon_wkt(batch: list[dict[str, Any]]) -> str:
    rings = [
        f"(({w['bbox_ll'][1]} {w['bbox_ll'][0]},{w['bbox_ll'][3]} {w['bbox_ll'][0]},{w['bbox_ll'][3]} {w['bbox_ll'][2]},{w['bbox_ll'][1]} {w['bbox_ll'][2]},{w['bbox_ll'][1]} {w['bbox_ll'][0]}))"
        for w in batch
    ]
    return "MULTIPOLYGON(" + ",".join(rings) + ")"


def _window_request_key(windows: list[dict[str, Any]]) -> str:
    """Hash the exact geographic source coverage of a scope request.

    A cache name alone is unsafe: a changed contiguous plan could otherwise
    quietly reuse data from a smaller or wrongly-rotated request and leave
    real-world corners empty.  The key includes request geometry only, so an
    unchanged plan remains idempotent.
    """
    normalized = [
        {
            "tid": int(w["tid"]),
            "bbox_ll": [round(float(v), 7) for v in w["bbox_ll"]],
            "rc_win": [round(float(v), 3) for v in w["rc_win"]],
            "tile_size_m": round(float(w.get("tile_size_m", PITCH)), 3),
        }
        for w in sorted(windows, key=lambda row: int(row["tid"]))
    ]
    # Version this as source-fetch semantics evolve.  v2 de-duplicates exact
    # rows returned by overlapping tile-window batches; without it the same
    # official centreline can appear twice and corrupt road-topology analysis.
    # v3 added left/right Blockface IDs to the centreline query.  v4 forces a
    # refresh of the early v3 cache written before those returned attributes
    # were verified: a cache with only centreline widths cannot be promoted to
    # a surveyed pavement surface.  v5 scopes every Planimetric polygon layer
    # to the requested tile windows: the old global paged query stopped at an
    # arbitrary first 240k rows, which could omit the actual district entirely.
    # v6 adds authoritative Roadbed polygons and the separate Open Space Other
    # / Median layers. Roadbed must win over a surface inferred from curbs.
    payload = {"window_cache_schema": 6, "windows": normalized}
    return hashlib.sha256(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")).hexdigest()


def _stable_row_key(row: dict[str, Any]) -> str:
    """Canonical identity for one Socrata response row across overlapping windows."""
    return json.dumps(row, separators=(",", ":"), sort_keys=True, ensure_ascii=False)


def _cache_marker(path: Path) -> Path:
    return path.with_name(path.name + ".request.sha256")


def _archive_stale(path: Path, tag: str) -> None:
    """Preserve invalidated D: source caches instead of silently deleting them."""
    if not path.exists():
        return
    stem = path.name + f".stale_{tag[:12]}"
    stale = path.with_name(stem)
    copy_n = 1
    while stale.exists():
        stale = path.with_name(f"{stem}_{copy_n:02d}")
        copy_n += 1
    path.replace(stale)


def _valid_window_cache(out_path: Path, request_key: str | None, *, checkpoint_dir: Path | None = None) -> bool:
    """Return true only when an existing tile-window cache matches its request."""
    invalid_payload = (not out_path.is_file() or out_path.stat().st_size <= 1000
                       or not _valid_checkpoint_rows(out_path))
    if invalid_payload:
        # A failed API response can be only a few JSON-string lines.  Its
        # batch checkpoints must not be reused to recreate that corrupt cache.
        if out_path.exists():
            _archive_stale(out_path, "invalid")
            _archive_stale(_cache_marker(out_path), "invalid")
        if checkpoint_dir is not None and checkpoint_dir.exists():
            _archive_stale(checkpoint_dir, "invalid")
        return False
    if not request_key:
        return True
    marker = _cache_marker(out_path)
    try:
        previous = marker.read_text(encoding="utf-8").strip()
    except OSError:
        previous = "legacy"
    if previous == request_key:
        return True
    print(f"[refresh] {out_path.name}: source coverage changed ({previous[:12]} -> {request_key[:12]})", flush=True)
    _archive_stale(out_path, previous or "legacy")
    _archive_stale(marker, previous or "legacy")
    if checkpoint_dir is not None:
        _archive_stale(checkpoint_dir, previous or "legacy")
    return False


def _valid_checkpoint_rows(path: Path) -> bool:
    """Only reuse a batch checkpoint containing JSON objects, never API text."""
    try:
        with path.open("r", encoding="utf-8") as fh:
            saw_row = False
            for raw in fh:
                if not raw.strip():
                    continue
                saw_row = True
                if not isinstance(json.loads(raw), dict):
                    return False
            return saw_row
    except (OSError, ValueError):
        return False


def _write_window_cache_key(out_path: Path, request_key: str | None) -> None:
    if request_key:
        _cache_marker(out_path).write_text(request_key + "\n", encoding="utf-8")


def _fetch_batched_tile_boxes(
    name: str,
    rid: str,
    box_clause_fn: Any,
    select_cols: str,
    windows: list[dict[str, Any]],
    out_jsonl: Path,
    *,
    batch_size: int = 18,
    max_workers: int = 4,
    extra_and: str = "",
    request_key: str | None = None,
) -> Path:
    checkpoint_dir = out_jsonl.parent / f".ckpt_{out_jsonl.stem}"
    if _valid_window_cache(out_jsonl, request_key, checkpoint_dir=checkpoint_dir):
        print(f"[cache] {out_jsonl.name} ({out_jsonl.stat().st_size / 1e6:.2f} MB)", flush=True)
        return out_jsonl

    batches = [windows[i : i + batch_size] for i in range(0, len(windows), batch_size)]
    checkpoint_dir.mkdir(parents=True, exist_ok=True)

    def fetch_one(b_idx: int, batch: list[dict[str, Any]]) -> Path:
        cfile = checkpoint_dir / f"b_{b_idx:04d}.jsonl"
        if cfile.is_file() and cfile.stat().st_size > 0:
            if _valid_checkpoint_rows(cfile):
                return cfile
            _archive_stale(cfile, "invalid")
        where = box_clause_fn(batch)
        if extra_and:
            where = f"({where}) AND ({extra_and})"

        collected: list[dict[str, Any]] = []
        offset = 0
        page_size = 15000
        while True:
            params = urllib.parse.urlencode({
                "$select": select_cols,
                "$where": where,
                "$limit": str(page_size),
                "$offset": str(offset),
            })
            url = f"{SOCRATA_HOST}/{rid}.json?{params}"
            rows = None
            for attempt in range(4):
                try:
                    rows = _curl_json(url, timeout_s=75)
                    break
                except Exception as exc:  # noqa: BLE001
                    time.sleep(2.0 * (attempt + 1))
                    if attempt == 3:
                        print(f"[warn {name} batch={b_idx}] {exc}", flush=True)
            if not rows:
                break
            collected.extend(rows)
            if len(rows) < page_size:
                break
            offset += page_size
        tmp = cfile.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as fh:
            for r in collected:
                fh.write(json.dumps(r, separators=(",", ":")) + "\n")
        tmp.replace(cfile)
        return cfile

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futs = {pool.submit(fetch_one, i, b): i for i, b in enumerate(batches)}
        done_n = 0
        for fut in as_completed(futs):
            fut.result()
            done_n += 1
            if done_n % 15 == 0 or done_n == len(batches):
                print(f"[{name}] {done_n}/{len(batches)} tile batches", flush=True)

    tmp_out = out_jsonl.with_suffix(".tmp.jsonl")
    total = 0
    duplicate_count = 0
    seen_rows: set[str] = set()
    with tmp_out.open("w", encoding="utf-8") as out_fh:
        for i in range(len(batches)):
            cf = checkpoint_dir / f"b_{i:04d}.jsonl"
            if cf.is_file():
                with cf.open("r", encoding="utf-8") as batch_fh:
                    for raw in batch_fh:
                        if not raw.strip():
                            continue
                        row = json.loads(raw)
                        if not isinstance(row, dict):
                            continue
                        key = _stable_row_key(row)
                        if key in seen_rows:
                            duplicate_count += 1
                            continue
                        seen_rows.add(key)
                        out_fh.write(json.dumps(row, separators=(",", ":")) + "\n")
                        total += 1
    tmp_out.replace(out_jsonl)
    _write_window_cache_key(out_jsonl, request_key)
    print(f"[{name}] merged {total} unique rows ({duplicate_count} duplicates removed) -> "
          f"{out_jsonl.name} ({out_jsonl.stat().st_size / 1e6:.2f} MB)", flush=True)
    return out_jsonl


def _fetch_osm_micro_features(
    windows: list[dict[str, Any]], out_json: Path, *, fetch_missing: bool = True, request_key: str | None = None,
) -> Path:
    """Fetch OSM barriers, courtyard footways, grass, parking, courts & trees around blocks."""
    if _valid_window_cache(out_json, request_key):
        print(f"[cache] {out_json.name} ({out_json.stat().st_size / 1e6:.2f} MB)", flush=True)
        return out_json

    out_json.parent.mkdir(parents=True, exist_ok=True)
    proj_wins = [w for w in windows if w.get("is_project")]
    other_wins = [w for w in windows if not w.get("is_project")]
    ordered = proj_wins + other_wins
    batches = [ordered[i : i + 18] for i in range(0, len(ordered), 18)]

    seen_keys: set[tuple[str, int]] = set()
    elements: list[dict[str, Any]] = []
    ckpt_dir = out_json.parent / f".ckpt_osm_micro_{request_key[:12] if request_key else 'legacy'}"
    ckpt_dir.mkdir(parents=True, exist_ok=True)
    consecutive_fails = 0
    total_fails = 0

    for b_idx, batch in enumerate(batches):
        cfile = ckpt_dir / f"osm_{b_idx:04d}.json"
        data = None
        if cfile.is_file() and cfile.stat().st_size > 20:
            try:
                data = json.loads(cfile.read_text(encoding="utf-8"))
            except ValueError:
                data = None
        if data is None and not fetch_missing:
            continue
        if data is None:
            stmts = []
            for w in batch:
                la0, lo0, la1, lo1 = w["bbox_ll"]
                bb = f"{la0:.5f},{lo0:.5f},{la1:.5f},{lo1:.5f}"
                stmts.append(f'  way["barrier"~"^(fence|wall|retaining_wall|hedge)$"]({bb});')
                stmts.append(f'  way["highway"~"^(footway|path|pedestrian|steps)$"]({bb});')
                stmts.append(f'  way["highway"="service"]["service"="parking_aisle"]({bb});')
                stmts.append(f'  way["amenity"~"^(parking|parking_space)$"]({bb});')
                stmts.append(f'  way["leisure"~"^(pitch|playground|park|garden)$"]({bb});')
                stmts.append(f'  way["landuse"="grass"]({bb});')
                stmts.append(f'  way["building:part"]({bb});')
                stmts.append(f'  node["natural"="tree"]({bb});')
            q = "[out:json][timeout:25];\n(\n" + "\n".join(stmts) + "\n);\nout tags geom;"

            for ov_url in OVERPASS_URLS:
                try:
                    data = _curl_json(ov_url, post_data=q, timeout_s=28)
                    consecutive_fails = 0
                    break
                except Exception as exc:  # noqa: BLE001
                    print(f"[osm retry batch {b_idx+1}/{len(batches)} {ov_url.split('/')[2]}] {str(exc)[:80]}", flush=True)
                    time.sleep(0.8)
            if data and isinstance(data.get("elements"), list):
                cfile.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
            else:
                consecutive_fails += 1
                total_fails += 1
                # Stop early if public Overpass rate-limits
                if (b_idx >= 3 and consecutive_fails >= 2) or total_fails >= 6:
                    print("[osm] Overpass rate-limited after project batches; keeping downloaded batches + local fallback", flush=True)
                    break

        if data and isinstance(data.get("elements"), list):
            for el in data["elements"]:
                key = (str(el.get("type")), int(el.get("id", 0)))
                if key not in seen_keys:
                    seen_keys.add(key)
                    elements.append(el)
        if (b_idx + 1) % 10 == 0 or b_idx + 1 == len(batches):
            print(f"[osm] {b_idx+1}/{len(batches)} batches -> {len(elements)} elements", flush=True)
        time.sleep(0.2)

    out_json.write_text(json.dumps({"elements": elements}, separators=(",", ":")), encoding="utf-8")
    _write_window_cache_key(out_json, request_key)
    return out_json


def fetch_all(
    out_dir: Path = OUT_DIR, *, skip_osm: bool = False, osm_from_checkpoints: bool = False,
    tiles_path: Path = TILES_PATH,
) -> dict[str, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    win_path = out_dir / "tile_real_windows.json"
    windows_dict = compute_tile_real_windows(tiles_path=tiles_path, out_path=win_path)
    windows = list(windows_dict.values())
    request_key = _window_request_key(windows)
    print(f"[windows] computed {len(windows)} tiles ({sum(1 for w in windows if w['is_project'])} project tiles)", flush=True)

    outputs: dict[str, Path] = {"windows": win_path}

    # 1. Every Planimetric layer must be scoped to these exact tile windows.
    # A city-wide query is unsafe here: Socrata paging has a hard practical
    # limit and a partial first page can look like valid data while containing
    # none of the requested neighbourhood.  That was the source of large
    # unclassified-ground holes in Sugar Hill.
    compact_specs = [
        # Official Roadbed polygons are the surveyed road surface. They are
        # more reliable than reconstructing a road from curb-edge linework.
        ("roadbeds", "i36f-5ih7", "the_geom", "source_id,feat_code,sub_code,the_geom", ""),
        # Tax-lot outlines do not establish a material, but they let the
        # coverage gate distinguish a private parcel awaiting a classified
        # surface from a genuine public-right-of-way source gap.
        ("tax_lots", "nst5-iqiu", "the_geom", "bbl,the_geom", ""),
        ("parking_lots", "7cgt-uhhz", "the_geom", "feat_code,the_geom", ""),
        ("open_space", "y6ja-fw4f", "the_geom", "feat_code,landuse,the_geom", ""),
        # Keep source boundaries and feature codes distinct. The code alone
        # does not prove grass versus hardscape, so no generic material is
        # inferred by the feature-index consumer.
        ("open_space_other", "b7j8-z8a7", "the_geom", "source_id,feature_co,sub_featur,name,the_geom", ""),
        ("medians", "ees7-4ufv", "the_geom", "source_id,feat_code,sub_code,the_geom", ""),
        # Official water polygons are distinct from open-space land use.  A
        # fidelity scope must never infer a river or harbour from a legacy
        # terrain colour/classification at its unrelated game-world anchor.
        ("hydrography", "pjs3-c3z5", "the_geom", "source_id,feat_code,sub_code,the_geom", ""),
        ("plazas", "ue2e-9jm2", "the_geom", "the_geom", ""),
        ("retaining_walls", "s2pi-ccum", "the_geom", "the_geom", ""),
        ("athletic_courts", "qnem-b8re", "multipolygon", "primary_sport,basketball,handball,tennis,multipolygon", ""),
    ]
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {
            pool.submit(
                _fetch_batched_tile_boxes,
                name,
                rid,
                lambda batch, column=gcol: f"intersects({column},'{_multipolygon_wkt(batch)}')",
                sel,
                windows,
                out_dir / f"{name}.jsonl",
                batch_size=15,
                max_workers=2,
                extra_and=extra,
                request_key=request_key,
            ): name
            for name, rid, gcol, sel, extra in compact_specs
        }
        for fut in as_completed(futs):
            name = futs[fut]
            outputs[name] = fut.result()

    # 2. Exact tile-window batched layers (sidewalks & buildings use intersects(MULTIPOLYGON))
    outputs["sidewalks"] = _fetch_batched_tile_boxes(
        "sidewalks",
        "52n9-sdep",
        lambda batch: f"intersects(the_geom,'{_multipolygon_wkt(batch)}')",
        "feat_code,sub_code,the_geom",
        windows,
        out_dir / "sidewalks.jsonl",
        batch_size=15,
        max_workers=4,
        request_key=request_key,
    )
    # Actual road-bed geometry is mandatory for a contiguous scope.  The old
    # preview's broad street grid must never paint source parks or parcels as
    # asphalt merely because it happens to cross a new 1:1 tile.
    outputs["centerlines"] = _fetch_batched_tile_boxes(
        "centerlines",
        "inkn-q76z",
        lambda batch: f"intersects(the_geom,'{_multipolygon_wkt(batch)}')",
        "the_geom,physicalid,l_blockfaceid,r_blockfaceid,streetwidth,number_total_lanes,number_park_lanes,segment_type,segment_type_value,nonped,accessible,trafdir",
        windows,
        out_dir / "centerlines.jsonl",
        batch_size=20,
        max_workers=4,
        request_key=request_key,
    )
    # Centerlines tell us topology and nominal road-bed width, but the
    # Planimetric pavement-edge survey is the authoritative boundary between
    # roadway and curb/sidewalk.  Keep the raw linework alongside the
    # centreline so the feature-index builder can polygonize real pavement
    # instead of making every road a buffered approximation.
    outputs["pavement_edges"] = _fetch_batched_tile_boxes(
        "pavement_edges",
        "vs44-rznx",
        lambda batch: f"intersects(the_geom,'{_multipolygon_wkt(batch)}')",
        "source_id,feat_code,sub_code,blockf_id,conflated,the_geom",
        windows,
        out_dir / "pavement_edges.jsonl",
        batch_size=15,
        max_workers=4,
        request_key=request_key,
    )
    outputs["doitt_buildings"] = _fetch_batched_tile_boxes(
        "doitt_buildings",
        "5zhs-2jue",
        lambda batch: f"intersects(the_geom,'{_multipolygon_wkt(batch)}')",
        "bin,base_bbl,mappluto_bbl,height_roof,ground_elevation,feature_code,the_geom",
        windows,
        out_dir / "doitt_buildings_tiles.jsonl",
        batch_size=20,
        max_workers=4,
        request_key=request_key,
    )
    outputs["forestry_trees"] = _fetch_batched_tile_boxes(
        "forestry_trees",
        "hn5i-inap",
        lambda batch: " OR ".join(
            f"within_box(location,{w['bbox_ll'][2]},{w['bbox_ll'][1]},{w['bbox_ll'][0]},{w['bbox_ll'][3]})"
            for w in batch
        ),
        "dbh,genusspecies,location",
        windows,
        out_dir / "forestry_trees_tiles.jsonl",
        batch_size=20,
        max_workers=4,
        request_key=request_key,
    )
    outputs["street_trees"] = _fetch_batched_tile_boxes(
        "street_trees",
        "uvpi-gqnh",
        lambda batch: " OR ".join(
            f"(latitude >= {w['bbox_ll'][0]} AND latitude <= {w['bbox_ll'][2]} AND longitude >= {w['bbox_ll'][1]} AND longitude <= {w['bbox_ll'][3]})"
            for w in batch
        ),
        "latitude,longitude,tree_dbh,spc_common",
        windows,
        out_dir / "street_trees_tiles.jsonl",
        batch_size=20,
        max_workers=4,
        extra_and="status='Alive'",
        request_key=request_key,
    )

    if not skip_osm:
        outputs["osm_micro"] = _fetch_osm_micro_features(
            windows, out_dir / "osm_micro_features.json", fetch_missing=not osm_from_checkpoints,
            request_key=request_key,
        )
    return outputs


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch 1:1 NYC Planimetric, Tree & OSM micro-features.")
    parser.add_argument("--out-dir", type=Path, default=OUT_DIR)
    parser.add_argument("--tiles-path", type=Path, default=TILES_PATH,
                        help="A normal sampled city plan or a contiguous-fidelity tile plan.")
    parser.add_argument("--skip-osm", action="store_true")
    parser.add_argument("--osm-from-checkpoints", action="store_true", help="Merge saved OSM checkpoints only; no Overpass calls.")
    parser.add_argument("--build-index", action="store_true", help="Also build tile_features_v1.pkl after fetch.")
    args = parser.parse_args()
    res = fetch_all(args.out_dir, skip_osm=args.skip_osm, osm_from_checkpoints=args.osm_from_checkpoints,
                    tiles_path=args.tiles_path)
    print("Fetch complete:", {k: str(v) for k, v in res.items()})
    if args.build_index:
        from src.gis.real_block_features import build_tile_features_index

        idx_path = build_tile_features_index(raw_dir=args.out_dir)
        print("Built feature index:", idx_path)


if __name__ == "__main__":
    main()
