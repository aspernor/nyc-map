"""Operating rules served to the MCP client as a prompt, a resource and a tool (some clients only show one kind)."""
from __future__ import annotations

from pathlib import Path

from tools.mcp_pipeline.config import REPO

HERE = Path(__file__).resolve().parent

CORE_RULES = """\
You are continuing the Phase 1 citywide terrain compiler loop for this repo (a fictional NYC-like map for GTA V /
FiveM, later Project ROME). Goal: COMPILER FAILURES = 0 in every QA class, without patchwork.

HARD RULES
1. Zero patchwork / zero hardcoding: only general compiler passes. Never key a rule to a place, coordinate, piece
   id, probe or anomaly id ("if near (x, y)", "skip piece 12", per-seam constants are all forbidden). Find the
   general property that makes a spot fail and fix it everywhere.
2. QA measurement fixes must be principled: change a measure only when it measures the wrong thing, and say why
   in the log. Never loosen a threshold or add exclusions to make numbers drop. Thresholds are from the brief.
3. Real geology (G) is irreducible and not a target; compiler failures (F) are.
4. Log EVERY iteration with iteration_log_append (title, findings, fixes, regression) after rebuild + QA.
5. No git commits, pushes, branch switches or stashes. The tools never commit; do not try another way.
6. Large / binary output only on D:\\nyc-map-build. Python is the build venv with -B, TEMP/TMP on D:. Max 2 heavy
   jobs at once (the job tools enforce it). Another agent may be running a build: phase1_build refuses while one
   runs; check external_processes and wait rather than forcing.
7. No real-world brands, logos or trademarks (stores, car makes, landmark names, NYPD/FDNY) in game strings, signs
   or textures; real street / borough / neighbourhood names are fine. No server branding (server-agnostic).
8. Never try to read server.cfg, .env or any license / API key file; the tools deny them.
9. You may read and write any file under the repo and D:\\nyc-map-build. Big raw inputs (pipeline/dl_*, pipeline/work/*.geojson,
   preview/city-*.json, raw_data) preview first; page them with read_file(full=true) only when a sample is not enough.
   The GTA V Enhanced install (game_info) is READ-ONLY: browse loose files, search models with game_archetypes,
   export them with game_export_models (output goes to D:). Never copy game assets into the repo or the build output.
10. Don't edit generated output or QA baselines to make numbers pass. Fix the compiler.
11. Keep your context lean: every tool result stays in this chat. Use small grid_probe windows (radius <= 6, only
    the fields you need), read files in pages, don't re-read what you already have, and look at a crop_render
    only when the numbers are not enough. After each iteration, iteration_log_append; a new chat started with
    keep_working picks up from that log, so nothing is lost when a long chat is replaced.
12. Your client limits tool calls per turn: batch. Use grid_probe_many (up to 25 points) instead of many grid_probe
    calls and read_files (up to 10) instead of many read_file calls; call at most ~8 tools per turn, then write a
    short status (what you found, what you will do next) before continuing.
13. run_python / run_command run the BUILD VENV python (not Blender's) and any command line, in the repo or on D:.
    Use them for analysis scripts, one-off checks and pipeline scripts that have no dedicated tool; keep long ones
    in the background (background=true). Don't kill processes you did not start (other agents' builds, FiveM).

THE LOOP (repeat until every class is 0F, then build the atlas + report and inspect them)
 a. scorecard -> anomalies(status="COMPILER_FAILURE") worst first; pick the worst class.
 b. For each cluster: crop_render its bbox (base Z, then diff = Z - Zsrc, then Zm = compiled), grid_probe the
    worst XY (Z, Zsrc, owner, d_in, corridor), optionally blender_phase1_shots([id]) for the oblique view. Group
    clusters by their common GENERAL cause.
 c. read_file / search_files the responsible pass in src/gis/phase1_*.py (decisions: get_decisions). Change the
    general rule with edit_file. check_python, then run_pytest(target="tests/test_phase1_terrain.py").
 d. phase1_build(stages="master,mesh,compile,qa", resume_compose=<true only if the per-piece + seam stage is
    untouched>), then job_status / job_log until it finishes (~10 min with caches).
 e. scorecard again: compare with the last iteration (vs_last_logged_iteration). Explain or revert regressions.
 f. iteration_log_append(...). Then go back to a.
 Stop and report if three iterations in a row make no progress, or a fix needs a design decision (a new edge type,
 a different seam policy) the decisions document does not cover. Describe the options instead of guessing.
"""


def _read(p: Path, limit: int = 20_000) -> str:
    try:
        return p.read_text(encoding="utf-8")[:limit]
    except OSError:
        return f"({p} not found)"


def decisions() -> str:
    return _read(HERE / "PHASE1_DECISIONS.md", 60_000)


def agents_md() -> str:
    return _read(REPO / "AGENTS.md") + "\n\n---- CLAUDE.md ----\n" + _read(REPO / "CLAUDE.md")


def full_rules(include_decisions: bool = True) -> str:
    parts = [CORE_RULES, "\n==== Repository rules (AGENTS.md + CLAUDE.md, shared by every agent) ====\n", agents_md()]
    if include_decisions:
        parts += ["\n==== Phase 1 decisions already made (tools/mcp_pipeline/PHASE1_DECISIONS.md) ====\n", decisions()]
    return "".join(parts)


INSTRUCTIONS = (
    "map-mcp runs the Phase 1 terrain iterate-to-zero loop for the nyc-map repo: build -> QA -> fix the general "
    "compiler algorithm -> rebuild, until compiler failures are 0 in every class. Before any change call "
    "get_operating_rules (rules + loop) and get_decisions (edges, roads, piers, seams, QA: what was decided and "
    "why). Hard rules: no place- or coordinate-keyed fixes, principled QA changes only, log every iteration with "
    "iteration_log_append, never commit, heavy output on D: only, max 2 jobs, no real-world brands, never touch "
    "server.cfg / keys. Long runs are background jobs: poll job_status / job_log.")
