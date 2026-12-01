# NYC 1:1 MLO QA Audit Report — `qn_south_jamaica` (Queens - South Jamaica (40 Projects))
- **Generated (UTC):** 2026-12-01T09:56:55Z
- **Global Origin XY (m):** `[16417.491, -7008.236]` | **Tile Size:** `519.5m × 520.0m`
- **Tile Seam Ownership:** `511` owned • `29` border-neighbor • `1075` skyline
- **Sea-Level Elevation (NAVD88):** `6.4m` to `12.5m` (true core slope: `6.1m`)
- **Context Layers:** `43` roads (`nyc_cscl`) • `0` parks/courts • `197` trees • `42` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `540` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `outer_boro_house` | 389 |
| `brownstone_rowhouse` | 60 |
| `prewar_apartment` | 28 |
| `church_civic` | 20 |
| `nycha_tower` | 14 |
| `tenement_bodega` | 12 |
| `commercial_strip` | 8 |
| `school_civic` | 6 |
| `industrial_auto` | 3 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `470` (total blind-spot owned: `511`)
- **Storefronts Missing Detected Street-Facing Edge:** `3`

## 3. Special Landmarks Roster

### `school_civic` (6)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 109-02 BRINKERHOFF AVENUE | `W1` | 1931 | 24.31m (5F) | No | `owned` | 0 |
| 107-49 GUY R BREWER BLVD | `P2` | 1972 | 6.93m (2F) | No | `owned` | 0 |
| 108-45 GUY R BREWER BLVD | `P8` | 1998 | 7.07m (2F) | No | `owned` | 0 |
| 107-53 GUY R BREWER BLVD | `I7` | 1971 | 3.53m (1F) | No | `neighbor_overlap` | 0 |
| 110-36 GUY R BREWER BLVD | `P8` | 1962 | 3.25m (1F) | No | `owned` | 0 |
| 110-36 GUY R BREWER BLVD | `P8` | 1962 | 4.37m (1F) | No | `owned` | 0 |

### `church_civic` (20)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 109-03 UNION HALL STREET | `M1` | 1930 | 7.29m (2F) | No | `owned` | 0 |
| 109-01 UNION HALL STREET | `M1` | 1930 | 7.73m (2F) | No | `owned` | 0 |
| 108-46 GUY R BREWER BLVD | `M1` | 1940 | 7.24m (2F) | No | `owned` | 0 |
| 164-18 108 AVENUE | `M1` | 1931 | 11.45m (2F) | No | `neighbor_overlap` | 0 |
| 164-10 108 AVENUE | `M9` | 1925 | 10.63m (3F) | No | `owned` | 0 |
| 110-17 UNION HALL STREET | `M9` | 1930 | 8.1m (2F) | No | `owned` | 0 |
| 110-25 GUY R BREWER BLVD | `M1` | 1957 | 10.49m (3F) | No | `owned` | 0 |
| 163-17 110 AVENUE | `M1` | 1933 | 3.7m (1F) | No | `owned` | 0 |
| 109-55 GUY R BREWER BLVD | `M9` | 1910 | 7.42m (2F) | No | `owned` | 0 |
| 110-31 GUY R BREWER BLVD | `M9` | 1931 | 6.82m (2F) | No | `owned` | 0 |
| 109-34 GUY R BREWER BLVD | `M1` | 1950 | 8.85m (3F) | No | `owned` | 0 |
| 110-14 GUY R BREWER BLVD | `M9` | 1930 | 3.68m (1F) | No | `owned` | 0 |
| 109-34 GUY R BREWER BLVD | `M1` | 1950 | 3.0m (1F) | No | `owned` | 0 |
| 110-18 GUY R BREWER BLVD | `M9` | 1940 | 3.97m (1F) | No | `owned` | 0 |
| 110-14 GUY R BREWER BLVD | `M9` | 1930 | 3.0m (1F) | No | `owned` | 0 |
| 110-33 GUY R BREWER BLVD | `M9` | 1931 | 7.13m (2F) | No | `owned` | 0 |
| 109-25 164 STREET | `M1` | 1957 | 7.22m (2F) | No | `owned` | 0 |
| 110-18 GUY R BREWER BLVD | `M9` | 1940 | 3.98m (1F) | No | `owned` | 0 |
| 110-19 GUY R BREWER BLVD | `M1` | 2005 | 15.85m (3F) | No | `owned` | 0 |
| 110-53 GUY R BREWER BLVD | `M1` | 1994 | 14.33m (2F) | No | `neighbor_overlap` | 0 |

### `nycha_tower` (14)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 108-09 159 STREET | `D3` | 1942 | 19.39m (7F) | No | `owned` | 0 |
| 159-01 110 AVENUE | `D3` | 1967 | 9.42m (3F) | No | `owned` | 0 |
| 108-09 159 STREET | `D3` | 1942 | 9.45m (3F) | No | `owned` | 0 |
| 159-01 110 AVENUE | `D3` | 1967 | 9.43m (3F) | No | `owned` | 0 |
| 108-02 109 AVENUE | `D3` | 1940 | 12.5m (4F) | No | `owned` | 0 |
| 108-09 159 STREET | `D3` | 1942 | 9.45m (3F) | No | `owned` | 0 |
| 159-01 110 AVENUE | `D3` | 1967 | 19.27m (7F) | No | `owned` | 0 |
| 108-09 159 STREET | `D3` | 1942 | 18.97m (7F) | No | `owned` | 0 |
| 159-01 110 AVENUE | `D3` | 1967 | 18.99m (7F) | No | `owned` | 0 |
| 108-02 109 AVENUE | `D3` | 1940 | 12.8m (4F) | No | `owned` | 0 |
| 159-01 110 AVENUE | `D3` | 1967 | 19.34m (7F) | No | `owned` | 0 |
| 107-08 160 STREET | `C1` | 1942 | 8.95m (3F) | No | `owned` | 0 |
| 106-24 158 STREET | `C1` | 1942 | 9.31m (4F) | No | `neighbor_overlap` | 0 |
| 108-15 164 PLACE | `A1` | 1920 | 8.35m (2F) | No | `owned` | 0 |

### `industrial_auto` (3)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 108-31 GUY R BREWER BLVD | `G2` | 1931 | 3.57m (1F) | No | `owned` | 0 |
| 108-31 GUY R BREWER BLVD | `G2` | 1931 | 3.5m (1F) | No | `owned` | 0 |
| 108-31 GUY R BREWER BLVD | `G2` | 1931 | 3.18m (1F) | No | `owned` | 0 |
