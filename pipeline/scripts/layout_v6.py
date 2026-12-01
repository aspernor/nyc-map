"""Version 6 layout: New Jersey trimmed to what urban RP uses it for, which is rich people's houses,
civilian spots and events. This is a New York map.

Kept: the Hudson waterfront (Liberty State Park, Exchange Place, Hoboken, Weehawken, then a two-block strip
north through the waterfront condos to Edgewater and Fort Lee at the bridge).
New: the cliff-top blocks behind Fort Lee become an estate district, each block a real 120 m sample of
the mansion streets of Alpine, Englewood Cliffs and Saddle River; the blocks behind Weehawken, at the
Lincoln Tunnel exit, become a stadium with its parking lots.
Cut: everything else in New Jersey. The new inland edge is a wooded strip, like the Palisades.
Reads tiles_v4 / land_game_v4 / designed_v4, writes tiles_v6 / land_game_v6 / designed_v6 and nj_plan.png."""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shapefile  # noqa: E402
from shapely.affinity import rotate, translate  # noqa: E402
from shapely.geometry import LineString, Point, Polygon, mapping, shape  # noqa: E402
from shapely.ops import nearest_points, unary_union  # noqa: E402
from shapely.prepared import prep  # noqa: E402
from shapely.strtree import STRtree  # noqa: E402

from common import DL_CENSUS, DL_OSM, PITCH, WINDOW, WORK, to_ll, to_uv, to_xy  # noqa: E402
from layout_v2 import rot_square, warp  # noqa: E402

rd = lambda p: json.loads(Path(p).read_text(encoding="utf-8"))  # noqa: E731
DL_WATER = DL_CENSUS.parent / "dl_water"


def county(fips, cut_water):
    shp = shapefile.Reader(str(DL_CENSUS / "cb_2023_us_county_500k.shp"))
    gi = [f[0] for f in shp.fields[1:]].index("GEOID")
    polys = []
    for sr in shp.iterShapeRecords():
        if sr.record[gi] in fips:
            g = shape(sr.shape.__geo_interface__)
            for p in (g.geoms if g.geom_type == "MultiPolygon" else [g]):
                polys.append(Polygon([to_xy(la, lo) for lo, la in p.exterior.coords],
                                     [[to_xy(la, lo) for lo, la in r.coords] for r in p.interiors]).buffer(0))
    out = unary_union(polys)
    if cut_water:
        water = []
        for f in fips:
            for s in shapefile.Reader(str(DL_WATER / f"tl_2023_{f}_areawater.shp")).shapes():
                g = shape(s.__geo_interface__)
                for p in (g.geoms if g.geom_type == "MultiPolygon" else [g]):
                    water.append(Polygon([to_xy(la, lo) for lo, la in p.exterior.coords],
                                         [[to_xy(la, lo) for lo, la in r.coords] for r in p.interiors]).buffer(0))
        out = out.difference(unary_union(water))
    return out


def flat(poly, nd=1):
    out = []
    for x, y in list(poly.exterior.coords)[:-1]:
        out += [round(x, nd), round(y, nd)]
    return out


def parts(g):
    return list(g.geoms) if hasattr(g, "geoms") else [g]


TOWNS = {"Bayonne": (40.6687, -74.1143), "JC Greenville": (40.695, -74.088), "JC Bergen-Lafayette": (40.711, -74.068),
         "JC Downtown/Exchange Pl": (40.716, -74.036), "JC Journal Square": (40.733, -74.063), "JC Heights": (40.748, -74.048),
         "Liberty State Park": (40.704, -74.054), "Hoboken": (40.744, -74.032), "Weehawken": (40.769, -74.020),
         "Union City": (40.778, -74.032), "West New York": (40.788, -74.012), "Guttenberg": (40.792, -74.004),
         "North Bergen": (40.804, -74.020), "Secaucus": (40.789, -74.057), "Fairview": (40.813, -73.999),
         "Cliffside Park": (40.822, -73.988), "Edgewater": (40.827, -73.976), "Ridgefield": (40.834, -74.009),
         "Palisades Park": (40.848, -73.998), "Fort Lee": (40.851, -73.970), "Leonia": (40.862, -73.988),
         "Englewood Cliffs": (40.885, -73.952), "Englewood": (40.893, -73.973), "Teaneck": (40.898, -74.016),
         "Kearny": (40.768, -74.145), "Harrison": (40.746, -74.156)}
TXY = {k: to_xy(*v) for k, v in TOWNS.items()}

# ---------- V2 Non-Uniform Borough Compression & Cut-Region Rules ----------
CUT_REGIONS = frozenset({"upstate", "rockaways", "city_island"})
CUT_ISLANDS = frozenset({"City Island", "Rockaways"})
CUT_BRIDGES = frozenset({"City Island Bridge", "Marine Parkway Bridge"})
BOROUGH_SCALE_TARGETS = {
    "manhattan": 0.25,       # ~1:4 primary detail centerpiece
    "bronx": 0.25,           # ~1:4 primary detail centerpiece (capped north)
    "brooklyn": 1.0 / 6.0,   # ~1:6 back-to-back neighborhood stitch
    "queens": 1.0 / 7.5,     # ~1:7.5 compact crescent with South Jamaica pulled inward
    "staten_island": 0.16,   # compact North Shore civilian/ferry town
    "new_jersey": 0.12,      # narrow Palisades ridge + waterfront strip, zero turf slots
}
NORTH_BRONX_CAP_Y = 3430.0
NORTH_BRONX_PARKWAY_LOOP = [
    1040.0, 3260.0, 1180.0, 3380.0, 1460.0, 3425.0, 1820.0, 3430.0,
    2190.0, 3415.0, 2520.0, 3330.0, 2710.0, 3140.0, 2755.0, 2860.0, 2680.0, 2560.0,
]


def is_cut_region_xy(x: float, y: float) -> bool:
    """Return True for Upstate, City Island, and Rockaways coordinates cut for v1."""
    if y > 3640.0:  # Upstate
        return True
    if x > 2920.0 and 900.0 < y < 2500.0:  # City Island
        return True
    if y < -3420.0 and x > 1180.0:  # Rockaways
        return True
    if y < -4370.0 and x > 540.0:
        return True
    return False


def compress_borough_xy(x: float, y: float) -> tuple[float, float]:
    """Apply non-uniform borough compression while keeping 1:1 local block scale."""
    if x < -1650.0 and y < -2650.0:  # Staten Island compact North Shore
        return -1950.0 + (x + 2080.0) * 0.52, -2680.0 + (y + 3080.0) * 0.52
    if y < -3750.0 and -1100.0 <= x <= 1250.0:  # Coney Island pulled onto BK shore
        return 50.0 + (x - 50.0) * 0.68, -2980.0 + (y + 4100.0) * 0.62
    x_hudson = -880.0 + (y + 1300.0) * 0.34
    if x < x_hudson - 180.0 and y > -2000.0:  # NJ narrow Palisades + waterfront strip
        river_edge = x_hudson - 160.0
        inland = min(420.0, (river_edge - x) * 0.44)
        return river_edge - inland, y
    x_east_river = -460.0 if y < -1300.0 else (-460.0 + (y + 1300.0) * 0.52)
    if y < 1150.0 and x > x_east_river + 40.0:
        t_bk = max(0.0, min(1.0, (-750.0 - y) / 600.0))
        w_bk = t_bk * t_bk * (3.0 - 2.0 * t_bk)
        t_e = max(0.0, min(1.0, (x - (x_east_river + 40.0)) / 220.0))
        w_e = t_e * t_e * (3.0 - 2.0 * t_e)
        bk_x, bk_y = -220.0 + (x + 220.0) * (4.0 / 6.0), -1650.0 + (y + 1650.0) * (4.0 / 6.0)
        qn_x, qn_y = 580.0 + (x - 580.0) * (4.0 / 7.5), -240.0 + (y + 240.0) * 0.64
        tx = w_bk * bk_x + (1.0 - w_bk) * qn_x
        ty = w_bk * bk_y + (1.0 - w_bk) * qn_y
        return x + (tx - x) * w_e, y + (ty - y) * w_e
    if y > 3200.0:  # North Bronx coastal parkway cap
        return x, 3200.0 + min(230.0, (y - 3200.0) * 0.52)
    return x, y


KEEP_ALL = {"Liberty State Park", "JC Downtown/Exchange Pl", "Hoboken", "Weehawken"}
STRIP = {"West New York", "Guttenberg", "North Bergen", "Fairview", "Cliffside Park", "Edgewater", "Fort Lee",
         "Englewood Cliffs", "Englewood", "Leonia", "Palisades Park"}
ESTATE = {"Fort Lee", "Englewood Cliffs", "Englewood", "Palisades Park", "Edgewater"}
STADIUM: set[str] = set()  # NJ trimmed to narrow Palisades ridge + waterfront strip; zero turf slots


def long_axis(g):
    r = g.minimum_rotated_rectangle
    pts = list(r.exterior.coords)[:4]
    e = [(pts[i], pts[i + 1]) for i in range(3)]
    a, b = max(e[:2], key=lambda ab: math.dist(*ab))
    return math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))


def run_layout_v6() -> dict:
    tiles = rd(WORK / "tiles_v4.json")
    land = shape(rd(WORK / "land_game_v4.geojson")).buffer(0)
    designed = rd(WORK / "designed_v4.json")

    nj_all = prep(county({"34017", "34003"}, False))
    nj = [t for t in tiles if not t.get("area") and nj_all.contains(Point(*t["rc"]))]
    town = {t["id"]: min(TXY, key=lambda k: math.dist(TXY[k], t["rc"])) for t in nj}
    maxj = {}
    for t in nj:
        maxj[t["i"]] = max(maxj.get(t["i"], -10 ** 9), t["j"])
    rank = {t["id"]: maxj[t["i"]] - t["j"] for t in nj}   # 0 = the column on the river

    def classify(t):
        tw, r = town[t["id"]], rank[t["id"]]
        if (tw in KEEP_ALL and r <= 1) or (tw in STRIP and r == 0):
            return "keep"
        if tw in ESTATE and r <= 1:
            return "estate"
        return "cut"

    cls = {t["id"]: classify(t) for t in nj}
    cell = lambda t: rot_square(*to_uv(*t["gc"]), PITCH / 2 + 0.6)  # noqa: E731
    groups = {k: [t for t in nj if cls[t["id"]] == k] for k in ("keep", "estate", "stadium", "cut")}
    print("New Jersey blocks", len(nj), {k: len(v) for k, v in groups.items()})

    # ---------- new New Jersey land ----------
    keep_cells = unary_union([cell(t) for t in groups["keep"] + groups["estate"]])
    site_cells = unary_union([cell(t) for t in groups["stadium"]]) if groups["stadium"] else Polygon()
    cut_cells = unary_union([cell(t) for t in groups["cut"]])
    old_nj = []
    for g in parts(land):
        rp = g.representative_point()
        if not nj_all.contains(Point(*warp(rp.x, rp.y))):
            continue
        holds_nj = any(g.intersects(cell(t)) for t in nj)
        if holds_nj or g.area >= 20000:      # small islands like Ellis stay
            old_nj.append(g)
    old_nj = unary_union(old_nj)
    kept_union = unary_union([g for g in (keep_cells, site_cells) if not g.is_empty])
    new_nj = old_nj.intersection(kept_union.buffer(40, join_style=2)).buffer(0)
    new_nj = unary_union([p for p in parts(new_nj) if p.area >= 4000])
    wood = new_nj.intersection(cut_cells).difference(kept_union.buffer(10, join_style=2))
    wood = [p for p in parts(wood.buffer(0)) if p.geom_type == "Polygon" and p.area >= 300]
    land6 = unary_union([land.difference(old_nj.buffer(0.5)), new_nj]).buffer(0)
    print(f"New Jersey land {old_nj.area/1e6:.2f} -> {new_nj.area/1e6:.2f} km2, whole map {land.area/1e6:.2f} -> {land6.area/1e6:.2f} km2, wooded edge {sum(p.area for p in wood)/1e4:.1f} ha")

    # ---------- the estate district: real mansion streets, one 120 m sample per block ----------
    bergen = county({"34003"}, True)
    bergen_p = prep(bergen)
    RESISH = {"house", "detached", "residential", "yes", "semidetached_house", "villa", "mansion"}
    NONRES = {"commercial", "office", "retail", "industrial", "warehouse", "school", "church", "hospital", "university",
              "college", "public", "civic", "government", "hotel", "supermarket", "apartments"}
    bpolys, btags = [], []
    for el in rd(DL_OSM / "v6b_estates.json").get("elements", []):
        c = [to_xy(p["lat"], p["lon"]) for p in el.get("geometry", []) if p]
        if el.get("type") != "way" or len(c) < 4:
            continue
        p = Polygon(c).buffer(0)
        if p.is_empty or p.geom_type != "Polygon" or p.area < 25:
            continue
        bpolys.append(p)
        btags.append(el.get("tags", {}).get("building", "yes"))
    btree = STRtree(bpolys)
    EST = [(40.895, -73.975, 40.990, -73.905), (40.995, -74.125, 41.045, -74.075)]
    cands = []
    for s_, w_, n_, e_ in EST:
        xs = [to_uv(*to_xy(la, lo)) for la, lo in [(s_, w_), (s_, e_), (n_, w_), (n_, e_)]]
        u0, u1 = min(p[0] for p in xs), max(p[0] for p in xs)
        v0, v1 = min(p[1] for p in xs), max(p[1] for p in xs)
        u = u0 + 60
        while u < u1 - 60:
            v = v0 + 60
            while v < v1 - 60:
                win = rot_square(u, v, WINDOW / 2)
                if all(bergen_p.contains(Point(x, y)) for x, y in list(win.exterior.coords)[:4]) and bergen_p.contains(win.centroid):
                    big, small, bad, n = [], 0, 0.0, 0
                    for k in btree.query(win):
                        p = bpolys[k]
                        if not win.contains(p.representative_point()):
                            continue
                        a, tg = p.area, btags[k]
                        if a >= 120:
                            n += 1
                        if tg in NONRES or a > 2500:
                            bad += a
                        elif tg in RESISH and 280 <= a <= 2500:
                            big.append(a)
                        elif tg in RESISH and 120 <= a < 280:
                            small += 1
                    if big and bad == 0 and n <= 6:
                        score = sum(min(a, 1500) for a in big) - 150 * small
                        if score > 0:
                            cands.append((score, u, v, len(big), win))
                v += 50
            u += 50
    cands.sort(key=lambda c: -c[0])
    chosen = []
    for c in cands:
        if all(not c[4].intersects(o[4]) for o in chosen):
            chosen.append(c)
        if len(chosen) >= len(groups["estate"]):
            break
    est_tiles = sorted(groups["estate"], key=lambda t: (rank[t["id"]], -t["i"]))
    estate_ids = {}
    for t, c in zip(est_tiles, chosen):
        _, u, v, nbig, win = c
        rx, ry = win.centroid.x, win.centroid.y
        lls = [to_ll(x, y) for x, y in list(win.exterior.coords)[:-1]]
        estate_ids[t["id"]] = {"rc": [round(rx, 2), round(ry, 2)], "area": "estates", "estate": True,
                               "bbox": [min(p[0] for p in lls), min(p[1] for p in lls), max(p[0] for p in lls), max(p[1] for p in lls)]}
    print(f"estate candidates {len(cands)}, chosen {len(chosen)} for {len(est_tiles)} blocks, "
          f"mansions in them {sum(c[3] for c in chosen)}, from Saddle River {sum(1 for c in chosen if to_ll(c[4].centroid.x, c[4].centroid.y)[0] > 40.99)}")

    # ---------- optional stadium site (disabled in v2: NJ trimmed to narrow Palisades strip) ----------
    stadium = None
    arena = None
    lots: list[Polygon] = []
    if groups["stadium"] and not site_cells.is_empty:
        site = site_cells.buffer(-10, join_style=2)
        site_pieces = [p for p in parts(site) if not p.is_empty]
        if site_pieces:
            site = max(site_pieces, key=lambda p: p.area)
            lots = [site]

    # ---------- bridges: drop cut-region bridges & snap remaining endpoints ----------
    bridges = []
    narrows = next((b for b in designed["bridges"] if b["n"] == "Narrows Bridge"), None)
    for b in designed["bridges"]:
        if b["n"] in CUT_BRIDGES:
            print(f"Dropped cut-region bridge: {b['n']}")
            continue
        if b["n"] == "Kill Van Kull Bridge" and land6.distance(Point(b["c"][2], b["c"][3])) > 25:
            si = next(g for g in parts(land6) if g.distance(Point(b["c"][0], b["c"][1])) < 30)
            main = unary_union([g for g in parts(land6) if g.area > 1e6 and not g.equals(si)])
            p1, p2 = nearest_points(si.buffer(-25), main.buffer(-25))
            if narrows and math.dist((p2.x, p2.y), narrows["c"][2:4]) < 1500:
                print("Kill Van Kull bridge dropped: its landing is gone and the Narrows already reach Brooklyn")
                continue
            b = {**b, "c": [round(p1.x, 1), round(p1.y, 1), round(p2.x, 1), round(p2.y, 1)]}
            print("Kill Van Kull bridge re-aimed, length", round(p1.distance(p2)))
        pts_b = [(b["c"][i], b["c"][i + 1]) for i in range(0, len(b["c"]) - 1, 2)]
        w_pts = [compress_borough_xy(px, py) for px, py in pts_b]
        bridges.append({**b, "c": [round(v, 1) for pt in w_pts for v in pt]})

    # Hard-snap bridge/ramp endpoints to compressed tile/road nodes with S-curve profiles
    road_node_anchors = [
        (compress_borough_xy(float(t["gc"][0]), float(t["gc"][1]))[0],
         compress_borough_xy(float(t["gc"][0]), float(t["gc"][1]))[1],
         4.0)
        for t in tiles
        if not is_cut_region_xy(float(t["gc"][0]), float(t["gc"][1]))
    ]
    bridges, _bridge_snap_report = snap_layout_bridges_and_ramps(bridges, road_node_anchors, max_snap_m=180.0)

    # ---------- islands: drop City Island and Rockaways for v1 ----------
    islands = [
        isl for isl in designed.get("islands", [])
        if isl.get("n") not in CUT_ISLANDS
    ]

    # ---------- write ----------
    tiles6 = []
    for t in tiles:
        if is_cut_region_xy(float(t["gc"][0]), float(t["gc"][1])):
            continue
        k = cls.get(t["id"])
        if k in ("cut", "stadium"):
            continue
        wx, wy = compress_borough_xy(float(t["gc"][0]), float(t["gc"][1]))
        rec = {**t, **estate_ids[t["id"]]} if t["id"] in estate_ids else dict(t)
        rec["gc"] = [round(wx, 2), round(wy, 2)]
        tiles6.append(rec)

    d6 = {
        **designed,
        "schema_version": 2,
        "cut_regions": sorted(CUT_REGIONS),
        "compression_profile": {
            "manhattan": {"target_ratio": "1:4", "scale": BOROUGH_SCALE_TARGETS["manhattan"]},
            "bronx": {"target_ratio": "1:4", "scale": BOROUGH_SCALE_TARGETS["bronx"], "north_cap": "van_cortlandt_pelham_coastal_parkway_loop"},
            "brooklyn": {"target_ratio": "1:6", "scale": round(BOROUGH_SCALE_TARGETS["brooklyn"], 4)},
            "queens": {"target_ratio": "1:7.5", "scale": round(BOROUGH_SCALE_TARGETS["queens"], 4)},
            "new_jersey": {"mode": "narrow_palisades_waterfront_strip", "turf_slots": 0},
            "staten_island": {"mode": "compact_north_shore_civilian_ferry"},
        },
        "slots_manifest": "config/slots_manifest.json",
        "north_bronx_parkway_cap": {
            "name": "North Bronx Coastal Parkway Loop",
            "open_water_north": True,
            "c": NORTH_BRONX_PARKWAY_LOOP,
        },
        "islands": islands,
        "bridges": bridges,
        "stadium": None,
        "arena": None,
        "lots": [],
        "site": [],
        "nj_wood": [flat(p) for p in wood],
        "nj_counts": {k: len(v) for k, v in groups.items()},
        "estates": len(estate_ids),
    }
    (WORK / "tiles_v6.json").write_text(json.dumps(tiles6), encoding="utf-8")
    (WORK / "land_game_v6.geojson").write_text(json.dumps(mapping(land6)), encoding="utf-8")
    (WORK / "designed_v6.json").write_text(json.dumps(d6), encoding="utf-8")
    print("tiles", len(tiles), "->", len(tiles6))

    # ---------- picture of the plan ----------
    try:
        from PIL import Image, ImageDraw
        xs = [t["gc"][0] for t in nj]
        ys = [t["gc"][1] for t in nj]
        X0, X1, Y0, Y1 = min(xs) - 500, max(xs) + 900, min(ys) - 300, max(ys) + 300
        K = 0.45
        im = Image.new("RGB", (int((X1 - X0) * K), int((Y1 - Y0) * K)), (170, 200, 225))
        d = ImageDraw.Draw(im)
        P = lambda x, y: ((x - X0) * K, (Y1 - y) * K)  # noqa: E731
        for g in parts(land):
            d.polygon([P(x, y) for x, y in g.exterior.coords], fill=(236, 233, 224))
        for g in parts(land6):
            d.polygon([P(x, y) for x, y in g.exterior.coords], fill=(205, 203, 195))
        COL = {"keep": (120, 140, 170), "estate": (215, 170, 50), "stadium": (220, 80, 70), "cut": (240, 238, 232)}
        for t in nj:
            cu, cv = to_uv(*t["gc"])
            sq = rot_square(cu, cv, PITCH / 2 - 7)
            d.polygon([P(x, y) for x, y in sq.exterior.coords], fill=COL[cls[t["id"]]])
        for p in wood:
            d.polygon([P(x, y) for x, y in p.exterior.coords], fill=(90, 125, 75))
        for o in lots:
            d.polygon([P(x, y) for x, y in o.exterior.coords], fill=(150, 150, 150))
        for g in (stadium, arena):
            if g is not None:
                d.polygon([P(x, y) for x, y in g.exterior.coords], fill=(250, 250, 250), outline=(0, 0, 0))
        im.save(WORK / "nj_plan.png")
    except Exception as e:  # noqa: BLE001
        print("no picture:", e)
    return d6


def snap_layout_bridges_and_ramps(
    bridges_and_ramps: list[dict[str, Any]],
    road_nodes: list[tuple[float, float, float]],
    *,
    max_snap_m: float = 180.0,
    samples: int = 24,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Hard-snap both endpoints of every bridge/ramp to real road nodes with smooth S-curve profiles."""
    from src.gis.road_graph import snap_and_grade_bridge_and_highway_ramps

    return snap_and_grade_bridge_and_highway_ramps(
        bridges_and_ramps,
        road_nodes,
        max_snap_m=max_snap_m,
        samples=samples,
    )


if __name__ == "__main__":
    run_layout_v6()

