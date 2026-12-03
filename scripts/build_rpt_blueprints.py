#!/usr/bin/env python3
"""
Builds ultra-detailed 1:1 Blender Semantic Blueprints (JSON + high-res baked PNG sheets)
for RPT (bx_rpt) Zone A and Zone B with explicit Outer->Inner / Bottom->Top material layers,
curb-vs-paint distinctions, elevation profiles, PBR roughness/metallic, and real pixel-sampled Hex colors.
"""
import json
import math
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QA_DIR = ROOT / "builds" / "bx_rpt" / "qa_refs"
OUT_DIR = QA_DIR / "annotated"
OUT_DIR.mkdir(parents=True, exist_ok=True)

ORIGIN_LAT = 40.8515
ORIGIN_LON = -73.9225
METERS_PER_DEG_LAT = 111320.0
METERS_PER_DEG_LON = 111320.0 * math.cos(math.radians(ORIGIN_LAT))

FONT_BOLD = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_REG = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
FONT_MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"


def sample_hex(img_path: Path, x: int, y: int, sz: int = 5):
    hx = max(0, int(x) - sz // 2)
    hy = max(0, int(y) - sz // 2)
    out = subprocess.check_output(
        [
            "convert",
            str(img_path),
            "-crop",
            f"{sz}x{sz}+{hx}+{hy}",
            "+repage",
            "-resize",
            "1x1!",
            "-format",
            "%[hex:u.p{0,0}]",
            "info:",
        ]
    ).decode().strip()
    h = "#" + out[:6].upper()
    rgb = [int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)]
    return h, rgb


def px_to_gps_and_blender(x: float, y: float, bbox, w: int = 1000, h: int = 800):
    west, south, east, north = bbox
    lon = west + (x / float(w)) * (east - west)
    lat = north - (y / float(h)) * (north - south)
    east_m = (lon - ORIGIN_LON) * METERS_PER_DEG_LON
    north_m = (lat - ORIGIN_LAT) * METERS_PER_DEG_LAT
    return [round(lat, 6), round(lon, 6)], [round(east_m, 2), round(north_m, 2)]


def lay(part, color_name, hx, material, profile, roughness=0.80, metallic=0.0):
    return {
        "part": part,
        "color_name": color_name,
        "hex": hx.upper(),
        "material": material,
        "profile": profile,
        "pbr": {"roughness": roughness, "metallic": metallic},
    }


def enrich_zone(zone_path: Path, updates: dict, extra_items: list, new_title: str = None):
    data = json.loads(zone_path.read_text(encoding="utf-8"))
    if new_title:
        data["title"] = new_title
    img_path = QA_DIR / data["source_image"]
    bbox = data["bbox_wsen"]
    w, h = data["width"], data["height"]

    # Append new items if not already present
    existing_ids = {it["id"] for it in data["items"]}
    for ex in extra_items:
        if ex["id"] not in existing_ids:
            cat = ex["cat"]
            cat_info = data["categories"][cat]
            item = {
                "id": ex["id"],
                "cat": cat,
                "cat_label": cat_info["label"],
                "cat_color": cat_info["color"],
                "name": ex["name"],
                "xy": ex["xy"],
                "sample_xy": ex.get("sample_xy", ex["xy"]),
                "color_desc": ex["color_desc"],
                "material": ex["material"],
            }
            if "poly" in ex:
                item["poly"] = ex["poly"]
                item["blender_poly_m"] = [px_to_gps_and_blender(px, py, bbox, w, h)[1] for px, py in ex["poly"]]
            if "line" in ex:
                item["line"] = ex["line"]
                item["blender_line_m"] = [px_to_gps_and_blender(px, py, bbox, w, h)[1] for px, py in ex["line"]]
            gps, bxy = px_to_gps_and_blender(item["xy"][0], item["xy"][1], bbox, w, h)
            item["gps_latlon"] = gps
            item["blender_xy_m"] = bxy
            hx, rgb = sample_hex(img_path, item["sample_xy"][0], item["sample_xy"][1], ex.get("sample_sz", 3))
            item["sampled_hex"] = ex.get("force_hex", hx)
            item["sampled_rgb"] = [int(item["sampled_hex"][1:3], 16), int(item["sampled_hex"][3:5], 16), int(item["sampled_hex"][5:7], 16)]
            data["items"].append(item)

    # Apply detailed outer->inner / material updates to items
    for it in data["items"]:
        u = updates.get(it["id"])
        if u:
            for k in ("name", "color_desc", "material", "surface_kind", "layers", "xy", "sample_xy", "poly", "line", "pill_dir"):
                if k in u:
                    it[k] = u[k]
            if "xy" in u:
                gps, bxy = px_to_gps_and_blender(it["xy"][0], it["xy"][1], bbox, w, h)
                it["gps_latlon"] = gps
                it["blender_xy_m"] = bxy
            if "sample_xy" in u or "force_hex" in u:
                if "force_hex" in u:
                    hx = u["force_hex"].upper()
                else:
                    hx, _ = sample_hex(img_path, it["sample_xy"][0], it["sample_xy"][1], u.get("sample_sz", 3))
                it["sampled_hex"] = hx
                it["sampled_rgb"] = [int(hx[1:3], 16), int(hx[3:5], 16), int(hx[5:7], 16)]
        # Guarantee every single item has a structured surface_kind & layers breakdown
        if "surface_kind" not in it:
            it["surface_kind"] = infer_surface_kind(it)
        if "layers" not in it:
            it["layers"] = infer_default_layers(it)

    data["item_count"] = len(data["items"])
    data["schema_version"] = "2.0-layered-materials"
    zone_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return data


def infer_surface_kind(it):
    cat = it["cat"]
    if cat == "light_pole":
        return "Vertical Metal Pole + Luminaire Head"
    if cat == "fence_gate":
        return "Vertical Perimeter Fence / Barrier"
    if cat == "waterfront_pool":
        return "Water / Painted Aquatic Surface"
    if cat == "vegetation_tree":
        return "Park Turf / Deciduous Tree Canopy"
    if cat == "building_structure":
        return "Architectural Structure / Roof Deck"
    if cat == "stair_ramp":
        return "Poured Concrete Walkway / Steps / Ramp"
    if cat == "bench_prop":
        return "Street Furniture / Urban Prop"
    return "Paved / Painted Surface"


def infer_default_layers(it):
    hx = it["sampled_hex"]
    cat = it["cat"]
    if cat == "light_pole":
        return [
            lay("1. Pole Shaft", "Dark/Galvanized Steel", hx, it["material"], "Vertical mast anchored into concrete/asphalt footing", 0.38, 0.72),
            lay("2. Luminaire Head", "Metal Housing + Warm-White LED", "#EAE6DC", "Top-mounted floodlight or cobra-head fixture", "Top of mast", 0.35, 0.65),
        ]
    return [
        lay("1. Primary Surface", it["name"].split("(")[0].strip(), hx, it["material"], it["color_desc"], 0.80, 0.0)
    ]


# ---------------- ZONE A DETAILED LAYER SPECS ----------------
ZONE_A_EXTRA = [
    {
        "id": "M1",
        "cat": "bench_prop",
        "name": "3 Stepped Pale-Concrete Court Bleacher Bays (NW Sideline)",
        "xy": [376, 336],
        "sample_xy": [385, 340],
        "force_hex": "#B3A89F",
        "color_desc": "Three stepped light-gray poured concrete spectator seating bays inside the NW court fence facing West Court C1",
        "material": "3 terraced precast/poured concrete bleacher bays (~0.45m step rise each, roughness 0.84) separated by low concrete cheek walls",
        "poly": [[388, 286], [424, 310], [358, 404], [322, 378]],
    },
    {
        "id": "R7",
        "cat": "road_marking",
        "name": "Red-Painted Fire-Zone Curb + Diagonal Hatched Asphalt Box (North Wall)",
        "xy": [765, 496],
        "sample_xy": [775, 512],
        "force_hex": "#D9796D",
        "color_desc": "Mid-wall ~6m section where the raised concrete curb switches from safety-yellow to bright fire-red paint, fronted by flat diagonal white/yellow hatched NO-PARKING stripes painted on the asphalt",
        "material": "Raised +15cm concrete curb painted bright fire-red (#D9796D) on top & vertical face + flat thermoplastic diagonal fire-lane hash box (#E5CE93 / #D8D4CC) painted directly on charcoal asphalt",
        "line": [[734, 474], [802, 526]],
    },
]

ZONE_A_UPDATES = {
    "C1": {
        "name": "West Basketball Court — Flat Forest-Green Acrylic Paint on Asphalt + Crisp White Lines",
        "surface_kind": "Flush Acrylic Sport Paint on Flat Asphalt (NO curb edge)",
        "color_desc": "INNER playing court: muted forest-green matte acrylic paint applied flush on flat asphalt, completely framed on the outside by the brick-red painted apron (S1). Crisp 5cm white acrylic sidelines, baselines, 3-pt arcs, keys & center circle.",
        "material": "Flush flat asphalt base (+0.00m) coated with forest-green acrylic court resurfacer (roughness 0.72) + crisp 5cm white acrylic paint lines (#E8E6E1). Zero height step between green court and red outer apron.",
        "layers": [
            lay("1. Base Court Fill (Inner Playing Area)", "Muted Forest Green", "#717570", "Matte acrylic sport-court coating rolled directly onto flat asphalt", "Flush (+0.00m) — same elevation as outer red apron S1", 0.72, 0.0),
            lay("2. Court Markings (Painted On Top)", "Crisp Chalk White", "#E6E4DF", "5cm-wide white acrylic court paint (sidelines, baselines, 3-pt arcs, paint keys, center jump circle)", "Flush (+0.001m) painted flat over forest-green coat", 0.68, 0.0),
            lay("3. Outer Border Framing C1", "Brick-Red / Terracotta", "#8E5959", "Seamless flat painted transition to brick-red out-of-bounds apron S1 (no physical curb)", "Flush (+0.00m) continuous asphalt slab", 0.78, 0.0),
        ],
    },
    "C2": {
        "name": "East Basketball Court — Flat Forest-Green Acrylic Paint on Asphalt + White Lines",
        "surface_kind": "Flush Acrylic Sport Paint on Flat Asphalt (NO curb edge)",
        "color_desc": "Second full-size muted forest-green painted asphalt court directly east of C1, separated from C1 by a flat ~1.5m brick-red painted divider strip (part of S1) and framed by white court lines.",
        "material": "Flush flat asphalt base (+0.00m) with forest-green acrylic resurfacer (roughness 0.72) + 5cm white acrylic lines, sharing the same continuous flat slab as C1 and S1.",
        "layers": [
            lay("1. Base Court Fill (Inner Playing Area)", "Muted Forest Green", "#626763", "Matte acrylic sport-court paint on flat asphalt", "Flush (+0.00m) continuous with C1 & S1", 0.72, 0.0),
            lay("2. Court Markings (Painted On Top)", "Crisp Chalk White", "#E6E4DF", "5cm white acrylic sidelines, baselines, 3-pt arcs & keys", "Flush (+0.001m) painted over green surface", 0.68, 0.0),
            lay("3. Center Divider Strip Between C1 & C2", "Brick-Red / Terracotta", "#866868", "Flat ~1.5m brick-red acrylic painted strip separating the two green courts (no fence or curb between courts)", "Flush (+0.00m) on same asphalt slab", 0.78, 0.0),
        ],
    },
    "S1": {
        "name": "Outer Basketball Court Apron — Flat Brick-Red Acrylic Paint on Asphalt (Frames C1 & C2)",
        "surface_kind": "Flush Brick-Red Acrylic Paint on Flat Asphalt (NO raised curb)",
        "color_desc": "OUTER painted apron wrapping all 4 sides around both green courts C1 & C2 PLUS the 1.5m divider strip between them. Flat brick-red / terracotta matte paint directly on asphalt—NOT brick pavers and NOT raised.",
        "material": "Continuous flat asphalt slab (+0.00m) coated in matte brick-red / terracotta acrylic sport paint (#8E5959, roughness 0.78), extending out to the chain-link fence F1.",
        "layers": [
            lay("1. Outer Perimeter & Center Divider", "Brick-Red / Terracotta", "#8E5959", "Matte terracotta acrylic sport-court paint on flat asphalt (NOT pavers, NOT rubber)", "Flush (+0.00m) level with green courts C1 & C2", 0.78, 0.0),
            lay("2. Outer Boundary Edge", "Concrete Fence Curb + Chain-Link", "#A79C95", "Low ~10cm concrete mowing curb supporting perimeter chain-link fence F1", "Raised +0.10m only at outer fence line", 0.85, 0.0),
        ],
    },
    "H1": {
        "name": "Basketball Hoop #1 — Dark Steel Gooseneck Post + White Backboard (West Court North)",
        "surface_kind": "Anchored Steel Hoop Standard in Red Apron",
        "layers": [
            lay("1. Footing & Post", "Dark Galvanized Steel", "#5A585B", "15cm tubular steel gooseneck post anchored in brick-red apron ~1.2m behind north baseline", "Vertical +3.4m tall, leaning SE over baseline", 0.35, 0.78),
            lay("2. Backboard & Rim", "White Metal + Safety Orange Rim", "#E2DFD9", "White fan/rectangular metal backboard + 3.05m orange steel rim & chain net", "Rim at +3.05m elevation", 0.42, 0.40),
        ],
    },
    "H2": {
        "name": "Basketball Hoop #2 — Dark Steel Gooseneck Post + White Backboard (West Court South)",
        "surface_kind": "Anchored Steel Hoop Standard in Red Apron",
        "layers": [
            lay("1. Footing & Post", "Dark Galvanized Steel", "#5A585B", "15cm tubular steel gooseneck post anchored in south brick-red apron", "Vertical +3.4m tall, facing NW", 0.35, 0.78),
            lay("2. Backboard & Rim", "White Metal + Orange Rim", "#E2DFD9", "White metal backboard + 3.05m orange rim & galvanized chain net", "Rim at +3.05m elevation", 0.42, 0.40),
        ],
    },
    "H3": {
        "name": "Basketball Hoop #3 — Dark Steel Gooseneck Post + White Backboard (East Court North)",
        "surface_kind": "Anchored Steel Hoop Standard in Red Apron",
        "layers": [
            lay("1. Footing & Post", "Dark Galvanized Steel", "#5A585B", "15cm steel gooseneck post anchored in NE brick-red apron", "Vertical +3.4m tall, facing SE", 0.35, 0.78),
            lay("2. Backboard & Rim", "White Metal + Orange Rim", "#E2DFD9", "White metal backboard + 3.05m orange rim & chain net", "Rim at +3.05m elevation", 0.42, 0.40),
        ],
    },
    "H4": {
        "name": "Basketball Hoop #4 — Dark Steel Gooseneck Post + White Backboard (East Court South)",
        "surface_kind": "Anchored Steel Hoop Standard in Red Apron",
        "layers": [
            lay("1. Footing & Post", "Dark Galvanized Steel", "#5A585B", "15cm steel gooseneck post anchored in SE brick-red apron", "Vertical +3.4m tall, facing NW", 0.35, 0.78),
            lay("2. Backboard & Rim", "White Metal + Orange Rim", "#E2DFD9", "White metal backboard + 3.05m orange rim & chain net", "Rim at +3.05m elevation", 0.42, 0.40),
        ],
    },
    "F4": {
        "name": "Security Guard Island — Raised Concrete Base, Safety-Yellow East Nose & Teal-Roofed Kiosk",
        "surface_kind": "Raised +15cm Concrete Island + Painted Yellow Nose + Metal/Glass Kiosk",
        "color_desc": "Pill-shaped raised concrete island (~2.5m x 9m) in entry lane: EAST rounded bullnose tip is painted solid safety-yellow (#F1DE7F); CENTER holds the dark metal/glass guard kiosk with a teal-green roof (#3B7D7B); WEST rounded tip is unpainted gray concrete + steel bollard.",
        "material": "15cm raised poured concrete island (east nose painted solid traffic yellow) + 2.8m painted steel/glass guard booth with teal-green pitched roof + red/white striped lift-gate arms.",
        "layers": [
            lay("1. East Rounded Bullnose Tip", "Vivid Safety Yellow", "#F1DE7F", "Solid safety-yellow traffic paint over raised concrete bullnose curb & top slab", "Raised +0.15m above asphalt roadway", 0.74, 0.0),
            lay("2. Center Guard Booth Roof", "Teal / Blue-Green", "#3B7D7B", "Painted standing-seam/corrugated metal kiosk canopy roof over glazed booth walls", "Height +2.8m above island", 0.42, 0.55),
            lay("3. West Rounded Island Tail", "Unpainted Light-Gray Concrete", "#B9B2A8", "Broom-finished concrete island slab + dark cylindrical bumper bollard", "Raised +0.15m above asphalt", 0.84, 0.0),
            lay("4. Vehicle Barrier Arms", "Red & White Stripes", "#D9D6D0", "Mechanical drop-arm gates spanning incoming and outgoing asphalt lanes", "Horizontal bar at +1.0m height", 0.45, 0.35),
        ],
    },
    "R1": {
        "name": "Richman Plaza North Turnaround — Flat Charcoal Asphalt + Yellow Directional Arrows",
        "surface_kind": "Flat Weathered Asphalt Roadway + Flush Thermoplastic Arrows",
        "color_desc": "Open medium-dark charcoal weathered asphalt cul-de-sac roadway (+0.00m) with flat yellow thermoplastic traffic arrows painted directly on the asphalt directing counter-clockwise loop traffic around center island R2.",
        "material": "Weathered charcoal asphalt roadway (roughness 0.85) + flat yellow painted directional arrows & stop bars.",
        "layers": [
            lay("1. Roadway Base", "Medium Charcoal Asphalt", "#7F7C7C", "Weathered urban asphalt pavement with subtle circular tire wear tracks", "Datum +0.00m roadway surface", 0.85, 0.0),
            lay("2. Painted Lane Arrows", "Safety Yellow", "#E2C87E", "Flat yellow thermoplastic curved directional arrows painted directly on asphalt", "Flush (+0.001m) flat paint", 0.72, 0.0),
        ],
    },
    "R2": {
        "name": "North Turnaround Center Island — Raised Pale-Concrete Ring Apron + Dark Center Planter",
        "surface_kind": "Raised +15cm Unpainted Concrete Circular Island (NOT red/yellow painted)",
        "color_desc": "Unlike the two Zone B red/yellow circles, THIS north turnaround island (~5.5m dia) is an UNPAINTED pale warm-tan concrete circular island (+15cm raised concrete curb ring & flat concrete apron) with a small dark curved planter/bollard feature in the center.",
        "material": "15cm raised poured concrete outer curb ring + flat broom-finished pale concrete circular deck (#ECD6BF) + dark steel/planter center accent.",
        "layers": [
            lay("1. Outer Rim & Circular Deck", "Pale Warm-Tan Concrete", "#ECD6BF", "Unpainted poured concrete raised circular curb (~20cm rim) + flat concrete apron (~5.5m dia)", "Raised +0.15m above surrounding asphalt", 0.83, 0.0),
            lay("2. Inner Center Accent", "Dark Charcoal / Mulch & Steel", "#2E3742", "Central curved dark planter/rail feature + center post casting crisp shadow", "Raised +0.4m–1.2m inside concrete ring", 0.78, 0.25),
        ],
    },
    "F1": {
        "xy": [448, 294],
        "surface_kind": "Vertical Perimeter Chain-Link Fence (3.6m–4.5m tall)",
        "layers": [
            lay("1. Mesh Fence Panels", "Galvanized / Dark Steel Mesh", "#A79C95", "Diamond alpha-cutout chain-link mesh (3.6m–4.5m high) + top/mid rails & 6cm steel posts every 3m", "Vertical +3.6m to +4.5m enclosing red apron S1", 0.42, 0.72),
            lay("2. Concrete Footing Curb", "Light-Gray Concrete", "#B4AEA6", "Low ~10cm concrete mowing curb beneath fence line", "Raised +0.10m perimeter edge", 0.85, 0.0),
        ],
    },
    "R3": {
        "xy": [696, 450],
        "pill_dir": "left",
        "name": "North Turnaround Curb — Raised Yellow-Painted Concrete Curb (Splits Around Red Fire Zone R7)",
        "surface_kind": "Raised +15cm Concrete Curb Painted Solid Safety-Yellow",
        "sample_xy": [701, 456],
        "force_hex": "#FCEC9F",
        "color_desc": "Raised +15cm concrete sidewalk edge separating the salmon-terracotta paver sidewalk (R5) from the asphalt turnaround (R1). Both the vertical curb face AND ~35cm wide top concrete border are painted solid bright safety-yellow (#FCEC9F) on the left and right sections (switching to red paint at mid-wall fire zone R7).",
        "material": "Poured concrete curb (+15cm tall x 35cm painted top lip) coated in solid bright safety-yellow traffic curb paint (roughness 0.74). NOT a flat asphalt stripe—it is the physical raised sidewalk curb.",
        "layers": [
            lay("1. Curb Edge (Raised Concrete)", "Bright Safety Yellow", "#FCEC9F", "Solid safety-yellow traffic paint over raised poured concrete curb (top 35cm lip + vertical 15cm face)", "Raised +0.15m above asphalt roadway", 0.74, 0.0),
            lay("2. Behind Curb (Sidewalk)", "Warm Salmon-Terracotta Pavers", "#C59D85", "Flush transition immediately behind yellow curb into warm interlocking brick pavers (R5)", "Level with curb top (+0.15m)", 0.80, 0.0),
            lay("3. In Front of Curb (Roadway)", "Charcoal Asphalt", "#7F7C7C", "Flat asphalt turnaround roadway meeting bottom of vertical yellow curb face", "Roadway datum (+0.00m)", 0.85, 0.0),
        ],
    },
    "R4": {
        "name": "West Side Head-In Parking Bays — White Asphalt Stall Lines + Yellow Curb + South Red Fire Corner",
        "surface_kind": "Flat Asphalt Parking Bays + Raised Yellow/Red Painted Concrete Curb",
        "color_desc": "9 head-in parking stalls on charcoal asphalt with flat white stall lines, backed by the raised concrete sidewalk curb painted solid safety-yellow (#E5CE93) along the south no-parking stretch and transitioning to a short red fire-zone curb + hatched asphalt box at the bottom-left corner.",
        "material": "Flat asphalt stalls + 10cm white thermoplastic stall stripes + raised +15cm yellow-painted concrete curb.",
        "layers": [
            lay("1. Parking Bays", "Charcoal Asphalt + White Lines", "#7F7C7C", "Flat asphalt lot with 10cm white painted parking stall dividers", "Flush (+0.00m) roadway level", 0.85, 0.0),
            lay("2. Backing Sidewalk Curb", "Safety Yellow (South End Red)", "#E5CE93", "Raised +15cm concrete curb painted solid safety-yellow along no-parking approach", "Raised +0.15m above asphalt", 0.74, 0.0),
        ],
    },
    "R5": {
        "name": "North Plaza Sidewalk — Warm Salmon-Terracotta Interlocking Concrete Brick Pavers",
        "surface_kind": "Raised (+15cm) Interlocking Concrete Brick Paver Sidewalk",
        "color_desc": "Elevated pedestrian sidewalk apron behind the yellow/red curb (R3/R7), paved in warm salmon / terracotta-tan architectural brick pavers (NOT red paint—textured modular masonry pavers).",
        "material": "Interlocking warm salmon-terracotta concrete brick pavers (#C59D85, roughness 0.80, subtle mortar/joint bump) sitting at +0.15m sidewalk elevation.",
        "layers": [
            lay("1. Sidewalk Paving", "Warm Salmon / Terracotta", "#C59D85", "Interlocking rectangular concrete brick pavers with subtle joint grid & warmth variation", "Raised +0.15m sidewalk deck behind curb R3", 0.80, 0.0),
        ],
    },
    "R7": {
        "surface_kind": "Raised +15cm Red-Painted Concrete Curb + Flat Hatched Asphalt Fire Box",
        "layers": [
            lay("1. Raised Curb Segment (~6m)", "Bright Fire-Engine Red", "#D9796D", "Solid fire-red traffic paint on raised concrete curb (top 35cm + vertical 15cm face) for fire-hydrant / no-standing zone", "Raised +0.15m above asphalt (replaces yellow curb for ~6m)", 0.72, 0.0),
            lay("2. Hatched Asphalt Box (In Front)", "Diagonal White/Yellow Stripes on Asphalt", "#D8C9A8", "Flat diagonal hatched no-parking stripes (~15cm wide, 45 deg) painted directly on charcoal asphalt in front of red curb", "Flush (+0.001m) flat thermoplastic paint on asphalt", 0.76, 0.0),
        ],
    },
    "M1": {
        "surface_kind": "Stepped Poured Concrete Spectator Bleachers (3 Bays)",
        "layers": [
            lay("1. Tiered Concrete Steps", "Pale Warm-Gray Concrete", "#B3A89F", "3 bays of stepped poured concrete bleacher seating (~4 tiers each) facing West Court C1", "Stepped +0.45m per tier (~1.8m total rise)", 0.84, 0.0),
        ],
    },
    "B1": {
        "name": "Park Pavilion — Crimson-Red Painted Standing-Seam Metal Hip Roof",
        "surface_kind": "Architectural Park Pavilion (Painted Metal Hip Roof)",
        "layers": [
            lay("1. Pyramidal Hip Roof", "Crimson / Brick Red", "#AE6362", "Painted standing-seam metal pyramidal hip roof (NOT shingles, NOT flat)", "Sloped eaves +2.8m to +4.5m ridge peak", 0.48, 0.45),
            lay("2. Pavilion Walls/Columns", "Light Gray Concrete & Masonry", "#B5ACA3", "Masonry/concrete park comfort-station base beneath overhanging red eaves", "Ground +0.0m to +2.8m", 0.82, 0.0),
        ],
    },
    "B2": {
        "name": "Roberto Clemente Olympic Pool — Bright White Painted Concrete Basin + Dark Lane Stripes",
        "surface_kind": "Recessed Painted Concrete Swimming Pool Basin",
        "layers": [
            lay("1. Pool Basin Floor & Walls", "Bright Pool White", "#EEECEC", "Chlorinated white epoxy pool paint (shown drained off-season; translucent cyan water in summer)", "Recessed -1.2m to -2.5m below deck", 0.45, 0.0),
            lay("2. Racing Lane Lines", "Dark Navy / Black Tile", "#2C3846", "Parallel dark glazed ceramic racing lane stripes running length of pool floor", "Flush inset tile in basin floor", 0.30, 0.0),
        ],
    },
    "B3": {
        "name": "Circular Wading Pool — Pale Sky-Blue Painted Concrete Deck + White Inner Pool Basin",
        "surface_kind": "Non-Slip Painted Concrete Pool Deck + Recessed Circular Basin",
        "layers": [
            lay("1. Outer Pool Deck Apron", "Pale Sky / Ice Blue", "#BFD0DE", "Textured non-slip pale sky-blue painted concrete deck surrounding wading pool", "Deck level (+0.00m)", 0.76, 0.0),
            lay("2. Inner Circular Kiddie Pool", "Crisp White", "#F1EFEF", "Recessed circular white-painted concrete wading basin (~0.5m deep)", "Recessed -0.5m below blue deck", 0.45, 0.0),
        ],
    },
    "B4": {
        "name": "Aquatic Splash Pad — Deep Cobalt / Slate-Blue Non-Slip Painted Concrete Deck",
        "surface_kind": "Flush Non-Slip Painted Concrete Aquatic Pad",
        "layers": [
            lay("1. Splash-Pad Surface", "Deep Cobalt / Slate Blue", "#1F405F", "Heavy non-slip rubberized/acrylic cobalt-blue painted concrete aquatic play deck", "Flush (+0.00m) pool deck elevation", 0.74, 0.0),
        ],
    },
}

# ---------------- ZONE B DETAILED LAYER SPECS ----------------
ZONE_B_EXTRA = [
    {
        "id": "R7",
        "cat": "road_marking",
        "name": "ADA Sky-Blue Painted Curb-Cut Ramp & Diagonal Yellow Hatched Asphalt Zone (North Bay)",
        "xy": [592, 38],
        "pill_dir": "left",
        "sample_xy": [594, 35],
        "force_hex": "#8194B2",
        "color_desc": "Exact break in the continuous safety-yellow concrete curb where an ADA wheelchair ramp drops flush to the asphalt, painted sky-blue (#8194B2) on the sloped concrete ramp apron, adjacent to flat yellow diagonal no-parking hash marks on the asphalt.",
        "material": "Sloped concrete curb-cut ramp coated in ADA sky-blue non-slip paint (#8194B2) breaking the +15cm yellow-painted curb (#E6CB86).",
    },
    {
        "id": "F4",
        "cat": "fence_gate",
        "name": "Dark Brown Brick & Concrete Raised Planter Retaining Wall (Courtyard Spine)",
        "xy": [520, 96],
        "sample_xy": [520, 78],
        "force_hex": "#624459",
        "color_desc": "Low raised dark-brown brick/concrete retaining planter wall (~0.8m–1.2m tall, casting the crisp black NW shadow) physically separating the warm terracotta bench promenade (S1) from the lower burgundy playgrounds (P1–P3).",
        "material": "Dark brown architectural brick matching RPT tower cladding topped with light precast concrete coping cap (~30cm wide).",
        "line": [[562, 42], [440, 214]],
    },
]

ZONE_B_UPDATES = {
    "R1": {
        "name": "North Drop-Off Circle — Safety-Yellow Painted Outer Ring + Brick-Red Painted Inner Disc",
        "surface_kind": "Two-Ring Painted Asphalt/Concrete Traffic Island (Yellow OUTER, Red INNER)",
        "sample_xy": [636, 29],
        "force_hex": "#B07357",
        "color_desc": "UNAMBIGUOUS 2-RING BREAKDOWN (OUTSIDE -> INSIDE): [1] OUTER RING (~0.9m wide, ~6.0m outer dia) = bright safety-yellow paint (#E2BA7C) on a flat/low-mountable (+0 to +5cm) concrete/asphalt apron ring (NO tall vertical curb—casts almost zero shadow). [2] INNER DISC (~4.0m dia) = flat brick-red / terracotta solid painted fill (#B07357) inside the yellow ring (NO planter or tree). [3] SURROUNDING ASPHALT = charcoal asphalt with flat yellow directional arrows painted around the loop.",
        "material": "Outer 0.9m ring: vivid safety-yellow heavy thermoplastic/acrylic road paint (#E2BA7C, roughness 0.74) over flush/low-mountable (+5cm max) apron. Inner 4.0m circle: flat matte brick-red/terracotta painted concrete/asphalt coat (#B07357, roughness 0.78). Surrounded by flat charcoal asphalt (#7A7573) with painted yellow circulation arrows.",
        "layers": [
            lay("1. Outer Ring (0.9m wide, 6.0m outer dia)", "Vivid Safety Yellow", "#E2BA7C", "Heavy safety-yellow road/curb paint over flush or low mountable concrete/asphalt apron ring (NOT a tall wall)", "Flush (+0.00m) to +0.05m low mountable apron", 0.74, 0.0),
            lay("2. Inner Solid Disc (4.0m dia)", "Brick-Red / Terracotta", "#B07357", "Flat matte brick-red / terracotta acrylic paint or red-tinted concrete infill inside the yellow ring (smooth, NO tree/planter)", "Flush (+0.00m to +0.05m) level with yellow ring", 0.78, 0.0),
            lay("3. Surrounding Roadway & Arrows", "Charcoal Asphalt + Yellow Arrows", "#7A7573", "Flat dark-gray asphalt loop with flat yellow thermoplastic counter-clockwise directional arrows painted directly on asphalt", "Roadway datum (+0.00m)", 0.85, 0.0),
        ],
    },
    "R2": {
        "name": "South Tower Drop-Off Circle — Safety-Yellow Painted Outer Ring + Brick-Red Painted Inner Disc",
        "surface_kind": "Two-Ring Painted Asphalt/Concrete Traffic Island (Yellow OUTER, Red INNER)",
        "sample_xy": [368, 392],
        "force_hex": "#B86263",
        "color_desc": "UNAMBIGUOUS 2-RING BREAKDOWN (OUTSIDE -> INSIDE): Matches R1 identically at the South Tower lobby cul-de-sac. [1] OUTER RING (~0.9m wide, ~6.0m outer dia) = bright safety-yellow paint (#DBBE7A) on flat/low-mountable concrete/asphalt ring (NO tall curb). [2] INNER DISC (~4.0m dia) = flat matte brick-red painted circular fill (#B86263) completely inside the yellow ring.",
        "material": "Outer 0.9m ring: vivid safety-yellow heavy road paint (#DBBE7A, roughness 0.74) on flush/low-mountable (+5cm) apron. Inner 4.0m circle: flat matte brick-red acrylic paint/coat (#B86263, roughness 0.78). Surrounded by flat charcoal asphalt.",
        "layers": [
            lay("1. Outer Ring (0.9m wide, 6.0m outer dia)", "Vivid Safety Yellow", "#DBBE7A", "Heavy safety-yellow road paint over flush or low mountable concrete/asphalt apron ring", "Flush (+0.00m) to +0.05m low mountable apron", 0.74, 0.0),
            lay("2. Inner Solid Disc (4.0m dia)", "Brick-Red / Terracotta", "#B86263", "Flat matte brick-red acrylic paint / red-coated concrete circular center fill (NO vertical planter wall)", "Flush (+0.00m to +0.05m) level with yellow ring", 0.78, 0.0),
            lay("3. Surrounding Roadway", "Charcoal Asphalt", "#7A7573", "Flat charcoal asphalt South Tower lobby turnaround loop", "Roadway datum (+0.00m)", 0.85, 0.0),
        ],
    },
    "R3": {
        "name": "Richman Plaza Raised Yellow-Painted Concrete Curb + Flat Centerline Stripe",
        "surface_kind": "Raised +15cm Concrete Curb Painted Solid Safety-Yellow",
        "sample_xy": [543, 139],
        "force_hex": "#E6CB86",
        "color_desc": "PHYSICAL RAISED CURB (NOT just flat paint): Continuous +15cm poured concrete sidewalk curb edging the entire Richman Plaza driveway, painted solid safety-yellow (#E6CB86) across both its ~40cm wide top concrete border and vertical 15cm curb face. Parallel to it down the middle of the asphalt is a separate FLAT 10cm yellow painted centerline stripe.",
        "material": "Raised +15cm poured concrete sidewalk curb painted solid safety-yellow (#E6CB86, roughness 0.74) separating terracotta paver promenade S1 (+0.15m) from charcoal asphalt roadway (+0.00m). Breaks at R7 for ADA sky-blue ramp.",
        "layers": [
            lay("1. Sidewalk Edge Curb (Raised)", "Bright Safety Yellow", "#E6CB86", "Solid traffic-yellow paint on raised poured concrete curb (~40cm top border + 15cm vertical face)", "Raised +0.15m above asphalt roadway", 0.74, 0.0),
            lay("2. Driveway Centerline (Flat)", "Safety Yellow Stripe", "#D8B98A", "Flat 10cm single/double yellow thermoplastic lane divider stripe down center of asphalt", "Flush (+0.001m) flat paint on asphalt", 0.72, 0.0),
            lay("3. Adjacent Promenade (West)", "Warm Sandy-Terracotta Pavers", "#C6AB96", "Raised terracotta paver promenade S1 flush with top of yellow curb", "Sidewalk level (+0.15m)", 0.80, 0.0),
        ],
    },
    "R4": {
        "name": "Richman Plaza Crosswalk & Yellow Hatched No-Parking Curb Box",
        "surface_kind": "Flush Thermoplastic Road Markings on Charcoal Asphalt",
        "color_desc": "Flat painted traffic markings on charcoal asphalt: crisp white crosswalk stripes, yellow diagonal-hatched no-parking box along the east parking-deck wall, and yellow directional lane arrows.",
        "material": "Charcoal asphalt (#7A7573) + flat white/yellow thermoplastic road paint (roughness 0.72).",
        "layers": [
            lay("1. Roadway Base", "Charcoal Asphalt", "#7A7573", "Weathered urban asphalt roadway", "Datum +0.00m", 0.85, 0.0),
            lay("2. Crosswalk & Hatched Box", "Crisp White & Safety Yellow", "#D8C9A8", "Flat white zebra bars + diagonal yellow no-parking hatching painted directly on asphalt", "Flush (+0.001m) flat paint", 0.72, 0.0),
        ],
    },
    "R7": {
        "xy": [592, 38],
        "pill_dir": "left",
        "surface_kind": "ADA Sky-Blue Painted Concrete Curb-Cut Ramp",
        "layers": [
            lay("1. Sloped Curb-Cut Apron", "ADA Sky Blue", "#8194B2", "Non-slip ADA sky-blue traffic paint on sloped poured concrete wheelchair ramp breaking yellow curb R3", "Sloped from +0.15m sidewalk flush down to +0.00m asphalt", 0.76, 0.0),
            lay("2. Adjacent Curb Transition", "Bright Safety Yellow", "#CCB281", "Raised +15cm yellow-painted concrete curb resuming immediately north & south of ramp", "Raised +0.15m above asphalt", 0.74, 0.0),
        ],
    },
    "P1": {
        "name": "North Double-Lobe Burgundy-Red Poured EPDM Rubber Playground Pad",
        "surface_kind": "Inset Poured-in-Place EPDM Safety Rubber Pad (NOT paint)",
        "sample_xy": [472, 26],
        "force_hex": "#7E515A",
        "color_desc": "Kidney / double-lobe playground safety pad: OUTER deck is speckled gray-brown exposed-aggregate concrete plaza (#716569); INNER pad is thick spongy burgundy-maroon poured-in-place EPDM rubber (#7E515A) with a curved low concrete seating edge.",
        "material": "Poured-in-place cushioned EPDM rubber granules (matte, porous, roughness 0.90) inset flush inside low precast concrete curb edging on speckled courtyard plaza.",
        "layers": [
            lay("1. Surrounding Courtyard Deck", "Speckled Warm-Gray Plaza", "#716569", "Textured exposed-aggregate concrete / speckled courtyard paving surrounding all playground lobes", "Courtyard datum (+0.00m)", 0.84, 0.0),
            lay("2. Inner Playground Safety Pad", "Deep Burgundy / Maroon", "#7E515A", "Poured-in-place cushioned EPDM safety rubber surfacing (granular matte rubber—NOT flat paint)", "Flush inset (+0.00m) inside low concrete curb ring", 0.90, 0.0),
        ],
    },
    "P2": {
        "name": "Center Two-Tier Concentric Burgundy EPDM Rubber Playground + Lime-Green Spinner",
        "surface_kind": "Two-Tier Concentric EPDM Rubber Pad + Low Concrete Curb Rings",
        "sample_xy": [515, 72],
        "force_hex": "#754D5A",
        "color_desc": "OUTSIDE -> INSIDE: [1] Outer double-lobe burgundy EPDM rubber ring (#754D5A) -> [2] Stepped circular concrete curb edge -> [3] Inner circular burgundy rubber pad -> [4] Bright pale lime-green circular play climber/spinner (#CCD4A4) in the exact center.",
        "material": "Burgundy poured EPDM rubber (roughness 0.90) + circular precast concrete curb rings + bright lime-green molded HDPE/powder-coated steel center climber.",
        "layers": [
            lay("1. Outer & Inner Play Pad", "Deep Burgundy / Maroon", "#754D5A", "Poured-in-place cushioned EPDM rubber surfacing in concentric circular lobes", "Flush to +0.20m stepped inner ring", 0.90, 0.0),
            lay("2. Concentric Edge Curb", "Medium-Gray Concrete", "#8B8481", "Curved precast concrete border curb framing the circular rubber tiers", "Raised +0.15m concrete edging", 0.84, 0.0),
            lay("3. Center Play Feature", "Bright Pale Lime-Green", "#CCD4A4", "Circular powder-coated steel & molded HDPE playground climber/spinner at center", "Height +1.5m–2.2m", 0.45, 0.20),
        ],
    },
    "P3": {
        "name": "South Burgundy EPDM Rubber Playground Pad + Lime-Green Slide & Jungle Gym",
        "surface_kind": "Inset Poured EPDM Safety Rubber + Multi-Deck Play Equipment",
        "sample_xy": [469, 135],
        "force_hex": "#7B4857",
        "color_desc": "Polygon burgundy-maroon poured EPDM safety rubber pad (#7B4857) inset in the speckled gray-brown courtyard deck, holding a bright pale lime-green slide (#E4EDC2) on the north half and a green/dark-gray multi-level climbing jungle gym on the south half.",
        "material": "Burgundy EPDM safety rubber (roughness 0.90) + lime-green molded plastic slides (#E4EDC2) + dark green/gray powder-coated steel playground posts.",
        "layers": [
            lay("1. Safety Ground Surface", "Deep Burgundy / Maroon", "#7B4857", "Poured-in-place EPDM safety rubber tile surfacing", "Flush (+0.00m) inside courtyard deck", 0.90, 0.0),
            lay("2. North Slide & Climber", "Bright Lime-Green Plastic", "#E4EDC2", "Molded rotational-cast HDPE playground slide & deck panels", "Height +0.5m to +2.8m", 0.38, 0.0),
            lay("3. South Multi-Deck Jungle Gym", "Forest Green & Dark Steel", "#5D6B5A", "Powder-coated tubular steel climbing frames, canopies & platforms", "Height +3.2m", 0.42, 0.50),
        ],
    },
    "P4": {
        "name": "Sky-Blue Painted Courtyard Canopy Roofs & Blue Terrace Deck (West of Playgrounds)",
        "surface_kind": "Sky-Blue Painted Metal/Concrete Roofs + Blue Terrace Surface",
        "sample_xy": [384, 96],
        "force_hex": "#5E87A5",
        "color_desc": "Distinctive sky-blue / cornflower-blue painted structures & terrace deck (#5E87A5) tucked between the dark South/North Tower shadow and the playgrounds, accented with crisp white rectangular planter walls & skylight/roof trims.",
        "material": "Sky-blue painted standing-seam metal/concrete canopy roofs (#5E87A5) + non-slip blue painted concrete terrace deck (#5C6E8D) + white concrete planter curbs.",
        "layers": [
            lay("1. Upper Roof / Canopy Surface", "Sky / Cornflower Blue", "#5E87A5", "Painted metal/elastomeric sky-blue courtyard pavilion roofs", "Elevated +3.0m–4.0m canopy level", 0.55, 0.25),
            lay("2. Lower Blue Deck Alcove", "Slate / Denim Blue", "#5C6E8D", "Non-slip blue painted concrete courtyard terrace surface", "Courtyard level (+0.00m)", 0.76, 0.0),
            lay("3. Planter Borders", "Crisp Off-White Concrete", "#DDD9CE", "Rectangular white-painted/precast concrete planter walls", "Raised +0.6m", 0.80, 0.0),
        ],
    },
    "P5": {
        "name": "Circular Salmon-Terracotta Stepped Concrete Seating / Planter Ring (South Courtyard)",
        "surface_kind": "Concentric Terracotta-Tinted Concrete / Brick Seating Ring (NOT rubber)",
        "sample_xy": [397, 236],
        "force_hex": "#966860",
        "color_desc": "Concentric circular architectural seating/planter feature (~7m dia) paved in warm salmon-terracotta concrete/brick rings matching the promenade palette (hardscape masonry, NOT soft playground rubber).",
        "material": "Concentric warm terracotta-tinted precast concrete & brick rings (#966860, roughness 0.82).",
        "layers": [
            lay("1. Outer & Inner Concentric Rings", "Warm Salmon-Terracotta Masonry", "#966860", "Stepped architectural terracotta-tinted concrete / brick seating rings", "Stepped +0.15m to +0.45m hardscape", 0.82, 0.0),
        ],
    },
    "S1": {
        "xy": [456, 224],
        "name": "Warm Sandy-Terracotta Architectural Brick-Paver Promenade (Between Yellow Curb & Planter Wall)",
        "surface_kind": "Raised (+15cm) Interlocking Warm Terracotta Concrete Pavers",
        "color_desc": "Wide (~10m) pedestrian promenade running the entire length of Richman Plaza, bounded on the EAST by the raised yellow-painted concrete curb (R3) and on the WEST by the dark brick planter wall (F4). Paved in warm sandy-terracotta/ochre modular pavers (#C6AB96)—lighter and sandier than the burgundy playground rubber.",
        "material": "Interlocking warm sandy-terracotta concrete pavers (#C6AB96, roughness 0.80) at +0.15m sidewalk elevation, hosting paired bench rows (M1).",
        "layers": [
            lay("1. Promenade Paving", "Warm Sandy-Terracotta / Ochre", "#C6AB96", "Modular interlocking architectural concrete brick pavers (NOT paint, NOT asphalt)", "Raised +0.15m sidewalk deck", 0.80, 0.0),
            lay("2. East Edge Curb", "Solid Safety Yellow", "#E6CB86", "Continuous yellow-painted raised concrete curb R3 along driveway", "Flush with promenade (+0.15m)", 0.74, 0.0),
        ],
    },
    "F4": {
        "surface_kind": "Raised (+1.0m) Dark-Brown Brick Retaining Wall + Concrete Coping",
        "layers": [
            lay("1. Wall Body", "Dark Brown Brick", "#624459", "Architectural dark-brown brick planter/retaining wall separating promenade S1 from playgrounds", "Height +0.9m to +1.2m (casts crisp black shadow)", 0.84, 0.0),
            lay("2. Top Cap", "Light-Gray Precast Concrete", "#B9B2A8", "30cm wide precast concrete coping stones running along top of wall", "Top lip of wall", 0.82, 0.0),
        ],
    },
    "M1": {
        "name": "Two Staggered Rows of 8+ Paired Slatted Wood & Cast-Iron Courtyard Benches",
        "surface_kind": "Fixed Park Benches Bolted to Terracotta Paver Promenade",
        "layers": [
            lay("1. Bench Slats", "Dark Weathered Timber", "#90766D", "Slatted brown hardwood/composite bench seats & backrests (1.8m wide)", "Seat +0.45m, back +0.85m", 0.76, 0.0),
            lay("2. End Frames & Legs", "Matte Black Cast Iron", "#23262A", "Heavy black painted cast-iron NYC-style bench frames bolted into pavers S1", "Anchored to +0.15m promenade", 0.45, 0.78),
        ],
    },
    "B1": {
        "name": "River Park Towers — South Tower (White Membrane Roof + Dark-Brown Ribbed Brick Facade)",
        "surface_kind": "38-Story High-Rise Residential Tower",
        "layers": [
            lay("1. Stepped Flat Roofs", "Bright Off-White EPDM", "#D9D4C7", "Reflective off-white elastomeric roof membrane with concrete HVAC bulkheads & parapets", "Height +110m–120m (38 stories)", 0.72, 0.0),
            lay("2. Tower Facade", "Dark Brown Ribbed Brick", "#684B46", "Signature corrugated/ribbed dark-brown brick facade with recessed dark window bands", "Vertical facade", 0.85, 0.0),
        ],
    },
    "B3": {
        "name": "Richman Plaza Elevated Concrete Parking Deck + White Stall Stripes",
        "surface_kind": "Elevated Reinforced Concrete Garage Slab + Parapet Wall",
        "layers": [
            lay("1. Deck Surface", "Pale Weathered Gray Concrete", "#BFB5A9", "Reinforced concrete top parking slab with expansion seams & faint tire wear", "Elevated +4.5m above lower grade", 0.84, 0.0),
            lay("2. Parking Stall Markings", "Faded White Paint", "#DCD7CE", "Double row of angled/head-in white painted parking stall stripes", "Flush (+0.001m) on concrete deck", 0.76, 0.0),
            lay("3. Edge Parapet Wall", "Precast Concrete + Steel Guard", "#A89E92", "1.1m reinforced concrete perimeter parapet wall carrying light poles L1–L6", "Perimeter wall +1.1m above deck", 0.85, 0.0),
        ],
    },
}


def wrap_text(s: str, width: int = 58):
    words = s.split()
    lines, cur = [], ""
    for w in words:
        if len(cur) + len(w) + (1 if cur else 0) <= width:
            cur = (cur + " " + w) if cur else w
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def esc_mvg(s: str) -> str:
    return s.replace("\\", "\\\\").replace("'", "\\'").replace('"', '\\"').replace("%", "%%")


def bake_annotated_png(data: dict, out_png: Path):
    src_img = QA_DIR / data["source_image"]
    w_img, h_img = 1000, 800
    panel_w = 640
    header_h = 64
    total_w = w_img + panel_w
    total_h = h_img + header_h  # 864

    mvg_lines = []
    # Background canvas
    mvg_lines.append(f"fill '#0B1116' rectangle 0,0 {total_w},{total_h}")
    # Header bar
    mvg_lines.append(f"fill '#111B23' rectangle 0,0 {total_w},{header_h}")
    mvg_lines.append(f"stroke '#273947' stroke-width 1.5 line 0,{header_h} {total_w},{header_h}")
    mvg_lines.append(f"stroke none font '{FONT_BOLD}' font-size 17 fill '#F0F6FA' text 18,28 '{esc_mvg(data['title'])}'")
    sub = (
        f"1:1 Blender Layered Blueprint ({data['item_count']} features)  |  "
        f"Outer->Inner Materials + Real Pixel Hex + Blender (E, N) Meters  |  {data['captured_date']}"
    )
    mvg_lines.append(f"font '{FONT_REG}' font-size 11.5 fill '#7BE6C0' text 18,50 '{esc_mvg(sub)}'")

    # Right panel header
    px0 = w_img + 12
    mvg_lines.append(f"fill '#111A21' rectangle {w_img},{header_h} {total_w},{total_h}")
    mvg_lines.append(f"stroke '#273947' stroke-width 1.5 line {w_img},{header_h} {w_img},{total_h}")
    mvg_lines.append(f"stroke none font '{FONT_BOLD}' font-size 12 fill '#F2B14B' text {px0},{header_h + 20} 'ID'")
    mvg_lines.append(f"text {px0 + 36},{header_h + 20} 'HEX SWATCH'")
    mvg_lines.append(f"text {px0 + 132},{header_h + 20} 'BLENDER (E,N)'")
    mvg_lines.append(f"text {px0 + 236},{header_h + 20} 'FEATURE + OUTER -> INNER MATERIAL'")
    mvg_lines.append(f"stroke '#243542' stroke-width 1 line {w_img + 8},{header_h + 27} {total_w - 8},{header_h + 27}")

    # 1) Draw polygons & polylines onto map area (offset y by header_h)
    for it in data["items"]:
        col = it["cat_color"]
        if it.get("poly"):
            pts = " ".join(f"{p[0]},{p[1] + header_h}" for p in it["poly"])
            mvg_lines.append(f"fill '{col}22' stroke '{col}' stroke-width 2.2 polygon {pts}")
        if it.get("line"):
            pts = " ".join(f"{p[0]},{p[1] + header_h}" for p in it["line"])
            mvg_lines.append(f"fill none stroke '{col}' stroke-width 2.8 polyline {pts}")

    # 2) Draw pins + dual-swatch pills where an item has 2+ distinct layer colors
    for it in data["items"]:
        x, y = it["xy"]
        ym = y + header_h
        col = it["cat_color"]
        layers = it.get("layers", [])
        swatches = []
        for ly in layers[:2]:
            if ly["hex"] not in swatches:
                swatches.append(ly["hex"])
        if not swatches:
            swatches = [it["sampled_hex"]]

        mvg_lines.append(f"fill '{col}' stroke '#000000' stroke-width 1.5 circle {x},{ym} {x + 4},{ym}")

        pill_w = 43 if len(swatches) == 1 else 53
        bx = (x - pill_w - 6) if it.get("pill_dir") == "left" else (x + 6)
        by = ym - 15
        if bx + pill_w > w_img - 4:
            bx = x - pill_w - 6
        if bx < 4:
            bx = x + 6
        if by < header_h + 4:
            by = ym + 4
        if by + 18 > total_h - 4:
            by = ym - 22

        mvg_lines.append(
            f"fill '#080E12E8' stroke '{col}' stroke-width 1.4 roundrectangle {bx},{by} {bx + pill_w},{by + 18} 3,3"
        )
        sx = bx + 3.5
        for sh in swatches:
            mvg_lines.append(f"fill '{sh}' stroke '#FFFFFF' stroke-width 0.7 rectangle {sx},{by + 3.5} {sx + 9},{by + 14.5}")
            sx += 10.5
        mvg_lines.append(
            f"stroke none font '{FONT_MONO}' font-size 10 fill '#FFFFFF' text {sx + 2},{by + 13} '{esc_mvg(it['id'])}'"
        )

    # 3) Draw right-hand legend table (crisp compact rows with up to 2 real swatches + concise Outer->Inner note)
    n_items = len(data["items"])
    avail_h = h_img - 36
    row_h = min(20.0, avail_h / max(1, n_items))
    y_cur = header_h + 31

    for idx, it in enumerate(data["items"]):
        if idx % 2 == 1:
            mvg_lines.append(
                f"stroke none fill '#15212A' rectangle {w_img + 4},{y_cur:.1f} {total_w - 4},{y_cur + row_h:.1f}"
            )
        cy = y_cur + row_h * 0.72
        col = it["cat_color"]
        mvg_lines.append(f"stroke none font '{FONT_MONO}' font-size 9.5 fill '{col}' text {px0},{cy:.1f} '{esc_mvg(it['id'])}'")

        # Swatches + primary hex
        layers = it.get("layers", [])
        sw_list = []
        for ly in layers[:2]:
            if ly["hex"] not in sw_list:
                sw_list.append(ly["hex"])
        if not sw_list:
            sw_list = [it["sampled_hex"]]

        sx = px0 + 36
        for sh in sw_list:
            mvg_lines.append(
                f"fill '{sh}' stroke '#FFFFFF' stroke-width 0.7 rectangle {sx},{y_cur + 3:.1f} {sx + 11},{y_cur + row_h - 3:.1f}"
            )
            sx += 13
        hex_lbl = sw_list[0] if len(sw_list) == 1 else f"{sw_list[0]}"
        mvg_lines.append(
            f"stroke none font '{FONT_MONO}' font-size 8.8 fill '#CFECE1' text {px0 + 66},{cy:.1f} '{hex_lbl}'"
        )

        bxy = it["blender_xy_m"]
        b_txt = f"{bxy[0]:+5.1f},{bxy[1]:+5.1f}m"
        mvg_lines.append(
            f"font '{FONT_MONO}' font-size 8.8 fill '#9AB4C3' text {px0 + 132},{cy:.1f} '{b_txt}'"
        )

        # Truncate feature name cleanly for legend width
        nm = it["name"]
        if len(nm) > 58:
            nm = nm[:55] + "..."
        mvg_lines.append(
            f"font '{FONT_REG}' font-size 9.2 fill '#EAF2F6' text {px0 + 236},{cy:.1f} '{esc_mvg(nm)}'"
        )
        y_cur += row_h

    mvg_path = out_png.with_suffix(".mvg")
    mvg_path.write_text("\n".join(mvg_lines), encoding="utf-8")

    # Composite source aerial onto canvas at (0, header_h), then draw all MVG annotations on top!
    # Wait: we need header/panel drawn first, then source aerial placed at (0, header_h), then map vectors/pins + panel text!
    # Split into base background + composite + overlay MVG so source image doesn't cover vectors.
    base_mvg = out_png.with_suffix(".base.mvg")
    over_mvg = out_png.with_suffix(".over.mvg")
    # Find index where map polygons start (after header + right panel header)
    split_idx = 11  # first 11 commands are canvas + header + right panel bg/headers
    base_mvg.write_text("\n".join(mvg_lines[:split_idx]), encoding="utf-8")
    over_mvg.write_text("\n".join(mvg_lines[split_idx:]), encoding="utf-8")

    subprocess.check_call(
        [
            "convert",
            "-size",
            f"{total_w}x{total_h}",
            "xc:#0B1116",
            "-draw",
            f"@{base_mvg}",
            str(src_img),
            "-geometry",
            f"+0+{header_h}",
            "-composite",
            "-draw",
            f"@{over_mvg}",
            str(out_png),
        ]
    )
    mvg_path.unlink(missing_ok=True)
    base_mvg.unlink(missing_ok=True)
    over_mvg.unlink(missing_ok=True)
    print(f"Baked {out_png.name} ({out_png.stat().st_size:,} bytes, {data['item_count']} items)")


def main():
    za_json = OUT_DIR / "zone_a_rpt_courts_blueprint.json"
    zb_json = OUT_DIR / "zone_b_rpt_courtyard_blueprint.json"

    za = enrich_zone(
        za_json,
        ZONE_A_UPDATES,
        ZONE_A_EXTRA,
        "Zone A — RPT Two Basketball Courts, North Turnaround (Yellow/Red Curbs) & Pool Edge",
    )
    zb = enrich_zone(
        zb_json,
        ZONE_B_UPDATES,
        ZONE_B_EXTRA,
        "Zone B — RPT Courtyard, Burgundy EPDM Playgrounds, Yellow-Outer/Red-Inner Circles & Deck",
    )

    bake_annotated_png(za, OUT_DIR / "zone_a_rpt_courts_labeled.png")
    bake_annotated_png(zb, OUT_DIR / "zone_b_rpt_courtyard_labeled.png")

    # Update manifest.json counts
    m_path = QA_DIR / "manifest.json"
    manifest = json.loads(m_path.read_text(encoding="utf-8"))
    for bp in manifest.get("blueprints", []):
        if bp["zone_id"] == "zone_a_rpt_courts":
            bp["item_count"] = za["item_count"]
            bp["title"] = za["title"]
        elif bp["zone_id"] == "zone_b_rpt_courtyard":
            bp["item_count"] = zb["item_count"]
            bp["title"] = zb["title"]
    m_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Updated manifest.json: Zone A={za['item_count']}, Zone B={zb['item_count']} (Total={za['item_count']+zb['item_count']})")


if __name__ == "__main__":
    main()
