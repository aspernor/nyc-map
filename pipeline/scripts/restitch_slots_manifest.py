"""Deterministic 34-slot manifest restitcher & seam validator (18 Wave 1 + 16 Wave 2).

Reads ``config/slots_manifest.json``, ``pipeline/work/land_game_v6.geojson``,
and (where available) ``refs/mlo_ground_truth/<slot_id>/mlo_1to1_blueprint.json``
to enforce:
  1. Unique real-parcel sizing (superblocks vs. dense street-wall blocks; zero
     uniform box stamping; ``bx_rpt`` sized ~188 x 132 m along the Bronx Harlem
     River waterfront; ``bk_brownsville`` widened to 180 x 165 m super-hub).
  2. >= 18.0 m minimum street-corridor clearance between all 34 Wave 1 + Wave 2
     slots (561 pairs).
  3. Waterfront shoreline snapping against ``land_game_v6.geojson`` for every
     slot within 80 m of the exterior coastline (>= 4.0 m esplanade/seawall
     collar, 0.0 m^2 outside landmass, ``waterfront: true`` +
     ``waterfront_edge_indices`` recorded).
  4. Steep bluff / ``pad_z`` retaining-collar metadata (``bluff_neighbors``) for
     same-borough neighboring slot pairs within 220 m with ``|delta_z| >= 3.0 m``.
  5. Recomputed land-facing ``curb_entry_points`` seated cleanly at ``pad_z``
     inside ``land_game_v6.geojson`` (with ``bx_rpt`` primary entry on the
     Richman Plaza east-side overpass landing).

Also writes ``builds/slots_34_seam_audit.md`` and ``.json``.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

from shapely.geometry import LineString, Point, Polygon, box, shape
from shapely.ops import nearest_points, unary_union

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
from common import KX, KY, LAT0, LON0, SCALE  # noqa: E402
from layout_v6 import compress_borough_xy  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST = REPO_ROOT / "config" / "slots_manifest.json"
DEFAULT_LAND = REPO_ROOT / "pipeline" / "work" / "land_game_v6.geojson"
DEFAULT_REFS = REPO_ROOT / "refs" / "mlo_ground_truth"
DEFAULT_AUDIT_MD = REPO_ROOT / "builds" / "slots_34_seam_audit.md"
DEFAULT_AUDIT_JSON = REPO_ROOT / "builds" / "slots_34_seam_audit.json"

EXPECTED_SLOT_COUNT = 34
MIN_SLOT_CLEARANCE_M = 18.0
WATERFRONT_DETECT_M = 80.0
MIN_ESPLANADE_M = 4.0
BLUFF_MAX_DIST_M = 220.0
BLUFF_MIN_DZ_M = 3.0
MAX_STREET_GRADE_PCT = 15.0


def project_wgs84_to_world(borough: str, lat: float, lon: float) -> tuple[float, float]:
    """Project WGS84 (lat, lon) into compressed NYC game world (x, y) meters.

    Manhattan & South/West Bronx stay strictly 1:4 without Brooklyn/Queens East River
    compression; Brooklyn/Queens/Staten Island use ``compress_borough_xy``.
    """
    bx = (lon - LON0) * KX * SCALE
    by = (lat - LAT0) * KY * SCALE
    if borough in ("manhattan", "bronx"):
        return round(bx, 1), round(by, 1)
    wx, wy = compress_borough_xy(bx, by)
    return round(wx, 1), round(wy, 1)


# Canonical WGS84 origins for the 11 re-centered/split Wave 1 slots + 2 split Wave 2 slots
# (qn_south_jamaica's 1:1 ground truth sits at 40.69770, -73.79600 while its world parcel stays
# pulled inward onto the compact ~1:7.5 Queens landmass in land_game_v6.geojson).
CANONICAL_WGS84_ORIGINS: dict[str, tuple[float, float]] = {
    "mn_wagner": (40.80026, -73.93230),
    "mn_taft": (40.79850, -73.94620),
    "mn_smith": (40.71100, -73.99900),
    "mn_baruch": (40.71750, -73.97720),
    "bk_brownsville": (40.66527, -73.90606),
    "qn_south_jamaica": (40.69770, -73.79600),
    "bk_east_ny_pink": (40.66830, -73.86700),
    "bx_courtlandt": (40.82080, -73.91900),
    "bx_mott_haven": (40.81180, -73.92250),
    "bx_highbridge": (40.83730, -73.92980),
    "bx_monterey": (40.84680, -73.89350),
    "bk_bedstuy_marcy": (40.69720, -73.95160),
    "mn_polo_grounds": (40.83170, -73.93720),
}

# Canonical baseline (cx, cy, hdg_deg) anchors for all 34 slots so re-running
# this script is 100% deterministic and idempotent.
BASELINE_ANCHORS: dict[str, tuple[float, float, float]] = {
    # Wave 1 (18)
    "bx_rpt": (1233.3, 2758.8, 24.00),
    "bx_highbridge": (*project_wgs84_to_world("bronx", *CANONICAL_WGS84_ORIGINS["bx_highbridge"]), 24.00),
    "bx_sevside_187": (1808.8, 2814.1, 24.02),
    "bx_courtlandt": (*project_wgs84_to_world("bronx", *CANONICAL_WGS84_ORIGINS["bx_courtlandt"]), 24.00),
    "bx_mott_haven": (*project_wgs84_to_world("bronx", *CANONICAL_WGS84_ORIGINS["bx_mott_haven"]), 24.00),
    "bx_monterey": (*project_wgs84_to_world("bronx", *CANONICAL_WGS84_ORIGINS["bx_monterey"]), 24.00),
    "mn_sugar_hill": (657.7, 1984.8, 28.97),
    "mn_polo_grounds": (*project_wgs84_to_world("manhattan", *CANONICAL_WGS84_ORIGINS["mn_polo_grounds"]), 29.00),
    "mn_grant": (396.3, 1597.8, 28.98),
    "mn_wagner": (*project_wgs84_to_world("manhattan", *CANONICAL_WGS84_ORIGINS["mn_wagner"]), 29.00),
    "mn_taft": (*project_wgs84_to_world("manhattan", *CANONICAL_WGS84_ORIGINS["mn_taft"]), 29.00),
    "bk_brownsville": (*project_wgs84_to_world("brooklyn", *CANONICAL_WGS84_ORIGINS["bk_brownsville"]), 2.00),
    "bk_canarsie": (963.9, -2592.0, 1.99),
    "bk_flatbush": (190.9, -2488.8, 1.99),
    "bk_bedstuy_marcy": (*project_wgs84_to_world("brooklyn", *CANONICAL_WGS84_ORIGINS["bk_bedstuy_marcy"]), 2.00),
    "bk_east_ny_pink": (*project_wgs84_to_world("brooklyn", *CANONICAL_WGS84_ORIGINS["bk_east_ny_pink"]), 2.00),
    "qn_queensbridge": (594.4, -79.3, 12.03),
    "qn_south_jamaica": (1158.9, -316.4, 11.98),
    # Wave 2 (16)
    "bx_gun_hill": (2245.1, 3192.8, 24.02),
    "bx_edenwald": (2540.3, 2971.6, 23.98),
    "bx_forest": (1444.1, 2034.6, 24.00),
    "bx_st_marys": (1345.0, 1617.1, 24.00),
    "mn_st_nicholas": (565.0, 1586.8, 29.00),
    "mn_jefferson": (818.0, 1100.2, 28.97),
    "mn_smith": (*project_wgs84_to_world("manhattan", *CANONICAL_WGS84_ORIGINS["mn_smith"]), 29.00),
    "mn_baruch": (*project_wgs84_to_world("manhattan", *CANONICAL_WGS84_ORIGINS["mn_baruch"]), 29.00),
    "bk_howard": (865.5, -2070.4, 2.00),
    "bk_breukelen": (1086.2, -2555.1, 1.98),
    "bk_red_hook": (-670.4, -2233.6, 2.03),
    "bk_coney_island_surfside": (-127.4, -2978.0, 0.00),
    "qn_ravenswood": (706.9, 33.9, 11.99),
    "qn_astoria": (767.6, 200.2, 11.99),
    "si_park_hill": (-2065.5, -3040.5, 7.99),
    "si_stapleton": (-1966.8, -2882.4, 7.98),
}

# Unique real-parcel sizing per slot (no uniform box stamping).
# Superblocks receive generous real-campus dimensions; dense street-wall blocks
# stay crisp single-block footprints (95-130 m x 75-100 m).
PARCEL_SPECS: dict[str, dict[str, Any]] = {
    # Wave 1 (18)
    "bx_rpt":                   {"w": 188.0, "d": 132.0, "waterfront": True,  "esplanade_m": 5.6, "shift": (-30.0, 14.0),  "class": "waterfront_superblock"},
    "bx_highbridge":            {"w": 138.0, "d": 102.0, "waterfront": False, "shift": (145.0, -10.0),                    "class": "inland_superblock"},
    "bx_sevside_187":           {"w": 114.0, "d":  83.0, "waterfront": False, "shift": (0.0, 0.0),                        "class": "dense_street_wall"},
    "bx_courtlandt":            {"w": 136.0, "d": 106.0, "waterfront": False, "shift": (0.0, 0.0),                        "class": "inland_superblock"},
    "bx_mott_haven":            {"w": 154.0, "d": 114.0, "waterfront": False, "shift": (0.0, 0.0),                        "class": "inland_superblock"},
    "bx_monterey":              {"w": 122.0, "d":  90.0, "waterfront": False, "shift": (0.0, 0.0),                        "class": "inland_superblock"},
    "mn_sugar_hill":            {"w": 116.0, "d":  84.0, "waterfront": False, "shift": (-10.0, -8.0),                     "class": "dense_street_wall"},
    "mn_polo_grounds":          {"w": 156.0, "d": 112.0, "waterfront": True,  "esplanade_m": 5.2, "shift": (0.0, 0.0),    "class": "waterfront_superblock"},
    "mn_grant":                 {"w": 146.0, "d": 108.0, "waterfront": False, "shift": (-14.0, 4.0),                      "class": "inland_superblock"},
    "mn_wagner":                {"w": 160.0, "d": 175.0, "waterfront": True,  "esplanade_m": 5.5, "shift": (0.0, 0.0),    "class": "waterfront_superblock"},
    "mn_taft":                  {"w": 160.0, "d": 175.0, "waterfront": False, "shift": (0.0, 0.0),                        "class": "inland_superblock"},
    "bk_brownsville":           {"w": 180.0, "d": 165.0, "waterfront": False, "shift": (0.0, -10.0),                      "class": "inland_superblock"},
    "bk_canarsie":              {"w": 106.0, "d":  80.0, "waterfront": False, "shift": (-14.0, -6.0),                     "class": "dense_street_wall"},
    "bk_flatbush":              {"w": 118.0, "d":  86.0, "waterfront": False, "shift": (0.0, -8.0),                       "class": "dense_street_wall"},
    "bk_bedstuy_marcy":         {"w": 158.0, "d": 118.0, "waterfront": False, "shift": (0.0, 0.0),                        "class": "inland_superblock"},
    "bk_east_ny_pink":          {"w": 142.0, "d": 108.0, "waterfront": False, "shift": (0.0, 0.0),                        "class": "inland_superblock"},
    "qn_queensbridge":          {"w": 160.0, "d": 116.0, "waterfront": True,  "esplanade_m": 5.5, "shift": (-28.0, -28.0),  "class": "waterfront_superblock"},
    "qn_south_jamaica":         {"w": 134.0, "d":  98.0, "waterfront": False, "shift": (0.0, 0.0),                        "class": "inland_superblock"},
    # Wave 2 (16)
    "bx_gun_hill":              {"w": 129.0, "d":  94.0, "waterfront": False, "shift": (0.0, 0.0),                        "class": "inland_superblock"},
    "bx_edenwald":              {"w": 140.0, "d": 104.0, "waterfront": False, "shift": (-175.0, 12.0),                    "class": "inland_superblock"},
    "bx_forest":                {"w": 130.0, "d":  96.0, "waterfront": False, "shift": (0.0, 0.0),                        "class": "inland_superblock"},
    "bx_st_marys":              {"w": 132.0, "d": 100.0, "waterfront": False, "shift": (0.0, 0.0),                        "class": "inland_superblock"},
    "mn_st_nicholas":           {"w": 126.0, "d":  95.0, "waterfront": False, "shift": (12.0, -4.0),                      "class": "inland_superblock"},
    "mn_jefferson":             {"w": 128.0, "d":  96.0, "waterfront": True,  "esplanade_m": 5.5, "shift": (18.0, -34.0),   "class": "waterfront_superblock"},
    "mn_smith":                 {"w": 155.0, "d": 135.0, "waterfront": True,  "esplanade_m": 5.5, "shift": (0.0, 0.0),    "class": "waterfront_superblock"},
    "mn_baruch":                {"w": 160.0, "d": 145.0, "waterfront": True,  "esplanade_m": 5.5, "shift": (0.0, 0.0),    "class": "waterfront_superblock"},
    "bk_howard":                {"w": 124.0, "d":  92.0, "waterfront": False, "shift": (0.0, 10.0),                       "class": "inland_superblock"},
    "bk_breukelen":             {"w": 135.0, "d":  99.0, "waterfront": False, "shift": (22.0, 8.0),                       "class": "inland_superblock"},
    "bk_red_hook":              {"w": 145.0, "d":  96.0, "waterfront": True,  "esplanade_m": 5.5, "shift": (-8.0, -22.0),   "class": "waterfront_superblock"},
    "bk_coney_island_surfside": {"w": 150.0, "d": 100.0, "waterfront": True,  "esplanade_m": 5.5, "shift": (38.0, 18.0),    "class": "waterfront_superblock"},
    "qn_ravenswood":            {"w": 139.0, "d": 101.0, "waterfront": True,  "esplanade_m": 5.5, "shift": (-42.0, 26.0),   "class": "waterfront_superblock"},
    "qn_astoria":               {"w": 143.0, "d": 103.0, "waterfront": True,  "esplanade_m": 5.5, "shift": (-22.0, 32.0),   "class": "waterfront_superblock"},
    "si_park_hill":             {"w": 125.0, "d":  91.0, "waterfront": False, "anchor": (-2266.0, -3198.0), "hdg": -82.0, "class": "inland_superblock"},
    "si_stapleton":             {"w": 137.0, "d":  97.0, "waterfront": True,  "esplanade_m": 5.5, "anchor": (-2118.0, -3155.0), "class": "waterfront_superblock"},
}


def load_land_geometry(land_path: Path) -> tuple[Any, list[Polygon], Any]:
    """Load ``land_game_v6.geojson`` (handles MultiPolygon, Feature, or FeatureCollection)."""
    doc = json.loads(land_path.read_text(encoding="utf-8"))
    gtype = doc.get("type")
    if gtype == "FeatureCollection":
        land = unary_union([shape(f["geometry"]).buffer(0) for f in doc["features"]]).buffer(0)
    elif gtype == "Feature":
        land = shape(doc["geometry"]).buffer(0)
    else:
        land = shape(doc).buffer(0)

    parts = list(land.geoms) if hasattr(land, "geoms") else [land]
    major_parts = [p for p in parts if p.area > 20_000.0]
    coast = unary_union([LineString(p.exterior.coords) for p in major_parts])
    return land, major_parts, coast


def _read_ground_truth_stats(slot_id: str, refs_dir: Path) -> dict[str, Any]:
    """Read optional 1:1 ground-truth blueprint metadata for audit reporting."""
    bp_path = refs_dir / slot_id / "mlo_1to1_blueprint.json"
    if not bp_path.is_file():
        return {"has_gt": False}
    try:
        bp = json.loads(bp_path.read_text(encoding="utf-8"))
        core_b = [b for b in bp.get("buildings", []) if b.get("in_core")]
        max_h = max((float(b.get("height_m") or 0.0) for b in core_b), default=0.0)
        return {
            "has_gt": True,
            "core_buildings": len(core_b),
            "max_height_m": round(max_h, 1),
        }
    except Exception:
        return {"has_gt": False}


def _round_ring(ring: list[tuple[float, float]]) -> list[list[float]]:
    out: list[list[float]] = []
    for x, y in ring:
        pt = [round(float(x), 1), round(float(y), 1)]
        if not out or math.hypot(pt[0] - out[-1][0], pt[1] - out[-1][1]) > 0.25:
            out.append(pt)
    if len(out) > 2 and math.hypot(out[0][0] - out[-1][0], out[0][1] - out[-1][1]) <= 0.25:
        out.pop()
    return out


def _order_ccw_from_edge(
    ring: list[tuple[float, float]],
    p0: tuple[float, float],
    p1: tuple[float, float],
) -> list[tuple[float, float]]:
    """Order polygon ring CCW starting with vertex nearest ``p0``, followed by ``p1``."""
    pts = list(ring)
    if not Polygon(pts).exterior.is_ccw:
        pts.reverse()
    i0 = min(range(len(pts)), key=lambda i: math.hypot(pts[i][0] - p0[0], pts[i][1] - p0[1]))
    pts = pts[i0:] + pts[:i0]
    # Verify pts[1] is close to p1; if p1 is at pts[-1], winding was reversed
    if len(pts) >= 4:
        d_next = math.hypot(pts[1][0] - p1[0], pts[1][1] - p1[1])
        d_prev = math.hypot(pts[-1][0] - p1[0], pts[-1][1] - p1[1])
        if d_prev < d_next:
            pts = [pts[0]] + list(reversed(pts[1:]))
    return pts


def build_waterfront_poly(
    cx: float,
    cy: float,
    w: float,
    d: float,
    esplanade_m: float,
    major_parts: list[Polygon],
    land: Any,
    coast: Any,
) -> tuple[Polygon, list[list[float]], list[int]]:
    """Build a shoreline-snapped waterfront parcel strictly inside ``land`` with >= 4 m bulkhead collar.

    Vertex order is guaranteed CCW with:
      - edge 0 -> 1: full inland street-facing primary edge (length ~w)
      - edge 1 -> 2: side cross-street edge (length ~d)
      - edges 2 .. N-2: waterfront bulkhead contour snapped to ``safe = clip.buffer(-esplanade_m)``
    """
    parent = min(major_parts, key=lambda g: g.distance(Point(cx, cy)))
    r = 420.0
    clip_box = box(cx - r, cy - r, cx + r, cy + r)
    clip = parent.intersection(clip_box)
    if clip.geom_type == "MultiPolygon":
        clip = min(clip.geoms, key=lambda g: g.distance(Point(cx, cy)))

    true_coast_local = LineString(parent.exterior.coords).intersection(
        box(cx - r + 2.0, cy - r + 2.0, cx + r - 2.0, cy + r - 2.0)
    )
    p_coast = nearest_points(Point(cx, cy), true_coast_local)[1]

    # Try escalating esplanade margin slightly if rounding/simplification ever dips < 4.0 m
    for esp_try in (esplanade_m, esplanade_m + 0.6, esplanade_m + 1.2):
        safe = clip.buffer(-esp_try, join_style=2)
        if safe.is_empty:
            continue
        if safe.geom_type == "MultiPolygon":
            safe = min(safe.geoms, key=lambda g: g.distance(Point(cx, cy)))
        safe_ext = LineString(safe.exterior.coords)
        s0 = safe_ext.project(p_coast)
        half_w = 0.5 * w
        pa = safe_ext.interpolate((s0 - half_w) % safe_ext.length)
        pb = safe_ext.interpolate((s0 + half_w) % safe_ext.length)
        tx, ty = pb.x - pa.x, pb.y - pa.y
        tl = math.hypot(tx, ty) or 1.0
        ux, uy = tx / tl, ty / tl
        mx, my = 0.5 * (pa.x + pb.x), 0.5 * (pa.y + pb.y)

        # Pick normal pointing inland into `safe`
        n1, n2 = (-uy, ux), (uy, -ux)
        in_n = n1 if safe.contains(Point(mx + n1[0] * 18.0, my + n1[1] * 18.0)) else n2
        vx, vy = -in_n[0], -in_n[1]  # +V points from inland street toward shoreline
        # Enforce CCW: U x V > 0
        if ux * vy - uy * vx < 0.0:
            ux, uy = -ux, -uy
            pa, pb = pb, pa

        inland_c = (mx + in_n[0] * d, my + in_n[1] * d)
        p0 = (inland_c[0] - ux * half_w, inland_c[1] - uy * half_w)
        p1 = (inland_c[0] + ux * half_w, inland_c[1] + uy * half_w)
        # Sweep waterfront side slightly beyond safe bulkhead (22 m) so clipping hugs the shoreline
        # without stretching deeply into recessed creeks.
        p2_raw = (p1[0] + vx * (d + 22.0), p1[1] + vy * (d + 22.0))
        p3_raw = (p0[0] + vx * (d + 22.0), p0[1] + vy * (d + 22.0))
        raw_quad = Polygon([p0, p1, p2_raw, p3_raw])
        clipped_base = raw_quad.intersection(safe)
        if clipped_base.geom_type == "MultiPolygon":
            clipped_base = max(clipped_base.geoms, key=lambda g: g.area)

        for simp_tol in (1.2, 0.4, 0.0):
            cand = (
                clipped_base.simplify(simp_tol, preserve_topology=True)
                if simp_tol > 0.0
                else clipped_base
            )
            if cand.geom_type == "MultiPolygon":
                cand = max(cand.geoms, key=lambda g: g.area)
            raw_ring = list(cand.exterior.coords)[:-1]
            ordered = _order_ccw_from_edge(raw_ring, p0, p1)
            # Snap exact inland endpoints p0, p1 so edge 0->1 preserves exact width w
            ordered[0] = p0
            ordered[1] = p1
            rounded = _round_ring(ordered)
            poly = Polygon(rounded)
            if not poly.is_valid or len(rounded) < 4:
                continue
            out_area = poly.difference(land).area
            d_coast = poly.distance(coast)
            if out_area < 1e-6 and land.covers(poly) and d_coast >= MIN_ESPLANADE_M:
                wf_edges: list[int] = []
                n_v = len(rounded)
                for ei in range(n_v):
                    a_pt, b_pt = rounded[ei], rounded[(ei + 1) % n_v]
                    mid = Point(0.5 * (a_pt[0] + b_pt[0]), 0.5 * (a_pt[1] + b_pt[1]))
                    edge_ln = LineString([a_pt, b_pt])
                    if ei != 0 and (mid.distance(coast) <= 14.0 or edge_ln.distance(coast) <= 8.0):
                        # Only mark true shoreline-facing edges, never the inland street edge 0
                        # or cross-street edges whose midpoints are far inland (> 20 m).
                        if mid.distance(coast) <= 18.0:
                            wf_edges.append(ei)
                if not wf_edges:
                    # Fallback: edge(s) with minimum distance to coast excluding edge 0
                    best_ei = min(
                        range(1, n_v),
                        key=lambda ei: LineString([rounded[ei], rounded[(ei + 1) % n_v]]).distance(coast),
                    )
                    wf_edges = [best_ei]
                return poly, rounded, wf_edges

    raise RuntimeError(f"Failed to snap waterfront polygon at ({cx:.1f}, {cy:.1f}) inside land with >= {MIN_ESPLANADE_M} m collar")


def build_inland_poly(cx: float, cy: float, w: float, d: float, hdg_deg: float) -> tuple[Polygon, list[list[float]]]:
    """Build a crisp CCW 4-vertex oriented inland parcel."""
    rad = math.radians(hdg_deg)
    ux, uy = math.cos(rad), math.sin(rad)
    vx, vy = -uy, ux
    hw, hd = 0.5 * w, 0.5 * d
    raw = [
        (cx - ux * hw - vx * hd, cy - uy * hw - vy * hd),
        (cx + ux * hw - vx * hd, cy + uy * hw - vy * hd),
        (cx + ux * hw + vx * hd, cy + uy * hw + vy * hd),
        (cx - ux * hw + vx * hd, cy - uy * hw + vy * hd),
    ]
    rounded = _round_ring(raw)
    return Polygon(rounded), rounded


def _separate_close_inland_pairs(
    geoms: dict[str, tuple[Polygon, list[list[float]], bool]],
    land: Any,
    coast: Any,
    min_clearance_m: float = MIN_SLOT_CLEARANCE_M + 0.5,
) -> None:
    """Iterative safeguard ensuring every slot pair has >= ``min_clearance_m`` clearance."""
    sids = list(geoms.keys())
    for _it in range(20):
        moved = False
        for i in range(len(sids)):
            for j in range(i + 1, len(sids)):
                a, b = sids[i], sids[j]
                pa, ra, wf_a = geoms[a]
                pb, rb, wf_b = geoms[b]
                dist = pa.distance(pb)
                if dist >= min_clearance_m:
                    continue
                push = (min_clearance_m - dist) + 1.0
                dx = pb.centroid.x - pa.centroid.x
                dy = pb.centroid.y - pa.centroid.y
                dl = math.hypot(dx, dy) or 1.0
                ux, uy = dx / dl, dy / dl

                # Prefer moving non-waterfront slot(s) along dividing street vector
                if not wf_b:
                    cand_rb = _round_ring([(x + ux * push, y + uy * push) for x, y in rb])
                    cand_pb = Polygon(cand_rb)
                    if land.covers(cand_pb) and cand_pb.distance(coast) > WATERFRONT_DETECT_M:
                        geoms[b] = (cand_pb, cand_rb, wf_b)
                        moved = True
                        continue
                if not wf_a:
                    cand_ra = _round_ring([(x - ux * push, y - uy * push) for x, y in ra])
                    cand_pa = Polygon(cand_ra)
                    if land.covers(cand_pa) and cand_pa.distance(coast) > WATERFRONT_DETECT_M:
                        geoms[a] = (cand_pa, cand_ra, wf_a)
                        moved = True
        if not moved:
            break


def _compute_curb_entries(
    slot_id: str,
    ring: list[list[float]],
    pad_z: float,
    wf_edges: list[int],
    land: Any,
) -> list[list[float]]:
    """Compute land-facing ``curb_entry_points`` cleanly at ``pad_z`` strictly inside ``land``."""
    n = len(ring)
    wf_set = set(wf_edges)

    def _edge_mid(ei: int) -> list[float]:
        a, b = ring[ei], ring[(ei + 1) % n]
        return [round(0.5 * (a[0] + b[0]), 1), round(0.5 * (a[1] + b[1]), 1), round(pad_z, 2)]

    # Edge 0 -> 1 is always the primary inland street edge
    # (for bx_rpt, edge 0 -> 1 is the Richman Plaza east-side overpass landing).
    primary = _edge_mid(0)

    if wf_set:
        # Pick side land-facing cross-street edge (prefer edge 1 -> 2, else last edge N-1 -> 0)
        cand_edges = [ei for ei in (1, n - 1) if ei not in wf_set]
        if not cand_edges:
            cand_edges = [ei for ei in range(1, n) if ei not in wf_set]
        secondary = _edge_mid(cand_edges[0])
    else:
        secondary = _edge_mid(2)

    entries = [primary, secondary]
    for ep in entries:
        if not land.covers(Point(ep[0], ep[1])):
            raise RuntimeError(f"{slot_id} curb entry point {ep} lies outside land_game_v6.geojson")
    return entries


def restitch_manifest(
    manifest_path: Path = DEFAULT_MANIFEST,
    land_path: Path = DEFAULT_LAND,
    refs_dir: Path = DEFAULT_REFS,
    audit_md_path: Path = DEFAULT_AUDIT_MD,
    audit_json_path: Path = DEFAULT_AUDIT_JSON,
    write: bool = True,
) -> dict[str, Any]:
    slots = json.loads(manifest_path.read_text(encoding="utf-8"))
    if len(slots) != EXPECTED_SLOT_COUNT:
        raise ValueError(f"Expected {EXPECTED_SLOT_COUNT} slots in {manifest_path}, found {len(slots)}")

    land, major_parts, coast = load_land_geometry(land_path)

    # 1. Build restitched parcel polygons for all 34 slots
    geoms: dict[str, tuple[Polygon, list[list[float]], bool]] = {}
    wf_edges_map: dict[str, list[int]] = {}
    gt_stats_map: dict[str, dict[str, Any]] = {}

    for slot in slots:
        sid = str(slot["slot_id"])
        if sid not in PARCEL_SPECS:
            raise KeyError(f"Missing PARCEL_SPECS entry for {sid}")
        sp = PARCEL_SPECS[sid]
        base_cx, base_cy, base_hdg = BASELINE_ANCHORS[sid]
        gt_stats_map[sid] = _read_ground_truth_stats(sid, refs_dir)

        if "anchor" in sp:
            cx, cy = float(sp["anchor"][0]), float(sp["anchor"][1])
        else:
            cx = base_cx + float(sp["shift"][0])
            cy = base_cy + float(sp["shift"][1])

        if sp["waterfront"]:
            poly, ring, wf_edges = build_waterfront_poly(
                cx,
                cy,
                float(sp["w"]),
                float(sp["d"]),
                float(sp["esplanade_m"]),
                major_parts,
                land,
                coast,
            )
            geoms[sid] = (poly, ring, True)
            wf_edges_map[sid] = wf_edges
        else:
            hdg = float(sp.get("hdg", base_hdg))
            poly, ring = build_inland_poly(cx, cy, float(sp["w"]), float(sp["d"]), hdg)
            geoms[sid] = (poly, ring, False)
            wf_edges_map[sid] = []

    # 2. Enforce >= 18.0 m minimum street-corridor clearance between all 32 slots
    _separate_close_inland_pairs(geoms, land, coast, min_clearance_m=MIN_SLOT_CLEARANCE_M + 0.5)

    # 3. Compute pairwise distances, minimum neighbor clearances & bluff_neighbors metadata
    sids = [str(s["slot_id"]) for s in slots]
    slot_by_id = {str(s["slot_id"]): s for s in slots}
    min_neighbor: dict[str, tuple[str, float]] = {sid: ("", 1e9) for sid in sids}
    bluff_map: dict[str, list[dict[str, Any]]] = {sid: [] for sid in sids}
    global_min_clearance = 1e9

    for i in range(len(sids)):
        for j in range(i + 1, len(sids)):
            a, b = sids[i], sids[j]
            pa, pb = geoms[a][0], geoms[b][0]
            dist = float(pa.distance(pb))
            if dist < global_min_clearance:
                global_min_clearance = dist
            if dist < min_neighbor[a][1]:
                min_neighbor[a] = (b, dist)
            if dist < min_neighbor[b][1]:
                min_neighbor[b] = (a, dist)

            # Same-borough (same landmass) bluff retaining-collar detection
            sa, sb = slot_by_id[a], slot_by_id[b]
            za, zb = float(sa["pad_z"]), float(sb["pad_z"])
            dz_abs = abs(za - zb)
            if sa["borough"] == sb["borough"] and dist <= BLUFF_MAX_DIST_M and dz_abs >= BLUFF_MIN_DZ_M:
                pt_a, pt_b = nearest_points(pa, pb)
                vx, vy = pt_b.x - pt_a.x, pt_b.y - pt_a.y
                vl = math.hypot(vx, vy) or 1.0
                ux, uy = vx / vl, vy / vl
                direct_grade_pct = round(dz_abs / max(dist, 1.0) * 100.0, 2)
                bluff_map[a].append({
                    "partner_slot_id": b,
                    "delta_z": round(zb - za, 2),
                    "abs_delta_z": round(dz_abs, 2),
                    "role": "upper_bluff" if za > zb else "lower_toe",
                    "edge_clearance_m": round(dist, 2),
                    "collar_direction_xy": [round(ux, 4), round(uy, 4)],
                    "collar_azimuth_deg": round(math.degrees(math.atan2(uy, ux)), 2),
                    "retaining_collar_type": "retaining_wall_and_stair",
                    "max_street_grade_pct": MAX_STREET_GRADE_PCT,
                    "direct_grade_pct": direct_grade_pct,
                })
                bluff_map[b].append({
                    "partner_slot_id": a,
                    "delta_z": round(za - zb, 2),
                    "abs_delta_z": round(dz_abs, 2),
                    "role": "upper_bluff" if zb > za else "lower_toe",
                    "edge_clearance_m": round(dist, 2),
                    "collar_direction_xy": [round(-ux, 4), round(-uy, 4)],
                    "collar_azimuth_deg": round(math.degrees(math.atan2(-uy, -ux)), 2),
                    "retaining_collar_type": "retaining_wall_and_stair",
                    "max_street_grade_pct": MAX_STREET_GRADE_PCT,
                    "direct_grade_pct": direct_grade_pct,
                })

    # 4. Assemble updated slot records & validate every single contract
    updated_slots: list[dict[str, Any]] = []
    audit_rows: list[dict[str, Any]] = []
    seen_dims: set[tuple[float, float]] = set()

    for slot in slots:
        sid = str(slot["slot_id"])
        poly, ring, is_wf = geoms[sid]
        wf_edges = wf_edges_map[sid]
        pad_z = float(slot["pad_z"])

        # Measure primary dimensions from edge 0->1 and edge 1->2
        w_m = round(math.hypot(ring[1][0] - ring[0][0], ring[1][1] - ring[0][1]), 1)
        d_m = round(math.hypot(ring[2][0] - ring[1][0], ring[2][1] - ring[1][1]), 1)
        hdg_deg = round(math.degrees(math.atan2(ring[1][1] - ring[0][1], ring[1][0] - ring[0][0])), 2)
        d_coast = round(float(poly.distance(coast)), 2)
        out_area = round(float(poly.difference(land).area), 4)

        # Contract validations
        if not poly.is_valid or out_area > 1e-6 or not land.covers(poly):
            raise AssertionError(f"{sid} extends outside land_game_v6.geojson (out_area={out_area})")
        if is_wf:
            if not (MIN_ESPLANADE_M <= d_coast <= 12.0):
                raise AssertionError(f"{sid} waterfront esplanade clearance {d_coast}m not in [{MIN_ESPLANADE_M}, 12.0]")
            if not wf_edges or 0 in wf_edges:
                raise AssertionError(f"{sid} invalid waterfront_edge_indices={wf_edges}")
        else:
            if d_coast <= WATERFRONT_DETECT_M:
                raise AssertionError(f"{sid} inland slot within {WATERFRONT_DETECT_M}m of shoreline ({d_coast}m)")

        if (w_m, d_m) in seen_dims:
            raise AssertionError(f"Duplicate stamped dimensions ({w_m} x {d_m}) on {sid}")
        seen_dims.add((w_m, d_m))

        curb_entries = _compute_curb_entries(sid, ring, pad_z, wf_edges, land)

        rec: dict[str, Any] = {
            "slot_id": sid,
            "borough": slot["borough"],
            "wave": int(slot["wave"]),
            "archetype": slot["archetype"],
            "footprint_polygon_world": ring,
            "pad_z": slot["pad_z"],
            "curb_entry_points": curb_entries,
            "streaming_radius_m": slot["streaming_radius_m"],
        }
        if is_wf:
            rec["waterfront"] = True
            rec["waterfront_edge_indices"] = wf_edges
        if bluff_map[sid]:
            for bm in bluff_map[sid]:
                if bm["direct_grade_pct"] > MAX_STREET_GRADE_PCT:
                    raise AssertionError(
                        f"Bluff pair {sid}<->{bm['partner_slot_id']} grade {bm['direct_grade_pct']}% > {MAX_STREET_GRADE_PCT}%"
                    )
            rec["bluff_neighbors"] = bluff_map[sid]

        updated_slots.append(rec)

        nb_id, nb_dist = min_neighbor[sid]
        audit_rows.append({
            "slot_id": sid,
            "borough": slot["borough"],
            "wave": int(slot["wave"]),
            "archetype": slot["archetype"],
            "size_class": PARCEL_SPECS[sid]["class"],
            "width_m": w_m,
            "depth_m": d_m,
            "verts": len(ring),
            "heading_deg": hdg_deg,
            "area_m2": round(float(poly.area), 1),
            "pad_z": pad_z,
            "nearest_slot": nb_id,
            "min_clearance_m": round(nb_dist, 2),
            "waterfront": is_wf,
            "waterfront_edge_indices": wf_edges,
            "shore_collar_m": d_coast,
            "outside_land_m2": out_area,
            "bluff_neighbors": [
                f"{b['partner_slot_id']} ({b['delta_z']:+.1f}m, {b['direct_grade_pct']:.1f}%)"
                for b in bluff_map[sid]
            ],
            "curb_entry_count": len(curb_entries),
            "ground_truth": gt_stats_map[sid],
        })

    if global_min_clearance < MIN_SLOT_CLEARANCE_M:
        raise AssertionError(
            f"Global minimum inter-slot clearance {global_min_clearance:.2f}m < {MIN_SLOT_CLEARANCE_M}m"
        )

    # 5. Write updated manifest + Markdown/JSON seam audit reports
    summary = {
        "slot_count": len(updated_slots),
        "wave1_count": sum(1 for s in updated_slots if s["wave"] == 1),
        "wave2_count": sum(1 for s in updated_slots if s["wave"] == 2),
        "waterfront_count": sum(1 for s in updated_slots if s.get("waterfront")),
        "bluff_tagged_count": sum(1 for s in updated_slots if s.get("bluff_neighbors")),
        "global_min_clearance_m": round(global_min_clearance, 2),
        "max_outside_land_m2": max(r["outside_land_m2"] for r in audit_rows),
        "unique_dimension_pairs": len(seen_dims),
        "slots": audit_rows,
    }

    if write:
        manifest_path.write_text(json.dumps(updated_slots, indent=2) + "\n", encoding="utf-8")
        audit_md_path.parent.mkdir(parents=True, exist_ok=True)
        audit_json_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

        md_lines = [
            f"# {EXPECTED_SLOT_COUNT}-Slot Manifest Seam, Shoreline & Bluff Audit",
            "",
            f"- **Total Slots:** `{summary['slot_count']}` (`{summary['wave1_count']}` Wave 1 + `{summary['wave2_count']}` Wave 2)",
            f"- **Unique `(width x depth)` Parcel Sizes:** `{summary['unique_dimension_pairs']}/{EXPECTED_SLOT_COUNT}`",
            f"- **Global Minimum Inter-Slot Clearance:** `{summary['global_min_clearance_m']:.2f} m` (gate `>= {MIN_SLOT_CLEARANCE_M:.1f} m`)",
            f"- **Waterfront Shoreline-Snapped Slots:** `{summary['waterfront_count']}` (`0.0 m²` outside `land_game_v6.geojson`)",
            f"- **Bluff Retaining-Collar Tagged Slots:** `{summary['bluff_tagged_count']}` (`<= {MAX_STREET_GRADE_PCT:.0f}%` direct grade)",
            "",
            "| Slot | Wave | Archetype | Dimensions (m) | Verts | Min Neighbor Clearance | Waterfront / Collar | Bluff Tags |",
            "| :--- | :---: | :--- | :---: | :---: | :--- | :--- | :--- |",
        ]
        for r in audit_rows:
            wf_str = (
                f"**YES** (`{r['shore_collar_m']:.1f}m`, edges `{r['waterfront_edge_indices']}`)"
                if r["waterfront"]
                else f"No (`{r['shore_collar_m']:.1f}m`)"
            )
            bluff_str = ", ".join(r["bluff_neighbors"]) if r["bluff_neighbors"] else "—"
            md_lines.append(
                f"| `{r['slot_id']}` | {r['wave']} | `{r['archetype']}` | "
                f"{r['width_m']:.1f} x {r['depth_m']:.1f} | {r['verts']} | "
                f"`{r['min_clearance_m']:.1f}m` (`{r['nearest_slot']}`) | "
                f"{wf_str} | {bluff_str} |"
            )
        audit_md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Restitch and validate all 34 slots in config/slots_manifest.json.")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--land", type=Path, default=DEFAULT_LAND)
    parser.add_argument("--refs-dir", type=Path, default=DEFAULT_REFS)
    parser.add_argument("--audit-md", type=Path, default=DEFAULT_AUDIT_MD)
    parser.add_argument("--audit-json", type=Path, default=DEFAULT_AUDIT_JSON)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    summary = restitch_manifest(
        manifest_path=args.manifest,
        land_path=args.land,
        refs_dir=args.refs_dir,
        audit_md_path=args.audit_md,
        audit_json_path=args.audit_json,
        write=not args.dry_run,
    )
    print(
        f"[OK] Restitched {summary['slot_count']} slots | "
        f"unique_sizes={summary['unique_dimension_pairs']}/{EXPECTED_SLOT_COUNT} | "
        f"min_clearance={summary['global_min_clearance_m']:.2f}m | "
        f"waterfront={summary['waterfront_count']} | "
        f"bluff_tagged={summary['bluff_tagged_count']} | "
        f"max_out={summary['max_outside_land_m2']:.4f}m^2"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
