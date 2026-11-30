"""Repeatable FiveM GPU screenshot coverage for every deployed city cluster.

The browser inspector is useful for source geometry, but only FiveM can show
the actual RAGE water, lighting, mapped vanilla props, texture streaming and
LOD behaviour.  This suite converts slice manifests into fixed named cameras,
then uses the existing ``city_qa_remote`` resource to capture those views.

It writes a plan by default.  ``--capture`` is the explicit opt-in action that
requires a running FiveM client connected to the local development server.
"""
from __future__ import annotations

import argparse
import html
import json
import math
import shutil
from pathlib import Path
from typing import Any, Iterable

from targets.fivem_gtav.qa_remote_cli import DEFAULT_FX_RESOURCES, run_qa_request


DEFAULT_MASTER_IR = Path(r"D:\nyc-map-build\master_ir")
DEFAULT_RESOURCES = Path(r"D:\nyc-map-build\fivem_out\resources")
DEFAULT_OUT_DIR = Path(r"D:\nyc-map-build\qa\fivem_capture_suite")
TILE_SPAN_M = 140.0

# A nadir inspector cell is deliberately small enough that its 1080-pixel
# vertical image dimension resolves substantially below a metre per pixel.  A
# 3 x 3 grid of these cells overlaps across a standard 140 m tile, so no
# ground strip can disappear between views.
INSPECTION_GRID = 3
INSPECTION_TOP_HEIGHT_M = 70.0
INSPECTION_TOP_FOV_DEG = 45.0


def _stream_dir(resource_dir: Path) -> Path | None:
    for name in ("stream_enhanced", "stream"):
        candidate = resource_dir / name
        if candidate.is_dir():
            return candidate
    return None


def _pose(eye: tuple[float, float, float], target: tuple[float, float, float], fov: float) -> dict[str, float]:
    """Return a FiveM qacam pose whose forward vector points at ``target``."""
    dx, dy, dz = (target[i] - eye[i] for i in range(3))
    horizontal = math.hypot(dx, dy)
    distance = math.hypot(horizontal, dz) or 1.0
    return {
        "x": round(eye[0], 2), "y": round(eye[1], 2), "z": round(eye[2], 2),
        "pitch": round(math.degrees(math.asin(dz / distance)), 2),
        "heading": round(math.degrees(math.atan2(-dx, dy)) % 360.0, 2), "fov": fov,
    }


def _view(view_id: str, slice_id: str, tile_id: int | None, kind: str, pose: dict[str, float],
          target: tuple[float, float, float]) -> dict[str, Any]:
    return {"id": view_id, "slice_id": slice_id, "tile_id": tile_id, "kind": kind,
            "camera": pose, "stream_xyz": [round(v, 2) for v in target],
            # Flat filenames are intentional: the FiveM server correctly rejects
            # path separators in client-originated capture requests.
            "screenshot": f"fivem_{view_id}.jpg"}


def _cluster_views(slice_id: str, origins: list[tuple[float, float, float]]) -> list[dict[str, Any]]:
    xs, ys, zs = zip(*origins)
    target = (sum(xs) / len(xs), sum(ys) / len(ys), sum(zs) / len(zs))
    span = max(max(xs) - min(xs), max(ys) - min(ys)) + TILE_SPAN_M
    # Very tall scripted cameras enter GTA's cloud/fog layer (and make a
    # seemingly successful capture useless).  Per-tile nadir views provide
    # complete coverage; these are orientation views, deliberately capped
    # below that layer.
    # Keep orientation cameras beneath the cloud/fog layer.  They are useful
    # for context only; meter-scale acceptance is performed by inspection
    # cells below.
    height = min(155.0, max(110.0, span * 0.22))
    distance = min(390.0, max(185.0, span * 0.42))
    output = [_view(f"{slice_id}__overview_top", slice_id, None, "overview_top",
                    {"x": round(target[0], 2), "y": round(target[1], 2), "z": round(target[2] + height, 2),
                     "pitch": -90.0, "heading": 0.0, "fov": 78.0}, target)]
    for name, ox, oy in (("north", 0.0, 1.0), ("east", 1.0, 0.0), ("south", 0.0, -1.0), ("west", -1.0, 0.0)):
        eye = (target[0] + ox * distance, target[1] + oy * distance, target[2] + height * 0.72)
        output.append(_view(f"{slice_id}__overview_{name}", slice_id, None, f"overview_{name}", _pose(eye, target, 55.0), target))
    return output


def _inspection_views(slice_id: str, tile_id: int, target: tuple[float, float, float]) -> list[dict[str, Any]]:
    """Return overlapping meter-scale ground and low-oblique views for one tile.

    This is intentionally derived only from a tile's declared origin and the
    compiler-wide tile span; it does not pretend that an aerial image is a
    source-of-truth replacement for the live FiveM render.
    """
    # At 70 m and a 45 degree FOV, each view spans about 58 m vertically.  The
    # centres below cover the full 140 m tile with overlap at every boundary.
    offset = TILE_SPAN_M / INSPECTION_GRID
    start = -TILE_SPAN_M / 2.0 + offset / 2.0
    views: list[dict[str, Any]] = []
    for row in range(INSPECTION_GRID):
        for col in range(INSPECTION_GRID):
            cx = target[0] + start + col * offset
            cy = target[1] + start + row * offset
            cell_target = (cx, cy, target[2])
            views.append(_view(
                f"{slice_id}__tile_{tile_id}__ground_r{row}_c{col}", slice_id, tile_id,
                "tile_ground_cell",
                {"x": round(cx, 2), "y": round(cy, 2), "z": round(target[2] + INSPECTION_TOP_HEIGHT_M, 2),
                 "pitch": -90.0, "heading": 0.0, "fov": INSPECTION_TOP_FOV_DEG},
                cell_target,
            ))

    # Opposing low obliques expose facade, window-sill, grade, curb and
    # collision defects that a nadir-only camera cannot reveal.
    for name, ox, oy in (("ne", 1.0, 1.0), ("nw", -1.0, 1.0), ("se", 1.0, -1.0), ("sw", -1.0, -1.0)):
        eye = (target[0] + ox * 94.0, target[1] + oy * 94.0, target[2] + 48.0)
        views.append(_view(
            f"{slice_id}__tile_{tile_id}__low_{name}", slice_id, tile_id, f"tile_low_{name}",
            _pose(eye, target, 52.0), target,
        ))
    return views


def build_capture_plan(master_ir_root: Path = DEFAULT_MASTER_IR, resources_root: Path = DEFAULT_RESOURCES,
                       *, profile: str = "survey") -> dict[str, Any]:
    """Create deterministic FiveM camera coverage without touching a running client.

    ``overview`` makes five cluster views. ``survey`` also makes a nadir view
    over every tile. ``full`` adds two opposing close obliques per tile.
    ``inspection`` adds a nine-cell, overlapping low-altitude ground grid and
    four low obliques per tile; it is the profile used for meter-scale visual
    acceptance after a candidate resource has passed a faster smoke capture.
    """
    if profile not in {"overview", "survey", "full", "inspection"}:
        raise ValueError("profile must be overview, survey, full, or inspection")
    views: list[dict[str, Any]] = []
    slices: list[dict[str, Any]] = []
    for manifest_path in sorted(Path(master_ir_root).glob("*/slice_manifest.json")):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        slice_id = str(manifest.get("slice_id") or manifest_path.parent.name)
        if _stream_dir(Path(resources_root) / f"city_map_{slice_id}") is None:
            continue
        tiles: list[tuple[int, tuple[float, float, float]]] = []
        for raw in manifest.get("tiles", []):
            if not isinstance(raw, dict) or "tile_id" not in raw:
                continue
            origin = raw.get("world_origin") or [0, 0, 0]
            if len(origin) < 3:
                continue
            tiles.append((int(raw["tile_id"]), (float(origin[0]), float(origin[1]), float(origin[2]))))
        if not tiles:
            continue
        tiles.sort()
        cluster_views = _cluster_views(slice_id, [origin for _, origin in tiles])
        views.extend(cluster_views)
        slice_views = len(cluster_views)
        if profile != "overview":
            for tile_id, target in tiles:
                # A 140 m tile needs a context nadir shot, while the
                # inspection profile below supplies its dense ground coverage.
                top_height = 155.0
                views.append(_view(f"{slice_id}__tile_{tile_id}__top", slice_id, tile_id, "tile_top",
                                   {"x": round(target[0], 2), "y": round(target[1], 2), "z": round(target[2] + top_height, 2),
                                    "pitch": -90.0, "heading": 0.0, "fov": 38.0}, target))
                slice_views += 1
                if profile in {"full", "inspection"}:
                    for name, ox, oy in (("ne", 1.0, 1.0), ("sw", -1.0, -1.0)):
                        eye = (target[0] + ox * 135.0, target[1] + oy * 135.0, target[2] + 90.0)
                        views.append(_view(f"{slice_id}__tile_{tile_id}__{name}", slice_id, tile_id, f"tile_{name}",
                                           _pose(eye, target, 58.0), target))
                        slice_views += 1
                if profile == "inspection":
                    cells = _inspection_views(slice_id, tile_id, target)
                    views.extend(cells)
                    slice_views += len(cells)
        slices.append({"slice_id": slice_id, "tile_count": len(tiles), "view_count": slice_views})
    return {
        "schema_version": 2,
        "renderer": "fivem_live_gpu",
        "profile": profile,
        "capture_baseline": "clear_noon",
        "inspection": {
            "grid": [INSPECTION_GRID, INSPECTION_GRID] if profile == "inspection" else None,
            "cell_resolution_m": round(
                (2.0 * INSPECTION_TOP_HEIGHT_M * math.tan(math.radians(INSPECTION_TOP_FOV_DEG / 2.0))) / 1080.0,
                4,
            ) if profile == "inspection" else None,
        },
        "slices": slices,
        "views": views,
        "summary": {"slices": len(slices), "tiles": sum(s["tile_count"] for s in slices), "views": len(views)},
    }


def write_review_index(plan: dict[str, Any], out_dir: Path) -> None:
    """Write plan JSON and a local static image index; missing shots stay visible."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "capture_plan.json").write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in plan["views"]:
        groups.setdefault(item["slice_id"], []).append(item)
    chunks = []
    for slice_id, views in groups.items():
        cards = "".join(
            f'<figure><figcaption>{html.escape(view["kind"])}{(" · tile " + str(view["tile_id"])) if view["tile_id"] is not None else ""}</figcaption>'
            f'<img src="shots/{html.escape(view["screenshot"])}" alt="{html.escape(view["id"])}" loading="lazy"></figure>'
            for view in views
        )
        chunks.append(f'<section><h2>{html.escape(slice_id)}</h2><div class="grid">{cards}</div></section>')
    summary = plan["summary"]
    (out_dir / "index.html").write_text(
        "<!doctype html><meta charset=\"utf-8\"><title>FiveM Capture QA</title>"
        "<style>body{margin:20px;background:#14171c;color:#eef2f7;font:14px system-ui}section{margin:36px 0}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:12px}figure{margin:0;background:#202630;padding:8px;border-radius:6px}figcaption{margin:0 0 6px}img{width:100%;min-height:120px;object-fit:contain;background:#090b0e}</style>"
        f'<h1>FiveM visual QA</h1><p>{summary["slices"]} clusters · {summary["tiles"]} tiles · {summary["views"]} fixed camera views · profile {html.escape(plan["profile"])}</p>'
        + "".join(chunks), encoding="utf-8")


def capture_views(plan: dict[str, Any], out_dir: Path, *, fx_city_dir: Path = DEFAULT_FX_RESOURCES,
                  settle_ms: int = 2400, limit: int | None = None, resume: bool = True) -> dict[str, Any]:
    """Capture planned live FiveM views. Requires a connected local FiveM client."""
    out_dir, shots = Path(out_dir), Path(out_dir) / "shots"
    shots.mkdir(parents=True, exist_ok=True)
    done, failed, skipped = [], [], []
    selected: Iterable[dict[str, Any]] = plan["views"] if limit is None else plan["views"][:limit]
    for view in selected:
        dst = shots / view["screenshot"]
        if resume and dst.is_file() and dst.stat().st_size > 1000:
            skipped.append(view["id"])
            continue
        cam = view["camera"]
        command = "qacam {x:.2f} {y:.2f} {z:.2f} {pitch:.2f} {heading:.2f} {fov:.2f}".format(**cam)
        try:
            result = run_qa_request([command], screenshot=view["screenshot"], stream_xyz=view["stream_xyz"],
                                    settle_ms=settle_ms, width=1920, height=1080, quality=0.92,
                                    visual_baseline=True,
                                    timeout_s=35.0, fx_city_dir=fx_city_dir)
            # When the server lacks direct D: write permission it writes into the
            # resource's shots folder; qa_remote_cli then copies that file to the
            # QA root and reports ``qa_file``.  Prefer that concrete local path
            # over the informational ``resource:shots/...`` URI.
            source = Path(str(result.get("qa_file") or result.get("saved_path") or ""))
            if not result.get("screenshot_ok") or not source.is_file():
                raise RuntimeError(str(result.get("screenshot_error") or "FiveM did not return a screenshot"))
            shutil.copy2(source, dst)
            done.append({"id": view["id"], "file": str(dst), "telemetry": result})
        except Exception as exc:  # record every bad view and retain completed work for resume
            failed.append({"id": view["id"], "error": str(exc)})
    result = {"captured": len(done), "skipped": len(skipped), "failed": len(failed), "failures": failed, "views": done}
    (out_dir / "capture_results.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Plan or capture repeatable live FiveM visual QA views.")
    parser.add_argument("--master-ir", type=Path, default=DEFAULT_MASTER_IR)
    parser.add_argument("--resources", type=Path, default=DEFAULT_RESOURCES)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--profile", choices=("overview", "survey", "full", "inspection"), default="survey")
    parser.add_argument("--capture", action="store_true", help="Capture now; requires FiveM connected to local dev server.")
    parser.add_argument("--max-views", type=int, default=None, help="Useful for a small live smoke run.")
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--fx-city-dir", type=Path, default=DEFAULT_FX_RESOURCES)
    args = parser.parse_args()
    plan = build_capture_plan(args.master_ir, args.resources, profile=args.profile)
    write_review_index(plan, args.out_dir)
    output: dict[str, Any] = {"out_dir": str(args.out_dir), **plan["summary"], "profile": args.profile}
    if args.capture:
        output["capture"] = capture_views(plan, args.out_dir, fx_city_dir=args.fx_city_dir, limit=args.max_views,
                                          resume=not args.no_resume)
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
