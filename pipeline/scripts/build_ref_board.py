#!/usr/bin/env python3
"""Build a street-level visual reference board for a pilot slot.

Reads `refs/mlo_ground_truth/<slot>/cameras.json`, `mlo_1to1_blueprint.json`,
and `qa_export/<slot>_qa_report.json`, excludes any photos flagged under
`anomalies.time_travel_mismatches`, prioritizes 2022-2025 captures, and selects
8-12 clear, well-spaced street photos covering perimeter gates, iron fencing,
courtyard entries, brickwork, sidewalk furniture, bins, and curb edges.

Outputs:
  - `builds/<slot>/ref_board/<slot>_street_ref_board.png`
  - `builds/<slot>/ref_board/<slot>_ref_board_manifest.json`
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for fname in ("segoeuib.ttf", "segoeui.ttf", "arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf"):
        for base in ("C:/Windows/Fonts", "/usr/share/fonts/truetype/dejavu", "/System/Library/Fonts/Supplemental"):
            p = Path(base) / fname
            if p.is_file():
                try:
                    return ImageFont.truetype(str(p), size)
                except Exception:
                    pass
    return ImageFont.load_default()


def _compass_cardinal(deg: float) -> str:
    dirs = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
    idx = int(round((deg % 360.0) / 45.0)) % 8
    return dirs[idx]


def _collect_excluded_camera_ids(refs_dir: Path, qa_report: dict[str, Any]) -> set[str]:
    """Return camera IDs associated with `anomalies.time_travel_mismatches`."""
    mismatches = (qa_report.get("anomalies") or {}).get("time_travel_mismatches") or []
    flagged_by_bldg: dict[str, set[int]] = {}
    excluded_ids: set[str] = set()
    for item in mismatches:
        if isinstance(item, dict):
            if item.get("camera_id"):
                excluded_ids.add(str(item["camera_id"]))
            if item.get("id"):
                yrs = {int(y) for y in (item.get("predating_photo_years") or [])}
                flagged_by_bldg[str(item["id"])] = yrs

    bp_path = refs_dir / "mlo_1to1_blueprint.json"
    if flagged_by_bldg and bp_path.is_file():
        bp = json.loads(bp_path.read_text(encoding="utf-8"))
        for bldg in bp.get("buildings") or []:
            bid = str(bldg.get("id") or "")
            if bid not in flagged_by_bldg:
                continue
            predating_years = flagged_by_bldg[bid]
            for mc in bldg.get("matched_cameras") or []:
                if isinstance(mc, str):
                    excluded_ids.add(mc)
                elif isinstance(mc, dict):
                    cid = str(mc.get("id") or mc.get("camera_id") or "")
                    cyr = mc.get("capture_year")
                    if cid and (not predating_years or cyr is None or int(cyr) in predating_years):
                        excluded_ids.add(cid)
    return excluded_ids


def _image_visual_clarity(img_path: Path) -> tuple[float, float]:
    """Return (res_bonus, center_detail_score) to avoid truck-blocked or blurry frames."""
    try:
        with Image.open(img_path) as im:
            w, h = im.size
            if w < 640 or h < 360:
                return -2.0, 0.0
            thumb = im.convert("L").resize((160, 90), Image.Resampling.BILINEAR)
            px = list(thumb.getdata())
            # Measure horizontal edge energy in the mid-band (rows 22..72) where buildings, fences,
            # curbs, and street furniture sit; a solid box-truck back or blank sky scores low.
            edge_sum = 0.0
            edge_cnt = 0
            for r in range(22, 72):
                row_off = r * 160
                for c in range(12, 148):
                    edge_sum += abs(px[row_off + c] - px[row_off + c - 1])
                    edge_cnt += 1
            mean_edge = edge_sum / max(1, edge_cnt)
            # Normalize to roughly [0.0, 1.5]
            detail_score = min(1.5, mean_edge / 14.0)
            return 0.3, detail_score
    except Exception:
        return -10.0, 0.0


def _score_candidate(cam: dict[str, Any], img_path: Path) -> tuple[float, float, float]:
    """Return (score, dist_from_origin_m, quality) prioritizing 2022-2025 crisp street views."""
    year = int(cam.get("capture_year") or 0)
    bxyz = cam.get("blender_xyz") or [0.0, 0.0, 1.75]
    dist = math.hypot(float(bxyz[0]), float(bxyz[1]))
    qual = float(cam.get("quality_score") or 0.5)
    source = str(cam.get("source") or "")

    # Strong year bonus for 2022-2025 captures
    if 2022 <= year <= 2025:
        year_bonus = 3.2 + (year - 2022) * 0.15
    elif year >= 2020:
        year_bonus = 1.2
    else:
        year_bonus = 0.0

    # Prefer closer perimeter street views over distant blocks
    dist_score = max(0.0, 1.5 - (dist / 220.0))
    # Pano slices on neighborhood streets show fences, curbs, stoops, brickwork & bins clearly
    src_bonus = 0.45 if "pano_slice" in source else 0.25

    res_bonus, detail_score = _image_visual_clarity(img_path)
    total = year_bonus + dist_score + qual * 1.2 + src_bonus + res_bonus + detail_score
    return total, dist, qual


def select_reference_photos(
    refs_dir: Path,
    qa_report: dict[str, Any],
    *,
    count: int = 12,
    min_spacing_m: float = 24.0,
) -> tuple[list[dict[str, Any]], int]:
    """Select `count` well-spaced, high-clarity street photos excluding time-travel mismatches."""
    cams_doc = json.loads((refs_dir / "cameras.json").read_text(encoding="utf-8"))
    excluded_ids = _collect_excluded_camera_ids(refs_dir, qa_report)

    candidates: list[dict[str, Any]] = []
    for cam in cams_doc.get("cameras") or []:
        if cam.get("kind") in ("aerial_ortho", "aerial_ortho_zoom"):
            continue
        cid = str(cam.get("id") or "")
        if not cid or cid in excluded_ids:
            continue
        rel_file = str(cam.get("file") or "")
        img_path = refs_dir / rel_file
        if not rel_file or not img_path.is_file():
            continue
        score, dist, qual = _score_candidate(cam, img_path)
        if score < -5.0:
            continue
        bxyz = cam.get("blender_xyz") or [0.0, 0.0, 1.75]
        # Extract pano root id so we don't pick 4 slices from the exact same street point
        pano_group = cid.rsplit("_d", 1)[0] if "_d" in cid else cid
        candidates.append({
            "id": cid,
            "pano_group": pano_group,
            "file": rel_file,
            "abs_path": img_path,
            "source": str(cam.get("source") or ""),
            "capture_year": int(cam.get("capture_year") or 0),
            "captured_at": str(cam.get("captured_at") or ""),
            "compass_deg": float(cam.get("compass_deg") or 0.0),
            "blender_xy": [float(bxyz[0]), float(bxyz[1])],
            "dist_m": round(dist, 2),
            "quality_score": round(qual, 3),
            "rank_score": round(score, 4),
        })

    # Prioritize 2022-2025 pool first; fall back to older only if fewer than `count`
    recent = [c for c in candidates if 2022 <= c["capture_year"] <= 2025]
    pool = recent if len(recent) >= count else candidates
    pool.sort(key=lambda c: (-c["rank_score"], c["dist_m"], c["id"]))

    # Greedy diverse selection: enforce spatial spacing, heading spread, unique pano spot,
    # and cap single-day dashcam runs so one highway drive doesn't dominate the board.
    selected: list[dict[str, Any]] = []
    used_octants: dict[int, int] = {}
    used_pano_groups: set[str] = set()
    used_dashcam_days: dict[str, int] = {}

    for spacing, max_per_octant, max_dash_day in (
        (min_spacing_m, 3, 2),
        (min_spacing_m * 0.6, 4, 3),
        (10.0, 6, 4),
        (0.0, count, count),
    ):
        for cand in pool:
            if len(selected) >= count:
                break
            if any(s["id"] == cand["id"] for s in selected):
                continue
            if cand["pano_group"] in used_pano_groups and spacing > 0.0:
                continue
            is_dashcam = "pano_slice" not in cand["source"]
            day_key = cand["captured_at"]
            if is_dashcam and used_dashcam_days.get(day_key, 0) >= max_dash_day:
                continue
            cx, cy = cand["blender_xy"]
            if any(math.hypot(cx - prev["blender_xy"][0], cy - prev["blender_xy"][1]) < spacing for prev in selected):
                continue
            octant = int(round((cand["compass_deg"] % 360.0) / 45.0)) % 8
            if used_octants.get(octant, 0) >= max_per_octant:
                continue
            selected.append(cand)
            used_octants[octant] = used_octants.get(octant, 0) + 1
            used_pano_groups.add(cand["pano_group"])
            if is_dashcam:
                used_dashcam_days[day_key] = used_dashcam_days.get(day_key, 0) + 1
        if len(selected) >= count:
            break

    # Sort board deterministically by capture year desc, then compass heading
    selected.sort(key=lambda c: (-c["capture_year"], c["compass_deg"], c["id"]))
    return selected[:count], len(excluded_ids)


def build_reference_board(
    slot_id: str,
    refs_root: Path,
    out_png: Path,
    *,
    count: int = 12,
) -> dict[str, Any]:
    refs_dir = refs_root / slot_id
    qa_path = refs_dir / "qa_export" / f"{slot_id}_qa_report.json"
    if not qa_path.is_file():
        qa_path = refs_dir / f"{slot_id}_qa_report.json"
    qa_report = json.loads(qa_path.read_text(encoding="utf-8")) if qa_path.is_file() else {}

    selected, excluded_count = select_reference_photos(refs_dir, qa_report, count=count)
    if len(selected) < 8:
        raise RuntimeError(f"Expected 8-12 street reference photos for {slot_id}, found only {len(selected)}")

    cols = 4 if len(selected) >= 9 else 3
    rows = math.ceil(len(selected) / cols)
    tile_w, tile_h = 560, 360
    cap_h = 46
    pad = 16
    hdr_h = 64

    board_w = cols * tile_w + (cols + 1) * pad
    board_h = hdr_h + rows * (tile_h + cap_h) + (rows + 1) * pad
    board = Image.new("RGB", (board_w, board_h), (12, 16, 24))
    draw = ImageDraw.Draw(board)

    font_title = _load_font(22)
    font_sub = _load_font(14)
    font_id = _load_font(14)
    font_meta = _load_font(13)

    years_present = sorted({c["capture_year"] for c in selected})
    draw.rectangle([0, 0, board_w, hdr_h], fill=(18, 25, 38))
    draw.text(
        (pad, 12),
        f"STREET-LEVEL VISUAL REFERENCE BOARD — SLOT {slot_id.upper()} ({len(selected)} CURATED CAPTURES)",
        fill=(241, 245, 249),
        font=font_title,
    )
    draw.text(
        (pad, 40),
        f"Years: {', '.join(str(y) for y in years_present)} | Time-travel mismatches excluded: {excluded_count} | Focus: perimeter gates, fencing, brickwork, curbs, street furniture",
        fill=(148, 163, 184),
        font=font_sub,
    )

    for idx, item in enumerate(selected):
        r = idx // cols
        c = idx % cols
        x0 = pad + c * (tile_w + pad)
        y0 = hdr_h + pad + r * (tile_h + cap_h + pad)

        with Image.open(item["abs_path"]) as raw_im:
            im = raw_im.convert("RGB")
            # Center-crop to tile aspect ratio before resizing so proportions stay undistorted
            target_aspect = tile_w / tile_h
            src_w, src_h = im.size
            src_aspect = src_w / max(1, src_h)
            if src_aspect > target_aspect:
                crop_w = int(round(src_h * target_aspect))
                left = max(0, (src_w - crop_w) // 2)
                im = im.crop((left, 0, left + crop_w, src_h))
            else:
                crop_h = int(round(src_w / target_aspect))
                top = max(0, (src_h - crop_h) // 2)
                im = im.crop((0, top, src_w, top + crop_h))
            im = im.resize((tile_w, tile_h), Image.Resampling.LANCZOS)

        board.paste(im, (x0, y0))
        draw.rectangle([x0, y0, x0 + tile_w - 1, y0 + tile_h + cap_h - 1], outline=(51, 65, 85), width=2)
        draw.rectangle([x0 + 1, y0 + tile_h, x0 + tile_w - 2, y0 + tile_h + cap_h - 2], fill=(20, 29, 44))

        # Index badge top-left
        draw.rectangle([x0 + 8, y0 + 8, x0 + 44, y0 + 32], fill=(15, 23, 42))
        draw.text((x0 + 14, y0 + 12), f"#{idx + 1:02d}", fill=(125, 211, 252), font=font_id)

        cardinal = _compass_cardinal(item["compass_deg"])
        line1 = f"ID: {item['id']}  [{item['source']}]"
        line2 = f"Year: {item['capture_year']} ({item['captured_at']})  |  Heading: {item['compass_deg']:.1f} deg ({cardinal})  |  Dist: {item['dist_m']:.0f}m"
        draw.text((x0 + 10, y0 + tile_h + 6), line1[:68], fill=(241, 245, 249), font=font_id)
        draw.text((x0 + 10, y0 + tile_h + 25), line2, fill=(125, 211, 252), font=font_meta)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    board.save(out_png, format="PNG", optimize=True)

    manifest_out = out_png.with_name(f"{slot_id}_ref_board_manifest.json")
    manifest_payload = {
        "slot_id": slot_id,
        "output_png": str(out_png),
        "excluded_time_travel_camera_count": excluded_count,
        "selected_count": len(selected),
        "photos": [
            {k: v for k, v in item.items() if k != "abs_path"}
            for item in selected
        ],
    }
    manifest_out.write_text(json.dumps(manifest_payload, indent=2) + "\n", encoding="utf-8")
    return manifest_payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build stitched street-level visual reference board for a slot.")
    parser.add_argument("--slot", default="bx_rpt", help="Slot ID (default: bx_rpt)")
    parser.add_argument("--refs-root", type=Path, default=REPO_ROOT / "refs" / "mlo_ground_truth")
    parser.add_argument("--out", type=Path, default=None, help="Output PNG path")
    parser.add_argument("--count", type=int, default=12, help="Number of street photos (8-12, default: 12)")
    args = parser.parse_args(argv)

    count = max(8, min(12, int(args.count)))
    out_png = args.out or (REPO_ROOT / "builds" / args.slot / "ref_board" / f"{args.slot}_street_ref_board.png")
    res = build_reference_board(args.slot, args.refs_root, out_png, count=count)
    print(
        f"Built street reference board for {args.slot}: {res['selected_count']} photos "
        f"(excluded {res['excluded_time_travel_camera_count']} time-travel mismatches) -> {out_png}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
