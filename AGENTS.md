# AGENTS.md — Shared Rules for All AI Agents (Antigravity, Claude Code, Codex)

This repository is a **server-agnostic, multi-city 3D world compiler** (starting with `cities/nyc/`) built to output commercially clean, hot-swappable city maps for **FiveM (GTA V Enhanced Gen9 & Legacy Gen8)** today AND **Rockstar's Project ROME / GTA VI UGC ("SixM")** tomorrow.

## 1. Non-Negotiable Legal, Server-Agnostic & Clean-IP Rules
1. **100% Server-Agnostic (Zero Server Branding):** NEVER put any specific roleplay server name, domain, or server-specific branding into code, configs, docs, UI strings, signs, or textures. Every map built by this factory must be usable out-of-the-box by *any* FiveM or Project ROME server.
2. **Zero real-world brands, logos, trademarks, or trade dress:** Never put real corporate names, store chains, car brands, landmark trademarks (e.g., *Empire State Building, Yankee Stadium, MetLife, NYU, Columbia*), or municipal trademarks (*NYPD, FDNY*) into exported game strings, signs, or textures. Real geographic street/borough/neighborhood names (*Harlem, Fordham Rd, Flatbush*) are allowed; buildings, agencies, and housing developments MUST use invented lore-safe names.
2. **Zero non-commercial or redistribution-restricted code/assets:**
   - NEVER use `ls-removed` or `extra-map-tiles` (both are **PolyForm Noncommercial 1.0.0** and illegal on a Tebex-monetized server or commercial Project ROME experience).
   - NEVER embed raw **KitBash3D**, **Fab Standard License**, or student-licensed **Adobe Substance** assets in distributed map files.
   - Allowed in `master_ir/` (Layer 2): Open public/ODbL GIS data (with attribution), procedural geometry, CC0 PBR textures (AmbientCG, PolyHaven), `DeepBump` maps, and commercial-tier generated street props.
3. **Keep GTA V vanilla references strictly in Layer 3 (`targets/fivem_gtav/`):**
   - Never bake GTA V textures or meshes into `master_ir/`. Use abstract prop sockets in Layer 2 (e.g., `"socket": "streetlight_double_ny"`) mapped per engine in `targets/fivem_gtav/prop_map.json` vs. `targets/project_rome/prop_map.json`.

## 2. Three-Layer Modular Architecture (Hot-Swappable Districts & Multi-Engine)
- **Layer 1 (`config/` & `src/gis/`):** Declarative district manifests (`config/districts.json`), NYC MapPLUTO + LION + CityGML slicing, borough-aligned street grids, road slope clamping (`<= 15%`), and content-hashed per-tile caching so adding, removing, or editing any neighborhood only rebuilds changed `140 m` blocks.
- **Layer 2 (`D:\nyc-map-build\master_ir\` & `src/master_ir/`):** Engine-agnostic `glTF 2.0 (.glb)` / `OpenUSD` block meshes + PBR metallic-roughness textures + semantic JSON graphs (collision surface tags, road/lane splines, door portals, prop sockets). Any single district or cluster of blocks must be exportable standalone (for modular Project ROME game modes) or stitched into the full city.
- **Layer 3 (`targets/fivem_gtav/` & `targets/project_rome/`):**
  - `targets/fivem_gtav/`: Compiles `master_ir/` into `.ydr`, `.ybn`, BC7 `.ytd`, Sollumz `.ymap` (`HD -> LOD -> SLOD`), `ragekit` `.ynd`/`.ynv`/`.gxt2`, `water.xml`, and our clean from-scratch Los Santos IPL hider (`ls_hider`).
  - `targets/project_rome/`: Reserved target adapter for GTA VI / Project ROME UGC import.

## 3. Hardware & Worktree Safety Rules (16 GB System RAM + 31 GB Free on C:)
- **Storage:** NEVER write large downloads, `.venv`, or binary build outputs to `C:\`. All heavy data, caches, and builds live under `D:\nyc-map-build\`.
- **Memory (16 GB RAM):** Cap local parallel heavy workers (`blender -b`, `cjio`, `ragekit`) at `max_workers = 2`. Process 1 tile (or up to a 3x3 tile batch) per Blender subprocess and exit cleanly so RAM resets.
- **Worktree Isolation:**
  - `C:\Users\Joshua\nyc-map` (`main`): Lead orchestrator integration & verification only.
  - `D:\nyc-map-build\worktrees\wt-claude` (`agent/claude-gis`): GIS, PLUTO/LION, layout & road geometry (`src/gis/`).
  - `D:\nyc-map-build\worktrees\wt-codex` (`agent/codex-fivem`): FiveM Lua resources, `ls_hider`, postals, `.gxt2`, water (`targets/fivem_gtav/resources/`).
  - `D:\nyc-map-build\worktrees\wt-agy` (`agent/agy-exporter`): Master IR (`glTF`/Blender) & RAGE binary compilers (`src/master_ir/`, `targets/fivem_gtav/compiler/`).
- **Verification Requirement:** Every change must pass `pytest` using `D:\nyc-map-build\.venv\Scripts\python.exe -B -m pytest` before merge.

## 4. Shared Project Skills
- **MANDATORY change verification gate:** Every change that can alter the built map (`src/gis/`, `src/master_ir/`, `src/arch/`, `targets/fivem_gtav/compiler/`, `prop_map.json`, `pipeline/scripts/`, `refs/mlo_ground_truth/`, the QA shot list) MUST go through [`skills/map-change-verify/SKILL.md`](skills/map-change-verify/SKILL.md) before it is reported done or merged:
  - rebuild the slot;
  - run `pytest`;
  - render it through CodeWalker with `qa_shots/cw_preview.py --check`;
  - open and inspect every shot and diff sheet yourself;
  - confirm the intended change is visible and correct;
  - hunt for and fix further defects;
  - prove no regression against the accepted baseline (every CHANGED region explained);
  - only then run `--accept`.

  "Tests pass" or "it built" is not verification. Never edit generated output or baselines to pass the gate. The skill is installed globally for Claude Code (`~/.claude/skills/`) and Antigravity (`~/.gemini/config/skills.json`).
- **Map visual QA & repair:** Read and follow [`skills/map-qa/SKILL.md`](skills/map-qa/SKILL.md) whenever reviewing FiveM map fidelity, inspecting cluster captures, diagnosing terrain/water/road/park/prop defects, or making map-fix changes. It is the shared workflow for Antigravity, Gemini, Codex, and Claude.
