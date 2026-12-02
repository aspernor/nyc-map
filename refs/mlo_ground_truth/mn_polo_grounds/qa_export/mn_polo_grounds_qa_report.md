# NYC 1:1 MLO QA Audit Report — `mn_polo_grounds` (Harlem - Polo Grounds Towers)
- **Generated (UTC):** 2026-12-02T04:28:03Z
- **Global Origin XY (m):** `[4072.752, 8146.798]` | **Tile Size:** `560.62m × 560.0m`
- **Tile Seam Ownership:** `61` owned • `9` border-neighbor • `321` skyline
- **Sea-Level Elevation (NAVD88):** `2.44m` to `50.6m` (true core slope: `48.16m`)
- **Context Layers:** `129` roads (`nyc_cscl`) • `0` parks/courts • `97` trees • `51` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `70` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `prewar_apartment` | 26 |
| `nycha_tower` | 16 |
| `brownstone_rowhouse` | 13 |
| `school_civic` | 6 |
| `tenement_bodega` | 3 |
| `commercial_strip` | 3 |
| `church_civic` | 1 |
| `gas_station` | 1 |
| `industrial_auto` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `49` (total blind-spot owned: `61`)
- **Storefronts Missing Detected Street-Facing Edge:** `0`

## 3. Special Landmarks Roster

### `gas_station` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 89 ST NICHOLAS PLACE | `G4` | 1920 | 6.1m (2F) | Yes | `neighbor_overlap` | 0 |

### `school_civic` (6)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 474 WEST 159 STREET | `I5` | 1901 | 17.61m (4F) | No | `owned` | 0 |
| 2987 8 AVENUE | `W1` | 1966 | 10.8m (3F) | No | `owned` | 0 |
| 2930 8 AVENUE | `N2` | 1954 | 11.17m (3F) | No | `owned` | 0 |
| 250 BRADHURST AVENUE | `P5` | 2017 | 8.67m (4F) | No | `owned` | 0 |
| 2930 8 AVENUE | `N2` | 1954 | 4.47m (1F) | No | `owned` | 0 |
| 2987 8 AVENUE | `W1` | 1966 | 5.49m (3F) | No | `owned` | 0 |

### `church_civic` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 2005 AMSTERDAM AVENUE | `M1` | 1910 | 16.84m (4F) | No | `neighbor_overlap` | 0 |

### `nycha_tower` (16)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 159-04 HARLEM RIVER DRIVE | `D7` | 1950 | 38.32m (14F) | No | `owned` | 0 |
| 2927 8 AVENUE | `D7` | 2004 | 3.96m (1F) | No | `owned` | 0 |
| 159-04 HARLEM RIVER DRIVE | `D7` | 1950 | 37.9m (14F) | No | `owned` | 0 |
| 2927 8 AVENUE | `D7` | 2004 | 11.28m (3F) | No | `owned` | 0 |
| 159-04 HARLEM RIVER DRIVE | `D7` | 1950 | 38.21m (14F) | No | `owned` | 0 |
| 159-04 HARLEM RIVER DRIVE | `D7` | 1950 | 37.46m (14F) | No | `owned` | 0 |
| 159-04 HARLEM RIVER DRIVE | `D7` | 1950 | 37.93m (14F) | No | `owned` | 0 |
| 159-04 HARLEM RIVER DRIVE | `D7` | 1950 | 38.78m (14F) | No | `owned` | 0 |
| 159-04 HARLEM RIVER DRIVE | `D7` | 1950 | 38.42m (14F) | No | `owned` | 0 |
| 159-04 HARLEM RIVER DRIVE | `D7` | 1950 | 37.34m (14F) | No | `owned` | 0 |
| 2927 8 AVENUE | `D7` | 2004 | 80.16m (30F) | No | `owned` | 0 |
| 2927 8 AVENUE | `D7` | 2004 | 5.69m (2F) | No | `owned` | 0 |
| 2927 8 AVENUE | `D7` | 2004 | 83.11m (30F) | No | `owned` | 0 |
| 2927 8 AVENUE | `D7` | 2004 | 4.21m (1F) | No | `owned` | 0 |
| 2927 8 AVENUE | `D7` | 2004 | 79.99m (30F) | No | `owned` | 0 |
| 2927 8 AVENUE | `D7` | 2004 | 80.43m (30F) | No | `owned` | 0 |

### `industrial_auto` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 302 WEST 155 STREET | `G9` | 1910 | 9.87m (3F) | No | `owned` | 0 |
