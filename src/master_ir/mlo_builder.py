"""Layer 2 Clean-IP Modular MLO Builder (Housing Projects, Bodegas, Schools).

Generates engine-agnostic Master IR MLO packages (`mlo_manifest.json` + per-room
`.glb` meshes with true doorway/window portal openings + semantic room/portal
graphs). Every MLO package can be compiled standalone for individual Tebex /
Project ROME distribution or snapped directly into a city block.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from .glb_exporter import LANDSCAPE_MATERIAL_ORDER, MATERIAL_ORDER, export_block_glb
from .nyc_architecture import UV_TILE_METRES, _append_quad, append_oriented_box
from .pbr_library import DEFAULT_PALETTE, generate_pbr_palette

ALL_MATERIALS: tuple[str, ...] = MATERIAL_ORDER + LANDSCAPE_MATERIAL_ORDER


def _new_buckets() -> dict[str, dict[str, list[Any]]]:
    return {
        m: {"positions": [], "normals": [], "uvs": [], "indices": []}
        for m in ALL_MATERIALS
    }


def _buckets_to_extra_submeshes(buckets: dict[str, dict[str, list[Any]]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for mat_name in ALL_MATERIALS:
        b = buckets[mat_name]
        if b["indices"]:
            out.append({"material": mat_name, **b})
    return out


def _append_floor_and_ceiling(
    floor_bucket: dict[str, list[Any]],
    ceil_bucket: dict[str, list[Any]],
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    z_floor: float,
    z_ceil: float,
) -> None:
    u_span = abs(x1 - x0) / UV_TILE_METRES
    v_span = abs(y1 - y0) / UV_TILE_METRES
    # Upward floor (+Z in game coords)
    _append_quad(
        floor_bucket,
        (x0, y0, z_floor),
        (x1, y0, z_floor),
        (x1, y1, z_floor),
        (x0, y1, z_floor),
        (0.0, 0.0, 1.0),
        u_span,
        v_span,
    )
    # Downward interior ceiling (-Z in game coords)
    _append_quad(
        ceil_bucket,
        (x0, y1, z_ceil),
        (x1, y1, z_ceil),
        (x1, y0, z_ceil),
        (x0, y0, z_ceil),
        (0.0, 0.0, -1.0),
        u_span,
        v_span,
    )


def _append_wall_with_openings(
    bucket: dict[str, list[Any]],
    ax: float,
    ay: float,
    bx: float,
    by: float,
    z0: float,
    z1: float,
    normal_xy: tuple[float, float],
    openings: list[tuple[float, float, float, float]] | None = None,
) -> None:
    """Append an interior or exterior wall panel from A->B with rectangular cutouts.

    Each opening is `(s0, s1, oz0, oz1)` where `s` is distance in metres along A->B
    and `oz0..oz1` is opening Z range (e.g. `0.0..2.8` for a walk-through doorway
    or `1.0..2.7` for a window). Zero triangles are emitted inside any opening.
    """
    length = math.hypot(bx - ax, by - ay)
    if length < 1e-4 or z1 <= z0:
        return
    ux, uy = (bx - ax) / length, (by - ay) / length
    nx, ny = normal_xy

    # Ensure CCW winding matches normal_xy: (B - A) x (+Z) = (uy * length, -ux * length, 0)
    # In _append_quad(p0_bot, p1_bot, p1_top, p0_top), front face normal is ((p1-p0) x +Z).
    cross_dot = uy * nx + (-ux) * ny

    def emit_rect(s_start: float, s_end: float, rz0: float, rz1: float) -> None:
        if s_end - s_start < 0.02 or rz1 - rz0 < 0.02:
            return
        px0, py0 = ax + ux * s_start, ay + uy * s_start
        px1, py1 = ax + ux * s_end, ay + uy * s_end
        u_s = (s_end - s_start) / UV_TILE_METRES
        v_s = (rz1 - rz0) / UV_TILE_METRES
        if cross_dot >= 0.0:
            _append_quad(
                bucket,
                (px0, py0, rz0),
                (px1, py1, rz0),
                (px1, py1, rz1),
                (px0, py0, rz1),
                (nx, ny, 0.0),
                u_s,
                v_s,
            )
        else:
            _append_quad(
                bucket,
                (px1, py1, rz0),
                (px0, py0, rz0),
                (px0, py0, rz1),
                (px1, py1, rz1),
                (nx, ny, 0.0),
                u_s,
                v_s,
            )

    if not openings:
        emit_rect(0.0, length, z0, z1)
        return

    # Sort non-overlapping horizontal spans along `s`
    sorted_ops = sorted(openings, key=lambda o: o[0])
    cursor = 0.0
    for s0, s1, oz0, oz1 in sorted_ops:
        s0 = max(cursor, min(length, s0))
        s1 = max(s0, min(length, s1))
        if s0 > cursor:
            emit_rect(cursor, s0, z0, z1)
        if oz0 > z0:
            emit_rect(s0, s1, z0, oz0)
        if oz1 < z1:
            emit_rect(s0, s1, oz1, z1)
        cursor = s1
    if cursor < length:
        emit_rect(cursor, length, z0, z1)


def _export_custom_glb(
    mesh_id: str,
    district_id: str,
    buckets: dict[str, dict[str, list[Any]]],
    out_glb: Path,
    out_meta: Path,
) -> dict[str, Any]:
    spec = {
        "block_id": mesh_id,
        "district_id": district_id,
        "buildings": [],
        "extra_submeshes": _buckets_to_extra_submeshes(buckets),
    }
    return export_block_glb(spec, out_glb, out_meta, max_tris=20_000)


def _cruciform_tower_ring(arm_half: float = 4.8, wing_reach: float = 11.5) -> list[tuple[float, float]]:
    """12-vertex CCW NYCHA-style cruciform '+' tower footprint centred at (0, 0)."""
    a, w = arm_half, wing_reach
    return [
        (-a, -w),
        (a, -w),
        (a, -a),
        (w, -a),
        (w, a),
        (a, a),
        (a, w),
        (-a, w),
        (-a, a),
        (-w, a),
        (-w, -a),
        (-a, -a),
    ]


def _emit_shell_from_ring_with_door(
    buckets: dict[str, dict[str, list[Any]]],
    ring: list[tuple[float, float]],
    z0: float,
    height: float,
    wall_mat: str,
    *,
    door_edge_index: int = 0,
    door_width: float = 2.6,
    door_height: float = 2.9,
    window_cutouts: list[tuple[int, float, float, float, float]] | None = None,
    add_bulkhead: bool = True,
) -> None:
    """Build an exterior shell with a true walk-through front doorway & parapet/bulkhead."""
    wall_b = buckets[wall_mat]
    concrete_b = buckets["WallSurface_Concrete"]
    roof_b = buckets["RoofSurface_Tar"]
    sidewalk_b = buckets["Ground_Concrete"]
    win_by_edge: dict[int, list[tuple[float, float, float, float]]] = {}
    for e_idx, s0, s1, wz0, wz1 in window_cutouts or []:
        win_by_edge.setdefault(e_idx, []).append((s0, s1, wz0, wz1))

    top_z = z0 + height
    n = len(ring)
    for i in range(n):
        ax, ay = ring[i]
        bx, by = ring[(i + 1) % n]
        elen = math.hypot(bx - ax, by - ay)
        if elen < 0.2:
            continue
        ux, uy = (bx - ax) / elen, (by - ay) / elen
        nx, ny = uy, -ux  # outward normal for CCW ring
        ops = list(win_by_edge.get(i, []))
        if i == door_edge_index:
            mid = elen * 0.5
            ops.append((mid - door_width * 0.5, mid + door_width * 0.5, z0, z0 + door_height))
            # Projecting concrete entrance canopy & piers framing the open doorway
            ex, ey = (ax + bx) * 0.5, (ay + by) * 0.5
            append_oriented_box(
                concrete_b,
                concrete_b,
                ex + nx * 0.95,
                ey + ny * 0.95,
                door_width + 1.4,
                1.9,
                z0 + door_height + 0.25,
                0.28,
                ux,
                uy,
            )
            append_oriented_box(
                sidewalk_b,
                sidewalk_b,
                ex + nx * 1.4,
                ey + ny * 1.4,
                door_width + 2.2,
                3.0,
                z0 - 0.08,
                0.08,
                ux,
                uy,
            )
            for sign in (-1.0, 1.0):
                px = ex + ux * sign * (door_width * 0.5 + 0.26) + nx * 0.24
                py = ey + uy * sign * (door_width * 0.5 + 0.26) + ny * 0.24
                append_oriented_box(wall_b, concrete_b, px, py, 0.50, 0.52, z0, door_height + 0.25, ux, uy)

        _append_wall_with_openings(wall_b, ax, ay, bx, by, z0, top_z, (nx, ny), ops)
        # Parapet + stone coping
        mx, my = (ax + bx) * 0.5 - nx * 0.18, (ay + by) * 0.5 - ny * 0.18
        append_oriented_box(wall_b, concrete_b, mx, my, elen, 0.36, top_z, 0.85, ux, uy)
        append_oriented_box(concrete_b, concrete_b, mx, my, elen + 0.08, 0.44, top_z + 0.85, 0.14, ux, uy)

    # Cap roof with a clean oriented box slab + signature brick elevator bulkhead
    min_x, max_x = min(p[0] for p in ring), max(p[0] for p in ring)
    min_y, max_y = min(p[1] for p in ring), max(p[1] for p in ring)
    # Triangulate roof via ear-clipping helper in glb_exporter
    from .glb_exporter import extrude_footprint_mesh

    flat_ring = [c for pt in ring for c in pt]
    roof_only = extrude_footprint_mesh(flat_ring, base_z=z0, height=height)["roof_surface"]
    base_idx = len(roof_b["positions"])
    roof_b["positions"].extend(roof_only["positions"])
    roof_b["normals"].extend(roof_only["normals"])
    roof_b["uvs"].extend(roof_only["uvs"])
    roof_b["indices"].extend([base_idx + k for k in roof_only["indices"]])

    if add_bulkhead:
        cx, cy = (min_x + max_x) * 0.5, (min_y + max_y) * 0.5
        append_oriented_box(wall_b, roof_b, cx, cy, 5.2, 4.6, top_z, 4.6, 1.0, 0.0)
        append_oriented_box(concrete_b, concrete_b, cx, cy, 5.5, 4.9, top_z + 4.6, 0.18, 1.0, 0.0)
        if height >= 28.0:
            append_oriented_box(wall_b, concrete_b, cx, cy, 2.8, 2.6, top_z + 4.78, 2.2, 1.0, 0.0)


def build_housing_project_mlo_ir(
    out_dir: Path,
    *,
    mlo_id: str = "pleasant_towers_mlo",
    world_position: tuple[float, float, float] = (1073.4, 1318.3, 0.5),
    heading_deg: float = 29.0,
    pbr_dir: Path | None = None,
) -> dict[str, Any]:
    """Build Layer 2 Master IR for a walk-in NYC Cruciform Housing Project Tower MLO."""
    out_dir = Path(out_dir)
    meshes_dir = out_dir / "meshes"
    meshes_dir.mkdir(parents=True, exist_ok=True)
    if pbr_dir is None:
        pbr_dir = out_dir / "pbr"
        generate_pbr_palette(DEFAULT_PALETTE, pbr_dir, 512)

    # Cruciform '+' tower: south wing edge 0 is (-4.8, -11.5) -> (+4.8, -11.5)
    # Front doorway is at y = -11.5, x in [-1.3, +1.3], z in [0.0, 2.9]
    # East wing edge 3 is (+11.5, -4.8) -> (+11.5, +4.8); window at y in [-1.2, +1.2], z in [1.0, 2.6]
    ring = _cruciform_tower_ring(arm_half=4.8, wing_reach=11.5)
    shell_b = _new_buckets()
    _emit_shell_from_ring_with_door(
        shell_b,
        ring,
        z0=0.0,
        height=42.5,
        wall_mat="WallSurface_Brick",
        door_edge_index=0,
        door_width=2.6,
        door_height=2.9,
        window_cutouts=[(3, 3.6, 6.0, 1.0, 2.6)],
        add_bulkhead=True,
    )
    # Dry 90 x 50 m concrete pier plaza apron so the tower, bodega and school share solid ground
    append_oriented_box(
        shell_b["Ground_Concrete"], shell_b["Ground_Concrete"], 0.0, -6.0, 90.0, 50.0, -2.03, 2.0
    )
    _export_custom_glb(f"{mlo_id}_shell", mlo_id, shell_b, meshes_dir / f"{mlo_id}_shell.glb", meshes_dir / f"{mlo_id}_shell.json")

    # Room 1: Public Housing Tiled Lobby (x in [-4.5, +4.5], y in [-11.5, -2.0], z in [0.0, 3.6])
    lobby_b = _new_buckets()
    _append_floor_and_ceiling(
        lobby_b["Ground_Concrete"], lobby_b["Ground_Concrete"], -4.5, -11.5, 4.5, -2.0, 0.0, 3.6
    )
    # South wall (y = -11.5, inward normal +Y): front doorway x in [-1.3, +1.3] -> s in [3.2, 5.8] along 9.0 m wall
    _append_wall_with_openings(
        lobby_b["Ground_Concrete"], -4.5, -11.5, 4.5, -11.5, 0.0, 3.6, (0.0, 1.0), [(3.2, 5.8, 0.0, 2.9)]
    )
    # North wall (y = -2.0, inward normal -Y): open arch to corridor x in [-1.4, +1.4] -> s in [3.1, 5.9]
    _append_wall_with_openings(
        lobby_b["Ground_Concrete"], 4.5, -2.0, -4.5, -2.0, 0.0, 3.6, (0.0, -1.0), [(3.1, 5.9, 0.0, 2.9)]
    )
    # West & East lobby walls
    _append_wall_with_openings(lobby_b["Ground_Concrete"], -4.5, -2.0, -4.5, -11.5, 0.0, 3.6, (1.0, 0.0))
    _append_wall_with_openings(lobby_b["Ground_Concrete"], 4.5, -11.5, 4.5, -2.0, 0.0, 3.6, (-1.0, 0.0))
    # Security desk + bulletproof booth glass on west side, steel mailbox bank on east wall
    append_oriented_box(lobby_b["RoofSurface_Tar"], lobby_b["Ground_Concrete"], -3.1, -6.8, 1.4, 3.2, 0.0, 1.1)
    append_oriented_box(lobby_b["WallSurface_Glass"], lobby_b["WallSurface_Glass"], -2.45, -6.8, 0.08, 3.0, 1.1, 1.5)
    append_oriented_box(lobby_b["Fence_Metal"], lobby_b["Fence_Metal"], 4.22, -6.8, 0.35, 3.8, 0.9, 1.6)
    _export_custom_glb(f"{mlo_id}_lobby", mlo_id, lobby_b, meshes_dir / f"{mlo_id}_lobby.glb", meshes_dir / f"{mlo_id}_lobby.json")

    # Room 2: Elevator & Stairwell Corridor (x in [-4.5, +4.5], y in [-2.0, +4.5], z in [0.0, 3.6])
    hall_b = _new_buckets()
    _append_floor_and_ceiling(
        hall_b["Ground_Concrete"], hall_b["Ground_Concrete"], -4.5, -2.0, 4.5, 4.5, 0.0, 3.6
    )
    # South wall shared with lobby (y = -2.0, inward normal +Y): doorway x in [-1.4, +1.4] -> s in [3.1, 5.9]
    _append_wall_with_openings(
        hall_b["Ground_Concrete"], -4.5, -2.0, 4.5, -2.0, 0.0, 3.6, (0.0, 1.0), [(3.1, 5.9, 0.0, 2.9)]
    )
    # East wall shared with Apartment 1A (x = +4.5, inward normal -X): doorway y in [-1.1, +1.1] -> s in [0.9, 3.1] along 6.5 m wall
    _append_wall_with_openings(
        hall_b["Ground_Concrete"], 4.5, -2.0, 4.5, 4.5, 0.0, 3.6, (-1.0, 0.0), [(0.9, 3.1, 0.0, 2.7)]
    )
    # North & West walls
    _append_wall_with_openings(hall_b["Ground_Concrete"], 4.5, 4.5, -4.5, 4.5, 0.0, 3.6, (0.0, -1.0))
    _append_wall_with_openings(hall_b["Ground_Concrete"], -4.5, 4.5, -4.5, -2.0, 0.0, 3.6, (1.0, 0.0))
    # Dual steel elevator doors on north wall + stepped concrete stair flight on west side
    append_oriented_box(hall_b["Fence_Metal"], hall_b["Fence_Metal"], -0.9, 4.38, 1.3, 0.14, 0.0, 2.5)
    append_oriented_box(hall_b["Fence_Metal"], hall_b["Fence_Metal"], 0.9, 4.38, 1.3, 0.14, 0.0, 2.5)
    for step_i in range(6):
        append_oriented_box(
            hall_b["Ground_Concrete"],
            hall_b["Ground_Concrete"],
            -3.3,
            -0.6 + step_i * 0.55,
            1.8,
            0.55,
            0.0,
            (step_i + 1) * 0.24,
        )
    _export_custom_glb(f"{mlo_id}_hall", mlo_id, hall_b, meshes_dir / f"{mlo_id}_hall.glb", meshes_dir / f"{mlo_id}_hall.json")

    # Room 3: Walk-In Project Apartment 1A in East Wing (x in [+4.5, +11.5], y in [-4.5, +4.5], z in [0.0, 3.4])
    apt_b = _new_buckets()
    _append_floor_and_ceiling(
        apt_b["Ground_Concrete"], apt_b["Ground_Concrete"], 4.5, -4.5, 11.5, 4.5, 0.0, 3.4
    )
    # West wall shared with corridor (x = +4.5, inward normal +X): doorway y in [-1.1, +1.1] -> along (+4.5,+4.5)->(+4.5,-4.5) (len 9.0), s in [3.4, 5.6]
    _append_wall_with_openings(
        apt_b["Ground_Concrete"], 4.5, 4.5, 4.5, -4.5, 0.0, 3.4, (1.0, 0.0), [(3.4, 5.6, 0.0, 2.7)]
    )
    # East exterior window wall (x = +11.5, inward normal -X): window y in [-1.2, +1.2] -> along (+11.5,-4.5)->(+11.5,+4.5) (len 9.0), s in [3.3, 5.7]
    _append_wall_with_openings(
        apt_b["Ground_Concrete"], 11.5, -4.5, 11.5, 4.5, 0.0, 3.4, (-1.0, 0.0), [(3.3, 5.7, 1.0, 2.6)]
    )
    _append_wall_with_openings(apt_b["Ground_Concrete"], 4.5, -4.5, 11.5, -4.5, 0.0, 3.4, (0.0, 1.0))
    _append_wall_with_openings(apt_b["Ground_Concrete"], 11.5, 4.5, 4.5, 4.5, 0.0, 3.4, (0.0, -1.0))
    # Kitchenette counter & living room table
    append_oriented_box(apt_b["RoofSurface_Tar"], apt_b["Ground_Concrete"], 8.2, 3.7, 3.6, 0.9, 0.0, 0.95)
    append_oriented_box(apt_b["Fence_Metal"], apt_b["Ground_Concrete"], 8.4, -1.6, 1.6, 1.1, 0.0, 0.78)
    _export_custom_glb(f"{mlo_id}_apt", mlo_id, apt_b, meshes_dir / f"{mlo_id}_apt.glb", meshes_dir / f"{mlo_id}_apt.json")

    manifest: dict[str, Any] = {
        "schema_version": 1,
        "layer": "master_ir_mlo",
        "engine_agnostic": True,
        "mlo_id": mlo_id,
        "category": "housing_project_tower",
        "lore_name": "Pleasant Avenue Towers — Building 1 Lobby & Unit 1A",
        "pbr_dir": str(pbr_dir),
        "world_position": list(world_position),
        "heading_deg": heading_deg,
        "envelope": {"bb_min": [-46.0, -32.0, -2.3], "bb_max": [46.0, 20.0, 49.8]},
        "rooms": [
            {
                "index": 0,
                "name": "limbo",
                "bb_min": [-46.0, -32.0, -2.3],
                "bb_max": [46.0, 20.0, 49.8],
                "glb": f"meshes/{mlo_id}_shell.glb",
                "is_exterior_shell": True,
            },
            {
                "index": 1,
                "name": "lobby",
                "bb_min": [-4.6, -11.6, -0.1],
                "bb_max": [4.6, -1.9, 3.7],
                "glb": f"meshes/{mlo_id}_lobby.glb",
                "timecycle": "int_GasStation",
            },
            {
                "index": 2,
                "name": "corridor_stair",
                "bb_min": [-4.6, -2.1, -0.1],
                "bb_max": [4.6, 4.6, 3.7],
                "glb": f"meshes/{mlo_id}_hall.glb",
                "timecycle": "int_GasStation",
            },
            {
                "index": 3,
                "name": "apartment_1a",
                "bb_min": [4.4, -4.6, -0.1],
                "bb_max": [11.6, 4.6, 3.5],
                "glb": f"meshes/{mlo_id}_apt.glb",
                "timecycle": "int_GasStation",
            },
        ],
        "portals": [
            {
                "name": "front_entrance",
                "room_from": 1,
                "room_to": 0,
                "exterior": True,
                "corners": [[-1.3, -11.5, 0.0], [1.3, -11.5, 0.0], [1.3, -11.5, 2.9], [-1.3, -11.5, 2.9]],
            },
            {
                "name": "lobby_to_corridor",
                "room_from": 1,
                "room_to": 2,
                "exterior": False,
                "corners": [[-1.4, -2.0, 0.0], [1.4, -2.0, 0.0], [1.4, -2.0, 2.9], [-1.4, -2.0, 2.9]],
            },
            {
                "name": "corridor_to_apt_1a",
                "room_from": 2,
                "room_to": 3,
                "exterior": False,
                "corners": [[4.5, -1.1, 0.0], [4.5, 1.1, 0.0], [4.5, 1.1, 2.7], [4.5, -1.1, 2.7]],
            },
            {
                "name": "apt_1a_courtyard_window",
                "room_from": 3,
                "room_to": 0,
                "exterior": True,
                "corners": [[11.5, -1.2, 1.0], [11.5, 1.2, 1.0], [11.5, 1.2, 2.6], [11.5, -1.2, 2.6]],
            },
        ],
        "prop_sockets": [
            {"socket": "bench_courtyard_ny", "x": 3.2, "y": -9.2, "z": 0.0, "heading_deg": 90.0, "room": "lobby"},
        ],
    }
    (out_dir / "mlo_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def build_corner_bodega_mlo_ir(
    out_dir: Path,
    *,
    mlo_id: str = "harlem_bodega_mlo",
    world_position: tuple[float, float, float] = (1035.0, 1288.0, 0.5),
    heading_deg: float = 29.0,
    pbr_dir: Path | None = None,
) -> dict[str, Any]:
    """Build Layer 2 Master IR for a walk-in NYC Corner Bodega / Deli Storefront MLO."""
    out_dir = Path(out_dir)
    meshes_dir = out_dir / "meshes"
    meshes_dir.mkdir(parents=True, exist_ok=True)
    if pbr_dir is None:
        pbr_dir = out_dir / "pbr"
        generate_pbr_palette(DEFAULT_PALETTE, pbr_dir, 512)

    # 10m x 11m 5-story brick tenement corner building: x in [-5.0, +5.0], y in [-5.5, +5.5]
    # South streetfront edge 0: (-5.0, -5.5) -> (+5.0, -5.5), door at x in [-1.2, +1.2], storefront window at x in [+1.6, +4.2]
    ring = [(-5.0, -5.5), (5.0, -5.5), (5.0, 5.5), (-5.0, 5.5)]
    shell_b = _new_buckets()
    _emit_shell_from_ring_with_door(
        shell_b,
        ring,
        z0=0.0,
        height=16.8,
        wall_mat="WallSurface_Brick",
        door_edge_index=0,
        door_width=2.4,
        door_height=2.8,
        window_cutouts=[(0, 6.6, 9.2, 0.9, 2.7)],
        add_bulkhead=True,
    )
    _export_custom_glb(f"{mlo_id}_shell", mlo_id, shell_b, meshes_dir / f"{mlo_id}_shell.glb", meshes_dir / f"{mlo_id}_shell.json")

    # Room 1: Sales floor (x in [-4.8, +4.8], y in [-5.5, +2.0], z in [0.0, 3.6])
    sales_b = _new_buckets()
    _append_floor_and_ceiling(
        sales_b["Ground_Concrete"], sales_b["Ground_Concrete"], -4.8, -5.5, 4.8, 2.0, 0.0, 3.6
    )
    # South storefront wall (len 9.6): door x in [-1.2, +1.2] -> s in [3.6, 6.0], display window x in [1.6, 4.2] -> s in [6.4, 9.0]
    _append_wall_with_openings(
        sales_b["Ground_Concrete"],
        -4.8,
        -5.5,
        4.8,
        -5.5,
        0.0,
        3.6,
        (0.0, 1.0),
        [(3.6, 6.0, 0.0, 2.8), (6.4, 9.0, 0.9, 2.7)],
    )
    # North partition wall to stockroom (y = +2.0): doorway x in [-1.1, +1.1] -> s in [3.7, 5.9]
    _append_wall_with_openings(
        sales_b["Ground_Concrete"], 4.8, 2.0, -4.8, 2.0, 0.0, 3.6, (0.0, -1.0), [(3.7, 5.9, 0.0, 2.7)]
    )
    _append_wall_with_openings(sales_b["Ground_Concrete"], -4.8, 2.0, -4.8, -5.5, 0.0, 3.6, (1.0, 0.0))
    _append_wall_with_openings(sales_b["Ground_Concrete"], 4.8, -5.5, 4.8, 2.0, 0.0, 3.6, (-1.0, 0.0))
    # Deli counter on west wall, glass drink coolers on east wall, snack gondola in center-east
    append_oriented_box(sales_b["RoofSurface_Tar"], sales_b["Ground_Concrete"], -3.4, -1.8, 1.2, 4.6, 0.0, 1.05)
    append_oriented_box(sales_b["Fence_Metal"], sales_b["WallSurface_Glass"], 4.35, -1.2, 0.65, 4.4, 0.0, 2.35)
    append_oriented_box(sales_b["Fence_Metal"], sales_b["Ground_Concrete"], 1.5, -1.2, 0.9, 3.2, 0.0, 1.55)
    _export_custom_glb(f"{mlo_id}_sales", mlo_id, sales_b, meshes_dir / f"{mlo_id}_sales.glb", meshes_dir / f"{mlo_id}_sales.json")

    # Room 2: Back stockroom (x in [-4.8, +4.8], y in [+2.0, +5.3], z in [0.0, 3.6])
    stock_b = _new_buckets()
    _append_floor_and_ceiling(
        stock_b["Ground_Concrete"], stock_b["Ground_Concrete"], -4.8, 2.0, 4.8, 5.3, 0.0, 3.6
    )
    _append_wall_with_openings(
        stock_b["Ground_Concrete"], -4.8, 2.0, 4.8, 2.0, 0.0, 3.6, (0.0, 1.0), [(3.7, 5.9, 0.0, 2.7)]
    )
    _append_wall_with_openings(stock_b["Ground_Concrete"], 4.8, 5.3, -4.8, 5.3, 0.0, 3.6, (0.0, -1.0))
    _append_wall_with_openings(stock_b["Ground_Concrete"], -4.8, 5.3, -4.8, 2.0, 0.0, 3.6, (1.0, 0.0))
    _append_wall_with_openings(stock_b["Ground_Concrete"], 4.8, 2.0, 4.8, 5.3, 0.0, 3.6, (-1.0, 0.0))
    append_oriented_box(stock_b["Fence_Metal"], stock_b["Ground_Concrete"], -2.8, 4.6, 3.2, 0.8, 0.0, 2.1)
    append_oriented_box(stock_b["Fence_Metal"], stock_b["Ground_Concrete"], 2.8, 4.6, 3.2, 0.8, 0.0, 2.1)
    _export_custom_glb(f"{mlo_id}_stock", mlo_id, stock_b, meshes_dir / f"{mlo_id}_stock.glb", meshes_dir / f"{mlo_id}_stock.json")

    manifest: dict[str, Any] = {
        "schema_version": 1,
        "layer": "master_ir_mlo",
        "engine_agnostic": True,
        "mlo_id": mlo_id,
        "category": "corner_bodega",
        "lore_name": "Uptown Corner Deli & Grocery",
        "pbr_dir": str(pbr_dir),
        "world_position": list(world_position),
        "heading_deg": heading_deg,
        "envelope": {"bb_min": [-6.5, -8.5, -0.2], "bb_max": [6.5, 6.5, 22.0]},
        "rooms": [
            {
                "index": 0,
                "name": "limbo",
                "bb_min": [-6.5, -8.5, -0.2],
                "bb_max": [6.5, 6.5, 22.0],
                "glb": f"meshes/{mlo_id}_shell.glb",
                "is_exterior_shell": True,
            },
            {
                "index": 1,
                "name": "sales_floor",
                "bb_min": [-4.9, -5.6, -0.1],
                "bb_max": [4.9, 2.1, 3.7],
                "glb": f"meshes/{mlo_id}_sales.glb",
                "timecycle": "int_GasStation",
            },
            {
                "index": 2,
                "name": "back_storage",
                "bb_min": [-4.9, 1.9, -0.1],
                "bb_max": [4.9, 5.4, 3.7],
                "glb": f"meshes/{mlo_id}_stock.glb",
                "timecycle": "int_GasStation",
            },
        ],
        "portals": [
            {
                "name": "bodega_entrance",
                "room_from": 1,
                "room_to": 0,
                "exterior": True,
                "corners": [[-1.2, -5.5, 0.0], [1.2, -5.5, 0.0], [1.2, -5.5, 2.8], [-1.2, -5.5, 2.8]],
            },
            {
                "name": "storefront_window",
                "room_from": 1,
                "room_to": 0,
                "exterior": True,
                "corners": [[1.6, -5.5, 0.9], [4.2, -5.5, 0.9], [4.2, -5.5, 2.7], [1.6, -5.5, 2.7]],
            },
            {
                "name": "sales_to_storage",
                "room_from": 1,
                "room_to": 2,
                "exterior": False,
                "corners": [[-1.1, 2.0, 0.0], [1.1, 2.0, 0.0], [1.1, 2.0, 2.7], [-1.1, 2.0, 2.7]],
            },
        ],
        "prop_sockets": [],
    }
    (out_dir / "mlo_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def build_public_school_mlo_ir(
    out_dir: Path,
    *,
    mlo_id: str = "harlem_school_mlo",
    world_position: tuple[float, float, float] = (998.0, 1308.0, 0.5),
    heading_deg: float = 29.0,
    pbr_dir: Path | None = None,
) -> dict[str, Any]:
    """Build Layer 2 Master IR for a walk-in NYC Public School (Foyer, Classroom & Gym) MLO."""
    out_dir = Path(out_dir)
    meshes_dir = out_dir / "meshes"
    meshes_dir.mkdir(parents=True, exist_ok=True)
    if pbr_dir is None:
        pbr_dir = out_dir / "pbr"
        generate_pbr_palette(DEFAULT_PALETTE, pbr_dir, 512)

    # 18m x 15m 4-story NYC limestone/concrete civic school: x in [-9.0, +9.0], y in [-7.5, +7.5]
    ring = [(-9.0, -7.5), (9.0, -7.5), (9.0, 7.5), (-9.0, 7.5)]
    shell_b = _new_buckets()
    _emit_shell_from_ring_with_door(
        shell_b,
        ring,
        z0=0.0,
        height=17.2,
        wall_mat="WallSurface_Concrete",
        door_edge_index=0,
        door_width=3.2,
        door_height=3.1,
        add_bulkhead=True,
    )
    _export_custom_glb(f"{mlo_id}_shell", mlo_id, shell_b, meshes_dir / f"{mlo_id}_shell.glb", meshes_dir / f"{mlo_id}_shell.json")

    # Room 1: Main Locker Foyer (x in [-8.8, +2.4], y in [-7.5, -0.5], z in [0.0, 4.2])
    foyer_b = _new_buckets()
    _append_floor_and_ceiling(
        foyer_b["Ground_Concrete"], foyer_b["Ground_Concrete"], -8.8, -7.5, 2.4, -0.5, 0.0, 4.2
    )
    # South wall (-8.8..+2.4, len 11.2): doorway x in [-1.6, +1.6] -> s in [7.2, 10.4]
    _append_wall_with_openings(
        foyer_b["Ground_Concrete"], -8.8, -7.5, 2.4, -7.5, 0.0, 4.2, (0.0, 1.0), [(7.2, 10.4, 0.0, 3.1)]
    )
    # North wall (+2.4..-8.8, len 11.2): doorway to gym at x in [-5.2, -2.4] -> s in [4.8, 7.6]
    _append_wall_with_openings(
        foyer_b["Ground_Concrete"], 2.4, -0.5, -8.8, -0.5, 0.0, 4.2, (0.0, -1.0), [(4.8, 7.6, 0.0, 3.0)]
    )
    # East wall (x = +2.4, y in [-7.5, -0.5], len 7.0): doorway to Classroom 101 at y in [-5.0, -2.6] -> s in [2.5, 4.9]
    _append_wall_with_openings(
        foyer_b["Ground_Concrete"], 2.4, -7.5, 2.4, -0.5, 0.0, 4.2, (-1.0, 0.0), [(2.5, 4.9, 0.0, 2.8)]
    )
    _append_wall_with_openings(foyer_b["Ground_Concrete"], -8.8, -0.5, -8.8, -7.5, 0.0, 4.2, (1.0, 0.0))
    # Student locker banks along west & south-west walls
    append_oriented_box(foyer_b["Fence_Metal"], foyer_b["Fence_Metal"], -8.45, -4.0, 0.45, 5.6, 0.0, 2.0)
    append_oriented_box(foyer_b["Fence_Metal"], foyer_b["Fence_Metal"], -5.2, -7.15, 5.2, 0.45, 0.0, 2.0)
    _export_custom_glb(f"{mlo_id}_foyer", mlo_id, foyer_b, meshes_dir / f"{mlo_id}_foyer.glb", meshes_dir / f"{mlo_id}_foyer.json")

    # Room 2: Classroom 101 (x in [+2.4, +8.8], y in [-7.5, -0.5], z in [0.0, 4.2])
    cls_b = _new_buckets()
    _append_floor_and_ceiling(
        cls_b["Ground_Concrete"], cls_b["Ground_Concrete"], 2.4, -7.5, 8.8, -0.5, 0.0, 4.2
    )
    # West wall (+2.4, -0.5 -> -7.5, len 7.0): doorway y in [-5.0, -2.6] -> s in [2.1, 4.5]
    _append_wall_with_openings(
        cls_b["Ground_Concrete"], 2.4, -0.5, 2.4, -7.5, 0.0, 4.2, (1.0, 0.0), [(2.1, 4.5, 0.0, 2.8)]
    )
    _append_wall_with_openings(cls_b["Ground_Concrete"], 2.4, -7.5, 8.8, -7.5, 0.0, 4.2, (0.0, 1.0))
    _append_wall_with_openings(cls_b["Ground_Concrete"], 8.8, -7.5, 8.8, -0.5, 0.0, 4.2, (-1.0, 0.0))
    _append_wall_with_openings(cls_b["Ground_Concrete"], 8.8, -0.5, 2.4, -0.5, 0.0, 4.2, (0.0, -1.0))
    # Teacher desk + 4 student desks
    append_oriented_box(cls_b["RoofSurface_Tar"], cls_b["Ground_Concrete"], 7.6, -4.0, 1.0, 2.6, 0.0, 0.85)
    for dx in (4.4, 6.0):
        for dy in (-5.6, -2.4):
            append_oriented_box(cls_b["Fence_Metal"], cls_b["Ground_Concrete"], dx, dy, 0.85, 1.4, 0.0, 0.76)
    _export_custom_glb(f"{mlo_id}_classroom", mlo_id, cls_b, meshes_dir / f"{mlo_id}_classroom.glb", meshes_dir / f"{mlo_id}_classroom.json")

    # Room 3: School Gymnasium (x in [-8.8, +8.8], y in [-0.5, +7.3], z in [0.0, 5.4])
    gym_b = _new_buckets()
    _append_floor_and_ceiling(
        gym_b["Ground_Concrete"], gym_b["Ground_Concrete"], -8.8, -0.5, 8.8, 7.3, 0.0, 5.4
    )
    # South wall (-8.8..+8.8, len 17.6): doorway x in [-5.2, -2.4] -> s in [3.6, 6.4]
    _append_wall_with_openings(
        gym_b["Ground_Concrete"], -8.8, -0.5, 8.8, -0.5, 0.0, 5.4, (0.0, 1.0), [(3.6, 6.4, 0.0, 3.0)]
    )
    _append_wall_with_openings(gym_b["Ground_Concrete"], 8.8, -0.5, 8.8, 7.3, 0.0, 5.4, (-1.0, 0.0))
    _append_wall_with_openings(gym_b["Ground_Concrete"], 8.8, 7.3, -8.8, 7.3, 0.0, 5.4, (0.0, -1.0))
    _append_wall_with_openings(gym_b["Ground_Concrete"], -8.8, 7.3, -8.8, -0.5, 0.0, 5.4, (1.0, 0.0))
    # Bleacher benches along north gym wall
    for tier in range(3):
        append_oriented_box(
            gym_b["RoofSurface_Tar"],
            gym_b["Ground_Concrete"],
            0.0,
            6.8 - tier * 0.55,
            10.0,
            0.55,
            0.0,
            (tier + 1) * 0.42,
        )
    _export_custom_glb(f"{mlo_id}_gym", mlo_id, gym_b, meshes_dir / f"{mlo_id}_gym.glb", meshes_dir / f"{mlo_id}_gym.json")

    manifest: dict[str, Any] = {
        "schema_version": 1,
        "layer": "master_ir_mlo",
        "engine_agnostic": True,
        "mlo_id": mlo_id,
        "category": "public_school",
        "lore_name": "East Harlem Preparatory Academy",
        "pbr_dir": str(pbr_dir),
        "world_position": list(world_position),
        "heading_deg": heading_deg,
        "envelope": {"bb_min": [-10.5, -10.5, -0.2], "bb_max": [10.5, 9.0, 23.0]},
        "rooms": [
            {
                "index": 0,
                "name": "limbo",
                "bb_min": [-10.5, -10.5, -0.2],
                "bb_max": [10.5, 9.0, 23.0],
                "glb": f"meshes/{mlo_id}_shell.glb",
                "is_exterior_shell": True,
            },
            {
                "index": 1,
                "name": "main_foyer",
                "bb_min": [-8.9, -7.6, -0.1],
                "bb_max": [2.5, -0.4, 4.3],
                "glb": f"meshes/{mlo_id}_foyer.glb",
                "timecycle": "int_GasStation",
            },
            {
                "index": 2,
                "name": "classroom_101",
                "bb_min": [2.3, -7.6, -0.1],
                "bb_max": [8.9, -0.4, 4.3],
                "glb": f"meshes/{mlo_id}_classroom.glb",
                "timecycle": "int_GasStation",
            },
            {
                "index": 3,
                "name": "mini_gym",
                "bb_min": [-8.9, -0.6, -0.1],
                "bb_max": [8.9, 7.4, 5.5],
                "glb": f"meshes/{mlo_id}_gym.glb",
                "timecycle": "int_GasStation",
            },
        ],
        "portals": [
            {
                "name": "school_main_doors",
                "room_from": 1,
                "room_to": 0,
                "exterior": True,
                "corners": [[-1.6, -7.5, 0.0], [1.6, -7.5, 0.0], [1.6, -7.5, 3.1], [-1.6, -7.5, 3.1]],
            },
            {
                "name": "foyer_to_classroom",
                "room_from": 1,
                "room_to": 2,
                "exterior": False,
                "corners": [[2.4, -5.0, 0.0], [2.4, -2.6, 0.0], [2.4, -2.6, 2.8], [2.4, -5.0, 2.8]],
            },
            {
                "name": "foyer_to_gym",
                "room_from": 1,
                "room_to": 3,
                "exterior": False,
                "corners": [[-5.2, -0.5, 0.0], [-2.4, -0.5, 0.0], [-2.4, -0.5, 3.0], [-5.2, -0.5, 3.0]],
            },
        ],
        "prop_sockets": [
            {"socket": "basketball_hoop_ny", "x": 8.1, "y": 3.4, "z": 0.0, "heading_deg": 90.0, "room": "mini_gym"},
        ],
    }
    (out_dir / "mlo_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest
