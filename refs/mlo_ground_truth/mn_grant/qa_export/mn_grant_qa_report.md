# NYC 1:1 MLO QA Audit Report — `mn_grant` (Harlem - General Grant Houses)
- **Generated (UTC):** 2026-12-01T09:48:50Z
- **Global Origin XY (m):** `[2445.338, 6179.186]` | **Tile Size:** `520.44m × 520.0m`
- **Tile Seam Ownership:** `150` owned • `29` border-neighbor • `249` skyline
- **Sea-Level Elevation (NAVD88):** `6.4m` to `28.96m` (true core slope: `22.56m`)
- **Context Layers:** `77` roads (`nyc_cscl`) • `0` parks/courts • `153` trees • `59` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `179` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `tenement_bodega` | 63 |
| `prewar_apartment` | 24 |
| `school_civic` | 19 |
| `church_civic` | 14 |
| `brownstone_rowhouse` | 13 |
| `commercial_strip` | 13 |
| `nycha_tower` | 12 |
| `postwar_apartment` | 9 |
| `modern_infill` | 6 |
| `industrial_auto` | 5 |
| `outer_boro_house` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `148` (total blind-spot owned: `150`)
- **Storefronts Missing Detected Street-Facing Edge:** `0`

## 3. Special Landmarks Roster

### `school_civic` (19)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 514 WEST 126 STREET | `I5` | 1901 | 22.48m (6F) | No | `owned` | 0 |
| 500 WEST 129 STREET | `Q3` | 1970 | 3.5m (1F) | No | `owned` | 0 |
| 520 WEST 125 STREET | `P8` | 1915 | 17.57m (3F) | No | `owned` | 0 |
| 510 WEST 126 STREET | `I5` | 1950 | 11.22m (2F) | No | `owned` | 0 |
| 551 WEST 125 STREET | `N2` | 1901 | 18.06m (5F) | No | `owned` | 0 |
| 527 WEST 125 STREET | `W9` | 1905 | 13.32m (3F) | No | `owned` | 0 |
| 500 WEST 129 STREET | `Q3` | 1970 | 4.11m (1F) | No | `owned` | 0 |
| 540 WEST 126 STREET | `N2` | 1901 | 15.32m (4F) | No | `owned` | 0 |
| 540 WEST 126 STREET | `N2` | 1901 | 15.32m (4F) | No | `owned` | 0 |
| 540 WEST 126 STREET | `N2` | 1901 | 15.32m (4F) | No | `owned` | 0 |
| 1400 AMSTERDAM AVENUE | `W1` | 1936 | 26.03m (4F) | No | `owned` | 0 |
| 540 WEST 126 STREET | `N2` | 1901 | 15.32m (4F) | No | `owned` | 0 |
| 628 WEST 125 STREET | `W6` | 1934 | 19.92m (4F) | No | `neighbor_overlap` | 0 |
| 3207 BROADWAY | `W6` | 2016 | 18.29m (3F) | No | `neighbor_overlap` | 0 |
| 530 WEST 129 STREET | `I5` | 1949 | 8.28m (2F) | No | `owned` | 0 |
| 168 MORNINGSIDE AVENUE | `W2` | 1860 | 19.82m (4F) | No | `owned` | 0 |
| 44 CONVENT AVENUE | `I7` | 2008 | 26.52m (7F) | No | `neighbor_overlap` | 0 |
| 419 WEST 126 STREET | `I9` | 1926 | 11.85m (3F) | No | `owned` | 0 |
| 168 MORNINGSIDE AVENUE | `W2` | 1860 | 19.18m (4F) | No | `owned` | 0 |

### `church_civic` (14)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 521 WEST 126 STREET | `M3` | 1908 | 14.7m (3F) | No | `owned` | 0 |
| 515 WEST 125 STREET | `M1` | 1970 | 5.63m (2F) | No | `owned` | 0 |
| 521 WEST 126 STREET | `M3` | 1908 | 10.54m (3F) | No | `owned` | 0 |
| 503 WEST 126 STREET | `M9` | 1915 | 14.35m (3F) | No | `owned` | 0 |
| 541 WEST 125 STREET | `M1` | 1950 | 8.67m (2F) | No | `owned` | 0 |
| 1415 AMSTERDAM AVENUE | `M1` | 1920 | 4.79m (1F) | No | `owned` | 0 |
| 13 OLD BROADWAY | `M1` | 1901 | 8.68m (2F) | No | `owned` | 0 |
| 521 WEST 126 STREET | `M3` | 1908 | 11.28m (3F) | No | `owned` | 0 |
| 80 CONVENT AVENUE | `M9` | 1953 | 23.15m (5F) | No | `neighbor_overlap` | 0 |
| 80 CONVENT AVENUE | `M9` | 1953 | 23.18m (5F) | No | `neighbor_overlap` | 0 |
| 152 MORNINGSIDE AVENUE | `M3` | 1910 | 8.03m (2F) | No | `owned` | 0 |
| 140 MORNINGSIDE AVENUE | `M1` | 1860 | 15.85m (4F) | No | `owned` | 0 |
| 405 WEST 125 STREET | `M3` | 1910 | 14.53m (3F) | No | `owned` | 0 |
| 411 WEST 126 STREET | `M1` | 1930 | 8.67m (3F) | No | `owned` | 0 |

### `modern_infill` (6)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 543 WEST 122ND STREET | `R4` | 2018 | 50.6m (15F) | No | `neighbor_overlap` | 0 |
| 463 WEST 125 STREET | `D6` | 2023 | 19.81m (6F) | Yes | `owned` | 0 |
| 3191 BROADWAY | `D6` | 2023 | 123.14m (34F) | Yes | `owned` | 0 |
| 52 CONVENT AVENUE | `R4` | 2016 | 24.69m (7F) | No | `owned` | 0 |
| 450 WEST 126 STREET | `O6` | 2019 | 39.01m (11F) | Yes | `owned` | 0 |
| 410 WEST 126TH STREET | `RM` | 2021 | 51.82m (16F) | Yes | `owned` | 0 |

### `postwar_apartment` (9)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 80 LA SALLE STREET | `D4` | 1956 | 58.77m (21F) | Yes | `owned` | 0 |
| 80 LA SALLE STREET | `D4` | 1956 | 57.04m (21F) | Yes | `owned` | 0 |
| 80 LA SALLE STREET | `D4` | 1956 | 56.45m (21F) | Yes | `neighbor_overlap` | 0 |
| 80 LA SALLE STREET | `D4` | 1956 | 58.13m (21F) | Yes | `owned` | 0 |
| 80 LA SALLE STREET | `D4` | 1956 | 60.31m (21F) | Yes | `owned` | 0 |
| 80 LA SALLE STREET | `D4` | 1956 | 57.34m (21F) | Yes | `owned` | 0 |
| 1423 AMSTERDAM AVENUE | `D1` | 1988 | 28.82m (9F) | No | `owned` | 0 |
| 461 WEST 126 STREET | `O6` | 1980 | 18.55m (6F) | Yes | `owned` | 0 |
| 443 WEST 125 STREET | `C7` | 1997 | 18.49m (6F) | Yes | `owned` | 0 |

### `nycha_tower` (12)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 450 WEST 123 STREET | `D7` | 1955 | 62.51m (21F) | No | `owned` | 0 |
| 450 WEST 123 STREET | `D7` | 1955 | 62.51m (21F) | No | `owned` | 0 |
| 1320 AMSTERDAM AVENUE | `D9` | 1955 | 58.41m (21F) | No | `owned` | 0 |
| 1320 AMSTERDAM AVENUE | `D9` | 1955 | 58.02m (21F) | No | `owned` | 0 |
| 450 WEST 123 STREET | `D7` | 1955 | 41.49m (21F) | No | `neighbor_overlap` | 0 |
| 1320 AMSTERDAM AVENUE | `D9` | 1955 | 57.61m (21F) | No | `owned` | 0 |
| 1320 AMSTERDAM AVENUE | `D9` | 1955 | 59.06m (21F) | No | `owned` | 0 |
| 1320 AMSTERDAM AVENUE | `D9` | 1955 | 3.36m (1F) | No | `owned` | 0 |
| 1320 AMSTERDAM AVENUE | `D9` | 1955 | 58.28m (21F) | No | `owned` | 0 |
| AMSTERDAM AVENUE | `D3` | 1959 | 59.28m (20F) | No | `neighbor_overlap` | 0 |
| AMSTERDAM AVENUE | `D3` | 1959 | 59.45m (20F) | No | `neighbor_overlap` | 0 |
| 450 WEST 123 STREET | `D7` | 1955 | 56.34m (21F) | No | `neighbor_overlap` | 0 |

### `industrial_auto` (5)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 497 WEST 129 STREET | `E1` | 1900 | 15.24m (5F) | No | `owned` | 0 |
| 451 WEST 128 STREET | `G9` | 1924 | 7.35m (2F) | No | `owned` | 0 |
| 38 CONVENT AVENUE | `E7` | 1905 | 11.77m (2F) | No | `owned` | 0 |
| 410 WEST 127 STREET | `E2` | 1926 | 13.84m (3F) | No | `owned` | 0 |
| 415 WEST 127 STREET | `G1` | 1907 | 7.91m (2F) | No | `owned` | 0 |
