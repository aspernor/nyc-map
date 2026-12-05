"""Project ROME world atlas: projected vector layers + street-snapped zone polygons.

Reads the GeoJSON cache written by :mod:`src.gis.world_atlas_fetch`, projects it
to UTM 18N metres, polygonises the real street / rail / shoreline network into
block faces, and grows each of the 49 zones in ``docs/world_atlas_spec.json``
out of *whole* block faces.  Because a zone is only ever a union of faces whose
edges are LION centerlines, NJOGIS centerlines, LION rail or the DCP / NJOGIS
shoreline, every zone boundary snaps to real geometry: no diagonal cuts.

This module only produces 2D planning data (atlas maps); it never touches slot
builds or the 3D compile.
"""
from __future__ import annotations

import json
import math
import pickle
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import shapely
from rasterio.warp import transform as crs_transform
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box, mapping, shape
from shapely.ops import polygonize, unary_union
from shapely.prepared import prep
from shapely.strtree import STRtree

from src.gis.world_atlas_fetch import CACHE_DIR

REPO = Path(__file__).resolve().parents[2]
SPEC_PATH = REPO / "docs" / "world_atlas_spec.json"
NYCHA_PATH = REPO / "pipeline" / "dl_research" / "nycha_boundaries.json"
CENSUS_COUNTIES = REPO / "pipeline" / "dl_census" / "cb_2023_us_county_500k.shp"
UTM = "EPSG:32618"
WGS = "EPSG:4326"
PROJECTED_CACHE = CACHE_DIR / "atlas_projected_v2.pkl"
FACES_CACHE = CACHE_DIR / "atlas_faces_v2.pkl"

# Context land outside NYC / NJOGIS coverage (generalised census shoreline).
CONTEXT_COUNTIES = {("36", "119"): "Westchester", ("36", "059"): "Nassau"}

ROAD_CLASSES = ("local", "arterial", "expressway", "bridge", "tunnel", "ramp")
MAJOR_BRIDGE_TOKENS = ("BRIDGE", " BRG", "BR APPR", "EXPWY", "EXPRESSWAY", "PKWY", "PARKWAY", "HWY", "HIGHWAY", "THRUWAY", "FDR", "VIADUCT")


# ---------------------------------------------------------------------------
# projection helpers
# ---------------------------------------------------------------------------

def to_utm(lons: np.ndarray, lats: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    xs, ys = crs_transform(WGS, UTM, list(map(float, lons)), list(map(float, lats)))
    return np.asarray(xs), np.asarray(ys)


def to_wgs(xs: np.ndarray, ys: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    lo, la = crs_transform(UTM, WGS, list(map(float, xs)), list(map(float, ys)))
    return np.asarray(lo), np.asarray(la)


def _xy_fn_to_utm(coords: np.ndarray) -> np.ndarray:
    if len(coords) == 0:
        return coords
    x, y = to_utm(coords[:, 0], coords[:, 1])
    return np.column_stack([x, y])


def _xy_fn_to_wgs(coords: np.ndarray) -> np.ndarray:
    if len(coords) == 0:
        return coords
    x, y = to_wgs(coords[:, 0], coords[:, 1])
    return np.column_stack([x, y])


def project_geoms(geoms: list[Any]) -> list[Any]:
    arr = np.empty(len(geoms), dtype=object)
    arr[:] = geoms
    return list(shapely.transform(arr, _xy_fn_to_utm))


def unproject_geom(g: Any) -> Any:
    return shapely.transform(g, _xy_fn_to_wgs)


def latlon_to_utm(lat: float, lon: float) -> tuple[float, float]:
    x, y = to_utm(np.array([lon]), np.array([lat]))
    return float(x[0]), float(y[0])


# ---------------------------------------------------------------------------
# data loading
# ---------------------------------------------------------------------------

@dataclass
class AtlasData:
    boroughs: dict[str, Any]
    nyc_land: Any
    nj_land: Any
    ctx_land: Any
    land: Any
    road_geoms: list[LineString]
    road_class: np.ndarray
    road_region: np.ndarray
    road_name: list[str]
    rail_geoms: list[LineString]
    snap_extra_geoms: list[LineString] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)


def _read_fc(name: str) -> list[dict[str, Any]]:
    doc = json.loads((CACHE_DIR / f"{name}.geojson").read_text(encoding="utf-8"))
    return [f for f in doc["features"] if f.get("geometry")]


def _lion_class(p: dict[str, Any]) -> str:
    rw = str(p.get("RW_TYPE") or "").strip()
    name = str(p.get("Street") or "").upper()
    if rw == "2":
        return "expressway"
    if rw == "4":
        return "tunnel"
    if rw == "9":
        return "ramp"
    if rw == "3" and any(t in name for t in MAJOR_BRIDGE_TOKENS):
        return "bridge"
    try:
        width = float(p.get("StreetWidth_Min") or 0)
    except (TypeError, ValueError):
        width = 0.0
    lanes = str(p.get("Number_Total_Lanes") or "").strip()
    if width >= 60 or (lanes.isdigit() and int(lanes) >= 5):
        return "arterial"
    return "local"


def _nj_class(p: dict[str, Any]) -> str:
    rc = str(p.get("ROADCLASS") or "")
    name = str(p.get("PRIMENAME") or "").upper()
    if rc == "S1100":
        return "bridge" if "BRIDGE" in name else "expressway"
    if rc == "S1630":
        return "ramp"
    if rc == "S1200":
        return "bridge" if "BRIDGE" in name else "arterial"
    return "local"


def _context_land() -> Any:
    import shapefile  # pyshp

    out = []
    r = shapefile.Reader(str(CENSUS_COUNTIES))
    for sr in r.iterShapeRecords():
        rec = sr.record.as_dict()
        if (rec["STATEFP"], rec["COUNTYFP"]) in CONTEXT_COUNTIES:
            out.append(shape(sr.shape.__geo_interface__))
    return unary_union(project_geoms(out)).buffer(0) if out else Polygon()


def load_atlas_data(*, refresh: bool = False, log=print) -> AtlasData:
    if PROJECTED_CACHE.is_file() and not refresh:
        with PROJECTED_CACHE.open("rb") as fh:
            return pickle.load(fh)
    t0 = time.time()
    boro_feats = _read_fc("borough_boundaries")
    boroughs = {}
    for f in boro_feats:
        nm = f["properties"].get("BoroName") or f["properties"].get("boro_name")
        boroughs[str(nm)] = project_geoms([shape(f["geometry"])])[0].buffer(0)
    nyc_land = unary_union(list(boroughs.values())).buffer(0)
    nj_feats = _read_fc("nj_land")
    nj_land = unary_union(project_geoms([shape(f["geometry"]) for f in nj_feats])).buffer(0)
    ctx = _context_land().difference(nyc_land.buffer(5)).buffer(0)
    land = unary_union([nyc_land, nj_land, ctx]).buffer(0)
    log(f"  land projected in {time.time() - t0:.1f}s")

    lion = _read_fc("lion_roads")
    nj = _read_fc("nj_roads")
    geoms = [shape(f["geometry"]) for f in lion] + [shape(f["geometry"]) for f in nj]
    cls = [_lion_class(f["properties"]) for f in lion] + [_nj_class(f["properties"]) for f in nj]
    reg = ["nyc"] * len(lion) + ["nj"] * len(nj)
    names = [str(f["properties"].get("Street") or "").strip() for f in lion] + [str(f["properties"].get("PRIMENAME") or "").strip() for f in nj]
    flat: list[LineString] = []
    fcls, freg, fname = [], [], []
    for g, c, r, n in zip(geoms, cls, reg, names):
        parts = list(g.geoms) if g.geom_type == "MultiLineString" else [g]
        for p in parts:
            if p.length > 0:
                flat.append(p)
                fcls.append(c)
                freg.append(r)
                fname.append(n)
    road_geoms = project_geoms(flat)
    rail_raw = [shape(f["geometry"]) for f in _read_fc("lion_rail") if str(f["properties"].get("FeatureTyp")) == "1"]
    rail_flat = []
    for g in rail_raw:
        rail_flat.extend(list(g.geoms) if g.geom_type == "MultiLineString" else [g])
    rail_geoms = project_geoms(rail_flat)
    extra_flat = []
    for f in _read_fc("lion_snap_extra"):
        g = shape(f["geometry"])
        extra_flat.extend(list(g.geoms) if g.geom_type == "MultiLineString" else [g])
    snap_extra = project_geoms([g for g in extra_flat if g.length > 0])
    data = AtlasData(boroughs=boroughs, nyc_land=nyc_land, nj_land=nj_land, ctx_land=ctx, land=land,
                     road_geoms=road_geoms, road_class=np.asarray(fcls), road_region=np.asarray(freg),
                     road_name=fname, rail_geoms=rail_geoms, snap_extra_geoms=snap_extra,
                     meta={"crs": UTM, "built_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    log(f"  {len(road_geoms)} road lines, {len(rail_geoms)} rail lines projected in {time.time() - t0:.1f}s")
    with PROJECTED_CACHE.open("wb") as fh:
        pickle.dump(data, fh, protocol=pickle.HIGHEST_PROTOCOL)
    return data


# ---------------------------------------------------------------------------
# block faces
# ---------------------------------------------------------------------------

def snap_lines(data: AtlasData) -> list[Any]:
    """Every line a zone edge may follow: real LION / NJOGIS roads (not tunnels),
    LION constructed paths / driveways / step streets / alleys, LION rail, shoreline."""
    keep = [g for g, c in zip(data.road_geoms, data.road_class) if c != "tunnel"]
    shore = []
    for poly in (data.nyc_land, data.nj_land):
        b = poly.boundary
        shore.extend(list(b.geoms) if hasattr(b, "geoms") else [b])
    return keep + list(data.snap_extra_geoms) + list(data.rail_geoms) + shore


def build_faces(data: AtlasData, windows: list[Any], *, refresh: bool = False, log=print) -> list[Polygon]:
    """Polygonise snap lines inside the union of ``windows`` into land block faces."""
    if FACES_CACHE.is_file() and not refresh:
        with FACES_CACHE.open("rb") as fh:
            return pickle.load(fh)
    t0 = time.time()
    lines = snap_lines(data)
    tree = STRtree(lines)
    region = unary_union(windows)
    idx = tree.query(region)
    sub = [lines[i] for i in idx]
    log(f"  polygonising {len(sub)} snap lines ...")
    noded = unary_union(sub)
    faces = []
    land_nyc_nj = unary_union([data.nyc_land, data.nj_land])
    land_tree_geom = prep(land_nyc_nj)
    for poly in polygonize(noded):
        if poly.area < 150 or poly.area > 2.5e6:
            continue
        if not land_tree_geom.contains(poly.representative_point()):
            continue
        faces.append(poly)
    log(f"  {len(faces)} land faces in {time.time() - t0:.1f}s")
    with FACES_CACHE.open("wb") as fh:
        pickle.dump(faces, fh, protocol=pickle.HIGHEST_PROTOCOL)
    return faces


# ---------------------------------------------------------------------------
# zone growth
# ---------------------------------------------------------------------------

def mrr_dims(g: Any) -> tuple[float, float]:
    """(short, long) side of the minimum rotated rectangle, metres."""
    r = shapely.minimum_rotated_rectangle(g)
    if r.geom_type != "Polygon":
        return (0.0, float(g.length))
    c = list(r.exterior.coords)
    a = math.dist(c[0], c[1])
    b = math.dist(c[1], c[2])
    return (min(a, b), max(a, b))


def load_spec(path: Path = SPEC_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def load_nycha() -> dict[str, Any]:
    raw = json.loads(NYCHA_PATH.read_text(encoding="utf-8"))
    out: dict[str, list[Any]] = {}
    for f in raw:
        out.setdefault(str(f["developmen"]).upper(), []).append(shape(f["the_geom"]))
    return {k: project_geoms([unary_union(v)])[0].buffer(0) for k, v in out.items()}


def corridor_centerlines(data: AtlasData, guide: LineString, streets: list[str], *, reach: float = 150.0) -> Any:
    """Real LION centerlines of the named corridor streets that follow ``guide``."""
    want = {s.upper() for s in streets}
    tree = STRtree(data.road_geoms)
    L = guide.length
    out = []
    for i in tree.query(guide.buffer(reach)):
        if data.road_name[i].upper() not in want or data.road_class[i] == "tunnel":
            continue
        g = data.road_geoms[i]
        t = guide.project(g.centroid)
        if -60.0 <= t <= L + 60.0 and g.distance(guide) <= reach:
            out.append(g)
    return unary_union(out) if out else guide


def zone_seed_geometry(z: dict[str, Any], nycha: dict[str, Any], data: AtlasData | None = None) -> tuple[str, Any, Point]:
    a = z["anchor"]
    if "corridor_latlon" in a:
        pts = [latlon_to_utm(la, lo) for la, lo in a["corridor_latlon"]]
        line = LineString(pts)
        geom = corridor_centerlines(data, line, a.get("corridor_streets") or []) if data is not None else line
        return "corridor", geom, line.interpolate(0.5, normalized=True)
    if "nycha" in a:
        geoms = []
        for nm in a["nycha"]:
            if nm.upper() not in nycha:
                raise KeyError(f"{z['id']}: NYCHA development {nm!r} not in {NYCHA_PATH.name}")
            geoms.append(nycha[nm.upper()])
        g = unary_union(geoms)
        return "nycha", g, g.centroid
    la, lo = a["latlon"]
    p = Point(latlon_to_utm(la, lo))
    return "point", p, p


@dataclass
class ZoneResult:
    zid: str
    ztype: str
    faces: list[int]
    polygon: Any = None
    anchor: Any = None
    seed_kind: str = ""
    flags: list[str] = field(default_factory=list)
    parcel_lines: Any = None
    seed_faces: list[int] = field(default_factory=list)
    metrics: dict[str, Any] = field(default_factory=dict)


def _limits(spec: dict[str, Any], ztype: str) -> dict[str, float]:
    st = spec["size_targets_m"]
    if ztype == "turf":
        return {"max": float(st["turf"]["max_span"]), "target_min": 285.0, "min": float(st["turf"]["min_span"]), "max_face": 330.0,
                "superblock": float(st["turf"].get("superblock_max_span", st["turf"]["max_span"])),
                "parcel_core": float(st["turf"].get("parcel_core_max_span", st["turf"]["max_span"]))}
    if ztype == "safe_zone":
        return {"max": float(st["safe_zone"]["max_span"]), "target_min": 650.0, "min": float(st["safe_zone"]["min_span"]), "max_face": 700.0}
    return {"max": float(st["hub"]["max_span"]), "target_min": 0.0, "min": 0.0, "max_face": 320.0}


def _wgs_bbox(g: Any, pad: float = 150.0) -> tuple[float, float, float, float]:
    minx, miny, maxx, maxy = g.buffer(pad).bounds
    lo, la = to_wgs(np.array([minx, maxx]), np.array([miny, maxy]))
    return (round(float(lo[0]), 6), round(float(la[0]), 6), round(float(lo[1]), 6), round(float(la[1]), 6))


def load_parcel_layer(kind: str, zid: str, around: Any, log=print) -> list[Any]:
    """MapPLUTO lots ('lots') or building footprints ('buildings') around a face, projected."""
    from src.gis import world_atlas_fetch as wf

    bbox = _wgs_bbox(around)
    path = (wf.fetch_bbox_lots if kind == "lots" else wf.fetch_bbox_buildings)(zid, bbox, log=log)
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    geoms = [shape(f["geometry"]) for f in doc["features"] if f.get("geometry")]
    return [g.buffer(0) for g in project_geoms(geoms)]


def split_face_by_parcels(face: Polygon, lots: list[Any]) -> tuple[list[Polygon], Any]:
    """Split a street-bounded face along MapPLUTO tax-lot boundaries (lots are never cut)."""
    inside = [l for l in lots if l.intersects(face)]
    cut = [l.boundary.intersection(face.buffer(0.5)) for l in inside]
    noded = unary_union([face.boundary] + cut)
    subs = [g for g in polygonize(noded) if g.area > 20 and g.representative_point().within(face)]
    lot_lines = unary_union(cut).intersection(face.buffer(-0.5)) if cut else LineString()
    return subs, lot_lines


def split_face_by_footprint_gaps(face: Polygon, buildings: list[Any], *, step: float = 3.0) -> tuple[list[Polygon], Any]:
    """Split a single-lot campus face along the open gaps between its building footprints.

    Every building gets the part of the face nearer to it than to any other building
    (a Voronoi territory of its sampled outline), so the split lines run down the middle
    of the walkways and lawns between buildings and never through one."""
    blds = []
    for g in buildings:
        if not g.intersects(face):
            continue
        g = g.intersection(face)
        for part in getattr(g, "geoms", [g]):
            if isinstance(part, Polygon) and part.area > 20.0:
                blds.append(part)
    if len(blds) < 2:
        return [face], LineString()
    pts, owner_ids = [], []
    for k, b in enumerate(blds):
        ring = shapely.segmentize(b.exterior, step)
        xy = np.asarray(ring.coords)[:-1]
        pts.extend(map(tuple, xy))
        owner_ids.extend([k] * len(xy))
    xy_all = np.round(np.asarray(pts), 2)
    _, first = np.unique(xy_all, axis=0, return_index=True)
    first = np.sort(first)
    owner_ids = [owner_ids[i] for i in first]
    mp = shapely.MultiPoint(xy_all[first])
    cells = shapely.voronoi_polygons(mp, extend_to=face.buffer(50), ordered=True)
    per = [[] for _ in blds]
    for k, c in zip(owner_ids, cells.geoms):
        per[k].append(c)
    occupied = unary_union(blds)
    subs = []
    for k, b in enumerate(blds):
        terr = unary_union(per[k]).intersection(face).difference(occupied)
        piece = unary_union([terr, b]).buffer(0)
        for part in getattr(piece, "geoms", [piece]):
            if isinstance(part, Polygon) and part.area > 20.0:
                subs.append(part)
    covered = unary_union(subs)
    rest = face.difference(covered)
    for part in getattr(rest, "geoms", [rest]):
        if isinstance(part, Polygon) and part.area > 20.0:
            subs.append(part)
    gap_lines = unary_union([s.boundary for s in subs]).intersection(face.buffer(-0.5))
    return subs, gap_lines


def buildings_cut(poly: Any, buildings: list[Any]) -> int:
    n = 0
    b = poly.boundary
    for g in buildings:
        if g.intersects(b) and g.intersection(poly).area > 2.0 and g.difference(poly).area > 2.0:
            n += 1
    return n


def build_zones(data: AtlasData, spec: dict[str, Any] | None = None, *, refresh: bool = False, log=print) -> tuple[dict[str, ZoneResult], list[Polygon]]:
    spec = spec or load_spec()
    nycha = load_nycha()
    zones = spec["zones"]
    seeds = {z["id"]: zone_seed_geometry(z, nycha, data) for z in zones}
    windows = [box(*seeds[z["id"]][1].buffer(1600 if z["type"] != "safe_zone" else 2200).bounds) for z in zones]
    faces = list(build_faces(data, windows, refresh=refresh, log=log))
    # parcel-split zones: replace the anchor's oversize superblock face with its tax-lot pieces
    parcel_info: dict[str, dict[str, Any]] = {}
    tmp_tree = STRtree(faces)
    tlim = _limits(spec, "turf")
    turf_st = spec["size_targets_m"]["turf"]
    split_modes = [(zid, "lots") for zid in turf_st.get("parcel_split_zones", [])]
    split_modes += [(zid, "footprint_gaps") for zid in turf_st.get("footprint_gap_split_zones", [])]
    for zid, mode in split_modes:
        anchor = seeds[zid][2]
        region = anchor.buffer(650)
        # every oversize street-bounded face within reach of the core is split on tax-lot
        # lines, or (single-lot campuses) along the gaps between building footprints
        big = [int(i) for i in tmp_tree.query(anchor.buffer(450)) if mrr_dims(faces[int(i)])[1] > tlim["max"]]
        if not big:
            parcel_info[zid] = {"split": False, "mode": mode}
            continue
        cutters = load_parcel_layer("lots" if mode == "lots" else "buildings", zid, region, log=log)
        info = {"split": True, "mode": mode, "faces_split": [], "lot_lines": [], "region": region}
        for fi in big:
            face = faces[fi]
            if mode == "lots":
                subs, lot_lines = split_face_by_parcels(face, cutters)
            else:
                subs, lot_lines = split_face_by_footprint_gaps(face, cutters)
            info["faces_split"].append({"span": [round(v, 1) for v in mrr_dims(face)], "pieces": len(subs),
                                        "largest_piece_span": [round(v, 1) for v in mrr_dims(max(subs, key=lambda g: g.area))] if subs else None})
            if not lot_lines.is_empty:
                info["lot_lines"].append(lot_lines)
            if len(subs) > 1:
                faces[fi] = subs[0]
                faces.extend(subs[1:])
        info["lot_lines"] = unary_union(info["lot_lines"]) if info["lot_lines"] else LineString()
        parcel_info[zid] = info
        tmp_tree = STRtree(faces)
    ftree = STRtree(faces)
    owner = np.full(len(faces), -1, dtype=int)
    results: dict[str, ZoneResult] = {}
    order = [z["id"] for z in zones]
    zmeta = {z["id"]: z for z in zones}

    # 1) seed claims (roster order wins ties)
    for k, z in enumerate(zones):
        zid = z["id"]
        kind, g, anchor = seeds[zid]
        res = ZoneResult(zid=zid, ztype=z["type"], faces=[], anchor=anchor, seed_kind=kind)
        lim = _limits(spec, z["type"])
        if zid in parcel_info:
            pi = parcel_info[zid]
            res.metrics["parcel_split"] = {"split": pi.get("split", False), "mode": pi.get("mode"), "faces_split": len(pi.get("faces_split", [])),
                                           "lot_pieces": sum(f["pieces"] for f in pi.get("faces_split", [])),
                                           "largest_split_face_span": max((f["span"] for f in pi.get("faces_split", [])), key=lambda v: v[1], default=None)}
            res.parcel_lines = parcel_info[zid].get("lot_lines")
        cand = ftree.query(g.buffer(40))
        picked: list[int] = []
        if kind == "nycha":
            for i in cand:
                f = faces[i]
                inter = f.intersection(g).area
                if inter >= 0.30 * f.area:
                    picked.append(int(i))
            if not picked:  # development smaller than one face: take its best face
                best = max(cand, key=lambda i: faces[i].intersection(g).area, default=None)
                if best is not None and faces[best].intersection(g).area > 0:
                    picked.append(int(best))
            # superblock campus wider than the turf contract: keep the faces nearest
            # the campus centre while the seed still fits the max span
            if len(picked) > 1 and mrr_dims(unary_union([faces[i] for i in picked]))[1] > lim["max"]:
                picked.sort(key=lambda i: faces[i].centroid.distance(anchor))
                keep = [picked[0]]
                for i in picked[1:]:
                    if mrr_dims(unary_union([faces[j] for j in keep + [i]]))[1] <= lim["max"]:
                        keep.append(i)
                picked = keep
                res.flags.append("campus_trimmed_to_max_span")
        elif kind == "corridor":
            band = g.buffer(3.0)
            for i in cand:
                f = faces[i]
                if mrr_dims(f)[1] > lim["max_face"]:
                    continue
                if f.boundary.intersection(band).length >= 30:
                    picked.append(int(i))
        if not picked:
            hit = [int(i) for i in ftree.query(anchor, predicate="intersects")]
            if not hit:
                near = ftree.query_nearest(anchor, max_distance=300)
                hit = [int(near[0])] if len(near) else []
            picked = hit[:1]
        for i in picked:
            if owner[i] == -1:
                owner[i] = k
                res.faces.append(i)
        res.seed_faces = list(res.faces)
        if not res.faces:
            res.flags.append("no_seed_face")
        results[zid] = res

    # 2) round-robin growth for turfs + safe zones (hubs stay corridor strips)
    active = [zid for zid in order if zmeta[zid]["type"] != "hub" and results[zid].faces]
    def zone_max(zid: str) -> float:
        lim = _limits(spec, zmeta[zid]["type"])
        if zid in parcel_info and parcel_info[zid].get("split"):
            return lim["parcel_core"]
        return lim["max"]

    for zid in active:
        u = unary_union([faces[i] for i in results[zid].faces])
        if mrr_dims(u)[1] > zone_max(zid) + 1:
            results[zid].flags.append("seed_exceeds_max_span")
    unions = {zid: unary_union([faces[i] for i in results[zid].faces]) for zid in active}
    grow = [zid for zid in active if "seed_exceeds_max_span" not in results[zid].flags]
    while grow:
        nxt = []
        for zid in grow:
            k = order.index(zid)
            lim = _limits(spec, zmeta[zid]["type"])
            U = unions[zid]
            if mrr_dims(U)[0] >= lim["target_min"]:
                continue
            anchor = results[zid].anchor
            cands = [int(i) for i in ftree.query(U.buffer(2.0)) if owner[int(i)] == -1]
            scored = []
            for i in cands:
                f = faces[i]
                if f.boundary.intersection(U.buffer(1.0)).length < 8:
                    continue
                scored.append((f.centroid.distance(anchor), i))
            scored.sort()
            added = False
            for _, i in scored:
                cu = unary_union([U, faces[i]])
                if mrr_dims(cu)[1] <= zone_max(zid):
                    owner[i] = k
                    results[zid].faces.append(i)
                    unions[zid] = cu
                    added = True
                    break
            if added:
                nxt.append(zid)
        grow = nxt

    # 2b) turfs still under the minimum span: add one adjacent street block (or two) that
    #     lands them inside [min, max]
    for zid in active:
        if zmeta[zid]["type"] != "turf" or "seed_exceeds_max_span" in results[zid].flags:
            continue
        lim = _limits(spec, "turf")
        U = unions[zid]
        if mrr_dims(U)[0] >= lim["min"]:
            continue
        k = order.index(zid)
        adj = [int(i) for i in ftree.query(U.buffer(2.0)) if owner[int(i)] == -1
               and faces[int(i)].boundary.intersection(U.buffer(1.0)).length >= 8]
        best = None
        for i in adj:
            s_, l_ = mrr_dims(unary_union([U, faces[i]]))
            if s_ >= lim["min"] and l_ <= lim["max"] and (best is None or l_ < best[0]):
                best = (l_, [i])
        if best is None:
            for a_i, i in enumerate(adj):
                Ui = unary_union([U, faces[i]])
                for j in [int(j) for j in ftree.query(Ui.buffer(2.0)) if owner[int(j)] == -1 and int(j) != i]:
                    if faces[j].boundary.intersection(Ui.buffer(1.0)).length < 8:
                        continue
                    s_, l_ = mrr_dims(unary_union([Ui, faces[j]]))
                    if s_ >= lim["min"] and l_ <= lim["max"] and (best is None or l_ < best[0]):
                        best = (l_, [i, j])
        if best is not None:
            for i in best[1]:
                owner[i] = k
                results[zid].faces.append(i)
            unions[zid] = unary_union([U] + [faces[i] for i in best[1]])
            results[zid].flags.append(f"expanded_{len(best[1])}_block")
            continue
        # trade: add one adjacent block, drop one non-seed block at the far end
        cur = list(results[zid].faces)
        core_face = min(results[zid].seed_faces or cur, key=lambda x: faces[x].distance(results[zid].anchor))
        trade = None
        for i in adj:
            for j in cur:
                if j == core_face:
                    continue
                g = unary_union([faces[x] for x in cur if x != j] + [faces[i]])
                if isinstance(g, MultiPolygon):
                    continue
                s_, l_ = mrr_dims(g)
                if s_ >= lim["min"] and l_ <= lim["max"] and (trade is None or g.area > trade[0]):
                    trade = (g.area, i, j, g)
        if trade is not None:
            _, i, j, g = trade
            results[zid].faces.remove(j)
            owner[j] = -1
            results[zid].faces.append(i)
            owner[i] = k
            unions[zid] = g
            results[zid].flags.append("expanded_1_block_traded_1")
        else:
            # last resort: one adjacent block within 2% of max_span (real block depths can
            # make every two-row combination land a few metres over the cap)
            tol = None
            for i in adj:
                s_, l_ = mrr_dims(unary_union([U, faces[i]]))
                if s_ >= lim["min"] and l_ <= lim["max"] * 1.02 and (tol is None or l_ < tol[0]):
                    tol = (l_, i)
            if tol is not None:
                owner[tol[1]] = k
                results[zid].faces.append(tol[1])
                unions[zid] = unary_union([U, faces[tol[1]]])
                results[zid].flags.append("expanded_1_block_within_2pct_of_max")
            else:
                results[zid].flags.append("no_block_fits_min_span")

    # 3) hub strips: cap length by trimming faces farthest from the corridor midpoint
    for zid in order:
        if zmeta[zid]["type"] != "hub":
            continue
        lim = _limits(spec, "hub")
        res = results[zid]
        while len(res.faces) > 1 and mrr_dims(unary_union([faces[i] for i in res.faces]))[1] > lim["max"]:
            far = max(res.faces, key=lambda i: faces[i].centroid.distance(res.anchor))
            res.faces.remove(far)
            owner[far] = -1

    # 4) final polygons (holes filled only where the hole is unclaimed street-bounded land)
    for zid in order:
        res = results[zid]
        if not res.faces:
            continue
        u = unary_union([faces[i] for i in res.faces]).buffer(0.05, join_style="mitre").buffer(-0.05, join_style="mitre")
        polys = list(u.geoms) if isinstance(u, MultiPolygon) else [u]
        filled = []
        for p in polys:
            holes = [h for h in p.interiors if Polygon(h).area < 20000]
            keep = [h for h in p.interiors if Polygon(h).area >= 20000]
            filled.append(Polygon(p.exterior, keep))
            if holes:
                res.flags.append(f"filled_{len(holes)}_holes")
        u = unary_union(filled)
        if isinstance(u, MultiPolygon):
            main = min(u.geoms, key=lambda g: g.distance(res.anchor) - 1e-9 * g.area)
            dropped = [i for i in res.faces if not faces[i].representative_point().within(main.buffer(0.5))]
            for i in dropped:
                res.faces.remove(i)
                owner[i] = -1
            res.flags.append(f"dropped_{len(dropped)}_detached_faces")
            u = main
        res.polygon = u
        lim = _limits(spec, zmeta[zid]["type"])
        s, l = mrr_dims(u)
        if zmeta[zid]["type"] == "turf":
            if zid in parcel_info and parcel_info[zid].get("split"):
                if l > lim["parcel_core"] + 1:
                    res.flags.append("over_parcel_core_span")
                blds = load_parcel_layer("buildings", zid, parcel_info[zid]["region"], log=log)
                res.metrics["buildings_cut_by_boundary"] = buildings_cut(u, blds)
            elif l > lim["superblock"] + 1:
                res.flags.append("over_superblock_cap")
            elif l > lim["max"] + 1 and "seed_exceeds_max_span" in res.flags:
                res.flags.append("superblock_exception")
            elif l > lim["max"] * 1.02 + 1:
                res.flags.append("over_max_span")
            if s < lim["min"] - 1:
                res.flags.append("under_min_span")
        elif zmeta[zid]["type"] == "safe_zone":
            if l > lim["max"] + 1:
                res.flags.append("over_max_span")
            if s < lim["min"] - 1:
                res.flags.append("under_min_span")
    return results, faces


def snap_coverage(poly: Any, snap_tree: STRtree, snap_geoms: list[Any], tol: float = 0.75) -> float:
    """Fraction of the zone boundary length that lies on a real snap line (road / rail / shore)."""
    b = poly.boundary
    near = [snap_geoms[i] for i in snap_tree.query(b.buffer(tol))]
    if not near:
        return 0.0
    on = b.intersection(unary_union(near).buffer(tol)).length
    return float(on / b.length) if b.length else 0.0


def zone_summary(data: AtlasData, results: dict[str, ZoneResult], spec: dict[str, Any]) -> list[dict[str, Any]]:
    snaps = snap_lines(data)
    tree = STRtree(snaps)
    out = []
    zmeta = {z["id"]: z for z in spec["zones"]}
    for zid, res in results.items():
        p = res.polygon
        s, l = mrr_dims(p)
        cov = snap_coverage(p, tree, snaps)
        cov_parcel = None
        if res.parcel_lines is not None and not res.parcel_lines.is_empty:
            extra = list(snaps) + [res.parcel_lines]
            cov_parcel = snap_coverage(p, STRtree(extra), extra)
        minx, miny, maxx, maxy = p.bounds
        c = p.centroid
        lon, lat = to_wgs(np.array([c.x]), np.array([c.y]))
        out.append({"n": zmeta[zid]["n"], "id": zid, "type": res.ztype, "seed": res.seed_kind, "faces": len(res.faces),
                    "area_m2": round(p.area, 1), "span_short_m": round(s, 1), "span_long_m": round(l, 1),
                    "bbox_m": [round(maxx - minx, 1), round(maxy - miny, 1)],
                    "centroid_latlon": [round(float(lat[0]), 6), round(float(lon[0]), 6)],
                    "snap_coverage": round(cov, 4),
                    "snap_coverage_incl_parcel_lines": round(cov_parcel, 4) if cov_parcel is not None else None,
                    "metrics": res.metrics, "flags": res.flags})
    return out


def zones_geojson(results: dict[str, ZoneResult], spec: dict[str, Any], summary: list[dict[str, Any]]) -> dict[str, Any]:
    zmeta = {z["id"]: z for z in spec["zones"]}
    summ = {s["id"]: s for s in summary}
    feats = []
    for zid, res in results.items():
        g = unproject_geom(res.polygon)
        g = shapely.set_precision(g, 1e-6)
        z = zmeta[zid]
        feats.append({"type": "Feature", "geometry": mapping(g),
                      "properties": {"n": z["n"], "id": zid, "group": z["group"], "type": z["type"], "map_label": z["map_label"],
                                     **{k: summ[zid][k] for k in ("span_short_m", "span_long_m", "area_m2", "snap_coverage", "flags")}}})
    feats.sort(key=lambda f: f["properties"]["n"])
    return {"type": "FeatureCollection", "name": "project_rome_world_zones", "crs_note": "EPSG:4326; built in EPSG:32618 from LION/NJOGIS faces",
            "features": feats}
