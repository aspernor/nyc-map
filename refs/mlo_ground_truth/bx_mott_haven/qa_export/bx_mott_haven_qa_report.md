# NYC 1:1 MLO QA Audit Report — `bx_mott_haven` (Bronx - Mott Haven Houses)
- **Generated (UTC):** 2026-12-02T04:25:54Z
- **Global Origin XY (m):** `[5312.285, 5947.052]` | **Tile Size:** `520.42m × 520.0m`
- **Tile Seam Ownership:** `381` owned • `26` border-neighbor • `481` skyline
- **Sea-Level Elevation (NAVD88):** `4.27m` to `12.19m` (true core slope: `7.92m`)
- **Context Layers:** `150` roads (`osm`) • `12` parks/courts • `264` trees • `59` hydrants • `53` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `407` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `brownstone_rowhouse` | 200 |
| `tenement_bodega` | 52 |
| `outer_boro_house` | 42 |
| `prewar_apartment` | 28 |
| `commercial_strip` | 22 |
| `nycha_tower` | 22 |
| `school_civic` | 20 |
| `church_civic` | 11 |
| `modern_infill` | 6 |
| `industrial_auto` | 3 |
| `postwar_apartment` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `373` (total blind-spot owned: `381`)
- **Storefronts Missing Detected Street-Facing Edge:** `7`

## 3. Special Landmarks Roster

### `school_civic` (20)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| Mott Haven Library (305 ALEXANDER AVENUE) | `P8` | 1905 | 15.72m (3F) | No | `owned` | 0 |
| 296 EAST 140 STREET | `I5` | 1973 | 15.7m (3F) | No | `owned` | 0 |
| Public School Number 40 (468 EAST 140 STREET) | `W1` | 1966 | 13.73m (4F) | No | `neighbor_overlap` | 0 |
| Public School 49 (386 EAST 139 STREET) | `C7` | 1905 | 17.32m (5F) | No | `owned` | 0 |
| 388 WILLIS AVENUE | `W3` | 2001 | 18.78m (4F) | No | `owned` | 0 |
| 2712 3 AVENUE | `W1` | 1958 | 8.87m (3F) | No | `owned` | 0 |
| 416 WILLIS AVENUE | `W9` | 1992 | 6.7m (2F) | No | `owned` | 0 |
| 2712 3 AVENUE | `W1` | 1958 | 12.28m (3F) | No | `owned` | 0 |
| 371 EAST 145 STREET | `P5` | 2001 | 4.1m (1F) | No | `owned` | 0 |
| Brilla College Prep Public Charter School (413 EAST 144 STREET) | `W2` | 1913 | 20.35m (4F) | No | `neighbor_overlap` | 0 |
| 2712 3 AVENUE | `W1` | 1958 | 4.73m (1F) | No | `owned` | 0 |
| 2640 3 AVENUE | `N9` | 1931 | 17.72m (4F) | No | `owned` | 0 |
| 339 MORRIS AVENUE | `W1` | 1972 | 18.36m (4F) | No | `neighbor_overlap` | 0 |
| 337 ALEXANDER AVENUE | `W9` | 1910 | 13.11m (3F) | No | `owned` | 0 |
| 349 EAST 140 STREET | `I5` | 1936 | 15.49m (3F) | No | `owned` | 0 |
| 383 EAST 139 STREET | `W1` | 1965 | 12.69m (3F) | No | `owned` | 0 |
| 340 WILLIS AVENUE | `W9` | 1901 | 12.18m (3F) | No | `owned` | 0 |
| 340 WILLIS AVENUE | `W9` | 1901 | 12.98m (3F) | No | `owned` | 0 |
| 340 WILLIS AVENUE | `W9` | 1901 | 12.79m (3F) | No | `owned` | 0 |
| EAST 139TH STREET | `W9` | 2021 | 26.82m (7F) | No | `owned` | 0 |

### `church_civic` (11)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 230 ALEXANDER AVENUE | `M1` | 1900 | 19.31m (4F) | No | `neighbor_overlap` | 0 |
| 230 ALEXANDER AVENUE | `M1` | 1900 | 39.02m (4F) | No | `owned` | 0 |
| 2612 3 AVENUE | `M1` | 1931 | 4.79m (1F) | No | `owned` | 0 |
| 286 WILLIS AVENUE | `M1` | 1931 | 10.42m (3F) | No | `owned` | 0 |
| 413 EAST 143 STREET | `M1` | 1903 | 15.67m (2F) | No | `owned` | 0 |
| 412 EAST 144 STREET | `M1` | 1910 | 9.09m (2F) | No | `owned` | 0 |
| 2692 3 AVENUE | `M1` | 1931 | 13.22m (2F) | No | `owned` | 0 |
| Tercera Iglesia Bautista (316 ALEXANDER AVENUE) | `M1` | 1902 | 17.04m (2F) | No | `owned` | 0 |
| 423 EAST 141 STREET | `M1` | 1910 | 9.66m (2F) | No | `owned` | 0 |
| 330 WILLIS AVENUE | `M1` | 1925 | 18.98m (4F) | No | `owned` | 0 |
| Saint Peter's Lutheran Church (435 EAST 140 STREET) | `M1` | 1911 | 15.48m (2F) | No | `owned` | 0 |

### `modern_infill` (6)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 338 EAST 139 STREET | `C4` | 2008 | 16.15m (4F) | No | `owned` | 0 |
| 313 ALEXANDER AVENUE | `C3` | 2015 | 14.02m (4F) | No | `owned` | 0 |
| 363 EAST 145 STREET | `C1` | 2021 | 8.12m (4F) | No | `owned` | 0 |
| 318 EAST 141 STREET | `C1` | 2006 | 13.41m (4F) | No | `owned` | 0 |
| 424 EAST 143 STREET | `C7` | 2019 | 16.76m (4F) | Yes | `owned` | 0 |
| 356 WILLIS AVENUE | `C7` | 2015 | 14.02m (4F) | Yes | `owned` | 0 |

### `postwar_apartment` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 271 EAST 138 STREET | `D1` | 1965 | 20.68m (7F) | No | `neighbor_overlap` | 0 |

### `nycha_tower` (22)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 188 LINCOLN AVENUE | `D3` | 1964 | 53.95m (20F) | No | `neighbor_overlap` | 0 |
| 355 EAST 143 STREET | `D6` | 1955 | 53.71m (20F) | No | `owned` | 0 |
| 300 MORRIS AVENUE | `D3` | 1950 | 35.97m (14F) | No | `neighbor_overlap` | 0 |
| 340 ALEXANDER AVENUE | `D3` | 1963 | 52.73m (22F) | No | `owned` | 0 |
| 355 EAST 143 STREET | `D6` | 1955 | 7.07m (2F) | No | `owned` | 0 |
| 340 ALEXANDER AVENUE | `D3` | 1963 | 54.25m (22F) | No | `owned` | 0 |
| 414 MORRIS AVENUE | `D3` | 1950 | 16.76m (5F) | No | `neighbor_overlap` | 0 |
| 300 MORRIS AVENUE | `D3` | 1950 | 17.68m (5F) | No | `owned` | 0 |
| 300 MORRIS AVENUE | `D3` | 1950 | 36.11m (14F) | No | `owned` | 0 |
| 300 MORRIS AVENUE | `D3` | 1950 | 17.98m (5F) | No | `owned` | 0 |
| 300 MORRIS AVENUE | `D3` | 1950 | 35.97m (14F) | No | `owned` | 0 |
| 355 EAST 143 STREET | `D6` | 1955 | 53.93m (20F) | No | `owned` | 0 |
| 300 MORRIS AVENUE | `D3` | 1950 | 40.44m (14F) | No | `owned` | 0 |
| 355 EAST 143 STREET | `D6` | 1955 | 3.46m (1F) | No | `owned` | 0 |
| 414 MORRIS AVENUE | `D3` | 1950 | 34.44m (13F) | No | `owned` | 0 |
| 340 ALEXANDER AVENUE | `D3` | 1963 | 59.74m (22F) | No | `owned` | 0 |
| 300 MORRIS AVENUE | `D3` | 1950 | 16.46m (5F) | No | `owned` | 0 |
| 455 EAST 142ND STREET | `D1` | 2019 | 24.38m (8F) | No | `neighbor_overlap` | 0 |
| 388 EAST 141 STREET | `D1` | 1960 | 53.72m (20F) | No | `owned` | 0 |
| 340 ALEXANDER AVENUE | `D3` | 1963 | 53.34m (22F) | No | `owned` | 0 |

### `industrial_auto` (3)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 333 EAST 139 STREET | `G2` | 1952 | 3.9m (1F) | No | `owned` | 0 |
| 279 EAST 139 STREET | `F5` | 1913 | 9.31m (2F) | No | `neighbor_overlap` | 0 |
| 289 EAST 139 STREET | `G1` | 1931 | 5.3m (2F) | No | `owned` | 0 |
