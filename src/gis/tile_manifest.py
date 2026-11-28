"""Incremental tile manifest & content-hash cache for hot-swappable map edits.

Ensures that adding, removing, or modifying a district, project, landmark, or POI
only recompiles the affected 140 m blocks in Layer 2 (glTF/USD) and Layer 3 (FiveM / Project ROME).
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def compute_tile_hash(tile_spec: dict[str, Any]) -> str:
    """Return a deterministic 16-char SHA-256 hex digest for a normalized tile spec."""
    canonical = json.dumps(tile_spec, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def load_districts_config(config_path: Path) -> dict[str, Any]:
    return json.loads(config_path.read_text(encoding="utf-8"))


def active_districts(config: dict[str, Any], *, v1_only: bool = True) -> list[dict[str, Any]]:
    """Return enabled districts, optionally filtered to Core V1 launch scope."""
    out = []
    for d in config.get("districts", []):
        if not d.get("enabled", False):
            continue
        if v1_only and not d.get("v1_launch", False):
            continue
        out.append(d)
    return out


def diff_dirty_tiles(
    new_specs: dict[str, dict[str, Any]],
    previous_hashes: dict[str, str],
) -> tuple[dict[str, str], set[str], set[str]]:
    """Return (current_hashes, dirty_or_new_tile_ids, removed_tile_ids)."""
    current_hashes = {tid: compute_tile_hash(spec) for tid, spec in new_specs.items()}
    dirty = {tid for tid, h in current_hashes.items() if previous_hashes.get(tid) != h}
    removed = set(previous_hashes) - set(current_hashes)
    return current_hashes, dirty, removed

