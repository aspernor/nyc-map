# NYC 1:1 MLO QA Audit Report — `bx_monterey` (Bronx - E 180th / Monterey Ave)
- **Generated (UTC):** 2026-12-02T04:26:53Z
- **Global Origin XY (m):** `[7757.623, 9815.952]` | **Tile Size:** `500.67m × 500.0m`
- **Tile Seam Ownership:** `273` owned • `24` border-neighbor • `559` skyline
- **Sea-Level Elevation (NAVD88):** `20.12m` to `34.75m` (true core slope: `14.63m`)
- **Context Layers:** `45` roads (`nyc_cscl`) • `0` parks/courts • `310` trees • `62` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `297` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `outer_boro_house` | 82 |
| `brownstone_rowhouse` | 70 |
| `prewar_apartment` | 50 |
| `commercial_strip` | 30 |
| `tenement_bodega` | 25 |
| `modern_infill` | 14 |
| `school_civic` | 10 |
| `church_civic` | 8 |
| `industrial_auto` | 7 |
| `postwar_apartment` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `263` (total blind-spot owned: `273`)
- **Storefronts Missing Detected Street-Facing Edge:** `2`

## 3. Special Landmarks Roster

### `school_civic` (10)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 530 EAST TREMONT AVENUE | `Q1` | 1925 | 4.36m (1F) | No | `owned` | 0 |
| 2070 LAFONTAINE AVENUE | `W1` | 1938 | 23.94m (4F) | No | `owned` | 0 |
| 560 EAST 179 STREET | `W1` | 1914 | 20.19m (4F) | No | `owned` | 0 |
| 1946 BATHGATE AVENUE | `W2` | 1923 | 18.2m (4F) | No | `neighbor_overlap` | 0 |
| 1956 BATHGATE AVENUE | `QG` | - | 3.0m (1F) | No | `owned` | 0 |
| 1975 CROTONA AVENUE | `N9` | 1910 | 11.46m (3F) | No | `owned` | 0 |
| 4263 3 AVENUE | `W1` | 2025 | 25.91m (6F) | No | `owned` | 0 |
| 2070 LAFONTAINE AVENUE | `W1` | 1938 | 4.15m (1F) | No | `owned` | 0 |
| 530 EAST TREMONT AVENUE | `Q1` | 1925 | 4.66m (1F) | No | `owned` | 0 |
| 1892 BELMONT AVENUE | `N9` | 2019 | 21.34m (7F) | No | `owned` | 0 |

### `church_civic` (8)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2009 MONTEREY AVENUE | `M1` | 1931 | 8.48m (2F) | No | `owned` | 0 |
| 2047 HUGHES AVENUE | `M1` | 1931 | 3.59m (1F) | No | `owned` | 0 |
| 4222 3 AVENUE | `M1` | 1931 | 6.53m (2F) | No | `owned` | 0 |
| 4262 3 AVENUE | `M1` | 1931 | 5.13m (1F) | No | `owned` | 0 |
| 2084 ARTHUR AVENUE | `M1` | 1915 | 12.81m (3F) | No | `owned` | 0 |
| 616 EAST 180 STREET | `M1` | 1931 | 4.44m (2F) | No | `owned` | 0 |
| 1919 CROTONA AVENUE | `M1` | 1931 | 6.0m (2F) | No | `owned` | 0 |
| 1920 CROTONA AVENUE | `M1` | 1922 | 9.73m (2F) | No | `owned` | 0 |

### `modern_infill` (14)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 623 EAST 179 STREET | `D1` | 2010 | 22.25m (5F) | No | `owned` | 0 |
| 612 EAST 179 STREET | `D3` | 2019 | 27.43m (9F) | No | `owned` | 0 |
| 1982 BELMONT AVENUE | `D7` | 2018 | 20.42m (7F) | Yes | `owned` | 0 |
| 614 EAST 179 STREET | `D1` | 2010 | 22.87m (5F) | No | `owned` | 0 |
| 1971 HUGHES AVENUE | `D3` | 2016 | 22.56m (8F) | No | `owned` | 0 |
| 516 EAST TREMONT AVENUE | `O5` | 2004 | 19.2m (4F) | Yes | `neighbor_overlap` | 0 |
| 2031 HUGHES AVENUE | `D7` | 2009 | 25.3m (7F) | Yes | `owned` | 0 |
| 2021 ARTHUR AVENUE | `C1` | 2020 | 17.07m (5F) | No | `owned` | 0 |
| 1974 HUGHES AVENUE | `D1` | 2010 | 21.95m (5F) | Yes | `owned` | 0 |
| 2007 LAFONTAINE AVENUE | `D1` | 2005 | 20.75m (7F) | No | `owned` | 0 |
| 4278 3 AVENUE | `D1` | 2007 | 26.52m (8F) | No | `owned` | 0 |
| 1981 CROTONA AVENUE | `C1` | 2025 | 14.94m (5F) | No | `owned` | 0 |
| 637 EAST 176TH STREET | `D7` | 2019 | 24.69m (8F) | Yes | `owned` | 0 |
| 1899 CROTONA AVENUE | `D1` | 2019 | 22.86m (8F) | Yes | `owned` | 0 |

### `postwar_apartment` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 1876 BELMONT AVENUE | `D3` | 1992 | 21.13m (7F) | No | `neighbor_overlap` | 0 |

### `industrial_auto` (7)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 4270 3 AVENUE | `E7` | 1928 | 23.76m (7F) | No | `owned` | 0 |
| 2030 LAFONTAINE AVENUE | `G1` | 1931 | 5.6m (2F) | No | `owned` | 0 |
| 571 EAST 179 STREET | `E1` | 1947 | 7.17m (2F) | No | `owned` | 0 |
| 2000 ARTHUR AVENUE | `G2` | 1931 | 5.82m (2F) | No | `owned` | 0 |
| 4292 3 AVENUE | `E1` | 1931 | 6.45m (2F) | No | `owned` | 0 |
| 4309 3 AVENUE | `G2` | 1931 | 7.67m (2F) | No | `owned` | 0 |
| 551 EAST 179 STREET | `E1` | 1947 | 4.6m (1F) | No | `owned` | 0 |
