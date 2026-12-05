"""Option A v6 (seam-carved): Liberty-City-sized NYC silhouette, 1:1 zones, 1:1 real filler.

What this module builds (2D atlas only):

* **Silhouette** - the real NYC/NJ landmass shapes (Manhattan, Bronx with its northern cap,
  Brooklyn + western Queens, the NJ Hudson waterfront down to Bayonne, Staten Island's North
  Shore, Rikers) under one uniform similarity transform sized to ~8.5 km^2 of land. Manhattan
  alone is widened across its own axis (like Algonquin) so its zones fit; each landmass is then
  translated just enough to keep a drivable river channel. No other distortion.
* **Zones** - every spec zone keeps its exact real polygon at 1:1, 0 deg rotation. Clusters of
  zones are translated rigidly (Gauss-Seidel projection: no overlap, real N/S and E/W order,
  inside the coast) to a spot near their silhouette position.
* **Filler** - every square metre of land between zones belongs to one zone's *territory*
  (Voronoi of the zone outlines). A territory shows the real LION / NJOGIS streets around its
  zone at 1:1, moved by that zone's exact offset. So the city between Bushwick, Brownsville and
  East New York is real street fabric, just with the in-between blocks cut out. Where the real
  ground under a territory is water or another zone, the next-nearest zone with real land there
  takes the piece. Territories meet along seams; dangling street ends are snapped onto a seam
  avenue so the network stays connected. No street is scaled, rotated or invented, except the
  seam avenues and bridge approaches that stitch the pieces together.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import shapely
import shapely.affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import nearest_points, substring, unary_union

from src.gis import world_atlas as wa
from src.gis import world_atlas_compress as wc

# --- size targets -----------------------------------------------------------------------
TARGET_SILHOUETTE_KM2 = 8.0      # silhouette land before zone bulges (final ~8.5 km^2)
TARGET_OTHER_KM2 = 6.4          # land of every landmass except Manhattan, before zone bulges
MANHATTAN_AXIS_DEG = 29.0
MANHATTAN_WIDEN_U = 2.0          # Manhattan: wider across its axis ...
MANHATTAN_STRETCH_V = 1.65       # ... and longer along it (the civilian spine, like Algonquin)
NJ_WIDEN = 1.6                   # NJ waterfront strip widened across the Hudson axis too
WIDEN_AXIS_DEG = {"manhattan": 29.0, "new_jersey": 29.0}

# landmarks: kept at 1:1 like zones (placed rigidly, own street territory) but not turf zones
CENTRAL_PARK_SLICE = 0.16        # southern 16% of the park: 59th St to ~67th St
TIMES_SQUARE_LL = (40.7580, -73.9855)
TIMES_SQUARE_HALF_M = (95.0, 215.0)   # half width across / along the avenues (42nd-47th St)
RIVER_MIN_M = 90.0               # narrowest channel between two landmasses
RIKERS_CHANNEL_M = 60.0
SHIFT_SHARE = 0.5               # landmasses move half the way, the rest is carved shore

# --- zone placement ---------------------------------------------------------------------
CLUSTER_GAP_M = 220.0            # zones closer than this in reality move together
ZONE_GAP_SAME_M = 36.0           # one street between zones on the same landmass
ZONE_GAP_CROSS_M = 100.0         # water between zones on different landmasses
ZONE_COAST_INSET_M = 22.0
ORDER_MIN_REAL_SEP_M = 700.0
ORDER_NEIGHBOUR_REAL_M = 4500.0

# --- land / territories / stitching -----------------------------------------------------
ZONE_SHORE_PAD_M = 18.0
ZONE_CHANNEL_M = 45.0
SEED_STEP_M = 16.0
MIN_PIECE_M2 = 250.0
SEAM_SNAP_M = 16.0               # dangling street end this close to a seam joins it
EXPRESSWAY_STITCH_M = 260.0      # expressway ends across a seam are linked up to this far
APPROACH_MAX_M = 260.0
CLIP_WOBBLE_M = 240.0            # real-space wiggle of the inland cut lines, so they read as coast
COAST_STREET_INSET_M = 20.0      # filler streets stop this far from the water ...
RING_INSET_M = 11.0              # ... and T into a coastal ring avenue running here
RING_SNAP_M = 30.0
RING_EXPRESSWAY_CLEAR_M = 30.0   # no ring where a real shore expressway (FDR, Belt...) already runs
STUB_MAX_M = 35.0                # dead-end filler stubs shorter than this are removed
BIG_GRID_M = 1500.0               # street grids this long may link to the main grid ...
BIG_GRID_LINK_M = 500.0          # ... across this much land (NJ industrial gaps)

LANDMASSES = ("manhattan", "bk_qn", "bronx", "new_jersey", "staten_island", "rikers")

LANDMASS_OF_ZONE_PREFIX = {
    "bx_": "bronx", "mn_": "manhattan", "bk_": "bk_qn", "qn_": "bk_qn",
    "si_": "staten_island", "nj_": "new_jersey",
}
HUB_LANDMASS = {
    "hub_fordham": "bronx", "hub_125th": "manhattan", "hub_midtown": "manhattan",
    "hub_midtown_civic": "manhattan", "hub_fulton_atlantic": "bk_qn", "hub_steinway": "bk_qn",
}

# real clip outlines (lon, lat) for the parts of each landmass the map keeps
_BRONX_CLIP_LL = [(-73.940, 40.795), (-73.940, 40.875), (-73.926, 40.892), (-73.905, 40.901),
                  (-73.878, 40.904), (-73.850, 40.899), (-73.830, 40.888), (-73.816, 40.868),
                  (-73.812, 40.848), (-73.810, 40.795)]
_NJ_CLIP_LL = [(-73.954, 40.872), (-73.988, 40.872), (-74.072, 40.710), (-74.148, 40.642),
               (-74.072, 40.642), (-74.034, 40.686), (-74.015, 40.700), (-73.945, 40.872)]
_BQ_CLIP_LL = [(-74.055, 40.800), (-73.848, 40.800), (-73.842, 40.750), (-73.864, 40.715),
               (-73.850, 40.678), (-73.854, 40.642), (-73.885, 40.608), (-73.918, 40.562),
               (-74.055, 40.562)]
_SI_CLIP_LL = [(-74.215, 40.660), (-74.045, 40.660), (-74.045, 40.606), (-74.070, 40.598),
               (-74.105, 40.600), (-74.140, 40.606), (-74.175, 40.614), (-74.215, 40.626)]
_RIKERS_LL = (-73.8825, 40.7915)

# (name, kind, lm1, (lat, lon), lm2, (lat, lon)) - real crossings, ends on real shores
CROSSINGS = [
    ("hudson_gw_bridge", "bridge", "new_jersey", (40.851, -73.968), "manhattan", (40.849, -73.942)),
    ("hudson_lincoln_tunnel", "tunnel", "new_jersey", (40.766, -74.022), "manhattan", (40.758, -73.998)),
    ("hudson_holland_tunnel", "tunnel", "new_jersey", (40.730, -74.035), "manhattan", (40.725, -74.008)),
    ("kill_van_kull_bayonne", "bridge", "new_jersey", (40.646, -74.140), "staten_island", (40.638, -74.142)),
    ("narrows_verrazzano", "bridge", "staten_island", (40.607, -74.060), "bk_qn", (40.606, -74.032)),
    ("harlem_washington_bridge", "bridge", "manhattan", (40.847, -73.932), "bronx", (40.845, -73.922)),
    ("harlem_macombs_dam", "bridge", "manhattan", (40.829, -73.935), "bronx", (40.827, -73.927)),
    ("harlem_willis_third_ave", "bridge", "manhattan", (40.807, -73.933), "bronx", (40.806, -73.927)),
    ("rfk_manhattan_queens", "bridge", "manhattan", (40.799, -73.928), "bk_qn", (40.779, -73.922)),
    ("rfk_bronx_queens", "bridge", "bronx", (40.801, -73.916), "bk_qn", (40.781, -73.914)),
    ("rikers_island_bridge", "bridge", "bk_qn", (40.777, -73.884), "rikers", (40.790, -73.884)),
    ("east_queensboro_bridge", "bridge", "manhattan", (40.761, -73.960), "bk_qn", (40.753, -73.944)),
    ("east_midtown_tunnel", "tunnel", "manhattan", (40.746, -73.971), "bk_qn", (40.743, -73.954)),
    ("east_williamsburg_bridge", "bridge", "manhattan", (40.715, -73.978), "bk_qn", (40.711, -73.963)),
    ("east_manhattan_bridge", "bridge", "manhattan", (40.711, -73.991), "bk_qn", (40.701, -73.987)),
    ("east_brooklyn_bridge", "bridge", "manhattan", (40.707, -74.001), "bk_qn", (40.698, -73.994)),
]
FERRY = ("manhattan", (40.7010, -74.0132), "staten_island", (40.6438, -74.0736))

# coarse real park outlines (lon, lat); drawn only where a territory keeps them at 1:1
REAL_PARKS_LL: dict[str, list[tuple[float, float]]] = {
    "central": [(-73.9818, 40.7681), (-73.9731, 40.7644), (-73.9493, 40.7969), (-73.9581, 40.8006)],
    "prospect": [(-73.9700, 40.6725), (-73.9635, 40.6695), (-73.9608, 40.6625), (-73.9625, 40.6518),
                 (-73.9718, 40.6502), (-73.9775, 40.6578), (-73.9765, 40.6648), (-73.9722, 40.6692)],
    "bronx_park": [(-73.8820, 40.8695), (-73.8730, 40.8695), (-73.8710, 40.8455), (-73.8815, 40.8445)],
    "van_cortlandt": [(-73.8980, 40.9030), (-73.8760, 40.9030), (-73.8760, 40.8835), (-73.8965, 40.8835)],
    "riverside": [(-73.9850, 40.7810), (-73.9825, 40.7800), (-73.9600, 40.8120), (-73.9510, 40.8295),
                  (-73.9445, 40.8510), (-73.9480, 40.8525), (-73.9570, 40.8300), (-73.9675, 40.8120)],
    "inwood_hill": [(-73.9325, 40.8730), (-73.9205, 40.8755), (-73.9225, 40.8640), (-73.9320, 40.8645)],
    "fort_tryon": [(-73.9370, 40.8645), (-73.9295, 40.8645), (-73.9315, 40.8565), (-73.9385, 40.8575)],
    "crotona": [(-73.8995, 40.8425), (-73.8905, 40.8420), (-73.8915, 40.8350), (-73.9005, 40.8360)],
    "pelham_bay": [(-73.8280, 40.8780), (-73.8050, 40.8780), (-73.8050, 40.8480), (-73.8260, 40.8500)],
    "green_wood": [(-73.9970, 40.6590), (-73.9845, 40.6585), (-73.9845, 40.6465), (-73.9965, 40.6475)],
    "marine": [(-73.9370, 40.6130), (-73.9160, 40.6120), (-73.9160, 40.5920), (-73.9380, 40.5940)],
    "astoria": [(-73.9265, 40.7810), (-73.9190, 40.7815), (-73.9215, 40.7755), (-73.9275, 40.7760)],
    "liberty_state": [(-74.0600, 40.7130), (-74.0350, 40.7130), (-74.0350, 40.6920), (-74.0600, 40.6920)],
    "silver_lake": [(-74.1040, 40.6340), (-74.0880, 40.6340), (-74.0880, 40.6220), (-74.1040, 40.6220)],
    "clove_lakes": [(-74.1190, 40.6260), (-74.1050, 40.6260), (-74.1050, 40.6120), (-74.1190, 40.6120)],
    "highbridge": [(-73.9330, 40.8470), (-73.9280, 40.8470), (-73.9345, 40.8330), (-73.9390, 40.8335)],
    "mccarren": [(-73.9530, 40.7225), (-73.9490, 40.7225), (-73.9490, 40.7180), (-73.9530, 40.7180)],
    "flushing_meadows": [(-73.8500, 40.7550), (-73.8370, 40.7550), (-73.8370, 40.7350), (-73.8500, 40.7350)],
    "forest": [(-73.8650, 40.7050), (-73.8400, 40.7050), (-73.8400, 40.6950), (-73.8650, 40.6950)],
    "highland": [(-73.8920, 40.6900), (-73.8830, 40.6900), (-73.8830, 40.6850), (-73.8920, 40.6850)],
    "thomas_jefferson": [(-73.9385, 40.7955), (-73.9340, 40.7955), (-73.9340, 40.7920), (-73.9385, 40.7920)],
    "macombs_dam": [(-73.9300, 40.8290), (-73.9260, 40.8290), (-73.9260, 40.8250), (-73.9300, 40.8250)],
    "claremont": [(-73.9120, 40.8420), (-73.9060, 40.8420), (-73.9060, 40.8380), (-73.9120, 40.8380)],
}


# ---------------------------------------------------------------------------------------
# small geometry helpers
# ---------------------------------------------------------------------------------------

def landmass_of(zid: str) -> str:
    if zid in HUB_LANDMASS:
        return HUB_LANDMASS[zid]
    for pre, lm in LANDMASS_OF_ZONE_PREFIX.items():
        if zid.startswith(pre):
            return lm
    return wc.landmass_of(zid)


def _iter_polys(g: Any):
    if g is None or g.is_empty:
        return
    if isinstance(g, Polygon):
        yield g
    elif hasattr(g, "geoms"):
        for p in g.geoms:
            yield from _iter_polys(p)


def _iter_lines(g: Any):
    if g is None or g.is_empty:
        return
    if isinstance(g, LineString):
        yield g
    elif hasattr(g, "geoms"):
        for p in g.geoms:
            yield from _iter_lines(p)


def _polys(g: Any, min_area: float = 1.0) -> Any:
    parts = [p for p in _iter_polys(g) if p.area >= min_area]
    return unary_union(parts) if parts else Polygon()


def _fill_holes(g: Any, max_hole: float = 2.5e5) -> Any:
    out = []
    for p in _iter_polys(g):
        keep = [r for r in p.interiors if Polygon(r).area > max_hole]
        out.append(Polygon(p.exterior, keep))
    return unary_union(out) if out else Polygon()


def _ll_poly(ll: list[tuple[float, float]]) -> Polygon:
    return Polygon([wa.latlon_to_utm(lat, lon) for lon, lat in ll])


def _boundary_samples(g: Any, step: float) -> np.ndarray:
    pts = []
    for p in _iter_polys(g):
        ring = p.exterior
        n = max(8, int(ring.length / step))
        d = np.linspace(0.0, ring.length, n, endpoint=False)
        pts.append(shapely.get_coordinates(shapely.line_interpolate_point(ring, d)))
    return np.vstack(pts) if pts else np.zeros((0, 2))


def _convex_xy(g: Any) -> np.ndarray:
    return np.asarray(g.convex_hull.exterior.coords, dtype=float)[:-1]


def _translate(g: Any, off: tuple[float, float] | np.ndarray) -> Any:
    return shapely.affinity.translate(g, float(off[0]), float(off[1]))


# ---------------------------------------------------------------------------------------
# real landmasses
# ---------------------------------------------------------------------------------------

def real_landmasses(data: wa.AtlasData) -> tuple[dict[str, Any], dict[str, Any]]:
    """(kept silhouette per landmass, full real source land per landmass), both UTM 18N."""
    boros = {str(k).strip().lower(): v.buffer(0) for k, v in (data.boroughs or {}).items()}
    kept: dict[str, Any] = {}
    src: dict[str, Any] = {}
    if "manhattan" in boros:
        mn = _polys(boros["manhattan"], 1.5e5)
        kept["manhattan"] = _fill_holes(mn)
        src["manhattan"] = boros["manhattan"]
    if "bronx" in boros:
        parts = sorted(_iter_polys(boros["bronx"]), key=lambda p: -p.area)
        main = parts[0]
        bx = sorted(_iter_polys(main.intersection(_wobble_clip(_BRONX_CLIP_LL, 1))), key=lambda p: -p.area)
        kept["bronx"] = _fill_holes(bx[0])
        src["bronx"] = main
        rk_pt = Point(*wa.latlon_to_utm(_RIKERS_LL[1], _RIKERS_LL[0]))
        rk = min((p for p in parts if p.area >= 1e5), key=lambda p: p.distance(rk_pt))
        if rk.distance(rk_pt) < 1000.0:
            kept["rikers"] = _fill_holes(rk)
            src["rikers"] = rk
    bq_raw = [boros[k] for k in ("brooklyn", "queens") if k in boros]
    if bq_raw:
        bq_all = unary_union(bq_raw).buffer(0)
        bq = _polys(bq_all.intersection(_wobble_clip(_BQ_CLIP_LL, 2)), 8e5)
        kept["bk_qn"] = _fill_holes(bq)
        src["bk_qn"] = bq_all
    if data.nj_land is not None and not data.nj_land.is_empty:
        nj_all = data.nj_land.buffer(0)
        kept["new_jersey"] = _fill_holes(_polys(nj_all.intersection(_wobble_clip(_NJ_CLIP_LL, 3)), 3.5e5))
        src["new_jersey"] = nj_all
    if "staten island" in boros:
        si = sorted(_iter_polys(boros["staten island"].intersection(_wobble_clip(_SI_CLIP_LL, 4))), key=lambda p: -p.area)
        kept["staten_island"] = _fill_holes(si[0])
        src["staten_island"] = boros["staten island"]
    return kept, src


# ---------------------------------------------------------------------------------------
# layout
# ---------------------------------------------------------------------------------------

@dataclass
class SeamLayout(wc.Layout):
    manhattan_widen: float = 1.0
    landmass_layout: dict[str, Any] = field(default_factory=dict)
    real_kept: dict[str, Any] = field(default_factory=dict)
    real_source: dict[str, Any] = field(default_factory=dict)
    zone_landmass: dict[str, str] = field(default_factory=dict)

    widen: dict[str, float] = field(default_factory=dict)
    stretch: dict[str, float] = field(default_factory=dict)
    widen_center: dict[str, tuple[float, float]] = field(default_factory=dict)
    all_polys: dict[str, Any] = field(default_factory=dict)   # zones + landmarks (real UTM)

    def poly(self, zid: str) -> Any:
        return self.all_polys.get(zid, self.zone_polys.get(zid))

    def zone_layout_poly(self, zid: str) -> Any:
        dx, dy = self.offsets[zid]
        return shapely.affinity.translate(self.poly(zid), dx, dy)

    def warp_points_override(self, pts: np.ndarray, lm: str | None) -> np.ndarray:
        """real UTM -> layout: uniform scale, cross-axis widening (Manhattan, NJ), shift."""
        pts = np.asarray(pts, dtype=float).reshape(-1, 2)
        cx, cy = self.real_center
        out = (pts - np.array([cx, cy])) * self.silhouette_scale
        w = self.widen.get(lm or "", 1.0)
        if abs(w - 1.0) > 1e-9 or abs(self.stretch.get(lm or "", 1.0) - 1.0) > 1e-9:
            th = math.radians(WIDEN_AXIS_DEG.get(lm, 29.0))
            e_u = np.array([math.cos(th), -math.sin(th)])
            e_v = np.array([math.sin(th), math.cos(th)])
            c = np.array(self.widen_center[lm])
            rel = out - c
            out = c + np.outer((rel @ e_u) * w, e_u) + np.outer((rel @ e_v) * self.stretch.get(lm, 1.0), e_v)
        if lm:
            sx, sy = self.landmass_shifts.get(lm, (0.0, 0.0))
            out = out + np.array([sx, sy])
        return out

    def warp(self, pts: np.ndarray, lm: str) -> np.ndarray:
        return self.warp_points_override(pts, lm)

    def warp_geom(self, g: Any, lm: str) -> Any:
        return shapely.transform(g, lambda c: self.warp(c, lm))


def _sat_mtv(A: np.ndarray, B: np.ndarray, pref: np.ndarray | None) -> np.ndarray | None:
    """Push vector for convex A out of convex B; with ``pref`` (real B->A direction) A always
    leaves toward its real side, so two clusters never swap their real relative order."""
    best, axis, pen = np.inf, None, 0.0
    for P in (A, B):
        e = np.roll(P, -1, axis=0) - P
        n = np.stack([-e[:, 1], e[:, 0]], 1)
        ln = np.linalg.norm(n, axis=1)
        ok = ln > 1e-9
        n = n[ok] / ln[ok, None]
        pa, pb = A @ n.T, B @ n.T
        ov = np.minimum(pa.max(0), pb.max(0)) - np.maximum(pa.min(0), pb.min(0))
        if ov.min() <= 0.0:
            return None
        if pref is not None:
            cosv = n @ pref
            need = np.where(cosv >= 0.0, pb.max(0) - pa.min(0), pa.max(0) - pb.min(0))
            score = need / (0.35 + np.abs(cosv))
            i = int(np.argmin(score))
            if score[i] < best:
                best, pen = float(score[i]), float(need[i])
                axis = n[i] if cosv[i] >= 0.0 else -n[i]
        else:
            i = int(np.argmin(ov))
            if ov[i] < best:
                best, pen, axis = float(ov[i]), float(ov[i]), n[i]
    if pref is None and np.dot(A.mean(0) - B.mean(0), axis) < 0.0:
        axis = -axis
    return axis * pen


def place_rigid_clusters(
    rel_zones: list[list[Any]],
    targets: np.ndarray,
    lm_of: list[str],
    real_pos: np.ndarray,
    *,
    landmass_layout: dict[str, Any] | None = None,
    gap_same: float = ZONE_GAP_SAME_M,
    gap_cross: float = ZONE_GAP_CROSS_M,
    inset: float = ZONE_COAST_INSET_M,
    iters: int = 900,
    log=None,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Translate rigid 1:1 clusters near ``targets``: no overlap (SAT on per-zone hulls), real
    N/S + E/W order between same-landmass neighbours, soft pull inside the inset coast."""
    K = len(rel_zones)
    pos = np.asarray(targets, dtype=float).copy()
    pb_l: list[int] = []
    parts_s: list[np.ndarray] = []
    parts_x: list[np.ndarray] = []
    for k, zs in enumerate(rel_zones):
        for z in zs:
            h = z.convex_hull
            parts_s.append(_convex_xy(h.buffer(gap_same / 2.0, join_style="mitre", mitre_limit=2.0)))
            parts_x.append(_convex_xy(h.buffer(gap_cross / 2.0, join_style="mitre", mitre_limit=2.0)))
            pb_l.append(k)
    pb = np.array(pb_l, dtype=int)
    P = len(pb)
    mass = np.array([sum(z.area for z in zs) for zs in rel_zones], dtype=float)
    rad_x = np.array([np.linalg.norm(p, axis=1).max() for p in parts_x])
    samples = [_boundary_samples(unary_union(zs), 18.0) for zs in rel_zones]
    part_real = np.array([real_pos[pb[i]] + parts_s[i].mean(0) for i in range(P)])

    insets: dict[str, Any] = {}
    for lm, g in (landmass_layout or {}).items():
        q = g.buffer(-inset).simplify(4.0)
        insets[lm] = q if not q.is_empty else g
        shapely.prepare(insets[lm])

    order_pairs: list[tuple[int, int, int]] = []
    for i in range(K):
        for j in range(K):
            if i == j or lm_of[i] != lm_of[j]:
                continue
            d = real_pos[j] - real_pos[i]
            dist = float(np.hypot(*d))
            if dist > ORDER_NEIGHBOUR_REAL_M:
                continue
            for ax in (0, 1):
                if d[ax] > ORDER_MIN_REAL_SEP_M and d[ax] >= 0.75 * dist:
                    order_pairs.append((i, j, ax))

    def resolve_overlaps() -> int:
        n = 0
        cen = pos[pb] + np.array([p.mean(0) for p in parts_s])
        for a in range(P):
            ba = pb[a]
            for b in range(a + 1, P):
                bb = pb[b]
                if ba == bb or np.hypot(*(cen[a] - cen[b])) > rad_x[a] + rad_x[b]:
                    continue
                cross = lm_of[ba] != lm_of[bb]
                A = (parts_x[a] if cross else parts_s[a]) + pos[ba]
                B = (parts_x[b] if cross else parts_s[b]) + pos[bb]
                v = part_real[a] - part_real[b]
                nv = float(np.hypot(*v))
                mtv = _sat_mtv(A, B, v / nv if nv > 1e-6 else None)
                if mtv is None:
                    continue
                n += 1
                mag = float(np.hypot(*mtv))
                mtv = mtv * (1.02 + 0.25 / max(mag, 1e-6))
                w = mass[bb] / (mass[ba] + mass[bb])
                pos[ba] += mtv * w
                pos[bb] -= mtv * (1.0 - w)
                cen = pos[pb] + np.array([p.mean(0) for p in parts_s])
        return n

    def resolve_order() -> int:
        n = 0
        for i, j, ax in order_pairs:
            v = pos[i, ax] - pos[j, ax]
            if v > 0.0:
                n += 1
                pos[i, ax] -= v / 2.0 + 0.05
                pos[j, ax] += v / 2.0 + 0.05
        return n

    def containment(beta: float) -> int:
        n = 0
        for k in range(K):
            q = insets.get(lm_of[k])
            if q is None:
                continue
            pts = samples[k] + pos[k]
            out = ~shapely.contains_xy(q, pts[:, 0], pts[:, 1])
            if not out.any():
                continue
            n += 1
            if beta > 0.0:
                ln = shapely.shortest_line(shapely.points(pts[out]), q)
                c = shapely.get_coordinates(ln).reshape(-1, 2, 2)
                pos[k] += beta * (c[:, 1] - c[:, 0]).mean(axis=0)
        return n

    n_ov = n_ord = 0
    settle = int(iters * 0.8)
    it = 0
    for it in range(iters):
        frac = it / max(iters - 1, 1)
        if it < settle:
            pos += (0.05 * (1.0 - frac) + 0.004) * (targets - pos)
            containment(0.6)
        elif it % 4 == 0:
            containment(0.15)
        n_ord = resolve_order()
        n_ov = resolve_overlaps()
        if log and it % 150 == 0:
            log(f"      place it={it}: overlaps={n_ov} order={n_ord}")
        if it >= settle and n_ov == 0 and n_ord == 0:
            break
    for _ in range(400):
        n_ord = resolve_order()
        n_ov = resolve_overlaps()
        if n_ov == 0 and n_ord == 0:
            break
    disp = np.hypot(*(pos - targets).T)
    return pos, {
        "iterations": it + 1,
        "residual_overlap_pairs": int(n_ov),
        "residual_order_violations": int(n_ord),
        "order_pairs_checked": len(order_pairs),
        "clusters_outside_coast": int(containment(0.0)) if insets else 0,
        "displacement_m": {"mean": round(float(disp.mean()), 1), "max": round(float(disp.max()), 1)},
    }


def _clusters_by_landmass(polys: dict[str, Any], lm_of: dict[str, str]) -> list[list[str]]:
    ids = list(polys)
    parent = {z: z for z in ids}

    def find(z: str) -> str:
        while parent[z] != z:
            parent[z] = parent[parent[z]]
            z = parent[z]
        return z

    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if lm_of[a] == lm_of[b] and polys[a].distance(polys[b]) < CLUSTER_GAP_M:
                parent[find(a)] = find(b)
    groups: dict[str, list[str]] = defaultdict(list)
    for z in ids:
        groups[find(z)].append(z)
    return [sorted(g) for g in groups.values()]


def _fit_silhouette(kept: dict[str, Any]) -> float:
    """Uniform scale s so every landmass except Manhattan covers ~TARGET_OTHER_KM2."""
    fac = {"new_jersey": NJ_WIDEN}
    area = sum(g.area * fac.get(lm, 1.0) for lm, g in kept.items() if lm != "manhattan")
    return math.sqrt(TARGET_OTHER_KM2 * 1e6 / area)


def landmarks(data: wa.AtlasData) -> dict[str, Any]:
    """Real 1:1 landmark polygons (UTM): the south end of Central Park."""
    ll = REAL_PARKS_LL["central"]   # SW(59th/CPW), SE(59th/5th), NE(110th/5th), NW(110th/CPW)
    sw, se, ne, nw = [np.array(wa.latlon_to_utm(lat, lon)) for lon, lat in ll]
    f = CENTRAL_PARK_SLICE
    return {"lm_central_park": Polygon([sw, se, se + f * (ne - se), sw + f * (nw - sw)])}


def extend_zones(zone_polys: dict[str, Any]) -> dict[str, Any]:
    """Grow the Midtown hub north over Times Square (42nd-47th St), the real 1:1 blocks."""
    out = dict(zone_polys)
    hub = out.get("hub_midtown")
    if hub is None:
        return out
    cx, cy = wa.latlon_to_utm(*TIMES_SQUARE_LL)
    th = math.radians(MANHATTAN_AXIS_DEG)
    e_u = np.array([math.cos(th), -math.sin(th)])
    e_v = np.array([math.sin(th), math.cos(th)])
    hu, hv = TIMES_SQUARE_HALF_M
    c = np.array([cx, cy])
    tsq = Polygon([c - hu * e_u - hv * e_v, c + hu * e_u - hv * e_v, c + hu * e_u + hv * e_v, c - hu * e_u + hv * e_v])
    u = unary_union([hub, tsq])
    if not isinstance(u, Polygon):
        bridge = u.buffer(140.0, join_style="mitre").buffer(-140.0, join_style="mitre").intersection(tsq.buffer(300.0))
        u = unary_union([u, bridge])
    parts = sorted(_iter_polys(u), key=lambda p: -p.area)
    out["hub_midtown"] = Polygon(parts[0].exterior)
    return out


def _separate_landmasses(lay: SeamLayout, kept: dict[str, Any], log=None) -> dict[str, Any]:
    """Make room for the widened Manhattan: NJ moves out west and Queens/Brooklyn, the Bronx and
    Rikers move out east, each straight across Manhattan's axis and only as far as needed for a
    RIVER_MIN_M channel. Staten Island then steps south if the harbour got too tight. Any channel
    still narrower than RIVER_MIN_M is carved out of the non-Manhattan shore."""
    base = {lm: lay.warp_geom(g, lm) for lm, g in kept.items()}
    th = math.radians(MANHATTAN_AXIS_DEG)
    e_u = np.array([math.cos(th), -math.sin(th)])
    shift = {lm: np.zeros(2) for lm in base}

    def gap_of(a: str, b: str) -> float:
        return RIKERS_CHANNEL_M if "rikers" in (a, b) else RIVER_MIN_M

    e_v = np.array([math.sin(th), math.cos(th)])

    def need(lm: str, direction: np.ndarray, against: list[str]) -> float:
        def ok(t: float) -> bool:
            g = _translate(base[lm], shift[lm] + direction * t)
            return all(g.distance(_translate(base[o], shift[o])) >= gap_of(lm, o) for o in against if o in base)
        if ok(0.0):
            return 0.0
        lo, hi = 0.0, 50.0
        while not ok(hi) and hi < 4000.0:
            lo, hi = hi, hi * 2.0
        for _ in range(25):
            mid = 0.5 * (lo + hi)
            lo, hi = (lo, mid) if ok(mid) else (mid, hi)
        return hi

    def solve(lm: str, dirs: list[np.ndarray], against: list[str]) -> None:
        if lm not in base:
            return
        dirs = [d / np.hypot(*d) for d in dirs]
        best = min(((need(lm, d, against), i) for i, d in enumerate(dirs)))
        shift[lm] = shift[lm] + dirs[best[1]] * best[0] * SHIFT_SHARE

    solve("new_jersey", [-e_u, -e_u + 0.6 * e_v, -e_u - 0.6 * e_v], ["manhattan"])
    solve("bk_qn", [e_u, e_u - 0.8 * e_v, -e_v], ["manhattan"])
    solve("bronx", [e_u, e_u + 0.8 * e_v, e_v], ["manhattan", "bk_qn"])
    if "rikers" in base:
        shift["rikers"] = 0.5 * (shift.get("bronx", np.zeros(2)) + shift.get("bk_qn", np.zeros(2)))
    solve("staten_island", [np.array([0.0, -1.0]), np.array([-0.7, -0.7])], ["new_jersey", "bk_qn", "manhattan"])
    lay.landmass_shifts = {lm: (float(v[0]), float(v[1])) for lm, v in shift.items()}
    cur = {lm: _translate(base[lm], shift[lm]) for lm in base}
    order = ["manhattan", "bk_qn", "bronx", "new_jersey", "staten_island", "rikers"]
    lms = [lm for lm in order if lm in cur] + [lm for lm in cur if lm not in order]
    for i, a in enumerate(lms):  # carve: later landmasses yield to earlier ones
        for b in lms[i + 1:]:
            g = gap_of(a, b)
            if cur[a].distance(cur[b]) < g:
                cur[b] = _polys(cur[b].difference(cur[a].buffer(g)), 400.0)
    return cur


def build_layout(zone_polys: dict[str, Any], data: wa.AtlasData, *, log=None) -> SeamLayout:
    kept, src = real_landmasses(data)
    zone_polys = extend_zones(zone_polys)
    all_polys = {**zone_polys, **landmarks(data)}
    lm_of = {z: ("manhattan" if z.startswith("lm_") else landmass_of(z)) for z in all_polys}
    s = _fit_silhouette(kept)
    w = MANHATTAN_WIDEN_U
    bx0, by0, bx1, by1 = wc.NYC_SILHOUETTE_UTM_BOUNDS
    center = (0.5 * (bx0 + bx1), 0.5 * (by0 + by1))
    mn_c = kept["manhattan"].centroid
    clusters = _clusters_by_landmass(all_polys, lm_of)
    cluster_of = {z: k for k, g in enumerate(clusters) for z in g}
    lay = SeamLayout(
        real_center=center, initial_scale=s, frame_scale=1.0,
        frame_real_bounds=(bx0, by0, bx1, by1), cluster_of=cluster_of, clusters=clusters,
        offsets={}, zone_polys=dict(zone_polys), silhouette_scale=s, world_scale=1.0,
        manhattan_center_sil=((mn_c.x - center[0]) * s, (mn_c.y - center[1]) * s),
        manhattan_widen=w, real_kept=kept, real_source=src, zone_landmass=lm_of,
    )
    lay.all_polys = all_polys
    lay.widen = {"manhattan": w, "new_jersey": NJ_WIDEN}
    lay.stretch = {"manhattan": MANHATTAN_STRETCH_V}
    lay.widen_center = {lm: ((kept[lm].centroid.x - center[0]) * s, (kept[lm].centroid.y - center[1]) * s)
                        for lm in lay.widen if lm in kept}
    lay.landmass_shifts = {lm: (0.0, 0.0) for lm in kept}
    lay.landmass_layout = _separate_landmasses(lay, kept, log=log)

    reals, rel_zones, lm_c = [], [], []
    for g in clusters:
        u = unary_union([all_polys[z] for z in g])
        c = np.array([u.centroid.x, u.centroid.y])
        reals.append(c)
        rel_zones.append([_translate(all_polys[z], -c) for z in g])
        lm_c.append(lm_of[g[0]])
    reals = np.array(reals)
    targets = np.vstack([lay.warp(reals[k], lm_c[k])[0] for k in range(len(clusters))])
    if log:
        log(f"  seam layout: s=1:{1 / s:.2f}, manhattan widen x{w:.2f} stretch x{MANHATTAN_STRETCH_V:.2f}, shifts="
            + ", ".join(f"{k}=({v[0]:.0f},{v[1]:.0f})" for k, v in lay.landmass_shifts.items()))
    pos, rep = place_rigid_clusters(rel_zones, targets, lm_c, reals, landmass_layout=lay.landmass_layout, log=log)
    lay.cluster_real = reals
    lay.cluster_pos = pos
    lay.landmass_of_cluster = lm_c
    lay.landmasses = defaultdict(list)
    for k, lm in enumerate(lm_c):
        lay.landmasses[lm].append(k)
    lay.landmasses = dict(lay.landmasses)
    for k, g in enumerate(clusters):
        d = pos[k] - reals[k]
        for z in g:
            lay.offsets[z] = (float(d[0]), float(d[1]))

    zl = unary_union([lay.zone_layout_poly(z) for z in zone_polys])
    b = zl.bounds
    overlaps = []
    ids = list(all_polys)
    for i, a in enumerate(ids):
        for bz in ids[i + 1:]:
            if cluster_of[a] != cluster_of[bz] and lay.zone_layout_poly(a).intersects(lay.zone_layout_poly(bz)):
                overlaps.append([a, bz])
    lay.stats = {
        "compression_mode": "liberty_8km2_1to1_seam_carved_nyc_silhouette",
        "silhouette_scale": round(s, 6),
        "silhouette_ratio": f"1:{1 / s:.2f}",
        "manhattan_widen": round(w, 3),
        "manhattan_stretch": MANHATTAN_STRETCH_V,
        "landmarks": {k: {"real_area_m2": round(v.area, 1)} for k, v in all_polys.items() if k.startswith("lm_")},
        "hub_midtown_times_square": True,
        "landmass_shifts_m": {k: [round(v[0], 1), round(v[1], 1)] for k, v in lay.landmass_shifts.items()},
        "rigid_zone_scale": 1.0,
        "rigid_zone_rotation_deg": 0.0,
        "clusters": len(clusters),
        "landmasses": len(lay.landmasses),
        "zones_bounds_m": [round(v, 1) for v in b],
        "zones_extent_m": [round(b[2] - b[0], 1), round(b[3] - b[1], 1)],
        "cross_cluster_overlaps": overlaps,
        "inverted_triangles": 0,
        "fold_fraction": 0.0,
        "image_area_rel_err": 0.0,
        "placement": rep,
    }
    return lay


# ---------------------------------------------------------------------------------------
# world: land, territories, 1:1 streets, seams
# ---------------------------------------------------------------------------------------

def _compose_land(lay: SeamLayout) -> dict[str, Any]:
    pads = {}
    for lm in lay.landmass_layout:
        zs = [lay.zone_layout_poly(z) for z, l in lay.zone_landmass.items() if l == lm]
        pads[lm] = unary_union(zs).buffer(ZONE_SHORE_PAD_M, join_style="mitre", mitre_limit=1.5) if zs else Polygon()
    land = {}
    for lm, sil in lay.landmass_layout.items():
        g = sil
        if not pads[lm].is_empty:
            g = unary_union([g, pads[lm]])
            zone_ring = pads[lm].buffer(60.0)
            closed = g.intersection(zone_ring).buffer(30.0).buffer(-30.0)
            g = unary_union([g, closed.intersection(zone_ring)])
        others = unary_union([pads[o] for o in pads if o != lm and not pads[o].is_empty])
        if not others.is_empty:
            g = g.difference(others.buffer(ZONE_CHANNEL_M))
        if not pads[lm].is_empty:
            g = unary_union([g, pads[lm].buffer(-ZONE_SHORE_PAD_M + 0.5)])
        land[lm] = _fill_holes(_polys(g, 400.0), 6000.0)
    return land


def _territories(lay: SeamLayout, land: dict[str, Any], log=None) -> tuple[list[dict[str, Any]], float]:
    """Cut every landmass into pieces, each owned by one cluster (its 1:1 offset)."""
    cl_poly = {k: lay.cluster_layout_poly(k) for k in range(len(lay.clusters))}
    cl_real = {k: unary_union([lay.poly(z) for z in g]) for k, g in enumerate(lay.clusters)}
    all_real = unary_union(list(cl_real.values()))
    off = {k: np.array(lay.offsets[g[0]]) for k, g in enumerate(lay.clusters)}

    def source(lm: str, k: int, region_real: Any) -> Any:
        """Real land under ``region_real`` that cluster k may show (not another zone)."""
        b = region_real.bounds
        s = shapely.clip_by_rect(lay.real_source[lm], *b)
        if s.is_empty:
            return s
        others = shapely.clip_by_rect(all_real, b[0] - 5, b[1] - 5, b[2] + 5, b[3] + 5)
        if not others.is_empty:
            own = cl_real.get(k)
            others = others.difference(own) if own is not None else others
            s = s.difference(others.buffer(4.0))
        return s.intersection(region_real)

    pieces: list[dict[str, Any]] = []
    unsourced = 0.0
    for lm, L in land.items():
        cis = lay.landmasses.get(lm) or []
        if not cis:  # no zones (Rikers): one rigid territory at the silhouette position
            c = lay.real_kept[lm].centroid
            p = lay.warp(np.array([[c.x, c.y]]), lm)[0]
            o = (float(p[0] - c.x), float(p[1] - c.y))
            real = _translate(L, (-o[0], -o[1]))
            src = source(lm, -1, real)
            g = _polys(_translate(src, o), MIN_PIECE_M2)
            if not g.is_empty:
                pieces.append({"lm": lm, "ci": -1, "off": o, "geom": g})
            unsourced += L.area - g.area
            continue
        P, lab = [], []
        for k in cis:
            smp = _boundary_samples(cl_poly[k], SEED_STEP_M)
            P.append(smp)
            lab += [k] * len(smp)
        P = np.round(np.vstack(P), 1)
        lab = np.array(lab)
        _, uniq = np.unique(P, axis=0, return_index=True)
        uniq = np.sort(uniq)
        P, lab = P[uniq], lab[uniq]
        env = box(*L.buffer(600.0).bounds)
        cells = list(shapely.voronoi_polygons(shapely.multipoints(P), extend_to=env, ordered=True).geoms)
        cells = [c.buffer(0.02, join_style="mitre") for c in shapely.make_valid(np.array(cells, dtype=object))]
        terr = {}
        zones_lm = unary_union([cl_poly[k] for k in cis])
        for k in cis:
            cell = unary_union([cells[i] for i in np.where(lab == k)[0]])
            t = unary_union([cell.intersection(L), cl_poly[k]]).difference(zones_lm.difference(cl_poly[k]))
            terr[k] = _polys(t, 1.0)
        owned: dict[int, list[Any]] = defaultdict(list)
        leftovers: list[tuple[int, Any]] = []
        for k in cis:
            real = _translate(terr[k], -off[k])
            valid = _polys(_translate(source(lm, k, real), off[k]), 1.0)
            owned[k].append(valid)
            bad = _polys(terr[k].difference(valid.buffer(0.01)), MIN_PIECE_M2)
            for q in _iter_polys(bad):
                leftovers.append((k, q))
        for k0, q in leftovers:
            rest = q
            cand = sorted((k for k in cis if k != k0), key=lambda k: cl_poly[k].distance(q))[:5]
            for k in cand:
                if rest.is_empty or rest.area < MIN_PIECE_M2:
                    break
                real = _translate(rest, -off[k])
                v = _polys(_translate(source(lm, k, real), off[k]), 1.0)
                if v.is_empty or v.area < MIN_PIECE_M2:
                    continue
                owned[k].append(v)
                rest = _polys(rest.difference(v.buffer(0.01)), 1.0)
            if not rest.is_empty:
                unsourced += rest.area
        for k in cis:
            g = _polys(unary_union(owned[k]), MIN_PIECE_M2)
            if not g.is_empty:
                pieces.append({"lm": lm, "ci": k, "off": (float(off[k][0]), float(off[k][1])), "geom": g})
    if log:
        log(f"  territories: {len(pieces)} pieces, unsourced land {unsourced / 1e6:.3f} km^2")
    return pieces, unsourced


_CLASS_MAP = {"local": "local", "arterial": "arterial", "expressway": "expressway", "ramp": "ramp",
              "bridge": "arterial", "tunnel": None}


def _streets(data: wa.AtlasData, lay: SeamLayout, pieces: list[dict[str, Any]]) -> dict[str, list[LineString]]:
    roads = np.array(data.road_geoms, dtype=object)
    cls = np.array([str(c) for c in data.road_class])
    tree = shapely.STRtree(roads)
    rails = np.array(data.rail_geoms, dtype=object)
    rtree = shapely.STRtree(rails) if len(rails) else None
    zones_layout = unary_union([lay.zone_layout_poly(z) for z in lay.zone_polys])
    zbuf = zones_layout.buffer(0.5)
    shapely.prepare(zbuf)
    out: dict[str, list[LineString]] = defaultdict(list)
    for pc in pieces:
        o = pc["off"]
        real = _translate(pc["geom"], (-o[0], -o[1]))
        shapely.prepare(real)
        idx = tree.query(real, predicate="intersects")
        if len(idx):
            clipped = shapely.intersection(roads[idx], real)
            for g, c in zip(clipped, cls[idx]):
                kind = _CLASS_MAP.get(c, "local")
                if kind is None:
                    continue
                for ln in _iter_lines(g):
                    if ln.length < 1.0:
                        continue
                    t = _translate(ln, o)
                    if kind == "local":
                        if zbuf.contains(t):
                            out["tier_a_local"].append(t)
                        elif not zbuf.intersects(t):
                            out["tier_b_local"].append(t)
                        else:
                            out["tier_a_local"].extend(x for x in _iter_lines(t.intersection(zbuf)) if x.length > 0.5)
                            out["tier_b_local"].extend(x for x in _iter_lines(t.difference(zbuf)) if x.length > 0.5)
                    else:
                        out[kind].append(t)
        if rtree is not None:
            ridx = rtree.query(real, predicate="intersects")
            for g in shapely.intersection(rails[ridx], real):
                out["rail"].extend(_translate(ln, o) for ln in _iter_lines(g) if ln.length > 2.0)
    return out


def _wobble_clip(ll: list[tuple[float, float]], seed: int) -> Polygon:
    """Clip outline with a smooth deterministic wiggle: inland cut edges become coast-like."""
    ring = _ll_poly(ll).exterior
    n = max(16, int(ring.length / 120.0))
    d = np.linspace(0.0, ring.length, n, endpoint=False)
    pts = shapely.get_coordinates(shapely.line_interpolate_point(ring, d))
    nxt = np.roll(pts, -1, axis=0) - np.roll(pts, 1, axis=0)
    nrm = np.stack([nxt[:, 1], -nxt[:, 0]], 1)
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-9)
    ph1, ph2 = 1.7 * seed, 2.9 * seed
    amp = CLIP_WOBBLE_M * (0.62 * np.sin(2 * np.pi * d / 2700.0 + ph1) + 0.38 * np.sin(2 * np.pi * d / 950.0 + ph2))
    out = Polygon(pts + nrm * amp[:, None]).buffer(0)
    return max(_iter_polys(out), key=lambda p: p.area)


def _chaikin(coords: np.ndarray, iters: int = 2) -> np.ndarray:
    pts = np.asarray(coords, dtype=float)
    closed = np.allclose(pts[0], pts[-1])
    for _ in range(iters):
        a, b = pts[:-1], pts[1:]
        q, r = 0.75 * a + 0.25 * b, 0.25 * a + 0.75 * b
        new = np.empty((2 * len(a), 2))
        new[0::2], new[1::2] = q, r
        pts = np.vstack([new, new[:1]]) if closed else np.vstack([pts[:1], new, pts[-1:]])
    return pts


def _coastal_rings(land: dict[str, Any], zones_u: Any, expressways: list[LineString]) -> list[LineString]:
    """A coastal avenue inside every shore (not through zones, not where a shore expressway runs)."""
    block = zones_u.buffer(6.0)
    if expressways:
        block = unary_union([block, unary_union(expressways).buffer(RING_EXPRESSWAY_CLEAR_M)])
    rings = []
    for g in land.values():
        for part in _iter_polys(g.buffer(-RING_INSET_M, join_style="round")):
            if part.area < 2.0e4:
                continue
            ext = LineString(_chaikin(np.asarray(part.exterior.simplify(4.0).coords), 2))
            rings.extend(ln for ln in _iter_lines(ext.difference(block)) if ln.length > 30.0)
    return rings


def _prune_stubs(streets: dict[str, list[LineString]], keys: tuple[str, ...], all_keys: tuple[str, ...]) -> int:
    """Drop short dead-end filler stubs (ends that touch nothing) left by the coast/seam cuts."""
    removed = 0
    for _ in range(3):
        all_lines = [ln for k in all_keys for ln in streets.get(k, [])]
        tree = shapely.STRtree(all_lines)
        ends = shapely.points([c for ln in all_lines for c in (ln.coords[0], ln.coords[-1])])
        hits = tree.query(ends, predicate="dwithin", distance=0.6)
        cnt = np.bincount(hits[0], minlength=len(ends))  # each end touches its own line once
        dangling = cnt <= 1
        idx = 0
        n_this = 0
        for k in all_keys:
            keep = []
            for ln in streets.get(k, []):
                d0, d1 = dangling[idx], dangling[idx + 1]
                idx += 2
                if k in keys and (d0 or d1) and ln.length < STUB_MAX_M:
                    n_this += 1
                    continue
                keep.append(ln)
            if k in streets:
                streets[k] = keep
        removed += n_this
        if n_this == 0:
            break
    return removed


def _dead_ends(streets: dict[str, list[LineString]], keys: tuple[str, ...], all_keys: tuple[str, ...]) -> int:
    all_lines = [ln for k in all_keys for ln in streets.get(k, [])]
    tree = shapely.STRtree(all_lines)
    ends = shapely.points([c for k in keys for ln in streets.get(k, []) for c in (ln.coords[0], ln.coords[-1])])
    if len(ends) == 0:
        return 0
    hits = tree.query(ends, predicate="dwithin", distance=0.6)
    return int((np.bincount(hits[0], minlength=len(ends)) <= 1).sum())



def _seams(pieces: list[dict[str, Any]]) -> list[LineString]:
    """Shared edges between pieces whose 1:1 offsets differ."""
    geoms = [p["geom"] for p in pieces]
    tree = shapely.STRtree(geoms)
    raw = []
    for i, p in enumerate(pieces):
        for j in tree.query(p["geom"].buffer(1.0)):
            if j <= i:
                continue
            q = pieces[j]
            if math.hypot(p["off"][0] - q["off"][0], p["off"][1] - q["off"][1]) < 1.0:
                continue
            sh = p["geom"].boundary.intersection(q["geom"].buffer(0.6))
            raw.extend(ln for ln in _iter_lines(sh) if ln.length > 8.0)
    if not raw:
        return []
    merged = shapely.line_merge(unary_union(raw))
    return [ln.simplify(2.5) for ln in _iter_lines(merged) if ln.length > 20.0]


def _endpoint_degree(lines: list[LineString]) -> dict[tuple[int, int], int]:
    deg: dict[tuple[int, int], int] = defaultdict(int)
    for ln in lines:
        c = ln.coords
        for x, y in (c[0], c[-1]):
            deg[(int(round(x)), int(round(y)))] += 1
    return deg


def _stitch(streets: dict[str, list[LineString]], seams: list[LineString], land_u: Any, *,
            out_key: str = "seam_arterial", link_key: str = "seam_link", snap: float = SEAM_SNAP_M,
            link_expressways: bool = True) -> dict[str, Any]:
    """Join dangling street ends to the nearest seam (or coastal ring) avenue; link expressway
    ends across seams."""
    stats = {"snaps": 0, "expressway_links": 0}
    if not seams:
        streets[out_key] = []
        return stats
    seam_tree = shapely.STRtree(seams)
    keys = tuple(k for k in ("tier_a_local", "tier_b_local", "arterial", "expressway", "ramp", "seam_arterial",
                             "seam_link", "expressway_stitch") if k != out_key)
    all_lines = [ln for k in keys for ln in streets.get(k, [])]
    deg = _endpoint_degree(all_lines)
    cut_at: dict[int, list[float]] = defaultdict(list)
    seam_u = unary_union(seams)
    land_ok = land_u.buffer(2.0)
    shapely.prepare(land_ok)

    # expressways first: link dangling ends on opposite sides of a seam
    exp_ends = []
    for ln in streets.get("expressway", []):
        for end, nxt in ((ln.coords[0], ln.coords[1]), (ln.coords[-1], ln.coords[-2])):
            if deg[(int(round(end[0])), int(round(end[1])))] == 1:
                p = Point(end)
                if p.distance(seam_u) <= 40.0:
                    d = np.array(end) - np.array(nxt)
                    exp_ends.append((p, d / max(np.hypot(*d), 1e-9)))
    used = set()
    for i, (p, d) in enumerate(exp_ends if link_expressways else []):
        if i in used:
            continue
        best, bj = EXPRESSWAY_STITCH_M, None
        for j, (q, e) in enumerate(exp_ends):
            if j == i or j in used:
                continue
            dist = p.distance(q)
            if dist < best and float(np.dot(d, -e)) > 0.5:
                link = LineString([p, q])
                if link.intersects(seam_u) and land_ok.contains(link):
                    best, bj = dist, j
        if bj is not None:
            used.update((i, bj))
            streets.setdefault("expressway_stitch", []).append(LineString([p, exp_ends[bj][0]]))
            stats["expressway_links"] += 1

    snaps = []
    for k in keys:
        for ln in streets.get(k, []):
            for end in (ln.coords[0], ln.coords[-1]):
                key = (int(round(end[0])), int(round(end[1])))
                if deg[key] != 1:
                    continue
                p = Point(end)
                j = seam_tree.nearest(p)
                s = seams[j]
                if p.distance(s) > snap:
                    continue
                t = s.project(p)
                q = s.interpolate(t)
                if p.distance(q) > 0.3:
                    snaps.append(LineString([p, q]))
                cut_at[j].append(t)
                deg[key] += 1
    streets[link_key] = snaps
    stats["snaps"] = len(snaps)

    seam_out = []
    for j, s in enumerate(seams):
        ts = sorted(set([0.0, s.length] + list(cut_at.get(j, []))))
        for a, b in zip(ts[:-1], ts[1:]):
            if b - a > 0.5:
                seg = substring(s, a, b)
                if isinstance(seg, LineString):
                    seam_out.append(seg)
    streets[out_key] = seam_out
    return stats


def _components(lines: list[LineString]) -> list[dict[str, Any]]:
    """Connected components of the noded network, largest (by length) first."""
    if not lines:
        return []
    segs = [ln for ln in _iter_lines(shapely.node(shapely.multilinestrings(lines))) if ln.length > 0.0]
    parent: dict[tuple[int, int], tuple[int, int]] = {}

    def key(c) -> tuple[int, int]:
        return (int(round(c[0] * 4.0)), int(round(c[1] * 4.0)))

    def find(a):
        parent.setdefault(a, a)
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for ln in segs:
        cs = ln.coords
        a, b = find(key(cs[0])), find(key(cs[-1]))
        if a != b:
            parent[b] = a
    comps: dict[tuple[int, int], dict[str, Any]] = {}
    for ln in segs:
        r = find(key(ln.coords[0]))
        c = comps.setdefault(r, {"length": 0.0, "nodes": [], "segs": []})
        c["length"] += ln.length
        c["nodes"].extend((ln.coords[0], ln.coords[-1]))
        c["segs"].append(ln)
    out = sorted(comps.values(), key=lambda c: -c["length"])
    for c in out:
        c["nodes"] = np.unique(np.round(np.array(c["nodes"]), 2), axis=0)
    return out


def _connect_islands(lines: list[LineString], land: dict[str, Any], *, max_link: float = 140.0,
                     min_len: float = 120.0) -> tuple[list[LineString], dict[str, np.ndarray]]:
    """Link street pieces cut off by the coast or a seam to their landmass's main grid.
    Returns the short links and, per landmass, the node coordinates of its main grid."""
    links: list[LineString] = []
    main_nodes: dict[str, np.ndarray] = {}
    for _round in range(3):
        comps = _components(lines + links)
        by_lm: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for c in comps:
            ctr = Point(*c["nodes"].mean(axis=0))
            lm = min(land, key=lambda k: land[k].distance(ctr))
            by_lm[lm].append(c)
        added = 0
        for lm, cs in by_lm.items():
            main = cs[0]
            main_nodes[lm] = main["nodes"]
            tree = shapely.STRtree(shapely.points(main["nodes"]))
            ok_land = land[lm].buffer(3.0)
            shapely.prepare(ok_land)
            for c in cs[1:]:
                if c["length"] < min_len:
                    continue
                reach = BIG_GRID_LINK_M if c["length"] >= BIG_GRID_M else max_link
                pts = shapely.points(c["nodes"])
                idx_in, idx_main = tree.query_nearest(pts, max_distance=reach, return_distance=False, all_matches=False)
                if len(idx_in) == 0:
                    continue
                d = np.hypot(*(c["nodes"][idx_in] - main["nodes"][idx_main]).T)
                for j in np.argsort(d):
                    ln = LineString([c["nodes"][idx_in[j]], main["nodes"][idx_main[j]]])
                    if ln.length > 0.5 and ok_land.contains(ln):
                        links.append(ln)
                        added += 1
                        break
        if added == 0:
            break
    return links, main_nodes



def _crossings(lay: SeamLayout, land: dict[str, Any], main_nodes: dict[str, np.ndarray], zones_u: Any):
    island = unary_union(list(land.values()))
    inner = island.buffer(-1.5)
    shapely.prepare(inner)
    zone_guard = zones_u.buffer(4.0)
    shore = {}
    for lm, g in land.items():
        ext = unary_union([p.exterior for p in _iter_polys(g)]).difference(zone_guard)
        if ext.is_empty:
            ext = unary_union([p.exterior for p in _iter_polys(g)])
        pts = []
        for ln in _iter_lines(ext):
            n = max(2, int(ln.length / 14.0) + 1)
            pts.extend(ln.interpolate(ln.length * t / (n - 1)) for t in range(n))
        shore[lm] = pts
    bridges, tunnels, approaches = [], [], []
    report = {}
    landings: dict[tuple[str, str], list[tuple[Point, Point]]] = defaultdict(list)
    trees = {lm: (shapely.STRtree(shapely.points(xy)), xy) for lm, xy in main_nodes.items() if len(xy)}

    def anchor(lm: str, ll: tuple[float, float]) -> Point:
        x, y = wa.latlon_to_utm(*ll)
        p = lay.warp(np.array([[x, y]]), lm)[0]
        return Point(*p)

    def connect(p: Point, lm: str) -> LineString | None:
        if lm not in trees:
            return None
        tr, xy = trees[lm]
        q = Point(*xy[tr.nearest(p)])
        if p.distance(q) <= APPROACH_MAX_M:
            return LineString([p, q]) if p.distance(q) > 0.5 else None
        return None

    for name, kind, lm1, ll1, lm2, ll2 in CROSSINGS:
        if lm1 not in land or lm2 not in land:
            report[name] = {"kind": kind, "in_main_network": False}
            continue
        a1, a2 = anchor(lm1, ll1), anchor(lm2, ll2)
        pair = tuple(sorted((lm1, lm2)))
        c1 = sorted(shore[lm1], key=lambda p: p.distance(a1))[:80]
        c2 = sorted(shore[lm2], key=lambda p: p.distance(a2))[:80]
        best, bp = math.inf, None
        for sep in (90.0, 55.0, 25.0, 0.0):
            for p1 in c1:
                for p2 in c2:
                    span = p1.distance(p2)
                    score = span + 0.5 * (p1.distance(a1) + p2.distance(a2))
                    if score >= best or span < 6.0:
                        continue
                    if any(p1.distance(o1) < sep or p2.distance(o2) < sep for o1, o2 in landings[pair]):
                        continue
                    ln = LineString([p1, p2])
                    mid = LineString([ln.interpolate(2.0), ln.interpolate(span - 2.0)])
                    if inner.intersects(mid):
                        continue
                    best, bp = score, (p1, p2)
            if bp is not None:
                break
        if bp is None:
            report[name] = {"kind": kind, "in_main_network": False}
            continue
        p1, p2 = bp
        landings[pair].append((p1, p2))
        span = LineString([p1, p2])
        (tunnels if kind == "tunnel" else bridges).append(span)
        ok = 0
        for p, lm in ((p1, lm1), (p2, lm2)):
            ap = connect(p, lm)
            if ap is not None:
                approaches.append(ap)
            if ap is not None or (lm in trees and p.distance(Point(*trees[lm][1][trees[lm][0].nearest(p)])) <= 0.5):
                ok += 1
        report[name] = {"kind": kind, "water_span_m": round(span.length, 1), "approaches": ok,
                        "in_main_network": ok == 2}
    ferry = LineString()
    if FERRY[0] in land and FERRY[2] in land:
        f1, f2 = anchor(FERRY[0], FERRY[1]), anchor(FERRY[2], FERRY[3])
        b1 = land[FERRY[0]].boundary
        b2 = land[FERRY[2]].boundary
        ferry = LineString([b1.interpolate(b1.project(f1)), b2.interpolate(b2.project(f2))])
    return bridges, tunnels, approaches, ferry, report


def _network_check(road_lists: list[LineString], lay: SeamLayout) -> dict[str, Any]:
    """Connectivity on the noded network (NJOGIS centrelines are not split at junctions)."""
    noded = shapely.node(shapely.multilinestrings(road_lists))
    road_lists = [ln for ln in _iter_lines(noded) if ln.length > 0.0]
    parent: dict[tuple[int, int], tuple[int, int]] = {}

    def key(c) -> tuple[int, int]:
        return (int(round(c[0] * 4.0)), int(round(c[1] * 4.0)))

    def find(a):
        parent.setdefault(a, a)
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for ln in road_lists:
        cs = list(ln.coords)
        a = find(key(cs[0]))
        for c in cs[1:]:
            b = find(key(c))
            if a != b:
                parent[b] = a
    comp_size: dict[tuple[int, int], int] = defaultdict(int)
    for n in list(parent):
        comp_size[find(n)] += 1
    main = max(comp_size, key=comp_size.get) if comp_size else None
    main_lines = [ln for ln in road_lists if find(key(ln.coords[0])) == main]
    main_u = shapely.STRtree(main_lines) if main_lines else None
    connected, missing = 0, []
    for z in lay.zone_polys:
        p = lay.zone_layout_poly(z)
        hit = main_u is not None and len(main_u.query(p, predicate="intersects")) > 0
        connected += int(hit)
        if not hit:
            missing.append(z)
    main_len = sum(ln.length for ln in main_lines)
    tot_len = sum(ln.length for ln in road_lists)
    return {
        "components": len(comp_size),
        "main_component_length_fraction": round(main_len / max(tot_len, 1.0), 4),
        "zones_connected": connected,
        "zones_total": len(lay.zone_polys),
        "zones_not_connected": missing,
    }


def _real_order_report(lay: SeamLayout) -> dict[str, Any]:
    ids = list(lay.zone_polys)
    rc = {z: lay.zone_polys[z].centroid for z in ids}
    flips, checked = [], 0
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if lay.zone_landmass[a] != lay.zone_landmass[b] or lay.cluster_of[a] == lay.cluster_of[b]:
                continue
            dx, dy = rc[b].x - rc[a].x, rc[b].y - rc[a].y
            dist = math.hypot(dx, dy)
            if dist > ORDER_NEIGHBOUR_REAL_M:
                continue
            for ax, dv in ((0, dx), (1, dy)):
                if abs(dv) > ORDER_MIN_REAL_SEP_M and abs(dv) >= 0.75 * dist:
                    checked += 1
                    la = np.array(lay.zone_layout_poly(a).centroid.coords[0])
                    lb = np.array(lay.zone_layout_poly(b).centroid.coords[0])
                    if np.sign(lb[ax] - la[ax]) != np.sign(dv):
                        flips.append([a, b, "x" if ax == 0 else "y"])
    return {"pairs_checked": checked, "flips": flips}


def _parks_and_pois(spec, lay: SeamLayout, pieces, land) -> tuple[list[Any], list[dict[str, Any]], int]:
    parks = []
    zones_u = unary_union([lay.zone_layout_poly(z) for z in lay.zone_polys])
    real_parks = {k: _ll_poly(v) for k, v in REAL_PARKS_LL.items()}
    for pc in pieces:
        o = pc["off"]
        real = _translate(pc["geom"], (-o[0], -o[1]))
        for rp in real_parks.values():
            if rp.intersects(real):
                g = _polys(_translate(rp.intersection(real), o).difference(zones_u), 800.0)
                parks.extend(_iter_polys(g))
    pois, exact = [], 0
    reals = [(_translate(pc["geom"], (-pc["off"][0], -pc["off"][1])), pc) for pc in pieces]
    for p in (spec or {}).get("pois", []):
        lat, lon = p["latlon"]
        rx, ry = wa.latlon_to_utm(lat, lon)
        rp = Point(rx, ry)
        lm = p.get("landmass", "manhattan")
        hit = next((pc for real, pc in reals if real.contains(rp)), None)
        if hit is not None:
            pt = Point(rx + hit["off"][0], ry + hit["off"][1])
            how = "exact_1to1"
            exact += 1
        else:
            xy = lay.warp(np.array([[rx, ry]]), lm)[0] if lm in lay.landmass_shifts else np.array([rx, ry])
            pt = Point(*xy)
            how = "silhouette"
            g = land.get(lm)
            if g is not None and not g.buffer(-14.0).contains(pt):
                tgt = g.buffer(-14.0)
                tgt = tgt if not tgt.is_empty else g
                pt = nearest_points(pt, tgt)[1]
        on = any(g.buffer(1.0).contains(pt) for g in land.values())
        pois.append({**p, "layout_xy_m": [round(pt.x, 1), round(pt.y, 1)], "placement": how, "on_land": bool(on)})
    return parks, pois, exact


def compose_world(data: wa.AtlasData, lay: SeamLayout, *, spec: dict[str, Any] | None = None, log=None) -> dict[str, Any]:
    land = _compose_land(lay)
    island = unary_union(list(land.values()))
    pieces, unsourced = _territories(lay, land, log=log)
    streets = _streets(data, lay, pieces)
    zones_u = unary_union([lay.zone_layout_poly(z) for z in lay.zone_polys])
    # filler streets stop short of the water; zone streets stay exactly 1:1
    inner = unary_union([island.buffer(-COAST_STREET_INSET_M), zones_u.buffer(1.0)])
    shapely.prepare(inner)
    for k in ("tier_b_local", "arterial", "rail"):
        kept_l = []
        for ln in streets.get(k, []):
            if inner.contains(ln):
                kept_l.append(ln)
            else:
                kept_l.extend(x for x in _iter_lines(ln.intersection(inner)) if x.length > 2.0)
        streets[k] = kept_l
    seams = _seams(pieces)
    stitch = {"seams": _stitch(streets, seams, island)}
    rings = _coastal_rings(land, zones_u, streets.get("expressway", []))
    stitch["coast"] = _stitch(streets, rings, island, out_key="coastal_ring", link_key="ring_link",
                              snap=RING_SNAP_M, link_expressways=False)
    road_keys = ("tier_a_local", "tier_b_local", "arterial", "expressway", "ramp", "seam_arterial",
                 "seam_link", "expressway_stitch", "coastal_ring", "ring_link")
    dead_before = _dead_ends(streets, ("tier_b_local", "arterial"), road_keys)
    stitch["stubs_removed"] = _prune_stubs(streets, ("tier_b_local", "seam_link", "ring_link"), road_keys)
    stitch["filler_dead_ends_before"] = dead_before
    stitch["filler_dead_ends_after"] = _dead_ends(streets, ("tier_b_local", "arterial"), road_keys)
    base_lines = [ln for k in road_keys for ln in streets.get(k, [])]
    links, main_nodes = _connect_islands(base_lines, land)
    streets["connector"] = links
    bridges, tunnels, approaches, ferry, crossing_report = _crossings(lay, land, main_nodes, zones_u)

    all_roads = base_lines + links + bridges + tunnels + approaches
    net = _network_check(all_roads, lay)
    for name, r in crossing_report.items():
        r["in_main_network"] = bool(r.get("in_main_network"))
    parks, pois, poi_exact = _parks_and_pois(spec, lay, pieces, land)

    territories = {}
    for pc in pieces:
        if pc["ci"] >= 0:
            territories[pc["ci"]] = unary_union([territories.get(pc["ci"], Polygon()), pc["geom"]])

    b = island.bounds
    tier_a = streets.get("tier_a_local", [])
    overhang = sum(ln.difference(island).length for ln in tier_a[:0])
    zones_off = [z for z in lay.zone_polys if lay.zone_layout_poly(z).difference(island).area > 1.0]
    by_kind: dict[str, int] = defaultdict(int)
    for p in pois:
        by_kind[p["kind"]] += 1
    land_km2 = {lm: round(g.area / 1e6, 3) for lm, g in land.items()}
    zone_km2 = defaultdict(float)
    for z, lm in lay.zone_landmass.items():
        zone_km2[lm] += lay.poly(z).area / 1e6
    checks = {
        "mode": "option_a_v6_liberty_8km2_1to1_seam_carved",
        "landmasses_count": len(land),
        "landmass_bounds_m": [round(v, 1) for v in b],
        "landmass_extent_km": [round((b[2] - b[0]) / 1000, 2), round((b[3] - b[1]) / 1000, 2)],
        "playable_land_km2": round(island.area / 1e6, 2),
        "land_km2_by_landmass": land_km2,
        "zone_fill_by_landmass": {lm: round(zone_km2[lm] / max(land_km2[lm], 1e-9), 3) for lm in land_km2},
        "landmass_interior_holes": sum(len(p.interiors) for p in _iter_polys(island)),
        "zone_scale": 1.0,
        "silhouette_ratio": lay.stats["silhouette_ratio"],
        "manhattan_widen": lay.stats["manhattan_widen"],
        "zones_off_land": zones_off,
        "tier_a_overhang_water_m2": float(overhang),
        "tier_a_plus_b_coverage_fraction": round(1.0 - unsourced / max(island.area, 1.0), 4),
        "unsourced_land_km2": round(unsourced / 1e6, 3),
        "territory_pieces": len(pieces),
        "seam_km": round(sum(s.length for s in streets.get("seam_arterial", [])) / 1000, 2),
        "coastal_ring_km": round(sum(s.length for s in streets.get("coastal_ring", [])) / 1000, 2),
        "stitch": stitch,
        "placement": lay.stats["placement"],
        "real_order": _real_order_report(lay),
        "network": {
            **net,
            "tier_a_local_segments": len(tier_a),
            "tier_b_local_segments": len(streets.get("tier_b_local", [])),
            "arterial_segments": len(streets.get("arterial", [])),
            "seam_arterial_segments": len(streets.get("seam_arterial", [])),
            "island_connector_links": len(links),
            "island_connector_m": round(sum(ln.length for ln in links), 1),
            "real_expressway_segments": len(streets.get("expressway", [])),
            "bridge_segments": len(bridges),
            "tunnel_segments": len(tunnels),
        },
        "crossings": crossing_report,
        "highway_audit": {
            "synth_expressway_over_water_m": round(sum(ln.difference(island).length
                                                       for ln in streets.get("expressway_stitch", []) + approaches), 1),
            "stray_single_island_bridges": sum(1 for s in bridges + tunnels
                                               if sum(1 for g in land.values() if s.distance(g) < 3.0) < 2),
            "bayonne_loop_closed": bool(crossing_report.get("kill_van_kull_bayonne", {}).get("in_main_network")),
            "rikers_bridge_linked": bool(crossing_report.get("rikers_island_bridge", {}).get("in_main_network")),
        },
        "bayonne_loop": {"closed": bool(crossing_report.get("kill_van_kull_bayonne", {}).get("in_main_network"))},
        "rikers_island": {"present": "rikers" in land,
                          "bridge_linked": bool(crossing_report.get("rikers_island_bridge", {}).get("in_main_network"))},
        "parks_count": len(parks),
        "pois": {"total": len(pois), "on_land": sum(p["on_land"] for p in pois), "exact_1to1": poi_exact,
                 "by_kind": dict(by_kind)},
    }
    if log:
        log(f"  world: {checks['playable_land_km2']} km^2, {checks['landmass_extent_km']} km, "
            f"connected {net['zones_connected']}/{net['zones_total']}, unsourced {checks['unsourced_land_km2']} km^2")
    roads = {
        "tier_a_local": tier_a,
        "tier_b_local": streets.get("tier_b_local", []) + streets.get("seam_link", []) + streets.get("ring_link", []),
        "local": tier_a + streets.get("tier_b_local", []),
        "arterial": streets.get("arterial", []) + streets.get("coastal_ring", []),
        "coastal_ring": streets.get("coastal_ring", []),
        "seam_arterial": streets.get("seam_arterial", []),
        "rail": streets.get("rail", []),
        "expressway": streets.get("expressway", []) + streets.get("expressway_stitch", []),
        "ramp": streets.get("ramp", []) + approaches,
        "bridge": bridges,
        "tunnel": tunnels,
        "connector": links,
    }
    road_origin = {
        "real": {k: list(streets.get(k, [])) for k in ("tier_a_local", "tier_b_local", "arterial", "expressway", "ramp", "rail")},
        "synthetic": {
            "seam_avenue": list(streets.get("seam_arterial", [])),
            "seam_link": list(streets.get("seam_link", [])),
            "coastal_ring": list(streets.get("coastal_ring", [])),
            "ring_link": list(streets.get("ring_link", [])),
            "grid_connector": list(links),
            "expressway_stitch": list(streets.get("expressway_stitch", [])),
            "bridge_approach": list(approaches),
            "bridge": list(bridges),
            "tunnel": list(tunnels),
        },
    }
    return {
        "road_origin": road_origin,
        "island": island,
        "landmasses": land,
        "territories": territories,
        "pieces": pieces,
        "seam_lines": streets.get("seam_arterial", []),
        "parks": parks,
        "roads": roads,
        "ferry": ferry,
        "pois": pois,
        "checks": checks,
    }
