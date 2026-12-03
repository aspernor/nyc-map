"""Directional street-prop orientation: quaternion convention, measured fronts, and the built bx_rpt ymap."""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest
from shapely.geometry import box
from shapely.ops import unary_union

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from targets.fivem_gtav.compiler.compile_fivem import heading_deg_to_ymap_quat  # noqa: E402
from targets.fivem_gtav.compiler.prop_orientation import (  # noqa: E402
    curb_heading_deg,
    front_heading_deg,
    front_vector,
    heading_vector,
    load_orientation,
    orientation_violations,
    ymap_quat_to_heading_deg,
)

PROP_MAP = json.loads((REPO / "targets" / "fivem_gtav" / "prop_map.json").read_text(encoding="utf-8"))
ORIENT = load_orientation(PROP_MAP)
SOCKETS = PROP_MAP["sockets"]

# Every directional socket the dressing pass places at the curb must carry a measured front
CURB_DIRECTIONAL_SOCKETS = (
    "streetlight_cobra_ny", "streetlight_single_ny", "streetlight_double_ny", "traffic_signal_ny",
    "newsbox_ny", "newsbox_alt_ny", "mailbox_street_ny", "bench_park_ny", "bus_shelter_ny",
    "trash_dumpster_ny", "trash_dumpster_alt_ny", "elecbox_ny", "jersey_barrier_ny", "chainlink_fence_ny",
    "fire_hydrant_ny", "bike_delineator_ny", "muni_meter_ny",
)


def _joaat(s: str) -> int:
    h = 0
    for ch in s.lower().encode():
        h = (h + ch) & 0xFFFFFFFF
        h = (h + (h << 10)) & 0xFFFFFFFF
        h ^= h >> 6
    h = (h + (h << 3)) & 0xFFFFFFFF
    h ^= h >> 11
    return (h + (h << 15)) & 0xFFFFFFFF


def _rotate(q, v):
    """Rotate vector v by unit quaternion q (x, y, z, w)."""
    x, y, z, w = q.x, q.y, q.z, q.w
    vx, vy, vz = v
    # t = 2 * cross(q.xyz, v); v' = v + w * t + cross(q.xyz, t)
    tx, ty, tz = 2 * (y * vz - z * vy), 2 * (z * vx - x * vz), 2 * (x * vy - y * vx)
    return (vx + w * tx + (y * tz - z * ty), vy + w * ty + (z * tx - x * tz), vz + w * tz + (x * ty - y * tx))


@pytest.mark.parametrize("hdg", [0.0, 37.5, 90.0, 180.0, 270.0, 333.0])
def test_ymap_quaternion_round_trip_and_handedness(hdg):
    from fivefury.ymap.entities import EntityDef
    from fivefury import Vector3

    q = heading_deg_to_ymap_quat(hdg)
    assert abs(ymap_quat_to_heading_deg(q) - hdg) % 360.0 < 1e-6 or abs(ymap_quat_to_heading_deg(q) - hdg) % 360.0 > 360 - 1e-6
    # fivefury's decoder (CodeWalker convention: ymap rotations are stored inverted) agrees that local +Y
    # lands on heading_vector(hdg), i.e. +hdg is counter-clockwise about +Z
    ent = EntityDef(archetype_name="prop_streetlight_03", position=Vector3(0, 0, 0), rotation=q)
    wx, wy, _ = _rotate(ent.world_rotation().normalized(), (0.0, 1.0, 0.0))
    ex, ey = heading_vector(hdg)
    assert abs(wx - ex) < 1e-5 and abs(wy - ey) < 1e-5


def test_prop_map_orientation_block_covers_directional_sockets():
    block = PROP_MAP["orientation"]["archetypes"]
    axis_to_yaw = {"+Y": 0.0, "-X": 270.0, "-Y": 180.0, "+X": 90.0}
    for sock in CURB_DIRECTIONAL_SOCKETS:
        arch = SOCKETS[sock]
        assert arch in block, f"{sock} -> {arch} has no measured orientation"
        rec = block[arch]
        assert rec["yaw_offset_deg"] == axis_to_yaw[rec["front_local"]], arch
        assert rec["evidence"]
    # Measured in the game's .yft geometry and vanilla city ymaps
    assert ORIENT["prop_streetlight_03"] == {"yaw_offset_deg": 180.0, "facing": "road"}
    assert ORIENT["prop_traffic_01a"] == {"yaw_offset_deg": 270.0, "facing": "road"}
    for arch in ("prop_postbox_01a", "prop_news_disp_01a", "prop_news_disp_02a", "prop_bench_01a",
                 "prop_dumpster_01a", "prop_elecbox_02a"):
        assert ORIENT[arch]["facing"] == "sidewalk"


def test_semantic_headings_point_the_right_way():
    # Curb along x; road below y=0, sidewalk above. A prop at (5, 2) has the road straight "south".
    to_road, along = (0.0, -1.0), (1.0, 0.0)
    lamp = front_heading_deg(ORIENT, "prop_streetlight_03", *to_road)
    fx, fy = front_vector(ORIENT, "prop_streetlight_03", lamp)
    assert fy < -0.999  # arm over the road
    # local -Y is the arm: heading's local +Y must therefore point away from the road
    assert heading_vector(lamp)[1] > 0.999
    sig = front_heading_deg(ORIENT, "prop_traffic_01a", *to_road)
    h = math.radians(sig)
    local_minus_x = (-math.cos(h), -math.sin(h))  # local -X in world for heading h
    assert local_minus_x[1] < -0.999
    for arch in ("prop_postbox_01a", "prop_news_disp_02a", "prop_bench_01a", "prop_dumpster_01a"):
        f = front_vector(ORIENT, arch, curb_heading_deg(ORIENT, arch, to_road=to_road, along_curb=along))
        assert f[1] > 0.999, arch  # front to the sidewalk, back to the curb
    jb = curb_heading_deg(ORIENT, "prop_barier_conc_01a", to_road=to_road, along_curb=along)
    h = math.radians(jb)
    assert abs(math.cos(h)) > 0.999  # long local X axis along the curb


def test_orientation_audit_flags_the_old_formulas():
    road = box(-50, -20, 50, 0)
    lamp_xy = (3.0, 1.8)
    # Old streetlight formula: local +Y aimed at the road -> arm (local -Y) swings over the sidewalk
    old_lamp = math.degrees(math.atan2(-0.0, -1.0)) % 360.0
    new_lamp = front_heading_deg(ORIENT, "prop_streetlight_03", 0.0, -1.0)
    # Old curb formula: local +Y along the curb tangent -> mailbox sideways
    old_mail = math.degrees(math.atan2(-1.0, 0.0)) % 360.0
    new_mail = curb_heading_deg(ORIENT, "prop_postbox_01a", to_road=(0.0, -1.0), along_curb=(1.0, 0.0))
    bad, checked = orientation_violations(
        [("prop_streetlight_03", *lamp_xy, old_lamp), ("prop_postbox_01a", 6.0, 0.9, old_mail)],
        roadbeds=road, orientation=ORIENT)
    assert {b["archetype"] for b in bad} == {"prop_streetlight_03", "prop_postbox_01a"}
    bad, checked = orientation_violations(
        [("prop_streetlight_03", *lamp_xy, new_lamp), ("prop_postbox_01a", 6.0, 0.9, new_mail),
         ("prop_bollard_02a", 7.0, 0.9, 12.0)],
        roadbeds=road, orientation=ORIENT)
    assert bad == [] and checked == {"road": 1, "sidewalk": 1, "curb_parallel": 0}


def _built_bx_rpt():
    res = REPO / "builds" / "fivem_wave1" / "[slots]" / "nyc_slot_bx_rpt_mlo"
    ymaps = sorted(res.glob("stream*/nyc_slot_bx_rpt_mlo_ext.ymap"))
    cl_path = REPO / "refs" / "mlo_ground_truth" / "bx_rpt" / "site_gis" / "site_compiled_layers.json"
    man_path = REPO / "builds" / "bx_rpt" / "master_ir_mlo" / "mlo_manifest.json"
    if not ymaps or not cl_path.is_file() or not man_path.is_file():
        pytest.skip("bx_rpt build or site layers not present")
    return ymaps[0], json.loads(cl_path.read_text(encoding="utf-8")), json.loads(man_path.read_text(encoding="utf-8"))


def test_built_bx_rpt_directional_props_face_correctly():
    from fivefury import Ymap
    from shapely.geometry import Polygon
    from targets.fivem_gtav.compiler.compile_mlo import _fit_nu_to_world_transform

    ymap_path, cl, manifest = _built_bx_rpt()
    ext_pos = manifest.get("exterior_world_position") or manifest["world_position"]
    ext_hdg = float(manifest.get("exterior_heading_deg", manifest.get("heading_deg", 0.0)))
    tx0, ty0, co, sn, rot_deg = _fit_nu_to_world_transform(cl, manifest, ext_pos, ext_hdg)

    polys = []
    for item in (cl.get("layer0_partition_rings") or {}).get("roadbeds") or []:
        ext = item.get("ext") if isinstance(item, dict) else item
        holes = item.get("holes", []) if isinstance(item, dict) else []
        if ext and len(ext) >= 3:
            p = Polygon(ext, holes)
            polys.append(p if p.is_valid else p.buffer(0))
    roadbeds = unary_union(polys)
    assert not roadbeds.is_empty

    by_hash = {_joaat(a): a for a in ORIENT}
    placed = []
    for e in Ymap.from_path(ymap_path).entities:
        a = e.archetype_name
        h = int(a) if hasattr(a, "uint") or isinstance(a, int) else _joaat(str(a))
        arch = by_hash.get(h)
        if not arch:
            continue
        dx, dy = float(e.position.x) - tx0, float(e.position.y) - ty0
        placed.append((arch, co * dx + sn * dy, -sn * dx + co * dy, (ymap_quat_to_heading_deg(e.rotation) - rot_deg) % 360.0))
    assert placed, "no directional props found in the ext ymap"
    bad, checked = orientation_violations(placed, roadbeds=roadbeds, orientation=ORIENT, min_dot=0.7)
    assert checked["road"] > 0, "no streetlights/signals checked"
    assert checked["sidewalk"] > 0, "no pedestrian-facing props checked"
    assert bad == [], f"{len(bad)} mis-oriented props, e.g. {bad[:5]}"
