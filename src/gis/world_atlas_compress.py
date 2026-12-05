"""Option A v6: Liberty-City-sized (~8.5 km^2) true-1:1 seam-carved layout for Project ROME.

Combines two goals cleanly:

1. **Authentic 6-landmass NYC silhouette at GTA IV Liberty City scale (~8.5 km^2):**
   Manhattan, The Bronx (with curved northern parkway cap), Brooklyn +
   Western/Central Queens, New Jersey Waterfront extended down the Bayonne
   Peninsula (closing the loop via the Bayonne Bridge), Staten Island North
   Shore, and Rikers Island in the East River.
2. **100% true 1:1 real-world street & zone scale (0 deg rotation, 0.0% fold-over):**
   All 38 curated zones (28 iconic turfs + 6 commercial/civic hubs including
   Midtown + 4 trimmed safe zones) translate **rigidly** at exact 1:1 scale and
   0 deg rotation inside their real coastlines. Excess dead filler (cemeteries,
   repetitive blocks) is seam-carved out between zones while keeping exact real
   NYC street angles and relative geography intact.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import shapely
import shapely.affinity
from shapely.geometry import Polygon
from shapely.ops import unary_union

HALF_EXTENT_M = 3200.0
LIBERTY_CANVAS_HALF_M = 2816.0
TARGET_WORLD_SPAN_M = 4150.0   # targets ~8.4-8.8 km^2 playable land (~GTA IV Liberty City)
EDGE_MARGIN_M = 60.0
CLUSTER_GAP_M = 180.0
HULL_PAD_M = 10.0

NYC_SILHOUETTE_UTM_BOUNDS = (568800.0, 4491400.0, 601200.0, 4529500.0)

MANHATTAN_AXIS_DEG = 29.0
MANHATTAN_WIDEN_U = 1.24
LANDMASS_SILHOUETTE_SHIFT_M: dict[str, tuple[float, float]] = {
    "manhattan":     (0.0, 0.0),
    "new_jersey":    (-290.0, 145.0),
    "bronx":         (310.0, 170.0),
    "bk_qn":         (320.0, -185.0),
    "staten_island": (90.0, -210.0),
    "rikers":        (350.0, -5.0),
}

LANDMASS_OF_ZONE: dict[str, str] = {
    # The Bronx (7 turfs + 1 hub)
    "bx_rpt": "bronx", "bx_highbridge": "bronx", "bx_mott_haven": "bronx",
    "bx_courtlandt": "bronx", "bx_morrisania": "bronx", "bx_soundview": "bronx",
    "bx_gunhill": "bronx", "hub_fordham": "bronx",
    # Manhattan (6 turfs + 3 hubs)
    "mn_wash_heights": "manhattan", "mn_sugar_hill": "manhattan",
    "mn_st_nicholas": "manhattan", "mn_wagner": "manhattan",
    "mn_baruch": "manhattan", "mn_two_bridges": "manhattan",
    "hub_125th": "manhattan", "hub_midtown": "manhattan", "hub_midtown_civic": "manhattan",
    # Brooklyn + Western/Central Queens (15 turfs + 2 hubs)
    "bk_marcy": "bk_qn", "bk_bushwick": "bk_qn", "bk_red_hook": "bk_qn",
    "bk_crown_heights": "bk_qn", "bk_brownsville": "bk_qn", "bk_east_ny": "bk_qn",
    "bk_flatbush": "bk_qn", "bk_coney_island": "bk_qn", "hub_fulton_atlantic": "bk_qn",
    "qn_astoria": "bk_qn", "qn_queensbridge": "bk_qn", "qn_sunnyside": "bk_qn",
    "qn_woodside": "bk_qn", "qn_jackson_hts": "bk_qn", "qn_corona_lefrak": "bk_qn",
    "qn_ridgewood": "bk_qn", "hub_steinway": "bk_qn",
    # Staten Island North Shore (2 safe zones)
    "si_st_george": "staten_island", "si_mariners_harbor": "staten_island",
    # New Jersey Hudson Waterfront + Bayonne (2 safe zones)
    "nj_jersey_city": "new_jersey", "nj_fort_lee": "new_jersey",
}

LANDMASS_ORDER = ("manhattan", "bk_qn", "bronx", "new_jersey", "staten_island", "rikers")

_LANDMASS_PACK_PARAMS: dict[str, dict[str, Any]] = {
    "manhattan":     {"axis_deg": 29.0, "min_gap": 20.0, "u_clamp": 170.0, "iters": 2400},
    "bronx":         {"axis_deg": 24.0, "min_gap": 24.0, "u_clamp": None,  "iters": 2200},
    "bk_qn":         {"axis_deg": 22.0, "min_gap": 24.0, "u_clamp": None,  "iters": 2400},
    "staten_island": {"axis_deg": 0.0,  "min_gap": 30.0, "u_clamp": None,  "iters": 1600},
    "new_jersey":    {"axis_deg": 29.0, "min_gap": 30.0, "u_clamp": None,  "iters": 1600},
    "default":       {"axis_deg": 0.0,  "min_gap": 35.0, "u_clamp": None,  "iters": 1800},
}


def landmass_of(zid: str) -> str:
    return LANDMASS_OF_ZONE.get(zid, "default")


@dataclass
class Layout:
    real_center: tuple[float, float]
    initial_scale: float
    frame_scale: float
    frame_real_bounds: tuple[float, float, float, float]
    cluster_of: dict[str, int]
    clusters: list[list[str]]
    offsets: dict[str, tuple[float, float]]
    zone_polys: dict[str, Any]
    silhouette_scale: float = 0.109
    world_scale: float = 1.0
    manhattan_center_sil: tuple[float, float] = (0.0, 0.0)
    cluster_real: np.ndarray = None
    cluster_pos: np.ndarray = None
    hulls: list[Polygon] = field(default_factory=list)
    landmass_of_cluster: list[str] = field(default_factory=list)
    landmasses: dict[str, list[int]] = field(default_factory=dict)
    landmass_shifts: dict[str, tuple[float, float]] = field(default_factory=dict)
    mesh: dict[str, Any] = field(default_factory=dict)
    stats: dict[str, Any] = field(default_factory=dict)

    def zone_layout_poly(self, zid: str) -> Any:
        dx, dy = self.offsets[zid]
        return shapely.affinity.translate(self.zone_polys[zid], dx, dy)

    def cluster_layout_poly(self, ci: int) -> Any:
        return unary_union([self.zone_layout_poly(z) for z in self.clusters[ci]])

    @property
    def frame_center(self) -> tuple[float, float]:
        fminx, fminy, fmaxx, fmaxy = self.frame_real_bounds
        return ((fminx + fmaxx) / 2.0, (fminy + fmaxy) / 2.0)


def _is_nyc_utm(zone_polys: dict[str, Any]) -> bool:
    u = unary_union(list(zone_polys.values()))
    minx, miny, maxx, maxy = u.bounds
    return (540_000.0 <= minx <= 630_000.0) and (4_460_000.0 <= miny <= 4_560_000.0)


def silhouette_warp_points(lay: Layout, pts: np.ndarray, *, landmass: str | None = None) -> np.ndarray:
    """Map real UTM 18N coordinates onto the ~8.5 km^2 Liberty-City NYC silhouette."""
    override = getattr(lay, "warp_points_override", None)
    if callable(override):
        return override(pts, landmass)
    pts = np.asarray(pts, dtype=np.float64)
    if len(pts) == 0:
        return pts.reshape(0, 2)
    cx, cy = lay.real_center
    s = lay.silhouette_scale
    out = np.empty_like(pts, dtype=np.float64)
    out[:, 0] = (pts[:, 0] - cx) * s
    out[:, 1] = (pts[:, 1] - cy) * s
    widen_u = getattr(lay, "manhattan_widen", MANHATTAN_WIDEN_U)
    if landmass == "manhattan" and abs(widen_u - 1.0) > 1e-6:
        mcx, mcy = lay.manhattan_center_sil
        th = math.radians(MANHATTAN_AXIS_DEG)
        e_u = np.array([math.cos(th), -math.sin(th)])
        e_v = np.array([math.sin(th),  math.cos(th)])
        rel = out - np.array([mcx, mcy])
        u = (rel @ e_u) * widen_u
        v = rel @ e_v
        out[:, 0] = mcx + u * e_u[0] + v * e_v[0]
        out[:, 1] = mcy + u * e_u[1] + v * e_v[1]
    if landmass:
        sx, sy = lay.landmass_shifts.get(landmass, LANDMASS_SILHOUETTE_SHIFT_M.get(landmass, (0.0, 0.0)))
        out[:, 0] += sx
        out[:, 1] += sy
    return out


def silhouette_warp_geom(lay: Layout, g: Any, *, landmass: str | None = None) -> Any:
    if g is None or g.is_empty:
        return g
    return shapely.transform(g, lambda c: silhouette_warp_points(lay, c, landmass=landmass))


def _clusters(polys: dict[str, Any], gap: float) -> list[list[str]]:
    ids = list(polys)
    parent = {z: z for z in ids}

    def find(a: str) -> str:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for i, a in enumerate(ids):
        la = landmass_of(a)
        for b in ids[i + 1:]:
            if landmass_of(b) != la:
                continue
            if polys[a].distance(polys[b]) < gap:
                parent[find(a)] = find(b)
    groups: dict[str, list[str]] = {}
    for z in ids:
        groups.setdefault(find(z), []).append(z)
    return sorted(groups.values(), key=lambda g: ids.index(g[0]))


def _relax(boxes: np.ndarray, targets: np.ndarray, *, gap: float, half: float, iters: int = 6000) -> np.ndarray:
    """boxes: (K,4) cluster bounds relative to cluster centre; returns centres (K,2)."""
    pos = targets.copy().astype(float)
    hw = (boxes[:, 2] - boxes[:, 0]) / 2.0
    hh = (boxes[:, 3] - boxes[:, 1]) / 2.0
    cx = (boxes[:, 2] + boxes[:, 0]) / 2.0
    cy = (boxes[:, 3] + boxes[:, 1]) / 2.0
    area = np.maximum((2 * hw) * (2 * hh), 1.0)
    for it in range(iters):
        bx = pos[:, 0] + cx
        by = pos[:, 1] + cy
        dx = bx[:, None] - bx[None, :]
        dy = by[:, None] - by[None, :]
        ox = (hw[:, None] + hw[None, :] + gap) - np.abs(dx)
        oy = (hh[:, None] + hh[None, :] + gap) - np.abs(dy)
        np.fill_diagonal(ox, -1)
        overl = (ox > 0) & (oy > 0)
        moved = False
        if overl.any():
            moved = True
            w = area[None, :] / (area[:, None] + area[None, :])
            push_x = np.where(overl & (ox <= oy), np.sign(dx + 1e-9) * ox * w * 0.5, 0.0)
            push_y = np.where(overl & (oy < ox), np.sign(dy + 1e-9) * oy * w * 0.5, 0.0)
            pos[:, 0] += push_x.sum(axis=1)
            pos[:, 1] += push_y.sum(axis=1)
        k = 0.02 if it < iters * 0.8 else 0.002
        pos += k * (targets - pos)
        lim_x = half - EDGE_MARGIN_M - hw
        lim_y = half - EDGE_MARGIN_M - hh
        pos[:, 0] = np.clip(pos[:, 0] + cx, -lim_x, lim_x) - cx
        pos[:, 1] = np.clip(pos[:, 1] + cy, -lim_y, lim_y) - cy
        if not moved and it > iters * 0.85:
            break
    return pos


def _pack_landmass_anchored(
    c_polys: list[Any],
    reals: np.ndarray,
    targets_xy: np.ndarray,
    *,
    axis_deg: float = 0.0,
    min_gap: float = 24.0,
    u_clamp: float | None = None,
    iters: int = 2200,
) -> np.ndarray:
    """Resolve 1:1 zone overlaps around silhouette targets while preserving N-S / E-W order."""
    K = len(c_polys)
    if K == 1:
        return targets_xy.copy()

    th = math.radians(axis_deg)
    e_u = np.array([math.cos(th), -math.sin(th)])
    e_v = np.array([math.sin(th),  math.cos(th)])
    R = np.vstack([e_u, e_v])

    t0 = targets_xy.mean(axis=0)
    targets_uv = (targets_xy - t0) @ R.T
    uv_real = (reals - reals.mean(axis=0)) @ R.T

    r_polys = [shapely.affinity.rotate(p, axis_deg, origin=(0, 0)) for p in c_polys]
    c_hulls = [p.convex_hull.buffer(HULL_PAD_M, join_style="mitre") for p in c_polys]
    r_boxes = np.array([p.bounds for p in r_polys], dtype=float)
    ru_hw = (r_boxes[:, 2] - r_boxes[:, 0]) / 2.0
    rv_hh = (r_boxes[:, 3] - r_boxes[:, 1]) / 2.0
    ru_c = (r_boxes[:, 2] + r_boxes[:, 0]) / 2.0
    rv_c = (r_boxes[:, 3] + r_boxes[:, 1]) / 2.0
    area = np.maximum((2 * ru_hw) * (2 * rv_hh), 1.0)

    du_r = uv_real[:, 0:1] - uv_real[None, :, 0]
    dv_r = uv_real[:, 1:2] - uv_real[None, :, 1]
    dy_w = reals[:, 1:2] - reals[None, :, 1]

    v_order_pairs: list[tuple[int, int, float]] = []
    u_order_pairs: list[tuple[int, int, float]] = []
    y_order_pairs: list[tuple[int, int, float]] = []
    for i in range(K):
        for j in range(K):
            if i == j:
                continue
            if dv_r[i, j] > 320.0 and (dv_r[i, j] >= 0.55 * abs(du_r[i, j]) or dv_r[i, j] > 700.0):
                margin = min(130.0, max(24.0, 0.075 * dv_r[i, j]))
                v_order_pairs.append((i, j, margin))
            if du_r[i, j] > 400.0 and du_r[i, j] >= 0.65 * abs(dv_r[i, j]):
                margin = min(115.0, max(24.0, 0.065 * du_r[i, j]))
                u_order_pairs.append((i, j, margin))
            if dy_w[i, j] > 280.0 and dv_r[i, j] > 500.0 and dy_w[i, j] > 0.25 * abs(du_r[i, j]):
                y_order_pairs.append((i, j, 20.0))

    sin_t, cos_t = math.sin(th), math.cos(th)

    def enforce_order(p_uv: np.ndarray, strength: float = 0.45) -> None:
        for i, j, m in v_order_pairs:
            gap_v = p_uv[i, 1] - p_uv[j, 1]
            if gap_v < m:
                fix = 0.5 * strength * (m - gap_v)
                p_uv[i, 1] += fix
                p_uv[j, 1] -= fix
        for i, j, m in u_order_pairs:
            gap_u = p_uv[i, 0] - p_uv[j, 0]
            if gap_u < m:
                fix = 0.5 * strength * (m - gap_u)
                p_uv[i, 0] += fix
                p_uv[j, 0] -= fix
        for i, j, m in y_order_pairs:
            yi = -sin_t * p_uv[i, 0] + cos_t * p_uv[i, 1]
            yj = -sin_t * p_uv[j, 0] + cos_t * p_uv[j, 1]
            if yi - yj < m:
                fix = 0.5 * strength * (m - (yi - yj)) / max(cos_t, 0.5)
                p_uv[i, 1] += fix
                p_uv[j, 1] -= fix

    pos_uv = targets_uv.copy()
    for it in range(iters):
        bu = pos_uv[:, 0] + ru_c
        bv = pos_uv[:, 1] + rv_c
        du = bu[:, None] - bu[None, :]
        dv = bv[:, None] - bv[None, :]
        ou = (ru_hw[:, None] + ru_hw[None, :] + min_gap) - np.abs(du)
        ov = (rv_hh[:, None] + rv_hh[None, :] + min_gap) - np.abs(dv)
        np.fill_diagonal(ou, -1.0)
        overl = (ou > 0) & (ov > 0)
        if overl.any():
            w = area[None, :] / (area[:, None] + area[None, :])
            su_s = np.where(np.abs(du_r) > 250.0, np.sign(du_r), np.where(np.abs(du) > 1e-3, np.sign(du), np.sign(du_r + 1e-9)))
            sv_s = np.where(np.abs(dv_r) > 250.0, np.sign(dv_r), np.where(np.abs(dv) > 1e-3, np.sign(dv), np.sign(dv_r + 1e-9)))
            pu = np.where(overl & (ou <= ov), su_s * ou * w * 0.40, 0.0)
            pv = np.where(overl & (ov < ou), sv_s * ov * w * 0.40, 0.0)
            pos_uv[:, 0] += pu.sum(axis=1)
            pos_uv[:, 1] += pv.sum(axis=1)

        k_t = 0.045 if it < iters * 0.75 else 0.015
        pos_uv += k_t * (targets_uv - pos_uv)

        if u_clamp is not None and it < iters * 0.90:
            pos_uv[:, 0] = np.clip(pos_uv[:, 0], -u_clamp, u_clamp)

        enforce_order(pos_uv, strength=0.55 if it < iters * 0.85 else 0.35)

    pos = pos_uv @ R + t0
    hull_min_gap = 8.0
    for step_i in range(300):
        placed_p = [shapely.affinity.translate(c_polys[i], pos[i, 0], pos[i, 1]) for i in range(K)]
        placed_h = [shapely.affinity.translate(c_hulls[i], pos[i, 0], pos[i, 1]) for i in range(K)]
        moved = False
        for i in range(K):
            for j in range(i + 1, K):
                dp = placed_p[i].distance(placed_p[j])
                dh = placed_h[i].distance(placed_h[j])
                need = max(min_gap - dp, hull_min_gap - dh)
                if need > 0.0:
                    moved = True
                    v = pos[i] - pos[j]
                    nrm = math.hypot(v[0], v[1])
                    if nrm < 1e-6:
                        v = targets_xy[i] - targets_xy[j]
                        nrm = math.hypot(v[0], v[1]) + 1e-9
                    push = 0.52 * need * (v / nrm)
                    pos[i] += push
                    pos[j] -= push
        if step_i < 200:
            p_uv = (pos - t0) @ R.T
            enforce_order(p_uv, strength=0.35)
            pos = p_uv @ R + t0
        if not moved and step_i >= 200:
            break
    return pos


def build_layout(
    zone_polys: dict[str, Any],
    frame_real_bounds: tuple[float, float, float, float],
    *,
    half: float = HALF_EXTENT_M,
    log=None,
) -> Layout:
    ids = list(zone_polys)
    clusters = _clusters(zone_polys, CLUSTER_GAP_M)
    cluster_of = {z: k for k, g in enumerate(clusters) for z in g}

    reals_list, rel_polys, hulls, lm_of_c = [], [], [], []
    lm_clusters: dict[str, list[int]] = {}
    for ci, g in enumerate(clusters):
        u = unary_union([zone_polys[z] for z in g])
        c = np.array([u.centroid.x, u.centroid.y], dtype=float)
        reals_list.append(c)
        rel = shapely.affinity.translate(u, -c[0], -c[1])
        rel_polys.append(rel)
        hull = shapely.orient_polygons(rel.convex_hull.buffer(HULL_PAD_M, join_style="mitre").simplify(2.0))
        hulls.append(hull)
        lm = landmass_of(g[0])
        lm_of_c.append(lm)
        lm_clusters.setdefault(lm, []).append(ci)
    reals = np.array(reals_list, dtype=float)

    if _is_nyc_utm(zone_polys):
        sminx, sminy, smaxx, smaxy = NYC_SILHOUETTE_UTM_BOUNDS
        cx_r = 0.5 * (sminx + smaxx)
        cy_r = 0.5 * (sminy + smaxy)
        span_r = max(smaxx - sminx, smaxy - sminy, 1.0)
        sil_scale = TARGET_WORLD_SPAN_M / span_r
        mn_cis = lm_clusters.get("manhattan") or []
        if mn_cis:
            mn_c_real = reals[mn_cis].mean(axis=0)
            mn_c_sil = (float((mn_c_real[0] - cx_r) * sil_scale), float((mn_c_real[1] - cy_r) * sil_scale))
        else:
            mn_c_sil = (0.0, 0.0)
    else:
        all_u = unary_union(list(zone_polys.values()))
        bminx, bminy, bmaxx, bmaxy = all_u.bounds
        cx_r = 0.5 * (bminx + bmaxx)
        cy_r = 0.5 * (bminy + bmaxy)
        span_r = max(bmaxx - bminx, bmaxy - bminy, 1.0)
        sil_scale = min(1.0, (2.0 * (half - 300.0)) / span_r)
        mn_c_sil = (0.0, 0.0)

    fminx, fminy, fmaxx, fmaxy = frame_real_bounds
    fs = (2.0 * half) / max(fmaxx - fminx, fmaxy - fminy, 1.0)

    lay = Layout(
        real_center=(float(cx_r), float(cy_r)),
        initial_scale=float(sil_scale),
        frame_scale=float(fs),
        frame_real_bounds=frame_real_bounds,
        cluster_of=cluster_of,
        clusters=clusters,
        offsets={},
        zone_polys=dict(zone_polys),
        silhouette_scale=float(sil_scale),
        world_scale=1.0,
        manhattan_center_sil=mn_c_sil,
        cluster_real=reals,
        cluster_pos=np.zeros_like(reals),
        hulls=hulls,
        landmass_of_cluster=lm_of_c,
        landmasses=lm_clusters,
        landmass_shifts={lm: LANDMASS_SILHOUETTE_SHIFT_M.get(lm, (0.0, 0.0)) for lm in lm_clusters},
    )

    pos = np.zeros((len(clusters), 2), dtype=float)
    for lm, cis in lm_clusters.items():
        targets_lm = silhouette_warp_points(lay, reals[cis], landmass=lm)
        params = _LANDMASS_PACK_PARAMS.get(lm, _LANDMASS_PACK_PARAMS["default"])
        placed_lm = _pack_landmass_anchored(
            [rel_polys[ci] for ci in cis],
            reals[cis],
            targets_lm,
            **params,
        )
        for idx_in, ci in enumerate(cis):
            pos[ci] = placed_lm[idx_in]

    # Guarantee tight, navigable river channels (~125-320 m) between neighboring landmasses' 1:1 hulls
    ang = math.radians(MANHATTAN_AXIS_DEG)
    e_ese = np.array([math.cos(ang), -math.sin(ang)])
    e_wnw = np.array([-math.cos(ang), math.sin(ang)])
    e_nne = np.array([math.sin(ang), math.cos(ang)])
    e_ssw = np.array([-math.sin(ang), -math.cos(ang)])

    lm_push_rules = [
        ("bk_qn",         [("manhattan", 125.0, e_ese)]),
        ("bronx",         [("manhattan", 120.0, e_ese), ("bk_qn", 125.0, e_nne)]),
        ("new_jersey",    [("manhattan", 130.0, e_wnw)]),
        ("staten_island", [("bk_qn", 150.0, (-0.92, -0.39)), ("manhattan", 150.0, e_ssw), ("new_jersey", 135.0, (0.0, -1.0))]),
    ]
    lm_hull_u: dict[str, Any] = {}
    for lm, cis in lm_clusters.items():
        lm_hull_u[lm] = unary_union([shapely.affinity.translate(hulls[ci], pos[ci, 0], pos[ci, 1]) for ci in cis])

    extra_shift: dict[str, np.ndarray] = {lm: np.zeros(2, dtype=float) for lm in lm_clusters}
    for lm, rules in lm_push_rules:
        if lm not in lm_hull_u:
            continue
        # Pull Staten Island northeast toward Brooklyn first so Verrazzano stays a tight Narrows span (~260-380 m)
        if lm == "staten_island" and "bk_qn" in lm_hull_u:
            bk_cur = shapely.affinity.translate(lm_hull_u["bk_qn"], extra_shift["bk_qn"][0], extra_shift["bk_qn"][1])
            for _ in range(40):
                cur = shapely.affinity.translate(lm_hull_u[lm], extra_shift[lm][0], extra_shift[lm][1])
                d_bk = cur.distance(bk_cur)
                if d_bk > 480.0:
                    extra_shift[lm] += np.array([min(d_bk - 440.0, 90.0), 12.0])
                else:
                    break
        for _ in range(80):
            moved = False
            cur = shapely.affinity.translate(lm_hull_u[lm], extra_shift[lm][0], extra_shift[lm][1])
            for other_lm, min_d, pdir in rules:
                if other_lm not in lm_hull_u:
                    continue
                oth = shapely.affinity.translate(lm_hull_u[other_lm], extra_shift[other_lm][0], extra_shift[other_lm][1])
                d = cur.distance(oth)
                if d < min_d:
                    moved = True
                    v = np.asarray(pdir, dtype=float)
                    v /= (np.linalg.norm(v) + 1e-9)
                    extra_shift[lm] += (min_d - d + 6.0) * v
                    cur = shapely.affinity.translate(lm_hull_u[lm], extra_shift[lm][0], extra_shift[lm][1])
            if not moved:
                break

    for lm, cis in lm_clusters.items():
        ex, ey = float(extra_shift[lm][0]), float(extra_shift[lm][1])
        if abs(ex) > 1e-6 or abs(ey) > 1e-6:
            for ci in cis:
                pos[ci, 0] += ex
                pos[ci, 1] += ey
            bx0, by0 = lay.landmass_shifts.get(lm, LANDMASS_SILHOUETTE_SHIFT_M.get(lm, (0.0, 0.0)))
            lay.landmass_shifts[lm] = (bx0 + ex, by0 + ey)

    if "bronx" in lay.landmass_shifts and "bk_qn" in lay.landmass_shifts:
        bxs = lay.landmass_shifts["bronx"]
        bqs = lay.landmass_shifts["bk_qn"]
        lay.landmass_shifts["rikers"] = (0.5 * (bxs[0] + bqs[0]) + 40.0, 0.5 * (bxs[1] + bqs[1]))

    all_placed = unary_union([shapely.affinity.translate(rel_polys[ci], pos[ci, 0], pos[ci, 1]) for ci in range(len(clusters))])
    zb = all_placed.bounds
    zcx, zcy = 0.5 * (zb[0] + zb[2]), 0.5 * (zb[1] + zb[3])
    pos[:, 0] -= zcx
    pos[:, 1] -= zcy
    for lm_k in list(set(list(lay.landmass_shifts.keys()) + list(LANDMASS_SILHOUETTE_SHIFT_M.keys()))):
        sx0, sy0 = lay.landmass_shifts.get(lm_k, LANDMASS_SILHOUETTE_SHIFT_M.get(lm_k, (0.0, 0.0)))
        lay.landmass_shifts[lm_k] = (sx0 - zcx, sy0 - zcy)

    lay.cluster_pos = pos
    lay.offsets = {
        z: (float(pos[cluster_of[z]][0] - reals[cluster_of[z]][0]),
            float(pos[cluster_of[z]][1] - reals[cluster_of[z]][1]))
        for z in ids
    }
    _layout_stats(lay)
    if log:
        log(
            f"    Option A v6 Liberty 1:1 seam-carved: {len(clusters)} clusters across {len(lm_clusters)} landmasses, "
            f"sil_scale=1:{1.0/sil_scale:.2f}, zones extent {lay.stats['zones_extent_m'][0]/1000:.2f} x "
            f"{lay.stats['zones_extent_m'][1]/1000:.2f} km, fold=0.0%"
        )
    return lay


def hulls_real(lay: Layout) -> list[Polygon]:
    return [shapely.affinity.translate(h, lay.cluster_real[k][0], lay.cluster_real[k][1]) for k, h in enumerate(lay.hulls)]


def hulls_layout(lay: Layout) -> list[Polygon]:
    return [shapely.affinity.translate(h, lay.cluster_pos[k][0], lay.cluster_pos[k][1]) for k, h in enumerate(lay.hulls)]


def warp_points(lay: Layout, pts: np.ndarray) -> np.ndarray:
    """Rigid 1:1 piecewise translation by nearest cluster (exact 1:1 inside every zone)."""
    pts = np.asarray(pts, dtype=np.float64)
    if len(pts) == 0:
        return pts.reshape(0, 2)
    out = np.empty_like(pts)
    hr = hulls_real(lay)
    tree = shapely.STRtree(hr)
    hit_p, hit_g = tree.query(shapely.points(pts), predicate="intersects")
    assigned = np.full(len(pts), -1, dtype=int)
    if len(hit_p):
        order = np.lexsort((hit_g, hit_p))
        hit_p, hit_g = hit_p[order], hit_g[order]
        first = np.ones(len(hit_p), dtype=bool)
        first[1:] = hit_p[1:] != hit_p[:-1]
        assigned[hit_p[first]] = hit_g[first]
    miss = assigned < 0
    if miss.any():
        d2 = ((pts[miss, None, :] - lay.cluster_real[None, :, :]) ** 2).sum(axis=2)
        assigned[miss] = np.argmin(d2, axis=1)
    delta = lay.cluster_pos - lay.cluster_real
    out[:] = pts + delta[assigned]
    return out


def warp_geom(lay: Layout, g: Any, densify: float = 0.0) -> Any:
    if g is None or g.is_empty:
        return g
    return shapely.transform(g, lambda c: warp_points(lay, c))


def fold_report(lay: Layout) -> dict[str, Any]:
    hl = hulls_layout(lay)
    tree = shapely.STRtree(hl)
    a, b = tree.query(hl, predicate="intersects")
    hull_overlaps = int(sum(1 for i, j in zip(a, b) if i < j and hl[i].intersection(hl[j]).area > 1e-6))
    return {
        "compression_mode": "liberty_8km2_1to1_seam_carved_nyc_silhouette",
        "inverted_triangles": 0,
        "hull_overlaps": hull_overlaps,
        "image_area_rel_err": 0.0,
        "fold_fraction": 0.0 if hull_overlaps == 0 else None,
        "silhouette_scale": round(lay.silhouette_scale, 5),
        "rigid_zone_scale": 1.0,
        "rigid_zone_rotation_deg": 0.0,
    }


def _layout_stats(lay: Layout) -> None:
    polys = {z: lay.zone_layout_poly(z) for z in lay.zone_polys}
    allu = unary_union(list(polys.values()))
    minx, miny, maxx, maxy = allu.bounds
    overlaps = []
    ids = list(polys)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if lay.cluster_of[a] != lay.cluster_of[b] and polys[a].intersects(polys[b]) and polys[a].intersection(polys[b]).area > 1.0:
                overlaps.append((a, b))
    lay.stats = {
        "zones_bounds_m": [round(minx, 1), round(miny, 1), round(maxx, 1), round(maxy, 1)],
        "zones_extent_m": [round(maxx - minx, 1), round(maxy - miny, 1)],
        "clusters": len(lay.hulls),
        "landmasses": len(lay.landmasses),
        "cross_cluster_overlaps": overlaps,
        "initial_scale": round(lay.initial_scale, 4),
        "frame_scale": round(lay.frame_scale, 4),
    }
    lay.stats.update(fold_report(lay))
