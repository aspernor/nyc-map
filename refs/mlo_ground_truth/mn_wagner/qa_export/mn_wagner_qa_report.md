# NYC 1:1 MLO QA Audit Report — `mn_wagner` (East Harlem - Robert F. Wagner Houses)
- **Generated (UTC):** 2026-12-02T04:21:58Z
- **Global Origin XY (m):** `[4485.93, 4671.42]` | **Tile Size:** `560.36m × 560.0m`
- **Tile Seam Ownership:** `157` owned • `23` border-neighbor • `403` skyline
- **Sea-Level Elevation (NAVD88):** `1.83m` to `5.49m` (true core slope: `3.66m`)
- **Context Layers:** `263` roads (`nyc_cscl`) • `0` parks/courts • `192` trees • `56` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `180` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `brownstone_rowhouse` | 74 |
| `nycha_tower` | 25 |
| `tenement_bodega` | 23 |
| `school_civic` | 15 |
| `modern_infill` | 13 |
| `industrial_auto` | 10 |
| `prewar_apartment` | 8 |
| `commercial_strip` | 6 |
| `church_civic` | 3 |
| `postwar_apartment` | 2 |
| `gas_station` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `148` (total blind-spot owned: `157`)
- **Storefronts Missing Detected Street-Facing Edge:** `0`

## 3. Special Landmarks Roster

### `gas_station` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2322 1 AVENUE | `G4` | 1956 | 4.04m (1F) | Yes | `owned` | 0 |

### `school_civic` (15)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2345 1 AVENUE | `W1` | 1956 | 16.36m (4F) | No | `owned` | 0 |
| 365 PLEASANT AVENUE | `W2` | 1964 | 3.35m (1F) | No | `neighbor_overlap` | 0 |
| 413 EAST 120 STREET | `W1` | 1954 | 25.6m (5F) | No | `owned` | 0 |
| 2350 2 AVENUE | `P5` | - | 13.02m (4F) | No | `owned` | 0 |
| 2369 2 AVENUE | `I5` | 1900 | 11.77m (3F) | No | `owned` | 0 |
| 2435 1 AVENUE | `Q3` | 1975 | 3.96m (1F) | No | `owned` | 0 |
| 2435 1 AVENUE | `Q3` | 1975 | 4.27m (1F) | No | `owned` | 0 |
| EAST 124 STREET | `Q3` | - | 4.27m (1F) | No | `owned` | 0 |
| 2435 1 AVENUE | `Q3` | 1975 | 4.27m (1F) | No | `owned` | 0 |
| 2435 1 AVENUE | `Q3` | 1975 | 3.66m (1F) | No | `owned` | 0 |
| 2435 1 AVENUE | `Q3` | 1975 | 4.27m (1F) | No | `owned` | 0 |
| EAST 124 STREET | `Q3` | - | 4.27m (1F) | No | `owned` | 0 |
| 2435 1 AVENUE | `Q3` | 1975 | 4.27m (1F) | No | `owned` | 0 |
| 2435 1 AVENUE | `Q3` | 1975 | 4.27m (1F) | No | `owned` | 0 |
| 2412 1 AVENUE | `Q2` | 1920 | 14.28m (4F) | No | `owned` | 0 |

### `church_civic` (3)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 325 EAST 118 STREET | `M1` | 1987 | 12.2m (4F) | No | `owned` | 0 |
| 237 EAST 123 STREET | `M1` | 1910 | 16.18m (2F) | No | `owned` | 0 |
| 230 EAST 125 STREET | `M9` | 2012 | 22.56m (4F) | No | `neighbor_overlap` | 0 |

### `modern_infill` (13)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 346 EAST 119 STREET | `R4` | 2007 | 20.58m (6F) | No | `owned` | 0 |
| 409 EAST 120 STREET | `RR` | 2017 | 36.58m (12F) | Yes | `owned` | 0 |
| 342 EAST 119 STREET | `D4` | 2004 | 21.7m (8F) | No | `owned` | 0 |
| 328 EAST 119 STREET | `R4` | 2008 | 28.96m (7F) | No | `owned` | 0 |
| 416 EAST 120 STREET | `D1` | 2008 | 19.08m (6F) | No | `owned` | 0 |
| 333 EAST 119 STREET | `D4` | 2005 | 21.31m (8F) | No | `owned` | 0 |
| 2338 2 AVENUE | `D6` | 2015 | 28.96m (9F) | Yes | `neighbor_overlap` | 0 |
| 414 EAST 120 STREET | `R4` | 2006 | 21.15m (6F) | No | `owned` | 0 |
| 230 EAST 124 STREET | `D1` | 2009 | 24.38m (6F) | No | `owned` | 0 |
| 245 EAST 124 STREET | `D6` | 2009 | 37.37m (12F) | Yes | `owned` | 0 |
| 231 EAST 123 STREET | `D1` | 2018 | 18.29m (6F) | No | `owned` | 0 |
| 326 EAST 126 STREET | `D1` | 2008 | 19.88m (7F) | No | `owned` | 0 |
| 212 EAST 125TH STREET | `D7` | 2022 | 37.8m (12F) | Yes | `neighbor_overlap` | 0 |

### `postwar_apartment` (2)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2383 2 AVENUE | `D9` | 1974 | 99.18m (35F) | Yes | `owned` | 0 |
| 2391 2 AVENUE | `D9` | 1974 | 98.8m (35F) | Yes | `owned` | 0 |

### `nycha_tower` (25)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2340 2 AVENUE | `D3` | 1957 | 43.37m (16F) | No | `owned` | 0 |
| 2342 1 AVENUE | `D3` | 1957 | 43.52m (16F) | No | `owned` | 0 |
| 2340 2 AVENUE | `D3` | 1957 | 43.44m (16F) | No | `owned` | 0 |
| 2340 2 AVENUE | `D3` | 1957 | 42.89m (16F) | No | `owned` | 0 |
| 2342 1 AVENUE | `D3` | 1957 | 43.6m (16F) | No | `owned` | 0 |
| 2340 2 AVENUE | `D3` | 1957 | 43.27m (16F) | No | `owned` | 0 |
| 2340 2 AVENUE | `D3` | 1957 | 43.22m (16F) | No | `owned` | 0 |
| 2342 1 AVENUE | `D3` | 1957 | 20.14m (6F) | No | `owned` | 0 |
| 2342 1 AVENUE | `D3` | 1957 | 42.23m (16F) | No | `owned` | 0 |
| 2340 2 AVENUE | `D3` | 1957 | 43.66m (16F) | No | `owned` | 0 |
| 2340 2 AVENUE | `D3` | 1957 | 19.35m (6F) | No | `owned` | 0 |
| 2342 1 AVENUE | `D3` | 1957 | 23.85m (7F) | No | `neighbor_overlap` | 0 |
| 2342 1 AVENUE | `D3` | 1957 | 42.54m (16F) | No | `owned` | 0 |
| 2342 1 AVENUE | `D3` | 1957 | 19.71m (6F) | No | `owned` | 0 |
| 2342 1 AVENUE | `D3` | 1957 | 42.46m (16F) | No | `owned` | 0 |
| 2342 1 AVENUE | `D3` | 1957 | 5.49m (2F) | No | `owned` | 0 |
| 2342 1 AVENUE | `D3` | 1957 | 19.34m (6F) | No | `owned` | 0 |
| 438 EAST 120 STREET | `D3` | 1900 | 20.1m (6F) | No | `neighbor_overlap` | 0 |
| 2340 2 AVENUE | `D3` | 1957 | 19.09m (6F) | No | `owned` | 0 |
| 2342 1 AVENUE | `D3` | 1957 | 19.04m (6F) | No | `owned` | 0 |

### `industrial_auto` (10)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 355 EAST 119 STREET | `G2` | 1910 | 3.46m (1F) | No | `owned` | 0 |
| 413 EAST 119 STREET | `E1` | 1920 | 7.71m (2F) | No | `owned` | 0 |
| 415 EAST 119 STREET | `E1` | 1920 | 4.17m (1F) | No | `owned` | 0 |
| 355 EAST 119 STREET | `G2` | 1910 | 3.35m (1F) | No | `owned` | 0 |
| 310 EAST 126 STREET | `G2` | 1940 | 4.88m (1F) | No | `neighbor_overlap` | 0 |
| 235 EAST 123 STREET | `E9` | 1920 | 16.39m (4F) | No | `owned` | 0 |
| 2451 1 AVENUE | `G2` | 1964 | 6.12m (2F) | No | `owned` | 0 |
| 2460 2 AVENUE | `G1` | 1947 | 9.18m (3F) | No | `neighbor_overlap` | 0 |
| 334 EAST 126 STREET | `G2` | 1935 | 5.89m (2F) | No | `owned` | 0 |
| 314 EAST 126 STREET | `G2` | 1950 | 5.09m (1F) | No | `neighbor_overlap` | 0 |
