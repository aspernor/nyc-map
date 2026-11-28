# PLAYBOOK: Building Any New City Map in Days (Multi-City Factory Blueprint)

This repository is not a one-off map—it is a **reusable, server-agnostic Multi-City 3D World Compiler** designed to produce commercially clean maps for **FiveM (Gen9 Enhanced & Gen8 Legacy)** today and **Rockstar Project ROME / GTA VI UGC** tomorrow.

Once the core compiler (`src/gis/`, `src/master_ir/`, `targets/`) is proven on `cities/nyc/`, spinning up a brand-new city (e.g., Miami, Atlanta, London, Toronto, Philadelphia, Detroit) requires **zero changes to core compiler code**—only a new folder under `cities/<city_slug>/`.

---

## End-to-End Timeline for City #2+ (Once Factory Is Built)

| Stage | Automated (24/7 Cloud VM / PC) | Human Owner Work | Typical Time for City #2+ |
|---|---|---|---:|
| **Stage 1: City Pack Config** | Fetch boundary preview | Pick center `(lat, lon)`, compression scale (`0.25x`–`0.35x`), district grid angles, and 15–30 landmark coordinates in `cities/<slug>/` | **2–4 hours** |
| **Stage 2: Universal Open Data Pull** | Automated downloader (`fetch_city_data.py --city <slug>`) pulls OSM + Overture Maps 3D buildings + Census/Shorelines + 3DEP/Copernicus DEM + optional municipal CityGML/parcels into `D:\nyc-map-build\raw_data\<slug>\` | None | **1–3 hours** |
| **Stage 3: Phase 0 Layout & 3D Web Preview** | Slice `120 m` real windows onto district grids, clamp road slopes (`<= 15%`), deduplicate bridges, classify storefronts/housing, generate `preview/` | Inspect `http://localhost:8000` in browser, tweak district borders/ramps | **0.5–1 day** |
| **Stage 4: Layer 2 Clean-IP Master Compile (`.glb` / `OpenUSD`)** | Headless Blender + `Up3date`/procedural roof builder + shared CC0 PBR regional facade palettes (e.g., red brick for East Coast, stucco/glass for Sunbelt, stone/terrace for UK) | Review 3x3 test slice lighting & facade palette | **1–3 days** |
| **Stage 5: Layer 3 FiveM (`Gen9`/`Gen8`) & Project ROME Export** | Sollumz Auto-Partitioning (`.ydr/.ybn/.ymap`), `ragekit` (`BC7 .ytd`, `.ynv` navmesh, `.ynd` GPS, `.gxt2` street names), `ls_hider`, overnight `FxMapGenerator` minimap | Drive bridges/ramps in FiveM Enhanced, drop in optional universal MLO pads, run stress check | **2–5 days** |
| **Total for a New Server-Agnostic City** | **~90% unattended CPU/GPU** | **~10–20 owner hours** | **~4–10 days** |

---

## Step-by-Step Checklist to Create a New City (`cities/<slug>/`)

### Step 1: Copy the City Template
Copy [cities/_template/city_profile.json](file:///C:/Users/Joshua/nyc-map/cities/_template/city_profile.json) to `cities/<slug>/city_profile.json` and fill in:
1. **`origin_latlon`**: Downtown center of the target city.
2. **`distance_scale`**: `0.25` for megacities (NYC, London, Tokyo), `0.33`–`0.50` for mid-size cities (Miami, Atlanta, Detroit).
3. **`elevation_scale`**: `0.45`–`0.55` for hilly cities; `1.0` for flat coastal/plains cities (clamp `max_road_grade_pct: 15.0`).
4. **`facade_palette`**: Regional CC0 PBR material set (`northeast_brick`, `midwest_masonry`, `sunbelt_stucco_deco`, `uk_terrace_stone`, etc.—reuses the exact same trim-sheet UV shader layout!).

### Step 2: Pick Data Sources (Universal Tier vs. Bonus Municipal Tier)
Every city works immediately using **Tier 1 Universal Global Data** (100% open & commercial-friendly with attribution):
- **Buildings & Heights (Global):** **Overture Maps Foundation (`buildings` theme, MIT/CDLA/ODbL)** + **OpenStreetMap** (combines Microsoft/Google/Esri ML footprints + LiDAR heights + OSM tags worldwide).
- **Roads, Bridges, Rail & Parks (Global):** **OpenStreetMap** (`highway`, `railway`, `natural`, `landuse`).
- **Elevation (Global):** **AWS Terrain Tiles / USGS 3DEP** (North America) or **Copernicus DEM GLO-30** (Global).
- **Tier 2 Bonus (When Available):** Official municipal **CityGML LoD2 3D Buildings** (available free for NYC, Montreal, Toronto, Berlin, London sections, Boston, etc. via `citygml-tools` + `cjio` + `Up3date`) + municipal parcel land-use tables (like NYC MapPLUTO) to sharpen storefront/residential tags.

### Step 3: Keep Every City 100% Server-Agnostic & Clean-IP
To sell or license maps across **multiple FiveM servers (via Cfx.re Asset Escrow / Tebex)** AND **Project ROME / GTA VI UGC**:
- **Zero server names** baked into signs, billboards, textures, `.gxt2` strings, or Lua resources (expose server name/logo only via a single user-editable `config.lua` / billboard texture slot if desired).
- **Zero real-world brands, sports team names, university trademarks, or municipal police/fire trademarks.**
- **Zero non-commercial dependencies** (`ls-removed`, `extra-map-tiles`, raw KitBash3D/Fab models).
- **Separate exterior pads from MLOs:** Ship clean exterior buildings + optional flat MLO swap-pads so server buyers can use the map standalone with instanced shells OR drop in their own purchased MLOs.
