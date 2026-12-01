# 32-Slot Manifest Seam, Shoreline & Bluff Audit

- **Total Slots:** `32` (`17` Wave 1 + `15` Wave 2)
- **Unique `(width x depth)` Parcel Sizes:** `32/32`
- **Global Minimum Inter-Slot Clearance:** `26.88 m` (gate `>= 18.0 m`)
- **Waterfront Shoreline-Snapped Slots:** `11` (`0.0 m²` outside `land_game_v6.geojson`)
- **Bluff Retaining-Collar Tagged Slots:** `4` (`<= 15%` direct grade)

| Slot | Wave | Archetype | Dimensions (m) | Verts | Min Neighbor Clearance | Waterfront / Collar | Bluff Tags |
| :--- | :---: | :--- | :---: | :---: | :--- | :--- | :--- |
| `bx_rpt` | 1 | `highrise_tower` | 188.0 x 131.4 | 8 | `304.2m` (`bx_highbridge`) | **YES** (`5.2m`, edges `[2, 3, 4, 5, 6]`) | — |
| `bx_highbridge` | 1 | `nycha_6story` | 138.0 x 102.0 | 4 | `191.2m` (`mn_polo_grounds`) | No (`88.0m`) | — |
| `bx_sevside_187` | 1 | `brownstone_walkup` | 114.1 x 83.0 | 4 | `151.4m` (`bx_monterey`) | No (`455.1m`) | — |
| `bx_courtlandt` | 1 | `cruciform_slab` | 136.0 x 106.1 | 4 | `148.1m` (`bx_st_marys`) | No (`207.2m`) | — |
| `bx_mott_haven` | 1 | `cruciform_slab` | 154.0 x 114.0 | 4 | `131.1m` (`bx_st_marys`) | No (`92.3m`) | — |
| `bx_monterey` | 1 | `nycha_6story` | 122.0 x 90.0 | 4 | `151.4m` (`bx_sevside_187`) | No (`528.9m`) | — |
| `mn_sugar_hill` | 1 | `brownstone_walkup` | 116.0 x 84.0 | 4 | `47.2m` (`mn_polo_grounds`) | No (`136.4m`) | mn_polo_grounds (-6.1m, 12.9%) |
| `mn_polo_grounds` | 1 | `highrise_tower` | 155.9 x 112.0 | 5 | `47.2m` (`mn_sugar_hill`) | **YES** (`4.6m`, edges `[2, 3]`) | mn_sugar_hill (+6.1m, 12.9%) |
| `mn_grant` | 1 | `cruciform_slab` | 146.0 x 108.0 | 4 | `26.9m` (`mn_st_nicholas`) | No (`87.1m`) | — |
| `mn_wagner_taft` | 1 | `cruciform_slab` | 150.0 x 113.7 | 9 | `45.0m` (`mn_jefferson`) | **YES** (`5.4m`, edges `[2, 3, 4, 5, 6, 7]`) | — |
| `bk_brownsville` | 1 | `cruciform_slab` | 144.0 x 106.0 | 4 | `50.6m` (`bk_howard`) | No (`650.1m`) | — |
| `bk_canarsie` | 1 | `canarsie_detached` | 106.1 x 79.9 | 4 | `39.5m` (`bk_breukelen`) | No (`797.6m`) | — |
| `bk_flatbush` | 1 | `brownstone_walkup` | 118.1 x 86.0 | 4 | `472.5m` (`bk_coney_island_surfside`) | No (`482.0m`) | — |
| `bk_bedstuy_marcy` | 1 | `nycha_6story` | 158.0 x 118.0 | 4 | `516.7m` (`mn_smith_baruch`) | No (`105.2m`) | — |
| `bk_east_ny_pink` | 1 | `cruciform_slab` | 142.0 x 108.0 | 4 | `341.8m` (`bk_breukelen`) | No (`169.9m`) | — |
| `qn_queensbridge` | 1 | `nycha_6story` | 160.0 x 116.1 | 9 | `43.3m` (`qn_ravenswood`) | **YES** (`4.5m`, edges `[2, 3, 4, 5, 6, 7]`) | — |
| `qn_south_jamaica` | 1 | `nycha_6story` | 134.0 x 97.9 | 4 | `520.2m` (`qn_queensbridge`) | No (`386.7m`) | — |
| `bx_gun_hill` | 2 | `nycha_6story` | 129.0 x 94.0 | 4 | `140.9m` (`bx_edenwald`) | No (`185.3m`) | — |
| `bx_edenwald` | 2 | `cruciform_slab` | 140.0 x 104.1 | 4 | `140.9m` (`bx_gun_hill`) | No (`101.3m`) | — |
| `bx_forest` | 2 | `cruciform_slab` | 130.0 x 96.0 | 4 | `167.8m` (`bx_courtlandt`) | No (`415.8m`) | — |
| `bx_st_marys` | 2 | `cruciform_slab` | 132.0 x 99.9 | 4 | `131.1m` (`bx_mott_haven`) | No (`245.3m`) | — |
| `mn_st_nicholas` | 2 | `cruciform_slab` | 126.0 x 95.0 | 4 | `26.9m` (`mn_grant`) | No (`205.9m`) | — |
| `mn_jefferson` | 2 | `cruciform_slab` | 128.0 x 96.2 | 7 | `45.0m` (`mn_wagner_taft`) | **YES** (`5.2m`, edges `[2, 3, 4, 5]`) | — |
| `mn_smith_baruch` | 2 | `cruciform_slab` | 148.0 x 106.5 | 6 | `516.7m` (`bk_bedstuy_marcy`) | **YES** (`4.7m`, edges `[2, 3, 4]`) | — |
| `bk_howard` | 2 | `cruciform_slab` | 124.1 x 92.0 | 4 | `50.6m` (`bk_brownsville`) | No (`556.7m`) | — |
| `bk_breukelen` | 2 | `nycha_6story` | 135.0 x 99.0 | 4 | `39.5m` (`bk_canarsie`) | No (`685.1m`) | — |
| `bk_red_hook` | 2 | `nycha_6story` | 145.0 x 74.2 | 10 | `672.4m` (`bk_coney_island_surfside`) | **YES** (`4.5m`, edges `[1, 2, 3, 4, 5, 6, 7]`) | — |
| `bk_coney_island_surfside` | 2 | `highrise_tower` | 150.0 x 122.0 | 7 | `472.5m` (`bk_flatbush`) | **YES** (`5.5m`, edges `[2, 3, 4, 5]`) | — |
| `qn_ravenswood` | 2 | `nycha_6story` | 138.9 x 101.0 | 4 | `43.3m` (`qn_queensbridge`) | **YES** (`5.5m`, edges `[2]`) | — |
| `qn_astoria` | 2 | `nycha_6story` | 142.9 x 103.0 | 6 | `47.6m` (`qn_ravenswood`) | **YES** (`5.5m`, edges `[2, 3, 4]`) | — |
| `si_park_hill` | 2 | `nycha_6story` | 125.0 x 91.1 | 4 | `38.0m` (`si_stapleton`) | No (`134.4m`) | si_stapleton (-4.6m, 12.1%) |
| `si_stapleton` | 2 | `nycha_6story` | 137.1 x 95.6 | 13 | `38.0m` (`si_park_hill`) | **YES** (`4.8m`, edges `[2, 3, 4, 5, 6, 7, 8, 9, 10, 11]`) | si_park_hill (+4.6m, 12.1%) |
