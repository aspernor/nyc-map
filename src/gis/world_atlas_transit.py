"""Planned rail transit for the seam-carved Liberty atlas (2D plan only, no 3D compile).

Five lines join the 10 subway fast-travel stations and give every landmass except Rikers a train:

* each line is a list of stops in real NYC service order (real station POIs, zone centres, a bridge end);
* each leg is routed on the composed road network (avenues and real rail cheap, local streets dear,
  river crossings only over the existing bridges / tunnels), so elevated track always runs over a street;
* the route is simplified and filleted into train-friendly curves, and stations slide to the nearest
  straight stretch long enough for a platform;
* every piece is typed: underground / elevated / surface on land (per leg), bridge or tunnel over water,
  and the land next to a bridge on an underground leg becomes an elevated approach.

Nothing here is a real operator's line name or route letter; stop names reuse the clean zone / POI labels.
"""
from __future__ import annotations

import heapq
import math
from collections import defaultdict
from typing import Any

import numpy as np
import shapely
from shapely.geometry import LineString, Point
from shapely.ops import substring, unary_union

PLATFORM_M = 80.0            # 3-4 car metro train
PLATFORM_DEV_M = 2.0         # max sag from the chord over a platform
STATION_SLIDE_M = 100.0      # how far a station may move along the line to find a straight platform
CURVE_R_M = 70.0             # target curve radius
MIN_CURVE_R_M = 40.0         # corners that cannot reach this are cut (within MAX_DEVIATION_M of the street)
MAX_DEVIATION_M = 38.0       # smoothed track stays this close to the routed street path ...
DEVIATION_BY_TYPE = {"underground": 90.0, "elevated": 35.0, "surface": 45.0}  # ... per leg type
NEAR_SNAP_M = 35.0           # a stop this close to any street node takes it, whatever the class
SIMPLIFY_M = 6.0
SAMPLE_M = 2.0
BRIDGE_NEAR_M = 22.0
APPROACH_ELEVATED_M = 140.0  # underground leg: land this close to a bridge is an elevated approach
SHORT_RUN_M = 30.0           # water / type runs shorter than this take their neighbours' type
SNAP_RADIUS_M = 90.0
VIA_SKIP_M = 90.0            # a stop the through-route already passes this close to is not forced as a via
REUSE_PENALTY = 2.5          # later lines avoid running on the same street as earlier ones
NO_CROSSING_PENALTY = 200.0  # a leg between two stops on one landmass never leaves it

# cost per metre by road class (the composed world's road keys)
CLASS_COST = {
    "rail": 0.8, "arterial": 1.0, "seam_arterial": 1.0, "bridge": 1.0, "tunnel": 1.0,
    "expressway": 1.35, "ramp": 1.6, "coastal_ring": 1.7, "connector": 2.0, "tier_a_local": 1.6, "tier_b_local": 2.3,
}
SNAP_CLASSES = ("arterial", "seam_arterial", "rail")

# stop kinds: ("poi", poi_id, name) · ("zone", zone_id, None -> spec map_label) · ("ferry_si", None, name)
#             ("bridge_end", (landmass_a, landmass_b), name) -> the landmass_a end of the bridge to landmass_b
LINES: list[dict[str, Any]] = [
    {"id": "line_1", "name": "Line 1  West Side - Brooklyn", "color": (232, 64, 60),
     "stops": [("poi", "poi_sub_wash_hts", "181ST ST"), ("poi", "poi_sub_125th", "125TH ST"),
               ("poi", "poi_sub_times_sq", "TIMES SQ"), ("poi", "poi_sub_civic", "CITY HALL"),
               ("poi", "poi_sub_atlantic", "ATLANTIC AV"), ("poi", "poi_sub_crown_hts", "UTICA AV"),
               ("zone", "bk_east_ny", None)],
     "legs": ["elevated", "underground", "underground", "underground", "underground", "elevated"]},
    {"id": "line_2", "name": "Line 2  Bronx - East Side", "color": (54, 186, 92),
     "stops": [("poi", "poi_sub_fordham", "FORDHAM RD"), ("poi", "poi_sub_mott_haven", "138TH ST"),
               ("zone", "mn_wagner", None), ("zone", "mn_baruch", None), ("poi", "poi_sub_civic", "CITY HALL")],
     "legs": ["elevated", "underground", "underground", "underground"]},
    {"id": "line_3", "name": "Line 3  Midtown - Queens", "color": (172, 92, 226),
     "stops": [("poi", "poi_sub_times_sq", "TIMES SQ"), ("poi", "poi_sub_qbp", "QUEENSBORO PLAZA"),
               ("poi", "poi_sub_steinway", "STEINWAY ST"), ("zone", "qn_jackson_hts", None)],
     "legs": ["underground", "elevated", "elevated"]},
    {"id": "line_4", "name": "Line 4  Harbor (island light rail)", "color": (58, 142, 242),
     "stops": [("ferry_si", None, "FERRY TERMINAL"), ("zone", "si_st_george", None),
               ("zone", "si_mariners_harbor", None), ("bridge_end", ("new_jersey", "staten_island"), "BAYONNE"),
               ("zone", "nj_jersey_city", None), ("zone", "nj_fort_lee", None)],
     "legs": ["surface", "surface", "surface", "surface", "surface"]},
    {"id": "line_5", "name": "Line 5  Hudson Tube", "color": (246, 152, 38),
     "stops": [("zone", "nj_jersey_city", None), ("poi", "poi_sub_civic", "CITY HALL")],
     "legs": ["underground"]},
]


# ---------------------------------------------------------------------------
# geometry helpers
# ---------------------------------------------------------------------------

def cancel_spurs(path: list[tuple[int, bool]]) -> list[tuple[int, bool]]:
    """Drop every in-and-back-out spur (a segment followed by itself reversed): the line passes the stop
    instead of detouring to it; the station then sits on the line beside the stop."""
    out: list[tuple[int, bool]] = []
    for si, fwd in path:
        if out and out[-1][0] == si and out[-1][1] != fwd:
            out.pop()
        else:
            out.append((si, fwd))
    return out


def _iter_lines(g):
    if g is None or g.is_empty:
        return
    if g.geom_type == "LineString":
        yield g
    elif hasattr(g, "geoms"):
        for p in g.geoms:
            yield from _iter_lines(p)


def _key(c) -> tuple[int, int]:
    return (int(round(c[0] * 4.0)), int(round(c[1] * 4.0)))


def fillet(coords: list[tuple[float, float]], radius: float, step: float = 4.0):
    """Round every corner of a polyline with a circular arc; returns new coords and (radius, corner xy) per corner."""
    pts = [np.asarray(c, float) for c in coords]
    if len(pts) < 3:
        return [tuple(p) for p in pts], []
    out = [pts[0]]
    corners: list[tuple[float, tuple[float, float]]] = []
    for i in range(1, len(pts) - 1):
        a, b, c = pts[i - 1], pts[i], pts[i + 1]
        la, lc = np.linalg.norm(a - b), np.linalg.norm(c - b)
        if la < 1e-6 or lc < 1e-6:
            continue
        u1, u2 = (a - b) / la, (c - b) / lc
        cos_t = float(np.clip(np.dot(u1, u2), -1.0, 1.0))
        theta = math.acos(cos_t)  # interior angle; pi = straight
        if math.pi - theta < math.radians(2.0):
            out.append(b)
            continue
        if theta < math.radians(1.0):  # hairpin: drop the spike
            corners.append((0.0, (float(b[0]), float(b[1]))))
            continue
        t = radius / math.tan(theta / 2.0)
        t = min(t, 0.48 * la, 0.48 * lc)
        r = t * math.tan(theta / 2.0)
        corners.append((r, (float(b[0]), float(b[1]))))
        t1, t2 = b + u1 * t, b + u2 * t
        bis = u1 + u2
        bis /= np.linalg.norm(bis)
        ctr = b + bis * (r / math.sin(theta / 2.0))
        a1 = math.atan2(t1[1] - ctr[1], t1[0] - ctr[0])
        a2 = math.atan2(t2[1] - ctr[1], t2[0] - ctr[0])
        da = (a2 - a1 + math.pi) % (2 * math.pi) - math.pi
        n = max(2, int(math.ceil(abs(da) * r / step)))
        for k in range(n + 1):
            ang = a1 + da * k / n
            out.append(ctr + r * np.array([math.cos(ang), math.sin(ang)]))
    out.append(pts[-1])
    clean = [out[0]]
    for p in out[1:]:
        if np.linalg.norm(p - clean[-1]) > 0.05:
            clean.append(p)
    return [tuple(map(float, p)) for p in clean], corners


def _corner_radius(a, b, c, la_share: float, lc_share: float) -> float:
    """Largest fillet radius at b when the corner may use la_share of |ab| and lc_share of |bc|."""
    a, b, c = (np.asarray(p, float) for p in (a, b, c))
    la, lc = np.linalg.norm(a - b), np.linalg.norm(c - b)
    if la < 1e-6 or lc < 1e-6:
        return 0.0
    cos_t = float(np.clip(np.dot((a - b) / la, (c - b) / lc), -1.0, 1.0))
    theta = math.acos(cos_t)
    if math.pi - theta < math.radians(2.0):
        return math.inf
    if theta < 1e-3:
        return 0.0
    return min(la * la_share, lc * lc_share) * math.tan(theta / 2.0)


def smooth_track(raw: list[tuple[float, float]], *, radius: float = CURVE_R_M, min_radius: float = MIN_CURVE_R_M,
                 max_dev: float = MAX_DEVIATION_M, dev_at=None):
    """Street path -> train track: drop the vertices of tight jogs while the track stays within max_dev of the
    street path, then fillet. Returns the track, (radius, xy) per corner and the max deviation from the street path."""
    path = LineString(raw)
    pts = [tuple(c) for c in path.simplify(SIMPLIFY_M, preserve_topology=False).coords]
    fixed: set[tuple[float, float]] = set()
    while len(pts) > 2:
        worst, wi = math.inf, -1
        for i in range(1, len(pts) - 1):
            if pts[i] in fixed:
                continue
            r = _corner_radius(pts[i - 1], pts[i], pts[i + 1], 0.5, 0.5)
            if r < worst:
                worst, wi = r, i
        if wi < 0 or worst >= min_radius:
            break
        removed = False
        # drop the tight vertex itself, else a neighbour (lengthening the legs the fillet may use)
        for j in (wi, wi - 1, wi + 1):
            if j <= 0 or j >= len(pts) - 1:
                continue
            a, c = Point(pts[j - 1]), Point(pts[j + 1])
            sa, sc = sorted((path.project(a), path.project(c)))
            piece = substring(path, sa, sc)
            chord = LineString([pts[j - 1], pts[j + 1]])
            dev = piece.hausdorff_distance(chord) if piece.length > 0 else 0.0
            limit = max_dev if dev_at is None else min(dev_at(sa), dev_at(sc))
            if dev <= limit:
                pts = pts[:j] + pts[j + 1:]
                removed = True
                break
        if not removed:
            fixed.add(pts[wi])
    sm, corners = fillet(pts, radius)
    track = LineString(sm)
    return track, corners, float(track.hausdorff_distance(path))


def _sag(line: LineString, s0: float, s1: float) -> float:
    seg = substring(line, s0, s1)
    c = np.asarray(seg.coords)
    if len(c) < 3:
        return 0.0
    chord = LineString([c[0], c[-1]])
    return max(chord.distance(Point(p)) for p in c[1:-1])


def straight_platform_at(line: LineString, s0: float, *, length: float = PLATFORM_M,
                         slide: float = STATION_SLIDE_M, dev: float = PLATFORM_DEV_M, land=None) -> tuple[float, bool]:
    """Nearest arc-length to s0 whose +-length/2 stretch is straight (and on land, when given);
    falls back to the nearest on-land point, then to s0 (clamped)."""
    L = line.length
    half = length / 2.0
    lo, hi = half, max(half, L - half)
    s0c = min(max(s0, lo), hi)
    best = None
    for k in range(0, int(slide / 4.0) + 1):
        for s in ((s0c + 4.0 * k, s0c - 4.0 * k) if k else (s0c,)):
            if lo <= s <= hi and _sag(line, s - half, s + half) <= dev and (
                    land is None or land.contains(substring(line, s - half, s + half))):
                best = s
                break
        if best is not None:
            break
    if best is not None:
        return best, True
    if land is not None:
        for k in range(0, int(slide / 4.0) + 1):
            for s in ((s0c + 4.0 * k, s0c - 4.0 * k) if k else (s0c,)):
                if lo <= s <= hi and land.contains(line.interpolate(s)):
                    return s, False
    return s0c, False


# ---------------------------------------------------------------------------
# routing graph
# ---------------------------------------------------------------------------

class RoadGraph:
    def __init__(self, roads: dict[str, list[Any]]):
        lines, cls = [], []
        ring_ids = {id(g) for g in roads.get("coastal_ring", []) or []}
        for k, cost in CLASS_COST.items():
            for g in roads.get(k, []) or []:
                if k == "arterial" and id(g) in ring_ids:
                    continue  # the world's arterial list also carries the (wobbly) coastal ring
                for ln in _iter_lines(g):
                    if ln.length > 0.5:
                        lines.append(ln)
                        cls.append(k)
        cls_arr = np.array(cls, dtype=object)
        tree = shapely.STRtree(lines)
        noded = [ln for ln in _iter_lines(shapely.node(shapely.multilinestrings(lines))) if ln.length > 0.05]
        mids = shapely.line_interpolate_point(noded, 0.5, normalized=True)
        pairs = tree.query(mids, predicate="dwithin", distance=0.1)
        best_cost = np.full(len(noded), CLASS_COST["tier_b_local"])
        best_cls = np.array(["tier_b_local"] * len(noded), dtype=object)
        for si, oi in zip(*pairs):
            c = CLASS_COST[cls_arr[oi]]
            if c < best_cost[si]:
                best_cost[si], best_cls[si] = c, cls_arr[oi]
        self.segs = noded
        self.seg_cost = best_cost
        self.seg_cls = best_cls
        self.adj: dict[tuple[int, int], list[tuple[tuple[int, int], int]]] = defaultdict(list)
        self.xy: dict[tuple[int, int], tuple[float, float]] = {}
        for i, ln in enumerate(noded):
            a, b = ln.coords[0], ln.coords[-1]
            ka, kb = _key(a), _key(b)
            if ka == kb:
                continue
            self.xy[ka], self.xy[kb] = a, b
            self.adj[ka].append((kb, i))
            self.adj[kb].append((ka, i))
        # components (largest = main network)
        comp: dict[tuple[int, int], int] = {}
        cid = 0
        for n in self.adj:
            if n in comp:
                continue
            stack = [n]
            comp[n] = cid
            while stack:
                u = stack.pop()
                for v, _ in self.adj[u]:
                    if v not in comp:
                        comp[v] = cid
                        stack.append(v)
            cid += 1
        sizes = defaultdict(int)
        for n, c in comp.items():
            sizes[c] += 1
        main = max(sizes, key=sizes.get)
        self.main_nodes = [n for n, c in comp.items() if c == main]
        self.node_arr = np.array([self.xy[n] for n in self.main_nodes])
        snap_ok = set()
        for i, c in enumerate(self.seg_cls):
            if c in SNAP_CLASSES:
                snap_ok.add(_key(noded[i].coords[0]))
                snap_ok.add(_key(noded[i].coords[-1]))
        self.snap_mask = np.array([n in snap_ok for n in self.main_nodes])

    def snap(self, xy) -> tuple[int, int]:
        d = np.hypot(self.node_arr[:, 0] - xy[0], self.node_arr[:, 1] - xy[1])
        if d.min() <= NEAR_SNAP_M:
            return self.main_nodes[int(np.argmin(d))]
        pref = np.where(self.snap_mask & (d <= SNAP_RADIUS_M), d, np.inf)
        i = int(np.argmin(pref)) if np.isfinite(pref.min()) else int(np.argmin(d))
        return self.main_nodes[i]

    def route(self, src, dst, mult: dict[int, float]) -> list[tuple[int, bool]]:
        """A* shortest path; returns (segment index, forward?) list."""
        if src == dst:
            return []
        tx, ty = self.xy[dst]
        hmin = min(CLASS_COST.values())
        dist = {src: 0.0}
        prev: dict[tuple[int, int], tuple[tuple[int, int], int]] = {}
        pq = [(0.0, 0.0, src)]
        done = set()
        while pq:
            _, g, u = heapq.heappop(pq)
            if u in done:
                continue
            if u == dst:
                break
            done.add(u)
            for v, si in self.adj[u]:
                ng = g + self.segs[si].length * self.seg_cost[si] * mult.get(si, 1.0)
                if ng < dist.get(v, math.inf):
                    dist[v] = ng
                    prev[v] = (u, si)
                    vx, vy = self.xy[v]
                    heapq.heappush(pq, (ng + hmin * math.hypot(tx - vx, ty - vy), ng, v))
        if dst not in prev:
            raise ValueError("no route")
        path = []
        n = dst
        while n != src:
            u, si = prev[n]
            path.append((si, _key(self.segs[si].coords[0]) == u))
            n = u
        return path[::-1]

    def coords(self, path) -> list[tuple[float, float]]:
        out: list[tuple[float, float]] = []
        for si, fwd in path:
            cs = list(self.segs[si].coords)
            cs = cs if fwd else cs[::-1]
            out.extend(cs if not out else cs[1:])
        return out


# ---------------------------------------------------------------------------
# lines
# ---------------------------------------------------------------------------

def _stop_xy(stop, lay, world, spec) -> tuple[tuple[float, float], str]:
    kind, ref, name = stop
    if kind == "poi":
        p = next(p for p in world.get("pois", []) if p["id"] == ref)
        return tuple(p["layout_xy_m"]), name
    if kind == "zone":
        rp = lay.zone_layout_poly(ref).representative_point()
        label = next((z["map_label"] for z in (spec or {}).get("zones", []) if z["id"] == ref), ref)
        return (rp.x, rp.y), name or label
    if kind == "ferry_si":
        f = world["ferry"]
        si = world["landmasses"]["staten_island"]
        a, b = Point(f.coords[0]), Point(f.coords[-1])
        p = a if a.distance(si) < b.distance(si) else b
        return (p.x, p.y), name
    if kind == "bridge_end":
        la, lb = (world["landmasses"][k] for k in ref)
        best = None
        for br in world["roads"].get("bridge", []):
            for c in (br.coords[0], br.coords[-1]):
                pt = Point(c)
                if br.distance(lb) < 30.0 and pt.distance(la) < 30.0:
                    d = pt.distance(lb)
                    if best is None or d < best[0]:
                        best = (d, c)
        if best is None:
            raise ValueError(f"no bridge between {ref}")
        # step 60 m inland so the stop sits on land, not on the abutment
        pt = Point(best[1])
        inner = la.buffer(-30.0)
        q = shapely.ops.nearest_points(pt, inner)[1] if not inner.is_empty else pt
        return (q.x, q.y), name
    raise ValueError(kind)


def _runs(lab) -> list[list[int]]:
    """[label-index start, end (exclusive)] runs of equal labels."""
    runs, i0 = [], 0
    for i in range(1, len(lab) + 1):
        if i == len(lab) or lab[i] != lab[i0]:
            runs.append([i0, i])
            i0 = i
    return runs


def _absorb_short(lab, ss, short: float, only=None) -> None:
    """Runs shorter than `short` (optionally only of labels in `only`) take the label of their longer neighbour."""
    changed = True
    while changed:
        changed = False
        runs = _runs(lab)
        if len(runs) < 2:
            return
        for k, (i0, i1) in enumerate(runs):
            length = ss[min(i1, len(ss) - 1)] - ss[i0]
            if length >= short or (only is not None and lab[i0] not in only):
                continue
            prev = runs[k - 1] if k > 0 else None
            nxt = runs[k + 1] if k + 1 < len(runs) else None
            if prev is None and nxt is None:
                continue
            pick = prev if nxt is None else nxt if prev is None else (
                prev if ss[prev[1] - 1] - ss[prev[0]] >= ss[nxt[1] - 1] - ss[nxt[0]] else nxt)
            lab[i0:i1] = lab[pick[0]]
            changed = True
            break


def _segment_types(line: LineString, stop_s: list[float], leg_types: list[str], land, bridges) -> list[tuple[str, LineString]]:
    L = line.length
    n = max(2, int(math.ceil(L / SAMPLE_M)) + 1)
    ss = np.linspace(0.0, L, n)
    pts = shapely.line_interpolate_point(line, ss)
    on_land = shapely.contains(land, pts)
    bu = unary_union(bridges).buffer(BRIDGE_NEAR_M) if bridges else None
    on_bridge = shapely.contains(bu, pts) if bu is not None else np.zeros(n, bool)
    leg_idx = np.clip(np.searchsorted(np.asarray(stop_s[1:-1]), ss, side="right"), 0, len(leg_types) - 1)
    lab = np.array(["land"] * n, dtype=object)
    lab[~on_land] = "water"
    _absorb_short(lab, ss, SHORT_RUN_M, only={"water"})  # track clipping a shore corner stays on land ...
    shore_clip = (~on_land) & (lab == "land")
    for i in range(n):
        if lab[i] == "water":
            lab[i] = "bridge" if on_bridge[i] else "tunnel"
        else:
            lab[i] = leg_types[leg_idx[i]]
    _absorb_short(lab, ss, SHORT_RUN_M, only={"bridge", "tunnel"})
    for wet, dry, to in (("bridge", "underground", "elevated"), ("tunnel", "surface", "underground"),
                         ("tunnel", "elevated", "underground")):
        idx = np.where(lab == wet)[0]
        if not len(idx):
            continue
        ws_ = ss[idx]
        for i in range(n):
            if lab[i] == dry and np.min(np.abs(ws_ - ss[i])) <= APPROACH_ELEVATED_M:
                lab[i] = to
    _absorb_short(lab, ss, SHORT_RUN_M)
    # ... as a short trestle when it runs above ground, inside the tube when it runs below
    lab[(shore_clip | ~on_land) & ((lab == "surface") | (lab == "elevated"))] = "bridge"
    out = []
    for i0, i1 in _runs(lab):
        a, b = ss[i0], ss[min(i1, n - 1)]
        if b - a > 0.5:
            out.append((str(lab[i0]), substring(line, a, b)))
    return out


def _landmass_of(xy, landmasses) -> str | None:
    pt = Point(xy)
    best = min(landmasses.items(), key=lambda kv: kv[1].distance(pt))
    return best[0]


def build_transit(world: dict[str, Any], lay, spec: dict[str, Any] | None = None, *, log=None,
                  lines: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    g = RoadGraph(world["roads"])
    land = world["island"]
    shapely.prepare(land)
    land_in = land.buffer(-4.0)
    shapely.prepare(land_in)
    bridges = list(world["roads"].get("bridge", []))
    crossing_segs = [i for i, c in enumerate(g.seg_cls) if c in ("bridge", "tunnel")]
    global_mult: dict[int, float] = {}
    out_lines = []
    for spec_line in lines or LINES:
        stops = [_stop_xy(s, lay, world, spec) for s in spec_line["stops"]]
        nodes = [g.snap(xy) for xy, _ in stops]
        lms = [_landmass_of(g.xy[nd], world["landmasses"]) for nd in nodes]
        mult = dict(global_mult)
        no_cross = dict(mult)
        for si in crossing_segs:
            no_cross[si] = NO_CROSSING_PENALTY

        def plan(vias: list[int]) -> list[tuple[int, bool]]:
            out: list[tuple[int, bool]] = []
            for a, b in zip(vias[:-1], vias[1:]):
                out.extend(g.route(nodes[a], nodes[b], no_cross if lms[a] == lms[b] else mult))
            return cancel_spurs(out)

        def misses(path_, idx) -> bool:
            ln_ = LineString(g.coords(path_)) if path_ else None
            return ln_ is None or any(ln_.distance(Point(stops[i][0])) > VIA_SKIP_M for i in idx)

        # stops the through-route already passes are served without a detour
        skipped: list[int] = []
        for k in range(1, len(nodes) - 1):
            trial = [i for i in range(len(nodes)) if i != k and i not in skipped]
            if not misses(plan(trial), skipped + [k]):
                skipped.append(k)
        vias = [i for i in range(len(nodes)) if i not in skipped]
        path = plan(vias)
        raw = g.coords(path)
        raw_line = LineString(raw)
        anchors = [Point(stops[i][0]) if i in skipped else Point(g.xy[nodes[i]]) for i in range(len(nodes))]
        stop_raw_s = sorted(raw_line.project(a) for a in anchors)
        legs = spec_line["legs"]

        def dev_at(sr: float) -> float:
            k = int(np.clip(np.searchsorted(stop_raw_s[1:-1], sr, side="right"), 0, len(legs) - 1))
            return DEVIATION_BY_TYPE.get(legs[k], MAX_DEVIATION_M)

        line, corners, dev = smooth_track(raw, dev_at=dev_at)
        radii = [r for r, _ in corners]
        # station positions: project in order, then slide to a straight platform
        stop_out = []
        prev_s = 0.0
        for k, ((xy, name), node, st) in enumerate(zip(stops, nodes, spec_line["stops"])):
            rest = substring(line, prev_s, line.length)
            s0 = prev_s + rest.project(anchors[k]) if rest.length > 0 else line.length
            if k:
                s0 = max(s0, prev_s + PLATFORM_M)
            s, straight = straight_platform_at(line, s0, land=land_in)
            prev_s = s
            p = line.interpolate(s)
            stop_out.append({"name": name, "ref": st[1] if st[0] in ("poi", "zone") else st[0],
                             "xy": (p.x, p.y), "s": s, "straight_platform": straight,
                             "offset_from_target_m": round(Point(xy).distance(p), 1),
                             "snap_m": round(Point(xy).distance(Point(g.xy[node])), 1),
                             "spur_m": round(line.distance(Point(g.xy[node])), 1),
                             "slide_m": round(abs(s - s0), 1), "via": k not in skipped})
        s_list = [st["s"] for st in stop_out]
        segs = _segment_types(line, s_list, spec_line["legs"], land, bridges)
        tight = []
        for r, xy in corners:
            if r < MIN_CURVE_R_M:
                t = min(segs, key=lambda ts: ts[1].distance(Point(xy)))[0]
                tight.append({"radius_m": round(r, 1), "xy": [round(xy[0]), round(xy[1])], "type": t})
        for si, _ in path:
            if g.seg_cls[si] not in ("bridge", "tunnel"):
                global_mult[si] = global_mult.get(si, 1.0) * REUSE_PENALTY
        on_class = defaultdict(float)
        for si, _ in path:
            on_class[str(g.seg_cls[si])] += g.segs[si].length
        out_lines.append({
            "id": spec_line["id"], "name": spec_line["name"], "color": spec_line["color"],
            "geom": line, "segments": segs, "stops": stop_out,
            "min_curve_radius_m": round(min(radii), 1) if radii else None,
            "max_deviation_from_street_m": round(dev, 1),
            "curves_under_40m": sum(1 for r in radii if r < 40.0),
            "tight_curves": tight,
            "route_on_class_m": {k: round(v, 1) for k, v in on_class.items()},
        })
    # transfers: stops of different lines within 120 m of each other
    all_stops = [(ln["id"], st) for ln in out_lines for st in ln["stops"]]
    for lid, st in all_stops:
        st["lines"] = sorted({lid2 for lid2, st2 in all_stops
                              if math.hypot(st["xy"][0] - st2["xy"][0], st["xy"][1] - st2["xy"][1]) <= 120.0} | {lid})
    moved = place_station_pois(world.get("pois", []), out_lines)
    checks = transit_checks(out_lines, world)
    checks["station_pois_moved_to_platform_m"] = moved
    if log:
        log(f"  transit: {checks['lines']} lines, {checks['total_km']} km, stations {checks['subway_pois_served']}/"
            f"{checks['subway_pois_total']}, by type {checks['km_by_type']}, network linked {checks['network_linked']}")
    return {"lines": out_lines, "checks": checks}


def place_station_pois(pois: list[dict[str, Any]], out_lines) -> dict[str, float]:
    """Put each subway fast-travel POI on its platform (the stop nearest to it when several lines share it).
    The pre-transit position is kept as pre_transit_layout_xy_m. Returns metres moved per POI."""
    moved: dict[str, float] = {}
    for p in pois:
        if p.get("kind") != "subway":
            continue
        cands = [st for ln in out_lines for st in ln["stops"] if st["ref"] == p["id"]]
        if not cands:
            continue
        xy = p.get("pre_transit_layout_xy_m", p["layout_xy_m"])
        best = min(cands, key=lambda st: math.hypot(st["xy"][0] - xy[0], st["xy"][1] - xy[1]))
        p["pre_transit_layout_xy_m"] = list(xy)
        p["layout_xy_m"] = [round(best["xy"][0], 1), round(best["xy"][1], 1)]
        p["transit_lines"] = sorted({lid for st in cands for lid in st["lines"]})
        p["moved_to_platform_m"] = round(math.hypot(best["xy"][0] - xy[0], best["xy"][1] - xy[1]), 1)
        moved[p["id"]] = round(math.hypot(best["xy"][0] - xy[0], best["xy"][1] - xy[1]), 1)
    return moved


def _tight_by_type(out_lines) -> dict[str, int]:
    by: dict[str, int] = defaultdict(int)
    for ln in out_lines:
        for c in ln.get("tight_curves", []):
            by[c["type"]] += 1
    return dict(sorted(by.items()))


def transit_checks(out_lines, world) -> dict[str, Any]:
    km = defaultdict(float)
    for ln in out_lines:
        for t, seg in ln["segments"]:
            km[t] += seg.length / 1000.0
    subway = [p for p in world.get("pois", []) if p.get("kind") == "subway"]
    served = {st["ref"] for ln in out_lines for st in ln["stops"]}
    # lines form one network if the transfer graph is connected
    adj = defaultdict(set)
    for ln in out_lines:
        for st in ln["stops"]:
            for o in st["lines"]:
                adj[ln["id"]].add(o)
    seen, stack = set(), [out_lines[0]["id"]] if out_lines else []
    while stack:
        u = stack.pop()
        if u in seen:
            continue
        seen.add(u)
        stack.extend(adj[u] - seen)
    lms_served = set()
    for ln in out_lines:
        for st in ln["stops"]:
            for lm, gm in world["landmasses"].items():
                if gm.buffer(5.0).contains(Point(st["xy"])):
                    lms_served.add(lm)
    stops = [st for ln in out_lines for st in ln["stops"]]
    return {
        "lines": len(out_lines),
        "total_km": round(sum(ln["geom"].length for ln in out_lines) / 1000.0, 2),
        "km_by_type": {k: round(v, 2) for k, v in sorted(km.items())},
        "stops": len(stops),
        "subway_pois_total": len(subway),
        "subway_pois_served": sum(1 for p in subway if p["id"] in served),
        "straight_platforms": sum(1 for st in stops if st["straight_platform"]),
        "max_station_offset_m": max((st["offset_from_target_m"] for st in stops), default=0.0),
        "min_curve_radius_m": min((ln["min_curve_radius_m"] for ln in out_lines if ln["min_curve_radius_m"] is not None),
                                  default=None),
        "curves_under_40m": sum(ln["curves_under_40m"] for ln in out_lines),
        "curves_under_40m_by_type": _tight_by_type(out_lines),
        "max_deviation_from_street_m": max((ln["max_deviation_from_street_m"] for ln in out_lines), default=0.0),
        "network_linked": len(seen) == len(out_lines),
        "stops_on_land": sum(1 for st in stops if world["island"].buffer(1.0).contains(Point(st["xy"]))),
        "landmasses_served": sorted(lms_served),
        "above_ground_track_over_water_not_on_bridge_m": round(sum(
            seg.difference(world["island"]).length for ln in out_lines for t, seg in ln["segments"]
            if t in ("surface", "elevated")), 1),
    }


def export(transit: dict[str, Any]) -> dict[str, Any]:
    """JSON-ready plan for a later 3D track compile."""
    def rc(geom):
        return [[round(x, 1), round(y, 1)] for x, y in geom.coords]

    return {
        "units": "layout metres (same frame as zones / roads)",
        "platform_m": PLATFORM_M,
        "lines": [{
            "id": ln["id"], "name": ln["name"], "color": list(ln["color"]),
            "length_m": round(ln["geom"].length, 1),
            "centerline": rc(ln["geom"]),
            "segments": [{"type": t, "length_m": round(seg.length, 1), "coords": rc(seg)} for t, seg in ln["segments"]],
            "stops": [{k: (([round(v, 1) for v in st[k]]) if k == "xy" else st[k]) for k in
                       ("name", "ref", "xy", "straight_platform", "offset_from_target_m", "lines")} for st in ln["stops"]],
            "min_curve_radius_m": ln["min_curve_radius_m"],
        } for ln in transit["lines"]],
        "checks": transit["checks"],
    }


# ---------------------------------------------------------------------------
# drawing (used by world_atlas_render's Liberty maps)
# ---------------------------------------------------------------------------

CASING = (16, 17, 19)
TYPE_LABELS = [("elevated", "Elevated"), ("underground", "Underground"), ("surface", "Surface / light rail"),
               ("bridge", "On bridge"), ("tunnel", "Under river")]


def _dash(lines, on: float, off: float):
    out = []
    for ln in lines:
        L, t = ln.length, 0.0
        while t < L:
            seg = substring(ln, t, min(t + on, L))
            if seg.length > 0:
                out.append(seg)
            t += on + off
    return out


def paint_transit(cv, transit: dict[str, Any] | None) -> None:
    """Paint track onto a supersampled render Canvas (before finish)."""
    if not transit:
        return
    s = cv.ss

    def w(px):
        return max(1, int(round(px * s)))

    for ln in transit["lines"]:
        by = defaultdict(list)
        for t, seg in ln["segments"]:
            by[t].append(seg)
        col = tuple(ln["color"])
        under = _dash(by["underground"], 46.0, 26.0)
        river = _dash(by["tunnel"], 14.0, 14.0)
        m = cv.mask()
        cv.lines(m, by["elevated"] + by["bridge"], w(8.4))
        cv.lines(m, by["surface"], w(6.6))
        cv.lines(m, under + river, w(6.6))
        cv.paint(CASING, m, 0.92)
        if by["bridge"]:
            mb = cv.mask(); cv.lines(mb, by["bridge"], w(6.0)); cv.paint((246, 246, 244), mb)
        m = cv.mask()
        cv.lines(m, by["elevated"], w(5.2))
        cv.lines(m, by["bridge"], w(3.4))
        cv.lines(m, by["surface"], w(3.6))
        cv.lines(m, under, w(4.0))
        cv.lines(m, river, w(4.0))
        cv.paint(col, m)
        if by["surface"]:
            ties = _dash(by["surface"], 3.0, 9.0)
            mt = cv.mask(); cv.lines(mt, ties, w(1.2)); cv.paint((236, 238, 240), mt, 0.85)


def draw_stops(img, cv, transit: dict[str, Any] | None) -> list[tuple[float, float, float, float]]:
    """Stops on the finished image; returns their boxes so labels avoid them."""
    from PIL import ImageDraw

    if not transit:
        return []
    d = ImageDraw.Draw(img, "RGBA")
    boxes, seen = [], []
    for ln in transit["lines"]:
        for st in ln["stops"]:
            x, y = cv.fpx(*st["xy"])
            if any(math.hypot(x - a, y - b) < 4.0 for a, b in seen):
                continue
            seen.append((x, y))
            if len(st["lines"]) > 1:
                r = 9
                d.rounded_rectangle((x - r, y - r * 0.8, x + r, y + r * 0.8), radius=6, fill=(250, 250, 248, 255),
                                    outline=(14, 15, 17, 255), width=3)
            else:
                r = 7
                d.ellipse((x - r, y - r, x + r, y + r), fill=(250, 250, 248, 255), outline=tuple(ln["color"]) + (255,), width=3)
            boxes.append((x - r - 3, y - r - 3, x + r + 3, y + r + 3))
    return boxes


def draw_transit_legend(img, *, x: int, y: int, transit: dict[str, Any] | None, width: int = 330, font=None):
    from PIL import ImageDraw

    if not transit:
        return None
    d = ImageDraw.Draw(img, "RGBA")
    f_h, f_t = font(18, "Bold"), font(16, "SemiBold")
    rows = len(transit["lines"]) + len(TYPE_LABELS) + 1
    h = 50 + rows * 28 + 12
    rect = (x, y, x + width, y + h)
    d.rounded_rectangle(rect, radius=10, fill=(14, 17, 20, 224), outline=(92, 108, 120, 180), width=2)
    c = transit["checks"]
    d.text((x + 18, y + 14), f"TRANSIT (PLANNED)  {c['total_km']:.1f} km", font=f_h, fill=(235, 240, 244, 255))
    cy = y + 52
    for ln in transit["lines"]:
        col = tuple(ln["color"]) + (255,)
        d.line((x + 18, cy, x + 50, cy), fill=CASING + (255,), width=8)
        d.line((x + 18, cy, x + 50, cy), fill=col, width=4)
        d.text((x + 62, cy), ln["name"], font=f_t, fill=(224, 229, 234, 255), anchor="lm")
        cy += 28
    cy += 6
    grey = (200, 204, 210, 255)
    for t, lbl in TYPE_LABELS:
        if t in ("underground", "tunnel"):
            on, off = (9, 5) if t == "underground" else (3, 3)
            xx = x + 18
            while xx < x + 50:
                d.line((xx, cy, min(xx + on, x + 50), cy), fill=grey, width=4)
                xx += on + off
        elif t == "bridge":
            d.line((x + 18, cy, x + 50, cy), fill=(246, 246, 244, 255), width=7)
            d.line((x + 18, cy, x + 50, cy), fill=grey, width=3)
        else:
            d.line((x + 18, cy, x + 50, cy), fill=grey, width=5 if t == "elevated" else 3)
        d.text((x + 62, cy), lbl, font=f_t, fill=(210, 216, 222, 255), anchor="lm")
        cy += 28
    d.text((x + 18, cy + 2), f"{c['stops']} stops  ·  transfers = white bars", font=f_t, fill=(170, 176, 182, 255), anchor="lm")
    return rect
