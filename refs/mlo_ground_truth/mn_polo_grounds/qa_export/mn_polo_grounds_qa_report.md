# NYC 1:1 MLO QA Audit Report — `mn_polo_grounds` (Harlem - Polo Grounds Towers)
- **Generated (UTC):** 2026-12-01T09:47:59Z
- **Global Origin XY (m):** `[4098.049, 8025.204]` | **Tile Size:** `560.61m × 560.0m`
- **Tile Seam Ownership:** `55` owned • `13` border-neighbor • `259` skyline
- **Sea-Level Elevation (NAVD88):** `2.44m` to `44.81m` (true core slope: `42.37m`)
- **Context Layers:** `133` roads (`nyc_cscl`) • `0` parks/courts • `110` trees • `46` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `68` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `prewar_apartment` | 19 |
| `tenement_bodega` | 15 |
| `nycha_tower` | 13 |
| `school_civic` | 6 |
| `commercial_strip` | 5 |
| `brownstone_rowhouse` | 4 |
| `industrial_auto` | 3 |
| `postwar_apartment` | 1 |
| `church_civic` | 1 |
| `modern_infill` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `46` (total blind-spot owned: `55`)
- **Storefronts Missing Detected Street-Facing Edge:** `0`

## 3. Special Landmarks Roster

### `school_civic` (6)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2987 8 AVENUE | `W1` | 1966 | 10.8m (3F) | No | `owned` | 0 |
| 2930 8 AVENUE | `N2` | 1954 | 11.17m (3F) | No | `owned` | 0 |
| 250 BRADHURST AVENUE | `P5` | 2017 | 8.67m (4F) | No | `owned` | 0 |
| 2930 8 AVENUE | `N2` | 1954 | 4.47m (1F) | No | `owned` | 0 |
| 2987 8 AVENUE | `W1` | 1966 | 5.49m (3F) | No | `owned` | 0 |
| 269 WEST 154 STREET | `N2` | 2010 | 26.88m (6F) | No | `owned` | 0 |

### `church_civic` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 303 WEST 153 STREET | `M1` | 1956 | 12.15m (4F) | No | `owned` | 0 |

### `modern_infill` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2903 FREDRICK DOUGLASS BL | `D1` | 2018 | 21.34m (6F) | No | `owned` | 0 |

### `postwar_apartment` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2905 FREDRICK DOUGLASS BL | `D9` | 1993 | 19.19m (7F) | No | `owned` | 0 |

### `nycha_tower` (13)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 159-04 HARLEM RIVER DRIVE | `D7` | 1950 | 38.32m (14F) | No | `owned` | 0 |
| 2927 8 AVENUE | `D7` | 2004 | 3.96m (1F) | No | `owned` | 0 |
| 159-04 HARLEM RIVER DRIVE | `D7` | 1950 | 37.9m (14F) | No | `owned` | 0 |
| 2927 8 AVENUE | `D7` | 2004 | 11.28m (3F) | No | `owned` | 0 |
| 159-04 HARLEM RIVER DRIVE | `D7` | 1950 | 37.46m (14F) | No | `owned` | 0 |
| 159-04 HARLEM RIVER DRIVE | `D7` | 1950 | 38.78m (14F) | No | `neighbor_overlap` | 0 |
| 159-04 HARLEM RIVER DRIVE | `D7` | 1950 | 37.34m (14F) | No | `owned` | 0 |
| 2927 8 AVENUE | `D7` | 2004 | 80.16m (30F) | No | `owned` | 0 |
| 2927 8 AVENUE | `D7` | 2004 | 5.69m (2F) | No | `owned` | 0 |
| 2927 8 AVENUE | `D7` | 2004 | 83.11m (30F) | No | `owned` | 0 |
| 2927 8 AVENUE | `D7` | 2004 | 4.21m (1F) | No | `owned` | 0 |
| 2927 8 AVENUE | `D7` | 2004 | 79.99m (30F) | No | `owned` | 0 |
| 2927 8 AVENUE | `D7` | 2004 | 80.43m (30F) | No | `owned` | 0 |

### `industrial_auto` (3)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 302 WEST 155 STREET | `G9` | 1910 | 9.87m (3F) | No | `owned` | 0 |
| 235 WEST 154 STREET | `G2` | 1925 | 7.75m (2F) | No | `neighbor_overlap` | 0 |
| 2926 FREDRICK DOUGLASS BL | `E7` | 2021 | 3.0m (1F) | No | `owned` | 0 |
