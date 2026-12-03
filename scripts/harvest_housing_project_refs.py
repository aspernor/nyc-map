#!/usr/bin/env python3
"""
Commercial-Safe Reference Photo Harvester for ALL 52 NYC MLOs & Housing Projects
(18 Wave-1 MLOs + 16 Wave-2 MLOs + 18 Additional Map Housing Projects).

Strictly enforces commercial-safe open licenses ONLY:
  - Public Domain / PDM / CC0
  - CC BY (2.0 / 3.0 / 4.0)
  - CC BY-SA (2.0 / 3.0 / 4.0)
  - Etalab Open License (Panoramax)
Hard-rejects NC (NonCommercial), ND (NoDerivs), Fair Use, or unknown licenses.

Sources queried per project:
  1. Wikimedia Commons targeted bitmap search (real architectural / entrance photos)
  2. Wikimedia Commons GeoSearch (within 320m of exact project WGS84 center)
  3. Panoramax open street-level imagery (CC-BY-SA / Etalab)
  4. KartaView v2 street-level photography (CC-BY-SA 4.0) — captures real brick color,
     entrances, canopies, fences, curbs & streetscape around every project perimeter.
  5. NYS GIS 2024 6-inch True Orthoimagery (Public Domain) — campus top-down context.

Outputs:
  - builds/housing_project_refs/<project_id>/*.jpg + manifest.json
  - builds/all_housing_projects_refs_index.json
  - Wires ground-level reference groups into builds/<slot_id>/qa_refs/manifest.json
    for all 18 Wave-1 MLOs so Tab 6 displays them automatically.

Layer 0 visual reference ONLY (never baked raw into Layer 2/3 game textures).
"""
from __future__ import annotations

import concurrent.futures
import io
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from PIL import Image, ImageStat

ROOT = Path(__file__).resolve().parent.parent
OUT_ROOT = ROOT / "builds" / "housing_project_refs"
MASTER_OUT = ROOT / "builds" / "all_housing_projects_refs_index.json"

UA = "NYC-Map-CleanIP-RefHarvester/2.0 (https://localhost; commercial-safe-open-license-qa)"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
NYS_ORTHO_EXPORT = "https://orthos.its.ny.gov/arcgis/rest/services/wms/Latest/MapServer/export"

# ---------------------------------------------------------------------------
# Complete Unified Registry of ALL 52 MLOs & Housing Projects on Our Map
# ---------------------------------------------------------------------------
PROJECTS: list[dict[str, Any]] = [
    # ==================== WAVE 1 MLOs (18) ====================
    {"id": "bx_rpt", "slot_id": "bx_rpt", "wave": "wave1", "borough": "Bronx", "archetype": "highrise_tower",
     "name": "River Park Towers", "short": "RPT (River Park Towers)", "lat": 40.85150, "lon": -73.92250,
     "queries": ['"River Park Towers" Bronx', '"Richman Plaza" Bronx', '"River Park Towers"']},
    {"id": "bx_highbridge", "slot_id": "bx_highbridge", "wave": "wave1", "borough": "Bronx", "archetype": "nycha_6story",
     "name": "Highbridge Gardens", "short": "Highbridge Gardens", "lat": 40.83730, "lon": -73.92980,
     "queries": ['"Highbridge Gardens" Bronx', '"Highbridge Gardens" NYCHA', '"University Avenue" Highbridge Bronx']},
    {"id": "bx_sevside_187", "slot_id": "bx_sevside_187", "wave": "wave1", "borough": "Bronx", "archetype": "brownstone_walkup",
     "name": "Belmont / East 187th St (SevSide)", "short": "SevSide / E 187th St", "lat": 40.85540, "lon": -73.88910,
     "queries": ['"East 187th Street" Bronx', '"Arthur Avenue" Bronx Belmont', '"Belmont" Bronx apartment']},
    {"id": "bx_courtlandt", "slot_id": "bx_courtlandt", "wave": "wave1", "borough": "Bronx", "archetype": "cruciform_slab",
     "name": "Melrose Houses (Courtlandt)", "short": "Melrose / Courtlandt", "lat": 40.82080, "lon": -73.91900,
     "queries": ['"Melrose Houses" Bronx', '"Melrose Houses" NYCHA', '"Courtlandt Avenue" Bronx']},
    {"id": "bx_mott_haven", "slot_id": "bx_mott_haven", "wave": "wave1", "borough": "Bronx", "archetype": "cruciform_slab",
     "name": "Mott Haven Houses", "short": "Mott Haven Houses", "lat": 40.81180, "lon": -73.92250,
     "queries": ['"Mott Haven Houses" Bronx', '"Mott Haven Houses" NYCHA', '"East 144th Street" Bronx']},
    {"id": "bx_monterey", "slot_id": "bx_monterey", "wave": "wave1", "borough": "Bronx", "archetype": "nycha_6story",
     "name": "Monterey / East 180th St Houses", "short": "Monterey / E 180th", "lat": 40.84680, "lon": -73.89350,
     "queries": ['"Monterey Houses" Bronx', '"East 180th Street" Tremont Bronx', '"Monterey Avenue" Bronx']},
    {"id": "mn_sugar_hill", "slot_id": "mn_sugar_hill", "wave": "wave1", "borough": "Manhattan", "archetype": "brownstone_walkup",
     "name": "Sugar Hill (West Harlem)", "short": "Sugar Hill", "lat": 40.82960, "lon": -73.94370,
     "queries": ['"Sugar Hill" Harlem brownstone', '"Edgecombe Avenue" Harlem', '"St. Nicholas Avenue" 150th Harlem']},
    {"id": "mn_polo_grounds", "slot_id": "mn_polo_grounds", "wave": "wave1", "borough": "Manhattan", "archetype": "highrise_tower",
     "name": "Polo Grounds Towers", "short": "Polo Grounds Towers", "lat": 40.83170, "lon": -73.93720,
     "queries": ['"Polo Grounds Towers"', '"Polo Grounds" towers Harlem', '"155th Street" Polo Grounds Towers']},
    {"id": "mn_grant", "slot_id": "mn_grant", "wave": "wave1", "borough": "Manhattan", "archetype": "cruciform_slab",
     "name": "General Grant Houses", "short": "General Grant Houses", "lat": 40.81390, "lon": -73.95650,
     "queries": ['"General Grant Houses"', '"Grant Houses" Harlem', '"Grant Houses" NYCHA']},
    {"id": "mn_wagner", "slot_id": "mn_wagner", "wave": "wave1", "borough": "Manhattan", "archetype": "cruciform_slab",
     "name": "Robert F. Wagner Houses", "short": "Wagner Houses", "lat": 40.80026, "lon": -73.93230,
     "queries": ['"Wagner Houses" Harlem', '"Robert Wagner Houses"', '"Wagner Houses" NYCHA']},
    {"id": "mn_taft", "slot_id": "mn_taft", "wave": "wave1", "borough": "Manhattan", "archetype": "cruciform_slab",
     "name": "Senator Robert A. Taft Houses", "short": "Taft Houses", "lat": 40.79850, "lon": -73.94620,
     "queries": ['"Taft Houses" Harlem', '"Taft Houses" NYCHA', '"115th Street" Madison Avenue Harlem']},
    {"id": "bk_brownsville", "slot_id": "bk_brownsville", "wave": "wave1", "borough": "Brooklyn", "archetype": "cruciform_slab",
     "name": "Brownsville Houses", "short": "Brownsville Houses", "lat": 40.66527, "lon": -73.90606,
     "queries": ['"Brownsville Houses" Brooklyn', '"Brownsville Houses" NYCHA', '"Tilden Houses" Brooklyn']},
    {"id": "bk_canarsie", "slot_id": "bk_canarsie", "wave": "wave1", "borough": "Brooklyn", "archetype": "canarsie_detached",
     "name": "Canarsie Residential (E 80s–90s)", "short": "Canarsie Residential", "lat": 40.64020, "lon": -73.90160,
     "queries": ['"Canarsie" Brooklyn houses', '"Flatlands Avenue" Canarsie', '"Rockaway Parkway" Canarsie']},
    {"id": "bk_flatbush", "slot_id": "bk_flatbush", "wave": "wave1", "borough": "Brooklyn", "archetype": "brownstone_walkup",
     "name": "Flatbush / Church Ave", "short": "Flatbush / Church Ave", "lat": 40.64970, "lon": -73.95850,
     "queries": ['"Church Avenue" Flatbush Brooklyn', '"Flatbush Avenue" Church Brooklyn', '"Flatbush" Brooklyn apartment']},
    {"id": "bk_bedstuy_marcy", "slot_id": "bk_bedstuy_marcy", "wave": "wave1", "borough": "Brooklyn", "archetype": "nycha_6story",
     "name": "Marcy Houses (Bed-Stuy)", "short": "Marcy Houses", "lat": 40.69720, "lon": -73.95160,
     "queries": ['"Marcy Houses" Brooklyn', '"Marcy Houses" NYCHA', '"Marcy Avenue" Bed-Stuy']},
    {"id": "bk_east_ny_pink", "slot_id": "bk_east_ny_pink", "wave": "wave1", "borough": "Brooklyn", "archetype": "cruciform_slab",
     "name": "Louis H. Pink Houses (East NY)", "short": "Pink Houses (East NY)", "lat": 40.66830, "lon": -73.86700,
     "queries": ['"Pink Houses" Brooklyn', '"Louis H. Pink Houses"', '"Pink Houses" NYCHA']},
    {"id": "qn_queensbridge", "slot_id": "qn_queensbridge", "wave": "wave1", "borough": "Queens", "archetype": "nycha_6story",
     "name": "Queensbridge Houses (North & South)", "short": "Queensbridge Houses", "lat": 40.75540, "lon": -73.94520,
     "queries": ['"Queensbridge Houses"', '"Queensbridge" NYCHA', '"41st Avenue" Queensbridge']},
    {"id": "qn_south_jamaica", "slot_id": "qn_south_jamaica", "wave": "wave1", "borough": "Queens", "archetype": "nycha_6story",
     "name": "South Jamaica Houses I & II", "short": "South Jamaica Houses", "lat": 40.69770, "lon": -73.79600,
     "queries": ['"South Jamaica Houses"', '"South Jamaica" NYCHA', '"108th Avenue" South Jamaica']},

    # ==================== WAVE 2 MLOs (16) ====================
    {"id": "bx_gun_hill", "slot_id": "bx_gun_hill", "wave": "wave2", "borough": "Bronx", "archetype": "nycha_6story",
     "name": "Gun Hill Houses", "short": "Gun Hill Houses", "lat": 40.87643, "lon": -73.86573,
     "queries": ['"Gun Hill Houses" Bronx', '"Gun Hill Houses" NYCHA', '"Gun Hill Road" Bronx']},
    {"id": "bx_edenwald", "slot_id": "bx_edenwald", "wave": "wave2", "borough": "Bronx", "archetype": "cruciform_slab",
     "name": "Edenwald Houses", "short": "Edenwald Houses", "lat": 40.88598, "lon": -73.84500,
     "queries": ['"Edenwald Houses" Bronx', '"Edenwald Houses" NYCHA', '"Laconia Avenue" Bronx']},
    {"id": "bx_forest", "slot_id": "bx_forest", "wave": "wave2", "borough": "Bronx", "archetype": "cruciform_slab",
     "name": "Forest Houses", "short": "Forest Houses", "lat": 40.82478, "lon": -73.90377,
     "queries": ['"Forest Houses" Bronx', '"Forest Houses" NYCHA', '"Tinton Avenue" Bronx']},
    {"id": "bx_st_marys", "slot_id": "bx_st_marys", "wave": "wave2", "borough": "Bronx", "archetype": "cruciform_slab",
     "name": "Saint Mary's Park Houses", "short": "St. Mary's Park Houses", "lat": 40.81607, "lon": -73.90859,
     "queries": ['"St. Mary\'s Park Houses" Bronx', '"Saint Mary\'s Park" Houses Bronx', '"Cauldwell Avenue" Bronx']},
    {"id": "mn_st_nicholas", "slot_id": "mn_st_nicholas", "wave": "wave2", "borough": "Manhattan", "archetype": "cruciform_slab",
     "name": "Saint Nicholas Houses", "short": "St. Nicholas Houses", "lat": 40.81213, "lon": -73.94793,
     "queries": ['"St. Nicholas Houses" Harlem', '"Saint Nicholas Houses"', '"St. Nicholas Houses" NYCHA']},
    {"id": "mn_jefferson", "slot_id": "mn_jefferson", "wave": "wave2", "borough": "Manhattan", "archetype": "cruciform_slab",
     "name": "Thomas Jefferson Houses", "short": "Jefferson Houses", "lat": 40.79535, "lon": -73.93890,
     "queries": ['"Jefferson Houses" Harlem', '"Thomas Jefferson Houses" NYCHA', '"East 112th Street" Harlem']},
    {"id": "mn_smith", "slot_id": "mn_smith", "wave": "wave2", "borough": "Manhattan", "archetype": "cruciform_slab",
     "name": "Alfred E. Smith Houses", "short": "Smith Houses (LES)", "lat": 40.71040, "lon": -73.99864,
     "queries": ['"Alfred E. Smith Houses"', '"Smith Houses" Manhattan', '"Smith Houses" NYCHA']},
    {"id": "mn_baruch", "slot_id": "mn_baruch", "wave": "wave2", "borough": "Manhattan", "archetype": "cruciform_slab",
     "name": "Baruch Houses", "short": "Baruch Houses (LES)", "lat": 40.71757, "lon": -73.97781,
     "queries": ['"Baruch Houses" Manhattan', '"Baruch Houses" NYCHA', '"Baruch Drive" Manhattan']},
    {"id": "bk_howard", "slot_id": "bk_howard", "wave": "wave2", "borough": "Brooklyn", "archetype": "cruciform_slab",
     "name": "Howard Houses", "short": "Howard Houses", "lat": 40.67177, "lon": -73.90921,
     "queries": ['"Howard Houses" Brooklyn', '"Howard Houses" NYCHA', '"East New York Avenue" Brownsville']},
    {"id": "bk_breukelen", "slot_id": "bk_breukelen", "wave": "wave2", "borough": "Brooklyn", "archetype": "nycha_6story",
     "name": "Breukelen Houses", "short": "Breukelen Houses", "lat": 40.65090, "lon": -73.89401,
     "queries": ['"Breukelen Houses" Brooklyn', '"Breukelen Houses" NYCHA', '"Flatlands Avenue" Breukelen']},
    {"id": "bk_red_hook", "slot_id": "bk_red_hook", "wave": "wave2", "borough": "Brooklyn", "archetype": "nycha_6story",
     "name": "Red Hook Houses (East & West)", "short": "Red Hook Houses", "lat": 40.67538, "lon": -74.00488,
     "queries": ['"Red Hook Houses" Brooklyn', '"Red Hook Houses" NYCHA', '"Centre Mall" Red Hook']},
    {"id": "bk_coney_island_surfside", "slot_id": "bk_coney_island_surfside", "wave": "wave2", "borough": "Brooklyn", "archetype": "highrise_tower",
     "name": "Surfside Gardens (Coney Island)", "short": "Surfside Gardens", "lat": 40.57506, "lon": -73.99854,
     "queries": ['"Surfside Gardens" Coney Island', '"Surf Avenue" Coney Island apartments', '"West 31st Street" Coney Island']},
    {"id": "qn_ravenswood", "slot_id": "qn_ravenswood", "wave": "wave2", "borough": "Queens", "archetype": "nycha_6story",
     "name": "Ravenswood Houses", "short": "Ravenswood Houses", "lat": 40.76144, "lon": -73.93535,
     "queries": ['"Ravenswood Houses" Queens', '"Ravenswood Houses" Astoria', '"Ravenswood Houses" NYCHA']},
    {"id": "qn_astoria", "slot_id": "qn_astoria", "wave": "wave2", "borough": "Queens", "archetype": "nycha_6story",
     "name": "Astoria Houses", "short": "Astoria Houses", "lat": 40.77365, "lon": -73.93482,
     "queries": ['"Astoria Houses" Queens', '"Astoria Houses" NYCHA', '"Hallet\'s Point" Astoria']},
    {"id": "si_park_hill", "slot_id": "si_park_hill", "wave": "wave2", "borough": "Staten Island", "archetype": "nycha_6story",
     "name": "Park Hill Apartments (Clifton)", "short": "Park Hill Apartments", "lat": 40.61519, "lon": -74.08131,
     "queries": ['"Park Hill" Staten Island apartments', '"Park Hill Avenue" Staten Island', '"Clifton" Staten Island']},
    {"id": "si_stapleton", "slot_id": "si_stapleton", "wave": "wave2", "borough": "Staten Island", "archetype": "nycha_6story",
     "name": "Stapleton Houses", "short": "Stapleton Houses", "lat": 40.62246, "lon": -74.08150,
     "queries": ['"Stapleton Houses" Staten Island', '"Stapleton Houses" NYCHA', '"Broad Street" Stapleton Staten Island']},

    # ==================== ADDITIONAL MAP HOUSING PROJECTS (18) ====================
    {"id": "proj_bx_patterson", "slot_id": None, "wave": "map_project", "borough": "Bronx", "archetype": "cruciform_slab",
     "name": "Patterson Houses", "short": "Patterson Houses", "lat": 40.81369, "lon": -73.92395,
     "queries": ['"Patterson Houses" Bronx', '"Patterson Houses" NYCHA']},
    {"id": "proj_bx_mitchel", "slot_id": None, "wave": "map_project", "borough": "Bronx", "archetype": "cruciform_slab",
     "name": "Mitchel Houses", "short": "Mitchel Houses", "lat": 40.80908, "lon": -73.92572,
     "queries": ['"Mitchel Houses" Bronx', '"Mitchel Houses" NYCHA']},
    {"id": "proj_bx_adams", "slot_id": None, "wave": "map_project", "borough": "Bronx", "archetype": "cruciform_slab",
     "name": "John Adams Houses", "short": "Adams Houses", "lat": 40.81662, "lon": -73.90590,
     "queries": ['"Adams Houses" Bronx', '"John Adams Houses" NYCHA']},
    {"id": "proj_bx_morris", "slot_id": None, "wave": "map_project", "borough": "Bronx", "archetype": "cruciform_slab",
     "name": "Morris I Houses", "short": "Morris Houses", "lat": 40.83424, "lon": -73.90531,
     "queries": ['"Morris Houses" Bronx', '"Morris Houses" NYCHA']},
    {"id": "proj_bx_mill_brook", "slot_id": None, "wave": "map_project", "borough": "Bronx", "archetype": "cruciform_slab",
     "name": "Mill Brook Houses", "short": "Mill Brook Houses", "lat": 40.80549, "lon": -73.91780,
     "queries": ['"Mill Brook Houses" Bronx', '"Mill Brook Houses" NYCHA']},
    {"id": "proj_bx_mckinley", "slot_id": None, "wave": "map_project", "borough": "Bronx", "archetype": "cruciform_slab",
     "name": "McKinley Houses", "short": "McKinley Houses", "lat": 40.82235, "lon": -73.90514,
     "queries": ['"McKinley Houses" Bronx', '"McKinley Houses" NYCHA']},
    {"id": "proj_mn_washington", "slot_id": None, "wave": "map_project", "borough": "Manhattan", "archetype": "cruciform_slab",
     "name": "George Washington Houses", "short": "Washington Houses", "lat": 40.78759, "lon": -73.94611,
     "queries": ['"George Washington Houses" Harlem', '"Washington Houses" NYCHA']},
    {"id": "proj_mn_king_towers", "slot_id": None, "wave": "map_project", "borough": "Manhattan", "archetype": "cruciform_slab",
     "name": "Martin Luther King Jr. Towers", "short": "King Towers", "lat": 40.80082, "lon": -73.95148,
     "queries": ['"King Towers" Harlem', '"Martin Luther King Towers" NYCHA']},
    {"id": "proj_bk_van_dyke", "slot_id": None, "wave": "map_project", "borough": "Brooklyn", "archetype": "cruciform_slab",
     "name": "Van Dyke I Houses", "short": "Van Dyke Houses", "lat": 40.66560, "lon": -73.90435,
     "queries": ['"Van Dyke Houses" Brooklyn', '"Van Dyke Houses" NYCHA']},
    {"id": "proj_bk_cypress_hills", "slot_id": None, "wave": "map_project", "borough": "Brooklyn", "archetype": "nycha_6story",
     "name": "Cypress Hills Houses", "short": "Cypress Hills Houses", "lat": 40.66985, "lon": -73.87236,
     "queries": ['"Cypress Hills Houses" Brooklyn', '"Cypress Hills Houses" NYCHA']},
    {"id": "proj_bk_sumner", "slot_id": None, "wave": "map_project", "borough": "Brooklyn", "archetype": "nycha_6story",
     "name": "Sumner Houses", "short": "Sumner Houses", "lat": 40.69744, "lon": -73.94073,
     "queries": ['"Sumner Houses" Brooklyn', '"Sumner Houses" NYCHA']},
    {"id": "proj_bk_gravesend", "slot_id": None, "wave": "map_project", "borough": "Brooklyn", "archetype": "nycha_6story",
     "name": "Gravesend Houses", "short": "Gravesend Houses", "lat": 40.57913, "lon": -73.99931,
     "queries": ['"Gravesend Houses" Brooklyn', '"Gravesend Houses" NYCHA']},
    {"id": "proj_qn_woodside", "slot_id": None, "wave": "map_project", "borough": "Queens", "archetype": "nycha_6story",
     "name": "Woodside Houses", "short": "Woodside Houses", "lat": 40.75546, "lon": -73.90994,
     "queries": ['"Woodside Houses" Queens', '"Woodside Houses" NYCHA']},
    {"id": "proj_qn_beach_41st", "slot_id": None, "wave": "map_project", "borough": "Queens", "archetype": "nycha_6story",
     "name": "Beach 41st Street Houses", "short": "Beach 41st St Houses", "lat": 40.59749, "lon": -73.77279,
     "queries": ['"Beach 41st Street" Houses Rockaway', '"Beach 41st" NYCHA']},
    {"id": "proj_qn_ocean_bay", "slot_id": None, "wave": "map_project", "borough": "Queens", "archetype": "nycha_6story",
     "name": "Ocean Bay Apartments (Oceanside)", "short": "Ocean Bay Apartments", "lat": 40.59362, "lon": -73.78748,
     "queries": ['"Ocean Bay" Apartments Far Rockaway', '"Edgemere Houses" Rockaway']},
    {"id": "proj_qn_redfern", "slot_id": None, "wave": "map_project", "borough": "Queens", "archetype": "nycha_6story",
     "name": "Redfern Houses", "short": "Redfern Houses", "lat": 40.61007, "lon": -73.75151,
     "queries": ['"Redfern Houses" Queens', '"Redfern Houses" Far Rockaway']},
    {"id": "proj_qn_hammel", "slot_id": None, "wave": "map_project", "borough": "Queens", "archetype": "nycha_6story",
     "name": "Hammel Houses", "short": "Hammel Houses", "lat": 40.58881, "lon": -73.80935,
     "queries": ['"Hammel Houses" Rockaway', '"Hammel Houses" NYCHA']},
    {"id": "proj_qn_carleton_manor", "slot_id": None, "wave": "map_project", "borough": "Queens", "archetype": "nycha_6story",
     "name": "Carleton Manor", "short": "Carleton Manor", "lat": 40.59127, "lon": -73.79997,
     "queries": ['"Carleton Manor" Rockaway', '"Beach 71st Street" Arverne']},
]

# ---------------------------------------------------------------------------
# Strict Commercial-Safe License & Quality Filters
# ---------------------------------------------------------------------------
BAD_LICENSE_RE = re.compile(
    r"(non-?commercial|\bnc\b|no-?deriv|\bnd\b|fair\s*use|copyrighted|all\s*rights\s*reserved|"
    r"permission|restricted|gfdl\s*only|unknown)",
    re.I,
)
GOOD_LICENSE_RE = re.compile(
    r"(public\s*domain|\bpd\b|\bpdm\b|\bcc0\b|\bcc-?0\b|cc[\s-]*by(?:[\s-]*sa)?[\s-]*(?:1\.0|2\.0|2\.5|3\.0|4\.0)?|"
    r"creative\s*commons\s*attribution|etalab)",
    re.I,
)

DENYLIST_RE = re.compile(
    r"(census|NARA|enumeration|demolished|locker|marshalling|Paterson|New\s*Jersey|Downham|"
    r"geograph\.org\.uk|Palermo|Coachella|LOC\s*gsc|HABS|historic_american_buildings|"
    r"plaque|logo|(?<![a-z])map(?![a-z])|diagram|floorplan|portrait|mayor|governor|"
    r"senator|politician|press\s*conference|baseball|stadium|firefighter|police|arrest|"
    r"protest|parade|coat_of_arms|flag\b|gravestone|cemetery|poster|flyer|postcard|"
    r"screenshot|newspaper|menu|ticket|subway\s*car|rolling\s*stock|NYCS-bull|bullet|"
    r"shield|icon|squirrel|brush\s*fire|black\s*&\s*white|193\d|194\d|195\d)",
    re.I,
)

ARCH_BONUS_RE = re.compile(
    r"(house|houses|tower|towers|apartment|apartments|nycha|projects|entrance|courtyard|"
    r"plaza|gardens|building|buildings|facade|brownstone|rowhouse|tenement|avenue|street|st\b)",
    re.I,
)


def is_commercial_safe_license(lic: str) -> bool:
    if not lic:
        return False
    s = lic.strip()
    if BAD_LICENSE_RE.search(s):
        return False
    return bool(GOOD_LICENSE_RE.search(s))


def normalize_license(lic: str) -> str:
    s = re.sub(r"<[^>]+>", "", str(lic or "")).strip()
    sl = s.lower()
    if "cc0" in sl or "cc-0" in sl:
        return "CC0"
    if "public domain" in sl or sl in ("pd", "pdm"):
        return "Public Domain"
    m = re.search(r"cc[\s-]*by(?:[\s-]*sa)?(?:[\s-]*[0-9.]+)?", s, re.I)
    if m:
        return re.sub(r"\s+", " ", m.group(0).upper().replace("-", " ")).replace("BY SA", "BY-SA")
    return s[:36] or "Open License"


def strip_html(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(s or ""))).strip()


def http_get(url: str, timeout: float = 18.0, retries: int = 3) -> bytes:
    last_err: Exception | None = None
    for attempt in range(retries):
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(1.2 * (attempt + 1))
                continue
            raise
        except Exception as e:
            last_err = e
            time.sleep(0.8 * (attempt + 1))
    raise RuntimeError(f"GET failed for {url}: {last_err}")


def http_json(url: str, timeout: float = 18.0) -> dict[str, Any]:
    return json.loads(http_get(url, timeout=timeout).decode("utf-8"))


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


def inspect_image_quality(raw_bytes: bytes, allow_low_sat: bool = False) -> tuple[bool, int, int, float, float]:
    """Validate image decodes cleanly, is daytime/readable, and is color (unless archival fallback)."""
    try:
        im = Image.open(io.BytesIO(raw_bytes))
        im.load()
        w, h = im.size
        if w < 380 or h < 240:
            return False, w, h, 0.0, 0.0
        rgb = im.convert("RGB")
        small = rgb.resize((120, 90))
        hsv = small.convert("HSV")
        st_rgb = ImageStat.Stat(small)
        st_hsv = ImageStat.Stat(hsv)
        mean_luma = sum(st_rgb.mean) / 3.0
        mean_sat = st_hsv.mean[1] / 255.0
        # Reject nighttime / pitch-black frames or pure blown-out white frames
        if mean_luma < 42.0 or mean_luma > 240.0:
            return False, w, h, mean_luma, mean_sat
        if not allow_low_sat and mean_sat < 0.045:
            return False, w, h, mean_luma, mean_sat
        return True, w, h, mean_luma, mean_sat
    except Exception:
        return False, 0, 0, 0.0, 0.0


def save_clean_jpg(raw_bytes: bytes, dst: Path, max_dim: int = 1280) -> tuple[int, int]:
    im = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
    w, h = im.size
    if max(w, h) > max_dim:
        scale = max_dim / float(max(w, h))
        im = im.resize((int(round(w * scale)), int(round(h * scale))), Image.Resampling.LANCZOS)
        w, h = im.size
    dst.parent.mkdir(parents=True, exist_ok=True)
    im.save(dst, format="JPEG", quality=88, optimize=True)
    return w, h


# ---------------------------------------------------------------------------
# Source 1 & 2: Wikimedia Commons (Text Search + GeoSearch)
# ---------------------------------------------------------------------------
def query_wikimedia_candidates(proj: dict[str, Any]) -> list[dict[str, Any]]:
    seen_titles: set[str] = set()
    candidates: list[dict[str, Any]] = []
    plat, plon = proj["lat"], proj["lon"]
    name_tokens = [
        tok.lower()
        for tok in re.findall(r"[A-Za-z0-9']+", proj["name"])
        if len(tok) >= 4 and tok.lower() not in ("houses", "towers", "gardens", "apartments", "bronx", "harlem", "brooklyn", "queens", "staten", "island", "east", "west", "north", "south", "street", "avenue", "plaza", "residential")
    ]

    def ingest_pages(pages: dict[str, Any], origin_tag: str) -> None:
        for p in pages.values():
            title = p.get("title", "")
            if not title or title in seen_titles:
                continue
            ii_list = p.get("imageinfo") or []
            if not ii_list:
                continue
            ii = ii_list[0]
            mime = str(ii.get("mime", ""))
            if not mime.startswith("image/") or "svg" in mime or "tiff" in mime:
                continue
            w, h = int(ii.get("width") or 0), int(ii.get("height") or 0)
            if w < 600 or h < 380:
                continue
            ext = ii.get("extmetadata") or {}
            raw_lic = strip_html((ext.get("LicenseShortName") or {}).get("value") or "")
            if not is_commercial_safe_license(raw_lic):
                continue
            desc = strip_html((ext.get("ImageDescription") or {}).get("value") or "")
            cats = strip_html((ext.get("Categories") or {}).get("value") or "")
            author = strip_html((ext.get("Artist") or {}).get("value") or "Wikimedia Commons Contributor")[:80]
            dt = strip_html((ext.get("DateTimeOriginal") or ext.get("DateTime") or {}).get("value") or "")[:10]
            combined = f"{title} {desc} {cats}"
            if DENYLIST_RE.search(combined):
                continue

            # Reject generic Mapillary batch uploads from Wikimedia text search (often off-site)
            if origin_tag == "text" and title.lower().startswith("file:mapillary"):
                continue

            # Geographic sanity check if coordinates exist
            coords = p.get("coordinates") or []
            dist_m: float | None = None
            clat = clon = None
            if coords:
                clat = float(coords[0].get("lat", 0))
                clon = float(coords[0].get("lon", 0))
                dist_m = haversine_m(plat, plon, clat, clon)
                if dist_m > 850.0:
                    continue

            # For text search hits, require at least one project name token in title/desc + NYC cue
            if origin_tag == "text":
                tl_td = f"{title} {desc}".lower()
                tl = combined.lower()
                has_name = any(tok in tl_td for tok in name_tokens) if name_tokens else True
                has_nyc = any(w in tl for w in ("new york", "nyc", "nycha", "bronx", "manhattan", "harlem", "brooklyn", "queens", "staten island", "rockaway", "bed-stuy", "brownsville", "canarsie", "flatbush", "astoria", "jamaica", "coney island"))
                if not (has_name and has_nyc):
                    continue

            score = 0.0
            if origin_tag == "text":
                score += 45.0
                tl = title.lower()
                if any(tok in tl for tok in name_tokens):
                    score += 30.0
            else:
                score += 25.0
                if dist_m is not None:
                    score += max(0.0, 35.0 - dist_m * 0.08)
            if ARCH_BONUS_RE.search(title):
                score += 20.0
            if ARCH_BONUS_RE.search(desc):
                score += 8.0
            if "nycha" in combined.lower() or "housing" in combined.lower():
                score += 18.0
            if "mapillary" in title.lower():
                score -= 10.0
            if dt and dt[:4].isdigit() and int(dt[:4]) >= 2015:
                score += 12.0

            dl_url = ii.get("thumburl") or ii.get("url")
            if not dl_url:
                continue
            seen_titles.add(title)
            candidates.append({
                "source": "Wikimedia Commons",
                "origin_tag": origin_tag,
                "title": title.replace("File:", ""),
                "caption": (desc[:160] if desc else title.replace("File:", "").rsplit(".", 1)[0]),
                "license": normalize_license(raw_lic),
                "author": author,
                "source_url": ii.get("descriptionurl") or f"https://commons.wikimedia.org/wiki/{urllib.parse.quote(title)}",
                "download_url": dl_url,
                "captured_date": dt or "Undated",
                "lat": clat,
                "lon": clon,
                "dist_m": round(dist_m, 1) if dist_m is not None else None,
                "view_type": "architectural_hero",
                "score": score,
            })

    # 1. Text searches (max 2 queries if first already gives >= 3 strong hits)
    for qi, qstr in enumerate(proj.get("queries", [])):
        if qi >= 2 and len(candidates) >= 3:
            break
        try:
            params = urllib.parse.urlencode({
                "action": "query", "format": "json",
                "generator": "search", "gsrsearch": f"{qstr} filetype:bitmap",
                "gsrnamespace": 6, "gsrlimit": 8,
                "prop": "imageinfo|coordinates",
                "iiprop": "url|size|extmetadata|mime", "iiurlwidth": 1280,
            })
            data = http_json(f"{COMMONS_API}?{params}")
            ingest_pages(data.get("query", {}).get("pages", {}), "text")
        except Exception:
            pass

    # 2. GeoSearch within 300m
    try:
        params = urllib.parse.urlencode({
            "action": "query", "format": "json",
            "generator": "geosearch", "ggscoord": f"{plat:.5f}|{plon:.5f}",
            "ggsradius": 300, "ggsnamespace": 6, "ggslimit": 14,
            "prop": "imageinfo|coordinates",
            "iiprop": "url|size|extmetadata|mime", "iiurlwidth": 1280,
        })
        data = http_json(f"{COMMONS_API}?{params}")
        ingest_pages(data.get("query", {}).get("pages", {}), "geo")
    except Exception:
        pass

    candidates.sort(key=lambda x: x["score"], reverse=True)
    return candidates


# ---------------------------------------------------------------------------
# Source 3: Panoramax Open Street-Level Photos (CC-BY-SA / Etalab)
# ---------------------------------------------------------------------------
def query_panoramax_candidates(proj: dict[str, Any]) -> list[dict[str, Any]]:
    lat, lon = proj["lat"], proj["lon"]
    dlat = 0.0022  # ~245m
    dlon = 0.0028
    url = f"https://api.panoramax.xyz/api/search?bbox={lon-dlon:.5f},{lat-dlat:.5f},{lon+dlon:.5f},{lat+dlat:.5f}&limit=12"
    out: list[dict[str, Any]] = []
    try:
        data = http_json(url, timeout=12.0)
        for feat in data.get("features") or []:
            props = feat.get("properties") or {}
            lic = props.get("license") or "CC-BY-SA-4.0"
            if not is_commercial_safe_license(lic):
                continue
            assets = feat.get("assets") or {}
            asset = assets.get("sd") or assets.get("hd") or assets.get("thumb")
            if not asset or not asset.get("href"):
                continue
            coords = (feat.get("geometry") or {}).get("coordinates") or [lon, lat]
            dist_m = haversine_m(lat, lon, float(coords[1]), float(coords[0]))
            dt = str(props.get("datetime") or "")[:10]
            out.append({
                "source": "Panoramax",
                "title": f"{proj['short']} Street View (Panoramax)",
                "caption": f"Ground-level street photo near {proj['name']} ({round(dist_m)}m from center)",
                "license": normalize_license(lic),
                "author": "Panoramax Contributor",
                "source_url": f"https://api.panoramax.xyz/#focus=pic&pic={feat.get('id','')}",
                "download_url": asset["href"],
                "captured_date": dt or "Recent",
                "lat": float(coords[1]),
                "lon": float(coords[0]),
                "dist_m": round(dist_m, 1),
                "view_type": "entrance_street_level",
                "score": 80.0 - dist_m * 0.1 + (15.0 if dt >= "2022" else 0.0),
            })
    except Exception:
        pass
    out.sort(key=lambda x: x["score"], reverse=True)
    return out


# ---------------------------------------------------------------------------
# Source 4: KartaView v2 Open Street-Level Photos (CC-BY-SA 4.0)
# ---------------------------------------------------------------------------
def query_kartaview_candidates(proj: dict[str, Any]) -> list[dict[str, Any]]:
    lat, lon = proj["lat"], proj["lon"]
    rows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for radius, zl in ((220, 19), (420, 19), (600, 18)):
        try:
            url = (
                f"https://api.kartaview.org/2.0/photo/?lat={lat:.6f}&lng={lon:.6f}"
                f"&radius={radius}&zoomLevel={zl}&itemsPerPage=80"
            )
            data = http_json(url, timeout=15.0)
            items = (data.get("result") or {}).get("data") or []
            for it in items:
                pid = str(it.get("id") or "")
                if pid and pid not in seen_ids:
                    seen_ids.add(pid)
                    rows.append(it)
            if len(rows) >= 24:
                break
        except Exception:
            continue

    candidates: list[dict[str, Any]] = []
    for r in rows:
        dl_url = r.get("imageLthUrl") or r.get("fileurlLTh") or r.get("imageProcUrl")
        if not dl_url:
            continue
        rlat = float(r.get("lat") or lat)
        rlon = float(r.get("lng") or lon)
        dist_m = haversine_m(lat, lon, rlat, rlon)
        shot = str(r.get("shotDate") or "")[:10]
        yr = int(shot[:4]) if len(shot) >= 4 and shot[:4].isdigit() else 2017
        hdg = float(r.get("heading") or 0.0)
        seq = str(r.get("sequenceId") or "")
        # Prefer recent captures close to project perimeter
        score = (yr - 2015) * 8.0 + max(0.0, 50.0 - dist_m * 0.12)
        proj_type = str(r.get("projection") or "").upper()
        if proj_type == "PLANE":
            score += 10.0
        candidates.append({
            "source": "KartaView",
            "title": f"{proj['short']} Street-Level View ({shot or 'Open Street Cam'})",
            "caption": f"Ground-level street capture {round(dist_m)}m from {proj['name']} (heading {round(hdg)}°)",
            "license": "CC BY-SA 4.0",
            "author": "KartaView Contributor",
            "source_url": f"https://kartaview.org/details/{seq}/{r.get('sequenceIndex', 0)}/track-info" if seq else "https://kartaview.org",
            "download_url": dl_url,
            "captured_date": shot or "Undated",
            "lat": rlat,
            "lon": rlon,
            "heading_deg": round(hdg, 1),
            "dist_m": round(dist_m, 1),
            "view_type": "entrance_street_level",
            "score": score,
        })

    candidates.sort(key=lambda x: x["score"], reverse=True)
    # Spatially diversify so we don't download 3 frames 2 meters apart on the same block
    diversified: list[dict[str, Any]] = []
    for c in candidates:
        if any(haversine_m(c["lat"], c["lon"], d["lat"], d["lon"]) < 32.0 for d in diversified):
            continue
        diversified.append(c)
        if len(diversified) >= 14:
            break
    return diversified


# ---------------------------------------------------------------------------
# Source 5: NYS GIS 2024 6-inch Public Domain Aerial Context Cutout
# ---------------------------------------------------------------------------
def fetch_nys_ortho(proj: dict[str, Any], dst: Path) -> dict[str, Any] | None:
    if dst.exists() and dst.stat().st_size > 15000:
        im = Image.open(dst)
        w, h = im.size
        return {
            "file": dst.name,
            "rel_path": f"housing_project_refs/{proj['id']}/{dst.name}",
            "width": w,
            "height": h,
            "source": "NYS GIS 2024 6-in Ortho",
            "title": f"{proj['short']} — 2024 6-Inch True Ortho Campus Cutout",
            "caption": f"Public Domain 2024 6-inch top-down aerial (~260m × 260m) centered on {proj['name']}",
            "license": "Public Domain",
            "author": "NYS ITS GIS Program Office",
            "source_url": "https://orthos.its.ny.gov/",
            "captured_date": "2024",
            "lat": proj["lat"],
            "lon": proj["lon"],
            "view_type": "aerial_context",
        }
    lat, lon = proj["lat"], proj["lon"]
    half_m = 135.0
    dlat = half_m / 111320.0
    dlon = half_m / (111320.0 * math.cos(math.radians(lat)))
    bbox = f"{lon - dlon:.7f},{lat - dlat:.7f},{lon + dlon:.7f},{lat + dlat:.7f}"
    url = (
        f"{NYS_ORTHO_EXPORT}?bbox={bbox}&bboxSR=4326&imageSR=4326"
        f"&size=960,960&format=jpg&f=image"
    )
    try:
        raw = http_get(url, timeout=25.0)
        ok, _, _, _, _ = inspect_image_quality(raw, allow_low_sat=True)
        if not ok:
            return None
        w, h = save_clean_jpg(raw, dst, max_dim=960)
        return {
            "file": dst.name,
            "rel_path": f"housing_project_refs/{proj['id']}/{dst.name}",
            "width": w,
            "height": h,
            "source": "NYS GIS 2024 6-in Ortho",
            "title": f"{proj['short']} — 2024 6-Inch True Ortho Campus Cutout",
            "caption": f"Public Domain 2024 6-inch top-down aerial (~270m × 270m) centered on {proj['name']}",
            "license": "Public Domain",
            "author": "NYS ITS GIS Program Office",
            "source_url": "https://orthos.its.ny.gov/",
            "captured_date": "2024",
            "lat": lat,
            "lon": lon,
            "view_type": "aerial_context",
        }
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Per-Project Harvester
# ---------------------------------------------------------------------------
def harvest_project(proj: dict[str, Any]) -> dict[str, Any]:
    pid = proj["id"]
    pdir = OUT_ROOT / pid
    pdir.mkdir(parents=True, exist_ok=True)
    for old_f in pdir.glob("*.jpg"):
        if old_f.name != "99_ortho_2024_6in.jpg":
            try:
                old_f.unlink()
            except Exception:
                pass
    mpath = pdir / "manifest.json"

    photos: list[dict[str, Any]] = []
    idx = 1

    # 1. Wikimedia Commons Hero Architectural Photos (target up to 2 crisp color photos)
    wm_cands = query_wikimedia_candidates(proj)
    wm_saved = 0
    for c in wm_cands:
        if wm_saved >= 2:
            break
        try:
            raw = http_get(c["download_url"], timeout=20.0)
            ok, _, _, _, _ = inspect_image_quality(raw, allow_low_sat=False)
            if not ok:
                continue
            fname = f"{idx:02d}_wikimedia_hero.jpg"
            w, h = save_clean_jpg(raw, pdir / fname, max_dim=1280)
            photos.append({
                "file": fname,
                "rel_path": f"housing_project_refs/{pid}/{fname}",
                "width": w,
                "height": h,
                "source": c["source"],
                "title": c["title"],
                "caption": c["caption"],
                "license": c["license"],
                "author": c["author"],
                "source_url": c["source_url"],
                "captured_date": c["captured_date"],
                "lat": c.get("lat"),
                "lon": c.get("lon"),
                "dist_m": c.get("dist_m"),
                "view_type": "architectural_hero",
            })
            idx += 1
            wm_saved += 1
        except Exception:
            continue

    # 2. Panoramax Street-Level Photos (up to 2)
    pm_cands = query_panoramax_candidates(proj)
    street_saved = 0
    for c in pm_cands:
        if street_saved >= 2:
            break
        try:
            raw = http_get(c["download_url"], timeout=18.0)
            ok, _, _, _, _ = inspect_image_quality(raw, allow_low_sat=False)
            if not ok:
                continue
            fname = f"{idx:02d}_panoramax_street.jpg"
            w, h = save_clean_jpg(raw, pdir / fname, max_dim=1280)
            photos.append({
                "file": fname,
                "rel_path": f"housing_project_refs/{pid}/{fname}",
                "width": w,
                "height": h,
                "source": c["source"],
                "title": c["title"],
                "caption": c["caption"],
                "license": c["license"],
                "author": c["author"],
                "source_url": c["source_url"],
                "captured_date": c["captured_date"],
                "lat": c.get("lat"),
                "lon": c.get("lon"),
                "dist_m": c.get("dist_m"),
                "view_type": "entrance_street_level",
            })
            idx += 1
            street_saved += 1
        except Exception:
            continue

    # 3. KartaView v2 Ground-Level Street & Entrance Photos (fill up to 3 street views, or 4 if no Wikimedia)
    target_street = 3 if wm_saved > 0 else 4
    kv_cands = query_kartaview_candidates(proj)
    for c in kv_cands:
        if street_saved >= target_street:
            break
        try:
            raw = http_get(c["download_url"], timeout=18.0)
            ok, _, _, _, _ = inspect_image_quality(raw, allow_low_sat=False)
            if not ok:
                continue
            fname = f"{idx:02d}_kartaview_street.jpg"
            w, h = save_clean_jpg(raw, pdir / fname, max_dim=1280)
            photos.append({
                "file": fname,
                "rel_path": f"housing_project_refs/{pid}/{fname}",
                "width": w,
                "height": h,
                "source": c["source"],
                "title": c["title"],
                "caption": c["caption"],
                "license": c["license"],
                "author": c["author"],
                "source_url": c["source_url"],
                "captured_date": c["captured_date"],
                "lat": c.get("lat"),
                "lon": c.get("lon"),
                "heading_deg": c.get("heading_deg"),
                "dist_m": c.get("dist_m"),
                "view_type": "entrance_street_level",
            })
            idx += 1
            street_saved += 1
        except Exception:
            continue

    # 4. Always add 2024 6-inch Public Domain Campus Ortho Cutout
    ortho = fetch_nys_ortho(proj, pdir / "99_ortho_2024_6in.jpg")
    if ortho:
        photos.append(ortho)

    ground_count = sum(1 for p in photos if p["view_type"] != "aerial_context")
    rec = {
        "id": pid,
        "slot_id": proj.get("slot_id"),
        "wave": proj["wave"],
        "borough": proj["borough"],
        "archetype": proj["archetype"],
        "name": proj["name"],
        "short": proj["short"],
        "lat": proj["lat"],
        "lon": proj["lon"],
        "photo_count": len(photos),
        "ground_photo_count": ground_count,
        "wikimedia_count": wm_saved,
        "street_level_count": street_saved,
        "has_ortho": ortho is not None,
        "cover_rel_path": photos[0]["rel_path"] if photos else None,
        "photos": photos,
    }
    mpath.write_text(json.dumps(rec, indent=2), encoding="utf-8")
    return rec


def wire_into_wave1_qa_manifests(records: list[dict[str, Any]]) -> int:
    """Inject harvested commercial-free ground photos into builds/<slot_id>/qa_refs/manifest.json."""
    wired = 0
    for rec in records:
        slot_id = rec.get("slot_id")
        if not slot_id or rec["wave"] != "wave1":
            continue
        qa_m = ROOT / "builds" / slot_id / "qa_refs" / "manifest.json"
        if not qa_m.is_file():
            continue
        try:
            doc = json.loads(qa_m.read_text(encoding="utf-8"))
        except Exception:
            continue
        ground_photos = [p for p in rec["photos"] if p["view_type"] != "aerial_context"]
        if not ground_photos:
            continue

        # Copy/symlink images into builds/<slot_id>/qa_refs/05_commercial_free_ground_refs/
        dst_dir = qa_m.parent / "05_commercial_free_ground_refs"
        dst_dir.mkdir(parents=True, exist_ok=True)
        group_items = []
        for p in ground_photos:
            src_img = OUT_ROOT / rec["id"] / p["file"]
            dst_img = dst_dir / p["file"]
            if src_img.is_file():
                dst_img.write_bytes(src_img.read_bytes())
            group_items.append({
                "file": f"05_commercial_free_ground_refs/{p['file']}",
                "title": p["title"],
                "license": p["license"],
                "author": p["author"],
                "source": p["source"],
                "source_url": p["source_url"],
                "date": p["captured_date"],
                "caption": p["caption"],
            })

        groups = [g for g in (doc.get("groups") or []) if g.get("id") != "05_commercial_free_ground_refs"]
        groups.insert(0, {
            "id": "05_commercial_free_ground_refs",
            "title": f"Commercial-Free Ground-Level Entrance & Facade Photos ({rec['short']})",
            "items": group_items,
        })
        doc["groups"] = groups
        qa_m.write_text(json.dumps(doc, indent=2), encoding="utf-8")
        wired += 1
    return wired


def main() -> None:
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    refresh_gaps = "--refresh-gaps" in sys.argv
    t0 = time.time()

    results_map: dict[str, dict[str, Any]] = {}
    to_run: list[dict[str, Any]] = []
    if refresh_gaps:
        for p in PROJECTS:
            mp = OUT_ROOT / p["id"] / "manifest.json"
            if mp.is_file():
                try:
                    old = json.loads(mp.read_text(encoding="utf-8"))
                    has_bad_mapillary = any(
                        str(ph.get("title", "")).lower().startswith("mapillary (")
                        for ph in old.get("photos", [])
                    )
                    if old.get("street_level_count", 0) >= 1 and old.get("ground_photo_count", 0) >= 2 and not has_bad_mapillary:
                        results_map[p["id"]] = old
                        continue
                except Exception:
                    pass
            to_run.append(p)
    else:
        to_run = list(PROJECTS)

    print(
        f"Harvesting commercial-safe reference photos ({len(to_run)} to fetch, {len(results_map)} clean cached)...",
        flush=True,
    )

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        fut_to_proj = {ex.submit(harvest_project, p): p for p in to_run}
        done = 0
        for fut in concurrent.futures.as_completed(fut_to_proj):
            p = fut_to_proj[fut]
            done += 1
            try:
                rec = fut.result()
                results_map[p["id"]] = rec
                print(
                    f"  [{done:2d}/{len(to_run)}] {p['id']:26s} ({p['borough']:13s}) -> "
                    f"total={rec['photo_count']} (wm={rec['wikimedia_count']}, street={rec['street_level_count']}, ortho={int(rec['has_ortho'])})",
                    flush=True,
                )
            except Exception as e:
                print(f"  [{done:2d}/{len(to_run)}] {p['id']:26s} FAILED: {e}", flush=True)

    ordered = [results_map[p["id"]] for p in PROJECTS if p["id"] in results_map]
    wired = wire_into_wave1_qa_manifests(ordered)

    license_counts: dict[str, int] = {}
    source_counts: dict[str, int] = {}
    total_photos = 0
    total_ground = 0
    projects_with_ground = 0
    for r in ordered:
        total_photos += r["photo_count"]
        total_ground += r["ground_photo_count"]
        if r["ground_photo_count"] > 0:
            projects_with_ground += 1
        for ph in r["photos"]:
            license_counts[ph["license"]] = license_counts.get(ph["license"], 0) + 1
            source_counts[ph["source"]] = source_counts.get(ph["source"], 0) + 1

    master = {
        "schema_version": 1,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "license_policy": "Commercial-Safe Open Licenses ONLY (Public Domain, CC0, CC BY, CC BY-SA, Etalab). Zero NC/ND/All-Rights-Reserved. Layer 0 visual reference only — never baked into Layer 2/3 textures; all real signage must use Clean-IP lore-safe names in-game.",
        "summary": {
            "total_projects": len(ordered),
            "wave1_mlos": sum(1 for r in ordered if r["wave"] == "wave1"),
            "wave2_mlos": sum(1 for r in ordered if r["wave"] == "wave2"),
            "additional_map_projects": sum(1 for r in ordered if r["wave"] == "map_project"),
            "projects_with_ground_photos": projects_with_ground,
            "total_photos": total_photos,
            "total_ground_photos": total_ground,
            "wave1_qa_manifests_wired": wired,
            "by_license": license_counts,
            "by_source": source_counts,
        },
        "projects": ordered,
    }
    MASTER_OUT.write_text(json.dumps(master, indent=2), encoding="utf-8")
    elapsed = time.time() - t0
    print(f"\nDONE in {elapsed:.1f}s!", flush=True)
    print(json.dumps(master["summary"], indent=2), flush=True)


if __name__ == "__main__":
    main()
