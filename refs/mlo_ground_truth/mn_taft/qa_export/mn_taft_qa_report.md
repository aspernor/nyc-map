# NYC 1:1 MLO QA Audit Report — `mn_taft` (East Harlem - Senator Robert A. Taft Houses)
- **Generated (UTC):** 2026-12-02T04:22:34Z
- **Global Origin XY (m):** `[3313.854, 4476.87]` | **Tile Size:** `560.34m × 560.0m`
- **Tile Seam Ownership:** `160` owned • `20` border-neighbor • `426` skyline
- **Sea-Level Elevation (NAVD88):** `0.91m` to `11.58m` (true core slope: `10.67m`)
- **Context Layers:** `108` roads (`nyc_cscl`) • `0` parks/courts • `367` trees • `93` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `180` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `brownstone_rowhouse` | 36 |
| `tenement_bodega` | 34 |
| `nycha_tower` | 31 |
| `modern_infill` | 26 |
| `prewar_apartment` | 18 |
| `postwar_apartment` | 12 |
| `commercial_strip` | 11 |
| `school_civic` | 7 |
| `church_civic` | 5 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `157` (total blind-spot owned: `160`)
- **Storefronts Missing Detected Street-Facing Edge:** `1`

## 3. Special Landmarks Roster

### `school_civic` (7)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1713 MADISON AVENUE | `W9` | 2019 | 19.81m (4F) | No | `owned` | 0 |
| 7 WEST 111 STREET | `W1` | 1967 | 13.24m (4F) | No | `neighbor_overlap` | 0 |
| 115 EAST 111 STREET | `W1` | 1926 | 27.13m (5F) | No | `owned` | 0 |
| 7 EAST 116 STREET | `I7` | 1998 | 22.89m (8F) | No | `owned` | 0 |
| 124 EAST 112 STREET | `N2` | 1930 | 23.67m (7F) | No | `owned` | 0 |
| MADISON AVENUE | `QG` | - | 3.35m (1F) | No | `owned` | 0 |
| EAST 111 STREET | `QG` | - | 3.66m (1F) | No | `owned` | 0 |

### `church_civic` (5)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1761 MADISON AVENUE | `M1` | 1966 | 3.84m (1F) | No | `owned` | 0 |
| 29 WEST 115 STREET | `M1` | 1900 | 17.68m (4F) | No | `owned` | 0 |
| 1421 5 AVENUE | `M1` | 1912 | 18.22m (5F) | No | `owned` | 0 |
| 1765 MADISON AVENUE | `M1` | 1922 | 12.64m (2F) | No | `owned` | 0 |
| 6 WEST 111 STREET | `M1` | 1940 | 16.17m (3F) | No | `neighbor_overlap` | 0 |

### `modern_infill` (26)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1652 PARK AVENUE | `D3` | 2004 | 16.57m (6F) | No | `owned` | 0 |
| 40 WEST 116 STREET | `RM` | 2006 | 43.59m (12F) | Yes | `owned` | 0 |
| 55 EAST 115 STREET | `RM` | 2009 | 25.3m (7F) | Yes | `owned` | 0 |
| 1770 MADISON AVENUE | `RM` | 2014 | 28.35m (8F) | Yes | `owned` | 0 |
| 1429 5 AVENUE | `D7` | 2004 | 16.65m (6F) | Yes | `neighbor_overlap` | 0 |
| 91 EAST 116 STREET | `D6` | 2004 | 15.11m (5F) | Yes | `owned` | 0 |
| 60 EAST 112TH STREET | `RM` | 2020 | 60.35m (15F) | Yes | `owned` | 0 |
| 50 EAST 112TH STREET | `RM` | 2022 | 124.6m (34F) | Yes | `owned` | 0 |
| 1640 PARK AVENUE | `D7` | 2022 | 28.65m (9F) | Yes | `owned` | 0 |
| 77 EAST 110 STREET | `RM` | 2013 | 25.91m (9F) | Yes | `neighbor_overlap` | 0 |
| 64 EAST 111 STREET | `D4` | 2011 | 38.89m (12F) | Yes | `owned` | 0 |
| 1663 MADISON AVENUE | `D6` | 2010 | 21.03m (7F) | Yes | `owned` | 0 |
| 138 EAST 112 STREET | `D3` | 2004 | 17.98m (7F) | No | `owned` | 0 |
| 138 EAST 112 STREET | `D3` | 2004 | 20.73m (7F) | No | `owned` | 0 |
| 1405 5 AVENUE | `RM` | 2009 | 29.57m (8F) | Yes | `owned` | 0 |
| 55 EAST 110 STREET | `H8` | 2004 | 19.06m (5F) | No | `owned` | 0 |
| 1516 PARK AVENUE | `D7` | 2020 | 25.91m (11F) | Yes | `neighbor_overlap` | 0 |
| BIN 1091082 | `` | 2021 | 33.22m (10F) | No | `owned` | 0 |
| 1661 MADISON AVENUE | `D7` | 2022 | 24.38m (7F) | Yes | `owned` | 0 |
| 71 EAST 110 STREET | `D3` | 2014 | 22.25m (7F) | No | `neighbor_overlap` | 0 |

### `postwar_apartment` (12)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1400 5 AVENUE | `RM` | 2003 | 29.26m (8F) | Yes | `owned` | 0 |
| 1309 5 AVENUE | `D7` | 1974 | 100.86m (34F) | Yes | `owned` | 0 |
| 5 WEST 116 STREET | `D1` | 1983 | 16.46m (6F) | Yes | `neighbor_overlap` | 0 |
| 1325 FIFTH AVENUE | `RM` | 1989 | 23.47m (6F) | Yes | `owned` | 0 |
| 1760 MADISON AVENUE | `D3` | 1985 | 20.84m (7F) | No | `owned` | 0 |
| 1680 MADISON AVENUE | `D1` | 1982 | 25.72m (7F) | No | `owned` | 0 |
| 1787 MADISON AVENUE | `RM` | 2003 | 25.3m (8F) | Yes | `owned` | 0 |
| 62 EAST 117 STREET | `D9` | 2001 | 16.33m (6F) | No | `owned` | 0 |
| 1309 5 AVENUE | `D7` | 1974 | 100.7m (34F) | Yes | `owned` | 0 |
| 75 EAST 116 STREET | `D6` | 2000 | 16.44m (6F) | Yes | `owned` | 0 |
| 1330 FIFTH AVENUE | `RM` | 1989 | 23.16m (6F) | Yes | `owned` | 0 |
| 1309 5 AVENUE | `D7` | 1974 | 39.92m (12F) | Yes | `owned` | 0 |

### `nycha_tower` (31)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 90 LENOX AVENUE | `D9` | 1954 | 37.15m (13F) | No | `owned` | 0 |
| 90 LENOX AVENUE | `D9` | 1954 | 40.7m (13F) | No | `neighbor_overlap` | 0 |
| 1337 5 AVENUE | `D9` | 1959 | 3.93m (1F) | No | `owned` | 0 |
| 1337 5 AVENUE | `D9` | 1959 | 4.29m (1F) | No | `owned` | 0 |
| 1844 LEXINGTON AVENUE | `D9` | 1947 | 43.42m (14F) | No | `owned` | 0 |
| 1337 5 AVENUE | `D9` | 1959 | 55.9m (19F) | No | `owned` | 0 |
| 1772 MADISON AVENUE | `D6` | 1973 | 17.98m (5F) | No | `owned` | 0 |
| 1735 MADISON AVENUE | `D3` | 1961 | 56.12m (19F) | No | `owned` | 0 |
| 1844 LEXINGTON AVENUE | `D9` | 1947 | 43.49m (14F) | No | `owned` | 0 |
| 1337 5 AVENUE | `D9` | 1959 | 50.59m (19F) | No | `owned` | 0 |
| 1844 LEXINGTON AVENUE | `D9` | 1947 | 50.33m (14F) | No | `owned` | 0 |
| 1337 5 AVENUE | `D9` | 1959 | 56.32m (19F) | No | `owned` | 0 |
| 1844 LEXINGTON AVENUE | `D9` | 1947 | 43.13m (14F) | No | `owned` | 0 |
| 90 LENOX AVENUE | `D9` | 1954 | 42.19m (13F) | No | `owned` | 0 |
| 1735 MADISON AVENUE | `D3` | 1961 | 56.3m (19F) | No | `owned` | 0 |
| 1844 LEXINGTON AVENUE | `D9` | 1947 | 42.06m (14F) | No | `owned` | 0 |
| 1735 MADISON AVENUE | `D3` | 1961 | 55.72m (19F) | No | `owned` | 0 |
| 1735 MADISON AVENUE | `D3` | 1961 | 56.03m (19F) | No | `owned` | 0 |
| 1337 5 AVENUE | `D9` | 1959 | 5.16m (2F) | No | `owned` | 0 |
| 1772 MADISON AVENUE | `D6` | 1973 | 17.66m (5F) | No | `owned` | 0 |
