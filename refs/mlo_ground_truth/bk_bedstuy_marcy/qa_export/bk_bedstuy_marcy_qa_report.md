# NYC 1:1 MLO QA Audit Report — `bk_bedstuy_marcy` (Brooklyn - Bed-Stuy & Marcy Houses)
- **Generated (UTC):** 2026-12-02T04:27:32Z
- **Global Origin XY (m):** `[2858.515, -6720.832]` | **Tile Size:** `519.52m × 520.0m`
- **Tile Seam Ownership:** `183` owned • `32` border-neighbor • `793` skyline
- **Sea-Level Elevation (NAVD88):** `3.35m` to `10.67m` (true core slope: `7.32m`)
- **Context Layers:** `73` roads (`nyc_cscl`) • `0` parks/courts • `155` trees • `57` hydrants • `0` POIs
- **Street Photos:** `0` posed cameras (`0` GPS-calibrated) | Years: `{}`
- **QA Verification:** `0` verified • `0` needs fix • `215` unverified

## 1. Archetype Mix (Core Tile)
| Archetype | Count |
| :--- | ---: |
| `brownstone_rowhouse` | 51 |
| `nycha_tower` | 28 |
| `industrial_auto` | 28 |
| `tenement_bodega` | 26 |
| `modern_infill` | 21 |
| `prewar_apartment` | 21 |
| `outer_boro_house` | 16 |
| `commercial_strip` | 13 |
| `school_civic` | 8 |
| `postwar_apartment` | 2 |
| `church_civic` | 1 |

## 2. Automated Anomaly Checks
- **Time-Travel Photo Mismatches (`yearbuilt >= 2010` w/ older photos):** `0`
- **Elevation Outliers (>10m jump vs. 5 nearest neighbors):** `0`
- **Owned Street-Facing Buildings w/ 0 Matched Photos:** `174` (total blind-spot owned: `183`)
- **Storefronts Missing Detected Street-Facing Edge:** `1`

## 3. Special Landmarks Roster

### `school_civic` (8)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 130 NOSTRAND AVENUE | `I5` | 1938 | 3.37m (1F) | No | `owned` | 0 |
| 96 SANDFORD STREET | `W2` | 1931 | 5.1m (1F) | No | `owned` | 0 |
| 73 WALWORTH STREET | `W2` | 1931 | 5.5m (2F) | No | `owned` | 0 |
| 79 WALWORTH STREET | `W2` | 1931 | 5.2m (1F) | No | `owned` | 0 |
| 96 SANDFORD STREET | `W2` | 1931 | 9.75m (3F) | No | `owned` | 0 |
| 89 WALWORTH STREET | `W9` | 1977 | 5.81m (2F) | No | `owned` | 0 |
| 662 PARK AVENUE | `W1` | 1959 | 4.87m (1F) | No | `owned` | 0 |
| 84 SANDFORD STREET | `W2` | 1922 | 23.24m (6F) | No | `owned` | 0 |

### `church_civic` (1)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 104 WALWORTH STREET | `M1` | 2019 | 12.19m (4F) | No | `neighbor_overlap` | 0 |

### `modern_infill` (21)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 535 FLUSHING AVENUE | `RM` | 2015 | 21.34m (6F) | Yes | `neighbor_overlap` | 0 |
| 122 SANDFORD STREET | `D3` | 2023 | 32.92m (10F) | No | `owned` | 0 |
| 735 MYRTLE AVENUE | `DB` | 2025 | 28.96m (8F) | Yes | `owned` | 0 |
| 543 MARCY AVENUE | `C1` | 2017 | 17.68m (4F) | No | `owned` | 0 |
| 527 FLUSHING AVENUE | `R1` | 2013 | 21.34m (6F) | No | `owned` | 0 |
| 774 MYRTLE AVENUE | `D1` | 2008 | 15.24m (5F) | No | `owned` | 0 |
| 756 MYRTLE AVENUE | `RM` | 2007 | 26.21m (6F) | Yes | `neighbor_overlap` | 0 |
| 782 MYRTLE AVENUE | `RM` | 2010 | 18.29m (6F) | Yes | `owned` | 0 |
| 778 MYRTLE AVENUE | `D6` | 2023 | 28.04m (9F) | Yes | `owned` | 0 |
| 108 MARTIN L KING PLACE | `C1` | 2008 | 14.94m (4F) | No | `owned` | 0 |
| 585 MARCY AVENUE | `RM` | 2011 | 24.46m (6F) | Yes | `owned` | 0 |
| 859 MYRTLE AVENUE | `RM` | 2018 | 20.73m (10F) | Yes | `neighbor_overlap` | 0 |
| 519 MARCY AVENUE | `D9` | 2005 | 35.03m (9F) | No | `owned` | 0 |
| 808 MYRTLE AVENUE | `D9` | 2008 | 25.08m (6F) | Yes | `owned` | 0 |
| 802 MYRTLE AVENUE | `D6` | 2016 | 30.18m (9F) | Yes | `owned` | 0 |
| 104 MARTIN LUTHER KING PLACE | `R1` | 2019 | 21.34m (5F) | No | `owned` | 0 |
| 812 MYRTLE AVENUE | `RM` | 2016 | 25.6m (7F) | Yes | `owned` | 0 |
| 88 STOCKTON STREET | `RM` | 2018 | 20.42m (9F) | Yes | `owned` | 0 |
| 567 MARCY AVENUE | `RM` | 2018 | 20.73m (9F) | Yes | `owned` | 0 |
| 582 MARCY AVENUE | `R1` | 2007 | 15.85m (4F) | No | `neighbor_overlap` | 0 |

### `postwar_apartment` (2)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 547 FLUSHING AVENUE | `R4` | 2001 | 24.99m (7F) | No | `neighbor_overlap` | 0 |
| 543 FLUSHING AVENUE | `R4` | 2001 | 24.99m (7F) | No | `neighbor_overlap` | 0 |

### `nycha_tower` (28)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 111 NOSTRAND AVENUE | `D3` | 1962 | 17.65m (6F) | No | `owned` | 0 |
| 111 NOSTRAND AVENUE | `D3` | 1962 | 20.46m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 17.36m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 19.42m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 19.57m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 20.68m (6F) | No | `owned` | 0 |
| 111 NOSTRAND AVENUE | `D3` | 1962 | 20.96m (6F) | No | `owned` | 0 |
| 111 NOSTRAND AVENUE | `D3` | 1962 | 20.39m (6F) | No | `owned` | 0 |
| 111 NOSTRAND AVENUE | `D3` | 1962 | 17.06m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 16.91m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 19.45m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 20.23m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 20.39m (6F) | No | `owned` | 0 |
| 111 NOSTRAND AVENUE | `D3` | 1962 | 20.04m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 19.85m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 16.57m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 19.86m (6F) | No | `owned` | 0 |
| 21 NOSTRAND AVENUE | `D6` | 1958 | 20.08m (6F) | No | `owned` | 0 |
| 111 NOSTRAND AVENUE | `D3` | 1962 | 3.96m (1F) | No | `owned` | 0 |
| 111 NOSTRAND AVENUE | `D3` | 1962 | 19.88m (6F) | No | `owned` | 0 |

### `industrial_auto` (28)
| Address / Landmark | PLUTO | Built | Height | Storefront | Seam | Photos |
| :--- | :--- | ---: | ---: | :---: | :--- | ---: |
| 502 FLUSHING AVENUE | `F5` | 1931 | 4.4m (1F) | No | `owned` | 0 |
| 117 SANDFORD STREET | `G9` | 1931 | 4.51m (1F) | No | `owned` | 0 |
| 122 NOSTRAND AVENUE | `F5` | 1931 | 4.86m (1F) | No | `owned` | 0 |
| 138 NOSTRAND AVENUE | `F9` | 1988 | 7.01m (2F) | No | `owned` | 0 |
| 102 SANDFORD STREET | `E1` | 1931 | 8.08m (2F) | No | `owned` | 0 |
| 544 PARK AVENUE | `F5` | 1959 | 26.88m (5F) | No | `owned` | 0 |
| 98 SANDFORD STREET | `F1` | 1931 | 4.97m (1F) | No | `owned` | 0 |
| 743 MYRTLE AVENUE | `F9` | 1988 | 7.17m (2F) | No | `owned` | 0 |
| 115 SANDFORD STREET | `G9` | 1930 | 3.27m (1F) | No | `owned` | 0 |
| 105 SANDFORD STREET | `F5` | 1931 | 5.25m (2F) | No | `owned` | 0 |
| 109 SANDFORD STREET | `E1` | 1931 | 4.42m (1F) | No | `owned` | 0 |
| 124 WALWORTH STREET | `F5` | 1931 | 7.57m (2F) | No | `owned` | 0 |
| 95 SANDFORD STREET | `E1` | 1931 | 4.25m (1F) | No | `owned` | 0 |
| 109 WALWORTH STREET | `F5` | 1931 | 8.46m (2F) | No | `owned` | 0 |
| 39 WALWORTH STREET | `E1` | 1964 | 6.45m (2F) | No | `owned` | 0 |
| 107 SANDFORD STREET | `F5` | 1931 | 4.78m (1F) | No | `owned` | 0 |
| 103 WALWORTH STREET | `E1` | 1940 | 8.23m (2F) | No | `owned` | 0 |
| 103 WALWORTH STREET | `E1` | 1940 | 8.23m (2F) | No | `owned` | 0 |
| 475 MARCY AVENUE | `F5` | 1930 | 35.6m (8F) | No | `owned` | 0 |
| 475 MARCY AVENUE | `F5` | 1930 | 14.17m (8F) | No | `neighbor_overlap` | 0 |
