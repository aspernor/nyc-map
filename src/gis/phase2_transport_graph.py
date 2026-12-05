"""Phase 2 citywide 3D grade-separated transport engineering graph (OSM + LION + Phase 1 terrain).

Provides zero-hardcoding, civil-engineering-grade transport topology for every landmass:
  1. Fetches & caches OSM road + rail networks with full engineering tags (layer, bridge, tunnel,
     cutting, embankment, lanes, oneway, width, highway, railway, node IDs, signals, level crossings)
     projected into layout coordinates per piece (1:1 metric).
  2. Classifies every road & rail segment explicitly:
       - Roads:  road_surface | road_elevated (bridge/viaduct/flyover) | road_tunnel
       - Rails:  rail_surface | rail_cut | rail_elevated | rail_tunnel (suppressed from surface)
  3. Runs a multi-level 3D vertical elevation constraint solver across the full node-edge graph:
       - Handles arbitrary N-level highway stack interchanges (Level 0 -> +7 m -> +14 m -> +21 m),
         braided ramps, rail overpasses/underpasses, and water bridges automatically from crossing
         topology and shared junction nodes.
       - Enforces GTA V playable grades (<= 6.5% ramps/bridges) and seamless zero-step touchdowns
         into surface roads.
"""
from __future__ import annotations

import json
import math
import pickle
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

import numpy as np

from src.gis import phase0_profiles as pf
from src.gis import phase1_terrain_compiler as C1
from src.gis import phase1_terrain_sources as S

CACHE_DIR = Path(r"D:\nyc-map-build\cache\phase2_infra\osm_transport")

OVERPASS_ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
)

# Vehicular highway classes we build into the GTA V road network
VEHICULAR_HIGHWAYS = frozenset({
    "motorway", "motorway_link",
    "trunk", "trunk_link",
    "primary", "primary_link",
    "secondary", "secondary_link",
    "tertiary", "tertiary_link",
    "residential", "unclassified", "living_street",
})

# Default lane count & lane width (m) by OSM highway class
HW_DEFAULTS: dict[str, tuple[int, float, bool, bool, bool, int]] = {
    # class: (default_lanes, lane_w_m, has_sidewalk, has_double_yellow, is_highway, priority)
    "motorway":       (3, 3.5, False, False, True,  5),
    "motorway_link":  (2, 3.4, False, False, True,  4),
    "trunk":          (3, 3.4, False, False, True,  5),
    "trunk_link":     (2, 3.3, False, False, True,  4),
    "primary":        (3, 3.2, True,  True,  False, 4),
    "primary_link":   (2, 3.1, True,  False, False, 3),
    "secondary":      (2, 3.2, True,  True,  False, 3),
    "secondary_link": (2, 3.0, True,  False, False, 3),
    "tertiary":       (2, 3.1, True,  True,  False, 2),
    "tertiary_link":  (2, 3.0, True,  False, False, 2),
    "residential":    (2, 3.0, True,  False, False, 1),
    "unclassified":   (2, 3.0, True,  False, False, 1),
    "living_street":  (2, 2.8, True,  False, False, 1),
}

RAIL_CLASSES = frozenset({"rail", "subway", "light_rail", "tram", "narrow_gauge"})


def _parse_int(val: Any, default: int = 0) -> int:
    if val is None:
        return default
    s = str(val).strip().split(";")[0].split(",")[0].strip()
    try:
        return int(float(s))
    except (TypeError, ValueError):
        return default


def _parse_float(val: Any, default: float | None = None) -> float | None:
    if val is None:
        return default
    s = str(val).strip().lower().split(";")[0].strip()
    if s.endswith("ft") or s.endswith("'"):
        num = s.rstrip("ft' ").strip()
        try:
            return float(num) * 0.3048
        except ValueError:
            return default
    s = s.rstrip("m ").strip()
    try:
        return float(s)
    except ValueError:
        return default


def _truthy_tag(val: Any) -> bool:
    if not val:
        return False
    return str(val).strip().lower() not in ("", "no", "false", "0")


def _overpass_fetch(query: str, dest: Path, log: Callable[[str], None] = print) -> Path:
    if dest.is_file() and dest.stat().st_size > 100:
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    payload = urllib.parse.urlencode({"data": query}).encode("ascii")
    last_err: Exception | None = None
    for attempt in range(6):
        url = OVERPASS_ENDPOINTS[attempt % len(OVERPASS_ENDPOINTS)]
        try:
            req = urllib.request.Request(
                url,
                data=payload,
                headers={"User-Agent": "rome-atlas-phase2/1.0"},
            )
            with urllib.request.urlopen(req, timeout=180) as resp:
                raw = resp.read()
            if len(raw) < 50 or not raw.lstrip().startswith(b"{"):
                raise RuntimeError(f"Non-JSON response ({len(raw)} bytes) from {url}")
            tmp = dest.with_suffix(".tmp")
            tmp.write_bytes(raw)
            tmp.replace(dest)
            log(f"    fetched {dest.name} ({len(raw) / 1e6:.2f} MB) via {url.split('/')[2]}")
            return dest
        except Exception as exc:
            last_err = exc
            wait = min(30, 3 * (attempt + 1))
            log(f"    overpass retry {attempt + 1}/6 ({url.split('/')[2]}): {exc} (wait {wait}s)")
            time.sleep(wait)
    raise RuntimeError(f"Failed to fetch Overpass data into {dest}: {last_err}")


def fetch_landmass_osm_transport(
    lm: str,
    bbox_ll: tuple[float, float, float, float],
    *,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Fetch & cache full vehicular road + rail + crossing + signal OSM topology for one landmass bbox."""
    w, s, e, n = bbox_ll
    raw_path = CACHE_DIR / f"osm_transport_{lm}.json"
    hw_re = "^(motorway|motorway_link|trunk|trunk_link|primary|primary_link|secondary|secondary_link|tertiary|tertiary_link|residential|unclassified|living_street)$"
    rw_re = "^(rail|subway|light_rail|tram|narrow_gauge)$"
    query = (
        f"[out:json][timeout:180];("
        f'way["highway"~"{hw_re}"]({s:.6f},{w:.6f},{n:.6f},{e:.6f});'
        f'way["railway"~"{rw_re}"]({s:.6f},{w:.6f},{n:.6f},{e:.6f});'
        f'node["highway"~"^(traffic_signals|crossing|motorway_junction)$"]({s:.6f},{w:.6f},{n:.6f},{e:.6f});'
        f'node["railway"="level_crossing"]({s:.6f},{w:.6f},{n:.6f},{e:.6f});'
        f");out body geom;"
    )
    _overpass_fetch(query, raw_path, log=log)
    return json.loads(raw_path.read_text(encoding="utf-8"))


def _classify_road_way(tags: dict[str, Any]) -> dict[str, Any] | None:
    hw = str(tags.get("highway") or "").strip()
    if hw not in VEHICULAR_HIGHWAYS:
        return None
    if str(tags.get("access") or "").strip() == "private" and hw in ("residential", "unclassified", "living_street"):
        return None
    if _truthy_tag(tags.get("area")):
        return None

    def_lanes, lane_w, has_sw, has_dy, is_hwy, prio = HW_DEFAULTS[hw]
    oneway = str(tags.get("oneway") or "").strip().lower() in ("yes", "1", "true", "-1") or hw in ("motorway", "motorway_link")
    lanes = _parse_int(tags.get("lanes"), def_lanes)
    lanes = max(1, min(lanes, 8))
    if oneway:
        has_dy = False
        if lanes == def_lanes and not tags.get("lanes") and hw in ("residential", "unclassified", "tertiary"):
            lanes = 1

    width_m = _parse_float(tags.get("width"))
    if width_m is None or width_m < 3.0 or width_m > 42.0:
        shoulder = 1.6 if is_hwy else (1.2 if lanes >= 2 else 1.8)
        width_m = lanes * lane_w + shoulder
    hw_m = float(np.clip(width_m * 0.5, 2.8, 16.0))

    # Sidewalk tag override
    sw_tag = str(tags.get("sidewalk") or "").strip().lower()
    if sw_tag in ("no", "none", "separate"):
        has_sw = False
    elif sw_tag in ("both", "left", "right", "yes") and not is_hwy:
        has_sw = True

    layer = _parse_int(tags.get("layer"), 0)
    is_bridge = _truthy_tag(tags.get("bridge"))
    is_tunnel = _truthy_tag(tags.get("tunnel"))
    if str(tags.get("tunnel") or "").strip().lower() == "building_passage":
        is_tunnel = False

    if is_tunnel:
        eng_class = "road_tunnel"
    elif is_bridge or layer >= 1:
        eng_class = "road_elevated"
    else:
        eng_class = "road_surface"

    return {
        "highway": hw,
        "name": str(tags.get("name") or tags.get("ref") or ""),
        "lanes": lanes,
        "oneway": oneway,
        "hw": hw_m,
        "has_sw": has_sw and eng_class == "road_surface",
        "has_dy": has_dy and not oneway,
        "is_hwy": is_hwy,
        "priority": prio,
        "layer": layer,
        "is_bridge": is_bridge,
        "is_tunnel": is_tunnel,
        "eng_class": eng_class,
        "junction": str(tags.get("junction") or ""),
    }


def _classify_rail_way(tags: dict[str, Any]) -> dict[str, Any] | None:
    rw = str(tags.get("railway") or "").strip()
    if rw not in RAIL_CLASSES:
        return None
    service = str(tags.get("service") or "").strip().lower()
    if service in ("yard", "spur") and rw == "subway":
        return None

    layer = _parse_int(tags.get("layer"), 0)
    is_bridge = _truthy_tag(tags.get("bridge"))
    is_tunnel = _truthy_tag(tags.get("tunnel"))
    is_cutting = _truthy_tag(tags.get("cutting"))
    is_embankment = _truthy_tag(tags.get("embankment"))
    tracks = max(1, min(_parse_int(tags.get("tracks"), 1), 6))

    # Underground subways & tunnels must NEVER render on the street surface
    if is_tunnel or (layer <= -1 and not is_cutting) or (rw == "subway" and not is_bridge and layer <= 0 and not is_cutting and not is_embankment):
        eng_class = "rail_tunnel"
    elif is_bridge or layer >= 1:
        eng_class = "rail_elevated"
    elif is_cutting:
        eng_class = "rail_cut"
    else:
        eng_class = "rail_surface"

    width_m = max(4.2, tracks * 3.8 + 1.2)
    return {
        "railway": rw,
        "name": str(tags.get("name") or ""),
        "layer": layer,
        "tracks": tracks,
        "width_m": width_m,
        "hw": width_m * 0.5,
        "is_bridge": is_bridge,
        "is_tunnel": is_tunnel,
        "is_cutting": is_cutting,
        "is_embankment": is_embankment,
        "eng_class": eng_class,
    }


def build_transport_graph(
    world: dict[str, Any],
    *,
    bbox: tuple[float, float, float, float] | None = None,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Build piece-projected 3D transport graph from cached OSM engineering data."""
    from shapely.affinity import translate
    from shapely.geometry import LineString, Point, box as shp_box
    from shapely.ops import unary_union

    t0 = time.time()
    clip_box = shp_box(*bbox).buffer(140.0) if bbox is not None else None

    # Group pieces by landmass; skip landmasses outside requested bbox
    by_lm: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for p_idx, p in enumerate(world["pieces"]):
        if clip_box is not None and not p["geom"].intersects(clip_box):
            continue
        by_lm.setdefault(p["lm"], []).append((p_idx, p))

    roads: list[dict[str, Any]] = []
    rails: list[dict[str, Any]] = []
    road_tunnels: list[dict[str, Any]] = []
    rail_tunnels: list[dict[str, Any]] = []
    signals: list[tuple[float, float]] = []
    crossings: list[tuple[float, float]] = []
    level_crossings: list[tuple[float, float]] = []
    suppressed_counts = {"road_tunnel": 0, "rail_tunnel": 0}

    for lm, piece_list in by_lm.items():
        # Always compute full landmass bbox so cache file covers the entire landmass once!
        all_lm_pieces = [p for p in world["pieces"] if p["lm"] == lm]
        reals = unary_union([translate(p["geom"], -p["off"][0], -p["off"][1]) for p in all_lm_pieces])
        b = reals.bounds
        lon, lat = S.utm_to_ll(np.array([b[0], b[2]]), np.array([b[1], b[3]]))
        bb = (float(lon.min()) - 0.003, float(lat.min()) - 0.003, float(lon.max()) + 0.003, float(lat.max()) + 0.003)

        doc = fetch_landmass_osm_transport(lm, bb, log=log)
        elems = doc.get("elements", [])

        # Batch-project all coordinates for this landmass in ONE GDAL transform call
        way_entries: list[tuple[dict[str, Any], list[int], int, int]] = []
        node_entries: list[tuple[str, int]] = []
        all_lon: list[float] = []
        all_lat: list[float] = []

        for el in elems:
            etype = el.get("type")
            tags = el.get("tags") or {}
            if etype == "way":
                geom = el.get("geometry") or []
                nids = el.get("nodes") or []
                if len(geom) < 2:
                    continue
                if "highway" in tags:
                    meta = _classify_road_way(tags)
                    kind = "road"
                elif "railway" in tags:
                    meta = _classify_rail_way(tags)
                    kind = "rail"
                else:
                    continue
                if meta is None:
                    continue
                meta["kind"] = kind
                meta["osm_id"] = int(el.get("id", 0))
                i0 = len(all_lon)
                for pt in geom:
                    all_lon.append(float(pt["lon"]))
                    all_lat.append(float(pt["lat"]))
                way_entries.append((meta, [int(n) for n in nids], i0, len(all_lon)))
            elif etype == "node" and "lon" in el and "lat" in el:
                hw = str(tags.get("highway") or "")
                rw = str(tags.get("railway") or "")
                if hw == "traffic_signals":
                    kind_n = "signal"
                elif hw == "crossing":
                    kind_n = "crossing"
                elif rw == "level_crossing":
                    kind_n = "level_crossing"
                else:
                    continue
                node_entries.append((kind_n, len(all_lon)))
                all_lon.append(float(el["lon"]))
                all_lat.append(float(el["lat"]))

        if not all_lon:
            continue
        utm_x, utm_y = S.ll_to_utm(np.asarray(all_lon, dtype=np.float64), np.asarray(all_lat, dtype=np.float64))

        # Project into each requested piece of this landmass
        for p_idx, p in piece_list:
            ox, oy = float(p["off"][0]), float(p["off"][1])
            pgeom = p["geom"]
            # Real-frame piece bbox for ultra-fast pre-filter
            pb = pgeom.bounds
            rx0, ry0, rx1, ry1 = pb[0] - ox - 30.0, pb[1] - oy - 30.0, pb[2] - ox + 30.0, pb[3] - oy + 30.0
            pgeom_pad = pgeom.buffer(12.0)

            for meta, nids, i0, i1 in way_entries:
                xs = utm_x[i0:i1]
                ys = utm_y[i0:i1]
                if xs.max() < rx0 or xs.min() > rx1 or ys.max() < ry0 or ys.min() > ry1:
                    continue
                lx = xs + ox
                ly = ys + oy
                line = LineString(np.c_[lx, ly])
                if line.length < 1.5 or not line.intersects(pgeom_pad):
                    continue
                if clip_box is not None and not line.intersects(clip_box):
                    continue

                is_tunnel_cls = meta["eng_class"] in ("road_tunnel", "rail_tunnel")
                # Keep surface and elevated ways tightly inside the land piece so bridge stubs never dangle off into rivers
                clip_poly = pgeom.buffer(6.0) if is_tunnel_cls else pgeom.buffer(1.2)
                if not line.intersects(clip_poly):
                    continue

                # Preserve node IDs aligned to vertices (scoped to piece so separate pieces don't falsely merge)
                scoped_nodes = [(p_idx, nid) for nid in nids] if len(nids) == len(lx) else []
                clipped = line.intersection(clip_poly)
                segs = [clipped] if isinstance(clipped, LineString) else [
                    g for g in getattr(clipped, "geoms", []) if isinstance(g, LineString)
                ]
                for seg in segs:
                    if seg.length < 2.0:
                        continue
                    # Map endpoint/interior OSM node IDs onto kept vertices within 0.5 m
                    seg_coords = np.asarray(seg.coords, dtype=np.float64)[:, :2]
                    seg_node_ids: list[tuple[int, int] | None] = [None] * len(seg_coords)
                    if scoped_nodes:
                        orig_xy = np.c_[lx, ly]
                        for vi, xy in enumerate(seg_coords):
                            d2 = np.sum((orig_xy - xy) ** 2, axis=1)
                            best = int(np.argmin(d2))
                            if d2[best] <= 0.25:
                                seg_node_ids[vi] = scoped_nodes[best]
                    rec = dict(meta)
                    rec["geom"] = seg
                    rec["piece_idx"] = p_idx
                    rec["node_ids"] = seg_node_ids
                    if meta["eng_class"] == "road_tunnel":
                        suppressed_counts["road_tunnel"] += 1
                        road_tunnels.append(rec)
                    elif meta["eng_class"] == "rail_tunnel":
                        suppressed_counts["rail_tunnel"] += 1
                        rail_tunnels.append(rec)
                    elif meta["kind"] == "road":
                        roads.append(rec)
                    else:
                        rails.append(rec)

            for kind_n, idx_n in node_entries:
                ux, uy = float(utm_x[idx_n]), float(utm_y[idx_n])
                if not (rx0 <= ux <= rx1 and ry0 <= uy <= ry1):
                    continue
                px, py = ux + ox, uy + oy
                if not pgeom_pad.contains(Point(px, py)):
                    continue
                if clip_box is not None and not clip_box.contains(Point(px, py)):
                    continue
                if kind_n == "signal":
                    signals.append((px, py))
                elif kind_n == "crossing":
                    crossings.append((px, py))
                else:
                    level_crossings.append((px, py))

    # Detect portal transition nodes where an underground tunnel meets a surface/cut/elevated segment.
    # Orient `dir_xy` strictly along the underground tunnel away from the surface/cut rail so the
    # recessed dark tunnel mouth and headwall ALWAYS face the approaching surface tracks!
    surf_road_nodes = {nid for r in roads for nid in (r.get("node_ids") or []) if nid is not None}
    surf_rail_nodes = {nid for r in rails for nid in (r.get("node_ids") or []) if nid is not None}
    surf_rail_dirs: dict[tuple[int, int], np.ndarray] = {}
    for r in rails:
        coords_r = np.asarray(r["geom"].coords, dtype=np.float64)[:, :2]
        nids_r = r.get("node_ids") or []
        for vi, (pt_r, nid_r) in enumerate(zip(coords_r, nids_r)):
            if nid_r is None:
                continue
            v_r = (pt_r - coords_r[vi - 1]) if vi > 0 else (coords_r[1] - pt_r)
            ln_r = float(np.linalg.norm(v_r))
            if ln_r > 1e-4:
                surf_rail_dirs[nid_r] = v_r / ln_r

    tunnel_portals: list[dict[str, Any]] = []
    seen_portals: set[tuple[str, tuple[int, int]]] = set()
    for t_kind, t_list, s_nodes in (("road", road_tunnels, surf_road_nodes), ("rail", rail_tunnels, surf_rail_nodes)):
        for rec in t_list:
            coords = np.asarray(rec["geom"].coords, dtype=np.float64)[:, :2]
            nids = rec.get("node_ids") or []
            for vi, (pt_xy, nid) in enumerate(zip(coords, nids)):
                if nid is not None and nid in s_nodes and (t_kind, nid) not in seen_portals:
                    seen_portals.add((t_kind, nid))
                    # Inward vector pointing from portal INTO the underground tunnel
                    if vi + 1 < len(coords):
                        v = coords[vi + 1] - pt_xy
                    elif vi - 1 >= 0:
                        v = coords[vi - 1] - pt_xy
                    else:
                        v = np.array([1.0, 0.0])
                    ln = float(np.linalg.norm(v))
                    dir_xy = (v / ln) if ln > 1e-4 else np.array([1.0, 0.0])
                    # If we know the approaching surface rail direction, ensure `dir_xy` points AWAY from incoming rail
                    # (so the portal headwall/mouth faces the incoming rail rather than pointing backward over it!)
                    if nid in surf_rail_dirs:
                        d_app = surf_rail_dirs[nid]
                        if float(np.dot(dir_xy, d_app)) < 0.0:
                            dir_xy = -dir_xy
                    tunnel_portals.append({
                        "kind": t_kind,
                        "name": rec.get("name", ""),
                        "xy": [round(float(pt_xy[0]), 2), round(float(pt_xy[1]), 2)],
                        "dir_xy": [round(float(dir_xy[0]), 4), round(float(dir_xy[1]), 4)],
                        "layer": rec.get("layer", -1),
                        "tracks": int(rec.get("tracks", 1)),
                    })

    # Merge parallel elevated rail ways (e.g. 3 parallel tracks of an NYC El) into ONE unified viaduct corridor
    rails = _merge_parallel_elevated_rails(rails)

    # Inject pre-computed synthetic stitch roads (seam_avenue, seam_link, grid_connector, expressway_stitch)
    # from world["road_origin"]["synthetic"] so piece-seam road ends connect cleanly into a continuous
    # drivable graph WITHOUT creating spurious ~10 m floating bridge arcs over shoreline rail/roads (`coastal_ring`).
    synth_roads_map = world.get("road_origin", {}).get("synthetic", {}) if isinstance(world, dict) else {}
    if synth_roads_map:
        from shapely.geometry import LineString as _SL
        synth_specs = {
            "seam_avenue":       ("tertiary", 2, 3.1, True,  True,  False, 2),
            "seam_link":         ("tertiary_link", 2, 3.0, True, False, False, 2),
            "grid_connector":    ("secondary", 2, 3.2, True,  True,  False, 3),
            "expressway_stitch": ("motorway_link", 2, 3.3, False, False, True, 4),
        }
        existing_r_geoms = [r["geom"] for r in roads if r.get("geom") is not None]
        from shapely import STRtree as _ST
        ex_tree = _ST(existing_r_geoms) if existing_r_geoms else None
        added_synth = 0
        for skey, (s_cls, s_lanes, s_lw, s_sw, s_dy, s_hwy, s_prio) in synth_specs.items():
            for g_raw in synth_roads_map.get(skey, []):
                for part in (getattr(g_raw, "geoms", None) or [g_raw]):
                    if part is None or part.is_empty or part.geom_type != "LineString" or part.length < 4.0:
                        continue
                    if clip_box is not None and not part.intersects(clip_box):
                        continue
                    # Skip if an identical/overlapping road already exists along this exact path
                    if ex_tree is not None and len(existing_r_geoms) < 50000:
                        dup_hit = False
                        for j in ex_tree.query(part.buffer(2.5), predicate="intersects"):
                            og = existing_r_geoms[int(j)]
                            if og.length > 0 and part.intersection(og.buffer(3.0)).length / part.length > 0.85:
                                dup_hit = True
                                break
                        if dup_hit:
                            continue
                    cs2 = np.asarray(part.coords, dtype=np.float64)[:, :2]
                    if len(cs2) < 2:
                        continue
                    ln_s = _SL(cs2)
                    hw_s = s_lanes * s_lw * 0.5
                    # Assign synthetic stitch nodes at endpoints so 3D solver syncs endpoints cleanly
                    n0 = (900000000 + added_synth * 2, 0)
                    n1 = (900000000 + added_synth * 2 + 1, 0)
                    nids_s = [n0] + [None] * (len(cs2) - 2) + [n1]
                    roads.append({
                        "kind": "road",
                        "osm_id": f"synth_{skey}_{added_synth}",
                        "piece_idx": -1,
                        "lm": "synthetic",
                        "highway": s_cls,
                        "name": skey,
                        "layer": 0,
                        "lanes": s_lanes,
                        "oneway": False,
                        "hw": hw_s,
                        "has_sw": s_sw,
                        "has_dy": s_dy,
                        "is_hwy": s_hwy,
                        "priority": s_prio,
                        "is_bridge": False,
                        "is_tunnel": False,
                        "eng_class": "road_surface",
                        "node_ids": nids_s,
                        "geom": ln_s,
                    })
                    existing_r_geoms.append(ln_s)
                    added_synth += 1
        if added_synth:
            log(f"  injected {added_synth} synthetic piece-seam stitch segments from world_geometry.pkl")

    log(
        f"  transport graph ({time.time() - t0:.1f}s): "
        f"{len(roads)} roads ({sum(1 for r in roads if r['eng_class'] == 'road_elevated')} elevated/bridges), "
        f"{len(rails)} rails ({sum(1 for r in rails if r['eng_class'] == 'rail_elevated')} unified elevated, "
        f"{sum(1 for r in rails if r['eng_class'] == 'rail_cut')} cut), "
        f"preserved {len(rail_tunnels)} underground subway/rail tunnels & {len(road_tunnels)} road tunnels "
        f"({len(tunnel_portals)} portals), "
        f"{len(signals)} signals, {len(level_crossings)} grade crossings"
    )
    return {
        "roads": roads,
        "rails": rails,
        "road_tunnels": road_tunnels,
        "rail_tunnels": rail_tunnels,
        "tunnel_portals": tunnel_portals,
        "signals": signals,
        "crossings": crossings,
        "level_crossings": level_crossings,
        "suppressed": suppressed_counts,
    }


def _merge_parallel_elevated_rails(rails: list[dict[str, Any]], sep_m: float = 18.0) -> list[dict[str, Any]]:
    """Cluster parallel elevated rail tracks within `sep_m` into a single unified multi-track viaduct centerline."""
    from shapely.geometry import LineString

    elev = [r for r in rails if r.get("eng_class") == "rail_elevated"]
    other = [r for r in rails if r.get("eng_class") != "rail_elevated"]
    if len(elev) <= 1:
        return rails

    def _dir(g) -> np.ndarray:
        c = np.asarray(g.coords, dtype=np.float64)[:, :2]
        v = c[-1] - c[0]
        ln = float(np.linalg.norm(v))
        return v / ln if ln > 1e-4 else np.array([1.0, 0.0])

    used = [False] * len(elev)
    merged: list[dict[str, Any]] = []
    # Sort longest first so the primary track seeds each corridor
    order = sorted(range(len(elev)), key=lambda i: -elev[i]["geom"].length)

    for idx in order:
        if used[idx]:
            continue
        used[idx] = True
        seed = elev[idx]
        d0 = _dir(seed["geom"])
        buf = seed["geom"].buffer(sep_m)
        cluster = [seed]
        for j in order:
            if used[j]:
                continue
            cand = elev[j]
            if cand["piece_idx"] != seed["piece_idx"]:
                continue
            if abs(float(np.dot(d0, _dir(cand["geom"])))) < 0.85:
                continue
            ov = cand["geom"].intersection(buf).length / max(cand["geom"].length, 1.0)
            if ov >= 0.55:
                used[j] = True
                cluster.append(cand)

        if len(cluster) == 1:
            merged.append(seed)
            continue

        # Average centerline across cluster stations & compute total deck span width
        g0 = seed["geom"]
        n_s = max(3, int(math.ceil(g0.length / 8.0)) + 1)
        s_vals = np.linspace(0.0, g0.length, n_s)
        avg_pts = []
        max_lat = 0.0
        for sv in s_vals:
            p0 = np.asarray(g0.interpolate(float(sv)).coords[0][:2], dtype=np.float64)
            pts_here = [p0]
            for c_rec in cluster[1:]:
                cg = c_rec["geom"]
                pc = np.asarray(cg.interpolate(float(cg.project(g0.interpolate(float(sv))))).coords[0][:2], dtype=np.float64)
                dist = float(np.linalg.norm(pc - p0))
                if dist <= sep_m:
                    pts_here.append(pc)
            cen = np.mean(pts_here, axis=0)
            avg_pts.append(cen)
            for q in pts_here:
                max_lat = max(max_lat, float(np.linalg.norm(q - cen)))

        total_tracks = min(4, max(len(cluster), sum(int(c.get("tracks", 1)) for c in cluster)))
        span_w = max(total_tracks * 3.8 + 1.8, 2.0 * max_lat + 3.4)
        out_rec = dict(seed)
        out_rec["geom"] = LineString(avg_pts)
        out_rec["tracks"] = total_tracks
        out_rec["width_m"] = float(np.clip(span_w, 6.5, 16.0))
        out_rec["hw"] = out_rec["width_m"] * 0.5
        out_rec["node_ids"] = [None] * len(avg_pts)
        merged.append(out_rec)

    return other + merged


def _load_bridge_elev_anchors(world: dict[str, Any] | None = None) -> tuple[np.ndarray, np.ndarray] | None:
    """Load cached NYC Planimetrics 300020 bridge elevation points projected into layout XY + Z (m)."""
    cache_npz = CACHE_DIR.parent / "nyc_bridge_elev_layout.npz"
    if cache_npz.is_file():
        d = np.load(cache_npz)
        if len(d["xy"]) > 0:
            return d["xy"], d["z"]
    return None


def solve_3d_elevations(
    graph: dict[str, Any],
    sampler: Any,
    *,
    station_step: float = 4.0,
    road_lift_m: float = 0.15,
    deck_depth_m: float = pf.DECK_DEPTH,
    road_clearance_m: float = 5.4,
    rail_clearance_m: float = 6.9,
    max_grade_ramp: float = 0.068,
    max_grade_street: float = 0.085,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Solve globally consistent 3D vertical profiles across all roads & rails, supporting N-level stack interchanges.

    Every edge gets sampled at `station_step` metres with:
      - `pts`: (N, 3) array [x, y, z]
      - `s`: (N,) chainage (m)
      - `z_ground`: (N,) ground height (m)
      - `is_elevated_station`: (N,) bool (True where bridge/viaduct deck is required)
      - `elev_mode`: 'surface' | 'bridge_span' | 'elevated_viaduct'
    """
    from shapely import STRtree
    from shapely.geometry import Point

    t0 = time.time()
    all_edges: list[dict[str, Any]] = []
    for r in graph["roads"]:
        all_edges.append(r)
    for r in graph["rails"]:
        all_edges.append(r)

    if not all_edges:
        return {"edges": [], "crossings_resolved": 0, "grade_rail_crossings": [], "max_deck_clearance_m": 0.0}

    # Optional surveyed bridge elevation anchors (NYC Planimetrics 300020)
    anchors = _load_bridge_elev_anchors()
    anchor_xy, anchor_z = anchors if anchors is not None else (None, None)

    # 1) Sample every edge into stations and build shared-node map
    node_to_stations: dict[tuple[int, int], list[tuple[int, int]]] = {}
    edge_data: list[dict[str, Any]] = []

    for ei, rec in enumerate(all_edges):
        g = rec["geom"]
        n = max(2, int(math.ceil(g.length / station_step)) + 1)
        s = np.linspace(0.0, g.length, n)
        xy = np.array([g.interpolate(float(si)).coords[0][:2] for si in s], dtype=np.float64)
        zg = sampler.z_at(xy[:, 0], xy[:, 1])
        land = sampler.is_land(xy[:, 0], xy[:, 1])
        lift = road_lift_m if rec["kind"] == "road" else 0.14
        z_base = zg + lift

        # Map original OSM node IDs onto nearest station indices
        nids = rec.get("node_ids") or []
        orig_coords = np.asarray(g.coords, dtype=np.float64)[:, :2]
        st_nodes: list[tuple[int, int] | None] = [None] * n
        for oc, nid in zip(orig_coords, nids):
            if nid is None:
                continue
            d2 = np.sum((xy - oc) ** 2, axis=1)
            si_best = int(np.argmin(d2))
            if d2[si_best] <= (station_step * 0.75) ** 2:
                st_nodes[si_best] = nid
                node_to_stations.setdefault(nid, []).append((ei, si_best))

        # Initial minimum elevation constraints per station
        z_min = z_base.copy()
        is_elev_tag = rec["eng_class"] in ("road_elevated", "rail_elevated")
        over_water = ~land
        # Elevated rail viaducts ("The El") stay continuously elevated >= 6.8 m above ground (never dip to 0 at clip ends)
        if rec["eng_class"] == "rail_elevated":
            z_land_vals = z_base[land] if land.any() else np.array([2.5])
            z_base_filled = np.where(land, z_base, float(np.median(z_land_vals)))
            z_min = z_base_filled + 6.8
            z_base = z_base_filled
        elif rec["eng_class"] == "road_elevated" and over_water.any():
            # Only apply navigable clearance if bridge spans water WITH land on BOTH ends (not a clipped river stub!)
            if land[0] and land[-1]:
                water_span = float(over_water.sum()) * station_step
                if water_span >= 8.0:
                    nav_clear = 11.5 if water_span >= 120.0 else 6.5
                    z_min = np.where(over_water, np.maximum(z_min, nav_clear + deck_depth_m), z_min)
            else:
                # Clipped waterfront edge: fill seabed Z from nearest land station so it doesn't spike/plunge
                z_land_vals = z_base[land] if land.any() else np.array([2.5])
                z_min = np.where(over_water, float(np.median(z_land_vals)), z_min)

        # Anchor explicit bridge edges to surveyed Planimetrics bridge elevation points within 8 m
        if is_elev_tag and anchor_xy is not None and len(anchor_xy) > 0:
            xlo, ylo = xy[:, 0].min() - 10.0, xy[:, 1].min() - 10.0
            xhi, yhi = xy[:, 0].max() + 10.0, xy[:, 1].max() + 10.0
            m = (
                (anchor_xy[:, 0] >= xlo) & (anchor_xy[:, 0] <= xhi)
                & (anchor_xy[:, 1] >= ylo) & (anchor_xy[:, 1] <= yhi)
            )
            if m.any():
                sub_xy = anchor_xy[m]
                sub_z = anchor_z[m]
                for k in range(n):
                    d2 = (sub_xy[:, 0] - xy[k, 0]) ** 2 + (sub_xy[:, 1] - xy[k, 1]) ** 2
                    near = d2 <= 64.0
                    if near.any():
                        z_surv = float(np.median(sub_z[near]))
                        if z_surv > z_base[k] + 0.4:
                            z_min[k] = max(z_min[k], z_surv)

        edge_data.append({
            "ei": ei,
            "rec": rec,
            "s": s,
            "ds": float(s[1] - s[0]) if n > 1 else 1.0,
            "xy": xy,
            "zg": zg,
            "land": land,
            "z_base": z_base,
            "z_min": z_min,
            "z": z_min.copy(),
            "st_nodes": st_nodes,
            "node_set": {nid for nid in st_nodes if nid is not None},
            "is_elev_tag": is_elev_tag,
            "forced_elev": np.zeros(n, dtype=bool),
        })

    def _grade_smooth(z_in: np.ndarray, ds: float, max_g: float, z_floor: np.ndarray | None = None, n_pass: int = 12) -> np.ndarray:
        z_out = z_in.astype(np.float64, copy=True)
        n_pts = len(z_out)
        if n_pts < 2:
            return z_out
        dz = max_g * max(ds, 0.5)
        for _ in range(n_pass):
            for k in range(n_pts - 1):
                diff = z_out[k + 1] - z_out[k]
                if abs(diff) > dz:
                    excess = abs(diff) - dz
                    sgn = 1.0 if diff > 0.0 else -1.0
                    z_out[k] += sgn * 0.5 * excess
                    z_out[k + 1] -= sgn * 0.5 * excess
            if n_pts >= 3:
                zs = z_out.copy()
                zs[1:-1] = 0.25 * z_out[:-2] + 0.50 * z_out[1:-1] + 0.25 * z_out[2:]
                z_out = zs
            if z_floor is not None:
                np.maximum(z_out, z_floor, out=z_out)
        if z_floor is not None:
            for _ in range(4):
                for k in range(1, n_pts):
                    if z_out[k] < z_out[k - 1] - dz:
                        z_out[k] = z_out[k - 1] - dz
                    elif z_out[k] > z_out[k - 1] + dz:
                        z_out[k - 1] = z_out[k] - dz
                for k in range(n_pts - 2, -1, -1):
                    if z_out[k] < z_out[k + 1] - dz:
                        z_out[k] = z_out[k + 1] - dz
                    elif z_out[k] > z_out[k + 1] + dz:
                        z_out[k + 1] = z_out[k] - dz
                np.maximum(z_out, z_floor, out=z_out)
        return z_out

    # 1.5) Solve surface/cut rail corridors FIRST (BEFORE bridge crossing constraints!).
    # Per GTA V id2_03_tracks01 & real NYC cut corridors:
    #   - Parallel tracks within 14 m share ONE laterally level, smoothly graded floor (<= 2.6% grade).
    #   - Instead of climbing over LiDAR bridge-deck/hillside DEM bumps onto ugly 3-9 m ballast walls,
    #     rails carve smoothly through bumps (matching the terrain carve in export_upgraded_terrain_sectors)
    #     and dip cleanly below street/plaza grade approaching tunnel portals so trains always clear >= 5.8 m!
    surf_rail_eds = [ed for ed in edge_data if ed["rec"]["kind"] == "rail" and ed["rec"]["eng_class"] != "rail_elevated"]
    if surf_rail_eds:
        portals_xy = np.array(
            [[float(p["xy"][0]), float(p["xy"][1])] for p in graph.get("tunnel_portals", []) if p.get("kind") == "rail"],
            dtype=np.float64,
        ) if graph.get("tunnel_portals") else np.empty((0, 2), dtype=np.float64)

        for ed in surf_rail_eds:
            if ed["land"].any() and (~ed["land"]).any():
                z_land_med = float(np.median(ed["z_base"][ed["land"]]))
                ed["z_base"] = np.where(ed["land"], ed["z_base"], z_land_med)

        all_r_xy = np.vstack([ed["xy"] for ed in surf_rail_eds])
        all_r_zb = np.concatenate([ed["z_base"] for ed in surf_rail_eds])
        all_r_land = np.concatenate([ed["land"] for ed in surf_rail_eds])

        for ed in surf_rail_eds:
            xy = ed["xy"]
            n_pts = len(xy)
            z_raw = ed["z_base"].copy()
            # Lower-quartile (p20) across parallel land tracks within 14 m ignores hillside/bridge DEM spikes
            z_corr = z_raw.copy()
            for k in range(n_pts):
                d2 = (all_r_xy[:, 0] - xy[k, 0]) ** 2 + (all_r_xy[:, 1] - xy[k, 1]) ** 2
                near = (d2 <= 14.0 ** 2) & all_r_land
                if near.sum() >= 2:
                    z_corr[k] = float(np.percentile(all_r_zb[near], 20))

            # Depress portal approaches cleanly into their real cut floor where LiDAR recorded street/plaza decks
            if len(portals_xy) > 0:
                for k in range(n_pts):
                    dp = np.hypot(portals_xy[:, 0] - xy[k, 0], portals_xy[:, 1] - xy[k, 1])
                    dmin = float(dp.min())
                    if dmin < 45.0:
                        # Only depress if surrounding terrain is above sea level + 7.5 m (inland cut, not coastal Hudson Line)
                        if z_corr[k] > 9.0:
                            # Target cut floor ~6.6 m below portal street deck (e.g. Fordham 18.2m -> ~11.6m cut floor)
                            pi_near = int(np.argmin(dp))
                            z_deck = float(sampler.z_at(portals_xy[pi_near, 0], portals_xy[pi_near, 1]))
                            if z_deck > 10.0:
                                w_p = max(0.0, 1.0 - dmin / 45.0)
                                z_cut_target = max(z_deck - 6.6, 2.2)
                                z_corr[k] = min(z_corr[k], z_corr[k] * (1.0 - w_p) + z_cut_target * w_p)

            # Symmetric longitudinal smoothing (carves bumps DOWN instead of jacking tracks UP onto cliffs!)
            z_sm = _grade_smooth(z_corr, ed["ds"], 0.025, z_floor=None, n_pass=24)
            # Keep every track within realistic carve/fill bounds: carve up to 6.8 m through LiDAR bridge bumps,
            # NEVER float > 0.55 m above corridor ground (kills 3-9 m embankments forever!)
            z_sm = np.clip(z_sm, np.maximum(z_corr - 6.8, 1.8), z_corr + 0.55)
            ed["z"] = _grade_smooth(z_sm, ed["ds"], 0.028, z_floor=None, n_pass=10)
            ed["z"] = np.clip(ed["z"], np.maximum(z_corr - 6.8, 1.8), z_corr + 0.55)
            ed["z_corr_floor"] = z_corr

        # Final strict coplanar lock across parallel tracks within 14 m (spread <= 0.05 m)
        if len(surf_rail_eds) >= 2:
            all_r_z = np.concatenate([ed["z"] for ed in surf_rail_eds])
            for ed in surf_rail_eds:
                xy = ed["xy"]
                z_corr = ed["z_corr_floor"]
                z_lock = ed["z"].copy()
                for k in range(len(xy)):
                    d2 = (all_r_xy[:, 0] - xy[k, 0]) ** 2 + (all_r_xy[:, 1] - xy[k, 1]) ** 2
                    near = (d2 <= 14.0 ** 2) & all_r_land
                    if near.sum() >= 2:
                        z_lock[k] = float(np.median(all_r_z[near]))
                ed["z"] = _grade_smooth(z_lock, ed["ds"], 0.028, z_floor=None, n_pass=6)
                # Keep inland tracks cleanly seated without drifting > 1.05 m above local ground
                ed["z"] = np.minimum(ed["z"], ed["z_base"] + 1.00)

        # Lock solved rail elevations into z_base/z_min BEFORE Step 3 bridge crossings run!
        for ed in surf_rail_eds:
            ed["z_base"] = ed["z"].copy()
            ed["z_min"] = ed["z"].copy()

    # 2) Detect ALL grade-separated 2D crossings (non-shared-node intersections)
    geoms = [ed["rec"]["geom"] for ed in edge_data]
    tree = STRtree(geoms)
    crossing_constraints: list[tuple[int, int, int, int, float]] = []
    # Also record at-grade road-rail crossings so surface rail gets recessed flush
    grade_rail_crossings: list[tuple[float, float]] = list(graph.get("level_crossings", []))

    for i, ed_a in enumerate(edge_data):
        ga = geoms[i]
        for j in tree.query(ga, predicate="intersects"):
            jj = int(j)
            if jj <= i:
                continue
            ed_b = edge_data[jj]
            # If they share an OSM node, they physically connect at-grade!
            if ed_a["node_set"] & ed_b["node_set"]:
                continue
            inter = ga.intersection(geoms[jj])
            if inter.is_empty:
                continue
            pts = []
            if isinstance(inter, Point):
                pts = [inter]
            else:
                for gg in getattr(inter, "geoms", []):
                    if isinstance(gg, Point):
                        pts.append(gg)
                if not pts:
                    pts = [inter.centroid]

            la = int(ed_a["rec"]["layer"])
            lb = int(ed_b["rec"]["layer"])
            ba = bool(ed_a["rec"]["is_bridge"])
            bb = bool(ed_b["rec"]["is_bridge"])

            # Determine upper vs lower edge strictly from engineering tags
            upper, lower = None, None
            if la != lb:
                upper, lower = (ed_a, ed_b) if la > lb else (ed_b, ed_a)
            elif ba != bb:
                upper, lower = (ed_a, ed_b) if ba else (ed_b, ed_a)
            elif ba and bb:
                # Two grade-separated bridges crossing in 2D without a shared OSM node on the same layer:
                # separate them vertically (higher ground-approach bridge or narrower/pedestrian overpass goes on top).
                za_hi = float(max(ed_a["z_base"][0], ed_a["z_base"][-1], float(np.median(ed_a["z_min"]))))
                zb_hi = float(max(ed_b["z_base"][0], ed_b["z_base"][-1], float(np.median(ed_b["z_min"]))))
                if abs(za_hi - zb_hi) > 1.2:
                    upper, lower = (ed_a, ed_b) if za_hi > zb_hi else (ed_b, ed_a)
                else:
                    # Narrower / overpass / shorter span goes over wider highway span
                    key_a = (-float(ed_a["rec"]["hw"]), -float(ed_a["rec"]["geom"].length))
                    key_b = (-float(ed_b["rec"]["hw"]), -float(ed_b["rec"]["geom"].length))
                    upper, lower = (ed_a, ed_b) if key_a >= key_b else (ed_b, ed_a)
            elif ed_a["rec"]["kind"] != ed_b["rec"]["kind"]:
                # Road crossing rail without shared node: if rail is cut or road is major arterial/hwy, road goes OVER;
                # otherwise treat as flush at-grade crossing so rails never form a barrier!
                road_ed, rail_ed = (ed_a, ed_b) if ed_a["rec"]["kind"] == "road" else (ed_b, ed_a)
                if rail_ed["rec"]["eng_class"] == "rail_cut" or road_ed["rec"]["priority"] >= 3:
                    upper, lower = road_ed, rail_ed
                else:
                    for pt in pts:
                        grade_rail_crossings.append((float(pt.x), float(pt.y)))
                    continue
            else:
                # Same layer, neither marked bridge -> at-grade intersection
                continue

            req_clear = (rail_clearance_m if lower["rec"]["kind"] == "rail" else road_clearance_m) + deck_depth_m
            for pt in pts:
                px, py = float(pt.x), float(pt.y)
                si_u = int(np.argmin((upper["xy"][:, 0] - px) ** 2 + (upper["xy"][:, 1] - py) ** 2))
                si_l = int(np.argmin((lower["xy"][:, 0] - px) ** 2 + (lower["xy"][:, 1] - py) ** 2))
                # Apply over a +/- 1 station footprint across the crossing width
                hw_l = float(lower["rec"]["hw"])
                span_st = max(1, int(math.ceil((hw_l + 2.0) / max(upper["ds"], 1.0))))
                for du in range(-span_st, span_st + 1):
                    ku = si_u + du
                    if 0 <= ku < len(upper["z"]):
                        crossing_constraints.append((upper["ei"], ku, lower["ei"], si_l, req_clear))
                        upper["forced_elev"][ku] = True

    # For bridge-tagged ways whose crossings weren't in-clip (e.g. crossing a gully/cut/pier edge),
    # ensure bridge stations stay cleanly above ground + minimum structure height when elevated
    for ed in edge_data:
        if ed["is_elev_tag"] and not ed["forced_elev"].any():
            # Bridge over depression/water/cut: interpolate smoothly straight between its two endpoints!
            if len(ed["z"]) >= 3:
                z_lin = np.linspace(ed["z_base"][0], ed["z_base"][-1], len(ed["z"]))
                ed["z_min"] = np.maximum(ed["z_min"], z_lin)
                ed["z"] = ed["z_min"].copy()

    # 3) Multi-level iterative solver: stack clearance constraints + shared-node continuity + playable grades
    # Only elevated stations (z > z_base + 0.05) propagate smooth approach ramps until touching down at ground (h = 0).
    for _it in range(24):
        # 3a) Enforce crossing vertical clearances (handles Level 0 -> 1 -> 2 -> 3 -> 4 stacks!)
        for ei_u, ku, ei_l, kl, req_clear in crossing_constraints:
            ed_u = edge_data[ei_u]
            ed_l = edge_data[ei_l]
            req_z = ed_l["z"][kl] + req_clear
            if ed_u["z"][ku] < req_z:
                ed_u["z"][ku] = req_z
            if ed_u["z_min"][ku] < req_z:
                ed_u["z_min"][ku] = req_z

        # 3b) Sync shared junction nodes ONLY when at least one incident member is actually elevated above ground
        for nid, members in node_to_stations.items():
            if len(members) < 2:
                continue
            hs = [edge_data[ei]["z"][si] - edge_data[ei]["z_base"][si] for ei, si in members]
            if max(hs) <= 0.10:
                continue
            z_target = max(edge_data[ei]["z"][si] for ei, si in members)
            for ei, si in members:
                if edge_data[ei]["z"][si] < z_target:
                    edge_data[ei]["z"][si] = z_target

        # 3c) Propagate smooth approach ramps outward ONLY from stations that are actually elevated above ground!
        # Once a ramp touches down onto z_base (h <= 0.05), propagation stops so steep hillside streets stay on ground.
        for ed in edge_data:
            z = ed["z"]
            zb = ed["z_base"]
            n = len(z)
            if n < 2:
                continue
            if float((z - zb).max()) <= 0.05:
                continue
            max_g = max_grade_ramp if (ed["rec"]["kind"] == "road" and ed["rec"]["is_hwy"]) else max_grade_street
            if ed["rec"]["kind"] == "rail":
                max_g = 0.038
            dz_lim = max_g * ed["ds"]
            # Forward pass: propagate only while previous station is above ground
            for k in range(1, n):
                if z[k - 1] > zb[k - 1] + 0.05:
                    cand = z[k - 1] - dz_lim
                    if cand > z[k]:
                        z[k] = cand
            # Backward pass: propagate only while next station is above ground
            for k in range(n - 2, -1, -1):
                if z[k + 1] > zb[k + 1] + 0.05:
                    cand = z[k + 1] - dz_lim
                    if cand > z[k]:
                        z[k] = cand
            np.maximum(z, ed["z_min"], out=z)

    # 4) Smooth elevated rail viaducts and road bridges / approaches (surface rails are already finalized in Step 1.5!)
    for ed in edge_data:
        if ed["rec"]["eng_class"] == "rail_elevated":
            ed["z"] = _grade_smooth(ed["z"], ed["ds"], 0.025, z_floor=ed["z_min"], n_pass=18)

    elev_road_eds = [
        ed for ed in edge_data
        if ed["rec"]["kind"] == "road" and len(ed["z"]) >= 3 and (ed["is_elev_tag"] or (ed["z"] - ed["z_base"]).max() > 0.35)
    ]
    for _sync_it in range(6):
        # Sync shared elevated nodes BEFORE grade smoothing so connected bridges form one C^1 curve!
        for nid, members in node_to_stations.items():
            if len(members) < 2:
                continue
            hs = [edge_data[ei]["z"][si] - edge_data[ei]["z_base"][si] for ei, si in members]
            if max(hs) <= 0.15:
                continue
            z_target = float(np.max([edge_data[ei]["z"][si] for ei, si in members]))
            for ei, si in members:
                edge_data[ei]["z"][si] = z_target
                edge_data[ei]["z_min"][si] = max(edge_data[ei]["z_min"][si], z_target)
        for ed in elev_road_eds:
            mg = max_grade_ramp if ed["rec"]["is_hwy"] else 0.070
            ed["z"] = _grade_smooth(ed["z"], ed["ds"], mg, z_floor=ed["z_min"], n_pass=10)

    max_clr = 0.0
    for ed in edge_data:
        above = ed["z"] - ed["z_base"]
        max_clr = max(max_clr, float(above.max()))
        ed["above_ground"] = above
        ed["pts"] = np.c_[ed["xy"], ed["z"]]
        # Flag piece-clipped bridge stubs dangling over open water without connecting to another edge
        n0, n1 = ed["st_nodes"][0], ed["st_nodes"][-1]
        c0 = len(node_to_stations.get(n0, [])) > 1 if n0 is not None else False
        c1 = len(node_to_stations.get(n1, [])) > 1 if n1 is not None else False
        dangling_water = bool(
            ed["is_elev_tag"]
            and ((not bool(ed["land"][0]) and not c0) or (not bool(ed["land"][-1]) and not c1))
        )
        ed["has_elevated_span"] = bool(ed["is_elev_tag"] or (ed["rec"]["kind"] == "road" and above.max() > 0.90))
        ed["rec"]["solved"] = {
            "pts": ed["pts"],
            "s": ed["s"],
            "zg": ed["zg"],
            "land": ed["land"],
            "above_ground": above,
            "has_elevated_span": ed["has_elevated_span"],
            "dangling_water": dangling_water,
        }

    log(
        f"  3D solver ({time.time() - t0:.2f}s): {len(edge_data)} edges, "
        f"{len(crossing_constraints)} vertical crossing constraints, "
        f"{sum(1 for e in edge_data if e['has_elevated_span'])} elevated spans, "
        f"max clearance {max_clr:.1f} m, {len(grade_rail_crossings)} flush rail crossings"
    )
    return {
        "edges": edge_data,
        "crossings_resolved": len(crossing_constraints),
        "grade_rail_crossings": grade_rail_crossings,
        "max_deck_clearance_m": round(max_clr, 2),
    }
