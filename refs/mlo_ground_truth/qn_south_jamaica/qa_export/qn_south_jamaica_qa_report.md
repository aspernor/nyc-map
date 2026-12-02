# NYC 1:1 MLO QA Audit Report — `qn_south_jamaica` (Queens - South Jamaica Houses I & II)
- **Generated (UTC):** 2026-12-02T04:23:29Z
- **Global Origin XY (m):** `[15979.017, -6665.562]` | **Tile Size:** `519.53m × 520.0m`
- **Tile Seam Ownership:** `317` owned • `27` border-neighbor • `732` skyline
- **Sea-Level Elevation (NAVD88):** `8.23m` to `12.8m` (true core slope: `4.57m`)
- **Context Layers:** `43` roads (`nyc_cscl`) • `0` parks/courts • `211` trees • `37` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `344` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `outer_boro_house` | 201 |
| `brownstone_rowhouse` | 64 |
| `industrial_auto` | 19 |
| `nycha_tower` | 18 |
| `prewar_apartment` | 11 |
| `commercial_strip` | 11 |
| `church_civic` | 11 |
| `tenement_bodega` | 7 |
| `school_civic` | 1 |
| `modern_infill` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `297` (total blind-spot owned: `317`)
- **Storefronts Missing Detected Street-Facing Edge:** `1`

## 3. Special Landmarks Roster

### `school_civic` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 105-34 160 STREET | `W9` | 1990 | 6.62m (2F) | No | `owned` | 0 |

### `church_civic` (11)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 157-22 TUSKEGEE AIRMEN WAY | `M1` | 1940 | 8.87m (3F) | No | `owned` | 0 |
| 106-25 154 STREET | `M1` | 1980 | 6.39m (2F) | No | `neighbor_overlap` | 0 |
| 107-20 156 STREET | `M1` | 1940 | 7.0m (2F) | No | `neighbor_overlap` | 0 |
| 155-08 TUSKEGEE AIRMEN WAY | `M1` | 1920 | 6.19m (2F) | No | `owned` | 0 |
| 156-20 TUSKEGEE AIRMEN WAY | `M1` | 1931 | 8.0m (2F) | No | `owned` | 0 |
| 104-04 164 STREET | `M1` | 1931 | 7.37m (2F) | No | `neighbor_overlap` | 0 |
| 106-58 UNION HALL STREET | `M1` | 1940 | 11.86m (2F) | No | `owned` | 0 |
| 106-45 160 STREET | `M1` | 1940 | 4.37m (1F) | No | `owned` | 0 |
| 162-08 TUSKEGEE AIRMEN WAY | `M1` | 1931 | 4.05m (1F) | No | `owned` | 0 |
| 160-10 TUSKEGEE AIRMEN WAY | `M1` | 1940 | 10.59m (3F) | No | `owned` | 0 |
| 106-18 GUY R BREWER BLVD | `M1` | 1940 | 10.22m (2F) | No | `owned` | 0 |

### `modern_infill` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 106-25 GUY R BREWER BLVD | `C7` | 2022 | 10.49m (4F) | Yes | `neighbor_overlap` | 0 |

### `nycha_tower` (18)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 106-24 158 STREET | `C1` | 1942 | 9.56m (4F) | No | `owned` | 0 |
| 159-02 TUSKEGEE AIRMEN WAY | `D3` | 1960 | 9.15m (3F) | No | `owned` | 0 |
| 159-02 TUSKEGEE AIRMEN WAY | `D3` | 1960 | 19.7m (3F) | No | `owned` | 0 |
| 159-02 TUSKEGEE AIRMEN WAY | `D3` | 1960 | 9.42m (3F) | No | `owned` | 0 |
| 106-24 158 STREET | `C1` | 1942 | 12.38m (4F) | No | `owned` | 0 |
| 106-16 158 STREET | `D3` | 1942 | 19.38m (7F) | No | `owned` | 0 |
| 106-24 158 STREET | `C1` | 1942 | 12.2m (4F) | No | `owned` | 0 |
| 108-09 159 STREET | `D3` | 1942 | 9.45m (3F) | No | `neighbor_overlap` | 0 |
| 108-09 159 STREET | `D3` | 1942 | 18.97m (7F) | No | `neighbor_overlap` | 0 |
| 159-02 TUSKEGEE AIRMEN WAY | `D3` | 1960 | 19.21m (3F) | No | `owned` | 0 |
| 107-08 160 STREET | `C1` | 1942 | 8.95m (3F) | No | `owned` | 0 |
| 106-24 158 STREET | `C1` | 1942 | 9.31m (4F) | No | `owned` | 0 |
| 106-24 158 STREET | `C1` | 1942 | 9.71m (4F) | No | `owned` | 0 |
| 106-24 158 STREET | `C1` | 1942 | 9.63m (4F) | No | `owned` | 0 |
| 107-08 160 STREET | `C1` | 1942 | 9.2m (3F) | No | `owned` | 0 |
| 106-24 158 STREET | `C1` | 1942 | 9.83m (4F) | No | `owned` | 0 |
| 106-24 158 STREET | `C1` | 1942 | 3.64m (1F) | No | `owned` | 0 |
| 106-24 158 STREET | `C1` | 1942 | 9.5m (4F) | No | `owned` | 0 |

### `industrial_auto` (19)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 106-09 156 STREET | `E9` | 1931 | 7.3m (2F) | No | `owned` | 0 |
| 106-34 155 STREET | `G1` | 1931 | 4.33m (1F) | No | `owned` | 0 |
| 106-48 157 STREET | `G2` | 1931 | 4.54m (1F) | No | `owned` | 0 |
| 155-25 STYLER ROAD | `F2` | 1966 | 9.25m (2F) | No | `neighbor_overlap` | 0 |
| 156-25 LIBERTY AVENUE | `F5` | 1960 | 7.28m (2F) | No | `neighbor_overlap` | 0 |
| 106-48 157 STREET | `G2` | 1931 | 4.66m (1F) | No | `owned` | 0 |
| 154-18 TUSKEGEE AIRMEN WAY | `E1` | 1938 | 7.03m (2F) | No | `neighbor_overlap` | 0 |
| 156-16 TUSKEGEE AIRMEN WAY | `E9` | 1996 | 6.11m (2F) | No | `owned` | 0 |
| 156-18 TUSKEGEE AIRMEN WAY | `E9` | 1996 | 5.8m (2F) | No | `owned` | 0 |
| 106-20 157 STREET | `G2` | 1965 | 7.03m (2F) | No | `owned` | 0 |
| 156-10 TUSKEGEE AIRMEN WAY | `E1` | 1989 | 8.04m (2F) | No | `owned` | 0 |
| 156-10 TUSKEGEE AIRMEN WAY | `E1` | 1989 | 4.98m (2F) | No | `owned` | 0 |
| 106-24 157 STREET | `G2` | 1931 | 4.39m (1F) | No | `owned` | 0 |
| 106-38 157 STREET | `G2` | 1950 | 5.34m (2F) | No | `owned` | 0 |
| 106-43 157 STREET | `E1` | 2005 | 9.45m (3F) | No | `owned` | 0 |
| 155-25 STYLER ROAD | `F2` | 1966 | 8.41m (2F) | No | `neighbor_overlap` | 0 |
| 106-48 157 STREET | `G2` | 1931 | 6.32m (2F) | No | `owned` | 0 |
| 106-48 157 STREET | `G2` | 1931 | 4.66m (1F) | No | `owned` | 0 |
| 157 STREET | `G2` | 1931 | 4.66m (1F) | No | `owned` | 0 |
