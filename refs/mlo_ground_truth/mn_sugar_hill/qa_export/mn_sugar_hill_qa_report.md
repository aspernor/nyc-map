# NYC 1:1 MLO QA Audit Report — `mn_sugar_hill` (Harlem - Sugar Hill)
- **Generated (UTC):** 2026-12-01T09:47:14Z
- **Global Origin XY (m):** `[3524.659, 7914.664]` | **Tile Size:** `500.54m × 500.0m`
- **Tile Seam Ownership:** `362` owned • `22` border-neighbor • `489` skyline
- **Sea-Level Elevation (NAVD88):** `27.13m` to `45.11m` (true core slope: `17.98m`)
- **Context Layers:** `212` roads (`osm`) • `8` parks/courts • `415` trees • `66` hydrants • `42` POIs
- **Street Photos:** `452` posed cameras (`0` GPS-calibrated) | Years: `{'2016': 209, '2018': 81, '2020': 120, '2023': 42}`
- **QA Verification:** `0` verified • `0` needs fix • `384` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `brownstone_rowhouse` | 176 |
| `prewar_apartment` | 111 |
| `tenement_bodega` | 48 |
| `church_civic` | 18 |
| `school_civic` | 11 |
| `modern_infill` | 8 |
| `postwar_apartment` | 5 |
| `commercial_strip` | 3 |
| `gas_station` | 2 |
| `outer_boro_house` | 1 |
| `industrial_auto` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `2`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `252` (total blind-spot owned: `253`)
- **Storefronts Missing Detected Street-Facing Edge:** `0`

### Time-Travel Flagged Buildings
| Address | Archetype | Built | Older Photo Years | Post-Build Photos |
| :--- | :--- | ---: | :--- | ---: |
| 1871 AMSTERDAM AVENUE | `modern_infill` | 2025 | `[2016, 2020]` | 0/10 |
| 1867 AMSTERDAM AVENUE | `modern_infill` | 2025 | `[2016, 2020]` | 0/10 |

## 3. Special Landmarks Roster

### `gas_station` (2)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 800 ST NICHOLAS AVENUE | `G4` | 1963 | 4.21m (1F) | Yes | `owned` | 0 |
| 89 ST NICHOLAS PLACE | `G4` | 1920 | 4.58m (1F) | Yes | `owned` | 0 |

### `school_civic` (11)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| P.S. 28 - The Wright Brothers School (1921 AMSTERDAM AVENUE) | `W1` | 1959 | 12.59m (3F) | No | `owned` | 10 |
| Wimpy's (1820 AMSTERDAM AVENUE) | `W9` | 1886 | 17.95m (4F) | No | `owned` | 10 |
| 526 WEST 152 STREET | `I7` | 1950 | 21.43m (6F) | No | `owned` | 0 |
| 505 WEST 152 STREET | `W1` | 2008 | 12.79m (4F) | No | `owned` | 3 |
| 508 WEST 153 STREET | `W1` | 1938 | 18.45m (4F) | No | `owned` | 0 |
| P.S. / I.S. 210 - Twenty-first Century Academy for Community Leadership (501 WEST 152 STREET) | `W1` | 2005 | 31.35m (5F) | No | `owned` | 10 |
| 1841 AMSTERDAM AVENUE | `Q2` | - | 4.88m (1F) | No | `owned` | 10 |
| 539 WEST 152 STREET | `N1` | 1926 | 22.56m (4F) | No | `owned` | 0 |
| 1921 AMSTERDAM AVENUE | `W1` | 1959 | 4.67m (1F) | No | `owned` | 10 |
| 454 WEST 155 STREET | `P2` | 1925 | 21.03m (5F) | No | `owned` | 10 |
| Wilson Major Morris Community Center (455 WEST 152 STREET) | `P5` | 1970 | 9.81m (2F) | No | `owned` | 0 |

### `church_civic` (18)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 550 WEST 155 STREET | `M1` | 1914 | 35.17m (3F) | No | `neighbor_overlap` | 0 |
| Holy Fathers Russian Orthodox Church (526 WEST 153 STREET) | `M1` | 1962 | 10.6m (3F) | No | `owned` | 0 |
| 1854 AMSTERDAM AVENUE | `M9` | 1872 | 18.18m (4F) | No | `owned` | 10 |
| 1868 AMSTERDAM AVENUE | `M3` | 1926 | 12.29m (3F) | No | `owned` | 10 |
| 506 WEST 153 STREET | `M3` | 1926 | 12.16m (3F) | No | `owned` | 4 |
| Saint Luke Church (1870 AMSTERDAM AVENUE) | `M1` | 1900 | 20.42m (6F) | No | `owned` | 10 |
| Saint Catherine of Genoa Catholic Church (504 WEST 153 STREET) | `M1` | 1899 | 12.82m (4F) | No | `owned` | 6 |
| 1801 AMSTERDAM AVENUE | `M1` | 1930 | 20.15m (3F) | No | `owned` | 10 |
| Church of the Crucifixion (451 WEST 149 STREET) | `M1` | 1967 | 12.77m (3F) | No | `owned` | 0 |
| 451 WEST 149 STREET | `M1` | 1967 | 7.17m (3F) | No | `owned` | 0 |
| 411 WEST 154 STREET | `M1` | 1884 | 14.06m (3F) | No | `owned` | 0 |
| 419 WEST 150 STREET | `M1` | 1980 | 7.47m (2F) | No | `owned` | 0 |
| 1889 AMSTERDAM AVENUE | `M1` | 1967 | 6.07m (2F) | No | `owned` | 10 |
| 922 ST NICHOLAS AVENUE | `M1` | 1910 | 12.94m (4F) | No | `owned` | 7 |
| 450 WEST 150 STREET | `M4` | 2010 | 18.63m (4F) | No | `owned` | 0 |
| 876 ST NICHOLAS AVENUE | `M9` | 1974 | 10.61m (2F) | No | `owned` | 0 |
| Saint John's Baptist Church (454 WEST 152 STREET) | `C6` | 1906 | 18.18m (5F) | No | `owned` | 0 |
| 448 WEST 152 STREET | `M1` | 1887 | 13.74m (2F) | No | `owned` | 0 |

### `modern_infill` (8)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| Perch Harlem (542 WEST 153 STREET) | `D1` | 2015 | 23.16m (7F) | No | `owned` | 0 |
| 415 WEST 150 STREET | `D7` | 2007 | 26.56m (7F) | Yes | `owned` | 0 |
| 461 WEST 150 STREET | `R4` | 2011 | 19.51m (6F) | No | `owned` | 0 |
| 847 ST. NICHOLAS AVENUE | `RM` | 2017 | 20.42m (7F) | Yes | `owned` | 0 |
| 400 WEST 155 STREET | `RM` | 2014 | 40.54m (12F) | Yes | `owned` | 9 |
| 461 CONVENT AVENUE | `D1` | 2021 | 19.81m (8F) | No | `owned` | 0 |
| 1871 AMSTERDAM AVENUE | `D6` | 2025 | 24.38m (7F) | Yes | `owned` | 10 |
| 1867 AMSTERDAM AVENUE | `D6` | 2025 | 23.77m (7F) | Yes | `owned` | 10 |

### `postwar_apartment` (5)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 506 WEST 150 STREET | `C1` | 1950 | 21.26m (6F) | No | `owned` | 7 |
| 1821 AMSTERDAM AVENUE | `D3` | 1984 | 28.04m (7F) | No | `owned` | 10 |
| 441 CONVENT AVENUE | `R4` | 1951 | 19.54m (6F) | Yes | `neighbor_overlap` | 0 |
| 1901 AMSTERDAM AVENUE | `D3` | 1961 | 64.58m (20F) | No | `owned` | 10 |
| Prince Hall Plaza (458 WEST 155 STREET) | `D3` | 1988 | 33.26m (12F) | No | `owned` | 10 |

### `industrial_auto` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| Extra Space Storage (465 WEST 150 STREET) | `E7` | 1910 | 29.14m (7F) | No | `owned` | 0 |
