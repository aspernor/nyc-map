---
name: map-change-verify
description: MANDATORY verification gate for every change that can alter the built NYC map (GIS/land cover, Master IR, Studio ingest, RAGE compilers, prop_map, refs/site data, build scripts). Rebuild the slot, render it headless through CodeWalker (qa_shots/cw_preview.py --check), inspect every shot and diff, confirm the change worked, hunt for and fix further defects, and prove there is no regression before reporting done. Use before saying any map change is finished, for "verify", "check for regressions", "QA the build", or when another agent hands over map work.
---

# Map change verification gate

No map change is "done" because the code compiles or the tests pass. It is done
when the rebuilt slot has been rendered, every shot looked at, the intended change
seen, new defects hunted for and fixed, and the render compared against the last
accepted baseline. This works without the game, without a reconnect and without
desktop control, so there is no reason to skip it.

Shared by Claude Code, Antigravity, Gemini and Codex. Read `AGENTS.md` first: its
clean-IP, layer, storage (`D:\nyc-map-build`), `max_workers = 2` and test rules
still apply. Python is always `D:\nyc-map-build\.venv\Scripts\python.exe -B`.

## When it applies

Any edit under `src/gis/`, `src/master_ir/`, `src/arch/`, `targets/fivem_gtav/compiler/`,
`targets/fivem_gtav/prop_map.json`, `pipeline/scripts/`, `refs/mlo_ground_truth/<slot>/`,
the QA cam shot list, or anything else that ends up in
`builds/fivem_wave1/[slots]/nyc_slot_<slot>*`/`[base]/nyc_shared_pbr`.
Lua-only resource changes (atmosphere, QA tools) skip steps 2-6 but still need tests.

Slot: `bx_rpt` only, unless the user has approved in-game QA and asked for more
slots. Never rebuild all 18 on your own.

## The loop

1. **Baseline first.** Before editing, run the gate on the current build:
   `python qa_shots/cw_preview.py --slot bx_rpt --check`.
   - "no baseline yet": inspect all shots (step 5), then `--check --accept`.
   - Any CHANGED before you touched anything: the build already differs from the
     accepted state (another agent or an unreviewed rebuild). Find out why first.
2. **Change the source, never generated output.** Do not hand-edit `.ydr/.ybn/.ymap/
   .ytd/.glb`, screenshots or baselines to make a check pass.
3. **Rebuild the slot** (logs to `D:\nyc-map-build\phase4prep\`, set `TEMP`/`TMP` to
   `D:\nyc-map-build\tmp`):
   - site data or ingest inputs changed:
     `pipeline/scripts/fetch_slot_site_data.py --slot bx_rpt`, then
     `pipeline/scripts/ingest_studio_exports.py --slot bx_rpt`
   - always: `pipeline/scripts/rebuild_wave1_mlos.py --slot bx_rpt --skip-refs`
   A non-zero exit or a failed deep-audit gate in the log is a failure: fix it, do not
   continue.
4. **Tests:** `python -m pytest` (whole suite). Compare against the known
   pre-existing failures (today:
   `test_phase2_slot_compiler_and_enhanced.py::test_high_pop_shared_txd_lods_occluders_2dfx_and_zero_deep_audit_defects`).
   Any other failure is yours.
5. **Render and diff:** `python qa_shots/cw_preview.py --slot bx_rpt --check`.
   - Exit 2 = hard failure (load errors, textures CodeWalker cannot resolve,
     shots still streaming, a baseline shot vanished). Fix and repeat.
   - Report: `qa_shots/codewalker/check.json`. Per shot: `same`, `CHANGED` (pixel
     count + bbox), `NEW`. Renders are deterministic (0 px between identical
     builds), so every CHANGED pixel is caused by the build.
   - Materials diff: textures added or removed, shader counts.
6. **Look at the pictures. This step is the point of the gate.** Open (view the
   image file) every diff sheet in `qa_shots/codewalker/diff/` (BASELINE | CURRENT |
   magenta changed pixels) and every current shot in `qa_shots/codewalker/p4|p5/`,
   including the "same" ones.
   - **Intended change:** is it visible and correct where expected? If the QA shots
     don't cover the changed area, render targeted views with
     `--cam x,y,z --look x,y,z --fov 50 --name <what>` (world coords from
     `refs/mlo_ground_truth/<slot>/site_gis/*` or the placements), close and from
     two angles.
   - **Unintended change:** every CHANGED region must be explained by the edit. If it
     isn't, it's a regression: fix it.
   - **Defect hunt** (in all shots, not only the changed ones):
     - untextured or flat cream/white surfaces (missing or unresolved textures);
     - stretched, tiny or rotated UVs;
     - z-fighting or flicker strips; seams and cracks showing sky through walls;
     - floating or sunken props, fences, trees or grass;
     - props facing the wrong way, or fence panels crossing sidewalks, roads or
       doors;
     - duplicated or overlapping objects; grass in roads, on roofs or indoors;
     - see-through or missing walls, a missing doorway or interior visible behind
       the walk-in entrance;
     - holes in the ground or the void showing; water in the wrong place;
     - real-world brands or server names in new signage (AGENTS.md).
7. **Fix and repeat 3-6** until there are no hard failures, every CHANGED region is
   intended and correct, the defect hunt finds nothing new, and pytest has no new
   failures. Fix defects you find even when they predate your change. If one is out
   of scope or needs a user decision, list it explicitly; never silently leave it.
8. **Accept:** `python qa_shots/cw_preview.py --slot bx_rpt --check --accept`. This
   promotes the render to the baseline (`D:\nyc-map-build\qa\cw_baseline\<slot>\`,
   with the git HEAD in `meta.json`). Only accept what you have inspected.
9. **Report to the user:**
   - what changed;
   - the diff sheets and targeted shots (send the images);
   - the defects found and fixed;
   - anything left open, and why;
   - test counts.

   Then offer the in-game sign-off: `qa_shots/dev_reload.py --slot bx_rpt` deploys.
   Ask the user for ONE manual reconnect, since the Enhanced client has no
   streamed-asset hot reload. Then run
   `qa_shots/dev_reload.py --slot bx_rpt --no-mirror --no-reload --shots all` and
   compare those shots with the CodeWalker ones.

## What CodeWalker can and cannot prove

It matches the game for:
- geometry and placements;
- every texture (BC7 510 px textures are padded to 512 at load, byte-identical);
- MLO room contents, grass batches, fences, road markings and water quads (from
  `city_world_loader/data/water.xml`).

Vanilla GTA world is off, as in game (`--vanilla` to include it). Weather defaults to
EXTRASUNNY and drawable lights are off by day, as the game fades them.

It cannot verify the following, which still need the in-game pass:
- `nycaura` / timecycle grading, reflections and real water shading;
- LOD and grass draw-distance switching around the player;
- collisions (`.ybn`), navmesh and walk-in portal traversal (the `dev_reload` walk-in
  probe);
- script-spawned props and Lua behaviour.

The sky is a more saturated blue than in game, and the water is flat cyan.

## Tooling reference

- `qa_shots/cw_preview.py`: driver.
  - Options: `--shots all|p4|p5`, `--cam/--look/--fov/--name`, `--dump`
    (writes `materials.json`: every shader, texture parameter and where it resolves),
    `--check`, `--accept`, `--hour`, `--weather`, `--lights`, `--vanilla`, `--stop`.
  - It starts a background renderer server (about 20-60 s once), then takes about
    2 s per shot. Run `--stop` when finished to free RAM.
- The shot list is `qa_resources/nyc_p4_qa_cam/client.lua` (`SHOTS` and `SHOTS_P5`).
  If you add a permanent QA shot there, it appears as NEW: inspect it and accept.
- Renderer: `D:\nyc-map-build\tools\cwshot\cwshot.cs` (C# 5).
  - Built by `build.cmd` with the .NET Framework csc into
    `D:\nyc-map-build\tools\CodeWalker\CodeWalker\cwshot.exe`.
  - Run `cw_preview.py --stop` before rebuilding it, because the exe is locked
    while the server runs.
  - Gate logic tests: `tests/test_cw_preview_check.py`.
