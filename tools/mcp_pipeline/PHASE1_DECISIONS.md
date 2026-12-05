# Phase 1 terrain: the decisions already made (read before changing anything)

This is the design record for the citywide terrain compiler, written for any agent (Gemini through `map-mcp`,
Claude, Codex) that picks up the iterate-to-zero loop. It covers what was decided, the numbers, and why. The
authoritative values are the constants at the top of the source files named below. If this document and the
code disagree, the code wins: fix this document in the same change.

The live history is `D:\nyc-map-build\atlas\phase1_terrain\qa\phase1_compiler_iteration_log.json`
(`iteration_log` tool). This document was written at iteration 9.

---

## 0. Non-negotiables

1. **Zero patchwork, zero hardcoding.** Every pass is a general rule applied to the whole world. A rule may never
   be keyed to a place, a coordinate, a piece id, a probe or an anomaly id. Don't write "if near (x, y)" or
   "skip piece 12". If one spot fails, find the general property that makes it fail (a pinched low piece, a seam
   wider than its blend, a road whose grade base reaches past an abutment) and fix that property everywhere.
2. **QA measurement fixes must be principled.** You may change a QA measure only when it measures the wrong
   thing, and the log entry must say why. For example, the PIT ring mean read every waterfront slope as a pit,
   so it became a plane fit. Never raise a threshold or add an exclusion just to make a number go down.
   Thresholds come from the brief (section 9).
3. **Compiler failure vs real geology.** Each anomaly cluster is checked against the owner piece's own cleaned
   real DEM (`Zsrc`, with no seam, coast or road edits). If the defect is already present there, it is real
   geology (G) and is not a target. The goal is **0 F in every class**. G is reported, not fixed.
4. **Log every iteration** (findings, fixes, regression if any). Use the `iteration_log_append` tool after the
   rebuild + QA. It stamps the measured scorecard.
5. **No commits or pushes.** Large or binary output goes to `D:\nyc-map-build\` only, never to `C:\`.
   Python is always `D:\nyc-map-build\.venv\Scripts\python.exe -B` with TEMP/TMP = `D:\nyc-map-build\tmp`.
   Run at most 2 heavy workers at once.
6. **No real-world brands** (stores, car makes, landmark trademarks, NYPD/FDNY) in game strings, signs or
   textures. Real street, borough and neighbourhood names are fine. Server-agnostic: no server branding.
7. **Never read or print `server.cfg`** or any other license or API key file.

---

## 1. World, frames and grid (`src/gis/phase1_grid.py`, `phase1_terrain_sources.py`)

| Item | Decision |
|---|---|
| Landmasses | 6: manhattan, bronx, brooklyn, queens, staten_island, new_jersey (Liberty-City-sized layout) |
| Pieces | The layout is a mosaic of real-terrain **pieces**: territory polygons copied **1:1** (no scale, no rotation) with an XY offset. Real = layout - offset. |
| Origin / datum | Layout `[0, 0, 0]` = game world `[0, 0, 0]`. Sea level Z = 0. DEMs are NAVD88 metres. |
| Master grid | 1 m nodes. x in [-2048, 2560], y in [-2560, 3072] → 4609 × 5633 nodes. Row r = y (south → north), column c = x. |
| Sectors | 512 m tiles (9 × 11). A tile owns 513 × 513 nodes, and its border nodes are shared with its neighbours. |
| DEMs | NYC: NYS TopoBathy 2017 1 m. NJ: USGS 3DEP 1 m bare earth. Each landmass samples its primary source and falls back to the other. |
| Vectors | NYC Open Data footprints, OSM footprints (NJ mask only), LION roads and rail, planimetric retaining walls. |

## 2. Pipeline (`pipeline/scripts/phase1_build_terrain.py`)

`master → mesh → compile → qa`, about 10 min with caches (`--resume-compose` reuses the saved per-piece + seam
stage).

- **master** (`phase1_terrain_compiler.compile_master`) writes `D:\nyc-map-build\cache\phase1_terrain\master\*.npy`
  (`Z`, `Zsrc`, `owner`, `d_in`, `d_out`, `corridor`, `road_id`, `B`, `wall`, `force`, `wf_surface`),
  `lines.pkl`, `waterfront.pkl` and `compiler_report.json`.
- **mesh** (`phase1_terrain_mesh`) decimates each sector with RTIN (Martini). Max vertical error is
  **EPS = 0.12 m** at every node. There are no T-junctions. Sector borders, retaining walls, coast edges and
  escarpments are forced to full resolution, so borders are bit-identical and breaklines stay hard. Vertices
  are welded, and split only at material changes or creases > 40°. Collision triangles are bucketed into
  **128 m cells** before the BVH split (the int16 quantum is about 2 mm, so there are no collision cracks).
  Materials: grass, rock, concrete, sand, mud, pavers.
- **compile** runs `cw_compile.exe` (CodeWalker CLI). The Legacy and Gen9 builds run in parallel, in an
  incremental per-target binary cache keyed by XML hash. Every binary is then reloaded with
  `cw_compile.exe dump`. Gen9 and Legacy reloaded geometry must be identical (< 1e-4 m).
- **qa** (`phase1_terrain_qa`) scans the **compiled** meshes, re-rasterised onto the 1 m grid. It never scans
  the master. Outputs: `qa\phase1_terrain_qa_report.json` and `cache\phase1_terrain\qa_fields.npz` (`Zm`,
  `slope`, `v_<CLASS>` masks).
- **atlas** (`phase1_terrain_atlas.build_atlas`) makes the Blender Workbench oblique shots of every probe,
  anomaly and landmass, plus the maps and the PDF. **report** (`pipeline/scripts/phase1_report.py`) writes
  `PHASE1_REPORT.md`.

## 3. Per-piece clean-up (each piece in its own real frame)

- **P0 sample.** Each piece samples its primary DEM. Real water outside the piece is masked and inpainted from
  the piece's own land, so seam blends never pull land toward a river bed. Natural-beach candidates are taken
  from the raw topobathy.
- **P2 building pits.** A footprint block whose cells sit more than 0.6 m under its perimeter p25 (at least 4
  cells) is filled harmonically. Blocks touching LION highway or rail trenches or retaining walls are left
  alone.
- **P3 bridge ghosts and spikes.** Cells more than 1 m above the harmonic surface across LION bridge, highway
  or elevated-rail corridors are pulled down. Narrow spikes and holes (5 × 5 m, > 1 m) are removed away from
  walls and trenches.
- Pieces are cached in `cache\phase1_terrain\pieces`, keyed by piece + code + constants.

## 4. Seams between pieces (P1 / P1b)

- **Blend.** A partition-of-unity blend of the two pieces' real terrain.
  - Half-width = clamp(|dZ| / **0.10**, 20, 160) m from the smoothed jump along the seam.
  - The profile is **eased-linear** (SEAM_EASE 0.2: peak grade 1.25 × mean). It is not smoothstep, whose
    1.5 × peak overshoots.
  - The band shifts into whichever side has more Tier-B (filler) room before that piece's Tier-A zone.
- **Tier-B extension to 300 m.** Used only where |dZ| needs more than 160 m to hold the grade. The band is
  compressed near Tier A and stays inside both pieces' sampled area (AOI 340 m).
- **P1b seam cut.** When a seam's median required half-width exceeds 160 m, the seam is **cut, not blended**.
  The low side stays real. The high side is lowered to a **10.5 %** ramp from the seam (a cut-only chamfer
  envelope, with the high side decided per seam point). At iteration 5 this applied to 2 pairs: NJ 76 m and
  SI 40 m.
- **Why.** Blending an 80 m jump over 300 m raised the low piece by ~17 m, and the coast then carved it into
  terraces (iteration 4).
- **Open problem (iteration 9).** The remaining PIT_CRATER and SEAM_STEP failures are seam geometry. Low pieces
  pinched between higher neighbours get closed into troughs by the seam ramps, and real valley floors get ringed
  by a raised neighbour's blend. The planned next step is **seam blending that is aware of pinched low
  pieces**: a general rule, not a per-seam fix.

## 5. Coast (P4)

- **Water.** Carved to **-4 to -8 m**. Natural beaches get a shoaling ramp.
- **Land.**
  - Bulkhead edge Z is **+1.2 to +1.95 m**, so the lip is ≤ 6 m over the -4 m water.
  - Inland Z ≥ **+0.5 m**, except beach strips within 15 m of shore.
- **Artificial coasts** (where the layout cuts through real inland terrain) get a 4 m shelf, then the
  waterfront design (section 6).
  - The cut is measured from the **true shoreline**. The 80 m majority-generalised shoreline was dropped
    because it closed narrow channels (iteration 3 → 4).
  - Ceilings are blended by **outcome** (artificial batter, capped beach, natural ground), not by ceiling
    value. An unbounded natural or beach ceiling leaked 40 m into artificial edges (iterations 5–6).
- **Natural coasts** keep their real bluffs past 12 m. Only the first 12 m are dressed at 1:2.
- **Beach profile.** Sand from **+0.3 m** at the waterline, rising at **1:15**, 35 m of sand.

## 6. Waterfront design: edges, bands, piers, ring road (`src/gis/phase1_waterfront.py`)

The model is a Liberty-City-style working waterfront, not one uniform ring road hugging the water. Every **25 m**
of mainland coast is typed from **what is really behind it**. Each piece is read in its own real frame, from:

- the OSM land-use, park and beach **area**;
- NYC tax-lot land use where no polygon covers a cell (10 m share grid, ±50 m smoothing, sampled 30, 70 and
  120 m inland);
- the real ground relief behind the coast, the open water in front of it, and port POIs.

The types are smoothed (±4-segment majority) into runs of at least **150 m**.

**Edge types.** Numbers are in `QUAY_Z`, `BAND_M` and `EDGE_WATER`; the same rules are in
`phase1_waterfront_plan.json` → `rules`.

| Type | Chosen when | Quay / top | Band behind the edge | Water at the edge | Edge features |
|---|---|---|---|---|---|
| **PORT** | Industrial or transport-utility share ≥ 0.45, or a port POI within 250 m (docks, marine terminals, industrial parks) | Quay wall **+2.5 m** | **60 m** concrete apron | **-12 m** berths | Security fence on the inland side of the apron, gates (10 m) where streets reach it, at least 1 gate per 150 m run. The fence follows the apron edge only where the land is a full apron deep; elsewhere it is split and simplified (no zigzag across narrow land between slips). |
| **ESPLANADE** | Homes, shops, offices, civic land (the default) | Seawall **+2.0 m** | **12 m stone-paver walk + 8 m planted strip** with a tree row = 20 m | -4 m | Railing 0.5 m in from the seawall, **open at every pier landing** (2 m clearance each side) |
| **BEACH** | Park or open-space share ≥ 0.45 on low ground (relief ≤ 5 m) facing ≥ 200 m of open water, or a real beach | Boardwalk **+3.0 m** | **45 m** of sand + boardwalk | Shoals from 0 (-4 m beyond) | None |

Current split (iteration 9): esplanade 41.9 km, port 7.2 km, beach 2.5 km.

**Behind every band:**

1. A flat **road zone of 24 m** (2 × 9 m ring half-width + 2 m clearance + 4 m sidewalk).
2. Then a **1:10 wooded slope** (BANK_SLOPE 0.10) up to the real ground. Real ground lower than that is kept
   (with a 6 % transition grade).

**Why 1:10.** Iteration 7 used a 1:2 bank. That kept the 50–90 m real plateaus the layout coast cuts through,
so every street climbing from the waterfront at ≤ 9 % ran in a 30–40 m trench, and pits went from 160 to 334.
1:10 is a grade a street can follow (iteration 8: pits 334 → 86).

**Surfaces** (`wf_surface`):

- 1 = stone pavers: the esplanade walk, ≤ 12 m from the edge;
- 2 = concrete: the port apron, and pier decks in the outline.

**Piers. All piers are REAL. None are invented.**

- **Outline fingers.** Land narrower than 2 × 20 m (PIER_OPEN_M) that sticks out of the mainland, ≥ 300 m²,
  elongation ≥ 2. These are the real piers and jetties already in the layout outline, and they are kept. They
  stay at **quay height in the terrain**. Their `deck_z` (+0.3 m) is metadata for the structures phase only,
  because a terrain lift left 0.3–0.7 m steps at every pier root (iteration 9).
- **OSM transplants.** The layout coast is mostly cut through real land, so the ~1,700 real OSM piers sit
  0.6–5 km away from the pieces used. Real OSM pier footprints are transplanted onto map edges **of their own
  land-use type**, at the real spacing, and sized to the open water in front:
  - minimum area 150 m²;
  - line-mapped piers get a 6 m deck;
  - 30 m clearance from every other piece's land;
  - a pier belongs to the piece whose real land is within 15 m of it.
- **Nothing is built between a pier and the water.** The railing opens at every pier landing.
- Current count (iteration 9):
  - 20 outline (16 esplanade, 4 port);
  - 118 transplanted (92 esplanade, 21 port, 5 beach);
  - 4 OSM / POI.

**Perimeter (coastal) ring road:**

- It runs **on the inside of the band**, moved up the distance field behind it (shift p50 30 m, p90 50 m, max
  150 m).
- It is **dropped where the land is too narrow** for band + road (runs under 120 m are dropped). At iteration 9
  that was 11.6 km of 40.7 km.
- **Streets stop at the band edge.** Arterial and seam-arterial streets are trimmed there (4.4 km trimmed).

## 7. Roads (P5 corridor grading)

| Class | Core half-width (m) |
|---|---|
| coastal_ring | 9 |
| seam_arterial | 9 |
| expressway | 12 |
| arterial | 7 |
| ramp | 5 |

`corridor.npy` codes: 1 coastal_ring, 2 seam_arterial, 3 expressway, 4 arterial, 5 ramp, 0 none.

- **Longitudinal profile.**
  - Smoothed over 30 m and grade-limited to **9 %**. That is 1 % under the 10 % design grade, so with
    cross-fall the surface stays < 12 %.
  - The cross-section is level.
  - Profiles are held under the coast ceiling across the whole core (a cut-only Lipschitz envelope).
- **Junctions.**
  - Crossings and T-joins are found on the vector network.
  - **One height per junction**: the class-rank-weighted mean (expressway 4, ring / seam 3, arterial 2,
    ramp 1).
  - Every profile is re-graded through its pins (±10 % cones) for **8 rounds**, which gives junction
    mismatch p99 ≈ 0.4 m.
  - Junction boxes are relaxed over 12 m.
- **Parallel corridors** whose cores overlap (service road beside an expressway, merging ramps) are pinned
  together every 10 m (cos > 0.85).
- **Grading method.** An exact EDT feature transform over 0.5 m centreline samples. The core takes the profile
  at the nearest station.
- **Shoulders** drape back to the terrain at **1:6.7** (0.15), clipped to 3–60 m, with smoothstep. Steeper
  shoulders read as trenches and cliffs. Shoulders stop 2 m from retaining walls.

## 8. Slope limit and breaklines

- **P5b compiler slope limit.** A cut-only chamfer Lipschitz envelope at **38°** over compiler-modified ground.
  The chamfer overshoots by ≤ 8 % at 22.5° bearings, giving ≤ 40.2° true slope against the QA limit of 42°.
  It reaches up to 60 m into untouched ground to relieve a compiler cliff.
- **Left fixed by the slope limit:** graded road cores, walls, real escarpments (> 35°) and water.
- **P6 breaklines.** Retaining walls, coast edges and escarpments are exported as the `force` mask, so they
  are full-resolution hard edges in the mesh.

## 9. QA classes (thresholds from the brief; `src/gis/phase1_terrain_qa.py` `TH`)

| Class | Violation |
|---|---|
| CLIFF_WATERFALL | Non-wall slope > 42° with > 5 m drop within 6 m (or > 2 m within 2 m across a seam) |
| PIT_CRATER | > 1.5 m below the **least-squares plane** through the 15–35 m ring. LION trench and rail corridors and walls are excluded. |
| INLAND_FLOOD | Land Z < +0.4 m. Beach strips within 15 m of shore are excepted. |
| SEAM_STEP | Seam band: step > 0.30 m across 2 m (against the local trend), or grade > 12 %. Land-only stencil (d_in > 4 m). |
| ROAD_SLANT_OR_GRADE | Ring, seam avenues and major roads: cross-slope > 8 % or grade > 13 % |
| TILE_CRACK | Shared sector border gap > 0.005 m, as the Hausdorff distance of the border polylines (ydr and ybn) |
| COAST_CLIFF | Coastal edge within 40 m of the ring road: lip > 6 m (measured above the water surface) |
| MESH_ERROR_SPIKE | \|compiled mesh - clean master\| > 0.5 m (ydr and ybn) |

- **Clustering.** Violations are clustered per class (links within 40 m). Clusters wider than 256 m are split
  into 128 m cells.
- **Probes.** 45 mandatory probes at fixed blind XYs. A probe fails only if violating nodes fall inside its
  window.

**QA measurement fixes already made, each with its reason (keep them):**

- **Cracks** are Hausdorff distance, not vertical reads across bulkheads offset by the BVH quantum (iteration 1).
- **Geology** is judged on each piece's own DEM only. Source gradients that cross seams had made seam jumps
  look like geology (iteration 1).
- **PIT** uses a plane fit, not the ring mean. At a waterfront the land-only ring sees only the uphill side
  (iteration 4).
- **SEAM_STEP** uses a land-only stencil. The 2 m stencil was reading the -4 m bed at bulkheads (iteration 4).
- **Road cross-slope and grade** are sampled only where all stencil points are on the road's own graded core
  and on land (iterations 3, 5, 6 and 9). Inside a junction box the cross-fall is the other road's grade.

## 10. History (from the iteration log)

| It | Change | CLIFF | PIT | SEAM | ROAD | CRACK | COAST | Probes |
|---|---|---|---|---|---|---|---|---|
| 1 | Baseline, re-measured with fixed QA | 241F | 308F | 52F | 377F | 20F | 0 | 12/45 |
| 2 | Generalised batter, wider eased seams, coast-aware roads, slope limit, 128 m collision cells | 79F | 392F | 69F | 141F | 0 | 2F | – |
| 3 | 1:10 graded waterfront, junction-pinned roads, EDT grading | 30F | 344F | 72F | 79F | 0 | 1F | – |
| 4 | True-edge cut, plane-fit pit test, land-only seam stencil | 24F | 210F | 25F | 74F | 0 | 0 | – |
| 5 | Seam cut for huge relief, bounded beach ceiling | 21F | 172F | 25F | 51F | 0 | 0 | – |
| 6 | Outcome-blended ceilings, parallel pins, 9 % cap, 1:6.7 shoulders | 7F | 160F | 13F | 20F | 0 | 0 | 28/45 |
| 7 | Waterfront design (typed edges, real piers, ring inside band), **1:2 bank: regression** | 22F | 334F | 22F | 28F | 0 | 0 | – |
| 8 | 1:10 wooded bank, fence only on full-depth apron | 3F | 86F | 17F | 18F | 0 | 0 | 35/45 |
| 9 | No terrain deck lift on outline piers; road centre stencil on land | 3F | 86F | 12F | 8F | 0 | 0 | 35/45 |

INLAND_FLOOD and MESH_ERROR_SPIKE have been 0F throughout.

**Approaches already tried and rejected** (don't retry them without a new reason):

- 1:2 cut batter or bank at artificial coasts: cones, bowls and trenches.
- An 80 m generalised shoreline: closes channels.
- Smoothstep seam profile: 1.5 × peak grade.
- Unbounded beach or natural ceilings blended by weight.
- 1:2 or 1:4 road shoulders.
- Independent grading of crossing or parallel roads.
- A +0.3 m terrain deck lift on outline piers.

## 11. How to work the loop

1. `scorecard`, then `anomalies(status="COMPILER_FAILURE")`. Work the worst class first.
2. For each failing cluster:
   - `crop_render` the bbox with `base="Z"`, then `"diff"` and `"Zm"`;
   - `grid_probe` its worst XY (Z vs Zsrc, owner, d_in, corridor);
   - optionally `blender_phase1_shots` its id for the oblique view.
   Name the **general** cause.
3. Read the responsible pass in `src/gis/phase1_*.py` and change the general rule. Never key the rule to a
   place.
4. Run `check_python` on the edited file. Run `run_pytest(target="tests/test_phase1_terrain.py")`.
5. Run `phase1_build` with stages `master,mesh,compile,qa`. Add `resume_compose=true` when the per-piece and
   seam stage is untouched. Poll with `job_status` / `job_log`.
6. Run `scorecard` again and compare with the last iteration. If anything regressed, explain it or revert it.
7. Run `iteration_log_append` with title, findings, fixes and regression.
8. Repeat until every class is at 0 F. Then run `phase1_atlas` + `phase1_report` and look at the maps and shots.
