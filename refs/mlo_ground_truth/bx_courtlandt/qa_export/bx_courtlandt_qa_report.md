# NYC 1:1 MLO QA Audit Report — `bx_courtlandt` (Bronx - Melrose / Courtlandt)
- **Generated (UTC):** 2026-12-01T09:45:16Z
- **Global Origin XY (m):** `[5708.599, 6842.426]` | **Tile Size:** `500.47m × 500.0m`
- **Tile Seam Ownership:** `292` owned • `25` border-neighbor • `433` skyline
- **Sea-Level Elevation (NAVD88):** `5.79m` to `17.68m` (true core slope: `11.89m`)
- **Context Layers:** `77` roads (`nyc_cscl`) • `0` parks/courts • `247` trees • `56` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `317` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `brownstone_rowhouse` | 110 |
| `outer_boro_house` | 53 |
| `tenement_bodega` | 50 |
| `prewar_apartment` | 27 |
| `commercial_strip` | 22 |
| `nycha_tower` | 17 |
| `modern_infill` | 14 |
| `school_civic` | 13 |
| `church_civic` | 7 |
| `industrial_auto` | 4 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `276` (total blind-spot owned: `292`)
- **Storefronts Missing Detected Street-Facing Edge:** `1`

## 3. Special Landmarks Roster

### `school_civic` (13)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 335 EAST 152 STREET | `W1` | 1960 | 11.24m (2F) | No | `owned` | 0 |
| 335 EAST 152 STREET | `W1` | 1960 | 3.2m (1F) | No | `owned` | 0 |
| 750 COURTLANDT AVENUE | `W1` | 1962 | 12.01m (3F) | No | `owned` | 0 |
| 330 EAST 152 STREET | `W1` | 1931 | 16.64m (4F) | No | `owned` | 0 |
| 331 EAST 150 STREET | `I5` | 1971 | 10.49m (2F) | No | `owned` | 0 |
| 734 MELROSE AVENUE | `N2` | 1931 | 14.83m (4F) | No | `owned` | 0 |
| 734 MELROSE AVENUE | `N2` | 1931 | 14.52m (4F) | No | `owned` | 0 |
| 629 COURTLANDT AVENUE | `W1` | 1972 | 12.04m (4F) | No | `owned` | 0 |
| 647 ELTON AVENUE | `W1` | 2024 | 18.29m (5F) | No | `owned` | 0 |
| 419 EAST 155 STREET | `W2` | 1925 | 15.75m (3F) | No | `owned` | 0 |
| 411 EAST 154 STREET | `N9` | 1931 | 3.79m (1F) | No | `owned` | 0 |
| 419 EAST 155 STREET | `W2` | 1925 | 14.13m (3F) | No | `neighbor_overlap` | 0 |
| 411 EAST 154 STREET | `N9` | 1931 | 14.77m (4F) | No | `owned` | 0 |

### `church_civic` (7)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 698 COURTLANDT AVENUE | `M1` | 1931 | 9.81m (2F) | No | `owned` | 0 |
| 316 EAST 151 STREET | `M1` | 1931 | 3.36m (1F) | No | `owned` | 0 |
| 364 EAST 151 STREET | `M1` | 1943 | 28.39m (4F) | No | `neighbor_overlap` | 0 |
| 384 EAST 155 STREET | `M9` | 1931 | 10.14m (2F) | No | `owned` | 0 |
| 685 ELTON AVENUE | `M1` | 1931 | 7.4m (2F) | No | `owned` | 0 |
| 685 ELTON AVENUE | `M1` | 1931 | 4.04m (1F) | No | `owned` | 0 |
| 422 EAST 156 STREET | `M1` | 1901 | 14.78m (2F) | No | `neighbor_overlap` | 0 |

### `modern_infill` (14)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 651 COURTLANDT AVENUE | `C2` | 2006 | 18.18m (4F) | No | `owned` | 0 |
| 367 EAST 154 STREET | `RM` | 2008 | 22.65m (7F) | Yes | `owned` | 0 |
| 706 COURTLANDT AVENUE | `D7` | 2015 | 16.76m (5F) | Yes | `owned` | 0 |
| 366 EAST 155 STREET | `C1` | 2016 | 12.5m (4F) | No | `owned` | 0 |
| 404 EAST 158 STREET | `D7` | 2004 | 26.21m (9F) | Yes | `neighbor_overlap` | 0 |
| 429 EAST 156 STREET | `D1` | 2008 | 13.62m (5F) | No | `neighbor_overlap` | 0 |
| 390 EAST 158 STREET | `RM` | 2008 | 36.42m (11F) | Yes | `neighbor_overlap` | 0 |
| 760 MELROSE AVENUE | `D7` | 2004 | 32.0m (9F) | Yes | `owned` | 0 |
| 404 EAST 158 STREET | `D7` | 2004 | 26.21m (9F) | Yes | `neighbor_overlap` | 0 |
| 418 EAST 153 STREET | `C1` | 2018 | 18.29m (4F) | No | `owned` | 0 |
| 414 EAST 152ND STREET | `RM` | 2023 | 22.86m (8F) | Yes | `owned` | 0 |
| 408 EAST 153RD STREET | `C1` | 2023 | 15.24m (4F) | No | `owned` | 0 |
| 406 EAST 153RD STREET | `C1` | 2023 | 15.24m (4F) | No | `owned` | 0 |
| 681 ELTON AVENUE | `H9` | 2013 | 28.48m (7F) | No | `owned` | 0 |

### `nycha_tower` (17)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 345 EAST 153 STREET | `D3` | 1952 | 37.8m (14F) | No | `owned` | 0 |
| 366 EAST 153 STREET | `D3` | 1973 | 30.01m (11F) | No | `owned` | 0 |
| 345 EAST 153 STREET | `D3` | 1952 | 38.24m (14F) | No | `owned` | 0 |
| 345 EAST 153 STREET | `D3` | 1952 | 38.27m (14F) | No | `neighbor_overlap` | 0 |
| 345 EAST 153 STREET | `D3` | 1952 | 37.39m (14F) | No | `owned` | 0 |
| 345 EAST 153 STREET | `D3` | 1952 | 37.31m (14F) | No | `owned` | 0 |
| 345 EAST 153 STREET | `D3` | 1952 | 38.29m (14F) | No | `owned` | 0 |
| 3050 PARK AVENUE | `D3` | 1960 | 42.55m (16F) | No | `owned` | 0 |
| 3050 PARK AVENUE | `D3` | 1960 | 42.65m (16F) | No | `neighbor_overlap` | 0 |
| 345 EAST 153 STREET | `D3` | 1952 | 11.28m (3F) | No | `owned` | 0 |
| 3050 PARK AVENUE | `D3` | 1960 | 42.22m (16F) | No | `owned` | 0 |
| 3050 PARK AVENUE | `D3` | 1960 | 42.65m (16F) | No | `owned` | 0 |
| 345 EAST 153 STREET | `D3` | 1952 | 37.54m (14F) | No | `owned` | 0 |
| 345 EAST 153 STREET | `D3` | 1952 | 37.97m (14F) | No | `owned` | 0 |
| 737 MELROSE AVENUE | `Y2` | 1992 | 15.82m (3F) | No | `owned` | 0 |
| 370 EAST 152 STREET | `D3` | 1973 | 38.21m (14F) | No | `owned` | 0 |
| 737 MELROSE AVENUE | `Y2` | 1992 | 3.67m (1F) | No | `owned` | 0 |

### `industrial_auto` (4)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 365 EAST 153 STREET | `G1` | 1968 | 4.36m (1F) | No | `owned` | 0 |
| 311 EAST 150 STREET | `E9` | 1931 | 4.52m (2F) | No | `owned` | 0 |
| 341 EAST 150 STREET | `F5` | 1931 | 9.23m (3F) | No | `owned` | 0 |
| 404 EAST 152 STREET | `E9` | 1957 | 9.2m (3F) | No | `owned` | 0 |
