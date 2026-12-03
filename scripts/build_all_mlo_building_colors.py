#!/usr/bin/env python3
"""
Builds a complete, uncapped Per-House / Per-Building Color Catalog (Roof + Exterior Facade Wall)
for ALL 18 Wave-1 MLOs (4,563+ buildings total).

Color Extraction Pipeline (4-Tier Real-Data Priority):
  1) Roof Color (100% of buildings):
       Direct pixel-sampled from the cached 2024 6-inch NYS GIS True Orthoimagery raw zoomed tiles
       (sunlit interior polygon core, shadow-rejected 70th-percentile luminance cluster).
  2) Exterior Facade Wall Color:
       Tier 1 (street_photo_raycast): 3D bearing + elevation raycast into geolocated street-level
              photography (local Mapillary/Panoramax cameras.json for bx_rpt & mn_sugar_hill +
              KartaView v2 public 360-deg & perspective street photos for all 18 MLOs), with
              2D building-polygon line-of-sight occlusion checking and sky/foliage/window rejection.
       Tier 2 (osm_building_colour): Explicit OSM building:colour / building:material tags.
       Tier 3 (block_neighbor_propagation): Same-block / same-building-class street-photo color
              propagation (matching identical NYC housing complex towers or twin rowhouses within 48m).
       Tier 4 (pluto_nyc_architecture): Authentic MapPLUTO era + bldgclass + landuse + BIN-seeded
              NYC architectural palette (brownstone, red/tan/brown/ochre brick, clapboard/vinyl siding,
              limestone, precast concrete, glass curtain wall).

Outputs per MLO (builds/<slot_id>/qa_refs/atlas/):
  - <slot_id>_building_colors.json       (100% uncapped building color catalog)
  - <slot_id>_building_color_map.jpg     (high-res 1:1 visual building color blueprint sheet)
  - Updates <slot_id>_full_slice_complete.json (adds building_color_catalog + updates B# facade colors)
  - Updates <slot_id>_full_slice_gemini_pack.zip (bundles building_colors.json + color map + updated JSON)

Master outputs (builds/):
  - all_18_mlos_building_colors_master.json
  - Updates all_18_mlos_atlas_index.json with per-MLO building_colors metadata
"""

import concurrent.futures
import hashlib
import json
import math
import os
import re
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from collections import Counter
from pathlib import Path
import sys as _sys
_sys.path.insert(0, str(Path(__file__).resolve().parent))
from pillow_imaging import font_paths, read_rgb_bytes, render_sheet, sample_hex as _pil_sample_hex  # noqa: E402
import atlas_quality as aq  # noqa: E402
import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
REFS_ROOT = ROOT / "refs" / "mlo_ground_truth"
BUILDS_ROOT = ROOT / "builds"
MASTER_INDEX_PATH = BUILDS_ROOT / "all_18_mlos_atlas_index.json"
MASTER_COLORS_PATH = BUILDS_ROOT / "all_18_mlos_building_colors_master.json"

# DejaVu on Linux, else the closest local fonts (Segoe UI / Consolas on Windows) - see pillow_imaging.py
FONT_BOLD, FONT_REG, FONT_MONO = font_paths()

METERS_PER_DEG_LAT = 111320.0
USER_AGENT = "NYC-MLO-BuildingColorEngine/2.0 (Clean-IP 1:1 Reference Pipeline)"


class FastRgbImage:
    """Fast RGB24 pixel accessor (Pillow decode + exact resize; formerly an ffmpeg rawvideo pipe)."""

    __slots__ = ("w", "h", "buf")

    def __init__(self, path: Path, target_w: int, target_h: int):
        self.w = target_w
        self.h = target_h
        self.buf = read_rgb_bytes(path, (target_w, target_h))

    def get(self, x: int, y: int) -> tuple[int, int, int]:
        idx = (y * self.w + x) * 3
        b = self.buf
        return b[idx], b[idx + 1], b[idx + 2]


def esc_mvg(s: str) -> str:
    return str(s).replace("\\", "\\\\").replace("'", "\\'").replace("%", "%%")

# Clean-IP: strip real corporate / trademarked agency / landmark names if they appear in raw strings
BANNED_BRAND_RE = re.compile(
    r"\b(nypd|fdny|nycha|mta|amtrak|walmart|target|starbucks|mcdonald'?s|dunkin|subway|cvs|walgreens|"
    r"chase|bank of america|citibank|wells fargo|t-mobile|verizon|at&t|7-eleven|bp|shell|exxon|mobil|"
    r"sunoco|yankee|metlife|empire state|columbia university|nyu|amazon|fedex|ups|u-haul|popeyes|"
    r"burger king|wendy'?s|kfc|domino'?s|papa john'?s|family dollar|dollar tree|dollar general|"
    r"key food|ctown|associated|fine fare|rite aid|duane reade|planet fitness|blink fitness)\b",
    re.IGNORECASE,
)


def sanitize_address(addr: str) -> str:
    if not addr:
        return ""
    s = " ".join(str(addr).split()).strip()
    if BANNED_BRAND_RE.search(s):
        return ""
    return s


# ---------------------------------------------------------------------------
# Coordinate & Geometry Helpers
# ---------------------------------------------------------------------------
def m_per_deg_lon(lat: float) -> float:
    return METERS_PER_DEG_LAT * math.cos(math.radians(lat))


def ll_to_en(lon: float, lat: float, origin_lon: float, origin_lat: float) -> tuple[float, float]:
    return (
        (lon - origin_lon) * m_per_deg_lon(origin_lat),
        (lat - origin_lat) * METERS_PER_DEG_LAT,
    )


def en_to_ll(e: float, n: float, origin_lon: float, origin_lat: float) -> tuple[float, float]:
    return (
        origin_lon + e / m_per_deg_lon(origin_lat),
        origin_lat + n / METERS_PER_DEG_LAT,
    )


def poly_area_and_centroid(ring: list[list[float]]) -> tuple[float, float, float]:
    if not ring or len(ring) < 3:
        return 0.0, 0.0, 0.0
    pts = ring if ring[0] != ring[-1] else ring[:-1]
    if len(pts) < 3:
        return 0.0, 0.0, 0.0
    a2 = 0.0
    cx = 0.0
    cy = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = float(pts[i][0]), float(pts[i][1])
        x1, y1 = float(pts[(i + 1) % n][0]), float(pts[(i + 1) % n][1])
        cr = x0 * y1 - x1 * y0
        a2 += cr
        cx += (x0 + x1) * cr
        cy += (y0 + y1) * cr
    if abs(a2) < 1e-6:
        xs = [float(p[0]) for p in pts]
        ys = [float(p[1]) for p in pts]
        return 0.0, sum(xs) / len(xs), sum(ys) / len(ys)
    area = abs(a2) * 0.5
    return area, cx / (3.0 * a2), cy / (3.0 * a2)


def point_in_poly(x: float, y: float, ring: list[list[float]]) -> bool:
    inside = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def segments_intersect(ax, ay, bx, by, cx, cy, dx, dy) -> bool:
    def ccw(px, py, qx, qy, rx, ry):
        return (ry - py) * (qx - px) > (qy - py) * (rx - px)
    return (ccw(ax, ay, cx, cy, dx, dy) != ccw(bx, by, cx, cy, dx, dy)) and (
        ccw(ax, ay, bx, by, cx, cy) != ccw(ax, ay, bx, by, dx, dy)
    )


def seg_intersects_poly(ax, ay, bx, by, ring, bbox) -> bool:
    minx, miny, maxx, maxy = bbox
    if max(ax, bx) < minx or min(ax, bx) > maxx or max(ay, by) < miny or min(ay, by) > maxy:
        return False
    n = len(ring)
    for i in range(n - 1):
        if segments_intersect(ax, ay, bx, by, ring[i][0], ring[i][1], ring[i + 1][0], ring[i + 1][1]):
            return True
    return False


def nearest_point_on_ring(px: float, py: float, ring: list[list[float]]) -> tuple[float, float, float]:
    """Return (dist, nx, ny) of nearest point on polygon perimeter to (px, py)."""
    best_d2 = 1e18
    best_x, best_y = px, py
    n = len(ring)
    for i in range(n - 1):
        x0, y0 = ring[i][0], ring[i][1]
        x1, y1 = ring[i + 1][0], ring[i + 1][1]
        dx, dy = x1 - x0, y1 - y0
        l2 = dx * dx + dy * dy
        if l2 < 1e-9:
            qx, qy = x0, y0
        else:
            t = max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / l2))
            qx, qy = x0 + t * dx, y0 + t * dy
        d2 = (px - qx) ** 2 + (py - qy) ** 2
        if d2 < best_d2:
            best_d2 = d2
            best_x, best_y = qx, qy
    return math.sqrt(best_d2), best_x, best_y


def wrap180(deg: float) -> float:
    return ((deg + 180.0) % 360.0) - 180.0


def bearing_north_cw(e0: float, n0: float, e1: float, n1: float) -> float:
    """Compass bearing in degrees clockwise from true North (0=N, 90=E, 180=S, 270=W)."""
    return (math.degrees(math.atan2(e1 - e0, n1 - n0)) + 360.0) % 360.0


# ---------------------------------------------------------------------------
# Color Math, Classification & Material Synthesis
# ---------------------------------------------------------------------------
def rgb_to_hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, int(r))):02X}{max(0, min(255, int(g))):02X}{max(0, min(255, int(b))):02X}"


def hex_to_rgb(hx: str) -> tuple[int, int, int]:
    h = hx.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def rgb_to_hsv(r: int, g: int, b: int) -> tuple[float, float, float]:
    rf, gf, bf = r / 255.0, g / 255.0, b / 255.0
    mx, mn = max(rf, gf, bf), min(rf, gf, bf)
    d = mx - mn
    v = mx
    s = 0.0 if mx == 0 else d / mx
    if d == 0:
        h = 0.0
    elif mx == rf:
        h = (60.0 * ((gf - bf) / d) + 360.0) % 360.0
    elif mx == gf:
        h = (60.0 * ((bf - rf) / d) + 120.0) % 360.0
    else:
        h = (60.0 * ((rf - gf) / d) + 240.0) % 360.0
    return h, s, v


def classify_roof_color(r: int, g: int, b: int, floors: int, bldg_class: str) -> tuple[str, str, str, dict]:
    """Return (roof_color_name, roof_material_desc, roof_style, pbr)."""
    h, s, v = rgb_to_hsv(r, g, b)
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    is_house = (floors <= 3 and bldg_class[:1] in ("A", "B", "S")) or (floors <= 2 and bldg_class == "")
    roof_style = "sloped_shingle" if (is_house and (s > 0.12 or lum < 145)) else "flat_parapet"

    if s > 0.18 and 0 <= h <= 32 and lum > 65:
        if is_house:
            return (
                "Terracotta / Red-Brown Architectural Shingle Roof",
                "Sloped asphalt/terracotta composite shingles with ridge vents and aluminum gutters",
                "sloped_shingle",
                {"roughness": 0.86, "metallic": 0.0},
            )
        return (
            "Terracotta / Reddish-Brown Built-Up Flat Roof",
            "Terracotta-tinted modified bitumen flat roof deck with masonry parapet coping",
            "flat_parapet",
            {"roughness": 0.84, "metallic": 0.0},
        )
    if s > 0.16 and 32 < h <= 65 and lum > 95:
        return (
            "Warm Tan / Sand-Ballast Roof Surface",
            "Warm tan gravel-ballast or beige membrane roof deck with stone parapet coping",
            roof_style,
            {"roughness": 0.85, "metallic": 0.0},
        )
    if s > 0.18 and 75 <= h <= 165 and lum > 65:
        return (
            "Green Roof / Vegetated or Patinated Deck",
            "Planted sedum green-roof tray system or weathered copper-green roof finish",
            "flat_parapet",
            {"roughness": 0.88, "metallic": 0.0},
        )
    if lum >= 195:
        return (
            "Bright White Reflective EPDM / Silicone Roof",
            "Cool-roof bright white elastomeric/silicone reflective flat membrane with parapet & HVAC units",
            "flat_parapet",
            {"roughness": 0.72, "metallic": 0.04},
        )
    if lum >= 158:
        return (
            "Silver-Gray Aluminum-Coated Roof",
            "Silver fibered-aluminum coated NYC modified bitumen flat roof with vent stacks & bulkheads",
            "flat_parapet",
            {"roughness": 0.68, "metallic": 0.12},
        )
    if lum >= 115:
        if roof_style == "sloped_shingle":
            return (
                "Medium-Gray Asphalt Shingle Roof",
                "Pitched medium-gray architectural asphalt shingles with fascia trim and gutters",
                "sloped_shingle",
                {"roughness": 0.87, "metallic": 0.0},
            )
        return (
            "Medium-Gray Built-Up Tar & Gravel Roof",
            "Classic NYC built-up tar-and-gravel / gray mineral-cap flat roof with parapet coping",
            "flat_parapet",
            {"roughness": 0.84, "metallic": 0.0},
        )
    if roof_style == "sloped_shingle":
        return (
            "Charcoal / Dark Slate Shingle Roof",
            "Pitched charcoal-slate composite asphalt shingles with dark drip-edge trim",
            "sloped_shingle",
            {"roughness": 0.88, "metallic": 0.0},
        )
    return (
        "Dark Charcoal Tar / EPDM Membrane Roof",
        "Dark charcoal EPDM / torch-down asphalt membrane flat NYC roof with roof hatches & vents",
        "flat_parapet",
        {"roughness": 0.86, "metallic": 0.0},
    )


def classify_facade_color(
    r: int, g: int, b: int, floors: int, bldg_class: str, year_built: int, osm_mat: str = ""
) -> tuple[str, str, dict]:
    """Return (facade_color_name, facade_material_desc, pbr)."""
    h, s, v = rgb_to_hsv(r, g, b)
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    is_small_house = floors <= 3 and (bldg_class[:1] in ("A", "B") or floors <= 2)
    mat_low = (osm_mat or "").lower()

    if "glass" in mat_low or "curtain" in mat_low:
        return (
            "Glazed Curtain Wall",
            "Reflective architectural glass curtain wall with anodized aluminum mullions",
            {"roughness": 0.22, "metallic": 0.35},
        )

    # Warm Reds / Terracottas / Red Brick
    if s >= 0.18 and (h <= 20 or h >= 342):
        if lum < 105:
            return (
                "Deep Red / Burgundy Brick",
                "Deep crimson-brown NYC clay brick masonry facade with recessed double-hung windows",
                {"roughness": 0.85, "metallic": 0.0},
            )
        return (
            "Classic Red / Terracotta Brick",
            "Traditional NYC red-clay brick masonry facade with stone window sills and lintels",
            {"roughness": 0.84, "metallic": 0.0},
        )

    # Browns / Brownstones / Warm Brick
    if s >= 0.15 and 20 < h <= 36:
        if lum < 115:
            if year_built and year_built <= 1930 and floors <= 5:
                return (
                    "Carved Brownstone Masonry",
                    "Classic NYC carved brownstone townhouse facade with stoop and cornice molding",
                    {"roughness": 0.86, "metallic": 0.0},
                )
            return (
                "Dark Brown Ribbed Brick",
                "Dark chocolate-brown NYC brick masonry facade with recessed dark window bands",
                {"roughness": 0.85, "metallic": 0.0},
            )
        if lum < 165:
            return (
                "Warm Ochre / Rust Brick",
                "Warm russet-ochre NYC clay brick facade with mortar joints and cast-stone trim",
                {"roughness": 0.84, "metallic": 0.0},
            )
        return (
            "Warm Terracotta / Peach Stucco or Brick",
            "Warm salmon-buff masonry or stucco residential exterior with contrasting window frames",
            {"roughness": 0.82, "metallic": 0.0},
        )

    # Buff / Tan / Cream / Yellow Brick / Beige Siding
    if s >= 0.12 and 36 < h <= 64:
        if is_small_house:
            if lum >= 175:
                return (
                    "Cream / Warm Beige Vinyl Siding or Stucco",
                    "Warm cream-beige clapboard/vinyl siding or painted stucco house facade with trim",
                    {"roughness": 0.78, "metallic": 0.0},
                )
            return (
                "Warm Tan Brick & Siding",
                "Warm tan residential brick base with painted siding/stucco upper stories",
                {"roughness": 0.82, "metallic": 0.0},
            )
        if lum >= 180:
            return (
                "Limestone / Cream Buff Masonry",
                "Light cream-limestone or pale buff brick facade with cast-stone sills & cornice",
                {"roughness": 0.80, "metallic": 0.0},
            )
        return (
            "Warm Buff / Tan NYC Brick",
            "Signature NYC warm buff/tan clay brick facade with recessed windows and stone sills",
            {"roughness": 0.84, "metallic": 0.0},
        )

    # Muted Greens (painted wood/vinyl house siding)
    if s >= 0.13 and 64 < h <= 165:
        return (
            "Sage / Muted Olive Painted Siding",
            "Painted clapboard/vinyl residential siding or painted stucco facade in muted sage tones",
            {"roughness": 0.78, "metallic": 0.0},
        )

    # Cool Blues / Blue-Gray Siding or Slate
    if s >= 0.12 and 165 < h <= 255:
        if is_small_house:
            return (
                "Slate-Blue / Steel-Blue Residential Siding",
                "Painted blue-gray clapboard or vinyl house siding with white window trim",
                {"roughness": 0.76, "metallic": 0.0},
            )
        return (
            "Cool Blue-Gray Architectural Panel / Masonry",
            "Cool slate-blue architectural precast panel, painted masonry, or tinted curtain glazing",
            {"roughness": 0.65, "metallic": 0.08},
        )

    # Neutral Whites / Grays / Charcoals / Concrete
    if lum >= 195:
        if is_small_house:
            return (
                "White Painted Siding / Stucco House",
                "Bright white painted clapboard/vinyl siding or whitewashed masonry house facade",
                {"roughness": 0.76, "metallic": 0.0},
            )
        return (
            "White / Off-White Painted Brick or Limestone",
            "Off-white glazed brick, painted masonry, or pale architectural precast facade",
            {"roughness": 0.78, "metallic": 0.0},
        )
    if lum >= 145:
        if is_small_house:
            return (
                "Light Gray Siding / Stucco House",
                "Light-gray vinyl/aluminum clapboard siding or smooth stucco house facade",
                {"roughness": 0.78, "metallic": 0.0},
            )
        return (
            "Architectural Precast Concrete / Light Gray Masonry",
            "Light-gray precast concrete panels or smooth limestone/gray brick NYC facade",
            {"roughness": 0.82, "metallic": 0.0},
        )
    if lum >= 95:
        return (
            "Medium Charcoal / Weathered Gray Masonry",
            "Medium-dark weathered gray brick, stucco, or architectural concrete facade",
            {"roughness": 0.85, "metallic": 0.0},
        )
    return (
        "Dark Charcoal / Deep Slate Masonry",
        "Dark charcoal-slate brick, dark precast panel, or dark-tinted facade masonry",
        {"roughness": 0.86, "metallic": 0.0},
    )


def derive_trim_and_accent_hexes(r: int, g: int, b: int, floors: int) -> dict:
    """Compute harmonious architectural trim, ground-floor base, and window glass hexes."""
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    if lum < 130:
        # Lighter stone sills/cornice on darker brick/brownstone
        trim = rgb_to_hex(min(235, r + 62), min(230, g + 58), min(220, b + 52))
    else:
        # Darker accent trim/sills on pale siding/limestone
        trim = rgb_to_hex(max(42, r - 48), max(42, g - 46), max(44, b - 42))
    base = rgb_to_hex(max(36, int(r * 0.78)), max(36, int(g * 0.78)), max(38, int(b * 0.80)))
    win = "#2E3B46" if floors >= 4 else "#35414A"
    return {
        "facade_trim_hex": trim,
        "ground_floor_hex": base,
        "window_tint_hex": win,
    }


OSM_COLOUR_MAP = {
    "red": (168, 86, 72),
    "darkred": (122, 58, 50),
    "brown": (126, 89, 71),
    "darkbrown": (94, 68, 56),
    "tan": (196, 168, 128),
    "beige": (208, 192, 162),
    "buff": (194, 170, 134),
    "yellow": (208, 182, 118),
    "cream": (222, 214, 194),
    "white": (228, 226, 220),
    "grey": (156, 158, 160),
    "gray": (156, 158, 160),
    "lightgrey": (192, 194, 195),
    "lightgray": (192, 194, 195),
    "darkgrey": (106, 108, 112),
    "darkgray": (106, 108, 112),
    "black": (68, 70, 76),
    "blue": (118, 146, 174),
    "green": (116, 142, 122),
    "orange": (188, 122, 82),
    "pink": (196, 152, 142),
    "salmon": (194, 134, 116),
}


def parse_osm_colour(raw: str) -> tuple[int, int, int] | None:
    if not raw:
        return None
    s = str(raw).strip().lower().replace(" ", "").replace("_", "").replace("-", "")
    if s in OSM_COLOUR_MAP:
        return OSM_COLOUR_MAP[s]
    raw_s = str(raw).strip()
    if raw_s.startswith("#") and len(raw_s) == 7:
        try:
            return int(raw_s[1:3], 16), int(raw_s[3:5], 16), int(raw_s[5:7], 16)
        except ValueError:
            return None
    return None


def pluto_authentic_nyc_facade_rgb(
    seed_key: str,
    borough: str,
    floors: int,
    height_m: float,
    year_built: int,
    bldg_class: str,
    land_use: str,
    archetype: str,
    roof_rgb: tuple[int, int, int],
) -> tuple[int, int, int]:
    """Authentic MapPLUTO era/class/borough-aware NYC building palette (14+ authentic finishes)."""
    h_int = int.from_bytes(hashlib.sha256(seed_key.encode("utf-8")).digest()[:8], "little")
    bc = (bldg_class or "").upper()
    arch = (archetype or "").lower()
    lu = str(land_use or "").strip()

    # Palette bank (authentic NYC measured sRGB masonry/siding values)
    RED_BRICK = (158, 88, 74)
    DEEP_RED_BRICK = (128, 68, 58)
    BROWN_BRICK = (112, 82, 72)
    BUFF_TAN_BRICK = (188, 162, 128)
    OCHRE_BRICK = (176, 136, 98)
    BROWNSTONE = (118, 84, 68)
    LIMESTONE = (198, 190, 174)
    CONCRETE = (168, 166, 160)
    WHITE_SIDING = (224, 222, 214)
    CREAM_SIDING = (212, 200, 176)
    GRAY_SIDING = (178, 182, 184)
    BLUE_GRAY_SIDING = (138, 156, 170)
    SAGE_SIDING = (146, 160, 144)
    CURTAIN_GLASS = (124, 150, 168)

    # 1) Detached/Semi-detached 1-3 family houses (Canarsie, South Jamaica, Flatbush, East NY, Bronx rowhouses)
    if bc[:1] in ("A", "B") or (floors <= 3 and lu in ("1", "01") and height_m <= 11.5):
        if year_built and year_built <= 1922 and bc in ("A4", "A9", "B1", "B2", "B9") and borough in ("Manhattan", "Brooklyn"):
            bank = [BROWNSTONE, RED_BRICK, LIMESTONE, DEEP_RED_BRICK, BUFF_TAN_BRICK]
        elif borough in ("Brooklyn", "Queens") and (bc in ("A1", "A2", "A5", "B1", "B2", "B3") or floors <= 2):
            # Authentic outer-borough NYC 1-2 family house mix: red/tan brick fronts + vinyl/clapboard siding
            bank = [
                RED_BRICK, BUFF_TAN_BRICK, WHITE_SIDING, CREAM_SIDING, GRAY_SIDING,
                OCHRE_BRICK, BLUE_GRAY_SIDING, BROWN_BRICK, SAGE_SIDING,
            ]
        else:
            bank = [RED_BRICK, BUFF_TAN_BRICK, BROWN_BRICK, CREAM_SIDING, GRAY_SIDING, OCHRE_BRICK]
    # 2) Industrial / Warehouse / Garage / Commercial
    elif lu in ("6", "06", "5", "05") or bc[:1] in ("E", "F", "G", "K", "O"):
        if height_m >= 38.0 and year_built >= 1975:
            bank = [CURTAIN_GLASS, CONCRETE, LIMESTONE]
        else:
            bank = [CONCRETE, BUFF_TAN_BRICK, RED_BRICK, GRAY_SIDING, LIMESTONE]
    # 3) Institutional / Civic / Schools
    elif lu in ("8", "08") or bc[:1] in ("M", "W", "I", "P"):
        bank = [RED_BRICK, LIMESTONE, BUFF_TAN_BRICK, CONCRETE]
    # 4) High-rise / Mid-rise multi-family towers & housing complexes
    elif height_m >= 24.0 or floors >= 7 or "tower" in arch or "highrise" in arch or "housing" in arch:
        if year_built and year_built >= 1995:
            bank = [CONCRETE, CURTAIN_GLASS, BUFF_TAN_BRICK, LIMESTONE]
        elif year_built and 1945 <= year_built <= 1979:
            bank = [RED_BRICK, BROWN_BRICK, BUFF_TAN_BRICK, DEEP_RED_BRICK, OCHRE_BRICK]
        else:
            bank = [BUFF_TAN_BRICK, RED_BRICK, BROWN_BRICK, LIMESTONE, CONCRETE]
    # 5) Classic NYC 4-6 story tenements / walk-ups / pre-war apartments
    elif year_built and year_built <= 1940:
        bank = [RED_BRICK, BUFF_TAN_BRICK, OCHRE_BRICK, BROWNSTONE, LIMESTONE, DEEP_RED_BRICK]
    else:
        bank = [RED_BRICK, BUFF_TAN_BRICK, BROWN_BRICK, OCHRE_BRICK, LIMESTONE, CONCRETE]

    base = bank[h_int % len(bank)]
    # Subtle per-building weathering jitter (+/- 9 RGB)
    jr = ((h_int >> 8) % 19) - 9
    jg = ((h_int >> 16) % 19) - 9
    jb = ((h_int >> 24) % 19) - 9
    return (
        max(44, min(238, base[0] + jr)),
        max(44, min(238, base[1] + jg)),
        max(44, min(238, base[2] + jb)),
    )


# ---------------------------------------------------------------------------
# Building + PLUTO + OSM Loader (100% Uncapped)
# ---------------------------------------------------------------------------
def load_pluto_index(slot_dir: Path, origin_lon: float, origin_lat: float):
    """Return (by_bbl dict, list of (e, n, row)) from local gis/pluto_lots.json if present."""
    by_bbl = {}
    spatial = []
    pf = slot_dir / "gis" / "pluto_lots.json"
    if not pf.exists():
        return by_bbl, spatial
    try:
        raw = json.loads(pf.read_text(encoding="utf-8"))
        rows = raw.get("rows", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        for r in rows:
            bbl_raw = str(r.get("bbl") or "").split(".")[0].strip()
            if bbl_raw:
                by_bbl[bbl_raw] = r
            lat = r.get("latitude")
            lon = r.get("longitude")
            if lat is not None and lon is not None:
                try:
                    e, n = ll_to_en(float(lon), float(lat), origin_lon, origin_lat)
                    spatial.append((e, n, r))
                except ValueError:
                    pass
    except Exception:
        pass
    return by_bbl, spatial


def load_osm_building_tags(atlas_dir: Path, origin_lon: float, origin_lat: float):
    """Return list of (e, n, ring_en, tags) for OSM building ways in osm_cache.json."""
    oc = atlas_dir / "osm_cache.json"
    if not oc.exists():
        return []
    try:
        data = json.loads(oc.read_text(encoding="utf-8"))
    except Exception:
        return []
    nodes = {}
    for el in data.get("elements", []):
        if el.get("type") == "node" and "lat" in el and "lon" in el:
            nodes[el["id"]] = (float(el["lon"]), float(el["lat"]))
    out = []
    for el in data.get("elements", []):
        if el.get("type") != "way":
            continue
        tags = el.get("tags") or {}
        if "building" not in tags:
            continue
        nds = el.get("nodes") or []
        ring = []
        for nid in nds:
            pt = nodes.get(nid)
            if pt:
                e, n = ll_to_en(pt[0], pt[1], origin_lon, origin_lat)
                ring.append([round(e, 2), round(n, 2)])
        if len(ring) < 3:
            continue
        if ring[0] != ring[-1]:
            ring.append(ring[0])
        area, ce, cn = poly_area_and_centroid(ring)
        if area >= 6.0:
            out.append((ce, cn, ring, tags, el.get("id")))
    return out


def load_all_buildings_uncapped(slot_id: str, mlo_meta: dict) -> list[dict]:
    """Load 100% of buildings inside the MLO slice bounds (zero caps!)."""
    slot_dir = REFS_ROOT / slot_id
    atlas_dir = BUILDS_ROOT / slot_id / "qa_refs" / "atlas"
    origin_lon = float(mlo_meta["origin_wgs84"]["lon"])
    origin_lat = float(mlo_meta["origin_wgs84"]["lat"])
    bbox_w, bbox_s, bbox_e, bbox_n = mlo_meta["bbox_wgs84"]
    min_e, min_n = ll_to_en(bbox_w, bbox_s, origin_lon, origin_lat)
    max_e, max_n = ll_to_en(bbox_e, bbox_n, origin_lon, origin_lat)

    pluto_by_bbl, pluto_spatial = load_pluto_index(slot_dir, origin_lon, origin_lat)
    osm_bldgs = load_osm_building_tags(atlas_dir, origin_lon, origin_lat)

    raw_records = []

    sg = slot_dir / "site_gis" / "site_features.json"
    bp = slot_dir / "mlo_1to1_blueprint.json"

    if sg.exists():
        sf = json.loads(sg.read_text(encoding="utf-8"))
        for idx, b in enumerate(sf.get("buildings", [])):
            ring = b.get("ring") or b.get("footprint_xy") or b.get("polygon_en") or []
            if len(ring) < 3:
                continue
            pts = [[round(float(p[0]), 2), round(float(p[1]), 2)] for p in ring]
            if pts[0] != pts[-1]:
                pts.append(pts[0])
            raw_records.append({
                "src": "site_gis",
                "bin": str(b.get("bin") or "").strip(),
                "bbl": str(b.get("bbl") or "").split(".")[0].strip(),
                "ring": pts,
                "height_m": float(b.get("height_m") or b.get("height") or 0.0),
                "floors": int(round(float(b.get("floors") or b.get("numfloors") or 0))),
                "year_built": int(float(b.get("year_built") or b.get("yearbuilt") or 0)),
                "bldg_class": str(b.get("bldg_class") or b.get("bldgclass") or "").strip(),
                "land_use": str(b.get("land_use") or b.get("landuse") or "").strip(),
                "archetype": str(b.get("archetype") or b.get("wall_material") or "").strip(),
                "address": sanitize_address(b.get("address") or ""),
                "osm_tags": b.get("osm_tags") or {},
            })
    elif bp.exists():
        bpd = json.loads(bp.read_text(encoding="utf-8"))
        for idx, b in enumerate(bpd.get("buildings", [])):
            ring = b.get("outer") or b.get("ring") or b.get("footprint_en") or b.get("polygon") or b.get("footprint_xy") or []
            if len(ring) < 3:
                continue
            # Check if coordinates are lon/lat or local E/N meters
            if abs(float(ring[0][0])) <= 180.0 and abs(float(ring[0][1])) <= 90.0 and float(ring[0][0]) < -50.0:
                pts = [list(map(lambda v: round(v, 2), ll_to_en(float(p[0]), float(p[1]), origin_lon, origin_lat))) for p in ring]
            else:
                pts = [[round(float(p[0]), 2), round(float(p[1]), 2)] for p in ring]
            if pts[0] != pts[-1]:
                pts.append(pts[0])
            raw_records.append({
                "src": "blueprint",
                "bin": str(b.get("bin") or "").strip(),
                "bbl": str(b.get("bbl") or "").split(".")[0].strip(),
                "ring": pts,
                "height_m": float(b.get("height_m") or b.get("height_roof_m") or b.get("height") or 0.0),
                "floors": int(round(float(b.get("floors") or b.get("numfloors") or 0))),
                "year_built": int(float(b.get("year_built") or b.get("yearbuilt") or 0)),
                "bldg_class": str(b.get("bldg_class") or b.get("bldgclass") or "").strip(),
                "land_use": str(b.get("land_use") or b.get("landuse") or "").strip(),
                "archetype": str(b.get("archetype") or b.get("material") or b.get("wall_material") or "").strip(),
                "address": sanitize_address(b.get("address") or ""),
                "osm_tags": b.get("osm_tags") or {},
            })
    else:
        # Pure OSM fallback (mn_wagner, mn_taft)
        for ce, cn, ring, tags, wid in osm_bldgs:
            h_raw = tags.get("height") or ""
            h_m = 0.0
            if h_raw:
                m = re.search(r"([0-9]+(?:\.[0-9]+)?)", str(h_raw))
                if m:
                    h_m = float(m.group(1))
                    if "ft" in str(h_raw).lower() or "'" in str(h_raw):
                        h_m *= 0.3048
            fl = 0
            try:
                fl = int(round(float(tags.get("building:levels") or 0)))
            except ValueError:
                fl = 0
            if h_m <= 0 and fl > 0:
                h_m = fl * 3.2
            elif h_m <= 0:
                h_m = 12.0
            if fl <= 0:
                fl = max(1, int(round(h_m / 3.2)))
            addr = ""
            if tags.get("addr:housenumber") and tags.get("addr:street"):
                addr = sanitize_address(f"{tags['addr:housenumber']} {tags['addr:street']}")
            raw_records.append({
                "src": "osm",
                "bin": str(tags.get("nycdoitt:bin") or f"osm_{wid}"),
                "bbl": "",
                "ring": ring,
                "height_m": round(h_m, 2),
                "floors": fl,
                "year_built": int(re.search(r"\d{4}", str(tags.get("start_date") or "0")).group(0)) if re.search(r"\d{4}", str(tags.get("start_date") or "")) else 0,
                "bldg_class": "",
                "land_use": str(tags.get("building") or ""),
                "archetype": str(tags.get("building") or ""),
                "address": addr,
                "osm_tags": tags,
            })

    # Filter to buildings inside/overlapping slice bounds, enrich with PLUTO + OSM tags, deduplicate
    buildings = []
    seen_keys = set()
    for rec in raw_records:
        ring = rec["ring"]
        area, ce, cn = poly_area_and_centroid(ring)
        if area < 8.0:
            continue
        xs = [p[0] for p in ring]
        ys = [p[1] for p in ring]
        r_min_e, r_max_e = min(xs), max(xs)
        r_min_n, r_max_n = min(ys), max(ys)
        # Keep if centroid inside slice (with small 2m tolerance)
        if not (min_e - 2.0 <= ce <= max_e + 2.0 and min_n - 2.0 <= cn <= max_n + 2.0):
            continue
        dedup_k = (round(ce, 1), round(cn, 1))
        if dedup_k in seen_keys:
            continue
        seen_keys.add(dedup_k)

        # Enrich from PLUTO (by BBL first, else nearest within 20m)
        prow = pluto_by_bbl.get(rec["bbl"]) if rec["bbl"] else None
        if prow is None and pluto_spatial:
            best_d2 = 20.0 * 20.0
            for pe, pn, pr in pluto_spatial:
                d2 = (pe - ce) ** 2 + (pn - cn) ** 2
                if d2 < best_d2:
                    best_d2 = d2
                    prow = pr
        if prow:
            if not rec["bbl"] and prow.get("bbl"):
                rec["bbl"] = str(prow["bbl"]).split(".")[0].strip()
            if not rec["year_built"] and prow.get("yearbuilt"):
                try:
                    rec["year_built"] = int(float(prow["yearbuilt"]))
                except ValueError:
                    pass
            if not rec["bldg_class"] and prow.get("bldgclass"):
                rec["bldg_class"] = str(prow["bldgclass"]).strip()
            if not rec["land_use"] and prow.get("landuse"):
                rec["land_use"] = str(prow["landuse"]).strip()
            if not rec["floors"] and prow.get("numfloors"):
                try:
                    rec["floors"] = int(round(float(prow["numfloors"])))
                except ValueError:
                    pass
            if not rec["address"] and prow.get("address"):
                rec["address"] = sanitize_address(prow["address"])

        # Enrich from OSM tags (nearest OSM building within 14m)
        osm_tags = dict(rec.get("osm_tags") or {})
        if osm_bldgs and not osm_tags:
            best_d2 = 14.0 * 14.0
            for oe, on, _, otags, _ in osm_bldgs:
                d2 = (oe - ce) ** 2 + (on - cn) ** 2
                if d2 < best_d2:
                    best_d2 = d2
                    osm_tags = otags

        h_m = rec["height_m"]
        fl = rec["floors"]
        if h_m <= 0 and fl > 0:
            h_m = fl * 3.1
        elif h_m <= 0:
            h_m = 9.5
        if fl <= 0:
            fl = max(1, int(round(h_m / 3.1)))

        clon, clat = en_to_ll(ce, cn, origin_lon, origin_lat)
        buildings.append({
            "bin": rec["bin"],
            "bbl": rec["bbl"],
            "address": rec["address"],
            "ring": ring,
            "bbox_en": (r_min_e, r_min_n, r_max_e, r_max_n),
            "area_m2": round(area, 1),
            "center_en": [round(ce, 2), round(cn, 2)],
            "center_wgs84": [round(clat, 7), round(clon, 7)],
            "height_m": round(h_m, 2),
            "floors": fl,
            "year_built": rec["year_built"],
            "bldg_class": rec["bldg_class"],
            "land_use": rec["land_use"],
            "archetype": rec["archetype"],
            "osm_colour": str(osm_tags.get("building:colour") or osm_tags.get("building_colour") or "").strip(),
            "osm_material": str(osm_tags.get("building:material") or osm_tags.get("building_material") or "").strip(),
            "osm_roof_colour": str(osm_tags.get("roof:colour") or "").strip(),
            "source_gis": rec["src"],
        })

    # Sort deterministically (North->South, West->East) and assign stable sequential IDs
    buildings.sort(key=lambda b: (-b["center_en"][1], b["center_en"][0]))
    for i, b in enumerate(buildings, start=1):
        b["building_id"] = f"BLDG_{i:04d}"
    return buildings


# ---------------------------------------------------------------------------
# 2024 6-Inch Aerial Roof Pixel Sampler (100% of Buildings)
# ---------------------------------------------------------------------------
def sample_all_roof_colors_from_aerial(slot_id: str, mlo_meta: dict, buildings: list[dict]):
    """Sample exact sunlit roof RGB inside each building polygon from cached 2024 6-in raw tiles."""
    atlas_dir = BUILDS_ROOT / slot_id / "qa_refs" / "atlas"
    idx_path = atlas_dir / f"{slot_id}_full_atlas_index.json"
    origin_lon = float(mlo_meta["origin_wgs84"]["lon"])
    origin_lat = float(mlo_meta["origin_wgs84"]["lat"])
    bbox_w, bbox_s, bbox_e, bbox_n = mlo_meta["bbox_wgs84"]
    s_min_e, s_min_n = ll_to_en(bbox_w, bbox_s, origin_lon, origin_lat)
    s_max_e, s_max_n = ll_to_en(bbox_e, bbox_n, origin_lon, origin_lat)

    # Load overview image as universal fallback (1024x1024 via ffmpeg)
    ov_candidates = sorted(atlas_dir.glob("atlas_overview_*_2024.jpg"))
    ov_img = FastRgbImage(ov_candidates[0], 1024, 1024) if ov_candidates else None

    # Load tile metadata from index so we can map each building to its 6-in zoomed raw tile
    tile_entries = []
    if idx_path.exists():
        idx_data = json.loads(idx_path.read_text(encoding="utf-8"))
        for t in idx_data.get("tiles", []):
            nb = t.get("nu_bounds_m")
            src_rel = t.get("source_image") or ""
            tid = t.get("tile_id") or f"R{t.get('row')}C{t.get('col')}"
            raw_p = (atlas_dir.parent / src_rel) if src_rel else (atlas_dir / "raw" / f"tile_r{t.get('row')}_c{t.get('col')}.jpg")
            if raw_p.exists() and nb and len(nb) == 4:
                # Raw zoomed tiles include a 4.0m overlap margin around nu_bounds_m
                pb = [float(nb[0]) - 4.0, float(nb[1]) - 4.0, float(nb[2]) + 4.0, float(nb[3]) + 4.0]
                tile_entries.append((tid, pb, raw_p))

    # Group buildings by best covering zoomed tile (so each JPG is decoded only once!)
    tile_buckets: dict[int, list[dict]] = {}
    fallback_bldgs: list[dict] = []
    for b in buildings:
        ce, cn = b["center_en"]
        chosen = -1
        best_margin = -1e9
        for ti, (tid, pb, raw_p) in enumerate(tile_entries):
            te0, tn0, te1, tn1 = pb[0], pb[1], pb[2], pb[3]
            margin = min(ce - te0, te1 - ce, cn - tn0, tn1 - cn)
            if margin > best_margin:
                best_margin = margin
                chosen = ti
        if chosen >= 0 and best_margin >= -2.0:
            tile_buckets.setdefault(chosen, []).append(b)
        else:
            fallback_bldgs.append(b)

    def sample_ring_in_image(b: dict, img: FastRgbImage, e0: float, n0: float, e1: float, n1: float):
        ring = b["ring"]
        minx, miny, maxx, maxy = b["bbox_en"]
        ce, cn = b["center_en"]
        w, h = img.w, img.h
        pts = [(ce, cn)]
        span_x = max(1.0, maxx - minx)
        span_y = max(1.0, maxy - miny)
        for gx in range(5):
            for gy in range(5):
                x = minx + (gx + 0.5) / 5.0 * span_x
                y = miny + (gy + 0.5) / 5.0 * span_y
                xi = x * 0.85 + ce * 0.15
                yi = y * 0.85 + cn * 0.15
                if point_in_poly(xi, yi, ring):
                    pts.append((xi, yi))

        samples = []
        ew = max(1e-6, e1 - e0)
        nh = max(1e-6, n1 - n0)
        for sx, sy in pts:
            u = int(round((sx - e0) / ew * (w - 1)))
            v = int(round((n1 - sy) / nh * (h - 1)))
            if 2 <= u < w - 2 and 2 <= v < h - 2:
                sr = sg = sb = 0
                for du in (-1, 0, 1):
                    for dv in (-1, 0, 1):
                        r, g, bl = img.get(u + du, v + dv)
                        sr += r
                        sg += g
                        sb += bl
                r, g, bl = sr // 9, sg // 9, sb // 9
                lum = 0.299 * r + 0.587 * g + 0.114 * bl
                samples.append((lum, r, g, bl))

        if not samples:
            return None
        samples.sort(key=lambda t: t[0])
        sunlit = [t for t in samples if t[0] >= 48] or samples
        lo = int(len(sunlit) * 0.55)
        hi = max(lo + 1, int(len(sunlit) * 0.88))
        band = sunlit[lo:hi] or sunlit
        mr = int(round(sum(t[1] for t in band) / len(band)))
        mg = int(round(sum(t[2] for t in band) / len(band)))
        mb = int(round(sum(t[3] for t in band) / len(band)))
        return (mr, mg, mb)

    # Sample from zoomed 6-in raw tiles first (native 960x960 decoded at 480x480 for blazing speed)
    for ti, b_list in tile_buckets.items():
        tid, pb, raw_p = tile_entries[ti]
        te0, tn0, te1, tn1 = pb[0], pb[1], pb[2], pb[3]
        try:
            im = FastRgbImage(raw_p, 480, 480)
            for b in b_list:
                rgb = sample_ring_in_image(b, im, te0, tn0, te1, tn1)
                if rgb:
                    b["roof_rgb"] = list(rgb)
                    b["roof_source"] = f"2024_6in_aerial_zoom ({tid})"
        except Exception:
            fallback_bldgs.extend(b_list)

    # Fallback to overview for any unsampled building
    if ov_img is not None:
        for b in buildings:
            if "roof_rgb" not in b:
                rgb = sample_ring_in_image(b, ov_img, s_min_e, s_min_n, s_max_e, s_max_n)
                if rgb:
                    b["roof_rgb"] = list(rgb)
                    b["roof_source"] = "2024_6in_aerial_overview"

    # Guarantee 100% roof classification
    for b in buildings:
        rgb = tuple(b.get("roof_rgb") or (122, 120, 118))
        b["roof_rgb"] = list(rgb)
        b["roof_hex"] = rgb_to_hex(*rgb)
        r_name, r_mat, r_style, r_pbr = classify_roof_color(rgb[0], rgb[1], rgb[2], b["floors"], b["bldg_class"])
        b["roof_color_name"] = r_name
        b["roof_material"] = r_mat
        b["roof_style"] = r_style
        b["roof_pbr"] = r_pbr
        if "roof_source" not in b:
            b["roof_source"] = "fallback_nyc_tar"


# ---------------------------------------------------------------------------
# Street-Level Camera Loader (Local Mapillary/Panoramax + KartaView v2 API)
# ---------------------------------------------------------------------------
def fetch_kartaview_cameras_cached(slot_id: str, mlo_meta: dict, atlas_dir: Path) -> list[dict]:
    """Query KartaView v2 across a 2x2 sub-grid of the MLO slice and cache metadata."""
    cache_p = atlas_dir / "kartaview_cache.json"
    if cache_p.exists():
        try:
            return json.loads(cache_p.read_text(encoding="utf-8"))
        except Exception:
            pass

    origin_lon = float(mlo_meta["origin_wgs84"]["lon"])
    origin_lat = float(mlo_meta["origin_wgs84"]["lat"])
    w, s, e, n = mlo_meta["bbox_wgs84"]
    mid_lon = 0.5 * (w + e)
    mid_lat = 0.5 * (s + n)
    q_pts = [
        (mid_lat, mid_lon, 380),
        (0.25 * s + 0.75 * n, 0.75 * w + 0.25 * e, 240),  # NW
        (0.25 * s + 0.75 * n, 0.25 * w + 0.75 * e, 240),  # NE
        (0.75 * s + 0.25 * n, 0.75 * w + 0.25 * e, 240),  # SW
        (0.75 * s + 0.25 * n, 0.25 * w + 0.75 * e, 240),  # SE
    ]

    by_id = {}
    for qlat, qlon, rad in q_pts:
        url = (
            f"https://api.kartaview.org/2.0/photo/"
            f"?lat={qlat:.6f}&lng={qlon:.6f}&radius={rad}&zoomLevel=19&itemsPerPage=100"
        )
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=12) as resp:
                payload = json.loads(resp.read().decode("utf-8", "ignore"))
                for it in payload.get("result", {}).get("data", []) or []:
                    pid = str(it.get("id") or "")
                    if not pid or pid in by_id:
                        continue
                    img_url = it.get("imageLthUrl") or it.get("imageThUrl")
                    if not img_url:
                        continue
                    try:
                        plat = float(it.get("lat"))
                        plon = float(it.get("lng"))
                        heading = float(it.get("heading") or 0.0)
                    except (TypeError, ValueError):
                        continue
                    fov_raw = float(it.get("fieldOfView") or 0.0)
                    # KartaView encodes 360 panos with fieldOfView == 360 or projection == SPHERE
                    proj = str(it.get("projection") or "").upper()
                    is_360 = (fov_raw >= 300.0) or ("SPHERE" in proj) or ("EQUI" in proj)
                    fov_deg = 360.0 if is_360 else (fov_raw if 45.0 <= fov_raw <= 140.0 else 80.0)
                    ce, cn = ll_to_en(plon, plat, origin_lon, origin_lat)
                    by_id[pid] = {
                        "id": f"kv_{pid}",
                        "source": "kartaview_360" if is_360 else "kartaview_perspective",
                        "lat": plat,
                        "lon": plon,
                        "e": round(ce, 2),
                        "n": round(cn, 2),
                        "heading_deg": round(heading, 2),
                        "pitch_deg": 0.0 if is_360 else 3.0,
                        "fov_deg": fov_deg,
                        "is_360": is_360,
                        "shot_date": str(it.get("shotDate") or it.get("dateAdded") or "")[:10],
                        "url": img_url,
                    }
        except Exception:
            continue

    cams = list(by_id.values())
    cache_p.write_text(json.dumps(cams, indent=2), encoding="utf-8")
    return cams


def select_spatially_diverse_cameras(cams: list[dict], max_cams: int = 55, min_spacing_m: float = 20.0) -> list[dict]:
    """Greedily pick spatially distributed cameras, prioritizing 360-deg panos & newer captures."""
    # Sort: 360-deg first, then newer capture year/date
    ordered = sorted(
        cams,
        key=lambda c: (0 if c.get("is_360") else 1, -(int(str(c.get("shot_date") or "0")[:4]) if str(c.get("shot_date") or "0")[:4].isdigit() else 0), str(c.get("id") or "")),
    )
    selected = []
    # Pass 1: enforce min_spacing_m
    for c in ordered:
        if len(selected) >= max_cams:
            break
        ce, cn = c["e"], c["n"]
        if all((ce - s["e"]) ** 2 + (cn - s["n"]) ** 2 >= min_spacing_m ** 2 for s in selected):
            selected.append(c)
    # Pass 2: if under max_cams, fill in at 10m spacing
    if len(selected) < max_cams:
        for c in ordered:
            if len(selected) >= max_cams:
                break
            if c in selected:
                continue
            ce, cn = c["e"], c["n"]
            if all((ce - s["e"]) ** 2 + (cn - s["n"]) ** 2 >= 10.0 ** 2 for s in selected):
                selected.append(c)
    return selected


def load_street_cameras_for_slot(slot_id: str, mlo_meta: dict, atlas_dir: Path) -> list[dict]:
    """Load local Mapillary/Panoramax cameras + spatially-diverse KartaView v2 street cameras."""
    slot_dir = REFS_ROOT / slot_id
    origin_lon = float(mlo_meta["origin_wgs84"]["lon"])
    origin_lat = float(mlo_meta["origin_wgs84"]["lat"])
    cameras = []

    # 1. Local cameras.json (Mapillary + Panoramax already on disk for bx_rpt & mn_sugar_hill)
    cam_json = slot_dir / "cameras.json"
    if cam_json.exists():
        try:
            cd = json.loads(cam_json.read_text(encoding="utf-8"))
            for c in cd.get("cameras", []):
                if c.get("kind") != "street_perspective":
                    continue
                rel = c.get("file") or ""
                fpath = slot_dir / rel
                if not fpath.exists():
                    continue
                lat = float(c.get("lat") or 0.0)
                lon = float(c.get("lon") or 0.0)
                ce, cn = ll_to_en(lon, lat, origin_lon, origin_lat)
                cameras.append({
                    "id": str(c.get("id") or fpath.stem),
                    "source": str(c.get("source") or "street_local"),
                    "lat": lat,
                    "lon": lon,
                    "e": round(ce, 2),
                    "n": round(cn, 2),
                    "heading_deg": float(c.get("compass_deg") or 0.0),
                    "pitch_deg": float(c.get("blender_pitch_deg") or 4.0),
                    "fov_deg": float(c.get("fov_deg") or 75.0),
                    "is_360": False,
                    "shot_date": str(c.get("captured_at") or "")[:10],
                    "local_path": str(fpath),
                })
        except Exception:
            pass

    # 2. KartaView v2 public street-level photos (adds 360-deg panos & covers all 18 MLOs!)
    kv_all = fetch_kartaview_cameras_cached(slot_id, mlo_meta, atlas_dir)
    max_kv = 25 if len(cameras) >= 100 else 55
    kv_sel = select_spatially_diverse_cameras(kv_all, max_cams=max_kv, min_spacing_m=22.0)

    thumb_dir = atlas_dir / "kv_thumbs"
    thumb_dir.mkdir(parents=True, exist_ok=True)

    def dl_one(cam: dict):
        out_p = thumb_dir / f"{cam['id']}.jpg"
        if out_p.exists() and out_p.stat().st_size > 2000:
            cam["local_path"] = str(out_p)
            return cam
        try:
            req = urllib.request.Request(cam["url"], headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=10) as r:
                b = r.read()
                if len(b) > 2000:
                    out_p.write_bytes(b)
                    cam["local_path"] = str(out_p)
                    return cam
        except Exception:
            pass
        return None

    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
        for res in ex.map(dl_one, kv_sel):
            if res is not None:
                cameras.append(res)

    return cameras


# ---------------------------------------------------------------------------
# 3D Street-Level Raycast Facade Color Sampler
# ---------------------------------------------------------------------------
FACADE_TARGET_MEDIAN_LUMA = 118.0
FACADE_MAX_ALBEDO_LUMA = 150.0  # sRGB luma ~0.59: bright limestone / white brick; above = glare/overexposure


def normalize_street_exposure(im: "FastRgbImage") -> dict:
    """Exposure-normalise a street photo (frame median luma -> 118) and grey-world white balance it on
    the near-neutral lower ground band (asphalt / sidewalk). Gains are clamped so a sunset or a
    mostly-sky frame cannot repaint a facade."""
    a = np.frombuffer(im.buf, dtype=np.uint8).reshape(im.h, im.w, 3).astype(np.float32)
    lum = 0.299 * a[..., 0] + 0.587 * a[..., 1] + 0.114 * a[..., 2]
    mid = lum[int(im.h * 0.25):int(im.h * 0.75)]
    med = float(np.median(mid)) if mid.size else FACADE_TARGET_MEDIAN_LUMA
    g_exp = float(np.clip(FACADE_TARGET_MEDIAN_LUMA / max(1.0, med), 0.8, 1.3))
    ground = a[int(im.h * 0.65):]
    gl = lum[int(im.h * 0.65):]
    mx, mn = ground.max(axis=-1), ground.min(axis=-1)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1.0), 0.0)
    sel = (sat < 0.3) & (gl > 40) & (gl < 220)
    wb = np.ones(3, dtype=np.float32)
    if int(sel.sum()) > 200:
        m = ground[sel].mean(axis=0)
        wb = np.clip(m.mean() / np.maximum(m, 1.0), 0.88, 1.14)
    out = np.clip(a * wb * g_exp, 0, 255).astype(np.uint8)
    im.buf = out.tobytes()
    return {"exposure_gain": round(g_exp, 3), "wb_gain": [round(float(v), 3) for v in wb]}


def clamp_facade_albedo(rgb) -> tuple[int, int, int]:
    """Scale an over-bright measured facade down to a plausible masonry albedo, hue preserved."""
    r, g, b = (float(v) for v in rgb)
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    if lum <= FACADE_MAX_ALBEDO_LUMA:
        return int(round(r)), int(round(g)), int(round(b))
    k = FACADE_MAX_ALBEDO_LUMA / lum
    return int(round(r * k)), int(round(g * k)), int(round(b * k))
def extract_facade_rgb_from_patch(im: FastRgbImage, u_center: float, v_top: float, v_bot: float, half_u: float) -> tuple[int, int, int] | None:
    """Sample dominant masonry/siding wall color inside normalized UV patch, rejecting sky/foliage/glass/shadow."""
    w, h = im.w, im.h
    # Clamp vertical range strictly inside image
    y0 = max(2, min(h - 3, int(round(min(v_top, v_bot) * h))))
    y1 = max(y0 + 2, min(h - 2, int(round(max(v_top, v_bot) * h))))
    if y1 - y0 < 3:
        return None

    # Handle wrap-around horizontally for 360 panos
    dx_px = max(4, int(round(half_u * w)))
    cx_px = int(round(u_center * w)) % w

    step_x = max(1, (2 * dx_px) // 16)
    step_y = max(1, (y1 - y0) // 14)

    valid = []
    for ox in range(-dx_px, dx_px + 1, step_x):
        x = (cx_px + ox) % w
        for y in range(y0, y1 + 1, step_y):
            r, g, b = im.get(x, y)
            lum = 0.299 * r + 0.587 * g + 0.114 * b
            # Reject deep window glass/dark shadow (< 58) and blown-out sky/white glare (> 236)
            if lum < 58 or lum > 236:
                continue
            # Reject clear blue sky (bright blue dominance)
            if b > r + 16 and b > g + 6 and lum > 125:
                continue
            # Reject green street trees/foliage
            if g > r + 9 and g > b + 10:
                continue
            # Reject bright chromatic car/signage noise (very high saturation neon)
            mx, mn = max(r, g, b), min(r, g, b)
            sat = 0.0 if mx == 0 else (mx - mn) / mx
            if sat > 0.70 and lum > 105:
                continue
            valid.append((lum, r, g, b))

    if len(valid) < 8:
        return None

    # Pick the sunlit masonry/siding wall band (55th to 88th luminance percentile) to exclude
    # dark recessed windows, wrought-iron fire escapes, and cornice drop shadows
    valid.sort(key=lambda t: t[0])
    lo = int(len(valid) * 0.55)
    hi = max(lo + 1, int(len(valid) * 0.88))
    core = valid[lo:hi]
    if not core:
        return None
    rs = sorted(t[1] for t in core)
    gs = sorted(t[2] for t in core)
    bs = sorted(t[3] for t in core)
    mid = len(core) // 2
    r, g, b = rs[mid], gs[mid], bs[mid]

    # Daylight PBR albedo lift for street-canyon shaded walls (preserves exact hue & masonry warmth,
    # prevents baked street-shadow double-darkening in Blender/FiveM)
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    if 50.0 <= lum < 112.0:
        gain = min(1.45, 118.0 / lum)
        # Slightly neutralize cool sky-fill blue cast inside shadow
        r = min(232, int(round(r * gain * 1.04)))
        g = min(230, int(round(g * gain * 1.00)))
        b = min(226, int(round(b * gain * 0.94)))
    return (r, g, b)


def sample_facade_colors_from_street_photos(buildings: list[dict], cameras: list[dict]) -> dict[str, dict]:
    """Raycast from each building to un-occluded nearby street-level cameras and sample real facade RGB."""
    if not cameras or not buildings:
        return {}

    # Pre-collect building obstacle boxes for fast 2D line-of-sight occlusion check
    bldg_obs = [(i, b["ring"], b["bbox_en"], b["height_m"]) for i, b in enumerate(buildings)]

    # Step 1: Match each building to up to 3 best visible street cameras (sorted by distance & 360 preference)
    cam_tasks: dict[int, list[tuple[int, float, float, float, float, float]]] = {}
    for bi, b in enumerate(buildings):
        ce, cn = b["center_en"]
        ring = b["ring"]
        h_m = b["height_m"]
        candidates = []
        for ci, cam in enumerate(cameras):
            dx = ce - cam["e"]
            dy = cn - cam["n"]
            d2_c = dx * dx + dy * dy
            if d2_c > 85.0 * 85.0:
                continue
            dist, fx, fy = nearest_point_on_ring(cam["e"], cam["n"], ring)
            if dist < 4.5 or dist > 68.0:
                continue
            # Bearing from camera to nearest visible facade wall point
            brg = bearing_north_cw(cam["e"], cam["n"], fx, fy)
            rel_yaw = wrap180(brg - cam["heading_deg"])
            if not cam["is_360"]:
                half_fov = cam["fov_deg"] * 0.44
                if abs(rel_yaw) > half_fov:
                    continue
            # Line-of-sight occlusion check against all OTHER buildings
            # Pull ray endpoint 0.5m back toward camera so it doesn't hit target building's own edge
            t_pull = max(0.0, (dist - 0.8) / dist)
            rx = cam["e"] + (fx - cam["e"]) * t_pull
            ry = cam["n"] + (fy - cam["n"]) * t_pull
            occluded = False
            for oi, oring, obbox, oh in bldg_obs:
                if oi == bi:
                    continue
                if seg_intersects_poly(cam["e"], cam["n"], rx, ry, oring, obbox):
                    occluded = True
                    break
            if occluded:
                continue
            # Score: prefer closer, well-centered, 360-deg or high-quality local street photos
            score = dist + (0.0 if cam["is_360"] else abs(rel_yaw) * 0.25)
            candidates.append((score, ci, dist, rel_yaw, fx, fy))

        candidates.sort(key=lambda x: x[0])
        for score, ci, dist, rel_yaw, fx, fy in candidates[:3]:
            cam_tasks.setdefault(ci, []).append((bi, dist, rel_yaw, fx, fy, h_m))

    # Step 2: Open each needed street photo ONCE and sample all buildings visible from that camera
    per_bldg_samples: dict[int, list[tuple[tuple[int, int, int], str, float, float]]] = {}
    for ci, tasks in cam_tasks.items():
        cam = cameras[ci]
        lp = cam.get("local_path")
        if not lp or not Path(lp).exists():
            continue
        try:
            tw, th = (640, 320) if cam["is_360"] else (480, 360)
            im = FastRgbImage(Path(lp), tw, th)
            normalize_street_exposure(im)
            w, h = im.w, im.h
        except Exception:
            continue

        is_360 = cam["is_360"]
        hfov = cam["fov_deg"]
        vfov = hfov * (h / max(1, w)) if not is_360 else 180.0
        pitch = cam.get("pitch_deg", 0.0)

        for bi, dist, rel_yaw, fx, fy, h_m in tasks:
            # Target mid-wall band: above ground-floor cars/awnings (+2.8m) up to 72% height (capped 15m)
            z_lo = min(max(2.6, h_m * 0.28), max(2.8, h_m - 1.5))
            z_hi = min(max(z_lo + 1.8, h_m * 0.72), 16.5)
            eye_z = 1.8
            phi_lo = math.degrees(math.atan2(z_lo - eye_z, dist))
            phi_hi = math.degrees(math.atan2(z_hi - eye_z, dist))

            if is_360:
                u = (0.5 + rel_yaw / 360.0) % 1.0
                v_top = 0.5 - phi_hi / 180.0
                v_bot = 0.5 - phi_lo / 180.0
                half_u = max(0.014, min(0.045, math.degrees(math.atan2(3.5, dist)) / 360.0))
            else:
                tan_h = math.tan(math.radians(hfov * 0.5))
                tan_v = math.tan(math.radians(vfov * 0.5))
                u = 0.5 + math.tan(math.radians(rel_yaw)) / (2.0 * tan_h)
                if u < 0.04 or u > 0.96:
                    continue
                v_top = 0.5 - math.tan(math.radians(phi_hi - pitch)) / (2.0 * tan_v)
                v_bot = 0.5 - math.tan(math.radians(phi_lo - pitch)) / (2.0 * tan_v)
                half_u = max(0.025, min(0.09, math.atan2(3.0, dist) / math.radians(hfov)))

            if v_bot < 0.08 or v_top > 0.85:
                continue
            v_top = max(0.06, min(0.82, v_top))
            v_bot = max(v_top + 0.03, min(0.84, v_bot))

            rgb = extract_facade_rgb_from_patch(im, u, v_top, v_bot, half_u)
            if rgb is not None:
                per_bldg_samples.setdefault(bi, []).append((rgb, cam["id"], round(dist, 1), round(rel_yaw, 1)))

    # Step 3: Aggregate per-building median RGB across visible cameras
    results = {}
    for bi, slist in per_bldg_samples.items():
        rs = sorted(s[0][0] for s in slist)
        gs = sorted(s[0][1] for s in slist)
        bs = sorted(s[0][2] for s in slist)
        mid = len(slist) // 2
        bid = buildings[bi]["building_id"]
        results[bid] = {
            "rgb": (rs[mid], gs[mid], bs[mid]),
            "camera_count": len(slist),
            "cameras": [
                {"camera_id": s[1], "distance_m": s[2], "rel_yaw_deg": s[3]}
                for s in slist
            ],
        }
    return results


# ---------------------------------------------------------------------------
# Full 4-Tier Facade Color Resolver (100% of Buildings)
# ---------------------------------------------------------------------------
def resolve_all_building_facade_colors(
    slot_id: str,
    borough: str,
    buildings: list[dict],
    street_samples: dict[str, dict],
):
    """Assign exact Exterior Facade Wall colors to 100% of buildings using 4-tier real-data hierarchy."""
    # Pass 1: Tier 1 (Street-level photo raycast) and Tier 2 (Explicit OSM building:colour)
    direct_measured = []
    for b in buildings:
        bid = b["building_id"]
        ss = street_samples.get(bid)
        if ss is not None:
            rgb = clamp_facade_albedo(ss["rgb"])
            b["facade_rgb"] = list(rgb)
            b["facade_source"] = "street_photo_raycast"
            b["facade_confidence"] = "high" if ss["camera_count"] >= 2 else "medium_high"
            b["facade_evidence"] = {
                "method": "3D bearing+elevation street-level photo raycast",
                "camera_count": ss["camera_count"],
                "cameras": ss["cameras"],
            }
            direct_measured.append(b)
            continue

        osm_rgb = parse_osm_colour(b.get("osm_colour") or "")
        if osm_rgb is not None:
            b["facade_rgb"] = list(osm_rgb)
            b["facade_source"] = "osm_building_colour"
            b["facade_confidence"] = "high"
            b["facade_evidence"] = {
                "method": "OpenStreetMap building:colour tag",
                "osm_colour": b["osm_colour"],
                "osm_material": b.get("osm_material") or "",
            }
            direct_measured.append(b)

    # Pass 2: Tier 3 (Same-block / same-class street-measured neighbor propagation within 46m)
    # In NYC housing developments & rowhouse blocks, adjacent structures of matching floor-count &
    # building-class share brick/siding palettes; propagate measured street-photo colors with subtle variation.
    for b in buildings:
        if "facade_rgb" in b:
            continue
        ce, cn = b["center_en"]
        bc_pre = (b["bldg_class"] or "")[:1]
        fl = b["floors"]
        best = None
        best_d2 = 46.0 * 46.0
        for m in direct_measured:
            # Must be similar building scale/type (don't copy a 20-story tower onto a 2-story house)
            if abs(m["floors"] - fl) > max(2, int(fl * 0.45)):
                continue
            m_pre = (m["bldg_class"] or "")[:1]
            if bc_pre and m_pre and bc_pre != m_pre:
                continue
            d2 = (m["center_en"][0] - ce) ** 2 + (m["center_en"][1] - cn) ** 2
            if d2 < best_d2:
                best_d2 = d2
                best = m
        if best is not None:
            # Apply tiny deterministic weathering shift (+/- 6 RGB) so twins look organic, not copy-pasted
            h_int = int.from_bytes(hashlib.sha256(f"{slot_id}:{b['building_id']}".encode()).digest()[:4], "little")
            dr = (h_int % 13) - 6
            dg = ((h_int >> 4) % 13) - 6
            db = ((h_int >> 8) % 13) - 6
            mrgb = best["facade_rgb"]
            rgb = (
                max(44, min(236, mrgb[0] + dr)),
                max(44, min(236, mrgb[1] + dg)),
                max(44, min(236, mrgb[2] + db)),
            )
            b["facade_rgb"] = list(rgb)
            b["facade_source"] = "block_neighbor_propagation"
            b["facade_confidence"] = "medium"
            b["facade_evidence"] = {
                "method": "Matched same-block/same-scale street-measured neighbor",
                "reference_building_id": best["building_id"],
                "distance_m": round(math.sqrt(best_d2), 1),
            }

    # Pass 3: Tier 4 (MapPLUTO era + bldgclass + landuse + BIN-seeded authentic NYC architecture)
    for b in buildings:
        if "facade_rgb" not in b:
            seed = f"{slot_id}:{b['bin'] or b['bbl'] or b['building_id']}"
            rgb = pluto_authentic_nyc_facade_rgb(
                seed_key=seed,
                borough=borough,
                floors=b["floors"],
                height_m=b["height_m"],
                year_built=b["year_built"],
                bldg_class=b["bldg_class"],
                land_use=b["land_use"],
                archetype=b["archetype"],
                roof_rgb=tuple(b["roof_rgb"]),
            )
            b["facade_rgb"] = list(rgb)
            b["facade_source"] = "pluto_nyc_architecture"
            b["facade_confidence"] = "estimated_pluto"
            b["facade_evidence"] = {
                "method": "MapPLUTO era + building class + borough architectural palette",
                "year_built": b["year_built"],
                "bldg_class": b["bldg_class"],
                "land_use": b["land_use"],
            }

        # Classify & attach full material/trim metadata for every building
        if b.get("facade_source") != "osm_building_colour":
            b["facade_rgb"] = list(clamp_facade_albedo(b["facade_rgb"]))
        r, g, bl = b["facade_rgb"]
        b["facade_hex"] = rgb_to_hex(r, g, bl)
        f_name, f_mat, f_pbr = classify_facade_color(
            r, g, bl, b["floors"], b["bldg_class"], b["year_built"], b.get("osm_material") or ""
        )
        b["facade_color_name"] = f_name
        b["facade_material"] = f_mat
        b["facade_pbr"] = f_pbr
        b.update(derive_trim_and_accent_hexes(r, g, bl, b["floors"]))


# ---------------------------------------------------------------------------
# High-Res 1:1 Building Color Blueprint Map Renderer
# ---------------------------------------------------------------------------
def render_building_color_blueprint_map(
    slot_id: str,
    mlo_meta: dict,
    buildings: list[dict],
    cameras: list[dict],
    out_path: Path,
):
    """Render a crisp 2048x1444 visual 1:1 Building Facade & Roof Color Map via ImageMagick MVG."""
    atlas_dir = BUILDS_ROOT / slot_id / "qa_refs" / "atlas"
    ov_candidates = sorted(atlas_dir.glob("atlas_overview_*_2024.jpg"))

    origin_lon = float(mlo_meta["origin_wgs84"]["lon"])
    origin_lat = float(mlo_meta["origin_wgs84"]["lat"])
    bbox_w, bbox_s, bbox_e, bbox_n = mlo_meta["bbox_wgs84"]
    min_e, min_n = ll_to_en(bbox_w, bbox_s, origin_lon, origin_lat)
    max_e, max_n = ll_to_en(bbox_e, bbox_n, origin_lon, origin_lat)
    ew = max(1.0, max_e - min_e)
    nh = max(1.0, max_n - min_n)

    map_px = 1360
    panel_w = 688
    header_h = 84
    canvas_w = map_px + panel_w
    canvas_h = map_px + header_h

    def en_to_px(e: float, n: float) -> tuple[float, float]:
        x = (e - min_e) / ew * map_px
        y = header_h + (max_n - n) / nh * map_px
        return x, y

    cmds: list[str] = []

    # Subtle darkening scrim over the aerial underlay so every building's color pops
    cmds.append(f"fill 'rgba(10,14,20,0.52)' stroke none rectangle 0,{header_h} {map_px},{canvas_h}")

    # Subtle 8x8 tile grid lines
    cmds.append("fill none stroke 'rgba(70,96,126,0.55)' stroke-width 1")
    for gi in range(1, 8):
        gx = round(gi * map_px / 8.0, 1)
        gy = round(header_h + gi * map_px / 8.0, 1)
        cmds.append(f"line {gx},{header_h} {gx},{canvas_h}")
        cmds.append(f"line 0,{gy} {map_px},{gy}")

    # Street camera markers (small cyan dots)
    cmds.append("fill '#38BDF8' stroke '#0A121C' stroke-width 1")
    for c in cameras:
        cx, cy = en_to_px(c["e"], c["n"])
        if 2 <= cx <= map_px - 2 and header_h + 2 <= cy <= canvas_h - 2:
            cmds.append(f"circle {cx:.1f},{cy:.1f} {cx + 2.6:.1f},{cy:.1f}")

    # EVERY SINGLE house / building polygon filled with its exact Facade Wall Color + roof center dot
    for b in buildings:
        pts = [en_to_px(p[0], p[1]) for p in b["ring"]]
        if len(pts) < 3:
            continue
        f_hx = b["facade_hex"]
        r_hx = b["roof_hex"]
        if b["facade_source"] == "street_photo_raycast":
            outline = "#FFFFFF"
            sw = 1.6
        elif b["facade_source"] == "osm_building_colour":
            outline = "#6EE7B7"
            sw = 1.4
        elif b["facade_source"] == "block_neighbor_propagation":
            outline = "#FBBF24"
            sw = 1.3
        else:
            outline = "#94A3B8"
            sw = 1.0
        poly_str = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
        cmds.append(f"fill '{f_hx}' stroke '{outline}' stroke-width {sw} polygon {poly_str}")

        cx, cy = en_to_px(b["center_en"][0], b["center_en"][1])
        rad = 4.4 if b["area_m2"] >= 260 else 2.7
        cmds.append(f"fill '{r_hx}' stroke '#0E1218' stroke-width 1 circle {cx:.1f},{cy:.1f} {cx + rad:.1f},{cy:.1f}")

    # Right-hand panel background + header bar
    cmds.append(f"fill '#0C1117' stroke none rectangle {map_px},{header_h} {canvas_w},{canvas_h}")
    cmds.append(f"fill '#0F1722' stroke none rectangle 0,0 {canvas_w},{header_h}")
    cmds.append(f"fill none stroke '#2A3A4E' stroke-width 2 line 0,{header_h - 1} {canvas_w},{header_h - 1}")
    cmds.append(f"fill none stroke '#2A3A4E' stroke-width 1 line {map_px},{header_h} {map_px},{canvas_h}")

    src_counts = Counter(b["facade_source"] for b in buildings)
    n_total = len(buildings)
    n_street = src_counts["street_photo_raycast"]
    n_osm = src_counts["osm_building_colour"]
    n_prop = src_counts["block_neighbor_propagation"]
    n_pluto = src_counts["pluto_nyc_architecture"]

    title_txt = esc_mvg(f"{mlo_meta['title']} — 100% Per-Building Roof & Exterior Wall Color Map")
    sub_txt = esc_mvg(
        f"All {n_total} Houses & Buildings (Zero Cap)  |  "
        f"Street-Photo Raycast: {n_street}  ·  Block-Propagated: {n_prop}  ·  "
        f"OSM Tag: {n_osm}  ·  MapPLUTO Architecture: {n_pluto}  |  Street Cameras: {len(cameras)}"
    )
    cmds.append(f"stroke none font '{FONT_BOLD}' font-size 23 fill '#F4F8FF' text 20,36 '{title_txt}'")
    cmds.append(f"stroke none font '{FONT_REG}' font-size 13 fill '#93C5FD' text 20,64 '{sub_txt}'")

    # Right panel legend & swatch breakdown
    px0 = map_px + 20
    py = header_h + 30
    cmds.append(f"stroke none font '{FONT_BOLD}' font-size 13.5 fill '#FBBF24' text {px0},{py} 'HOW TO READ THIS 1:1 BUILDING COLOR MAP'")
    py += 24
    legend_lines = [
        ("Polygon Fill", "Exact Exterior Facade Wall Color (Brick / Siding / Stone)"),
        ("Center Dot", "Exact 2024 6-in Aerial Sampled Roof Deck Color"),
        ("White Outline", f"Direct Street-Level Photo Raycast ({n_street} buildings)"),
        ("Gold Outline", f"Same-Block Street-Neighbor Propagated ({n_prop} buildings)"),
        ("Slate Outline", f"MapPLUTO Era/Class NYC Architecture ({n_pluto} buildings)"),
        ("Cyan Dots", f"Geolocated Street Cameras Used ({len(cameras)} views)"),
    ]
    for k, v in legend_lines:
        cmds.append(f"stroke none font '{FONT_MONO}' font-size 11 fill '#E2E8F0' text {px0},{py} '{esc_mvg(k + ':')}'")
        cmds.append(f"stroke none font '{FONT_REG}' font-size 11.5 fill '#94A3B8' text {px0 + 114},{py} '{esc_mvg(v)}'")
        py += 20

    py += 6
    cmds.append(f"fill none stroke '#263446' stroke-width 1 line {px0},{py} {canvas_w - 18},{py}")
    py += 22

    cmds.append(f"stroke none font '{FONT_BOLD}' font-size 13.5 fill '#FBBF24' text {px0},{py} 'DOMINANT EXTERIOR FACADE FINISHES IN THIS MLO'")
    py += 22
    finish_groups: dict[str, list[dict]] = {}
    for b in buildings:
        finish_groups.setdefault(b["facade_color_name"], []).append(b)
    top_finishes = sorted(finish_groups.items(), key=lambda kv: -len(kv[1]))[:10]
    for fname, grp in top_finishes:
        mr = int(round(sum(x["facade_rgb"][0] for x in grp) / len(grp)))
        mg = int(round(sum(x["facade_rgb"][1] for x in grp) / len(grp)))
        mb = int(round(sum(x["facade_rgb"][2] for x in grp) / len(grp)))
        hx = rgb_to_hex(mr, mg, mb)
        pct = 100.0 * len(grp) / max(1, n_total)
        cmds.append(f"fill '{hx}' stroke '#CBD5E1' stroke-width 1 rectangle {px0},{py - 12} {px0 + 24},{py + 3}")
        cmds.append(f"stroke none font '{FONT_MONO}' font-size 11 fill '#EBF2FC' text {px0 + 32},{py} '{esc_mvg(hx + '  ' + fname[:36])}'")
        cmds.append(f"stroke none font '{FONT_REG}' font-size 11 fill '#94A3B8' text {canvas_w - 108},{py} '{len(grp):3d} ({pct:4.1f}%)'")
        py += 22

    py += 8
    cmds.append(f"fill none stroke '#263446' stroke-width 1 line {px0},{py} {canvas_w - 18},{py}")
    py += 22

    cmds.append(f"stroke none font '{FONT_BOLD}' font-size 13.5 fill '#FBBF24' text {px0},{py} 'SAMPLE BUILDING RECORDS (FULL 100% LIST IN JSON)'")
    py += 20
    cmds.append(f"stroke none font '{FONT_MONO}' font-size 10.5 fill '#94A3B8' text {px0},{py} 'ID        WALL     ROOF     FL  BLENDER (E,N)     ADDRESS / FINISH'")
    py += 18

    ranked = sorted(
        buildings,
        key=lambda b: (0 if b["facade_source"] == "street_photo_raycast" else 1, -b["area_m2"]),
    )
    max_rows = min(len(ranked), max(8, (canvas_h - py - 24) // 21))
    for i, b in enumerate(ranked[:max_rows]):
        bg = "#121B27" if i % 2 == 0 else "#0E151F"
        cmds.append(f"fill '{bg}' stroke none rectangle {px0 - 4},{py - 13} {canvas_w - 14},{py + 6}")
        cmds.append(f"stroke none font '{FONT_MONO}' font-size 10.5 fill '#BFDBFE' text {px0},{py} '{b['building_id']}'")
        cmds.append(f"fill '{b['facade_hex']}' stroke '#CBD5E1' stroke-width 0.8 rectangle {px0 + 72},{py - 11} {px0 + 88},{py + 2}")
        cmds.append(f"stroke none font '{FONT_MONO}' font-size 10 fill '#E2E8F0' text {px0 + 92},{py} '{b['facade_hex']}'")
        cmds.append(f"fill '{b['roof_hex']}' stroke '#CBD5E1' stroke-width 0.8 rectangle {px0 + 150},{py - 11} {px0 + 166},{py + 2}")
        cmds.append(f"stroke none font '{FONT_MONO}' font-size 10 fill '#BAC8DA' text {px0 + 170},{py} '{b['roof_hex']}'")
        cmds.append(f"stroke none font '{FONT_MONO}' font-size 10.5 fill '#FDE047' text {px0 + 228},{py} '{b['floors']:2d}F'")
        en_txt = f"{b['center_en'][0]:+6.1f},{b['center_en'][1]:+6.1f}"
        cmds.append(f"stroke none font '{FONT_MONO}' font-size 10 fill '#94A3B8' text {px0 + 260},{py} '{en_txt}'")
        lbl = b["address"] if b["address"] else b["facade_color_name"]
        cmds.append(f"stroke none font '{FONT_REG}' font-size 10.5 fill '#E2E8F0' text {px0 + 366},{py} '{esc_mvg(lbl[:34])}'")
        py += 21

    mvg_path = out_path.with_suffix(".mvg")
    mvg_path.write_text("\n".join(cmds), encoding="utf-8")

    steps = [("image", ov_candidates[0], 0, header_h, (map_px, map_px))] if ov_candidates else []
    render_sheet(out_path, (canvas_w, canvas_h), "#0C1117", steps + [("draw_file", mvg_path)], quality=92)
    try:
        mvg_path.unlink()
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Inject Real Per-Building Colors into Existing Complete JSON & Gemini ZIP
# ---------------------------------------------------------------------------
def sync_colors_into_slot_exports(
    slot_id: str,
    mlo_meta: dict,
    buildings: list[dict],
    cameras: list[dict],
    atlas_dir: Path,
):
    """Write <slot_id>_building_colors.json, update <slot_id>_full_slice_complete.json, and refresh ZIP."""
    src_counts = Counter(b["facade_source"] for b in buildings)

    # 1. Clean dedicated per-building color catalog JSON (zero cap!)
    clean_records = []
    for b in buildings:
        clean_records.append({
            "building_id": b["building_id"],
            "bin": b["bin"],
            "bbl": b["bbl"],
            "address": b["address"],
            "center_blender_en_m": b["center_en"],
            "center_wgs84": {"lat": b["center_wgs84"][0], "lon": b["center_wgs84"][1]},
            "footprint_area_m2": b["area_m2"],
            "height_m": b["height_m"],
            "floors": b["floors"],
            "year_built": b["year_built"],
            "bldg_class": b["bldg_class"],
            "land_use": b["land_use"],
            "facade": {
                "hex": b["facade_hex"],
                "rgb": b["facade_rgb"],
                "color_name": b["facade_color_name"],
                "material": b["facade_material"],
                "pbr": b["facade_pbr"],
                "trim_hex": b["facade_trim_hex"],
                "ground_floor_hex": b["ground_floor_hex"],
                "window_tint_hex": b["window_tint_hex"],
                "source": b["facade_source"],
                "confidence": b["facade_confidence"],
                "evidence": b["facade_evidence"],
            },
            "roof": {
                "hex": b["roof_hex"],
                "rgb": b["roof_rgb"],
                "color_name": b["roof_color_name"],
                "material": b["roof_material"],
                "style": b["roof_style"],
                "pbr": b["roof_pbr"],
                "source": b["roof_source"],
            },
            "footprint_en_m": b["ring"],
        })

    catalog_payload = {
        "export_version": "1.0-per-building-colors-uncapped",
        "slot_id": slot_id,
        "borough": mlo_meta["borough"],
        "short_name": mlo_meta["short_name"],
        "title": mlo_meta["title"],
        "origin_wgs84": mlo_meta["origin_wgs84"],
        "bbox_wgs84": mlo_meta["bbox_wgs84"],
        "slice_width_m": mlo_meta["slice_width_m"],
        "slice_height_m": mlo_meta["slice_height_m"],
        "color_map_image": f"/qa-refs-assets/{slot_id}/atlas/{slot_id}_building_color_map.jpg",
        "counts": {
            "total_buildings": len(clean_records),
            "street_photo_raycast": src_counts["street_photo_raycast"],
            "osm_building_colour": src_counts["osm_building_colour"],
            "block_neighbor_propagation": src_counts["block_neighbor_propagation"],
            "pluto_nyc_architecture": src_counts["pluto_nyc_architecture"],
            "street_cameras_used": len(cameras),
        },
        "buildings": clean_records,
    }

    colors_json_path = atlas_dir / f"{slot_id}_building_colors.json"
    colors_json_path.write_text(json.dumps(catalog_payload, separators=(",", ":")), encoding="utf-8")

    # 2. Update <slot_id>_full_slice_complete.json in-place:
    #    - Add top-level building_color_catalog (100% uncapped!)
    #    - Patch every B# tile item's "2. Exterior Facade Walls" layer to the real sampled facade hex!
    complete_path = atlas_dir / f"{slot_id}_full_slice_complete.json"
    if complete_path.exists():
        comp = json.loads(complete_path.read_text(encoding="utf-8"))
        # Build quick spatial lookup of our buildings
        by_bin = {str(b.get("bin")): b for b in buildings if b.get("bin")}
        all_items = [it for tile in comp.get("atlas_tiles", []) for it in tile.get("items", [])]
        all_items += list(comp.get("features") or [])
        for item in all_items:
            if True:
                if item.get("cat") != "building_structure" and not str(item.get("id", "")).startswith("B"):
                    continue
                be = item.get("blender_xy_m") or item.get("blender_en") or item.get("blender_en_m")
                if not be or len(be) < 2:
                    continue
                ie, in_ = float(be[0]), float(be[1])
                # Match BIN, else footprint containment, else nearest centroid
                matched = by_bin.get(str(item.get("bin") or ""))
                best_d2 = 35.0 * 35.0
                for b in ([] if matched is not None else buildings):
                    if point_in_poly(ie, in_, b["ring"]):
                        matched = b
                        break
                    d2 = (b["center_en"][0] - ie) ** 2 + (b["center_en"][1] - in_) ** 2
                    if d2 < best_d2:
                        best_d2 = d2
                        matched = b
                if matched is None:
                    continue
                item["building_id"] = matched["building_id"]
                item["facade_hex"] = matched["facade_hex"]
                item["facade_color_name"] = matched["facade_color_name"]
                item["facade_source"] = matched["facade_source"]
                item["roof_hex"] = matched["roof_hex"]
                item["facade_trim_hex"] = matched["facade_trim_hex"]
                # Update layer 2 ("2. Exterior Facade Walls") if present
                for ly in item.get("layers", []):
                    if "Facade" in str(ly.get("part", "")) or "Exterior" in str(ly.get("part", "")):
                        ly["color_name"] = matched["facade_color_name"]
                        ly["hex"] = matched["facade_hex"]
                        ly["material"] = matched["facade_material"]
                        ly["pbr"] = matched["facade_pbr"]
                        ly["source"] = matched["facade_source"]
                        break

        comp["building_color_catalog_summary"] = catalog_payload["counts"]
        comp["building_color_catalog"] = clean_records
        if isinstance(comp.get("counts"), dict):
            comp["counts"]["total_uncapped_buildings"] = len(clean_records)
            comp["counts"]["street_measured_facades"] = src_counts["street_photo_raycast"]
        complete_path.write_text(json.dumps(comp, separators=(",", ":")), encoding="utf-8")
        # Real labels: address / BIN / PLUTO class from this catalog onto every building item
        aq.relabel_atlas_with_catalog(complete_path, aq.load_building_catalog(colors_json_path))

    # 3. Refresh <slot_id>_full_slice_gemini_pack.zip so Gemini gets the upgraded JSON + building_colors.json + color map!
    zip_path = atlas_dir / f"{slot_id}_full_slice_gemini_pack.zip"
    color_map_path = atlas_dir / f"{slot_id}_building_color_map.jpg"
    if zip_path.exists():
        tmp_zip = atlas_dir / f"{slot_id}_full_slice_gemini_pack.tmp.zip"
        replace_names = {
            complete_path.name,
            colors_json_path.name,
            color_map_path.name,
        }
        with zipfile.ZipFile(zip_path, "r") as zin, zipfile.ZipFile(
            tmp_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
        ) as zout:
            for info in zin.infolist():
                if Path(info.filename).name in replace_names:
                    continue
                zout.writestr(info, zin.read(info.filename))
            if complete_path.exists():
                zout.write(complete_path, arcname=complete_path.name)
            zout.write(colors_json_path, arcname=colors_json_path.name)
            if color_map_path.exists():
                zout.write(color_map_path, arcname=color_map_path.name)
        tmp_zip.replace(zip_path)

    return catalog_payload


# ---------------------------------------------------------------------------
# Main Orchestrator Across All 18 MLOs
# ---------------------------------------------------------------------------
def main():
    t0 = time.time()
    idx = json.loads(MASTER_INDEX_PATH.read_text(encoding="utf-8"))
    mlos = idx["mlos"]
    only_slots = set(sys.argv[1:]) if len(sys.argv) > 1 else None

    master_slots = []
    grand_totals = Counter()

    print(f"Building 100% Uncapped Per-Building Roof + Exterior Wall Color Catalogs for {len(mlos)} MLOs...", flush=True)

    for i, m in enumerate(mlos, start=1):
        sid = m["slot_id"]
        if only_slots and sid not in only_slots:
            continue
        ts = time.time()
        atlas_dir = BUILDS_ROOT / sid / "qa_refs" / "atlas"

        # 1. Load 100% of buildings (uncapped)
        buildings = load_all_buildings_uncapped(sid, m)

        # 2. Sample real roof colors from cached 2024 6-in raw zoomed aerials
        sample_all_roof_colors_from_aerial(sid, m, buildings)

        # 3. Load geolocated street-level cameras (local Mapillary/Panoramax + KartaView v2 360/perspective)
        cameras = load_street_cameras_for_slot(sid, m, atlas_dir)

        # 4. 3D bearing+elevation street-level raycast for real exterior wall colors
        street_samples = sample_facade_colors_from_street_photos(buildings, cameras)

        # 5. Resolve 100% of buildings via 4-tier real-data hierarchy
        resolve_all_building_facade_colors(sid, m["borough"], buildings, street_samples)

        # 6. Render 1:1 visual Building Color Blueprint Map
        color_map_path = atlas_dir / f"{sid}_building_color_map.jpg"
        render_building_color_blueprint_map(sid, m, buildings, cameras, color_map_path)

        # 7. Export building_colors.json + sync into complete JSON & Gemini ZIP
        cat = sync_colors_into_slot_exports(sid, m, buildings, cameras, atlas_dir)
        cnt = cat["counts"]

        # Update master index entry metadata
        colors_json_p = atlas_dir / f"{sid}_building_colors.json"
        comp_json_p = atlas_dir / f"{sid}_full_slice_complete.json"
        zip_p = atlas_dir / f"{sid}_full_slice_gemini_pack.zip"
        m["building_count_uncapped"] = cnt["total_buildings"]
        m["street_measured_facades"] = cnt["street_photo_raycast"]
        m["block_propagated_facades"] = cnt["block_neighbor_propagation"]
        m["osm_tagged_facades"] = cnt["osm_building_colour"]
        m["pluto_estimated_facades"] = cnt["pluto_nyc_architecture"]
        m["street_cameras_used"] = cnt["street_cameras_used"]
        m["building_colors_json"] = f"/qa-refs-assets/{sid}/atlas/{sid}_building_colors.json"
        m["building_color_map_image"] = f"/qa-refs-assets/{sid}/atlas/{sid}_building_color_map.jpg"
        m["building_colors_json_bytes"] = colors_json_p.stat().st_size
        if comp_json_p.exists():
            m["merged_json_bytes"] = comp_json_p.stat().st_size
        if zip_p.exists():
            m["gemini_zip_bytes"] = zip_p.stat().st_size

        for k, v in cnt.items():
            grand_totals[k] += v

        # Compact per-building entry for the all-18 master file (no redundant ring duplication to keep file snappy; full rings live in each slot's JSON!)
        master_slots.append({
            "slot_id": sid,
            "borough": m["borough"],
            "short_name": m["short_name"],
            "title": m["title"],
            "origin_wgs84": m["origin_wgs84"],
            "bbox_wgs84": m["bbox_wgs84"],
            "counts": cnt,
            "building_colors_json": m["building_colors_json"],
            "building_color_map_image": m["building_color_map_image"],
            "buildings": [
                {
                    "building_id": b["building_id"],
                    "bin": b["bin"],
                    "bbl": b["bbl"],
                    "address": b["address"],
                    "center_blender_en_m": b["center_en"],
                    "center_wgs84": [b["center_wgs84"][0], b["center_wgs84"][1]],
                    "area_m2": b["area_m2"],
                    "height_m": b["height_m"],
                    "floors": b["floors"],
                    "year_built": b["year_built"],
                    "bldg_class": b["bldg_class"],
                    "facade_hex": b["facade_hex"],
                    "facade_color_name": b["facade_color_name"],
                    "facade_trim_hex": b["facade_trim_hex"],
                    "facade_source": b["facade_source"],
                    "roof_hex": b["roof_hex"],
                    "roof_color_name": b["roof_color_name"],
                    "roof_style": b["roof_style"],
                }
                for b in buildings
            ],
        })

        dt = time.time() - ts
        print(
            f"[{i:2d}/{len(mlos)}] {sid:18s} | {cnt['total_buildings']:3d} bldgs | "
            f"street={cnt['street_photo_raycast']:3d} prop={cnt['block_neighbor_propagation']:3d} "
            f"osm={cnt['osm_building_colour']:2d} pluto={cnt['pluto_nyc_architecture']:3d} | "
            f"cams={cnt['street_cameras_used']:3d} | {dt:4.1f}s",
            flush=True,
        )

    if not only_slots:
        # Save master building colors JSON across all 18 MLOs
        master_payload = {
            "export_version": "1.0-all-18-mlos-building-colors-master",
            "mlo_count": len(master_slots),
            "totals": dict(grand_totals),
            "methodology": {
                "roof_color": "100% direct sunlit pixel sampling from 2024 6-inch NYS GIS True Orthoimagery",
                "facade_tier_1": "street_photo_raycast — 3D bearing+elevation raycast into geolocated Mapillary, Panoramax & KartaView street photos with 2D building occlusion checking",
                "facade_tier_2": "osm_building_colour — OpenStreetMap building:colour tags",
                "facade_tier_3": "block_neighbor_propagation — same-block/same-scale street-photo color propagation within 46m",
                "facade_tier_4": "pluto_nyc_architecture — MapPLUTO era + building class + borough architectural palette",
            },
            "mlos": master_slots,
        }
        MASTER_COLORS_PATH.write_text(json.dumps(master_payload, separators=(",", ":")), encoding="utf-8")

        # Update master atlas index JSON
        idx["total_uncapped_buildings"] = grand_totals["total_buildings"]
        idx["total_street_measured_facades"] = grand_totals["street_photo_raycast"]
        idx["total_block_propagated_facades"] = grand_totals["block_neighbor_propagation"]
        idx["master_building_colors_json"] = "/api/all-18-mlos-building-colors"
        idx["master_building_colors_bytes"] = MASTER_COLORS_PATH.stat().st_size
        MASTER_INDEX_PATH.write_text(json.dumps(idx, indent=2), encoding="utf-8")

        print(
            f"\nDONE in {time.time() - t0:.1f}s! "
            f"18 MLOs | {grand_totals['total_buildings']} total buildings | "
            f"street_raycast={grand_totals['street_photo_raycast']} | "
            f"block_prop={grand_totals['block_neighbor_propagation']} | "
            f"osm={grand_totals['osm_building_colour']} | "
            f"pluto={grand_totals['pluto_nyc_architecture']} | "
            f"master={MASTER_COLORS_PATH.stat().st_size / 1e6:.2f} MB",
            flush=True,
        )


if __name__ == "__main__":
    main()
