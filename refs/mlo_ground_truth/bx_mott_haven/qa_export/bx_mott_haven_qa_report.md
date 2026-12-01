# NYC 1:1 MLO QA Audit Report — `bx_mott_haven` (Bronx - Mott Haven Houses)
- **Generated (UTC):** 2026-12-01T09:45:45Z
- **Global Origin XY (m):** `[5421.904, 5847.566]` | **Tile Size:** `520.41m × 520.0m`
- **Tile Seam Ownership:** `434` owned • `29` border-neighbor • `536` skyline
- **Sea-Level Elevation (NAVD88):** `3.35m` to `12.5m` (true core slope: `9.15m`)
- **Context Layers:** `150` roads (`osm`) • `12` parks/courts • `305` trees • `57` hydrants • `53` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `463` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `brownstone_rowhouse` | 210 |
| `outer_boro_house` | 86 |
| `tenement_bodega` | 52 |
| `prewar_apartment` | 41 |
| `school_civic` | 25 |
| `nycha_tower` | 15 |
| `commercial_strip` | 15 |
| `church_civic` | 9 |
| `modern_infill` | 6 |
| `postwar_apartment` | 3 |
| `industrial_auto` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `430` (total blind-spot owned: `434`)
- **Storefronts Missing Detected Street-Facing Edge:** `0`

## 3. Special Landmarks Roster

### `school_civic` (25)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| Mott Haven Library (305 ALEXANDER AVENUE) | `P8` | 1905 | 15.72m (3F) | No | `neighbor_overlap` | 0 |
| 388 WILLIS AVENUE | `W3` | 2001 | 18.78m (4F) | No | `owned` | 0 |
| 2712 3 AVENUE | `W1` | 1958 | 8.87m (3F) | No | `owned` | 0 |
| 416 WILLIS AVENUE | `W9` | 1992 | 6.7m (2F) | No | `owned` | 0 |
| 2712 3 AVENUE | `W1` | 1958 | 12.28m (3F) | No | `neighbor_overlap` | 0 |
| Saint Pius V Roman Catholic Church (416 EAST 145TH STREET) | `W9` | 1907 | 13.93m (2F) | No | `owned` | 0 |
| Brilla College Prep Public Charter School (413 EAST 144 STREET) | `W2` | 1913 | 20.35m (4F) | No | `owned` | 0 |
| 416 EAST 145TH STREET | `W9` | 1907 | 15.85m (2F) | No | `owned` | 0 |
| 2640 3 AVENUE | `N9` | 1931 | 17.72m (4F) | No | `owned` | 0 |
| 337 ALEXANDER AVENUE | `W9` | 1910 | 13.11m (3F) | No | `owned` | 0 |
| Junior High School 30 (452 EAST 142 STREET) | `W1` | 1957 | 14.84m (4F) | No | `owned` | 0 |
| 304 BROOK AVENUE | `W1` | 1961 | 14.71m (4F) | No | `neighbor_overlap` | 0 |
| 468 EAST 140 STREET | `W1` | 1966 | 3.96m (1F) | No | `owned` | 0 |
| 349 EAST 140 STREET | `I5` | 1936 | 15.49m (3F) | No | `owned` | 0 |
| 383 EAST 139 STREET | `W1` | 1965 | 12.69m (3F) | No | `owned` | 0 |
| 340 WILLIS AVENUE | `W9` | 1901 | 12.18m (3F) | No | `owned` | 0 |
| 340 WILLIS AVENUE | `W9` | 1901 | 12.98m (3F) | No | `owned` | 0 |
| Public School 49 (386 EAST 139 STREET) | `C7` | 1905 | 17.32m (5F) | No | `owned` | 0 |
| 340 WILLIS AVENUE | `W9` | 1901 | 12.79m (3F) | No | `owned` | 0 |
| EAST 139TH STREET | `W9` | 2021 | 26.82m (7F) | No | `owned` | 0 |

### `church_civic` (9)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 413 EAST 143 STREET | `M1` | 1903 | 15.67m (2F) | No | `owned` | 0 |
| 414 EAST 145 STREET | `M4` | 1907 | 16.42m (4F) | No | `owned` | 0 |
| 412 EAST 144 STREET | `M1` | 1910 | 9.09m (2F) | No | `owned` | 0 |
| 471 EAST 142 STREET | `M1` | 1990 | 8.3m (2F) | No | `owned` | 0 |
| Tercera Iglesia Bautista (316 ALEXANDER AVENUE) | `M1` | 1902 | 17.04m (2F) | No | `owned` | 0 |
| 423 EAST 141 STREET | `M1` | 1910 | 9.66m (2F) | No | `owned` | 0 |
| 286 WILLIS AVENUE | `M1` | 1931 | 10.42m (3F) | No | `owned` | 0 |
| 330 WILLIS AVENUE | `M1` | 1925 | 18.98m (4F) | No | `owned` | 0 |
| Saint Peter's Lutheran Church (435 EAST 140 STREET) | `M1` | 1911 | 15.48m (2F) | No | `owned` | 0 |

### `modern_infill` (6)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 338 EAST 139 STREET | `C4` | 2008 | 16.15m (4F) | No | `neighbor_overlap` | 0 |
| 313 ALEXANDER AVENUE | `C3` | 2015 | 14.02m (4F) | No | `owned` | 0 |
| 318 EAST 141 STREET | `C1` | 2006 | 13.41m (4F) | No | `neighbor_overlap` | 0 |
| 462 EAST 144 STREET | `D1` | 2013 | 19.47m (6F) | No | `neighbor_overlap` | 0 |
| 424 EAST 143 STREET | `C7` | 2019 | 16.76m (4F) | Yes | `owned` | 0 |
| 356 WILLIS AVENUE | `C7` | 2015 | 14.02m (4F) | Yes | `owned` | 0 |

### `postwar_apartment` (3)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 489 EAST 142 STREET | `D3` | 1973 | 19.75m (6F) | No | `owned` | 0 |
| 489 EAST 142 STREET | `D3` | 1973 | 19.5m (6F) | No | `neighbor_overlap` | 0 |
| 455 EAST 138 STREET | `D1` | 1983 | 17.46m (6F) | No | `owned` | 0 |

### `nycha_tower` (15)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 175 WILLIS AVENUE | `D1` | 1961 | 53.26m (19F) | No | `neighbor_overlap` | 0 |
| 355 EAST 143 STREET | `D6` | 1955 | 53.71m (20F) | No | `owned` | 0 |
| 340 ALEXANDER AVENUE | `D3` | 1963 | 52.73m (22F) | No | `owned` | 0 |
| 355 EAST 143 STREET | `D6` | 1955 | 7.07m (2F) | No | `owned` | 0 |
| 340 ALEXANDER AVENUE | `D3` | 1963 | 54.25m (22F) | No | `owned` | 0 |
| 355 EAST 143 STREET | `D6` | 1955 | 53.93m (20F) | No | `owned` | 0 |
| 355 EAST 143 STREET | `D6` | 1955 | 3.46m (1F) | No | `owned` | 0 |
| 340 ALEXANDER AVENUE | `D3` | 1963 | 59.74m (22F) | No | `owned` | 0 |
| 300 MORRIS AVENUE | `D3` | 1950 | 16.46m (5F) | No | `owned` | 0 |
| 455 EAST 142ND STREET | `D1` | 2019 | 24.38m (8F) | No | `owned` | 0 |
| 388 EAST 141 STREET | `D1` | 1960 | 53.72m (20F) | No | `owned` | 0 |
| 340 ALEXANDER AVENUE | `D3` | 1963 | 53.34m (22F) | No | `owned` | 0 |
| 340 ALEXANDER AVENUE | `D3` | 1963 | 53.64m (22F) | No | `owned` | 0 |
| 388 EAST 141 STREET | `D1` | 1960 | 3.0m (1F) | No | `owned` | 0 |
| 175 WILLIS AVENUE | `D1` | 1961 | 50.79m (19F) | No | `owned` | 0 |

### `industrial_auto` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 333 EAST 139 STREET | `G2` | 1952 | 3.9m (1F) | No | `owned` | 0 |
