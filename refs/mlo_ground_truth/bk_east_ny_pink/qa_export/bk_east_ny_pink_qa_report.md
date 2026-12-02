# NYC 1:1 MLO QA Audit Report — `bk_east_ny_pink` (Brooklyn - East NY / Pink Houses)
- **Generated (UTC):** 2026-12-02T04:24:26Z
- **Global Origin XY (m):** `[9992.155, -9915.438]` | **Tile Size:** `539.27m × 540.0m`
- **Tile Seam Ownership:** `303` owned • `9` border-neighbor • `566` skyline
- **Sea-Level Elevation (NAVD88):** `1.22m` to `5.18m` (true core slope: `3.96m`)
- **Context Layers:** `92` roads (`nyc_cscl`) • `0` parks/courts • `284` trees • `48` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `312` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `outer_boro_house` | 178 |
| `brownstone_rowhouse` | 82 |
| `nycha_tower` | 21 |
| `prewar_apartment` | 11 |
| `commercial_strip` | 8 |
| `church_civic` | 5 |
| `industrial_auto` | 3 |
| `school_civic` | 2 |
| `postwar_apartment` | 1 |
| `tenement_bodega` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `291` (total blind-spot owned: `303`)
- **Storefronts Missing Detected Street-Facing Edge:** `0`

## 3. Special Landmarks Roster

### `school_civic` (2)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2645 LINDEN BOULEVARD | `W2` | 1957 | 11.15m (2F) | No | `owned` | 0 |
| DUMONT AVENUE | `QG` | - | 3.3m (1F) | No | `owned` | 0 |

### `church_civic` (5)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 874 CRESCENT STREET | `M1` | 1969 | 13.29m (4F) | No | `owned` | 0 |
| 2645 A LINDEN BOULEVARD | `M3` | 1957 | 10.38m (3F) | No | `owned` | 0 |
| 2605 LINDEN BOULEVARD | `M3` | 1950 | 6.46m (2F) | No | `owned` | 0 |
| 741 CRESCENT STREET | `M1` | 1959 | 13.91m (4F) | No | `owned` | 0 |
| 741 CRESCENT STREET | `M1` | 1959 | 6.63m (2F) | No | `owned` | 0 |

### `postwar_apartment` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| LINCOLN AVENUE | `U7` | - | 60.61m (18F) | No | `owned` | 0 |

### `nycha_tower` (21)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1210 LORING AVENUE | `D3` | 1964 | 21.89m (8F) | No | `owned` | 0 |
| 1210 LORING AVENUE | `D3` | 1964 | 22.2m (8F) | No | `owned` | 0 |
| 2700 LINDEN BOULEVARD | `D3` | 1963 | 3.0m (1F) | No | `owned` | 0 |
| 2700 LINDEN BOULEVARD | `D3` | 1963 | 22.1m (8F) | No | `owned` | 0 |
| 2700 LINDEN BOULEVARD | `D3` | 1963 | 21.33m (8F) | No | `owned` | 0 |
| 2628 LINDEN BOULEVARD | `D3` | 1963 | 3.0m (1F) | No | `owned` | 0 |
| 1258 LORING AVENUE | `D3` | 1964 | 22.2m (8F) | No | `owned` | 0 |
| 1210 LORING AVENUE | `D3` | 1964 | 25.36m (8F) | No | `owned` | 0 |
| 2628 LINDEN BOULEVARD | `D3` | 1963 | 22.07m (8F) | No | `owned` | 0 |
| 2700 LINDEN BOULEVARD | `D3` | 1963 | 21.36m (8F) | No | `owned` | 0 |
| 1258 LORING AVENUE | `D3` | 1964 | 21.59m (8F) | No | `owned` | 0 |
| 1258 LORING AVENUE | `D3` | 1964 | 22.2m (8F) | No | `neighbor_overlap` | 0 |
| 2700 LINDEN BOULEVARD | `D3` | 1963 | 3.23m (1F) | No | `owned` | 0 |
| 1258 LORING AVENUE | `D3` | 1964 | 21.59m (8F) | No | `owned` | 0 |
| 2628 LINDEN BOULEVARD | `D3` | 1963 | 22.13m (8F) | No | `owned` | 0 |
| 2700 LINDEN BOULEVARD | `D3` | 1963 | 21.53m (8F) | No | `owned` | 0 |
| 1210 LORING AVENUE | `D3` | 1964 | 25.27m (8F) | No | `owned` | 0 |
| 2628 LINDEN BOULEVARD | `D3` | 1963 | 21.64m (8F) | No | `owned` | 0 |
| 2628 LINDEN BOULEVARD | `D3` | 1963 | 23.91m (8F) | No | `owned` | 0 |
| 2700 LINDEN BOULEVARD | `D3` | 1963 | 21.83m (8F) | No | `owned` | 0 |

### `industrial_auto` (3)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1345 DUMONT AVENUE | `G1` | 1931 | 3.34m (1F) | No | `owned` | 0 |
| 1345 DUMONT AVENUE | `G1` | 1931 | 5.2m (1F) | No | `owned` | 0 |
| 2557 LINDEN BOULEVARD | `G2` | 1950 | 5.79m (2F) | No | `owned` | 0 |
