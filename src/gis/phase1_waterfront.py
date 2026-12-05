"""Phase 1 waterfront design: what every stretch of coast IS, decided by rules over what is behind it.

Liberty-City-style waterfronts instead of one uniform ring road. The layout land is split into the MAINLAND (an
opening at PIER_OPEN_M) and the narrow fingers it removes - the real piers and jetties already in the outline. Every
25 m of mainland coast is classified from the real land use behind it (OpenStreetMap land-use / park / beach AREA,
NYC tax-lot land use where no polygon covers a cell, both taken in each piece's own real frame), the real ground
relief behind it, the open water in front of it and the waterfront POI kinds, then smoothed into runs:

    PORT       industrial / transport-utility land or a port POI (docks, marine terminals, industrial parks): quay
               wall at +2.5 m, 60 m concrete apron, -12 m berths, fence with gates, road behind
    ESPLANADE  homes, shops, offices, civic land (default): seawall at +2.0 m, 12 m stone-paver walk with a railing,
               8 m planted strip with trees, then the road
    BEACH      park / open space on low ground facing open water, or a real beach: sand from +0.3 m at 1:15,
               boardwalk at +3.0 m, shoaling water

Behind each band a flat road zone, then a 1:10 wooded slope up to the real ground (a grade the streets climbing
from the waterfront can follow; real ground below it is kept). The perimeter road runs on the inside of the
band (dropped where the land is too narrow for band + road), streets stop at the band edge, and nothing is built
between a pier and the water. Edge features for the structures phase: a railing along the esplanade seawall with
openings at every pier landing, a security fence on the inland side of every port apron with gates where streets
reach it, and the tree row of the planted strip. Piers are REAL (outline fingers + OpenStreetMap). No rule is
keyed to a place.
"""
from __future__ import annotations

import csv
import hashlib
import json
import pickle
import urllib.parse
from pathlib import Path
from typing import Any

import numpy as np

from src.gis import phase1_grid as G
from src.gis import phase1_terrain_sources as S

WF = S.CACHE / "waterfront"
PLUTO = Path(r"D:\nyc-map-build\raw_data\nyc\pluto_lots.csv")
LAYOUT = Path(r"D:\nyc-map-build\atlas\world_layout_liberty.json")

TYPES = ("esplanade", "port", "beach")
TYPE_ID = {t: i + 1 for i, t in enumerate(TYPES)}
SEG_M = 25.0
LU_CELL = 10                      # m, land-use share grid
LU_SMOOTH = 5                     # cells (+-50 m)
HINTERLAND_M = (30.0, 70.0, 120.0)
WORK_SHARE = 0.45
PARK_SHARE = 0.45
BEACH_MAX_RELIEF = 5.0
BEACH_MIN_FETCH = 200.0
PORT_POI_M = 250.0
RUN_MIN_M = 150.0
SMOOTH_SEGS = 4                   # +-4 segments (~225 m) majority
PIER_OPEN_M = 20.0                # land narrower than 2x this is a finger (pier / jetty), not mainland coast
FINGER_MIN_AREA = 300.0
FINGER_MIN_ELONG = 2.0

# edge profiles (heights m above the Z = 0 water plane, distances m from the edge)
QUAY_Z = {"esplanade": 2.0, "port": 2.5, "beach": 3.0}            # seawall / quay / boardwalk height
PAVED_M = 12.0                    # esplanade: stone-paver walk along the seawall ...
PLANT_M = 8.0                     # ... then a planted strip with a tree row, then the road
BAND_M = {"esplanade": PAVED_M + PLANT_M, "port": 60.0, "beach": 45.0}   # esplanade / working apron / sand + boardwalk
EDGE_WATER = {"esplanade": -4.0, "port": -12.0, "beach": -4.0}     # water at the edge (beach shoals from 0)
BANK_SLOPE = 0.10                 # higher ground behind the flat zone: a 1:10 wooded slope a road can climb
SURF_PAVERS, SURF_CONCRETE = 1, 2
RAILING_SET = 0.5                 # railing this far in from the seawall edge
PIER_LANDING_GAP = 2.0            # railing opening beyond each side of a pier root
FENCE_GATE_W = 10.0
GATE_MIN_RUN = 150.0              # a fenced port run this long gets at least one gate
FENCE_TOL_M = 8.0

# perimeter road behind the band
RING_HW = 9.0
RING_CLEAR = 2.0
ROAD_ZONE_M = 2 * RING_HW + RING_CLEAR + 4.0     # flat zone behind the band that carries the ring (+ sidewalk)
RING_MAX_SHIFT = 150.0
RING_MIN_RUN = 120.0
TRIM_CLASSES = ("arterial", "seam_arterial")      # streets stop at the band edge
TRIM_MIN_RUN = 15.0

# piers: real footprints (outline fingers + OpenStreetMap), moved with the piece their root touches
LINE_PIER_W = 6.0                 # deck width for a pier mapped as a line without a width tag
PIER_ROOT_M = 15.0                # a pier belongs to the piece whose real land is within this of it
PIER_GAP = 30.0                   # clearance kept from every OTHER piece's land after the layout shift
PIER_MIN_AREA = 150.0             # smaller: marina floats / boat slips (props, not structures)
PIER_MIN_LEN = 20.0
PIER_DECK_ABOVE_QUAY = 0.3
HELI_PIER = (45.0, 40.0)
HELI_REAL_M = 80.0                # a real pier this close already serves the heliport
# transplanted real piers: real footprints from the landmass's real waterfront, planted on matching map edges
TEMPLATE_MIN_AREA = 400.0
TEMPLATE_MIN_LEN = 30.0
TEMPLATE_MIN_ELONG = 1.5
TEMPLATE_LAND_M = 60.0            # a template must stand within this of mapped land (its root end is the nearer end)
LU_NEAR_M = 100.0                 # industrial / port / rail land this close -> port pool
TEMPLATE_SPACING_RANGE = (120.0, 600.0)
PIER_REACH = 0.30                 # a pier never reaches more than this share of the open water in front
SHELTERED_MAX = 399.0             # esplanade piers only on rivers / basins (open water ray < the 400 m cap)
PIER_SIDE_CLEAR = 8.0
PIER_EMBED_M = 2.0
BEACH_PIER_MIN_RUN = 250.0
HELI_COAST_M = 200.0


# ================================================================================================ land use
def _lu_pluto() -> dict[str, np.ndarray]:
    """NYC tax lots -> UTM points with a land-use class (1 urban, 2 work, 3 park; 0 = parking / vacant)."""
    dest = WF / "pluto_lu.npz"
    if dest.is_file():
        d = np.load(dest)
        return {k: d[k] for k in d.files}
    m = {1: 1, 2: 1, 3: 1, 4: 1, 5: 1, 8: 1, 6: 2, 7: 2, 9: 3, 10: 0, 11: 0}
    lon, lat, cl = [], [], []
    with open(PLUTO, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            try:
                lu = int(float(r["landuse"]))
                la, lo = float(r["latitude"]), float(r["longitude"])
            except (TypeError, ValueError):
                continue
            c = m.get(lu, 0)
            if c:
                lon.append(lo)
                lat.append(la)
                cl.append(c)
    x, y = S.ll_to_utm(np.array(lon), np.array(lat))
    out = {"x": x.astype(np.float64), "y": y.astype(np.float64), "c": np.array(cl, np.int8)}
    WF.mkdir(parents=True, exist_ok=True)
    np.savez(dest, **out)
    return out


def _lu_osm(bbox_ll, tag: str, log=print) -> list[tuple[Any, int]]:
    """OpenStreetMap land-use polygons (ways) in a WGS84 bbox -> [(UTM polygon, class)] (ODbL, classification only)."""
    from shapely.geometry import Polygon

    w, s, e, n = bbox_ll
    q = (f'[out:json][timeout:180];('
         f'way["landuse"~"^(industrial|port|railway|commercial|retail|residential)$"]({s},{w},{n},{e});'
         f'way["leisure"~"^(park|garden|recreation_ground|nature_reserve)$"]({s},{w},{n},{e});'
         f'way["natural"="beach"]({s},{w},{n},{e}););out geom;')
    raw = S._get(S.OVERPASS, WF / f"_osm_landuse_{tag}.json", data=urllib.parse.urlencode({"data": q}).encode("ascii"))
    doc = json.loads(raw.read_text(encoding="utf-8"))
    import shapely

    polys, cls = [], []
    for el in doc.get("elements", []):
        g = el.get("geometry") or []
        t = el.get("tags", {})
        if len(g) < 4:
            continue
        lu = t.get("landuse")
        cls.append(2 if lu in ("industrial", "port", "railway") else 1 if lu in ("commercial", "retail", "residential") else 3)
        polys.append(Polygon([(q["lon"], q["lat"]) for q in g]))
    if polys:
        polys = shapely.transform(np.array(polys, dtype=object),
                                  lambda xy: np.c_[S.ll_to_utm(xy[:, 0], xy[:, 1])])
        polys = shapely.make_valid(polys)
    out = [(g, c) for g, c in zip(polys, cls) if not g.is_empty]
    log(f"    osm land use {tag}: {len(out)} polygons")
    return out


def landuse_shares(pieces, log=print) -> np.ndarray:
    """(3, ny, nx) AREA shares of urban / work / park on a 10 m LAYOUT grid. Every piece is filled from its own real
    frame: OpenStreetMap land-use / park / beach polygons (queried once per landmass, translated by the piece offset
    and clipped to the piece), and - for NYC cells no polygon covers - tax-lot land use (one lot point ~ one cell)."""
    from shapely.affinity import translate
    from shapely import contains_xy
    from shapely.ops import unary_union

    h = hashlib.sha1()
    for p in pieces:
        h.update(p["geom"].wkb)
        h.update(np.asarray(p["off"], float).tobytes())
    cache = WF / f"lu_shares_{h.hexdigest()[:12]}.npy"
    if cache.is_file():
        return np.load(cache)
    ny, nx = -(-G.NY // LU_CELL), -(-G.NX // LU_CELL)
    area = np.zeros((3, ny, nx), np.float64)
    pts = np.zeros((3, ny, nx), np.float64)
    rs, cs = slice(0, ny), slice(0, nx)
    by_lm: dict[str, list] = {}
    for p in pieces:
        by_lm.setdefault(p["lm"], []).append(p)
    pl = _lu_pluto()
    for lm, ps in by_lm.items():
        reals = unary_union([translate(p["geom"], -p["off"][0], -p["off"][1]) for p in ps])
        b = reals.bounds
        lon, lat = S.utm_to_ll(np.array([b[0], b[2]]), np.array([b[1], b[3]]))
        bb = (float(lon.min()) - 0.002, float(lat.min()) - 0.002, float(lon.max()) + 0.002, float(lat.max()) + 0.002)
        polys = _lu_osm(bb, f"lm_{lm}", log=log)
        for p in ps:
            ox, oy = p["off"]
            for cls in (1, 2, 3):
                shp = [(translate(g, ox, oy), 1) for g, c in polys if c == cls]
                shp = [(g.intersection(p["geom"]), v) for g, v in shp if g.intersects(p["geom"])]
                if shp:
                    area[cls - 1] = np.maximum(area[cls - 1], G.rasterize(shp, rs, cs, step=LU_CELL, dtype=np.uint8))
            if lm in S.NYC_LANDMASSES:
                X, Y = pl["x"] + ox, pl["y"] + oy
                gb = p["geom"].bounds
                sel = (X >= gb[0]) & (X <= gb[2]) & (Y >= gb[1]) & (Y <= gb[3])
                X, Y, c = X[sel], Y[sel], pl["c"][sel]
                ins = contains_xy(p["geom"], X, Y)
                r = np.round((Y[ins] - G.Y0) / LU_CELL).astype(int)
                cc = np.round((X[ins] - G.X0) / LU_CELL).astype(int)
                ok = (r >= 0) & (r < ny) & (cc >= 0) & (cc < nx)
                np.add.at(pts, (c[ins][ok] - 1, r[ok], cc[ok]), 1.0)
    covered = area.sum(0) > 0
    area[1] = np.where(area[2] > 0, 0.0, area[1])          # a park inside an industrial polygon is a park
    area[0] = np.where((area[1] + area[2]) > 0, 0.0, area[0])
    cnt = np.where(covered[None], area, np.minimum(pts, 1.0))
    sm = np.stack([G.box_sum(cnt[i], LU_SMOOTH) for i in range(3)])
    tot = sm.sum(0)
    log(f"    land use cells: osm {int(covered.sum())}, lot-only {int(((~covered) & (pts.sum(0) > 0)).sum())}")
    out = np.where(tot > 0, sm / np.maximum(tot, 1e-9), 0.0).astype(np.float32)
    WF.mkdir(parents=True, exist_ok=True)
    np.save(cache, out)
    return out


def _share_at(sh, x, y):
    r = np.clip(np.round((np.asarray(y) - G.Y0) / LU_CELL).astype(int), 0, sh.shape[1] - 1)
    c = np.clip(np.round((np.asarray(x) - G.X0) / LU_CELL).astype(int), 0, sh.shape[2] - 1)
    return sh[:, r, c]


# ================================================================================================ land geometry
def land_geometry(pieces) -> dict[str, Any]:
    """Layout land, its MAINLAND (opening at PIER_OPEN_M) and the fingers the opening removes (existing piers /
    jetties: elongated, narrow, standing in water)."""
    from shapely.ops import unary_union

    land = unary_union([p["geom"] for p in pieces]).buffer(0)
    main = land.buffer(-PIER_OPEN_M, join_style="mitre").buffer(PIER_OPEN_M, join_style="mitre").intersection(land)
    rest = land.difference(main.buffer(0.5))
    fingers = []
    for g in getattr(rest, "geoms", [rest]):
        if g.is_empty or g.geom_type != "Polygon" or g.area < FINGER_MIN_AREA:
            continue
        mrr = g.minimum_rotated_rectangle
        c = np.asarray(mrr.exterior.coords)[:4]
        e = np.linalg.norm(np.diff(np.vstack([c, c[:1]]), axis=0), axis=1)[:4]
        L, W = float(e.max()), float(max(e.min(), 1e-6))
        if L / W < FINGER_MIN_ELONG or L < 2 * PIER_OPEN_M:
            continue
        k = int(np.argmax(e))
        ax = (c[(k + 1) % 4] - c[k]) / L
        fingers.append({"geom": g, "length": L, "width": W, "axis": ax})
    return {"land": land, "main": main, "fingers": fingers}


def coast_segments(main) -> tuple[list[dict[str, Any]], list[np.ndarray]]:
    """SEG_M segments along every mainland coast ring, with the unit tangent and the inward normal; + ring coords."""
    import shapely

    segs, rings = [], []
    rid = 0
    for poly in getattr(main, "geoms", [main]):
        if poly.geom_type != "Polygon":
            continue
        for ring in [poly.exterior, *poly.interiors]:
            L = ring.length
            if L < 4 * SEG_M:
                continue
            n = max(4, int(round(L / SEG_M)))
            s = np.linspace(0, L, n + 1)[:-1] + L / n / 2
            P = shapely.get_coordinates(shapely.line_interpolate_point(ring, s))
            A = shapely.get_coordinates(shapely.line_interpolate_point(ring, (s + 3.0) % L))
            B = shapely.get_coordinates(shapely.line_interpolate_point(ring, (s - 3.0) % L))
            t = A - B
            t /= np.maximum(np.linalg.norm(t, axis=1, keepdims=True), 1e-9)
            nv = np.c_[-t[:, 1], t[:, 0]]
            probe = P + 3.0 * nv
            inside = shapely.contains_xy(main, probe[:, 0], probe[:, 1])
            nv = np.where(inside[:, None], nv, -nv)                 # inward (toward land)
            for i in range(n):
                segs.append({"ring": rid, "i": i, "s": float(s[i]), "xy": P[i], "n": nv[i], "t": t[i],
                             "ring_len": float(L)})
            rings.append(np.asarray(ring.coords))
            rid += 1
    return segs, rings


def _open_water(land, P, nv, reach=400.0, step=4.0):
    """Clear water straight out from each point along the outward normal (m, capped at reach)."""
    import shapely

    d = np.full(len(P), reach)
    for k in np.arange(step, reach + 1, step):
        Q = P - nv * k
        hit = shapely.contains_xy(land, Q[:, 0], Q[:, 1]) & (d >= reach)
        d = np.where(hit, k - step, d)
    return d


def _runs(tt) -> list[tuple[int, int]]:
    """Maximal runs of equal value on a closed ring: (start, length) with start in [0, n)."""
    n = len(tt)
    ch = np.nonzero(tt != np.roll(tt, 1))[0]
    if len(ch) == 0:
        return [(0, n)]
    return [(int(a), int((ch[(i + 1) % len(ch)] - a) % n or n)) for i, a in enumerate(ch)]


def smooth_ring_types(tt, smooth=SMOOTH_SEGS, min_len=int(RUN_MIN_M / SEG_M)):
    """Majority over +-smooth segments, then absorb every run shorter than min_len into its longer neighbour."""
    tt = np.asarray(tt, np.int8).copy()
    n = len(tt)
    if n == 0:
        return tt
    votes = np.zeros((len(TYPES) + 1, n))
    for k in range(-smooth, smooth + 1):
        np.add.at(votes, (np.roll(tt, k), np.arange(n)), 1.0)
    votes[0] = -1
    tt = votes.argmax(0).astype(np.int8)
    for _ in range(4 * n):
        runs = _runs(tt)
        if len(runs) <= 1:
            break
        i = int(np.argmin([ln for _a, ln in runs]))
        a, ln = runs[i]
        if ln >= min_len:
            break
        la, ll = runs[i - 1]
        ra, rl = runs[(i + 1) % len(runs)]
        fill = tt[la] if ll >= rl else tt[ra]
        tt[(a + np.arange(ln)) % n] = fill
    return tt


# ================================================================================================ classification
def classify(geo, pieces, Zsrc, owner, B, pois, log=print) -> tuple[list[dict[str, Any]], list[np.ndarray]]:
    segs, rings = coast_segments(geo["main"])
    P = np.array([s_["xy"] for s_ in segs])
    nv = np.array([s_["n"] for s_ in segs])
    sh = landuse_shares(pieces, log=log)
    acc = np.zeros((3, len(segs)))
    for dd in HINTERLAND_M:
        Q = P + nv * dd
        acc += _share_at(sh, Q[:, 0], Q[:, 1])
    urban, work, park = acc / len(HINTERLAND_M)

    def z_at(Q):
        r = np.clip(np.round(Q[:, 1] - G.Y0).astype(int), 0, G.NY - 1)
        c = np.clip(np.round(Q[:, 0] - G.X0).astype(int), 0, G.NX - 1)
        return np.where(owner[r, c] > 0, np.asarray(Zsrc[r, c], float), np.nan)

    z_edge = np.nan_to_num(z_at(P + nv * 4.0), nan=0.0)
    zz = np.stack([z_at(P + nv * d) for d in (20.0, 40.0, 60.0)])
    relief = np.where(np.isfinite(zz).any(0), np.nanmax(np.where(np.isfinite(zz), zz, -1e9), axis=0) - z_edge, 0.0)
    rb = np.clip(np.round(P[:, 1] + nv[:, 1] * 2 - G.Y0).astype(int), 0, G.NY - 1)
    cb = np.clip(np.round(P[:, 0] + nv[:, 0] * 2 - G.X0).astype(int), 0, G.NX - 1)
    real_beach = np.asarray(B[rb, cb], float) > 0.5
    fetch = _open_water(geo["land"], P, nv)
    port_xy = np.array([q["layout_xy_m"] for q in pois if q.get("kind") == "industrial"], float).reshape(-1, 2)
    near_port = np.zeros(len(segs), bool)
    if len(port_xy):
        near_port = np.hypot(P[:, None, 0] - port_xy[None, :, 0], P[:, None, 1] - port_xy[None, :, 1]).min(1) < PORT_POI_M
    t = np.full(len(segs), TYPE_ID["esplanade"], np.int8)
    t[(work >= WORK_SHARE) | near_port] = TYPE_ID["port"]
    beach = (real_beach | ((park >= PARK_SHARE) & (relief < BEACH_MAX_RELIEF))) & (fetch >= BEACH_MIN_FETCH) & ~near_port
    t[beach] = TYPE_ID["beach"]
    raw = t.copy()
    ring_of = np.array([s_["ring"] for s_ in segs])
    for r in np.unique(ring_of):
        idx = np.nonzero(ring_of == r)[0]
        t[idx] = smooth_ring_types(t[idx])
    for i, s_ in enumerate(segs):
        s_.update({"type": TYPES[t[i] - 1], "raw_type": TYPES[raw[i] - 1], "urban": round(float(urban[i]), 3),
                   "work": round(float(work[i]), 3), "park": round(float(park[i]), 3),
                   "relief_m": round(float(relief[i]), 2), "open_water_m": float(fetch[i]),
                   "real_beach": bool(real_beach[i])})
    return segs, rings


def type_runs(segs) -> list[dict[str, Any]]:
    rings = np.array([s_["ring"] for s_ in segs])
    out = []
    for r in np.unique(rings):
        idx = np.nonzero(rings == r)[0]
        tt = np.array([TYPE_ID[segs[i]["type"]] for i in idx])
        for a, ln in _runs(tt):
            out.append({"ring": int(r), "type": TYPES[tt[a] - 1], "seg_idx": [int(idx[(a + k) % len(idx)]) for k in range(ln)],
                        "length_m": ln * SEG_M, "closed": ln == len(idx)})
    return out


# ================================================================================================ piers
def _rect(root, axis, length, width, back=2.0):
    from shapely.geometry import Polygon

    a = np.asarray(axis, float)
    s = np.array([-a[1], a[0]]) * width / 2
    p0, p1 = np.asarray(root) - a * back, np.asarray(root) + a * length
    return Polygon([p0 - s, p1 - s, p1 + s, p0 + s])


def _osm_piers(bbox_ll, tag: str, log=print) -> list[tuple[Any, str]]:
    """OpenStreetMap piers / breakwaters / groynes in a WGS84 bbox -> [(UTM polygon, kind)]. Closed ways and
    multipolygon relations are areas; open ways are decks of their `width` tag (default LINE_PIER_W)."""
    import shapely
    from shapely.geometry import LineString, Polygon
    from shapely.ops import polygonize, unary_union

    w, s, e, n = bbox_ll
    q = (f'[out:json][timeout:180];(way["man_made"~"^(pier|breakwater|groyne|jetty)$"]({s},{w},{n},{e});'
         f'relation["man_made"~"^(pier|breakwater|groyne)$"]({s},{w},{n},{e}););out geom;')
    raw = S._get(S.OVERPASS, WF / f"_osm_piers_{tag}.json", data=urllib.parse.urlencode({"data": q}).encode("ascii"))
    doc = json.loads(raw.read_text(encoding="utf-8"))

    def utm(coords):
        a = np.asarray(coords, float)
        x, y = S.ll_to_utm(a[:, 0], a[:, 1])
        return np.c_[x, y]

    out = []
    for el in doc.get("elements", []):
        t = el.get("tags", {})
        kind = "breakwater" if t.get("man_made") in ("breakwater", "groyne") else "pier"
        try:
            if el["type"] == "relation":
                rings = [LineString(utm([(p["lon"], p["lat"]) for p in m["geometry"]]))
                         for m in el.get("members", []) if m.get("role", "outer") == "outer" and len(m.get("geometry") or []) >= 2]
                g = unary_union(list(polygonize(unary_union(rings)))) if rings else None
            else:
                pts = el.get("geometry") or []
                if len(pts) < 2:
                    continue
                xy = utm([(p["lon"], p["lat"]) for p in pts])
                closed = len(xy) >= 4 and np.allclose(xy[0], xy[-1])
                if closed:
                    g = shapely.make_valid(Polygon(xy))
                else:
                    try:
                        wd = float(str(t.get("width", "")).split()[0])
                    except (ValueError, IndexError):
                        wd = LINE_PIER_W
                    g = LineString(xy).buffer(max(2.0, wd) / 2, cap_style="flat")
        except Exception:  # noqa: BLE001 - malformed OSM geometry: skip the element
            continue
        if g is not None and not g.is_empty and g.area > 0:
            out.append((g, kind))
    log(f"    osm piers {tag}: {len(out)}")
    return out


def pier_templates(pieces, log=print) -> dict[str, list[dict[str, Any]]]:
    """Real pier footprints of every landmass's REAL waterfront as templates in a local frame (u from the root end
    along the long axis, v across), pooled by the land use behind them: 'port' (industrial / port / rail land
    within LU_NEAR_M) or 'public'. Each pool also carries its real spacing (median nearest-neighbour distance)."""
    from shapely import STRtree
    from shapely.affinity import rotate, translate
    from shapely.ops import unary_union

    pools: dict[str, list[dict[str, Any]]] = {"port": [], "public": []}
    cents: dict[str, list] = {"port": [], "public": []}
    by_lm: dict[str, list] = {}
    for p in pieces:
        by_lm.setdefault(p["lm"], []).append(p)
    for lm, ps in by_lm.items():
        reals = unary_union([translate(p["geom"], -p["off"][0], -p["off"][1]) for p in ps])
        b = reals.bounds
        lon, lat = S.utm_to_ll(np.array([b[0], b[2]]), np.array([b[1], b[3]]))
        bb = (float(lon.min()) - 0.003, float(lat.min()) - 0.003, float(lon.max()) + 0.003, float(lat.max()) + 0.003)
        lu = _lu_osm(bb, f"lm_{lm}", log=lambda m: None)
        if not lu:
            continue
        work = [g for g, c in lu if c == 2]
        work_tree = STRtree(work) if work else None
        land_tree = STRtree([g for g, _c in lu])
        lu_geoms = [g for g, _c in lu]
        for k, (g, kind) in enumerate(_osm_piers(bb, f"lm_{lm}", log=lambda m: None)):
            if kind != "pier" or g.geom_type != "Polygon" or g.area < TEMPLATE_MIN_AREA:
                continue
            mrr = g.minimum_rotated_rectangle
            c = np.asarray(mrr.exterior.coords)[:4]
            e = np.linalg.norm(np.diff(np.vstack([c, c[:1]]), axis=0), axis=1)[:4]
            i = int(np.argmax(e))
            L, W = float(e[i]), float(e[(i + 1) % 4])
            if L < TEMPLATE_MIN_LEN or L / max(W, 1e-6) < TEMPLATE_MIN_ELONG:
                continue
            ax = (c[(i + 1) % 4] - c[i]) / L
            ends = [(c[i] + c[(i + 3) % 4]) / 2, (c[(i + 1) % 4] + c[(i + 2) % 4]) / 2]
            near = land_tree.query(g.buffer(TEMPLATE_LAND_M), predicate="intersects")
            if not len(near):
                continue
            nland = unary_union([lu_geoms[int(j)] for j in near])
            from shapely.geometry import Point
            d0, d1 = (nland.distance(Point(ends[0])), nland.distance(Point(ends[1])))
            root = ends[0] if d0 <= d1 else ends[1]
            if d0 > d1:
                ax = -ax
            loc = rotate(translate(g, -root[0], -root[1]), -np.degrees(np.arctan2(ax[1], ax[0])), origin=(0, 0))
            pool = "port" if work_tree is not None and \
                len(work_tree.query(g.buffer(LU_NEAR_M), predicate="intersects")) else "public"
            pools[pool].append({"lm": lm, "osm_k": k, "geom": loc, "length_m": L, "width_m": W, "area_m2": float(g.area)})
            cents[pool].append(np.asarray(g.centroid.coords[0]))
    for pool, cs in cents.items():
        if len(cs) >= 2:
            C = np.asarray(cs)
            D = np.hypot(C[:, None, 0] - C[None, :, 0], C[:, None, 1] - C[None, :, 1])
            np.fill_diagonal(D, np.inf)
            sp = float(np.median(D.min(1)))
        else:
            sp = TEMPLATE_SPACING_RANGE[1]
        spacing = float(np.clip(sp, *TEMPLATE_SPACING_RANGE))
        for t in pools[pool]:
            t["pool_spacing_m"] = spacing
    log(f"  pier templates: port {len(pools['port'])}, public {len(pools['public'])}; real spacing "
        f"{ {k: (v[0]['pool_spacing_m'] if v else None) for k, v in pools.items()} }")
    return pools


def transplant_piers(segs, runs, land, piers, pools, bridges, log=print) -> int:
    """Plant real pier templates along the runs of their type at the pool's real spacing: port runs take the port
    pool, sheltered esplanade runs and long beach runs the public pool. At each station the LARGEST template that
    reaches at most PIER_REACH of the open water in front and clears land, bridges and other piers is placed, its
    root PIER_EMBED_M into the quay."""
    from shapely import STRtree
    from shapely.affinity import rotate, translate
    from shapely.ops import unary_union

    blocked = unary_union([b.buffer(PIER_GAP) for b in bridges]) if bridges else None
    placed = 0
    geoms = [p["geom"] for p in piers]
    used: dict[tuple[str, int], int] = {}

    def fits(i, t):
        s_ = segs[i]
        if t["length_m"] > PIER_REACH * s_["open_water_m"]:
            return None
        ax = -np.asarray(s_["n"])
        g = rotate(t["geom"], np.degrees(np.arctan2(ax[1], ax[0])), origin=(0, 0))
        g = translate(g, s_["xy"][0] - ax[0] * PIER_EMBED_M, s_["xy"][1] - ax[1] * PIER_EMBED_M)
        root_zone = g.intersection(land.buffer(0.0)).buffer(PIER_SIDE_CLEAR)
        wet = g.buffer(PIER_SIDE_CLEAR).difference(root_zone.buffer(PIER_SIDE_CLEAR))
        if wet.intersects(land):
            return None
        if blocked is not None and g.intersects(blocked):
            return None
        if geoms and STRtree(geoms).query(g.buffer(PIER_GAP), predicate="intersects").size:
            return None
        return g

    def place(i, pool_name, kind):
        nonlocal placed
        pool = sorted(pools[pool_name], key=lambda t: (-t["area_m2"], used.get((t["lm"], t["osm_k"]), 0)))
        for t in pool:
            g = fits(i, t)
            if g is None:
                continue
            used[(t["lm"], t["osm_k"])] = used.get((t["lm"], t["osm_k"]), 0) + 1
            ty = segs[i]["type"]
            piers.append({"kind": kind, "source": "osm_transplant", "type": ty, "geom": g,
                          "template": f'{t["lm"]}#{t["osm_k"]}', "length_m": round(t["length_m"], 1),
                          "width_m": round(t["width_m"], 1), "deck_z": QUAY_Z[ty] + PIER_DECK_ABOVE_QUAY})
            geoms.append(g)
            placed += 1
            return True
        return False

    for run in sorted(runs, key=lambda r: -r["length_m"]):
        idx, n = run["seg_idx"], len(run["seg_idx"])
        if run["type"] == "beach":
            if run["length_m"] >= BEACH_PIER_MIN_RUN and pools["public"]:
                for k in sorted(range(n), key=lambda k: abs(k - n / 2))[: max(1, n // 3)]:
                    if place(idx[k], "public", "beach_pier"):
                        break
            continue
        pool_name = "port" if run["type"] == "port" else "public"
        if not pools[pool_name]:
            continue
        if run["type"] == "esplanade":
            ok_seg = [segs[i]["open_water_m"] <= SHELTERED_MAX for i in idx]
        else:
            ok_seg = [True] * n
        step = max(1, int(round(pools[pool_name][0]["pool_spacing_m"] / SEG_M)))
        k = 0 if run["closed"] else step // 2
        while k < n:
            done = False
            for dk in (0, 1, -1, 2, -2):
                kk = k + dk
                if 0 <= kk < n and ok_seg[kk] and place(idx[kk], pool_name, f"{run['type']}_pier"):
                    done = True
                    break
            k += step if done else 1
    log(f"  transplanted real piers: {placed}")
    return placed


def plan_piers(geo, pieces, segs, runs, pois, bridges, log=print) -> list[dict[str, Any]]:
    """REAL piers. (1) Fingers already in the land outline. (2) OpenStreetMap piers / breakwaters of every landmass,
    each moved with the piece whose real land its root touches, clipped PIER_GAP clear of every other piece's land
    (layout channels can be narrower than the real ones) and kept only while still attached to its own piece and
    reaching open water. (3) A heliport pad where a helipad POI stands on the coast and no real pier is near."""
    from shapely import STRtree
    from shapely.affinity import translate
    from shapely.ops import unary_union

    land = geo["land"]
    P = np.array([s_["xy"] for s_ in segs])
    piers: list[dict[str, Any]] = []

    def seg_type(xy):
        return segs[int(np.argmin(np.hypot(P[:, 0] - xy[0], P[:, 1] - xy[1])))]["type"]

    for f in geo["fingers"]:
        c = np.asarray(f["geom"].centroid.coords[0])
        ty = seg_type(c)
        piers.append({"kind": "finger", "source": "outline", "type": ty, "geom": f["geom"],
                      "length_m": round(f["length"], 1), "width_m": round(f["width"], 1),
                      "deck_z": QUAY_Z[ty] + PIER_DECK_ABOVE_QUAY})
    by_lm: dict[str, list[int]] = {}
    for k, p in enumerate(pieces):
        by_lm.setdefault(p["lm"], []).append(k)
    piece_tree = STRtree([p["geom"] for p in pieces])
    finger_geoms = [f["geom"] for f in geo["fingers"]]
    nst = {"osm": 0, "kept": 0, "no_piece": 0, "on_land": 0, "small": 0, "detached": 0, "dup": 0}
    for lm, ks in by_lm.items():
        reals = {k: translate(pieces[k]["geom"], -pieces[k]["off"][0], -pieces[k]["off"][1]) for k in ks}
        b = unary_union(list(reals.values())).bounds
        lon, lat = S.utm_to_ll(np.array([b[0], b[2]]), np.array([b[1], b[3]]))
        bb = (float(lon.min()) - 0.003, float(lat.min()) - 0.003, float(lon.max()) + 0.003, float(lat.max()) + 0.003)
        rtree = STRtree([reals[k] for k in ks])
        for g, kind in _osm_piers(bb, f"lm_{lm}", log=log):
            nst["osm"] += 1
            near = [ks[int(i)] for i in rtree.query(g.buffer(PIER_ROOT_M), predicate="intersects")]
            if not near:
                nst["no_piece"] += 1
                continue
            k = max(near, key=lambda kk: reals[kk].intersection(g.buffer(PIER_ROOT_M)).area)
            ox, oy = pieces[k]["off"]
            gl = translate(g, ox, oy)
            own = pieces[k]["geom"]
            others = [pieces[int(i)]["geom"] for i in piece_tree.query(gl.buffer(PIER_GAP), predicate="intersects")
                      if int(i) != k]
            if others:
                gl = gl.difference(unary_union(others).buffer(PIER_GAP))
            wet = gl.difference(land)
            if wet.is_empty or wet.area < PIER_MIN_AREA:
                nst["on_land" if not gl.is_empty else "detached"] += 1
                continue
            parts = [q for q in getattr(gl, "geoms", [gl]) if q.distance(own) <= 1.0]
            if not parts:
                nst["detached"] += 1
                continue
            gl = unary_union(parts)
            mrr = gl.minimum_rotated_rectangle
            c = np.asarray(mrr.exterior.coords)[:4]
            ed = np.linalg.norm(np.diff(np.vstack([c, c[:1]]), axis=0), axis=1)[:4]
            if gl.area < PIER_MIN_AREA or ed.max() < PIER_MIN_LEN:
                nst["small"] += 1
                continue
            if any(gl.intersection(fg).area > 0.5 * min(gl.area, fg.area) for fg in finger_geoms if gl.intersects(fg)):
                nst["dup"] += 1
                continue
            ty = seg_type(np.asarray(gl.centroid.coords[0]))
            piers.append({"kind": kind, "source": "osm", "type": ty, "geom": gl, "piece": k,
                          "length_m": round(float(ed.max()), 1), "width_m": round(float(ed.min()), 1),
                          "deck_z": QUAY_Z[ty] + PIER_DECK_ABOVE_QUAY})
            nst["kept"] += 1
    tree = STRtree([p["geom"] for p in piers])
    for q in pois:
        if q.get("kind") != "helipad":
            continue
        xy = np.asarray(q["layout_xy_m"], float)
        dd = np.hypot(P[:, 0] - xy[0], P[:, 1] - xy[1])
        i = int(np.argmin(dd))
        if dd[i] > HELI_COAST_M:
            continue
        s_ = segs[i]
        ax = -np.asarray(s_["n"])
        rect = _rect(s_["xy"], ax, HELI_PIER[0], HELI_PIER[1])
        if tree.query(rect.buffer(HELI_REAL_M), predicate="intersects").size or rect.difference(land).area < 0.5 * rect.area:
            continue
        piers.append({"kind": "heli_pad", "source": "poi", "type": s_["type"], "geom": rect,
                      "length_m": HELI_PIER[0], "width_m": HELI_PIER[1], "deck_z": QUAY_Z[s_["type"]] + PIER_DECK_ABOVE_QUAY})
    transplant_piers(segs, runs, land, piers, pier_templates(pieces, log=log), bridges, log=log)
    nk: dict[str, int] = {}
    for p in piers:
        nk[f'{p["source"]}:{p["kind"]}'] = nk.get(f'{p["source"]}:{p["kind"]}', 0) + 1
    log(f"  waterfront piers: {nk}; osm filter {nst}")
    return piers


# ================================================================================================ plan + cache
def _plan_key(pieces, Zsrc, B) -> str:
    h = hashlib.sha1(Path(__file__).read_bytes())
    for p in pieces:
        h.update(p["geom"].wkb)
        h.update(np.asarray(p["off"], float).tobytes())
    h.update(np.ascontiguousarray(np.asarray(Zsrc[::16, ::16], np.float32)).tobytes())
    h.update(np.ascontiguousarray(np.asarray(B[::16, ::16], np.float32)).tobytes())
    h.update(str(PLUTO.stat().st_mtime if PLUTO.is_file() else 0).encode())
    return h.hexdigest()[:16]


def waterfront_plan(world, Zsrc, owner, B, log=print) -> dict[str, Any]:
    """Edge segments + type runs + piers for the layout (cached on the inputs and this module's source)."""
    pieces = world["pieces"]
    key = _plan_key(pieces, Zsrc, B)
    dest = WF / f"plan_{key}.pkl"
    if dest.is_file():
        with open(dest, "rb") as f:
            plan = pickle.load(f)
        log(f"  waterfront plan (cached): km {plan['km']}")
        return plan
    pois = json.loads(LAYOUT.read_text(encoding="utf-8")).get("pois", []) if LAYOUT.is_file() else []
    geo = land_geometry(pieces)
    segs, rings = classify(geo, pieces, Zsrc, owner, B, pois, log=log)
    runs = type_runs(segs)
    piers = plan_piers(geo, pieces, segs, runs, pois, list(world["roads"].get("bridge", [])), log=log)
    km = {t: round(sum(SEG_M for s_ in segs if s_["type"] == t) / 1000, 2) for t in TYPES}
    plan = {"key": key, "segments": segs, "rings": rings, "runs": runs, "piers": piers, "fingers": geo["fingers"],
            "main": geo["main"], "km": km}
    log(f"  waterfront plan: {len(segs)} segments, {len(runs)} runs, km {km}, piers {len(piers)}")
    WF.mkdir(parents=True, exist_ok=True)
    with open(dest, "wb") as f:
        pickle.dump(plan, f)
    return plan


# ================================================================================================ grid fields
def edge_fields(plan, owner, d_in, spread) -> dict[str, np.ndarray]:
    """Per-node waterfront fields from the typed segments: port / beach weights (40 m fine, 400 m coarse spread),
    quay height, band and flat-zone widths, ring setback."""
    segs = plan["segments"]
    P = np.array([s_["xy"] for s_ in segs])
    r = np.clip(np.round(P[:, 1] - G.Y0).astype(int), 0, G.NY - 1)
    c = np.clip(np.round(P[:, 0] - G.X0).astype(int), 0, G.NX - 1)
    pts = np.zeros(owner.shape, bool)
    pts[r, c] = True
    out = {}
    for t in ("port", "beach"):
        v = np.zeros(owner.shape, np.float32)
        v[r, c] = np.array([s_["type"] == t for s_ in segs], np.float32)
        out["w_" + t] = np.clip(spread(v, pts), 0.0, 1.0).astype(np.float32)
        del v
    wpo, wbe = out["w_port"], out["w_beach"]
    wpr = np.clip(1.0 - wpo - wbe, 0.0, 1.0)

    def blend(tab):
        return (wpr * tab["esplanade"] + wpo * tab["port"] + wbe * tab["beach"]).astype(np.float32)

    fing = [(p["geom"], 1) for p in plan["piers"] if p["source"] == "outline"]
    land = owner > 0
    deck = (G.rasterize(fing, slice(0, G.NY), slice(0, G.NX), dtype=np.uint8) > 0) & land if fing \
        else np.zeros(owner.shape, bool)
    out["hq"] = blend(QUAY_Z)          # outline piers stay at quay height in the terrain (the +0.3 m deck_z is for
                                       # the structures phase: a lift here leaves a step at every pier root)
    out["deck"] = deck
    out["band"] = blend(BAND_M)
    # surface: 1 stone pavers (esplanade walk), 2 concrete (port apron, pier decks in the outline)
    surf = np.zeros(owner.shape, np.uint8)
    surf[land & (wpr > 0.5) & (d_in <= PAVED_M)] = SURF_PAVERS
    surf[land & (((wpo > 0.5) & (d_in <= out["band"])) | deck)] = SURF_CONCRETE
    out["surface"] = surf
    out["flat"] = (out["band"] + ROAD_ZONE_M).astype(np.float32)
    out["edge_water"] = blend(EDGE_WATER)
    out["setback"] = (out["band"] + RING_CLEAR + RING_HW).astype(np.float32)
    return out


# ================================================================================================ roads
def _bilin(A, x, y):
    fx, fy = np.asarray(x) - G.X0, np.asarray(y) - G.Y0
    c0 = np.clip(np.floor(fx).astype(int), 0, A.shape[1] - 2)
    r0 = np.clip(np.floor(fy).astype(int), 0, A.shape[0] - 2)
    tx, ty = np.clip(fx - c0, 0, 1), np.clip(fy - r0, 0, 1)
    a = lambda rr, cc: np.asarray(A[rr, cc], np.float64)  # noqa: E731
    return (a(r0, c0) * (1 - tx) * (1 - ty) + a(r0, c0 + 1) * tx * (1 - ty) + a(r0 + 1, c0) * (1 - tx) * ty
            + a(r0 + 1, c0 + 1) * tx * ty)


def _densify(g, step):
    import shapely

    L = g.length
    n = max(2, int(np.ceil(L / step)) + 1)
    return shapely.get_coordinates(shapely.line_interpolate_point(g, np.linspace(0, L, n)))


def _split_runs(P, keep, min_len):
    from shapely.geometry import LineString

    out = []
    k = np.concatenate([[False], keep, [False]]).astype(np.int8)
    st = np.nonzero(np.diff(k) == 1)[0]
    en = np.nonzero(np.diff(k) == -1)[0]
    for a, b in zip(st, en):
        Q = P[a:b]
        if len(Q) >= 2:
            ls = LineString(Q)
            if ls.length >= min_len:
                out.append(ls.simplify(0.3))
    return out


def reroute_roads(lines, d_in, setback, band, owner, log=print):
    """Perimeter ring moved inland up the distance field to the waterfront setback (band + clearance + half
    width); vertices that cannot reach it within RING_MAX_SHIFT (land too narrow) are dropped, splitting the ring.
    Streets of TRIM_CLASSES stop at the band edge. Other classes are untouched."""
    out = []
    st = {"ring_in_m": 0.0, "ring_out_m": 0.0, "ring_dropped_m": 0.0, "ring_shift_p50_m": 0.0, "ring_shift_p90_m": 0.0,
          "trimmed_m": 0.0}
    shifts = []
    land_f = (owner > 0).astype(np.float32)
    for cls, g in lines:
        if cls == "coastal_ring":
            P = _densify(g, 5.0)
            P0 = P.copy()
            st["ring_in_m"] += g.length
            for _ in range(40):
                d = _bilin(d_in, P[:, 0], P[:, 1])
                sb = _bilin(setback, P[:, 0], P[:, 1])
                need = sb - d
                mv = need > 0.25
                if not mv.any():
                    break
                gx = _bilin(d_in, P[:, 0] + 1.5, P[:, 1]) - _bilin(d_in, P[:, 0] - 1.5, P[:, 1])
                gy = _bilin(d_in, P[:, 0], P[:, 1] + 1.5) - _bilin(d_in, P[:, 0], P[:, 1] - 1.5)
                gn = np.hypot(gx, gy)
                ok = mv & (gn > 0.5)
                stp = np.clip(need, 0, 10.0)[:, None] * np.c_[gx, gy] / np.maximum(gn, 1e-9)[:, None]
                P[ok] += stp[ok]
                # keep the line smooth: +-15 m moving average on moved stretches
                if len(P) > 7:
                    K = 3
                    pad = np.vstack([np.repeat(P[:1], K, 0), P, np.repeat(P[-1:], K, 0)])
                    cs = np.cumsum(np.vstack([np.zeros((1, 2)), pad]), axis=0)
                    Ps = (cs[2 * K + 1:] - cs[:-2 * K - 1]) / (2 * K + 1)
                    moved = np.hypot(*(P - P0).T) > 0.5
                    P = np.where(moved[:, None], Ps, P)
            d = _bilin(d_in, P[:, 0], P[:, 1])
            sb = _bilin(setback, P[:, 0], P[:, 1])
            on = _bilin(land_f, P[:, 0], P[:, 1]) > 0.99
            sh = np.hypot(*(P - P0).T)
            keep = (d >= sb - 3.0) & (sh <= RING_MAX_SHIFT) & on
            parts = _split_runs(P, keep, RING_MIN_RUN)
            shifts.extend(sh[keep].tolist())
            for ls in parts:
                out.append((cls, ls))
                st["ring_out_m"] += ls.length
        elif cls in TRIM_CLASSES:
            P = _densify(g, 2.0)
            d = _bilin(d_in, P[:, 0], P[:, 1])
            bw = _bilin(band, P[:, 0], P[:, 1])
            keep = d >= bw - 1.0
            if keep.all():
                out.append((cls, g))
                continue
            parts = _split_runs(P, keep, TRIM_MIN_RUN)
            st["trimmed_m"] += g.length - sum(p.length for p in parts)
            out.extend((cls, p) for p in parts)
        else:
            out.append((cls, g))
    st["ring_dropped_m"] = st["ring_in_m"] - st["ring_out_m"]
    if shifts:
        st["ring_shift_p50_m"] = float(np.percentile(shifts, 50))
        st["ring_shift_p90_m"] = float(np.percentile(shifts, 90))
    st = {k: round(v, 1) for k, v in st.items()}
    log(f"  waterfront roads: {st}")
    return out, st


# ================================================================================================ edge features
def _run_line(plan, run):
    """The mainland coast line under a run (a substring of its ring; wraps across the ring start)."""
    from shapely.geometry import LineString
    from shapely.ops import linemerge, substring

    ring = LineString(plan["rings"][run["ring"]])
    if run["closed"]:
        return ring
    L = ring.length
    s0 = (plan["segments"][run["seg_idx"][0]]["s"] - SEG_M / 2) % L
    s1 = (plan["segments"][run["seg_idx"][-1]]["s"] + SEG_M / 2) % L
    parts = [substring(ring, s0, s1)] if s1 > s0 else [substring(ring, s0, L), substring(ring, 0, s1)]
    parts = [g for g in parts if g.geom_type == "LineString" and g.length > 0]
    return linemerge(parts) if len(parts) > 1 else (parts[0] if parts else LineString())


def edge_features(plan, roads_before, roads_after, log=print) -> dict[str, Any]:
    """Structures-phase edge features (layout metres):
      railings  along every esplanade seawall, open for PIER_LANDING_GAP beyond each side of every pier root
      fences    on the inland edge of every port apron, with gates where a street or the ring reached it (at
                least one per GATE_MIN_RUN of fence, at the point nearest a road)
      trees     one row in the middle of the esplanade planted strip, every TREE_STEP, clear of piers and roads."""
    import shapely
    from shapely import STRtree
    from shapely.geometry import LineString, Point
    from shapely.ops import unary_union

    segs, main = plan["segments"], plan["main"]
    piers = [p["geom"] for p in plan["piers"]]
    landing = unary_union([g.buffer(PIER_LANDING_GAP) for g in piers]) if piers else None
    streets = [g for c, g in roads_before if c in TRIM_CLASSES or c == "coastal_ring"]
    st_tree = STRtree(streets) if streets else None
    after = [g for _c, g in roads_after]
    after_u = unary_union(after) if after else None
    railings, fences, gates, trees = [], [], [], []
    for run in plan["runs"]:
        idx = run["seg_idx"]
        if run["type"] == "esplanade":
            ln = _run_line(plan, run)
            if landing is not None:
                ln = ln.difference(landing)
            railings += [g for g in getattr(ln, "geoms", [ln]) if g.geom_type == "LineString" and g.length >= 5.0]
            for i in idx:
                s_ = segs[i]
                for off in (-SEG_M / 3, 0.0, SEG_M / 3):
                    xy = np.asarray(s_["xy"]) + np.asarray(s_["t"]) * off + np.asarray(s_["n"]) * (PAVED_M + PLANT_M / 2)
                    pt = Point(xy)
                    if not main.contains(pt):
                        continue
                    if landing is not None and landing.distance(pt) < PAVED_M + PLANT_M + 10.0:
                        # the planted strip opens in line with every pier landing (a walk from the street)
                        q = np.asarray(shapely.ops.nearest_points(landing, pt)[0].coords[0])
                        if abs(float(np.dot(xy - q, np.asarray(s_["t"])))) < 3.0:
                            continue
                    if after_u is not None and after_u.distance(pt) < 5.0:
                        continue
                    trees.append([round(float(xy[0]), 2), round(float(xy[1]), 2)])
        elif run["type"] == "port":
            pts = np.array([np.asarray(segs[i]["xy"]) + np.asarray(segs[i]["n"]) * BAND_M["port"] for i in idx])
            if run["closed"]:
                pts = np.vstack([pts, pts[:1]])
            # the fence follows the apron's inland edge only where the land really is an apron deep: across
            # narrow land between slips the offset would cross to the far shore
            ok = shapely.distance(shapely.points(pts), main.boundary) >= BAND_M["port"] - FENCE_TOL_M
            ok &= shapely.contains_xy(main, pts[:, 0], pts[:, 1])
            fl = []
            k = np.concatenate([[False], ok, [False]]).astype(np.int8)
            for a0, b0 in zip(np.nonzero(np.diff(k) == 1)[0], np.nonzero(np.diff(k) == -1)[0]):
                if b0 - a0 >= 2:
                    g = LineString(pts[a0:b0]).simplify(2.0)
                    if g.length >= 10.0:
                        fl.append(g)
            for f in fl:
                gp = []
                if st_tree is not None:
                    for j in st_tree.query(f.buffer(3.0), predicate="intersects"):
                        x = streets[int(j)].intersection(f.buffer(3.0))
                        if not x.is_empty:
                            gp.append(np.asarray(x.centroid.coords[0]))
                if not gp and f.length >= GATE_MIN_RUN and after_u is not None:
                    a, _b = shapely.ops.nearest_points(f, after_u)
                    gp.append(np.asarray(a.coords[0]))
                keep = []
                for g in gp:
                    if all(np.hypot(*(g - k)) > 2 * FENCE_GATE_W for k in keep):
                        keep.append(g)
                for g in keep:
                    q = f.project(Point(g))
                    tv = np.asarray(f.interpolate(min(f.length, q + 1)).coords[0]) - np.asarray(f.interpolate(max(0, q - 1)).coords[0])
                    gates.append({"xy": [round(float(g[0]), 2), round(float(g[1]), 2)], "width_m": FENCE_GATE_W,
                                  "heading_deg": round(float(np.degrees(np.arctan2(tv[1], tv[0]))), 1)})
                cut = unary_union([Point(g).buffer(FENCE_GATE_W / 2) for g in keep]) if keep else None
                ff = f.difference(cut) if cut is not None else f
                fences += [g for g in getattr(ff, "geoms", [ff]) if g.geom_type == "LineString" and g.length >= 3.0]
    st = {"railing_m": round(sum(g.length for g in railings), 1), "fence_m": round(sum(g.length for g in fences), 1),
          "gates": len(gates), "trees": len(trees)}
    log(f"  waterfront features: {st}")
    return {"railings": railings, "fences": fences, "gates": gates, "trees": np.asarray(trees, float).reshape(-1, 2),
            "stats": st}


# ================================================================================================ report
def plan_report(plan, road_stats=None, feats=None) -> dict[str, Any]:
    from shapely.geometry import mapping

    return {"km_by_type": plan["km"],
            "runs": [{k: r[k] for k in ("ring", "type", "length_m", "closed")} for r in plan["runs"]],
            "piers": [{"kind": p["kind"], "source": p["source"], "type": p["type"], "length_m": p["length_m"],
                       "width_m": p["width_m"], "deck_z": round(p["deck_z"], 2), "geometry": mapping(p["geom"].simplify(0.2))}
                      for p in plan["piers"]],
            "roads": road_stats or {},
            "features": (feats or {}).get("stats", {}),
            "gates": (feats or {}).get("gates", []),
            "rules": {"work_share": WORK_SHARE, "park_share": PARK_SHARE, "beach_max_relief_m": BEACH_MAX_RELIEF,
                      "beach_min_open_water_m": BEACH_MIN_FETCH, "port_poi_m": PORT_POI_M, "quay_z": QUAY_Z,
                      "band_m": BAND_M, "edge_water": EDGE_WATER,
                      "road_zone_m": ROAD_ZONE_M, "paved_m": PAVED_M, "bank_slope": BANK_SLOPE,
                      "pier_gap_m": PIER_GAP, "pier_min_area_m2": PIER_MIN_AREA}}
