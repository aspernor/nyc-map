# NYC 1:1 MLO QA Audit Report — `bk_flatbush` (Brooklyn - Flatbush / Church Ave)
- **Generated (UTC):** 2026-12-01T09:53:35Z
- **Global Origin XY (m):** `[2276.694, -11971.482]` | **Tile Size:** `499.19m × 500.0m`
- **Tile Seam Ownership:** `275` owned • `44` border-neighbor • `576` skyline
- **Sea-Level Elevation (NAVD88):** `11.89m` to `16.46m` (true core slope: `4.57m`)
- **Context Layers:** `39` roads (`nyc_cscl`) • `0` parks/courts • `186` trees • `49` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `319` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `brownstone_rowhouse` | 92 |
| `commercial_strip` | 66 |
| `prewar_apartment` | 60 |
| `outer_boro_house` | 42 |
| `tenement_bodega` | 21 |
| `school_civic` | 11 |
| `church_civic` | 9 |
| `modern_infill` | 7 |
| `postwar_apartment` | 6 |
| `industrial_auto` | 3 |
| `gas_station` | 2 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `267` (total blind-spot owned: `275`)
- **Storefronts Missing Detected Street-Facing Edge:** `2`

## 3. Special Landmarks Roster

### `gas_station` (2)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2193 BEDFORD AVENUE | `G5` | 1931 | 3.0m (1F) | Yes | `neighbor_overlap` | 0 |
| 2193 BEDFORD AVENUE | `G5` | 1931 | 4.19m (1F) | Yes | `neighbor_overlap` | 0 |

### `school_civic` (11)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2212 BEDFORD AVENUE | `W1` | 1904 | 26.29m (5F) | No | `owned` | 0 |
| 24 SNYDER AVENUE | `P9` | 1950 | 4.34m (1F) | No | `owned` | 0 |
| 2212 BEDFORD AVENUE | `W1` | 1904 | 8.91m (5F) | No | `owned` | 0 |
| 29 SNYDER AVENUE | `W9` | 1875 | 16.79m (2F) | No | `owned` | 0 |
| 2256 BEDFORD AVENUE | `W1` | 1991 | 15.48m (4F) | No | `owned` | 0 |
| 2245 BEDFORD AVENUE | `P5` | 1910 | 15.71m (4F) | No | `neighbor_overlap` | 0 |
| 26 SNYDER AVENUE | `P6` | 1917 | 5.15m (1F) | No | `owned` | 0 |
| 2265 BEDFORD AVENUE | `P9` | 1923 | 8.31m (2F) | No | `neighbor_overlap` | 0 |
| 19 SNYDER AVENUE | `W9` | 1928 | 22.75m (6F) | No | `owned` | 0 |
| 2263 BEDFORD AVENUE | `W9` | 1931 | 11.54m (3F) | No | `neighbor_overlap` | 0 |
| 20 LINDEN BOULEVARD | `P8` | 1925 | 10.59m (2F) | No | `owned` | 0 |

### `church_civic` (9)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 890 FLATBUSH AVENUE | `M1` | 1850 | 13.45m (2F) | No | `owned` | 0 |
| 2103 KENMORE TERRACE | `M3` | 1853 | 12.71m (2F) | No | `owned` | 0 |
| 890 FLATBUSH AVENUE | `M1` | 1850 | 3.51m (2F) | No | `owned` | 0 |
| 890 FLATBUSH AVENUE | `M1` | 1850 | 36.82m (2F) | No | `owned` | 0 |
| 973 FLATBUSH AVENUE | `M1` | 1919 | 24.58m (4F) | No | `owned` | 0 |
| 261 EAST 21 STREET | `M1` | 1929 | 19.45m (2F) | No | `owned` | 0 |
| 2251 BEDFORD AVENUE | `M1` | 1910 | 13.11m (2F) | No | `neighbor_overlap` | 0 |
| 2267 CHURCH AVENUE | `M1` | 1931 | 10.34m (2F) | No | `owned` | 0 |
| 2170 BEDFORD AVENUE | `M1` | 1931 | 11.88m (2F) | No | `owned` | 0 |

### `modern_infill` (7)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2242 CHURCH AVENUE | `O5` | 2013 | 15.85m (4F) | Yes | `owned` | 0 |
| 222 EAST 21ST STREET | `RM` | 2019 | 24.38m (9F) | Yes | `owned` | 0 |
| 608 OCEAN AVENUE | `R4` | 2024 | 27.43m (9F) | No | `owned` | 0 |
| 2239 CHURCH AVENUE | `H8` | 2024 | 25.91m (8F) | No | `owned` | 0 |
| 2138 BEDFORD AVENUE | `C1` | 2022 | 15.85m (5F) | No | `owned` | 0 |
| 80 LINDEN BOULEVARD | `D6` | 2023 | 16.76m (8F) | Yes | `neighbor_overlap` | 0 |
| 62 MARTENSE STREET | `C1` | 2024 | 15.24m (4F) | No | `owned` | 0 |

### `postwar_apartment` (6)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 470 OCEAN AVENUE | `D1` | 1949 | 20.03m (6F) | No | `neighbor_overlap` | 0 |
| 570 OCEAN AVENUE | `D1` | 1957 | 20.44m (6F) | No | `owned` | 0 |
| 65 EAST 19 STREET | `D3` | 1963 | 35.12m (10F) | No | `neighbor_overlap` | 0 |
| 630 OCEAN AVENUE | `D3` | 1963 | 36.12m (12F) | No | `neighbor_overlap` | 0 |
| 61 MARTENSE STREET | `R4` | 1953 | 19.95m (6F) | No | `owned` | 0 |
| 22 MARTENSE STREET | `D1` | 1962 | 21.18m (7F) | No | `owned` | 0 |

### `industrial_auto` (3)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2276 BEDFORD AVENUE | `G2` | 1931 | 4.45m (1F) | No | `owned` | 0 |
| 2207 ALBEMARLE ROAD | `E7` | 1930 | 8.9m (2F) | No | `owned` | 0 |
| 2276 BEDFORD AVENUE | `G2` | 1931 | 3.11m (1F) | No | `owned` | 0 |
