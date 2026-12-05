---
name: map-qa
description: Review and improve this project's FiveM city map using repeatable live captures, offline geometry audits, and source-level fixes. Use for visual QA, map fidelity defects, terrain/water/road/park issues, or cluster repair work.
---

# Map visual QA

Use this skill to make the playable FiveM map progressively match its supported
geographic source data. The FiveM render is the acceptance surface; the
browser/GLB inspector is a fast diagnostic aid, not a replacement for it.

## Non-negotiable boundaries

- Read `AGENTS.md` before doing map work. Preserve its clean-IP, Layer 1/2/3,
  worktree, storage, and test requirements.
- Diagnose and repair the declarative GIS/Master-IR/target source. Do not hand
  edit generated `.ydr`, `.ybn`, `.ymap`, `.glb`, screenshots, or other build
  output to hide a defect.
- Do not infer a real-world feature that has no licensed/open source basis.
  Record it as a missing-data decision instead.
- A live capture moves the active FiveM QA camera. First generate a capture
  plan; use `--capture` only when the user has authorized it and FiveM is
  connected. Never start a second capture run while another is active.

## Review loop

For slot builds (`builds/fivem_wave1/[slots]/...`), every fix also has to pass the
mandatory gate in `skills/map-change-verify/SKILL.md`. That gate renders headless
through CodeWalker (`qa_shots/cw_preview.py --check`), with no game and no reconnect,
and diffs against the accepted baseline. Use the steps below for cluster and
full-city capture work.

1. Establish scope: a cluster, tile, defect class, or full-city regression.
   Inspect existing results before capturing again:

   - `D:\nyc-map-build\qa\fivem_capture_suite\index.html`
   - `D:\nyc-map-build\qa\fivem_capture_suite\capture_plan.json`
   - `D:\nyc-map-build\qa\geometry_audit.json`
   - `D:\nyc-map-build\qa\compiled_collision_audit.json`

2. Use fixed FiveM camera coverage. Plan-only is safe and regenerates the
   review index:

   ```powershell
   D:\nyc-map-build\.venv\Scripts\python.exe -B -m targets.fivem_gtav.qa_capture_suite --profile survey
   ```

   `survey` is five orientation shots per cluster plus a nadir image for every
   tile. `full` adds two tile obliques for facades, windows, grade changes, and
   props. The suite resumes completed files automatically. Keep FiveM open and
   connected during capture; tabbing out is fine, but do not minimize it, lock
   Windows, or allow sleep.

3. Inspect the actual FiveM images, not only mesh bounds. Classify each finding
   with a tile/cluster ID, visible evidence, severity, and likely source layer:

   - **Blocker:** missing water/land, collision or spawn failure, major void,
     severe terrain discontinuity, geometry covering a road.
   - **High:** invalid road/sidewalk/path connectivity, isolated traffic signal
     or street furniture, visibly wrong bridge/elevated structure, overlapping
     buildings, asphalt replacing a park or lot.
   - **Medium:** wrong facade/height/window/roof treatment, minor grading or
     placement issue.
   - **Low:** localized material/detail polish.

4. Trace the defect before editing. Typical ownership:

   - Water, terrain continuity, roads, parks, paths, and land use: `src/gis/`.
   - Mesh construction and source semantic geometry: `src/master_ir/`.
   - FiveM mapping, collisions, and abstract socket-to-prop mapping:
     `targets/fivem_gtav/`.

   Treat generic tile-wide street furniture, fallback asphalt, disconnected
   feature overlays, and prism infrastructure as compiler defects; do not
   “fix” them by moving random final prop placements.

5. Make the smallest source-level repair that addresses the class of defect.
   Rebuild only affected tiles/clusters where the existing compiler supports
   content-hashed rebuilds. Retain a before/after capture pair and update the
   defect record with the repaired source and verification result.

6. Verify proportionally after every change:

   ```powershell
   D:\nyc-map-build\.venv\Scripts\python.exe -B -m pytest
   D:\nyc-map-build\.venv\Scripts\python.exe -B -m src.gis.geometry_audit --out D:\nyc-map-build\qa\geometry_audit.json
   D:\nyc-map-build\.venv\Scripts\python.exe -B -m targets.fivem_gtav.compiler.compiled_collision_audit --out D:\nyc-map-build\qa\compiled_collision_audit.json --fail-on-error
   ```

   Recapture the changed scope only when the appropriate capture command or
   plan filter is available; otherwise use the resumable suite after explicit
   authorization. Never claim visual success without inspecting the resulting
   FiveM image.

## Useful tooling

- `targets.fivem_gtav.qa_capture_suite`: deterministic FiveM camera plan,
  live HUD-free screenshot capture, and static review index.
- `targets.fivem_gtav.qa_remote_cli`: single live FiveM command/capture probe.
- `src.gis.master_ir_inspector`: current Master-IR GLB diagnostic viewer. It
  deliberately represents target-only props as neutral markers and does not
  replace FiveM rendering.
- `src.gis.geometry_audit` and `src.gis.geometry_atlas`: source geometry and
  overlap diagnostics.
- `targets.fivem_gtav.compiler.compiled_collision_audit`: offline check that
  compiled collision follows the actual Master-IR tile world positions.

## Completion standard

A cluster is not “done” because it compiles. It is ready only when its current
FiveM captures have no unaccepted blocker/high defect, its source-level audits
pass or have documented intentional exceptions, and its changed files pass the
required test suite.
