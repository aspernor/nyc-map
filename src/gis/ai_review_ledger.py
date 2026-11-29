"""Create and audit machine-readable AI visual-QA work queues.

The coverage contract describes every required visual observation.  This module
splits long one-metre sweeps into small review tasks, so a vision worker can
review bounded footage/images and report exact world positions.  A tile cannot
silently become "done" because an agent reviewed only its nicest screenshot.
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any, Iterable


DEFAULT_CONTRACT = Path(r"D:\nyc-map-build\qa\coverage_contract\coverage_contract.json")
DEFAULT_OUT = Path(r"D:\nyc-map-build\qa\ai_review")


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return payload


def _tile_by_id(contract: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(item["id"]): item for item in contract.get("tiles", []) if isinstance(item, dict) and item.get("id")}


def _sweep_tasks(sweep: dict[str, Any], tile: dict[str, Any], *, samples_per_task: int) -> Iterable[dict[str, Any]]:
    total = int(sweep["sample_count"])
    for start in range(0, total, samples_per_task):
        end = min(total, start + samples_per_task)
        yield {
            "id": f"{sweep['id']}__samples_{start:04d}_{end - 1:04d}",
            "kind": "pedestrian_sweep_segment",
            "tile_id": tile["id"],
            "slice_id": tile["slice_id"],
            "world_origin": tile["world_origin"],
            "source_sweep_id": sweep["id"],
            "sample_range": [start, end - 1],
            "sample_count": end - start,
            "expected": tile["real_world_reference"],
            "preflight_findings": tile["preflight_findings"],
            "review_instruction": "Inspect every supplied capture frame in this range. Compare surfaces, trees, props, paths, terrain and water against expected source classes. Emit a finding for each defect with a world coordinate and severity.",
        }


def build_review_queue(contract: dict[str, Any], *, samples_per_task: int = 35) -> list[dict[str, Any]]:
    """Produce fixed, shardable work units for image/video-capable AI workers."""
    if samples_per_task <= 0:
        raise ValueError("samples_per_task must be positive")
    tiles = _tile_by_id(contract)
    queue: list[dict[str, Any]] = []
    for view in contract.get("aerial_views", []):
        if not isinstance(view, dict):
            continue
        tile_id = str(view["id"]).split("__aerial_", 1)[0]
        tile = tiles.get(tile_id)
        if not tile:
            continue
        queue.append({
            "id": view["id"], "kind": "aerial_view", "tile_id": tile_id, "slice_id": tile["slice_id"],
            "world_origin": tile["world_origin"], "camera": view["camera"],
            "expected": tile["real_world_reference"], "preflight_findings": tile["preflight_findings"],
            "review_instruction": "Compare the rendered tile footprint to the reference classes. Flag missing/extra roads, water, parks, lots, sidewalks, structures, disconnected paths, and isolated props.",
        })
    for sweep in contract.get("pedestrian_sweeps", []):
        if not isinstance(sweep, dict):
            continue
        tile_id = str(sweep["id"]).split("__street_", 1)[0]
        tile = tiles.get(tile_id)
        if tile:
            queue.extend(_sweep_tasks(sweep, tile, samples_per_task=samples_per_task))
    queue.sort(key=lambda task: (-int(tiles[task["tile_id"]]["priority"]), task["tile_id"], task["id"]))
    return queue


def write_review_queue(contract: dict[str, Any], out_dir: Path = DEFAULT_OUT, *, samples_per_task: int = 35) -> dict[str, Path]:
    """Write JSONL queue plus an empty append-only ledger for capture workers."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    queue = build_review_queue(contract, samples_per_task=samples_per_task)
    queue_path = out_dir / "review_queue.jsonl"
    queue_path.write_text("".join(json.dumps(item, separators=(",", ":")) + "\n" for item in queue), encoding="utf-8")
    ledger_path = out_dir / "review_ledger.jsonl"
    if not ledger_path.exists():
        ledger_path.write_text("", encoding="utf-8")
    instructions = out_dir / "AI_REVIEW_SCHEMA.md"
    instructions.write_text(
        "# AI review response schema\n\n"
        "Append one JSON object per queue task to `review_ledger.jsonl`:\n\n"
        "```json\n"
        '{"task_id":"...","status":"accepted|findings|unusable","reviewer":"agent-name","findings":[{"severity":"blocker|high|medium|low","code":"...","world_xyz":[0,0,0],"evidence":"frame or image name","description":"...","likely_owner":"src/gis|src/master_ir|targets/fivem_gtav"}]}\n'
        "```\n\n"
        "A task is accepted only when all of its supplied imagery was readable and no defect was found. `unusable` is never equivalent to accepted; it schedules recapture.\n",
        encoding="utf-8",
    )
    return {"queue": queue_path, "ledger": ledger_path, "schema": instructions}


def _records(path: Path) -> Iterable[dict[str, Any]]:
    if not path.is_file():
        return []
    output = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError as exc:
            raise ValueError(f"{path}:{line_number}: invalid JSON") from exc
        if isinstance(item, dict):
            output.append(item)
    return output


def audit_review_ledger(queue: Iterable[dict[str, Any]], ledger_records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Prove exactly what AI reviewed; reject omissions, duplicates and high findings."""
    expected = {str(item["id"]): item for item in queue}
    seen: dict[str, dict[str, Any]] = {}
    duplicates: list[str] = []
    unknown: list[str] = []
    for record in ledger_records:
        task_id = str(record.get("task_id") or "")
        if task_id not in expected:
            unknown.append(task_id)
        elif task_id in seen:
            duplicates.append(task_id)
        else:
            seen[task_id] = record
    missing = sorted(set(expected) - set(seen))
    statuses = Counter(str(record.get("status") or "") for record in seen.values())
    findings = [finding for record in seen.values() for finding in (record.get("findings") or []) if isinstance(finding, dict)]
    unaccepted = [finding for finding in findings if str(finding.get("severity")) in {"blocker", "high"}]
    unusable = sorted(task_id for task_id, record in seen.items() if record.get("status") == "unusable")
    return {
        "queue_tasks": len(expected), "reviewed": len(seen), "missing": missing, "duplicates": sorted(duplicates),
        "unknown": sorted(unknown), "statuses": dict(sorted(statuses.items())), "findings": len(findings),
        "unaccepted_high_or_blocker": unaccepted, "unusable": unusable,
        "ready": not missing and not duplicates and not unknown and not unusable and not unaccepted,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Build/audit autonomous AI visual-QA review work.")
    parser.add_argument("--contract", type=Path, default=DEFAULT_CONTRACT)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--samples-per-task", type=int, default=35)
    parser.add_argument("--audit", action="store_true")
    args = parser.parse_args()
    contract = _read_json(args.contract)
    paths = write_review_queue(contract, args.out_dir, samples_per_task=args.samples_per_task)
    if args.audit:
        queue = list(_records(paths["queue"]))
        result = audit_review_ledger(queue, _records(paths["ledger"]))
        (args.out_dir / "review_audit.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        # Keep machine-readable detail on disk; a city-wide not-yet-reviewed
        # contract can have tens of thousands of missing tasks and should not
        # flood the operator's terminal.
        summary = {key: value for key, value in result.items() if key not in {"missing", "duplicates", "unknown", "unusable", "unaccepted_high_or_blocker"}}
        summary.update({
            "missing_count": len(result["missing"]), "missing_sample": result["missing"][:8],
            "duplicate_count": len(result["duplicates"]), "unknown_count": len(result["unknown"]),
            "unusable_count": len(result["unusable"]), "unaccepted_high_or_blocker_count": len(result["unaccepted_high_or_blocker"]),
        })
        print(json.dumps(summary, indent=2))
    else:
        print(json.dumps({key: str(value) for key, value in paths.items()}, indent=2))


if __name__ == "__main__":
    main()
