# NYC 1:1 MLO QA Audit Report — `bk_east_ny_pink` (Brooklyn - East NY / Pink Houses)
- **Generated (UTC):** 2026-12-01T09:54:46Z
- **Global Origin XY (m):** `[10312.579, -9926.492]` | **Tile Size:** `539.27m × 540.0m`
- **Tile Seam Ownership:** `91` owned • `21` border-neighbor • `513` skyline
- **Sea-Level Elevation (NAVD88):** `1.22m` to `4.57m` (true core slope: `3.35m`)
- **Context Layers:** `84` roads (`nyc_cscl`) • `0` parks/courts • `210` trees • `42` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `112` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `outer_boro_house` | 59 |
| `nycha_tower` | 19 |
| `prewar_apartment` | 15 |
| `brownstone_rowhouse` | 9 |
| `postwar_apartment` | 3 |
| `commercial_strip` | 3 |
| `tenement_bodega` | 2 |
| `modern_infill` | 1 |
| `school_civic` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `84` (total blind-spot owned: `91`)
- **Storefronts Missing Detected Street-Facing Edge:** `0`

## 3. Special Landmarks Roster

### `school_civic` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2749 LINDEN BOULEVARD | `I6` | 1959 | 23.47m (5F) | No | `neighbor_overlap` | 0 |

### `modern_infill` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 783 ELDERT LANE | `D1` | 2009 | 23.62m (8F) | No | `owned` | 0 |

### `postwar_apartment` (3)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| LINCOLN AVENUE | `U7` | - | 60.61m (18F) | No | `owned` | 0 |
| LINCOLN AVENUE | `U7` | - | 60.57m (18F) | No | `owned` | 0 |
| BIN 3331658 | `` | 1988 | 19.76m (6F) | No | `neighbor_overlap` | 0 |

### `nycha_tower` (19)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2700 LINDEN BOULEVARD | `D3` | 1963 | 3.0m (1F) | No | `owned` | 0 |
| 2700 LINDEN BOULEVARD | `D3` | 1963 | 22.1m (8F) | No | `owned` | 0 |
| 2700 LINDEN BOULEVARD | `D3` | 1963 | 21.33m (8F) | No | `owned` | 0 |
| 1258 LORING AVENUE | `D3` | 1964 | 22.2m (8F) | No | `owned` | 0 |
| 1258 LORING AVENUE | `D3` | 1964 | 21.93m (8F) | No | `owned` | 0 |
| 2700 LINDEN BOULEVARD | `D3` | 1963 | 21.13m (8F) | No | `owned` | 0 |
| 1258 LORING AVENUE | `D3` | 1964 | 22.1m (8F) | No | `owned` | 0 |
| 2700 LINDEN BOULEVARD | `D3` | 1963 | 21.36m (8F) | No | `owned` | 0 |
| 1258 LORING AVENUE | `D3` | 1964 | 21.59m (8F) | No | `owned` | 0 |
| 1258 LORING AVENUE | `D3` | 1964 | 22.2m (8F) | No | `owned` | 0 |
| 2700 LINDEN BOULEVARD | `D3` | 1963 | 3.23m (1F) | No | `owned` | 0 |
| 1258 LORING AVENUE | `D3` | 1964 | 21.59m (8F) | No | `owned` | 0 |
| 2700 LINDEN BOULEVARD | `D3` | 1963 | 21.53m (8F) | No | `owned` | 0 |
| 1210 LORING AVENUE | `D3` | 1964 | 25.27m (8F) | No | `neighbor_overlap` | 0 |
| 2700 LINDEN BOULEVARD | `D3` | 1963 | 21.83m (8F) | No | `owned` | 0 |
| 2700 LINDEN BOULEVARD | `D3` | 1963 | 21.28m (8F) | No | `owned` | 0 |
| 2700 LINDEN BOULEVARD | `D3` | 1963 | 21.38m (8F) | No | `owned` | 0 |
| 1258 LORING AVENUE | `D3` | 1964 | 3.0m (1F) | No | `owned` | 0 |
| 1210 LORING AVENUE | `D3` | 1964 | 21.89m (8F) | No | `neighbor_overlap` | 0 |
