# NYC Wave 1 — All-17 MLO Master QA Scorecard
- **Generated (UTC):** 2026-12-02T04:28:29Z | **Mode:** `GIS-Only Fast Audit` | **Elapsed:** `0.1s`
- **Slots Processed:** `18` succeeded, `0` errors | **Health:** `16` PASS • `2` WARN • `0` FIX_PIN/DATA
- **Wave 1 Totals:** `4,429` owned buildings • `863` posed street cameras • `369` NYCHA buildings • `10` gas stations

## 1. Master Health Table (All Processed MLOs)
| Slot ID | Neighborhood | Owned | Neighbor | Relief (m) | Roads (Src) | Trees | Photos | Photo Cov | Time-Travel | Verdict | Flags |
| :--- | :--- | ---: | ---: | ---: | :--- | ---: | ---: | ---: | ---: | :---: | :--- |
| `bx_rpt` | Bronx - River Park Towers | 165 | 12 | 43.9 | 125 (`nyc_cscl`) | 95 | 411 | 65% | 1 | **PASS** | Clean |
| `bx_highbridge` | Bronx - Highbridge Gardens | 84 | 12 | 32.0 | 31 (`nyc_cscl`) | 185 | 0 | - | 0 | **PASS** | Clean |
| `bx_sevside_187` | Bronx - Belmont / E 187th St | 414 | 37 | 11.6 | 70 (`nyc_cscl`) | 452 | 0 | - | 0 | **WARN** | STOREFRONT_EDGE_MISS(6) |
| `bx_courtlandt` | Bronx - Melrose / Courtlandt | 164 | 22 | 11.3 | 89 (`nyc_cscl`) | 186 | 0 | - | 0 | **PASS** | Clean |
| `bx_mott_haven` | Bronx - Mott Haven Houses | 381 | 26 | 7.9 | 150 (`osm`) | 264 | 0 | - | 0 | **WARN** | STOREFRONT_EDGE_MISS(7) |
| `bx_monterey` | Bronx - E 180th / Monterey Ave | 273 | 24 | 14.6 | 45 (`nyc_cscl`) | 310 | 0 | - | 0 | **PASS** | Clean |
| `mn_sugar_hill` | Harlem - Sugar Hill | 362 | 22 | 18.0 | 212 (`osm`) | 415 | 452 | 30% | 2 | **PASS** | Clean |
| `mn_polo_grounds` | Harlem - Polo Grounds Towers | 61 | 9 | 48.2 | 129 (`nyc_cscl`) | 97 | 0 | - | 0 | **PASS** | Clean |
| `mn_grant` | Harlem - General Grant Houses | 150 | 29 | 22.6 | 77 (`nyc_cscl`) | 153 | 0 | - | 0 | **PASS** | Clean |
| `mn_wagner` | East Harlem - Robert F. Wagner Houses | 157 | 23 | 3.7 | 263 (`nyc_cscl`) | 192 | 0 | - | 0 | **PASS** | Clean |
| `mn_taft` | East Harlem - Senator Robert A. Taft Houses | 160 | 20 | 10.7 | 108 (`nyc_cscl`) | 367 | 0 | - | 0 | **PASS** | Clean |
| `bk_brownsville` | Brooklyn - Brownsville / Van Dyke / Tilden | 140 | 18 | 5.5 | 53 (`nyc_cscl`) | 154 | 0 | - | 0 | **PASS** | Clean |
| `bk_canarsie` | Brooklyn - Canarsie Residential | 646 | 30 | 3.0 | 55 (`nyc_cscl`) | 206 | 0 | - | 0 | **PASS** | Clean |
| `bk_flatbush` | Brooklyn - Flatbush / Church Ave | 275 | 44 | 4.6 | 39 (`nyc_cscl`) | 186 | 0 | - | 0 | **PASS** | Clean |
| `bk_bedstuy_marcy` | Brooklyn - Bed-Stuy & Marcy Houses | 183 | 32 | 7.3 | 73 (`nyc_cscl`) | 155 | 0 | - | 0 | **PASS** | Clean |
| `bk_east_ny_pink` | Brooklyn - East NY / Pink Houses | 303 | 9 | 4.0 | 92 (`nyc_cscl`) | 284 | 0 | - | 0 | **PASS** | Clean |
| `qn_queensbridge` | Queens - Queensbridge Houses | 194 | 22 | 4.0 | 183 (`osm`) | 207 | 0 | - | 0 | **PASS** | Clean |
| `qn_south_jamaica` | Queens - South Jamaica Houses I & II | 317 | 27 | 4.6 | 43 (`nyc_cscl`) | 211 | 0 | - | 0 | **PASS** | Clean |

## 2. Archetype Mix Matrix (Across All Wave 1 MLOs)
| Slot ID | Brownstone | 1-2F House | Pre-War | Bodega | Post-War | NYCHA | Modern | School | Church | Gas | Indust | Tallest (m) |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `bx_rpt` | 51 | 84 | 16 | 4 | 6 | 0 | 6 | 5 | 4 | 0 | 1 | 137.2m |
| `bx_highbridge` | 28 | 9 | 20 | 14 | 1 | 6 | 11 | 3 | 1 | 2 | 1 | 71.2m |
| `bx_sevside_187` | 127 | 74 | 46 | 151 | 0 | 0 | 21 | 8 | 8 | 1 | 15 | 43.3m |
| `bx_courtlandt` | 61 | 25 | 10 | 46 | 2 | 20 | 9 | 7 | 3 | 0 | 3 | 67.1m |
| `bx_mott_haven` | 200 | 42 | 28 | 74 | 1 | 22 | 6 | 20 | 11 | 0 | 3 | 59.7m |
| `bx_monterey` | 70 | 82 | 50 | 55 | 1 | 0 | 14 | 10 | 8 | 0 | 7 | 41.9m |
| `mn_sugar_hill` | 176 | 1 | 111 | 51 | 5 | 0 | 8 | 11 | 18 | 2 | 1 | 64.6m |
| `mn_polo_grounds` | 13 | 0 | 26 | 6 | 0 | 16 | 0 | 6 | 1 | 1 | 1 | 83.1m |
| `mn_grant` | 13 | 1 | 24 | 76 | 9 | 12 | 6 | 19 | 14 | 0 | 5 | 123.1m |
| `mn_wagner` | 74 | 0 | 8 | 29 | 2 | 25 | 13 | 15 | 3 | 1 | 10 | 99.2m |
| `mn_taft` | 36 | 0 | 18 | 45 | 12 | 31 | 26 | 7 | 5 | 0 | 0 | 124.6m |
| `bk_brownsville` | 11 | 41 | 4 | 14 | 0 | 66 | 7 | 4 | 4 | 1 | 6 | 63.3m |
| `bk_canarsie` | 352 | 250 | 29 | 21 | 0 | 0 | 0 | 11 | 8 | 0 | 5 | 25.4m |
| `bk_flatbush` | 92 | 42 | 60 | 87 | 6 | 0 | 7 | 11 | 9 | 2 | 3 | 36.8m |
| `bk_bedstuy_marcy` | 51 | 16 | 21 | 39 | 2 | 28 | 21 | 8 | 1 | 0 | 28 | 35.9m |
| `bk_east_ny_pink` | 82 | 178 | 11 | 9 | 1 | 21 | 0 | 2 | 5 | 0 | 3 | 60.6m |
| `qn_queensbridge` | 15 | 0 | 17 | 17 | 0 | 104 | 11 | 5 | 1 | 0 | 46 | 59.1m |
| `qn_south_jamaica` | 64 | 201 | 11 | 18 | 0 | 18 | 1 | 1 | 11 | 0 | 19 | 27.1m |

## 3. Priority Fixes Needed
- **`bx_sevside_187` (Bronx - Belmont / E 187th St)** — **WARN**: STOREFRONT_EDGE_MISS(6)
  - Origin: `{'lat': 40.8554, 'lon': -73.8891}` | Top 3 tallest: 4422 3 AVENUE (43.29m, school_civic), BIN 2128231 (35.66m, modern_infill), 4487 3 AVENUE (31.05m, school_civic)
- **`bx_mott_haven` (Bronx - Mott Haven Houses)** — **WARN**: STOREFRONT_EDGE_MISS(7)
  - Origin: `{'lat': 40.8118, 'lon': -73.9225}` | Top 3 tallest: 340 ALEXANDER AVENUE (59.74m, nycha_tower), 340 ALEXANDER AVENUE (54.25m, nycha_tower), 188 LINCOLN AVENUE (53.95m, nycha_tower)

## 4. Detected Gas Stations Across Wave 1 (10)
- `bx_highbridge` — 1165 OGDEN AVENUE (`G4`, 4.26m, 0 photos)
- `bx_highbridge` — 1165 OGDEN AVENUE (`G4`, 5.18m, 0 photos)
- `bx_sevside_187` — 4643 3 AVENUE (`G4`, 4.64m, 0 photos)
- `mn_sugar_hill` — 800 ST NICHOLAS AVENUE (`G4`, 4.21m, 0 photos)
- `mn_sugar_hill` — 89 ST NICHOLAS PLACE (`G4`, 4.58m, 0 photos)
- `mn_polo_grounds` — 89 ST NICHOLAS PLACE (`G4`, 6.1m, 0 photos)
- `mn_wagner` — 2322 1 AVENUE (`G4`, 4.04m, 0 photos)
- `bk_brownsville` — 345 SUTTER AVENUE (`G5`, 4.21m, 0 photos)
- `bk_flatbush` — 2193 BEDFORD AVENUE (`G5`, 3.0m, 0 photos)
- `bk_flatbush` — 2193 BEDFORD AVENUE (`G5`, 4.19m, 0 photos)

## 5. Time-Travel Photo Mismatches Flagged (3)
- `bx_rpt` — 1647 POPHAM AVENUE (built 2024, older photos [2017])
- `mn_sugar_hill` — 1871 AMSTERDAM AVENUE (built 2025, older photos [2016, 2020])
- `mn_sugar_hill` — 1867 AMSTERDAM AVENUE (built 2025, older photos [2016, 2020])
