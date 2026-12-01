# NYC 1:1 MLO QA Audit Report — `bk_brownsville` (Brooklyn - Brownsville Projects)
- **Generated (UTC):** 2026-12-01T09:51:29Z
- **Global Origin XY (m):** `[6400.039, -10545.516]` | **Tile Size:** `519.26m × 520.0m`
- **Tile Seam Ownership:** `304` owned • `27` border-neighbor • `812` skyline
- **Sea-Level Elevation (NAVD88):** `6.71m` to `10.67m` (true core slope: `3.96m`)
- **Context Layers:** `42` roads (`nyc_cscl`) • `0` parks/courts • `260` trees • `56` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `331` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `prewar_apartment` | 116 |
| `brownstone_rowhouse` | 86 |
| `outer_boro_house` | 65 |
| `modern_infill` | 16 |
| `nycha_tower` | 14 |
| `tenement_bodega` | 11 |
| `commercial_strip` | 8 |
| `school_civic` | 7 |
| `church_civic` | 4 |
| `postwar_apartment` | 2 |
| `industrial_auto` | 2 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `280` (total blind-spot owned: `304`)
- **Storefronts Missing Detected Street-Facing Edge:** `0`

## 3. Special Landmarks Roster

### `school_civic` (7)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 167 LIVONIA AVENUE | `Q2` | 1930 | 11.58m (4F) | No | `owned` | 0 |
| 245 DUMONT AVENUE | `Q2` | 1930 | 3.05m (1F) | No | `owned` | 0 |
| 280 RIVERDALE AVENUE | `W9` | 1973 | 6.83m (2F) | No | `neighbor_overlap` | 0 |
| 411 THATFORD AVENUE | `W1` | 1930 | 3.13m (1F) | No | `owned` | 0 |
| 411 THATFORD AVENUE | `W1` | 1930 | 11.39m (2F) | No | `neighbor_overlap` | 0 |
| 245 DUMONT AVENUE | `Q2` | 1930 | 3.05m (1F) | No | `owned` | 0 |
| 259 BRISTOL STREET | `I5` | 1948 | 11.67m (3F) | No | `owned` | 0 |

### `church_civic` (4)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 388 CHESTER STREET | `M1` | 1930 | 3.89m (1F) | No | `owned` | 0 |
| 223 LIVONIA AVENUE | `M1` | 1930 | 10.92m (2F) | No | `owned` | 0 |
| 377 BRISTOL STREET | `M1` | 1930 | 6.26m (2F) | No | `owned` | 0 |
| 267 CHESTER STREET | `M9` | 1930 | 6.71m (2F) | No | `neighbor_overlap` | 0 |

### `modern_infill` (16)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 166 LIVONIA AVENUE | `C1` | 2022 | 15.54m (5F) | No | `owned` | 0 |
| 423 CHESTER STREET | `D9` | 2006 | 14.97m (5F) | No | `owned` | 0 |
| 730 ROCKAWAY AVENUE | `D1` | 2008 | 20.04m (7F) | No | `owned` | 0 |
| 774 ROCKAWAY AVENUE | `RM` | 2008 | 17.98m (6F) | Yes | `owned` | 0 |
| 215 LIVONIA AVENUE | `RM` | 2020 | 22.86m (8F) | Yes | `owned` | 0 |
| 230 RIVERDALE AVENUE | `D1` | 2011 | 19.2m (7F) | No | `owned` | 0 |
| 768 ROCKAWAY AVENUE | `D1` | 2013 | 18.06m (6F) | No | `owned` | 0 |
| 744 ROCKAWAY AVENUE | `D9` | 2005 | 15.93m (5F) | Yes | `owned` | 0 |
| 682 ROCKAWAY AVENUE | `S9` | 2014 | 16.46m (5F) | Yes | `owned` | 0 |
| 401 CHESTER STREET | `D7` | 2021 | 26.21m (8F) | Yes | `owned` | 0 |
| 449 CHESTER STREET | `RR` | 2020 | 25.6m (8F) | Yes | `owned` | 0 |
| 380 CHESTER STREET | `R0` | 2025 | 25.91m (8F) | No | `owned` | 0 |
| 169 LIVONIA AVENUE | `RR` | 2020 | 22.86m (8F) | No | `owned` | 0 |
| 353 AMBOY STREET | `C3` | 2023 | 12.19m (4F) | No | `owned` | 0 |
| 366 BRISTOL STREET | `RM` | 2025 | 25.91m (8F) | Yes | `owned` | 0 |
| 251 CHESTER STREET | `D6` | 2024 | 25.6m (8F) | Yes | `owned` | 0 |

### `postwar_apartment` (2)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 280 LIVONIA AVENUE | `D9` | 1975 | 25.23m (9F) | Yes | `owned` | 0 |
| 420 WATKINS STREET | `D7` | 1976 | 29.51m (9F) | Yes | `neighbor_overlap` | 0 |

### `nycha_tower` (14)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 263 LIVONIA AVENUE | `D3` | 1954 | 48.89m (16F) | No | `owned` | 0 |
| 619 ROCKAWAY AVENUE | `D3` | 1975 | 17.54m (6F) | No | `owned` | 0 |
| 263 LIVONIA AVENUE | `D3` | 1954 | 42.57m (16F) | No | `owned` | 0 |
| 619 ROCKAWAY AVENUE | `D3` | 1975 | 17.54m (6F) | No | `owned` | 0 |
| 619 ROCKAWAY AVENUE | `D3` | 1975 | 20.03m (6F) | No | `owned` | 0 |
| 263 LIVONIA AVENUE | `D3` | 1954 | 42.72m (16F) | No | `owned` | 0 |
| 263 LIVONIA AVENUE | `D3` | 1954 | 47.38m (16F) | No | `owned` | 0 |
| 263 LIVONIA AVENUE | `D3` | 1954 | 42.89m (16F) | No | `owned` | 0 |
| 619 ROCKAWAY AVENUE | `D3` | 1975 | 17.94m (6F) | No | `owned` | 0 |
| 619 ROCKAWAY AVENUE | `D3` | 1975 | 16.84m (6F) | No | `neighbor_overlap` | 0 |
| 619 ROCKAWAY AVENUE | `D3` | 1975 | 16.73m (6F) | No | `owned` | 0 |
| 619 ROCKAWAY AVENUE | `D3` | 1975 | 17.22m (6F) | No | `owned` | 0 |
| 263 LIVONIA AVENUE | `D3` | 1954 | 3.05m (1F) | No | `owned` | 0 |
| 263 LIVONIA AVENUE | `D3` | 1954 | 42.76m (16F) | No | `owned` | 0 |

### `industrial_auto` (2)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 400 THATFORD AVENUE | `E1` | 1930 | 7.73m (2F) | No | `owned` | 0 |
| 400 THATFORD AVENUE | `E1` | 1930 | 3.53m (1F) | No | `owned` | 0 |
