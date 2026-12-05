"""Layer 2 Clean-IP Engine-Agnostic glTF 2.0 (.glb) Master IR Block Exporter.

Pure Python 3.12 standard library implementation (zero external binary deps).
Converts city-agnostic block specs into spec-compliant glTF 2.0 binary (.glb)
meshes (Y-up right-handed coordinates) plus clean semantic metadata JSON for
downstream compilers (FiveM Gen9 via Sollumz and Rockstar Project ROME).
"""
from __future__ import annotations

import json
import math
import struct
from pathlib import Path
from typing import Any

GLTF_MAGIC = 0x46546C67  # b"glTF"
GLTF_VERSION = 2
CHUNK_JSON = 0x4E4F534A  # b"JSON"
CHUNK_BIN = 0x004E4942   # b"BIN\x00"

TARGET_ARRAY_BUFFER = 34962
TARGET_ELEMENT_ARRAY_BUFFER = 34963

COMPONENT_UNSIGNED_SHORT = 5123
COMPONENT_UNSIGNED_INT = 5125
COMPONENT_FLOAT = 5126

UV_TILE_METRES = 4.0
DEFAULT_MAX_TRIS = 20_000

MATERIAL_ORDER: tuple[str, ...] = (
    "WallSurface_Brick",
    "WallSurface_Glass",
    "WallSurface_Concrete",
    "RoofSurface_Tar",
    "Ground_Asphalt",
)

LANDSCAPE_MATERIAL_ORDER: tuple[str, ...] = (
    "Ground_Grass",
    "Ground_Concrete",
    "Ground_Parking",
    "Fence_Metal",
    "WaterSurface",
    "RoofSurface_Green",
    "RoofSurface_Shingle",
)

INTERIOR_MATERIAL_ORDER: tuple[str, ...] = (
    "WallSurface_BrownBrick_Plain",
    "WallSurface_Brick_Plain",
    "WallSurface_TanBrick_Plain",
    "WallSurface_Concrete_Plain",
    "Interior_Plaster",
    "Interior_Tile",
    "Interior_Ceiling",
)

SURFACE_MATERIAL_ORDER: tuple[str, ...] = (
    "Surface_Playground_Red",
    "Surface_Playground_Yellow",
    "Surface_Court_Asphalt",
    "Surface_Pool_Water",
    "Surface_Rail_Ballast",
    "Surface_BusLane_Red",
    "Surface_BikeLane_Green",
    "Surface_Crosshatch_Buffer",
)

MATERIAL_DEFINITIONS: dict[str, dict[str, Any]] = {
    "WallSurface_Brick": {
        "name": "WallSurface_Brick",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.58, 0.28, 0.22, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.85,
        },
        "doubleSided": False,
    },
    "WallSurface_Glass": {
        "name": "WallSurface_Glass",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.35, 0.52, 0.62, 1.0],
            "metallicFactor": 0.25,
            "roughnessFactor": 0.12,
        },
        "doubleSided": False,
    },
    "WallSurface_Concrete": {
        "name": "WallSurface_Concrete",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.62, 0.61, 0.58, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.88,
        },
        "doubleSided": False,
    },
    "RoofSurface_Tar": {
        "name": "RoofSurface_Tar",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.18, 0.19, 0.20, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.92,
        },
        "doubleSided": False,
    },
    "Ground_Asphalt": {
        "name": "Ground_Asphalt",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.14, 0.14, 0.15, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.90,
        },
        "doubleSided": False,
    },
    "Ground_Grass": {
        "name": "Ground_Grass",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.27, 0.42, 0.21, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.90,
        },
        "doubleSided": False,
    },
    "Ground_Concrete": {
        "name": "Ground_Concrete",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.65, 0.64, 0.61, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.86,
        },
        "doubleSided": False,
    },
    "Ground_Parking": {
        "name": "Ground_Parking",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.13, 0.13, 0.14, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.86,
        },
        "doubleSided": False,
    },
    "Fence_Metal": {
        "name": "Fence_Metal",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.14, 0.15, 0.16, 1.0],
            "metallicFactor": 0.80,
            "roughnessFactor": 0.42,
        },
        "doubleSided": False,
    },
    "WaterSurface": {
        "name": "WaterSurface",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.06, 0.25, 0.34, 0.78],
            "metallicFactor": 0.05,
            "roughnessFactor": 0.16,
        },
        "doubleSided": True,
    },
    "RoofSurface_Green": {
        "name": "RoofSurface_Green",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.24, 0.44, 0.22, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.88,
        },
        "doubleSided": False,
    },
    "RoofSurface_SilverCoat": {
        "name": "RoofSurface_SilverCoat",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.4, 0.41, 0.42, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.7,
        },
        "doubleSided": False,
    },
    "WallSurface_Siding_White": {
        "name": "WallSurface_Siding_White",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.47, 0.465, 0.445, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.7,
        },
        "doubleSided": False,
    },
    "WallSurface_Siding_SlateBlue": {
        "name": "WallSurface_Siding_SlateBlue",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.3, 0.34, 0.38, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.7,
        },
        "doubleSided": False,
    },
    "WallSurface_Siding_Sage": {
        "name": "WallSurface_Siding_Sage",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.34, 0.36, 0.3, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.7,
        },
        "doubleSided": False,
    },
    "RoofSurface_Shingle": {
        "name": "RoofSurface_Shingle",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.36, 0.29, 0.25, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.90,
        },
        "doubleSided": False,
    },
    "WallSurface_WindowEmissive": {
        "name": "WallSurface_WindowEmissive",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.98, 0.86, 0.58, 1.0],
            "metallicFactor": 0.10,
            "roughnessFactor": 0.18,
        },
        "emissiveFactor": [0.85, 0.68, 0.36],
        "doubleSided": False,
    },
    "Road_Markings": {
        "name": "Road_Markings",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.96, 0.96, 0.94, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.72,
        },
        "doubleSided": False,
    },
    "WallSurface_BrownBrick_Plain": {
        "name": "WallSurface_BrownBrick_Plain",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.54, 0.38, 0.29, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.87,
        },
        "doubleSided": False,
    },
    "WallSurface_Brick_Plain": {
        "name": "WallSurface_Brick_Plain",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.54, 0.27, 0.21, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.87,
        },
        "doubleSided": False,
    },
    "WallSurface_TanBrick_Plain": {
        "name": "WallSurface_TanBrick_Plain",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.76, 0.66, 0.51, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.87,
        },
        "doubleSided": False,
    },
    "WallSurface_Concrete_Plain": {
        "name": "WallSurface_Concrete_Plain",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.70, 0.67, 0.62, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.88,
        },
        "doubleSided": False,
    },
    "Interior_Plaster": {
        "name": "Interior_Plaster",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.87, 0.85, 0.82, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.86,
        },
        "doubleSided": False,
    },
    "Interior_Tile": {
        "name": "Interior_Tile",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.78, 0.76, 0.72, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.34,
        },
        "doubleSided": False,
    },
    "Interior_Ceiling": {
        "name": "Interior_Ceiling",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.90, 0.90, 0.88, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.92,
        },
        "doubleSided": False,
    },
    "Surface_Playground_Red": {
        "name": "Surface_Playground_Red",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.68, 0.23, 0.19, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.82,
        },
        "doubleSided": False,
    },
    "Surface_Playground_Yellow": {
        "name": "Surface_Playground_Yellow",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.84, 0.68, 0.23, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.82,
        },
        "doubleSided": False,
    },
    "Surface_Court_Asphalt": {
        "name": "Surface_Court_Asphalt",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.22, 0.45, 0.35, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.78,
        },
        "doubleSided": False,
    },
    "Surface_Pool_Water": {
        "name": "Surface_Pool_Water",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.21, 0.69, 0.84, 1.0],
            "metallicFactor": 0.05,
            "roughnessFactor": 0.12,
        },
        "doubleSided": False,
    },
    "Surface_Rail_Ballast": {
        "name": "Surface_Rail_Ballast",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.44, 0.42, 0.38, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.94,
        },
        "doubleSided": False,
    },
    "Surface_BusLane_Red": {
        "name": "Surface_BusLane_Red",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.64, 0.22, 0.18, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.84,
        },
        "doubleSided": False,
    },
    "Surface_BikeLane_Green": {
        "name": "Surface_BikeLane_Green",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.18, 0.52, 0.31, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.80,
        },
        "doubleSided": False,
    },
    "Surface_Crosshatch_Buffer": {
        "name": "Surface_Crosshatch_Buffer",
        "pbrMetallicRoughness": {
            "baseColorFactor": [0.36, 0.36, 0.37, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.86,
        },
        "doubleSided": False,
    },
}

COLLISION_TAGS: dict[str, str] = {
    "WallSurface_Brick": "collision_masonry_wall",
    "WallSurface_BrownBrick_Plain": "collision_masonry_wall",
    "WallSurface_Brick_Plain": "collision_masonry_wall",
    "WallSurface_TanBrick_Plain": "collision_masonry_wall",
    "WallSurface_Glass": "collision_glass_curtain",
    "WallSurface_Concrete": "collision_concrete_wall",
    "WallSurface_Concrete_Plain": "collision_concrete_wall",
    "WallSurface_WindowEmissive": "collision_glass_curtain",
    "Interior_Plaster": "collision_concrete_wall",
    "Interior_Tile": "collision_ground_concrete",
    "Interior_Ceiling": "collision_concrete_wall",
    "RoofSurface_Tar": "collision_roof_tar",
    "RoofSurface_Green": "collision_roof_tar",
    "RoofSurface_Shingle": "collision_roof_tar",
    "RoofSurface_SilverCoat": "collision_roof_tar",
    "WallSurface_Siding_White": "collision_concrete_wall",
    "WallSurface_Siding_SlateBlue": "collision_concrete_wall",
    "WallSurface_Siding_Sage": "collision_concrete_wall",
    "Ground_Asphalt": "collision_ground_asphalt",
    "Ground_Grass": "collision_ground_grass",
    "Ground_Concrete": "collision_ground_concrete",
    "Ground_Parking": "collision_ground_parking",
    "Ground_YardPaving": "collision_ground_concrete",
    "Road_Markings": "collision_ground_asphalt",
    "Fence_Metal": "collision_fence_metal",
    # Water is visual/game-water data, never static mesh collision.  The
    # FiveM compiler explicitly omits this tag from YBN triangle generation.
    "WaterSurface": "collision_none",
    "Surface_Playground_Red": "collision_ground_concrete",
    "Surface_Playground_Yellow": "collision_ground_concrete",
    "Surface_Court_Asphalt": "collision_ground_asphalt",
    "Surface_Pool_Water": "collision_ground_concrete",
    "Surface_Rail_Ballast": "collision_ground_asphalt",
    "Surface_BusLane_Red": "collision_ground_asphalt",
    "Surface_BikeLane_Green": "collision_ground_asphalt",
    "Surface_Crosshatch_Buffer": "collision_ground_asphalt",
}

_WALL_TYPE_ALIASES: dict[str, str] = {
    "brick": "WallSurface_Brick",
    "masonry": "WallSurface_Brick",
    "residential": "WallSurface_Brick",
    "brownstone": "WallSurface_Brick",
    "tenement": "WallSurface_Brick",
    "project": "WallSurface_Brick",
    "project_tower": "WallSurface_Brick",
    "mixed": "WallSurface_Brick",
    "0": "WallSurface_Brick",
    "5": "WallSurface_Brick",
    "glass": "WallSurface_Glass",
    "office": "WallSurface_Glass",
    "commercial": "WallSurface_Glass",
    "commercial_tower": "WallSurface_Glass",
    "skyscraper": "WallSurface_Glass",
    "curtain_wall": "WallSurface_Glass",
    "tower": "WallSurface_Glass",
    "1": "WallSurface_Glass",
    "concrete": "WallSurface_Concrete",
    "industrial": "WallSurface_Concrete",
    "warehouse": "WallSurface_Concrete",
    "civic": "WallSurface_Concrete",
    "school": "WallSurface_Concrete",
    "limestone": "WallSurface_Concrete",
    "stone": "WallSurface_Concrete",
    "2": "WallSurface_Concrete",
    "3": "WallSurface_Concrete",
}

_FORBIDDEN_PROP_PREFIXES: tuple[str, ...] = (
    "prop_",
    "hei_prop_",
    "xm_prop_",
    "ch_prop_",
    "sf_prop_",
    "imp_prop_",
    "ba_prop_",
    "vw_prop_",
    "v_ilev_",
)


def _to_gltf_coords(game_x: float, game_y: float, z_up: float) -> list[float]:
    """Convert game-space (x, y, z_up) to Y-up right-handed glTF (x, z_up, -y)."""
    return [float(game_x), float(z_up), float(-game_y)]


def _parse_footprint_xy(footprint_xy: list[float] | list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Normalize flat [x0, y0, x1, y1, ...] or pair sequence into unique 2D ring."""
    if not footprint_xy:
        raise ValueError("footprint_xy must not be empty")

    if isinstance(footprint_xy[0], (list, tuple)):
        pts = [(float(p[0]), float(p[1])) for p in footprint_xy]  # type: ignore[index]
    else:
        if len(footprint_xy) % 2 != 0:
            raise ValueError("Flat footprint_xy must have an even number of floats")
        pts = [
            (float(footprint_xy[i]), float(footprint_xy[i + 1]))  # type: ignore[arg-type]
            for i in range(0, len(footprint_xy), 2)
        ]

    # Strip explicit closing vertex if it duplicates the start vertex
    if len(pts) > 1 and math.hypot(pts[-1][0] - pts[0][0], pts[-1][1] - pts[0][1]) < 1e-9:
        pts.pop()

    # Collapse zero-length consecutive segments
    cleaned: list[tuple[float, float]] = []
    for pt in pts:
        if not cleaned or math.hypot(pt[0] - cleaned[-1][0], pt[1] - cleaned[-1][1]) >= 1e-9:
            cleaned.append(pt)
    if len(cleaned) > 1 and math.hypot(cleaned[-1][0] - cleaned[0][0], cleaned[-1][1] - cleaned[0][1]) < 1e-9:
        cleaned.pop()

    if len(cleaned) < 3:
        raise ValueError("footprint_xy must contain at least 3 distinct vertices")
    return cleaned


def _signed_area_2d(pts: list[tuple[float, float]]) -> float:
    """Return twice the signed area (positive => CCW in game XY)."""
    n = len(pts)
    return sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))


def _cross_2d(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float]) -> float:
    return (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])


def _point_in_triangle_2d(
    p: tuple[float, float],
    a: tuple[float, float],
    b: tuple[float, float],
    c: tuple[float, float],
) -> bool:
    """Return True if p is inside or on the boundary of CCW triangle (a, b, c)."""
    c1 = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
    c2 = (c[0] - b[0]) * (p[1] - b[1]) - (c[1] - b[1]) * (p[0] - b[0])
    c3 = (a[0] - c[0]) * (p[1] - c[1]) - (a[1] - c[1]) * (p[0] - c[0])
    eps = -1e-9
    return c1 >= eps and c2 >= eps and c3 >= eps


def _triangulate_ccw_polygon(pts: list[tuple[float, float]]) -> list[tuple[int, int, int]]:
    """Triangulate a simple CCW 2D polygon using ear clipping."""
    n = len(pts)
    if n == 3:
        return [(0, 1, 2)]

    remaining = list(range(n))
    triangles: list[tuple[int, int, int]] = []
    guard = 0
    max_iters = n * n + 8

    while len(remaining) > 3 and guard < max_iters:
        guard += 1
        ear_clipped = False
        m = len(remaining)
        for i in range(m):
            ia = remaining[(i - 1) % m]
            ib = remaining[i]
            ic = remaining[(i + 1) % m]
            a, b, c = pts[ia], pts[ib], pts[ic]
            if _cross_2d(a, b, c) <= 1e-10:
                continue
            if any(
                j not in (ia, ib, ic) and _point_in_triangle_2d(pts[j], a, b, c)
                for j in remaining
            ):
                continue
            triangles.append((ia, ib, ic))
            remaining.pop(i)
            ear_clipped = True
            break

        if not ear_clipped:
            # Remove nearly collinear vertices or fall back to fan from vertex 0
            break

    if len(remaining) == 3:
        triangles.append((remaining[0], remaining[1], remaining[2]))
    elif len(remaining) > 3:
        v0 = remaining[0]
        for k in range(1, len(remaining) - 1):
            triangles.append((v0, remaining[k], remaining[k + 1]))

    return triangles


def extrude_footprint_mesh(footprint_xy: list[float], base_z: float, height: float) -> dict[str, dict[str, Any]]:
    """Extrude a 2D footprint polygon into indexed Y-up glTF wall & roof submeshes.

    Coordinate mapping: ``glTF (x, y, z) = (game_x, z_up, -game_y)``.
    UVs are scaled in world-space metres at ``1 / 4.0`` so 4m x 4m PBR trim sheets tile cleanly.
    """
    if height <= 0.0:
        raise ValueError(f"Building height must be > 0, got {height}")

    pts = _parse_footprint_xy(footprint_xy)
    area2 = _signed_area_2d(pts)
    if abs(area2) < 1e-8:
        raise ValueError("Degenerate footprint polygon with near-zero area")
    if area2 < 0.0:
        pts.reverse()

    top_z = float(base_z) + float(height)
    base_zf = float(base_z)

    # --- Wall primitive (sharp per-face vertices for clean normals & continuous perimeter U) ---
    wall_positions: list[list[float]] = []
    wall_normals: list[list[float]] = []
    wall_uvs: list[list[float]] = []
    wall_indices: list[int] = []

    perimeter_m = 0.0
    v_bottom = float(height) / UV_TILE_METRES
    v_top = 0.0

    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        dx = x1 - x0
        dy = y1 - y0
        edge_len = math.hypot(dx, dy)
        if edge_len < 1e-9:
            continue

        # Outward normal for CCW polygon in game XY is (dy, -dx).
        # Converting (nx_game, ny_game, 0) -> glTF (nx_game, 0, -ny_game) yields (dy, 0, dx).
        nx = dy / edge_len
        nz = dx / edge_len
        normal = [float(nx), 0.0, float(nz)]

        u0 = perimeter_m / UV_TILE_METRES
        perimeter_m += edge_len
        u1 = perimeter_m / UV_TILE_METRES

        base_idx = len(wall_positions)
        wall_positions.extend([
            _to_gltf_coords(x0, y0, base_zf),
            _to_gltf_coords(x1, y1, base_zf),
            _to_gltf_coords(x1, y1, top_z),
            _to_gltf_coords(x0, y0, top_z),
        ])
        wall_normals.extend([normal, normal, normal, normal])
        wall_uvs.extend([
            [float(u0), float(v_bottom)],
            [float(u1), float(v_bottom)],
            [float(u1), float(v_top)],
            [float(u0), float(v_top)],
        ])
        wall_indices.extend([
            base_idx, base_idx + 1, base_idx + 2,
            base_idx, base_idx + 2, base_idx + 3,
        ])

    # --- Roof primitive (CCW in game XY -> +Y normal [0, 1, 0] in glTF) ---
    min_x = min(p[0] for p in pts)
    min_y = min(p[1] for p in pts)

    roof_positions = [_to_gltf_coords(x, y, top_z) for x, y in pts]
    roof_normals = [[0.0, 1.0, 0.0] for _ in pts]
    roof_uvs = [
        [float((x - min_x) / UV_TILE_METRES), float((y - min_y) / UV_TILE_METRES)]
        for x, y in pts
    ]
    roof_tris = _triangulate_ccw_polygon(pts)
    roof_indices: list[int] = []
    for ia, ib, ic in roof_tris:
        roof_indices.extend([ia, ib, ic])

    return {
        "wall_surface": {
            "positions": wall_positions,
            "normals": wall_normals,
            "uvs": wall_uvs,
            "indices": wall_indices,
        },
        "roof_surface": {
            "positions": roof_positions,
            "normals": roof_normals,
            "uvs": roof_uvs,
            "indices": roof_indices,
        },
    }


def _citygml_roof_submesh(building: dict[str, Any]) -> dict[str, Any] | None:
    """Turn a compact source-derived CityGML roof recipe into a glTF submesh.

    The GIS exporter stores only roof rings as metre offsets around the matching
    public building BIN.  Anchoring those offsets on the target footprint keeps
    the roof/setback form correct when a contiguous district is moved to a safe
    game-world anchor; no raw CityGML file or copyrighted facade texture is
    bundled in the target.
    """
    massing = building.get("citygml_massing")
    if not isinstance(massing, dict):
        return None
    raw_faces = massing.get("roof_faces")
    if not isinstance(raw_faces, list):
        return None
    try:
        footprint = _parse_footprint_xy(building["footprint_xy"])
    except (KeyError, TypeError, ValueError):
        return None
    anchor_x = sum(p[0] for p in footprint) / len(footprint)
    anchor_y = sum(p[1] for p in footprint) / len(footprint)
    base_z = float(building.get("base_z", 0.0))
    positions: list[list[float]] = []
    normals: list[list[float]] = []
    uvs: list[list[float]] = []
    indices: list[int] = []

    for raw_face in raw_faces:
        if not isinstance(raw_face, list):
            continue
        points: list[tuple[float, float, float]] = []
        for p in raw_face:
            if not isinstance(p, (list, tuple)) or len(p) < 3:
                continue
            try:
                point = (anchor_x + float(p[0]), anchor_y + float(p[1]), base_z + float(p[2]))
            except (TypeError, ValueError):
                continue
            if not all(math.isfinite(v) for v in point):
                continue
            if not points or math.dist(point, points[-1]) > 1e-5:
                points.append(point)
        if len(points) > 1 and math.dist(points[0], points[-1]) <= 1e-5:
            points.pop()
        if len(points) < 3:
            continue
        xy = [(p[0], p[1]) for p in points]
        if abs(_signed_area_2d(xy)) < 0.05:
            continue
        # CityGML rings are not consistently wound for an upward normal.
        if _signed_area_2d(xy) < 0.0:
            points.reverse()
            xy.reverse()
        tris = _triangulate_ccw_polygon(xy)
        if not tris:
            continue
        # Use an upward-facing normal from the first non-collinear triangle.
        nx = ny = 0.0
        nz = 1.0
        for ia, ib, ic in tris:
            a, b, c = points[ia], points[ib], points[ic]
            ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
            vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
            nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
            length = math.sqrt(nx * nx + ny * ny + nz * nz)
            if length > 1e-7:
                nx, ny, nz = nx / length, ny / length, nz / length
                if nz < 0.0:
                    nx, ny, nz = -nx, -ny, -nz
                break
        offset = len(positions)
        min_x, min_y = min(p[0] for p in points), min(p[1] for p in points)
        positions.extend(_to_gltf_coords(x, y, z) for x, y, z in points)
        # game (x,y,z) -> glTF (x,z,-y)
        normals.extend([[nx, nz, -ny] for _ in points])
        uvs.extend([[(x - min_x) / UV_TILE_METRES, (y - min_y) / UV_TILE_METRES] for x, y, _z in points])
        for ia, ib, ic in tris:
            indices.extend([offset + ia, offset + ib, offset + ic])

    if not indices:
        return None
    return {"positions": positions, "normals": normals, "uvs": uvs, "indices": indices}


def _resolve_wall_material(btype: Any) -> str:
    if btype is None:
        return "WallSurface_Brick"
    key = str(btype).strip().lower()
    if key in MATERIAL_DEFINITIONS and key.startswith("wallsurface_"):
        return key
    for mat_name in MATERIAL_ORDER:
        if mat_name.lower() == key and mat_name.startswith("WallSurface_"):
            return mat_name
    return _WALL_TYPE_ALIASES.get(key, "WallSurface_Brick")


def _extract_ground_quad_polygon(ground_quad: Any) -> tuple[list[float], float]:
    """Normalize optional ground_quad into (flat_footprint_xy, z_up)."""
    if isinstance(ground_quad, dict):
        z_up = float(ground_quad.get("z", ground_quad.get("base_z", 0.0)))
        if "footprint_xy" in ground_quad:
            fp = ground_quad["footprint_xy"]
            if isinstance(fp[0], (list, tuple)):
                flat = [float(c) for p in fp for c in p[:2]]
            else:
                flat = [float(c) for c in fp]
            return flat, z_up
        if all(k in ground_quad for k in ("min_x", "min_y", "max_x", "max_y")):
            x0 = float(ground_quad["min_x"])
            y0 = float(ground_quad["min_y"])
            x1 = float(ground_quad["max_x"])
            y1 = float(ground_quad["max_y"])
            return [x0, y0, x1, y0, x1, y1, x0, y1], z_up
        raise ValueError("ground_quad dict must contain 'footprint_xy' or min_x/min_y/max_x/max_y")

    if isinstance(ground_quad, (list, tuple)):
        if ground_quad and isinstance(ground_quad[0], (list, tuple)):
            return [float(c) for p in ground_quad for c in p[:2]], 0.0
        return [float(c) for c in ground_quad], 0.0

    raise ValueError(f"Unsupported ground_quad format: {type(ground_quad).__name__}")


def _build_ground_grid_submesh(ground_quad: dict[str, Any]) -> dict[str, Any]:
    """Terrain-following ground: a quad split into ``n x n`` cells with a height per grid point.

    ``footprint_xy`` holds the 4 corners c0..c3 (c0->c1 is the grid's first axis, c0->c3 the second);
    ``grid = {"n": n, "z": [(n + 1) ** 2 heights, row-major along c0->c1]}``. Optional ``uv_origin`` is
    the world offset of the local frame, so texture coordinates continue across neighbouring blocks.
    Neighbouring blocks that sample one height function on the same lattice share their edge vertices
    exactly, so the ground is continuous (no steps, no cracks).
    """
    pts = _parse_footprint_xy(ground_quad["footprint_xy"])
    if len(pts) != 4:
        raise ValueError("ground grid needs exactly 4 footprint corners")
    grid = ground_quad["grid"]
    n = int(grid["n"])
    zs = [float(z) for z in grid["z"]]
    if n < 1 or len(zs) != (n + 1) ** 2:
        raise ValueError(f"ground grid n={n} needs {(n + 1) ** 2} heights, got {len(zs)}")
    (x0, y0), (x1, y1), _, (x3, y3) = pts
    ex, ey = (x1 - x0, y1 - y0), (x3 - x0, y3 - y0)
    cross = ex[0] * ey[1] - ex[1] * ey[0]
    if abs(cross) < 1e-8:
        raise ValueError("Degenerate ground grid with near-zero area")
    ox, oy = (float(c) for c in ground_quad.get("uv_origin", (0.0, 0.0)))

    cutout_slots = ground_quad.get("slot_cutouts") or []
    origin_z = float(ground_quad.get("origin_z", 0.0))

    def _pt_in_ring(px: float, py: float, ring: list[Any]) -> bool:
        inside = False
        m = len(ring)
        if m < 3:
            return False
        j = m - 1
        for i in range(m):
            xi, yi = float(ring[i][0]), float(ring[i][1])
            xj, yj = float(ring[j][0]), float(ring[j][1])
            if ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-12) + xi):
                inside = not inside
            j = i
        return inside

    def _dist_ring(px: float, py: float, ring: list[Any]) -> float:
        best = math.inf
        m = len(ring)
        for i in range(m):
            ax, ay = float(ring[i][0]), float(ring[i][1])
            bx, by = float(ring[(i + 1) % m][0]), float(ring[(i + 1) % m][1])
            dx, dy = bx - ax, by - ay
            seg2 = dx * dx + dy * dy
            t = 0.0 if seg2 <= 1e-12 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg2))
            d = math.hypot(px - (ax + t * dx), py - (ay + t * dy))
            if d < best:
                best = d
        return best

    game_pts: list[tuple[float, float, float]] = []
    for b in range(n + 1):
        for a in range(n + 1):
            s, t = a / n, b / n
            gx = x0 + s * ex[0] + t * ey[0]
            gy = y0 + s * ex[1] + t * ey[1]
            gz = zs[b * (n + 1) + a]
            if cutout_slots:
                wx, wy = gx + ox, gy + oy
                for slot in cutout_slots:
                    ring = slot.get("footprint_polygon_world") or []
                    if ring and (_pt_in_ring(wx, wy, ring) or _dist_ring(wx, wy, ring) <= 2.5):
                        gz = float(slot["pad_z"]) - origin_z
                        break
            game_pts.append((gx, gy, gz))

    cell_keep_mask = grid.get("cell_keep_mask")
    tris: list[tuple[int, int, int]] = []
    cell_emitted: list[bool] = []
    for b in range(n):
        for a in range(n):
            cell_idx = b * n + a
            if cell_keep_mask is not None and cell_idx < len(cell_keep_mask) and not cell_keep_mask[cell_idx]:
                cell_emitted.append(False)
                continue
            i0 = b * (n + 1) + a
            i1, i3 = i0 + 1, i0 + n + 1
            i2 = i3 + 1
            if cutout_slots:
                cx = (game_pts[i0][0] + game_pts[i2][0]) * 0.5 + ox
                cy = (game_pts[i0][1] + game_pts[i2][1]) * 0.5 + oy
                if any(_pt_in_ring(cx, cy, slot.get("footprint_polygon_world") or []) for slot in cutout_slots):
                    cell_emitted.append(False)
                    continue
            cell_emitted.append(True)
            for tri in ((i0, i1, i2), (i0, i2, i3)):
                tris.append(tri if cross > 0 else (tri[0], tri[2], tri[1]))  # CCW seen from above

    acc = [[0.0, 0.0, 0.0] for _ in game_pts]
    for ia, ib, ic in tris:
        pa, pb, pc = game_pts[ia], game_pts[ib], game_pts[ic]
        ux, uy, uz = pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2]
        vx, vy, vz = pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2]
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        for i in (ia, ib, ic):
            acc[i][0] += nx
            acc[i][1] += ny
            acc[i][2] += nz
    normals = []
    for nx, ny, nz in acc:
        length = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
        normals.append([nx / length, nz / length, -ny / length])  # game (x, y, z-up) -> glTF (x, z, -y)

    return {
        "positions": [_to_gltf_coords(x, y, z) for x, y, z in game_pts],
        "normals": normals,
        "uvs": [[float((x + ox) / UV_TILE_METRES), float((y + oy) / UV_TILE_METRES)] for x, y, _ in game_pts],
        "indices": [i for tri in tris for i in tri],
        "cell_emitted": cell_emitted,
    }


def _build_ground_submesh(ground_quad: Any) -> dict[str, Any]:
    """Return one compatibility mesh containing all ground surface classes.

    The exporter uses ``_build_ground_submeshes`` to preserve material class;
    this public helper remains useful to geometry-only callers and tests.
    """
    merged: dict[str, list[Any]] = {"positions": [], "normals": [], "uvs": [], "indices": []}
    for mesh in _build_ground_submeshes(ground_quad).values():
        _append_submesh(merged, mesh)
    return merged


def _build_ground_submeshes(ground_quad: Any) -> dict[str, dict[str, Any]]:
    """Split a ground grid into semantic material meshes without changing its heights."""
    if isinstance(ground_quad, (list, tuple)) and ground_quad and isinstance(ground_quad[0], dict):
        merged: dict[str, dict[str, Any]] = {}
        for patch in ground_quad:
            for material, mesh in _build_ground_submeshes(patch).items():
                bucket = merged.setdefault(material, {"positions": [], "normals": [], "uvs": [], "indices": []})
                _append_submesh(bucket, mesh)
        return merged
    # A QA-only source sampler still needs its grid for terrain-aware overlays
    # (curbs, roads, sidewalks), but must not also draw a fallback base surface
    # beneath those overlays.  This avoids visually contradictory stacked
    # classes such as a sidewalk/road apparently sitting on a lawn.
    if isinstance(ground_quad, dict) and ground_quad.get("render_surface") is False:
        return {}
    if isinstance(ground_quad, dict) and ground_quad.get("grid") is not None:
        mesh = _build_ground_grid_submesh(ground_quad)
        grid = ground_quad["grid"]
        n = int(grid["n"])
        surface = grid.get("surface")
        if surface is None:
            return {"Ground_Asphalt": mesh}
        if len(surface) != n * n:
            raise ValueError(f"ground grid n={n} needs {n * n} surface classes, got {len(surface)}")
        split: dict[str, dict[str, Any]] = {}
        surface_materials = {
            "water": "WaterSurface",
            "grass": "Ground_Grass",
            "concrete": "Ground_Concrete",
            "parking": "Ground_Parking",
            "asphalt": "Ground_Asphalt",
            # Older serialized specs called all dry ground ``land``.
            "land": "Ground_Asphalt",
        }
        cell_emitted = mesh.get("cell_emitted")
        tri_cursor = 0
        for cell, kind in enumerate(surface):
            if cell_emitted is not None and not cell_emitted[cell]:
                continue
            material = surface_materials.get(str(kind).lower(), "Ground_Asphalt")
            bucket = split.setdefault(material, {
                "positions": mesh["positions"], "normals": mesh["normals"], "uvs": mesh["uvs"], "indices": [],
            })
            bucket["indices"].extend(mesh["indices"][tri_cursor:tri_cursor + 6])
            tri_cursor += 6
        return {material: mesh for material, mesh in split.items() if mesh["indices"]}
    flat_xy, z_up = _extract_ground_quad_polygon(ground_quad)
    pts = _parse_footprint_xy(flat_xy)
    area2 = _signed_area_2d(pts)
    if abs(area2) < 1e-8:
        raise ValueError("Degenerate ground_quad polygon with near-zero area")
    if area2 < 0.0:
        pts.reverse()

    min_x = min(p[0] for p in pts)
    min_y = min(p[1] for p in pts)
    positions = [_to_gltf_coords(x, y, z_up) for x, y in pts]
    normals = [[0.0, 1.0, 0.0] for _ in pts]
    uvs = [
        [float((x - min_x) / UV_TILE_METRES), float((y - min_y) / UV_TILE_METRES)]
        for x, y in pts
    ]
    indices: list[int] = []
    for ia, ib, ic in _triangulate_ccw_polygon(pts):
        indices.extend([ia, ib, ic])

    return {"Ground_Asphalt": {
        "positions": positions,
        "normals": normals,
        "uvs": uvs,
        "indices": indices,
    }}


def _ground_has_landscape_surface(ground_quad: Any) -> bool:
    if isinstance(ground_quad, (list, tuple)):
        return any(_ground_has_landscape_surface(patch) for patch in ground_quad)
    if not isinstance(ground_quad, dict):
        return False
    grid = ground_quad.get("grid")
    return isinstance(grid, dict) and any(str(s).lower() in {"water", "grass", "concrete", "parking"}
                                         for s in grid.get("surface", []))


def _append_submesh(bucket: dict[str, list[Any]], submesh: dict[str, Any]) -> None:
    offset = len(bucket["positions"])
    new_pos = submesh["positions"]
    bucket["positions"].extend(new_pos)
    bucket["normals"].extend(submesh["normals"])
    bucket["uvs"].extend(submesh["uvs"])
    bucket["indices"].extend(idx + offset for idx in submesh["indices"])
    sub_colors = submesh.get("colors")
    if sub_colors is not None or "colors" in bucket:
        bucket_cols = bucket.setdefault("colors", [[1.0, 1.0, 1.0, 1.0]] * offset)
        if len(bucket_cols) < offset:
            bucket_cols.extend([[1.0, 1.0, 1.0, 1.0]] * (offset - len(bucket_cols)))
        if sub_colors is not None and len(sub_colors) == len(new_pos):
            bucket_cols.extend(sub_colors)
        else:
            bucket_cols.extend([[1.0, 1.0, 1.0, 1.0]] * len(new_pos))


def _quantize_f32(val: float) -> float:
    return struct.unpack("<f", struct.pack("<f", float(val)))[0]


def _pack_vec_array(rows: list[list[float]], width: int) -> tuple[bytes, list[float], list[float]]:
    """Pack float32 vectors and compute exact min/max from quantized float32 values."""
    fmt = "<" + ("f" * width)
    buf = bytearray()
    mins = [math.inf] * width
    maxs = [-math.inf] * width
    for row in rows:
        q = [_quantize_f32(row[k]) for k in range(width)]
        for k in range(width):
            if q[k] < mins[k]:
                mins[k] = q[k]
            if q[k] > maxs[k]:
                maxs[k] = q[k]
        buf.extend(struct.pack(fmt, *q))
    return bytes(buf), mins, maxs


def _pack_indices(indices: list[int], vertex_count: int) -> tuple[bytes, int, list[int], list[int]]:
    """Pack triangle indices using uint16 when safe (<= 65534) else uint32."""
    if vertex_count <= 65_534:
        comp_type = COMPONENT_UNSIGNED_SHORT
        buf = struct.pack(f"<{len(indices)}H", *indices)
    else:
        comp_type = COMPONENT_UNSIGNED_INT
        buf = struct.pack(f"<{len(indices)}I", *indices)
    return buf, comp_type, [int(min(indices))], [int(max(indices))]


def _append_aligned_chunk(bin_buf: bytearray, payload: bytes) -> tuple[int, int]:
    """Append payload to bin_buf at a 4-byte aligned offset and pad tail to 4 bytes."""
    while len(bin_buf) % 4 != 0:
        bin_buf.append(0)
    offset = len(bin_buf)
    bin_buf.extend(payload)
    while len(bin_buf) % 4 != 0:
        bin_buf.append(0)
    return offset, len(payload)


def _heading_to_y_quat(heading_deg: float) -> list[float]:
    """Convert heading degrees around +Y up-axis into glTF quaternion [x, y, z, w]."""
    half = math.radians(float(heading_deg)) * 0.5
    return [0.0, round(math.sin(half), 7), 0.0, round(math.cos(half), 7)]


def _validate_prop_socket_clean_ip(socket_name: str) -> None:
    low = socket_name.strip().lower()
    if any(low.startswith(prefix) for prefix in _FORBIDDEN_PROP_PREFIXES):
        raise ValueError(
            f"Clean-IP violation: GTA V vanilla prop name {socket_name!r} is forbidden in Layer 2 master_ir"
        )


def export_block_glb(
    block_spec: dict[str, Any],
    out_glb_path: Path,
    out_meta_path: Path | None = None,
    *,
    max_tris: int = DEFAULT_MAX_TRIS,
) -> dict[str, Any]:
    """Compile a city-agnostic block_spec into a glTF 2.0 (.glb) and semantic JSON.

    Args:
        block_spec: Dict containing ``block_id``, ``district_id``, ``buildings``,
            and optional ``ground_quad`` and ``prop_sockets``.
        out_glb_path: Destination ``.glb`` file path.
        out_meta_path: Optional destination semantic metadata ``.json`` path.
        max_tris: Streaming triangle budget cap per block (default 20,000 HD tris).

    Returns:
        Summary and semantic metadata dictionary for the exported block.
    """
    out_glb_path = Path(out_glb_path)
    out_meta = Path(out_meta_path) if out_meta_path is not None else None

    block_id = str(block_spec.get("block_id") or "block_unnamed")
    district_id = str(block_spec.get("district_id") or "district_unnamed")
    budget_limit = int(block_spec.get("max_tris", max_tris))

    use_extended = bool(
        block_spec.get("arch_details")
        or block_spec.get("real_features")
        or block_spec.get("extra_submeshes")
        or block_spec.get("road_splines")
        or block_spec.get("unified_streets")
        or block_spec.get("road_markings")
        or block_spec.get("parametric_bridges")
        or block_spec.get("bake_vertex_ao")
        or _ground_has_landscape_surface(block_spec.get("ground_quad"))
    )
    extra_special_mats: tuple[str, ...] = ()
    if block_spec.get("bake_vertex_ao") or block_spec.get("emit_night_windows"):
        extra_special_mats += ("WallSurface_WindowEmissive",)
    if block_spec.get("road_markings") or block_spec.get("unified_streets"):
        extra_special_mats += ("Road_Markings",)
    if block_spec.get("parametric_bridges") or block_spec.get("arch_details"):
        extra_special_mats += ("WallSurface_Concrete_Plain",)
    if block_spec.get("extra_submeshes"):
        referenced = {str(sm.get("material", "")) for sm in block_spec["extra_submeshes"] if isinstance(sm, dict)}
        extra_special_mats += tuple(m for m in INTERIOR_MATERIAL_ORDER if m in referenced and m not in extra_special_mats)
    active_materials = (
        MATERIAL_ORDER + LANDSCAPE_MATERIAL_ORDER + extra_special_mats
        if use_extended
        else MATERIAL_ORDER
    )

    buckets: dict[str, dict[str, list[Any]]] = {
        mat: {"positions": [], "normals": [], "uvs": [], "indices": []}
        for mat in active_materials
    }

    has_ground_quad = block_spec.get("ground_quad") is not None
    if has_ground_quad:
        for material, ground_mesh in _build_ground_submeshes(block_spec["ground_quad"]).items():
            _append_submesh(buckets[material], ground_mesh)

    bake_ao = bool(block_spec.get("bake_vertex_ao"))
    if bake_ao:
        from .nyc_architecture import (
            bake_rage_vertex_colors,
            build_building_part_setbacks,
            build_sloped_gable_roof_submesh,
            resolve_building_material_variety,
        )

    buildings = block_spec.get("buildings", [])
    building_materials_used: set[str] = set()
    roof_variants_used: set[str] = set()
    for bld in buildings:
        height = float(bld["height"])
        base_z = float(bld.get("base_z", 0.0))
        wall_mat = _resolve_wall_material(bld.get("btype"))
        roof_mat = "RoofSurface_Tar"
        roof_style = "flat"
        wall_rgb = None
        roof_rgb = None
        if bake_ao:
            variety = resolve_building_material_variety(bld)
            wall_mat = variety["wall_material"] if variety["wall_material"] in buckets else wall_mat
            roof_mat = variety["roof_material"] if variety["roof_material"] in buckets else "RoofSurface_Tar"
            roof_style = variety.get("roof_style", "flat")
            wall_rgb = variety["wall_rgb"]
            roof_rgb = variety["roof_rgb"]
            building_materials_used.add(variety["wall_variant"])
            roof_variants_used.add(variety["roof_variant"])
        if not bld.get("skip_shell"):
            if bld.get("building_parts") and bake_ao:
                build_building_part_setbacks(
                    buckets,
                    bld,
                    wall_mat=wall_mat,
                    roof_mat=roof_mat,
                    wall_rgb=wall_rgb,
                    roof_rgb=roof_rgb,
                    bake_ao=bake_ao,
                )
            else:
                extruded = extrude_footprint_mesh(bld["footprint_xy"], base_z=base_z, height=height)
                wall_sub = extruded["wall_surface"]
                if bake_ao and roof_style == "sloped_gable":
                    pts_ccw = _parse_footprint_xy(bld["footprint_xy"])
                    if _signed_area_2d(pts_ccw) < 0.0:
                        pts_ccw.reverse()
                    roof_sub = build_sloped_gable_roof_submesh(pts_ccw, base_z + height, roof_rgb=roof_rgb)
                else:
                    roof_sub = _citygml_roof_submesh(bld) or extruded["roof_surface"]
                if bake_ao:
                    wall_sub["colors"] = bake_rage_vertex_colors(
                        wall_sub["positions"], wall_sub["normals"],
                        base_z=base_z, top_z=base_z + height, rgb_tint=wall_rgb,
                    )
                    if "colors" not in roof_sub:
                        roof_sub["colors"] = bake_rage_vertex_colors(
                            roof_sub["positions"], roof_sub["normals"],
                            base_z=base_z, top_z=base_z + height, rgb_tint=roof_rgb,
                        )
                _append_submesh(buckets[wall_mat], wall_sub)
                _append_submesh(buckets[roof_mat], roof_sub)

    unified = block_spec.get("unified_streets")
    if isinstance(unified, dict):
        if unified.get("asphalt") and unified["asphalt"].get("indices"):
            _append_submesh(buckets["Ground_Asphalt"], unified["asphalt"])
        if unified.get("sidewalk_islands") and unified["sidewalk_islands"].get("indices"):
            target_sw = "Ground_Concrete" if "Ground_Concrete" in buckets else "WallSurface_Concrete"
            _append_submesh(buckets[target_sw], unified["sidewalk_islands"])

    markings = block_spec.get("road_markings")
    if isinstance(markings, dict):
        mark_sub = markings.get("markings_submesh", markings)
        if mark_sub.get("indices"):
            target_mk = "Road_Markings" if "Road_Markings" in buckets else "Ground_Concrete"
            _append_submesh(buckets[target_mk], mark_sub)

    for road_spline in block_spec.get("road_splines", []) or []:
        if road_spline.get("asphalt") and road_spline["asphalt"].get("indices"):
            _append_submesh(buckets["Ground_Asphalt"], road_spline["asphalt"])
        if road_spline.get("curb_sidewalk") and road_spline["curb_sidewalk"].get("indices"):
            target_sw = "Ground_Concrete" if "Ground_Concrete" in buckets else "WallSurface_Concrete"
            _append_submesh(buckets[target_sw], road_spline["curb_sidewalk"])

    for bridge_3d in block_spec.get("parametric_bridges", []) or []:
        if bridge_3d.get("deck") and bridge_3d["deck"].get("indices"):
            _append_submesh(buckets["Ground_Asphalt"], bridge_3d["deck"])
        conc_plain = "WallSurface_Concrete_Plain" if "WallSurface_Concrete_Plain" in buckets else "WallSurface_Concrete"
        if bridge_3d.get("rails") and bridge_3d["rails"].get("indices"):
            _append_submesh(buckets[conc_plain], bridge_3d["rails"])
        if bridge_3d.get("abutments") and bridge_3d["abutments"].get("indices"):
            _append_submesh(buckets[conc_plain], bridge_3d["abutments"])
        if bridge_3d.get("structure") and bridge_3d["structure"].get("indices"):
            target_st = "Fence_Metal" if "Fence_Metal" in buckets else conc_plain
            _append_submesh(buckets[target_st], bridge_3d["structure"])

    if block_spec.get("real_features") or block_spec.get("arch_details"):
        from .nyc_architecture import emit_real_nyc_block_details

        emit_real_nyc_block_details(
            buckets,
            buildings,
            ground_quad=block_spec.get("ground_quad"),
            real_features=block_spec.get("real_features"),
            arch_details=bool(block_spec.get("arch_details")),
            max_tris=budget_limit,
        )

    for extra_sub in block_spec.get("extra_submeshes", []) or []:
        target_mat = str(extra_sub.get("material", "WallSurface_Concrete"))
        if target_mat not in buckets:
            target_mat = "WallSurface_Concrete"
        _append_submesh(buckets[target_mat], extra_sub)

    # Validate prop sockets Clean-IP
    normalized_sockets: list[dict[str, Any]] = []
    for sock in block_spec.get("prop_sockets", []):
        sock_name = str(sock["socket"])
        _validate_prop_socket_clean_ip(sock_name)
        normalized_sockets.append({
            "socket": sock_name,
            "x": float(sock["x"]),
            "y": float(sock["y"]),
            "z": float(sock.get("z", 0.0)),
            "heading_deg": float(sock.get("heading_deg", 0.0)),
        })

    # Compute triangle & vertex totals and enforce budget before writing
    total_tris = sum(len(b["indices"]) // 3 for b in buckets.values())
    total_vertices = sum(len(b["positions"]) for b in buckets.values())
    if total_tris == 0:
        raise ValueError(f"Block {block_id!r} produced 0 triangles")
    if total_tris > budget_limit:
        raise ValueError(
            f"Block {block_id!r} exceeds triangle budget: {total_tris} > {budget_limit}"
        )

    # Pack binary buffer, bufferViews, accessors, and primitives
    bin_buf = bytearray()
    buffer_views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []
    primitives: list[dict[str, Any]] = []
    primitive_summaries: list[dict[str, Any]] = []

    for mat_idx, mat_name in enumerate(active_materials):
        bucket = buckets[mat_name]
        if not bucket["indices"]:
            continue

        vert_count = len(bucket["positions"])
        idx_count = len(bucket["indices"])

        pos_bytes, pos_min, pos_max = _pack_vec_array(bucket["positions"], 3)
        nrm_bytes, nrm_min, nrm_max = _pack_vec_array(bucket["normals"], 3)
        uv_bytes, uv_min, uv_max = _pack_vec_array(bucket["uvs"], 2)
        idx_bytes, idx_comp, idx_min, idx_max = _pack_indices(bucket["indices"], vert_count)

        pos_off, pos_len = _append_aligned_chunk(bin_buf, pos_bytes)
        pos_bv = len(buffer_views)
        buffer_views.append({
            "buffer": 0,
            "byteOffset": pos_off,
            "byteLength": pos_len,
            "target": TARGET_ARRAY_BUFFER,
        })
        pos_acc = len(accessors)
        accessors.append({
            "bufferView": pos_bv,
            "byteOffset": 0,
            "componentType": COMPONENT_FLOAT,
            "count": vert_count,
            "type": "VEC3",
            "min": pos_min,
            "max": pos_max,
        })

        nrm_off, nrm_len = _append_aligned_chunk(bin_buf, nrm_bytes)
        nrm_bv = len(buffer_views)
        buffer_views.append({
            "buffer": 0,
            "byteOffset": nrm_off,
            "byteLength": nrm_len,
            "target": TARGET_ARRAY_BUFFER,
        })
        nrm_acc = len(accessors)
        accessors.append({
            "bufferView": nrm_bv,
            "byteOffset": 0,
            "componentType": COMPONENT_FLOAT,
            "count": vert_count,
            "type": "VEC3",
            "min": nrm_min,
            "max": nrm_max,
        })

        uv_off, uv_len = _append_aligned_chunk(bin_buf, uv_bytes)
        uv_bv = len(buffer_views)
        buffer_views.append({
            "buffer": 0,
            "byteOffset": uv_off,
            "byteLength": uv_len,
            "target": TARGET_ARRAY_BUFFER,
        })
        uv_acc = len(accessors)
        accessors.append({
            "bufferView": uv_bv,
            "byteOffset": 0,
            "componentType": COMPONENT_FLOAT,
            "count": vert_count,
            "type": "VEC2",
            "min": uv_min,
            "max": uv_max,
        })

        idx_off, idx_len = _append_aligned_chunk(bin_buf, idx_bytes)
        idx_bv = len(buffer_views)
        buffer_views.append({
            "buffer": 0,
            "byteOffset": idx_off,
            "byteLength": idx_len,
            "target": TARGET_ELEMENT_ARRAY_BUFFER,
        })
        idx_acc = len(accessors)
        accessors.append({
            "bufferView": idx_bv,
            "byteOffset": 0,
            "componentType": idx_comp,
            "count": idx_count,
            "type": "SCALAR",
            "min": idx_min,
            "max": idx_max,
        })

        attributes: dict[str, int] = {
            "POSITION": pos_acc,
            "NORMAL": nrm_acc,
            "TEXCOORD_0": uv_acc,
        }
        has_colors = bool(bucket.get("colors"))
        if has_colors:
            raw_cols = list(bucket["colors"])
            if len(raw_cols) < vert_count:
                raw_cols.extend([[1.0, 1.0, 1.0, 1.0]] * (vert_count - len(raw_cols)))
            col_bytes, col_min, col_max = _pack_vec_array(raw_cols[:vert_count], 4)
            col_off, col_len = _append_aligned_chunk(bin_buf, col_bytes)
            col_bv = len(buffer_views)
            buffer_views.append({
                "buffer": 0,
                "byteOffset": col_off,
                "byteLength": col_len,
                "target": TARGET_ARRAY_BUFFER,
            })
            col_acc = len(accessors)
            accessors.append({
                "bufferView": col_bv,
                "byteOffset": 0,
                "componentType": COMPONENT_FLOAT,
                "count": vert_count,
                "type": "VEC4",
                "min": col_min,
                "max": col_max,
            })
            attributes["COLOR_0"] = col_acc

        primitives.append({
            "attributes": attributes,
            "indices": idx_acc,
            "material": mat_idx,
            "mode": 4,  # TRIANGLES
        })
        primitive_summaries.append({
            "material": mat_name,
            "collision_tag": COLLISION_TAGS[mat_name],
            "tris": idx_count // 3,
            "vertices": vert_count,
            "has_vertex_colors": has_colors,
        })

    # Scene nodes: block mesh at node 0 + abstract prop socket empties
    nodes: list[dict[str, Any]] = [
        {"name": block_id, "mesh": 0},
    ]
    for idx, sock in enumerate(normalized_sockets):
        nodes.append({
            "name": f"socket_{idx}_{sock['socket']}",
            "translation": _to_gltf_coords(sock["x"], sock["y"], sock["z"]),
            "rotation": _heading_to_y_quat(sock["heading_deg"]),
            "extras": {
                "socket": sock["socket"],
                "heading_deg": sock["heading_deg"],
            },
        })

    gltf_doc: dict[str, Any] = {
        "asset": {
            "version": "2.0",
            "generator": "nyc-map-master-ir-glb-exporter/1.0",
        },
        "scene": 0,
        "scenes": [
            {
                "name": f"{district_id}_{block_id}",
                "nodes": list(range(len(nodes))),
            }
        ],
        "nodes": nodes,
        "meshes": [
            {
                "name": block_id,
                "primitives": primitives,
            }
        ],
        "materials": [MATERIAL_DEFINITIONS[name] for name in active_materials],
        "buffers": [
            {"byteLength": len(bin_buf)},
        ],
        "bufferViews": buffer_views,
        "accessors": accessors,
    }

    json_bytes = json.dumps(gltf_doc, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    json_pad = (4 - (len(json_bytes) % 4)) % 4
    json_chunk = json_bytes + (b" " * json_pad)

    # bin_buf is already 4-byte padded from _append_aligned_chunk
    bin_chunk = bytes(bin_buf)

    total_glb_length = 12 + 8 + len(json_chunk) + 8 + len(bin_chunk)
    header = struct.pack("<III", GLTF_MAGIC, GLTF_VERSION, total_glb_length)
    json_header = struct.pack("<II", len(json_chunk), CHUNK_JSON)
    bin_header = struct.pack("<II", len(bin_chunk), CHUNK_BIN)

    out_glb_path.parent.mkdir(parents=True, exist_ok=True)
    out_glb_path.write_bytes(header + json_header + json_chunk + bin_header + bin_chunk)

    semantic_meta: dict[str, Any] = {
        "schema_version": 1,
        "layer": "master_ir",
        "engine_agnostic": True,
        "block_id": block_id,
        "district_id": district_id,
        "glb_file": out_glb_path.name,
        "glb_bytes": total_glb_length,
        "stats": {
            "building_count": len(buildings),
            "has_ground_quad": has_ground_quad,
            "total_tris": total_tris,
            "total_vertices": total_vertices,
            "max_tris_budget": budget_limit,
            "within_budget": total_tris <= budget_limit,
        },
        "total_triangles": total_tris,
        "materials": list(active_materials),
        "building_materials_used": sorted(building_materials_used),
        "roof_variants_used": sorted(roof_variants_used),
        "primitives": primitive_summaries,
        "collision_tags": sorted({p["collision_tag"] for p in primitive_summaries}),
        "prop_sockets": normalized_sockets,
    }

    if out_meta is not None:
        out_meta.parent.mkdir(parents=True, exist_ok=True)
        out_meta.write_text(
            json.dumps(semantic_meta, indent=2, ensure_ascii=True) + "\n",
            encoding="utf-8",
        )

    return semantic_meta
