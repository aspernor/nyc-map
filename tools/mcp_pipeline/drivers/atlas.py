"""map-mcp driver: the Phase 1 QA atlas (Blender shots of every probe / anomaly / overview + maps + PDF).

    python -B atlas.py
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))

from src.gis.phase1_terrain_atlas import build_atlas  # noqa: E402

if __name__ == "__main__":
    t0 = time.time()
    out = build_atlas(log=lambda m: print(f"[{time.time() - t0:7.1f}s] {m}", flush=True))
    print(json.dumps(out, indent=1), flush=True)
