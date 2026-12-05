"""Studio mega-data ingestion: normalize Studio JSON exports into the slot's canonical `nu` frame.

Three data guards (see `pipeline/scripts/ingest_studio_exports.py`):

1. Coordinate origins: Studio items carry `blender_*_m` coordinates relative to *their own* export origin
   (`hero_closeups` use a pre-alignment origin ~45 m south / ~11 m west of the atlas origin). Every item
   is re-anchored from its `gps_latlon` into the slot's canonical origin (`aerial_bounds.json`), using the
   same flat-earth constants as `fetch_slot_site_data.wgs84_to_local_en`.
2. BIN-first building matching: Studio building records join `site_features.json` buildings by `bin`;
   records with an empty `bin` match by footprint IoU and near-duplicates (IoU > 0.5) are dropped.
3. Dark East Coast palette: shadow-tainted dark-navy samples are discarded, facade colours are clamped
   into the `nyc_overcast` luminance/saturation envelope, bright white roofs are muted, and each building
   gets a `wall_material_bucket` / `roof_material_bucket` plus the closest shared-PBR material.
"""
from __future__ import annotations

import colorsys
import math
import re
from typing import Any, Iterable

METERS_PER_DEG_LAT = 110574.0  # must match fetch_slot_site_data.py


def meters_per_deg_lon(lat: float) -> float:
    return 111320.0 * math.cos(math.radians(lat))


def project_gps(lat: float, lon: float, origin: tuple[float, float]) -> tuple[float, float]:
    """WGS84 -> slot `nu` metres (East, North) relative to `origin` (lat, lon)."""
    return ((float(lon) - origin[1]) * meters_per_deg_lon(origin[0]), (float(lat) - origin[0]) * METERS_PER_DEG_LAT)


def _r(v: float, nd: int = 2) -> float:
    return round(float(v), nd)


# ---------------------------------------------------------------------------------------------------
# Guard 1: coordinate normalization
# ---------------------------------------------------------------------------------------------------

def normalize_item(item: dict[str, Any], origin: tuple[float, float]) -> dict[str, Any] | None:
    """Return the item's geometry re-anchored into the canonical frame (None if it has no GPS anchor).

    The item's `blender_xy_m` and its `gps_latlon` describe the same point, so the per-item shift
    `project(gps) - blender_xy` maps every `blender_*_m` vertex of that item into the canonical frame,
    whatever origin the exporting view used.
    """
    gps = item.get("gps_latlon")
    bxy = item.get("blender_xy_m")
    if not gps or len(gps) < 2:
        return None
    px, py = project_gps(gps[0], gps[1], origin)
    if bxy and len(bxy) >= 2:
        sx, sy = px - float(bxy[0]), py - float(bxy[1])
    else:
        sx = sy = 0.0

    def mv(pts: Any) -> list[list[float]] | None:
        if not pts:
            return None
        return [[_r(float(p[0]) + sx), _r(float(p[1]) + sy)] for p in pts if p and len(p) >= 2]

    return {
        "xy": [_r(px), _r(py)],
        "poly": mv(item.get("blender_poly_m")),
        "line": mv(item.get("blender_line_m")),
        "points": mv(item.get("blender_points_m")),
        "shift_m": [_r(sx), _r(sy)],
    }


def iter_studio_items(slice_doc: dict[str, Any]) -> Iterable[tuple[str, str, dict[str, Any]]]:
    """Yield (source, zone_id, item) for every atlas-tile and hero-closeup item."""
    for t in slice_doc.get("atlas_tiles") or []:
        for it in t.get("items") or []:
            yield "atlas", str(t.get("zone_id") or t.get("tile_id") or ""), it
    for h in slice_doc.get("hero_closeups") or []:
        for it in h.get("items") or []:
            yield "hero", str(h.get("zone_id") or ""), it


# ---------------------------------------------------------------------------------------------------
# Guard 2: BIN-first building matching & deduplication
# ---------------------------------------------------------------------------------------------------

def _poly(ring: Any):
    from shapely.geometry import Polygon

    if not ring or len(ring) < 3:
        return None
    p = Polygon(ring)
    if not p.is_valid:
        p = p.buffer(0)
    return None if p.is_empty else p


def iou(a: Any, b: Any) -> float:
    if a is None or b is None:
        return 0.0
    inter = a.intersection(b).area
    if inter <= 0.0:
        return 0.0
    return float(inter / max(a.union(b).area, 1e-9))


def match_buildings(
    studio_buildings: list[dict[str, Any]],
    site_buildings: list[dict[str, Any]],
    *,
    iou_dup: float = 0.5,
) -> tuple[list[tuple[dict[str, Any], dict[str, Any]]], dict[str, Any]]:
    """Pair Studio building records with `site_features` buildings: BIN first, then footprint IoU.

    Studio records with an empty `bin` whose footprint overlaps an already-claimed site building (or an
    earlier empty-bin record) by IoU > `iou_dup` are near-duplicates and are dropped.
    Returns ([(studio_rec, site_bldg)], stats).
    """
    site_by_bin: dict[str, list[dict[str, Any]]] = {}
    for sb in site_buildings:
        b = str(sb.get("bin") or "").strip()
        if b:
            site_by_bin.setdefault(b, []).append(sb)
    site_polys = {id(sb): _poly(sb.get("ring")) for sb in site_buildings}
    stats = {"studio": len(studio_buildings), "site": len(site_buildings), "bin_matched": 0,
             "iou_matched": 0, "dropped_duplicate": 0, "unmatched": 0}
    claimed: set[int] = set()
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    # Pass 1: BIN
    pending: list[dict[str, Any]] = []
    for rec in sorted(studio_buildings, key=lambda r: str(r.get("building_id") or "")):
        b = str(rec.get("bin") or "").strip()
        cands = site_by_bin.get(b) if b else None
        if not cands:
            pending.append(rec)
            continue
        sp = _poly(rec.get("footprint_en_m"))
        best = max(cands, key=lambda c: iou(sp, site_polys[id(c)])) if sp is not None else cands[0]
        claimed.add(id(best))
        pairs.append((rec, best))
        stats["bin_matched"] += 1
    # Pass 2: empty/unknown BIN -> IoU against unclaimed site footprints; drop near-duplicates
    kept_empty: list[Any] = []
    for rec in pending:
        sp = _poly(rec.get("footprint_en_m"))
        if sp is None:
            stats["unmatched"] += 1
            continue
        if any(iou(sp, site_polys[id(sb)]) > iou_dup for sb in site_buildings if id(sb) in claimed and not str(rec.get("bin") or "").strip()) \
                or any(iou(sp, k) > iou_dup for k in kept_empty):
            stats["dropped_duplicate"] += 1
            continue
        best, best_iou = None, 0.0
        for sb in site_buildings:
            if id(sb) in claimed:
                continue
            v = iou(sp, site_polys[id(sb)])
            if v > best_iou:
                best, best_iou = sb, v
        if best is None or best_iou <= iou_dup:
            stats["unmatched"] += 1
            continue
        claimed.add(id(best))
        kept_empty.append(sp)
        pairs.append((rec, best))
        stats["iou_matched"] += 1
    return pairs, stats


# ---------------------------------------------------------------------------------------------------
# Guard 3: dark East Coast palette
# ---------------------------------------------------------------------------------------------------

SHADOW_TAINTED_HEX = {"#031C3B", "#00001E"}
WALL_BUCKETS = ("red_brick", "dark_brown_brick", "tan_yellow_brick", "painted_stucco", "limestone_stone",
                "precast_concrete", "glass_metal_tower")
ROOF_BUCKETS = ("dark_tar_membrane", "gravel_ballast", "weathered_concrete", "sloped_shingle", "silver_coated_muted")

# `nyc_overcast` envelope for facade albedo (sRGB 0..1): overcast NYC masonry never reads brighter than a
# weathered off-white or more saturated than a red brick.
WALL_LUMA_RANGE = (0.12, 0.50)
WALL_MAX_SAT = 0.48
ROOF_LUMA_RANGE = (0.10, 0.44)
ROOF_MAX_SAT = 0.30

# Shared-PBR materials per bucket with their calibrated mean albedo (build_cc0_shared_pbr.py targets);
# each building takes the material closest to its clamped measured colour.
BUCKET_MATERIALS: dict[str, dict[str, tuple[float, float, float]]] = {
    "red_brick": {"WallSurface_Brick_Plain": (0.350, 0.215, 0.175), "WallSurface_Brick": (0.330, 0.195, 0.160)},
    "dark_brown_brick": {"WallSurface_BrownBrick_Plain": (0.270, 0.205, 0.172)},
    "tan_yellow_brick": {"WallSurface_TanBrick_Plain": (0.430, 0.390, 0.320)},
    "painted_stucco": {
        "WallSurface_Siding_White": (0.470, 0.465, 0.445),
        "WallSurface_Siding_SlateBlue": (0.300, 0.340, 0.380),
        "WallSurface_Siding_Sage": (0.340, 0.360, 0.300),
        "WallSurface_Concrete_Plain": (0.400, 0.396, 0.385),
    },
    "limestone_stone": {"WallSurface_Concrete_Plain": (0.400, 0.396, 0.385)},
    "precast_concrete": {"WallSurface_Concrete": (0.420, 0.415, 0.400)},
    "glass_metal_tower": {"WallSurface_Concrete": (0.420, 0.415, 0.400)},
}
ROOF_BUCKET_MATERIAL: dict[str, str] = {
    "dark_tar_membrane": "RoofSurface_Tar",
    "gravel_ballast": "Surface_Rail_Ballast",
    "weathered_concrete": "WallSurface_Concrete",
    "sloped_shingle": "RoofSurface_Shingle",
    "silver_coated_muted": "RoofSurface_SilverCoat",
}


def hex_to_rgb01(h: str) -> tuple[float, float, float] | None:
    s = str(h or "").strip().lstrip("#")
    if len(s) != 6 or not re.fullmatch(r"[0-9A-Fa-f]{6}", s):
        return None
    return tuple(int(s[i:i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]


def rgb01_to_hex(c: tuple[float, float, float]) -> str:
    return "#" + "".join(f"{max(0, min(255, int(round(v * 255)))):02X}" for v in c)


def luma(c: tuple[float, float, float]) -> float:
    return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]


def is_shadow_tainted(hex_str: str) -> bool:
    """Dark-navy street-camera samples taken in shade (blue-dominant, very dark) are not facade colour."""
    h = "#" + str(hex_str or "").strip().lstrip("#").upper()
    if h in SHADOW_TAINTED_HEX:
        return True
    c = hex_to_rgb01(h)
    if c is None:
        return True
    r, g, b = c
    return luma(c) < 0.16 and b > r + 0.06 and b >= g


def clamp_to_palette(c: tuple[float, float, float], luma_range: tuple[float, float], max_sat: float) -> tuple[float, float, float]:
    """Scale into the luminance band and cap HSV saturation (keeps hue)."""
    h, s, v = colorsys.rgb_to_hsv(*c)
    s = min(s, max_sat)
    out = colorsys.hsv_to_rgb(h, s, v)
    y = luma(out)
    lo, hi = luma_range
    if y < lo and y > 1e-6:
        out = tuple(min(1.0, x * lo / y) for x in out)
    elif y > hi:
        out = tuple(x * hi / y for x in out)
    return tuple(round(x, 4) for x in out)  # type: ignore[return-value]


def pick_facade_sample(facade: dict[str, Any]) -> tuple[str | None, str]:
    """First non-shadow-tainted colour among hex / ground_floor_hex / trim_hex."""
    for key in ("hex", "ground_floor_hex", "trim_hex"):
        hv = facade.get(key)
        if hv and not is_shadow_tainted(hv):
            return str(hv).upper(), key
    return None, "none"


_WALL_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    # Matched against the Studio `color_name` first (it names the dominant facade), then `material`.
    ("glass_metal_tower", ("curtain", "glass tower", "metal panel", "curtain-wall")),
    ("dark_brown_brick", ("brownstone", "dark brown", "chocolate", "brown ribbed", "brown brick")),
    ("tan_yellow_brick", ("tan brick", "buff", "yellow brick", "beige brick", "tan nyc brick", "warm tan")),
    ("red_brick", ("red", "burgundy", "terracotta", "rust", "ochre", "crimson")),
    ("painted_stucco", ("siding", "stucco", "clapboard")),
    ("limestone_stone", ("limestone", "white stone", "cast stone", "off-white painted brick")),
    ("precast_concrete", ("precast", "concrete", "gray masonry", "grey masonry", "charcoal", "panel", "block")),
)


def _keyword_bucket(text: str) -> str | None:
    # whole-word match: "weathered" must not read as "red"
    for b, words in _WALL_KEYWORDS:
        if any(re.search(rf"(?<![a-z]){re.escape(w)}(?![a-z])", text) for w in words):
            return b
    return None


def wall_bucket(facade: dict[str, Any], *, height_m: float = 0.0) -> tuple[str, tuple[float, float, float] | None, str]:
    """(bucket, clamped rgb or None, sample key) from a Studio `facade` record."""
    hex_s, key = pick_facade_sample(facade)
    rgb = hex_to_rgb01(hex_s) if hex_s else None
    bucket = _keyword_bucket(str(facade.get("color_name") or "").lower()) \
        or _keyword_bucket(str(facade.get("material") or "").lower())
    if bucket == "glass_metal_tower" and height_m < 45.0:
        bucket = "precast_concrete"
    if bucket is None and rgb is not None:
        hh, ss, vv = colorsys.rgb_to_hsv(*rgb)
        hue = hh * 360.0
        if ss < 0.14:
            bucket = "limestone_stone" if vv > 0.62 else "precast_concrete"
        elif hue < 22.0 or hue > 340.0:
            bucket = "red_brick"
        elif hue < 45.0:
            bucket = "dark_brown_brick" if vv < 0.45 else "tan_yellow_brick"
        elif hue < 70.0:
            bucket = "tan_yellow_brick"
        else:
            bucket = "painted_stucco"
    bucket = bucket or "red_brick"
    clamped = clamp_to_palette(rgb, WALL_LUMA_RANGE, WALL_MAX_SAT) if rgb is not None else None
    return bucket, clamped, key


def roof_bucket(roof: dict[str, Any]) -> tuple[str, tuple[float, float, float] | None]:
    text = f"{roof.get('color_name', '')} {roof.get('material', '')}".lower()
    style = str(roof.get("style") or "")
    rgb = hex_to_rgb01(roof.get("hex")) if roof.get("hex") and not is_shadow_tainted(roof.get("hex")) else None
    if style == "sloped_shingle" or "shingle" in text:
        b = "sloped_shingle"
    elif any(w in text for w in ("silver", "aluminum", "white", "reflective", "silicone")):
        b = "silver_coated_muted"
    elif any(w in text for w in ("gravel", "ballast", "sand", "built-up")):
        b = "gravel_ballast"
    elif any(w in text for w in ("tar", "epdm", "membrane", "bitumen")):
        b = "dark_tar_membrane"
    elif "concrete" in text:
        b = "weathered_concrete"
    elif rgb is not None:
        y = luma(rgb)
        b = "dark_tar_membrane" if y < 0.26 else ("weathered_concrete" if y < 0.48 else "silver_coated_muted")
    else:
        b = "dark_tar_membrane"
    clamped = clamp_to_palette(rgb, ROOF_LUMA_RANGE, ROOF_MAX_SAT) if rgb is not None else None
    return b, clamped


def roof_bucket_material(bucket: str, color_name: str = "") -> str:
    """Roof material: the grammar's table for all 9 Studio roof names (bright white membranes clamp to a
    weathered light grey; shingles split charcoal / grey / terracotta), else the bucket material."""
    from src.gis.ground_grammar import roof_material

    return roof_material(color_name) or ROOF_BUCKET_MATERIAL[bucket]


MATERIAL_NAME_HINTS: dict[str, tuple[str, ...]] = {
    "WallSurface_Siding_SlateBlue": ("slate", "blue", "steel"),
    "WallSurface_Siding_Sage": ("sage", "olive", "green"),
    "WallSurface_Siding_White": ("white", "light gray", "light grey", "cream"),
}


def _chroma(c: tuple[float, float, float]) -> tuple[float, float, float]:
    y = max(luma(c), 1e-3)
    return tuple(v / y for v in c)  # type: ignore[return-value]


def nearest_bucket_material(bucket: str, rgb: tuple[float, float, float] | None, color_name: str = "",
                            height_m: float | None = None) -> str:
    """Shared-PBR material, then the grammar's scale rule (siding / stucco above house height -> masonry)."""
    from src.gis.ground_grammar import scale_facade_material

    return scale_facade_material(_nearest_bucket_material(bucket, rgb, color_name), height_m)


def _nearest_bucket_material(bucket: str, rgb: tuple[float, float, float] | None, color_name: str = "") -> str:
    """Shared-PBR material: the facade grammar's table for the Studio colour name first (all 19 census
    names, `src/gis/ground_grammar.py`), else within the bucket by name hint, then hue (chromaticity) with
    a light luminance term, so a mid-blue clapboard never resolves to white siding just by brightness."""
    from src.gis.ground_grammar import MATERIAL_MEAN_RGB, facade_material

    named = facade_material(color_name)
    if named:
        means = {m: (MATERIAL_MEAN_RGB.get(m) or next((v[m] for v in BUCKET_MATERIALS.values() if m in v), None)) for m in named}
        if len(named) == 1 or rgb is None or any(v is None for v in means.values()):
            return named[0]
        return min(named, key=lambda m: sum((a - b) ** 2 for a, b in zip(_chroma(means[m]), _chroma(rgb)))
                   + 0.5 * (luma(means[m]) - luma(rgb)) ** 2)
    cands = BUCKET_MATERIALS.get(bucket) or BUCKET_MATERIALS["red_brick"]
    name = str(color_name or "").lower()
    for mat, words in MATERIAL_NAME_HINTS.items():
        if mat in cands and any(w in name for w in words):
            return mat
    if rgb is None:
        return next(iter(cands))

    def dist(m: str) -> float:
        ca, cb = _chroma(cands[m]), _chroma(rgb)
        return sum((a - b) ** 2 for a, b in zip(ca, cb)) + 0.5 * (luma(cands[m]) - luma(rgb)) ** 2

    return min(cands, key=dist)


# ---------------------------------------------------------------------------------------------------
# Typology & active frontage
# ---------------------------------------------------------------------------------------------------

TYPOLOGIES = ("rowhouse_stoop", "detached_house", "walkup_prewar", "apartment_midrise", "highrise_tower",
              "commercial_podium", "parking_garage", "nyc_school", "park_rec_center", "civic_other")


def classify_typology(rec: dict[str, Any], site: dict[str, Any]) -> str:
    """PLUTO building class + floors + roof style -> facade typology (overrides win upstream)."""
    cls = str(rec.get("bldg_class") or site.get("bldgclass") or "").upper()
    floors = int(rec.get("floors") or site.get("floors") or 0)
    height = float(rec.get("height_m") or site.get("height_m") or 0.0)
    year = int(rec.get("year_built") or site.get("yearbuilt") or 0)
    sloped = str((rec.get("roof") or {}).get("style") or "") == "sloped_shingle"
    if height >= 45.0 or floors >= 13:
        return "highrise_tower"
    if cls.startswith("G"):
        return "parking_garage"
    if cls.startswith(("W",)):
        return "nyc_school"
    if cls.startswith(("K", "O", "S")) and floors <= 4:
        return "commercial_podium"
    if cls.startswith(("A",)) or (sloped and floors <= 3):
        return "detached_house" if sloped else "rowhouse_stoop"
    if cls.startswith("B"):
        return "rowhouse_stoop" if not sloped else "detached_house"
    if cls.startswith("C") and floors <= 7 and (year == 0 or year < 1945):
        return "walkup_prewar"
    if cls.startswith(("C", "D")):
        return "apartment_midrise"
    if cls.startswith(("Q", "P")):
        return "park_rec_center"
    return "civic_other" if floors >= 2 else "detached_house"


_ORD = re.compile(r"\b(\d+)(st|nd|rd|th)\b")
_ABBR = {"street": "st", "avenue": "ave", "road": "rd", "place": "pl", "plaza": "plz", "drive": "dr",
         "west": "w", "east": "e", "north": "n", "south": "s"}


def street_key(name: str) -> str:
    """Normalize 'WEST 176 STREET' / 'West 176th Street' -> 'w 176 st'."""
    s = _ORD.sub(r"\1", str(name or "").lower())
    toks = [_ABBR.get(t, t) for t in re.findall(r"[a-z0-9]+", s)]
    return " ".join(toks)


def address_street(address: str) -> str:
    """'1786 UNDERCLIFF AVENUE' -> street key of 'UNDERCLIFF AVENUE' (leading house number stripped)."""
    parts = str(address or "").split()
    if parts and re.fullmatch(r"\d+[A-Z]?(-\d+)?", parts[0], re.I):
        parts = parts[1:]
    return street_key(" ".join(parts))


def ccw_ring(ring: list[list[float]]) -> list[tuple[float, float]]:
    pts = [(float(p[0]), float(p[1])) for p in ring]
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts = pts[:-1]
    a2 = sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts)))
    return pts if a2 >= 0 else list(reversed(pts))


def classify_edges(
    ring: list[list[float]],
    *,
    address: str,
    roads: list[dict[str, Any]],
    neighbours: list[Any],
    entry_markers: list[tuple[float, float]] = (),
    street_reach_m: float = 28.0,
    party_gap_m: float = 0.45,
) -> list[dict[str, Any]]:
    """Role per footprint edge: `front` (faces the address street), `street_side` (faces another street),
    `party` (shared with a neighbour), or `rear`. One front edge minimum when any street is in reach.

    `roads` are `{"key": street_key, "line": shapely LineString}`; `neighbours` shapely polygons.
    """
    from shapely.geometry import LineString, Point

    pts = ccw_ring(ring)
    n = len(pts)
    want = address_street(address)
    out: list[dict[str, Any]] = []
    for i in range(n):
        ax, ay = pts[i]
        bx, by = pts[(i + 1) % n]
        dx, dy = bx - ax, by - ay
        L = math.hypot(dx, dy)
        rec = {"a": [_r(ax), _r(ay)], "b": [_r(bx), _r(by)], "len_m": _r(L), "role": "rear", "street": "",
               "street_dist_m": None, "entry_marker": False}
        if L < 0.3:
            rec["role"] = "degenerate"
            out.append(rec)
            continue
        ox, oy = dy / L, -dx / L  # outward normal (CCW)
        mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
        seg = LineString([(ax + ox * 0.2, ay + oy * 0.2), (bx + ox * 0.2, by + oy * 0.2)])
        if any(seg.distance(nb) < party_gap_m and LineString([(ax, ay), (bx, by)]).buffer(party_gap_m).intersection(nb).area > 0.25 * L * party_gap_m
               for nb in neighbours):
            rec["role"] = "party"
            out.append(rec)
            continue
        # Nearest street the edge actually faces (ray along the outward normal)
        ray = LineString([(mx, my), (mx + ox * street_reach_m, my + oy * street_reach_m)])
        best = None
        for rd in roads:
            if rd["line"].intersects(ray):
                d = Point(mx, my).distance(rd["line"])
                if best is None or d < best[0]:
                    best = (d, rd["key"])
        if best is not None:
            rec["street"] = best[1]
            rec["street_dist_m"] = _r(best[0])
            rec["role"] = "front" if (want and best[1] == want) else "street_side"
        if entry_markers and any(Point(mx, my).distance(Point(*m)) < max(6.0, 0.5 * L) and
                                 ((m[0] - mx) * ox + (m[1] - my) * oy) > -0.5 for m in entry_markers):
            rec["entry_marker"] = True
            if rec["role"] in ("rear", "street_side"):
                rec["role"] = "front"
        out.append(rec)
    roles = [e["role"] for e in out]
    if "front" not in roles:
        # No address match: promote the longest street-facing edge (corner lots keep one primary front)
        sides = [e for e in out if e["role"] == "street_side"]
        if sides:
            max(sides, key=lambda e: (e["len_m"], -(e["street_dist_m"] or 99.0)))["role"] = "front"
    else:
        # Several address-street edges (L-shaped lots): keep the longest as the primary front only when
        # they are short jogs; long ones stay fronts so terraces read continuous.
        fronts = [e for e in out if e["role"] == "front"]
        primary = max(fronts, key=lambda e: e["len_m"])
        for e in fronts:
            if e is not primary and e["len_m"] < 3.0:
                e["role"] = "street_side"
    return out
