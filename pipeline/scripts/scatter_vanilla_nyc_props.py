import argparse
import json
import math
import pathlib
import random
from typing import Any, Dict, List, Optional, Tuple

# 100% Clean-IP base-game GTA V archetypes (built into every FiveM Legacy & Enhanced client)
VANILLA_PROPS = {
    "streetlight": ["prop_streetlight_01", "prop_streetlight_01b", "prop_streetlight_03"],
    "hydrant": ["prop_fire_hydrant_1", "prop_fire_hydrant_2"],
    "tree": ["prop_tree_linden_01", "prop_tree_maple_02", "prop_tree_eng_oak_01"],
    "bin": ["prop_bin_01a", "prop_bin_05a", "prop_bin_07a"],
    "mailbox": ["prop_postbox_01a", "prop_news_disp_01a"],
    "bench": ["prop_bench_01a", "prop_bench_04"],
    "bollard": ["prop_bollard_01a", "prop_bollard_02a"],
    "bball_hoop": ["prop_bball_01", "prop_bball_02"],
    "fence_panel": ["prop_fnclink_03a", "prop_fnclink_03b"],
    "roof_hvac": ["prop_aircon_l_01", "prop_aircon_l_02", "prop_aircon_m_01"],
    "roof_vent": ["prop_roofvent_01a"],
}


def yaw_to_quat(yaw_rad: float) -> Tuple[float, float, float, float]:
    half = yaw_rad * 0.5
    return (0.0, 0.0, math.sin(half), math.cos(half))


def dist_2d(a: Tuple[float, float], b: Tuple[float, float]) -> float:
    return math.hypot(b[0] - a[0], b[1] - a[1])


def point_in_poly(x: float, y: float, poly: List[Tuple[float, float]]) -> bool:
    inside = False
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        if ((y1 > y) != (y2 > y)) and (x < (x2 - x1) * (y - y1) / (y2 - y1 + 1e-12) + x1):
            inside = not inside
    return inside


def poly_area(poly: List[Tuple[float, float]]) -> float:
    n = len(poly)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return abs(s) * 0.5


def poly_centroid(poly: List[Tuple[float, float]]) -> Tuple[float, float]:
    n = len(poly)
    return (sum(p[0] for p in poly) / n, sum(p[1] for p in poly) / n)


def compute_obb(poly: List[Tuple[float, float]]) -> Optional[Dict[str, Any]]:
    """Minimum-area oriented bounding box for a 2D court polygon."""
    if len(poly) < 3:
        return None
    best = None
    n = len(poly)
    for i in range(n):
        x1, y1 = poly[i]
        x2, y2 = poly[(i + 1) % n]
        ang = math.atan2(y2 - y1, x2 - x1)
        ca, sa = math.cos(-ang), math.sin(-ang)
        rot = [(px * ca - py * sa, px * sa + py * ca) for px, py in poly]
        xs = [p[0] for p in rot]
        ys = [p[1] for p in rot]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        w, h = max_x - min_x, max_y - min_y
        area = w * h
        if best is None or area < best["area"]:
            cx_r, cy_r = (min_x + max_x) * 0.5, (min_y + max_y) * 0.5
            ca_i, sa_i = math.cos(ang), math.sin(ang)
            cx = cx_r * ca_i - cy_r * sa_i
            cy = cx_r * sa_i + cy_r * ca_i
            best = {"area": area, "cx": cx, "cy": cy, "w": w, "h": h, "angle": ang}
    return best


def find_site_json(root: pathlib.Path, sid: str) -> Optional[Dict[str, Any]]:
    candidates = []
    for base in (root / "builds" / sid, root / "refs" / "mlo_ground_truth" / sid):
        if base.exists():
            for p in base.rglob("*.json"):
                if any(k in p.name.lower() for k in ("site", "gis", "slice", "ground_truth")):
                    candidates.append(p)
    candidates.sort(key=lambda p: p.stat().st_size, reverse=True)
    for p in candidates:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            continue
    return None


def extract_polys(obj: Any) -> List[List[Tuple[float, float]]]:
    polys = []
    if isinstance(obj, list):
        for item in obj:
            ring = item.get("polygon") or item.get("coords") or item.get("points") if isinstance(item, dict) else item
            if isinstance(ring, list) and len(ring) >= 3 and isinstance(ring[0], (list, tuple)) and len(ring[0]) >= 2:
                polys.append([(float(p[0]), float(p[1])) for p in ring])
    return polys


def extract_lines(obj: Any) -> List[List[Tuple[float, float]]]:
    lines = []
    if isinstance(obj, list):
        for item in obj:
            pts = item.get("points") or item.get("coords") or item.get("line") if isinstance(item, dict) else item
            if isinstance(pts, list) and len(pts) >= 2 and isinstance(pts[0], (list, tuple)) and len(pts[0]) >= 2:
                lines.append([(float(p[0]), float(p[1])) for p in pts])
    return lines


def scatter_slot(slot: Dict[str, Any], site: Dict[str, Any], rng: random.Random) -> List[Dict[str, Any]]:
    entities: List[Dict[str, Any]] = []
    placed_xy: List[Tuple[float, float]] = []

    fp = [(float(p[0]), float(p[1])) for p in (slot.get("footprint_polygon_world") or [])]
    pad_z = float(slot.get("pad_z", 10.0))

    def try_add(archetype: str, x: float, y: float, z: float, yaw: float, min_sep: float = 1.6, scale: float = 1.0, lod: int = 160) -> bool:
        if fp and not point_in_poly(x, y, fp):
            return False
        for px, py in placed_xy:
            if math.hypot(px - x, py - y) < min_sep:
                return False
        placed_xy.append((x, y))
        qx, qy, qz, qw = yaw_to_quat(yaw)
        entities.append({
            "archetype": archetype,
            "x": x, "y": y, "z": z,
            "qx": qx, "qy": qy, "qz": qz, "qw": qw,
            "scale": scale,
            "lod": lod,
        })
        return True

    # Extract building polygons so street props never clip inside walls
    bldg_raw = site.get("buildings") or site.get("building_footprints") or []
    bldg_polys: List[Tuple[List[Tuple[float, float]], float]] = []
    if isinstance(bldg_raw, list):
        for b in bldg_raw:
            if isinstance(b, dict):
                ring = b.get("polygon") or b.get("footprint") or b.get("coords") or []
                z_top = float(b.get("z_top") or b.get("roof_z") or (pad_z + float(b.get("height", 15.0))))
                if len(ring) >= 3:
                    bldg_polys.append(([(float(p[0]), float(p[1])) for p in ring], z_top))

    def inside_any_building(x: float, y: float) -> bool:
        return any(point_in_poly(x, y, bp) for bp, _ in bldg_polys)

    # 1. Basketball Courts -> 2 facing hoops + perimeter chain-link fence + corner floodlights + benches
    pg = site.get("polygon_groups") or site
    courts = extract_polys(pg.get("pitches_and_pools") or pg.get("sports_pitches") or site.get("courts") or [])
    for cpoly in courts:
        obb = compute_obb(cpoly)
        if not obb or obb["area"] < 140.0 or obb["area"] > 1400.0:
            continue
        cx, cy, w, h, ang = obb["cx"], obb["cy"], obb["w"], obb["h"], obb["angle"]
        # Ensure 'w' is the long court axis
        if h > w:
            w, h = h, w
            ang += math.pi * 0.5
        ux, uy = math.cos(ang), math.sin(ang)
        vx, vy = -uy, ux

        # Place two hoops at the short baselines facing inward
        hoop_offset = max(w * 0.5 - 1.1, 4.0)
        try_add(rng.choice(VANILLA_PROPS["bball_hoop"]), cx + ux * hoop_offset, cy + uy * hoop_offset, pad_z, ang + math.pi, min_sep=1.0, lod=180)
        try_add(rng.choice(VANILLA_PROPS["bball_hoop"]), cx - ux * hoop_offset, cy - uy * hoop_offset, pad_z, ang, min_sep=1.0, lod=180)

        # Snap chain-link fence panels (~3.05 m wide) along the 4 edges, leaving a 3.2 m entry gap on one long side
        panel_len = 3.05
        for side_sign in (-1.0, 1.0):
            # Long edges
            steps_w = max(1, int(round(w / panel_len)))
            for s in range(steps_w):
                if side_sign > 0 and s == steps_w // 2:
                    continue  # Pedestrian entrance gate opening
                t = -w * 0.5 + (s + 0.5) * (w / steps_w)
                fx = cx + ux * t + vx * (side_sign * h * 0.5)
                fy = cy + uy * t + vy * (side_sign * h * 0.5)
                try_add(rng.choice(VANILLA_PROPS["fence_panel"]), fx, fy, pad_z, ang, min_sep=2.2, lod=150)
            # Short edges
            steps_h = max(1, int(round(h / panel_len)))
            for s in range(steps_h):
                t = -h * 0.5 + (s + 0.5) * (h / steps_h)
                fx = cx + ux * (side_sign * w * 0.5) + vx * t
                fy = cy + uy * (side_sign * w * 0.5) + vy * t
                try_add(rng.choice(VANILLA_PROPS["fence_panel"]), fx, fy, pad_z, ang + math.pi * 0.5, min_sep=2.2, lod=150)

        # Two court floodlights outside opposite corners
        for sx, sy in ((1.0, 1.0), (-1.0, -1.0)):
            lx = cx + ux * (sx * (w * 0.5 + 1.2)) + vx * (sy * (h * 0.5 + 1.2))
            ly = cy + uy * (sx * (w * 0.5 + 1.2)) + vy * (sy * (h * 0.5 + 1.2))
            if not inside_any_building(lx, ly):
                try_add("prop_streetlight_01", lx, ly, pad_z, ang + (math.pi if sy > 0 else 0.0), min_sep=3.0, lod=220)

    # 2. Street Curbs -> Streetlights (arm over road), Hydrants, Street Trees, Bins, Mailboxes
    roads = extract_lines(site.get("roads") or site.get("road_centerlines") or [])
    for rline in roads:
        for i in range(len(rline) - 1):
            p1, p2 = rline[i], rline[i + 1]
            seg_len = dist_2d(p1, p2)
            if seg_len < 10.0:
                continue
            ang = math.atan2(p2[1] - p1[1], p2[0] - p1[0])
            ux, uy = math.cos(ang), math.sin(ang)
            nx, ny = -uy, ux  # Left-hand normal
            curb_offset = 4.6  # Curb edge + 0.45 m sidewalk setback

            for side in (-1.0, 1.0):
                # Streetlights every ~26 m, luminaire arm aimed inward over roadbed
                d = 6.0
                while d < seg_len - 4.0:
                    sx = p1[0] + ux * d + nx * (side * curb_offset)
                    sy = p1[1] + uy * d + ny * (side * curb_offset)
                    if not inside_any_building(sx, sy):
                        inward_yaw = ang + (math.pi * 0.5 if side < 0 else -math.pi * 0.5)
                        try_add(rng.choice(VANILLA_PROPS["streetlight"]), sx, sy, pad_z, inward_yaw, min_sep=18.0, lod=240)
                    d += 26.0

                # Street trees every ~15 m along outer sidewalk
                d = 12.0
                while d < seg_len - 6.0:
                    tx = p1[0] + ux * d + nx * (side * (curb_offset + 0.35))
                    ty = p1[1] + uy * d + ny * (side * (curb_offset + 0.35))
                    if not inside_any_building(tx, ty):
                        try_add(
                            rng.choice(VANILLA_PROPS["tree"]),
                            tx, ty, pad_z,
                            rng.uniform(0.0, math.tau),
                            min_sep=8.5,
                            scale=rng.uniform(0.85, 1.15),
                            lod=200,
                        )
                    d += 15.0

                # Corner hydrant & corner trash bin near intersection ends
                if seg_len >= 18.0:
                    hx = p1[0] + ux * 3.5 + nx * (side * curb_offset)
                    hy = p1[1] + uy * 3.5 + ny * (side * curb_offset)
                    if not inside_any_building(hx, hy):
                        try_add(rng.choice(VANILLA_PROPS["hydrant"]), hx, hy, pad_z, ang, min_sep=12.0, lod=120)

                    bx = p1[0] + ux * (seg_len - 3.5) + nx * (side * curb_offset)
                    by = p1[1] + uy * (seg_len - 3.5) + ny * (side * curb_offset)
                    if not inside_any_building(bx, by):
                        prop_pick = rng.choice(VANILLA_PROPS["bin"] + VANILLA_PROPS["mailbox"])
                        try_add(prop_pick, bx, by, pad_z, ang, min_sep=8.0, lod=120)

    # 3. Rooftops -> Properly scaled commercial HVAC chillers & roof vents (never oversized)
    for bpoly, z_top in bldg_polys:
        area = poly_area(bpoly)
        if area < 90.0:
            continue
        cx, cy = poly_centroid(bpoly)
        if point_in_poly(cx, cy, bpoly):
            try_add(
                rng.choice(VANILLA_PROPS["roof_hvac"]),
                cx, cy, z_top,
                rng.uniform(0.0, math.tau),
                min_sep=5.0,
                scale=1.0,
                lod=180,
            )

    return entities


def write_ymap_xml(out_path: pathlib.Path, name: str, entities: List[Dict[str, Any]]) -> None:
    if not entities:
        min_x = min_y = min_z = 0.0
        max_x = max_y = max_z = 10.0
    else:
        min_x = min(e["x"] for e in entities) - 10.0
        min_y = min(e["y"] for e in entities) - 10.0
        min_z = min(e["z"] for e in entities) - 5.0
        max_x = max(e["x"] for e in entities) + 10.0
        max_y = max(e["y"] for e in entities) + 10.0
        max_z = max(e["z"] for e in entities) + 25.0

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        "<CMapData>",
        f"  <name>{name}</name>",
        "  <parent/>",
        '  <flags value="0"/>',
        '  <contentFlags value="65"/>',
        f'  <streamingExtentsMin x="{min_x:.3f}" y="{min_y:.3f}" z="{min_z:.3f}"/>',
        f'  <streamingExtentsMax x="{max_x:.3f}" y="{max_y:.3f}" z="{max_z:.3f}"/>',
        f'  <entitiesExtentsMin x="{min_x:.3f}" y="{min_y:.3f}" z="{min_z:.3f}"/>',
        f'  <entitiesExtentsMax x="{max_x:.3f}" y="{max_y:.3f}" z="{max_z:.3f}"/>',
        "  <entities>",
    ]
    for e in entities:
        lines.extend([
            '    <Item type="CEntityDef">',
            f"      <archetypeName>{e['archetype']}</archetypeName>",
            '      <flags value="32"/>',
            '      <guid value="0"/>',
            f'      <position x="{e["x"]:.4f}" y="{e["y"]:.4f}" z="{e["z"]:.4f}"/>',
            f'      <rotation x="{e["qx"]:.6f}" y="{e["qy"]:.6f}" z="{e["qz"]:.6f}" w="{e["qw"]:.6f}"/>',
            f'      <scaleXY value="{e["scale"]:.3f}"/>',
            f'      <scaleZ value="{e["scale"]:.3f}"/>',
            '      <parentIndex value="-1"/>',
            f'      <lodDist value="{e["lod"]}"/>',
            '      <childLodDist value="0"/>',
            "      <lodLevel>LODTYPES_DEPTH_HD</lodLevel>",
            '      <numChildren value="0"/>',
            '      <priorityLevel>PRI_REQUIRED</priorityLevel>',
            "      <extensions/>",
            '      <ambientOcclusionMultiplier value="255"/>',
            '      <artificialAmbientOcclusion value="255"/>',
            '      <tintValue value="0"/>',
            "    </Item>",
        ])
    lines.extend([
        "  </entities>",
        "  <containerLods/>",
        "  <boxOccluders/>",
        "  <occludeModels/>",
        "  <physicsDictionaries/>",
        "  <instancedData>",
        "    <ImapLink/>",
        "    <PropInstanceList/>",
        "    <GrassInstanceList/>",
        "  </instancedData>",
        "  <timeCycleModifiers/>",
        "  <carGenerators/>",
        "  <LODLightsSOA>",
        "    <direction/>",
        "    <falloff/>",
        "    <falloffExponent/>",
        "    <timeAndStateFlags/>",
        "    <hash/>",
        "    <coneInnerAngle/>",
        "    <coneOuterAngleOrCapExt/>",
        "    <coronaIntensity/>",
        "  </LODLightsSOA>",
        "  <DistantLODLightsSOA>",
        "    <position/>",
        "    <RGBI/>",
        "    <numStreetLights value=\"0\"/>",
        "    <category value=\"0\"/>",
        "  </DistantLODLightsSOA>",
        "  <block>",
        '    <version value="0"/>',
        '    <flags value="0"/>',
        "    <name/>",
        "    <exportedBy>nyc_vanilla_scatter</exportedBy>",
        "    <owner/>",
        "    <time/>",
        "  </block>",
        "</CMapData>",
    ])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wave", type=int, default=1)
    ap.add_argument("--slot", type=str, default="")
    args = ap.parse_args()

    root = pathlib.Path(".")
    manifest = json.loads((root / "config" / "slots_manifest.json").read_text(encoding="utf-8"))
    slots_raw = manifest.get("slots", manifest) if isinstance(manifest, dict) else manifest
    slots = list(slots_raw.values()) if isinstance(slots_raw, dict) else slots_raw

    targets = [
        s for s in slots
        if (args.slot and s.get("slot_id") == args.slot) or (not args.slot and s.get("wave") == args.wave)
    ]

    for s in targets:
        sid = s["slot_id"]
        site = find_site_json(root, sid) or {}
        rng = random.Random(sid)
        ents = scatter_slot(s, site, rng)
        out_xml = root / "builds" / sid / f"{sid}_props.ymap.xml"
        write_ymap_xml(out_xml, f"{sid}_props", ents)
        print(f"  {sid:<18} -> {len(ents):>4} vanilla GTA V props ({out_xml})")


if __name__ == "__main__":
    main()