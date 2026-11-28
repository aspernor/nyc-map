"""Phase 0 compiler upgrade: city-agnostic fixes applied to the six preview JSON layers.

Reads the legacy ``preview/city-*.json`` files and writes upgraded copies (default
``D:\\nyc-map-build\\phase0_v7``). Always starts from the pristine preview files, so re-running
is idempotent (elevation is never scaled twice).

Upgrades
  1. PLUTO building classification (lightweight spatial grid, no Shapely per lot)
  2. Bridge de-duplication and a re-aimed Rockaways bridge
  3. Island-aware neighbourhoods, seam storefronts, crew blocks
  4. 0.5x elevation, road-grade smoothing, upstate summit / POI fixes
  5. Clean-IP lore scrub and extra server-agnostic RP POIs
  6. Meta summary counts

Usage:  python -B src/gis/phase0_fix.py [--src preview] [--out D:\\nyc-map-build\\phase0_v7]
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from shapely.geometry import LineString, Point, Polygon, shape
from shapely.ops import nearest_points, unary_union
from shapely.strtree import STRtree

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "pipeline" / "scripts"))
from common import PITCH, from_uv, to_ll, to_uv, to_xy  # noqa: E402

_BASELINE_V6 = Path(r"D:\nyc-map-build\phase0_v6_baseline")
DEFAULT_SRC = _BASELINE_V6 if _BASELINE_V6.exists() else REPO / "preview"
DEFAULT_OUT = Path(r"D:\nyc-map-build\phase0_v7")
DEFAULT_PLUTO = Path(r"D:\nyc-map-build\raw_data\nyc\pluto_lots.csv")
WORK = REPO / "pipeline" / "work"

ELEVATION_SCALE = 0.5
PLUTO_RADIUS_M = 50.0
GRID_RES = 500                        # PLUTO grid cells per degree
M_PER_DEG_LAT = 110574.0
M_PER_DEG_LON = 111320.0 * math.cos(math.radians(40.755))

# building types in city-buildings.json
T_RES, T_COM, T_IND, T_CIV, T_UNTAGGED, T_PROJ, T_ESTATE = 0, 1, 2, 3, 4, 5, 6

PLUTO_TYPE = {1: T_RES, 2: T_RES, 3: T_RES, 4: T_RES, 5: T_COM, 6: T_IND, 7: T_IND, 8: T_CIV}


# --------------------------------------------------------------------------- IO
def read_json(p: Path):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def write_records(p: Path, recs: list) -> None:
    with open(p, "w", encoding="utf-8") as fh:
        fh.write("[\n" + ",\n".join(json.dumps(r, separators=(",", ":")) for r in recs) + "\n]\n")


# ------------------------------------------------------------------ 1. PLUTO
def load_pluto_grid(path: Path) -> dict:
    """Index lots as compact tuples (lat, lon, landuse, com_flag, res_flag) in a dict grid."""
    grid: dict[tuple[int, int], list] = defaultdict(list)
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            try:
                lat, lon = float(row["latitude"]), float(row["longitude"])
            except (ValueError, TypeError):
                continue
            try:
                lu = int(float(row["landuse"]))
            except (ValueError, TypeError):
                lu = 0
            com = 1 if float(row.get("comarea") or 0) > 0 else 0
            res = 1 if float(row.get("resarea") or 0) > 0 else 0
            grid[(int(lat * GRID_RES), int(lon * GRID_RES))].append((lat, lon, lu, com, res))
    return grid


def pluto_lookup(grid: dict, lat: float, lon: float, radius: float = PLUTO_RADIUS_M):
    """Nearest lot within ``radius`` metres, or None."""
    ci, cj = int(lat * GRID_RES), int(lon * GRID_RES)
    best, bd = None, radius * radius
    for di in (-1, 0, 1):
        for dj in (-1, 0, 1):
            for lot in grid.get((ci + di, cj + dj), ()):
                d = ((lot[0] - lat) * M_PER_DEG_LAT) ** 2 + ((lot[1] - lon) * M_PER_DEG_LON) ** 2
                if d < bd:
                    best, bd = lot, d
    return best


def poly_area_centroid(c: list) -> tuple[float, float, float]:
    xs, ys = c[0::2], c[1::2]
    n = len(xs)
    a = cx = cy = 0.0
    for i in range(n):
        j = (i + 1) % n
        w = xs[i] * ys[j] - xs[j] * ys[i]
        a += w
        cx += (xs[i] + xs[j]) * w
        cy += (ys[i] + ys[j]) * w
    if abs(a) < 1e-9:
        return 0.0, sum(xs) / n, sum(ys) / n
    return abs(a) / 2, cx / (3 * a), cy / (3 * a)


def heuristic_type(h: float, area: float) -> int:
    return T_COM if (h > 26 or area > 600) else T_RES


def classify_buildings(blds: list, tiles: list, grid: dict) -> tuple[list, list[int]]:
    """Reclassify untagged (type 4) buildings; returns (new buildings, indices flagged mixed-use)."""
    gcs = np.array([t["gc"] for t in tiles])
    rcs = np.array([t["rc"] for t in tiles])
    out, mixed = [], []
    for i, b in enumerate(blds):
        if b[1] != T_UNTAGGED:
            out.append(b)
            continue
        area, gx, gy = poly_area_centroid(b[2:])
        k = int(np.argmin((gcs[:, 0] - gx) ** 2 + (gcs[:, 1] - gy) ** 2))
        rx, ry = rcs[k][0] + (gx - gcs[k][0]), rcs[k][1] + (gy - gcs[k][1])
        lat, lon = to_ll(rx, ry)
        lot = pluto_lookup(grid, lat, lon)
        ty = PLUTO_TYPE.get(lot[2]) if lot else None
        if ty is None:
            ty = heuristic_type(b[0], area)
        elif lot[2] == 4:
            mixed.append(i)
        out.append([b[0], ty] + b[2:])
    return out, mixed


# ------------------------------------------------------------------ 2. bridges
def _norm_bridge(n: str) -> str:
    return re.sub(r"\b(upper|lower|level|east|west|north|south)\b", "", n.lower()).strip()


def _plen(c: list) -> float:
    return sum(math.hypot(c[i + 2] - c[i], c[i + 3] - c[i + 1]) for i in range(0, len(c) - 3, 2))


def _ends_close(a: list, b: list, tol: float = 45.0) -> bool:
    a0, a1 = (a[0], a[1]), (a[-2], a[-1])
    b0, b1 = (b[0], b[1]), (b[-2], b[-1])
    d = lambda p, q: math.hypot(p[0] - q[0], p[1] - q[1])  # noqa: E731
    return (d(a0, b0) <= tol and d(a1, b1) <= tol) or (d(a0, b1) <= tol and d(a1, b0) <= tol)


def dedupe_bridges(bridges: list) -> list:
    """One road deck + one rail deck per crossing; George Washington keeps two stacked levels."""
    parent = list(range(len(bridges)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def gwb(b):
        return "george washington" in b["n"].lower()

    for i, a in enumerate(bridges):
        for j in range(i + 1, len(bridges)):
            b = bridges[j]
            if a["r"] != b["r"] or gwb(a) != gwb(b):
                continue
            if gwb(a):
                same = ("upper" in a["n"].lower()) == ("upper" in b["n"].lower())
            else:
                same = _norm_bridge(a["n"]) == _norm_bridge(b["n"]) or _ends_close(a["c"], b["c"])
            if same:
                parent[find(j)] = find(i)
    groups: dict[int, list] = defaultdict(list)
    for i, b in enumerate(bridges):
        groups[find(i)].append(b)
    keep = [max(g, key=lambda b: _plen(b["c"])) for g in groups.values()]
    for b in keep:
        if gwb(b):
            b["H"] = 52.0 if "upper" in b["n"].lower() else 40.0
    return keep


def reaim_marine_parkway(bridges: list, lands: list) -> None:
    """Rockaways north shore -> mainland south-east Brooklyn (Flatbush / Canarsie landmass)."""
    x = 1100.0
    line = LineString([(x, -5200), (x, -3000)])
    rock = max((p for p in lands if p.intersects(line) and p.bounds[1] < -4500),
               key=lambda p: p.area)
    south = rock.intersection(line).bounds[3]                 # north shore of the peninsula
    main = [p for p in lands if p.intersects(line) and p.bounds[3] > -3200 and p.bounds[1] > -3700]
    north = max(p.intersection(line).bounds[1] for p in main)  # south shore of the mainland
    for b in bridges:
        if b["n"] == "Marine Parkway Bridge":
            b["c"] = [x, round(south - 12, 1), x, round(north + 12, 1)]


# ------------------------------------------------------------ 5. clean-IP scrub
RENAME = {
    "Yankee Stadium events": "Bronx Ballpark events",
    "Bellevue Hospital": "East Side Medical Center",
    "Lincoln Hospital": "South Bronx Hospital",
    "Brooklyn Hospital": "Downtown Brooklyn Hospital",
    "Columbia University": "Morningside University",
    "NYU": "Washington Square University",
    "Fordham University": "Bronx Hill University",
    "Pratt Institute": "Clinton Hill Art Institute",
    "Performing arts conservatory (Juilliard site)": "Lincoln Performing Arts School",
    "Fashion school (FIT site)": "Garment District Fashion School",
    "Modern art museum (MoMA site)": "Midtown Modern Art Museum",
    "Art museum (Met site)": "Fifth Avenue Art Museum",
    "City College (CUNY)": "Harlem City College",
    "Hunter College (CUNY)": "Upper East Side City College",
    "Baruch College (CUNY)": "Gramercy City College",
    "Medgar Evers College (CUNY)": "Crown Heights City College",
    "Borough of Manhattan Community College": "Tribeca Community College",
    "LaGuardia Community College": "Long Island City Community College",
    "Bronx Community College": "University Heights Community College",
    "Hostos Community College": "Grand Concourse Community College",
    "Kingsborough Community College": "Manhattan Beach Community College",
    "Bowling alley, Chelsea Piers": "Bowling alley, Chelsea waterfront",
}
PROJECT_RENAME = {
    "Patterson": "Third Avenue Courts",
    "Melrose": "Melrose Station Courts",
    "Highbridge Gardens": "Highbridge Bluff Towers",
    "Mitchel": "Willis Avenue Towers",
    "Forest": "Tinton Avenue Courts",
    "Saint Mary's Park": "St. Mary's Park Courts",
    "Adams": "Westchester Avenue Courts",
    "Morris I": "Claremont Parkway Towers",
    "Mill Brook": "Brook Avenue Courts",
    "Mckinley": "Boston Road Towers",
    "Polo Grounds Towers": "Harlem Bluff Towers",
    "Grant": "Morningside Avenue Towers",
    "Saint Nicholas": "St. Nicholas Avenue Courts",
    "Wagner": "Pleasant Avenue Towers",
    "Jefferson": "First Avenue Uptown Courts",
    "Washington": "Third Avenue Uptown Towers",
    "Taft": "Fifth Avenue North Towers",
    "King Towers": "Lenox Central Towers",
    "Smith": "Southbridge Slip Towers",
    "Baruch": "East River Drive Courts",
    "Van Dyke I": "Sutter Avenue Towers",
    "Brownsville": "Dumont Avenue Courts",
    "Howard": "Stone Avenue Towers",
    "Pink": "Linden Crescent Courts",
    "Cypress Hills": "Fountain Avenue Courts",
    "Breukelen": "Flatlands Bay Gardens",
    "Marcy": "Flushing Avenue Courts",
    "Sumner": "Myrtle Park Courts",
    "Gravesend": "Neptune Bay Towers",
    "Surfside Gardens": "Mermaid Boardwalk Towers",
    "Queensbridge North": "Vernon Bridge North Courts",
    "Queensbridge South": "Vernon Bridge South Courts",
    "Ravenswood": "21st Street River Courts",
    "Astoria": "Halletts Cove Courts",
    "Woodside": "Broadway Queens Courts",
    "Beach 41St Street-Beach Channel Drive": "Beach 41st Channel Courts",
    "Ocean Bay Apartments (Oceanside)": "Beach Channel Bay Towers",
    "Redfern": "Far Rockaway Point Courts",
    "Hammel": "Beach 84th Shore Courts",
    "Carleton Manor": "Rockaway Surf Courts",
}
_SITE_RE = re.compile(r"\s*\([^)]*\bsites?\)")
_LINE_RE = re.compile(r"^(BMT|IRT|IND)\s+")


def scrub_name(n: str) -> str:
    if n in PROJECT_RENAME:
        return PROJECT_RENAME[n]
    if n in RENAME:
        return RENAME[n]
    return _SITE_RE.sub("", n)


EXTRA_POIS = [
    # (type, name, desc, safe, anchor place, dx, dy)
    ("medical", "Uptown Medical Center", "Emergency room and paramedic dispatch", True, "Harlem", 60, 40),
    ("street", "Clothing shop, Fifth Avenue", "Streetwear and fashion retail", False, "Midtown", 40, 30),
    ("street", "Clothing shop, 125th Street", "Streetwear and fashion retail", False, "Harlem", -50, 30),
    ("street", "Clothing shop, Jackson Heights", "Budget fashion retail", False, "Jackson Heights", 40, 30),
    ("street", "Tattoo parlor, East Village", "Ink, piercings and art", False, "East Village", 30, 30),
    ("street", "Tattoo parlor, Bushwick", "Ink, piercings and art", False, "Bushwick", 30, 30),
    ("street", "Tattoo parlor, Fordham", "Ink, piercings and art", False, "Fordham", 30, 30),
    ("street", "Sneaker shop, Harlem", "Limited drops and resale", False, "Harlem", 70, -30),
    ("street", "Sneaker shop, Williamsburg", "Limited drops and resale", False, "Williamsburg", 30, 30),
    ("street", "Pawn shop, Fordham Road", "Quick cash for goods", False, "Fordham", -40, 30),
    ("street", "Pawn shop, Fulton Street", "Quick cash for goods", False, "Downtown Brooklyn", 40, 30),
    ("street", "Bail bonds office, Brooklyn courthouse", "Bail bonds and legal paperwork", True, "Downtown Brooklyn", -40, 30),
    ("cars", "Car wash, Northern Boulevard", "Wash, wax and detailing", False, "Astoria", -60, 30),
    ("cars", "Car wash, Bronx", "Wash, wax and detailing", False, "Mott Haven", 40, -30),
    ("police", "Police academy", "Recruit training grounds and firing range", True, "Long Island City", 40, 30),
    ("police", "Precinct, Astoria", "Queens precinct house", True, "Astoria", 40, -30),
    ("medical", "Queens Hospital, Elmhurst", "Emergency room and trauma center", True, "Jackson Heights", -60, -30),
]

NEW_PLACES = [("Rockaway Park", 40.5795, -73.8356), ("Far Rockaway", 40.6054, -73.7548),
              ("Hunts Point", 40.8094, -73.8836)]


# ------------------------------------------------------------------ land / hoods
class Landmass:
    """Island-aware point -> landmass id lookup."""

    def __init__(self, base: list):
        self.polys = [Polygon(list(zip(r["o"][0::2], r["o"][1::2]))).buffer(0) for r in base if r["k"] == "land"]
        self.tree = STRtree(self.polys)

    def id(self, x: float, y: float) -> int:
        p = Point(x, y)
        for i in self.tree.query(p, predicate="intersects"):
            return int(i)
        return int(self.tree.nearest(p))


class Hoods:
    def __init__(self, places: list, land: Landmass):
        self.places, self.land = places, land
        self.by_land: dict[int, list[int]] = defaultdict(list)
        for i, (_, x, y) in enumerate(places):
            self.by_land[land.id(x, y)].append(i)
        self.all = list(range(len(places)))

    def __call__(self, x: float, y: float) -> int:
        cand = self.by_land.get(self.land.id(x, y)) or self.all
        return min(cand, key=lambda i: (self.places[i][1] - x) ** 2 + (self.places[i][2] - y) ** 2)


# ------------------------------------------------------------------ 3. layers
def seam_lines(base: list) -> list:
    return [LineString(list(zip(r["c"][0::2], r["c"][1::2]))) for r in base if r["k"] == "seam" and len(r["c"]) >= 4]


def build_layers(base: list, blds: list, streets: list, tiles: list, land_geo, mixed: list[int],
                 hood: Hoods) -> list:
    poly = lambda c: Polygon(list(zip(c[0::2], c[1::2])))  # noqa: E731
    bp = [poly(b[2:]) for b in blds]
    btree = STRtree(bp)
    mixed_set = set(mixed)

    # property class: 0 other, 1 row, 2 apartment, 3 house, 4 project, 5 estate.
    cls = []
    for i, b in enumerate(blds):
        h, ty, g = b[0], b[1], bp[i]
        if ty == T_PROJ:
            cls.append(4)
            continue
        if ty == T_ESTATE:
            cls.append(5)
            continue
        if ty not in (T_RES, T_UNTAGGED) or h > 120:       # commercial / industrial / civic -> not housing
            cls.append(0)
            continue
        a = g.area
        detached = sum(1 for j in btree.query(g.buffer(2.5)) if j != i and bp[j].distance(g) < 2.5) == 0
        if h <= 12 and 50 <= a <= 260 and detached:
            cls.append(3)
        elif 6 <= h <= 20 and 45 <= a <= 260:
            cls.append(1)
        elif h > 20 or a > 260:
            cls.append(2)
        else:
            cls.append(0)

    # crew-block cells
    cells = []
    for t in tiles:
        cu, cv = to_uv(*t["gc"])
        cell = Polygon([from_uv(cu + a * PITCH / 2, cv + b * PITCH / 2) for a, b in [(-1, -1), (1, -1), (1, 1), (-1, 1)]]).intersection(land_geo)
        if cell.is_empty or cell.area < 2000:
            continue
        if cell.geom_type != "Polygon":
            cell = max(cell.geoms, key=lambda q: q.area)
        cells.append(cell)
    ctree = STRtree(cells)

    # storefronts: seam streets or wide interior streets, <= 18 m from the facade, max 6 per block
    lines = seam_lines(base) + [LineString(list(zip(s[1::2], s[2::2]))) for s in streets if s[0] >= 13 and len(s) >= 5]
    ltree = STRtree(lines)
    per_block: dict[int, list] = defaultdict(list)
    for i, b in enumerate(blds):
        h, ty, g = b[0], b[1], bp[i]
        if ty not in (T_RES, T_COM, T_UNTAGGED) or not (6 <= h <= 90) or not (45 <= g.area <= 4000):
            continue
        near = ltree.query(g, predicate="dwithin", distance=18.0)
        if len(near) == 0:
            continue
        rp = g.representative_point()
        hit = ctree.query(rp, predicate="within")
        if len(hit) == 0:
            continue
        best = min(near, key=lambda k: g.exterior.distance(lines[k]))
        p, _ = nearest_points(g.exterior, lines[best])
        rank = (0 if ty == T_COM else 1, g.exterior.distance(lines[best]), -g.area)
        per_block[int(hit[0])].append((rank, p.x, p.y))
    stores = []
    for cell_i in sorted(per_block):
        for _, x, y in sorted(per_block[cell_i])[:6]:
            stores.append({"k": "store", "x": round(x, 1), "y": round(y, 1), "nb": hood(x, y)})

    # crew blocks
    park_geom = unary_union([poly(r["o"]) for r in base if r["k"] == "area" and r["t"] in ("park", "wood", "cemetery")])
    store_pts = STRtree([Point(s["x"], s["y"]) for s in stores]) if stores else None
    blocks = []
    for cell in cells:
        inside = [i for i in btree.query(cell) if cell.contains(bp[i].representative_point())]
        c = [cls[i] for i in inside]
        tys = [blds[i][1] for i in inside]
        nstore = len(store_pts.query(cell)) if store_pts is not None else 0
        park_share = cell.intersection(park_geom).area / cell.area if park_geom.intersects(cell) else 0
        ncom = sum(1 for i in inside if blds[i][1] == T_COM and i not in mixed_set)
        if 4 in c:
            kind = "proj"
        elif 5 in c:
            kind = "estate"
        elif park_share > 0.5:
            kind = "park"
        elif not inside:
            kind = "open"
        elif tys.count(T_IND) > len(tys) / 2:
            kind = "ind"
        elif ncom >= 0.3 * len(tys):
            kind = "com"
        elif sum(1 for v in c if v in (1, 2, 3)) >= max(3, 0.6 * len(c)):
            kind = "res"
        else:
            kind = "mixed"
        o = []
        for x, y in list(cell.simplify(1).exterior.coords)[:-1]:
            o += [round(x, 1), round(y, 1)]
        blocks.append({"k": "block", "t": kind, "o": o, "nb": hood(cell.centroid.x, cell.centroid.y),
                       "res": sum(1 for v in c if v in (1, 2, 3)), "st": nstore})

    # per-neighbourhood table
    blank = lambda: {"store": 0, "row": 0, "apt": 0, "house": 0, "proj": 0, "estate": 0, "blocks": 0, "crew": 0}  # noqa: E731
    stats: dict[int, dict] = defaultdict(blank)
    name = {1: "row", 2: "apt", 3: "house", 4: "proj", 5: "estate"}
    for i in range(len(blds)):
        g = bp[i].centroid
        key = name.get(cls[i])
        if key:
            stats[hood(g.x, g.y)][key] += 1
    for s in stores:
        stats[s["nb"]]["store"] += 1
    for bl in blocks:
        stats[bl["nb"]]["blocks"] += 1
        if bl["t"] in ("res", "proj", "mixed"):
            stats[bl["nb"]]["crew"] += 1
    recs = [{"k": "names", "n": [p[0] for p in hood.places]}, {"k": "cls", "v": cls},
            {"k": "mixed", "v": sorted(mixed_set)}]
    recs += [{"k": "nbstat", "nb": k, **v} for k, v in sorted(stats.items())]
    return recs + stores + blocks


# ------------------------------------------------------------------ 4. terrain / country
def grade_map(h_m: np.ndarray, step: float) -> np.ndarray:
    """Max absolute slope to the 4-neighbours (rise / run) for every cell."""
    g = np.zeros_like(h_m)
    dx = np.abs(np.diff(h_m, axis=1)) / step
    dy = np.abs(np.diff(h_m, axis=0)) / step
    g[:, :-1] = np.maximum(g[:, :-1], dx)
    g[:, 1:] = np.maximum(g[:, 1:], dx)
    g[:-1] = np.maximum(g[:-1], dy)
    g[1:] = np.maximum(g[1:], dy)
    return g


def near_seam_mask(terrain: dict, seams: list, radius: float = 40.0) -> np.ndarray:
    nx, ny, step = terrain["nx"], terrain["ny"], terrain["step"]
    m = np.zeros((ny, nx), bool)
    r = int(math.ceil(radius / step))
    for ln in seams:
        for d in np.arange(0, ln.length + 5, 5.0):
            p = ln.interpolate(min(d, ln.length))
            ci, cj = int(round((p.x - terrain["x0"]) / step)), int(round((p.y - terrain["y0"]) / step))
            for j in range(max(0, cj - r), min(ny, cj + r + 1)):
                for i in range(max(0, ci - r), min(nx, ci + r + 1)):
                    if math.hypot(terrain["x0"] + i * step - p.x, terrain["y0"] + j * step - p.y) <= radius:
                        m[j, i] = True
    return m


def smooth3x3(a: np.ndarray, mask: np.ndarray, passes: int = 2) -> np.ndarray:
    a = a.copy()
    for _ in range(passes):
        p = np.pad(a, 1, mode="edge")
        avg = sum(p[1 + dj:1 + dj + a.shape[0], 1 + di:1 + di + a.shape[1]] for dj in (-1, 0, 1) for di in (-1, 0, 1)) / 9.0
        a = np.where(mask, avg, a)
    return a


def fix_terrain(rec: dict, seams: list) -> dict:
    ny, nx = rec["ny"], rec["nx"]
    h = np.array(rec["h"], float).reshape(ny, nx) * ELEVATION_SCALE
    mask = near_seam_mask(rec, seams, 40.0)
    h = smooth3x3(h, mask, 2)
    out = dict(rec)
    out["h"] = [int(round(v)) for v in h.ravel()]
    out["linkH"] = round(rec["linkH"] * ELEVATION_SCALE, 1)
    out["elevation_scale"] = ELEVATION_SCALE
    return out


class CountryGrid:
    def __init__(self, g: dict):
        self.g, self.h = g, np.array(g["h"], float).reshape(g["ny"], g["nx"])

    def at(self, x: float, y: float) -> float:
        g = self.g
        fi, fj = (x - g["x0"]) / g["step"], (y - g["y0"]) / g["step"]
        i, j = max(0, min(g["nx"] - 2, int(fi))), max(0, min(g["ny"] - 2, int(fj)))
        fx, fy = min(1, max(0, fi - i)), min(1, max(0, fj - j))
        H = self.h
        return float(H[j, i] * (1 - fx) * (1 - fy) + H[j, i + 1] * fx * (1 - fy) + H[j + 1, i] * (1 - fx) * fy + H[j + 1, i + 1] * fx * fy)

    def peak_near(self, x: float, y: float, r: float = 60.0) -> float:
        g = self.g
        best = self.at(x, y)
        for dx in np.arange(-r, r + 1, g["step"] / 2):
            for dy in np.arange(-r, r + 1, g["step"] / 2):
                best = max(best, self.at(x + dx, y + dy))
        return best


def fix_country(recs: list) -> list:
    cj = read_json(WORK / "country.json")
    S, (CX, CY), (AX, AY) = cj["s"], cj["real_c"], cj["anchor"]
    outline = Polygon(list(zip(cj["o"][0::2], cj["o"][1::2])))
    inner = outline.buffer(-15)
    grid = CountryGrid(next(r for r in recs if r["k"] == "grid"))   # original (unscaled) heights
    k = ELEVATION_SCALE

    def to_game(lat, lon):
        rx, ry = to_xy(lat, lon)
        return AX + (rx - CX) * S, AY + (ry - CY) * S

    out, seen_poi = [], set()
    roads = [r for r in recs if r["k"] == "croad"]
    for r in recs:
        r = json.loads(json.dumps(r))
        if r["k"] == "grid":
            r["h"] = [round(v * k, 2) for v in r["h"]]
        elif r["k"] == "cbld":
            r["b"][1] = round(r["b"][1] * k, 1)
        elif r["k"] == "croad":
            for i in range(2, len(r["c"]), 3):
                r["c"][i] = round(r["c"][i] * k, 1)
        elif r["k"] == "poi":
            if r["n"] in seen_poi:
                continue
            seen_poi.add(r["n"])
            r["z"] = round(r["z"] * k, 1)
        out.append(r)
    pois = {r["n"]: r for r in out if r["k"] == "poi"}

    sx, sy = to_game(41.3128, -74.0067)
    summit = pois["Mountain overlook (Bear Mountain summit)"]
    summit.update(x=round(sx, 1), y=round(sy, 1), z=round(grid.peak_near(sx, sy) * k + 0.5, 1))

    def add(name, desc, x, y):
        p = Point(x, y)
        if not inner.contains(p):
            x, y = inner.representative_point().x, inner.representative_point().y
        out.append({"k": "poi", "t": "country", "n": name, "d": desc, "x": round(x, 1), "y": round(y, 1),
                    "z": round(grid.at(x, y) * k + 0.5, 1)})

    lake = pois["Lake and fishing spot (Hessian Lake)"]
    cabin = pois.get("Cabin rentals")
    dirt = next((r for r in roads if r.get("dirt") and inner.contains(Point(r["c"][0], r["c"][1]))), None)
    wide = [r for r in roads if not r.get("dirt") and r["w"] >= 9 and inner.contains(Point(r["c"][0], r["c"][1]))]
    mid_summit = min(wide, key=lambda r: (r["c"][0] - sx) ** 2 + (r["c"][1] - sy) ** 2) if wide else None
    link = (cj["link"][2], cj["link"][3])
    hw = min(wide, key=lambda r: (r["c"][0] - link[0]) ** 2 + (r["c"][1] - link[1]) ** 2) if wide else None
    add("Hunting grounds", "Deer season, camps and tree stands",
        *((cabin["x"] + 60, cabin["y"] - 40) if cabin else (outline.centroid.x, outline.centroid.y)))
    add("Dirt trails", "Off-road trucks, dirt bikes and ATVs",
        *((dirt["c"][0], dirt["c"][1]) if dirt else (outline.centroid.x, outline.centroid.y)))
    add("Scenic mountain road", "Winding switchbacks for cruising and photos",
        *((mid_summit["c"][0], mid_summit["c"][1]) if mid_summit else (sx, sy)))
    add("Lakefront beach", "Swimming, sunbathing and boat rentals", lake["x"] + 45, lake["y"] + 35)
    add("Highway diner and gas", "Truckers, road trips and late-night meets",
        *((hw["c"][0], hw["c"][1]) if hw else link))
    return out


# ------------------------------------------------------------------ main
def snap_place(tiles: list, lat: float, lon: float) -> tuple[float, float, int]:
    t = min(tiles, key=lambda q: ((q["bbox"][0] + q["bbox"][2]) / 2 - lat) ** 2 + ((q["bbox"][1] + q["bbox"][3]) / 2 - lon) ** 2)
    return t["gc"][0], t["gc"][1], t["id"]


def untagged_pct(blds: list) -> float:
    return 100.0 * sum(1 for b in blds if b[1] == T_UNTAGGED) / max(1, len(blds))


def run(src: Path = DEFAULT_SRC, out: Path = DEFAULT_OUT, pluto: Path = DEFAULT_PLUTO) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    base = read_json(src / "city-base.json")
    blds = read_json(src / "city-buildings.json")
    streets = read_json(src / "city-streets.json")
    terrain = read_json(src / "city-terrain.json")
    country = read_json(src / "city-country.json")
    tiles = read_json(WORK / "tiles_v6.json")
    land_geo = shape(read_json(WORK / "land_game_v6.geojson")).buffer(0)

    # 1. PLUTO
    grid = load_pluto_grid(pluto)
    blds, mixed = classify_buildings(blds, tiles, grid)
    del grid

    land = Landmass(base)
    meta = next(r for r in base if r["k"] == "meta")

    # 2. bridges
    bridges = dedupe_bridges([r for r in base if r["k"] == "bridge"])
    reaim_marine_parkway(bridges, land.polys)
    new_base, placed = [], False
    for r in base:
        if r["k"] == "bridge":
            if not placed:
                new_base.extend(bridges)
                placed = True
            continue
        new_base.append(r)
    base = new_base

    # 5. scrub + new POIs
    for r in base:
        if r["k"] == "lm":
            r.pop("real", None)
        elif r["k"] in ("poi", "proj"):
            r["n"] = scrub_name(r["n"])
        elif r["k"] in ("el", "bridge", "tunnel"):
            r["n"] = _LINE_RE.sub("", r["n"])
    for t in meta.get("tallest", []):
        t.pop("real", None)

    # 3. places
    for n, lat, lon in NEW_PLACES:
        x, y, tid = snap_place(tiles, lat, lon)
        i = max(j for j, r in enumerate(base) if r["k"] == "place")
        base.insert(i + 1, {"k": "place", "n": n, "x": round(x, 1), "y": round(y, 1), "tile": tid})
    places = [(r["n"], r["x"], r["y"]) for r in base if r["k"] == "place"]
    pmap = {n: (x, y) for n, x, y in places}
    hood = Hoods(places, land)

    for t, n, d, safe, anchor, dx, dy in EXTRA_POIS:
        ax, ay = pmap[anchor]
        base.append({"k": "poi", "t": t, "n": n, "x": round(ax + dx, 1), "y": round(ay + dy, 1), "safe": safe, "d": d})
    for r in base:
        if r["k"] == "proj":
            r["hood"] = places[hood(r["x"], r["y"])][0]

    layers = build_layers(base, blds, streets, tiles, land_geo, mixed, hood)

    # 4. terrain + country
    terrain_out = [fix_terrain(next(r for r in terrain if r["k"] == "terrain"), seam_lines(base))]
    country_out = fix_country(country)

    # 6. meta
    stores = [r for r in layers if r["k"] == "store"]
    meta.update(version=7, buildings=len(blds), pois=sum(1 for r in base if r["k"] == "poi"),
                bridges=len(bridges), places=len(places), landmarks=sum(1 for r in base if r["k"] == "lm"),
                storefronts=len(stores), untaggedPct=round(untagged_pct(blds), 2), elevationScale=ELEVATION_SCALE,
                countryPois=sum(1 for r in country_out if r["k"] == "poi"))

    write_records(out / "city-base.json", base)
    write_records(out / "city-buildings.json", blds)
    write_records(out / "city-streets.json", streets)
    write_records(out / "city-terrain.json", terrain_out)
    write_records(out / "city-country.json", country_out)
    write_records(out / "city-layers.json", layers)
    kinds: dict[str, int] = defaultdict(int)
    for r in layers:
        if r["k"] == "block":
            kinds[r["t"]] += 1
    summary = {"untagged_pct": meta["untaggedPct"], "bridges": len(bridges), "storefronts": len(stores),
               "blocks": dict(kinds), "pois": meta["pois"], "country_pois": meta["countryPois"]}
    print(json.dumps(summary))
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--src", type=Path, default=DEFAULT_SRC)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--pluto", type=Path, default=DEFAULT_PLUTO)
    a = ap.parse_args()
    run(a.src, a.out, a.pluto)
