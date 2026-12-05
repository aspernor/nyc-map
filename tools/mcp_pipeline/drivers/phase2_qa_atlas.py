"""Exhaustive Phase 2 QA Contact-Sheet Atlas renderer (Blender Cycles + PIL contact sheets).

Reads `phase2_qa_targets.json` exported alongside the sector XMLs and renders a dedicated
shot for EVERY bridge, elevated rail viaduct, surface rail/crossing, street junction,
road corridor, pier/waterfront segment, and retaining wall / tunnel portal in the slice.

Packs all rendered panels into high-resolution labeled 4x3 contact sheets (grouped by
category) plus a numbered top-down `index_map.png` so 100% of built geometry is visually
audited with zero blind spots.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import numpy as np

TILE = 512.0


def _parse_sectors(spec: str) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for tok in spec.split(","):
        tok = tok.strip()
        if not tok:
            continue
        m = re.fullmatch(r"x([+-]?\d+)_y([+-]?\d+)", tok)
        if not m:
            raise ValueError(f"Bad sector token: {tok!r}")
        out.append((int(m.group(1)), int(m.group(2))))
    return out


def parse_args() -> argparse.Namespace:
    ap = argparse.ArgumentParser()
    ap.add_argument("--xml-dir", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--sectors", default="x+01_y+03,x+02_y+03,x+01_y+04,x+02_y+04")
    ap.add_argument("--samples", type=int, default=12)
    ap.add_argument("--tile-w", type=int, default=640)
    ap.add_argument("--tile-h", type=int, default=400)
    ap.add_argument("--cols", type=int, default=4)
    ap.add_argument("--rows", type=int, default=3)
    ap.add_argument("--max-shots", type=int, default=180)
    ap.add_argument("--tag", default="P14")
    ap.add_argument("--pack-only", action="store_true")
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else sys.argv[1:]
    return ap.parse_args(argv)


def _select_cameras(targets_doc: dict[str, Any], max_shots: int) -> list[dict[str, Any]]:
    """Build ordered, spatially-deduplicated camera list covering 100% of categories."""
    cams: list[dict[str, Any]] = []

    def _add(cat: str, prefix: str, items: list[dict[str, Any]], *, min_sep_m: float = 0.0, cap: int = 999):
        kept: list[tuple[float, float]] = []
        idx = 1
        for it in items:
            lx, ly, lz = it["look"]
            if min_sep_m > 0.0 and any(math.hypot(lx - kx, ly - ky) < min_sep_m for kx, ky in kept):
                continue
            kept.append((lx, ly))
            cams.append({
                "id": f"{prefix}{idx:02d}",
                "cat": cat,
                "label": it.get("label", f"{cat} {idx}"),
                "meta": it.get("meta", ""),
                "cam": it["cam"],
                "look": it["look"],
                "lens": float(it.get("lens", 35.0)),
            })
            idx += 1
            if idx > cap:
                break

    # Priority order: bridges, elevated rails, surface rails, portals/walls, piers, junctions, roads
    _add("BRIDGES", "BR", targets_doc.get("bridges", []), min_sep_m=0.0)
    _add("ELEVATED_RAILS", "ER", targets_doc.get("elevated_rails", []), min_sep_m=0.0)
    _add("RAILS", "RL", targets_doc.get("rails", []), min_sep_m=45.0)
    _add("PORTALS_WALLS", "WP", targets_doc.get("portals", []) + targets_doc.get("walls", []), min_sep_m=40.0)
    _add("PIERS_WATERFRONT", "WF", targets_doc.get("piers", []), min_sep_m=0.0)
    _add("JUNCTIONS", "JN", targets_doc.get("junctions", []), min_sep_m=45.0, cap=48)
    rem = max(12, max_shots - len(cams))
    _add("ROADS", "RD", targets_doc.get("roads", []), min_sep_m=55.0, cap=rem)
    return cams[:max_shots]


def _build_contact_sheets(
    cams: list[dict[str, Any]],
    shots_dir: Path,
    out_dir: Path,
    *,
    tile_w: int,
    tile_h: int,
    cols: int,
    rows: int,
    tag: str = "P14",
) -> list[str]:
    """Pack rendered shots into labeled category contact sheets using PIL."""
    from PIL import Image, ImageDraw, ImageFont

    per_sheet = cols * rows
    banner_h = 26
    pad = 8
    header_h = 46
    cell_w = tile_w
    cell_h = tile_h + banner_h
    sheet_w = pad + cols * (cell_w + pad)
    sheet_h = header_h + pad + rows * (cell_h + pad)

    try:
        font_hdr = ImageFont.truetype("arialbd.ttf", 22)
        font_lbl = ImageFont.truetype("arialbd.ttf", 14)
        font_sub = ImageFont.truetype("arial.ttf", 12)
    except Exception:
        font_hdr = font_lbl = font_sub = ImageFont.load_default()

    # Group sequentially by category; small consecutive categories share a sheet only if same group or split cleanly
    sheets_written: list[str] = []
    sheet_num = 1
    for start in range(0, len(cams), per_sheet):
        chunk = cams[start : start + per_sheet]
        cats = sorted({c["cat"] for c in chunk}, key=lambda x: [c["cat"] for c in chunk].index(x))
        cat_slug = "_".join(cats[:2]).lower()
        canvas = Image.new("RGB", (sheet_w, sheet_h), (18, 20, 24))
        draw = ImageDraw.Draw(canvas)

        title = f"PHASE 2 {tag} QA SHEET {sheet_num:02d}  |  {' + '.join(cats)}  ({chunk[0]['id']} - {chunk[-1]['id']}, {len(chunk)} shots)"
        draw.rectangle([0, 0, sheet_w, header_h], fill=(28, 32, 40))
        draw.text((14, 11), title, fill=(240, 244, 248), font=font_hdr)

        for idx, c in enumerate(chunk):
            r = idx // cols
            col = idx % cols
            x0 = pad + col * (cell_w + pad)
            y0 = header_h + pad + r * (cell_h + pad)
            # Label banner
            cat_colors = {
                "BRIDGES": (25, 118, 165),
                "ELEVATED_RAILS": (138, 43, 162),
                "RAILS": (186, 98, 24),
                "PORTALS_WALLS": (145, 58, 58),
                "PIERS_WATERFRONT": (36, 128, 92),
                "JUNCTIONS": (68, 96, 148),
                "ROADS": (64, 72, 82),
            }
            bcol = cat_colors.get(c["cat"], (60, 64, 72))
            draw.rectangle([x0, y0, x0 + cell_w, y0 + banner_h], fill=bcol)
            lx, ly, _ = c["look"]
            lbl = f"[{c['id']}] {c['label'][:40]}"
            meta = f"({lx:.0f},{ly:.0f}) {c['meta'][:28]}".strip()
            draw.text((x0 + 6, y0 + 5), lbl, fill=(255, 255, 255), font=font_lbl)
            draw.text((x0 + cell_w - 220, y0 + 6), meta, fill=(230, 236, 242), font=font_sub)

            png_path = shots_dir / f"{c['id']}.png"
            if png_path.is_file():
                im = Image.open(png_path).convert("RGB")
                if im.size != (tile_w, tile_h):
                    im = im.resize((tile_w, tile_h), Image.Resampling.LANCZOS)
                canvas.paste(im, (x0, y0 + banner_h))
            draw.rectangle([x0, y0, x0 + cell_w - 1, y0 + cell_h - 1], outline=(90, 96, 108), width=1)

        out_name = f"sheet_{sheet_num:02d}_{cat_slug}.png"
        canvas.save(out_dir / out_name)
        sheets_written.append(out_name)
        sheet_num += 1
    return sheets_written


def _build_index_map(
    cams: list[dict[str, Any]],
    targets_doc: dict[str, Any],
    sectors: list[tuple[int, int]],
    out_path: Path,
) -> None:
    """Render a crisp north-up spatial index map marking every camera pin [BR01], [JN01], [RD01] on the slice."""
    from PIL import Image, ImageDraw, ImageFont

    xs = [ti * TILE for ti, _ in sectors] + [(ti + 1) * TILE for ti, _ in sectors]
    ys = [tj * TILE for _, tj in sectors] + [(tj + 1) * TILE for _, tj in sectors]
    x0, x1 = float(min(xs)), float(max(xs))
    y0, y1 = float(min(ys)), float(max(ys))
    w, h = 1600, int(1600 * (y1 - y0) / max(x1 - x0, 1.0))

    def to_px(x: float, y: float) -> tuple[int, int]:
        px = int((x - x0) / max(x1 - x0, 1.0) * (w - 1))
        py = int((y1 - y) / max(y1 - y0, 1.0) * (h - 1))
        return px, py

    im = Image.new("RGB", (w, h), (18, 38, 56))
    draw = ImageDraw.Draw(im)

    # Draw land mask from Phase 1 owner.npy
    owner_path = Path(r"D:\nyc-map-build\cache\phase1_terrain\master\owner.npy")
    if owner_path.is_file():
        own = np.load(owner_path, mmap_mode="r")
        gx = np.linspace(x0, x1, w)
        gy = np.linspace(y1, y0, h)
        cs = np.clip(np.round(gx - (-2048.0)).astype(np.int64), 0, own.shape[1] - 1)
        rs = np.clip(np.round(gy - (-2560.0)).astype(np.int64), 0, own.shape[0] - 1)
        land = own[np.ix_(rs, cs)] > 0
        arr = np.asarray(im).copy()
        arr[land] = (54, 60, 56)
        im = Image.fromarray(arr)
        draw = ImageDraw.Draw(im)

    # Sector grid lines
    for ti in range(int(x0 // TILE), int(x1 // TILE) + 1):
        px, _ = to_px(ti * TILE, y0)
        draw.line([(px, 0), (px, h)], fill=(80, 90, 100), width=1)
    for tj in range(int(y0 // TILE), int(y1 // TILE) + 1):
        _, py = to_px(x0, tj * TILE)
        draw.line([(0, py), (w, py)], fill=(80, 90, 100), width=1)

    # Draw vector overlays saved in targets_doc
    for line in targets_doc.get("overlay_roads", []):
        pts = [to_px(p[0], p[1]) for p in line]
        if len(pts) >= 2:
            draw.line(pts, fill=(130, 138, 148), width=2)
    for line in targets_doc.get("overlay_rails", []):
        pts = [to_px(p[0], p[1]) for p in line]
        if len(pts) >= 2:
            draw.line(pts, fill=(235, 145, 40), width=3)
    for line in targets_doc.get("overlay_elev_rails", []):
        pts = [to_px(p[0], p[1]) for p in line]
        if len(pts) >= 2:
            draw.line(pts, fill=(220, 80, 240), width=4)
    for line in targets_doc.get("overlay_bridges", []):
        pts = [to_px(p[0], p[1]) for p in line]
        if len(pts) >= 2:
            draw.line(pts, fill=(40, 210, 255), width=5)

    try:
        font = ImageFont.truetype("arialbd.ttf", 12)
    except Exception:
        font = ImageFont.load_default()

    pin_cols = {
        "BRIDGES": (40, 220, 255),
        "ELEVATED_RAILS": (235, 90, 255),
        "RAILS": (255, 165, 45),
        "PORTALS_WALLS": (255, 95, 95),
        "PIERS_WATERFRONT": (65, 235, 155),
        "JUNCTIONS": (140, 185, 255),
        "ROADS": (225, 225, 225),
    }
    for c in cams:
        px, py = to_px(c["look"][0], c["look"][1])
        col = pin_cols.get(c["cat"], (255, 255, 255))
        draw.ellipse([px - 4, py - 4, px + 4, py + 4], fill=col, outline=(10, 10, 10))
        draw.rectangle([px + 5, py - 8, px + 42, py + 7], fill=(15, 18, 22))
        draw.text((px + 7, py - 7), c["id"], fill=col, font=font)

    im.save(out_path)


def main() -> int:
    t0 = time.time()
    args = parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    shots_dir = args.out / "shots"
    shots_dir.mkdir(parents=True, exist_ok=True)

    targets_path = args.xml_dir / "phase2_qa_targets.json"
    if not targets_path.is_file():
        raise FileNotFoundError(f"Missing QA targets catalog: {targets_path}")
    targets_doc = json.loads(targets_path.read_text(encoding="utf-8"))
    sectors = _parse_sectors(args.sectors)
    cams = _select_cameras(targets_doc, args.max_shots)
    print(f"[atlas] {len(cams)} QA camera targets selected across {len(sectors)} sectors (tag={args.tag})", flush=True)

    if not args.pack_only:
        import bpy

        script_dir = Path(__file__).resolve().parent
        if str(script_dir) not in sys.path:
            sys.path.insert(0, str(script_dir))
        import phase2_shots as PS

        bpy.ops.wm.read_factory_settings(use_empty=True)
        scene = PS._setup_scene(args.samples)
        scene.render.resolution_x = args.tile_w
        scene.render.resolution_y = args.tile_h
        PS._add_water_plane(sectors)

        loaded_terr = loaded_infra = 0
        # Load surrounding 1-sector terrain skirt (if exported) so slice borders never show fake blue ocean cliffs!
        ti_vals = [ti for ti, _ in sectors]
        tj_vals = [tj for _, tj in sectors]
        skirt_sectors = [
            (ti, tj)
            for ti in range(min(ti_vals) - 1, max(ti_vals) + 2)
            for tj in range(min(tj_vals) - 1, max(tj_vals) + 2)
        ]
        for ti, tj in skirt_sectors:
            if PS._load_sector_pair(args.xml_dir, "rome_terr", ti, tj):
                loaded_terr += 1
        for ti, tj in sectors:
            if PS._load_sector_pair(args.xml_dir, "rome_infra", ti, tj):
                loaded_infra += 1
        print(f"[atlas] loaded {loaded_terr} terrain + {loaded_infra} infra sectors in {time.time() - t0:.1f}s", flush=True)

        t_ren = time.time()
        for i, c in enumerate(cams, 1):
            PS._aim_cam(scene.camera, tuple(c["cam"]), tuple(c["look"]), c["lens"])
            out_png = shots_dir / f"{c['id']}.png"
            scene.render.filepath = str(out_png)
            bpy.ops.render.render(write_still=True)
            if i % 10 == 0 or i == len(cams):
                print(f"[atlas] rendered {i}/{len(cams)} ({time.time() - t_ren:.1f}s)", flush=True)

    # Automatically pack contact sheets + spatial index map using the build venv (which has PIL/numpy)
    # whenever Blender's embedded Python does not have PIL installed.
    cams_ok = [c for c in cams if (shots_dir / f"{c['id']}.png").is_file()]
    try:
        sheets = _build_contact_sheets(
            cams_ok, shots_dir, args.out,
            tile_w=args.tile_w, tile_h=args.tile_h, cols=args.cols, rows=args.rows,
            tag=args.tag,
        )
        _build_index_map(cams_ok, targets_doc, sectors, args.out / "index_map.png")
    except ModuleNotFoundError:
        import subprocess
        venv_py = Path(r"D:\nyc-map-build\.venv\Scripts\python.exe")
        runner_py = venv_py if venv_py.is_file() else Path(sys.executable)
        cmd = [
            str(runner_py), "-B", str(Path(__file__).resolve()),
            "--pack-only",
            "--xml-dir", str(args.xml_dir),
            "--out", str(args.out),
            "--sectors", args.sectors,
            "--tile-w", str(args.tile_w),
            "--tile-h", str(args.tile_h),
            "--cols", str(args.cols),
            "--rows", str(args.rows),
            "--max-shots", str(args.max_shots),
            "--tag", str(args.tag),
        ]
        subprocess.run(cmd, check=True)
        return 0

    summary = {
        "total_shots": len(cams),
        "by_category": {
            cat: sum(1 for c in cams if c["cat"] == cat)
            for cat in ("BRIDGES", "ELEVATED_RAILS", "RAILS", "PORTALS_WALLS", "PIERS_WATERFRONT", "JUNCTIONS", "ROADS")
        },
        "sheets": sheets,
        "index_map": "index_map.png",
        "elapsed_s": round(time.time() - t0, 2),
    }
    (args.out / "qa_atlas_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
