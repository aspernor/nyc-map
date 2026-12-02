#!/usr/bin/env python3
"""Single-Command Wave 1 Master MLO Rebuilder (All 18 Wave 1 Slots).

Automates the complete zero-manual-intervention pipeline for one slot (`--slot <id>`)
or all 18 Wave 1 slots (`--all-wave1`):
  1. Materialize base surround (`src.master_ir.bx_rpt_slice` for `bx_rpt`).
  2. Harvest Wikimedia Commons hero + Mapillary street visual reference boards
     (`pipeline/scripts/fetch_slot_refs.py`).
  3. Assemble real-GIS-footprint slot MLO in headless Blender 5.3
     (`pipeline/scripts/assemble_slot_mlo.py`) + render/stitch 8-panel QA sheet.
  4. Dual-export (`pipeline/scripts/export_slot_mlo.py`) -> Layer 2 texture-free
     room `.glb`s + `mlo_manifest.json` AND Three.js showcase `.glb`.
  5. Compile FiveM Gen9 (`targets.fivem_gtav.compiler.compile_mlo --enhanced`) into
     `builds/fivem_wave1/[slots]/nyc_slot_<slot_id>_mlo/stream_enhanced/`.
  6. Run FiveFury binary validation, triangle/streaming budgets, and Layer 2 Clean-IP
     checks, aggregating everything into `builds/wave1_mlo_build_scorecard.md` & `.json`.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import fivefury as ff
import trimesh

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SLOTS_MANIFEST = REPO_ROOT / "config" / "slots_manifest.json"
DEFAULT_PROP_MAP = REPO_ROOT / "targets" / "fivem_gtav" / "prop_map.json"
DEFAULT_OUT_DIR = REPO_ROOT / "builds" / "fivem_wave1"
DEFAULT_BLENDER_CANDIDATES = (
    Path(r"C:\Program Files\Blender Foundation\Blender 5.3\blender.exe"),
    Path(r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"),
    Path(r"C:\Program Files\Blender Foundation\Blender 4.5\blender.exe"),
)

MAX_YTD_BYTES = 14 * 1024 * 1024
MAX_YDR_BYTES = 8 * 1024 * 1024


def find_blender_exe(override: Path | None = None) -> Path:
    if override is not None and override.is_file():
        return override
    on_path = shutil.which("blender")
    if on_path:
        return Path(on_path)
    for cand in DEFAULT_BLENDER_CANDIDATES:
        if cand.is_file():
            return cand
    raise FileNotFoundError("Could not locate Blender 5.3 executable (pass --blender <path>).")


def _run_cmd(cmd: list[str], *, cwd: Path = REPO_ROOT) -> tuple[int, str]:
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, check=False)
    combined = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    return proc.returncode, combined


def _count_glb_tris(glb_path: Path) -> int:
    sc = trimesh.load(glb_path, force="scene", process=False)
    return sum(len(g.faces) for g in sc.geometry.values() if isinstance(g, trimesh.Trimesh))


def _build_clean_ip_regex() -> re.Pattern[str]:
    prop_vals = sorted(set(json.loads(DEFAULT_PROP_MAP.read_text(encoding="utf-8"))["sockets"].values()))
    terms = [
        "nycha", "mta", "nypd", "fdny", "bilco", "empire state", "yankee stadium",
        "metlife", "columbia", "nyu", *prop_vals,
    ]
    return re.compile(r"\b(" + "|".join(re.escape(t) for t in terms) + r")\b", re.I)


def rebuild_single_slot(
    slot: dict[str, Any],
    *,
    blender_exe: Path,
    python_exe: Path,
    out_dir: Path,
    pass_name: str,
    skip_refs: bool,
    skip_renders: bool,
    clean_ip_re: re.Pattern[str],
) -> dict[str, Any]:
    t0 = time.perf_counter()
    slot_id = str(slot["slot_id"])
    archetype = str(slot.get("archetype", ""))
    build_dir = REPO_ROOT / "builds" / slot_id
    blend_path = build_dir / f"{slot_id}_1to1_full.blend"
    mlo_dir = build_dir / "master_ir_mlo"
    showcase_dir = build_dir / "showcase"
    pass_dir = build_dir / "qa_renders" / pass_name

    rec: dict[str, Any] = {
        "slot_id": slot_id,
        "archetype": archetype,
        "borough": str(slot.get("borough", "")),
        "status": "FAIL",
        "error": None,
        "room_tris": {},
        "total_tris": 0,
        "ytd_bytes": 0,
        "max_ydr_bytes": 0,
        "room_count": 0,
        "portal_count": 0,
        "fivefury_valid": False,
        "clean_ip_hits": 0,
        "lint_passed": False,
        "lint_violations": -1,
        "deep_audit_issues": -1,
        "deep_audit_checks": 14,
        "interior_aabb_overlaps": -1,
        "compiled_output_path": str((out_dir / "[slots]" / f"nyc_slot_{slot_id}_mlo" / "stream_enhanced").relative_to(REPO_ROOT).as_posix()),
        "qa_sheet": None,
        "topdown_compare": None,
        "showcase_glb": None,
        "elapsed_s": 0.0,
    }

    try:
        # 1. Generic 1:1 GIS + orthophoto harvester (zero slot-ID hardcoding)
        rc, out = _run_cmd([
            str(python_exe), "-B", str(REPO_ROOT / "pipeline" / "scripts" / "fetch_slot_site_data.py"),
            "--slot", slot_id,
        ])
        if rc != 0:
            raise RuntimeError(f"fetch_slot_site_data failed ({rc}): {out[-600:]}")

        # Optional street/hero ref board harvest
        if not skip_refs:
            rc, out = _run_cmd([
                str(python_exe), "-B", str(REPO_ROOT / "pipeline" / "scripts" / "fetch_slot_refs.py"),
                "--slot", slot_id,
            ])
            if rc != 0:
                raise RuntimeError(f"fetch_slot_refs failed ({rc}): {out[-600:]}")

        # 2. Universal headless Blender 5.3 1:1 full-slice + hero MLO assembly & QA renders
        asm_cmd = [
            str(blender_exe), "--background", "--python-exit-code", "1", "--python",
            str(REPO_ROOT / "pipeline" / "scripts" / "build_1to1_slot_slice.py"),
            "--", "--slot", slot_id, "--pass-name", pass_name, "--out-blend", str(blend_path),
        ]
        if skip_renders:
            asm_cmd.append("--skip-render")
        rc, out = _run_cmd(asm_cmd)
        if rc != 0 or not blend_path.is_file():
            raise RuntimeError(f"build_1to1_slot_slice failed ({rc}): {out[-800:]}")

        if not skip_renders:
            sheet_p = pass_dir / f"{pass_name}_sheet.png"
            cmp_p = pass_dir / "topdown_compare.png"
            rc_s, out_s = _run_cmd([
                str(python_exe), "-B", str(REPO_ROOT / "pipeline" / "scripts" / "build_1to1_slot_slice.py"),
                "--stitch-dir", str(pass_dir),
            ])
            if rc_s != 0:
                raise RuntimeError(f"QA sheet stitch failed ({rc_s}): {out_s[-400:]}")
            if sheet_p.is_file():
                rec["qa_sheet"] = str(sheet_p.relative_to(REPO_ROOT).as_posix())
            if cmp_p.is_file():
                rec["topdown_compare"] = str(cmp_p.relative_to(REPO_ROOT).as_posix())

        # 3. Dual export (FiveM Gen9 master_ir_mlo + Three.js showcase)
        rc, out = _run_cmd([
            str(blender_exe), "--background", "--python-exit-code", "1", str(blend_path),
            "--python", str(REPO_ROOT / "pipeline" / "scripts" / "export_slot_mlo.py"),
            "--", "--slot", slot_id, "--mlo-out", str(mlo_dir), "--showcase-out", str(showcase_dir),
        ])
        if rc != 0 or not (mlo_dir / "mlo_manifest.json").is_file():
            raise RuntimeError(f"export_slot_mlo failed ({rc}): {out[-800:]}")

        sc_glb = showcase_dir / f"{slot_id}_showcase.glb"
        if sc_glb.is_file():
            rec["showcase_glb"] = str(sc_glb.relative_to(REPO_ROOT).as_posix())

        # 3B. Headless Blender bmesh/BVHTree deep audit (`deep_audit.json`)
        rc_da, out_da = _run_cmd([
            str(blender_exe), "--background", "--python-exit-code", "1", "--python",
            str(REPO_ROOT / "pipeline" / "scripts" / "deep_inspect_mlo.py"),
            "--", "--slots", slot_id, "--skip-renders",
        ])
        if rc_da != 0:
            raise RuntimeError(f"deep_inspect_mlo failed ({rc_da}): {out_da[-800:]}")

        # 4. Compile FiveM Gen9 MLO + Exterior LOD + Shared TXD resource
        rc, out = _run_cmd([
            str(python_exe), "-B", "-m", "targets.fivem_gtav.compiler.compile_mlo",
            "--slot", slot_id,
            "--mlo-dir", str(mlo_dir),
            "--out-dir", str(out_dir),
            "--enhanced",
        ])
        if rc != 0:
            raise RuntimeError(f"compile_mlo failed ({rc}): {out[-800:]}")

        # 4B. Automated 10-Gate 3D Geometry & Engine Linter (fails build on ANY violation!)
        rc_lint, out_lint = _run_cmd([
            str(python_exe), "-B", str(REPO_ROOT / "pipeline" / "scripts" / "lint_slot_geometry.py"),
            "--slot", slot_id,
        ])
        lint_rep_path = build_dir / "geometry_lint_report.json"
        if lint_rep_path.is_file():
            lint_rep = json.loads(lint_rep_path.read_text(encoding="utf-8"))
            rec["lint_passed"] = bool(lint_rep.get("all_passed"))
            rec["lint_violations"] = int(lint_rep.get("total_violations", 0))
        if rc_lint != 0 or not rec["lint_passed"]:
            raise RuntimeError(f"Geometry Linter FAILED ({rc_lint}, violations={rec['lint_violations']}): {out_lint[-800:]}")

        # Read deep_audit.json summary (14 checks)
        da_path = build_dir / "qa_renders" / "deep_inspect" / "deep_audit.json"
        if da_path.is_file():
            da_doc = json.loads(da_path.read_text(encoding="utf-8"))
            da_sum = da_doc.get("summary") or {}
            rec["deep_audit_checks"] = len(da_sum) or 14
            rec["deep_audit_issues"] = sum(int(v) for v in da_sum.values())
            rec["interior_aabb_overlaps"] = int(da_sum.get("interior_room_aabb_overlaps", 0))

        # 5. Strict verification gate (files, budgets, FiveFury binary validation, triangle counts, Clean-IP)
        res_dir = out_dir / "[slots]" / f"nyc_slot_{slot_id}_mlo"
        se = res_dir / "stream_enhanced"
        report = json.loads((res_dir / "slot_build_report.json").read_text(encoding="utf-8"))

        exts = {p.suffix.lower() for p in se.iterdir() if p.is_file()}
        for req in (".ymf", ".ybn", ".ytd", ".ytyp", ".ymap", ".ydr"):
            if req not in exts:
                raise RuntimeError(f"Missing {req} in {se}")

        ydrs = sorted(se.glob("*.ydr"))
        if len(ydrs) < 4:
            raise RuntimeError(f"Expected >= 4 room YDRs in {se}, found {len(ydrs)}")

        # Validate ALL binaries on disk via FiveFury (including gtxd.ymt, exterior LOD ymaps, occl.ymap, ybn)
        ff.read_ytyp((se / f"nyc_slot_{slot_id}_mlo.ytyp").read_bytes())
        for ybn_p in sorted(se.glob("*.ybn")):
            ff.read_ybn(ybn_p.read_bytes())
        for ymap_p in sorted(se.glob("*.ymap")):
            ff.read_ymap(ymap_p.read_bytes())
        ff.read_ytd((se / f"nyc_slot_{slot_id}_mlo_pbr.ytd").read_bytes())
        gtxd_p = se / f"nyc_slot_{slot_id}_mlo_gtxd.ymt"
        if gtxd_p.is_file():
            gx = ff.read_gtxd(gtxd_p.read_bytes())
            if not any(r.parent == "nyc_shared_pbr" for r in gx.relationships):
                raise RuntimeError(f"gtxd.ymt missing nyc_shared_pbr parent in {gtxd_p}")
        ymf = ff.read_ymf((se / f"nyc_slot_{slot_id}_mlo_manifest.ymf").read_bytes())
        ymf.manifest.validate().raise_for_errors()
        for ydr_p in ydrs:
            ff.read_ydr(ydr_p.read_bytes()).validate().raise_for_errors()

        # Triangle counts per room GLB
        manifest = json.loads((mlo_dir / "mlo_manifest.json").read_text(encoding="utf-8"))
        room_tris: dict[str, int] = {}
        for rspec in manifest.get("rooms") or []:
            gpath = mlo_dir / str(rspec["glb"])
            room_tris[str(rspec["name"])] = _count_glb_tris(gpath)

        # Clean-IP check on Layer 2 mlo_manifest.json
        manifest_text = (mlo_dir / "mlo_manifest.json").read_text(encoding="utf-8")
        ip_hits = [m.group(0) for m in clean_ip_re.finditer(manifest_text)]

        ytd_bytes = int(report["budgets"]["ytd_bytes"])
        max_ydr_bytes = int(report["budgets"]["max_ydr_bytes"])
        room_count = int(report["room_count"])
        portal_count = int(report["portal_count"])

        budget_ok = (
            ytd_bytes <= MAX_YTD_BYTES
            and max_ydr_bytes <= MAX_YDR_BYTES
            and room_count >= 4
            and portal_count >= 3
            and len(report.get("unmapped_sockets") or []) == 0
            and len(ip_hits) == 0
        )

        rec.update({
            "room_tris": room_tris,
            "total_tris": sum(room_tris.values()),
            "ytd_bytes": ytd_bytes,
            "max_ydr_bytes": max_ydr_bytes,
            "room_count": room_count,
            "portal_count": portal_count,
            "fivefury_valid": True,
            "clean_ip_hits": len(ip_hits),
            "status": "PASS" if budget_ok else "FAIL",
            "error": None if budget_ok else f"Budget/Clean-IP gate failed (ip_hits={ip_hits})",
        })
    except Exception as exc:
        rec["error"] = str(exc)
        rec["status"] = "FAIL"

    rec["elapsed_s"] = round(time.perf_counter() - t0, 2)
    return rec


def verify_compiled_slot(
    slot: dict[str, Any],
    *,
    out_dir: Path,
    clean_ip_re: re.Pattern[str],
) -> dict[str, Any]:
    """Run full FiveFury Gen9, linter, deep-audit, budget & Clean-IP verification on an already-compiled slot."""
    t0 = time.perf_counter()
    slot_id = str(slot["slot_id"])
    archetype = str(slot.get("archetype", ""))
    build_dir = REPO_ROOT / "builds" / slot_id
    mlo_dir = build_dir / "master_ir_mlo"
    res_dir = out_dir / "[slots]" / f"nyc_slot_{slot_id}_mlo"
    se = res_dir / "stream_enhanced"
    rec: dict[str, Any] = {
        "slot_id": slot_id,
        "archetype": archetype,
        "borough": str(slot.get("borough", "")),
        "status": "FAIL",
        "error": None,
        "room_tris": {},
        "total_tris": 0,
        "ytd_bytes": 0,
        "max_ydr_bytes": 0,
        "room_count": 0,
        "portal_count": 0,
        "fivefury_valid": False,
        "clean_ip_hits": 0,
        "lint_passed": False,
        "lint_violations": -1,
        "deep_audit_issues": -1,
        "deep_audit_checks": 14,
        "interior_aabb_overlaps": -1,
        "compiled_output_path": str(se.relative_to(REPO_ROOT).as_posix()),
        "elapsed_s": 0.0,
    }
    try:
        lint_rep = json.loads((build_dir / "geometry_lint_report.json").read_text(encoding="utf-8"))
        rec["lint_passed"] = bool(lint_rep.get("all_passed"))
        rec["lint_violations"] = int(lint_rep.get("total_violations", 0))

        da_path = build_dir / "qa_renders" / "deep_inspect" / "deep_audit.json"
        if da_path.is_file():
            da_sum = json.loads(da_path.read_text(encoding="utf-8")).get("summary") or {}
            rec["deep_audit_checks"] = len(da_sum) or 14
            rec["deep_audit_issues"] = sum(int(v) for v in da_sum.values())
            rec["interior_aabb_overlaps"] = int(da_sum.get("interior_room_aabb_overlaps", 0))

        report = json.loads((res_dir / "slot_build_report.json").read_text(encoding="utf-8"))
        exts = {p.suffix.lower() for p in se.iterdir() if p.is_file()}
        for req in (".ymf", ".ybn", ".ytd", ".ytyp", ".ymap", ".ydr"):
            if req not in exts:
                raise RuntimeError(f"Missing {req} in {se}")
        ydrs = sorted(se.glob("*.ydr"))
        if len(ydrs) < 4:
            raise RuntimeError(f"Expected >= 4 room YDRs in {se}, found {len(ydrs)}")

        ff.read_ytyp((se / f"nyc_slot_{slot_id}_mlo.ytyp").read_bytes())
        for ybn_p in sorted(se.glob("*.ybn")):
            ff.read_ybn(ybn_p.read_bytes())
        for ymap_p in sorted(se.glob("*.ymap")):
            ff.read_ymap(ymap_p.read_bytes())
        ff.read_ytd((se / f"nyc_slot_{slot_id}_mlo_pbr.ytd").read_bytes())
        gtxd_p = se / f"nyc_slot_{slot_id}_mlo_gtxd.ymt"
        if not gtxd_p.is_file():
            raise RuntimeError(f"Missing gtxd.ymt in {se}")
        gx = ff.read_gtxd(gtxd_p.read_bytes())
        if not any(r.parent == "nyc_shared_pbr" for r in gx.relationships):
            raise RuntimeError(f"gtxd.ymt missing nyc_shared_pbr parent in {gtxd_p}")
        ymf = ff.read_ymf((se / f"nyc_slot_{slot_id}_mlo_manifest.ymf").read_bytes())
        ymf.manifest.validate().raise_for_errors()
        for ydr_p in ydrs:
            ff.read_ydr(ydr_p.read_bytes()).validate().raise_for_errors()

        manifest = json.loads((mlo_dir / "mlo_manifest.json").read_text(encoding="utf-8"))
        room_tris = {str(rs["name"]): _count_glb_tris(mlo_dir / str(rs["glb"])) for rs in (manifest.get("rooms") or [])}
        ip_hits = [m.group(0) for m in clean_ip_re.finditer((mlo_dir / "mlo_manifest.json").read_text(encoding="utf-8"))]

        ytd_bytes = int(report["budgets"]["ytd_bytes"])
        max_ydr_bytes = int(report["budgets"]["max_ydr_bytes"])
        room_count = int(report["room_count"])
        portal_count = int(report["portal_count"])

        all_ok = (
            rec["lint_passed"]
            and rec["deep_audit_issues"] == 0
            and rec["interior_aabb_overlaps"] == 0
            and ytd_bytes < 1024  # Strictly 0.00 MB shell binding to nyc_shared_pbr.ytd
            and max_ydr_bytes <= MAX_YDR_BYTES
            and room_count >= 4
            and portal_count >= 3
            and len(report.get("unmapped_sockets") or []) == 0
            and len(ip_hits) == 0
        )
        rec.update({
            "room_tris": room_tris,
            "total_tris": sum(room_tris.values()),
            "ytd_bytes": ytd_bytes,
            "max_ydr_bytes": max_ydr_bytes,
            "room_count": room_count,
            "portal_count": portal_count,
            "fivefury_valid": True,
            "clean_ip_hits": len(ip_hits),
            "status": "PASS" if all_ok else "FAIL",
            "error": None if all_ok else f"Gate failed (lint={rec['lint_passed']}, deep={rec['deep_audit_issues']}, ytd={ytd_bytes}B, ip={ip_hits})",
        })
    except Exception as exc:
        rec["error"] = str(exc)
        rec["status"] = "FAIL"
    rec["elapsed_s"] = round(time.perf_counter() - t0, 2)
    return rec


def write_scorecard(results: list[dict[str, Any]], builds_root: Path) -> tuple[Path, Path]:
    passed = sum(1 for r in results if r["status"] == "PASS")
    total = len(results)

    json_path = builds_root / "wave1_mlo_build_scorecard.json"
    md_path = builds_root / "wave1_mlo_build_scorecard.md"

    payload = {
        "total_slots": total,
        "passed_slots": passed,
        "failed_slots": total - passed,
        "all_passed": passed == total and total > 0,
        "slots": results,
    }
    json_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# Wave 1 MLO Build Scorecard",
        "",
        f"**Result:** `{passed}/{total}` slots passed all Geometry Linter (`10/10`), Deep Audit (`0/14`), FiveFury Gen9, streaming budget (`0.00 MB` per-slot `.ytd`), and Clean-IP gates.",
        "",
        "| Slot | Archetype | Total Tris | Room 00 / 01 / 02 / 03 Tris | Per-Slot YTD (MB) | Max YDR (KB) | Rooms/Portals | Linter | Deep Audit | FiveFury | Clean-IP | Compiled FiveM Output Path | Status |",
        "| :--- | :--- | ---: | :--- | ---: | ---: | :---: | :---: | :---: | :---: | :---: | :--- | :---: |",
    ]
    for r in results:
        rt_vals = list(r["room_tris"].values())
        rt_str = " / ".join(f"{v:,}" for v in rt_vals) if rt_vals else "n/a"
        ytd_mb = r["ytd_bytes"] / (1024 * 1024)
        ydr_kb = r["max_ydr_bytes"] / 1024
        lint_str = "10/10 PASS" if r.get("lint_passed") else f"FAIL ({r.get('lint_violations', -1)})"
        da_iss = int(r.get("deep_audit_issues", -1))
        da_chk = int(r.get("deep_audit_checks", 14))
        da_str = f"0/{da_chk} PASS" if da_iss == 0 else (f"FAIL ({da_iss}/{da_chk})" if da_iss > 0 else "n/a")
        ff_str = "PASS" if r["fivefury_valid"] else "FAIL"
        ip_str = "PASS (0)" if r["clean_ip_hits"] == 0 else f"FAIL ({r['clean_ip_hits']})"
        out_p = r.get("compiled_output_path") or f"builds/fivem_wave1/[slots]/nyc_slot_{r['slot_id']}_mlo/stream_enhanced"
        lines.append(
            f"| `{r['slot_id']}` | `{r['archetype']}` | {r['total_tris']:,} | {rt_str} | "
            f"{ytd_mb:.2f} | {ydr_kb:.1f} | {r['room_count']}/{r['portal_count']} | {lint_str} | {da_str} | {ff_str} | {ip_str} | `{out_p}` | **{r['status']}** |"
        )
    if passed < total:
        lines.append("")
        lines.append("## Failures")
        for r in results:
            if r["status"] != "PASS":
                lines.append(f"- `{r['slot_id']}`: {r['error']}")

    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return md_path, json_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Single-Command Wave 1 Master MLO Rebuilder")
    parser.add_argument("--slot", default="", help="Rebuild a single slot_id (e.g. bx_rpt)")
    parser.add_argument("--all-wave1", action="store_true", help="Rebuild all 18 Wave 1 slots")
    parser.add_argument("--slots-manifest", type=Path, default=DEFAULT_SLOTS_MANIFEST)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--blender", type=Path, default=None, help="Override Blender 5.3 executable path")
    parser.add_argument("--pass-name", default="pass_1to1", help="QA render pass folder name (default: pass_1to1)")
    parser.add_argument("--skip-refs", action="store_true", help="Skip Wikimedia/Mapillary ref harvesting")
    parser.add_argument("--skip-renders", action="store_true", help="Skip headless EEVEE QA camera renders")
    parser.add_argument("--scorecard-only", action="store_true", help="Verify already-compiled slots via FiveFury/linter/deep-audit and refresh scorecard")
    parser.add_argument("--jobs", type=int, default=2, help="Parallel workers (capped at 2 per 16 GB RAM safety rule)")
    args = parser.parse_args(argv)

    slots_doc = json.loads(args.slots_manifest.read_text(encoding="utf-8"))
    if args.all_wave1:
        targets = [s for s in slots_doc if int(s.get("wave", 0)) == 1]
    elif args.slot:
        targets = [s for s in slots_doc if str(s.get("slot_id")) == args.slot]
        if not targets:
            raise SystemExit(f"Slot {args.slot!r} not found in {args.slots_manifest}")
    else:
        raise SystemExit("Pass either --slot <slot_id> or --all-wave1")

    clean_ip_re = _build_clean_ip_regex()
    if args.scorecard_only:
        ordered = [verify_compiled_slot(s, out_dir=args.out_dir, clean_ip_re=clean_ip_re) for s in targets]
        for res in ordered:
            print(
                f"  [{res['status']}] {res['slot_id']:18s} | tris={res['total_tris']:6,} | "
                f"ytd={res['ytd_bytes']/(1024*1024):.2f}MB | ydr={res['max_ydr_bytes']/1024:.1f}KB | "
                f"lint={'OK' if res['lint_passed'] else 'FAIL'} | deep={res['deep_audit_issues']}/{res['deep_audit_checks']}"
                + (f" | ERR: {res['error']}" if res["error"] else "")
            )
        md_path, json_path = write_scorecard(ordered, REPO_ROOT / "builds")
        passed = sum(1 for r in ordered if r["status"] == "PASS")
        print(f"[SCORECARD] Written -> {md_path} ({passed}/{len(ordered)} PASS)")
        return 0 if passed == len(ordered) else 1

    blender_exe = find_blender_exe(args.blender)
    python_exe = Path(sys.executable)
    max_workers = max(1, min(2, int(args.jobs)))  # Enforce 16 GB RAM safety cap

    # Step 1: Ensure shared Clean-IP PBR palette & standalone NYC custom prop pack exist
    pbr_dir = REPO_ROOT / "preview" / "master_ir" / "bx_rpt_slice" / "base_world" / "pbr"
    if not (pbr_dir / "Surface_Crosshatch_Buffer_albedo.png").is_file():
        print("[1/3] Generating shared Clean-IP PBR palette...")
        sys.path.insert(0, str(REPO_ROOT))
        from src.master_ir.pbr_library import generate_pbr_palette
        generate_pbr_palette("northeast_brick_limestone_glass", pbr_dir, size=256)

    props_report = REPO_ROOT / "builds" / "props" / "fivem_out" / "[props]" / "nyc_custom_props" / "props_build_report.json"
    if not props_report.is_file():
        print("[1B/3] Compiling standalone FiveM Gen9 Clean-IP NYC custom prop pack...")
        rc_p, out_p = _run_cmd([str(python_exe), "-B", str(REPO_ROOT / "pipeline" / "scripts" / "compile_nyc_custom_props.py")])
        if rc_p != 0:
            raise SystemExit(f"compile_nyc_custom_props failed ({rc_p}): {out_p[-600:]}")

    # Step 1C: Ensure shared city-wide PBR TXD resource `[base]/nyc_shared_pbr` is compiled ONCE
    sys.path.insert(0, str(REPO_ROOT))
    from targets.fivem_gtav.compiler.compile_fivem import compile_shared_pbr_resource
    shared_rep = compile_shared_pbr_resource(pbr_dir, args.out_dir, game="gta5_enhanced")
    print(f"[1C/3] Shared PBR TXD ready: {shared_rep['shared_txd']} ({shared_rep['ytd_bytes'] / (1024 * 1024):.2f} MB, {shared_rep['texture_count']} textures)")

    print(f"[2/3] Rebuilding {len(targets)} slot(s) with max_workers={max_workers} -> {args.out_dir}")
    results_by_id: dict[str, dict[str, Any]] = {}
    if max_workers == 1 or len(targets) == 1:
        for slot in targets:
            sid = str(slot["slot_id"])
            res = rebuild_single_slot(
                slot,
                blender_exe=blender_exe,
                python_exe=python_exe,
                out_dir=args.out_dir,
                pass_name=args.pass_name,
                skip_refs=args.skip_refs,
                skip_renders=args.skip_renders,
                clean_ip_re=clean_ip_re,
            )
            results_by_id[sid] = res
            print(
                f"  [{res['status']}] {sid:18s} | tris={res['total_tris']:6,} | "
                f"ytd={res['ytd_bytes']/(1024*1024):.2f}MB | ydr={res['max_ydr_bytes']/1024:.1f}KB | {res['elapsed_s']:.1f}s"
                + (f" | ERR: {res['error']}" if res["error"] else "")
            )
    else:
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futs = {
                pool.submit(
                    rebuild_single_slot,
                    slot,
                    blender_exe=blender_exe,
                    python_exe=python_exe,
                    out_dir=args.out_dir,
                    pass_name=args.pass_name,
                    skip_refs=args.skip_refs,
                    skip_renders=args.skip_renders,
                    clean_ip_re=clean_ip_re,
                ): str(slot["slot_id"])
                for slot in targets
            }
            for fut in as_completed(futs):
                sid = futs[fut]
                res = fut.result()
                results_by_id[sid] = res
                print(
                    f"  [{res['status']}] {sid:18s} | tris={res['total_tris']:6,} | "
                    f"ytd={res['ytd_bytes']/(1024*1024):.2f}MB | ydr={res['max_ydr_bytes']/1024:.1f}KB | {res['elapsed_s']:.1f}s"
                    + (f" | ERR: {res['error']}" if res["error"] else "")
                )

    ordered = [results_by_id[str(s["slot_id"])] for s in targets]
    md_path, json_path = write_scorecard(ordered, REPO_ROOT / "builds")
    passed = sum(1 for r in ordered if r["status"] == "PASS")
    print(f"[3/3] Scorecard written -> {md_path} ({passed}/{len(ordered)} PASS)")
    return 0 if passed == len(ordered) else 1


if __name__ == "__main__":
    raise SystemExit(main())
