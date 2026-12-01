# NYC 1:1 MLO QA Audit Report — `bx_rpt` (Bronx - River Park Towers)
- **Generated (UTC):** 2026-12-01T09:43:14Z
- **Global Origin XY (m):** `[5312.285, 10335.49]` | **Tile Size:** `520.73m × 520.0m`
- **Tile Seam Ownership:** `165` owned • `12` border-neighbor • `260` skyline
- **Sea-Level Elevation (NAVD88):** `1.83m` to `45.72m` (true core slope: `43.89m`)
- **Context Layers:** `125` roads (`nyc_cscl`) • `0` parks/courts • `95` trees • `0` hydrants • `0` POIs
- **Street Photos:** `411` posed cameras (`0` GPS-calibrated) | Years: `{'2017': 32, '2018': 117, '2019': 4, '2020': 90, '2022': 100, '2025': 68}`
- **QA Verification:** `0` verified • `0` needs fix • `177` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `outer_boro_house` | 84 |
| `brownstone_rowhouse` | 51 |
| `prewar_apartment` | 16 |
| `postwar_apartment` | 6 |
| `modern_infill` | 6 |
| `school_civic` | 5 |
| `tenement_bodega` | 4 |
| `church_civic` | 4 |
| `industrial_auto` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `1`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `2`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `54` (total blind-spot owned: `57`)
- **Storefronts Missing Detected Street-Facing Edge:** `0`

### Time-Travel Flagged Buildings
| Address | Archetype | Built | Older Photo Years | Post-Build Photos |
| :--- | :--- | ---: | :--- | ---: |
| 1647 POPHAM AVENUE | `modern_infill` | 2024 | `[2017]` | 0/10 |

### Elevation Outliers
| Address | Abs Elev (m) | Neighbor Median (m) | Delta (m) |
| :--- | ---: | ---: | ---: |
| 1750 SEDGWICK AVENUE | 14.02 | 25.91 | -11.89 |
| 1771 POPHAM AVENUE | 37.19 | 25.3 | +11.89 |

## 3. Special Landmarks Roster

### `school_civic` (5)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| WEST 176 STREET | `Q9` | 1974 | 10.8m (2F) | No | `neighbor_overlap` | 0 |
| WEST 176 STREET | `Q9` | 1974 | 6.1m (2F) | No | `owned` | 0 |
| WEST 176 STREET | `Q9` | 1974 | 7.14m (2F) | No | `owned` | 0 |
| 1771 POPHAM AVENUE | `W1` | 1950 | 5.62m (3F) | No | `neighbor_overlap` | 0 |
| 264 WEST TREMONT AVENUE | `N9` | 1908 | 19.44m (6F) | No | `owned` | 0 |

### `church_civic` (4)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1788 SEDGWICK AVENUE | `M1` | 1900 | 11.83m (4F) | No | `owned` | 3 |
| 1671 MONTGOMERY AVENUE | `M9` | 1905 | 12.77m (2F) | No | `owned` | 10 |
| 1671 MONTGOMERY AVENUE | `M9` | 1905 | 6.37m (2F) | No | `owned` | 10 |
| 1651 POPHAM AVENUE | `M1` | 1930 | 10.29m (2F) | No | `owned` | 10 |

### `modern_infill` (6)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1819 SEDGWICK AVENUE | `D1` | 2021 | 15.24m (5F) | No | `owned` | 0 |
| 1645 POPHAM AVENUE | `C1` | 2016 | 14.02m (4F) | No | `neighbor_overlap` | 10 |
| 1632 UNDERCLIFF AVENUE | `D1` | 2007 | 21.95m (8F) | No | `owned` | 0 |
| 1650 UNDERCLIFF AVENUE | `D7` | 2013 | 25.07m (8F) | Yes | `owned` | 4 |
| 1610 SEDGWICK AVENUE | `D7` | 2011 | 26.52m (9F) | Yes | `owned` | 2 |
| 1647 POPHAM AVENUE | `D3` | 2024 | 19.81m (6F) | No | `owned` | 10 |

### `postwar_apartment` (6)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 16 RICHMAN PLAZA | `D6` | 1973 | 137.16m (44F) | Yes | `owned` | 0 |
| 16 RICHMAN PLAZA | `D6` | 1973 | 121.01m (44F) | Yes | `owned` | 0 |
| 16 RICHMAN PLAZA | `D6` | 1973 | 121.31m (44F) | Yes | `owned` | 0 |
| 16 RICHMAN PLAZA | `D6` | 1973 | 137.16m (44F) | Yes | `owned` | 0 |
| 1750 SEDGWICK AVENUE | `D3` | 1974 | 51.65m (20F) | Yes | `owned` | 7 |
| 1655 UNDERCLIFF AVENUE | `D3` | 1967 | 41.82m (18F) | Yes | `owned` | 1 |

### `industrial_auto` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1828 CEDAR AVENUE | `F5` | 1930 | 7.1m (2F) | No | `owned` | 2 |
