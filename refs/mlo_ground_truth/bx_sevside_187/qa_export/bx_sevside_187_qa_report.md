# NYC 1:1 MLO QA Audit Report — `bx_sevside_187` (Bronx - Belmont / E 187th St)
- **Generated (UTC):** 2026-12-01T09:44:19Z
- **Global Origin XY (m):** `[8128.64, 10766.596]` | **Tile Size:** `480.71m × 480.0m`
- **Tile Seam Ownership:** `414` owned • `37` border-neighbor • `771` skyline
- **Sea-Level Elevation (NAVD88):** `18.59m` to `30.18m` (true core slope: `11.59m`)
- **Context Layers:** `70` roads (`nyc_cscl`) • `0` parks/courts • `452` trees • `63` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `451` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `brownstone_rowhouse` | 127 |
| `tenement_bodega` | 93 |
| `outer_boro_house` | 74 |
| `commercial_strip` | 58 |
| `prewar_apartment` | 46 |
| `modern_infill` | 21 |
| `industrial_auto` | 15 |
| `school_civic` | 8 |
| `church_civic` | 8 |
| `gas_station` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `401` (total blind-spot owned: `414`)
- **Storefronts Missing Detected Street-Facing Edge:** `6`

## 3. Special Landmarks Roster

### `gas_station` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 4643 3 AVENUE | `G4` | 1915 | 4.64m (1F) | Yes | `owned` | 0 |

### `school_civic` (8)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2339 HUGHES AVENUE | `P8` | 1978 | 10.47m (2F) | No | `owned` | 0 |
| 4487 3 AVENUE | `I5` | 1999 | 14.85m (7F) | No | `neighbor_overlap` | 0 |
| 4422 3 AVENUE | `I1` | 1943 | 43.29m (8F) | No | `owned` | 0 |
| 4487 3 AVENUE | `I5` | 1999 | 31.05m (7F) | No | `neighbor_overlap` | 0 |
| 2342 WASHINGTON AVENUE | `I9` | 1931 | 17.41m (5F) | No | `neighbor_overlap` | 0 |
| 2410 LORILLARD PLACE | `P5` | 2024 | 10.97m (2F) | No | `owned` | 0 |
| 4535 3 AVENUE | `I5` | 1931 | 5.49m (2F) | No | `owned` | 0 |
| ARTHUR AVENUE | `Q2` | 1931 | 7.54m (2F) | No | `owned` | 0 |

### `church_civic` (8)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 4430 3 AVENUE | `M9` | 1900 | 5.29m (2F) | No | `owned` | 0 |
| 524 EAST 187 STREET | `M1` | 1931 | 4.3m (1F) | No | `owned` | 0 |
| 2368 WASHINGTON AVENUE | `M1` | 1931 | 7.15m (2F) | No | `owned` | 0 |
| 545 EAST 187 STREET | `M1` | 1931 | 11.07m (3F) | No | `owned` | 0 |
| 2410 HUGHES AVENUE | `M3` | 1931 | 13.76m (4F) | No | `owned` | 0 |
| 627 EAST 187 STREET | `M3` | 1931 | 16.42m (4F) | No | `owned` | 0 |
| 629 EAST 187 STREET | `M1` | 1917 | 22.16m (4F) | No | `neighbor_overlap` | 0 |
| 2380 BELMONT AVENUE | `M1` | 1967 | 4.27m (1F) | No | `owned` | 0 |

### `modern_infill` (21)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2375 LORILLARD PLACE | `C1` | 2023 | 7.97m (4F) | No | `owned` | 0 |
| 2415 ARTHUR AVENUE | `RM` | 2015 | 22.86m (6F) | Yes | `owned` | 0 |
| 2384 HOFFMAN STREET | `C1` | 2005 | 11.58m (4F) | No | `owned` | 0 |
| 2386 HOFFMAN STREET | `C1` | 2005 | 11.09m (4F) | No | `owned` | 0 |
| 2406 HOFFMAN STREET | `D7` | 2017 | 21.34m (6F) | Yes | `owned` | 0 |
| 2330 HOFFMAN STREET | `RM` | 2016 | 15.24m (6F) | Yes | `owned` | 0 |
| 2378 HOFFMAN STREET | `C1` | 2006 | 11.28m (4F) | No | `owned` | 0 |
| 2365 HOFFMAN STREET | `C1` | 2019 | 10.26m (4F) | No | `owned` | 0 |
| 2383 LORILLARD PLACE | `C1` | 2019 | 14.94m (4F) | No | `owned` | 0 |
| 2376 HOFFMAN STREET | `C1` | 2006 | 11.27m (4F) | No | `owned` | 0 |
| 2381 LORILLARD PLACE | `C1` | 2019 | 14.94m (4F) | No | `owned` | 0 |
| 2369 HOFFMAN STREET | `C1` | 2019 | 14.63m (4F) | No | `owned` | 0 |
| 2377 HOFFMAN STREET | `C1` | 2019 | 14.63m (4F) | No | `owned` | 0 |
| 2321 BELMONT AVENUE | `D7` | 2020 | 21.34m (7F) | Yes | `owned` | 0 |
| 500 EAST 185TH STREET | `H9` | 2018 | 19.51m (6F) | No | `owned` | 0 |
| 510 EAST 185TH STREET | `H9` | 2018 | 19.51m (6F) | No | `owned` | 0 |
| 2464 HOFFMAN STREET | `C1` | 2007 | 11.58m (4F) | No | `owned` | 0 |
| 2330 BATHGATE AVENUE | `H4` | 2009 | 14.4m (4F) | Yes | `owned` | 0 |
| BIN 2128231 | `` | 2018 | 35.66m (11F) | No | `owned` | 0 |
| 536 EAST 183 STREET | `D1` | 2022 | 21.34m (6F) | No | `owned` | 0 |

### `industrial_auto` (15)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2374 HOFFMAN STREET | `G1` | 1931 | 4.92m (1F) | No | `owned` | 0 |
| 2370 LORILLARD PLACE | `F4` | 1931 | 4.88m (1F) | No | `owned` | 0 |
| 514 EAST 187 STREET | `G2` | 1931 | 4.51m (1F) | No | `owned` | 0 |
| 4632 3 AVENUE | `G1` | 1931 | 7.01m (2F) | No | `owned` | 0 |
| 2370 LORILLARD PLACE | `F4` | 1931 | 4.57m (1F) | No | `owned` | 0 |
| 2370 BATHGATE AVENUE | `F1` | 1977 | 6.54m (2F) | No | `owned` | 0 |
| 4600 3 AVENUE | `G1` | 1941 | 4.28m (1F) | No | `owned` | 0 |
| 2339 HOFFMAN STREET | `E1` | 1926 | 5.43m (2F) | No | `owned` | 0 |
| 2369 LORILLARD PLACE | `F5` | 1931 | 7.21m (2F) | No | `owned` | 0 |
| 628 CRESCENT AVENUE | `G2` | 1931 | 4.25m (1F) | No | `owned` | 0 |
| 4619 3 AVENUE | `E9` | 1931 | 10.27m (2F) | No | `owned` | 0 |
| 4634 3 AVENUE | `G2` | 1931 | 7.11m (2F) | No | `owned` | 0 |
| 2373 WASHINGTON AVENUE | `G1` | 1911 | 8.47m (2F) | No | `neighbor_overlap` | 0 |
| 2321 BATHGATE AVENUE | `G2` | 2009 | 7.46m (2F) | No | `owned` | 0 |
| 4561 3 AVENUE | `E9` | 1931 | 6.47m (2F) | No | `owned` | 0 |
