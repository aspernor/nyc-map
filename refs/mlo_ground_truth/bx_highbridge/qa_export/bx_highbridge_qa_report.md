# NYC 1:1 MLO QA Audit Report — `bx_highbridge` (Bronx - Highbridge Gardens)
- **Generated (UTC):** 2026-12-02T04:26:25Z
- **Global Origin XY (m):** `[4696.735, 8765.822]` | **Tile Size:** `520.62m × 520.0m`
- **Tile Seam Ownership:** `84` owned • `12` border-neighbor • `282` skyline
- **Sea-Level Elevation (NAVD88):** `2.44m` to `34.44m` (true core slope: `32.0m`)
- **Context Layers:** `31` roads (`nyc_cscl`) • `0` parks/courts • `185` trees • `34` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `96` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `brownstone_rowhouse` | 28 |
| `prewar_apartment` | 20 |
| `modern_infill` | 11 |
| `tenement_bodega` | 9 |
| `outer_boro_house` | 9 |
| `nycha_tower` | 6 |
| `commercial_strip` | 5 |
| `school_civic` | 3 |
| `gas_station` | 2 |
| `church_civic` | 1 |
| `industrial_auto` | 1 |
| `postwar_apartment` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `5`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `82` (total blind-spot owned: `84`)
- **Storefronts Missing Detected Street-Facing Edge:** `1`

### Elevation Outliers
| Address | Abs Elev (m) | Neighbor Median (m) | Delta (m) |
| :--- | ---: | ---: | ---: |
| 1065 UNIVERSITY AVENUE | 32.61 | 20.73 | +11.88 |
| 1261 MERRIAM AVENUE | 34.44 | 23.77 | +10.67 |
| MAJ WM DEEGAN BLVD | 3.66 | 23.47 | -19.81 |
| MAJ WM DEEGAN BLVD | 2.74 | 23.47 | -20.73 |
| MAJ WM DEEGAN BLVD | 2.44 | 23.47 | -21.03 |

## 3. Special Landmarks Roster

### `gas_station` (2)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1165 OGDEN AVENUE | `G4` | 1931 | 4.26m (1F) | Yes | `owned` | 0 |
| 1165 OGDEN AVENUE | `G4` | 1931 | 5.18m (1F) | Yes | `owned` | 0 |

### `school_civic` (3)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1110 UNIVERSITY AVENUE | `W1` | 1969 | 7.01m (2F) | No | `owned` | 0 |
| 200 WEST 167 STREET | `W1` | 2011 | 18.3m (4F) | No | `owned` | 0 |
| 1110 UNIVERSITY AVENUE | `W1` | 1969 | 3.35m (1F) | No | `owned` | 0 |

### `church_civic` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1231 UNIVERSITY AVENUE | `M9` | 1925 | 4.95m (1F) | No | `owned` | 0 |

### `modern_infill` (11)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 220 WEST 167 STREET | `D1` | 2011 | 21.95m (7F) | No | `owned` | 0 |
| 237 WEST 167 STREET | `D1` | 2018 | 22.56m (8F) | No | `owned` | 0 |
| 1073 SUMMIT AVNUE | `D7` | 2011 | 29.26m (10F) | Yes | `owned` | 0 |
| 1209 OGDEN AVENUE | `C3` | 2009 | 15.12m (4F) | No | `neighbor_overlap` | 0 |
| 1102 UNIVERSITY AVENUE | `C1` | 2010 | 10.98m (4F) | No | `owned` | 0 |
| 1072 UNIVERSITY AVENUE | `C1` | 2017 | 15.54m (4F) | No | `owned` | 0 |
| 240 WEST 167 STREET | `D7` | 2013 | 30.48m (11F) | Yes | `owned` | 0 |
| 1200 UNIVERSITY AVENUE | `D1` | 2005 | 18.29m (6F) | No | `owned` | 0 |
| 1084 OGDEN AVENUE | `D1` | 2018 | 21.34m (6F) | No | `owned` | 0 |
| 180 WEST 166 STREET | `C1` | 2022 | 22.86m (5F) | No | `owned` | 0 |
| 1174 OGDEN AVENUE | `D1` | 2022 | 22.86m (7F) | Yes | `neighbor_overlap` | 0 |

### `postwar_apartment` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1131 OGDEN AVENUE | `D1` | 1947 | 71.15m (26F) | No | `owned` | 0 |

### `nycha_tower` (6)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1065 UNIVERSITY AVENUE | `D3` | 1953 | 38.97m (14F) | No | `owned` | 0 |
| 1065 UNIVERSITY AVENUE | `D3` | 1953 | 37.38m (14F) | No | `owned` | 0 |
| 1065 UNIVERSITY AVENUE | `D3` | 1953 | 37.17m (14F) | No | `owned` | 0 |
| 1065 UNIVERSITY AVENUE | `D3` | 1953 | 37.61m (14F) | No | `owned` | 0 |
| 1065 UNIVERSITY AVENUE | `D3` | 1953 | 37.59m (14F) | No | `owned` | 0 |
| 1065 UNIVERSITY AVENUE | `D3` | 1953 | 39.21m (14F) | No | `owned` | 0 |

### `industrial_auto` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 160 WEST 166 STREET | `G1` | 1931 | 7.68m (2F) | No | `owned` | 0 |
