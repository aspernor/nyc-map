#!/usr/bin/env python3
"""
All-17 Wave 1 MLO Master Batch Runner & Cross-MLO QA Aggregator
---------------------------------------------------------------
Runs Ground-Truth Harvesting + 1:1 Blueprint Building across ALL 17 Wave 1 NYC MLOs
in a single command and outputs ONE combined `wave1_master_qa_report.md` (+ `.json`)
so we can catch every bad coordinate pin, archetype edge case, elevation jump,
missing road, and coverage blind spot across all 5 boroughs at once.

Recommended 2-Stage Workflow (Saves Hours):
  1) Fast 2-minute GIS & Coordinate Verification across ALL 17 MLOs:
       python pipeline/scripts/run_all_mlos_qa.py --gis-only
     -> Drop `refs/mlo_ground_truth/wave1_master_qa_report.md` into chat so we fix
        every pin offset and classification bug across all 17 MLOs in ONE pass.

  2) Full Unattended Street-Photo Harvest + 1:1 Blueprint Rebuild across ALL 17 MLOs:
       python pipeline/scripts/run_all_mlos_qa.py --mapillary-token "MLY|YOUR_TOKEN"
     -> Caches everything locally so re-runs only touch updated slots.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import time
from pathlib import Path
from typing import Dict, List, Tuple

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import harvest_mlo_ground_truth as harvester  # noqa: E402
import build_mlo_1to1_studio as studio  # noqa: E402


def evaluate_slot_health(slot_id: str, label: str, report: dict, gis_only: bool) -> Tuple[str, List[str]]:
    issues: List[str] = []
    seam = report["global_grid"]["seam_stats"]
    inv = report["inventory"]
    arch = inv.get("archetype_counts") or {}
    anoms = report["anomalies"]
    photos = report["photo_coverage"]

    owned = seam.get("owned_by_this_tile", 0)
    roads = inv.get("roads", 0)
    has_aerial = inv.get("has_aerial", False)
    nycha_cnt = arch.get("nycha_tower", 0)
    postwar_cnt = arch.get("postwar_apartment", 0)
    tall_top = (report.get("top_10_tallest") or [{}])[0].get("height_m", 0)

    if owned < 25:
        issues.append(f"LOW_BLDGS({owned} owned — check lat/lon pin!)")
    if not has_aerial:
        issues.append("NO_AERIAL")
    if roads == 0:
        issues.append("ZERO_ROADS")
    if len(anoms.get("storefronts_missing_street_edge") or []) > 5:
        issues.append(f"STOREFRONT_EDGE_MISS({len(anoms['storefronts_missing_street_edge'])})")
    if len(anoms.get("elevation_outliers") or []) > 8:
        issues.append(f"ELEV_JUMPS({len(anoms['elevation_outliers'])})")

    # Sanity check: slots named Houses / Projects / Towers should contain NYCHA or tall postwar slabs
    lbl_u = label.upper()
    if any(k in lbl_u for k in ("HOUSES", "PROJECTS", "TOWERS", "GARDENS", "WAGNER", "TAFT", "GRANT", "MARCY")):
        if nycha_cnt == 0 and postwar_cnt == 0 and tall_top < 25.0:
            issues.append("NO_TOWERS_OR_NYCHA_DETECTED(check pin!)")

    if not gis_only:
        total_cams = photos.get("total_street_cameras", 0)
        if total_cams == 0:
            issues.append("ZERO_PHOTOS")
        elif owned > 0 and (photos.get("owned_buildings_with_photos", 0) / owned) < 0.15:
            issues.append("LOW_PHOTO_COV(<15%)")

    if any("check" in x.lower() or x in ("NO_AERIAL", "ZERO_ROADS") for x in issues):
        verdict = "FIX_PIN/DATA"
    elif issues:
        verdict = "WARN"
    else:
        verdict = "PASS"
    return verdict, issues


def write_master_report(
    out_root: Path,
    results: List[dict],
    errors: List[dict],
    gis_only: bool,
    elapsed_s: float,
) -> Tuple[Path, Path]:
    now_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    pass_cnt = sum(1 for r in results if r["verdict"] == "PASS")
    warn_cnt = sum(1 for r in results if r["verdict"] == "WARN")
    fix_cnt = sum(1 for r in results if r["verdict"] == "FIX_PIN/DATA")

    total_owned = sum(r["report"]["global_grid"]["seam_stats"]["owned_by_this_tile"] for r in results)
    total_cams = sum(r["report"]["photo_coverage"]["total_street_cameras"] for r in results)
    total_gas = sum((r["report"]["inventory"]["archetype_counts"] or {}).get("gas_station", 0) for r in results)
    total_nycha = sum((r["report"]["inventory"]["archetype_counts"] or {}).get("nycha_tower", 0) for r in results)

    md: List[str] = [
        "# NYC Wave 1 — All-17 MLO Master QA Scorecard",
        f"- **Generated (UTC):** {now_utc} | **Mode:** `{'GIS-Only Fast Audit' if gis_only else 'Full Ground-Truth + Photos'}` | **Elapsed:** `{elapsed_s:.1f}s`",
        f"- **Slots Processed:** `{len(results)}` succeeded, `{len(errors)}` errors | **Health:** `{pass_cnt}` PASS • `{warn_cnt}` WARN • `{fix_cnt}` FIX_PIN/DATA",
        f"- **Wave 1 Totals:** `{total_owned:,}` owned buildings • `{total_cams:,}` posed street cameras • `{total_nycha}` NYCHA buildings • `{total_gas}` gas stations",
        "",
        "## 1. Master Health Table (All Processed MLOs)",
        "| Slot ID | Neighborhood | Owned | Neighbor | Relief (m) | Roads (Src) | Trees | Photos | Photo Cov | Time-Travel | Verdict | Flags |",
        "| :--- | :--- | ---: | ---: | ---: | :--- | ---: | ---: | ---: | ---: | :---: | :--- |",
    ]

    for r in results:
        rep = r["report"]
        seam = rep["global_grid"]["seam_stats"]
        elev = rep["global_grid"]["elevation_stats_m"]
        inv = rep["inventory"]
        ph = rep["photo_coverage"]
        an = rep["anomalies"]
        owned = seam.get("owned_by_this_tile", 0)
        cov_pct = f"{(100.0 * ph.get('owned_buildings_with_photos', 0) / owned):.0f}%" if owned and ph.get("total_street_cameras", 0) else "-"
        flags_str = ", ".join(r["issues"]) if r["issues"] else "Clean"
        md.append(
            f"| `{r['slot_id']}` | {r['label']} | {owned} | {seam.get('owned_by_neighbor_tile', 0)} | "
            f"{elev.get('relief_m', 0):.1f} | {inv.get('roads', 0)} (`{inv.get('roads_source', '-')}`) | "
            f"{inv.get('trees', 0)} | {ph.get('total_street_cameras', 0)} | {cov_pct} | "
            f"{len(an.get('time_travel_mismatches', []))} | **{r['verdict']}** | {flags_str} |"
        )

    md.extend([
        "",
        "## 2. Archetype Mix Matrix (Across All Wave 1 MLOs)",
        "| Slot ID | Brownstone | 1-2F House | Pre-War | Bodega | Post-War | NYCHA | Modern | School | Church | Gas | Indust | Tallest (m) |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])

    for r in results:
        rep = r["report"]
        a = rep["inventory"].get("archetype_counts") or {}
        top_b = (rep.get("top_10_tallest") or [{}])[0]
        tall_str = f"{top_b.get('height_m', 0):.1f}m" if top_b else "-"
        md.append(
            f"| `{r['slot_id']}` | {a.get('brownstone_rowhouse', 0)} | {a.get('outer_boro_house', 0)} | "
            f"{a.get('prewar_apartment', 0)} | {a.get('tenement_bodega', 0) + a.get('commercial_strip', 0)} | "
            f"{a.get('postwar_apartment', 0)} | {a.get('nycha_tower', 0)} | {a.get('modern_infill', 0)} | "
            f"{a.get('school_civic', 0)} | {a.get('church_civic', 0)} | {a.get('gas_station', 0)} | "
            f"{a.get('industrial_auto', 0)} | {tall_str} |"
        )

    flagged = [r for r in results if r["verdict"] != "PASS"]
    if flagged:
        md.append("\n## 3. Priority Fixes Needed")
        for r in flagged:
            rep = r["report"]
            top3 = ", ".join(
                f"{b['address']} ({b['height_m']}m, {b['archetype']})"
                for b in (rep.get("top_10_tallest") or [])[:3]
            )
            md.append(
                f"- **`{r['slot_id']}` ({r['label']})** — **{r['verdict']}**: {', '.join(r['issues'])}\n"
                f"  - Origin: `{rep['global_grid']['slot_origin_wgs84']}` | Top 3 tallest: {top3 or 'none'}"
            )

    # Cross-MLO Gas Stations & Time-Travel Rollup
    all_gas: List[str] = []
    all_tt: List[str] = []
    for r in results:
        sid = r["slot_id"]
        for g in (r["report"].get("special_landmarks") or {}).get("gas_station") or []:
            all_gas.append(f"`{sid}` — {g['address']} (`{g['bldgclass']}`, {g['height_m']}m, {g['matched_photos']} photos)")
        for t in (r["report"].get("anomalies") or {}).get("time_travel_mismatches") or []:
            all_tt.append(f"`{sid}` — {t['address']} (built {t['yearbuilt']}, older photos {t['predating_photo_years']})")

    if all_gas:
        md.append(f"\n## 4. Detected Gas Stations Across Wave 1 ({len(all_gas)})")
        for line in all_gas:
            md.append(f"- {line}")

    if all_tt:
        md.append(f"\n## 5. Time-Travel Photo Mismatches Flagged ({len(all_tt)})")
        for line in all_tt[:40]:
            md.append(f"- {line}")

    if errors:
        md.append("\n## 6. Runtime Errors")
        for err in errors:
            md.append(f"- **`{err['slot_id']}`**: `{err['error']}`")

    md_path = out_root / "wave1_master_qa_report.md"
    json_path = out_root / "wave1_master_qa_report.json"
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    json_path.write_text(
        json.dumps(
            {
                "generated_utc": now_utc,
                "gis_only": gis_only,
                "elapsed_s": round(elapsed_s, 1),
                "summary": {"pass": pass_cnt, "warn": warn_cnt, "fix": fix_cnt, "errors": len(errors)},
                "slots": [
                    {
                        "slot_id": r["slot_id"],
                        "label": r["label"],
                        "verdict": r["verdict"],
                        "issues": r["issues"],
                        "report": r["report"],
                    }
                    for r in results
                ],
                "errors": errors,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    return md_path, json_path


def main() -> None:
    parser = argparse.ArgumentParser(description="All-17 Wave 1 NYC MLO Master Harvester + 1:1 Blueprint & QA Runner")
    parser.add_argument("--slots", default="", help="Optional comma-separated subset of slot_ids (default: all 17 Wave 1 MLOs)")
    parser.add_argument("--out", default="refs/mlo_ground_truth", help="Output root directory")
    parser.add_argument("--gis-only", action="store_true", help="Fast ~2-min mode: skip street-photo harvesting, verify all 17 GIS layouts/coords first")
    parser.add_argument("--aggregate-only", action="store_true", help="Instant (<1s) mode: read already-built per-slot qa_export/*.json files and write the master scorecard")
    parser.add_argument("--refresh-gis", action="store_true", help="Force re-fetch of GIS caches (Footprints, PLUTO, CSCL, OSM, Aerial)")
    parser.add_argument("--mapillary-token", default=os.environ.get("MAPILLARY_TOKEN", ""), help="Mapillary Client Token (MLY|...)")
    parser.add_argument("--max-mapillary", type=int, default=650, help="Max Mapillary base images per MLO (default: 650)")
    parser.add_argument("--max-kartaview", type=int, default=200, help="Max KartaView blind-spot views per MLO (default: 200)")
    parser.add_argument("--max-panoramax", type=int, default=150, help="Max Panoramax views per MLO (default: 150)")
    parser.add_argument("--min-year", type=int, default=0, help="Optional minimum street photo capture year")
    args = parser.parse_args()

    out_root = Path(args.out).resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    if args.slots.strip():
        slot_ids = [s.strip() for s in args.slots.split(",") if s.strip()]
        for sid in slot_ids:
            if sid not in studio.WAVE1_MLO_SLOTS:
                raise SystemExit(f"Unknown slot '{sid}'. Valid slots: {', '.join(studio.WAVE1_MLO_SLOTS)}")
    else:
        slot_ids = list(studio.WAVE1_MLO_SLOTS.keys())

    # Build a compatible args namespace for harvest_slot()
    harvest_args = argparse.Namespace(
        mapillary_token=args.mapillary_token,
        max_mapillary=args.max_mapillary,
        max_kartaview=args.max_kartaview,
        max_panoramax=args.max_panoramax,
        min_year=args.min_year,
        spacing=9.0,
        angle_bin=30.0,
        subgrid=3,
        aerial_grid=3,
        no_slice_panos=False,
    )

    t0 = time.time()
    results: List[dict] = []
    errors: List[dict] = []

    mode_label = (
        "AGGREGATE EXISTING QA REPORTS"
        if args.aggregate_only
        else ("GIS-ONLY FAST AUDIT" if args.gis_only else "FULL HARVEST + 1:1 BUILD")
    )
    print(f"\n==========================================================================")
    print(f" NYC WAVE 1 MASTER BATCH RUNNER — {len(slot_ids)} MLO(s) | Mode: {mode_label}")
    print(f"==========================================================================\n")

    for idx, sid in enumerate(slot_ids, start=1):
        label, lat, lon, rad = studio.WAVE1_MLO_SLOTS[sid]
        slot_dir = out_root / sid
        slot_dir.mkdir(parents=True, exist_ok=True)
        print(f"\n[{idx}/{len(slot_ids)}] >>> {sid} ({label}) <<<")
        try:
            qa_json_path = slot_dir / "qa_export" / f"{sid}_qa_report.json"
            if args.aggregate_only:
                if qa_json_path.exists():
                    report = json.loads(qa_json_path.read_text(encoding="utf-8"))
                else:
                    bp_path = slot_dir / "mlo_1to1_blueprint.json"
                    if not bp_path.exists():
                        raise FileNotFoundError(f"No cached blueprint or QA report found in {slot_dir}")
                    bp = json.loads(bp_path.read_text(encoding="utf-8"))
                    report, _ = studio.generate_qa_audit(bp, slot_dir)
                slot_gis_only = args.gis_only or (report.get("photo_coverage", {}).get("total_street_cameras", 0) == 0)
            else:
                if not args.gis_only:
                    harvester.harvest_slot(sid, label, lat, lon, rad, out_root, harvest_args)
                res = studio.build_slot_blueprint(
                    sid, label, lat, lon, rad, slot_dir, force_refresh=args.refresh_gis
                )
                if isinstance(res, tuple) and len(res) >= 2:
                    report = res[1]
                elif qa_json_path.exists():
                    report = json.loads(qa_json_path.read_text(encoding="utf-8"))
                else:
                    report, _ = studio.generate_qa_audit(res, slot_dir)
                slot_gis_only = args.gis_only

            verdict, issues = evaluate_slot_health(sid, label, report, gis_only=slot_gis_only)
            print(f"  [VERDICT] {sid}: {verdict} ({', '.join(issues) if issues else 'All checks passed'})")
            results.append({"slot_id": sid, "label": label, "verdict": verdict, "issues": issues, "report": report})
        except Exception as exc:
            print(f"  [ERROR] {sid} failed: {exc}")
            errors.append({"slot_id": sid, "label": label, "error": str(exc)})

    elapsed = time.time() - t0
    md_path, json_path = write_master_report(out_root, results, errors, args.gis_only or args.aggregate_only, elapsed)
    pass_cnt = sum(1 for r in results if r["verdict"] == "PASS")
    warn_cnt = sum(1 for r in results if r["verdict"] == "WARN")
    fix_cnt = sum(1 for r in results if r["verdict"] == "FIX_PIN/DATA")

    print("\n==========================================================================")
    print(
        f" MASTER QA COMPLETE ({elapsed:.1f}s): {len(results)} succeeded, {len(errors)} errors | "
        f"{pass_cnt} PASS • {warn_cnt} WARN • {fix_cnt} FIX_PIN/DATA"
    )
    print(f" Markdown Scorecard -> {md_path}")
    print(f" JSON Scorecard     -> {json_path}")
    print("==========================================================================\n")


if __name__ == "__main__":
    main()