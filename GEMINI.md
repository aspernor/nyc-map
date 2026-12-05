# GEMINI.md

Read and follow `AGENTS.md`. It holds the shared rules for every agent working in this repo.

## "Keep working on the map" = the Phase 1 terrain loop, through the `map-mcp` server

When the user says *keep working on the map (until it's perfect)*, *@map-mcp …*, or *continue the terrain
loop*, use the **map-mcp** MCP tools, not the shell:

1. Call `get_operating_rules` and `get_decisions`, then `scorecard`.
2. Work the loop: `anomalies` (COMPILER_FAILURE, worst first), then `crop_render` / `grid_probe` /
   `blender_phase1_shots`, then fix the **general** rule in `src/gis/phase1_*.py` (`edit_file`), then
   `check_python` + `run_pytest`, then `phase1_build`, then poll with `job_status` / `job_log`, then
   `scorecard`, then `iteration_log_append`.
3. Repeat until every QA class has 0 compiler failures. Then run `phase1_atlas` + `phase1_report` and inspect the
   maps.

Hard rules:

- No fix keyed to a place, coordinate, piece or anomaly id.
- Change QA measures only for a stated principled reason.
- Log every iteration.
- No git commits or pushes.
- Heavy output goes on `D:\nyc-map-build` only, with at most 2 jobs at once.
- The GTA V Enhanced install is read-only: search game models with `game_archetypes`, export them with `game_export_models` (output on D:).
- No real-world brands in game content.
- Never read `server.cfg`, `.env` or key files.

The design record (edges, roads, piers, seams, QA) is `tools/mcp_pipeline/PHASE1_DECISIONS.md`. Setup is in
`tools/mcp_pipeline/README.md`.
