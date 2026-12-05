# PROJECT ROME — MASTER WORLD PLAN (LOCKED SPEC)

## 1. World Scale & Compression Strategy
- **Engine Target:** FiveM / RAGE (100% Clean-IP, engine-agnostic `master_ir` backbone).
- **Playable Bounds:** ~7.5 km × 7.5 km to 8 km × 8 km (`±4,000 m` from origin) so FiveM streaming, physics, and minimap stay stable with 2–4 minute cross-borough drives.
- **Real NYC via Block-Skipping Compression (Zero Made-Up Roads):** Every turf stays **true 1:1 real-world scale** on real NYC 1-ft LiDAR DEM + NYC LoD2 3D Building Massing. Connecting avenues, expressways, rivers, and bridges stay 1:1 car width; only repetitive dead middle blocks between turfs are compressed out.
- **Zero Diagonal Cuts:** Every zone polygon must snap strictly to real NYC LION street centerlines, expressways, rail tracks, or shorelines. Whole parcels/buildings only—never slice a building across a tile seam. MLOs never touch a boundary seam.

## 2. The 30-Player Turf Contract (Applies to All 40 Crew Turfs)
- **Footprint Size:** `250 m × 250 m` to `400 m × 400 m` (Turf Core + 1-block Tier-B perimeter buffer for drive-by approaches, sightlines, and getaway routes).
- **Housing Anchors (1–3 per turf):**
  - **1–2 Open Walk-In Lobby / Stairwell MLOs** (from reusable Clean-IP modular kits) for natural shootouts, raids, and breezeway hangouts.
  - **Instanced Routing-Bucket Apartments** linked to housing doors (4–5 reusable Clean-IP NYC apartment shells citywide) so all ~30 crew members can own/furnish personal cribs with zero street FPS drop.
- **Daily Turf Businesses (1–2 per turf):** Use real corner retail footprints inside the turf and snap in reusable modular Clean-IP MLOs (Corner Bodega/Deli, Barbershop, Laundromat/Smoke Shop) with swappable Clean-IP signage (e.g., *Richman Plaza Deli*, *Marcy Cutz*).
- **Outdoor Social & Combat Hubs (1–2 per turf):** Plazas, basketball courts, bleachers, roundabouts, parks, and stoops built on true 1-ft LiDAR DEM terrain with our audited native GTA V prop set.
- **Schools, Churches & Civic Landmarks:** Keep real footprints as **closed 3D exterior landmarks** (LoD2 + open schoolyards/steps) rather than wasting MLO budgets on 40 empty school interiors.
- **Hero Anchors (2–4 per showcase turf):** Hand-authored Clean-IP Blender overrides (`hero_overrides/`) snapped to locked LiDAR coordinates (e.g., for `bx_rpt`: cantilevered corner podium + ADA ramp, terracotta tower breezeways, curved brick roundabout monument, green security booth).

## 3. Mandatory GTA / FiveM Hub Strategy
- **Daily Essentials (Inside Turfs):** Bodegas, food, barbershops, ATMs inside each turf's real corner retail footprints.
- **Contested Commercial Hubs (5 Neutral NYC Strips Between Turfs):** Clothing/sneaker stores, mechanics/customs, gas stations, banks, tattoo parlors, pawn/jewelry shops sit on real non-turf commercial avenues and highway exits so rivals meet on neutral ground without spawn-camping turfs.
- **Emergency & Civic Hubs (Citywide Shared):** 1–2 main NYPD Precincts, 1–2 Hospitals, Courthouse/City Hall, and main Dealership located in the Midtown/Civic Center neutral hub (plus borough substations).
- **Civilian Safe Zones (Staten Island & New Jersey):** Connected via bridges, tunnels, and Staten Island Ferry. Peaceful suburban/waterfront housing, car showrooms, malls, trucking/port jobs, and legit RP spawns completely outside crew turf borders.

## 4. Complete 49-Zone Roster & Focal Points

### THE BRONX (10 Turfs — North / Northeast)
*Corridors: Major Deegan (I-87), Cross Bronx Expy, Harlem River Bridges.*
1. `bx_rpt` — **River Park Towers (Morris Heights):** 10–55 Richman Plaza twin towers, elevated plaza deck, terracotta breezeways, roundabout monument, sunken Roberto Clemente State Park & courts.
2. `bx_highbridge` — **Highbridge:** Steep hillside tenements, NYC step-streets, High Bridge Park overlooks.
3. `bx_mott_haven` — **Mott Haven / Mill Brook Houses:** South Bronx brick superblocks at Willis Ave / Third Ave Bridge choke points.
4. `bx_patterson` — **Patterson Houses:** High-density NYCHA tower courtyards off 143rd–145th St.
5. `bx_courtlandt` — **Courtlandt / Melrose (Jackson Houses):** Central South Bronx brick complexes + heavy avenue bodega frontage.
6. `bx_soundview` — **Soundview (Soundview / Monroe Houses):** East Bronx mid-rise projects bordering parkland & Westchester Ave.
7. `bx_kingsbridge` — **Kingsbridge / Fordham Heights:** Pre-war walk-ups + elevated 4-train viaduct next to Fordham Rd hub.
8. `bx_morrisania` — **Morrisania (Forest / Webster Houses):** Mid-Bronx brick towers + sloped park perimeter.
9. `bx_gunhill` — **Gun Hill / Parkside Houses:** North Bronx projects anchored to the elevated White Plains Rd subway trestle.
10. `bx_edenwald` — **Edenwald Houses:** Sprawling low-rise NYCHA campus (~40 buildings) with wide open sightlines.

### MANHATTAN (10 Turfs — West / Central Spine)
*Corridors: FDR Drive, Henry Hudson Pkwy, Harlem River & East River Bridges, GW Bridge / Holland & Lincoln Tunnels.*
11. `mn_sugar_hill` — **Sugar Hill (Hamilton Heights):** Steep brownstone blocks, pre-war apartments, Trinity Cemetery.
12. `mn_polo_grounds` — **Polo Grounds Towers:** 4 massive 30-story towers right across Macombs Dam Bridge from the Bronx.
13. `mn_wagner` — **Wagner Houses (East Harlem):** 22 red-brick towers (120th–124th St, 1st–2nd Ave), tight interior walkways, FDR Drive drop.
14. `mn_st_nicholas` — **St. Nicholas Houses (Central Harlem):** Classic Central Harlem superblock right off 125th St neutral strip.
15. `mn_grant` — **Grant / Manhattanville Houses:** West Harlem towers framing the elevated 125th St / Riverside Dr steel viaduct.
16. `mn_douglass` — **Douglass Houses (Manhattan Valley):** Brick towers + Columbus Ave storefronts near Central Park edge.
17. `mn_wash_heights` — **Washington Heights (181st / Dyckman):** Steep uptown tenement canyon guarding the GW Bridge approach to NJ.
18. `mn_johnson` — **Johnson / Jefferson Houses:** Classic East Harlem brick grids along 112th–115th St.
19. `mn_baruch` — **Baruch Houses (Lower East Side):** Large LES red-brick NYCHA campus along FDR & Williamsburg Bridge ramp.
20. `mn_two_bridges` — **Smith Houses / Two Bridges:** Strategic Downtown turf wedged directly beneath Brooklyn & Manhattan Bridges.

### BROOKLYN (10 Turfs — South / Southeast)
*Corridors: BQE, Belt Pkwy, Brooklyn/Manhattan/Williamsburg/Verrazzano Bridges.*
21. `bk_marcy` — **Marcy Houses (Bed-Stuy):** 6-story brick courtyards + Myrtle/Nostrand bodegas and brownstone perimeter.
22. `bk_brownsville` — **Brownsville (Van Dyke / Tilden Houses):** High-density NYCHA towers + Pitkin Ave commercial frontage.
23. `bk_canarsie` — **Canarsie (Bay View / Detached):** Detached 2-family homes, private driveways, fenced yards, Belt Pkwy waterfront.
24. `bk_red_hook` — **Red Hook Houses:** Waterfront brick projects surrounded by industrial warehouses and shipping piers.
25. `bk_east_ny` — **East New York (Pink / Linden Houses):** Eastern blocks, elevated subway tracks, auto-body/industrial alleys.
26. `bk_fort_greene` — **Fort Greene (Ingersoll & Whitman Houses):** Twin NYCHA superblocks right beside Fulton Mall neutral hub.
27. `bk_flatbush` — **Flatbush (Ebbets Field / Nostrand):** 26-story Ebbets Field Apartments + dense storefront blocks.
28. `bk_crown_heights` — **Crown Heights (Albany / Weeksville):** Limestone/brownstone blocks + NYCHA courtyards off Eastern Pkwy.
29. `bk_bushwick` — **Bushwick (Bushwick / Hylan Houses):** Brick projects, loft warehouses, elevated J/M/Z steel train tracks.
30. `bk_coney_island` — **Coney Island (Gravesend / Surfside):** Southern oceanfront high-rise projects + boardwalk edge.

### QUEENS (10 Turfs — East)
*Corridors: Queensboro/RFK Bridges, BQE, LIE, Van Wyck Expy.*
31. `qn_queensbridge` — **Queensbridge Houses (LIC):** Largest NYCHA complex (6-story Y-shaped blocks) right under Queensboro Bridge.
32. `qn_south_jamaica` — **South Jamaica (Baisley / S. Jamaica):** Detached Queens homes blended with low-rise brick projects off Van Wyck.
33. `qn_ravenswood` — **Ravenswood Houses:** Waterfront brick superblock up Vernon Blvd from Queensbridge.
34. `qn_astoria` — **Astoria Houses (Hallets Point):** Waterfront peninsula directly across the East River from Wagner Houses.
35. `qn_far_rockaway` — **Far Rockaway (Redfern / Hammel):** Isolated bay-crossing coastal projects for high-stakes getaways/smuggling.
36. `qn_corona_lefrak` — **Corona / LeFrak City:** Massive brick apartment towers + elevated Roosevelt Ave 7-train strip.
37. `qn_woodside` — **Woodside Houses:** Brick courtyard complex right at the BQE/LIE interchange.
38. `qn_pomonok` — **Pomonok Houses:** Sprawling mid-rise Queens garden-apartment campus.
39. `qn_rochdale` — **Rochdale Village:** 20-building Mitchell-Lama superblock (Southeast Queens counterpart to RPT).
40. `qn_ozone_park` — **Ozone Park:** Detached 2-family Queens blocks + Liberty Ave elevated A-train storefronts.

### 5 NEUTRAL GTA COMMERCIAL & CIVIC HUBS
41. `hub_fordham` — **Fordham Rd / Southern Blvd (Bronx):** Clothing/sneakers, mechanic, gas, bank.
42. `hub_125th` — **125th St Corridor (Harlem):** Clothing, barbershop/tattoo, bank, central uptown meetups.
43. `hub_midtown_civic` — **Midtown / Civic Center (Manhattan):** Main NYPD Precinct, Hospital, Courthouse, main Bank, Luxury Retail/Dealership.
44. `hub_fulton_atlantic` — **Fulton Mall / Atlantic Ave (Brooklyn):** Clothing/sneakers, pawn/jewelry, mechanic, gas.
45. `hub_jamaica_ave` — **Jamaica Ave / Queens Blvd (Queens):** Clothing, customs/mechanic, gas, bank.

### 4 CIVILIAN SAFE ZONES (STATEN ISLAND & NEW JERSEY)
46. `si_st_george` — **Staten Island — St. George:** Ferry terminal, waterfront civilian condos, cafes, marina, peaceful spawn.
47. `si_new_dorp` — **Staten Island — New Dorp:** Detached suburban homes with garages, strip-mall shops, car dealership.
48. `nj_jersey_city` — **New Jersey — Jersey City / Hoboken Waterfront:** Holland/Lincoln Tunnel link, modern condos, luxury showroom, Manhattan skyline views.
49. `nj_fort_lee` — **New Jersey — Fort Lee / Edgewater:** GW Bridge link, cliffside suburban homes, trucking/warehouse job depot, big-box plaza.

---

*Machine-readable companion: [`world_atlas_spec.json`](world_atlas_spec.json) (all 49 zones, corridors, turf contract rules, and the
real-GIS anchors used to snap each zone polygon to LION centerlines / rail / shoreline). The plan text above is the locked spec and is
kept verbatim; real housing-development, agency and landmark names in it are planning references only and must be replaced with
invented lore-safe names in any exported game string, sign or texture (see `AGENTS.md` §1).*
