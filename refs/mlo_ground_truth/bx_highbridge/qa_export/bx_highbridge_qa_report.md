# NYC 1:1 MLO QA Audit Report — `bx_highbridge` (Bronx - Highbridge Gardens)
- **Generated (UTC):** 2026-12-01T09:43:48Z
- **Global Origin XY (m):** `[4814.785, 8666.336]` | **Tile Size:** `520.62m × 520.0m`
- **Tile Seam Ownership:** `191` owned • `18` border-neighbor • `277` skyline
- **Sea-Level Elevation (NAVD88):** `3.66m` to `35.05m` (true core slope: `31.39m`)
- **Context Layers:** `46` roads (`nyc_cscl`) • `0` parks/courts • `346` trees • `56` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `209` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `brownstone_rowhouse` | 75 |
| `prewar_apartment` | 44 |
| `modern_infill` | 21 |
| `tenement_bodega` | 21 |
| `outer_boro_house` | 13 |
| `commercial_strip` | 10 |
| `school_civic` | 7 |
| `nycha_tower` | 6 |
| `industrial_auto` | 4 |
| `church_civic` | 4 |
| `gas_station` | 2 |
| `postwar_apartment` | 2 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `3`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `188` (total blind-spot owned: `191`)
- **Storefronts Missing Detected Street-Facing Edge:** `2`

### Elevation Outliers
| Address | Abs Elev (m) | Neighbor Median (m) | Delta (m) |
| :--- | ---: | ---: | ---: |
| 1065 UNIVERSITY AVENUE | 32.61 | 20.73 | +11.88 |
| MAJ WM DEEGAN BLVD | 3.66 | 28.96 | -25.3 |
| 1001 UNIVERSITY AVENUE | 18.59 | 31.7 | -13.11 |

## 3. Special Landmarks Roster

### `gas_station` (2)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1165 OGDEN AVENUE | `G4` | 1931 | 4.26m (1F) | Yes | `owned` | 0 |
| 1165 OGDEN AVENUE | `G4` | 1931 | 5.18m (1F) | Yes | `owned` | 0 |

### `school_civic` (7)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1110 UNIVERSITY AVENUE | `W1` | 1969 | 7.01m (2F) | No | `owned` | 0 |
| 1082 NELSON AVENUE | `Q2` | 1960 | 4.71m (1F) | No | `owned` | 0 |
| 200 WEST 167 STREET | `W1` | 2011 | 18.3m (4F) | No | `owned` | 0 |
| 1110 UNIVERSITY AVENUE | `W1` | 1969 | 3.35m (1F) | No | `owned` | 0 |
| 1218 OGDEN AVENUE | `I5` | 1931 | 3.58m (1F) | No | `owned` | 0 |
| 1181 NELSON AVENUE | `P5` | 1973 | 13.7m (3F) | No | `owned` | 0 |
| 180 WEST 165 STREET | `W3` | 2013 | 7.62m (2F) | No | `owned` | 0 |

### `church_civic` (4)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1231 UNIVERSITY AVENUE | `M9` | 1925 | 4.95m (1F) | No | `neighbor_overlap` | 0 |
| 91 WEST 166 STREET | `M1` | 1891 | 9.78m (3F) | No | `owned` | 0 |
| 1178 NELSON AVENUE | `M1` | 1936 | 8.66m (2F) | No | `owned` | 0 |
| 1170 NELSON AVENUE | `M1` | 1953 | 9.61m (3F) | No | `owned` | 0 |

### `modern_infill` (21)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 220 WEST 167 STREET | `D1` | 2011 | 21.95m (7F) | No | `neighbor_overlap` | 0 |
| 1073 SUMMIT AVNUE | `D7` | 2011 | 29.26m (10F) | Yes | `owned` | 0 |
| 1209 OGDEN AVENUE | `C3` | 2009 | 15.12m (4F) | No | `owned` | 0 |
| 1102 UNIVERSITY AVENUE | `C1` | 2010 | 10.98m (4F) | No | `owned` | 0 |
| 1072 UNIVERSITY AVENUE | `C1` | 2017 | 15.54m (4F) | No | `owned` | 0 |
| 1060 UNIVERSITY AVENUE | `D1` | 2007 | 17.17m (7F) | No | `owned` | 0 |
| 1200 UNIVERSITY AVENUE | `D1` | 2005 | 18.29m (6F) | No | `owned` | 0 |
| 1084 OGDEN AVENUE | `D1` | 2018 | 21.34m (6F) | No | `owned` | 0 |
| 128 WEST 167TH STREET | `D1` | 2022 | 21.34m (7F) | No | `owned` | 0 |
| 1058 UNIVERSITY AVENUE | `D1` | 2022 | 22.86m (7F) | Yes | `owned` | 0 |
| 1047 OGDEN AVENUE | `D7` | 2022 | 27.74m (7F) | Yes | `owned` | 0 |
| 180 WEST 166 STREET | `C1` | 2022 | 22.86m (5F) | No | `owned` | 0 |
| 1174 OGDEN AVENUE | `D1` | 2022 | 22.86m (7F) | Yes | `owned` | 0 |
| 1209 NELSON AVENUE | `R2` | 2005 | 10.67m (4F) | No | `neighbor_overlap` | 0 |
| 1209 NELSON AVENUE | `R2` | 2005 | 10.67m (4F) | No | `owned` | 0 |
| 1209 NELSON AVENUE | `R2` | 2005 | 10.67m (4F) | No | `owned` | 0 |
| 1209 NELSON AVENUE | `R2` | 2005 | 10.67m (4F) | No | `neighbor_overlap` | 0 |
| 1209 NELSON AVENUE | `R2` | 2005 | 10.67m (4F) | No | `owned` | 0 |
| 1001 UNIVERSITY AVENUE | `D1` | 2004 | 23.61m (8F) | No | `neighbor_overlap` | 0 |
| 1069 ANDERSON AVENUE | `D1` | 2023 | 15.24m (5F) | Yes | `owned` | 0 |

### `postwar_apartment` (2)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1131 OGDEN AVENUE | `D1` | 1947 | 71.15m (26F) | No | `owned` | 0 |
| 1116 WOODYCREST AVENUE | `D6` | 1982 | 19.46m (7F) | Yes | `owned` | 0 |

### `nycha_tower` (6)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1065 UNIVERSITY AVENUE | `D3` | 1953 | 38.97m (14F) | No | `owned` | 0 |
| 1065 UNIVERSITY AVENUE | `D3` | 1953 | 37.38m (14F) | No | `owned` | 0 |
| 1065 UNIVERSITY AVENUE | `D3` | 1953 | 37.17m (14F) | No | `owned` | 0 |
| 1065 UNIVERSITY AVENUE | `D3` | 1953 | 37.61m (14F) | No | `owned` | 0 |
| 1065 UNIVERSITY AVENUE | `D3` | 1953 | 37.59m (14F) | No | `owned` | 0 |
| 1065 UNIVERSITY AVENUE | `D3` | 1953 | 39.21m (14F) | No | `owned` | 0 |

### `industrial_auto` (4)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 133 WEST 167 STREET | `G9` | 1929 | 3.7m (1F) | No | `owned` | 0 |
| 133 WEST 167 STREET | `G9` | 1929 | 3.94m (1F) | No | `owned` | 0 |
| 160 WEST 166 STREET | `G1` | 1931 | 7.68m (2F) | No | `owned` | 0 |
| 133 WEST 167 STREET | `G9` | 1929 | 3.96m (1F) | No | `owned` | 0 |
