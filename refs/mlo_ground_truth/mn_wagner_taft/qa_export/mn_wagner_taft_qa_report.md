# NYC 1:1 MLO QA Audit Report — `mn_wagner_taft` (East Harlem - Wagner & Taft)
- **Generated (UTC):** 2026-12-01T09:50:31Z
- **Global Origin XY (m):** `[4173.938, 4587.41]` | **Tile Size:** `560.35m × 560.0m`
- **Tile Seam Ownership:** `429` owned • `33` border-neighbor • `537` skyline
- **Sea-Level Elevation (NAVD88):** `1.22m` to `6.1m` (true core slope: `4.88m`)
- **Context Layers:** `75` roads (`nyc_cscl`) • `0` parks/courts • `463` trees • `88` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `462` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `brownstone_rowhouse` | 167 |
| `tenement_bodega` | 130 |
| `prewar_apartment` | 29 |
| `commercial_strip` | 26 |
| `school_civic` | 26 |
| `modern_infill` | 25 |
| `industrial_auto` | 21 |
| `church_civic` | 19 |
| `nycha_tower` | 9 |
| `postwar_apartment` | 8 |
| `gas_station` | 1 |
| `outer_boro_house` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `417` (total blind-spot owned: `429`)
- **Storefronts Missing Detected Street-Facing Edge:** `1`

## 3. Special Landmarks Roster

### `gas_station` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2322 1 AVENUE | `G4` | 1956 | 4.04m (1F) | Yes | `owned` | 0 |

### `school_civic` (26)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 223 EAST 117 STREET | `N2` | 1999 | 22.46m (6F) | No | `owned` | 0 |
| 225 EAST 119 STREET | `W1` | 1965 | 11.71m (3F) | No | `owned` | 0 |
| 213 EAST 117 STREET | `P5` | 1930 | 10.31m (3F) | No | `owned` | 0 |
| 219 EAST 121 STREET | `I5` | 1992 | 18.1m (6F) | No | `owned` | 0 |
| 1921 LEXINGTON AVENUE | `W1` | 1960 | 14.03m (4F) | No | `owned` | 0 |
| 239 EAST 121 STREET | `I9` | 1999 | 17.77m (6F) | No | `owned` | 0 |
| 305 EAST 117 STREET | `W1` | 1961 | 4.66m (1F) | No | `owned` | 0 |
| 433 EAST 119 STREET | `N4` | 2009 | 27.43m (8F) | No | `neighbor_overlap` | 0 |
| 2345 1 AVENUE | `W1` | 1956 | 16.36m (4F) | No | `owned` | 0 |
| 413 EAST 120 STREET | `W1` | 1954 | 25.6m (5F) | No | `neighbor_overlap` | 0 |
| 2180 3 AVENUE | `W5` | 2010 | 17.07m (8F) | No | `neighbor_overlap` | 0 |
| 1921 LEXINGTON AVENUE | `W1` | 1960 | 9.95m (4F) | No | `owned` | 0 |
| 305 EAST 117 STREET | `W1` | 1961 | 14.59m (4F) | No | `owned` | 0 |
| 309 EAST 118 STREET | `I7` | 1996 | 26.55m (7F) | No | `owned` | 0 |
| 2350 2 AVENUE | `P5` | - | 13.02m (4F) | No | `owned` | 0 |
| 244 EAST 121 STREET | `N9` | 1994 | 18.08m (6F) | No | `owned` | 0 |
| 2369 2 AVENUE | `I5` | 1900 | 11.77m (3F) | No | `owned` | 0 |
| 2435 1 AVENUE | `Q3` | 1975 | 3.96m (1F) | No | `owned` | 0 |
| 2435 1 AVENUE | `Q3` | 1975 | 4.27m (1F) | No | `owned` | 0 |
| EAST 124 STREET | `Q3` | - | 4.27m (1F) | No | `owned` | 0 |

### `church_civic` (19)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 220 EAST 118 STREET | `M1` | 1920 | 6.34m (2F) | No | `owned` | 0 |
| 226 EAST 116 STREET | `M1` | 1910 | 14.45m (4F) | No | `owned` | 0 |
| 220 EAST 118 STREET | `M1` | 1920 | 12.53m (4F) | No | `owned` | 0 |
| 207 EAST 121 STREET | `M1` | 1920 | 4.88m (1F) | No | `owned` | 0 |
| 175 EAST 120 STREET | `M1` | 1900 | 9.03m (2F) | No | `owned` | 0 |
| 216 EAST 116 STREET | `M1` | 1925 | 20.76m (6F) | No | `neighbor_overlap` | 0 |
| 2135 3 AVENUE | `M1` | 1900 | 17.17m (5F) | No | `neighbor_overlap` | 0 |
| 426 EAST 119 STREET | `M9` | 1890 | 11.36m (2F) | No | `owned` | 0 |
| 442 EAST 119 STREET | `M1` | 1900 | 34.11m (2F) | No | `owned` | 0 |
| 204 EAST 119 STREET | `M1` | 1920 | 4.2m (1F) | No | `owned` | 0 |
| 233 EAST 116 STREET | `M1` | 1910 | 16.91m (2F) | No | `owned` | 0 |
| 2158 3 AVENUE | `M9` | 1915 | 13.52m (3F) | No | `neighbor_overlap` | 0 |
| 2302 2 AVENUE | `M1` | 1910 | 6.96m (2F) | No | `owned` | 0 |
| 325 EAST 118 STREET | `M1` | 1987 | 12.2m (4F) | No | `owned` | 0 |
| 444 EAST 119 STREET | `M3` | 1910 | 14.76m (4F) | No | `neighbor_overlap` | 0 |
| 5 SYLVAN COURT | `M3` | 1930 | 9.09m (2F) | No | `owned` | 0 |
| 169 EAST 121 STREET | `M1` | 1900 | 13.77m (2F) | No | `owned` | 0 |
| 237 EAST 123 STREET | `M1` | 1910 | 16.18m (2F) | No | `neighbor_overlap` | 0 |
| 2238 3 AVENUE | `M1` | 1900 | 13.83m (3F) | No | `owned` | 0 |

### `modern_infill` (25)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2205 3 AVENUE | `RM` | 2008 | 36.27m (12F) | Yes | `owned` | 0 |
| 249 EAST 118 STREET | `RM` | 2008 | 35.66m (10F) | Yes | `owned` | 0 |
| 2182 3 AVENUE | `D7` | 2008 | 41.79m (11F) | Yes | `owned` | 0 |
| 225 EAST 118 STREET | `D3` | 2007 | 21.03m (7F) | No | `owned` | 0 |
| 2182 3 AVENUE | `D7` | 2008 | 36.58m (11F) | Yes | `owned` | 0 |
| 2223 3 AVENUE | `D3` | 2008 | 41.16m (12F) | Yes | `owned` | 0 |
| 2211 3 AVENUE | `RM` | 2015 | 35.36m (11F) | Yes | `owned` | 0 |
| 2182 3 AVENUE | `D7` | 2008 | 22.74m (11F) | Yes | `owned` | 0 |
| 208 EAST 119 STREET | `D1` | 2018 | 24.38m (8F) | No | `owned` | 0 |
| 221 EAST 117 STREET | `D1` | 2023 | 32.31m (6F) | No | `owned` | 0 |
| 2183 3RD AVENUE | `RR` | 2015 | 36.58m (12F) | Yes | `owned` | 0 |
| 2139 3 AVENUE | `RM` | 2015 | 26.52m (8F) | Yes | `neighbor_overlap` | 0 |
| 346 EAST 119 STREET | `R4` | 2007 | 20.58m (6F) | No | `owned` | 0 |
| 409 EAST 120 STREET | `RR` | 2017 | 36.58m (12F) | Yes | `owned` | 0 |
| EAST 118 STREET | `D7` | 2020 | 24.38m (8F) | Yes | `neighbor_overlap` | 0 |
| 342 EAST 119 STREET | `D4` | 2004 | 21.7m (8F) | No | `owned` | 0 |
| 328 EAST 119 STREET | `R4` | 2008 | 28.96m (7F) | No | `owned` | 0 |
| 416 EAST 120 STREET | `D1` | 2008 | 19.08m (6F) | No | `owned` | 0 |
| 333 EAST 119 STREET | `D4` | 2005 | 21.31m (8F) | No | `owned` | 0 |
| 2338 2 AVENUE | `D6` | 2015 | 28.96m (9F) | Yes | `owned` | 0 |

### `postwar_apartment` (8)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 150 EAST 120 STREET | `D1` | 1984 | 23.6m (8F) | No | `owned` | 0 |
| 2383 2 AVENUE | `D9` | 1974 | 99.18m (35F) | Yes | `owned` | 0 |
| 244 EAST 117 STREET | `C1` | 1950 | 19.67m (6F) | No | `owned` | 0 |
| 210 EAST 118 STREET | `D1` | 2003 | 21.27m (7F) | No | `owned` | 0 |
| 2243 3 AVENUE | `D9` | 1974 | 98.76m (35F) | Yes | `owned` | 0 |
| 158 EAST 122 STREET | `D7` | 2002 | 20.86m (6F) | Yes | `neighbor_overlap` | 0 |
| 211 EAST 122 STREET | `D9` | 1974 | 98.71m (35F) | Yes | `owned` | 0 |
| 2391 2 AVENUE | `D9` | 1974 | 98.8m (35F) | Yes | `owned` | 0 |

### `nycha_tower` (9)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2340 2 AVENUE | `D3` | 1957 | 43.37m (16F) | No | `owned` | 0 |
| 2340 2 AVENUE | `D3` | 1957 | 43.44m (16F) | No | `owned` | 0 |
| 2340 2 AVENUE | `D3` | 1957 | 43.27m (16F) | No | `owned` | 0 |
| 2340 2 AVENUE | `D3` | 1957 | 43.22m (16F) | No | `owned` | 0 |
| 2340 2 AVENUE | `D3` | 1957 | 43.66m (16F) | No | `owned` | 0 |
| 2340 2 AVENUE | `D3` | 1957 | 19.35m (6F) | No | `owned` | 0 |
| 307 EAST 117 STREET | `D7` | 1973 | 7.01m (2F) | No | `owned` | 0 |
| 2340 2 AVENUE | `D3` | 1957 | 19.09m (6F) | No | `owned` | 0 |
| 2340 2 AVENUE | `D3` | 1957 | 42.74m (16F) | No | `owned` | 0 |

### `industrial_auto` (21)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 218 EAST 121 STREET | `E1` | 1999 | 6.1m (2F) | No | `owned` | 0 |
| 207 EAST 119 STREET | `E2` | 1895 | 23.44m (6F) | No | `owned` | 0 |
| 2292 2 AVENUE | `E1` | 1994 | 9.14m (2F) | No | `owned` | 0 |
| 220 EAST 117 STREET | `G1` | 1925 | 10.09m (2F) | No | `owned` | 0 |
| 235 EAST 120 STREET | `G1` | 1990 | 8.65m (3F) | No | `owned` | 0 |
| 229 EAST 120 STREET | `E1` | 1910 | 13.43m (4F) | No | `owned` | 0 |
| 232 EAST 121 STREET | `E7` | 2004 | 15.64m (4F) | No | `owned` | 0 |
| 213 EAST 121 STREET | `E1` | 1900 | 17.31m (4F) | No | `owned` | 0 |
| 225 EAST 120 STREET | `E7` | 1910 | 17.55m (5F) | No | `owned` | 0 |
| 2293 2 AVENUE | `E1` | 1910 | 5.95m (2F) | No | `owned` | 0 |
| 230 EAST 122 STREET | `F5` | 1920 | 9.78m (2F) | No | `owned` | 0 |
| 355 EAST 119 STREET | `G2` | 1910 | 3.46m (1F) | No | `owned` | 0 |
| 413 EAST 119 STREET | `E1` | 1920 | 7.71m (2F) | No | `owned` | 0 |
| 403 EAST 118 STREET | `E9` | 1952 | 6.89m (2F) | No | `owned` | 0 |
| 415 EAST 119 STREET | `E1` | 1920 | 4.17m (1F) | No | `owned` | 0 |
| 228 EAST 117 STREET | `E2` | 1916 | 6.15m (2F) | No | `owned` | 0 |
| 236 EAST 117 STREET | `E2` | 1916 | 5.12m (1F) | No | `owned` | 0 |
| 355 EAST 119 STREET | `G2` | 1910 | 3.35m (1F) | No | `owned` | 0 |
| 211 EAST 120 STREET | `E9` | 1954 | 4.52m (1F) | No | `owned` | 0 |
| 2287 2 AVENUE | `E9` | 1915 | 10.36m (3F) | No | `owned` | 0 |
