# NYC 1:1 MLO QA Audit Report — `bx_courtlandt` (Bronx - Melrose / Courtlandt)
- **Generated (UTC):** 2026-12-02T04:25:08Z
- **Global Origin XY (m):** `[5607.412, 6941.912]` | **Tile Size:** `500.47m × 500.0m`
- **Tile Seam Ownership:** `164` owned • `22` border-neighbor • `469` skyline
- **Sea-Level Elevation (NAVD88):** `6.1m` to `17.37m` (true core slope: `11.27m`)
- **Context Layers:** `89` roads (`nyc_cscl`) • `0` parks/courts • `186` trees • `43` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `186` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `brownstone_rowhouse` | 61 |
| `tenement_bodega` | 36 |
| `outer_boro_house` | 25 |
| `nycha_tower` | 20 |
| `commercial_strip` | 10 |
| `prewar_apartment` | 10 |
| `modern_infill` | 9 |
| `school_civic` | 7 |
| `church_civic` | 3 |
| `industrial_auto` | 3 |
| `postwar_apartment` | 2 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `161` (total blind-spot owned: `164`)
- **Storefronts Missing Detected Street-Facing Edge:** `1`

## 3. Special Landmarks Roster

### `school_civic` (7)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 629 COURTLANDT AVENUE | `W1` | 1972 | 12.04m (4F) | No | `neighbor_overlap` | 0 |
| 335 EAST 152 STREET | `W1` | 1960 | 11.24m (2F) | No | `owned` | 0 |
| 335 EAST 152 STREET | `W1` | 1960 | 3.2m (1F) | No | `owned` | 0 |
| 750 COURTLANDT AVENUE | `W1` | 1962 | 12.01m (3F) | No | `owned` | 0 |
| 330 EAST 152 STREET | `W1` | 1931 | 16.64m (4F) | No | `owned` | 0 |
| 250 EAST 156 STREET | `W1` | 1970 | 14.34m (4F) | No | `owned` | 0 |
| 730 CONCOURSE VILLAGE W | `W1` | 2007 | 3.05m (1F) | No | `owned` | 0 |

### `church_civic` (3)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 384 EAST 155 STREET | `M9` | 1931 | 10.14m (2F) | No | `owned` | 0 |
| 253 EAST 153 STREET | `M1` | 1911 | 12.24m (4F) | No | `owned` | 0 |
| 698 COURTLANDT AVENUE | `M1` | 1931 | 9.81m (2F) | No | `owned` | 0 |

### `modern_infill` (9)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 408 EAST 153RD STREET | `C1` | 2023 | 15.24m (4F) | No | `owned` | 0 |
| 406 EAST 153RD STREET | `C1` | 2023 | 15.24m (4F) | No | `owned` | 0 |
| 3000 PARK AVENUE | `D7` | 2007 | 29.76m (8F) | Yes | `neighbor_overlap` | 0 |
| 651 COURTLANDT AVENUE | `C2` | 2006 | 18.18m (4F) | No | `owned` | 0 |
| 367 EAST 154 STREET | `RM` | 2008 | 22.65m (7F) | Yes | `owned` | 0 |
| 675 MORRIS AVENUE | `D7` | 2006 | 23.77m (8F) | Yes | `owned` | 0 |
| 655 MORRIS AVENUE | `D7` | 2015 | 42.98m (15F) | Yes | `neighbor_overlap` | 0 |
| 706 COURTLANDT AVENUE | `D7` | 2015 | 16.76m (5F) | Yes | `owned` | 0 |
| 366 EAST 155 STREET | `C1` | 2016 | 12.5m (4F) | No | `owned` | 0 |

### `postwar_apartment` (2)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| EAST 158 STREET | `U6` | - | 67.06m (20F) | No | `neighbor_overlap` | 0 |
| 773 CONCOURSE VILLAGE E | `D4` | 1964 | 66.14m (25F) | Yes | `neighbor_overlap` | 0 |

### `nycha_tower` (20)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 3050 PARK AVENUE | `D3` | 1960 | 42.37m (16F) | No | `owned` | 0 |
| 3050 PARK AVENUE | `D3` | 1960 | 42.29m (16F) | No | `owned` | 0 |
| 3050 PARK AVENUE | `D3` | 1960 | 4.92m (1F) | No | `owned` | 0 |
| 737 MELROSE AVENUE | `Y2` | 1992 | 3.67m (1F) | No | `owned` | 0 |
| 345 EAST 153 STREET | `D3` | 1952 | 37.8m (14F) | No | `owned` | 0 |
| 366 EAST 153 STREET | `D3` | 1973 | 30.01m (11F) | No | `owned` | 0 |
| 345 EAST 153 STREET | `D3` | 1952 | 38.24m (14F) | No | `owned` | 0 |
| 345 EAST 153 STREET | `D3` | 1952 | 38.27m (14F) | No | `owned` | 0 |
| 345 EAST 153 STREET | `D3` | 1952 | 37.39m (14F) | No | `owned` | 0 |
| 345 EAST 153 STREET | `D3` | 1952 | 37.31m (14F) | No | `owned` | 0 |
| 345 EAST 153 STREET | `D3` | 1952 | 38.29m (14F) | No | `owned` | 0 |
| 3050 PARK AVENUE | `D3` | 1960 | 42.55m (16F) | No | `owned` | 0 |
| 3050 PARK AVENUE | `D3` | 1960 | 42.65m (16F) | No | `owned` | 0 |
| 345 EAST 153 STREET | `D3` | 1952 | 11.28m (3F) | No | `owned` | 0 |
| 3050 PARK AVENUE | `D3` | 1960 | 42.22m (16F) | No | `owned` | 0 |
| 3050 PARK AVENUE | `D3` | 1960 | 42.65m (16F) | No | `owned` | 0 |
| 345 EAST 153 STREET | `D3` | 1952 | 37.54m (14F) | No | `owned` | 0 |
| 3050 PARK AVENUE | `D3` | 1960 | 42.2m (16F) | No | `owned` | 0 |
| 345 EAST 153 STREET | `D3` | 1952 | 37.97m (14F) | No | `owned` | 0 |
| 737 MELROSE AVENUE | `Y2` | 1992 | 15.82m (3F) | No | `neighbor_overlap` | 0 |

### `industrial_auto` (3)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 699 MORRIS AVENUE | `G3` | 1966 | 5.49m (2F) | No | `owned` | 0 |
| 365 EAST 153 STREET | `G1` | 1968 | 4.36m (1F) | No | `owned` | 0 |
| 699 MORRIS AVENUE | `G3` | 1966 | 5.18m (1F) | No | `owned` | 0 |
