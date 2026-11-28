# Server-Agnostic Compressed New York Map for FiveM & Project ROME — Handoff

Written by Claude (Opus 5.5, in Claude Code) on 2026-11-28 for an outside review. This file is the
whole context of the project so far. Everything here is a plan and a browser preview. No GTA V or
FiveM files exist yet.

## 1. The goal

- **Target Use:** Any serious-RP FiveM or Project ROME server focused on New York street and
  civilian culture, 250 to 500 players at once (100% server-agnostic, no baked server branding).
- **Map:** a custom New York built from scratch at roughly GTA IV Liberty City scale (not a copy of
  Liberty City), made by the owner plus AI. There are no artists, though bought assets are fine.
- **Must stay inside the FiveM, Cfx.re and Rockstar terms:** no real brands, logos or trademarks
  in game, no assets taken from other games, and Tebex as the only payment platform (section 9).

### What the server needs from the map (owner's direction)
- Serious RP, not NoPixel-style. No bank heists: robberies are against players and crews (the rules
  set a 4-hour robbery cooldown). The roleplay is mostly made by the players.
- The server's four pillars: **run a business, join a crew and hold a block, wear the badge
  (police, EMS, city jobs), own your place**, all in "the city that never sleeps".
- Lots for civilians to do: jobs, shops, events, tourism, school and college RP.
- About **10 housing projects per borough**, informed by the 2020–2026 New York drill scene. No
  projects on Staten Island, which is for civilian life and events.
- **Few precincts and hospitals** (3 each), **no fire department**, **no player bus drivers**.
- 911 calls must include a location, so street names and postal codes are required (not built yet).
- Safe zones named in the server rules: police stations, hospitals, City Hall and courthouses,
  the DMV, banks, car dealers, the airport, the Manhattan Mall, tow and impound lots, movie
  theaters, the bowling alley, the country club, parking garages, plus clothing and tattoo shops.
- New Jersey only for rich people's houses, civilian spots and events (done in version 6).

## 2. What exists now

A **3D browser preview** (`preview/index.html` plus six JSON files) built by a **Python pipeline**
(`pipeline/scripts`) from real open data. It is a planning tool: block layout, every building
footprint and height, streets, parks, shorelines, elevation, bridges, expressways and about 230
marked RP spots. To view it, run `python -m http.server 8000 --directory preview` and open
http://localhost:8000 (three.js r147 loads from jsDelivr, so the page needs internet).
The page has search, camera views, info cards, and switchable layers for storefronts, property
types and crew blocks.

### Version 6 numbers (from `preview/city-base.json` meta and the layer step)
| Item | Value |
|---|---|
| City extent in game | 8.4 × 9.0 km (upstate open country adds a region to the north, about 8 × 11 km overall) |
| City land in game | 22.3 km² (covers about 277 km² of the real city) |
| Upstate open country | about 5.3 km² of real terrain |
| City blocks | 1,260 (140 m apart) |
| Real buildings | 16,650, plus 29 hand-placed landmarks (27 towers and arenas, plus a stadium and a concert arena) |
| Towers over 100 m / 200 m | 46 / 22 |
| Housing projects | 40 (10 each in the Bronx, Manhattan, Brooklyn and Queens; Queens includes the Rockaways) |
| Marked RP spots | 230 (16 categories) |
| Elevated expressways | 16.7 km |
| Elevated subway | 17.6 km, plus 14 stations used as fast-travel points |
| Storefront slots | 663 |
| Homes by type | 11,140 row houses, 1,885 apartment buildings, 1,875 houses with yards, 75 estate mansions, 223 project towers |
| Crew-holdable blocks | 805 |
| Highest city ground | 111 m (upstate reaches Bear Mountain's real height of roughly 390–400 m) |

### What the map covers
Manhattan, the Bronx, Brooklyn (out to Crown Heights, Flatbush, Brownsville, East New York and
Canarsie) and western Queens, plus:
- **Islands, each a separate scaled piece:** Coney Island with Brighton Beach, the Rockaways,
  Staten Island's north shore, and City Island (moved beside Hunts Point).
- **Upstate open country** (Bear Mountain and Harriman's east side), joined to the Bronx by a parkway.
- **New Jersey, trimmed:**
  - The Hudson waterfront strip: Liberty State Park, Exchange Place, Hoboken, Weehawken,
    Port Imperial, Edgewater and Fort Lee.
  - A cliff-top estate district sampled from Alpine, Englewood Cliffs and Saddle River.
  - A stadium and concert arena with parking lots where Union City was.
- **Special RP features:**
  - A LaGuardia runway (1.1 km) on a pad.
  - Rikers Island as a walled prison island.
  - A Times Square plaza with no buildings, kept light for crowds.
  - The Holland, Lincoln, Battery and Midtown tunnels (drawn as markers only).
  - Ferries to Staten Island, Governors Island and Weehawken.

## 3. How the compression works (the core method)

- **Coordinates:** local metres, x east and y north, origin at Midtown (40.755, -73.975). The
  game world is the real world **scaled by 0.25** about that origin. See `scripts/common.py`.
- **Grid:** blocks 140 m apart on a grid tilted 29°, like Manhattan's. Each block is a **1:1
  copy of a 120 m real-world window** taken from the matching real spot, so buildings stay real
  size and only distances shrink. The 20 m gaps between windows become the "seam" streets.
- **Whole-building rule:**
  - Keep a building if at least 90% of it is inside the window, or at least 50% and 150 m²,
    or at least 400 m².
  - Big buildings get trimmed flat at the street edge.
  - Drop pieces under 40 m².
- **Warp zones:** Midtown and the Financial District use half the compression (local scale 0.5,
  blended back to 0.25), so the dense cores show more blocks (`layout_v2.warp`).
- **Islands:** an affine transform, `real = real_c + (game - anchor) / s`. The scales are
  Coney Island 0.30, Staten Island 0.25, City Island 0.50 and the Rockaways 0.22. Each is
  placed so open water surrounds it, with designed bridges.
- **Upstate:** the real box (41.255, -74.045) to (41.335, -73.955) at scale 0.28, docked north of
  the Bronx through a parkway corridor.
- **Elevation:** USGS-based terrain tiles (AWS terrarium, z12) sampled at each point's real
  location. The city uses a 20 m grid with light smoothing, and plazas and pads are flattened.
  Heights are true but distances are shrunk, so **slopes are about 4× steeper than real**
  (about 3.5× upstate).
- **New Jersey estates:** those 21 blocks take their 120 m windows from the best-scoring real
  mansion windows in Alpine, Englewood Cliffs and Saddle River (large detached houses, no
  commercial buildings). The ground height still comes from Fort Lee's cliff top.

## 4. The pipeline (Python 3, shapely 2.x, pyshp, pillow)

Raw downloads are included (`pipeline/dl_*`), so nothing needs re-downloading. Run from `pipeline/`.
The full chain from the version 4 layout onward is in `run_pipeline.ps1` / `run_pipeline.sh`.
The build step takes about 10 minutes.

| Step | Script | Reads | Writes |
|---|---|---|---|
| Downloads (done) | `fetch*.py`, `landmarks_fetch.py` | Overpass API (OpenStreetMap) | `dl_osm/*`, `work/landmarks.json` |
| Base layout | `layout.py` | Census county outlines and TIGER water (`dl_census`, `dl_water`) | `work/tiles.json`, `land_game.geojson`, `land_real.geojson`, `region_game.geojson` |
| Warp zones | `layout_v2.py` (also a module: `warp`, `rot_square`) | tiles.json | `tiles_v2.json` |
| East Brooklyn and 3 islands | `layout_v3.py` | v2 outputs | `tiles_v3.json`, `land_game_v3.geojson`, `designed.json` (bridges, islands) |
| Rockaways and upstate | `layout_v4.py`, then `country2.py` (re-docks upstate) | v3 outputs | `tiles_v4.json`, `land_game_v4.geojson`, `designed_v4.json`, `country.json` |
| New Jersey trim | `layout_v6.py` | v4 outputs, `dl_osm/v6*` | `tiles_v6.json`, `land_game_v6.geojson`, `designed_v6.json`, `nj_plan.png` |
| Project picks | `choose_projects.py` (with `build_drill_projects.py`, `pick_projects.py`), using NYC Open Data NYCHA boundaries (`dl_research`) | | `work/projects_chosen.json` |
| City build | `build_v6.py <out>` (generated from `build_v4.py` by `make_build_v6.py`; RP spots in `pois_v6.py`, which extends `pois_v4.py`) | v6 layout, `dl_osm` | `city-base.json`, `city-buildings.json`, `city-streets.json` |
| Landmarks | `landmarks_place.py <in> <out>` | `work/landmarks.json` | the same files, with landmark records added |
| Projects | `projects_place.py <in> <out>` | `projects_chosen.json`, `dl_osm/proj_b_*` | the same files, with project blocks added |
| Upstate | `country_build.py <out>` | `country.json`, `dl_osm/country_*`, `dl_terrain` | `city-country.json` |
| Ground heights | `city_terrain.py <dir>` | v6 layout, `dl_terrain` | `city-terrain.json` |
| Vision layers | `layers.py <dir>` | city files | `city-layers.json` |

Older versions (`build.py`, `build_v2.py`, `build_v3.py`, `build_v4.py`, `fetch_v2.py` and so
on) are kept because later steps import from them. `nj_look.py` and `nj_draw.py` are one-off
analysis scripts.

### Data formats (the preview reads these)
- `city-base.json`: an array of records with `k` = meta, land, pad, runway, plaza, prison, area
  (park, wood, cemetery, water, beach), seam, xway, ferry, el (elevated subway), tunnel, bridge,
  proj, lm, place, poi, site, lot. Coordinates are flat `[x, y, x, y, ...]` lists in game metres.
- `city-buildings.json`: `[height, type, x, y, ...]`. Types: 0 residential, 1 commercial,
  2 industrial, 3 civic, 4 untagged, 5 NYCHA project, 6 estate.
- `city-streets.json`: `[width, x, y, ...]`, streets inside blocks only.
- `city-terrain.json`: a 20 m height grid in decimetres, a land-cover index, and a run-length land mask.
- `city-country.json`: the upstate terrain grid, roads and buildings.
- `city-layers.json`: the property class per building, storefront slots, crew-block types and
  per-neighbourhood stats.

## 5. Known weaknesses (honest list)

1. **Nothing is in GTA format yet.** The riskiest work, turning this into models, collision,
   detail levels, streaming files, water and road-path files, hasn't started. This is the
   go/no-go point.
2. **Every borough uses Manhattan's 29° grid.** Brooklyn, Queens and the Bronx really run at
   other angles.
3. **The seam streets have no names, are all 20 m wide and aren't one-way.** Avenues and side
   streets look the same. There are no postal codes yet, though 911 calls need them.
4. **Streets inside each block are cut at the window edge** and don't always join the seam
   streets. Real street networks are broken into stubs.
5. **Expressways are raised 8 m with no ramps.** They can't be driven on or off yet.
6. **Slopes are about 4× steeper than real.** Some hills (Washington Heights, Staten Island,
   the Palisades) would be too steep for GTA cars and need easing by hand.
7. **The map edge is a rounded cut** of the real coastline. The trimmed New Jersey edge is a
   strip of woods.
8. **Big buildings trimmed at the street edge** can look sliced. Untagged OpenStreetMap
   buildings (most of New Jersey) default to 12 m tall.
9. **The housing project picks are only partly from drill research.** Only 7 of 40 have a
   published link to the 2020–2026 drill scene (Patterson, Melrose and Van Dyke clearly;
   Highbridge Gardens, Marcy, Queensbridge and Ravenswood loosely). The rest are the largest
   developments in the right neighbourhoods.
10. **The property, storefront and crew-block layers are rough rules of thumb** based on height,
    footprint and nearby streets.
11. **Several things are simplified:**
    - City Island is moved next to Hunts Point.
    - Stony Point and Lake Welch fall outside the upstate box.
    - Staten Island's second bridge was removed in version 6, because its landing in Bayonne
      was cut. The Narrows bridge to Brooklyn remains.
    - The stadium and arena are plain extruded outlines.
12. **The pipeline has technical debt:**
    - Versioned copies of scripts.
    - `layout_v4.py` imports `layout_v3.py`, which re-runs the v3 layout as a side effect.
    - `build_v6.py` is generated by patching `build_v4.py`.
    - There are no tests.
13. **Missing RP content:**
    - Door markers for interiors.
    - Foot-chase routes (rooftops, fire escapes, courtyards).
    - Crew hangouts, memorial walls and graffiti walls.
    - Block-party streets and parade routes.
    - Parking for each home.
    - Night lighting.
    - Places like car washes, check-cashing, pawn shops, bail bonds, clothing, sneaker and
      tattoo shops, a delivery hub, construction sites, a newsroom, law and real estate
      offices, and a police academy.
14. **No performance budget yet** (polygons and textures per block for 500 players), and no
    decision on whether the city replaces Los Santos or sits beside it.

## 6. Decisions still open
- Replace Los Santos or sit beside it. Either way, every job, shop, garage and door script needs new coordinates.
- Keep or shorten the LaGuardia runway.
- The performance budget per block.
- Optional New Jersey extras: a classic diner, a full-service gas station, Jersey club nights, a drag strip.
- Invented in-game names for projects, crews and services (the landmark names in the preview are placeholders).

## 7. Planned build phases (what is left)
1. Setup: GTA V, a local FiveM server, Blender with Sollumz, CodeWalker.
2. A pipeline that turns this layout into GTA files, and a first test chunk drivable in game. This is the go/no-go point.
3. Buying and converting assets: building kits and props, with licenses checked.
4. Building styles per lot: brownstone, walk-up, tower, project, estate.
5. Whole-city blockout, with low-detail versions and streaming.
6. Bridges, tunnels, elevated subway, projects, landmarks, Coney Island and the Rockaways, and upstate.
7. Street props, night lighting, parking and RP props.
8. GPS road paths, including ramps.
9. Minimap with street names and postals, plus the water file (including upstate lakes).
10. Interiors: about 40 key places plus shared shells for homes.
11. Testing, performance and fixes, with a test bot.

## 8. Tools researched (status as of November 2026; verify before relying on them)
- **Sollumz 2.9.x:** Blender import and export for GTA formats, scriptable.
- **CodeWalker and CodeWalker.Core:** GTA file library usable from scripts. It has builders
  for road-path (YND) and navigation-mesh files.
- **rage-cli and rage-formats** (Unlicense), **ragekit** (MIT), **szio** (MIT, from the Sollumz
  team) and **FiveFury:** libraries and command-line tools for GTA formats.
- **FxMapGenerator** (MIT): renders the minimap and pause map in game. It needs a test server
  with no other players.
- **SqueezeIt** and **Texture Magic:** texture compression and video-memory reports.
- **Extra Map Tiles:** minimap tiles. Its license is unclear, so ask the author.
- **ls-removed:** removes Los Santos. Its license is PolyForm Noncommercial, so it's a problem
  if the server takes money.
- **FiveM natives:** `LOAD_WATER_FROM_PATH` and `EXTEND_WORLD_BOUNDARY_FOR_PLAYER`.
- **fivem-mcp** and **BlenderMCP:** let an AI agent drive FiveM and Blender.
- **NYC city data:** NYC Planimetric (curbs, sidewalks), LION (street segments, ramps, traffic
  direction), the NYC 3D Building Model, and PLUTO (floors, year built, land use per lot).

## 9. Terms and licensing (not legal advice; read fivem.net/terms)
- No real brands, logos or trademarks in game. Landmarks get invented names. NYPD and FDNY are
  City of New York trademarks, so police and services need invented names and badges.
  Real-brand cars are out too.
- No assets from other games. The Liberty City Preservation Project was taken down in January 2025.
- Bought asset licenses (for example KitBash3D, or Fab's standard license) may restrict use in
  games or redistribution in game files. Check each one.
- Map data: OpenStreetMap (ODbL, needs attribution), US Census (public domain), USGS-derived
  terrain, NYC Open Data.
- Tebex is the only payment platform allowed for servers that take money.

## 10. People and tools available
The owner (not a full-time developer) plus AI: **Claude Pro** (Claude Code), **Google AI Pro**
(Antigravity: one Gemini quota group, plus a separate Claude and GPT group with Claude Opus 5.5
and Sonnet 5.5), and **$100 of OpenAI Codex credits**. The owner can buy assets.
