# NYC 1:1 MLO QA Audit Report — `bx_monterey` (Bronx - Twin Parks / Monterey)
- **Generated (UTC):** 2026-12-01T09:46:48Z
- **Global Origin XY (m):** `[7841.945, 10202.842]` | **Tile Size:** `500.7m × 500.0m`
- **Tile Seam Ownership:** `260` owned • `35` border-neighbor • `709` skyline
- **Sea-Level Elevation (NAVD88):** `21.64m` to `33.53m` (true core slope: `11.89m`)
- **Context Layers:** `60` roads (`nyc_cscl`) • `0` parks/courts • `418` trees • `60` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `295` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `outer_boro_house` | 118 |
| `brownstone_rowhouse` | 50 |
| `prewar_apartment` | 47 |
| `tenement_bodega` | 17 |
| `commercial_strip` | 14 |
| `industrial_auto` | 13 |
| `school_civic` | 12 |
| `modern_infill` | 11 |
| `church_civic` | 6 |
| `postwar_apartment` | 4 |
| `gas_station` | 2 |
| `nycha_tower` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `249` (total blind-spot owned: `260`)
- **Storefronts Missing Detected Street-Facing Edge:** `1`

## 3. Special Landmarks Roster

### `gas_station` (2)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 495 EAST 180 STREET | `G4` | 1931 | 4.14m (1F) | Yes | `owned` | 0 |
| 495 EAST 180 STREET | `G4` | 1931 | 3.13m (1F) | Yes | `owned` | 0 |

### `school_civic` (12)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2121 WASHINGTON AVENUE | `P5` | 1996 | 10.92m (3F) | No | `neighbor_overlap` | 0 |
| 4418 3 AVENUE | `I6` | 1992 | 27.85m (7F) | No | `neighbor_overlap` | 0 |
| 4422 3 AVENUE | `I1` | 1943 | 18.59m (8F) | No | `owned` | 0 |
| 4422 3 AVENUE | `I1` | 1943 | 22.72m (8F) | No | `owned` | 0 |
| 4422 3 AVENUE | `I1` | 1943 | 10.05m (3F) | No | `owned` | 0 |
| 4451 3 AVENUE | `I1` | 1911 | 7.85m (2F) | No | `neighbor_overlap` | 0 |
| 2112 QUARRY ROAD | `W1` | 1973 | 4.82m (1F) | No | `owned` | 0 |
| 601 EAST 181 STREET | `Q2` | - | 4.61m (1F) | No | `owned` | 0 |
| 577 EAST 180 STREET | `W1` | 1992 | 23.01m (4F) | No | `owned` | 0 |
| 2070 LAFONTAINE AVENUE | `W1` | 1938 | 4.15m (1F) | No | `owned` | 0 |
| 2070 LAFONTAINE AVENUE | `W1` | 1938 | 23.94m (4F) | No | `owned` | 0 |
| 560 EAST 179 STREET | `W1` | 1914 | 20.19m (4F) | No | `owned` | 0 |

### `church_civic` (6)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 609 EAST 182 STREET | `M1` | 1900 | 9.68m (2F) | No | `owned` | 0 |
| 2084 ARTHUR AVENUE | `M1` | 1915 | 12.81m (3F) | No | `owned` | 0 |
| 616 EAST 180 STREET | `M1` | 1931 | 4.44m (2F) | No | `owned` | 0 |
| 2009 MONTEREY AVENUE | `M1` | 1931 | 8.48m (2F) | No | `neighbor_overlap` | 0 |
| 2047 HUGHES AVENUE | `M1` | 1931 | 3.59m (1F) | No | `owned` | 0 |
| 662 EAST 180 STREET | `M1` | 1931 | 5.63m (2F) | No | `owned` | 0 |

### `modern_infill` (11)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 4439 THIRD AVENUE | `RM` | 2016 | 36.58m (12F) | Yes | `owned` | 0 |
| EAST 182ND STREET | `D7` | 2022 | 25.91m (8F) | Yes | `owned` | 0 |
| 2119 BATHGATE AVENUE | `C1` | 2022 | 15.54m (4F) | No | `owned` | 0 |
| 590 EAST 182 STREET | `D7` | 2021 | 22.86m (7F) | Yes | `owned` | 0 |
| 2176 BATHGATE AVENUE | `D1` | 2024 | 21.03m (7F) | No | `owned` | 0 |
| 2180 ARTHUR AVENUE | `D1` | 2021 | 22.83m (8F) | No | `owned` | 0 |
| 2110 HUGHES AVENUE | `C1` | 2019 | 15.24m (4F) | No | `owned` | 0 |
| 2031 HUGHES AVENUE | `D7` | 2009 | 25.3m (7F) | Yes | `owned` | 0 |
| 2021 ARTHUR AVENUE | `C1` | 2020 | 17.07m (5F) | No | `neighbor_overlap` | 0 |
| 2007 LAFONTAINE AVENUE | `D1` | 2005 | 20.75m (7F) | No | `neighbor_overlap` | 0 |
| 4278 3 AVENUE | `D1` | 2007 | 26.52m (8F) | No | `owned` | 0 |

### `postwar_apartment` (4)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 4415 3 AVENUE | `C1` | 1967 | 11.18m (6F) | No | `owned` | 0 |
| 2080 LAFONTAINE AVENUE | `D1` | 2003 | 26.28m (8F) | No | `owned` | 0 |
| 2120 HUGHES AVENUE | `D3` | 1995 | 22.02m (6F) | No | `owned` | 0 |
| 2111 HUGHES AVENUE | `D3` | 1998 | 17.62m (6F) | No | `owned` | 0 |

### `nycha_tower` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 559 EAST 180 STREET | `D1` | 1973 | 35.55m (10F) | No | `owned` | 0 |

### `industrial_auto` (13)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 4389 3 AVENUE | `G1` | 1930 | 7.37m (2F) | No | `owned` | 0 |
| 2106 WASHINGTON AVENUE | `G1` | 1936 | 3.93m (1F) | No | `owned` | 0 |
| 4400 3 AVENUE | `G1` | 2012 | 22.56m (6F) | No | `owned` | 0 |
| 2114 ARTHUR AVENUE | `E9` | 1962 | 4.86m (1F) | No | `owned` | 0 |
| 4309 3 AVENUE | `G2` | 1931 | 7.67m (2F) | No | `owned` | 0 |
| 4367 3 AVENUE | `E9` | 1931 | 11.67m (2F) | No | `owned` | 0 |
| 551 EAST 179 STREET | `E1` | 1947 | 4.6m (1F) | No | `owned` | 0 |
| 4315 3 AVENUE | `E1` | 1925 | 6.91m (2F) | No | `owned` | 0 |
| 4367 3 AVENUE | `E9` | 1931 | 6.77m (2F) | No | `owned` | 0 |
| 4270 3 AVENUE | `E7` | 1928 | 23.76m (7F) | No | `neighbor_overlap` | 0 |
| 2030 LAFONTAINE AVENUE | `G1` | 1931 | 5.6m (2F) | No | `owned` | 0 |
| 571 EAST 179 STREET | `E1` | 1947 | 7.17m (2F) | No | `owned` | 0 |
| 4292 3 AVENUE | `E1` | 1931 | 6.45m (2F) | No | `owned` | 0 |
