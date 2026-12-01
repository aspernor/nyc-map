# NYC 1:1 MLO QA Audit Report — `bk_canarsie` (Brooklyn - Canarsie Residential)
- **Generated (UTC):** 2026-12-01T09:52:14Z
- **Global Origin XY (m):** `[7074.615, -13021.612]` | **Tile Size:** `499.12m × 500.0m`
- **Tile Seam Ownership:** `646` owned • `30` border-neighbor • `1221` skyline
- **Sea-Level Elevation (NAVD88):** `3.35m` to `6.4m` (true core slope: `3.05m`)
- **Context Layers:** `55` roads (`nyc_cscl`) • `0` parks/courts • `206` trees • `46` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `676` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `brownstone_rowhouse` | 352 |
| `outer_boro_house` | 250 |
| `prewar_apartment` | 29 |
| `commercial_strip` | 17 |
| `school_civic` | 11 |
| `church_civic` | 8 |
| `industrial_auto` | 5 |
| `tenement_bodega` | 4 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `560` (total blind-spot owned: `646`)
- **Storefronts Missing Detected Street-Facing Edge:** `2`

## 3. Special Landmarks Roster

### `school_civic` (11)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1260 EAST 92 STREET | `W9` | 1931 | 5.35m (2F) | No | `owned` | 0 |
| 1260 EAST 92 STREET | `W9` | 1931 | 7.76m (2F) | No | `owned` | 0 |
| 1555 ROCKAWAY PARKWAY | `I6` | 1975 | 25.39m (7F) | No | `neighbor_overlap` | 0 |
| 1660 AVENUE K | `W1` | 1940 | 9.96m (3F) | No | `owned` | 0 |
| 1660 AVENUE K | `W1` | 1940 | 3.07m (1F) | No | `owned` | 0 |
| 9517 AVENUE J | `I7` | 1931 | 7.92m (2F) | No | `owned` | 0 |
| 1210 EAST 96 STREET | `I7` | 1998 | 7.92m (2F) | No | `owned` | 0 |
| 1222 EAST 96 STREET | `I7` | 1998 | 7.92m (2F) | No | `owned` | 0 |
| 9306 FLATLANDS AVENUE | `I9` | 1990 | 10.2m (3F) | No | `owned` | 0 |
| 9306 FLATLANDS AVENUE | `I9` | 1990 | 5.15m (3F) | No | `owned` | 0 |
| 9306 FLATLANDS AVENUE | `I9` | 1990 | 4.74m (1F) | No | `owned` | 0 |

### `church_civic` (8)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1165 EAST 93 STREET | `M1` | 1931 | 11.31m (2F) | No | `owned` | 0 |
| 1276 EAST 92 STREET | `M1` | 1931 | 13.35m (2F) | No | `owned` | 0 |
| 1215 EAST 96 STREET | `M1` | 1965 | 5.67m (2F) | No | `owned` | 0 |
| 1182 EAST 93 STREET | `M3` | 1948 | 9.95m (2F) | No | `owned` | 0 |
| 1187 EAST 92 STREET | `M1` | 1931 | 9.61m (2F) | No | `owned` | 0 |
| 9320 FLATLANDS AVENUE | `M1` | 1961 | 6.32m (2F) | No | `owned` | 0 |
| 1195 EAST 94 STREET | `M3` | 1931 | 11.18m (2F) | No | `owned` | 0 |
| 1195 EAST 94 STREET | `M3` | 1931 | 5.08m (2F) | No | `owned` | 0 |

### `industrial_auto` (5)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 92 CONKLIN AVENUE | `G9` | 1931 | 7.09m (2F) | No | `owned` | 0 |
| 92 CONKLIN AVENUE | `G9` | 1931 | 4.4m (2F) | No | `owned` | 0 |
| 92 CONKLIN AVENUE | `G9` | 1931 | 7.92m (2F) | No | `neighbor_overlap` | 0 |
| 9502 FLATLANDS AVENUE | `E1` | 1963 | 4.3m (2F) | No | `owned` | 0 |
| 1171 EAST 95 STREET | `G9` | 1931 | 3.77m (2F) | No | `owned` | 0 |
