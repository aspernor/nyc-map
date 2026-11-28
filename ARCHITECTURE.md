# Modular NYC Map Architecture (FiveM V1 + Project ROME / GTA VI Ready)

## 1. Why This Architecture Exists
1. **Hot-Swappable Map Editing:** Any district, island, NYCHA housing project, landmark, bridge, or RP spot can be added, removed, or moved in [config/districts.json](file:///C:/Users/Joshua/nyc-map/config/districts.json) without breaking the rest of the city. Content-hashed per-tile caching (`D:\nyc-map-build\tile_cache\`) ensures changing 3 blocks in Harlem only recompiles those 3 blocks—not all 1,260 blocks.
2. **Core V1 Fast Launch + Seamless Expansions:** `v1_launch: true` compiles **Manhattan, The Bronx, Brooklyn, and Western Queens** first for fast launch, while **New Jersey Estates & Meadowlands (`expansion_1_jersey`)**, **Coney Island / Rockaways / Staten Island (`expansion_2_beaches`)**, and **Upstate Bear Mountain (`expansion_3_upstate`)** compile from the exact same pipeline as drop-in expansion packs.
3. **Project ROME / GTA VI UGC ("SixM") Monetization Ready:**
   - Rather than baking geometry directly into GTA V `.ydr`/`.ybn` binaries, the pipeline compiles every block into an **Engine-Agnostic Clean-IP Master Scene (`Layer 2`)** using standard **`glTF 2.0 (.glb)` / `OpenUSD`** + PBR metallic-roughness textures + semantic JSON graphs.
   - **Zero Rockstar GTA V assets, zero real-world brands, zero server-specific branding, and zero non-commercial code** enter `Layer 2`. Vanilla GTA V prop names are mapped only at the very last step inside [targets/fivem_gtav/prop_map.json](file:///C:/Users/Joshua/nyc-map/targets/fivem_gtav/prop_map.json), so every city and district can be licensed to any **FiveM** server or published as standalone monetizable maps/modes in **Project ROME** ([targets/project_rome/prop_map.json](file:///C:/Users/Joshua/nyc-map/targets/project_rome/prop_map.json)). See [PLAYBOOK_NEW_CITY.md](file:///C:/Users/Joshua/nyc-map/PLAYBOOK_NEW_CITY.md) for spinning up additional cities.

---

## 2. Three-Layer Pipeline

```text
[Layer 1: Config & GIS Slicer]  (src/gis/ + config/districts.json)
  Inputs:  NYC MapPLUTO + LION + NYC 3D Building Model (CityGML LoD2) + Census Water + USGS 3DEP
  Fixes:   Borough-aligned street angles, wide avenues vs. 1-way cross streets,
           0.5x Z elevation + <=15% road grade clamp, deduplicated bridges, real land-use tags
  Output:  Normalized per-tile JSON specs (D:\nyc-map-build\tile_cache\<tile_id>_<hash>.json)
       |
       v
[Layer 2: Clean-IP Master IR]   (src/master_ir/ -> D:\nyc-map-build\master_ir\)
  Format:  glTF 2.0 (.glb) / OpenUSD meshes (HD / LOD / SLOD) + CC0/procedural PBR textures
           + semantic JSON (collision material IDs, road/lane splines, MLO lot pads, prop sockets)
  Rule:    100% commercially owned / clean IP — ready for UEFN / Roblox / Project ROME / FiveM
       |
       +---------------------------------------+---------------------------------------+
       |                                                                               |
       v                                                                               v
[Layer 3A: FiveM / GTA V Target]                                        [Layer 3B: Project ROME / GTA VI Target]
(targets/fivem_gtav/)                                                   (targets/project_rome/)
  - Sollumz / szio -> .ydr, .ybn, auto-partitioned .ymap                  - Direct glTF / USD + PBR import
  - ragekit (rk)   -> BC7 .ytd, .ynd GPS, .ynv navmesh, .gxt2 names       - Standalone district export mode
  - ls_hider       -> Custom clean-room Los Santos IPL toggler              (e.g., Harlem, Midtown, Coney Island,
  - FxMapGenerator -> Native pause-map & minimap tiles                       Palisades Estates as separate UGC maps)
```

---

## 3. Multi-Agent Worktree Layout (`D:\nyc-map-build`)

| Path | Git Branch | Owner | Responsibility |
|---|---|---|---|
| `C:\Users\Joshua\nyc-map` | `main` | **Antigravity (Lead)** | Architecture, test gates, reviewing diffs & merging |
| `D:\nyc-map-build\worktrees\wt-claude` | `agent/claude-gis` | **Claude Code (`claude.cmd`)** | `src/gis/`: PLUTO/LION join, borough grids, slopes, bridges |
| `D:\nyc-map-build\worktrees\wt-codex` | `agent/codex-fivem` | **Codex (`codex.cmd` / `--profile azure`)** | `targets/fivem_gtav/resources/`: `ls_hider`, postals, water, `.gxt2` |
| `D:\nyc-map-build\worktrees\wt-agy` | `agent/agy-exporter` | **Antigravity Subagents (`Hydrogen`/`Neon`/`Carbon`)** | `src/master_ir/` & `targets/fivem_gtav/compiler/`: `.glb` + Sollumz/`ragekit` |
