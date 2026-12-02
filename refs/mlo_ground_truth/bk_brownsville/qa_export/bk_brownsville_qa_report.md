# NYC 1:1 MLO QA Audit Report — `bk_brownsville` (Brooklyn - Brownsville / Van Dyke / Tilden)
- **Generated (UTC):** 2026-12-02T04:23:03Z
- **Global Origin XY (m):** `[6698.539, -10250.374]` | **Tile Size:** `599.16m × 600.0m`
- **Tile Seam Ownership:** `140` owned • `18` border-neighbor • `754` skyline
- **Sea-Level Elevation (NAVD88):** `7.92m` to `13.41m` (true core slope: `5.49m`)
- **Context Layers:** `53` roads (`nyc_cscl`) • `0` parks/courts • `154` trees • `58` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `158` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `nycha_tower` | 66 |
| `outer_boro_house` | 41 |
| `brownstone_rowhouse` | 11 |
| `tenement_bodega` | 7 |
| `modern_infill` | 7 |
| `commercial_strip` | 7 |
| `industrial_auto` | 6 |
| `prewar_apartment` | 4 |
| `church_civic` | 4 |
| `school_civic` | 4 |
| `gas_station` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `136` (total blind-spot owned: `140`)
- **Storefronts Missing Detected Street-Facing Edge:** `1`

## 3. Special Landmarks Roster

### `gas_station` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 345 SUTTER AVENUE | `G5` | 1968 | 4.21m (1F) | Yes | `owned` | 0 |

### `school_civic` (4)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 589 MOTHER GASTON BLVD | `P8` | 1914 | 10.84m (2F) | No | `owned` | 0 |
| 266 BLAKE AVENUE | `W1` | 1930 | 20.54m (5F) | No | `owned` | 0 |
| 334 SUTTER AVENUE | `Q2` | 1930 | 4.78m (1F) | No | `owned` | 0 |
| 316 LIVONIA AVENUE | `P5` | 1930 | 3.76m (1F) | No | `owned` | 0 |

### `church_civic` (4)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 223 LIVONIA AVENUE | `M1` | 1930 | 10.92m (2F) | No | `neighbor_overlap` | 0 |
| 600 MOTHER GASTON BLVD | `M1` | 1930 | 7.37m (2F) | No | `owned` | 0 |
| 327 POWELL STREET | `M1` | 1930 | 8.04m (2F) | No | `owned` | 0 |
| 580 SACKMAN STREET | `M1` | 1945 | 6.51m (2F) | No | `owned` | 0 |

### `modern_infill` (7)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 682 ROCKAWAY AVENUE | `S9` | 2014 | 16.46m (5F) | Yes | `owned` | 0 |
| 301 POWELL STREET | `C1` | 2005 | 11.58m (4F) | No | `owned` | 0 |
| 603 MOTHER GASTON BLVD | `D3` | 2015 | 39.01m (12F) | No | `owned` | 0 |
| 301A POWELL STREET | `C1` | 2005 | 11.58m (4F) | No | `owned` | 0 |
| 303 POWELL STREET | `D1` | 2023 | 19.2m (6F) | Yes | `owned` | 0 |
| 388 CHRISTOPHER AVENUE | `C1` | 2021 | 12.8m (4F) | No | `owned` | 0 |
| 372 LIVONIA AVENUE | `D1` | 2025 | 35.05m (11F) | No | `owned` | 0 |

### `nycha_tower` (66)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 284 ROCKAWAY AVENUE | `D3` | 1954 | 16.91m (6F) | No | `owned` | 0 |
| 284 ROCKAWAY AVENUE | `D3` | 1954 | 20.63m (6F) | No | `owned` | 0 |
| 373 MOTHER GASTON BLVD | `D3` | 1953 | 9.78m (3F) | No | `owned` | 0 |
| 373 MOTHER GASTON BLVD | `D3` | 1953 | 42.55m (14F) | No | `owned` | 0 |
| 367 POWELL STREET | `D3` | 1958 | 32.36m (10F) | No | `owned` | 0 |
| 619 ROCKAWAY AVENUE | `D3` | 1975 | 17.23m (6F) | No | `owned` | 0 |
| 28 BELMONT AVENUE | `D1` | 1954 | 63.33m (22F) | No | `neighbor_overlap` | 0 |
| 263 LIVONIA AVENUE | `D3` | 1954 | 48.27m (16F) | No | `owned` | 0 |
| 373 MOTHER GASTON BLVD | `D3` | 1953 | 9.72m (3F) | No | `owned` | 0 |
| 373 MOTHER GASTON BLVD | `D3` | 1953 | 42.5m (14F) | No | `owned` | 0 |
| 619 ROCKAWAY AVENUE | `D3` | 1975 | 20.42m (6F) | No | `owned` | 0 |
| 766 BLAKE AVENUE | `D1` | 1958 | 43.39m (14F) | No | `owned` | 0 |
| 263 LIVONIA AVENUE | `D3` | 1954 | 48.89m (16F) | No | `owned` | 0 |
| 430 DUMONT AVENUE | `D3` | 1948 | 43.32m (14F) | No | `owned` | 0 |
| 619 ROCKAWAY AVENUE | `D3` | 1975 | 16.86m (6F) | No | `owned` | 0 |
| 284 ROCKAWAY AVENUE | `D3` | 1954 | 18.04m (6F) | No | `owned` | 0 |
| 766 BLAKE AVENUE | `D1` | 1958 | 9.45m (3F) | No | `owned` | 0 |
| 766 BLAKE AVENUE | `D1` | 1958 | 9.85m (3F) | No | `owned` | 0 |
| 373 MOTHER GASTON BLVD | `D3` | 1953 | 10.51m (3F) | No | `owned` | 0 |
| 430 DUMONT AVENUE | `D3` | 1948 | 9.94m (3F) | No | `owned` | 0 |

### `industrial_auto` (6)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 271 POWELL STREET | `F5` | 1916 | 4.54m (1F) | No | `owned` | 0 |
| 280 JUNIUS STREET | `E9` | 1930 | 4.46m (1F) | No | `owned` | 0 |
| 294 JUNIUS STREET | `E1` | 1930 | 7.0m (2F) | No | `owned` | 0 |
| 276 JUNIUS STREET | `E9` | 1930 | 4.13m (1F) | No | `owned` | 0 |
| 284 JUNIUS STREET | `E9` | 1930 | 3.84m (1F) | No | `owned` | 0 |
| 436 SUTTER AVENUE | `E9` | 1916 | 3.94m (1F) | No | `neighbor_overlap` | 0 |
