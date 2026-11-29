"""Build and load the per-tile 1:1 NYC real-feature index (buildings, sidewalks,
parking lots, athletic courts, grass lawns, fences/walls, and surveyed trees).

Reads raw NYC Open Data Planimetric JSONLs, Tree Censuses, DoITT 3D Building
Footprints, MapPLUTO, NYCHA boundaries, and OSM micro-features from
``D:\\nyc-map-build\\raw_data\\nyc\\planimetric_v1\\``, indexes them cleanly into
block-local coordinates ``(lx, ly)`` for each of the 1,260 v1 cluster tiles,
and saves ``D:\\nyc-map-build\\raw_data\\nyc\\tile_features_v1.pkl``.
"""
from __future__ import annotations

import json
import math
import pickle
import sys
from pathlib import Path
from typing import Any

from shapely.geometry import (
    GeometryCollection,
    LineString,
    MultiLineString,
    MultiPolygon,
    Point,
    Polygon,
    box,
)
from shapely.ops import linemerge, polygonize, unary_union
from shapely.strtree import STRtree

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "pipeline" / "scripts"))
from common import DL_OSM, PITCH, WORK, from_uv, to_ll, to_uv, to_xy  # noqa: E402

from src.gis.phase0_fix import DEFAULT_PLUTO, load_pluto_grid, pluto_lookup  # noqa: E402

RAW_DIR = Path(r"D:\nyc-map-build\raw_data\nyc\planimetric_v1")
OUT_PKL = Path(r"D:\nyc-map-build\raw_data\nyc\tile_features_v1.pkl")
NYCHA_PATH = REPO / "pipeline" / "dl_research" / "nycha_boundaries.json"
BASE_PATH = REPO / "preview" / "city-base.json"
LEGACY_BLDS_PATH = REPO / "preview" / "city-buildings.json"

HALF = PITCH / 2.0  # 70.0 m
CELL_LIMIT = HALF - 1.2
MAX_TREES_PER_TILE = 36

_PKL_CACHE: dict[Path, dict[int, dict[str, Any]]] = {}


def _ll_to_xy_ring(coords: list[Any]) -> list[tuple[float, float]]:
    return [to_xy(float(c[1]), float(c[0])) for c in coords if len(c) >= 2]


def _geojson_to_polys(geom: dict[str, Any] | None) -> list[Polygon]:
    if not geom or not isinstance(geom, dict):
        return []
    gtype = geom.get("type")
    coords = geom.get("coordinates") or []
    out: list[Polygon] = []
    if gtype == "Polygon" and coords:
        ext = _ll_to_xy_ring(coords[0])
        if len(ext) >= 3:
            holes = [_ll_to_xy_ring(h) for h in coords[1:] if len(h) >= 3]
            p = Polygon(ext, holes).buffer(0)
            out.extend(_only_polys(p))
    elif gtype == "MultiPolygon":
        for poly_coords in coords:
            if not poly_coords:
                continue
            ext = _ll_to_xy_ring(poly_coords[0])
            if len(ext) >= 3:
                holes = [_ll_to_xy_ring(h) for h in poly_coords[1:] if len(h) >= 3]
                p = Polygon(ext, holes).buffer(0)
                out.extend(_only_polys(p))
    return out


def _geojson_to_lines(geom: dict[str, Any] | None) -> list[LineString]:
    if not geom or not isinstance(geom, dict):
        return []
    gtype = geom.get("type")
    coords = geom.get("coordinates") or []
    out: list[LineString] = []
    if gtype == "LineString" and len(coords) >= 2:
        ln = LineString(_ll_to_xy_ring(coords))
        if ln.length >= 0.4:
            out.append(ln)
    elif gtype == "MultiLineString":
        for part in coords:
            if len(part) >= 2:
                ln = LineString(_ll_to_xy_ring(part))
                if ln.length >= 0.4:
                    out.append(ln)
    elif gtype in ("Polygon", "MultiPolygon"):
        for p in _geojson_to_polys(geom):
            ln = LineString(list(p.exterior.coords))
            if ln.length >= 0.4:
                out.append(ln)
    return out


def _only_polys(g: Any, min_area: float = 1.0) -> list[Polygon]:
    if g is None or g.is_empty:
        return []
    if isinstance(g, Polygon):
        return [g] if g.area >= min_area else []
    if isinstance(g, (MultiPolygon, GeometryCollection)):
        out: list[Polygon] = []
        for sub in g.geoms:
            out.extend(_only_polys(sub, min_area=min_area))
        return out
    return []


def _only_lines(g: Any, min_len: float = 2.0) -> list[LineString]:
    if g is None or g.is_empty:
        return []
    if isinstance(g, LineString):
        return [g] if g.length >= min_len else []
    if isinstance(g, (MultiLineString, GeometryCollection)):
        out: list[LineString] = []
        for sub in g.geoms:
            out.extend(_only_lines(sub, min_len=min_len))
        return out
    return []


def _poly_to_dict(poly: Polygon, simplify_tol: float = 0.25, **extra: Any) -> dict[str, Any] | None:
    p = poly.simplify(simplify_tol, preserve_topology=True)
    if p.is_empty or not isinstance(p, Polygon) or p.area < 1.2:
        return None
    ext = [[round(x, 2), round(y, 2)] for x, y in list(p.exterior.coords)[:-1]]
    if len(ext) < 3:
        return None
    holes = []
    for h in p.interiors:
        hp = Polygon(h)
        if hp.area >= 1.5:
            hc = [[round(x, 2), round(y, 2)] for x, y in list(h.coords)[:-1]]
            if len(hc) >= 3:
                holes.append(hc)
    rec: dict[str, Any] = {"outer": ext}
    if holes:
        rec["holes"] = holes
    rec.update(extra)
    return rec


def _mrr_heading_and_axes(poly: Polygon) -> tuple[float, tuple[float, float], tuple[float, float], float, float]:
    """Longest-edge orientation (degrees from +Y/North) & center/baselines from minimum rotated rectangle."""
    mrr = poly.minimum_rotated_rectangle
    if not isinstance(mrr, Polygon):
        return 0.0, (0.0, 1.0), (1.0, 0.0), 0.0, 0.0
    c = list(mrr.exterior.coords)[:-1]
    if len(c) < 4:
        return 0.0, (0.0, 1.0), (1.0, 0.0), 0.0, 0.0
    e0 = math.hypot(c[1][0] - c[0][0], c[1][1] - c[0][1])
    e1 = math.hypot(c[2][0] - c[1][0], c[2][1] - c[1][1])
    if e0 >= e1:
        dx, dy = c[1][0] - c[0][0], c[1][1] - c[0][1]
        length, width = e0, e1
    else:
        dx, dy = c[2][0] - c[1][0], c[2][1] - c[1][1]
        length, width = e1, e0
    mag = math.hypot(dx, dy) or 1.0
    ux, uy = dx / mag, dy / mag
    vx, vy = -uy, ux
    hdg = math.degrees(math.atan2(ux, uy)) % 180.0
    return round(hdg, 2), (ux, uy), (vx, vy), length, width


def _classify_building(
    bpoly_real: Polygon,
    height_m: float,
    nycha_polys: list[Polygon],
    nycha_tree: STRtree | None,
    pluto_grid: dict | None,
    is_proj_tile: bool,
) -> str:
    rep = bpoly_real.representative_point()
    if nycha_tree is not None:
        for nidx in nycha_tree.query(bpoly_real):
            np_poly = nycha_polys[int(nidx)]
            if np_poly.contains(rep) or (np_poly.intersects(bpoly_real) and np_poly.intersection(bpoly_real).area > 0.35 * bpoly_real.area):
                return "5"
    if is_proj_tile and height_m >= 12.0:
        return "5"

    if pluto_grid is not None:
        lat, lon = to_ll(rep.x, rep.y)
        lot = pluto_lookup(pluto_grid, lat, lon)
        if lot is not None:
            lu = int(lot[2])
            if lu == 8:
                return "3"  # civic / school / hospital
            if lu in (6, 7):
                return "2"  # industrial / concrete warehouse
            if lu == 5:
                return "1" if height_m >= 26.0 else "0"  # glass office tower vs brick retail
            if lu in (1, 2, 3, 4):
                return "0"  # residential / tenement / brownstone brick

    if height_m >= 32.0:
        return "1"
    if bpoly_real.area >= 1200.0 and height_m <= 22.0:
        return "2"
    return "0"


def _load_jsonl_rows(path: Path):
    if not path.is_file():
        return
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    yield json.loads(line)
                except ValueError:
                    continue


def _osm_poly_from_el(el: dict[str, Any]) -> Polygon | None:
    if el.get("type") == "way":
        pts = [(to_xy(float(n["lat"]), float(n["lon"]))) for n in el.get("geometry", []) if "lat" in n]
        if len(pts) >= 4:
            p = Polygon(pts).buffer(0)
            return p if isinstance(p, Polygon) and p.area >= 1.5 else None
    elif el.get("type") == "relation":
        outers, inners = [], []
        for m in el.get("members", []):
            g = m.get("geometry")
            if m.get("type") != "way" or not g:
                continue
            cs = [to_xy(float(n["lat"]), float(n["lon"])) for n in g if "lat" in n]
            if len(cs) >= 2:
                (inners if m.get("role") == "inner" else outers).append(LineString(cs))
        if outers:
            o = unary_union(list(polygonize(linemerge(outers))))
            if o and not o.is_empty:
                if inners:
                    o = o.difference(unary_union(list(polygonize(linemerge(inners)))))
                o = o.buffer(0)
                if isinstance(o, Polygon) and o.area >= 1.5:
                    return o
    return None


def _tree_socket_for_dbh(dbh: float) -> str:
    if dbh < 7.0:
        return "tree_birch_ny"
    if dbh < 15.0:
        return "tree_street_maple_ny"
    if dbh < 24.0:
        return "tree_maple_large_ny"
    return "tree_courtyard_oak_ny"


def build_tile_features_index(
    raw_dir: Path = RAW_DIR,
    out_pkl: Path = OUT_PKL,
    *,
    pluto_path: Path = DEFAULT_PLUTO,
    nycha_path: Path = NYCHA_PATH,
    base_path: Path = BASE_PATH,
) -> Path:
    """Parse raw NYC Open Data + OSM caches and build per-tile 1:1 feature index."""
    raw_dir = Path(raw_dir)
    out_pkl = Path(out_pkl)
    win_file = raw_dir / "tile_real_windows.json"
    if not win_file.is_file():
        from src.gis.fetch_nyc_planimetric import compute_tile_real_windows

        windows_dict = compute_tile_real_windows(out_path=win_file)
    else:
        windows_dict = json.loads(win_file.read_text(encoding="utf-8"))
    windows = list(windows_dict.values())

    # 1. Load PLUTO & NYCHA boundaries & car-corridor obstacles
    pluto_grid = load_pluto_grid(pluto_path) if Path(pluto_path).is_file() else None
    nycha_polys: list[Polygon] = []
    if Path(nycha_path).is_file():
        for rec in json.loads(Path(nycha_path).read_text(encoding="utf-8")):
            g = rec.get("the_geom")
            if isinstance(g, str):
                g = json.loads(g.replace("'", '"'))
            nycha_polys.extend(_geojson_to_polys(g))
    nycha_tree = STRtree(nycha_polys) if nycha_polys else None

    carve_geoms: list[Any] = []
    if Path(base_path).is_file():
        for rec in json.loads(Path(base_path).read_text(encoding="utf-8")):
            k = rec.get("k")
            if k in ("pad", "plaza") and rec.get("o"):
                c = rec["o"]
                carve_geoms.append(Polygon(list(zip(c[0::2], c[1::2]))))
            elif k == "xway" and rec.get("c"):
                c = rec["c"]
                carve_geoms.append(LineString(list(zip(c[0::2], c[1::2]))).buffer(13.0))
            elif k == "el" and rec.get("c"):
                c = rec["c"]
                carve_geoms.append(LineString(list(zip(c[0::2], c[1::2]))).buffer(5.5))
    carve_tree = STRtree(carve_geoms) if carve_geoms else None

    # 2. Load Planimetric layers into STRtrees (all in real-XY meters)
    sidewalk_polys: list[Polygon] = []
    for row in _load_jsonl_rows(raw_dir / "sidewalks.jsonl"):
        sidewalk_polys.extend(_geojson_to_polys(row.get("the_geom")))
    for row in _load_jsonl_rows(raw_dir / "plazas.jsonl"):
        sidewalk_polys.extend(_geojson_to_polys(row.get("the_geom")))

    parking_polys: list[Polygon] = []
    for row in _load_jsonl_rows(raw_dir / "parking_lots.jsonl"):
        parking_polys.extend(_geojson_to_polys(row.get("the_geom")))

    court_items: list[tuple[Polygon, str]] = []
    for row in _load_jsonl_rows(raw_dir / "athletic_courts.jsonl"):
        sport = str(row.get("primary_sport") or ("basketball" if row.get("basketball") else "court")).lower()
        for p in _geojson_to_polys(row.get("multipolygon")):
            court_items.append((p, sport))

    grass_polys: list[Polygon] = []
    for row in _load_jsonl_rows(raw_dir / "open_space.jsonl"):
        lu = str(row.get("landuse") or "").lower()
        if "water" in lu or "parking" in lu or "building" in lu:
            continue
        grass_polys.extend(_geojson_to_polys(row.get("the_geom")))

    fence_items: list[tuple[LineString, str]] = []
    for row in _load_jsonl_rows(raw_dir / "retaining_walls.jsonl"):
        for ln in _geojson_to_lines(row.get("the_geom")):
            fence_items.append((ln, "retaining_wall"))

    # 3. Load OSM micro-features + legacy pipeline/dl_osm/features*.json
    footway_geoms: list[Polygon] = []
    bpart_items: list[tuple[Polygon, float]] = []
    tree_pts: list[tuple[Point, float]] = []

    osm_files = []
    if (raw_dir / "osm_micro_features.json").is_file():
        osm_files.append(raw_dir / "osm_micro_features.json")
    for ff in sorted(DL_OSM.glob("features*.json")):
        osm_files.append(ff)

    seen_osm: set[tuple[str, int]] = set()
    for fpath in osm_files:
        try:
            doc = json.loads(fpath.read_text(encoding="utf-8"))
        except ValueError:
            continue
        for el in doc.get("elements", []):
            key = (str(el.get("type")), int(el.get("id", 0)))
            if key in seen_osm:
                continue
            seen_osm.add(key)
            tags = el.get("tags") or {}

            if el.get("type") == "node" and tags.get("natural") == "tree":
                x, y = to_xy(float(el["lat"]), float(el["lon"]))
                tree_pts.append((Point(x, y), 10.0))
                continue

            if "building:part" in tags:
                p = _osm_poly_from_el(el)
                if p is not None:
                    h_raw = tags.get("height")
                    lv_raw = tags.get("building:levels")
                    hm = 0.0
                    if h_raw:
                        try:
                            hm = float(str(h_raw).split()[0])
                        except ValueError:
                            hm = 0.0
                    elif lv_raw:
                        try:
                            hm = float(lv_raw) * 3.3 + 1.5
                        except ValueError:
                            hm = 0.0
                    if hm >= 3.5:
                        bpart_items.append((p, min(560.0, hm)))

            if tags.get("barrier") in ("fence", "wall", "retaining_wall", "hedge") and el.get("type") == "way":
                pts = [to_xy(float(n["lat"]), float(n["lon"])) for n in el.get("geometry", []) if "lat" in n]
                if len(pts) >= 2:
                    ln = LineString(pts)
                    if ln.length >= 1.5:
                        fence_items.append((ln, str(tags.get("barrier"))))
                continue

            hw = tags.get("highway")
            if hw in ("footway", "path", "pedestrian", "steps") and el.get("type") == "way":
                pts = [to_xy(float(n["lat"]), float(n["lon"])) for n in el.get("geometry", []) if "lat" in n]
                if len(pts) >= 2:
                    footway_geoms.append(LineString(pts).buffer(1.15, cap_style="flat"))
                continue
            if hw == "service" and tags.get("service") == "parking_aisle" and el.get("type") == "way":
                pts = [to_xy(float(n["lat"]), float(n["lon"])) for n in el.get("geometry", []) if "lat" in n]
                if len(pts) >= 2:
                    parking_polys.extend(_only_polys(LineString(pts).buffer(2.8)))
                continue

            if tags.get("amenity") in ("parking", "parking_space"):
                p = _osm_poly_from_el(el)
                if p is not None:
                    parking_polys.append(p)
            elif tags.get("leisure") in ("pitch", "playground"):
                p = _osm_poly_from_el(el)
                if p is not None:
                    sport = str(tags.get("sport") or tags.get("leisure") or "court").lower()
                    court_items.append((p, sport))
            elif tags.get("landuse") == "grass" or tags.get("leisure") in ("park", "garden"):
                p = _osm_poly_from_el(el)
                if p is not None:
                    grass_polys.append(p)

    sidewalk_polys.extend(footway_geoms)

    # 4. Load surveyed NYC Street + Forestry trees
    for row in _load_jsonl_rows(raw_dir / "street_trees_tiles.jsonl"):
        try:
            x, y = to_xy(float(row["latitude"]), float(row["longitude"]))
            dbh = float(row.get("tree_dbh") or 8.0)
            tree_pts.append((Point(x, y), max(2.0, dbh)))
        except (KeyError, ValueError, TypeError):
            continue
    for row in _load_jsonl_rows(raw_dir / "forestry_trees_tiles.jsonl"):
        loc = row.get("location")
        if isinstance(loc, dict) and loc.get("type") == "Point":
            c = loc.get("coordinates") or []
            if len(c) >= 2:
                try:
                    x, y = to_xy(float(c[1]), float(c[0]))
                    dbh = float(row.get("dbh") or 10.0)
                    tree_pts.append((Point(x, y), max(2.0, dbh)))
                except (ValueError, TypeError):
                    continue

    # 5. Load & deduplicate DoITT 5zhs-2jue 3D Buildings
    doitt_polys: list[Polygon] = []
    doitt_heights: list[float] = []
    seen_bins: set[str] = set()
    for row in _load_jsonl_rows(raw_dir / "doitt_buildings_tiles.jsonl"):
        b_id = str(row.get("bin") or "")
        if b_id and b_id in seen_bins:
            continue
        if b_id:
            seen_bins.add(b_id)
        try:
            hr_ft = float(row.get("height_roof") or 0.0)
        except (ValueError, TypeError):
            hr_ft = 0.0
        hm = max(3.5, min(560.0, hr_ft * 0.3048)) if hr_ft > 3.0 else 10.5
        for p in _geojson_to_polys(row.get("the_geom")):
            if p.area >= 12.0:
                doitt_polys.append(p)
                doitt_heights.append(round(hm, 2))

    # Build STRtrees
    sw_tree = STRtree(sidewalk_polys) if sidewalk_polys else None
    pk_tree = STRtree(parking_polys) if parking_polys else None
    ct_polys = [c[0] for c in court_items]
    ct_tree = STRtree(ct_polys) if ct_polys else None
    gr_tree = STRtree(grass_polys) if grass_polys else None
    fn_lines = [f[0] for f in fence_items]
    fn_tree = STRtree(fn_lines) if fn_lines else None
    tr_geoms = [t[0] for t in tree_pts]
    tr_tree = STRtree(tr_geoms) if tr_geoms else None
    bp_polys = [b[0] for b in bpart_items]
    bp_tree = STRtree(bp_polys) if bp_polys else None
    bld_tree = STRtree(doitt_polys) if doitt_polys else None

    print(
        f"[index] Loaded: doitt={len(doitt_polys)}, sidewalks={len(sidewalk_polys)}, "
        f"parking={len(parking_polys)}, courts={len(court_items)}, grass={len(grass_polys)}, "
        f"fences={len(fence_items)}, trees={len(tree_pts)}, bparts={len(bpart_items)}",
        flush=True,
    )

    from shapely.affinity import translate

    tile_index: dict[int, dict[str, Any]] = {}
    for w in windows:
        tid = int(w["tid"])
        gx, gy = float(w["gc"][0]), float(w["gc"][1])
        rx, ry = float(w["rc_win"][0]), float(w["rc_win"][1])
        is_proj = bool(w.get("is_project"))

        ru, rv = to_uv(rx, ry)
        win_real = Polygon([from_uv(ru + a * (HALF - 3.5), rv + b * (HALF - 3.5)) for a, b in [(-1, -1), (1, -1), (1, 1), (-1, 1)]])
        cell_real = Polygon([from_uv(ru + a * (HALF - 0.3), rv + b * (HALF - 0.3)) for a, b in [(-1, -1), (1, -1), (1, 1), (-1, 1)]])
        cell_local = Polygon([from_uv(a * CELL_LIMIT, b * CELL_LIMIT) for a, b in [(-1, -1), (1, -1), (1, 1), (-1, 1)]])
        cell_pad_inner = Polygon([from_uv(a * (HALF - 5.0), b * (HALF - 5.0)) for a, b in [(-1, -1), (1, -1), (1, 1), (-1, 1)]])

        # ---- 1. Real 1:1 buildings (preserve whole cruciform & irregular polygons!) ----
        bld_recs: list[dict[str, Any]] = []
        bld_local_polys: list[Polygon] = []
        if bld_tree is not None:
            for idx in bld_tree.query(win_real):
                i_idx = int(idx)
                bp = doitt_polys[i_idx]
                rep = bp.representative_point()
                if not win_real.contains(rep):
                    continue
                hm = doitt_heights[i_idx]
                bpoly_local = translate(bp, xoff=-rx, yoff=-ry)
                bpoly_game = translate(bpoly_local, xoff=gx, yoff=gy)
                if carve_tree is not None:
                    hit = False
                    for cidx in carve_tree.query(bpoly_game):
                        if carve_geoms[int(cidx)].intersects(bpoly_game):
                            hit = True
                            break
                    if hit:
                        continue
                # Keep whole building intact unless it extends outside the 138m tile envelope
                if not bpoly_local.within(cell_local):
                    clipped = bpoly_local.intersection(cell_local)
                    parts_c = _only_polys(clipped, min_area=18.0)
                    if not parts_c:
                        continue
                    bpoly_local = max(parts_c, key=lambda z: z.area)
                    if bpoly_local.area < 0.45 * bp.area and bpoly_local.area < 120.0:
                        continue

                btype = _classify_building(bp, hm, nycha_polys, nycha_tree, pluto_grid, is_proj)

                # Attach OSM building:part setbacks if mapped inside this footprint
                part_recs: list[dict[str, Any]] = []
                if bp_tree is not None and hm >= 24.0:
                    matched_parts = []
                    for pidx in bp_tree.query(bp):
                        pi = int(pidx)
                        pp = bp_polys[pi]
                        if bp.contains(pp.representative_point()) and pp.area < 0.88 * bp.area:
                            matched_parts.append((pp, bpart_items[pi][1]))
                    if len(matched_parts) >= 2:
                        for pp, phm in matched_parts[:6]:
                            pp_loc = translate(pp, xoff=-rx, yoff=-ry).simplify(0.25)
                            if isinstance(pp_loc, Polygon) and pp_loc.area >= 8.0:
                                part_recs.append({
                                    "pts": [[round(x, 2), round(y, 2)] for x, y in list(pp_loc.exterior.coords)[:-1]],
                                    "height": round(phm, 2),
                                    "btype": btype,
                                })

                simp = bpoly_local.simplify(0.22, preserve_topology=True)
                if not isinstance(simp, Polygon) or simp.area < 12.0:
                    continue
                bld_local_polys.append(simp)
                bld_recs.append({
                    "pts": [[round(x, 2), round(y, 2)] for x, y in list(simp.exterior.coords)[:-1]],
                    "height": round(hm, 2),
                    "btype": btype,
                    "parts": part_recs,
                })

        bld_union = unary_union(bld_local_polys).buffer(0.08) if bld_local_polys else Polygon()

        # ---- 2. Sidewalks & courtyard footpaths ----
        sw_raw: list[Polygon] = []
        if sw_tree is not None:
            for idx in sw_tree.query(cell_real):
                piece = sidewalk_polys[int(idx)].intersection(cell_real)
                for p in _only_polys(piece, min_area=2.0):
                    sw_raw.append(translate(p, xoff=-rx, yoff=-ry))
        sw_union = unary_union(sw_raw).intersection(cell_local).difference(bld_union) if sw_raw else Polygon()
        sw_polys = _only_polys(sw_union, min_area=2.0)

        # ---- 3. Real Parking Lots (with MRR stall angle) ----
        pk_raw: list[Polygon] = []
        if pk_tree is not None:
            for idx in pk_tree.query(cell_real):
                piece = parking_polys[int(idx)].intersection(cell_real)
                for p in _only_polys(piece, min_area=12.0):
                    pk_raw.append(translate(p, xoff=-rx, yoff=-ry))
        pk_union = unary_union(pk_raw).intersection(cell_local).difference(bld_union).difference(sw_union) if pk_raw else Polygon()
        pk_polys = _only_polys(pk_union, min_area=12.0)
        pk_dicts = []
        for p in pk_polys:
            hdg, _, _, _, _ = _mrr_heading_and_axes(p)
            d = _poly_to_dict(p, simplify_tol=0.25, heading_deg=hdg)
            if d is not None:
                pk_dicts.append(d)

        # ---- 4. Athletic Courts + Real Basketball Hoops & 3.2m Court Fences ----
        ct_raw: list[tuple[Polygon, str]] = []
        if ct_tree is not None:
            for idx in ct_tree.query(cell_real):
                ci = int(idx)
                piece = ct_polys[ci].intersection(cell_real)
                for p in _only_polys(piece, min_area=18.0):
                    ct_raw.append((translate(p, xoff=-rx, yoff=-ry), court_items[ci][1]))
        ct_dicts: list[dict[str, Any]] = []
        ct_polys_local: list[Polygon] = []
        hoop_sockets: list[dict[str, Any]] = []
        court_fence_recs: list[dict[str, Any]] = []
        for cp, sport in ct_raw:
            cp_clean = cp.intersection(cell_local).difference(bld_union)
            for p in _only_polys(cp_clean, min_area=20.0):
                ct_polys_local.append(p)
                hdg, u_vec, _v_vec, length_m, width_m = _mrr_heading_and_axes(p)
                d = _poly_to_dict(p, simplify_tol=0.25, sport=sport)
                if d is not None:
                    ct_dicts.append({"poly": d, "sport": sport})
                # Real court perimeter fence (3.2m high steel cage)
                ext_c = [[round(x, 2), round(y, 2)] for x, y in list(p.exterior.coords)]
                if len(ext_c) >= 4:
                    court_fence_recs.append({"coords": ext_c, "kind": "court_fence", "height": 3.2})
                # Place basketball hoops at actual court baseline ends
                if ("basketball" in sport or "court" in sport) and length_m >= 16.0 and width_m >= 9.0:
                    cx_c, cy_c = p.centroid.x, p.centroid.y
                    offset = max(6.0, length_m * 0.5 - 1.4)
                    for sign, h_off in ((-1.0, 180.0), (1.0, 0.0)):
                        hx = cx_c + u_vec[0] * sign * offset
                        hy = cy_c + u_vec[1] * sign * offset
                        if p.buffer(1.0).contains(Point(hx, hy)):
                            hoop_sockets.append({
                                "socket": "basketball_hoop_ny",
                                "lx": round(hx, 3),
                                "ly": round(hy, 3),
                                "heading_deg": round((hdg + h_off) % 360.0, 1),
                            })
        ct_union = unary_union(ct_polys_local) if ct_polys_local else Polygon()

        # ---- 5. Grass Lawns & NYCHA Campus Open Space ----
        gr_raw: list[Polygon] = []
        if gr_tree is not None:
            for idx in gr_tree.query(cell_real):
                piece = grass_polys[int(idx)].intersection(cell_real)
                for p in _only_polys(piece, min_area=6.0):
                    gr_raw.append(translate(p, xoff=-rx, yoff=-ry))
        if nycha_tree is not None:
            for nidx in nycha_tree.query(win_real):
                np_piece = nycha_polys[int(nidx)].intersection(cell_real)
                for p in _only_polys(np_piece, min_area=30.0):
                    gr_raw.append(translate(p, xoff=-rx, yoff=-ry).intersection(cell_pad_inner))
        occupied = unary_union([g for g in (bld_union, sw_union, pk_union, ct_union) if not g.is_empty])
        gr_union = unary_union(gr_raw).intersection(cell_local).difference(occupied) if gr_raw else Polygon()
        gr_polys = _only_polys(gr_union, min_area=8.0)
        gr_dicts = [d for p in gr_polys if (d := _poly_to_dict(p, simplify_tol=0.30)) is not None]

        # ---- 6. Fences, Retaining Walls & NYCHA Lawn Borders ----
        fences_out: list[dict[str, Any]] = list(court_fence_recs)
        osm_fence_geoms: list[LineString] = []
        if fn_tree is not None:
            for idx in fn_tree.query(cell_real):
                fi = int(idx)
                ln_clip = fn_lines[fi].intersection(cell_real)
                kind = fence_items[fi][1]
                for ln in _only_lines(ln_clip, min_len=2.0):
                    ln_loc = translate(ln, xoff=-rx, yoff=-ry).difference(bld_union)
                    for part in _only_lines(ln_loc, min_len=2.0):
                        osm_fence_geoms.append(part)
                        fences_out.append({
                            "coords": [[round(x, 2), round(y, 2)] for x, y in part.coords],
                            "kind": kind,
                            "height": 1.45 if "wall" in kind else 1.15,
                        })
        # On NYCHA tiles where OSM didn't already map fences along grass lawns, add perimeter hoop fences
        if is_proj and gr_polys:
            osm_f_buf = unary_union(osm_fence_geoms).buffer(3.0) if osm_fence_geoms else Polygon()
            avoid = unary_union([g for g in (bld_union.buffer(0.6), pk_union.buffer(0.6), ct_union.buffer(0.6), osm_f_buf) if not g.is_empty])
            for gp in gr_polys[:10]:
                if gp.area < 40.0:
                    continue
                edge_ln = LineString(list(gp.exterior.coords)).intersection(cell_pad_inner).difference(avoid)
                for seg in _only_lines(edge_ln, min_len=5.0):
                    # Leave 2.5m gap near ends so lawn paths stay open
                    if seg.length > 8.0:
                        fences_out.append({
                            "coords": [[round(x, 2), round(y, 2)] for x, y in seg.simplify(0.4).coords],
                            "kind": "fence",
                            "height": 1.10,
                        })

        # ---- 7. Surveyed Real NYC Trees (NYC Street Tree Census + Forestry + OSM) ----
        raw_trees: list[tuple[float, float, float]] = []
        if tr_tree is not None:
            for idx in tr_tree.query(cell_real):
                ti = int(idx)
                pt_r, dbh = tree_pts[ti]
                if not cell_real.contains(pt_r):
                    continue
                lx, ly = pt_r.x - rx, pt_r.y - ry
                pt_loc = Point(lx, ly)
                if bld_union.buffer(1.4).contains(pt_loc) or pk_union.buffer(0.3).contains(pt_loc) or ct_union.buffer(0.3).contains(pt_loc):
                    continue
                raw_trees.append((dbh, lx, ly))

        # Deduplicate within 4.0 m keeping largest DBH
        raw_trees.sort(reverse=True)
        kept_trees: list[tuple[float, float, float]] = []
        for dbh, lx, ly in raw_trees:
            if any(math.hypot(lx - klx, ly - kly) < 4.0 for _, klx, kly in kept_trees):
                continue
            kept_trees.append((dbh, lx, ly))
            if len(kept_trees) >= MAX_TREES_PER_TILE:
                break

        tree_sockets = [
            {
                "socket": _tree_socket_for_dbh(dbh),
                "lx": round(lx, 3),
                "ly": round(ly, 3),
                "heading_deg": round(abs(lx * 13.0 + ly * 7.0) % 360.0, 1),
            }
            for dbh, lx, ly in kept_trees
        ]

        sw_dicts = [d for p in sw_polys if (d := _poly_to_dict(p, simplify_tol=0.25)) is not None]

        tile_index[tid] = {
            "tid": tid,
            "is_project": is_proj,
            "rc_win": [rx, ry],
            "buildings": bld_recs,
            "sidewalks": sw_dicts,
            "parking_lots": pk_dicts,
            "athletic_courts": ct_dicts,
            "grass_lawns": gr_dicts,
            "fences": fences_out[:48],
            "prop_sockets_local": tree_sockets + hoop_sockets,
        }

    out_pkl.parent.mkdir(parents=True, exist_ok=True)
    with out_pkl.open("wb") as fh:
        pickle.dump(tile_index, fh, protocol=pickle.HIGHEST_PROTOCOL)
    _PKL_CACHE[out_pkl.resolve()] = tile_index
    return out_pkl


def load_tile_features_index(pkl_path: Path = OUT_PKL) -> dict[int, dict[str, Any]]:
    resolved = Path(pkl_path).resolve()
    if resolved not in _PKL_CACHE:
        if not resolved.is_file():
            return {}
        with resolved.open("rb") as fh:
            _PKL_CACHE[resolved] = pickle.load(fh)
    return _PKL_CACHE[resolved]


if __name__ == "__main__":
    p = build_tile_features_index()
    idx = load_tile_features_index(p)
    w701 = idx.get(701, {})
    print(
        f"Indexed {len(idx)} tiles -> {p}. Tile 701 (Wagner): "
        f"blds={len(w701.get('buildings', []))}, sw={len(w701.get('sidewalks', []))}, "
        f"pk={len(w701.get('parking_lots', []))}, gr={len(w701.get('grass_lawns', []))}, "
        f"ct={len(w701.get('athletic_courts', []))}, fn={len(w701.get('fences', []))}, "
        f"props={len(w701.get('prop_sockets_local', []))}"
    )
