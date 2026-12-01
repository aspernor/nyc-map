# NYC 1:1 MLO QA Audit Report — `qn_queensbridge` (Queens - Queensbridge Houses)
- **Generated (UTC):** 2026-12-01T09:55:14Z
- **Global Origin XY (m):** `[3398.176, -287.404]` | **Tile Size:** `579.98m × 580.0m`
- **Tile Seam Ownership:** `194` owned • `22` border-neighbor • `267` skyline
- **Sea-Level Elevation (NAVD88):** `2.74m` to `6.71m` (true core slope: `3.97m`)
- **Context Layers:** `183` roads (`osm`) • `12` parks/courts • `207` trees • `45` hydrants • `42` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `216` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `nycha_tower` | 104 |
| `industrial_auto` | 46 |
| `prewar_apartment` | 17 |
| `brownstone_rowhouse` | 15 |
| `modern_infill` | 11 |
| `commercial_strip` | 9 |
| `tenement_bodega` | 8 |
| `school_civic` | 5 |
| `church_civic` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `183` (total blind-spot owned: `194`)
- **Storefronts Missing Detected Street-Facing Edge:** `1`

## 3. Special Landmarks Roster

### `school_civic` (5)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 38-55 12 STREET | `N9` | 1910 | 9.39m (2F) | No | `owned` | 0 |
| 40-50 VERNON BOULEVARD | `Q1` | 1949 | 6.44m (2F) | No | `owned` | 0 |
| 40-50 VERNON BOULEVARD | `Q1` | 1949 | 5.21m (2F) | No | `owned` | 0 |
| Library Tech Lab at Queensbridge (40-01 10 STREET) | `D7` | 1939 | 17.07m (6F) | No | `owned` | 0 |
| Community Capacity Development (40-01 10 STREET) | `D7` | 1939 | 4.27m (1F) | No | `owned` | 0 |

### `church_civic` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 12-11 40 AVENUE | `M1` | 1987 | 12.37m (3F) | No | `owned` | 0 |

### `modern_infill` (11)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| TownePlace Suites (38-42 11 STREET) | `H3` | 2016 | 39.32m (10F) | No | `owned` | 0 |
| Wingate by Wyndham Long Island City (38-70 12 STREET) | `H2` | 2017 | 49.38m (16F) | No | `owned` | 0 |
| 38-26 11TH STREET | `H3` | 2019 | 25.91m (8F) | No | `owned` | 0 |
| 38-59 11 STREET | `H2` | 2018 | 59.13m (24F) | Yes | `owned` | 0 |
| 38-37 9 STREET | `H3` | 2018 | 47.85m (16F) | Yes | `owned` | 0 |
| 38-22 11TH STREET | `H3` | 2019 | 25.91m (8F) | No | `neighbor_overlap` | 0 |
| 38-47 10 STREET | `H3` | 2019 | 27.74m (9F) | No | `owned` | 0 |
| 38-58 12 STREET | `H3` | 2015 | 29.87m (9F) | No | `owned` | 0 |
| 38-75 11 STREET | `H3` | 2019 | 32.92m (11F) | No | `owned` | 0 |
| Mayflower Howard Johnson Hotel (38-59 12 STREET) | `H9` | 2013 | 39.32m (11F) | No | `owned` | 0 |
| Hotel 21 (41-01 21 STREET) | `H3` | 2016 | 25.91m (9F) | No | `owned` | 0 |

### `nycha_tower` (104)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 40-01 10 STREET | `D7` | 1939 | 17.79m (6F) | No | `owned` | 0 |
| 40-01 VERNON BOULEVARD | `D1` | 1939 | 17.07m (6F) | No | `owned` | 0 |
| 40-01 10 STREET | `D7` | 1939 | 17.37m (6F) | No | `owned` | 0 |
| 40-01 10 STREET | `D7` | 1939 | 17.5m (6F) | No | `owned` | 0 |
| Jacob A. Riis Neighborhood Settlement (40-01 10 STREET) | `D7` | 1939 | 9.79m (3F) | No | `owned` | 0 |
| 40-01 10 STREET | `D7` | 1939 | 17.68m (6F) | No | `owned` | 0 |
| 40-01 10 STREET | `D7` | 1939 | 17.65m (6F) | No | `owned` | 0 |
| 40-01 VERNON BOULEVARD | `D1` | 1939 | 17.37m (6F) | No | `owned` | 0 |
| 40-01 12 STREET | `D1` | 1939 | 17.98m (6F) | No | `owned` | 0 |
| 41-01 10 STREET | `D7` | 1939 | 4.27m (1F) | No | `owned` | 0 |
| 40-01 VERNON BOULEVARD | `D1` | 1939 | 17.37m (6F) | No | `owned` | 0 |
| 41-01 VERNON BOULEVARD | `D1` | 1939 | 17.98m (6F) | No | `owned` | 0 |
| 40-01 10 STREET | `D7` | 1939 | 17.98m (6F) | No | `owned` | 0 |
| 40-01 10 STREET | `D7` | 1939 | 17.57m (6F) | No | `owned` | 0 |
| 40-01 10 STREET | `D7` | 1939 | 17.79m (6F) | No | `owned` | 0 |
| 40-01 VERNON BOULEVARD | `D1` | 1939 | 17.07m (6F) | No | `owned` | 0 |
| 40-01 VERNON BOULEVARD | `D1` | 1939 | 18.59m (6F) | No | `owned` | 0 |
| 40-01 VERNON BOULEVARD | `D1` | 1939 | 17.98m (6F) | No | `owned` | 0 |
| 40-01 10 STREET | `D7` | 1939 | 17.98m (6F) | No | `owned` | 0 |
| 40-01 VERNON BOULEVARD | `D1` | 1939 | 18.29m (6F) | No | `owned` | 0 |

### `industrial_auto` (46)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 38-62 11 STREET | `F5` | 1940 | 12.32m (3F) | No | `owned` | 0 |
| 9-11 40 AVENUE | `E9` | 1930 | 4.54m (1F) | No | `owned` | 0 |
| 38-16 12 STREET | `F4` | 1989 | 7.33m (2F) | No | `neighbor_overlap` | 0 |
| 38-41 10 STREET | `G1` | 1916 | 4.25m (1F) | No | `owned` | 0 |
| 38-42 12 STREET | `E9` | 1931 | 3.4m (1F) | No | `neighbor_overlap` | 0 |
| 38-66 13 STREET | `F1` | 1930 | 6.72m (2F) | No | `neighbor_overlap` | 0 |
| 8-33 40 AVENUE | `E7` | 1920 | 16.49m (8F) | No | `neighbor_overlap` | 0 |
| 38-16 11 STREET | `F4` | 1916 | 4.09m (1F) | No | `neighbor_overlap` | 0 |
| 38-59 9 STREET | `G1` | 1965 | 4.38m (1F) | No | `owned` | 0 |
| 38-54 11 STREET | `E2` | 1916 | 11.28m (2F) | No | `owned` | 0 |
| 38-68 11 STREET | `E2` | 1916 | 10.95m (3F) | No | `owned` | 0 |
| 38-36 10 STREET | `G1` | 1930 | 6.05m (2F) | No | `owned` | 0 |
| 38-68 10 STREET | `G2` | 1930 | 5.57m (2F) | No | `owned` | 0 |
| 38-58 11 STREET | `E2` | 1989 | 9.06m (2F) | No | `owned` | 0 |
| 38-42 12 STREET | `E9` | 1931 | 9.63m (3F) | No | `owned` | 0 |
| 8-33 40 AVENUE | `E7` | 1920 | 30.16m (8F) | No | `owned` | 0 |
| 11-02 38 AVENUE | `F9` | 1963 | 9.7m (2F) | No | `neighbor_overlap` | 0 |
| 8-33 40 AVENUE | `E7` | 1920 | 29.77m (8F) | No | `neighbor_overlap` | 0 |
| 38-26 10 STREET | `F4` | 1900 | 8.7m (2F) | No | `neighbor_overlap` | 0 |
| 38-36 11 STREET | `E1` | 2008 | 12.52m (3F) | No | `owned` | 0 |
