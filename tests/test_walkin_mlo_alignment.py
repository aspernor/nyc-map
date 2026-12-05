"""Walk-in MLO: the interior must line up with the exterior shell, and every wall opening must be portal-backed."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from targets.fivem_gtav.compiler import mlo_openings as mo  # noqa: E402
from targets.fivem_gtav.compiler.compile_fivem import heading_deg_to_ymap_quat, mlo_instance_quat  # noqa: E402


def _same_rotation(q1, q2) -> bool:
    a = np.array([q1.x, q1.y, q1.z, q1.w])
    b = np.array([q2.x, q2.y, q2.z, q2.w])
    return bool(abs(abs(float(np.dot(a, b))) - 1.0) < 1e-6)


@pytest.mark.parametrize("hdg", [0.0, 37.5, 90.0, 176.53, 234.35, 301.0])
def test_mlo_instance_and_shell_entity_decode_to_the_same_heading(hdg):
    from fivefury import EntityDef, MloInstanceDef, Vector3

    shell = EntityDef(archetype_name="shell", position=Vector3(0, 0, 0), rotation=heading_deg_to_ymap_quat(hdg))
    inst = MloInstanceDef(archetype_name="mlo", position=Vector3(0, 0, 0), rotation=mlo_instance_quat(hdg))
    assert _same_rotation(shell.world_rotation(), inst.world_rotation())
    assert abs((mo.decoded_heading_deg(inst.rotation, mlo_instance=True) - hdg + 180) % 360 - 180) < 1e-6
    assert abs((mo.decoded_heading_deg(shell.rotation, mlo_instance=False) - hdg + 180) % 360 - 180) < 1e-6
    if hdg % 180.0:
        # the entity convention on an MLO instance mirrors the interior about the door (the see-through bug;
        # confirmed in-game: ROOM_01 rendered at the mirrored heading)
        bad = MloInstanceDef(archetype_name="mlo", position=Vector3(0, 0, 0), rotation=heading_deg_to_ymap_quat(hdg))
        assert not _same_rotation(shell.world_rotation(), bad.world_rotation())


def _wall_quads(x0, x1, y, z0, z1, holes):
    """Facade at y with rectangular holes [(xa, xb, za, zb)], as triangles."""
    tris = []

    def quad(xa, xb, za, zb):
        p = [(xa, y, za), (xb, y, za), (xb, y, zb), (xa, y, zb)]
        tris.extend([[p[0], p[1], p[2]], [p[0], p[2], p[3]]])

    xs = sorted({x0, x1, *[h[0] for h in holes], *[h[1] for h in holes]})
    for xa, xb in zip(xs, xs[1:]):
        hole = next((h for h in holes if h[0] <= xa and xb <= h[1]), None)
        if hole is None:
            quad(xa, xb, z0, z1)
        else:
            quad(xa, xb, z0, hole[2])
            quad(xa, xb, hole[3], z1)
    return tris


def _box_shell(holes_front):
    tris = _wall_quads(-10, 10, 0.0, 0, 6, holes_front)
    for (ax, ay), (bx, by) in [((10, 0), (10, 12)), ((10, 12), (-10, 12)), ((-10, 12), (-10, 0))]:
        p = [(ax, ay, 0), (bx, by, 0), (bx, by, 6), (ax, ay, 6)]
        tris.extend([[p[0], p[1], p[2]], [p[0], p[2], p[3]]])
    return np.array(tris, dtype=float)


MANIFEST = {
    "rooms": [{"index": 0, "name": "limbo", "bb_min": [-10, 0, 0], "bb_max": [10, 12, 6]},
              {"index": 1, "name": "lobby", "bb_min": [-5, 0, 0.16], "bb_max": [5, 6, 3.6]}],
    "portals": [{"name": "PORTAL_01_to_00_entry", "room_from": 1, "room_to": 0, "exterior": True,
                 "corners": [[-1.25, 0, 0.16], [1.25, 0, 0.16], [1.25, 0, 2.71], [-1.25, 0, 2.71]]}],
}
RING = [[-10, 0], [10, 0], [10, 12], [-10, 12]]


def test_portal_backed_doorway_passes_and_extra_hole_is_flagged():
    ok = mo.scan_wall_openings(_box_shell([(-1.25, 1.25, 0.16, 2.71)]), RING)
    assert len(ok) == 1 and 2.3 <= ok[0]["width_m"] <= 2.8
    assert mo.uncovered_openings(ok, MANIFEST) == []

    two = mo.scan_wall_openings(_box_shell([(-1.25, 1.25, 0.16, 2.71), (-6.9, -4.9, 0.16, 2.71)]), RING)
    bad = mo.uncovered_openings(two, MANIFEST)
    assert len(two) == 2 and len(bad) == 1 and bad[0]["p0"][0] < -4.5

    # a portal whose room sits OUTSIDE the footprint (misaligned interior) does not count as backing
    flipped = json.loads(json.dumps(MANIFEST))
    flipped["rooms"][1]["bb_min"], flipped["rooms"][1]["bb_max"] = [-5, -6, 0.16], [5, 0, 3.6]
    assert len(mo.uncovered_openings(mo.scan_wall_openings(_box_shell([(-1.25, 1.25, 0.16, 2.71)]), RING), flipped)) == 1


SLOT = "bx_rpt"
STREAM = REPO / "builds" / "fivem_wave1" / "[slots]" / f"nyc_slot_{SLOT}_mlo" / "stream_enhanced"
MANIFEST_P = REPO / "builds" / SLOT / "master_ir_mlo" / "mlo_manifest.json"


@pytest.mark.skipif(not (STREAM / f"nyc_slot_{SLOT}_mlo_milo_.ymap").is_file() or not MANIFEST_P.is_file(), reason="bx_rpt not built")
def test_built_walkin_interior_aligns_with_shell_and_every_opening_is_portal_backed():
    from fivefury import MetaHash, read_ymap

    mlo_id = f"nyc_slot_{SLOT}_mlo"
    inst = read_ymap((STREAM / f"{mlo_id}_milo_.ymap").read_bytes()).entities[0]
    ext = read_ymap((STREAM / f"{mlo_id}_ext.ymap").read_bytes())
    shell_hash = int(MetaHash.from_value(f"{mlo_id}_limbo"))
    shell = [e for e in ext.entities if int(e.archetype_name) == shell_hash]
    assert len(shell) == 1
    shell = shell[0]
    assert max(abs(a - b) for a, b in zip(inst.position, shell.position)) < 1e-3
    assert _same_rotation(inst.world_rotation(), shell.world_rotation()), (
        mo.decoded_heading_deg(inst.rotation, mlo_instance=True), mo.decoded_heading_deg(shell.rotation, mlo_instance=False))

    man = json.loads(MANIFEST_P.read_text(encoding="utf-8"))
    sf = json.loads((REPO / "refs" / "mlo_ground_truth" / SLOT / "site_gis" / "site_features.json").read_text(encoding="utf-8"))
    ring = mo.walkin_ring_mlo_local(sf)
    assert ring
    tris = mo.glb_triangles_mlo_local(MANIFEST_P.parent / man["rooms"][0]["glb"])
    openings = mo.scan_wall_openings(tris, ring)
    ext_portals = [p for p in man["portals"] if p.get("exterior") or 0 in (int(p["room_from"]), int(p["room_to"]))]
    assert openings, "walk-in portal must be an open cutout"
    assert mo.uncovered_openings(openings, man) == []
    assert len(openings) == len(ext_portals) == 1
