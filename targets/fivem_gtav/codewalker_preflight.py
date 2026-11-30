"""Prepare a compiled FiveM resource for a manual CodeWalker diagnostic pass.

CodeWalker is a useful *static* RAGE binary inspector.  It is not used as a
renderer of record: this module does not replace the FiveM capture suite, move
any files into a server, or write generated map data.  Instead it creates a
small manifest that identifies the exact compiled resource and the checks an
operator must make before spending time in the live client.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import fivefury as ff


DEFAULT_OUT = Path(r"D:\nyc-map-build\qa\codewalker")
POOL_LIMITS = {"MapDataStore": 5000, "StaticBounds": 10000}


def find_codewalker(explicit: Path | None = None) -> Path | None:
    """Find a user-installed viewer without downloading an executable."""
    candidates = [explicit] if explicit else []
    local = os.environ.get("LOCALAPPDATA")
    candidates.extend([
        Path(r"D:\nyc-map-build\tools\CodeWalker\CodeWalker\CodeWalker.exe"),
        Path(r"D:\nyc-map-build\tools\CodeWalker\CodeWalker.exe"),
        Path(r"D:\nyc-map-build\tools\CodeWalker.exe"),
        Path(r"C:\Program Files\CodeWalker\CodeWalker.exe"),
        Path(r"C:\Program Files (x86)\CodeWalker\CodeWalker.exe"),
        Path(local) / "CodeWalker" / "CodeWalker.exe" if local else None,
    ])
    for candidate in candidates:
        if candidate is not None and Path(candidate).is_file():
            return Path(candidate)
    return None


def _stream_dir(resource_dir: Path) -> Path | None:
    for name in ("stream_enhanced", "stream"):
        path = resource_dir / name
        if path.is_dir():
            return path
    return None


def _build_report(resource_dir: Path) -> dict[str, Any]:
    path = resource_dir / "build_report.json"
    if not path.is_file():
        return {}
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return result if isinstance(result, dict) else {}


def _resource_files(stream: Path) -> dict[str, list[Path]]:
    """Return all RAGE files, including compiler subdirectories."""
    return {
        suffix[1:]: sorted(stream.rglob(f"*{suffix}"))
        for suffix in (".ymap", ".ytyp", ".ydr", ".ybn", ".ytd", ".ynv")
    }


def _validate_rage_binaries(files: dict[str, list[Path]]) -> list[dict[str, str]]:
    """Read emitted RAGE binaries offline where fivefury has a decoder.

    Tiny synthetic test fixtures are intentionally skipped. Real streamed assets
    are RSC7 resources larger than this threshold, so corrupt/truncated outputs
    are surfaced before a FiveM join.
    """
    readers = {
        "ymap": ff.read_ymap,
        "ytyp": ff.read_ytyp,
        "ydr": ff.read_ydr,
        "ybn": ff.read_ybn,
    }
    issues: list[dict[str, str]] = []
    for kind, reader in readers.items():
        for path in files.get(kind, []):
            if path.stat().st_size < 32:
                continue
            try:
                reader(path.read_bytes())
            except Exception as exc:
                issues.append({
                    "severity": "blocker",
                    "code": "unreadable_rage_binary",
                    "message": f"{kind.upper()} cannot be decoded: {exc}",
                    "path": str(path),
                })
    return issues


def build_server_preflight(server_cfg: Path, resources_root: Path) -> dict[str, Any]:
    """Validate pool growth for the map resources actually enabled by server.cfg.

    This is intentionally conservative: it counts map/collision files that
    FiveM will stream, rather than assuming an archive swap gives extra pool
    capacity. It cannot emulate the FiveM renderer, but it catches the class
    of join crash caused by a pool request above the client limit.
    """
    server_cfg, resources_root = Path(server_cfg), Path(resources_root)
    issues: list[dict[str, str]] = []
    enabled: list[str] = []
    if not server_cfg.is_file():
        issues.append({"severity": "blocker", "code": "missing_server_cfg", "message": "server.cfg is missing."})
    else:
        for raw in server_cfg.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            match = re.match(r"ensure\s+([^\s#]+)", line, flags=re.IGNORECASE)
            if match:
                enabled.append(match.group(1))

    pool_counts = {"MapDataStore": 0, "StaticBounds": 0}
    map_resources: list[dict[str, Any]] = []
    for name in enabled:
        matches = list(resources_root.rglob(name)) if resources_root.is_dir() else []
        resource = next((path for path in matches if path.is_dir() and path.name == name), None)
        if resource is None:
            continue  # FiveM will report non-map missing resources separately.
        manifest = resource / "fxmanifest.lua"
        if not manifest.is_file() or "this_is_a_map" not in manifest.read_text(encoding="utf-8", errors="ignore"):
            continue
        stream = _stream_dir(resource)
        if stream is None:
            issues.append({"severity": "blocker", "code": "map_resource_missing_stream",
                           "message": f"Enabled map resource {name} has no stream directory."})
            continue
        files = _resource_files(stream)
        counts = {"MapDataStore": len(files["ymap"]), "StaticBounds": len(files["ybn"])}
        for key, value in counts.items():
            pool_counts[key] += value
        map_resources.append({"name": name, "path": str(resource), "pool_counts": counts})

    for pool, limit in POOL_LIMITS.items():
        if pool_counts[pool] > limit:
            issues.append({"severity": "blocker", "code": "pool_limit_exceeded",
                           "message": f"{pool} requests {pool_counts[pool]}, exceeding FiveM's {limit} limit."})
    return {
        "server_cfg": str(server_cfg),
        "resources_root": str(resources_root),
        "enabled_resources": enabled,
        "map_resources": map_resources,
        "pool_counts": pool_counts,
        "pool_limits": POOL_LIMITS,
        "status": "rejected" if any(item["severity"] == "blocker" for item in issues) else "ready_for_live_join",
        "issues": issues,
    }


def build_preflight(resource_dir: Path, *, master_ir_slice: Path | None = None,
                    codewalker_exe: Path | None = None) -> dict[str, Any]:
    """Describe one compiled candidate and reject incomplete static inputs."""
    resource_dir = Path(resource_dir)
    stream = _stream_dir(resource_dir)
    issues: list[dict[str, str]] = []
    if stream is None:
        issues.append({"severity": "blocker", "code": "missing_stream_folder",
                       "message": "No stream_enhanced or stream directory exists in this compiled resource."})
        files: dict[str, list[str]] = {key: [] for key in ("ymap", "ytyp", "ydr", "ybn", "ytd", "ynv")}
    else:
        file_paths = _resource_files(stream)
        files = {kind: sorted(path.name for path in paths) for kind, paths in file_paths.items()}
        for kind in ("ymap", "ytyp", "ydr", "ybn"):
            if not files[kind]:
                issues.append({"severity": "blocker", "code": f"missing_{kind}",
                               "message": f"Compiled resource has no {kind.upper()} binary for static inspection."})
        issues.extend(_validate_rage_binaries(file_paths))
        if resource_dir.name.startswith("city_map_") and files.get("ynv"):
            issues.append({
                "severity": "blocker",
                "code": "embedded_map_navmesh",
                "message": "Map resource contains per-slice .YNV files. QA maps must use --no-navmesh; a shared city_navmesh resource is validated separately.",
            })

    report = _build_report(resource_dir)
    budgets = report.get("budgets") if isinstance(report.get("budgets"), dict) else {}
    hierarchy = report.get("lod_hierarchy") if isinstance(report.get("lod_hierarchy"), dict) else {}
    if report and budgets.get("within_budget") is False:
        issues.append({"severity": "high", "code": "streaming_budget_failed",
                       "message": "Compiler reported a texture or drawable streaming-budget failure."})
    if report and hierarchy and hierarchy.get("valid") is False:
        issues.append({"severity": "high", "code": "lod_hierarchy_invalid",
                       "message": "Compiler reported an invalid LOD hierarchy."})
    if report and report.get("unmapped_sockets"):
        issues.append({"severity": "high", "code": "unmapped_target_sockets",
                       "message": "Some abstract prop sockets have no FiveM target mapping."})

    exe = find_codewalker(codewalker_exe)
    if exe is None:
        issues.append({"severity": "info", "code": "codewalker_not_installed",
                       "message": "The static inspection package is ready, but CodeWalker.exe was not found locally."})
    return {
        "schema_version": 1,
        "purpose": "static compiled-resource diagnostic before live FiveM QA",
        "resource_dir": str(resource_dir),
        "stream_dir": str(stream) if stream else None,
        "master_ir_slice": str(master_ir_slice) if master_ir_slice else None,
        "codewalker_executable": str(exe) if exe else None,
        "files": files,
        "compiler": {
            "report_present": bool(report),
            "budgets_within_limit": budgets.get("within_budget") if report else None,
            "lod_hierarchy_valid": hierarchy.get("valid") if report else None,
            "unmapped_sockets": report.get("unmapped_sockets", []) if report else [],
        },
        "status": "ready_for_codewalker" if not any(item["severity"] in {"blocker", "high"} for item in issues) else "rejected",
        "next_step": "inspect_static_geometry_then_run_fixed_fivem_capture",
        "issues": issues,
    }


def write_preflight(preflight: dict[str, Any], out_dir: Path) -> dict[str, Path]:
    """Write a portable manifest and concise operator checklist; never alters the map."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = out_dir / "codewalker_preflight.json"
    manifest.write_text(json.dumps(preflight, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    stream = preflight.get("stream_dir") or "<missing stream folder>"
    checklist = out_dir / "CODEWALKER_REVIEW.md"
    checklist.write_text(
        "# CodeWalker static inspection\n\n"
        f"Candidate stream folder: `{stream}`\n\n"
        "This is a diagnostic pass only. Do not edit generated binaries in CodeWalker.\n\n"
        "1. Open the compiled stream folder and load the candidate YMAP/YTYP resources.\n"
        "2. Inspect road, curb, sidewalk and terrain surfaces around the chosen sample coordinates.\n"
        "3. Check for missing blocks, overlap, wrong placement, bad bounds, or LOD holes.\n"
        "4. Record findings against source-layer files; do not move final entities as a fix.\n"
        "5. Run the fixed FiveM capture suite afterward. Only FiveM can accept lighting, streaming, collision, water and movement.\n",
        encoding="utf-8",
    )
    return {"manifest": manifest, "checklist": checklist}


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare a compiled map for static CodeWalker inspection.")
    parser.add_argument("--resource", type=Path, required=True, help="Compiled city_map_* resource directory")
    parser.add_argument("--master-ir", type=Path, help="Optional source Layer-2 slice directory")
    parser.add_argument("--codewalker", type=Path, help="Explicit user-installed CodeWalker.exe")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--server-cfg", type=Path, help="Optional server.cfg for enabled-resource pool preflight.")
    parser.add_argument("--resources-root", type=Path, help="Optional server resources root used with --server-cfg.")
    parser.add_argument("--launch", action="store_true", help="Launch the user-installed interactive viewer after preflight.")
    args = parser.parse_args()
    preflight = build_preflight(args.resource, master_ir_slice=args.master_ir, codewalker_exe=args.codewalker)
    if args.server_cfg:
        if not args.resources_root:
            raise SystemExit("--resources-root is required with --server-cfg")
        preflight["server_preflight"] = build_server_preflight(args.server_cfg, args.resources_root)
        if preflight["server_preflight"]["status"] == "rejected":
            preflight["status"] = "rejected"
    paths = write_preflight(preflight, args.out_dir)
    if args.launch:
        executable = preflight.get("codewalker_executable")
        if not executable:
            raise SystemExit("CodeWalker.exe was not found; install it or pass --codewalker.")
        subprocess.Popen([str(executable)], cwd=str(Path(executable).parent))  # noqa: S603
    print(json.dumps({"status": preflight["status"], **{key: str(value) for key, value in paths.items()}}, indent=2))


if __name__ == "__main__":
    main()
