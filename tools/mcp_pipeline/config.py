"""Fixed paths and limits for map-mcp. Everything heavy lives on D:\\nyc-map-build (AGENTS.md section 3)."""
from __future__ import annotations

import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
BUILD = Path(r"D:\nyc-map-build")
PY = BUILD / ".venv" / "Scripts" / "python.exe"
TMP = BUILD / "tmp"
MCP_TMP = TMP / "mcp"                 # the server's own scratch: jobs, renders, backups, bpy scripts
JOBS = MCP_TMP / "jobs"
RENDERS = MCP_TMP / "renders"
BACKUPS = MCP_TMP / "backups"
BPY_SCRIPTS = MCP_TMP / "scripts"     # generic Blender scripts must live here

PHASE1_OUT = BUILD / "atlas" / "phase1_terrain"
QA_DIR = PHASE1_OUT / "qa"
QA_REPORT = QA_DIR / "phase1_terrain_qa_report.json"
CW_REPORT = QA_DIR / "phase1_codewalker_report.json"
ITER_LOG = QA_DIR / "phase1_compiler_iteration_log.json"
WATERFRONT_PLAN = QA_DIR / "phase1_waterfront_plan.json"
CACHE = BUILD / "cache" / "phase1_terrain"
MASTER = CACHE / "master"
QA_FIELDS = CACHE / "qa_fields.npz"

BUILD_SCRIPT = REPO / "pipeline" / "scripts" / "phase1_build_terrain.py"
REPORT_SCRIPT = REPO / "pipeline" / "scripts" / "phase1_report.py"
CW_DIR = BUILD / "tools" / "CodeWalker" / "CodeWalker"
CW_COMPILE = CW_DIR / "cw_compile.exe"
CW_PREVIEW = REPO / "qa_shots" / "cw_preview.py"
PROPDUMP = CW_DIR / "propdump.exe"     # CodeWalker-based archetype lister / model exporter (game archives)

# GTA V Enhanced install: READ-ONLY (writing there can break the game or trip BattlEye). Override: MAP_MCP_GTA_DIR.
GAME = Path(os.environ.get("MAP_MCP_GTA_DIR") or r"D:\Program Files (x86)\Epic Games\GTAVEnhanced")
GAME_INDEX = MCP_TMP / "game" / "archetypes.json"            # refreshed by game_index_refresh
GAME_INDEX_FALLBACK = BUILD / "prop_sheets" / "audit" / "archetypes.json"   # earlier propdump --list

MAX_JOBS = 2                          # AGENTS.md: max_workers = 2 on this 16 GB machine
MAX_WAIT_S = 300                      # longest a tool call blocks waiting for a job
KNOWN_FAILURE = ("tests/test_phase2_slot_compiler_and_enhanced.py::"
                 "test_high_pop_shared_txd_lods_occluders_2dfx_and_zero_deep_audit_defects")


def child_env() -> dict[str, str]:
    """Environment for every subprocess: TEMP/TMP on D:, repo importable, UTF-8 output, no .pyc on C:."""
    env = dict(os.environ)
    env.update({"TEMP": str(TMP), "TMP": str(TMP), "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1",
                "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": str(REPO), "PYTHONUNBUFFERED": "1"})
    return env


def ensure_dirs() -> None:
    for d in (MCP_TMP, JOBS, RENDERS, BACKUPS, BPY_SCRIPTS):
        d.mkdir(parents=True, exist_ok=True)
