"""Clean-room MIT FiveM Streamed Map Asset Collision & Budget Auditor.

Scans one or more FiveM map resource directories (`stream/*.ydr`, `*.ybn`,
`*.ytd`, `*.ytyp`, `*.ymap`, `*.ynv`, `*.gxt2`), detects duplicate streamed
filenames across resources, enforces FiveM streaming budget caps (`.ytd <= 14 MB`,
`.ydr <= 8 MB`), and verifies that `fxmanifest.lua` and all declared `.ytyp`
files exist on disk.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
from typing import Any, Sequence

try:
    from .compile_fivem import MAX_YDR_BYTES, MAX_YTD_BYTES
except ImportError:  # Standalone script execution fallback
    MAX_YTD_BYTES = 14 * 1024 * 1024  # 14 MB FiveM streaming TXD budget cap
    MAX_YDR_BYTES = 8 * 1024 * 1024   # 8 MB FiveM streaming YDR budget cap

STREAM_EXTENSIONS: frozenset[str] = frozenset({
    ".ydr",
    ".ybn",
    ".ytd",
    ".ytyp",
    ".ymap",
    ".ynv",
    ".gxt2",
})

_ITYP_REQUEST_RE = re.compile(
    r"data_file\s+['\"]DLC_ITYP_REQUEST['\"]\s+['\"]([^'\"]+)['\"]",
    re.IGNORECASE,
)


def _extract_declared_ytyps(fxmanifest_text: str) -> list[str]:
    """Extract `.ytyp` paths declared via `data_file 'DLC_ITYP_REQUEST'` in `fxmanifest.lua`."""
    declared: list[str] = []
    for raw_line in fxmanifest_text.splitlines():
        line = raw_line.split("--", 1)[0].strip()
        if not line:
            continue
        for match in _ITYP_REQUEST_RE.finditer(line):
            target = match.group(1).strip()
            if target:
                declared.append(target)
    return declared


def _resolve_declared_ytyp(res_dir: Path, raw_ytyp: str) -> Path:
    """Resolve a `.ytyp` path declared in `fxmanifest.lua` relative to `res_dir`."""
    direct = res_dir / raw_ytyp
    if direct.is_file():
        return direct
    in_stream = res_dir / "stream" / Path(raw_ytyp).name
    if in_stream.is_file():
        return in_stream
    return direct


def audit_fivem_resources(resources_dirs: Sequence[Path | str] | Path | str) -> dict[str, Any]:
    """Audit one or more FiveM map resource directories for collisions, budgets, and manifests.

    Args:
        resources_dirs: Sequence of FiveM map resource directories to scan.

    Returns:
        Dictionary containing:
        - `"healthy"`: `bool` (`True` when zero duplicates, oversized files, or missing manifests)
        - `"duplicate_files"`: list of duplicate streamed filename collision records
        - `"oversized_files"`: list of `.ytd` (> 14 MB) or `.ydr` (> 8 MB) budget violations
        - `"missing_manifests"`: list of missing `fxmanifest.lua` or missing declared `.ytyp` records
        - `"total_stream_files"`: total count of scanned streamed assets
        - `"total_bytes"`: total byte size across all scanned streamed assets
    """
    if isinstance(resources_dirs, (str, Path)):
        dir_list = [Path(resources_dirs)]
    else:
        dir_list = [Path(d) for d in resources_dirs]

    seen_by_filename: dict[str, list[tuple[str, Path]]] = defaultdict(list)
    oversized_files: list[dict[str, Any]] = []
    missing_manifests: list[dict[str, Any]] = []
    total_stream_files = 0
    total_bytes = 0

    for res_dir in dir_list:
        res_name = res_dir.name
        fxmanifest_path = res_dir / "fxmanifest.lua"
        if not fxmanifest_path.is_file():
            missing_manifests.append({
                "resource": res_name,
                "path": str(fxmanifest_path),
                "reason": "missing_fxmanifest",
            })
        else:
            fx_text = fxmanifest_path.read_text(encoding="utf-8", errors="replace")
            for raw_ytyp in _extract_declared_ytyps(fx_text):
                resolved_ytyp = _resolve_declared_ytyp(res_dir, raw_ytyp)
                if not resolved_ytyp.is_file():
                    missing_manifests.append({
                        "resource": res_name,
                        "ytyp": raw_ytyp,
                        "path": str(resolved_ytyp),
                        "reason": "missing_declared_ytyp",
                    })

        stream_dir = res_dir / "stream"
        if not stream_dir.is_dir():
            continue

        stream_files = sorted(
            (
                p
                for p in stream_dir.rglob("*")
                if p.is_file() and p.suffix.lower() in STREAM_EXTENSIONS
            ),
            key=lambda p: p.as_posix().lower(),
        )

        for file_path in stream_files:
            total_stream_files += 1
            size_bytes = file_path.stat().st_size
            total_bytes += size_bytes

            ext = file_path.suffix.lower()
            seen_by_filename[file_path.name.lower()].append((res_name, file_path))

            if ext == ".ytd" and size_bytes > MAX_YTD_BYTES:
                oversized_files.append({
                    "filename": file_path.name,
                    "resource": res_name,
                    "path": str(file_path),
                    "bytes": size_bytes,
                    "limit_bytes": MAX_YTD_BYTES,
                })
            elif ext == ".ydr" and size_bytes > MAX_YDR_BYTES:
                oversized_files.append({
                    "filename": file_path.name,
                    "resource": res_name,
                    "path": str(file_path),
                    "bytes": size_bytes,
                    "limit_bytes": MAX_YDR_BYTES,
                })

    duplicate_files: list[dict[str, Any]] = []
    for _lower_name, occurrences in sorted(seen_by_filename.items(), key=lambda kv: kv[0]):
        if len(occurrences) > 1:
            duplicate_files.append({
                "filename": occurrences[0][1].name,
                "count": len(occurrences),
                "resources": [res_name for res_name, _ in occurrences],
                "paths": [str(p) for _, p in occurrences],
            })

    healthy = (
        len(duplicate_files) == 0
        and len(oversized_files) == 0
        and len(missing_manifests) == 0
    )

    return {
        "healthy": healthy,
        "duplicate_files": duplicate_files,
        "oversized_files": oversized_files,
        "missing_manifests": missing_manifests,
        "total_stream_files": total_stream_files,
        "total_bytes": total_bytes,
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Audit FiveM map resource directories for streamed asset collisions and budgets."
    )
    parser.add_argument(
        "resources_dirs",
        nargs="+",
        type=Path,
        help="One or more FiveM map resource directories to audit.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    report = audit_fivem_resources(args.resources_dirs)
    print(json.dumps(report, indent=2, ensure_ascii=True))
    return 0 if report["healthy"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
