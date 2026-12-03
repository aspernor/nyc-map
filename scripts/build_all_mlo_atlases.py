#!/usr/bin/env python3
"""
Builds complete 8x8 = 64-Tile Zoomed 1:1 Blender Semantic Blueprint Atlases,
merged single-file JSON blueprints, and Gemini ZIP packs for ALL 18 Wave-1 MLOs.

Supports all 3 GIS ground-truth layouts seamlessly:
  1) Full site_gis/ bundle (site_features + site_planimetrics + site_barriers + site_compiled_layers)
  2) mlo_1to1_blueprint.json + gis/ + cached OSM Overpass enrichment (courts, playgrounds, pools,
     fences, walkways, steps, parking lots, parks, railways, water, streetlamps)
  3) Wave-1 global grid origin/bounds + full cached OSM Overpass extraction (mn_wagner, mn_taft)

And writes a master index across all 18 MLOs:
  builds/all_18_mlos_atlas_index.json
"""
import argparse
import concurrent.futures
import json
import math
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
import sys as _sys
_sys.path.insert(0, str(Path(__file__).resolve().parent))
from pillow_imaging import font_paths, read_rgb_bytes, render_sheet, sample_hex as _pil_sample_hex  # noqa: E402
import atlas_quality as aq  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
REFS_DIR = ROOT / "refs" / "mlo_ground_truth"
BUILDS_DIR = ROOT / "builds"
WAVE1_REPORT = REFS_DIR / "wave1_master_qa_report.json"

GRID_N = 8
OVERLAP_M = 4.0
TILE_PX = 960
NYS_WMS_URL = "https://orthos.its.ny.gov/arcgis/rest/services/wms/2024/MapServer/export"
OVERPASS_URLS = (
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass-api.de/api/interpreter",
)

# DejaVu on Linux, else the closest local fonts (Segoe UI / Consolas on Windows) - see pillow_imaging.py
FONT_BOLD, FONT_REG, FONT_MONO = font_paths()

SLOT_META = {
    "bx_rpt": {"borough": "Bronx", "short": "RPT", "title": "Bronx — Morris Heights Waterfront Towers (bx_rpt)", "water_name": "Harlem River"},
    "bx_highbridge": {"borough": "Bronx", "short": "Highbridge", "title": "Bronx — Highbridge West Hillside (bx_highbridge)", "water_name": "Harlem River"},
    "bx_sevside_187": {"borough": "Bronx", "short": "Belmont 187th", "title": "Bronx — Belmont / E 187th St (bx_sevside_187)", "water_name": "Waterfront"},
    "bx_courtlandt": {"borough": "Bronx", "short": "Courtlandt", "title": "Bronx — Melrose / Courtlandt Ave (bx_courtlandt)", "water_name": "Waterfront"},
    "bx_mott_haven": {"borough": "Bronx", "short": "Mott Haven", "title": "Bronx — Mott Haven South Blocks (bx_mott_haven)", "water_name": "Harlem River"},
    "bx_monterey": {"borough": "Bronx", "short": "Monterey 180th", "title": "Bronx — East Tremont / Monterey Ave (bx_monterey)", "water_name": "Waterfront"},
    "mn_sugar_hill": {"borough": "Manhattan", "short": "Sugar Hill", "title": "Manhattan — Harlem / Sugar Hill Bluff (mn_sugar_hill)", "water_name": "Harlem River"},
    "mn_polo_grounds": {"borough": "Manhattan", "short": "Polo Grounds", "title": "Manhattan — Upper Harlem Riverfront (mn_polo_grounds)", "water_name": "Harlem River"},
    "mn_grant": {"borough": "Manhattan", "short": "Manhattanville", "title": "Manhattan — Morningside / West 125th Blocks (mn_grant)", "water_name": "Hudson River"},
    "mn_wagner": {"borough": "Manhattan", "short": "East Harlem N", "title": "Manhattan — East Harlem Waterfront North (mn_wagner)", "water_name": "Harlem / East River"},
    "mn_taft": {"borough": "Manhattan", "short": "East Harlem C", "title": "Manhattan — East Harlem Central Corridor (mn_taft)", "water_name": "East River"},
    "bk_brownsville": {"borough": "Brooklyn", "short": "Brownsville", "title": "Brooklyn — Brownsville Superblocks (bk_brownsville)", "water_name": "Waterfront"},
    "bk_canarsie": {"borough": "Brooklyn", "short": "Canarsie", "title": "Brooklyn — Canarsie Detached Residential (bk_canarsie)", "water_name": "Jamaica Bay"},
    "bk_flatbush": {"borough": "Brooklyn", "short": "Flatbush", "title": "Brooklyn — Flatbush / Church Ave Corridor (bk_flatbush)", "water_name": "Waterfront"},
    "bk_bedstuy_marcy": {"borough": "Brooklyn", "short": "Bed-Stuy", "title": "Brooklyn — Bedford-Stuyvesant / Marcy Ave (bk_bedstuy_marcy)", "water_name": "Waterfront"},
    "bk_east_ny_pink": {"borough": "Brooklyn", "short": "East NY", "title": "Brooklyn — East New York / Linden Blvd (bk_east_ny_pink)", "water_name": "Jamaica Bay"},
    "qn_queensbridge": {"borough": "Queens", "short": "Queensbridge", "title": "Queens — Long Island City Waterfront (qn_queensbridge)", "water_name": "East River"},
    "qn_south_jamaica": {"borough": "Queens", "short": "South Jamaica", "title": "Queens — South Jamaica / 159th St Blocks (qn_south_jamaica)", "water_name": "Waterfront"},
}

CATEGORIES = {
    "court_sport": {"label": "Courts, Hoops & Play Pads", "color": "#22e58a"},
    "surface_color": {"label": "Painted Surfaces & Plazas", "color": "#ff6b6b"},
    "light_pole": {"label": "Light Poles & Streetlamps", "color": "#ffe14d"},
    "fence_gate": {"label": "Fences, Gates & Rail Walls", "color": "#ff9f43"},
    "stair_ramp": {"label": "Stairs, Ramps & Walkways", "color": "#54d6ff"},
    "bench_prop": {"label": "Props, Hydrants & Furniture", "color": "#d580ff"},
    "road_marking": {"label": "Roads, Curbs, Medians & Lots", "color": "#ffd166"},
    "building_structure": {"label": "Buildings & Roofs", "color": "#c8d6e5"},
    "waterfront_pool": {"label": "Waterfront, Pools & River", "color": "#48dbfb"},
    "vegetation_tree": {"label": "Trees, Pits & Park Turf", "color": "#7bed9f"},
}

WALL_MAT_DESC = {
    "WallSurface_Brick_Plain": ("Red/Terracotta Brick", "#8B4E44", "Traditional NYC red-clay brick masonry facade with recessed double-hung windows"),
    "WallSurface_BrownBrick_Plain": ("Dark Brown Ribbed Brick", "#684B46", "Dark-brown brick masonry facade (signature NYC mid/high-rise brick) with dark window bands"),
    "WallSurface_TanBrick_Plain": ("Warm Tan / Buff Brick", "#B59C7E", "Warm buff/tan clay brick facade with stone window sills and cornice trim"),
    "WallSurface_Concrete_Plain": ("Architectural Precast Concrete", "#A9A59D", "Poured/precast architectural concrete facade with recessed glazed openings"),
    "brick_red": ("Red/Terracotta Brick", "#8B4E44", "Traditional NYC red-clay brick masonry facade with recessed double-hung windows"),
    "brick_brown": ("Dark Brown Ribbed Brick", "#684B46", "Dark-brown brick masonry facade with recessed residential windows"),
    "brick_tan": ("Warm Tan / Buff Brick", "#B59C7E", "Warm buff/tan clay brick facade with stone sills and cornice trim"),
    "brownstone": ("Carved Brownstone Masonry", "#6F4E3E", "Classic NYC carved brownstone / limestone townhouse facade with recessed parlor windows"),
    "concrete": ("Architectural Precast Concrete", "#A9A59D", "Poured/precast architectural concrete facade with recessed glazed openings"),
    "stucco": ("Painted Stucco / Siding", "#C2B9AC", "Painted residential stucco or clapboard siding exterior"),
}


def lay(part, color_name, hx, material, profile, roughness=0.80, metallic=0.0):
    return {
        "part": part,
        "color_name": color_name,
        "hex": hx.upper(),
        "material": material,
        "profile": profile,
        "pbr": {"roughness": roughness, "metallic": metallic},
    }


def classify_roof_from_rgb(rgb):
    r, g, b = rgb
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    if r - b > 26 and r > 120 and g < r - 12:
        return ("Terracotta / Brick-Red Roof", "Painted metal or red clay/asphalt shingle roof deck", 0.62, 0.15)
    if lum >= 190:
        return ("Bright Off-White Reflective Roof", "White elastomeric / reflective EPDM flat roof membrane with parapet coping & rooftop HVAC units", 0.70, 0.0)
    if lum >= 145:
        return ("Light-Gray Coated Flat Roof", "Silver-coated / weathered light-gray modified-bitumen flat roof with gravel ballast & mechanical bulkheads", 0.78, 0.0)
    if lum >= 95:
        return ("Medium-Gray Tar & Gravel Roof", "Built-up asphalt tar-and-gravel flat NYC roof with parapet coping & vent stacks", 0.84, 0.0)
    return ("Dark Charcoal Bitumen Roof", "Dark charcoal EPDM / tar flat roof membrane (partially in architectural shadow or black torch-down)", 0.86, 0.0)


def hex_from_rgb(rgb):
    return f"#{int(rgb[0]):02X}{int(rgb[1]):02X}{int(rgb[2]):02X}"


def fetch_wms_image(bbox_wsen, width_px, height_px, out_path: Path):
    if out_path.exists() and out_path.stat().st_size > 12000:
        return False
    w, s, e, n = bbox_wsen
    params = urllib.parse.urlencode(
        {
            "bbox": f"{w:.7f},{s:.7f},{e:.7f},{n:.7f}",
            "bboxSR": "4326",
            "imageSR": "4326",
            "size": f"{width_px},{height_px}",
            "format": "jpg",
            "f": "image",
        }
    )
    url = f"{NYS_WMS_URL}?{params}"
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "nyc-map-qa-atlas/3.0"})
            with urllib.request.urlopen(req, timeout=35) as resp:
                data = resp.read()
            if len(data) < 4000:
                raise RuntimeError(f"Tiny response ({len(data)} bytes)")
            out_path.write_bytes(data)
            return True
        except Exception as exc:
            if attempt == 3:
                raise RuntimeError(f"Failed fetching {out_path.name}: {exc}") from exc
            time.sleep(0.9 * (attempt + 1))
    return False


def fetch_overpass_cached(bbox_wsen, cache_path: Path, include_buildings: bool):
    if cache_path.exists() and cache_path.stat().st_size > 200:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    w, s, e, n = bbox_wsen
    bb = f"{s:.6f},{w:.6f},{n:.6f},{e:.6f}"
    bldg_q = f"way({bb})[building];" if include_buildings else ""
    query = (
        f"[out:json][timeout:25];("
        f"{bldg_q}"
        f"way({bb})[highway];"
        f"way({bb})[railway];"
        f"way({bb})[leisure];"
        f"way({bb})[landuse~'grass|recreation_ground|meadow|village_green'];"
        f"way({bb})[amenity=parking];"
        f"way({bb})[barrier];"
        f"way({bb})[natural=water];"
        f"way({bb})[waterway=riverbank];"
        f"node({bb})[highway~'street_lamp|bus_stop'];"
        f"node({bb})[barrier];"
        f"node({bb})[natural=tree];"
        f"node({bb})[emergency=fire_hydrant];"
        f");out body;>;out skel qt;"
    )
    payload = urllib.parse.urlencode({"data": query}).encode("utf-8")
    last_err = None
    for url in OVERPASS_URLS:
        for attempt in range(2):
            try:
                req = urllib.request.Request(url, data=payload, headers={"User-Agent": "nyc-map-qa-atlas/3.0"})
                with urllib.request.urlopen(req, timeout=28) as resp:
                    raw = resp.read().decode("utf-8")
                obj = json.loads(raw)
                if "elements" in obj:
                    cache_path.write_text(json.dumps(obj), encoding="utf-8")
                    return obj
            except Exception as exc:
                last_err = exc
                time.sleep(0.7)
    print(f"  [WARN] Overpass unavailable ({last_err}); continuing with local GIS only", flush=True)
    return {"elements": []}


def parse_float_safe(v, default=None):
    if v is None:
        return default
    try:
        s = str(v).strip().split()[0].replace("m", "").replace("'", "")
        return float(s)
    except Exception:
        return default


def load_unified_slot_gis(slot_id: str, wave1_slot: dict, atlas_dir: Path):
    """Return (ab, data_dict) normalized across site_gis/, mlo_1to1_blueprint.json, and OSM cache."""
    d = REFS_DIR / slot_id
    sg = d / "site_gis"
    bp_path = d / "mlo_1to1_blueprint.json"
    sf_path = sg / "site_features.json"
    ab_path = sg / "aerial_bounds.json"

    bp = json.loads(bp_path.read_text(encoding="utf-8")) if bp_path.exists() else None
    gg = wave1_slot["report"]["global_grid"]

    if ab_path.exists():
        ab = json.loads(ab_path.read_text(encoding="utf-8"))
    else:
        orig = (bp["origin_wgs84"] if bp and bp.get("origin_wgs84") else gg["slot_origin_wgs84"])
        bnd = (bp["bounds_en"] if bp and bp.get("bounds_en") else gg["bounds_local_en_m"])
        lat0, lon0 = float(orig["lat"]), float(orig["lon"])
        m_per_lat = 111320.0
        m_per_lon = 111320.0 * math.cos(math.radians(lat0))
        min_e, max_e = float(bnd["min_e"]), float(bnd["max_e"])
        min_n, max_n = float(bnd["min_n"]), float(bnd["max_n"])
        ab = {
            "origin_wgs84": {"lat": lat0, "lon": lon0},
            "extent_m": {"min_e": min_e, "max_e": max_e, "min_n": min_n, "max_n": max_n},
            "bbox_wgs84": [
                lon0 + min_e / m_per_lon,
                lat0 + min_n / m_per_lat,
                lon0 + max_e / m_per_lon,
                lat0 + max_n / m_per_lat,
            ],
        }

    lat0 = float(ab["origin_wgs84"]["lat"])
    lon0 = float(ab["origin_wgs84"]["lon"])
    W_ALL, S_ALL, E_ALL, N_ALL = ab["bbox_wgs84"]
    EXT = ab["extent_m"]
    MIN_E, MAX_E = float(EXT["min_e"]), float(EXT["max_e"])
    MIN_N, MAX_N = float(EXT["min_n"]), float(EXT["max_n"])
    SPAN_E = MAX_E - MIN_E
    SPAN_N = MAX_N - MIN_N

    def ll_to_nu(lat, lon):
        e_m = MIN_E + ((lon - W_ALL) / (E_ALL - W_ALL)) * SPAN_E
        n_m = MIN_N + ((lat - S_ALL) / (N_ALL - S_ALL)) * SPAN_N
        return [round(e_m, 2), round(n_m, 2)]

    data = {
        "buildings": [],
        "roads": [],
        "railways": [],
        "parks_and_rec": [],
        "water_polys": [],
        "water_tris": [],
        "trees": [],
        "medians": [],
        "parking_lots": [],
        "public_plazas": [],
        "curb_ramps": [],
        "bike_lanes": [],
        "muni_meters": [],
        "bus_stops": [],
        "lamps": [],
        "tree_pits": [],
        "hydrants": [],
        "node_barriers": [],
        "way_barriers": [],
        "pois": [],
        "playgrounds": [],
        "pitches": [],
        "pools": [],
    }

    if sf_path.exists():
        sf = json.loads(sf_path.read_text(encoding="utf-8"))
        sp = json.loads((sg / "site_planimetrics.json").read_text(encoding="utf-8")) if (sg / "site_planimetrics.json").exists() else {}
        sb = json.loads((sg / "site_barriers.json").read_text(encoding="utf-8")) if (sg / "site_barriers.json").exists() else {}
        po = json.loads((sg / "site_pois.json").read_text(encoding="utf-8")) if (sg / "site_pois.json").exists() else {}
        sc = json.loads((sg / "site_compiled_layers.json").read_text(encoding="utf-8")) if (sg / "site_compiled_layers.json").exists() else {}
        furn = sp.get("sidewalk_furniture", {})
        data["buildings"] = sf.get("buildings", [])
        data["roads"] = sf.get("roads", [])
        data["railways"] = sf.get("railways", [])
        data["parks_and_rec"] = sf.get("parks_and_rec", [])
        data["water_tris"] = sf.get("water_tris_nu", [])
        data["trees"] = sf.get("trees", [])
        data["medians"] = sp.get("medians", [])
        data["parking_lots"] = sp.get("parking_lots", [])
        data["public_plazas"] = sp.get("public_plazas", [])
        data["curb_ramps"] = sp.get("curb_ramps", [])
        data["bike_lanes"] = sp.get("bike_lanes", [])
        data["muni_meters"] = sp.get("muni_meters", [])
        data["bus_stops"] = sp.get("bus_stops", [])
        data["lamps"] = furn.get("lamps", [])
        data["tree_pits"] = furn.get("tree_pits", [])
        data["hydrants"] = furn.get("hydrants", [])
        data["node_barriers"] = sb.get("node_barriers", [])
        data["way_barriers"] = sb.get("way_barriers", [])
        data["pois"] = po.get("pois", [])
        data["playgrounds"] = sc.get("playgrounds", [])
        data["pitches"] = sc.get("pitches", [])
        data["pools"] = sc.get("pools", [])
        return ab, data

    # Source 2: mlo_1to1_blueprint.json (11 slots)
    if bp:
        for b in (bp.get("buildings", []) + bp.get("skyline_buildings", [])):
            ring = b.get("outer") or b.get("ring") or []
            if len(ring) < 3:
                continue
            data["buildings"].append(
                {
                    "ring": ring,
                    "height_m": float(b.get("height_m") or 12.0),
                    "floors": int(b.get("floors") or max(1, round(float(b.get("height_m") or 12.0) / 3.2))),
                    "wall_material": b.get("material") or "WallSurface_BrownBrick_Plain",
                    "in_slot": bool(b.get("in_core")),
                    "is_commercial_ground": bool(b.get("has_storefront")),
                    "has_stoop": bool(b.get("has_stoop")),
                    "bin": b.get("bin") or b.get("id") or "",
                    "address": b.get("address") or "",
                }
            )
        for rd in bp.get("roads", []):
            pts = rd.get("pts") or []
            if len(pts) >= 2:
                data["roads"].append(
                    {
                        "name": " ".join(str(rd.get("name") or "").split()).title(),
                        "highway": rd.get("kind") or "residential",
                        "width_m": float(rd.get("width_m") or 9.0),
                        "lanes": int(rd.get("lanes") or 2),
                        "oneway": False,
                        "bridge": False,
                        "pts": pts,
                    }
                )
        for tr in bp.get("trees", []):
            if isinstance(tr, dict) and "x" in tr and "y" in tr:
                data["tree_pits"].append({"xy": [float(tr["x"]), float(tr["y"])]})
            elif isinstance(tr, (list, tuple)) and len(tr) >= 2:
                data["trees"].append([float(tr[0]), float(tr[1])])
        for hy in bp.get("hydrants", []):
            if isinstance(hy, (list, tuple)) and len(hy) >= 2:
                data["hydrants"].append([float(hy[0]), float(hy[1])])

    # Source 3: Enrich via cached OSM Overpass (and load buildings/roads/etc. for mn_wagner & mn_taft)
    need_buildings = len(data["buildings"]) == 0
    osm = fetch_overpass_cached(ab["bbox_wgs84"], atlas_dir / "osm_cache.json", include_buildings=need_buildings)
    nodes = {}
    for el in osm.get("elements", []):
        if el.get("type") == "node":
            nodes[el["id"]] = (el["lat"], el["lon"], el.get("tags") or {})

    existing_road_names = {str(r.get("name") or "").lower() for r in data["roads"] if r.get("name")}
    for el in osm.get("elements", []):
        etype = el.get("type")
        tags = el.get("tags") or {}
        if etype == "node":
            xy = ll_to_nu(el["lat"], el["lon"])
            if tags.get("highway") == "street_lamp":
                data["lamps"].append({"xy": xy})
            elif tags.get("highway") == "bus_stop":
                data["bus_stops"].append({"xy": xy})
            elif tags.get("emergency") == "fire_hydrant" and not bp:
                data["hydrants"].append(xy)
            elif tags.get("natural") == "tree" and not bp:
                data["trees"].append(xy)
            elif "barrier" in tags:
                data["node_barriers"].append({"xy_nu": xy, "barrier": tags["barrier"], "height_m": parse_float_safe(tags.get("height"), 2.0), "width_m": 3.0})
        elif etype == "way":
            nds = el.get("nodes") or []
            pts = [ll_to_nu(nodes[nid][0], nodes[nid][1]) for nid in nds if nid in nodes]
            if len(pts) < 2:
                continue
            is_closed = len(pts) >= 4 and nds[0] == nds[-1]
            if need_buildings and "building" in tags and len(pts) >= 3:
                h_m = parse_float_safe(tags.get("height"))
                lv = parse_float_safe(tags.get("building:levels"))
                if h_m is None:
                    h_m = (lv * 3.2) if lv else 16.0
                fl = int(round(lv)) if lv else max(1, int(round(h_m / 3.2)))
                data["buildings"].append(
                    {
                        "ring": pts,
                        "height_m": h_m,
                        "floors": fl,
                        "wall_material": "WallSurface_Brick_Plain" if fl <= 7 else "WallSurface_BrownBrick_Plain",
                        "in_slot": True,
                        "is_commercial_ground": tags.get("building") in ("commercial", "retail"),
                        "has_stoop": False,
                        "bin": str(el.get("id", "")),
                    }
                )
            elif "highway" in tags:
                hw = tags["highway"]
                rname = tags.get("name") or ""
                if hw == "pedestrian" and is_closed:
                    data["public_plazas"].append({"ring": pts})
                elif hw in ("footway", "path", "steps", "cycleway") or (not bp) or (rname and rname.lower() not in existing_road_names):
                    data["roads"].append(
                        {
                            "name": rname or f"Unnamed {hw.replace('_', ' ').title()}",
                            "highway": hw,
                            "width_m": parse_float_safe(tags.get("width"), 3.0 if hw in ("footway", "path", "steps") else 10.0),
                            "lanes": int(parse_float_safe(tags.get("lanes"), 2)),
                            "oneway": tags.get("oneway") == "yes",
                            "bridge": tags.get("bridge") == "yes",
                            "pts": pts,
                        }
                    )
            elif "railway" in tags and tags["railway"] in ("rail", "subway", "light_rail"):
                data["railways"].append(
                    {
                        "railway": tags["railway"],
                        "name": tags.get("name", ""),
                        "bridge": tags.get("bridge") == "yes",
                        "layer": int(parse_float_safe(tags.get("layer"), 0)),
                        "pts": pts,
                    }
                )
            elif tags.get("leisure") == "pitch" and len(pts) >= 3:
                data["pitches"].append({"obb_corners": pts, "sport": tags.get("sport", "basketball")})
            elif tags.get("leisure") == "playground" and len(pts) >= 3:
                area, (cx, cy) = poly_area_and_centroid(pts)
                data["playgrounds"].append({"center_nu": [cx, cy], "area_m2": area, "material": "EPDM Safety Rubber"})
            elif tags.get("leisure") == "swimming_pool" and len(pts) >= 3:
                data["pools"].append({"ring": pts})
            elif (tags.get("leisure") in ("park", "garden") or tags.get("landuse") in ("grass", "recreation_ground", "meadow", "village_green")) and len(pts) >= 3:
                data["parks_and_rec"].append({"ring": pts, "kind": tags.get("leisure") or tags.get("landuse"), "name": tags.get("name") or ""})
            elif tags.get("amenity") == "parking" and len(pts) >= 3:
                data["parking_lots"].append({"ring": pts})
            elif "barrier" in tags:
                data["way_barriers"].append({"pts": pts, "barrier": tags["barrier"], "height_m": parse_float_safe(tags.get("height"), 1.85)})
            elif (tags.get("natural") == "water" or tags.get("waterway") == "riverbank") and len(pts) >= 3:
                data["water_polys"].append(pts)

    return ab, data


class RawRgbImage:
    """Fast in-memory RGB pixel reader loaded via a single ImageMagick call."""

    def __init__(self, img_path: Path, w: int, h: int):
        self.w = w
        self.h = h
        self.buf = read_rgb_bytes(img_path)
        if len(self.buf) < w * h * 3:
            raise RuntimeError(f"Short RGB buffer for {img_path.name}: {len(self.buf)}")

    def sample_patch(self, x: float, y: float, radius: int = 2, prefer_bright: bool = False):
        cx = max(0, min(self.w - 1, int(round(x))))
        cy = max(0, min(self.h - 1, int(round(y))))
        pixels = []
        for yy in range(max(0, cy - radius), min(self.h, cy + radius + 1)):
            row_off = yy * self.w * 3
            for xx in range(max(0, cx - radius), min(self.w, cx + radius + 1)):
                idx = row_off + xx * 3
                r, g, b = self.buf[idx], self.buf[idx + 1], self.buf[idx + 2]
                pixels.append((0.299 * r + 0.587 * g + 0.114 * b, r, g, b))
        if not pixels:
            return "#808080", [128, 128, 128]
        if prefer_bright:
            pixels.sort(key=lambda t: t[0])
            pick = pixels[int(len(pixels) * 0.72)]
            rgb = [pick[1], pick[2], pick[3]]
        else:
            n = len(pixels)
            rgb = [
                int(round(sum(p[1] for p in pixels) / n)),
                int(round(sum(p[2] for p in pixels) / n)),
                int(round(sum(p[3] for p in pixels) / n)),
            ]
        return hex_from_rgb(rgb), rgb

    def sample_poly_sunlit(self, poly_px):
        if not poly_px:
            return "#808080", [128, 128, 128]
        xs = [p[0] for p in poly_px]
        ys = [p[1] for p in poly_px]
        x0 = max(0, int(min(xs)))
        x1 = min(self.w - 1, int(max(xs)))
        y0 = max(0, int(min(ys)))
        y1 = min(self.h - 1, int(max(ys)))
        step = max(3, min(10, max(x1 - x0, y1 - y0) // 10))
        samples = []
        for yy in range(y0, y1 + 1, step):
            row_off = yy * self.w * 3
            for xx in range(x0, x1 + 1, step):
                if point_in_poly(xx, yy, poly_px):
                    idx = row_off + xx * 3
                    r, g, b = self.buf[idx], self.buf[idx + 1], self.buf[idx + 2]
                    lum = 0.299 * r + 0.587 * g + 0.114 * b
                    samples.append((lum, r, g, b))
        if not samples:
            cx = sum(xs) / len(xs)
            cy = sum(ys) / len(ys)
            return self.sample_patch(cx, cy, radius=3, prefer_bright=True)
        samples.sort(key=lambda t: t[0])
        lo = int(len(samples) * 0.62)
        hi = max(lo + 1, int(len(samples) * 0.85))
        sub = samples[lo:hi]
        rgb = [
            int(round(sum(p[1] for p in sub) / len(sub))),
            int(round(sum(p[2] for p in sub) / len(sub))),
            int(round(sum(p[3] for p in sub) / len(sub))),
        ]
        return hex_from_rgb(rgb), rgb

    def sample_polyline_asphalt(self, line_px):
        samples = []
        for i in range(len(line_px) - 1):
            x0, y0 = line_px[i]
            x1, y1 = line_px[i + 1]
            for k in range(5):
                t = k / 4.0
                cx = max(0, min(self.w - 1, int(round(x0 + t * (x1 - x0)))))
                cy = max(0, min(self.h - 1, int(round(y0 + t * (y1 - y0)))))
                idx = (cy * self.w + cx) * 3
                r, g, b = self.buf[idx], self.buf[idx + 1], self.buf[idx + 2]
                lum = 0.299 * r + 0.587 * g + 0.114 * b
                samples.append((lum, r, g, b))
        if not samples:
            return "#6E6D6E", [110, 109, 110]
        samples.sort(key=lambda t: t[0])
        lo = int(len(samples) * 0.30)
        hi = max(lo + 1, int(len(samples) * 0.52))
        sub = samples[lo:hi]
        rgb = [
            int(round(sum(p[1] for p in sub) / len(sub))),
            int(round(sum(p[2] for p in sub) / len(sub))),
            int(round(sum(p[3] for p in sub) / len(sub))),
        ]
        return hex_from_rgb(rgb), rgb


def point_in_poly(x, y, poly):
    inside = False
    n = len(poly)
    j = n - 1
    for i in range(n):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / ((yj - yi) or 1e-9) + xi):
            inside = not inside
        j = i
    return inside


def poly_area_and_centroid(pts):
    if len(pts) < 3:
        if not pts:
            return 0.0, (0.0, 0.0)
        return 0.0, (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
    a = cx = cy = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        cross = x0 * y1 - x1 * y0
        a += cross
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
    a *= 0.5
    if abs(a) < 1e-6:
        return 0.0, (sum(p[0] for p in pts) / n, sum(p[1] for p in pts) / n)
    return abs(a), (cx / (6.0 * a), cy / (6.0 * a))


def clip_poly_to_rect(poly, xmin, ymin, xmax, ymax):
    def clip_edge(pts, inside_fn, intersect_fn):
        if not pts:
            return []
        out = []
        s = pts[-1]
        for e in pts:
            if inside_fn(e):
                if not inside_fn(s):
                    out.append(intersect_fn(s, e))
                out.append(e)
            elif inside_fn(s):
                out.append(intersect_fn(s, e))
            s = e
        return out

    def inter_x(a, b, xval):
        dx = b[0] - a[0]
        t = 0.0 if abs(dx) < 1e-9 else (xval - a[0]) / dx
        return (xval, a[1] + t * (b[1] - a[1]))

    def inter_y(a, b, yval):
        dy = b[1] - a[1]
        t = 0.0 if abs(dy) < 1e-9 else (yval - a[1]) / dy
        return (a[0] + t * (b[0] - a[0]), yval)

    pts = [(p[0], p[1]) for p in poly]
    pts = clip_edge(pts, lambda p: p[0] >= xmin, lambda a, b: inter_x(a, b, xmin))
    pts = clip_edge(pts, lambda p: p[0] <= xmax, lambda a, b: inter_x(a, b, xmax))
    pts = clip_edge(pts, lambda p: p[1] >= ymin, lambda a, b: inter_y(a, b, ymin))
    pts = clip_edge(pts, lambda p: p[1] <= ymax, lambda a, b: inter_y(a, b, ymax))
    return pts


def clip_segment_to_rect(p0, p1, xmin, ymin, xmax, ymax):
    x0, y0 = p0
    x1, y1 = p1
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - xmin), (dx, xmax - x0), (-dy, y0 - ymin), (dy, ymax - y0)):
        if abs(p) < 1e-9:
            if q < 0:
                return None
        else:
            r = q / p
            if p < 0:
                if r > t1:
                    return None
                if r > t0:
                    t0 = r
            else:
                if r < t0:
                    return None
                if r < t1:
                    t1 = r
    return (x0 + t0 * dx, y0 + t0 * dy), (x0 + t1 * dx, y0 + t1 * dy)


def clip_polyline_to_rect(pts, xmin, ymin, xmax, ymax):
    chains = []
    cur = []
    for i in range(len(pts) - 1):
        seg = clip_segment_to_rect(pts[i], pts[i + 1], xmin, ymin, xmax, ymax)
        if seg is None:
            if len(cur) >= 2:
                chains.append(cur)
            cur = []
        else:
            a, b = seg
            if not cur:
                cur = [a, b]
            else:
                if math.hypot(cur[-1][0] - a[0], cur[-1][1] - a[1]) < 1e-3:
                    cur.append(b)
                else:
                    if len(cur) >= 2:
                        chains.append(cur)
                    cur = [a, b]
    if len(cur) >= 2:
        chains.append(cur)
    return chains


def polyline_midpoint(pts):
    if not pts:
        return (0.0, 0.0)
    if len(pts) == 1:
        return pts[0]
    segs = [math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1]) for i in range(len(pts) - 1)]
    total = sum(segs)
    if total < 1e-6:
        return pts[0]
    half = total * 0.5
    acc = 0.0
    for i, sl in enumerate(segs):
        if acc + sl >= half:
            t = (half - acc) / (sl or 1e-9)
            return (
                pts[i][0] + t * (pts[i + 1][0] - pts[i][0]),
                pts[i][1] + t * (pts[i + 1][1] - pts[i][1]),
            )
        acc += sl
    return pts[-1]


def esc_mvg(s: str) -> str:
    return (
        str(s)
        .replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace('"', '\\"')
        .replace("%", "%%")
        .replace("\n", " ")
    )


def place_labels_collision_free(items, w_img=TILE_PX, h_img=TILE_PX):
    occupied = []
    for it in items:
        x, y = it["xy"]
        swatches = []
        for ly in it.get("layers", [])[:2]:
            if ly["hex"] not in swatches:
                swatches.append(ly["hex"])
        if not swatches:
            swatches = [it["sampled_hex"]]
        pw = 44 if len(swatches) == 1 else 55
        ph = 18

        candidates = [
            (x + 7, y - 16),
            (x - pw - 7, y - 16),
            (x + 7, y + 4),
            (x - pw - 7, y + 4),
            (x - pw // 2, y - 24),
            (x - pw // 2, y + 8),
            (x + 14, y - 28),
            (x - pw - 14, y - 28),
            (x + 14, y + 14),
            (x - pw - 14, y + 14),
        ]
        best = None
        best_score = 1e9
        for cx, cy in candidates:
            bx = max(4, min(w_img - pw - 4, int(round(cx))))
            by = max(4, min(h_img - ph - 4, int(round(cy))))
            overlap = 0.0
            for ox0, oy0, ox1, oy1 in occupied:
                ix = max(0, min(bx + pw + 2, ox1) - max(bx - 2, ox0))
                iy = max(0, min(by + ph + 2, oy1) - max(by - 2, oy0))
                overlap += ix * iy
            dist = math.hypot((bx + pw * 0.5) - x, (by + ph * 0.5) - y)
            score = overlap * 100.0 + dist * 0.15
            if score < best_score:
                best_score = score
                best = (bx, by)
                if overlap == 0:
                    break
        bx, by = best
        occupied.append((bx, by, bx + pw, by + ph))
        it["pill_box"] = [bx, by, pw, ph]


def bake_tile_sheet(tile_data: dict, raw_jpg: Path, out_img: Path):
    w_img, h_img = TILE_PX, TILE_PX
    panel_w = 620
    header_h = 62
    total_w = w_img + panel_w
    total_h = h_img + header_h

    base_cmds = [
        f"fill '#0B1116' rectangle 0,0 {total_w},{total_h}",
        f"fill '#111B23' rectangle 0,0 {total_w},{header_h}",
        f"stroke '#273947' stroke-width 1.5 line 0,{header_h} {total_w},{header_h}",
        f"stroke none font '{FONT_BOLD}' font-size 16.5 fill '#F0F6FA' text 16,27 '{esc_mvg(tile_data['title'])}'",
        f"font '{FONT_REG}' font-size 11.2 fill '#7BE6C0' text 16,48 '{esc_mvg(tile_data['subtitle'])}'",
        f"fill '#111A21' rectangle {w_img},{header_h} {total_w},{total_h}",
        f"stroke '#273947' stroke-width 1.5 line {w_img},{header_h} {w_img},{total_h}",
        f"stroke none font '{FONT_BOLD}' font-size 11.5 fill '#F2B14B' text {w_img + 12},{header_h + 20} 'ID'",
        f"text {w_img + 48},{header_h + 20} 'SWATCH'",
        f"text {w_img + 140},{header_h + 20} 'BLENDER (E,N)'",
        f"text {w_img + 244},{header_h + 20} 'LABELED FEATURE & OUTER -> INNER MATERIAL'",
        f"stroke '#243542' stroke-width 1 line {w_img + 8},{header_h + 27} {total_w - 8},{header_h + 27}",
    ]

    over_cmds = []
    cm = int(round((OVERLAP_M / tile_data["span_m"]) * w_img))
    over_cmds.append(
        f"fill none stroke '#38E0A844' stroke-width 1.2 rectangle {cm},{header_h + cm} {w_img - cm},{header_h + h_img - cm}"
    )

    for it in tile_data["items"]:
        col = it["cat_color"]
        if it.get("poly") and len(it["poly"]) >= 3:
            pts = " ".join(f"{p[0]},{p[1] + header_h}" for p in it["poly"])
            over_cmds.append(f"fill '{col}1E' stroke '{col}' stroke-width 2.0 polygon {pts}")
        if it.get("line") and len(it["line"]) >= 2:
            pts = " ".join(f"{p[0]},{p[1] + header_h}" for p in it["line"])
            over_cmds.append(f"fill none stroke '{col}' stroke-width 2.6 polyline {pts}")
        if it.get("points"):
            for p in it["points"]:
                over_cmds.append(
                    f"fill '{col}' stroke '#000000' stroke-width 1.0 circle {p[0]},{p[1] + header_h} {p[0] + 3.2},{p[1] + header_h}"
                )

    for it in tile_data["items"]:
        x, y = it["xy"]
        ym = y + header_h
        col = it["cat_color"]
        bx, by_raw, pw, ph = it["pill_box"]
        by = by_raw + header_h
        swatches = []
        for ly in it.get("layers", [])[:2]:
            if ly["hex"] not in swatches:
                swatches.append(ly["hex"])
        if not swatches:
            swatches = [it["sampled_hex"]]

        if math.hypot((bx + pw * 0.5) - x, (by + ph * 0.5) - ym) > pw * 0.65:
            over_cmds.append(f"stroke '{col}BB' stroke-width 1.1 line {x},{ym} {bx + pw * 0.5:.1f},{by + ph * 0.5:.1f}")
        over_cmds.append(f"fill '{col}' stroke '#000000' stroke-width 1.4 circle {x},{ym} {x + 4},{ym}")
        over_cmds.append(
            f"fill '#080E12E8' stroke '{col}' stroke-width 1.3 roundrectangle {bx},{by} {bx + pw},{by + ph} 3,3"
        )
        sx = bx + 3.5
        for sh in swatches:
            over_cmds.append(f"fill '{sh}' stroke '#FFFFFF' stroke-width 0.7 rectangle {sx},{by + 3.5} {sx + 9},{by + 14.5}")
            sx += 10.5
        over_cmds.append(
            f"stroke none font '{FONT_MONO}' font-size 10 fill '#FFFFFF' text {sx + 2},{by + 13} '{esc_mvg(it['id'])}'"
        )

    px0 = w_img + 12
    items = tile_data["items"]
    n_items = len(items)
    avail_h = h_img - 36
    row_h = min(22.0, avail_h / max(1, n_items))
    y_cur = header_h + 31

    for idx, it in enumerate(items):
        if y_cur + row_h > total_h - 4:
            break
        if idx % 2 == 1:
            over_cmds.append(
                f"stroke none fill '#15212A' rectangle {w_img + 4},{y_cur:.1f} {total_w - 4},{y_cur + row_h:.1f}"
            )
        cy = y_cur + row_h * 0.72
        col = it["cat_color"]
        over_cmds.append(
            f"stroke none font '{FONT_MONO}' font-size 9.5 fill '{col}' text {px0},{cy:.1f} '{esc_mvg(it['id'])}'"
        )
        sw_list = []
        for ly in it.get("layers", [])[:2]:
            if ly["hex"] not in sw_list:
                sw_list.append(ly["hex"])
        if not sw_list:
            sw_list = [it["sampled_hex"]]
        sx = px0 + 36
        for sh in sw_list:
            over_cmds.append(
                f"fill '{sh}' stroke '#FFFFFF' stroke-width 0.7 rectangle {sx},{y_cur + 3:.1f} {sx + 10},{y_cur + row_h - 3:.1f}"
            )
            sx += 12
        over_cmds.append(
            f"stroke none font '{FONT_MONO}' font-size 8.6 fill '#CFECE1' text {px0 + 64},{cy:.1f} '{sw_list[0]}'"
        )
        bxy = it["blender_xy_m"]
        b_txt = f"{bxy[0]:+6.1f},{bxy[1]:+6.1f}m"
        over_cmds.append(
            f"font '{FONT_MONO}' font-size 8.6 fill '#9AB4C3' text {px0 + 128},{cy:.1f} '{b_txt}'"
        )
        nm = it["name"]
        if len(nm) > 54:
            nm = nm[:51] + "..."
        over_cmds.append(
            f"font '{FONT_REG}' font-size 9.0 fill '#EAF2F6' text {px0 + 232},{cy:.1f} '{esc_mvg(nm)}'"
        )
        y_cur += row_h

    base_mvg = out_img.with_suffix(".base.mvg")
    over_mvg = out_img.with_suffix(".over.mvg")
    base_mvg.write_text("\n".join(base_cmds), encoding="utf-8")
    over_mvg.write_text("\n".join(over_cmds), encoding="utf-8")

    render_sheet(out_img, (total_w, total_h), "#0B1116",
                 [("draw_file", base_mvg), ("image", raw_jpg, 0, header_h, (w_img, w_img)), ("draw_file", over_mvg)], quality=92)
    base_mvg.unlink(missing_ok=True)
    over_mvg.unlink(missing_ok=True)


def build_slot_atlas(slot_id: str, wave1_slot: dict, force: bool = False):
    t0 = time.time()
    meta = SLOT_META[slot_id]
    qa_dir = BUILDS_DIR / slot_id / "qa_refs"
    atlas_dir = qa_dir / "atlas"
    raw_dir = atlas_dir / "raw"
    tiles_dir = atlas_dir / "tiles"
    raw_dir.mkdir(parents=True, exist_ok=True)
    tiles_dir.mkdir(parents=True, exist_ok=True)

    zip_path = atlas_dir / f"{slot_id}_full_slice_gemini_pack.zip"
    merged_path = atlas_dir / f"{slot_id}_full_slice_complete.json"
    idx_path = atlas_dir / f"{slot_id}_full_atlas_index.json"

    if not force and zip_path.exists() and merged_path.exists() and idx_path.exists() and zip_path.stat().st_size > 1_000_000:
        idx_data = json.loads(idx_path.read_text(encoding="utf-8"))
        print(f"[SKIP] {slot_id:18s} already built ({idx_data.get('tile_count')} tiles, {idx_data.get('total_labeled_features')} features, {zip_path.stat().st_size / 1e6:.1f} MB zip)", flush=True)
        return idx_data

    ab, data = load_unified_slot_gis(slot_id, wave1_slot, atlas_dir)
    W_ALL, S_ALL, E_ALL, N_ALL = ab["bbox_wgs84"]
    EXT = ab["extent_m"]
    MIN_E, MAX_E = float(EXT["min_e"]), float(EXT["max_e"])
    MIN_N, MAX_N = float(EXT["min_n"]), float(EXT["max_n"])
    SPAN_E = MAX_E - MIN_E
    SPAN_N = MAX_N - MIN_N
    SPAN_INT = int(round(SPAN_E))

    def nu_to_gps(e_m, n_m):
        lon = W_ALL + ((e_m - MIN_E) / SPAN_E) * (E_ALL - W_ALL)
        lat = S_ALL + ((n_m - MIN_N) / SPAN_N) * (N_ALL - S_ALL)
        return [round(lat, 6), round(lon, 6)]

    overview_rel = f"atlas/atlas_overview_{SPAN_INT}m_2024.jpg"
    overview_jpg = qa_dir / overview_rel
    cell_e = SPAN_E / GRID_N
    cell_n = SPAN_N / GRID_N

    tile_specs = []
    for r in range(GRID_N):
        core_n_max = MAX_N - r * cell_n
        core_n_min = core_n_max - cell_n
        n_min = max(MIN_N, core_n_min - OVERLAP_M)
        n_max = min(MAX_N, core_n_max + OVERLAP_M)
        for c in range(GRID_N):
            core_e_min = MIN_E + c * cell_e
            core_e_max = core_e_min + cell_e
            e_min = max(MIN_E, core_e_min - OVERLAP_M)
            e_max = min(MAX_E, core_e_max + OVERLAP_M)

            span = max(e_max - e_min, n_max - n_min)
            ec = 0.5 * (e_min + e_max)
            nc = 0.5 * (n_min + n_max)
            e_min, e_max = ec - span * 0.5, ec + span * 0.5
            n_min, n_max = nc - span * 0.5, nc + span * 0.5

            s_lat, w_lon = nu_to_gps(e_min, n_min)
            n_lat, e_lon = nu_to_gps(e_max, n_max)
            tid = f"R{r + 1}C{c + 1}"
            tile_specs.append(
                {
                    "tile_id": tid,
                    "row": r + 1,
                    "col": c + 1,
                    "nu_bounds": [round(e_min, 2), round(n_min, 2), round(e_max, 2), round(n_max, 2)],
                    "core_nu_bounds": [round(core_e_min, 2), round(core_n_min, 2), round(core_e_max, 2), round(core_n_max, 2)],
                    "span_m": round(span, 2),
                    "raw_px": aq.native_raw_px(span, TILE_PX),
                    "bbox_wsen": [w_lon, s_lat, e_lon, n_lat],
                    "raw_jpg": raw_dir / f"tile_r{r + 1}_c{c + 1}.jpg",
                    "labeled_jpg": tiles_dir / f"tile_r{r + 1}_c{c + 1}_labeled.jpg",
                    "json_path": tiles_dir / f"tile_r{r + 1}_c{c + 1}_blueprint.json",
                }
            )

    # 1. Parallel download 1 overview + 64 zoomed 6-inch tiles
    dl_jobs = [(ab["bbox_wgs84"], 1600, 1600, overview_jpg)] + [
        (ts["bbox_wsen"], ts["raw_px"], ts["raw_px"], ts["raw_jpg"]) for ts in tile_specs
    ]
    fetched = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
        futs = [ex.submit(fetch_wms_image, *job) for job in dl_jobs]
        for f in concurrent.futures.as_completed(futs):
            if f.result():
                fetched += 1
    t_dl = time.time() - t0

    buildings = data["buildings"]
    roads = data["roads"]
    railways = data["railways"]
    parks_rec = data["parks_and_rec"]
    water_tris = data["water_tris"]
    water_polys = data["water_polys"]
    trees = data["trees"]
    medians = data["medians"]
    parking_lots = data["parking_lots"]
    public_plazas = data["public_plazas"]
    curb_ramps = data["curb_ramps"]
    bike_lanes = data["bike_lanes"]
    muni_meters = data["muni_meters"]
    bus_stops = data["bus_stops"]
    lamps = data["lamps"]
    tree_pits = data["tree_pits"]
    hydrants = data["hydrants"]
    node_barriers = data["node_barriers"]
    way_barriers = data["way_barriers"]
    pois = data["pois"]
    playgrounds = data["playgrounds"]
    pitches = data["pitches"]
    pools = data["pools"]
    road_names = aq.NamedRoadIndex(roads, parks_rec)
    catalog = aq.load_building_catalog(
        atlas_dir / f"{slot_id}_building_colors.json",
        REFS_DIR / slot_id / "site_gis" / f"{slot_id}_building_colors.json",
    )
    full_rings = {}
    for b in buildings:
        if len(b.get("ring") or []) >= 3:
            full_rings[f"bin:{b['bin']}" if b.get("bin") else f"id:{b.get('id')}"] = b["ring"]

    def build_tile(ts):
        e_min, n_min, e_max, n_max = ts["nu_bounds"]
        span_e = e_max - e_min
        span_n = n_max - n_min
        img = aq.ShadowAwareImage(ts["raw_jpg"], TILE_PX, TILE_PX)
        seen_seq = [0]

        def nu_to_px(em, nm):
            x = ((em - e_min) / span_e) * TILE_PX
            y = ((n_max - nm) / span_n) * TILE_PX
            return [round(max(0.0, min(float(TILE_PX), x)), 1), round(max(0.0, min(float(TILE_PX), y)), 1)]

        def in_box(em, nm, pad=0.0):
            return (e_min - pad) <= em <= (e_max + pad) and (n_min - pad) <= nm <= (n_max + pad)

        items = []
        counters = {}

        def next_id(prefix):
            counters[prefix] = counters.get(prefix, 0) + 1
            return f"{prefix}{counters[prefix]}"

        def add_item(prefix, cat, name, em, nm, surface_kind, color_desc, material, layers, poly_nu=None, line_nu=None, points_nu=None, sample_hex_override=None, src_key=None, extra=None):
            px, py = nu_to_px(em, nm)
            fresh_sample = img.sample_seq != seen_seq[0]
            if sample_hex_override:
                hx = sample_hex_override.upper()
                rgb = [int(hx[1:3], 16), int(hx[3:5], 16), int(hx[5:7], 16)]
            elif poly_nu and len(poly_nu) >= 3:
                poly_px = [nu_to_px(p[0], p[1]) for p in poly_nu]
                hx, rgb = img.sample_poly_sunlit(poly_px)
            else:
                hx, rgb = img.sample_patch(px, py, radius=2, prefer_bright=False)
            cat_info = CATEGORIES[cat]
            obj = {
                "id": next_id(prefix),
                "cat": cat,
                "cat_label": cat_info["label"],
                "cat_color": cat_info["color"],
                "name": name,
                "surface_kind": surface_kind,
                "xy": [int(round(px)), int(round(py))],
                "sampled_hex": hx,
                "sampled_rgb": rgb,
                "color_desc": color_desc,
                "material": material,
                "layers": layers,
                "gps_latlon": nu_to_gps(em, nm),
                "blender_xy_m": [round(em, 2), round(nm, 2)],
            }
            if fresh_sample or img.sample_seq != seen_seq[0]:
                obj["sample_quality"] = dict(img.last_meta)
            seen_seq[0] = img.sample_seq
            if src_key:
                obj["src_key"] = src_key
            if extra:
                obj.update(extra)
            if poly_nu and len(poly_nu) >= 3:
                obj["poly"] = [[int(round(p[0])), int(round(p[1]))] for p in (nu_to_px(q[0], q[1]) for q in poly_nu)]
                obj["blender_poly_m"] = [[round(q[0], 2), round(q[1], 2)] for q in poly_nu]
            if line_nu and len(line_nu) >= 2:
                obj["line"] = [[int(round(p[0])), int(round(p[1]))] for p in (nu_to_px(q[0], q[1]) for q in line_nu)]
                obj["blender_line_m"] = [[round(q[0], 2), round(q[1], 2)] for q in line_nu]
            if points_nu:
                obj["points"] = [[int(round(p[0])), int(round(p[1]))] for p in (nu_to_px(q[0], q[1]) for q in points_nu)]
                obj["blender_points_m"] = [[round(q[0], 2), round(q[1], 2)] for q in points_nu]
            items.append(obj)
            return obj

        # 1) Pools, Playgrounds & Sport Courts
        for p in pools:
            ring = p.get("ring") or []
            clipped = clip_poly_to_rect(ring, e_min, n_min, e_max, n_max)
            area, (cx, cy) = poly_area_and_centroid(clipped)
            if area < 15.0:
                continue
            poly_px = [nu_to_px(q[0], q[1]) for q in clipped]
            hx, _ = img.sample_poly_sunlit(poly_px)
            add_item(
                "W",
                "waterfront_pool",
                "Swimming / Wading Pool Basin — Painted Concrete Basin + Deck",
                cx,
                cy,
                "Recessed Painted Concrete Aquatic Basin",
                f"Sampled pool basin color {hx} framed by non-slip concrete pool deck.",
                f"Recessed concrete basin ({hx}, chlorinated pool paint) surrounded by textured concrete deck.",
                [
                    lay("1. Outer Pool Deck", "Light Gray / Pale Blue Concrete", "#C8CFD4", "Non-slip painted/broom-finished concrete pool apron", "Deck datum +0.00m", 0.78, 0.0),
                    lay("2. Inner Pool Basin", "Pool Basin Surface", hx, "Chlorinated epoxy pool concrete (white drained off-season / cyan water in summer)", "Recessed -1.0m to -2.2m", 0.45, 0.0),
                ],
                poly_nu=clipped,
                sample_hex_override=hx,
            )

        for pg in playgrounds:
            em, nm = pg.get("center_nu", [9999, 9999])
            if not in_box(em, nm, pad=-2.0):
                continue
            px, py = nu_to_px(em, nm)
            hx, _ = img.sample_patch(px, py, radius=4, prefer_bright=True)
            is_red = "Red" in str(pg.get("material", ""))
            col_lbl = "Burgundy / Terracotta Safety Rubber" if is_red else "Colored Playground Safety Surface"
            add_item(
                "C",
                "court_sport",
                f"Playground Safety Pad ({pg.get('area_m2', 0):.0f} m²) — Poured EPDM Rubber + Concrete Curb",
                em,
                nm,
                "Inset Poured-in-Place EPDM Safety Rubber Pad",
                f"Sampled rubber surface {hx} inset inside low concrete border curb on surrounding courtyard/park pavement.",
                f"Flush poured EPDM cushioned rubber ({hx}, roughness 0.90) framed by +10cm concrete edging + powder-coated steel play climbers.",
                [
                    lay("1. Outer Border Curb", "Light-Gray Precast Concrete", "#AEA79E", "Low flush/rounded concrete curb framing play pad", "Raised +0.10m edge", 0.84, 0.0),
                    lay("2. Inner Play Surface", col_lbl, hx, "Porous poured-in-place EPDM safety rubber granules (NOT flat asphalt paint)", "Flush (+0.00m) cushioned pad", 0.90, 0.0),
                ],
                sample_hex_override=hx,
            )

        for pt in pitches:
            ring = pt.get("obb_corners") or pt.get("ring") or []
            if len(ring) < 3:
                continue
            clipped = clip_poly_to_rect(ring, e_min, n_min, e_max, n_max)
            area, (cx, cy) = poly_area_and_centroid(clipped)
            if area < 18.0:
                continue
            poly_px = [nu_to_px(q[0], q[1]) for q in clipped]
            hx, _ = img.sample_poly_sunlit(poly_px)
            sport_raw = str(pt.get("sport") or "Sport Court").replace("_", " ").title()
            add_item(
                "C",
                "court_sport",
                f"Outdoor {sport_raw} Court — Flush Acrylic Paint on Asphalt + White Lines",
                cx,
                cy,
                "Flush Acrylic Sport Court Coating on Flat Asphalt",
                f"Flat painted {sport_raw.lower()} court ({hx}) with crisp white court markings and chain-link perimeter fence.",
                f"Flat asphalt court slab (+0.00m) coated in acrylic sport paint ({hx}, roughness 0.74) + 5cm white acrylic lines.",
                [
                    lay("1. Court Surface (Flat)", "Painted Sport Court", hx, "Matte acrylic sport resurfacer rolled onto flat asphalt", "Flush (+0.00m)", 0.74, 0.0),
                    lay("2. Painted Lines", "Crisp Chalk White", "#E6E4DF", "5cm white painted court sidelines & boundary stripes", "Flush (+0.001m)", 0.68, 0.0),
                ],
                poly_nu=clipped,
                sample_hex_override=hx,
            )

        # 2) Buildings (up to 10 largest footprints >= 18 m2 inside tile)
        b_cands = []
        for b in buildings:
            ring = b.get("ring") or []
            if len(ring) < 3:
                continue
            clipped = clip_poly_to_rect(ring, e_min, n_min, e_max, n_max)
            area, (cx, cy) = poly_area_and_centroid(clipped)
            if area < 18.0:
                continue
            b_cands.append((area, b, clipped, cx, cy))
        b_cands.sort(key=lambda t: -t[0])
        for area, b, clipped, cx, cy in b_cands[:10]:
            poly_px = [nu_to_px(p[0], p[1]) for p in clipped]
            roof_hx, roof_rgb = img.sample_poly_sunlit(poly_px)
            roof_col_name, roof_mat, roof_rough, roof_met = classify_roof_from_rgb(roof_rgb)
            w_key = b.get("wall_material", "WallSurface_BrownBrick_Plain")
            w_col_name, w_hx, w_desc = WALL_MAT_DESC.get(w_key, WALL_MAT_DESC["WallSurface_BrownBrick_Plain"])
            h_m = float(b.get("height_m") or 12.0)
            fl = int(b.get("floors") or max(1, round(h_m / 3.2)))
            in_slot = bool(b.get("in_slot"))
            is_comm = bool(b.get("is_commercial_ground"))
            stoop = bool(b.get("has_stoop"))
            b_tag = (
                f"{meta['short']} Complex Building"
                if in_slot
                else ("Mixed-Use Storefront Building" if is_comm else f"{fl}-Story Residential/Civic Building")
            )
            b_key = f"bin:{b['bin']}" if b.get("bin") else f"id:{b.get('id')}"
            cat_row = catalog.get(str(b.get("bin") or "")) if b.get("bin") else None
            if cat_row is not None:
                name = aq.building_label(cat_row.get("address") or "", fl, h_m, cat_row.get("bldg_class") or "",
                                         str(b.get("bin") or ""), cat_row.get("year_built") or None)
                name = f"{name} — {roof_col_name} + {w_col_name}"
            elif not in_slot and b.get("bin"):
                name = aq.building_label("", fl, h_m, b.get("bldgclass") or "", str(b["bin"]), b.get("yearbuilt") or None)
                name = f"{name} — {roof_col_name} + {w_col_name}"
            else:
                name = f"{b_tag} ({fl}F, {h_m:.0f}m) — {roof_col_name} + {w_col_name}"
            layers = [
                lay("1. Roof Deck (Top)", roof_col_name, roof_hx, roof_mat, f"Flat roof elevation +{h_m:.1f}m ({fl} stories) with concrete/stone parapet", roof_rough, roof_met),
                lay("2. Exterior Facade Walls", w_col_name, w_hx, w_desc, f"Vertical facade +0.0m to +{h_m:.1f}m (BIN {b.get('bin') or 'n/a'})", 0.85, 0.0),
            ]
            if is_comm:
                layers.append(lay("3. Ground-Floor Base", "Dark Metal & Glazed Storefront", "#383D42", "Commercial ground-floor glazed storefronts, signage band & security roll-down shutters", "Street level +0.0m to +4.2m", 0.35, 0.40))
            elif stoop:
                layers.append(lay("3. Street Entry Stoop", "Concrete / Stone Steps", "#B5ACA2", "Raised NYC residential concrete/stone entry stoop + iron handrails", "Raised +0.9m above concrete sidewalk", 0.84, 0.0))
            add_item(
                "B",
                "building_structure",
                name,
                cx,
                cy,
                f"{fl}-Story Building (+{h_m:.1f}m) · {roof_col_name} over {w_col_name}",
                f"Sunlit sampled roof {roof_hx} ({roof_col_name}) over {w_col_name} facade ({fl} floors, {h_m:.1f}m tall, {area:.0f} m² visible in tile).",
                f"Extrude footprint to +{h_m:.1f}m; cap with {roof_mat} ({roof_hx}); wrap walls in {w_col_name} ({w_hx}); add roof parapet + HVAC units.",
                layers,
                poly_nu=clipped,
                sample_hex_override=roof_hx,
                src_key=b_key,
                extra={"bin": str(b.get("bin") or ""), "height_m": round(h_m, 2), "floors": fl},
            )
            if cat_row is not None:
                aq.relabel_building_item(items[-1], cat_row)

        # 3) Named Roads (top 5 longest segments per tile)
        roads_by_name = {}
        for rd in roads:
            pts = rd.get("pts") or []
            if len(pts) < 2:
                continue
            chains = clip_polyline_to_rect(pts, e_min, n_min, e_max, n_max)
            if not chains:
                continue
            hw = rd.get("highway", "residential")
            rname = rd.get("name")
            if not rname:
                kind = hw.replace("_", " ").title()
                mx0, my0 = polyline_midpoint(max(chains, key=len))
                rname = road_names.label(mx0, my0, kind) or f"{meta['short']} {kind}"
            key = (rname, hw)
            longest = max(chains, key=lambda ch: sum(math.hypot(ch[i + 1][0] - ch[i][0], ch[i + 1][1] - ch[i][1]) for i in range(len(ch) - 1)))
            seg_len = sum(math.hypot(longest[i + 1][0] - longest[i][0], longest[i + 1][1] - longest[i][1]) for i in range(len(longest) - 1))
            if seg_len < 6.0:
                continue
            if key not in roads_by_name or seg_len > roads_by_name[key][0]:
                roads_by_name[key] = (seg_len, rd, longest)

        for (rname, hw), (seg_len, rd, chain) in sorted(roads_by_name.items(), key=lambda kv: -kv[1][0])[:5]:
            mx, my = polyline_midpoint(chain)
            chain_px = [nu_to_px(q[0], q[1]) for q in chain]
            hx, _ = img.sample_polyline_asphalt(chain_px)
            w_m = float(rd.get("width_m") or 9.0)
            lanes = int(rd.get("lanes") or (3 if hw == "motorway" else 2))
            is_foot = hw in ("footway", "path", "steps", "cycleway")
            if is_foot:
                cat = "stair_ramp"
                pfx = "T"
                if hw == "steps":
                    sk = "Stepped Concrete Public Staircase + Steel Handrails"
                    nm_str = f"{rname} — Concrete Public Step Street + Metal Handrails"
                    layers = [
                        lay("1. Concrete Stair Treads", "Weathered Light Concrete", hx, "Stepped poured concrete flights with cast-in-place cheek walls", "Stepped urban grade transition", 0.84, 0.0),
                        lay("2. Handrails", "Dark Painted Steel", "#2D3136", "Tubular steel center & side handrails mounted in concrete", "Height +0.95m above treads", 0.42, 0.72),
                    ]
                elif hw == "cycleway":
                    sk = "Dedicated Paved Greenway / Bike Path"
                    nm_str = f"{rname} — Paved Asphalt Greenway / Bike Path"
                    layers = [
                        lay("1. Path Surface", "Smooth Charcoal Asphalt", hx, "Fine-aggregate asphalt multi-use greenway path", "Flat (+0.00m)", 0.80, 0.0),
                        lay("2. Centerline / Edge", "White / Yellow Paint", "#E4DFD2", "Painted 10cm lane divider stripe & concrete/grass edge", "Flush (+0.001m)", 0.72, 0.0),
                    ]
                else:
                    sk = "Poured Concrete / Asphalt Courtyard & Park Footpath"
                    nm_str = f"{rname} — Pedestrian Walkway"
                    layers = [lay("1. Walkway Slab", "Poured Concrete / Asphalt", hx, "Broom-finished concrete or smooth asphalt pedestrian path", "Flush (+0.00m)", 0.82, 0.0)]
            else:
                cat = "road_marking"
                pfx = "R"
                br_txt = " (Elevated Bridge Deck)" if rd.get("bridge") else ""
                if hw in ("motorway", "motorway_link", "trunk"):
                    sk = f"Multi-Lane Asphalt Expressway ({lanes}L, {w_m:.0f}m){br_txt} + Dashed White Lanes"
                    nm_str = f"{rname}{br_txt} — {lanes}-Lane Asphalt Highway"
                    layers = [
                        lay("1. Highway Roadbed", "Medium-Gray Highway Asphalt", hx, f"Heavy-duty expressway asphalt ({w_m:.1f}m wide, {lanes} lanes)", "Roadway datum (+0.00m)", 0.80, 0.0),
                        lay("2. Lane & Shoulder Markings", "White Dashes + Yellow Edge", "#E5DFC8", "15cm dashed white lane lines + solid yellow left shoulder line + solid white right edge line", "Flush (+0.001m) thermoplastic paint", 0.72, 0.0),
                        lay("3. Guardrail / Parapet Edge", "Concrete Barrier / Galvanized Rail", "#B8B3AA", "Concrete Jersey barrier or galvanized W-beam highway guardrail", "Raised +0.85m–1.0m", 0.75, 0.25),
                    ]
                else:
                    ow = "One-Way " if rd.get("oneway") else "Two-Way "
                    sk = f"{ow}NYC Asphalt Street ({w_m:.0f}m){br_txt} + +15cm Concrete Curbs & Sidewalks"
                    nm_str = f"{rname}{br_txt} — {ow}Asphalt Roadway + Raised Curbs"
                    layers = [
                        lay("1. Roadway Asphalt", "Weathered Charcoal Asphalt", hx, f"NYC urban asphalt street ({w_m:.1f}m curb-to-curb) with subtle wear & utility patches", "Roadway datum (+0.00m)", 0.85, 0.0),
                        lay("2. Road Markings", "Yellow Centerline / White Crosswalks", "#E0C987", "Flat thermoplastic double-yellow centerline (or white parking/crosswalk bars at intersections)", "Flush (+0.001m) flat paint", 0.74, 0.0),
                        lay("3. Street Curbs & Sidewalks", "Light-Gray Scored Concrete", "#C6BFB4", "Raised +15cm steel-faced NYC concrete curb stepping up to 5ft-grid scored concrete sidewalks", "Raised +0.15m flanking both edges", 0.82, 0.0),
                    ]
            add_item(pfx, cat, nm_str, mx, my, sk, f"Sampled roadway surface {hx} ({rname}, {hw}, width {w_m:.1f}m).", sk, layers, line_nu=chain, sample_hex_override=hx)

        # 4) Medians, Parking Lots & Public Plazas
        med_added = 0
        for med in medians:
            if med_added >= 3:
                break
            ring = med.get("ring") or []
            clipped = clip_poly_to_rect(ring, e_min, n_min, e_max, n_max)
            area, (cx, cy) = poly_area_and_centroid(clipped)
            if area < 4.0:
                continue
            poly_px = [nu_to_px(q[0], q[1]) for q in clipped]
            hx, _ = img.sample_poly_sunlit(poly_px)
            kind = med.get("kind", "raised_island")
            med_len = float(med.get("length_m") or 0.0)
            if kind == "jersey_barrier" and med_len >= 18.0:
                nm_str = "Expressway Concrete Jersey Median Barrier + Yellow Shoulder Lines"
                sk = "Raised +1.0m Sloped Precast Concrete Highway Median Barrier"
                layers = [
                    lay("1. Outer Shoulder Stripes", "Solid Safety Yellow", "#DFC276", "Flat 15cm solid yellow thermoplastic highway shoulder stripes flanking both sides of median", "Flush (+0.001m) on asphalt", 0.72, 0.0),
                    lay("2. Center Concrete Barrier", "Weathered Gray Precast Concrete", hx, "Sloped New Jersey profile precast concrete divider wall (60cm base -> 20cm top)", "Raised +1.00m above highway asphalt", 0.85, 0.0),
                ]
            elif kind == "flush_crosshatch":
                nm_str = "Flush Painted Traffic Median Island (Yellow/White Crosshatched Asphalt)"
                sk = "Flush (+0.00m) Thermoplastic Painted Crosshatch Median (NO raised curb)"
                layers = [
                    lay("1. Roadway Base", "Charcoal Asphalt", hx, "Flat weathered asphalt roadway surface", "Flush (+0.00m)", 0.85, 0.0),
                    lay("2. Painted Crosshatching", "Safety Yellow / White Stripes", "#E0C479", "Double outer yellow/white border stripes + 45-deg diagonal painted hash bars (NO curb)", "Flush (+0.001m) flat paint", 0.72, 0.0),
                ]
            else:
                nm_str = "Raised Concrete Traffic Median Island (+15cm Curb + Concrete/Planted Core)"
                sk = "Raised +15cm Poured Concrete Median Island"
                layers = [
                    lay("1. Outer Curb Rim", "Light-Gray / Yellow-Painted Concrete", "#C8C1B5", "Raised +15cm vertical concrete curb framing median perimeter", "Raised +0.15m above asphalt", 0.82, 0.0),
                    lay("2. Inner Median Surface", "Concrete / Cobble / Mulch Core", hx, "Poured concrete, Belgian block, or planted median interior", "Level with curb top (+0.15m)", 0.84, 0.0),
                ]
            add_item("R", "road_marking", nm_str, cx, cy, sk, f"Sampled median surface {hx} ({kind.replace('_', ' ')}).", sk, layers, poly_nu=clipped, sample_hex_override=hx)
            med_added += 1

        lot_added = 0
        for pl in parking_lots:
            if lot_added >= 2:
                break
            ring = pl.get("ring") or []
            clipped = clip_poly_to_rect(ring, e_min, n_min, e_max, n_max)
            area, (cx, cy) = poly_area_and_centroid(clipped)
            if area < 35.0:
                continue
            poly_px = [nu_to_px(q[0], q[1]) for q in clipped]
            hx, _ = img.sample_poly_sunlit(poly_px)
            add_item(
                "R",
                "road_marking",
                f"Off-Street Paved Parking Lot ({area:.0f} m²) — Asphalt + White Stall Lines",
                cx,
                cy,
                "Flat Paved Asphalt Parking Lot + Painted White Stalls",
                f"Sampled lot pavement {hx} with painted white stall dividers and perimeter curb/wheel stops.",
                f"Weathered asphalt ({hx}, roughness 0.85) + 10cm white thermoplastic stall lines + precast concrete wheel stops.",
                [
                    lay("1. Lot Pavement", "Weathered Asphalt / Concrete", hx, "Paved off-street parking surface with tire wear", "Flat (+0.00m)", 0.85, 0.0),
                    lay("2. Stall Lines & Stops", "White Paint + Concrete Stops", "#E3E0D9", "10cm white painted parking bay dividers + 15cm precast concrete wheel stops", "Flush paint + 15cm wheel stops", 0.78, 0.0),
                ],
                poly_nu=clipped,
                sample_hex_override=hx,
            )
            lot_added += 1

        for pz in public_plazas[:2]:
            ring = pz.get("ring") or []
            clipped = clip_poly_to_rect(ring, e_min, n_min, e_max, n_max)
            area, (cx, cy) = poly_area_and_centroid(clipped)
            if area < 25.0:
                continue
            poly_px = [nu_to_px(q[0], q[1]) for q in clipped]
            hx, _ = img.sample_poly_sunlit(poly_px)
            add_item(
                "S",
                "surface_color",
                f"Public Pedestrian Plaza Deck ({area:.0f} m²) — Scored Concrete / Paver Hardscape",
                cx,
                cy,
                "Raised (+15cm) Architectural Pedestrian Plaza Paving",
                f"Sampled hardscape plaza tone {hx} paved in modular concrete/paver slabs.",
                f"Scored architectural concrete / modular brick pavers ({hx}, roughness 0.82) at pedestrian plaza grade.",
                [lay("1. Plaza Paving", "Architectural Concrete / Pavers", hx, "Scored concrete slabs or interlocking plaza pavers", "Raised +0.15m pedestrian grade", 0.82, 0.0)],
                poly_nu=clipped,
                sample_hex_override=hx,
            )

        # 5) Railways (Elevated Subway / Commuter Rail — slot-aware & clean-IP)
        rail_chains = []
        rail_is_elev = False
        rail_is_sub = False
        for rw in railways:
            pts = rw.get("pts") or []
            for ch in clip_polyline_to_rect(pts, e_min, n_min, e_max, n_max):
                rail_chains.append(ch)
                if rw.get("bridge") or int(rw.get("layer") or 0) > 0:
                    rail_is_elev = True
                if rw.get("railway") == "subway":
                    rail_is_sub = True
        if rail_chains:
            longest_rw = max(rail_chains, key=lambda ch: sum(math.hypot(ch[i + 1][0] - ch[i][0], ch[i + 1][1] - ch[i][1]) for i in range(len(ch) - 1)))
            mx, my = polyline_midpoint(longest_rw)
            px, py = nu_to_px(mx, my)
            hx, _ = img.sample_patch(px, py, radius=3, prefer_bright=False)
            if rail_is_elev or rail_is_sub:
                r_title = f"Elevated Transit Rail Viaduct ({len(rail_chains)} Track Segments) — Steel Girder Deck & Tracks"
                r_kind = "Elevated Riveted Steel Transit Viaduct (+6m–9m) + Timber Ties & Steel Rails"
                r_layers = [
                    lay("1. Steel Viaduct Deck", "Weathered Slate-Gray / Olive Painted Steel", hx, "Riveted structural steel I-beam viaduct girders, cross-bracing & column bents", "Elevated +6.5m above avenue", 0.52, 0.70),
                    lay("2. Ties & Steel Rails", "Dark Creosote Timber + Steel Rails", "#4F4643", "Open-deck creosote timber ties + standard-gauge steel rails + third rail & catwalk", "Track deck +7.0m", 0.45, 0.72),
                ]
            else:
                r_title = f"Surface Rail Corridor ({len(rail_chains)} Track Segments) — Crushed Ballast & Steel Rails"
                r_kind = "At-Grade / Cut Crushed Stone Railbed + Timber Ties + Steel Rails"
                r_layers = [
                    lay("1. Trackbed Ballast", "Weathered Brown-Gray Crushed Stone", hx, "Coarse angular granite/traprock rail ballast", "Trackbed grade", 0.92, 0.0),
                    lay("2. Ties & Steel Rails", "Dark Creosote Timber + Rusted Steel", "#4F4643", "Timber sleepers + twin rolled steel I-rails + covered third rail", "Raised +0.25m above ballast", 0.45, 0.72),
                ]
            add_item("F", "fence_gate", r_title, mx, my, r_kind, f"Sampled rail corridor tone {hx} ({len(rail_chains)} track segments).", r_kind, r_layers, line_nu=longest_rw, sample_hex_override=hx)

        # 6) Bike Lanes & ADA Curb Ramps
        bike_chains = []
        for bl in bike_lanes:
            for ch in clip_polyline_to_rect(bl.get("pts") or [], e_min, n_min, e_max, n_max):
                bike_chains.append((bl.get("facility_class", "I"), ch))
        if bike_chains:
            fcls, ch = max(bike_chains, key=lambda t: len(t[1]))
            mx, my = polyline_midpoint(ch)
            px, py = nu_to_px(mx, my)
            hx, _ = img.sample_patch(px, py, radius=2)
            add_item(
                "R",
                "road_marking",
                f"Dedicated Class {fcls} Bike Lane — Painted Buffer & White/Green Lane Markings",
                mx,
                my,
                f"Class {fcls} Cycle Lane (Flush Painted Asphalt + Buffer)",
                f"Sampled lane surface {hx} with painted white bike-lane boundary stripes / buffer delineators.",
                f"Smooth asphalt cycle lane ({hx}) edged with 15cm white thermoplastic stripes + optional green epoxy paint / plastic flex-posts.",
                [
                    lay("1. Cycle Lane Base", "Asphalt / Green Painted Surface", hx, "Dedicated 2.2m bicycle travel lane", "Flush (+0.00m)", 0.78, 0.0),
                    lay("2. Buffer Stripes & Stencils", "Crisp White Thermoplastic", "#E7E5DE", "Painted 15cm lane border stripes + bicycle stencil arrows", "Flush (+0.001m)", 0.72, 0.0),
                ],
                line_nu=ch,
                sample_hex_override=hx,
            )

        cr_in = [cr.get("center_nu") for cr in curb_ramps if cr.get("center_nu") and in_box(cr["center_nu"][0], cr["center_nu"][1], pad=-1.5)]
        if len(cr_in) > 3:
            mid_cr = cr_in[len(cr_in) // 2]
            px, py = nu_to_px(mid_cr[0], mid_cr[1])
            hx, _ = img.sample_patch(px, py, radius=2)
            add_item(
                "T",
                "stair_ramp",
                f"Cluster of {len(cr_in)} ADA Pedestrian Curb-Cut Ramps + Tactile Warning Pads",
                mid_cr[0],
                mid_cr[1],
                "Sloped Concrete Curb Ramps (+15cm -> +0.00m) + Tactile Pads",
                f"{len(cr_in)} concrete intersection curb-cut ramps (exact points saved in blender_points_m; local concrete {hx}).",
                "Sloped broom-finished concrete ramps (1.4m wide) + safety-yellow/red truncated-dome tactile warning pads at gutters.",
                [
                    lay("1. Sloped Concrete Ramp", "Light-Gray Concrete", hx, "Poured concrete curb-cut ramps sloping flush to crosswalk asphalt", "Sloped +0.15m down to +0.00m", 0.82, 0.0),
                    lay("2. Tactile Warning Strip", "Safety Yellow / Brick Red", "#DEC26E", "60cm textured truncated-dome ADA detectable warning mat at street edge", "Flush inset (+0.005m)", 0.74, 0.0),
                ],
                points_nu=cr_in,
                sample_hex_override=hx,
            )
        else:
            for em, nm in cr_in:
                px, py = nu_to_px(em, nm)
                hx, _ = img.sample_patch(px, py, radius=2)
                add_item(
                    "T",
                    "stair_ramp",
                    "ADA Pedestrian Curb-Cut Ramp + Tactile Detectable Warning Pad",
                    em,
                    nm,
                    "Sloped Concrete Curb Ramp (+15cm -> +0.00m) + Tactile Pad",
                    f"Sampled concrete ramp {hx} dropping +15cm sidewalk flush to crosswalk asphalt with yellow/red truncated-dome tactile warning mat.",
                    "Sloped broom-finished concrete ramp (1.4m wide) + safety-yellow/red bumpy tactile warning pad at gutter.",
                    [
                        lay("1. Sloped Concrete Ramp", "Light-Gray Concrete", hx, "Poured concrete curb-cut ramp sloping flush to street gutter", "Sloped +0.15m down to +0.00m", 0.82, 0.0),
                        lay("2. Tactile Warning Strip", "Safety Yellow / Brick Red", "#DEC26E", "60cm textured truncated-dome ADA detectable warning mat at street edge", "Flush inset (+0.005m)", 0.74, 0.0),
                    ],
                    sample_hex_override=hx,
                )

        # 7) Streetlamps
        lamps_in = [lp.get("xy") for lp in lamps if lp.get("xy") and in_box(lp["xy"][0], lp["xy"][1], pad=-1.5)]
        for em, nm in lamps_in[:6]:
            px, py = nu_to_px(em, nm)
            hx, _ = img.sample_patch(px, py, radius=2)
            add_item(
                "L",
                "light_pole",
                "NYC Sidewalk Cobra-Head Streetlight Pole (~9m)",
                em,
                nm,
                "Vertical Galvanized/Painted Steel Streetlamp Mounted Behind Curb",
                f"Standard NYC sidewalk davit/cobra-head streetlamp positioned ~0.6m behind street curb (local ground tone {hx}).",
                "Tapered 9m galvanized/dark-brown steel pole + curved outreach arm + LED cobra-head luminaire mounted at +0.15m sidewalk grade.",
                [
                    lay("1. Pole Shaft & Base", "Galvanized / Dark Bronze Steel", "#6F747A", "Octagonal/round tapered steel streetlamp mast + cast anchor base", "Vertical +9.0m mounted at sidewalk curb edge", 0.36, 0.78),
                    lay("2. Luminaire Head", "Aluminum Housing + Warm-White LED", "#DCD8CE", "Curved outreach davit arm with flat LED cobra-head fixture facing roadway", "Top at +9.0m", 0.35, 0.65),
                ],
                sample_hex_override=hx,
            )

        # 8) Barriers
        for nb in node_barriers[:3]:
            em, nm = nb.get("xy_nu", [9999, 9999])
            if not in_box(em, nm, pad=-1.5):
                continue
            btype = str(nb.get("barrier", "gate")).replace("_", " ").title()
            hm = float(nb.get("height_m") or 2.1)
            add_item(
                "F",
                "fence_gate",
                f"Perimeter Security {btype} ({hm:.1f}m High)",
                em,
                nm,
                f"Metal Security {btype} + Anchored Gate Posts",
                f"Steel access {btype.lower()} ({nb.get('width_m', 3.0):.1f}m wide x {hm:.1f}m high).",
                f"Dark powder-coated tubular steel {btype.lower()} anchored to concrete curb footings.",
                [lay("1. Gate Frame & Posts", "Dark Powder-Coated Steel", "#3B4046", f"Tubular steel {btype.lower()} panels + latch posts", f"Height +{hm:.1f}m", 0.42, 0.75)],
            )

        wb_added = 0
        for wb in way_barriers:
            if wb_added >= 3:
                break
            chains = clip_polyline_to_rect(wb.get("pts") or [], e_min, n_min, e_max, n_max)
            if not chains:
                continue
            ch = max(chains, key=len)
            mx, my = polyline_midpoint(ch)
            btype = str(wb.get("barrier", "fence")).replace("_", " ").title()
            hm = float(wb.get("height_m") or 1.85)
            add_item(
                "F",
                "fence_gate",
                f"Perimeter {btype} Line ({hm:.1f}m High)",
                mx,
                my,
                f"Linear {btype} (+{hm:.1f}m) Along Property / Park Edge",
                f"Continuous {btype.lower()} barrier ({hm:.1f}m tall) separating parcels/roadway.",
                f"Galvanized chain-link or black steel picket {btype.lower()} on low concrete curb.",
                [lay("1. Barrier Structure", "Galvanized / Dark Steel", "#7F8387", f"{btype} panels & posts every 3m", f"Height +{hm:.1f}m", 0.45, 0.70)],
                line_nu=ch,
            )
            wb_added += 1

        # 9) Hydrants, Bus Stops, Muni Meters, POIs
        hy_added = 0
        for hy in hydrants:
            if hy_added >= 3:
                break
            em, nm = hy[0], hy[1]
            if not in_box(em, nm, pad=-1.5):
                continue
            add_item(
                "M",
                "bench_prop",
                "NYC Cast-Iron Fire Hydrant (Curbside Sidewalk)",
                em,
                nm,
                "Cast-Iron Fire Hydrant Mounted 0.5m Behind Street Curb",
                "Classic NYC matte-black/silver-cap cast-iron fire hydrant with 2.5in & 4.5in brass nozzles.",
                "0.85m tall cast-iron NYC street hydrant bolted into +15cm concrete sidewalk near curb.",
                [
                    lay("1. Hydrant Barrel", "Matte Charcoal / Silver-Top Iron", "#3E4348", "Cast-iron fluted hydrant barrel with top bonnet", "Height +0.85m above sidewalk", 0.48, 0.72),
                    lay("2. Nozzle Caps", "Weathered Brass / Silver", "#B5A888", "Threaded hose nozzle caps", "Mid-barrel", 0.40, 0.80),
                ],
                sample_hex_override="#4B5158",
            )
            hy_added += 1

        for bs in bus_stops[:2]:
            em, nm = bs.get("xy", [9999, 9999])
            if not in_box(em, nm, pad=-1.5):
                continue
            add_item(
                "M",
                "bench_prop",
                "Transit Bus Stop Pad & Curbside Signpost",
                em,
                nm,
                "Concrete Sidewalk Bus Stop Zone + Metal Route Signpost",
                "Dedicated curbside bus stop zone with galvanized route pole, glass/metal shelter pad & no-standing curb.",
                "Concrete sidewalk waiting pad + 3.0m galvanized signpost + glass/steel transit shelter.",
                [lay("1. Bus Stop Zone", "Light Concrete + Metal Shelter", "#C2BCB2", "Scored concrete waiting apron + dark steel transit pole/shelter", "Sidewalk level +0.15m", 0.78, 0.20)],
            )

        mm_in = [m["xy"] for m in muni_meters if m.get("xy") and in_box(m["xy"][0], m["xy"][1], pad=-1.5)]
        if mm_in:
            cx = sum(p[0] for p in mm_in) / len(mm_in)
            cy = sum(p[1] for p in mm_in) / len(mm_in)
            add_item(
                "M",
                "bench_prop",
                f"Curbside Parking Pay Kiosk(s) ({len(mm_in)} Unit{'s' if len(mm_in) > 1 else ''})",
                cx,
                cy,
                "Stainless/Dark-Gray Sidewalk Parking Meter Kiosk",
                f"{len(mm_in)} sidewalk multi-space parking pay station(s) set 0.6m behind street curb.",
                "1.6m dark-gray powder-coated steel parking kiosk bolted to concrete sidewalk.",
                [lay("1. Kiosk Housing", "Dark Slate Steel", "#4A525A", "1.6m vertical parking pay station + solar cap", "Height +1.6m on sidewalk", 0.42, 0.70)],
                points_nu=mm_in if len(mm_in) >= 2 else None,
            )

        poi_added = 0
        for p_item in pois:
            if poi_added >= 3:
                break
            em, nm = p_item.get("xy_nu", [9999, 9999])
            if not in_box(em, nm, pad=-2.0):
                continue
            lbl = p_item.get("clean_ip_label") or str(p_item.get("category", "Civic POI")).replace("_", " ").title()
            add_item(
                "M",
                "bench_prop",
                f"Clean-IP Storefront / Civic Entry — {lbl}",
                em,
                nm,
                "Building Wall-Snapped Entry / Storefront Landmark",
                f"Lore-safe clean-IP point of interest ({lbl}) snapped to building facade.",
                f"Main entrance portal & generic clean-IP neighborhood signage ({lbl}).",
                [lay("1. Entry Facade", "Masonry & Glazed Entry Doors", "#7C756D", f"Recessed entry doors & clean-IP '{lbl}' storefront/plaque", "Street level +0.0m to +3.5m", 0.65, 0.20)],
            )
            poi_added += 1

        # 10) Sidewalk Tree Pits + Park Trees + Park Turf
        tp_in = [tp["xy"] for tp in tree_pits if tp.get("xy") and in_box(tp["xy"][0], tp["xy"][1], pad=-1.5)]
        if tp_in:
            tp_in.sort(key=lambda p: (p[0] + p[1]))
            mid_tp = tp_in[len(tp_in) // 2]
            px, py = nu_to_px(mid_tp[0], mid_tp[1])
            hx, _ = img.sample_patch(px, py, radius=3)
            add_item(
                "V",
                "vegetation_tree",
                f"Row of {len(tp_in)} Sidewalk Tree Pits & Street Trees (Concrete Sidewalk Wells)",
                mid_tp[0],
                mid_tp[1],
                "Inset 1.2m x 1.8m Soil/Granite Tree Wells + Deciduous Street Trees",
                f"{len(tp_in)} NYC sidewalk tree wells inset flush into concrete sidewalk (exact coordinates of all {len(tp_in)} pits saved in blender_points_m).",
                "Granite/concrete-edged 1.2m x 1.8m mulch tree pits with low black iron tree guards + 7–11m London plane/oak street trees.",
                [
                    lay("1. Outer Sidewalk Frame", "Light-Gray Concrete", "#C6BFB4", "Scored NYC concrete sidewalk slabs surrounding tree pit", "Sidewalk level +0.15m", 0.82, 0.0),
                    lay("2. Inner Tree Well & Tree", "Dark Mulch Soil + Deciduous Canopy", hx, "Recessed dark topsoil/mulch bed + 30cm black wrought-iron tree guard + street tree", "Flush pit + 7–11m canopy", 0.90, 0.0),
                ],
                points_nu=tp_in,
                sample_hex_override=hx,
            )

        tr_in = [t for t in trees if in_box(t[0], t[1], pad=-2.0)]
        if tr_in:
            tr_in.sort(key=lambda p: (p[0] + p[1]))
            mid_t = tr_in[len(tr_in) // 2]
            px, py = nu_to_px(mid_t[0], mid_t[1])
            hx, _ = img.sample_patch(px, py, radius=4)
            add_item(
                "V",
                "vegetation_tree",
                f"Courtyard / Park Deciduous Tree Stand ({len(tr_in)} Mapped Trees — Spring Leaf-Off)",
                mid_t[0],
                mid_t[1],
                "Mature Deciduous Shade Trees Over Courtyard/Park Turf",
                f"Cluster of {len(tr_in)} mapped trees (spring leaf-off olive-brown branch canopy {hx}; lush green canopy in summer).",
                "Multi-branch 10–15m NYC deciduous oak/plane/maple trees rooted in courtyard lawn or park turf.",
                [
                    lay("1. Ground Turf", "Olive-Tan Park Grass / Soil", "#6E6A5E", "Urban courtyard/park turf with spring leaf litter", "Ground grade", 0.92, 0.0),
                    lay("2. Tree Trunks & Canopy", "Bark Brown / Seasonal Foliage", hx, "10–15m mature deciduous trees (exact stems in blender_points_m)", "Height +10m–15m", 0.88, 0.0),
                ],
                points_nu=tr_in,
                sample_hex_override=hx,
            )

        for pk in parks_rec:
            if pk.get("kind") in ("swimming_pool", "pitch", "playground"):
                continue
            ring = pk.get("ring") or []
            if len(ring) < 3:
                continue
            clipped = clip_poly_to_rect(ring, e_min, n_min, e_max, n_max)
            area, (cx, cy) = poly_area_and_centroid(clipped)
            if area < 120.0:
                continue
            if any(it["cat"] == "vegetation_tree" and math.hypot(cx - it["blender_xy_m"][0], cy - it["blender_xy_m"][1]) < 15.0 for it in items):
                continue
            poly_px = [nu_to_px(q[0], q[1]) for q in clipped]
            hx, _ = img.sample_poly_sunlit(poly_px)
            pname = pk.get("name") or str(pk.get("kind", "Park")).replace("_", " ").title()
            add_item(
                "V",
                "vegetation_tree",
                f"{pname} — Urban Park / Courtyard Lawn Surface",
                cx,
                cy,
                "Urban Park Turf, Landscaped Lawn & Shade Canopy",
                f"Sampled spring park ground/canopy tone {hx} across {area:.0f} m² of {pname}.",
                f"Natural terrain grass/leaf-litter ground shader ({hx}, roughness 0.92) + deciduous shade trees.",
                [lay("1. Park Ground & Turf", "Olive-Brown Spring Turf / Lawn", hx, "Natural urban park turf & landscaped courtyard lawn", "Terrain elevation", 0.92, 0.0)],
                poly_nu=clipped if area < (span_e * span_n * 0.75) else None,
                sample_hex_override=hx,
            )

        # 11) Waterfront Tidal Water Channel (from water_tris OR OSM water_polys)
        water_area = 0.0
        w_cx_acc = w_cy_acc = 0.0
        for poly in (water_tris + water_polys):
            clipped = clip_poly_to_rect(poly, e_min, n_min, e_max, n_max)
            a, (tcx, tcy) = poly_area_and_centroid(clipped)
            if a > 5.0:
                water_area += a
                w_cx_acc += tcx * a
                w_cy_acc += tcy * a
        if water_area > 80.0:
            wcx, wcy = w_cx_acc / water_area, w_cy_acc / water_area
            px, py = nu_to_px(wcx, wcy)
            hx, _ = img.sample_patch(px, py, radius=6)
            wname = meta["water_name"]
            add_item(
                "W",
                "waterfront_pool",
                f"{wname} Tidal Water Channel ({water_area:.0f} m² in Tile)",
                wcx,
                wcy,
                "Tidal Urban Waterfront Water Surface + Concrete Bulkhead",
                f"Sampled {wname} water surface {hx}: murky olive-brown / greenish-slate urban tidal waterway.",
                f"Animated water shader ({hx}, roughness 0.14, subtle wind ripples) meeting concrete waterfront bulkhead.",
                [
                    lay("1. Water Surface", "Murky Olive-Slate Tidal Water", hx, "Animated tidal river/bay water shader with low specular chop", "Water datum Z = 0.0m", 0.14, 0.0),
                    lay("2. Shoreline Bulkhead (If Present)", "Weathered Concrete Seawall / Riprap", "#9B968F", "Vertical poured concrete seawall or angular granite riprap boulders along bank", "Bank edge 0.0m to +2.8m", 0.86, 0.0),
                ],
                sample_hex_override=hx,
            )

        # Guarantee zero empty tiles
        if not items:
            cx, cy = 0.5 * (e_min + e_max), 0.5 * (n_min + n_max)
            hx, rgb = img.sample_patch(TILE_PX // 2, TILE_PX // 2, radius=10)
            lum = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
            if lum > 135:
                add_item(
                    "S",
                    "surface_color",
                    f"{meta['short']} Open Paved Yard / Hardscape Surface",
                    cx,
                    cy,
                    "Open Concrete / Asphalt Yard or Courtyard Surface",
                    f"Sampled open hardscape surface tone {hx}.",
                    f"Flat weathered concrete/asphalt surface ({hx}, roughness 0.84).",
                    [lay("1. Open Surface", "Weathered Concrete / Asphalt", hx, "Flat urban hardscape / open lot pavement", "Ground datum +0.00m", 0.84, 0.0)],
                    sample_hex_override=hx,
                )
            else:
                add_item(
                    "V",
                    "vegetation_tree",
                    f"{meta['short']} Open Turf / Waterfront / Ground Surface",
                    cx,
                    cy,
                    "Open Urban Park Turf / Wooded Slope / Open Ground",
                    f"Sampled open ground/canopy tone {hx}.",
                    f"Terrain ground shader ({hx}, roughness 0.90) with local vegetation.",
                    [lay("1. Open Ground", "Olive-Brown Spring Ground / Turf", hx, "Natural urban turf, landscaped courtyard, or open ground", "Local terrain elevation", 0.90, 0.0)],
                    sample_hex_override=hx,
                )

        if len(items) > 34:
            items = items[:34]

        m_per_px = span_e / TILE_PX
        ce0, cn0, ce1, cn1 = ts["core_nu_bounds"]
        cx0, cy0 = nu_to_px(ce0, cn1)
        cx1, cy1 = nu_to_px(ce1, cn0)
        ex_polys = []
        for b in buildings:
            ring = b.get("ring") or []
            if len(ring) >= 3:
                cl = clip_poly_to_rect(ring, e_min - 2, n_min - 2, e_max + 2, n_max + 2)
                if len(cl) >= 3:
                    ex_polys.append([nu_to_px(q[0], q[1]) for q in cl])
        for poly in list(water_tris) + list(water_polys) + [pl.get("ring") or [] for pl in pools]:
            cl = clip_poly_to_rect(poly, e_min - 2, n_min - 2, e_max + 2, n_max + 2)
            if len(cl) >= 3:
                ex_polys.append([nu_to_px(q[0], q[1]) for q in cl])
        ex_lines = []
        for rd in roads:
            if rd.get("highway") in ("footway", "path", "steps", "cycleway"):
                continue
            for ch in clip_polyline_to_rect(rd.get("pts") or [], e_min - 2, n_min - 2, e_max + 2, n_max + 2):
                ex_lines.append(([nu_to_px(q[0], q[1]) for q in ch], float(rd.get("width_m") or 9.0) / m_per_px))
        gcov = aq.classify_ground_cover(img, ex_polys, ex_lines, (cx0, cy0, cx1, cy1), m_per_px)

        def px_to_nu(x, y):
            return (e_min + (x / TILE_PX) * span_e, n_max - (y / TILE_PX) * span_n)

        for gi, comp in enumerate([c for c in gcov["components"] if c["area_m2"] >= aq.GROUND_ITEM_MIN_AREA_M2][:aq.GROUND_ITEMS_PER_TILE]):
            poly_nu = [px_to_nu(x, y) for x, y in comp["poly_px"]]
            area, (gcx, gcy) = poly_area_and_centroid(poly_nu)
            hx = aq._hex(comp["rgb"])
            title, col_name, desc, rough = aq.GROUND_LABELS[comp["class"]]
            add_item(
                "G",
                "surface_color",
                f"Ground Cover: {title} ({comp['area_m2']:.0f} m²)",
                gcx,
                gcy,
                f"Ground cover class '{comp['class']}' from 2 m ortho cells (leaf-off: texture + chroma, not greenness)",
                f"Mean sunlit tone {hx} over {comp['area_m2']:.0f} m² of open {comp['class']} ground in the tile core.",
                desc,
                [lay("1. Ground Cover", col_name, hx, desc, "Ground datum +0.00m", rough, 0.0)],
                poly_nu=poly_nu,
                sample_hex_override=hx,
                src_key=f"ground:{ts['tile_id']}:{gi}",
                extra={"ground_class": comp["class"], "area_m2": comp["area_m2"]},
            )

        place_labels_collision_free(items, TILE_PX, TILE_PX)

        street_names = []
        for it in items:
            if it["cat"] == "road_marking" and "—" in it["name"]:
                sn = it["name"].split("—")[0].strip()
                if sn not in street_names and not sn.startswith(("Off-Street", "Raised", "Flush", "Expressway", "Dedicated", "Unnamed")):
                    street_names.append(sn)
        b_cnt = sum(1 for it in items if it["cat"] == "building_structure")
        l_cnt = sum(1 for it in items if it["cat"] == "light_pole")
        has_water = any(it["cat"] == "waterfront_pool" for it in items)
        has_rail = any("Rail" in it["name"] or "Viaduct" in it["name"] for it in items)
        has_court = any(it["cat"] == "court_sport" for it in items)

        tags = []
        if has_court:
            tags.append("Courts/Play")
        if has_rail:
            tags.append("Rail")
        if street_names:
            tags.append(street_names[0])
        elif has_water:
            tags.append(meta["water_name"])
        elif b_cnt:
            tags.append(f"{b_cnt} Bldgs")
        else:
            tags.append(meta["short"])
        short_label = " · ".join(tags[:2])

        tile_json = {
            "zone_id": f"tile_r{ts['row']}_c{ts['col']}",
            "tile_id": ts["tile_id"],
            "row": ts["row"],
            "col": ts["col"],
            "title": f"Tile {ts['tile_id']} ({short_label}) — 1:1 Zoomed {slot_id} Map Slice",
            "subtitle": (
                f"{meta['short']} Grid {ts['tile_id']} of 8x8  |  Blender E [{e_min:+.1f}..{e_max:+.1f}m], N [{n_min:+.1f}..{n_max:+.1f}m]  |  "
                f"{len(items)} Labeled Features  |  6-in NYS GIS 2024 Public Domain"
            ),
            "short_label": short_label,
            "slot_id": slot_id,
            "schema_version": "2.0-layered-materials",
            "blender_origin_gps": [ab["origin_wgs84"]["lat"], ab["origin_wgs84"]["lon"]],
            "source_image": f"atlas/raw/tile_r{ts['row']}_c{ts['col']}.jpg",
            "annotated_png": f"atlas/tiles/tile_r{ts['row']}_c{ts['col']}_labeled.jpg",
            "captured_date": "2024 Spring Leaf-Off (6-inch NYS GIS Public Domain)",
            "bbox_wsen": ts["bbox_wsen"],
            "nu_bounds_m": ts["nu_bounds"],
            "span_m": ts["span_m"],
            "width": TILE_PX,
            "height": TILE_PX,
            "categories": CATEGORIES,
            "item_count": len(items),
            "stats": {"buildings": b_cnt, "lights": l_cnt, "water": has_water, "rail": has_rail, "courts": has_court},
            "raw_px": ts["raw_px"],
            "raw_m_per_px": round(span_e / ts["raw_px"], 4),
            "shadow_frac": round(img.shadow_frac, 3),
            "ground_cover": {k: v for k, v in gcov.items() if k != "components"} | {
                "components": [{**c, "poly_nu": [[round(v, 2) for v in px_to_nu(x, y)] for x, y in c["poly_px"]]} for c in gcov["components"]]
            },
            "items": items,
        }
        ts["json_path"].write_text(json.dumps(tile_json, indent=2), encoding="utf-8")
        return tile_json, ts["raw_jpg"], ts["labeled_jpg"]

    # 2. Extract + sample + write per-tile JSONs in parallel
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        built_tiles = list(ex.map(build_tile, tile_specs))
    t_ext = time.time() - t0 - t_dl

    # 3. Bake 64 high-res labeled sheets in parallel
    def maybe_bake(tup):
        td, rj, lj = tup
        if not force and lj.exists() and lj.stat().st_size > 20000:
            return
        bake_tile_sheet(td, rj, lj)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(maybe_bake, tup) for tup in built_tiles]
        for f in concurrent.futures.as_completed(futs):
            f.result()
    t_bake = time.time() - t0 - t_dl - t_ext

    # 3b. Cross-tile dedupe -> canonical features (tile JSONs rewritten with uid / duplicate_of)
    tile_docs = [td for td, _, _ in built_tiles]
    features, dedupe_stats = aq.dedupe_atlas_tiles(tile_docs, full_rings)
    for ts, td in zip(tile_specs, tile_docs):
        ts["json_path"].write_text(json.dumps(td, indent=2), encoding="utf-8")

    # 4. Write lightweight Atlas Index JSON
    total_features = sum(td["item_count"] for td, _, _ in built_tiles)
    atlas_index = {
        "atlas_id": f"{slot_id}_full_slice_8x8",
        "slot_id": slot_id,
        "borough": meta["borough"],
        "short_name": meta["short"],
        "title": f"{meta['title']} — 8x8 (64-Tile) 1:1 Zoomed Aerial Blueprint Atlas",
        "grid_rows": GRID_N,
        "grid_cols": GRID_N,
        "tile_count": len(built_tiles),
        "total_labeled_features": total_features,
        "slice_width_m": round(SPAN_E, 2),
        "slice_height_m": round(SPAN_N, 2),
        "tile_span_m": tile_specs[0]["span_m"],
        "tile_overlap_m": OVERLAP_M,
        "tile_px": TILE_PX,
        "origin_wgs84": ab["origin_wgs84"],
        "bbox_wgs84": ab["bbox_wgs84"],
        "overview_image": overview_rel,
        "merged_json": f"atlas/{slot_id}_full_slice_complete.json",
        "gemini_zip": f"atlas/{slot_id}_full_slice_gemini_pack.zip",
        "tiles": [
            {
                "tile_id": td["tile_id"],
                "zone_id": td["zone_id"],
                "row": td["row"],
                "col": td["col"],
                "title": td["title"],
                "short_label": td["short_label"],
                "item_count": td["item_count"],
                "stats": td["stats"],
                "nu_bounds_m": td["nu_bounds_m"],
                "source_image": td["source_image"],
                "annotated_png": td["annotated_png"],
                "blueprint_json": f"atlas/tiles/tile_r{td['row']}_c{td['col']}_blueprint.json",
            }
            for td, _, _ in built_tiles
        ],
    }
    idx_path.write_text(json.dumps(atlas_index, indent=2), encoding="utf-8")

    # 5. Write SINGLE merged self-contained JSON for Gemini
    merged = {
        "export_version": "2.0-gemini-complete-slice",
        "slot_id": slot_id,
        "borough": meta["borough"],
        "short_name": meta["short"],
        "title": atlas_index["title"],
        "coordinate_system": {
            "blender_axes": "X = East (meters), Y = North (meters), Z = Up (meters)",
            "blender_origin_wgs84": ab["origin_wgs84"],
            "slice_bbox_wgs84": ab["bbox_wgs84"],
            "slice_size_m": [round(SPAN_E, 2), round(SPAN_N, 2)],
            "grid": "8x8 (64 zoomed tiles, R1C1 NW -> R8C8 SE, 4m seamless overlap)",
        },
        "imagery_source": "Public Domain 2024 6-inch NYS GIS True Orthoimagery (orthos.its.ny.gov)",
        "counts": {
            "atlas_tiles": len(built_tiles),
            "atlas_labeled_features": total_features,
            "hero_closeups": 0,
            "hero_labeled_features": 0,
        },
        "hero_closeups": [],
        "atlas_tiles": [td for td, _, _ in built_tiles],
        "features": features,
    }
    merged["counts"]["unique_features"] = dedupe_stats["unique_features"]
    merged["quality"] = {"dedupe": dedupe_stats}
    merged["quality"]["audit"] = aq.audit_merged(merged)
    merged_path.write_text(json.dumps(merged, indent=2), encoding="utf-8")

    # 6. Build complete Gemini Pack ZIP
    readme_text = (
        f"# {meta['title']} — 1:1 Blender Semantic Blueprint Pack for Gemini\n\n"
        f"- **Exact Map Slice**: {SPAN_E:.0f}m x {SPAN_N:.0f}m centered at GPS ({ab['origin_wgs84']['lat']}, {ab['origin_wgs84']['lon']})\n"
        f"- **Imagery**: 100% Public Domain 2024 6-inch NYS GIS True Orthoimagery\n"
        f"- **Grid**: 8x8 = 64 zoomed tiles (R1C1 NW -> R8C8 SE) with 4m seamless overlap\n"
        f"- **Total Labeled Features**: {total_features} pixel-sampled Outer->Inner layered features\n\n"
        "## Files Included\n"
        f"1. `{slot_id}_full_slice_complete.json` — ONE self-contained JSON with all 64 tiles, every Blender (East, North) meter coordinate, GPS, pixel-sampled Hex/RGB, surface_kind, and Outer->Inner / Bottom->Top material + PBR layers.\n"
        f"2. `{slot_id}_full_atlas_index.json` — Lightweight 64-tile table of contents.\n"
        f"3. `{overview_jpg.name}` — 1600x1600 full-slice 6-inch aerial overview.\n"
        "4. `tiles/tile_r1_c1_labeled.jpg` .. `tile_r8_c8_labeled.jpg` — All 64 baked 1580x1022 labeled visual blueprint sheets.\n"
        "5. `tiles/tile_r1_c1_blueprint.json` .. `tile_r8_c8_blueprint.json` — Individual per-tile JSON blueprints.\n"
    )
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr("README_FOR_GEMINI.md", readme_text)
        zf.write(merged_path, arcname=merged_path.name)
        zf.write(idx_path, arcname=idx_path.name)
        if overview_jpg.exists():
            zf.write(overview_jpg, arcname=overview_jpg.name)
        for td, _, lj in built_tiles:
            jp = tiles_dir / f"tile_r{td['row']}_c{td['col']}_blueprint.json"
            if lj.exists():
                zf.write(lj, arcname=f"tiles/{lj.name}")
            if jp.exists():
                zf.write(jp, arcname=f"tiles/{jp.name}")

    # 7. Write/update per-slot manifest.json
    m_path = qa_dir / "manifest.json"
    if m_path.exists():
        manifest = json.loads(m_path.read_text(encoding="utf-8"))
    else:
        manifest = {
            "slot_id": slot_id,
            "location": meta["title"],
            "borough": meta["borough"],
            "short_name": meta["short"],
            "gps_center": [ab["origin_wgs84"]["lat"], ab["origin_wgs84"]["lon"]],
            "bbox_slice": {
                "west": round(W_ALL, 6),
                "south": round(S_ALL, 6),
                "east": round(E_ALL, 6),
                "north": round(N_ALL, 6),
                "width_m": round(SPAN_E, 1),
                "height_m": round(SPAN_N, 1),
            },
            "ortho_views": [
                {
                    "file": overview_rel,
                    "title": f"Full {slot_id} {SPAN_INT}m x {SPAN_INT}m Footprint (NYS GIS 6-Inch True Ortho)",
                    "license": "Public Domain",
                    "source": "NYS GIS Program Office (orthos.its.ny.gov)",
                    "captured_date": "2024 (Spring Leaf-Off)",
                    "captured_year": 2024,
                }
            ],
            "blueprints": [],
            "groups": {},
        }
    manifest["full_slice_atlas"] = {
        "index_json": f"atlas/{slot_id}_full_atlas_index.json",
        "merged_json": f"atlas/{slot_id}_full_slice_complete.json",
        "gemini_zip": f"atlas/{slot_id}_full_slice_gemini_pack.zip",
        "overview_image": overview_rel,
        "grid_rows": GRID_N,
        "grid_cols": GRID_N,
        "tile_count": len(built_tiles),
        "total_labeled_features": total_features,
    }
    m_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    dt = time.time() - t0
    print(
        f"[OK]   {slot_id:18s} | {len(built_tiles)} tiles | {total_features:4d} features | "
        f"dl={t_dl:.1f}s ({fetched} new) ext={t_ext:.1f}s bake={t_bake:.1f}s total={dt:.1f}s | "
        f"json={merged_path.stat().st_size/1e6:.2f}MB zip={zip_path.stat().st_size/1e6:.1f}MB",
        flush=True,
    )
    return atlas_index


def write_master_index(slot_order):
    entries = []
    total_tiles = 0
    total_features = 0
    total_hero_features = 0
    for sid in slot_order:
        meta = SLOT_META[sid]
        qa_dir = BUILDS_DIR / sid / "qa_refs"
        idx_path = qa_dir / "atlas" / f"{sid}_full_atlas_index.json"
        merged_path = qa_dir / "atlas" / f"{sid}_full_slice_complete.json"
        zip_path = qa_dir / "atlas" / f"{sid}_full_slice_gemini_pack.zip"
        m_path = qa_dir / "manifest.json"
        if not idx_path.exists():
            continue
        idx = json.loads(idx_path.read_text(encoding="utf-8"))
        hero_cnt = 0
        if m_path.exists():
            man = json.loads(m_path.read_text(encoding="utf-8"))
            hero_cnt = sum(int(b.get("item_count", 0)) for b in man.get("blueprints", []))
        t_cnt = int(idx.get("tile_count", 0))
        f_cnt = int(idx.get("total_labeled_features", 0))
        total_tiles += t_cnt
        total_features += f_cnt
        total_hero_features += hero_cnt
        entries.append(
            {
                "slot_id": sid,
                "borough": meta["borough"],
                "short_name": meta["short"],
                "title": meta["title"],
                "slice_width_m": idx.get("slice_width_m"),
                "slice_height_m": idx.get("slice_height_m"),
                "origin_wgs84": idx.get("origin_wgs84"),
                "bbox_wgs84": idx.get("bbox_wgs84"),
                "tile_count": t_cnt,
                "atlas_labeled_features": f_cnt,
                "hero_labeled_features": hero_cnt,
                "total_labeled_features": f_cnt + hero_cnt,
                "overview_image": f"/qa-refs-assets/{sid}/{idx.get('overview_image')}",
                "index_json": f"/qa-refs-assets/{sid}/atlas/{sid}_full_atlas_index.json",
                "merged_json": f"/qa-refs-assets/{sid}/atlas/{sid}_full_slice_complete.json",
                "gemini_zip": f"/qa-refs-assets/{sid}/atlas/{sid}_full_slice_gemini_pack.zip",
                "merged_json_bytes": merged_path.stat().st_size if merged_path.exists() else 0,
                "gemini_zip_bytes": zip_path.stat().st_size if zip_path.exists() else 0,
            }
        )

    master = {
        "export_version": "2.0-all-18-mlos-master-index",
        "mlo_count": len(entries),
        "total_tiles": total_tiles,
        "total_atlas_features": total_features,
        "total_hero_features": total_hero_features,
        "total_labeled_features": total_features + total_hero_features,
        "imagery_source": "Public Domain 2024 6-inch NYS GIS True Orthoimagery (orthos.its.ny.gov)",
        "mlos": entries,
    }
    out = BUILDS_DIR / "all_18_mlos_atlas_index.json"
    out.write_text(json.dumps(master, indent=2), encoding="utf-8")
    print(f"\nMASTER INDEX SAVED: {out} -> {len(entries)} MLOs, {total_tiles} zoomed tiles, {total_features + total_hero_features} total labeled features!", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--slots", nargs="*", help="Optional subset of slot_ids to build")
    parser.add_argument("--force", action="store_true", help="Force rebuild even if zip already exists")
    args = parser.parse_args()

    rep = json.loads(WAVE1_REPORT.read_text(encoding="utf-8"))
    slot_map = {s["slot_id"]: s for s in rep["slots"]}
    all_slots = [s["slot_id"] for s in rep["slots"]]
    targets = args.slots if args.slots else all_slots

    t_all = time.time()
    print(f"Building 1:1 8x8 Zoomed Aerial Blueprint Atlases + Merged JSONs + Gemini ZIPs for {len(targets)} MLOs...", flush=True)
    for i, sid in enumerate(targets, 1):
        print(f"\n--- [{i}/{len(targets)}] {sid} ({SLOT_META[sid]['title']}) ---", flush=True)
        build_slot_atlas(sid, slot_map[sid], force=args.force)
        write_master_index(all_slots)

    print(f"\nALL DONE in {time.time() - t_all:.1f}s!", flush=True)


if __name__ == "__main__":
    main()
