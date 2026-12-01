# NYC Wave 1 — All-17 MLO Master QA Scorecard
- **Generated (UTC):** 2026-12-01T09:56:55Z | **Mode:** `GIS-Only Fast Audit` | **Elapsed:** `920.1s`
- **Slots Processed:** `17` succeeded, `0` errors | **Health:** `16` PASS • `1` WARN • `0` FIX_PIN/DATA
- **Wave 1 Totals:** `4,966` owned buildings • `863` posed street cameras • `252` NYCHA buildings • `10` gas stations

## 1. Master Health Table (All Processed MLOs)
| Slot ID | Neighborhood | Owned | Neighbor | Relief (m) | Roads (Src) | Trees | Photos | Photo Cov | Time-Travel | Verdict | Flags |
| :--- | :--- | ---: | ---: | ---: | :--- | ---: | ---: | ---: | ---: | :---: | :--- |
| `bx_rpt` | Bronx - River Park Towers | 165 | 12 | 43.9 | 125 (`nyc_cscl`) | 95 | 411 | 65% | 1 | **PASS** | Clean |
| `bx_highbridge` | Bronx - Highbridge Gardens | 191 | 18 | 31.4 | 46 (`nyc_cscl`) | 346 | 0 | - | 0 | **PASS** | Clean |
| `bx_sevside_187` | Bronx - Belmont / E 187th St | 414 | 37 | 11.6 | 70 (`nyc_cscl`) | 452 | 0 | - | 0 | **WARN** | STOREFRONT_EDGE_MISS(6) |
| `bx_courtlandt` | Bronx - Melrose / Courtlandt | 292 | 25 | 11.9 | 77 (`nyc_cscl`) | 247 | 0 | - | 0 | **PASS** | Clean |
| `bx_mott_haven` | Bronx - Mott Haven Houses | 434 | 29 | 9.2 | 150 (`osm`) | 305 | 0 | - | 0 | **PASS** | Clean |
| `bx_monterey` | Bronx - Twin Parks / Monterey | 260 | 35 | 11.9 | 60 (`nyc_cscl`) | 418 | 0 | - | 0 | **PASS** | Clean |
| `mn_sugar_hill` | Harlem - Sugar Hill | 362 | 22 | 18.0 | 212 (`osm`) | 415 | 452 | 30% | 2 | **PASS** | Clean |
| `mn_polo_grounds` | Harlem - Polo Grounds Towers | 55 | 13 | 42.4 | 133 (`nyc_cscl`) | 110 | 0 | - | 0 | **PASS** | Clean |
| `mn_grant` | Harlem - General Grant Houses | 150 | 29 | 22.6 | 77 (`nyc_cscl`) | 153 | 0 | - | 0 | **PASS** | Clean |
| `mn_wagner_taft` | East Harlem - Wagner & Taft | 429 | 33 | 4.9 | 75 (`nyc_cscl`) | 463 | 0 | - | 0 | **PASS** | Clean |
| `bk_brownsville` | Brooklyn - Brownsville Projects | 304 | 27 | 4.0 | 42 (`nyc_cscl`) | 260 | 0 | - | 0 | **PASS** | Clean |
| `bk_canarsie` | Brooklyn - Canarsie Residential | 646 | 30 | 3.0 | 55 (`nyc_cscl`) | 206 | 0 | - | 0 | **PASS** | Clean |
| `bk_flatbush` | Brooklyn - Flatbush / Church Ave | 275 | 44 | 4.6 | 39 (`nyc_cscl`) | 186 | 0 | - | 0 | **PASS** | Clean |
| `bk_bedstuy_marcy` | Brooklyn - Bed-Stuy & Marcy | 193 | 30 | 7.3 | 71 (`nyc_cscl`) | 164 | 0 | - | 0 | **PASS** | Clean |
| `bk_east_ny_pink` | Brooklyn - East NY / Pink Houses | 91 | 21 | 3.4 | 84 (`nyc_cscl`) | 210 | 0 | - | 0 | **PASS** | Clean |
| `qn_queensbridge` | Queens - Queensbridge Houses | 194 | 22 | 4.0 | 183 (`osm`) | 207 | 0 | - | 0 | **PASS** | Clean |
| `qn_south_jamaica` | Queens - South Jamaica (40 Projects) | 511 | 29 | 6.1 | 43 (`nyc_cscl`) | 197 | 0 | - | 0 | **PASS** | Clean |

## 2. Archetype Mix Matrix (Across All Wave 1 MLOs)
| Slot ID | Brownstone | 1-2F House | Pre-War | Bodega | Post-War | NYCHA | Modern | School | Church | Gas | Indust | Tallest (m) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `bx_rpt` | 51 | 84 | 16 | 4 | 6 | 0 | 6 | 5 | 4 | 0 | 1 | 137.2m |
| `bx_highbridge` | 75 | 13 | 44 | 31 | 2 | 6 | 21 | 7 | 4 | 2 | 4 | 71.2m |
| `bx_sevside_187` | 127 | 74 | 46 | 151 | 0 | 0 | 21 | 8 | 8 | 1 | 15 | 43.3m |
| `bx_courtlandt` | 110 | 53 | 27 | 72 | 0 | 17 | 14 | 13 | 7 | 0 | 4 | 42.6m |
| `bx_mott_haven` | 210 | 86 | 41 | 67 | 3 | 15 | 6 | 25 | 9 | 0 | 1 | 59.7m |
| `bx_monterey` | 50 | 118 | 47 | 31 | 4 | 1 | 11 | 12 | 6 | 2 | 13 | 36.6m |
| `mn_sugar_hill` | 176 | 1 | 111 | 51 | 5 | 0 | 8 | 11 | 18 | 2 | 1 | 64.6m |
| `mn_polo_grounds` | 4 | 0 | 19 | 20 | 1 | 13 | 1 | 6 | 1 | 0 | 3 | 83.1m |
| `mn_grant` | 13 | 1 | 24 | 76 | 9 | 12 | 6 | 19 | 14 | 0 | 5 | 123.1m |
| `mn_wagner_taft` | 167 | 1 | 29 | 156 | 8 | 9 | 25 | 26 | 19 | 1 | 21 | 99.2m |
| `bk_brownsville` | 86 | 65 | 116 | 19 | 2 | 14 | 16 | 7 | 4 | 0 | 2 | 48.9m |
| `bk_canarsie` | 352 | 250 | 29 | 21 | 0 | 0 | 0 | 11 | 8 | 0 | 5 | 25.4m |
| `bk_flatbush` | 92 | 42 | 60 | 87 | 6 | 0 | 7 | 11 | 9 | 2 | 3 | 36.8m |
| `bk_bedstuy_marcy` | 45 | 39 | 35 | 26 | 6 | 28 | 21 | 4 | 1 | 0 | 18 | 35.9m |
| `bk_east_ny_pink` | 9 | 59 | 15 | 5 | 3 | 19 | 1 | 1 | 0 | 0 | 0 | 60.6m |
| `qn_queensbridge` | 15 | 0 | 17 | 17 | 0 | 104 | 11 | 5 | 1 | 0 | 46 | 59.1m |
| `qn_south_jamaica` | 60 | 389 | 28 | 20 | 0 | 14 | 0 | 6 | 20 | 0 | 3 | 24.3m |

## 3. Priority Fixes Needed
- **`bx_sevside_187` (Bronx - Belmont / E 187th St)** — **WARN**: STOREFRONT_EDGE_MISS(6)
  - Origin: `{'lat': 40.8554, 'lon': -73.8891}` | Top 3 tallest: 4422 3 AVENUE (43.29m, school_civic), BIN 2128231 (35.66m, modern_infill), 4487 3 AVENUE (31.05m, school_civic)

## 4. Detected Gas Stations Across Wave 1 (10)
- `bx_highbridge` — 1165 OGDEN AVENUE (`G4`, 4.26m, 0 photos)
- `bx_highbridge` — 1165 OGDEN AVENUE (`G4`, 5.18m, 0 photos)
- `bx_sevside_187` — 4643 3 AVENUE (`G4`, 4.64m, 0 photos)
- `bx_monterey` — 495 EAST 180 STREET (`G4`, 4.14m, 0 photos)
- `bx_monterey` — 495 EAST 180 STREET (`G4`, 3.13m, 0 photos)
- `mn_sugar_hill` — 800 ST NICHOLAS AVENUE (`G4`, 4.21m, 0 photos)
- `mn_sugar_hill` — 89 ST NICHOLAS PLACE (`G4`, 4.58m, 0 photos)
- `mn_wagner_taft` — 2322 1 AVENUE (`G4`, 4.04m, 0 photos)
- `bk_flatbush` — 2193 BEDFORD AVENUE (`G5`, 3.0m, 0 photos)
- `bk_flatbush` — 2193 BEDFORD AVENUE (`G5`, 4.19m, 0 photos)

## 5. Time-Travel Photo Mismatches Flagged (3)
- `bx_rpt` — 1647 POPHAM AVENUE (built 2024, older photos [2017])
- `mn_sugar_hill` — 1871 AMSTERDAM AVENUE (built 2025, older photos [2016, 2020])
- `mn_sugar_hill` — 1867 AMSTERDAM AVENUE (built 2025, older photos [2016, 2020])
