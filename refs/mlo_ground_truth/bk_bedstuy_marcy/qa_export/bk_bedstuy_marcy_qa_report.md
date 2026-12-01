# NYC 1:1 MLO QA Audit Report — `bk_bedstuy_marcy` (Brooklyn - Bed-Stuy & Marcy)
- **Generated (UTC):** 2026-12-01T09:54:07Z
- **Global Origin XY (m):** `[2976.566, -6676.616]` | **Tile Size:** `519.53m × 520.0m`
- **Tile Seam Ownership:** `193` owned • `30` border-neighbor • `714` skyline
- **Sea-Level Elevation (NAVD88):** `3.05m` to `10.36m` (true core slope: `7.31m`)
- **Context Layers:** `71` roads (`nyc_cscl`) • `0` parks/courts • `164` trees • `61` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `223` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `brownstone_rowhouse` | 45 |
| `outer_boro_house` | 39 |
| `prewar_apartment` | 35 |
| `nycha_tower` | 28 |
| `tenement_bodega` | 22 |
| `modern_infill` | 21 |
| `industrial_auto` | 18 |
| `postwar_apartment` | 6 |
| `school_civic` | 4 |
| `commercial_strip` | 4 |
| `church_civic` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `181` (total blind-spot owned: `193`)
- **Storefronts Missing Detected Street-Facing Edge:** `5`

## 3. Special Landmarks Roster

### `school_civic` (4)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 130 NOSTRAND AVENUE | `I5` | 1938 | 3.37m (1F) | No | `owned` | 0 |
| 662 PARK AVENUE | `W1` | 1959 | 4.87m (1F) | No | `owned` | 0 |
| 120 MARTIN L KING PLACE | `W1` | 1957 | 15.58m (4F) | No | `owned` | 0 |
| 662 PARK AVENUE | `W1` | 1959 | 11.7m (3F) | No | `owned` | 0 |

### `church_civic` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 874 MYRTLE AVENUE | `M1` | 1931 | 8.54m (3F) | No | `owned` | 0 |

### `modern_infill` (21)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 114 STOCKTON STREET | `RM` | 2018 | 20.73m (6F) | Yes | `owned` | 0 |
| 108 MARTIN L KING PLACE | `C1` | 2008 | 14.94m (4F) | No | `owned` | 0 |
| 585 MARCY AVENUE | `RM` | 2011 | 24.46m (6F) | Yes | `neighbor_overlap` | 0 |
| 859 MYRTLE AVENUE | `RM` | 2018 | 20.73m (10F) | Yes | `owned` | 0 |
| 519 MARCY AVENUE | `D9` | 2005 | 35.03m (9F) | No | `owned` | 0 |
| 104 MARTIN LUTHER KING PLACE | `R1` | 2019 | 21.34m (5F) | No | `owned` | 0 |
| 871 MYRTLE AVENUE | `D7` | 2019 | 20.73m (8F) | Yes | `owned` | 0 |
| 88 STOCKTON STREET | `RM` | 2018 | 20.42m (9F) | Yes | `owned` | 0 |
| 567 MARCY AVENUE | `RM` | 2018 | 20.73m (9F) | Yes | `owned` | 0 |
| 104 STOCKTON STREET | `RM` | 2018 | 20.73m (6F) | Yes | `owned` | 0 |
| 565 FLUSHING AVENUE | `RM` | 2016 | 28.96m (8F) | Yes | `owned` | 0 |
| 591 FLUSHING AVENUE | `D1` | 2004 | 27.74m (7F) | No | `owned` | 0 |
| 563 FLUSHING AVENUE | `D7` | 2004 | 27.8m (8F) | Yes | `owned` | 0 |
| 577 FLUSHING AVENUE | `RM` | 2018 | 25.91m (8F) | Yes | `owned` | 0 |
| 589 FLUSHING AVENUE | `D1` | 2004 | 23.77m (7F) | No | `owned` | 0 |
| 593 FLUSHING AVENUE | `R4` | 2005 | 24.69m (7F) | No | `owned` | 0 |
| 279 LEE AVENUE | `D1` | 2004 | 22.56m (7F) | No | `neighbor_overlap` | 0 |
| 587 FLUSHING AVENUE | `D1` | 2004 | 27.74m (7F) | No | `owned` | 0 |
| 446 MARCY AVENUE | `RM` | 2007 | 28.37m (7F) | Yes | `neighbor_overlap` | 0 |
| 134 STOCKTON STREET | `RM` | 2018 | 20.73m (6F) | Yes | `owned` | 0 |

### `postwar_apartment` (6)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 543 FLUSHING AVENUE | `R4` | 2001 | 24.99m (7F) | No | `owned` | 0 |
| 547 FLUSHING AVENUE | `R4` | 2001 | 24.99m (7F) | No | `owned` | 0 |
| 555 FLUSHING AVENUE | `R4` | 2003 | 24.99m (7F) | No | `owned` | 0 |
| 559 FLUSHING AVENUE | `R4` | 2002 | 25.3m (8F) | No | `owned` | 0 |
| 248 WALLABOUT STREET | `R4` | 2001 | 24.99m (8F) | No | `neighbor_overlap` | 0 |
| 551 FLUSHING AVENUE | `R4` | 2003 | 24.99m (7F) | No | `owned` | 0 |

### `nycha_tower` (28)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 111 NOSTRAND AVENUE | `D3` | 1962 | 19.96m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 21.25m (6F) | No | `owned` | 0 |
| 111 NOSTRAND AVENUE | `D3` | 1962 | 21.32m (6F) | No | `owned` | 0 |
| 111 NOSTRAND AVENUE | `D3` | 1962 | 17.06m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 16.91m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 19.45m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 20.23m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 20.39m (6F) | No | `owned` | 0 |
| 111 NOSTRAND AVENUE | `D3` | 1962 | 20.04m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 19.85m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 16.57m (6F) | No | `owned` | 0 |
| 111 NOSTRAND AVENUE | `D3` | 1962 | 17.65m (6F) | No | `owned` | 0 |
| 111 NOSTRAND AVENUE | `D3` | 1962 | 20.46m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 17.36m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 19.42m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 19.57m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 20.68m (6F) | No | `owned` | 0 |
| 111 NOSTRAND AVENUE | `D3` | 1962 | 20.96m (6F) | No | `owned` | 0 |
| 111 NOSTRAND AVENUE | `D3` | 1962 | 20.39m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 19.86m (6F) | No | `owned` | 0 |

### `industrial_auto` (18)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 475 MARCY AVENUE | `F5` | 1930 | 5.49m (2F) | No | `owned` | 0 |
| 475 MARCY AVENUE | `F5` | 1930 | 35.94m (8F) | No | `owned` | 0 |
| 475 MARCY AVENUE | `F5` | 1930 | 12.5m (4F) | No | `owned` | 0 |
| 117 SANDFORD STREET | `G9` | 1931 | 4.51m (1F) | No | `owned` | 0 |
| 122 NOSTRAND AVENUE | `F5` | 1931 | 4.86m (1F) | No | `owned` | 0 |
| 138 NOSTRAND AVENUE | `F9` | 1988 | 7.01m (2F) | No | `owned` | 0 |
| 544 PARK AVENUE | `F5` | 1959 | 26.88m (5F) | No | `neighbor_overlap` | 0 |
| 743 MYRTLE AVENUE | `F9` | 1988 | 7.17m (2F) | No | `neighbor_overlap` | 0 |
| 115 SANDFORD STREET | `G9` | 1930 | 3.27m (1F) | No | `owned` | 0 |
| 105 SANDFORD STREET | `F5` | 1931 | 5.25m (2F) | No | `neighbor_overlap` | 0 |
| 109 SANDFORD STREET | `E1` | 1931 | 4.42m (1F) | No | `owned` | 0 |
| 95 SANDFORD STREET | `E1` | 1931 | 4.25m (1F) | No | `neighbor_overlap` | 0 |
| 107 SANDFORD STREET | `F5` | 1931 | 4.78m (1F) | No | `neighbor_overlap` | 0 |
| 475 MARCY AVENUE | `F5` | 1930 | 19.56m (8F) | No | `owned` | 0 |
| 475 MARCY AVENUE | `F5` | 1930 | 35.6m (8F) | No | `owned` | 0 |
| 475 MARCY AVENUE | `F5` | 1930 | 16.15m (8F) | No | `owned` | 0 |
| 475 MARCY AVENUE | `F5` | 1930 | 14.17m (8F) | No | `owned` | 0 |
| 475 MARCY AVENUE | `F5` | 1930 | 16.14m (8F) | No | `owned` | 0 |
