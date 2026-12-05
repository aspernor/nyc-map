"""NYC Ground & Material Grammar: one rule set for every Wave-1 slot (no slot ids anywhere in here).

Inputs are public data only:
- road class (OSM `highway`) and roadbed polygons;
- tax lots (NYC Digital Tax Map, BBL) with the PLUTO building class;
- building footprints;
- 6-inch NYC Land Cover (grass / soil / canopy-resolved lawn), which casts the per-parcel green vote.

Outputs:
- `street_band`: the frontage-aware public sidewalk strip that always stays concrete;
- `partition_lots`: typed ground polygons per parcel (yard turf, beds, walkways, driveways, patios,
  campus lawns, play yards, plazas, parking, aprons, vacant dirt/gravel), procedural lot edges (mowing
  curbs, low iron fences, knee rails) and native plant/fence placements;
- `tree_pit_rect`: the 1.2 x 1.8 m curbside tree pit;
- `facade_material` / `roof_material`: every Studio facade and roof colour name mapped to a shared PBR
  material (the per-family tints are baked into albedo variants that share their parent's normal/spec
  maps: RAGE `colours0` carries ambient occlusion, not a diffuse tint);
- `SURFACE_KIND_STYLE`: every atlas `surface_kind` mapped to a ground material.

Ground kinds render through `GROUND_KINDS` (material, z above the pad, whether grass batches may grow).
"""
from __future__ import annotations

import math
import re
from typing import Any, Iterable

from src.gis.panel_slots import PANEL_SLOT_M, fitted_panel_rows, gate_row, stable_pick

# --------------------------------------------------------------------------------------------------
# Streets
# --------------------------------------------------------------------------------------------------

ROAD_CLASS_BY_HIGHWAY: dict[str, str] = {
    "residential": "local", "living_street": "local", "service": "local", "unclassified": "local",
    "road": "local",
    "tertiary": "arterial", "tertiary_link": "arterial", "secondary": "arterial", "secondary_link": "arterial",
    "primary": "arterial", "primary_link": "arterial", "trunk": "arterial", "trunk_link": "arterial",
    "motorway": "highway", "motorway_link": "highway",
}
# Public sidewalk (curb -> concrete edge) by street class. Local residential streets keep a narrow walk so
# front setbacks read as yards; avenues/arterials and zero-setback commercial frontage are concrete to the wall.
SIDEWALK_W_M: dict[str, float] = {"local": 2.4, "arterial": 4.0, "commercial": 4.0, "highway": 0.0}
COMMERCIAL_FRONTAGE_SHARE = 0.5  # a local street segment fronted >= 50% by commercial lots is a commercial corridor
FRONTAGE_REACH_M = 8.0


def road_class(highway: str) -> str | None:
    return ROAD_CLASS_BY_HIGHWAY.get(str(highway or "").strip().lower())


# --------------------------------------------------------------------------------------------------
# Lot families (PLUTO building class)
# --------------------------------------------------------------------------------------------------

_FAMILY_RULES: tuple[tuple[str, str], ...] = (
    (r"^(A\d|B\d|C[0-3])$", "res_lowrise"),
    (r"^(D3|D6)$", "campus"),
    (r"^(C1|C4|C7|D1)$", "court"),       # C1 already matched res_lowrise above; kept for the doc table
    (r"^W\d$", "school"),
    (r"^[MIYPNQ]\w?$", "institutional"),
    (r"^(G6|G7)$", "parking"),
    (r"^(G[1-4]|E\w|F\w)$", "industrial"),
    (r"^(V0|V1)$", "vacant"),
    (r"^(K\w|S\w|O\w|H\w)$", "commercial"),
)
COMMERCIAL_CLASS_RE = re.compile(r"^(K\w|S\w|C7|O\w|H\w)$")
COURT_REAR_CLASSES = ("C1",)


def lot_family(bldgclass: str) -> str:
    cls = str(bldgclass or "").strip().upper()
    for pat, fam in _FAMILY_RULES:
        if re.match(pat, cls):
            return fam
    return "other"


# --------------------------------------------------------------------------------------------------
# Ground kinds -> material / z / grass
# --------------------------------------------------------------------------------------------------

Z_PAVED = 0.15
Z_GREEN = 0.04
GROUND_KINDS: dict[str, dict[str, Any]] = {
    "walkway":          {"material": "Ground_Concrete",     "z": Z_PAVED, "grass": False},
    "driveway":         {"material": "Ground_YardPaving",   "z": Z_PAVED, "grass": False},
    "patio":            {"material": "Ground_Concrete",     "z": Z_PAVED, "grass": False},
    "front_paved":      {"material": "Ground_Concrete",     "z": Z_PAVED, "grass": False},
    "rear_paved":       {"material": "Ground_YardPaving",   "z": Z_PAVED, "grass": False},
    "front_turf":       {"material": "Ground_Yard_Turf",    "z": Z_GREEN, "grass": True},
    "front_bed":        {"material": "Ground_Dirt_Mulch",   "z": Z_GREEN, "grass": False},
    "rear_turf":        {"material": "Ground_Yard_Turf",    "z": Z_GREEN, "grass": True},
    "campus_lawn":      {"material": "Ground_Lawn",         "z": Z_GREEN, "grass": True},
    "campus_walk":      {"material": "Ground_HexPaver",     "z": Z_PAVED, "grass": False, "on": "paved"},
    "grounds_paved":    {"material": "Ground_YardPaving",   "z": Z_PAVED, "grass": False, "on": "paved"},
    "court_paved":      {"material": "Ground_Parking",      "z": Z_PAVED, "grass": False},
    "play_yard":        {"material": "Surface_Court_Asphalt", "z": Z_PAVED, "grass": False, "on": "paved"},
    "entry_plaza":      {"material": "Ground_Concrete",     "z": Z_PAVED, "grass": False, "on": "paved"},
    "lot_parking":      {"material": "Ground_Parking",      "z": Z_PAVED, "grass": False},
    "apron":            {"material": "Ground_Concrete",     "z": Z_PAVED, "grass": False},
    "storefront_apron": {"material": "Ground_Concrete",     "z": Z_PAVED, "grass": False},
    "vacant_dirt":      {"material": "Ground_Dirt_Mulch",   "z": Z_GREEN, "grass": True},   # weeds
    "vacant_gravel":    {"material": "Ground_Gravel",       "z": Z_GREEN, "grass": False},
    "shore_riprap":     {"material": "Ground_Riprap_Shore", "z": Z_GREEN, "grass": False},
}
# "on": "paved" kinds only re-label ground that is already paved: never pave over existing park / lawn ground
PAVED_ONLY_KINDS = tuple(k for k, v in GROUND_KINDS.items() if v.get("on") == "paved")
GREEN_KINDS = tuple(k for k, v in GROUND_KINDS.items() if v["z"] == Z_GREEN)
PAVED_KINDS = tuple(k for k, v in GROUND_KINDS.items() if v["z"] == Z_PAVED)
NO_GRASS_GREEN_KINDS = tuple(k for k in GREEN_KINDS if not GROUND_KINDS[k]["grass"])

# Edge styles (procedural geometry in the slice build)
EDGE_STYLES: dict[str, dict[str, float]] = {
    "mow_curb":       {"z0": -0.01, "z1": 0.15 + 0.02, "width": 0.12},   # +0.10..0.13 above the lawn
    "low_iron_fence": {"z0": 0.15, "height": 0.95, "picket_m": 0.22},
    "picket_fence":   {"z0": 0.15, "height": 1.10, "picket_m": 0.12},   # detached houses (native picket panels)
    "knee_rail":      {"z0": 0.04, "height": 0.80, "post_m": 2.4},
    "play_curb":      {"z0": -0.01, "z1": 0.16, "width": 0.15},          # +10 cm around EPDM pads
}

# Residential front yards
WALKWAY_W_M = 1.4
DRIVEWAY_MIN_W_M = 2.5
DRIVEWAY_MAX_W_M = 3.0
FRONT_PLANTED_MIN_M = 1.2
FRONT_SHRUB_MIN_M = 2.2
FRONT_TREE_MIN_M = 4.0
FRONT_MIN_SETBACK_M = 0.3
PATIO_DEPTH_M = 1.75
REAR_GREEN_VOTE = 0.30
COURT_GREEN_VOTE = 0.35
FRONT_GREEN_VOTE = 0.25
LARGE_LOT_OPEN_M2 = 1500.0  # bigger parcels follow the land cover organically (no whole-parcel vote)
ACCESSORY_MAX_AREA_M2 = 45.0  # detached garage / shed on a residential lot -> the driveway runs to it
STALL_W_M = 2.6
STALL_D_M = 5.4
LOT_EDGE_MIN_M = 0.6
SPUR_MIN_M = 2.5
SHRUB_SOCKET = "front_shrub_ny"
SHRUB_SCALE = 0.45  # prop_bush_neat_05 is a 3.4 m park shrub; front-yard shrubs read at ~1.5 m
HEDGE_SOCKETS = (("front_hedge_b_ny", 0.6), ("front_hedge_a_ny", 0.4))
HEDGE_SCALE = 0.6  # prop_bush_neat_04 3.15 m -> 1.9 m clipped hedge blocks along the front fence
HEDGE_MIN_SCALE = 0.35  # short yard pieces (a 6 m row-house lot split by its walkway) get smaller blocks
HEDGE_MODEL_LEN_M = 3.15  # prop_bush_neat_04 / _03 long axis at scale 1 (local Y)
HEDGE_SETBACK_M = 1.0  # hedge centre line inside the front fence (the iron panels stay readable in front)
HEDGE_LOT_SHARE = 0.4  # share of attached front yards with a clipped hedge row (the rest: a shrub or two)
# Native front-yard fences (street side of residential lots; engine-agnostic sockets, see panel_slots)
FRONT_FENCE_ATTACHED = (("front_yard_iron_ny", 0.55), ("front_yard_green_iron_ny", 0.25), ("front_yard_iron_curb_ny", 0.20))
FRONT_GATE_FOR = {"front_yard_iron_ny": "front_yard_iron_gate_ny", "front_yard_green_iron_ny": "front_yard_green_gate_ny",
                  "front_yard_iron_curb_ny": "front_yard_iron_gate_ny", "front_yard_picket_ny": "front_yard_iron_gate_ny"}
DETACHED_PICKET_SHARE = 0.35
NATIVE_EDGE_Z = 0.17  # fences stand on the mowing curb (EDGE_STYLES mow_curb z1)
# Rear yards of detached houses: privacy fences (chain-link keeps a share)
REAR_PRIVACY_MIX = (("yard_privacy_wood_ny", 0.35), ("yard_privacy_wood_alt_ny", 0.20), ("yard_privacy_white_ny", 0.15),
                    ("yard_privacy_lattice_ny", 0.10), ("yard_fence_ny", 0.20))
DETACHED_CLASS_RE = re.compile(r"^(A[0-46-9]|B[1-3])$")  # one/two-family detached & semi-detached (A5 = attached)
VACANT_FENCE_MIX = (("vacant_plywood_wide_ny", 0.45), ("vacant_plywood_fence_ny", 0.25), ("vacant_corrugated_fence_ny", 0.30))
PARKING_BOOTH_MIN_M2 = 1500.0
SCHOOL_GATE_SOCKET = "court_gate_double_ny"
SCHOOL_GATE_MIN_RUN_M = 6.0
YARD_TREE_SOCKET = "tree_birch_ny"
LOT_FENCE_SOCKET = "yard_fence_ny"
LOT_FENCE_PANEL_M = 2.06

# Curbside tree pits
TREE_PIT_ALONG_M = 1.8
TREE_PIT_ACROSS_M = 1.2
Z_TREE_PIT = 0.12


def tree_pit_rect(x: float, y: float, ux: float, uy: float) -> list[tuple[float, float]]:
    """1.2 x 1.8 m pit, long side along the curb direction (ux, uy)."""
    n = math.hypot(ux, uy) or 1.0
    ux, uy = ux / n, uy / n
    vx, vy = -uy, ux
    a, c = 0.5 * TREE_PIT_ALONG_M, 0.5 * TREE_PIT_ACROSS_M
    return [(x + sa * a * ux + sc * c * vx, y + sa * a * uy + sc * c * vy)
            for sa, sc in ((-1, -1), (1, -1), (1, 1), (-1, 1))]


# --------------------------------------------------------------------------------------------------
# Frontage-aware street band
# --------------------------------------------------------------------------------------------------

def street_band(roads: Iterable[dict[str, Any]], roadbeds_u: Any, lots: list[dict[str, Any]] | None = None) -> tuple[Any, dict[str, Any]]:
    """Concrete public sidewalk strip: every roadbed piece grown by its class width (local 2.4 m,
    arterial / commercial corridor 4.0 m). Returns (band polygon incl. the roadbed, stats)."""
    from shapely.geometry import LineString, Polygon
    from shapely.ops import unary_union

    stats: dict[str, Any] = {"segments": {}, "commercial_corridors": 0}
    if roadbeds_u is None or roadbeds_u.is_empty:
        return Polygon(), stats
    comm = [lt["poly"] for lt in (lots or []) if COMMERCIAL_CLASS_RE.match(str(lt.get("bldgclass") or "").upper())]
    comm_u = unary_union(comm) if comm else Polygon()
    pieces = [roadbeds_u.buffer(SIDEWALK_W_M["local"], join_style=2)]
    for rd in roads:
        cls = road_class(rd.get("highway"))
        pts = rd.get("pts") or []
        if cls in (None, "highway") or len(pts) < 2 or rd.get("tunnel"):
            continue
        line = LineString([(float(p[0]), float(p[1])) for p in pts])
        half = 0.5 * float(rd.get("width_m") or 9.0)
        bed = roadbeds_u.intersection(line.buffer(half + 1.0, cap_style=2))
        if bed.is_empty:
            continue
        w_cls = cls
        if cls == "local" and not comm_u.is_empty:
            reach = line.buffer(half + FRONTAGE_REACH_M, cap_style=2)
            fr = [lt for lt in (lots or []) if lt["poly"].intersects(reach)]
            tot = sum(lt["poly"].intersection(reach).area for lt in fr)
            com = comm_u.intersection(reach).area
            if tot > 0 and com / tot >= COMMERCIAL_FRONTAGE_SHARE:
                w_cls = "commercial"
                stats["commercial_corridors"] += 1
        stats["segments"][w_cls] = stats["segments"].get(w_cls, 0) + 1
        w = SIDEWALK_W_M[w_cls]
        if w > SIDEWALK_W_M["local"]:
            pieces.append(bed.buffer(w, join_style=2))
    band = unary_union(pieces).buffer(0)
    return band, stats


# --------------------------------------------------------------------------------------------------
# Per-parcel partition
# --------------------------------------------------------------------------------------------------

def _polys(g: Any) -> list[Any]:
    if g is None or g.is_empty:
        return []
    if g.geom_type == "Polygon":
        return [g]
    return [p for p in getattr(g, "geoms", []) if p.geom_type == "Polygon"]


def _clean_poly(g: Any, min_area: float = 1.0) -> Any:
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    ps = [p for p in _polys(g.buffer(0)) if p.area >= min_area] if g is not None and not g.is_empty else []
    return unary_union(ps) if ps else Polygon()


def _frontage_frame(lot: Any, street_u: Any) -> tuple[Any, tuple[float, float], tuple[float, float], tuple[float, float]] | None:
    """(frontage lines, origin, u along street, n into the lot) from the lot's longest street-facing side."""
    from shapely.geometry import LineString

    ring = list(lot.exterior.coords)
    best = None
    for (ax, ay), (bx, by) in zip(ring[:-1], ring[1:]):
        seg = LineString([(ax, ay), (bx, by)])
        if seg.length < 1.0:
            continue
        mid = seg.interpolate(0.5, normalized=True)
        d = mid.distance(street_u)
        if d <= 1.5 and (best is None or seg.length > best[0]):
            best = (seg.length, (ax, ay), (bx, by))
    if best is None:
        return None
    (ax, ay), (bx, by) = best[1], best[2]
    L = math.hypot(bx - ax, by - ay)
    ux, uy = (bx - ax) / L, (by - ay) / L
    nx, ny = -uy, ux
    c = lot.centroid
    if (c.x - ax) * nx + (c.y - ay) * ny < 0:
        nx, ny = -nx, -ny
    front_lines = lot.exterior.intersection(street_u.buffer(1.5))
    return front_lines, (ax, ay), (ux, uy), (nx, ny)


def _uv(p: tuple[float, float], o: tuple[float, float], u: tuple[float, float], n: tuple[float, float]) -> tuple[float, float]:
    dx, dy = p[0] - o[0], p[1] - o[1]
    return dx * u[0] + dy * u[1], dx * n[0] + dy * n[1]


def _rect(o, u, n, u0: float, u1: float, n0: float, n1: float):
    from shapely.geometry import Polygon

    def P(a, b):
        return (o[0] + a * u[0] + b * n[0], o[1] + a * u[1] + b * n[1])
    return Polygon([P(u0, n0), P(u1, n0), P(u1, n1), P(u0, n1)])


def _vote(region: Any, green_u: Any) -> float:
    if region is None or region.is_empty or region.area < 1e-6 or green_u is None or green_u.is_empty:
        return 0.0
    return float(region.intersection(green_u).area / region.area)


def _fence_rows(lines: list[tuple[tuple[float, float], tuple[float, float]]], source: str) -> list[dict[str, Any]]:
    """Native chain-link panels (vanilla panel pivots at its start, local +X along the run)."""
    rows = []
    for li, (a, b) in enumerate(lines):
        seg = math.hypot(b[0] - a[0], b[1] - a[1])
        n = int(seg // LOT_FENCE_PANEL_M)
        if n == 0:
            continue
        ux, uy = (b[0] - a[0]) / seg, (b[1] - a[1]) / seg
        hdg = (math.degrees(math.atan2(-ux, uy)) + 90.0) % 360.0
        start = 0.5 * (seg - n * LOT_FENCE_PANEL_M)
        for k in range(n):
            d = start + k * LOT_FENCE_PANEL_M
            rows.append({"socket": LOT_FENCE_SOCKET, "xy_nu": [round(a[0] + ux * d, 2), round(a[1] + uy * d, 2)],
                         "heading_deg": round(hdg, 1), "z_offset_m": Z_PAVED, "source": f"{source}:{li}:{k}"})
    return rows


def _perimeter_fence(lot: Any, bldg: Any, street_u: Any, gap_at: Any = None) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Straight lot-line runs clear of building walls (+0.4 m) and of an optional entrance gap."""
    from shapely.geometry import LineString

    lines = lot.exterior.simplify(0.3)
    cut = [g for g in (bldg.buffer(0.4) if bldg is not None and not bldg.is_empty else None, gap_at) if g is not None and not g.is_empty]
    for g in cut:
        lines = lines.difference(g)
    out = []
    for ln in getattr(lines, "geoms", [lines]):
        if not isinstance(ln, LineString):
            continue
        cs = list(ln.coords)
        for a, b in zip(cs[:-1], cs[1:]):
            if math.hypot(b[0] - a[0], b[1] - a[1]) >= SPUR_MIN_M:
                out.append(((a[0], a[1]), (b[0], b[1])))
    return out


def _curb_parallel(a: tuple[float, float], b: tuple[float, float], road_u: Any, max_dot: float = 0.5) -> bool:
    """True when the run a->b lies along the curb: its direction is near-perpendicular to the direction from its
    midpoint to the nearest roadbed (the prop-orientation audit's `curb_parallel` test, same reference)."""
    from shapely.geometry import Point
    from shapely.ops import nearest_points

    if road_u is None or road_u.is_empty:
        return True
    L = math.hypot(b[0] - a[0], b[1] - a[1])
    if L < 1e-6:
        return False
    m = Point(0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]))
    q = nearest_points(road_u, m)[0]
    d = m.distance(q)
    if d < 1e-3:
        return False  # the run lies in the roadbed
    return abs(((b[0] - a[0]) * (q.x - m.x) + (b[1] - a[1]) * (q.y - m.y)) / (L * d)) <= max_dot


def _street_fence(lot: Any, bldg: Any, street_u: Any, road_u: Any = None) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    """Straight runs of the lot line that face the street (within 1.5 m of the street band), curb-parallel only."""
    from shapely.geometry import LineString

    lines = lot.exterior.simplify(0.3).intersection(street_u.buffer(1.5))
    if bldg is not None and not bldg.is_empty:
        lines = lines.difference(bldg.buffer(0.4))
    from shapely.geometry import Point

    out = []
    for ln in getattr(lines, "geoms", [lines]):
        if isinstance(ln, LineString):
            cs = list(ln.coords)
            for a, b in zip(cs[:-1], cs[1:]):
                seg = math.hypot(b[0] - a[0], b[1] - a[1])
                # parallel to the curb only (lot lines inside the band measure 0 m at both ends, so test direction)
                if seg < SPUR_MIN_M:
                    continue
                if road_u is not None and not road_u.is_empty:
                    ok = _curb_parallel(a, b, road_u)
                else:  # no carriageway layer: the distance to the street barely changes along the run
                    ok = abs(Point(a).distance(street_u) - Point(b).distance(street_u)) <= 0.3 * seg
                if ok:
                    out.append(((a[0], a[1]), (b[0], b[1])))
    return out


def _stall_lines(area: Any, o, u, n, n_front: float) -> list[list[list[float]]]:
    """White stall lines: rows of 2.6 m stalls along the lot's back and side edges (perpendicular to them)."""
    from shapely.geometry import LineString

    out = []
    for p in _polys(area):
        mrr = p.minimum_rotated_rectangle
        cs = list(mrr.exterior.coords)[:4]
        edges = sorted(((math.hypot(cs[(i + 1) % 4][0] - cs[i][0], cs[(i + 1) % 4][1] - cs[i][1]), i) for i in range(4)), reverse=True)
        for _, i in edges[:2]:  # both long sides
            a, b = cs[i], cs[(i + 1) % 4]
            L = math.hypot(b[0] - a[0], b[1] - a[1])
            if L < 2 * STALL_W_M:
                continue
            ex, ey = (b[0] - a[0]) / L, (b[1] - a[1]) / L
            c = mrr.centroid
            ix, iy = -ey, ex
            if (c.x - a[0]) * ix + (c.y - a[1]) * iy < 0:
                ix, iy = -ix, -iy
            k = 1
            while k * STALL_W_M < L - 0.5:
                sx, sy = a[0] + ex * k * STALL_W_M, a[1] + ey * k * STALL_W_M
                ln = LineString([(sx + ix * 0.2, sy + iy * 0.2), (sx + ix * STALL_D_M, sy + iy * STALL_D_M)])
                cl = ln.intersection(p.buffer(-0.3))
                if isinstance(cl, LineString) and cl.length >= 3.0:
                    out.append([[round(x, 2), round(y, 2)] for x, y in cl.coords])
                k += 1
    return out


def _hedge_row(fy: Any, o, u, n, band_depth: float, l_u0: float, l_u1: float, source: str, key: str) -> list[dict[str, Any]]:
    """Clipped hedge blocks on a line `HEDGE_SETBACK_M` inside the front fence of an attached house."""
    from shapely.geometry import LineString

    n_h = band_depth + HEDGE_SETBACK_M
    line = LineString([(o[0] + (l_u0 - 5) * u[0] + n_h * n[0], o[1] + (l_u0 - 5) * u[1] + n_h * n[1]),
                       (o[0] + (l_u1 + 5) * u[0] + n_h * n[0], o[1] + (l_u1 + 5) * u[1] + n_h * n[1])])
    inner = fy.buffer(-0.45)
    if inner.is_empty:
        return []
    cut = line.intersection(inner)
    sock = stable_pick(f"hedge:{key}", HEDGE_SOCKETS)
    hdg = round(math.degrees(math.atan2(-u[0], u[1])) % 360.0, 1)  # hedge long axis (local +Y) along the street
    rows = []
    for ln in getattr(cut, "geoms", [cut]):
        if ln.is_empty or ln.geom_type != "LineString" or ln.length < HEDGE_MIN_SCALE * HEDGE_MODEL_LEN_M:
            continue
        k_n = max(1, round(ln.length / (HEDGE_SCALE * HEDGE_MODEL_LEN_M)))
        sc = round(min(HEDGE_SCALE, ln.length / (k_n * HEDGE_MODEL_LEN_M)), 3)
        for k in range(k_n):
            p = ln.interpolate((k + 0.5) * ln.length / k_n)
            rows.append({"socket": sock, "xy_nu": [round(p.x, 2), round(p.y, 2)], "heading_deg": hdg,
                         "z_offset_m": Z_GREEN, "scale": sc, "source": f"{source}:{k}"})
    return rows


def _split_for_gate(runs: list[tuple[tuple[float, float], tuple[float, float]]], street_u: Any, socket: str,
                    source: str) -> tuple[list[tuple[tuple[float, float], tuple[float, float]]], list[dict[str, Any]]]:
    """Open a gate in the middle of the run nearest the street (school play yards: double chain-link gate)."""
    from shapely.geometry import Point

    from src.gis.panel_slots import PANEL_SLOT_M

    if not runs or street_u is None or street_u.is_empty:
        return runs, []
    L = PANEL_SLOT_M[socket]
    cands = [(Point(0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])).distance(street_u), i) for i, (a, b) in enumerate(runs)
             if math.hypot(b[0] - a[0], b[1] - a[1]) >= SCHOOL_GATE_MIN_RUN_M]
    if not cands:
        return runs, []
    _d, i = min(cands)
    a, b = runs[i]
    seg = math.hypot(b[0] - a[0], b[1] - a[1])
    ux, uy = (b[0] - a[0]) / seg, (b[1] - a[1]) / seg
    m = (0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]))
    g0 = (m[0] - ux * 0.5 * L, m[1] - uy * 0.5 * L)
    g1 = (m[0] + ux * 0.5 * L, m[1] + uy * 0.5 * L)
    out = runs[:i] + [(a, g0), (g1, b)] + runs[i + 1:]
    return out, [gate_row(m, (ux, uy), socket, source=source, z_offset_m=Z_PAVED)]


def _parking_entrance(open_: Any, c: Any, u: tuple[float, float], n: tuple[float, float], source: str) -> list[dict[str, Any]]:
    """Arm barrier across the lot entrance gap (+ a booth beside it on large lots)."""
    from shapely.geometry import Point

    from src.gis.panel_slots import PANEL_SLOT_M

    inside = (c.x + n[0] * 1.2, c.y + n[1] * 1.2)
    rows = [gate_row(inside, u, "parking_arm_barrier_ny", source=f"{source}:arm", z_offset_m=Z_PAVED)]
    if open_.area >= PARKING_BOOTH_MIN_M2:
        half = 0.5 * PANEL_SLOT_M["parking_arm_barrier_ny"]
        bx, by = inside[0] + u[0] * (half + 2.2) + n[0] * 1.4, inside[1] + u[1] * (half + 2.2) + n[1] * 1.4
        if open_.buffer(-1.5).contains(Point(bx, by)):
            rows.append({"socket": "parking_booth_ny", "xy_nu": [round(bx, 2), round(by, 2)], "heading_deg": 0.0,
                         "front_dir_nu": [round(-u[0], 4), round(-u[1], 4)], "z_offset_m": Z_PAVED, "source": f"{source}:booth"})
    return rows


def native_front_fence_rows(edges: list[dict[str, Any]], kinds: dict[str, Any], lot_styles: list[tuple[Any, str]],
                            street_band_u: Any) -> list[dict[str, Any]]:
    """Street-side `low_iron_fence` / `picket_fence` lot edges -> native front-yard fence panels standing on a
    mowing curb, plus a gate where the lot's walkway meets the street. Converted edges are re-styled to
    `mow_curb` (the curb stays procedural) and tagged `native` so the slice builder draws no mesh fence."""
    from shapely.geometry import LineString, MultiLineString, Point
    from shapely.ops import linemerge
    from shapely.strtree import STRtree

    if not edges or not lot_styles:
        return []
    tree = STRtree([p for p, _ in lot_styles])
    groups: dict[int, list[Any]] = {}
    for ed in edges:
        if ed.get("style") not in ("low_iron_fence", "picket_fence"):
            continue
        mid = Point(0.5 * (ed["a"][0] + ed["b"][0]), 0.5 * (ed["a"][1] + ed["b"][1]))
        li = next((int(i) for i in tree.query(mid.buffer(1.0)) if lot_styles[int(i)][0].buffer(1.0).contains(mid)), None)
        if li is None:
            continue
        groups.setdefault(li, []).append(LineString([ed["a"], ed["b"]]))
        ed["native"] = ed["style"]
        ed["style"] = "mow_curb"
    rows: list[dict[str, Any]] = []
    walk_u = kinds.get("walkway")
    street_side = street_band_u.buffer(0.35) if street_band_u is not None and not street_band_u.is_empty else None
    for li, lines in sorted(groups.items()):
        poly, style = lot_styles[li]
        key = f"{poly.centroid.x:.1f},{poly.centroid.y:.1f}"
        sock = "front_yard_picket_ny" if style == "picket_fence" else stable_pick(f"front:{key}", FRONT_FENCE_ATTACHED)
        merged = linemerge(MultiLineString(lines)) if len(lines) > 1 else lines[0]
        for gi, ln in enumerate(getattr(merged, "geoms", [merged])):
            cs = list(ln.simplify(0.25).coords)
            for si, (a, b) in enumerate(zip(cs[:-1], cs[1:])):
                rows += fitted_panel_rows(a, b, sock, source=f"ground_grammar:front_fence:{key}:{gi}:{si}", z_offset_m=NATIVE_EDGE_Z)
        if walk_u is None or walk_u.is_empty or street_side is None:
            continue
        w = walk_u.intersection(poly.buffer(0.5))
        for wi, wp in enumerate(_polys(w)):
            end = wp.boundary.intersection(street_side)
            if end.is_empty or end.length < 0.8:
                continue
            seg = max((g for g in getattr(end, "geoms", [end]) if g.geom_type == "LineString"), key=lambda g: g.length, default=None)
            if seg is None:
                continue
            c0, c1 = seg.coords[0], seg.coords[-1]
            dl = math.hypot(c1[0] - c0[0], c1[1] - c0[1])
            if dl < 0.8:
                continue
            ctr = seg.interpolate(0.5, normalized=True)
            rows.append(gate_row((ctr.x, ctr.y), (c1[0] - c0[0], c1[1] - c0[1]), FRONT_GATE_FOR[sock],
                                 source=f"ground_grammar:front_gate:{key}:{wi}", z_offset_m=NATIVE_EDGE_Z))
    return rows


def partition_lots(
    lots: list[dict[str, Any]],
    *,
    buildings_u: Any,
    street_band_u: Any,
    green_u: Any,
    lawn_u: Any = None,
    accessory_u: Any = None,
    roadbeds_u: Any = None,
) -> dict[str, Any]:
    """Typed ground polygons per parcel.

    `lots`: [{'bbl', 'poly', 'bldgclass'}]; `buildings_u`: footprints; `street_band_u`: roadbeds + the
    frontage-aware sidewalk strip (`street_band`); `green_u`: land-cover grass + soil + canopy-resolved
    lawn (the per-parcel vote); `lawn_u`: land-cover lawn (organic campus lawn shapes); `accessory_u`:
    small accessory buildings (garages / sheds) the driveway runs to. `roadbeds_u`: carriageways (street fences run along the
    curb, never towards it).

    Returns {'kinds': {kind: polygon}, 'lot_styles': [(lot, street-edge style)], 'stall_lines': [...], 'placements': [...],
    'fence_keep_out': polygon, 'stats': {...}}."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    empty = Polygon()
    acc: dict[str, list[Any]] = {k: [] for k in GROUND_KINDS}
    lot_styles: list[tuple[Any, str]] = []
    stalls: list[list[list[float]]] = []
    placements: list[dict[str, Any]] = []
    keep_out: list[Any] = []
    stats: dict[str, Any] = {"families": {}, "rear_green": 0, "rear_paved": 0, "driveways": 0, "walkways": 0,
                             "front_beds": 0, "front_turf": 0, "shrubs": 0, "yard_trees": 0}
    lawn_u = lawn_u if lawn_u is not None else green_u
    taken = empty  # lots overlap a little at shared lines: first claim wins

    for li, lot in enumerate(sorted(lots, key=lambda x: (str(x.get("bbl") or ""), round(x["poly"].centroid.x, 2)))):
        poly = lot["poly"]
        fam = lot_family(lot.get("bldgclass") or "")
        if fam == "other":
            continue
        stats["families"][fam] = stats["families"].get(fam, 0) + 1
        bldg = buildings_u.intersection(poly) if buildings_u is not None and not buildings_u.is_empty else empty
        bldg = _clean_poly(bldg, 2.0)
        open_ = poly.difference(street_band_u) if street_band_u is not None and not street_band_u.is_empty else poly
        open_ = _clean_poly(open_.difference(bldg).difference(taken), 1.0)
        if open_.is_empty:
            continue
        taken = taken.union(open_)
        stats.setdefault("lots", []).append({"bbl": str(lot.get("bbl") or ""), "class": str(lot.get("bldgclass") or ""),
                                             "family": fam, "area_m2": round(float(poly.area), 1),
                                             "open_m2": round(float(open_.area), 1), "class_source": lot.get("class_source", "")})
        src = f"ground_grammar:{lot.get('bbl') or li}"
        frame = _frontage_frame(poly, street_band_u) if street_band_u is not None and not street_band_u.is_empty else None

        # Front zone: between the street and the building's street face
        front = empty
        depth = 0.0
        main_bldg = max(_polys(bldg), key=lambda p: p.area) if not bldg.is_empty else None
        if frame is not None:
            front_lines, o, u, n = frame
            if main_bldg is not None:
                bu = [_uv(c, o, u, n) for c in main_bldg.exterior.coords]
                b_u0, b_u1 = min(a for a, _ in bu), max(a for a, _ in bu)
                b_n0, b_n1 = min(b for _, b in bu), max(b for _, b in bu)
                lo = [_uv(c, o, u, n) for c in poly.exterior.coords]
                l_u0, l_u1 = min(a for a, _ in lo), max(a for a, _ in lo)
                l_n1 = max(b for _, b in lo)
                band_depth = max(0.0, min((_uv(c, o, u, n)[1] for q in _polys(open_) for c in q.exterior.coords), default=0.0))
                depth = max(0.0, b_n0 - band_depth)
                if depth >= FRONT_MIN_SETBACK_M:
                    front = _clean_poly(open_.intersection(_rect(o, u, n, l_u0 - 50, l_u1 + 50, -50, b_n0 + 0.05)), 0.5)
            else:
                b_u0 = b_u1 = b_n0 = b_n1 = None
                lo = [_uv(c, o, u, n) for c in poly.exterior.coords]
                l_u0, l_u1 = min(a for a, _ in lo), max(a for a, _ in lo)
                l_n1 = max(b for _, b in lo)
        rear = _clean_poly(open_.difference(front), 1.0)
        rect_ok = frame is not None and main_bldg is not None
        large = open_.area > LARGE_LOT_OPEN_M2

        def _organic(region: Any, paved_kind: str) -> None:
            """Large grounds: land-cover lawn stays lawn, only already-paved ground is re-labelled."""
            lw = _clean_poly(region.intersection(lawn_u), 4.0) if lawn_u is not None and not lawn_u.is_empty else empty
            if not lw.is_empty:
                acc["campus_lawn"].append(lw)
            rest = _clean_poly(region.difference(lw), 0.5)
            if not rest.is_empty:
                acc["grounds_paved" if paved_kind == "court_paved_organic" else paved_kind].append(rest)

        if fam == "res_lowrise":
            drive = empty
            walk = empty
            if rect_ok:
                gap_l, gap_r = b_u0 - l_u0, l_u1 - b_u1
                gap, side = (gap_l, "l") if gap_l >= gap_r else (gap_r, "r")
                if gap >= DRIVEWAY_MIN_W_M + 0.2:
                    w = max(DRIVEWAY_MIN_W_M, min(DRIVEWAY_MAX_W_M, gap - 0.2))
                    n_end = b_n1 + 4.0
                    if accessory_u is not None and not accessory_u.is_empty and accessory_u.intersects(poly):
                        n_end = l_n1  # runs to the detached garage at the back
                    u0, u1 = (l_u0, l_u0 + w) if side == "l" else (l_u1 - w, l_u1)
                    drive = _clean_poly(open_.intersection(_rect(o, u, n, u0, u1, -50, n_end)), 2.0)
                if depth >= 0.8:
                    c_u = 0.5 * (b_u0 + b_u1)
                    walk = _clean_poly(front.difference(drive).intersection(
                        _rect(o, u, n, c_u - 0.5 * WALKWAY_W_M, c_u + 0.5 * WALKWAY_W_M, -50, b_n0 + 0.3)), 0.3)
            if not drive.is_empty:
                acc["driveway"].append(drive)
                keep_out.append(drive)
                stats["driveways"] += 1
            if not walk.is_empty:
                acc["walkway"].append(walk)
                keep_out.append(walk)
                stats["walkways"] += 1
            fy = _clean_poly(front.difference(drive).difference(walk), 0.5)
            detached = rect_ok and (b_u0 - l_u0) > 0.6 and (l_u1 - b_u1) > 0.6
            cls = str(lot.get("bldgclass") or "").upper()
            bbl_key = str(lot.get("bbl") or f"{poly.centroid.x:.1f},{poly.centroid.y:.1f}")
            if detached:
                picket = stable_pick(f"picket:{bbl_key}", (("y", DETACHED_PICKET_SHARE), ("n", 1.0 - DETACHED_PICKET_SHARE))) == "y"
                lot_styles.append((poly, "picket_fence" if picket else "mow_curb"))
            else:
                lot_styles.append((poly, "low_iron_fence"))
            if not fy.is_empty:
                if depth >= FRONT_PLANTED_MIN_M:
                    green_front = _vote(fy, green_u) >= FRONT_GREEN_VOTE or (detached and cls[:1] in ("A", "B"))
                    kind = "front_turf" if green_front else "front_bed"
                    acc[kind].append(fy)
                    stats["front_turf" if green_front else "front_beds"] += 1
                    hedged = False
                    wants_hedge = stable_pick(f"hedge?:{bbl_key}", (("y", HEDGE_LOT_SHARE), ("n", 1.0 - HEDGE_LOT_SHARE))) == "y"
                    if depth >= FRONT_SHRUB_MIN_M and not detached and rect_ok and wants_hedge:
                        hedge_rows = _hedge_row(fy, o, u, n, band_depth, l_u0, l_u1, f"{src}:front_hedge", bbl_key)
                        placements += hedge_rows
                        stats["hedges"] = stats.get("hedges", 0) + len(hedge_rows)
                        hedged = bool(hedge_rows)
                    if depth >= FRONT_SHRUB_MIN_M and not hedged:
                        for p in _polys(fy):
                            if p.area < 2.0:
                                continue
                            rp = p.representative_point()
                            big = depth >= FRONT_TREE_MIN_M and p.area >= 12.0
                            row = {"socket": YARD_TREE_SOCKET if big else SHRUB_SOCKET,
                                   "xy_nu": [round(rp.x, 2), round(rp.y, 2)], "heading_deg": float((li * 47) % 360),
                                   "z_offset_m": Z_GREEN, "source": f"{src}:front_plant"}
                            if not big:
                                row["scale"] = SHRUB_SCALE
                            placements.append(row)
                            stats["yard_trees" if big else "shrubs"] += 1
                else:
                    acc["front_paved"].append(fy)
            ry = _clean_poly(rear.difference(drive), 1.0)
            court_rear = cls in COURT_REAR_CLASSES  # C1 walk-ups: residential front yard, court rule at the back
            if not ry.is_empty:
                if _vote(ry, green_u) >= (COURT_GREEN_VOTE if court_rear else REAR_GREEN_VOTE):
                    patio = empty
                    if rect_ok:
                        patio = _clean_poly(ry.intersection(_rect(o, u, n, b_u0, b_u1, b_n1 - 0.2, b_n1 + PATIO_DEPTH_M)), 1.0)
                    if not patio.is_empty:
                        acc["patio"].append(patio)
                    acc["rear_turf"].append(_clean_poly(ry.difference(patio), 1.0))
                    stats["rear_green"] += 1
                else:
                    acc["court_paved" if court_rear else "rear_paved"].append(ry)
                    stats["rear_paved"] += 1

        elif fam == "court":
            if not front.is_empty:
                acc["front_paved"].append(front)
            if not rear.is_empty:
                if large:
                    _organic(rear, "court_paved_organic")
                elif _vote(rear, green_u) >= COURT_GREEN_VOTE:
                    acc["campus_lawn"].append(rear)
                else:
                    acc["court_paved"].append(rear)

        elif fam == "campus":
            lawn = _clean_poly(open_.intersection(lawn_u), 4.0) if lawn_u is not None and not lawn_u.is_empty else empty
            walk = _clean_poly(open_.difference(lawn), 0.5)
            lot_styles.append((poly, "knee_rail"))  # never tall chain-link on a campus
            if not lawn.is_empty:
                acc["campus_lawn"].append(lawn)
            if not walk.is_empty:
                acc["campus_walk"].append(walk)

        elif fam == "school":
            if not front.is_empty:
                acc["entry_plaza"].append(front)
                keep_out.append(front)
            if not rear.is_empty:
                acc["play_yard"].append(rear)
                runs = _perimeter_fence(rear, bldg, street_band_u)
                runs, gate = _split_for_gate(runs, street_band_u, SCHOOL_GATE_SOCKET, f"{src}:play_yard_gate")
                placements += _fence_rows(runs, f"{src}:play_yard_fence") + gate

        elif fam == "institutional":
            if not front.is_empty:
                acc["entry_plaza"].append(front)
                keep_out.append(front)
            if not rear.is_empty:
                if large:
                    _organic(rear, "grounds_paved")
                elif _vote(rear, green_u) >= COURT_GREEN_VOTE:
                    acc["campus_lawn"].append(rear)
                else:
                    acc["grounds_paved"].append(rear)

        elif fam == "parking":
            acc["lot_parking"].append(open_)
            if frame is not None:
                stalls += _stall_lines(open_, *frame[1:], 0.0)
                gap = None
                if frame is not None:
                    c = open_.intersection(street_band_u.buffer(2.0)).centroid if not open_.intersection(street_band_u.buffer(2.0)).is_empty else None
                    gap = c.buffer(3.4) if c is not None else None
                placements += _fence_rows(_perimeter_fence(poly, bldg, street_band_u, gap_at=gap), f"{src}:parking_fence")
                if c is not None:
                    placements += _parking_entrance(open_, c, frame[2], frame[3], f"{src}:parking_entrance")

        elif fam == "industrial":
            if not front.is_empty:
                acc["apron"].append(front)
            if not rear.is_empty:
                acc["lot_parking"].append(rear)

        elif fam == "vacant":
            # green (land cover) -> dirt with weeds, the rest -> gravel; large vacant land keeps its green
            dirt = _clean_poly(open_.intersection(green_u), 0.5) if green_u is not None and not green_u.is_empty else empty
            acc["vacant_gravel"].append(_clean_poly(open_.difference(dirt), 0.5))
            if not large:
                acc["vacant_dirt"].append(dirt)
            if frame is not None:  # fenced along the street
                sock = stable_pick(f"vacant:{lot.get('bbl') or li}", VACANT_FENCE_MIX)
                for ri, (a, b) in enumerate(_street_fence(poly, bldg, street_band_u, roadbeds_u)):
                    placements += fitted_panel_rows(a, b, sock, source=f"{src}:vacant_fence:{ri}", z_offset_m=Z_GREEN)

        elif fam == "commercial":
            if not front.is_empty:
                acc["storefront_apron"].append(front)
            if not rear.is_empty:
                if large:
                    _organic(rear, "grounds_paved")
                else:
                    acc["rear_turf" if _vote(rear, green_u) >= COURT_GREEN_VOTE else "rear_paved"].append(rear)

    kinds = {}
    used = Polygon()
    for k in GROUND_KINDS:  # make the kinds disjoint in table order
        g = _clean_poly(unary_union([p for p in acc[k] if p is not None and not p.is_empty]), 0.3) if acc[k] else Polygon()
        if not g.is_empty and not used.is_empty:
            g = _clean_poly(g.difference(used), 0.3)
        if not g.is_empty:
            kinds[k] = g
            used = used.union(g)
    stats["areas_m2"] = {k: round(float(v.area), 1) for k, v in kinds.items()}
    stats["stall_lines"] = len(stalls)
    stats["placements"] = len(placements)
    return {"kinds": kinds, "lot_styles": lot_styles, "stall_lines": stalls, "placements": placements,
            "fence_keep_out": unary_union(keep_out) if keep_out else Polygon(), "stats": stats}


def grammar_edges(kinds: dict[str, Any], street_band_u: Any, lot_styles: list[tuple[Any, str]], *,
                  simplify_m: float = 0.3, min_len: float = LOT_EDGE_MIN_M) -> list[dict[str, Any]]:
    """Lot edges from the final (merged, clipped) ground kinds, so a shared lot line is never curbed twice:
    every border between a planted kind and paving gets a mowing curb; on the street side the lot's style
    wins (low iron fence for attached houses, knee rail on campuses, curb otherwise)."""
    from shapely.geometry import LineString, Point
    from shapely.ops import unary_union
    from shapely.strtree import STRtree

    planted = [kinds[k] for k in ("front_turf", "front_bed", "rear_turf", "campus_lawn") if k in kinds]
    if not planted:
        return []
    green = unary_union(planted).simplify(simplify_m)
    paved_parts = [kinds[k] for k in PAVED_KINDS if k in kinds]
    if street_band_u is not None and not street_band_u.is_empty:
        paved_parts.append(street_band_u)
    if not paved_parts:
        return []
    paved = unary_union(paved_parts).buffer(0.25)
    street_side = street_band_u.buffer(0.8) if street_band_u is not None and not street_band_u.is_empty else None
    lines = green.boundary.intersection(paved)
    tree = STRtree([p for p, _ in lot_styles]) if lot_styles else None
    out = []
    for ln in getattr(lines, "geoms", [lines]):
        if not isinstance(ln, LineString):
            continue
        cs = list(ln.coords)
        for a, b in zip(cs[:-1], cs[1:]):
            if math.hypot(b[0] - a[0], b[1] - a[1]) < min_len:
                continue
            mid = Point(0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]))
            style = "mow_curb"
            if street_side is not None and street_side.contains(mid) and tree is not None:
                for i in tree.query(mid.buffer(1.0)):
                    if lot_styles[int(i)][0].buffer(1.0).contains(mid):
                        style = lot_styles[int(i)][1]
                        break
            out.append({"a": [round(a[0], 2), round(a[1], 2)], "b": [round(b[0], 2), round(b[1], 2)], "style": style})
    return out


# --------------------------------------------------------------------------------------------------
# Facade / roof colour grammar (all 19 facade + 9 roof names in all_18_mlos_building_colors.json)
# --------------------------------------------------------------------------------------------------

# name -> candidate shared-PBR materials (several: the nearest hue to the measured colour wins)
FACADE_NAME_MATERIALS: dict[str, tuple[str, ...]] = {
    "Warm Ochre / Rust Brick": ("WallSurface_Brick_Plain", "WallSurface_Brick"),
    "Deep Red / Burgundy Brick": ("WallSurface_Brick_Plain", "WallSurface_Brick"),
    "Classic Red / Terracotta Brick": ("WallSurface_Brick_Plain", "WallSurface_Brick"),
    "Architectural Precast Concrete / Light Gray Masonry": ("WallSurface_Concrete",),
    "Light Gray Siding / Stucco House": ("WallSurface_Siding_White",),
    "Warm Terracotta / Peach Stucco or Brick": ("WallSurface_Stucco_Peach",),
    "Warm Buff / Tan NYC Brick": ("WallSurface_TanBrick_Plain",),
    "Medium Charcoal / Weathered Gray Masonry": ("WallSurface_Concrete",),
    "Warm Tan Brick & Siding": ("WallSurface_Siding_Tan",),
    "White Painted Siding / Stucco House": ("WallSurface_Siding_White",),
    "Dark Brown Ribbed Brick": ("WallSurface_BrownBrick_Plain",),
    "Cream / Warm Beige Vinyl Siding or Stucco": ("WallSurface_Stucco_Cream",),
    "Slate-Blue / Steel-Blue Residential Siding": ("WallSurface_Siding_SlateBlue",),
    "Limestone / Cream Buff Masonry": ("WallSurface_Limestone",),
    "Sage / Muted Olive Painted Siding": ("WallSurface_Siding_Sage",),
    "Carved Brownstone Masonry": ("WallSurface_Brownstone",),
    "Cool Blue-Gray Architectural Panel / Masonry": ("WallSurface_Concrete",),
    "White / Off-White Painted Brick or Limestone": ("WallSurface_Concrete_Plain",),
    "Dark Charcoal / Deep Slate Masonry": ("WallSurface_Masonry_Charcoal",),
}

ROOF_NAME_MATERIAL: dict[str, str] = {
    # 1,557 bright white membranes are clamped to a weathered light grey (never a glowing white roof)
    "Bright White Reflective EPDM / Silicone Roof": "RoofSurface_Membrane_Weathered",
    "Silver-Gray Aluminum-Coated Roof": "RoofSurface_SilverCoat",
    "Medium-Gray Built-Up Tar & Gravel Roof": "Surface_Rail_Ballast",
    "Dark Charcoal Tar / EPDM Membrane Roof": "RoofSurface_Tar",
    "Charcoal / Dark Slate Shingle Roof": "RoofSurface_Shingle_Charcoal",
    "Medium-Gray Asphalt Shingle Roof": "RoofSurface_Shingle_Grey",
    "Terracotta / Red-Brown Architectural Shingle Roof": "RoofSurface_Shingle_Terracotta",
    "Terracotta / Reddish-Brown Built-Up Flat Roof": "Surface_Rail_Ballast",
    "Warm Tan / Sand-Ballast Roof Surface": "Surface_Rail_Ballast",
}

# New albedo variants -> the parent whose normal + specular maps they share (one extra albedo each)
SHARED_MAP_PARENT: dict[str, str] = {
    "WallSurface_Stucco_Peach": "WallSurface_Concrete_Plain",
    "WallSurface_Stucco_Cream": "WallSurface_Concrete_Plain",
    "WallSurface_Limestone": "WallSurface_Concrete_Plain",
    "WallSurface_Brownstone": "WallSurface_Concrete_Plain",
    "WallSurface_Masonry_Charcoal": "WallSurface_Concrete",
    "WallSurface_Siding_Tan": "WallSurface_Siding_White",
    "RoofSurface_Membrane_Weathered": "RoofSurface_SilverCoat",
    "RoofSurface_Shingle_Charcoal": "RoofSurface_Shingle",
    "RoofSurface_Shingle_Grey": "RoofSurface_Shingle",
    "RoofSurface_Shingle_Terracotta": "RoofSurface_Shingle",
    "Ground_Lawn": "Ground_Grass",
    "Ground_Yard_Turf": "Ground_Grass",
    "Surface_Court_Acrylic": "Surface_Court_Asphalt",
}

# Calibrated mean albedo (sRGB 0..1) of every grammar material: muted, East Coast overcast envelope
MATERIAL_MEAN_RGB: dict[str, tuple[float, float, float]] = {
    "WallSurface_Stucco_Peach": (0.455, 0.335, 0.270),
    "WallSurface_Stucco_Cream": (0.480, 0.445, 0.375),
    "WallSurface_Limestone": (0.470, 0.440, 0.385),
    "WallSurface_Brownstone": (0.300, 0.215, 0.175),
    "WallSurface_Masonry_Charcoal": (0.175, 0.178, 0.185),
    "WallSurface_Siding_Tan": (0.440, 0.385, 0.305),
    "RoofSurface_Membrane_Weathered": (0.385, 0.385, 0.375),
    "RoofSurface_Shingle_Charcoal": (0.165, 0.165, 0.170),
    "RoofSurface_Shingle_Grey": (0.300, 0.300, 0.300),
    "RoofSurface_Shingle_Terracotta": (0.330, 0.205, 0.165),
    "Ground_Lawn": (0.215, 0.285, 0.150),
    "Ground_Yard_Turf": (0.175, 0.235, 0.120),
    "Ground_Dirt_Mulch": (0.205, 0.150, 0.110),
    "Ground_Gravel": (0.380, 0.365, 0.340),
    "Ground_Riprap_Shore": (0.330, 0.320, 0.300),
    "Ground_Sand": (0.520, 0.475, 0.390),
    "Ground_HexPaver": (0.400, 0.385, 0.360),
    "Surface_Court_Acrylic": (0.215, 0.330, 0.290),
}


# Siding / stucco are house-scale claddings. Several census names read "... Stucco or Brick",
# "... Brick & Siding", "... Siding or Stucco": above house scale the masonry reading wins, so a
# 33-storey tower never renders as peach stucco or vinyl siding.
HOUSE_SCALE_MAX_HEIGHT_M = 12.5
MASONRY_ABOVE_HOUSE_SCALE: dict[str, str] = {
    "WallSurface_Stucco_Peach": "WallSurface_Brick_Plain",
    "WallSurface_Siding_Tan": "WallSurface_TanBrick_Plain",
    "WallSurface_Stucco_Cream": "WallSurface_Limestone",
    "WallSurface_Siding_White": "WallSurface_Concrete_Plain",
    "WallSurface_Siding_SlateBlue": "WallSurface_Concrete",
    "WallSurface_Siding_Sage": "WallSurface_Concrete",
}


def facade_material(color_name: str) -> tuple[str, ...] | None:
    return FACADE_NAME_MATERIALS.get(str(color_name or "").strip())


def scale_facade_material(material: str, height_m: float | None) -> str:
    """House-scale claddings become their masonry reading on buildings taller than a house."""
    if height_m is not None and float(height_m) > HOUSE_SCALE_MAX_HEIGHT_M:
        return MASONRY_ABOVE_HOUSE_SCALE.get(material, material)
    return material


def roof_material(color_name: str) -> str | None:
    return ROOF_NAME_MATERIAL.get(str(color_name or "").strip())


# --------------------------------------------------------------------------------------------------
# Atlas surface kinds (Studio exports) -> ground material
# --------------------------------------------------------------------------------------------------

SURFACE_KIND_STYLE: tuple[tuple[str, str, str], ...] = (
    # (category, surface_kind regex, ground material)
    ("court_sport", r"acrylic sport court", "Surface_Court_Acrylic"),
    ("court_sport", r"epdm|safety rubber", "Surface_Playground_Red"),
    ("surface_color", r"ground cover class 'paved'", "Ground_YardPaving"),
    ("surface_color", r"ground cover class 'turf'", "Ground_Yard_Turf"),
    ("surface_color", r"ground cover class 'soil'", "Ground_Dirt_Mulch"),
    ("surface_color", r"ground cover class 'shadow'", "Ground_YardPaving"),
    ("surface_color", r"plaza paving|pedestrian plaza", "Ground_Concrete"),
    ("surface_color", r"sand|beach", "Ground_Sand"),
    ("surface_color", r"gravel", "Ground_Gravel"),
    ("waterfront_pool", r"tidal|waterfront water", "WaterSurface"),
    ("waterfront_pool", r"riprap|rip-rap|shore armou?r", "Ground_Riprap_Shore"),
    ("waterfront_pool", r"aquatic basin|pool", "Surface_Pool_Water"),
)
STYLED_CATEGORIES = ("surface_color", "court_sport", "waterfront_pool")


def surface_kind_material(category: str, surface_kind: str) -> str | None:
    low = str(surface_kind or "").lower()
    for cat, pat, mat in SURFACE_KIND_STYLE:
        if cat == category and re.search(pat, low):
            return mat
    return None


# --------------------------------------------------------------------------------------------------
# Native rows for land-cover lot fences and registry street furniture (Layer 2 sockets)
# --------------------------------------------------------------------------------------------------

def rear_fence_rows(runs: list[list[list[float]]], lots: list[dict[str, Any]], chain_link_rows: Any) -> list[dict[str, Any]]:
    """Interior side / rear lot-line runs -> fence panels. Detached one/two-family lots (PLUTO A*/B1-B3, not
    A5 attached) get a privacy fence mix keyed on the BBL; everything else keeps the 4 ft chain-link
    (`chain_link_rows(run_list)`, the land-cover tiler)."""
    from shapely.geometry import Point
    from shapely.strtree import STRtree

    polys = [lt["poly"] for lt in lots]
    tree = STRtree(polys) if polys else None
    rows: list[dict[str, Any]] = []
    plain: list[list[list[float]]] = []
    for ri, run in enumerate(runs):
        m = run[len(run) // 2] if len(run) > 2 else [0.5 * (run[0][0] + run[-1][0]), 0.5 * (run[0][1] + run[-1][1])]
        pt = Point(m)
        lot = None
        if tree is not None:
            hits = sorted((int(i) for i in tree.query(pt.buffer(0.6))), key=lambda i: polys[i].distance(pt))
            lot = lots[hits[0]] if hits else None
        cls = str((lot or {}).get("bldgclass") or "").upper()
        sock = stable_pick(f"rear:{(lot or {}).get('bbl') or ri}", REAR_PRIVACY_MIX) if DETACHED_CLASS_RE.match(cls) else "yard_fence_ny"
        if sock == "yard_fence_ny":
            plain.append(run)
            continue
        for si, (a, b) in enumerate(zip(run[:-1], run[1:])):
            rows += fitted_panel_rows(tuple(a), tuple(b), sock, source=f"land_cover:privacy_fence:{ri}:{si}", z_offset_m=Z_GREEN)
    return chain_link_rows(plain) + rows


SHADOW_FENCE_OFFSET_M = 1.0   # a lot-line panel this close to a grammar fence ...
SHADOW_FENCE_ANGLE_DEG = 15.0  # ... and this close to parallel is the same fence drawn twice


def _row_segment(row: dict[str, Any]) -> tuple[tuple[float, float], tuple[float, float]] | None:
    """Fence row -> (start, end) along its run: `xy_nu` is the slot START and local +X = (cos h, sin h)."""
    L = PANEL_SLOT_M.get(str(row.get("socket") or ""))
    if not L:
        return None
    x, y = float(row["xy_nu"][0]), float(row["xy_nu"][1])
    h = math.radians(float(row.get("heading_deg") or 0.0))
    return (x, y), (x + L * math.cos(h), y + L * math.sin(h))


def drop_shadowed_fence_rows(rows: list[dict[str, Any]], keep_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Drop lot-line fence panels that run parallel to, and within SHADOW_FENCE_OFFSET_M of, a grammar fence or
    gate (play yards, vacant lots, parking): both tilers trace the same lot line, and the doubled fence hides the
    grammar's gate opening behind a solid run of the other copy."""
    from shapely.geometry import LineString, Point
    from shapely.strtree import STRtree

    segs, hdgs = [], []
    for r in keep_rows:
        s = _row_segment(r)
        if s is not None:
            segs.append(LineString(s))
            hdgs.append(float(r.get("heading_deg") or 0.0))
    if not segs:
        return list(rows)
    tree = STRtree(segs)
    out = []
    for r in rows:
        s = _row_segment(r)
        if s is None:
            out.append(r)
            continue
        mid = Point(0.5 * (s[0][0] + s[1][0]), 0.5 * (s[0][1] + s[1][1]))
        h = float(r.get("heading_deg") or 0.0)
        shadowed = False
        for i in tree.query(mid.buffer(SHADOW_FENCE_OFFSET_M)):
            d_ang = abs(((h - hdgs[int(i)]) + 90.0) % 180.0 - 90.0)  # parallel either way round
            if d_ang <= SHADOW_FENCE_ANGLE_DEG and segs[int(i)].distance(mid) <= SHADOW_FENCE_OFFSET_M:
                shadowed = True
                break
        if not shadowed:
            out.append(r)
    return out


STREET_FURNITURE_CYCLES: dict[str, tuple[str, ...]] = {
    "benches": ("bench_park_ny", "bench_plaza_mesh_ny", "bench_plaza_backless_ny", "bench_park_black_ny"),
    "planters": ("plaza_planter_ny", "plaza_planter_round_ny", "plaza_planter_evergreen_ny", "plaza_planter_trough_ny"),
    "hydrants": ("fire_hydrant_ny", "fire_hydrant_alt_ny"),
}
BUS_STOP_SIGN_OFFSET_M = 3.6


def street_furniture_rows(placed: dict[str, Any]) -> list[dict[str, Any]]:
    """Registry-placed street furniture (bus shelters, benches, bike racks, planters, meters, hydrants) as native
    socket rows: curbside items orient by their facing rule against the nearest roadbed (`auto_orient`),
    plaza benches face the plaza (`front_dir_nu`)."""
    rows: list[dict[str, Any]] = []

    def _xy(it: Any) -> list[float] | None:
        xy = it.get("xy") if isinstance(it, dict) else it
        return [round(float(xy[0]), 2), round(float(xy[1]), 2)] if xy and len(xy) >= 2 else None

    for i, bs in enumerate(placed.get("bus_shelters") or []):
        xy = _xy(bs)
        if not xy:
            continue
        rows.append({"socket": "bus_shelter_ny", "xy_nu": xy, "heading_deg": 0.0, "auto_orient": True,
                     "z_offset_m": Z_PAVED, "source": f"registry:bus_shelter:{i}"})
        d = bs.get("dir") or [1.0, 0.0]
        dl = math.hypot(float(d[0]), float(d[1])) or 1.0
        sx, sy = xy[0] + float(d[0]) / dl * BUS_STOP_SIGN_OFFSET_M, xy[1] + float(d[1]) / dl * BUS_STOP_SIGN_OFFSET_M
        rows.append({"socket": "bus_stop_sign_ny", "xy_nu": [round(sx, 2), round(sy, 2)], "heading_deg": 0.0,
                     "auto_orient": True, "z_offset_m": Z_PAVED, "source": f"registry:bus_stop_sign:{i}"})
    for i, bn in enumerate(placed.get("benches") or []):
        xy = _xy(bn)
        if not xy:
            continue
        row = {"socket": STREET_FURNITURE_CYCLES["benches"][i % 4], "xy_nu": xy, "heading_deg": 0.0,
               "z_offset_m": float(bn.get("z_base") or Z_PAVED), "source": f"registry:bench:{i}"}
        fd = bn.get("front_dir")
        if fd:
            row["front_dir_nu"] = [round(float(fd[0]), 5), round(float(fd[1]), 5)]
        else:
            row["auto_orient"] = True
        rows.append(row)
    for i, br in enumerate(placed.get("bike_racks") or []):
        xy = _xy(br)
        if xy:
            rows.append({"socket": "bike_rack_ny", "xy_nu": xy, "heading_deg": 0.0, "auto_orient": True,
                         "z_offset_m": Z_PAVED, "source": f"registry:bike_rack:{i}"})
    for i, pl in enumerate(placed.get("planters") or []):
        xy = _xy(pl)
        if xy:
            rows.append({"socket": STREET_FURNITURE_CYCLES["planters"][i % 4], "xy_nu": xy, "heading_deg": 0.0,
                         "auto_orient": True, "z_offset_m": Z_PAVED, "source": f"registry:planter:{i}"})
    for i, mm in enumerate(placed.get("muni_meters") or []):
        xy = _xy(mm)
        if xy:
            rows.append({"socket": "muni_meter_ny", "xy_nu": xy, "heading_deg": 0.0, "auto_orient": True,
                         "z_offset_m": Z_PAVED, "source": f"registry:muni_meter:{i}"})
    for i, hy in enumerate(placed.get("hydrants") or []):
        xy = _xy(hy)
        if xy:
            rows.append({"socket": STREET_FURNITURE_CYCLES["hydrants"][i % 2], "xy_nu": xy, "heading_deg": 0.0,
                         "auto_orient": True, "z_offset_m": Z_PAVED, "source": f"registry:hydrant:{i}"})
    return rows
