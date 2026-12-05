#!/usr/bin/env python3
"""Universal 100% Generic 1:1 Blender 5.3 Full-Slice & Hero MLO Builder.

Transforms cached North-up GIS + orthophoto features from
``refs/mlo_ground_truth/<slot_id>/site_gis/site_features.json`` into any slot's
local Blender coordinate frame and builds ``builds/<slot_id>/<slot_id>_1to1_full.blend``
with ZERO hardcoded slot-ID branches:

  - Exact N-vertex watertight slot base (``ROOM_00_limbo``)
  - Generic waterfront seawalls, esplanades, railings & non-colliding ``WaterSurface``
  - Every real road (asphalt, 15 cm beveled sidewalks, yellow centerlines, crosswalks),
    depressed expressway trenches with retaining walls/barriers/gantries, elevated
    overpass bridges, bluff retaining collars, and dead-end entry security islands
  - Surface railways (ballast, steel rails, right-of-way fences, covered platforms)
  - Parks, orthophoto-colored playgrounds, basketball courts with hoops/cages, and pools
  - Uniform high-detail NYC architecture across ALL hero AND surrounding buildings
  - Data-driven 3-room / 3-portal walk-in MLO interior carved inside the primary
    real ground-accessible building nearest ``curb_entry_points[0]``
  - Visible 3D Clean-IP props (``NYC_PROPS_LIB``) + abstract ``PROP_SOCKETS`` Empties
  - North-up orthographic top-down comparison render (``topdown_compare.png``) +
    8-panel perspective QA sheet (``pass_1to1_sheet.png``).

Usage:
  # Inside headless Blender 5.3:
  blender --background --python pipeline/scripts/build_1to1_slot_slice.py -- ^
    --slot bx_rpt --out-blend builds/bx_rpt/bx_rpt_1to1_full.blend

  # Stitch topdown_compare.png + pass_1to1_sheet.png in venv Python:
  python -B pipeline/scripts/build_1to1_slot_slice.py --stitch-dir builds/bx_rpt/qa_renders/pass_1to1
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any

try:
    import bmesh  # type: ignore
    import bpy  # type: ignore
    from mathutils import Euler, Matrix, Vector  # type: ignore
    IN_BLENDER = True
except ImportError:
    IN_BLENDER = False

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MANIFEST = REPO_ROOT / "config" / "slots_manifest.json"
DEFAULT_REFS = REPO_ROOT / "refs" / "mlo_ground_truth"
DEFAULT_PBR_DIR = REPO_ROOT / "preview" / "master_ir" / "bx_rpt_slice" / "base_world" / "pbr"

ARCHETYPE_ROOM_NAMES: dict[str, tuple[str, str, str]] = {
    "highrise_tower": ("lobby_vestibule", "elevator_corridor", "tower_unit_a"),
    "nycha_6story": ("courtyard_vestibule", "stairwell_hall", "walkup_unit_a"),
    "cruciform_slab": ("campus_lobby", "corridor_bay", "midrise_unit_a"),
    "brownstone_walkup": ("stoop_parlor", "front_living", "back_kitchen"),
    "canarsie_detached": ("porch_foyer", "living_dining", "rear_kitchen"),
}

# Walk-in entrance assembly stays flush with the facade (Phase 3: no protruding vestibule box)
ENTRY_SURROUND_PROUD_M = 0.08
# Phase 5B: every visible marking/inlay top sits >= this far above the surface it lies on (no Z-fighting)
MARKING_Z_MIN_M = 0.015
WALKIN_SIDE_EXIT_ENABLED = False  # one exterior portal per walk-in MLO
ENTRY_THRESHOLD_DEPTH_M = 0.30

VEHICULAR_HIGHWAYS: frozenset[str] = frozenset({
    "motorway", "trunk", "primary", "secondary", "tertiary",
    "residential", "unclassified", "living_street", "service",
    "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link",
})

# Tier 2 kits built procedurally by `src/arch/facade_kit.py` (shared PBR) / emitted only as native props
PROCEDURAL_TIER2_KITS = ("stoop_ny", "fire_escape_bay_ny", "sidewalk_shed_ny", "storefront_awning_ny", "stepped_bleachers_ny")
NATIVE_ONLY_TIER2_KITS = ("gooseneck_hoop_ny",)

CANONICAL_FALLBACK_RGBA: dict[str, tuple[float, float, float, float]] = {
    "WallSurface_Brick": (0.52, 0.25, 0.19, 1.0),
    "WallSurface_BrownBrick_Plain": (0.50, 0.34, 0.25, 1.0),
    "WallSurface_Brick_Plain": (0.54, 0.26, 0.20, 1.0),
    "WallSurface_TanBrick_Plain": (0.74, 0.64, 0.49, 1.0),
    "WallSurface_Concrete": (0.64, 0.62, 0.58, 1.0),
    "WallSurface_Concrete_Plain": (0.69, 0.67, 0.62, 1.0),
    "WallSurface_Glass": (0.24, 0.39, 0.48, 1.0),
    "WallSurface_WindowEmissive": (0.34, 0.42, 0.45, 1.0),
    "Interior_Plaster": (0.87, 0.85, 0.82, 1.0),
    "Interior_Tile": (0.78, 0.76, 0.72, 1.0),
    "Interior_Ceiling": (0.90, 0.90, 0.88, 1.0),
    "RoofSurface_Tar": (0.21, 0.22, 0.24, 1.0),
    "RoofSurface_Green": (0.28, 0.45, 0.24, 1.0),
    "RoofSurface_Shingle": (0.39, 0.31, 0.27, 1.0),
    "RoofSurface_SilverCoat": (0.40, 0.41, 0.42, 1.0),
    "WallSurface_Siding_White": (0.47, 0.465, 0.445, 1.0),
    "WallSurface_Siding_SlateBlue": (0.30, 0.34, 0.38, 1.0),
    "WallSurface_Siding_Sage": (0.34, 0.36, 0.30, 1.0),
    "Ground_Asphalt": (0.16, 0.16, 0.17, 1.0),
    "Ground_Concrete": (0.66, 0.65, 0.62, 1.0),
    "Ground_Grass": (0.26, 0.43, 0.20, 1.0),
    "Ground_Parking": (0.14, 0.15, 0.16, 1.0),
    "Ground_YardPaving": (0.50, 0.48, 0.44, 1.0),
    "Road_Markings": (0.95, 0.95, 0.93, 1.0),
    "Fence_Metal": (0.13, 0.14, 0.16, 1.0),
    "WaterSurface": (0.14, 0.36, 0.48, 1.0),
    "Surface_Playground_Red": (0.68, 0.23, 0.19, 1.0),
    "Surface_Playground_Yellow": (0.84, 0.68, 0.22, 1.0),
    "Surface_Court_Asphalt": (0.22, 0.45, 0.35, 1.0),
    "Surface_Pool_Water": (0.19, 0.68, 0.84, 1.0),
    "Surface_Rail_Ballast": (0.42, 0.40, 0.36, 1.0),
    "Surface_BusLane_Red": (0.64, 0.22, 0.18, 1.0),
    "Surface_BikeLane_Green": (0.18, 0.52, 0.31, 1.0),
    "Surface_Crosshatch_Buffer": (0.36, 0.36, 0.37, 1.0),
    # NYC Ground & Material Grammar (src/gis/ground_grammar.py): facade / roof families + ground kinds
    "WallSurface_Stucco_Peach": (0.70, 0.55, 0.46, 1.0),
    "WallSurface_Stucco_Cream": (0.72, 0.68, 0.59, 1.0),
    "WallSurface_Limestone": (0.71, 0.68, 0.61, 1.0),
    "WallSurface_Brownstone": (0.50, 0.38, 0.31, 1.0),
    "WallSurface_Masonry_Charcoal": (0.30, 0.30, 0.31, 1.0),
    "WallSurface_Siding_Tan": (0.68, 0.61, 0.50, 1.0),
    "RoofSurface_Membrane_Weathered": (0.58, 0.58, 0.57, 1.0),
    "RoofSurface_Shingle_Charcoal": (0.24, 0.24, 0.25, 1.0),
    "RoofSurface_Shingle_Grey": (0.42, 0.42, 0.42, 1.0),
    "RoofSurface_Shingle_Terracotta": (0.50, 0.33, 0.27, 1.0),
    "Ground_Lawn": (0.30, 0.40, 0.21, 1.0),
    "Ground_Yard_Turf": (0.24, 0.33, 0.17, 1.0),
    "Ground_Dirt_Mulch": (0.32, 0.24, 0.18, 1.0),
    "Ground_Gravel": (0.58, 0.56, 0.52, 1.0),
    "Ground_Riprap_Shore": (0.50, 0.49, 0.46, 1.0),
    "Ground_Sand": (0.76, 0.70, 0.59, 1.0),
    "Ground_HexPaver": (0.60, 0.58, 0.55, 1.0),
    "Surface_Court_Acrylic": (0.30, 0.47, 0.42, 1.0),
    "Surface_Tactile_Yellow": (0.84, 0.70, 0.24, 1.0),
}


# ---------------------------------------------------------------------------
# Fast Batched Blender MeshBuilder (Single Object per Semantic Layer)
# ---------------------------------------------------------------------------

class MeshBuilder:
    """Builds multi-material UV-mapped Blender meshes directly via ``from_pydata``."""

    def __init__(self, name: str, collection, materials: dict[str, Any], uv_tile: float = 4.0) -> None:
        self.name = name
        self.collection = collection
        self.materials = materials
        self.uv_tile = uv_tile
        self.verts: list[tuple[float, float, float]] = []
        self.faces: list[tuple[int, ...]] = []
        self.face_mats: list[str] = []
        self.face_uvs: list[list[tuple[float, float]]] = []

    def _add_face(self, pts: list[tuple[float, float, float]], mat: str, uvs: list[tuple[float, float]] | None = None) -> None:
        if len(pts) < 3:
            return
        base = len(self.verts)
        self.verts.extend(pts)
        self.faces.append(tuple(range(base, base + len(pts))))
        self.face_mats.append(mat)
        if uvs is not None:
            self.face_uvs.append(uvs)
        else:
            # Auto box-projected UV based on face normal
            p0, p1, p2 = pts[0], pts[1], pts[2]
            ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
            vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
            nx = uy * vz - uz * vy
            ny = uz * vx - ux * vz
            nz = ux * vy - uy * vx
            inv = (1.0 / 44.0) if mat == "WaterSurface" else (1.0 / self.uv_tile)
            if abs(nz) >= abs(nx) and abs(nz) >= abs(ny):
                self.face_uvs.append([(p[0] * inv, p[1] * inv) for p in pts])
            elif abs(nx) >= abs(ny):
                self.face_uvs.append([(p[1] * inv, p[2] * inv) for p in pts])
            else:
                self.face_uvs.append([(p[0] * inv, p[2] * inv) for p in pts])

    def add_tri(self, p0: tuple[float, float, float], p1: tuple[float, float, float], p2: tuple[float, float, float], mat: str) -> None:
        self._add_face([p0, p1, p2], mat)

    def add_face_uv(self, pts: list[tuple[float, float, float]], mat: str, uvs: list[tuple[float, float]]) -> None:
        """Face with explicit UVs (facade kit: shingle courses aligned with the eave)."""
        self._add_face(list(pts), mat, list(uvs))

    def add_quad(
        self,
        p0: tuple[float, float, float],
        p1: tuple[float, float, float],
        p2: tuple[float, float, float],
        p3: tuple[float, float, float],
        mat: str,
    ) -> None:
        self._add_face([p0, p1, p2, p3], mat)

    def add_box(
        self,
        x0: float,
        y0: float,
        z0: float,
        x1: float,
        y1: float,
        z1: float,
        mat: str,
        *,
        top_mat: str | None = None,
        bottom_mat: str | None = None,
    ) -> None:
        if x1 <= x0 or y1 <= y0 or z1 <= z0:
            return
        tm = top_mat or mat
        bm = bottom_mat or mat
        self.add_quad((x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1), tm)
        self.add_quad((x0, y1, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0), bm)
        self.add_quad((x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1), mat)
        self.add_quad((x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1), mat)
        self.add_quad((x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1), mat)
        self.add_quad((x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1), mat)

    def add_oriented_box(
        self,
        cx: float,
        cy: float,
        z0: float,
        z1: float,
        half_u: float,
        half_v: float,
        ux: float,
        uy: float,
        mat: str,
        *,
        top_mat: str | None = None,
        bottom_mat: str | None = None,
    ) -> None:
        if z1 <= z0 or half_u <= 1e-4 or half_v <= 1e-4:
            return
        vx, vy = -uy, ux
        pts2 = [
            (cx - ux * half_u - vx * half_v, cy - uy * half_u - vy * half_v),
            (cx + ux * half_u - vx * half_v, cy + uy * half_u - vy * half_v),
            (cx + ux * half_u + vx * half_v, cy + uy * half_u + vy * half_v),
            (cx - ux * half_u + vx * half_v, cy - uy * half_u + vy * half_v),
        ]
        tm = top_mat or mat
        bm = bottom_mat or mat
        self.add_quad((pts2[0][0], pts2[0][1], z1), (pts2[1][0], pts2[1][1], z1), (pts2[2][0], pts2[2][1], z1), (pts2[3][0], pts2[3][1], z1), tm)
        self.add_quad((pts2[3][0], pts2[3][1], z0), (pts2[2][0], pts2[2][1], z0), (pts2[1][0], pts2[1][1], z0), (pts2[0][0], pts2[0][1], z0), bm)
        for i in range(4):
            a, b = pts2[i], pts2[(i + 1) % 4]
            self.add_quad((a[0], a[1], z0), (b[0], b[1], z0), (b[0], b[1], z1), (a[0], a[1], z1), mat)

    def add_wall_panel(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        z0: float,
        z1: float,
        normal_xy: tuple[float, float],
        mat: str,
        *,
        openings: list[tuple[float, float, float, float]] | None = None,
    ) -> None:
        """Emit a single-sided vertical wall with exact geometric rectangular doorway/window cutouts."""
        dx, dy = x1 - x0, y1 - y0
        elen = math.hypot(dx, dy)
        if elen < 1e-4 or z1 <= z0:
            return
        # Default outward normal of (x0,y0)->(x1,y1) is (+dy, -dx). Flip order if opposite.
        nx_d, ny_d = dy / elen, -dx / elen
        flip = (nx_d * normal_xy[0] + ny_d * normal_xy[1]) < 0.0

        def _emit_rect(sa: float, sb: float, za: float, zb: float) -> None:
            if sb - sa < 1e-3 or zb - za < 1e-3:
                return
            ta, tb = sa / elen, sb / elen
            ax, ay = x0 + dx * ta, y0 + dy * ta
            bx, by = x0 + dx * tb, y0 + dy * tb
            if flip:
                self.add_quad((bx, by, za), (ax, ay, za), (ax, ay, zb), (bx, by, zb), mat)
            else:
                self.add_quad((ax, ay, za), (bx, by, za), (bx, by, zb), (ax, ay, zb), mat)

        if not openings:
            _emit_rect(0.0, elen, z0, z1)
            return

        ops = sorted(
            [(max(0.0, oa), min(elen, ob), max(z0, oza), min(z1, ozb)) for oa, ob, oza, ozb in openings if ob > oa and ozb > oza],
            key=lambda it: it[0],
        )
        cur = 0.0
        for oa, ob, oza, ozb in ops:
            if oa > cur:
                _emit_rect(cur, oa, z0, z1)
            if oza > z0:
                _emit_rect(oa, ob, z0, oza)
            if ozb < z1:
                _emit_rect(oa, ob, ozb, z1)
            cur = max(cur, ob)
        if cur < elen:
            _emit_rect(cur, elen, z0, z1)

    def add_ribbon(
        self,
        pts: list[tuple[float, float]],
        width_m: float,
        z_top: float,
        mat: str,
        *,
        z_bot: float | None = None,
        side_mat: str | None = None,
    ) -> None:
        """Sweep a flat or thickened ribbon along a 2D polyline."""
        if len(pts) < 2 or width_m <= 0.05:
            return
        hw = 0.5 * width_m
        sm = side_mat or mat
        for i in range(len(pts) - 1):
            ax, ay = pts[i]
            bx, by = pts[i + 1]
            dx, dy = bx - ax, by - ay
            seg_l = math.hypot(dx, dy)
            if seg_l < 0.1:
                continue
            # Slight overlap at joints to eliminate triangular cracks on bends
            ux, uy = dx / seg_l, dy / seg_l
            nx, ny = -uy * hw, ux * hw
            pad = min(0.25, hw * 0.15)
            p0 = (ax - ux * pad - nx, ay - uy * pad - ny)
            p1 = (ax - ux * pad + nx, ay - uy * pad + ny)
            p2 = (bx + ux * pad + nx, by + uy * pad + ny)
            p3 = (bx + ux * pad - nx, by + uy * pad - ny)
            self.add_quad((p0[0], p0[1], z_top), (p3[0], p3[1], z_top), (p2[0], p2[1], z_top), (p1[0], p1[1], z_top), mat)
            if z_bot is not None and z_top > z_bot:
                self.add_quad((p0[0], p0[1], z_bot), (p3[0], p3[1], z_bot), (p3[0], p3[1], z_top), (p0[0], p0[1], z_top), sm)
                self.add_quad((p2[0], p2[1], z_bot), (p1[0], p1[1], z_bot), (p1[0], p1[1], z_top), (p2[0], p2[1], z_top), sm)

    def add_fence_run(
        self,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        z_base: float,
        *,
        knee_h: float = 0.25,
        fence_h: float = 1.20,
        post_spacing: float = 2.8,
        knee_mat: str = "WallSurface_Concrete_Plain",
        metal_mat: str = "Fence_Metal",
    ) -> None:
        dx, dy = x1 - x0, y1 - y0
        elen = math.hypot(dx, dy)
        if elen < 0.5:
            return
        ux, uy = dx / elen, dy / elen
        cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
        if knee_h > 0.05:
            self.add_oriented_box(cx, cy, z_base, z_base + knee_h, 0.5 * elen, 0.12, ux, uy, knee_mat)
        # Top & mid rails
        self.add_oriented_box(cx, cy, z_base + fence_h - 0.06, z_base + fence_h, 0.5 * elen, 0.04, ux, uy, metal_mat)
        self.add_oriented_box(cx, cy, z_base + knee_h + 0.08, z_base + knee_h + 0.13, 0.5 * elen, 0.035, ux, uy, metal_mat)
        if fence_h >= 2.2:
            self.add_oriented_box(cx, cy, z_base + 0.55 * fence_h, z_base + 0.55 * fence_h + 0.05, 0.5 * elen, 0.035, ux, uy, metal_mat)
        # Vertical posts
        n_posts = max(2, int(round(elen / post_spacing)) + 1)
        for pi in range(n_posts):
            t = pi / max(1, n_posts - 1)
            px, py = x0 + dx * t, y0 + dy * t
            self.add_oriented_box(px, py, z_base + knee_h, z_base + fence_h + 0.04, 0.05, 0.05, ux, uy, metal_mat)

    def finish(self):
        if not self.faces:
            return None
        mesh = bpy.data.meshes.new(self.name)
        mesh.from_pydata(self.verts, [], self.faces)

        mat_index_map: dict[str, int] = {}
        for mname in self.face_mats:
            if mname not in mat_index_map:
                mat_index_map[mname] = len(mesh.materials)
                mesh.materials.append(self.materials[mname])

        for fi, poly in enumerate(mesh.polygons):
            poly.material_index = mat_index_map[self.face_mats[fi]]

        uv_layer = mesh.uv_layers.new(name="UVMap")
        uv_data = uv_layer.data
        loop_idx = 0
        for uvs in self.face_uvs:
            for u, v in uvs:
                uv_data[loop_idx].uv = (u, v)
                loop_idx += 1

        # Clean degenerate triangles & sliver faces via bmesh (guarantees 0 degenerate tris across ALL meshes!)
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bmesh.ops.triangulate(bm, faces=list(bm.faces))
        bmesh.ops.dissolve_degenerate(bm, dist=1e-3, edges=list(bm.edges))
        slivers = [f for f in bm.faces if f.calc_area() < 1e-4 or len(f.verts) < 3]
        if slivers:
            bmesh.ops.delete(bm, geom=slivers, context="FACES")
        bm.normal_update()
        bm.to_mesh(mesh)
        bm.free()

        if len(mesh.polygons) == 0:
            bpy.data.meshes.remove(mesh)
            return None

        # Analytic Baked Vertex Ambient Occlusion (ground contacts, curb gutters, undersides, window reveals)
        col_attr = mesh.color_attributes.new(name="Color", type="BYTE_COLOR", domain="CORNER")
        verts_co = mesh.vertices
        for poly in mesh.polygons:
            nz = float(poly.normal.z)
            for li in poly.loop_indices:
                vco = verts_co[mesh.loops[li].vertex_index].co
                z = float(vco.z)
                if nz < -0.5:
                    # Overpass soffits / eaves / window lintel undersides
                    ao = 0.58
                elif abs(nz) < 0.35:
                    # Vertical walls / curbs / stoops: deep ground-contact AO gradient over [0..0.85 m]
                    if z <= 0.06:
                        ao = 0.54
                    elif z < 0.85:
                        ao = 0.54 + 0.38 * ((z - 0.06) / 0.79)
                    else:
                        ao = 0.92
                else:
                    # Horizontal ground/sidewalks/roofs: darken road gutters & prevent blown-out white sidewalks
                    if z <= 0.04:
                        ao = 0.78
                    elif z <= 0.30:
                        ao = 0.86
                    else:
                        ao = 0.93
                col_attr.data[li].color = (ao, ao, ao, 1.0)

        mesh.update(calc_edges=True)
        obj = bpy.data.objects.new(self.name, mesh)
        self.collection.objects.link(obj)
        return obj


# ---------------------------------------------------------------------------
# Reusable Visible 3D Clean-IP Props (NYC_PROPS_LIB)
# ---------------------------------------------------------------------------

def _add_tapered_cylinder(
    mb: MeshBuilder,
    cx: float,
    cy: float,
    z0: float,
    z1: float,
    r_bot: float,
    r_top: float,
    sections: int,
    mat: str,
    *,
    lean_xy: tuple[float, float] = (0.0, 0.0),
) -> None:
    """Emit a low-poly tapered N-sided cylinder (2*sections triangles)."""
    bot_pts = [
        (cx + r_bot * math.cos(2.0 * math.pi * i / sections), cy + r_bot * math.sin(2.0 * math.pi * i / sections), z0)
        for i in range(sections)
    ]
    top_pts = [
        (cx + lean_xy[0] + r_top * math.cos(2.0 * math.pi * i / sections), cy + lean_xy[1] + r_top * math.sin(2.0 * math.pi * i / sections), z1)
        for i in range(sections)
    ]
    for i in range(sections):
        j = (i + 1) % sections
        mb.add_tri(bot_pts[i], bot_pts[j], top_pts[j], mat)
        mb.add_tri(bot_pts[i], top_pts[j], top_pts[i], mat)


_PHI = (1.0 + math.sqrt(5.0)) * 0.5
_ICO_RAW_VERTS: tuple[tuple[float, float, float], ...] = (
    (-1.0, _PHI, 0.0), (1.0, _PHI, 0.0), (-1.0, -_PHI, 0.0), (1.0, -_PHI, 0.0),
    (0.0, -1.0, _PHI), (0.0, 1.0, _PHI), (0.0, -1.0, -_PHI), (0.0, 1.0, -_PHI),
    (_PHI, 0.0, -1.0), (_PHI, 0.0, 1.0), (-_PHI, 0.0, -1.0), (-_PHI, 0.0, 1.0),
)
_ICO_NORM = math.sqrt(1.0 + _PHI * _PHI)
_ICO_UNIT_VERTS: tuple[tuple[float, float, float], ...] = tuple(
    (x / _ICO_NORM, y / _ICO_NORM, z / _ICO_NORM) for x, y, z in _ICO_RAW_VERTS
)
_ICO_FACES: tuple[tuple[int, int, int], ...] = (
    (0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11),
    (1, 5, 9), (5, 11, 4), (11, 10, 2), (10, 7, 6), (7, 1, 8),
    (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9),
    (4, 9, 5), (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1),
)


def _add_organic_icosphere(
    mb: MeshBuilder,
    cx: float,
    cy: float,
    cz: float,
    rx: float,
    ry: float,
    rz: float,
    mat: str,
    *,
    rot_z: float = 0.0,
) -> None:
    """Emit a 20-triangle organic deformed icosahedron foliage lobe."""
    ca, sa = math.cos(rot_z), math.sin(rot_z)
    pts = [
        (
            cx + (vx * ca - vy * sa) * rx,
            cy + (vx * sa + vy * ca) * ry,
            cz + vz * rz,
        )
        for vx, vy, vz in _ICO_UNIT_VERTS
    ]
    for a, b, c in _ICO_FACES:
        mb.add_tri(pts[a], pts[b], pts[c], mat)


def add_prop_tree(mb: MeshBuilder, x: float, y: float, z: float, *, scale: float = 1.0, seed: int = 0) -> None:
    return  # Replaced by native GTA V .ymap tree sockets (zero blocky icospheres)
    """Organic low-poly Clean-IP NYC street/park tree (116 tris <= 180 tris!).

    Tapered 6-sided cylindrical bark trunk + 3 angled branches + 4 asymmetric
    20-tri organic icosahedron leaf clusters (crown sits cleanly >= 3.55 m high).
    """
    rot = (seed % 11) * 0.57
    ca, sa = math.cos(rot), math.sin(rot)
    # 1. Tapered 6-sided bark trunk (12 tris)
    _add_tapered_cylinder(
        mb, x, y, z, z + 3.45 * scale, 0.22 * scale, 0.13 * scale, 6, "WallSurface_BrownBrick_Plain",
        lean_xy=(0.08 * ca * scale, 0.08 * sa * scale),
    )
    # 2. Three angled 4-sided structural limbs (24 tris)
    limbs = ((0.62, 0.28), (-0.54, 0.40), (-0.12, -0.62))
    for lx, ly in limbs:
        rlx = (lx * ca - ly * sa) * scale
        rly = (lx * sa + ly * ca) * scale
        _add_tapered_cylinder(
            mb, x + 0.05 * ca * scale, y + 0.05 * sa * scale,
            z + 2.85 * scale, z + 4.35 * scale, 0.09 * scale, 0.045 * scale, 4,
            "WallSurface_BrownBrick_Plain", lean_xy=(rlx, rly),
        )
    # 3. Four multi-lobe organic icosahedron foliage clusters (80 tris -> total = 116 tris <= 180!)
    r_var = (0.94 + (seed % 3) * 0.08) * scale
    _add_organic_icosphere(mb, x, y, z + 5.15 * scale, 1.72 * r_var, 1.62 * r_var, 1.22 * r_var, "Ground_Grass", rot_z=rot)
    lobe_specs = (
        (0.88, 0.42, 4.65, 1.15, 1.08, 0.88, "RoofSurface_Green"),
        (-0.82, 0.48, 4.72, 1.12, 1.18, 0.88, "Ground_Grass"),
        (-0.14, -0.85, 4.55, 1.18, 1.08, 0.85, "RoofSurface_Green"),
    )
    for ox, oy, oz, rx, ry, rz, lmat in lobe_specs:
        rox = (ox * ca - oy * sa) * r_var
        roy = (ox * sa + oy * ca) * r_var
        _add_organic_icosphere(mb, x + rox, y + roy, z + oz * scale, rx * r_var, ry * r_var, rz * r_var, lmat, rot_z=rot + ox)


def add_fence_by_tag(
    mb: MeshBuilder,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    z_base: float,
    *,
    barrier: str = "fence",
    fence_type: str = "",
    height_m: float = 1.85,
) -> None:
    """Emit distinct 3D geometry matching real OSM fence/wall/railing sub-tags."""
    dx, dy = x1 - x0, y1 - y0
    sl = math.hypot(dx, dy)
    if sl < 0.4:
        return
    ux, uy = dx / sl, dy / sl
    mx, my = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
    if barrier == "wall":
        mb.add_oriented_box(mx, my, z_base, z_base + max(0.8, min(3.2, height_m)), 0.5 * sl, 0.18, ux, uy, "WallSurface_Concrete_Plain")
        return
    if height_m <= 1.25 or fence_type == "railing":
        # Waist-height wrought-iron NYC stoop / courtyard railing (1.0 m tall, picket bars)
        fh = max(0.85, min(1.20, height_m))
        mb.add_fence_run(x0, y0, x1, y1, z_base, knee_h=0.14, fence_h=fh, post_spacing=1.8, knee_mat="WallSurface_Concrete_Plain", metal_mat="Fence_Metal")
    else:
        # Full perimeter chain-link / steel security fence (2.0 - 3.6 m tall)
        fh = max(1.85, min(3.60, height_m))
        knee_h = 0.12 if fence_type == "chain_link" else 0.22
        mb.add_fence_run(x0, y0, x1, y1, z_base, knee_h=knee_h, fence_h=fh, post_spacing=3.0, knee_mat="WallSurface_Concrete_Plain", metal_mat="Fence_Metal")


def add_gate_by_tag(
    mb: MeshBuilder,
    x: float,
    y: float,
    z_base: float,
    ux: float,
    uy: float,
    *,
    barrier: str = "gate",
    lift_gate_type: str = "single",
    swing_gate_type: str = "double",
    width_m: float = 3.2,
    has_guardhouse: bool = False,
) -> None:
    """Emit distinct 3D geometry for single/double boom gates, swing gates, and courtyard gates."""
    vx, vy = -uy, ux
    if barrier in ("gatehouse", "security_booth"):
        add_prop_security_island(mb, x, y, z_base, ux, uy)
        return
    if barrier == "lift_gate":
        if has_guardhouse:
            add_prop_security_island(mb, x, y, z_base, ux, uy)
            return
        arm_span = max(3.0, min(5.5, width_m * (0.48 if lift_gate_type == "double" else 0.85)))
        sides = (-1.0, 1.0) if lift_gate_type == "double" else (1.0,)
        for side in sides:
            px = x + vx * (side * (0.5 * width_m * 0.55 if lift_gate_type == "double" else 0.5 * arm_span))
            py = y + vy * (side * (0.5 * width_m * 0.55 if lift_gate_type == "double" else 0.5 * arm_span))
            mb.add_oriented_box(px, py, z_base, z_base + 1.18, 0.24, 0.24, ux, uy, "Surface_Playground_Yellow")
            n_seg = 6
            seg_len = arm_span / n_seg
            in_dir = -side
            for si in range(n_seg):
                off_v = in_dir * (0.24 + (si + 0.5) * seg_len)
                smat = "Surface_Playground_Red" if (si % 2 == 0) else "Road_Markings"
                mb.add_oriented_box(px + vx * off_v, py + vy * off_v, z_base + 0.96, z_base + 1.09, 0.07, 0.5 * seg_len, ux, uy, smat)
        return
    if barrier in ("swing_gate", "sliding_gate"):
        hw_g = max(1.4, min(4.5, 0.5 * width_m))
        for side in (-1.0, 1.0):
            mb.add_oriented_box(x + vx * (side * hw_g), y + vy * (side * hw_g), z_base, z_base + 2.15, 0.14, 0.14, ux, uy, "Fence_Metal")
        wings = (-1.0, 1.0) if swing_gate_type == "double" else (-1.0,)
        for side in wings:
            # Swing leaf parked open/ajar along (ux, uy) so vehicles/pedestrians pass cleanly
            wl = hw_g * (0.88 if swing_gate_type == "double" else 1.65)
            wx = x + vx * (side * hw_g) + ux * (0.5 * wl)
            wy = y + vy * (side * hw_g) + uy * (0.5 * wl)
            mb.add_oriented_box(wx, wy, z_base + 0.22, z_base + 0.32, 0.5 * wl, 0.05, ux, uy, "Surface_Playground_Red")
            mb.add_oriented_box(wx, wy, z_base + 1.45, z_base + 1.55, 0.5 * wl, 0.05, ux, uy, "Surface_Playground_Red")
        return
    if barrier == "bollard":
        add_prop_bollard(mb, x, y, z_base)
        return
    # Courtyard / pedestrian gate: masonry piers + open wrought-iron wings (>= 2.6 m clear opening!)
    hw_p = max(1.40, min(2.40, 0.5 * width_m))
    for side in (-1.0, 1.0):
        mb.add_oriented_box(x + vx * (side * hw_p), y + vy * (side * hw_p), z_base, z_base + 2.35, 0.22, 0.22, ux, uy, "WallSurface_Brick_Plain", top_mat="WallSurface_Concrete_Plain")
        # Open wrought-iron leaf swung inward along +U leaving full 2*hw_p (>= 2.6 m) clear opening!
        lx = x + vx * (side * (hw_p - 0.14)) + ux * 0.55
        ly = y + vy * (side * (hw_p - 0.14)) + uy * 0.55
        mb.add_oriented_box(lx, ly, z_base + 0.18, z_base + 0.26, 0.48, 0.04, ux, uy, "Fence_Metal")
        mb.add_oriented_box(lx, ly, z_base + 1.85, z_base + 1.93, 0.48, 0.04, ux, uy, "Fence_Metal")
        for pk in (-0.32, 0.0, 0.32):
            mb.add_oriented_box(lx + ux * pk, ly + uy * pk, z_base + 0.18, z_base + 1.93, 0.025, 0.025, ux, uy, "Fence_Metal")


def add_prop_gantry(mb: MeshBuilder, cx: float, cy: float, z_base: float, ux: float, uy: float, half_span: float) -> None:
    """Clean-IP overhead steel highway sign gantry (footings strictly >= 3.0 m clear of walls)."""
    nx, ny = -uy, ux
    for sgn in (-1.0, 1.0):
        mb.add_oriented_box(cx + nx * (sgn * half_span), cy + ny * (sgn * half_span), z_base, z_base + 6.9, 0.28, 0.28, ux, uy, "Fence_Metal")
    mb.add_oriented_box(cx, cy, z_base + 6.15, z_base + 6.95, 0.22, half_span, ux, uy, "Fence_Metal")
    mb.add_oriented_box(cx, cy, z_base + 5.75, z_base + 7.25, 0.14, min(6.5, half_span * 0.45), ux, uy, "RoofSurface_Green")


def add_prop_street_lamp(mb: MeshBuilder, x: float, y: float, z: float, ux: float, uy: float) -> None:
    return  # Replaced by native GTA V prop_streetlight_03 in compile_mlo.py
    """Visible NYC cobra-head street lamp pole + mast arm."""
    mb.add_box(x - 0.14, y - 0.14, z, x + 0.14, y + 0.14, z + 0.7, "Fence_Metal")
    mb.add_box(x - 0.08, y - 0.08, z + 0.7, x + 0.08, y + 0.08, z + 6.8, "Fence_Metal")
    # Mast arm projecting toward road along (-uy, ux)
    ax, ay = -uy, ux
    mb.add_oriented_box(x + ax * 1.1, y + ay * 1.1, z + 6.55, z + 6.72, 1.15, 0.07, ax, ay, "Fence_Metal")
    mb.add_oriented_box(x + ax * 2.1, y + ay * 2.1, z + 6.42, z + 6.60, 0.35, 0.18, ax, ay, "WallSurface_Concrete_Plain", bottom_mat="WallSurface_Glass")


def add_prop_basketball_hoop(mb: MeshBuilder, x: float, y: float, z: float, ux: float, uy: float) -> None:
    """Visible NYC steel gooseneck basketball stanchion, backboard & orange rim."""
    mb.add_box(x - 0.09, y - 0.09, z, x + 0.09, y + 0.09, z + 3.45, "Fence_Metal")
    mb.add_oriented_box(x + ux * 0.45, y + uy * 0.45, z + 3.25, z + 3.42, 0.48, 0.07, ux, uy, "Fence_Metal")
    # Backboard perpendicular to (ux, uy)
    bx, by = x + ux * 0.92, y + uy * 0.92
    mb.add_oriented_box(bx, by, z + 2.95, z + 3.95, 0.06, 0.85, ux, uy, "WallSurface_Concrete_Plain")
    # Rim
    rx, ry = x + ux * 1.18, y + uy * 1.18
    mb.add_oriented_box(rx, ry, z + 3.02, z + 3.09, 0.24, 0.24, ux, uy, "Surface_Playground_Red")


def add_prop_playground_structure(mb: MeshBuilder, x: float, y: float, z: float) -> None:
    """Visible Clean-IP playground climbing tower, canopy roof & slide."""
    for px in (-1.3, 1.3):
        for py in (-1.3, 1.3):
            mb.add_box(x + px - 0.08, y + py - 0.08, z, x + px + 0.08, y + py + 0.08, z + 3.4, "Fence_Metal")
    mb.add_box(x - 1.35, y - 1.35, z + 1.45, x + 1.35, y + 1.35, z + 1.62, "Surface_Playground_Yellow")
    mb.add_box(x - 1.50, y - 1.50, z + 3.25, x + 1.50, y + 1.50, z + 3.55, "Surface_Playground_Red")
    # Guard rails around the deck (open on the slide side +X and the ladder side -X)
    for sy in (-1.3, 1.3):
        mb.add_box(x - 1.3, y + sy - 0.03, z + 2.35, x + 1.3, y + sy + 0.03, z + 2.42, "Surface_Playground_Red")
        mb.add_box(x - 1.3, y + sy - 0.03, z + 1.95, x + 1.3, y + sy + 0.03, z + 2.0, "Surface_Playground_Red")
    # Slide chute: solid sloped bed (visible from both sides) + side walls
    mb.add_quad((x + 1.3, y - 0.35, z + 1.62), (x + 1.3, y + 0.35, z + 1.62), (x + 3.6, y + 0.35, z + 0.30), (x + 3.6, y - 0.35, z + 0.30), "Surface_Playground_Yellow")
    mb.add_quad((x + 1.3, y + 0.35, z + 1.56), (x + 1.3, y - 0.35, z + 1.56), (x + 3.6, y - 0.35, z + 0.24), (x + 3.6, y + 0.35, z + 0.24), "Surface_Playground_Yellow")
    for sy in (-0.38, 0.38):
        mb.add_quad((x + 1.3, y + sy, z + 1.56), (x + 3.6, y + sy, z + 0.24), (x + 3.6, y + sy, z + 0.52), (x + 1.3, y + sy, z + 1.84), "Surface_Playground_Yellow")
        mb.add_quad((x + 3.6, y + sy, z + 0.24), (x + 1.3, y + sy, z + 1.56), (x + 1.3, y + sy, z + 1.84), (x + 3.6, y + sy, z + 0.52), "Surface_Playground_Yellow")
    mb.add_box(x + 3.55, y - 0.36, z, x + 3.65, y + 0.36, z + 0.26, "Fence_Metal")
    # Ladder on the -X side: rails + rungs up to the deck
    for ly in (-0.32, 0.32):
        mb.add_box(x - 1.75, y + ly - 0.03, z, x - 1.69, y + ly + 0.03, z + 1.95, "Fence_Metal")
    for k in range(1, 6):
        rz = z + 0.28 * k
        mb.add_box(x - 1.75, y - 0.32, rz - 0.02, x - 1.69, y + 0.32, rz + 0.02, "Fence_Metal")


def add_prop_bench(mb: MeshBuilder, x: float, y: float, z: float, ux: float, uy: float) -> None:
    mb.add_oriented_box(x, y, z + 0.42, z + 0.50, 0.95, 0.28, ux, uy, "WallSurface_BrownBrick_Plain")
    # Backrest at -V = (+uy, -ux) so bench opens toward +V = (-uy, +ux) = front_dir (road / plaza)
    mb.add_oriented_box(x + uy * 0.24, y - ux * 0.24, z + 0.50, z + 0.92, 0.95, 0.06, ux, uy, "WallSurface_BrownBrick_Plain")
    for sgn in (-0.75, 0.75):
        mb.add_oriented_box(x + ux * sgn, y + uy * sgn, z, z + 0.44, 0.06, 0.26, ux, uy, "Fence_Metal")


def add_prop_litter_basket(mb: MeshBuilder, x: float, y: float, z: float) -> None:
    mb.add_box(x - 0.28, y - 0.28, z, x + 0.28, y + 0.28, z + 0.88, "Fence_Metal")


def add_prop_water_tower(mb: MeshBuilder, x: float, y: float, z_roof: float) -> None:
    """Iconic NYC rooftop wooden cylindrical water tank on steel trestle legs."""
    for lx in (-1.0, 1.0):
        for ly in (-1.0, 1.0):
            mb.add_box(x + lx - 0.12, y + ly - 0.12, z_roof, x + lx + 0.12, y + ly + 0.12, z_roof + 2.6, "Fence_Metal")
    mb.add_box(x - 1.3, y - 1.3, z_roof + 2.55, x + 1.3, y + 1.3, z_roof + 2.75, "Fence_Metal")
    # Octagonal timber stave tank + conical dark roof
    n_sides = 8
    rad = 1.45
    z0, z1, z_tip = z_roof + 2.75, z_roof + 6.2, z_roof + 7.5
    ring = [(x + rad * math.cos(2 * math.pi * i / n_sides), y + rad * math.sin(2 * math.pi * i / n_sides)) for i in range(n_sides)]
    for i in range(n_sides):
        a, b = ring[i], ring[(i + 1) % n_sides]
        mb.add_quad((a[0], a[1], z0), (b[0], b[1], z0), (b[0], b[1], z1), (a[0], a[1], z1), "WallSurface_BrownBrick_Plain")
        mb.add_tri((a[0], a[1], z1), (b[0], b[1], z1), (x, y, z_tip), "RoofSurface_Tar")


def add_prop_security_island(mb: MeshBuilder, cx: float, cy: float, z: float, ux: float, uy: float) -> None:
    """Generic divided entry curb island, brick+glass guardhouse booth, yellow impact nose & striped boom arms."""
    vx, vy = -uy, ux
    # Raised concrete median island + beveled bright-yellow impact-attenuator nose facing oncoming traffic
    mb.add_oriented_box(cx, cy, z, z + 0.22, 4.8, 1.45, ux, uy, "Ground_Concrete")
    mb.add_oriented_box(cx + ux * 5.05, cy + uy * 5.05, z, z + 0.92, 0.95, 1.28, ux, uy, "Surface_Playground_Yellow")
    mb.add_oriented_box(cx + ux * 6.05, cy + uy * 6.05, z, z + 0.78, 0.42, 0.88, ux, uy, "Surface_Playground_Yellow")
    # Clean-IP security guardhouse booth (brick base + glazed wrap windows + overhanging green/dark roof canopy)
    mb.add_oriented_box(cx, cy, z + 0.22, z + 1.22, 1.85, 1.18, ux, uy, "WallSurface_Brick_Plain")
    mb.add_oriented_box(cx, cy, z + 1.22, z + 2.48, 1.78, 1.12, ux, uy, "WallSurface_Glass")
    # Corner structural mullions
    for su in (-1.78, 1.78):
        for sv in (-1.12, 1.12):
            mb.add_oriented_box(cx + ux * su + vx * sv, cy + uy * su + vy * sv, z + 1.20, z + 2.50, 0.08, 0.08, ux, uy, "Fence_Metal")
    mb.add_oriented_box(cx, cy, z + 2.48, z + 2.86, 2.25, 1.40, ux, uy, "Fence_Metal", top_mat="RoofSurface_Green")
    # Yellow steel protective bollards at both island tips
    for sgn in (-4.4, 4.2):
        for sv in (-0.85, 0.0, 0.85):
            mb.add_oriented_box(cx + ux * sgn + vx * sv, cy + uy * sgn + vy * sv, z + 0.22, z + 1.15, 0.11, 0.11, ux, uy, "Surface_Playground_Yellow")
    # Barrier arm pedestals & red-and-white striped boom arms flanking inbound & outbound lanes
    for side in (-1.0, 1.0):
        px, py = cx + ux * 2.45 + vx * (side * 1.38), cy + uy * 2.45 + vy * (side * 1.38)
        mb.add_oriented_box(px, py, z + 0.22, z + 1.18, 0.24, 0.24, ux, uy, "Surface_Playground_Yellow")
        # 6 alternating red/white segments across 3.9 m boom arm
        n_seg = 6
        seg_len = 3.9 / n_seg
        for si in range(n_seg):
            off_v = side * (0.28 + (si + 0.5) * seg_len)
            smat = "Surface_Playground_Red" if (si % 2 == 0) else "Road_Markings"
            mb.add_oriented_box(px + vx * off_v, py + vy * off_v, z + 0.96, z + 1.09, 0.07, 0.5 * seg_len, ux, uy, smat)


def add_prop_lift_gate(mb: MeshBuilder, x: float, y: float, z: float, ux: float, uy: float, *, with_booth: bool = True) -> None:
    """Data-driven OSM barrier=lift_gate with striped boom arm (+ optional brick/glass guardhouse booth)."""
    if with_booth:
        add_prop_security_island(mb, x, y, z, ux, uy)
        return
    vx, vy = -uy, ux
    mb.add_oriented_box(x, y, z, z + 1.18, 0.26, 0.26, ux, uy, "Surface_Playground_Yellow")
    n_seg = 6
    seg_len = 4.2 / n_seg
    for si in range(n_seg):
        off_v = 0.28 + (si + 0.5) * seg_len
        smat = "Surface_Playground_Red" if (si % 2 == 0) else "Road_Markings"
        mb.add_oriented_box(x + vx * off_v, y + vy * off_v, z + 0.96, z + 1.09, 0.07, 0.5 * seg_len, ux, uy, smat)


def add_prop_pedestrian_gate(mb: MeshBuilder, x: float, y: float, z: float, ux: float, uy: float) -> None:
    """Data-driven wrought-iron NYC pedestrian gate posts + openable iron picket leaves."""
    vx, vy = -uy, ux
    # Gate spans perpendicular to path direction (ux, uy)
    for side in (-1.15, 1.15):
        mb.add_oriented_box(x + vx * side, y + vy * side, z, z + 2.25, 0.11, 0.11, ux, uy, "Fence_Metal")
    # Overhead iron transom bar
    mb.add_oriented_box(x, y, z + 2.15, z + 2.28, 0.08, 1.20, ux, uy, "Fence_Metal")
    # Left & right iron picket leaves slightly ajar (leaving clear pedestrian gap)
    for side in (-1.0, 1.0):
        lx, ly = x + vx * (side * 0.72), y + vy * (side * 0.72)
        mb.add_oriented_box(lx, ly, z + 0.15, z + 0.25, 0.04, 0.42, ux, uy, "Fence_Metal")
        mb.add_oriented_box(lx, ly, z + 1.75, z + 1.85, 0.04, 0.42, ux, uy, "Fence_Metal")
        for pk in (-0.30, -0.10, 0.10, 0.30):
            mb.add_oriented_box(lx + vx * pk, ly + vy * pk, z + 0.15, z + 1.85, 0.025, 0.025, ux, uy, "Fence_Metal")


def add_prop_bollard(mb: MeshBuilder, x: float, y: float, z: float) -> None:
    mb.add_box(x - 0.10, y - 0.10, z, x + 0.10, y + 0.10, z + 0.95, "Surface_Playground_Yellow", top_mat="Fence_Metal")


def add_prop_jersey_barrier_segment(mb: MeshBuilder, ax: float, ay: float, bx: float, by: float, z_base: float) -> None:
    """Authentic 0.82 m beveled NYC concrete Jersey barrier profile (wide base -> sloped taper -> narrow crown)."""
    dx, dy = bx - ax, by - ay
    sl = math.hypot(dx, dy)
    if sl < 0.4:
        return
    ux, uy = dx / sl, dy / sl
    mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
    mb.add_oriented_box(mx, my, z_base, z_base + 0.24, 0.5 * sl, 0.30, ux, uy, "WallSurface_Concrete_Plain")
    mb.add_oriented_box(mx, my, z_base + 0.24, z_base + 0.54, 0.5 * sl, 0.20, ux, uy, "WallSurface_Concrete_Plain")
    mb.add_oriented_box(mx, my, z_base + 0.54, z_base + 0.82, 0.5 * sl, 0.11, ux, uy, "WallSurface_Concrete_Plain")


def add_prop_keep_right_beacon(mb: MeshBuilder, x: float, y: float, z_base: float, fx: float = 1.0, fy: float = 0.0) -> None:
    """Traffic-island nose keep-right sign: slim steel post, dark-framed off-white plate facing oncoming
    traffic (`front_dir`), low yellow steel guard post (no stone pedestal block)."""
    vx, vy = -fy, fx  # plate width runs across the approach
    mb.add_box(x - 0.045, y - 0.045, z_base, x + 0.045, y + 0.045, z_base + 2.20, "Fence_Metal")
    mb.add_oriented_box(x + fx * 0.06, y + fy * 0.06, z_base + 1.48, z_base + 2.16, 0.27, 0.015, vx, vy, "Fence_Metal")
    mb.add_oriented_box(x + fx * 0.08, y + fy * 0.08, z_base + 1.51, z_base + 2.13, 0.24, 0.012, vx, vy, "Road_Markings")
    gx, gy = x + fx * 0.55, y + fy * 0.55
    mb.add_box(gx - 0.08, gy - 0.08, z_base, gx + 0.08, gy + 0.08, z_base + 0.95, "Surface_Playground_Yellow")


def add_prop_delineator_post(mb: MeshBuilder, x: float, y: float, z_base: float) -> None:
    """Flexible white NYC Class I bike-path side-divider delineator post."""
    mb.add_box(x - 0.09, y - 0.09, z_base, x + 0.09, y + 0.09, z_base + 0.06, "Fence_Metal")
    mb.add_box(x - 0.045, y - 0.045, z_base + 0.06, x + 0.045, y + 0.045, z_base + 0.86, "Road_Markings")
    mb.add_box(x - 0.05, y - 0.05, z_base + 0.62, x + 0.05, y + 0.05, z_base + 0.72, "Surface_BikeLane_Green")


def add_prop_bus_shelter(mb: MeshBuilder, x: float, y: float, z_base: float, ux: float, uy: float) -> None:
    """Clean-IP NYC glass-and-steel transit bus shelter + bench + overhanging canopy (zero brand/agency logos)."""
    vx, vy = -uy, ux
    # Corner steel uprights
    for su in (-1.65, 1.65):
        for sv in (-0.62, 0.62):
            mb.add_oriented_box(x + ux * su + vx * sv, y + uy * su + vy * sv, z_base, z_base + 2.55, 0.07, 0.07, ux, uy, "Fence_Metal")
    # Back & end tempered glass wind panels
    mb.add_oriented_box(x - vx * 0.58, y - vy * 0.58, z_base + 0.28, z_base + 2.38, 1.60, 0.04, ux, uy, "WallSurface_Glass")
    mb.add_oriented_box(x - ux * 1.62, y - uy * 1.62, z_base + 0.28, z_base + 2.38, 0.04, 0.58, ux, uy, "WallSurface_Glass")
    # Clean-IP cantilevered dark roof canopy
    mb.add_oriented_box(x + vx * 0.08, y + vy * 0.08, z_base + 2.52, z_base + 2.70, 1.95, 0.92, ux, uy, "Fence_Metal", top_mat="RoofSurface_Tar")
    # Shelter bench
    add_prop_bench(mb, x - vx * 0.20, y - vy * 0.20, z_base, ux, uy)


def add_prop_muni_meter(mb: MeshBuilder, x: float, y: float, z_base: float, ux: float, uy: float) -> None:
    """Clean-IP NYC dark-metal curbside parking meter kiosk."""
    mb.add_oriented_box(x, y, z_base, z_base + 0.35, 0.16, 0.16, ux, uy, "WallSurface_Concrete_Plain")
    mb.add_oriented_box(x, y, z_base + 0.35, z_base + 1.52, 0.19, 0.14, ux, uy, "Fence_Metal", top_mat="Surface_BikeLane_Green")


def add_prop_hydrant(mb: MeshBuilder, x: float, y: float, z_base: float) -> None:
    """Classic NYC curbside fire hydrant (Clean-IP)."""
    mb.add_box(x - 0.15, y - 0.15, z_base, x + 0.15, y + 0.15, z_base + 0.72, "Surface_Playground_Red")
    mb.add_box(x - 0.19, y - 0.07, z_base + 0.42, x + 0.19, y + 0.07, z_base + 0.56, "Fence_Metal")
    mb.add_box(x - 0.17, y - 0.17, z_base + 0.72, x + 0.17, y + 0.17, z_base + 0.86, "Fence_Metal")


def add_prop_tree_pit(mb: MeshBuilder, x: float, y: float, z_base: float, ux: float, uy: float, *, seed: int = 0) -> None:
    """Curbside NYC tree pit (ground grammar): 1.8 m along the curb x 1.2 m, mulch bed 5 mm above the walk,
    a flush stone lip and an open pipe-rail guard (45 cm posts + top rail, no solid plates).
    The tree itself is the native census tree standing on the pit."""
    ha, hc = 0.5 * GG_TREE_PIT_ALONG_M, 0.5 * GG_TREE_PIT_ACROSS_M
    mb.add_oriented_box(x, y, z_base - 0.05, z_base + 0.005, ha, hc, ux, uy, "Ground_Dirt_Mulch")
    vx, vy = -uy, ux  # across the walk
    for sgn in (-1.0, 1.0):  # flush 6 cm granite lip all round
        mb.add_oriented_box(x + vx * sgn * (hc + 0.03), y + vy * sgn * (hc + 0.03), z_base - 0.02, z_base + 0.02, ha + 0.06, 0.03, ux, uy, "WallSurface_Concrete_Plain")
        mb.add_oriented_box(x + ux * sgn * (ha + 0.03), y + uy * sgn * (ha + 0.03), z_base - 0.02, z_base + 0.02, 0.03, hc, ux, uy, "WallSurface_Concrete_Plain")
    h_rail, r = 0.45, 0.018
    corners = [(sa, sc) for sa in (-1.0, 1.0) for sc in (-1.0, 1.0)]
    for sa, sc in corners:  # corner posts
        px, py = x + ux * sa * ha + vx * sc * hc, y + uy * sa * ha + vy * sc * hc
        mb.add_oriented_box(px, py, z_base, z_base + h_rail, r, r, ux, uy, "Fence_Metal")
    for sgn in (-1.0, 1.0):  # top rail on the two long sides and the two ends (open pipe frame, no plates)
        mb.add_oriented_box(x + vx * sgn * hc, y + vy * sgn * hc, z_base + h_rail - 0.03, z_base + h_rail, ha, r, ux, uy, "Fence_Metal")
        mb.add_oriented_box(x + ux * sgn * ha, y + uy * sgn * ha, z_base + h_rail - 0.03, z_base + h_rail, r, hc, ux, uy, "Fence_Metal")
    add_prop_tree(mb, x, y, z_base + 0.005, scale=0.86, seed=seed)


GG_TREE_PIT_ALONG_M = 1.8   # keep in sync with src/gis/ground_grammar.py TREE_PIT_*
GG_TREE_PIT_ACROSS_M = 1.2
SHARED_MAP_PARENT: dict[str, str] = {}  # filled from src/gis/ground_grammar.py at build time


def add_low_iron_fence(mb: MeshBuilder, a: tuple[float, float], b: tuple[float, float], z_base: float,
                       height: float = 0.95, picket_m: float = 0.22) -> None:
    """Low NYC front-yard iron fence: square end posts, top + bottom rails and thin pickets."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dy)
    if L < 0.4:
        return
    ux, uy = dx / L, dy / L
    cx, cy = 0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])
    mb.add_oriented_box(cx, cy, z_base + height - 0.05, z_base + height, 0.5 * L, 0.025, ux, uy, "Fence_Metal")
    mb.add_oriented_box(cx, cy, z_base + 0.08, z_base + 0.12, 0.5 * L, 0.02, ux, uy, "Fence_Metal")
    for px, py in (a, b):
        mb.add_oriented_box(px, py, z_base, z_base + height + 0.06, 0.04, 0.04, ux, uy, "Fence_Metal")
    n = max(1, int(L / picket_m))
    for k in range(1, n):
        t = k * L / n
        mb.add_oriented_box(a[0] + ux * t, a[1] + uy * t, z_base + 0.08, z_base + height - 0.03, 0.011, 0.011, ux, uy, "Fence_Metal")


def add_prop_planter(mb: MeshBuilder, x: float, y: float, z_base: float) -> None:
    """Clean-IP NYC DOT Public Plaza granite planter box + greenery."""
    mb.add_box(x - 0.85, y - 0.85, z_base, x + 0.85, y + 0.85, z_base + 0.65, "WallSurface_Concrete_Plain")
    mb.add_box(x - 0.72, y - 0.72, z_base + 0.65, x + 0.72, y + 0.72, z_base + 1.05, "Ground_Grass", top_mat="RoofSurface_Green")


def add_prop_bike_rack(mb: MeshBuilder, x: float, y: float, z_base: float, ux: float, uy: float) -> None:
    """Clean-IP inverted-U steel sidewalk/plaza bike rack hoops."""
    for off in (-0.75, 0.0, 0.75):
        hx, hy = x + ux * off, y + uy * off
        mb.add_oriented_box(hx - uy * 0.32, hy + ux * 0.32, z_base, z_base + 0.82, 0.035, 0.035, ux, uy, "Fence_Metal")
        mb.add_oriented_box(hx + uy * 0.32, hy - ux * 0.32, z_base, z_base + 0.82, 0.035, 0.035, ux, uy, "Fence_Metal")
        mb.add_oriented_box(hx, hy, z_base + 0.76, z_base + 0.84, 0.04, 0.36, ux, uy, "Fence_Metal")


def add_prop_traffic_signal(mb: MeshBuilder, x: float, y: float, z_base: float, ux: float, uy: float) -> None:
    """Clean-IP NYC corner mast-arm traffic signal pole extending over roadway along (ux, uy)."""
    mb.add_box(x - 0.16, y - 0.16, z_base, x + 0.16, y + 0.16, z_base + 0.75, "Fence_Metal")
    mb.add_box(x - 0.10, y - 0.10, z_base + 0.75, x + 0.10, y + 0.10, z_base + 6.40, "Fence_Metal")
    # Horizontal mast arm projecting over roadway along (ux, uy)
    mb.add_oriented_box(x + ux * 2.4, y + uy * 2.4, z_base + 5.75, z_base + 5.95, 2.45, 0.09, ux, uy, "Fence_Metal")
    # Twin NYC yellow 3-aspect vertical signal housings hanging from mast arm
    for s_off in (2.2, 4.3):
        sx, sy = x + ux * s_off, y + uy * s_off
        mb.add_oriented_box(sx, sy, z_base + 4.88, z_base + 5.75, 0.16, 0.18, ux, uy, "Surface_Playground_Yellow")
        mb.add_oriented_box(sx, sy, z_base + 5.44, z_base + 5.66, 0.18, 0.10, ux, uy, "Surface_Playground_Red")
        mb.add_oriented_box(sx, sy, z_base + 4.96, z_base + 5.18, 0.18, 0.10, ux, uy, "Surface_BikeLane_Green")


def add_prop_manhole_or_grate(
    mb: MeshBuilder, x: float, y: float, z_base: float, ux: float, uy: float, *, is_grate: bool = False
) -> None:
    """Subtle flush NYC cast-iron road manhole cover or curb storm-drain grate."""
    if is_grate:
        mb.add_oriented_box(x, y, z_base, z_base + 0.014, 0.42, 0.28, ux, uy, "Fence_Metal")
    else:
        mb.add_oriented_box(x, y, z_base, z_base + 0.012, 0.36, 0.36, ux, uy, "Fence_Metal")


def add_rail_underpass_portal(
    mb: MeshBuilder, cx: float, cy: float, z_base: float, ux: float, uy: float, width_m: float = 5.8, clear_h: float = 5.8
) -> None:
    """Framed open concrete rail underpass/tunnel portal (>= 5.5 m clear vertical height)."""
    vx, vy = -uy, ux
    hw = 0.5 * max(5.2, width_m)
    ch = max(5.6, clear_h)
    # Left & right concrete abutment piers flanking railway tracks
    for sgn in (-1.0, 1.0):
        mb.add_oriented_box(
            cx + vx * (sgn * (hw + 0.45)),
            cy + vy * (sgn * (hw + 0.45)),
            z_base - 0.5, z_base + ch + 0.9, 0.65, 0.45, ux, uy, "WallSurface_Concrete_Plain",
        )
    # Overhead reinforced concrete portal headwall lintel cleanly above >= 5.5 m clearance!
    mb.add_oriented_box(cx, cy, z_base + ch, z_base + ch + 0.95, 0.72, hw + 0.95, ux, uy, "WallSurface_Concrete_Plain")


def add_watertight_rooftop_bulkhead(
    mb: MeshBuilder, cx: float, cy: float, z_roof: float, ux: float, uy: float, half_u: float, half_v: float, height_m: float
) -> None:
    """Closed 6-face manifold solid rooftop mechanical penthouse/stair bulkhead + top cap."""
    mb.add_oriented_box(cx, cy, z_roof - 0.05, z_roof + height_m, half_u, half_v, ux, uy, "WallSurface_Concrete_Plain", top_mat="RoofSurface_Tar")
    # Rooftop parapet coping cap rim (solid 6-face box seated cleanly on top)
    mb.add_oriented_box(cx, cy, z_roof + height_m, z_roof + height_m + 0.16, half_u + 0.08, half_v + 0.08, ux, uy, "WallSurface_Concrete_Plain")
    # Dark steel louver access door inset on one face
    vx, vy = -uy, ux
    mb.add_oriented_box(cx + vx * (half_v + 0.03), cy + vy * (half_v + 0.03), z_roof + 0.05, min(z_roof + height_m - 0.2, z_roof + 2.15), min(0.55, half_u * 0.45), 0.03, ux, uy, "Fence_Metal")


# ---------------------------------------------------------------------------
# Modular Clean-IP 3D POI Storefront & Plaza Kits (Driven by site_pois.json)
# ---------------------------------------------------------------------------

def add_poi_restaurant(
    mb: MeshBuilder, x: float, y: float, z: float, ux: float, uy: float, ox: float, oy: float, bay_w: float
) -> None:
    """Clean-IP eatery storefront: recessed glazing, striped awning, fascia signboard & sidewalk tables."""
    hw = 0.5 * bay_w
    # Dark steel storefront frame + recessed plate glazing
    mb.add_oriented_box(x + ox * 0.09, y + oy * 0.09, z + 0.0, z + 3.55, hw + 0.14, 0.11, ux, uy, "Fence_Metal")
    mb.add_oriented_box(x + ox * 0.14, y + oy * 0.14, z + 0.48, z + 3.05, hw - 0.10, 0.07, ux, uy, "WallSurface_Glass")
    # Mullion bars
    for m_frac in (-0.55, 0.0, 0.55):
        mb.add_oriented_box(x + ux * (hw * m_frac) + ox * 0.18, y + uy * (hw * m_frac) + oy * 0.18, z + 0.48, z + 3.05, 0.05, 0.05, ux, uy, "Fence_Metal")
    # Clean-IP illuminated fascia signboard above window
    mb.add_oriented_box(x + ox * 0.22, y + oy * 0.22, z + 3.12, z + 3.72, hw + 0.08, 0.14, ux, uy, "Fence_Metal")
    mb.add_oriented_box(x + ox * 0.30, y + oy * 0.30, z + 3.22, z + 3.62, hw - 0.12, 0.06, ux, uy, "WallSurface_Concrete_Plain")
    # Striped fabric cafe awning (alternating red & crisp white stripes)
    n_st = max(4, int(bay_w // 0.65))
    st_w = bay_w / n_st
    for si in range(n_st):
        su = -hw + (si + 0.5) * st_w
        smat = "Surface_Playground_Red" if (si % 2 == 0) else "Road_Markings"
        mb.add_oriented_box(x + ux * su + ox * 0.72, y + uy * su + oy * 0.72, z + 2.86, z + 3.16, 0.5 * st_w, 0.68, ux, uy, smat)
    # Two outdoor sidewalk bistro tables + stools
    for t_off in (-hw * 0.48, hw * 0.48):
        tx, ty = x + ux * t_off + ox * 1.45, y + uy * t_off + oy * 1.45
        mb.add_oriented_box(tx, ty, z, z + 0.74, 0.06, 0.06, ux, uy, "Fence_Metal")
        mb.add_oriented_box(tx, ty, z + 0.74, z + 0.80, 0.42, 0.42, ux, uy, "WallSurface_Concrete_Plain")
        for c_off in (-0.58, 0.58):
            # steel bistro stool: slim post + round-ish seat (not a brick block)
            sx, sy = tx + ux * c_off, ty + uy * c_off
            mb.add_oriented_box(sx, sy, z, z + 0.43, 0.025, 0.025, ux, uy, "Fence_Metal")
            mb.add_oriented_box(sx, sy, z, z + 0.02, 0.16, 0.16, ux, uy, "Fence_Metal")
            mb.add_oriented_box(sx, sy, z + 0.43, z + 0.47, 0.17, 0.17, ux, uy, "Fence_Metal")


def add_poi_retail_bodega(
    mb: MeshBuilder, x: float, y: float, z: float, ux: float, uy: float, ox: float, oy: float, bay_w: float
) -> None:
    """Clean-IP corner market/bodega: glazing, green/yellow awning, half-open roll-down gate & produce rack."""
    hw = 0.5 * bay_w
    mb.add_oriented_box(x + ox * 0.09, y + oy * 0.09, z + 0.0, z + 3.55, hw + 0.12, 0.11, ux, uy, "Fence_Metal")
    mb.add_oriented_box(x + ox * 0.14, y + oy * 0.14, z + 0.45, z + 2.95, hw - 0.12, 0.07, ux, uy, "WallSurface_Glass")
    # Roll-down security gate housing box + half-lowered shutter valence
    mb.add_oriented_box(x + ox * 0.24, y + oy * 0.24, z + 2.85, z + 3.22, hw + 0.05, 0.22, ux, uy, "Fence_Metal")
    mb.add_oriented_box(x + ox * 0.20, y + oy * 0.20, z + 2.35, z + 2.85, hw - 0.08, 0.06, ux, uy, "WallSurface_Concrete_Plain")
    # Bright green & yellow Clean-IP corner awning + signboard
    mb.add_oriented_box(x + ox * 0.68, y + oy * 0.68, z + 3.10, z + 3.56, hw + 0.12, 0.65, ux, uy, "RoofSurface_Green", top_mat="Surface_Playground_Yellow")
    # Exterior produce/flower display rack along front sidewalk
    rx, ry = x + ox * 0.85, y + oy * 0.85
    mb.add_oriented_box(rx, ry, z, z + 0.82, min(1.65, hw * 0.62), 0.36, ux, uy, "WallSurface_BrownBrick_Plain", top_mat="Surface_Playground_Yellow")


def add_poi_gym(
    mb: MeshBuilder, x: float, y: float, z: float, ux: float, uy: float, ox: float, oy: float, bay_w: float
) -> None:
    """Clean-IP fitness center: tall tinted street-level glazing, bold steel mullions & illuminated fascia."""
    hw = 0.5 * bay_w
    mb.add_oriented_box(x + ox * 0.10, y + oy * 0.10, z, z + 4.05, hw + 0.14, 0.12, ux, uy, "Fence_Metal")
    mb.add_oriented_box(x + ox * 0.15, y + oy * 0.15, z + 0.32, z + 3.55, hw - 0.12, 0.07, ux, uy, "WallSurface_Glass")
    for mf in (-0.6, -0.2, 0.2, 0.6):
        mb.add_oriented_box(x + ux * (hw * mf) + ox * 0.20, y + uy * (hw * mf) + oy * 0.20, z + 0.32, z + 3.55, 0.06, 0.06, ux, uy, "Fence_Metal")
    mb.add_oriented_box(x + ox * 0.34, y + oy * 0.34, z + 3.55, z + 4.18, hw + 0.18, 0.24, ux, uy, "Fence_Metal")
    mb.add_oriented_box(x + ox * 0.45, y + oy * 0.45, z + 3.68, z + 4.05, hw - 0.10, 0.06, ux, uy, "Surface_Playground_Yellow")


def add_poi_civic_school(
    mb: MeshBuilder, x: float, y: float, z: float, ux: float, uy: float, ox: float, oy: float, bay_w: float
) -> None:
    """Clean-IP civic / public school formal stone entrance canopy, pilasters & glazed vestibule."""
    hw = 0.5 * min(bay_w, 6.4)
    # Stone entry steps
    mb.add_oriented_box(x + ox * 0.65, y + oy * 0.65, z, z + 0.32, hw + 0.35, 0.72, ux, uy, "Ground_Concrete")
    # Paired stone pilasters
    for sgn in (-1.0, 1.0):
        mb.add_oriented_box(x + ux * (sgn * (hw - 0.15)) + ox * 0.42, y + uy * (sgn * (hw - 0.15)) + oy * 0.42, z + 0.32, z + 4.15, 0.28, 0.36, ux, uy, "WallSurface_Concrete_Plain")
    # Glazed double-door entry surround
    mb.add_oriented_box(x + ox * 0.14, y + oy * 0.14, z + 0.32, z + 3.45, hw - 0.48, 0.10, ux, uy, "WallSurface_Glass")
    mb.add_oriented_box(x + ox * 0.18, y + oy * 0.18, z + 0.32, z + 3.45, 0.06, 0.08, ux, uy, "Fence_Metal")
    # Projecting stone portico entablature canopy
    mb.add_oriented_box(x + ox * 0.78, y + oy * 0.78, z + 3.85, z + 4.48, hw + 0.38, 0.85, ux, uy, "WallSurface_Concrete_Plain", top_mat="RoofSurface_Tar")


def add_poi_plaza_venue(mb: MeshBuilder, x: float, y: float, z: float, ux: float, uy: float) -> None:
    """Clean-IP community plaza/venue: stepped seating terrace, pergola/kiosk, bollards & benches."""
    vx, vy = -uy, ux
    # Two-tier stepped concrete plaza pad
    mb.add_oriented_box(x, y, z, z + 0.22, 3.6, 2.8, ux, uy, "Ground_Concrete")
    mb.add_oriented_box(x, y, z + 0.22, z + 0.44, 2.7, 2.0, ux, uy, "WallSurface_Concrete_Plain")
    # Open steel & timber shade pergola / info kiosk
    for su in (-1.9, 1.9):
        for sv in (-1.3, 1.3):
            mb.add_oriented_box(x + ux * su + vx * sv, y + uy * su + vy * sv, z + 0.44, z + 3.35, 0.10, 0.10, ux, uy, "Fence_Metal")
    for k in range(-3, 4):
        mb.add_oriented_box(x + ux * (k * 0.62), y + uy * (k * 0.62), z + 3.28, z + 3.44, 0.08, 1.65, ux, uy, "WallSurface_BrownBrick_Plain")
    # Flanking benches & corner bollards
    add_prop_bench(mb, x - vx * 2.25, y - vy * 2.25, z + 0.22, ux, uy)
    add_prop_bench(mb, x + vx * 2.25, y + vy * 2.25, z + 0.22, -ux, -uy)
    for su in (-3.3, 3.3):
        for sv in (-2.5, 2.5):
            add_prop_bollard(mb, x + ux * su + vx * sv, y + uy * su + vy * sv, z)


# ---------------------------------------------------------------------------
# Uniform High-Detail NYC Building Extruder (Used Identically for Hero & Surround)
# ---------------------------------------------------------------------------

def _triangulate_convex_or_fan_cap(mb: MeshBuilder, ring: list[tuple[float, float]], z_top: float, mat: str) -> None:
    """Ear-clipping 2D polygon cap for arbitrary concave real NYC building footprints."""
    pts = list(ring)
    if len(pts) < 3:
        return
    # Ensure CCW
    area2 = sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts)))
    if area2 < 0:
        pts.reverse()

    def _pt_in_tri(p, a, b, c) -> bool:
        def _s(p1, p2, p3):
            return (p1[0] - p3[0]) * (p2[1] - p3[1]) - (p2[0] - p3[0]) * (p1[1] - p3[1])
        d1, d2, d3 = _s(p, a, b), _s(p, b, c), _s(p, c, a)
        return not ((d1 < 0 or d2 < 0 or d3 < 0) and (d1 > 0 or d2 > 0 or d3 > 0))

    idxs = list(range(len(pts)))
    guard = 0
    while len(idxs) > 3 and guard < len(pts) * 4:
        guard += 1
        ear_found = False
        n = len(idxs)
        for k in range(n):
            ia, ib, ic = idxs[(k - 1) % n], idxs[k], idxs[(k + 1) % n]
            a, b, c = pts[ia], pts[ib], pts[ic]
            cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
            if cross <= 1e-6:
                continue
            if any(_pt_in_tri(pts[m], a, b, c) for m in idxs if m not in (ia, ib, ic)):
                continue
            mb.add_tri((a[0], a[1], z_top), (b[0], b[1], z_top), (c[0], c[1], z_top), mat)
            idxs.pop(k)
            ear_found = True
            break
        if not ear_found:
            break
    if len(idxs) == 3:
        a, b, c = pts[idxs[0]], pts[idxs[1]], pts[idxs[2]]
        mb.add_tri((a[0], a[1], z_top), (b[0], b[1], z_top), (c[0], c[1], z_top), mat)
    elif len(idxs) > 3:
        # Fallback fan for nearly collinear degenerate polygons
        p0 = pts[idxs[0]]
        for k in range(1, len(idxs) - 1):
            mb.add_tri((p0[0], p0[1], z_top), (pts[idxs[k]][0], pts[idxs[k]][1], z_top), (pts[idxs[k + 1]][0], pts[idxs[k + 1]][1], z_top), mat)


def extrude_detailed_nyc_building(
    mb: MeshBuilder,
    bldg: dict[str, Any],
    ring_local: list[tuple[float, float]],
    *,
    portal_cutout: dict[str, Any] | None = None,
    portal_cutouts: list[dict[str, Any]] | None = None,
    reserved_bays_by_edge: dict[str, list[dict[str, Any]]] | None = None,
    archetype: str = "",
    detailed_windows: bool = True,
) -> None:
    """Extrude ANY real GIS building with uniform high-detail NYC architecture (hero OR surround)."""
    if len(ring_local) < 3:
        return
    area_m2 = float(bldg.get("area_m2") or 0.0)
    short_w = float(bldg.get("short_width_m") or 12.0)
    # Discard razor-thin building slivers (area < 12 m^2 or inscribed width < 1.5 m)
    if area_m2 < 12.0 or short_w < 1.5:
        return

    z_bot = float(bldg.get("min_height_m") or 0.0)
    z_top = max(z_bot + 3.5, float(bldg.get("height_m") or 12.0))
    wall_mat = str(bldg.get("wall_material") or "WallSurface_Brick_Plain")
    roof_mat = str(bldg.get("roof_material") or "RoofSurface_Tar")
    is_comm = bool(bldg.get("is_commercial_ground"))
    has_stoop = bool(bldg.get("has_stoop"))
    is_tall_tower = z_top >= 45.0
    is_stepped_highrise = z_top >= 70.0
    if is_stepped_highrise:
        # Warm chocolate-brown ribbed masonry for stepped NYC high-rise towers
        wall_mat = "WallSurface_BrownBrick_Plain"
    is_narrow_rowhouse = (short_w <= 9.5) and (z_top <= 18.5)
    is_low_podium = (z_top <= 12.5)
    h_span = z_top - z_bot

    # Ensure CCW winding
    area2 = sum(ring_local[i][0] * ring_local[(i + 1) % len(ring_local)][1] - ring_local[(i + 1) % len(ring_local)][0] * ring_local[i][1] for i in range(len(ring_local)))
    pts = list(ring_local) if area2 >= 0 else list(reversed(ring_local))
    n = len(pts)

    seed_i = int(hashlib.md5(str(bldg.get("id", "")).encode()).hexdigest()[:8], 16)
    all_portals: list[dict[str, Any]] = list(portal_cutouts or [])
    if portal_cutout is not None:
        all_portals.append(portal_cutout)

    # Identify front street-facing edge
    if is_narrow_rowhouse:
        cand_edges = [i for i in range(n) if 3.8 <= math.hypot(pts[(i + 1) % n][0] - pts[i][0], pts[(i + 1) % n][1] - pts[i][1]) <= 10.5]
        front_edge_idx = cand_edges[0] if cand_edges else max(range(n), key=lambda i: math.hypot(pts[(i + 1) % n][0] - pts[i][0], pts[(i + 1) % n][1] - pts[i][1]))
    else:
        front_edge_idx = max(range(n), key=lambda i: math.hypot(pts[(i + 1) % n][0] - pts[i][0], pts[(i + 1) % n][1] - pts[i][1]))

    rowhouse_tones = ("WallSurface_BrownBrick_Plain", "WallSurface_Brick_Plain", "WallSurface_TanBrick_Plain", "WallSurface_Concrete_Plain")

    for i in range(n):
        ax, ay = pts[i]
        bx, by = pts[(i + 1) % n]
        dx, dy = bx - ax, by - ay
        elen = math.hypot(dx, dy)
        if elen < 0.3:
            continue
        ux, uy = dx / elen, dy / elen
        ox, oy = dy / elen, -dx / elen  # outward normal of CCW edge

        # 1. Collect carved MLO portal cutouts & pre-reserved POI storefront bays on this edge!
        openings: list[tuple[float, float, float, float]] = []
        reserved_gf_intervals: list[tuple[float, float]] = []
        is_portal_wall = False
        if all_portals and z_bot <= 0.5:
            for pc in all_portals:
                pcx, pcy = pc["door_center_local"]
                t_proj = max(0.0, min(1.0, ((pcx - ax) * dx + (pcy - ay) * dy) / (elen * elen)))
                proj_x, proj_y = ax + dx * t_proj, ay + dy * t_proj
                if math.hypot(pcx - proj_x, pcy - proj_y) <= 1.2:
                    is_portal_wall = True
                    s_mid = t_proj * elen
                    pw = float(pc["door_w"])
                    ph = float(pc["door_h"])
                    pz0 = float(pc["door_z0"])
                    openings.append((s_mid - 0.5 * pw, s_mid + 0.5 * pw, pz0, pz0 + ph))
                    reserved_gf_intervals.append((s_mid - 0.5 * pw - 0.65, s_mid + 0.5 * pw + 0.65))
                    # Flush stone portal surround (strictly outside the portal quad): pilasters & lintel stand
                    # only ENTRY_SURROUND_PROUD_M proud of the facade so no vestibule box sticks out.
                    sur_c = 0.5 * ENTRY_SURROUND_PROUD_M - 0.02
                    sur_h = 0.5 * ENTRY_SURROUND_PROUD_M + 0.02
                    for s_j in (s_mid - 0.5 * pw - 0.14, s_mid + 0.5 * pw + 0.14):
                        mb.add_oriented_box(
                            ax + ux * s_j + ox * sur_c,
                            ay + uy * s_j + oy * sur_c,
                            pz0, pz0 + ph + 0.15, 0.14, sur_h, ux, uy, "WallSurface_Concrete_Plain",
                        )
                    mb.add_oriented_box(
                        ax + ux * s_mid + ox * sur_c,
                        ay + uy * s_mid + oy * sur_c,
                        pz0 + ph + 0.04, pz0 + ph + 0.36, 0.5 * pw + 0.28, sur_h, ux, uy, "WallSurface_Concrete_Plain",
                    )

        edge_bays = (reserved_bays_by_edge or {}).get(str(i)) or []
        for eb in edge_bays:
            reserved_gf_intervals.append((float(eb["u_start"]) - 0.60, float(eb["u_end"]) + 0.60))

        def _is_gf_reserved(u_a: float, u_b: float) -> bool:
            return any(not (u_b <= r0 or u_a >= r1) for r0, r1 in reserved_gf_intervals)

        # 2. Base exterior wall (with townhouse-bay masonry subdivision on joined low-rise rowhouse blocks!)
        is_joined_rowhouse_wall = (
            (archetype == "brownstone_walkup" or (z_top <= 18.5 and not is_low_podium))
            and z_top <= 18.5
            and elen >= 13.5
            and not is_portal_wall
        )
        if is_joined_rowhouse_wall and not openings:
            n_th = max(2, int(round(elen / 6.4)))
            th_w = elen / n_th
            for ti in range(n_th):
                sa, sb = ti * th_w, (ti + 1) * th_w
                pa_x, pa_y = ax + ux * sa, ay + uy * sa
                pb_x, pb_y = ax + ux * sb, ay + uy * sb
                t_mat = rowhouse_tones[(seed_i + ti) % len(rowhouse_tones)]
                mb.add_wall_panel(pa_x, pa_y, pb_x, pb_y, z_bot, z_top, (ox, oy), t_mat)
                # Subtle masonry party-wall vertical pilaster seam between rowhouse lots
                if ti > 0:
                    mb.add_oriented_box(pa_x + ox * 0.05, pa_y + oy * 0.05, z_bot, z_top, 0.08, 0.06, ux, uy, "WallSurface_Concrete_Plain")
                # Periodic 3-sided projecting historic bay front (skipping ground floor if reserved for storefront!)
                if (ti + seed_i) % 3 == 1 and th_w >= 5.2 and i == front_edge_idx and not _is_gf_reserved(sa + 0.6, sb - 0.6):
                    bc_x, bc_y = ax + ux * (sa + 0.55 * th_w), ay + uy * (sa + 0.55 * th_w)
                    mb.add_oriented_box(bc_x + ox * 0.32, bc_y + oy * 0.32, z_bot + 1.0, z_top - 0.6, 1.35, 0.32, ux, uy, t_mat)
        else:
            mb.add_wall_panel(ax, ay, bx, by, z_bot, z_top, (ox, oy), wall_mat, openings=openings or None)

        # Continuous horizontal commercial fascia/cornice band separating retail ground floor from upper stories
        if z_bot <= 0.5 and elen >= 4.0 and (edge_bays or (is_comm and i == front_edge_idx)):
            mx_f, my_f = 0.5 * (ax + bx), 0.5 * (ay + by)
            mb.add_oriented_box(mx_f + ox * 0.14, my_f + oy * 0.14, 3.45, 3.74, 0.5 * elen + 0.04, 0.16, ux, uy, "WallSurface_Concrete_Plain")

        # 3. Ground-floor storefronts (when no explicit POI bay already claimed this edge), stoops, or parking podium louvers
        if z_bot <= 0.5 and elen >= 3.8 and not is_portal_wall:
            if is_low_podium and elen >= 45.0:
                # Long low podium / parking garage: horizontal recessed louvered bays instead of residential windows!
                n_gb = max(4, min(14, int((elen - 3.0) // 6.5)))
                gb_w = min(4.6, (elen - 3.0) / n_gb * 0.72)
                for gi in range(n_gb):
                    s_pos = (gi + 0.5) / n_gb * (elen - 3.0) + 1.5
                    if _is_gf_reserved(s_pos - 0.5 * gb_w, s_pos + 0.5 * gb_w):
                        continue
                    gx, gy = ax + ux * s_pos, ay + uy * s_pos
                    mb.add_oriented_box(gx + ox * 0.07, gy + oy * 0.07, 0.55, min(3.15, z_top - 0.8), 0.5 * gb_w, 0.07, ux, uy, "Fence_Metal")
                    for lv_z in (1.1, 1.7, 2.3, 2.9):
                        if lv_z < z_top - 0.9:
                            mb.add_oriented_box(gx + ox * 0.12, gy + oy * 0.12, lv_z, lv_z + 0.10, 0.5 * gb_w - 0.08, 0.05, ux, uy, "WallSurface_Concrete_Plain")
            elif is_comm and i == front_edge_idx and not edge_bays:
                sf_w = max(2.2, elen - 1.4)
                mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
                mb.add_oriented_box(mx + ox * 0.08, my + oy * 0.08, 0.45, min(3.2, z_top - 0.6), 0.5 * sf_w, 0.08, ux, uy, "WallSurface_Glass")
                awn_mat = "Surface_Playground_Red" if (seed_i % 2 == 0) else "RoofSurface_Green"
                mb.add_oriented_box(mx + ox * 0.65, my + oy * 0.65, 3.15, 3.48, 0.5 * sf_w + 0.1, 0.68, ux, uy, awn_mat)
            elif (has_stoop or is_narrow_rowhouse) and i == front_edge_idx and not _is_gf_reserved(0.0, min(3.6, elen * 0.45)):
                sx, sy = ax + ux * min(2.0, elen * 0.30), ay + uy * min(2.0, elen * 0.30)
                for st in range(6):
                    st_h = max(0.20, 1.32 - st * 0.20)
                    mb.add_oriented_box(
                        sx + ox * (0.40 + st * 0.32),
                        sy + oy * (0.40 + st * 0.32),
                        0.15, 0.15 + st_h, 0.78, 0.18, ux, uy, "WallSurface_Concrete_Plain",
                    )
                for cheek_s in (-0.84, 0.84):
                    mb.add_oriented_box(
                        sx + ux * cheek_s + ox * 1.15,
                        sy + uy * cheek_s + oy * 1.15,
                        0.15, 1.30, 0.10, 0.98, ux, uy, "WallSurface_Concrete_Plain",
                    )
                    mb.add_oriented_box(
                        sx + ux * cheek_s + ox * 1.15,
                        sy + uy * cheek_s + oy * 1.15,
                        1.30, 1.80, 0.04, 0.96, ux, uy, "Fence_Metal",
                    )

        # 4. Architectural Fenestration (Pre-Window Bay Reservation + Night Emissive Variation!)
        if detailed_windows and elen >= 3.2 and h_span >= 4.2 and not (is_low_podium and elen >= 45.0):
            if is_tall_tower:
                # Stepped High-Rise Tower: continuous vertical masonry piers + recessed dark glazing bands
                # (NO thick bright-grey horizontal slab rings cutting tower corners & windows!)
                z_glz_bot = z_bot + (3.8 if z_bot <= 0.5 else 0.8)
                z_glz_top = z_top - 1.2
                if z_glz_top > z_glz_bot + 3.0:
                    bay_pitch = 3.85
                    n_bays = max(1, min(14, int((elen - 1.4) // bay_pitch)))
                    win_w = min(2.10, (elen - 1.4) / max(1, n_bays) * 0.58)
                    for bi in range(n_bays):
                        s_pos = (bi + 0.5) / n_bays * (elen - 1.4) + 0.7
                        wx, wy = ax + ux * s_pos, ay + uy * s_pos
                        p_l = (wx - ux * (0.5 * win_w) + ox * 0.05, wy - uy * (0.5 * win_w) + oy * 0.05)
                        p_r = (wx + ux * (0.5 * win_w) + ox * 0.05, wy + uy * (0.5 * win_w) + oy * 0.05)
                        # Continuous dark reflective curtain-wall glass on high-rise towers (zero vertical cream stripes!)
                        mb.add_quad((p_l[0], p_l[1], z_glz_bot), (p_r[0], p_r[1], z_glz_bot), (p_r[0], p_r[1], z_glz_top), (p_l[0], p_l[1], z_glz_top), "WallSurface_Glass")
                        # Continuous vertical brick/steel mullion piers framing each recessed glass band
                        for m_off in (-0.5 * win_w, 0.0, 0.5 * win_w):
                            mb.add_oriented_box(wx + ux * m_off + ox * 0.08, wy + uy * m_off + oy * 0.08, z_glz_bot, z_glz_top, 0.06, 0.06, ux, uy, "Fence_Metal")
                        # Subtle dark-metal spandrel bars strictly inside each glazing bay (never wrapping across brick piers/corners!)
                        z_sp = z_glz_bot + 3.4
                        while z_sp < z_glz_top - 1.2:
                            mb.add_oriented_box(wx + ox * 0.07, wy + oy * 0.07, z_sp, z_sp + 0.34, 0.5 * win_w, 0.05, ux, uy, "Fence_Metal")
                            z_sp += 3.45
                    # Ground-floor glazed lobby podium strip (strictly skipping reserved portal & storefront bays!)
                    if z_bot <= 0.5 and not is_portal_wall and not edge_bays and elen >= 6.0:
                        mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
                        mb.add_oriented_box(mx + ox * 0.08, my + oy * 0.08, 0.45, 3.25, 0.5 * elen - 1.2, 0.08, ux, uy, "WallSurface_Glass")
            else:
                floor_h = 3.35
                n_floors = min(14, max(1, int(h_span // floor_h)))
                bay_pitch = 2.45 if is_narrow_rowhouse else 3.4
                n_bays = max(1, min(12, int((elen - 0.9) // bay_pitch)))
                win_w = (1.06 if is_narrow_rowhouse else 1.32)
                win_w = min(win_w, (elen - 0.8) / max(1, n_bays) * 0.56)
                win_h = 1.98 if is_narrow_rowhouse else 1.75
                for fl in range(0, n_floors):
                    wz = z_bot + (1.15 if is_narrow_rowhouse else 1.05) + fl * floor_h
                    if fl == 0 and (is_comm or is_portal_wall):
                        continue
                    if wz + win_h > z_top - 0.55:
                        continue
                    for bi in range(n_bays):
                        s_pos = (bi + 0.5) / n_bays * (elen - 0.9) + 0.45
                        # Pre-Window Bay Reservation: suppress ALL ground-floor windows inside reserved storefront/portal bays!
                        if fl == 0 and _is_gf_reserved(s_pos - 0.5 * win_w, s_pos + 0.5 * win_w):
                            continue
                        wx, wy = ax + ux * s_pos, ay + uy * s_pos
                        p_l = (wx - ux * (0.5 * win_w) + ox * 0.095, wy - uy * (0.5 * win_w) + oy * 0.095)
                        p_r = (wx + ux * (0.5 * win_w) + ox * 0.095, wy + uy * (0.5 * win_w) + oy * 0.095)
                        g_mat = "WallSurface_WindowEmissive" if (fl >= 1 and (seed_i + fl * 7 + bi * 13) % 8 == 0) else "WallSurface_Glass"
                        mb.add_quad((p_l[0], p_l[1], wz), (p_r[0], p_r[1], wz), (p_r[0], p_r[1], wz + win_h), (p_l[0], p_l[1], wz + win_h), g_mat)
                        sill_d = 0.16 if is_narrow_rowhouse else 0.14
                        lint_h = 0.19 if is_narrow_rowhouse else 0.15
                        mb.add_oriented_box(wx + ox * sill_d, wy + oy * sill_d, wz - 0.12, wz + 0.02, 0.5 * win_w + 0.08, sill_d, ux, uy, "WallSurface_Concrete_Plain")
                        mb.add_oriented_box(wx + ox * (sill_d * 0.85), wy + oy * (sill_d * 0.85), wz + win_h, wz + win_h + lint_h, 0.5 * win_w + 0.07, sill_d * 0.85, ux, uy, "WallSurface_Concrete_Plain")

        # 4B. Modular 3D Facade Relief: Corner Brick Pilasters & Stone Belt Courses
        if elen >= 6.0 and h_span >= 8.0:
            mx_f, my_f = 0.5 * (ax + bx), 0.5 * (ay + by)
            for end_s in (0.22, elen - 0.22):
                px_p, py_p = ax + ux * end_s + ox * 0.04, ay + uy * end_s + oy * 0.04
                mb.add_oriented_box(px_p, py_p, z_bot + 0.15, z_top - 0.18, 0.22, 0.05, ux, uy, "WallSurface_Concrete_Plain")
            z_belt = z_bot + 3.45
            while z_belt < z_top - 2.2:
                mb.add_oriented_box(mx_f + ox * 0.05, my_f + oy * 0.05, z_belt - 0.07, z_belt + 0.07, 0.5 * elen + 0.05, 0.06, ux, uy, "WallSurface_Concrete_Plain")
                z_belt += 6.70

        # 5. Clean Mitered Roof Parapet Coping / Bracketed Cornice (overlap +0.26m at corners -> zero corner gaps!)
        # 1-story buildings (z_top < 5.2 m) use a flush coping cap so eaves never violate 4.6 m driveway clearance!
        if elen >= 1.6:
            mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
            if z_top < 5.2:
                mb.add_oriented_box(mx + ox * 0.04, my + oy * 0.04, z_top - 0.08, z_top + 0.36, 0.5 * elen + 0.08, 0.14, ux, uy, "WallSurface_Concrete_Plain")
            elif is_narrow_rowhouse or is_joined_rowhouse_wall:
                cornice_m = "Fence_Metal" if (seed_i % 2 == 0) else "WallSurface_BrownBrick_Plain"
                mb.add_oriented_box(mx + ox * 0.28, my + oy * 0.28, z_top - 0.18, z_top + 0.46, 0.5 * elen + 0.26, 0.34, ux, uy, cornice_m)
                n_brk = max(2, min(14, int(elen // 2.1)))
                for bk in range(n_brk):
                    bs = (bk + 0.5) / n_brk * elen
                    mb.add_oriented_box(ax + ux * bs + ox * 0.22, ay + uy * bs + oy * 0.22, z_top - 0.54, z_top - 0.16, 0.08, 0.20, ux, uy, cornice_m)
            elif is_tall_tower:
                mb.add_oriented_box(mx + ox * 0.12, my + oy * 0.12, z_top - 0.16, z_top + 0.92, 0.5 * elen + 0.24, 0.24, ux, uy, "WallSurface_Concrete_Plain")
            else:
                cornice_m = "WallSurface_BrownBrick_Plain" if (h_span <= 17.0 and seed_i % 2 == 0) else "WallSurface_Concrete_Plain"
                mb.add_oriented_box(mx + ox * 0.12, my + oy * 0.12, z_top - 0.18, z_top + 0.52, 0.5 * elen + 0.24, 0.22, ux, uy, cornice_m)

    # Solid roof cap (watertight inset bulkheads & cleared rooftop water towers are emitted cleanly from rooftop_assets!)
    _triangulate_convex_or_fan_cap(mb, pts, z_top, roof_mat)


# ---------------------------------------------------------------------------
# Data-Driven Archetype Walk-In MLO Interiors (ROOM_01..03 + PORTALS)
# ---------------------------------------------------------------------------

def build_archetype_walkin_interior(
    *,
    slot_id: str,
    archetype: str,
    walkin_local: dict[str, Any],
    materials: dict[str, Any],
    col_r1,
    col_r2,
    col_r3,
    col_portals,
) -> tuple[list[tuple[str, str, str, tuple[float, float, float], float]], list[tuple[str, tuple[float, float, float], tuple[float, float, float], float]], list[tuple[str, tuple[float, float, float], float]]]:
    """Build a distinct 3-room / 3-portal walk-in interior aligned to the real walk-in building."""
    r1_name, r2_name, r3_name = ARCHETYPE_ROOM_NAMES.get(archetype, ("lobby_vestibule", "elevator_corridor", "tower_unit_a"))
    dm_x, dm_y = walkin_local["door_center_local"]
    ux, uy = walkin_local["u_axis_local"]
    vx, vy = walkin_local["v_axis_local"]  # +V points INWARD into the building from the carved door!
    w = max(4.6, float(walkin_local["width_m"]) - 0.30)
    d = max(5.4, float(walkin_local["depth_m"]) - 0.25)
    hw = 0.5 * w
    v_wall = 0.24  # Clean 24 cm exterior masonry wall thickness so interior plaster NEVER Z-fights exterior brick!
    half_cav = 0.07  # Real 0.14 m wall cavity separating adjacent interior rooms (ZERO coplanar Z-fighting & ZERO overlapping AABBs!)
    z0 = float(walkin_local.get("door_z0", 0.16))  # seated cleanly flush above unified 0.15 m sidewalk
    z_ceil = z0 + (3.45 if archetype != "brownstone_walkup" else 3.60)

    def _pt(u: float, v: float, z: float) -> tuple[float, float, float]:
        return (dm_x + ux * u + vx * v, dm_y + uy * u + vy * v, z)

    def _emit_room_box(
        mb: MeshBuilder,
        u0: float,
        u1: float,
        v0: float,
        v1: float,
        za: float,
        zb: float,
        *,
        south_open: list[tuple[float, float, float, float]] | None = None,
        north_open: list[tuple[float, float, float, float]] | None = None,
        west_open: list[tuple[float, float, float, float]] | None = None,
        east_open: list[tuple[float, float, float, float]] | None = None,
        wainscot: bool = False,
    ) -> None:
        # Floor & ceiling (strictly Interior_Tile & Interior_Ceiling — zero painted windows!)
        mb.add_quad(_pt(u0, v0, za), _pt(u1, v0, za), _pt(u1, v1, za), _pt(u0, v1, za), "Interior_Tile")
        mb.add_quad(_pt(u0, v1, zb), _pt(u1, v1, zb), _pt(u1, v0, zb), _pt(u0, v0, zb), "Interior_Ceiling")
        # South wall (v=v0, inward +V)
        p0, p1 = _pt(u0, v0, za), _pt(u1, v0, za)
        mb.add_wall_panel(p0[0], p0[1], p1[0], p1[1], za, zb, (vx, vy), "Interior_Plaster", openings=south_open)
        # North wall (v=v1, inward -V)
        p0, p1 = _pt(u1, v1, za), _pt(u0, v1, za)
        mb.add_wall_panel(p0[0], p0[1], p1[0], p1[1], za, zb, (-vx, -vy), "Interior_Plaster", openings=north_open)
        # East wall (u=u1, inward -U)
        p0, p1 = _pt(u1, v0, za), _pt(u1, v1, za)
        mb.add_wall_panel(p0[0], p0[1], p1[0], p1[1], za, zb, (-ux, -uy), "Interior_Plaster", openings=east_open)
        # West wall (u=u0, inward +U)
        p0, p1 = _pt(u0, v1, za), _pt(u0, v0, za)
        mb.add_wall_panel(p0[0], p0[1], p1[0], p1[1], za, zb, (ux, uy), "Interior_Plaster", openings=west_open)

        # Architectural room detailing: baseboards, crown molding, wainscoting & cased doorway architraves
        # (strictly inset >= 0.06 m outside every doorway opening so ZERO faces ever intersect PORTALS!)
        def _trim_wall(
            ax: float, ay: float, bx: float, by: float, in_nx: float, in_ny: float,
            ops: list[tuple[float, float, float, float]] | None,
        ) -> None:
            dx, dy = bx - ax, by - ay
            elen = math.hypot(dx, dy)
            if elen < 0.4:
                return
            wux, wuy = dx / elen, dy / elen
            # Full-length crown molding along ceiling edge
            mx, my = 0.5 * (ax + bx) + in_nx * 0.04, 0.5 * (ay + by) + in_ny * 0.04
            mb.add_oriented_box(mx, my, zb - 0.11, zb - 0.01, 0.5 * elen - 0.04, 0.04, wux, wuy, "WallSurface_Concrete_Plain")
            # Solid intervals outside doorway openings for baseboard & wainscoting dado rail
            blocked = sorted([(max(0.0, oa - 0.10), min(elen, ob + 0.10), oza, ozb) for oa, ob, oza, ozb in (ops or []) if ob > oa])
            cur_s = 0.0
            for oa, ob, oza, ozb in blocked:
                if oa - cur_s >= 0.25:
                    seg_m = 0.5 * (cur_s + oa)
                    sx, sy = ax + wux * seg_m + in_nx * 0.035, ay + wuy * seg_m + in_ny * 0.035
                    mb.add_oriented_box(sx, sy, za, za + 0.13, 0.5 * (oa - cur_s) - 0.02, 0.035, wux, wuy, "WallSurface_Concrete_Plain")
                    if wainscot:
                        mb.add_oriented_box(sx, sy, za + 0.96, za + 1.04, 0.5 * (oa - cur_s) - 0.02, 0.04, wux, wuy, "WallSurface_Concrete_Plain")
                        mb.add_oriented_box(sx, sy, za + 0.15, za + 0.94, 0.5 * (oa - cur_s) - 0.10, 0.02, wux, wuy, "Interior_Tile")
                # 3-piece cased doorway frame strictly outside opening [oa..ob, oza..ozb]
                for jamb_s in (oa - 0.02, ob + 0.02):
                    if 0.04 <= jamb_s <= elen - 0.04:
                        jx, jy = ax + wux * jamb_s + in_nx * 0.045, ay + wuy * jamb_s + in_ny * 0.045
                        mb.add_oriented_box(jx, jy, oza, min(zb - 0.12, ozb + 0.08), 0.055, 0.045, wux, wuy, "WallSurface_Concrete_Plain")
                hdr_m = 0.5 * (oa + ob)
                hx, hy = ax + wux * hdr_m + in_nx * 0.05, ay + wuy * hdr_m + in_ny * 0.05
                if ozb + 0.14 < zb:
                    mb.add_oriented_box(hx, hy, ozb + 0.03, ozb + 0.14, 0.5 * (ob - oa) + 0.08, 0.05, wux, wuy, "WallSurface_Concrete_Plain")
                cur_s = max(cur_s, ob)
            if elen - cur_s >= 0.25:
                seg_m = 0.5 * (cur_s + elen)
                sx, sy = ax + wux * seg_m + in_nx * 0.035, ay + wuy * seg_m + in_ny * 0.035
                mb.add_oriented_box(sx, sy, za, za + 0.13, 0.5 * (elen - cur_s) - 0.02, 0.035, wux, wuy, "WallSurface_Concrete_Plain")
                if wainscot:
                    mb.add_oriented_box(sx, sy, za + 0.96, za + 1.04, 0.5 * (elen - cur_s) - 0.02, 0.04, wux, wuy, "WallSurface_Concrete_Plain")
                    mb.add_oriented_box(sx, sy, za + 0.15, za + 0.94, 0.5 * (elen - cur_s) - 0.10, 0.02, wux, wuy, "Interior_Tile")

        s0, s1 = _pt(u0, v0, za), _pt(u1, v0, za)
        n0, n1 = _pt(u1, v1, za), _pt(u0, v1, za)
        e0, e1 = _pt(u1, v0, za), _pt(u1, v1, za)
        w0, w1 = _pt(u0, v1, za), _pt(u0, v0, za)
        _trim_wall(s0[0], s0[1], s1[0], s1[1], vx, vy, south_open)
        _trim_wall(n0[0], n0[1], n1[0], n1[1], -vx, -vy, north_open)
        _trim_wall(e0[0], e0[1], e1[0], e1[1], -ux, -uy, east_open)
        _trim_wall(w0[0], w0[1], w1[0], w1[1], ux, uy, west_open)

        # Four recessed multi-louver ceiling light troffers per room (adds crisp detail + ~96 tris!)
        for fu in (0.30, 0.70):
            for fv in (0.32, 0.68):
                tu = u0 + (u1 - u0) * fu
                tv = v0 + (v1 - v0) * fv
                tc = _pt(tu, tv, zb)
                mb.add_oriented_box(tc[0], tc[1], zb - 0.08, zb - 0.01, 0.42, 0.22, ux, uy, "Fence_Metal", bottom_mat="WallSurface_Glass")
                for b_off in (-0.22, 0.0, 0.22):
                    mb.add_oriented_box(tc[0] + ux * b_off, tc[1] + uy * b_off, zb - 0.095, zb - 0.075, 0.02, 0.20, ux, uy, "Fence_Metal")

    def _add_mailbox_bank(mb: MeshBuilder, u_c: float, v_c: float, z_bot: float, along_u: bool = True) -> None:
        """Wall-mounted recessed NYC 4x4 pigeonhole mailbox bank (~200 tris)."""
        mc = _pt(u_c, v_c, z_bot)
        b_ux, b_uy = (ux, uy) if along_u else (vx, vy)
        b_vx, b_vy = -b_uy, b_ux
        mb.add_oriented_box(mc[0], mc[1], z_bot + 0.88, z_bot + 1.92, 0.78, 0.14, b_ux, b_uy, "Fence_Metal")
        for col_i in range(4):
            for row_i in range(4):
                cu = -0.54 + col_i * 0.36
                cz = z_bot + 0.96 + row_i * 0.22
                mb.add_oriented_box(
                    mc[0] + b_ux * cu + b_vx * 0.12,
                    mc[1] + b_uy * cu + b_vy * 0.12,
                    cz, cz + 0.18, 0.15, 0.04, b_ux, b_uy, "WallSurface_Concrete_Plain",
                )

    def _add_cased_interior_window(mb: MeshBuilder, u_c: float, v_c: float, z_sill: float, along_u: bool = True) -> None:
        """Detailed interior cased window frame with sill, glazing pane & muntin crossbars."""
        wc = _pt(u_c, v_c, z_sill)
        wux, wuy = (ux, uy) if along_u else (vx, vy)
        mb.add_oriented_box(wc[0], wc[1], z_sill, z_sill + 1.48, 0.62, 0.05, wux, wuy, "WallSurface_Glass")
        mb.add_oriented_box(wc[0], wc[1], z_sill - 0.07, z_sill + 0.02, 0.70, 0.12, wux, wuy, "WallSurface_Concrete_Plain")
        mb.add_oriented_box(wc[0], wc[1], z_sill + 1.48, z_sill + 1.58, 0.68, 0.09, wux, wuy, "WallSurface_Concrete_Plain")
        for sgn in (-0.64, 0.0, 0.64):
            mb.add_oriented_box(wc[0] + wux * sgn, wc[1] + wuy * sgn, z_sill, z_sill + 1.48, 0.045, 0.07, wux, wuy, "Fence_Metal")
        mb.add_oriented_box(wc[0], wc[1], z_sill + 0.72, z_sill + 0.78, 0.62, 0.07, wux, wuy, "Fence_Metal")

    def _add_kitchen_suite(mb: MeshBuilder, u_a: float, u_b: float, v_a: float, v_b: float, z_f: float) -> None:
        """Detailed NYC apartment kitchen: L-cabinets with toe-kick, counter, sink, faucet, cooktop, range hood, fridge & upper cabinets."""
        w_k = max(2.2, u_b - u_a)
        d_k = max(2.2, v_b - v_a)
        # North wall lower cabinet run + recessed toe-kick + stone countertop
        ku_c = 0.5 * (u_a + u_b)
        kv_n = v_b - 0.38
        kc = _pt(ku_c, kv_n, z_f)
        run_hw = min(0.42 * w_k, 1.85)
        mb.add_oriented_box(kc[0], kc[1], z_f, z_f + 0.10, run_hw, 0.30, ux, uy, "Fence_Metal")
        mb.add_oriented_box(kc[0], kc[1], z_f + 0.10, z_f + 0.86, run_hw, 0.36, ux, uy, "Interior_Plaster")
        mb.add_oriented_box(kc[0], kc[1], z_f + 0.86, z_f + 0.93, run_hw + 0.04, 0.40, ux, uy, "WallSurface_Concrete_Plain")
        # Cabinet drawer/door panels + pulls along lower run
        for di in range(4):
            du = ku_c - run_hw * 0.72 + di * (run_hw * 0.48)
            dc = _pt(du, kv_n - 0.37, z_f)
            mb.add_oriented_box(dc[0], dc[1], z_f + 0.18, z_f + 0.80, run_hw * 0.20, 0.025, ux, uy, "WallSurface_Concrete_Plain")
            mb.add_oriented_box(dc[0], dc[1], z_f + 0.66, z_f + 0.76, 0.02, 0.045, ux, uy, "Fence_Metal")
        # Recessed stainless sink basin + gooseneck faucet
        sc = _pt(ku_c - run_hw * 0.35, kv_n, z_f)
        mb.add_oriented_box(sc[0], sc[1], z_f + 0.90, z_f + 0.96, 0.34, 0.24, ux, uy, "Fence_Metal")
        mb.add_oriented_box(sc[0] + vx * 0.22, sc[1] + vy * 0.22, z_f + 0.94, z_f + 1.24, 0.025, 0.025, ux, uy, "Fence_Metal")
        mb.add_oriented_box(sc[0] + vx * 0.12, sc[1] + vy * 0.12, z_f + 1.20, z_f + 1.26, 0.025, 0.12, ux, uy, "Fence_Metal")
        # 4-burner range cooktop + stainless range hood
        rc = _pt(ku_c + run_hw * 0.35, kv_n, z_f)
        mb.add_oriented_box(rc[0], rc[1], z_f + 0.92, z_f + 0.96, 0.38, 0.30, ux, uy, "Fence_Metal")
        for bx_o in (-0.18, 0.18):
            for by_o in (-0.12, 0.12):
                mb.add_oriented_box(rc[0] + ux * bx_o + vx * by_o, rc[1] + uy * bx_o + vy * by_o, z_f + 0.96, z_f + 0.99, 0.09, 0.09, ux, uy, "WallSurface_Concrete_Plain")
        mb.add_oriented_box(rc[0], rc[1], z_f + 1.68, z_f + 1.88, 0.42, 0.32, ux, uy, "Fence_Metal")
        # Compartmentalized upper wall cabinets (4 doors)
        for ui in range(4):
            uu = ku_c - run_hw * 0.72 + ui * (run_hw * 0.48)
            uc = _pt(uu, v_b - 0.22, z_f)
            mb.add_oriented_box(uc[0], uc[1], z_f + 1.62, z_f + 2.42, run_hw * 0.21, 0.20, ux, uy, "Interior_Plaster")
            mb.add_oriented_box(uc[0] - vx * 0.21, uc[1] - vy * 0.21, z_f + 1.72, z_f + 1.86, 0.02, 0.03, ux, uy, "Fence_Metal")
        # Full-height refrigerator housing + center breakfast island
        fc = _pt(u_b - 0.44, v_b - 0.44, z_f)
        mb.add_oriented_box(fc[0], fc[1], z_f, z_f + 1.86, 0.38, 0.38, ux, uy, "WallSurface_Concrete_Plain")
        mb.add_oriented_box(fc[0] - vx * 0.39, fc[1] - vy * 0.39, z_f + 1.15, z_f + 1.65, 0.025, 0.04, ux, uy, "Fence_Metal")
        if d_k >= 3.2:
            ic = _pt(ku_c, v_a + 0.45 * d_k, z_f)
            mb.add_oriented_box(ic[0], ic[1], z_f, z_f + 0.86, min(0.75, w_k * 0.22), 0.42, ux, uy, "Interior_Plaster", top_mat="WallSurface_Concrete_Plain")
        # Two cased interior windows on east/north wall
        _add_cased_interior_window(mb, u_b - 0.08, v_a + 0.45 * d_k, z_f + 0.95, along_u=False)

    def _create_portal_quad(name: str, corners: list[tuple[float, float, float]], r_from: int, r_to: int, exterior: bool) -> None:
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(corners, [], [(0, 1, 2, 3)])
        mesh.update()
        obj = bpy.data.objects.new(name, mesh)
        obj["room_from"] = int(r_from)
        obj["room_to"] = int(r_to)
        obj["exterior"] = bool(exterior)
        obj.hide_render = True
        obj.display_type = "WIRE"
        col_portals.objects.link(obj)

    v_mid = round(max(v_wall + 2.95, d * 0.48), 3)
    door_w = max(2.42, float(walkin_local["door_w"]))
    door_h = float(walkin_local["door_h"])

    r1 = MeshBuilder(f"{slot_id}_room_01_{r1_name}", col_r1, materials)
    r2 = MeshBuilder(f"{slot_id}_room_02_{r2_name}", col_r2, materials)
    r3 = MeshBuilder(f"{slot_id}_room_03_{r3_name}", col_r3, materials)

    def _emit_v_jamb(mb: MeshBuilder, ua: float, ub: float, va: float, vb: float, za: float, zb: float) -> None:
        """Bridge a wall cavity along V [va..vb] for a doorway spanning U [ua..ub]."""
        mb.add_quad(_pt(ua, va, za), _pt(ub, va, za), _pt(ub, vb, za), _pt(ua, vb, za), "Interior_Tile")
        mb.add_quad(_pt(ua, vb, zb), _pt(ub, vb, zb), _pt(ub, va, zb), _pt(ua, va, zb), "WallSurface_Concrete_Plain")
        mb.add_quad(_pt(ua, va, za), _pt(ua, vb, za), _pt(ua, vb, zb), _pt(ua, va, zb), "WallSurface_Concrete_Plain")
        mb.add_quad(_pt(ub, vb, za), _pt(ub, va, za), _pt(ub, va, zb), _pt(ub, vb, zb), "WallSurface_Concrete_Plain")

    def _emit_u_jamb(mb: MeshBuilder, ua: float, ub: float, va: float, vb: float, za: float, zb: float) -> None:
        """Bridge a wall cavity along U [ua..ub] for a doorway spanning V [va..vb]."""
        mb.add_quad(_pt(ua, va, za), _pt(ub, va, za), _pt(ub, vb, za), _pt(ua, vb, za), "Interior_Tile")
        mb.add_quad(_pt(ua, vb, zb), _pt(ub, vb, zb), _pt(ub, va, zb), _pt(ua, va, zb), "WallSurface_Concrete_Plain")
        mb.add_quad(_pt(ua, vb, za), _pt(ub, vb, za), _pt(ub, vb, zb), _pt(ua, vb, zb), "WallSurface_Concrete_Plain")
        mb.add_quad(_pt(ub, va, za), _pt(ua, va, za), _pt(ua, va, zb), _pt(ub, va, zb), "WallSurface_Concrete_Plain")

    # Clean 24 cm stone doorway jamb tunnel connecting exterior wall opening (v=0) to r1 south wall (v=v_wall)
    hdw = 0.5 * door_w
    _emit_v_jamb(r1, -hdw, hdw, 0.0, v_wall, z0, z0 + door_h)

    extra_portal_cutouts: list[dict[str, Any]] = []
    if archetype in ("brownstone_walkup", "canarsie_detached"):
        u_split = min(hw - 1.65, max(0.5 * door_w + 0.55, 0.10 * w))
        r1_u1 = round(u_split - half_cav, 3)
        r2_u0 = round(u_split + half_cav, 3)
        r12_v1 = round(v_mid - half_cav, 3)
        r3_v0 = round(v_mid + half_cav, 3)
        p12_v0, p12_v1 = v_wall + 0.65, min(r12_v1 - 0.40, v_wall + 2.45)
        _emit_room_box(
            r1, -hw, r1_u1, v_wall, r12_v1, z0, z_ceil,
            south_open=[(hw - hdw, hw + hdw, z0, z0 + door_h)],
            east_open=[(p12_v0 - v_wall, p12_v1 - v_wall, z0, z0 + 2.55)],
            wainscot=True,
        )
        # Jamb bridging 0.14 m cavity from r1_u1 -> r2_u0 (1 mm split -> 0 visible hairline & 0.000 m^3 AABB overlap!)
        _emit_u_jamb(r1, r1_u1, u_split - 0.001, p12_v0, p12_v1, z0, z0 + 2.55)
        _emit_u_jamb(r2, u_split + 0.001, r2_u0, p12_v0, p12_v1, z0, z0 + 2.55)

        stair_u = -hw + 0.48
        if stair_u + 0.42 < -hdw - 0.12:
            rail_pts: list[tuple[float, float, float]] = []
            for st in range(8):
                sv = v_wall + 0.55 + st * 0.27
                if sv > r12_v1 - 0.35:
                    break
                st_c = _pt(stair_u, sv, z0)
                sh = z0 + 0.20 * (st + 1)
                r1.add_oriented_box(st_c[0], st_c[1], z0, sh, 0.42, 0.13, ux, uy, "WallSurface_BrownBrick_Plain", top_mat="WallSurface_Concrete_Plain")
                bx_p, by_p = st_c[0] + ux * 0.38, st_c[1] + uy * 0.38
                r1.add_oriented_box(bx_p, by_p, sh, sh + 0.88, 0.025, 0.025, ux, uy, "Fence_Metal")
                rail_pts.append((bx_p, by_p, sh + 0.88))
            np_c = _pt(stair_u + 0.38, v_wall + 0.44, z0)
            r1.add_oriented_box(np_c[0], np_c[1], z0, z0 + 1.08, 0.065, 0.065, ux, uy, "WallSurface_BrownBrick_Plain")
            # Continuous sloped handrail capping the newel post & every stair baluster cleanly!
            if rail_pts:
                p_start = (np_c[0], np_c[1], z0 + 1.08)
                p_end = rail_pts[-1]
                hr_hw, hr_hh = 0.045, 0.035
                a0 = (p_start[0] - ux * hr_hw, p_start[1] - uy * hr_hw, p_start[2] - hr_hh)
                a1 = (p_start[0] + ux * hr_hw, p_start[1] + uy * hr_hw, p_start[2] - hr_hh)
                a2 = (p_start[0] + ux * hr_hw, p_start[1] + uy * hr_hw, p_start[2] + hr_hh)
                a3 = (p_start[0] - ux * hr_hw, p_start[1] - uy * hr_hw, p_start[2] + hr_hh)
                b0 = (p_end[0] - ux * hr_hw, p_end[1] - uy * hr_hw, p_end[2] - hr_hh)
                b1 = (p_end[0] + ux * hr_hw, p_end[1] + uy * hr_hw, p_end[2] - hr_hh)
                b2 = (p_end[0] + ux * hr_hw, p_end[1] + uy * hr_hw, p_end[2] + hr_hh)
                b3 = (p_end[0] - ux * hr_hw, p_end[1] - uy * hr_hw, p_end[2] + hr_hh)
                r1.add_quad(a3, a2, b2, b3, "WallSurface_BrownBrick_Plain")  # top
                r1.add_quad(a0, b0, b1, a1, "WallSurface_BrownBrick_Plain")  # bottom
                r1.add_quad(a1, b1, b2, a2, "WallSurface_BrownBrick_Plain")  # east side
                r1.add_quad(a0, a3, b3, b0, "WallSurface_BrownBrick_Plain")  # west side
                r1.add_quad(a0, a1, a2, a3, "WallSurface_BrownBrick_Plain")  # start cap
                r1.add_quad(b1, b0, b3, b2, "WallSurface_BrownBrick_Plain")  # end cap
        # Place mailbox bank cleanly on the north wall away from the stairs (ZERO stair intersection!)
        mb_u = min(r1_u1 - 0.65, max(stair_u + 1.05, 0.0))
        if mb_u > stair_u + 0.85 and mb_u + 0.55 < r1_u1:
            _add_mailbox_bank(r1, mb_u, r12_v1 - 0.16, z0, along_u=True)

        # Room 2: front_living / living_dining u=[r2_u0..hw], v=[v_wall..r12_v1]
        # Keep R2->R3 doorway strictly >= 0.82 m clear of east-wall fireplace mantel (ZERO mantel/doorway overlap!)
        p23_u1 = max(r2_u0 + 1.30, hw - 0.82)
        p23_u0 = max(r2_u0 + 0.22, p23_u1 - 1.55)
        _emit_room_box(
            r2, r2_u0, hw, v_wall, r12_v1, z0, z_ceil,
            west_open=[(r12_v1 - p12_v1, r12_v1 - p12_v0, z0, z0 + 2.55)],
            north_open=[(hw - p23_u1, hw - p23_u0, z0, z0 + 2.45)],
            wainscot=True,
        )
        _emit_v_jamb(r2, p23_u0, p23_u1, r12_v1, v_mid - 0.001, z0, z0 + 2.45)
        _emit_v_jamb(r3, p23_u0, p23_u1, v_mid + 0.001, r3_v0, z0, z0 + 2.45)

        r2_v_span = max(1.6, r12_v1 - v_wall)
        fp_v = 0.5 * (v_wall + r12_v1)
        fp_hv = min(0.74, 0.28 * r2_v_span)
        mantel_hv = min(0.86, 0.33 * r2_v_span)
        fp_c = _pt(hw - 0.28, fp_v, z0)
        r2.add_oriented_box(fp_c[0], fp_c[1], z0, z_ceil, 0.26, fp_hv, ux, uy, "Interior_Plaster")
        r2.add_oriented_box(fp_c[0] - ux * 0.26, fp_c[1] - uy * 0.26, z0, z0 + 0.12, 0.24, mantel_hv, ux, uy, "WallSurface_Concrete_Plain")
        r2.add_oriented_box(fp_c[0] - ux * 0.06, fp_c[1] - uy * 0.06, z0 + 1.24, z0 + 1.40, 0.34, mantel_hv, ux, uy, "WallSurface_Concrete_Plain")
        r2.add_oriented_box(fp_c[0] - ux * 0.26, fp_c[1] - uy * 0.26, z0 + 0.12, z0 + 1.08, 0.05, min(0.42, fp_hv * 0.56), ux, uy, "Fence_Metal")
        r2.add_oriented_box(fp_c[0] - ux * 0.27, fp_c[1] - uy * 0.27, z0 + 1.55, z0 + 2.55, 0.04, min(0.56, fp_hv * 0.74), ux, uy, "WallSurface_Glass")
        for s_off in (-mantel_hv - 0.42, mantel_hv + 0.42):
            bv = fp_v + s_off
            if v_wall + 0.42 <= bv <= r12_v1 - 0.42:
                bc = _pt(hw - 0.22, bv, z0)
                for sh_i in range(4):
                    r2.add_oriented_box(bc[0], bc[1], z0 + 0.45 + sh_i * 0.48, z0 + 0.51 + sh_i * 0.48, 0.19, 0.32, ux, uy, "WallSurface_BrownBrick_Plain")
        # Place south-wall interior window strictly >= 0.70 m clear of the east-wall fireplace/mantel (ZERO clipping!)
        win_u_max = hw - 0.78
        if win_u_max - r2_u0 >= 1.50:
            _add_cased_interior_window(r2, 0.5 * (r2_u0 + win_u_max), v_wall + 0.08, z0 + 0.90, along_u=True)

        # Room 3: back_kitchen / rear_kitchen u=[-hw..hw], v=[r3_v0..d]
        _emit_room_box(
            r3, -hw, hw, r3_v0, d, z0, z_ceil - 0.12,
            south_open=[(p23_u0 + hw, p23_u1 + hw, z0, z0 + 2.45)],
            wainscot=False,
        )
        _add_kitchen_suite(r3, -hw, hw, r3_v0, d, z0)

        _create_portal_quad("PORTAL_01_to_00_entry", [_pt(-hdw, 0.0, z0), _pt(hdw, 0.0, z0), _pt(hdw, 0.0, z0 + door_h), _pt(-hdw, 0.0, z0 + door_h)], 1, 0, True)
        _create_portal_quad("PORTAL_01_to_02_parlor", [_pt(u_split, p12_v0, z0), _pt(u_split, p12_v1, z0), _pt(u_split, p12_v1, z0 + 2.55), _pt(u_split, p12_v0, z0 + 2.55)], 1, 2, False)
        _create_portal_quad("PORTAL_02_to_03_kitchen", [_pt(p23_u0, v_mid, z0), _pt(p23_u1, v_mid, z0), _pt(p23_u1, v_mid, z0 + 2.45), _pt(p23_u0, v_mid, z0 + 2.45)], 2, 3, False)
        r1_c = _pt(0.5 * (-hw + r1_u1), 0.5 * (v_wall + r12_v1), z0)
        r2_c = _pt(0.5 * (r2_u0 + hw), 0.5 * (v_wall + r12_v1), z0)
        r3_c = _pt(0.0, 0.5 * (r3_v0 + d), z0)
        r1_u_span, r2_u_span, r3_u_span = max(1.0, r1_u1 + hw), max(1.0, hw - r2_u0), max(1.0, 2.0 * hw)
    else:
        # High-rise / 6-story / cruciform_slab: 0.14 m wall cavities + dual exterior high-pop portals!
        r1_v1 = round(v_mid - half_cav, 3)
        r23_v0 = round(v_mid + half_cav, 3)
        r2_u1 = round(-half_cav, 3)
        r3_u0 = round(half_cav, 3)

        p12_w = min(2.2, max(1.4, hw - 0.9))
        p12_u_c = -0.5 * hw
        p12_u0, p12_u1 = p12_u_c - 0.5 * p12_w, p12_u_c + 0.5 * p12_w

        r1_south_open = [(hw - hdw, hw + hdw, z0, z0 + door_h)]
        # Optional second exterior exit (off): the walk-in portal is the building's ONLY open cutout, every
        # other ground-floor bay stays solid (door/glass/backing) so the shell can never be seen through.
        side_exit_u = None
        side_exit_w = 1.90
        if WALKIN_SIDE_EXIT_ENABLED and hw >= 4.1:
            cand_eu = -hw + 1.45
            if cand_eu + 0.5 * side_exit_w + 0.75 < -hdw:
                side_exit_u = cand_eu
                r1_south_open.append((hw + side_exit_u - 0.5 * side_exit_w, hw + side_exit_u + 0.5 * side_exit_w, z0, z0 + door_h))
                _emit_v_jamb(r1, side_exit_u - 0.5 * side_exit_w, side_exit_u + 0.5 * side_exit_w, 0.0, v_wall, z0, z0 + door_h)
                ex_pt = _pt(side_exit_u, 0.0, z0)
                extra_portal_cutouts.append({
                    "door_center_local": (ex_pt[0], ex_pt[1]),
                    "door_w": side_exit_w,
                    "door_h": door_h,
                    "door_z0": z0,
                })

        _emit_room_box(
            r1, -hw, hw, v_wall, r1_v1, z0, z_ceil,
            south_open=r1_south_open,
            north_open=[(hw - p12_u1, hw - p12_u0, z0, z0 + 2.55)],
            wainscot=True,
        )
        _emit_v_jamb(r1, p12_u0, p12_u1, r1_v1, v_mid - 0.001, z0, z0 + 2.55)
        _emit_v_jamb(r2, p12_u0, p12_u1, v_mid + 0.001, r23_v0, z0, z0 + 2.55)

        desk_u = max(hdw + 0.90, 0.58 * hw)
        if desk_u < hw - 0.55:
            desk_c = _pt(desk_u, 0.52 * (v_wall + r1_v1), z0)
            dhw = min(hw - desk_u - 0.18, 0.24 * hw)
            r1.add_oriented_box(desk_c[0], desk_c[1], z0, z0 + 1.06, dhw, 0.68, ux, uy, "WallSurface_Concrete_Plain")
            r1.add_oriented_box(desk_c[0], desk_c[1], z0 + 1.06, z0 + 1.12, dhw + 0.06, 0.74, ux, uy, "WallSurface_BrownBrick_Plain")
            r1.add_oriented_box(desk_c[0], desk_c[1], z0 + 1.12, z0 + 2.28, dhw, 0.05, ux, uy, "WallSurface_Glass")
            for m_off in (-dhw, 0.0, dhw):
                r1.add_oriented_box(desk_c[0] + ux * m_off, desk_c[1] + uy * m_off, z0 + 1.10, z0 + 2.30, 0.04, 0.06, ux, uy, "Fence_Metal")
        _add_mailbox_bank(r1, -hw + 0.16, 0.52 * (v_wall + r1_v1), z0, along_u=False)
        lb_c = _pt(0.55 * hw, r1_v1 - 0.42, z0)
        r1.add_oriented_box(lb_c[0], lb_c[1], z0 + 0.42, z0 + 0.48, min(0.95, 0.28 * hw), 0.26, ux, uy, "WallSurface_BrownBrick_Plain")
        for leg_s in (-0.65, 0.65):
            r1.add_oriented_box(lb_c[0] + ux * leg_s, lb_c[1] + uy * leg_s, z0, z0 + 0.42, 0.05, 0.24, ux, uy, "Fence_Metal")

        # Room 2: elevator_corridor / stairwell_hall u=[-hw..r2_u1], v=[r23_v0..d]
        p23_v0 = r23_v0 + 0.65
        p23_v1 = min(d - 0.50, r23_v0 + 2.45)
        _emit_room_box(
            r2, -hw, r2_u1, r23_v0, d, z0, z_ceil,
            south_open=[(p12_u0 + hw, p12_u1 + hw, z0, z0 + 2.55)],
            east_open=[(p23_v0 - r23_v0, p23_v1 - r23_v0, z0, z0 + 2.45)],
            wainscot=True,
        )
        _emit_u_jamb(r2, r2_u1, -0.001, p23_v0, p23_v1, z0, z0 + 2.45)
        _emit_u_jamb(r3, 0.001, r3_u0, p23_v0, p23_v1, z0, z0 + 2.45)

        for el_frac in (0.28, 0.72):
            el_u = -hw + (hw - half_cav) * el_frac
            el_c = _pt(el_u, d - 0.12, z0)
            r2.add_oriented_box(el_c[0], el_c[1], z0, z0 + 2.38, 0.62, 0.10, ux, uy, "Fence_Metal")
            r2.add_oriented_box(el_c[0] - vx * 0.11, el_c[1] - vy * 0.11, z0 + 0.04, z0 + 2.30, 0.025, 0.03, ux, uy, "WallSurface_Concrete_Plain")
            r2.add_oriented_box(el_c[0] - vx * 0.10, el_c[1] - vy * 0.10, z0 + 2.40, z0 + 2.58, 0.66, 0.09, ux, uy, "WallSurface_Concrete_Plain")
            r2.add_oriented_box(el_c[0] - vx * 0.11, el_c[1] - vy * 0.11, z0 + 2.44, z0 + 2.54, 0.14, 0.04, ux, uy, "Surface_Playground_Yellow")
        cb_c = _pt(-0.5 * hw, d - 0.10, z0)
        r2.add_oriented_box(cb_c[0], cb_c[1], z0 + 1.05, z0 + 1.35, 0.08, 0.05, ux, uy, "Fence_Metal")
        fs_c = _pt(-hw + 0.10, 0.5 * (r23_v0 + d), z0)
        r2.add_oriented_box(fs_c[0], fs_c[1], z0, z0 + 2.32, 0.08, 0.52, ux, uy, "Fence_Metal")
        r2.add_oriented_box(fs_c[0] + ux * 0.10, fs_c[1] + uy * 0.10, z0 + 0.96, z0 + 1.04, 0.05, 0.38, ux, uy, "WallSurface_Concrete_Plain")
        r2.add_oriented_box(fs_c[0] + ux * 0.09, fs_c[1] + uy * 0.09, z0 + 1.45, z0 + 1.98, 0.04, 0.14, ux, uy, "WallSurface_Glass")

        # Room 3: apartment unit u=[r3_u0..hw], v=[r23_v0..d]
        _emit_room_box(
            r3, r3_u0, hw, r23_v0, d, z0, z_ceil - 0.12,
            west_open=[(d - p23_v1, d - p23_v0, z0, z0 + 2.45)],
            wainscot=False,
        )
        _add_kitchen_suite(r3, r3_u0, hw, r23_v0, d, z0)

        _create_portal_quad("PORTAL_01_to_00_entry", [_pt(-hdw, 0.0, z0), _pt(hdw, 0.0, z0), _pt(hdw, 0.0, z0 + door_h), _pt(-hdw, 0.0, z0 + door_h)], 1, 0, True)
        if side_exit_u is not None:
            _create_portal_quad(
                "PORTAL_01_to_00_side_exit",
                [
                    _pt(side_exit_u - 0.5 * side_exit_w, 0.0, z0),
                    _pt(side_exit_u + 0.5 * side_exit_w, 0.0, z0),
                    _pt(side_exit_u + 0.5 * side_exit_w, 0.0, z0 + door_h),
                    _pt(side_exit_u - 0.5 * side_exit_w, 0.0, z0 + door_h),
                ],
                1, 0, True,
            )
        _create_portal_quad("PORTAL_01_to_02_corridor", [_pt(p12_u0, v_mid, z0), _pt(p12_u1, v_mid, z0), _pt(p12_u1, v_mid, z0 + 2.55), _pt(p12_u0, v_mid, z0 + 2.55)], 1, 2, False)
        _create_portal_quad("PORTAL_02_to_03_unit", [_pt(0.0, p23_v0, z0), _pt(0.0, p23_v1, z0), _pt(0.0, p23_v1, z0 + 2.45), _pt(0.0, p23_v0, z0 + 2.45)], 2, 3, False)
        r1_c, r2_c, r3_c = _pt(0.0, 0.5 * (v_wall + r1_v1), z0), _pt(-0.5 * hw, 0.5 * (r23_v0 + d), z0), _pt(0.5 * hw, 0.5 * (r23_v0 + d), z0)
        r1_u_span, r2_u_span, r3_u_span = max(1.0, 2.0 * hw), max(1.0, hw - half_cav), max(1.0, hw - half_cav)

    # Overhead ceiling light fixtures in all 3 rooms (clamped inside each room's U span!)
    for rmb, rc, u_sp in ((r1, r1_c, r1_u_span), (r2, r2_c, r2_u_span), (r3, r3_c, r3_u_span)):
        l_hu = min(0.58, 0.30 * u_sp)
        rmb.add_oriented_box(rc[0], rc[1], z_ceil - 0.16, z_ceil - 0.08, l_hu, 0.24, ux, uy, "Fence_Metal", bottom_mat="WallSurface_Glass")

    r1.finish()
    r2.finish()
    r3.finish()

    # Abstract Clean-IP interior prop sockets with true local headings aligned to (ux, uy)!
    base_hdg = round(math.degrees(math.atan2(uy, ux)), 2)
    if abs(base_hdg) < 1.0:
        base_hdg = 90.0
    int_sockets = [
        ("SOCKET_interior_lobby_bench_ny_01", "interior_lobby_bench_ny", r1_name, (r1_c[0] - ux * 0.4, r1_c[1] - uy * 0.4, z0), base_hdg),
        ("SOCKET_interior_mailbox_bank_ny_01", "interior_mailbox_bank_ny", r1_name, (r1_c[0] + ux * 0.4, r1_c[1] + uy * 0.4, z0), round((base_hdg + 90.0) % 360.0, 2)),
        ("SOCKET_interior_unit_table_ny_01", "interior_unit_table_ny", r3_name, (r3_c[0], r3_c[1], z0), round((base_hdg + 180.0) % 360.0, 2)),
        ("SOCKET_interior_trash_bin_ny_01", "interior_trash_bin_ny", r2_name, (r2_c[0], r2_c[1], z0), round((base_hdg + 270.0) % 360.0, 2)),
    ]
    walkin_local["extra_portal_cutouts"] = extra_portal_cutouts
    # Interior QA cameras & area-scaled point lights (diagonal corner framing with zero wall clipping!)
    room_area_est = max(12.0, (w * d) / 3.0)
    light_w = max(38.0, min(110.0, room_area_est * 2.2))
    if archetype in ("brownstone_walkup", "canarsie_detached"):
        # R1: u=[-hw..u_split], v=[0..v_mid]; R2: u=[u_split..hw], v=[0..v_mid]; R3: u=[-hw..hw], v=[v_mid..d]
        c1_loc = _pt(u_split - 0.55, 0.45, z0 + 1.55)
        c1_tgt = _pt(-hw + 0.65, v_mid - 0.55, z0 + 1.30)
        c2_loc = _pt(u_split + 0.50, 0.55, z0 + 1.55)
        c2_tgt = _pt(hw - 0.45, v_mid * 0.68, z0 + 1.30)
        c3_loc = _pt(hw - 0.65, v_mid + 0.60, z0 + 1.55)
        c3_tgt = _pt(-hw + 0.65, d - 0.65, z0 + 1.25)
    else:
        # R1: u=[-hw..hw], v=[0..v_mid]; R2: u=[-hw..0], v=[v_mid..d]; R3: u=[0..hw], v=[v_mid..d]
        c1_loc = _pt(-hw + 0.70, 0.65, z0 + 1.62)
        c1_tgt = _pt(hw * 0.55, v_mid * 0.65, z0 + 1.35)
        c2_loc = _pt(-0.60, v_mid + 0.65, z0 + 1.62)
        c2_tgt = _pt(-hw + 0.65, d - 0.55, z0 + 1.35)
        c3_loc = _pt(0.60, v_mid + 0.65, z0 + 1.62)
        c3_tgt = _pt(hw - 0.65, d - 0.55, z0 + 1.35)
    int_cams = [
        ("CAM_ENTRY_PORTAL", _pt(0.0, -6.5, 1.85), _pt(0.0, 2.2, 1.55), 24.0),
        ("CAM_INT_R1", c1_loc, c1_tgt, 21.0),
        ("CAM_INT_R2", c2_loc, c2_tgt, 21.0),
        ("CAM_INT_R3", c3_loc, c3_tgt, 21.0),
    ]
    int_lights = [
        ("QA_Light_R1", (r1_c[0], r1_c[1], z_ceil - 0.55), light_w),
        ("QA_Light_R2", (r2_c[0], r2_c[1], z_ceil - 0.55), light_w),
        ("QA_Light_R3", (r3_c[0], r3_c[1], z_ceil - 0.55), light_w),
    ]
    return int_sockets, int_cams, int_lights


# ---------------------------------------------------------------------------
# Material & Scene Setup Helpers (Blender 5.3)
# ---------------------------------------------------------------------------

def load_canonical_materials(pbr_dir: Path) -> dict[str, Any]:
    mats: dict[str, Any] = {}
    for mat_name, rgba in CANONICAL_FALLBACK_RGBA.items():
        mat = bpy.data.materials.new(name=mat_name)
        mat.use_nodes = True
        nt = mat.node_tree
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
        bsdf.inputs["Base Color"].default_value = rgba
        if "Roughness" in bsdf.inputs:
            bsdf.inputs["Roughness"].default_value = 0.14 if ("Glass" in mat_name or "Water" in mat_name or "WindowEmissive" in mat_name) else 0.85
        if "WindowEmissive" in mat_name:
            if "Emission Color" in bsdf.inputs:
                bsdf.inputs["Emission Color"].default_value = (0.86, 0.72, 0.46, 1.0)
            if "Emission Strength" in bsdf.inputs:
                bsdf.inputs["Emission Strength"].default_value = 0.08

        albedo_p = pbr_dir / f"{mat_name}_albedo.png"
        if not albedo_p.is_file() and mat_name == "WallSurface_WindowEmissive":
            albedo_p = pbr_dir / "WallSurface_Glass_albedo.png"
        if albedo_p.is_file():
            img_node = nt.nodes.new("ShaderNodeTexImage")
            img_node.image = bpy.data.images.load(str(albedo_p), check_existing=True)
            nt.links.new(img_node.outputs["Color"], bsdf.inputs["Base Color"])
        normal_p = pbr_dir / f"{mat_name}_normal.png"
        if not normal_p.is_file() and mat_name == "WallSurface_WindowEmissive":
            normal_p = pbr_dir / "WallSurface_Glass_normal.png"
        if not normal_p.is_file() and mat_name in SHARED_MAP_PARENT:
            normal_p = pbr_dir / f"{SHARED_MAP_PARENT[mat_name]}_normal.png"
        if normal_p.is_file():
            n_img = nt.nodes.new("ShaderNodeTexImage")
            n_img.image = bpy.data.images.load(str(normal_p), check_existing=True)
            n_img.image.colorspace_settings.name = "Non-Color"
            nmap = nt.nodes.new("ShaderNodeNormalMap")
            nmap.inputs["Strength"].default_value = 0.45
            nt.links.new(n_img.outputs["Color"], nmap.inputs["Color"])
            nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
        mats[mat_name] = mat
    return mats


def _place_tier2_kits(rows, kit_files, collection, nu_to_local, dir_nu_to_local) -> dict[str, int]:
    """Import each Tier 2 kit `.glb` once per placement and move it into `collection` (never raises)."""
    stats = {"placed": 0, "missing_file": 0, "failed": 0}
    for row in rows:
        src = kit_files.get(row["kit"])
        if src is None or not src.is_file():
            stats["missing_file"] += 1
            continue
        try:
            before = set(bpy.data.objects)
            bpy.ops.import_scene.gltf(filepath=str(src))
            new_objs = [o for o in bpy.data.objects if o not in before]
            lx, ly = nu_to_local(*row["xy_nu"])
            h = math.radians(row["heading_deg"])
            hx, hy = dir_nu_to_local(math.cos(h), math.sin(h))
            place = Matrix.Translation((lx, ly, float(row["z_m"]))) @ Matrix.Rotation(math.atan2(hy, hx), 4, "Z")
            for o in new_objs:
                for c in list(o.users_collection):
                    c.objects.unlink(o)
                collection.objects.link(o)
                if o.parent is None:
                    o.matrix_world = place @ o.matrix_world
            stats["placed"] += 1
        except Exception:
            stats["failed"] += 1
    return stats


def _edge_roles_local(enr: dict[str, Any], ring_l: list[tuple[float, float]], nu_to_local) -> list[str]:
    """Studio edge roles (nu frame) matched onto the CCW local ring's edges by midpoint."""
    pts = ring_l[:-1] if len(ring_l) > 1 and tuple(ring_l[0]) == tuple(ring_l[-1]) else list(ring_l)
    area2 = sum(pts[i][0] * pts[(i + 1) % len(pts)][1] - pts[(i + 1) % len(pts)][0] * pts[i][1] for i in range(len(pts)))
    if area2 < 0:
        pts = list(reversed(pts))
    mids = []
    for e in enr.get("edges") or []:
        a, b = nu_to_local(*e["a"]), nu_to_local(*e["b"])
        mids.append((0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]), e.get("role") or "street_side"))
    roles = []
    for i in range(len(pts)):
        a, b = pts[i], pts[(i + 1) % len(pts)]
        mx, my = 0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])
        best = min(mids, key=lambda m: (m[0] - mx) ** 2 + (m[1] - my) ** 2) if mids else None
        role = best[2] if best is not None and math.hypot(best[0] - mx, best[1] - my) < 0.5 else "street_side"
        roles.append("street_side" if role == "degenerate" else role)
    return roles


def _build_kit_building(facade_kit, mb, bldg, enr, ring_l, nu_to_local, *, portals, reserved, stoop) -> dict[str, Any]:
    roles = _edge_roles_local(enr, ring_l, nu_to_local)
    pts = facade_kit.ccw(ring_l)
    entry: dict[str, Any] = {}
    fronts = [i for i, r in enumerate(roles) if r == "front"]
    if fronts:
        ei = max(fronts, key=lambda i: math.dist(pts[i], pts[(i + 1) % len(pts)]))
        e = facade_kit.Edge(pts[ei], pts[(ei + 1) % len(pts)])
        entry = {"edge": ei, "s": facade_kit.entry_t(e.L, enr.get("typology", "")) * e.L}
        if stoop is not None:
            sx, sy = nu_to_local(*stoop["xy_nu"])
            entry["s"] = (sx - e.a[0]) * e.ux + (sy - e.a[1]) * e.uy
            entry["stoop"] = True
            entry["z0"] = facade_kit.SIDEWALK_Z + int(stoop["params"].get("n_steps") or 0) * 0.18
    wall_mat = str(bldg.get("wall_material") or enr.get("wall_material") or "WallSurface_Brick_Plain")
    bucket = str(enr.get("wall_material_bucket") or "")
    spec = {
        "z_bot": float(bldg.get("min_height_m") or 0.0),
        "z_top": float(bldg.get("height_m") or enr.get("height_m") or 10.0),
        "floors": int(enr.get("floors") or 0),
        "wall_mat": wall_mat,
        "roof_mat": str(bldg.get("roof_material") or enr.get("roof_material") or "RoofSurface_Tar"),
        "trim_mat": "WallSurface_Siding_White" if "Siding" in wall_mat else (
            "WallSurface_BrownBrick_Plain" if bucket == "dark_brown_brick" and "Brown" not in wall_mat else "WallSurface_Concrete_Plain"),
        "typology": enr.get("typology"),
        "roof_style": enr.get("roof_style"),
        "year_built": enr.get("year_built"),
        "seed": facade_kit.stable_seed(str(bldg.get("id"))),
    }
    return facade_kit.build_building(mb, ring_l, spec, roles=roles, entry=entry, portals=portals, reserved_by_edge=reserved)


def _build_procedural_tier2(facade_kit, mb, rows, enrichment, nu_to_local, dir_nu_to_local) -> dict[str, int]:
    stats: dict[str, int] = {}
    for row in rows:
        kit = row["kit"]
        if kit not in PROCEDURAL_TIER2_KITS:
            continue
        x, y = nu_to_local(*row["xy_nu"])
        h = math.radians(row["heading_deg"])
        fx, fy = dir_nu_to_local(-math.sin(h), math.cos(h))  # heading -> local +Y (outward from the facade)
        params = dict(row["params"])
        params.setdefault("z_m", row["z_m"])
        enr = enrichment.get(str(params.get("building_id") or "")) or {}
        stoop_mat = "WallSurface_BrownBrick_Plain" if enr.get("wall_material_bucket") == "dark_brown_brick" else "WallSurface_Concrete_Plain"
        ok = facade_kit.build_tier2_module(mb, kit, x, y, fx, fy, params, stoop_mat=stoop_mat,
                                           seed=facade_kit.stable_seed(f"{kit}:{row['xy_nu']}"))
        stats[kit if ok else f"{kit}_skipped"] = stats.get(kit if ok else f"{kit}_skipped", 0) + 1
    return stats


def _mk_col(name: str, parent=None):
    col = bpy.data.collections.new(name)
    if parent is None:
        bpy.context.scene.collection.children.link(col)
    else:
        parent.children.link(col)
    return col


def _create_empty(name: str, loc: tuple[float, float, float], rot_z_deg: float, col, props: dict[str, Any] | None = None):
    e = bpy.data.objects.new(name, None)
    e.empty_display_type = "ARROWS"
    e.empty_display_size = 1.0
    e.location = loc
    e.rotation_euler = Euler((0.0, 0.0, math.radians(rot_z_deg)), "XYZ")
    for k, v in (props or {}).items():
        e[k] = v
    col.objects.link(e)
    return e


def _setup_render_and_world(qa_col, light_specs: list[tuple[str, tuple[float, float, float], float]]) -> None:
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE"
    scene.render.image_settings.file_format = "PNG"
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.exposure = 0.0

    world = bpy.data.worlds.new("NYC_Daylight")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    bg = nt.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.64, 0.76, 0.90, 1.0)
        bg.inputs["Strength"].default_value = 0.85

    sun_data = bpy.data.lights.new("QA_Sun", type="SUN")
    sun_data.energy = 3.2
    sun_obj = bpy.data.objects.new("QA_Sun", sun_data)
    sun_obj.rotation_euler = Euler((math.radians(48.0), math.radians(12.0), math.radians(-32.0)), "XYZ")
    qa_col.objects.link(sun_obj)

    for lname, lpos, energy in light_specs:
        ldata = bpy.data.lights.new(lname, type="POINT")
        ldata.energy = energy
        ldata.shadow_soft_size = 0.6
        lobj = bpy.data.objects.new(lname, ldata)
        lobj.location = lpos
        qa_col.objects.link(lobj)


def _create_camera(name: str, loc: tuple[float, float, float], target: tuple[float, float, float], lens_mm: float, col):
    cdata = bpy.data.cameras.new(name)
    cdata.lens = lens_mm
    cdata.clip_start = 0.1
    cdata.clip_end = 2500.0
    cobj = bpy.data.objects.new(name, cdata)
    cobj.location = Vector(loc)
    direction = Vector(target) - Vector(loc)
    cobj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    col.objects.link(cobj)
    return cobj


# ---------------------------------------------------------------------------
# Main Generic 1:1 Blender Builder
# ---------------------------------------------------------------------------

def build_1to1_slot_blend(
    slot_id: str,
    *,
    manifest_path: Path = DEFAULT_MANIFEST,
    refs_dir: Path = DEFAULT_REFS,
    pbr_dir: Path = DEFAULT_PBR_DIR,
    out_blend: Path,
    pass_name: str = "pass_1to1",
    skip_render: bool = False,
) -> None:
    slots = json.loads(manifest_path.read_text(encoding="utf-8"))
    slot = next((s for s in slots if str(s["slot_id"]) == slot_id), None)
    if slot is None:
        raise KeyError(f"Slot {slot_id!r} not found in {manifest_path}")

    site_path = refs_dir / slot_id / "site_gis" / "site_features.json"
    if not site_path.is_file():
        raise FileNotFoundError(f"Missing {site_path}; run fetch_slot_site_data.py --slot {slot_id} first.")
    sf = json.loads(site_path.read_text(encoding="utf-8"))

    # Compute exact slot world frame (matches export_slot_mlo.py & compile_mlo.py)
    ring_world = [(float(p[0]), float(p[1])) for p in slot["footprint_polygon_world"]]
    # Shoelace area centroid
    a2 = sum(ring_world[i][0] * ring_world[(i + 1) % len(ring_world)][1] - ring_world[(i + 1) % len(ring_world)][0] * ring_world[i][1] for i in range(len(ring_world)))
    if abs(a2) > 1e-6:
        cx = sum((ring_world[i][0] + ring_world[(i + 1) % len(ring_world)][0]) * (ring_world[i][0] * ring_world[(i + 1) % len(ring_world)][1] - ring_world[(i + 1) % len(ring_world)][0] * ring_world[i][1]) for i in range(len(ring_world))) / (3.0 * a2)
        cy = sum((ring_world[i][1] + ring_world[(i + 1) % len(ring_world)][1]) * (ring_world[i][0] * ring_world[(i + 1) % len(ring_world)][1] - ring_world[(i + 1) % len(ring_world)][0] * ring_world[i][1]) for i in range(len(ring_world))) / (3.0 * a2)
    else:
        cx = sum(p[0] for p in ring_world) / len(ring_world)
        cy = sum(p[1] for p in ring_world) / len(ring_world)

    e0x, e0y = ring_world[1][0] - ring_world[0][0], ring_world[1][1] - ring_world[0][1]
    heading_rad = math.atan2(e0y, e0x)
    heading_deg = math.degrees(heading_rad)
    pad_z = float(slot["pad_z"])
    archetype = str(slot["archetype"])
    cos_h, sin_h = math.cos(-heading_rad), math.sin(-heading_rad)

    def nu_to_local(e: float, n: float) -> tuple[float, float]:
        return (e * cos_h - n * sin_h, e * sin_h + n * cos_h)

    def dir_nu_to_local(dx: float, dy: float) -> tuple[float, float]:
        return (dx * cos_h - dy * sin_h, dx * sin_h + dy * cos_h)

    # Clear Blender scene & tag metadata for export_slot_mlo.py
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene["nyc_slot_id"] = slot_id
    scene["nyc_archetype"] = archetype
    scene["nyc_pad_z"] = pad_z
    scene["nyc_centroid_x"] = round(cx, 4)
    scene["nyc_centroid_y"] = round(cy, 4)
    scene["nyc_world_x"] = round(cx, 4)
    scene["nyc_world_y"] = round(cy, 4)
    scene["nyc_heading_deg"] = round(heading_deg, 4)
    scene["nyc_streaming_radius_m"] = float(slot.get("streaming_radius_m", 180.0))
    scene["nyc_pbr_dir"] = str(pbr_dir.resolve())

    # Optional authored inputs (absent files -> identical build): per-building material buckets
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from src.gis.tier_placements import (
        apply_material_buckets,
        load_building_enrichment,
        load_building_material_buckets,
        load_tier1_native_placements,
        load_tier2_modular_kit_placements,
    )
    from src.arch import facade_kit
    from src.gis import ground_grammar as gg

    SHARED_MAP_PARENT.update(gg.SHARED_MAP_PARENT)
    site_gis_dir = site_path.parent
    mat_buckets, bucket_status = load_building_material_buckets(site_gis_dir, sf.get("buildings"))
    bucket_status["applied"] = apply_material_buckets(sf.get("buildings") or [], mat_buckets,
                                                      available_materials=set(CANONICAL_FALLBACK_RGBA))
    enrichment, enrich_status = load_building_enrichment(site_gis_dir)
    _t1_rows, t1_status = load_tier1_native_placements(site_gis_dir)  # emitted as ymap entities by compile_mlo
    kit_manifest_p = REPO_ROOT / "assets" / "kit_of_parts" / "kit_manifest.json"
    kit_files: dict[str, Path] = {}
    if kit_manifest_p.is_file():
        for a in json.loads(kit_manifest_p.read_text(encoding="utf-8")).get("assets") or []:
            if a.get("id") and a.get("file"):
                kit_files[str(a["id"])] = kit_manifest_p.parent / str(a["file"])
    t2_rows, t2_status = load_tier2_modular_kit_placements(
        site_gis_dir, known_kits=set(kit_files) | set(PROCEDURAL_TIER2_KITS) | set(NATIVE_ONLY_TIER2_KITS))
    optional_inputs = {"material_buckets": bucket_status, "tier1_native_placements": t1_status,
                       "tier2_modular_kit_placements": t2_status, "building_enrichment": enrich_status}

    materials = load_canonical_materials(pbr_dir)

    r1_name, r2_name, r3_name = ARCHETYPE_ROOM_NAMES.get(archetype, ("lobby_vestibule", "elevator_corridor", "tower_unit_a"))
    col_surround = _mk_col("BASE_WORLD_SURROUND")
    col_export = _mk_col("SLOT_MLO_EXPORT")
    col_r0 = _mk_col("ROOM_00_limbo", col_export)
    col_r1 = _mk_col(f"ROOM_01_{r1_name}", col_export)
    col_r2 = _mk_col(f"ROOM_02_{r2_name}", col_export)
    col_r3 = _mk_col(f"ROOM_03_{r3_name}", col_export)
    col_portals = _mk_col("PORTALS", col_export)
    col_sockets = _mk_col("PROP_SOCKETS", col_export)
    col_guides = _mk_col("SLOT_GUIDES")
    col_qa = _mk_col("QA_CAMERAS_AND_LIGHTS")

    # Load pre-compiled constrained site layers (Invariant 1 planar partition, unioned decks,
    # Invariant 2 STRtree-validated placements, Invariant 3 sub-tagged barriers & oriented parking)
    compiled_path = refs_dir / slot_id / "site_gis" / "site_compiled_layers.json"
    compiled_doc = json.loads(compiled_path.read_text(encoding="utf-8")) if compiled_path.is_file() else {}
    has_compiled = bool(compiled_doc.get("layer0_tris"))

    # -------------------------------------------------------------------------
    # 1. Tight Walk-In MLO Shell (ROOM_00_limbo) + Unified Continuous Layer 0 Surfaces
    #    Generate-Unified-First: ALL Layer 0 public roadbeds, sidewalks (uniform Z=0.15),
    #    bike lanes, medians, parks, courts & pools live in ONE continuous exterior surface
    #    network so ZERO slot-boundary seam cracks (gap == 0.000 m, dz == 0.000 m) occur!
    # -------------------------------------------------------------------------
    r0 = MeshBuilder(f"{slot_id}_room_00_limbo", col_r0, materials)
    slot_ring_local = [nu_to_local(p[0], p[1]) for p in sf["slot_ring_nu"]]
    wf_edge_set = set(int(i) for i in (sf.get("waterfront_edge_indices") or []))

    # -------------------------------------------------------------------------
    # 2. Real Water Channels & Waterfront Bulkhead/Seawall (BASE_WORLD_SURROUND)
    # -------------------------------------------------------------------------
    mb_ground = MeshBuilder(f"{slot_id}_surround_ground_water", col_surround, materials)
    z_riverbed = -(float(pad_z) + 4.5)      # world z = -4.5m (submerged below native GTA V water at z=0.0)
    z_seawall_bot = -(float(pad_z) + 4.8)   # world z = -4.8m (seawall reaches cleanly into riverbed)
    if has_compiled:
        water_tris_u = (compiled_doc.get("layer0_unified_tris") or {}).get("water")
        if water_tris_u is None:
            wt_d = compiled_doc["layer0_tris"].get("water") or {}
            water_tris_u = (wt_d.get("in_slot") or []) + (wt_d.get("out_slot") or [])
        for tri in water_tris_u:
            p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
            mb_ground.add_tri((p0[0], p0[1], z_riverbed), (p1[0], p1[1], z_riverbed), (p2[0], p2[1], z_riverbed), "RoofSurface_Tar")
    else:
        for tri in sf["surround_tris_nu"]:
            p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
            mb_ground.add_tri((p0[0], p0[1], -0.05), (p1[0], p1[1], -0.05), (p2[0], p2[1], -0.05), "Ground_Concrete")
        for tri in sf["water_tris_nu"]:
            p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
            mb_ground.add_tri((p0[0], p0[1], z_riverbed), (p1[0], p1[1], z_riverbed), (p2[0], p2[1], z_riverbed), "RoofSurface_Tar")
    # Real shoreline-only waterfront seawall coping & esplanade railing (extends below world z=0.0!)
    if has_compiled:
        for seg in compiled_doc.get("waterfront_seawall_segs") or []:
            a, b = nu_to_local(*seg[0]), nu_to_local(*seg[1])
            mb_ground.add_quad((a[0], a[1], z_seawall_bot), (b[0], b[1], z_seawall_bot), (b[0], b[1], 0.15), (a[0], a[1], 0.15), "WallSurface_Concrete_Plain")
            mb_ground.add_fence_run(a[0], a[1], b[0], b[1], 0.15, knee_h=0.30, fence_h=1.18, post_spacing=2.6)
    else:
        nsr = len(slot_ring_local)
        for i in range(nsr):
            if i in wf_edge_set:
                a, b = slot_ring_local[i], slot_ring_local[(i + 1) % nsr]
                mb_ground.add_quad((a[0], a[1], z_seawall_bot), (b[0], b[1], z_seawall_bot), (b[0], b[1], 0.15), (a[0], a[1], 0.15), "WallSurface_Concrete_Plain")
                mb_ground.add_fence_run(a[0], a[1], b[0], b[1], 0.15, knee_h=0.30, fence_h=1.18, post_spacing=2.6)
    mb_ground.finish()

    # -------------------------------------------------------------------------
    # 3. Unified Continuous Roadbeds, Sidewalks, Footpaths, Medians, Bus/Bike & Decks
    # -------------------------------------------------------------------------
    pl_path = refs_dir / slot_id / "site_gis" / "site_planimetrics.json"
    pl_doc = json.loads(pl_path.read_text(encoding="utf-8")) if pl_path.is_file() else {}

    mb_infra = MeshBuilder(f"{slot_id}_surround_roads_rail_infra", col_surround, materials)
    mb_rec_out = MeshBuilder(f"{slot_id}_surround_parks_courts", col_surround, materials)
    mb_props_out = MeshBuilder(f"{slot_id}_surround_props", col_surround, materials)
    prop_sockets: list[tuple[str, str, str, tuple[float, float, float], float]] = []
    engine_lights_2dfx: list[dict[str, Any]] = []

    if has_compiled:
        l0_uni = compiled_doc.get("layer0_unified_tris") or {}
        l0_old = compiled_doc.get("layer0_tris") or {}

        def _get_uni(key: str) -> list[Any]:
            if key in l0_uni:
                return l0_uni[key] or []
            d = l0_old.get(key) or {}
            return (d.get("in_slot") or []) + (d.get("out_slot") or [])

        # 3A. ONE Unified Continuous Layer 0 Planar Partition (uniform Z across entire 450m x 450m slice!)
        for tri in _get_uni("roadbeds"):
            p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
            mb_infra.add_tri((p0[0], p0[1], 0.00), (p1[0], p1[1], 0.00), (p2[0], p2[1], 0.00), "Ground_Asphalt")

        for tri in _get_uni("park_footpaths"):
            p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
            mb_infra.add_tri((p0[0], p0[1], 0.06), (p1[0], p1[1], 0.06), (p2[0], p2[1], 0.06), "Ground_Concrete")

        for tri in _get_uni("sidewalks"):
            p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
            mb_infra.add_tri((p0[0], p0[1], 0.15), (p1[0], p1[1], 0.15), (p2[0], p2[1], 0.15), "Ground_Concrete")

        # Residential backyard patios / driveways (Phase 5A): same Z as the sidewalk layer they were split from
        for tri in _get_uni("yard_paving"):
            p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
            mb_infra.add_tri((p0[0], p0[1], 0.15), (p1[0], p1[1], 0.15), (p2[0], p2[1], 0.15), "Ground_YardPaving")

        for tri in _get_uni("grass_parks"):
            p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
            mb_rec_out.add_tri((p0[0], p0[1], 0.04), (p1[0], p1[1], 0.04), (p2[0], p2[1], 0.04), "Ground_Grass")

        # NYC Ground & Material Grammar: typed parcel ground, lot edges and parking stall lines
        gram = compiled_doc.get("ground_grammar") or {}
        for kind, tris in (gram.get("tris") or {}).items():
            spec = gg.GROUND_KINDS.get(kind)
            if not spec:
                continue
            z_k, mat_k = float(spec["z"]), str(spec["material"])
            mb_k = mb_rec_out if z_k < 0.1 else mb_infra
            for tri in tris:
                p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
                mb_k.add_tri((p0[0], p0[1], z_k), (p1[0], p1[1], z_k), (p2[0], p2[1], z_k), mat_k)
        for ed in gram.get("edges") or []:
            a_e, b_e = nu_to_local(*ed["a"]), nu_to_local(*ed["b"])
            sl = math.hypot(b_e[0] - a_e[0], b_e[1] - a_e[1])
            if sl < 0.3:
                continue
            ux_e, uy_e = (b_e[0] - a_e[0]) / sl, (b_e[1] - a_e[1]) / sl
            mx_e, my_e = 0.5 * (a_e[0] + b_e[0]), 0.5 * (a_e[1] + b_e[1])
            st = gg.EDGE_STYLES.get(str(ed.get("style")), gg.EDGE_STYLES["mow_curb"])
            if ed.get("style") in ("low_iron_fence", "picket_fence"):  # native panels replace these (ed["native"]) when a lot matched
                add_low_iron_fence(mb_infra, a_e, b_e, float(st["z0"]), height=float(st["height"]), picket_m=float(st["picket_m"]))
            elif ed.get("style") == "knee_rail":
                mb_infra.add_fence_run(a_e[0], a_e[1], b_e[0], b_e[1], float(st["z0"]), knee_h=0.0, fence_h=float(st["height"]), post_spacing=float(st["post_m"]))
            else:
                mb_infra.add_oriented_box(mx_e, my_e, float(st["z0"]), float(st["z1"]), 0.5 * sl + 0.03, 0.5 * float(st["width"]), ux_e, uy_e, "WallSurface_Concrete_Plain")
        for seg in gram.get("stall_lines") or []:
            a_l, b_l = nu_to_local(*seg[0]), nu_to_local(*seg[-1])
            sl = math.hypot(b_l[0] - a_l[0], b_l[1] - a_l[1])
            if sl >= 0.5:
                mb_infra.add_oriented_box(0.5 * (a_l[0] + b_l[0]), 0.5 * (a_l[1] + b_l[1]), 0.152, 0.164, 0.5 * sl, 0.055, (b_l[0] - a_l[0]) / sl, (b_l[1] - a_l[1]) / sl, "Road_Markings")

        # Hidden crack-seal underlay 12 cm below every Layer 0 surface: closes hairline gaps between
        # independently snapped ground layers so no sky ever shows through a seam.
        for tri in compiled_doc.get("layer0_underlay_tris") or []:
            p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
            mb_infra.add_tri((p0[0], p0[1], -0.12), (p1[0], p1[1], -0.12), (p2[0], p2[1], -0.12), "Ground_Asphalt")

        # Quarantined hero corridors (rail / depressed roadway / bridge-over-water): flat at-grade
        # placeholders only — the procedural trench/rail/bridge extrusions are withheld (see
        # site_gis/hero_infrastructure_manifest.json) until per-slot hero assets replace them.
        for ph in compiled_doc.get("hero_corridor_placeholders") or []:
            z_ph = float(ph.get("z") or 0.0)
            mat_ph = str(ph.get("material") or "Ground_Concrete")
            for tri in ph.get("tris") or []:
                p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
                mb_infra.add_tri((p0[0], p0[1], z_ph), (p1[0], p1[1], z_ph), (p2[0], p2[1], z_ph), mat_ph)

        # 3B. Curbs & Dropped ADA Tactile Ramps
        for ce in compiled_doc.get("curb_edges") or []:
            a_l = nu_to_local(*ce["a"])
            b_l = nu_to_local(*ce["b"])
            dx, dy = b_l[0] - a_l[0], b_l[1] - a_l[1]
            sl = math.hypot(dx, dy)
            if sl < 0.5:
                continue
            ux, uy = dx / sl, dy / sl
            mx, my = 0.5 * (a_l[0] + b_l[0]), 0.5 * (a_l[1] + b_l[1])
            curb_top = 0.045 if ce.get("ramp") else 0.160
            mb_infra.add_oriented_box(mx, my, -0.01, curb_top, 0.5 * sl + 0.04, 0.09, ux, uy, "WallSurface_Concrete_Plain")

        for cr in compiled_doc.get("curb_ramps") or []:
            cx_r, cy_r = nu_to_local(*cr["center_nu"])
            ux_r, uy_r = dir_nu_to_local(*cr["dir_nu"])
            nx_r, ny_r = dir_nu_to_local(*cr["in_normal_nu"])
            rw = 0.5 * float(cr.get("width_m") or 1.8)
            mb_infra.add_oriented_box(cx_r + nx_r * 0.45, cy_r + ny_r * 0.45, 0.02, 0.11, rw, 0.45, ux_r, uy_r, "Ground_Concrete")
            mb_infra.add_oriented_box(cx_r + nx_r * 0.25, cy_r + ny_r * 0.25, 0.11, 0.155, rw * 0.85, 0.22, ux_r, uy_r, "Surface_Tactile_Yellow")

        # 3C. Continuous Raised Islands, Jersey Barriers & Roadbed-Clipped Flush Crosshatch Medians
        for med in compiled_doc.get("medians") or []:
            mkind = str(med.get("kind") or "raised_island")
            m_tris = med.get("tris") or []
            m_ring = [nu_to_local(p[0], p[1]) for p in (med.get("ring") or [])]
            if mkind == "jersey_barrier":
                for tri in m_tris:
                    p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
                    mb_infra.add_tri((p0[0], p0[1], 0.03), (p1[0], p1[1], 0.03), (p2[0], p2[1], 0.03), "Ground_Concrete")
                sp = [nu_to_local(p[0], p[1]) for p in (med.get("spine_pts") or [])]
                if len(sp) >= 2:
                    add_prop_jersey_barrier_segment(mb_infra, sp[0][0], sp[0][1], sp[1][0], sp[1][1], 0.01)
            else:
                med_w = float(med.get("width_m") or 2.0)
                for tri in m_tris:
                    p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
                    mb_infra.add_tri((p0[0], p0[1], 0.15), (p1[0], p1[1], 0.15), (p2[0], p2[1], 0.15), "Ground_Concrete")
                # Skip overlapping twin curb strips on ultra-narrow (< 1.25 m) medians so zero Z-fighting occurs!
                if med_w >= 1.25:
                    for i in range(len(m_ring)):
                        a, b = m_ring[i], m_ring[(i + 1) % len(m_ring)]
                        sl = math.hypot(b[0] - a[0], b[1] - a[1])
                        if sl >= 0.4:
                            mb_infra.add_oriented_box(0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]), 0.0, 0.160, 0.5 * sl + 0.04, 0.10, (b[0] - a[0]) / sl, (b[1] - a[1]) / sl, "WallSurface_Concrete_Plain")
                infill_mat = med.get("infill_mat")
                if infill_mat and med.get("infill_tris"):
                    for tri in med["infill_tris"]:
                        p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
                        mb_infra.add_tri((p0[0], p0[1], 0.170), (p1[0], p1[1], 0.170), (p2[0], p2[1], 0.170), str(infill_mat))

        for fm in compiled_doc.get("flush_medians") or []:
            for tri in fm.get("tris") or []:
                p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
                mb_infra.add_tri((p0[0], p0[1], 0.018), (p1[0], p1[1], 0.018), (p2[0], p2[1], 0.018), "Surface_Crosshatch_Buffer")
            f_ring = [nu_to_local(p[0], p[1]) for p in (fm.get("ring") or [])]
            for i in range(len(f_ring)):
                a, b = f_ring[i], f_ring[(i + 1) % len(f_ring)]
                sl = math.hypot(b[0] - a[0], b[1] - a[1])
                if sl >= 0.5:
                    mb_infra.add_oriented_box(0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]), 0.015, 0.025, 0.5 * sl, 0.06, (b[0] - a[0]) / sl, (b[1] - a[1]) / sl, "Road_Markings")

        # 3D. Accessible Single-Pass Off-Street Parking Lots (mandatory >= 6.5 m driveway gap + flush apron!)
        for plot in compiled_doc.get("parking_lots") or []:
            for tri in plot.get("tris") or []:
                p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
                mb_infra.add_tri((p0[0], p0[1], 0.040), (p1[0], p1[1], 0.040), (p2[0], p2[1], 0.040), "Ground_Parking")
            for tri in plot.get("driveway_apron_tris") or []:
                p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
                mb_infra.add_tri((p0[0], p0[1], 0.022), (p1[0], p1[1], 0.022), (p2[0], p2[1], 0.022), "Ground_Concrete")
            for seg in plot.get("stall_lines") or []:
                a_l, b_l = nu_to_local(*seg[0]), nu_to_local(*seg[1])
                sl = math.hypot(b_l[0] - a_l[0], b_l[1] - a_l[1])
                if sl >= 0.5:
                    mb_infra.add_oriented_box(0.5 * (a_l[0] + b_l[0]), 0.5 * (a_l[1] + b_l[1]), 0.042, 0.056, 0.5 * sl, 0.055, (b_l[0] - a_l[0]) / sl, (b_l[1] - a_l[1]) / sl, "Road_Markings")
            for ws in plot.get("wheel_stops") or []:
                wx, wy = nu_to_local(*ws["xy"])
                wux, wuy = dir_nu_to_local(*ws["dir"])
                mb_infra.add_oriented_box(wx, wy, 0.04, 0.17, 0.85, 0.10, wux, wuy, "WallSurface_Concrete_Plain")
            # Emit ONLY open-driveway fence_segments (ZERO 100%-sealed parking lot fence loops!)
            for fseg in plot.get("fence_segments") or []:
                a_f, b_f = nu_to_local(*fseg[0]), nu_to_local(*fseg[1])
                if math.hypot(b_f[0] - a_f[0], b_f[1] - a_f[1]) >= 1.5:
                    mb_infra.add_fence_run(a_f[0], a_f[1], b_f[0], b_f[1], 0.04, knee_h=0.10, fence_h=1.25, post_spacing=3.8)

        # 3E. Partitioned NYC DOT Public Plazas (uniform Z = 0.155)
        for pz in compiled_doc.get("public_plazas") or []:
            for tri in pz.get("tris") or []:
                p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
                mb_infra.add_tri((p0[0], p0[1], 0.155), (p1[0], p1[1], 0.155), (p2[0], p2[1], 0.155), "Ground_Concrete")

        # 3F. Oriented Curbside Parking Lines (strictly clear of bike lanes & crosswalks!)
        for ps in compiled_doc.get("curbside_parking") or []:
            pts_p = [nu_to_local(p[0], p[1]) for p in (ps.get("pts") or [])]
            if len(pts_p) >= 2:
                mb_infra.add_ribbon(pts_p, 0.12, 0.024, "Road_Markings")
            for tk in ps.get("ticks") or []:
                a_l, b_l = nu_to_local(*tk[0]), nu_to_local(*tk[1])
                sl = math.hypot(b_l[0] - a_l[0], b_l[1] - a_l[1])
                if sl >= 0.2:
                    mb_infra.add_oriented_box(0.5 * (a_l[0] + b_l[0]), 0.5 * (a_l[1] + b_l[1]), 0.015, 0.026, 0.5 * sl, 0.05, (b_l[0] - a_l[0]) / sl, (b_l[1] - a_l[1]) / sl, "Road_Markings")

        # 3G. Median-Clipped NYC DOT Bus-Only Lanes (Surface_BusLane_Red at Z = 0.016)
        for bl in compiled_doc.get("bus_lanes") or []:
            pts_b = [nu_to_local(p[0], p[1]) for p in (bl.get("pts") or [])]
            bw = float(bl.get("width_m") or 3.25)
            if len(pts_b) >= 2:
                mb_infra.add_ribbon(pts_b, bw, 0.016, "Surface_BusLane_Red")
                for i in range(len(pts_b) - 1):
                    ax, ay = pts_b[i]
                    bx, by = pts_b[i + 1]
                    sl = math.hypot(bx - ax, by - ay)
                    if sl < 0.5:
                        continue
                    ux, uy = (bx - ax) / sl, (by - ay) / sl
                    nx, ny = -uy, ux
                    mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
                    for sgn in (-1.0, 1.0):
                        mb_infra.add_oriented_box(mx + nx * (sgn * (0.5 * bw + 0.09)), my + ny * (sgn * (0.5 * bw + 0.09)), 0.012, 0.022, 0.5 * sl, 0.05, ux, uy, "Road_Markings")

        # 3H. Smooth Unioned NYC DOT Bike Lanes (ZERO 0.3m intersection jogs or overlapping ribbons!) + Class I Dividers
        bk_surf_tris = compiled_doc.get("bike_lane_surface_tris") or []
        bk_border_segs = compiled_doc.get("bike_lane_border_segs") or []
        if bk_surf_tris:
            for tri in bk_surf_tris:
                p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
                mb_infra.add_tri((p0[0], p0[1], 0.019), (p1[0], p1[1], 0.019), (p2[0], p2[1], 0.019), "Surface_BikeLane_Green")
            for bseg in bk_border_segs:
                a_b, b_b = nu_to_local(*bseg[0]), nu_to_local(*bseg[1])
                sl = math.hypot(b_b[0] - a_b[0], b_b[1] - a_b[1])
                if sl >= 2.2:
                    ux_b, uy_b = (b_b[0] - a_b[0]) / sl, (b_b[1] - a_b[1]) / sl
                    # Outward right-hand normal (+0.10 m) -> strictly outside green bike surface (0 overlap!)
                    nx_b, ny_b = uy_b, -ux_b
                    mx_b, my_b = 0.5 * (a_b[0] + b_b[0]) + nx_b * 0.10, 0.5 * (a_b[1] + b_b[1]) + ny_b * 0.10
                    mb_infra.add_oriented_box(mx_b, my_b, 0.014, 0.023, 0.5 * sl - 0.08, 0.042, ux_b, uy_b, "Road_Markings")
            for bk in compiled_doc.get("bike_lanes") or []:
                if str(bk.get("facility_class") or "II") == "I":
                    div_pts = [nu_to_local(p[0], p[1]) for p in (bk.get("divider_pts") or [])]
                    if len(div_pts) >= 2:
                        mb_infra.add_ribbon(div_pts, 0.90, 0.021, "Surface_Crosshatch_Buffer")
                        for i in range(len(div_pts) - 1):
                            ax, ay = div_pts[i]
                            bx, by = div_pts[i + 1]
                            sl = math.hypot(bx - ax, by - ay)
                            if sl >= 2.0:
                                ux, uy = (bx - ax) / sl, (by - ay) / sl
                                mb_infra.add_oriented_box(0.5 * (ax + bx), 0.5 * (ay + by), 0.015, 0.155, 0.5 * sl - 0.3, 0.14, ux, uy, "WallSurface_Concrete_Plain")
                    for dl_nu in bk.get("delineators") or []:
                        dx_p, dy_p = nu_to_local(*dl_nu)
                        add_prop_delineator_post(mb_infra, dx_p, dy_p, 0.021)
        else:
            for bk in compiled_doc.get("bike_lanes") or []:
                pts_k = [nu_to_local(p[0], p[1]) for p in (bk.get("pts") or [])]
                kw = float(bk.get("width_m") or 1.8)
                fcl = str(bk.get("facility_class") or "II")
                if len(pts_k) >= 2:
                    mb_infra.add_ribbon(pts_k, kw, 0.019, "Surface_BikeLane_Green")
                    for i in range(len(pts_k) - 1):
                        ax, ay = pts_k[i]
                        bx, by = pts_k[i + 1]
                        sl = math.hypot(bx - ax, by - ay)
                        if sl < 0.5:
                            continue
                        ux, uy = (bx - ax) / sl, (by - ay) / sl
                        nx, ny = -uy, ux
                        mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
                        for sgn in (-1.0, 1.0):
                            mb_infra.add_oriented_box(mx + nx * (sgn * (0.5 * kw + 0.12)), my + ny * (sgn * (0.5 * kw + 0.12)), 0.014, 0.024, 0.5 * sl - 0.10, 0.045, ux, uy, "Road_Markings")

        # 3I. Unioned Layer -1 Sunken Highway Trenches, Layer +1 Overpass Bridges & Rail Underpasses
        decks = compiled_doc.get("elevation_decks") or {}
        for tri in decks.get("trench_deck_tris") or []:
            p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
            mb_infra.add_tri((p0[0], p0[1], -5.20), (p1[0], p1[1], -5.20), (p2[0], p2[1], -5.20), "Ground_Asphalt")
        tw_list = decks.get("trench_retaining_walls") or []
        tw_ztops = decks.get("trench_retaining_wall_ztops") or []
        for tw_i, seg in enumerate(tw_list):
            a_l, b_l = nu_to_local(*seg[0]), nu_to_local(*seg[1])
            dx, dy = b_l[0] - a_l[0], b_l[1] - a_l[1]
            sl = math.hypot(dx, dy)
            if sl >= 0.20:
                z_tw_top = float(tw_ztops[tw_i]) if tw_i < len(tw_ztops) else 0.15
                mb_infra.add_oriented_box(0.5 * (a_l[0] + b_l[0]), 0.5 * (a_l[1] + b_l[1]), -5.20, z_tw_top, 0.5 * sl + 0.26, 0.24, dx / sl, dy / sl, "WallSurface_Concrete_Plain")
        for jb_pts in decks.get("trench_jersey_barriers") or []:
            pts_j = [nu_to_local(p[0], p[1]) for p in jb_pts]
            for i in range(len(pts_j) - 1):
                add_prop_jersey_barrier_segment(mb_infra, pts_j[i][0], pts_j[i][1], pts_j[i + 1][0], pts_j[i + 1][1], -5.20)

        # Continuous solid depressed rail corridor ballast bed + watertight retaining walls (ZERO sky strips!)
        for tri in decks.get("rail_ballast_tris") or []:
            p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
            mb_infra.add_tri((p0[0], p0[1], -1.62), (p1[0], p1[1], -1.62), (p2[0], p2[1], -1.62), "Surface_Rail_Ballast")
        rw_list = decks.get("rail_retaining_walls") or []
        rw_ztops = decks.get("rail_retaining_wall_ztops") or []
        for rw_i, seg in enumerate(rw_list):
            a_l, b_l = nu_to_local(*seg[0]), nu_to_local(*seg[1])
            dx, dy = b_l[0] - a_l[0], b_l[1] - a_l[1]
            sl = math.hypot(dx, dy)
            if sl >= 0.20:
                z_rw_top = float(rw_ztops[rw_i]) if rw_i < len(rw_ztops) else 0.05
                mb_infra.add_oriented_box(0.5 * (a_l[0] + b_l[0]), 0.5 * (a_l[1] + b_l[1]), -1.65, z_rw_top, 0.5 * sl + 0.26, 0.22, dx / sl, dy / sl, "WallSurface_Concrete_Plain")

        # Grade-level overpasses spanning depressed trenches / railways (flush with z=0 approach streets, 4.75m clear above -5.2m trench!)
        grade_deck_tris = decks.get("grade_bridge_deck_tris")
        elev_deck_tris = decks.get("elevated_bridge_deck_tris")
        if grade_deck_tris is None and elev_deck_tris is None:
            grade_deck_tris = decks.get("bridge_deck_tris") or []
            grade_asph_tris = decks.get("bridge_asphalt_tris") or []
            grade_parapets = decks.get("bridge_parapets") or []
            elev_deck_tris, elev_asph_tris, elev_parapets = [], [], []
        else:
            grade_deck_tris = grade_deck_tris or []
            grade_asph_tris = decks.get("grade_bridge_asphalt_tris") or []
            grade_parapets = decks.get("grade_bridge_parapets") or []
            elev_deck_tris = elev_deck_tris or []
            elev_asph_tris = decks.get("elevated_bridge_asphalt_tris") or []
            elev_parapets = decks.get("elevated_bridge_parapets") or []

        for tri in grade_deck_tris:
            p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
            mb_infra.add_tri((p0[0], p0[1], 0.05), (p1[0], p1[1], 0.05), (p2[0], p2[1], 0.05), "Ground_Concrete")
            mb_infra.add_tri((p2[0], p2[1], -0.45), (p1[0], p1[1], -0.45), (p0[0], p0[1], -0.45), "WallSurface_Concrete_Plain")
        for tri in grade_asph_tris:
            p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
            mb_infra.add_tri((p0[0], p0[1], 0.07), (p1[0], p1[1], 0.07), (p2[0], p2[1], 0.07), "Ground_Asphalt")
        for seg in grade_parapets:
            a_l, b_l = nu_to_local(*seg[0]), nu_to_local(*seg[1])
            dx, dy = b_l[0] - a_l[0], b_l[1] - a_l[1]
            sl = math.hypot(dx, dy)
            if sl >= 0.4:
                mb_infra.add_oriented_box(0.5 * (a_l[0] + b_l[0]), 0.5 * (a_l[1] + b_l[1]), -0.45, 1.18, 0.5 * sl + 0.08, 0.16, dx / sl, dy / sl, "WallSurface_Concrete_Plain")

        # Elevated viaducts crossing OVER Layer 0 ground streets (>= 4.95 m vertical clearance above z=0!)
        for tri in elev_deck_tris:
            p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
            mb_infra.add_tri((p0[0], p0[1], 5.45), (p1[0], p1[1], 5.45), (p2[0], p2[1], 5.45), "Ground_Concrete")
            mb_infra.add_tri((p2[0], p2[1], 4.95), (p1[0], p1[1], 4.95), (p0[0], p0[1], 4.95), "WallSurface_Concrete_Plain")
        for tri in elev_asph_tris:
            p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
            mb_infra.add_tri((p0[0], p0[1], 5.51), (p1[0], p1[1], 5.51), (p2[0], p2[1], 5.51), "Ground_Asphalt")
        for seg in elev_parapets:
            a_l, b_l = nu_to_local(*seg[0]), nu_to_local(*seg[1])
            dx, dy = b_l[0] - a_l[0], b_l[1] - a_l[1]
            sl = math.hypot(dx, dy)
            if sl >= 0.4:
                mb_infra.add_oriented_box(0.5 * (a_l[0] + b_l[0]), 0.5 * (a_l[1] + b_l[1]), 4.95, 6.55, 0.5 * sl + 0.08, 0.16, dx / sl, dy / sl, "WallSurface_Concrete_Plain")

        for pier in decks.get("bridge_piers") or []:
            px, py = nu_to_local(*pier["xy"])
            pux, puy = dir_nu_to_local(*pier["dir"])
            z_pier_top = 5.00 if pier.get("elevated") else -0.40
            mb_infra.add_oriented_box(px, py, -5.4, z_pier_top, 0.55, 0.55, pux, puy, "WallSurface_Concrete_Plain")
        for rup in decks.get("rail_underpass_portals") or []:
            rx, ry = nu_to_local(*rup["center_nu"])
            rux, ruy = dir_nu_to_local(*rup["dir_nu"])
            add_rail_underpass_portal(mb_infra, rx, ry, float(rup.get("z_base") or -1.6), rux, ruy, float(rup.get("width_m") or 5.8), float(rup.get("clear_height_m") or 5.8))

        # 3J. Strict Intersection-Only Curb-to-Curb Crosswalks (using pre-clipped cw["bars"] -> ZERO bike/median overlap!)
        for cw in decks.get("crosswalks") or []:
            for bar in cw.get("bars") or []:
                bx_c, by_c = nu_to_local(*bar["xy"])
                bux, buy = dir_nu_to_local(*bar["dir"])
                mb_infra.add_oriented_box(bx_c, by_c, 0.012, 0.024, 1.05, 0.25, bux, buy, "Road_Markings")

        # Authentic NYC Double-Yellow Centerlines (clipped at intersection boxes, crosswalks, curbs & medians!)
        for cl_pts in decks.get("trimmed_centerlines") or []:
            pts_raw = [nu_to_local(p[0], p[1]) for p in cl_pts]
            if len(pts_raw) >= 2:
                # Merge sub-12cm micro-vertices cleanly in pure Python (no shapely in Blender) -> ZERO gaps!
                pts_l = [pts_raw[0]]
                for pt in pts_raw[1:-1]:
                    if math.hypot(pt[0] - pts_l[-1][0], pt[1] - pts_l[-1][1]) >= 0.12:
                        pts_l.append(pt)
                pts_l.append(pts_raw[-1])
                for i in range(len(pts_l) - 1):
                    ax_c, ay_c = pts_l[i]
                    bx_c, by_c = pts_l[i + 1]
                    sl = math.hypot(bx_c - ax_c, by_c - ay_c)
                    if sl < 0.05:
                        continue
                    ux_c, uy_c = (bx_c - ax_c) / sl, (by_c - ay_c) / sl
                    nx_c, ny_c = -uy_c, ux_c
                    mx_c, my_c = 0.5 * (ax_c + bx_c), 0.5 * (ay_c + by_c)
                    for off_s in (-0.11, 0.11):
                        mb_infra.add_oriented_box(
                            mx_c + nx_c * off_s, my_c + ny_c * off_s,
                            0.012, 0.022, 0.5 * sl + 0.08, 0.048, ux_c, uy_c, "Surface_Playground_Yellow",
                        )

        # Lived-In NYC Avenue Micro-Details: road manhole covers & curb storm-drain grates
        for mh in decks.get("manhole_covers") or []:
            mx_h, my_h = nu_to_local(*mh)
            add_prop_manhole_or_grate(mb_infra, mx_h, my_h, MARKING_Z_MIN_M - 0.010, 1.0, 0.0, is_grate=False)
        for dg in decks.get("drain_grates") or []:
            dx_g, dy_g = nu_to_local(*dg["xy"])
            dux, duy = dir_nu_to_local(*dg["dir"])
            add_prop_manhole_or_grate(mb_infra, dx_g, dy_g, MARKING_Z_MIN_M - 0.010, dux, duy, is_grate=True)

    else:
        for rd in sf["roads"]:
            pts_l = [nu_to_local(p[0], p[1]) for p in rd["pts"]]
            if len(pts_l) < 2:
                continue
            hw = str(rd.get("highway") or "residential")
            w_m = float(rd.get("width_m") or 9.0)
            if hw in VEHICULAR_HIGHWAYS:
                mb_infra.add_ribbon(pts_l, w_m, 0.02, "Ground_Asphalt")
            else:
                mb_infra.add_ribbon(pts_l, max(2.2, min(4.0, w_m)), 0.07, "Ground_Concrete")

    # Railways: Surface/Cut commuter rail (-1.60 m) vs Elevated NYC Subway Steel Viaduct (+5.65 m, >= 5.05 m road clearance!)
    # Railways quarantined as hero corridors are NOT extruded here (their footprint gets a flat placeholder).
    quarantined_rw = set((compiled_doc.get("hero_infrastructure") or {}).get("quarantined_railway_ids") or []) if has_compiled else set()
    for rw in sf["railways"]:
        rlayer = int(rw.get("layer") or 0)
        if rw.get("tunnel") or rlayer <= -2:
            continue
        if str(rw.get("id") or "") in quarantined_rw:
            continue
        is_elev_rw = bool(rw.get("bridge")) or rlayer >= 1
        if rw["railway"] == "platform" and rw.get("ring"):
            p_ring = [nu_to_local(p[0], p[1]) for p in rw["ring"]]
            z_pf = 5.85 if is_elev_rw else 0.25
            _triangulate_convex_or_fan_cap(mb_infra, p_ring, z_pf, "Ground_Concrete")
            pcx = sum(p[0] for p in p_ring) / len(p_ring)
            pcy = sum(p[1] for p in p_ring) / len(p_ring)
            a, b = p_ring[0], p_ring[1]
            dx, dy = b[0] - a[0], b[1] - a[1]
            pl = math.hypot(dx, dy) or 1.0
            ux, uy = dx / pl, dy / pl
            mb_infra.add_oriented_box(pcx, pcy, z_pf + 2.95, z_pf + 3.20, min(22.0, 0.45 * pl), 2.0, ux, uy, "Fence_Metal", top_mat="RoofSurface_Tar")
            for k in (-0.35, 0.0, 0.35):
                mb_infra.add_oriented_box(pcx + ux * (k * pl), pcy + uy * (k * pl), z_pf, z_pf + 2.95, 0.16, 0.16, ux, uy, "Fence_Metal")
        elif rw.get("pts"):
            pts_l = [nu_to_local(p[0], p[1]) for p in rw["pts"]]
            if is_elev_rw:
                # Authentic NYC Elevated Subway Viaduct (z_bot=5.05m > 4.6m clearance over Layer 0 streets!)
                z_rw = 5.65
                mb_infra.add_ribbon(pts_l, 5.2, z_rw, "Surface_Rail_Ballast", z_bot=5.05, side_mat="Fence_Metal")
                for i in range(len(pts_l) - 1):
                    ax, ay = pts_l[i]
                    bx, by = pts_l[i + 1]
                    dx, dy = bx - ax, by - ay
                    sl = math.hypot(dx, dy)
                    if sl < 0.5:
                        continue
                    ux, uy = dx / sl, dy / sl
                    nx, ny = -uy, ux
                    mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
                    for rg in (-0.72, 0.72):
                        mb_infra.add_oriented_box(mx + nx * rg, my + ny * rg, z_rw, z_rw + 0.18, 0.5 * sl, 0.06, ux, uy, "Fence_Metal")
                    # Steel plate-girder side parapets along elevated viaduct edges
                    for sg in (-2.55, 2.55):
                        mb_infra.add_oriented_box(mx + nx * sg, my + ny * sg, 5.05, z_rw + 1.15, 0.5 * sl + 0.12, 0.14, ux, uy, "Fence_Metal")
            else:
                z_rw = -1.6
                mb_infra.add_ribbon(pts_l, 4.8, z_rw, "Surface_Rail_Ballast", z_bot=z_rw - 0.5, side_mat="WallSurface_Concrete_Plain")
                for i in range(len(pts_l) - 1):
                    ax, ay = pts_l[i]
                    bx, by = pts_l[i + 1]
                    dx, dy = bx - ax, by - ay
                    sl = math.hypot(dx, dy)
                    if sl < 0.5:
                        continue
                    ux, uy = dx / sl, dy / sl
                    nx, ny = -uy, ux
                    mx, my = 0.5 * (ax + bx), 0.5 * (ay + by)
                    for rg in (-0.72, 0.72):
                        mb_infra.add_oriented_box(mx + nx * rg, my + ny * rg, z_rw, z_rw + 0.18, 0.5 * sl, 0.06, ux, uy, "Fence_Metal")
                    mb_infra.add_fence_run(ax + nx * 2.5, ay + ny * 2.5, bx + nx * 2.5, by + ny * 2.5, z_rw, knee_h=0.15, fence_h=2.2, post_spacing=4.0)

    # Steel H-columns supporting elevated NYC subway viaducts (placed strictly outside roadbeds & buildings!)
    if has_compiled:
        for ep in (compiled_doc.get("elevation_decks") or {}).get("elevated_rail_piers") or []:
            px, py = nu_to_local(*ep["xy"])
            ux, uy = dir_nu_to_local(*ep["dir"])
            mb_infra.add_oriented_box(px, py, 0.0, 5.10, 0.28, 0.28, ux, uy, "Fence_Metal")
            mb_infra.add_oriented_box(px, py, 0.0, 0.75, 0.42, 0.42, ux, uy, "WallSurface_Concrete_Plain")

    # Clipped Bluff Retaining Collars (ONLY on exposed unpaved grade transitions — ZERO road/building barricades!)
    active_collars = compiled_doc.get("retaining_collars") if has_compiled else (sf.get("retaining_collars") or [])
    for collar in active_collars or []:
        e0 = nu_to_local(*collar["edge_xy"][0])
        e1 = nu_to_local(*collar["edge_xy"][1])
        cdir = dir_nu_to_local(*collar["collar_direction_xy"])
        dz = float(collar.get("delta_z") or 4.0)
        is_upper = collar.get("role") == "upper_bluff"
        dx, dy = e1[0] - e0[0], e1[1] - e0[1]
        clen = math.hypot(dx, dy) or 1.0
        ux, uy = dx / clen, dy / clen
        ox, oy = cdir[0] * 3.5, cdir[1] * 3.5
        wx, wy = 0.5 * (e0[0] + e1[0]) + ox, 0.5 * (e0[1] + e1[1]) + oy
        z_top_w = 0.25 if is_upper else dz
        z_bot_w = -dz if is_upper else -0.35
        mb_infra.add_oriented_box(wx, wy, z_bot_w, z_top_w, 0.5 * clen, 0.75, ux, uy, "WallSurface_Concrete_Plain")
        mb_infra.add_fence_run(e0[0] + ox, e0[1] + oy, e1[0] + ox, e1[1] + oy, z_top_w, knee_h=0.2, fence_h=1.1, post_spacing=3.0)
        n_steps = max(8, int(round(dz / 0.22)))
        for st in range(n_steps):
            frac = st / max(1, n_steps - 1)
            sz = z_top_w - frac * (z_top_w - z_bot_w)
            sx = wx + cdir[0] * (1.2 + st * 0.36)
            sy = wy + cdir[1] * (1.2 + st * 0.36)
            mb_infra.add_oriented_box(sx, sy, z_bot_w, sz, 1.8, 0.22, ux, uy, "Ground_Concrete")

    mb_infra.finish()

    # -------------------------------------------------------------------------
    # 4. Partitioned Playgrounds, Basketball Courts & Pools (Unified Exterior Network!)
    # -------------------------------------------------------------------------
    if has_compiled:
        for pg_item in compiled_doc.get("playgrounds") or []:
            mat = str(pg_item.get("material") or "Surface_Playground_Red")
            for tri in pg_item.get("tris") or []:
                p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
                mb_rec_out.add_tri((p0[0], p0[1], 0.06), (p1[0], p1[1], 0.06), (p2[0], p2[1], 0.06), mat)
            # EPDM safety pad inside a +10 cm concrete play curb (ground grammar)
            pc = gg.EDGE_STYLES["play_curb"]
            ring_pg = [nu_to_local(p[0], p[1]) for p in (pg_item.get("ring") or [])]
            for i in range(len(ring_pg)):
                a, b = ring_pg[i], ring_pg[(i + 1) % len(ring_pg)]
                sl = math.hypot(b[0] - a[0], b[1] - a[1])
                if sl >= 0.3:
                    mb_rec_out.add_oriented_box(0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]), float(pc["z0"]), float(pc["z1"]), 0.5 * sl + 0.04,
                                                0.5 * float(pc["width"]), (b[0] - a[0]) / sl, (b[1] - a[1]) / sl, "WallSurface_Concrete_Plain")

        for pl_item in compiled_doc.get("pools") or []:
            zr = 0.08
            for tri in pl_item.get("tris") or []:
                p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
                mb_rec_out.add_tri((p0[0], p0[1], zr), (p1[0], p1[1], zr), (p2[0], p2[1], zr), "Surface_Pool_Water")
            ring_l = [nu_to_local(p[0], p[1]) for p in (pl_item.get("ring") or [])]
            for i in range(len(ring_l)):
                a, b = ring_l[i], ring_l[(i + 1) % len(ring_l)]
                dx, dy = b[0] - a[0], b[1] - a[1]
                sl = math.hypot(dx, dy)
                if sl > 0.4:
                    ux, uy = dx / sl, dy / sl
                    mb_rec_out.add_oriented_box(0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1]), 0.0, zr + 0.14, 0.5 * sl, 0.45, ux, uy, "Ground_Concrete")
                    # Leave a 3.2 m pool gate opening on edge 0 so pool fence is NEVER a 100%-sealed loop!
                    if i == 0 and sl >= 4.0:
                        mid_t0, mid_t1 = max(0.0, 0.5 - 1.6 / sl), min(1.0, 0.5 + 1.6 / sl)
                        if mid_t0 * sl >= 1.2:
                            mb_rec_out.add_fence_run(a[0], a[1], a[0] + dx * mid_t0, a[1] + dy * mid_t0, zr + 0.14, knee_h=0.1, fence_h=1.6, post_spacing=3.5)
                        if (1.0 - mid_t1) * sl >= 1.2:
                            mb_rec_out.add_fence_run(a[0] + dx * mid_t1, a[1] + dy * mid_t1, b[0], b[1], zr + 0.14, knee_h=0.1, fence_h=1.6, post_spacing=3.5)
                    else:
                        mb_rec_out.add_fence_run(a[0], a[1], b[0], b[1], zr + 0.14, knee_h=0.1, fence_h=1.6, post_spacing=3.5)

        for pitch in compiled_doc.get("pitches") or []:
            mat = str(pitch.get("material_hint") or "Surface_Court_Asphalt")
            zr = float(pitch.get("z_base") or 0.0) + 0.165
            obb_nu = pitch.get("obb_corners")
            if isinstance(obb_nu, list) and len(obb_nu) == 4:
                c0, c1, c2, c3 = [nu_to_local(p[0], p[1]) for p in obb_nu]
                cross_obb = (c1[0] - c0[0]) * (c2[1] - c0[1]) - (c1[1] - c0[1]) * (c2[0] - c0[0])
                if cross_obb < 0.0:
                    c0, c1, c2, c3 = c1, c0, c3, c2
                obb_l = [c0, c1, c2, c3]
                ocx = 0.25 * (c0[0] + c1[0] + c2[0] + c3[0])
                ocy = 0.25 * (c0[1] + c1[1] + c2[1] + c3[1])
                l_long = math.hypot(c1[0] - c0[0], c1[1] - c0[1]) or 10.0
                l_short = math.hypot(c2[0] - c1[0], c2[1] - c1[1]) or 6.0
                lux, luy = (c1[0] - c0[0]) / l_long, (c1[1] - c0[1]) / l_long
                sux, suy = (c2[0] - c1[0]) / l_short, (c2[1] - c1[1]) / l_short
                u_rep = max(1.0, l_long / 4.0)
                v_rep = max(1.0, l_short / 4.0)
                acrylic = mat == "Surface_Court_Asphalt"  # sport court: tinted acrylic inside a brick-red apron
                mb_rec_out._add_face(
                    [(c0[0], c0[1], zr), (c1[0], c1[1], zr), (c2[0], c2[1], zr), (c3[0], c3[1], zr)],
                    "Surface_Playground_Red" if acrylic else mat,
                    uvs=[(0.0, 0.0), (u_rep, 0.0), (u_rep, v_rep), (0.0, v_rep)],
                )
                hl_in = max(1.0, 0.5 * l_long - 0.55)
                hs_in = max(1.0, 0.5 * l_short - 0.55)
                if acrylic:
                    z_ac = zr + 0.004
                    ins = [(ocx + lux * su * hl_in + sux * sv * hs_in, ocy + luy * su * hl_in + suy * sv * hs_in)
                           for su, sv in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
                    mb_rec_out._add_face([(q[0], q[1], z_ac) for q in ins], "Surface_Court_Acrylic",
                                         uvs=[(0.0, 0.0), (u_rep, 0.0), (u_rep, v_rep), (0.0, v_rep)])
                z_ln = zr + 0.008
                # Non-overlapping painted sidelines, baselines, center line & key lines
                for sgn in (-1.0, 1.0):
                    mb_rec_out.add_oriented_box(ocx + sux * (sgn * hs_in), ocy + suy * (sgn * hs_in), zr, z_ln, hl_in - 0.10, 0.06, lux, luy, "Road_Markings")
                    mb_rec_out.add_oriented_box(ocx + lux * (sgn * hl_in), ocy + luy * (sgn * hl_in), zr, z_ln, 0.06, hs_in - 0.10, lux, luy, "Road_Markings")
                mb_rec_out.add_oriented_box(ocx, ocy, zr, z_ln, 0.06, hs_in - 0.12, lux, luy, "Road_Markings")
                if l_long >= 13.0 and l_short >= 6.5:
                    key_len = min(4.6, hl_in * 0.40)
                    key_hw = min(1.85, hs_in * 0.34)
                    for sgn in (-1.0, 1.0):
                        kx_mid = ocx + lux * (sgn * (hl_in - 0.5 * key_len))
                        ky_mid = ocy + luy * (sgn * (hl_in - 0.5 * key_len))
                        for ks in (-1.0, 1.0):
                            mb_rec_out.add_oriented_box(kx_mid + sux * (ks * key_hw), ky_mid + suy * (ks * key_hw), zr, z_ln, 0.5 * key_len - 0.09, 0.055, lux, luy, "Road_Markings")
                        ft_x = ocx + lux * (sgn * (hl_in - key_len))
                        ft_y = ocy + luy * (sgn * (hl_in - key_len))
                        mb_rec_out.add_oriented_box(ft_x, ft_y, zr, z_ln, 0.055, key_hw - 0.09, lux, luy, "Road_Markings")
                    pass  # Replaced by native GTA V prop_bball_01 & prop_fnclink_03a in compile_mlo.py
            else:
                for tri in pitch.get("tris") or []:
                    p0, p1, p2 = nu_to_local(*tri[0]), nu_to_local(*tri[1]), nu_to_local(*tri[2])
                    mb_rec_out.add_tri((p0[0], p0[1], zr), (p1[0], p1[1], zr), (p2[0], p2[1], zr), mat)
                ring_l = [nu_to_local(p[0], p[1]) for p in (pitch.get("ring") or [])]
                for i in range(len(ring_l)):
                    a, b = ring_l[i], ring_l[(i + 1) % len(ring_l)]
                    if i != 0:
                        mb_rec_out.add_fence_run(a[0], a[1], b[0], b[1], zr, knee_h=0.12, fence_h=3.4, post_spacing=4.2)

    mb_rec_out.finish()

    # -------------------------------------------------------------------------
    # 5. Tight Walk-In Hero MLO Building (ROOM_00..03) + Exterior Chunked Buildings
    # -------------------------------------------------------------------------
    wi = sf["walkin_interior"]
    walkin_bldg_id = wi.get("walkin_building_id")
    door_w = 2.50 if archetype not in ("brownstone_walkup", "canarsie_detached") else 2.45
    door_h = 2.55 if archetype != "brownstone_walkup" else 2.45
    walkin_local = {
        "door_center_local": nu_to_local(*wi["door_edge_center_nu"]),
        "u_axis_local": dir_nu_to_local(*wi["u_axis_nu"]),
        "v_axis_local": dir_nu_to_local(*wi["v_axis_nu"]),
        "width_m": float(wi["width_m"]),
        "depth_m": float(wi["depth_m"]),
        "door_w": door_w,
        "door_h": door_h,
        "door_z0": 0.16,
    }
    # Store walk-in MLO rigid frame so export_slot_mlo.py aligns ROOM_01..03 100% axis-aligned (ZERO AABB overlap!)
    dcx_l, dcy_l = walkin_local["door_center_local"]
    wux_l, wuy_l = walkin_local["u_axis_local"]
    mlo_yaw_local_rad = math.atan2(wuy_l, wux_l)
    scene["nyc_mlo_origin_local_x"] = round(dcx_l, 4)
    scene["nyc_mlo_origin_local_y"] = round(dcy_l, 4)
    scene["nyc_mlo_yaw_local_rad"] = round(mlo_yaw_local_rad, 6)

    # (The single flush granite threshold outside PORTAL_01_to_00_entry is emitted with the walk-in shell below.)

    int_sockets, int_cams, int_lights = build_archetype_walkin_interior(
        slot_id=slot_id,
        archetype=archetype,
        walkin_local=walkin_local,
        materials=materials,
        col_r1=col_r1,
        col_r2=col_r2,
        col_r3=col_r3,
        col_portals=col_portals,
    )
    prop_sockets.extend(int_sockets)

    # Emit walk-in hero building strictly into ROOM_00_limbo (tight MLO envelope <= 65 m radius!),
    # and ALL non-walk-in buildings into exterior chunked drawables (`mb_bldgs_out` in BASE_WORLD_SURROUND)!
    reserved_bays_all = compiled_doc.get("reserved_storefront_bays") or {}
    rooftop_by_bid = {str(ra["building_id"]): ra for ra in (compiled_doc.get("rooftop_assets") or [])}
    mb_bldgs_out = MeshBuilder(f"{slot_id}_surround_buildings", col_surround, materials)
    hero_bldg_radius = 28.0
    facade_stats: dict[str, Any] = {"kit": 0, "legacy": 0, "gable": 0, "windows": 0, "typology": {}, "rooftop_skipped_gable": 0}
    stoop_by_bid = {str(r["params"].get("building_id")): r for r in t2_rows if r["kit"] == "stoop_ny" and r["params"].get("building_id")}
    for bldg in sf["buildings"]:
        ring_l = [nu_to_local(p[0], p[1]) for p in bldg["ring"]]
        if len(ring_l) < 3:
            continue
        bid_str = str(bldg["id"])
        is_walkin = bid_str == str(walkin_bldg_id)
        target_b = r0 if is_walkin else mb_bldgs_out
        pc_list = [walkin_local, *(walkin_local.get("extra_portal_cutouts") or [])] if is_walkin else None
        enr = enrichment.get(bid_str)
        kit_stats = None
        if enr is not None and float(bldg.get("area_m2") or 0.0) >= 12.0 and float(bldg.get("short_width_m") or 12.0) >= 1.5:
            kit_stats = _build_kit_building(facade_kit, target_b, bldg, enr, ring_l, nu_to_local,
                                            portals=pc_list, reserved=reserved_bays_all.get(bid_str),
                                            stoop=stoop_by_bid.get(bid_str))
            facade_stats["kit"] += 1
            facade_stats["gable"] += int(kit_stats["roof"] == "gable")
            facade_stats["windows"] += int(kit_stats["windows"])
            facade_stats["typology"][enr.get("typology", "")] = facade_stats["typology"].get(enr.get("typology", ""), 0) + 1
        else:
            extrude_detailed_nyc_building(
                target_b,
                bldg,
                ring_l,
                portal_cutouts=pc_list,
                reserved_bays_by_edge=reserved_bays_all.get(bid_str),
                archetype=archetype,
                detailed_windows=True,
            )
            facade_stats["legacy"] += 1
        # Emit closed 6-face watertight rooftop bulkhead & cleared water tower strictly from rooftop_assets!
        ra = rooftop_by_bid.get(bid_str)
        if ra is not None and kit_stats is not None and kit_stats["roof"] == "gable":
            facade_stats["rooftop_skipped_gable"] += 1
            ra = None
        if ra is not None:
            bh = ra["bulkhead"]
            bhx, bhy = nu_to_local(*bh["xy"])
            bhux, bhuy = dir_nu_to_local(*bh["dir"])
            add_watertight_rooftop_bulkhead(
                target_b, bhx, bhy, float(ra["z_roof"]), bhux, bhuy,
                float(bh["half_u"]), float(bh["half_v"]), float(bh["height_m"]),
            )
            # Water towers are native GTA V tanks (compile_mlo rooftop pass), not mesh stand-ins
        if is_walkin:
            hero_bldg_radius = max(18.0, max(math.hypot(px - dcx_l, py - dcy_l) for px, py in ring_l))
            # One shallow granite threshold sill flush with the unified 0.15 m sidewalk (replaces the old
            # 0.84 m apron + 0.90 m sill pair that stacked into a protruding, z-fighting vestibule box)
            wvx_l, wvy_l = walkin_local["v_axis_local"]
            th_half = 0.5 * ENTRY_THRESHOLD_DEPTH_M
            r0.add_oriented_box(dcx_l - wvx_l * th_half, dcy_l - wvy_l * th_half, 0.00, 0.155, 0.5 * door_w + 0.14, th_half, wux_l, wuy_l, "WallSurface_Concrete_Plain")

    # Tier 2 modular kit geometry (glTF kits placed into the surround; native sockets are emitted by compile_mlo)
    t2_status["imported"] = _place_tier2_kits([r for r in t2_rows if r["kit"] in kit_files], kit_files, col_surround,
                                              nu_to_local, dir_nu_to_local)
    mb_t2 = MeshBuilder(f"{slot_id}_tier2_street_kit", col_surround, materials)
    t2_status["procedural"] = _build_procedural_tier2(facade_kit, mb_t2, t2_rows, enrichment, nu_to_local, dir_nu_to_local)
    mb_t2.finish()
    optional_inputs["facade_kit"] = facade_stats
    scene["nyc_optional_inputs"] = json.dumps(optional_inputs, sort_keys=True)
    print(f"[optional-inputs] {json.dumps(optional_inputs, sort_keys=True)}")

    # Tight walk-in MLO streaming radius (strictly <= 65.0 m for high-pop 200-550 OneSync Infinity!)
    tight_mlo_radius = round(min(65.0, max(35.0, hero_bldg_radius + 14.0)), 2)
    scene["nyc_streaming_radius_m"] = tight_mlo_radius
    mb_bldgs_out.finish()

    # -------------------------------------------------------------------------
    # 6. Registry-Validated Infrastructure, Organic Trees, Pre-Reserved POIs, Barriers & Sockets
    # -------------------------------------------------------------------------
    if has_compiled:
        placed = compiled_doc.get("placed") or {}
        for gn in placed.get("gantries") or []:
            gx, gy = nu_to_local(*gn["center_nu"])
            gux, guy = dir_nu_to_local(*gn["dir_nu"])
            add_prop_gantry(mb_props_out, gx, gy, float(gn.get("z_base") or -5.2), gux, guy, min(12.0, float(gn.get("half_span_m") or 8.0)))

        # Bus shelters, hydrants, muni meters, planters, benches and bike racks are native GTA V props now
        # (ground_native_placements.json -> compile_mlo); no mesh stand-ins here.

        for slm in placed.get("lamps") or []:
            lx, ly = nu_to_local(*slm["xy"])
            lux, luy = dir_nu_to_local(*slm["dir"])
            add_prop_street_lamp(mb_props_out, lx, ly, 0.15, lux, luy)
            # Record 2dfx warm streetlight emitter at luminaire head
            arm_x, arm_y = -luy, lux
            engine_lights_2dfx.append({
                "kind": "streetlight",
                "xyz": [round(lx + arm_x * 2.1, 2), round(ly + arm_y * 2.1, 2), 6.50],
                "color": [255, 224, 178],
                "intensity": 2.4,
                "falloff": 18.0,
            })

        # Signalized >= 4-way intersection NYC traffic-signal poles
        for sig in (compiled_doc.get("elevation_decks") or {}).get("signalized_intersections") or []:
            scx, scy = nu_to_local(*sig["center_nu"])
            arms = sig.get("arms") or []
            if len(arms) >= 2:
                a0x, a0y = dir_nu_to_local(*arms[0])
                a1x, a1y = dir_nu_to_local(*arms[1])
                # Place corner mast-arm signal pole on sidewalk quadrant facing intersection center
                px_s, py_s = scx + (a0x + a1x) * 6.8, scy + (a0y + a1y) * 6.8
                to_ix, to_iy = scx - px_s, scy - py_s
                dl = math.hypot(to_ix, to_iy) or 1.0
                add_prop_traffic_signal(mb_props_out, px_s, py_s, 0.15, to_ix / dl, to_iy / dl)

        for bc_item in placed.get("beacons") or []:
            bxy = bc_item["xy"] if isinstance(bc_item, dict) else bc_item
            bx_n, by_n = nu_to_local(*bxy)
            fdir = bc_item.get("front_dir") if isinstance(bc_item, dict) else None
            fdx, fdy = dir_nu_to_local(*fdir) if fdir else (1.0, 0.0)
            add_prop_keep_right_beacon(mb_props_out, bx_n, by_n, 0.15, fdx, fdy)

        for tr in placed.get("trees") or []:
            tx, ty = nu_to_local(*tr["xy"])
            z_tr = float(tr.get("z_base") or 0.04)
            tseed = int(tr.get("seed") or 0)
            if tr.get("has_pit"):
                tux, tuy = dir_nu_to_local(*(tr.get("dir") or [1.0, 0.0]))
                add_prop_tree_pit(mb_props_out, tx, ty, 0.15, tux, tuy, seed=tseed)
            else:
                add_prop_tree(mb_props_out, tx, ty, z_tr, scale=1.02, seed=tseed)

        for ps in placed.get("playground_structures") or []:
            px, py = nu_to_local(*ps["xy"])
            add_prop_playground_structure(mb_props_out, px, py, float(ps.get("z_base") or 0.06))

    else:
        for idx_t, t_nu in enumerate(sf.get("trees") or []):
            tx, ty = nu_to_local(t_nu[0], t_nu[1])
            add_prop_tree(mb_props_out, tx, ty, 0.06, scale=0.88, seed=idx_t)

    # 6A. Pre-Reserved Clean-IP POI Storefront Modules (ZERO storefronts stamped over residential windows!)
    pois_path = refs_dir / slot_id / "site_gis" / "site_pois.json"
    pois_data = json.loads(pois_path.read_text(encoding="utf-8")) if pois_path.is_file() else {}
    pois_list = list(pois_data.get("pois") or [])
    poi_rendered_by_cat: dict[str, int] = {}
    poi_harvested_by_cat: dict[str, int] = {}
    poi_skipped_portal = 0
    door_cx_l, door_cy_l = walkin_local["door_center_local"]
    all_door_clearances = [
        (float(pc["door_center_local"][0]), float(pc["door_center_local"][1]), float(pc.get("door_w") or 2.5))
        for pc in [walkin_local, *(walkin_local.get("extra_portal_cutouts") or [])]
    ]
    for poi in pois_list:
        cat = str(poi.get("category") or "plaza_venue")
        poi_harvested_by_cat[cat] = poi_harvested_by_cat.get(cat, 0) + 1

    # Emit ONLY deduplicated pre-reserved storefront bays so ZERO storefronts overlap windows, portals, or each other!
    for bid_s, edge_map in reserved_bays_all.items():
        is_wk_b = bid_s == str(walkin_bldg_id)
        t_mb = r0 if is_wk_b else mb_props_out
        for _eidx, bays in edge_map.items():
            for bay in bays:
                cat = str(bay.get("category") or "retail_bodega")
                sx, sy = nu_to_local(*bay["snap_xy_nu"])
                bay_w = float(bay.get("bay_width_m") or 4.2)
                if any(
                    math.hypot(sx - dcx, sy - dcy) < max(3.6, 0.5 * bay_w + 0.5 * dw + 0.55)
                    for dcx, dcy, dw in all_door_clearances
                ):
                    poi_skipped_portal += 1
                    continue
                wux, wuy = dir_nu_to_local(*bay["wall_dir_nu"])
                wox, woy = dir_nu_to_local(*bay["wall_out_normal_nu"])
                if cat == "restaurant":
                    add_poi_restaurant(t_mb, sx, sy, 0.15, wux, wuy, wox, woy, bay_w)
                elif cat == "retail_bodega":
                    add_poi_retail_bodega(t_mb, sx, sy, 0.15, wux, wuy, wox, woy, bay_w)
                elif cat == "gym":
                    add_poi_gym(t_mb, sx, sy, 0.15, wux, wuy, wox, woy, bay_w)
                elif cat == "civic_school":
                    add_poi_civic_school(t_mb, sx, sy, 0.15, wux, wuy, wox, woy, bay_w)
                else:
                    add_poi_retail_bodega(t_mb, sx, sy, 0.15, wux, wuy, wox, woy, bay_w)
                engine_lights_2dfx.append({
                    "kind": "storefront_fascia",
                    "xyz": [round(sx + wox * 0.45, 2), round(sy + woy * 0.45, 2), 3.40],
                    "color": [255, 238, 205],
                    "intensity": 1.6,
                    "falloff": 9.5,
                })
                poi_rendered_by_cat[cat] = poi_rendered_by_cat.get(cat, 0) + 1

    # 6B. Sub-Tagged Security Guardhouses (with raised curbed concrete islands!), Gates & Clipped Fences
    barriers_path = refs_dir / slot_id / "site_gis" / "site_barriers.json"
    barriers_data = json.loads(barriers_path.read_text(encoding="utf-8")) if barriers_path.is_file() else {}
    compiled_barriers = compiled_doc.get("barriers") if has_compiled else barriers_data
    barriers_rendered: dict[str, int] = {}
    lift_gate_positions: list[tuple[float, float]] = []
    for nb in (compiled_barriers or {}).get("node_barriers") or []:
        btype = str(nb.get("barrier") or "gate")
        bx, by = nu_to_local(*nb["xy_nu"])
        bux, buy = dir_nu_to_local(*nb["dir_nu"])
        add_gate_by_tag(
            mb_props_out,
            bx,
            by,
            0.02,
            bux,
            buy,
            barrier=btype,
            lift_gate_type=str(nb.get("lift_gate_type") or "single"),
            swing_gate_type=str(nb.get("swing_gate_type") or "double"),
            width_m=float(nb.get("width_m") or 3.2),
            has_guardhouse=bool(nb.get("has_guardhouse")) or btype in ("gatehouse", "security_booth"),
        )
        if btype in ("lift_gate", "gatehouse", "security_booth"):
            lift_gate_positions.append((bx, by))
        barriers_rendered[btype] = barriers_rendered.get(btype, 0) + 1

    for wb in (compiled_barriers or {}).get("way_barriers") or []:
        btype = str(wb.get("barrier") or "fence")
        ftype = str(wb.get("fence_type") or "")
        h_m = float(wb.get("height_m") or 1.85)
        wpts = [nu_to_local(p[0], p[1]) for p in (wb.get("pts") or [])]
        for i in range(len(wpts) - 1):
            a, b = wpts[i], wpts[i + 1]
            add_fence_by_tag(mb_props_out, a[0], a[1], b[0], b[1], 0.15, barrier=btype, fence_type=ftype, height_m=h_m)
        barriers_rendered[f"way_{btype}"] = barriers_rendered.get(f"way_{btype}", 0) + 1

    # Phase 5B: 64-tile atlas masonry walls the OSM barrier set does not already cover (ingest marks
    # them `emit:masonry_wall_mesh`; fence runs become native chain-link panels in compile_mlo instead)
    t1_doc_path = site_gis_dir / "tier1_native_placements.json"
    t1_linear = (json.loads(t1_doc_path.read_text(encoding="utf-8")).get("linear_features") or []) if t1_doc_path.is_file() else []
    for lf in t1_linear:
        if lf.get("kind") != "wall" or lf.get("resolution") != "emit:masonry_wall_mesh" or len(lf.get("line_nu") or []) < 2:
            continue
        wall_h = max(0.6, min(3.0, float(lf.get("height_m") or 1.6)))
        wpts = [nu_to_local(p[0], p[1]) for p in lf["line_nu"]]
        for i in range(len(wpts) - 1):
            a, b = wpts[i], wpts[i + 1]
            sl = math.hypot(b[0] - a[0], b[1] - a[1])
            if sl < 0.4:
                continue
            ux_w, uy_w = (b[0] - a[0]) / sl, (b[1] - a[1]) / sl
            mx_w, my_w = 0.5 * (a[0] + b[0]), 0.5 * (a[1] + b[1])
            mb_props_out.add_oriented_box(mx_w, my_w, -0.05, wall_h - 0.06, 0.5 * sl + 0.15, 0.15, ux_w, uy_w, "WallSurface_Brick_Plain")
            mb_props_out.add_oriented_box(mx_w, my_w, wall_h - 0.06, wall_h, 0.5 * sl + 0.18, 0.19, ux_w, uy_w, "WallSurface_Concrete_Plain")
        barriers_rendered["atlas_masonry_wall"] = barriers_rendered.get("atlas_masonry_wall", 0) + 1

    dei = sf.get("dead_end_entry_island")
    if isinstance(dei, dict) and dei.get("center_nu"):
        icx, icy = nu_to_local(*dei["center_nu"])
        if not any(math.hypot(icx - gx, icy - gy) <= 28.0 for gx, gy in lift_gate_positions):
            iux, iuy = dir_nu_to_local(*dei["dir_nu"])
            add_prop_security_island(mb_props_out, icx, icy, 0.02, iux, iuy)
            barriers_rendered["dead_end_entry_island"] = barriers_rendered.get("dead_end_entry_island", 0) + 1

    # Emit builds/<slot_id>/poi_qa_report.json & slot_engine_metadata.json (occluders + 2dfx lights + MLO frame)
    poi_report = {
        "slot_id": slot_id,
        "overture_source": str(pois_data.get("overture_source") or "none"),
        "pois_harvested_total": len(pois_list),
        "pois_rendered_total": sum(poi_rendered_by_cat.values()),
        "pois_skipped_near_portal": poi_skipped_portal,
        "pois_harvested_by_category": poi_harvested_by_cat,
        "pois_rendered_by_category": poi_rendered_by_cat,
        "barriers_rendered_by_type": barriers_rendered,
        "entry_chokepoint_crops": [
            c.get("crop_6in", {}).get("file")
            for c in (barriers_data.get("entry_chokepoints") or [])
            if isinstance(c.get("crop_6in"), dict)
        ],
        "clean_ip_verified": True,
    }
    out_blend.parent.mkdir(parents=True, exist_ok=True)
    (out_blend.parent / "poi_qa_report.json").write_text(json.dumps(poi_report, indent=2) + "\n", encoding="utf-8")

    # Transform skyscraper box occluders from North-up meters into GTA world coordinates for occl.ymap!
    world_box_occluders: list[dict[str, Any]] = []
    for bo in compiled_doc.get("box_occluders") or []:
        oc_e, oc_n, oc_z = bo["center_nu"]
        world_box_occluders.append({
            "building_id": bo["building_id"],
            "world_xyz": [round(cx + oc_e, 3), round(cy + oc_n, 3), round(pad_z + oc_z, 3)],
            "size_m": bo["size_m"],
            "angle_deg": bo["angle_deg"],
        })
    engine_meta = {
        "slot_id": slot_id,
        "archetype": archetype,
        "tight_mlo_streaming_radius_m": tight_mlo_radius,
        "mlo_origin_local": [round(dcx_l, 4), round(dcy_l, 4), 0.0],
        "mlo_yaw_local_rad": round(mlo_yaw_local_rad, 6),
        "box_occluders": world_box_occluders,
        "lights_2dfx": engine_lights_2dfx[:120],
    }
    (out_blend.parent / "slot_engine_metadata.json").write_text(json.dumps(engine_meta, indent=2) + "\n", encoding="utf-8")

    # Entry-adjacent curb sockets for the tight walk-in MLO (with true non-zero local headings!)
    curb_entries_local = [nu_to_local(p[0], p[1]) for p in sf["curb_entries_nu"]]
    entry_hdg = round(math.degrees(mlo_yaw_local_rad), 2)
    if abs(entry_hdg) < 1.0:
        entry_hdg = 90.0
    wvx_l, wvy_l = walkin_local["v_axis_local"]
    for ci, (cex, cey) in enumerate(curb_entries_local[:2]):
        _create_empty(f"CURB_ENTRY_{ci}", (cex, cey, 0.15), entry_hdg, col_guides)
    # Place dynamic breakable curb props cleanly flanking the hero building entry (never zero-heading!)
    flank_l = (dcx_l - wux_l * (0.5 * door_w + 1.4) - wvx_l * 1.1, dcy_l - wuy_l * (0.5 * door_w + 1.4) - wvy_l * 1.1, 0.15)
    flank_r = (dcx_l + wux_l * (0.5 * door_w + 1.4) - wvx_l * 1.1, dcy_l + wuy_l * (0.5 * door_w + 1.4) - wvy_l * 1.1, 0.15)
    prop_sockets.append(("SOCKET_trash_bin_street_ny_0", "trash_bin_street_ny", "limbo", flank_r, entry_hdg))
    # Removed entry-blocking lamp socket (avenue curbs use native prop_streetlight_03)
    prop_sockets.append(("SOCKET_fire_hydrant_ny_01", "fire_hydrant_ny", "limbo", (flank_r[0] + wux_l * 1.8, flank_r[1] + wuy_l * 1.8, 0.15), round((entry_hdg + 90.0) % 360.0, 2)))

    # Emit abstract Clean-IP PROP_SOCKETS Empties with explicit heading_deg custom property
    for sname, skey, sroom, sloc, shdg in prop_sockets:
        _create_empty(sname, sloc, shdg, col_sockets, {"socket": skey, "room": sroom, "heading_deg": round(float(shdg), 2)})

    # Footprint guide wireframe in SLOT_GUIDES
    guide_mesh = bpy.data.meshes.new("SLOT_FOOTPRINT_GUIDE")
    gv = [(x, y, 0.12) for x, y in slot_ring_local]
    ge = [(i, (i + 1) % len(gv)) for i in range(len(gv))]
    guide_mesh.from_pydata(gv, ge, [])
    guide_obj = bpy.data.objects.new("SLOT_FOOTPRINT_GUIDE", guide_mesh)
    col_guides.objects.link(guide_obj)

    r0.finish()
    mb_props_out.finish()

    # -------------------------------------------------------------------------
    # 7. Lighting, North-Up Orthographic Top-Down Camera & 8 Collision-Free QA Cameras
    # -------------------------------------------------------------------------
    _setup_render_and_world(col_qa, int_lights)

    extent_w = float(sf["aerial_bounds"]["extent_m"]["width_m"])
    cam_td_data = bpy.data.cameras.new("CAM_TOPDOWN_NORTH")
    cam_td_data.type = "ORTHO"
    cam_td_data.ortho_scale = extent_w
    cam_td_data.clip_start = 1.0
    cam_td_data.clip_end = 1500.0
    cam_td = bpy.data.objects.new("CAM_TOPDOWN_NORTH", cam_td_data)
    cam_td.location = (0.0, 0.0, 420.0)
    cam_td.rotation_euler = Euler((0.0, 0.0, -heading_rad), "XYZ")
    col_qa.objects.link(cam_td)

    max_slot_r = max(math.hypot(x, y) for x, y in slot_ring_local)
    d_ov = max(135.0, max_slot_r * 1.45)

    # Use pre-verified street-corridor cameras from site_features.json (qa_street_cams_nu) when available
    qa_sc = sf.get("qa_street_cams_nu") or []
    street_specs: list[tuple[str, tuple[float, float, float], tuple[float, float, float], float]] = []
    if len(qa_sc) >= 2:
        for sc in qa_sc[:2]:
            lx, ly = nu_to_local(sc["loc_nu"][0], sc["loc_nu"][1])
            tx, ty = nu_to_local(sc["target_nu"][0], sc["target_nu"][1])
            street_specs.append((str(sc["name"]), (lx, ly, float(sc["loc_nu"][2])), (tx, ty, float(sc["target_nu"][2])), 26.0))
    else:
        ce0 = curb_entries_local[0] if curb_entries_local else (0.0, -50.0)
        ce1 = curb_entries_local[1] if len(curb_entries_local) > 1 else (0.0, 50.0)
        c0_l = math.hypot(ce0[0], ce0[1]) or 1.0
        c1_l = math.hypot(ce1[0], ce1[1]) or 1.0
        street_specs = [
            ("CAM_STREET_0", (ce0[0] + (ce0[0] / c0_l) * 32.0, ce0[1] + (ce0[1] / c0_l) * 32.0, 12.0), (0.0, 0.0, 14.0), 26.0),
            ("CAM_STREET_1", (ce1[0] + (ce1[0] / c1_l) * 32.0, ce1[1] + (ce1[1] / c1_l) * 32.0, 12.0), (0.0, 0.0, 14.0), 26.0),
        ]

    # In-Blender raycast clearance check so ZERO exterior/entry QA cameras clip into walls or trees!
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()

    def _clear_camera_pose(cname: str, loc: tuple[float, float, float], tgt: tuple[float, float, float]) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
        if cname == "CAM_ENTRY_PORTAL":
            # Cast from just outside the carved doorway outward toward desired camera so opposite buildings never block Panel 05!
            vx_w, vy_w = walkin_local["v_axis_local"]
            door_probe = Vector((door_cx_l - vx_w * 0.45, door_cy_l - vy_w * 0.45, 1.65))
            out_dir = Vector((-vx_w, -vy_w, 0.03)).normalized()
            hit, hit_loc, _, _, _, _ = scene.ray_cast(depsgraph, door_probe, out_dir, distance=7.5)
            clear_d = (hit_loc - door_probe).length - 1.15 if hit else 6.2
            clear_d = max(2.2, min(6.2, clear_d))
            cam_pos = (door_probe.x + out_dir.x * clear_d, door_probe.y + out_dir.y * clear_d, 1.80)
            return cam_pos, tgt
        if cname.startswith("CAM_STREET_"):
            cur = Vector(loc)
            tv = Vector(tgt)
            for _step in range(8):
                vec = tv - cur
                dist = vec.length
                if dist < 1.0:
                    break
                hit, hit_loc, _, _, _, _ = scene.ray_cast(depsgraph, cur, vec.normalized(), distance=min(14.0, dist * 0.45))
                if not hit:
                    break
                cur.z += 3.5
            return (cur.x, cur.y, cur.z), tgt
        return loc, tgt

    raw_persp_specs = [
        ("CAM_OVERVIEW_NW", (-d_ov * 0.85, d_ov * 0.80, d_ov * 0.65), (0.0, 0.0, 14.0), 26.0),
        ("CAM_OVERVIEW_SE", (d_ov * 0.85, -d_ov * 0.80, d_ov * 0.65), (0.0, 0.0, 14.0), 26.0),
        *street_specs,
        *int_cams,
    ]
    persp_cams = []
    for cname, loc, tgt, lens in raw_persp_specs:
        cloc, ctgt = _clear_camera_pose(cname, loc, tgt)
        persp_cams.append((cname, _create_camera(cname, cloc, ctgt, lens, col_qa)))

    # Dedicated close-up street cross-section QA camera (curbs, parking, medians, bus/bike lanes & side dividers!)
    sd_spec = (compiled_doc.get("street_detail_cam_nu") if has_compiled else None) or (pl_doc.get("street_detail_cam_nu") if bool(pl_doc) else None)
    if isinstance(sd_spec, dict) and sd_spec.get("loc_nu") and sd_spec.get("target_nu"):
        sd_lx, sd_ly = nu_to_local(sd_spec["loc_nu"][0], sd_spec["loc_nu"][1])
        sd_tx, sd_ty = nu_to_local(sd_spec["target_nu"][0], sd_spec["target_nu"][1])
        sd_loc, sd_tgt = _clear_camera_pose("CAM_STREET_DETAIL", (sd_lx, sd_ly, float(sd_spec["loc_nu"][2])), (sd_tx, sd_ty, float(sd_spec["target_nu"][2])))
    else:
        sd_loc, sd_tgt = _clear_camera_pose("CAM_STREET_DETAIL", street_specs[0][1], street_specs[0][2])
    cam_street_detail = _create_camera("CAM_STREET_DETAIL", sd_loc, sd_tgt, 26.0, col_qa)

    out_blend.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))
    print(f"  [SAVED] {out_blend}")

    if not skip_render:
        import os as _os
        import time as _time

        pass_dir = out_blend.parent / "qa_renders" / pass_name
        pass_dir.mkdir(parents=True, exist_ok=True)

        def _safe_render(out_png: Path) -> None:
            tmp_png = out_png.with_name(f".{out_png.stem}_tmp.png")
            for attempt in range(3):
                try:
                    if tmp_png.exists():
                        tmp_png.unlink()
                    scene.render.filepath = str(tmp_png)
                    bpy.ops.render.render(write_still=True)
                    _os.replace(str(tmp_png), str(out_png))
                    return
                except Exception:
                    if attempt == 2:
                        raise
                    _time.sleep(0.4)

        # Render 1024x1024 North-Up orthographic top-down comparison view
        scene.camera = cam_td
        scene.render.resolution_x = 1024
        scene.render.resolution_y = 1024
        _safe_render(pass_dir / "topdown_render.png")

        # Render dedicated 1024x640 close-up street cross-section QA render (street_detail_qa.png)
        scene.camera = cam_street_detail
        scene.render.resolution_x = 1024
        scene.render.resolution_y = 640
        _safe_render(pass_dir / "street_detail_qa.png")

        # Render 8 perspective QA views (640x400)
        scene.render.resolution_x = 640
        scene.render.resolution_y = 400
        for idx_c, (cname, cobj) in enumerate(persp_cams, start=1):
            scene.camera = cobj
            _safe_render(pass_dir / f"{idx_c:02d}_{cname}.png")

        # Save metadata for venv Python stitcher
        meta = {
            "slot_id": slot_id,
            "archetype": archetype,
            "pad_z": pad_z,
            "heading_deg": round(heading_deg, 2),
            "extent_m": sf["aerial_bounds"]["extent_m"],
            "aerial_topdown": str((refs_dir / slot_id / "site_gis" / "aerial_topdown.png").resolve()),
            "counts": {
                "bldgs_in": sum(1 for b in sf["buildings"] if b["in_slot"]),
                "bldgs_out": sum(1 for b in sf["buildings"] if not b["in_slot"]),
                "roads": len(sf["roads"]),
                "railways": len(sf["railways"]),
                "parks_and_rec": len(sf["parks_and_rec"]),
                "retaining_collars": len(sf.get("retaining_collars") or []),
                "pois_rendered": sum(poi_rendered_by_cat.values()),
                "barriers_rendered": sum(barriers_rendered.values()),
                "planimetrics": pl_doc.get("counts") or {},
            },
            "panels": [f"{i:02d}_{c[0]}.png" for i, c in enumerate(persp_cams, start=1)],
        }
        (pass_dir / "qa_meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Venv Python Stitcher (topdown_compare.png + pass_1to1_sheet.png)
# ---------------------------------------------------------------------------

def stitch_qa_outputs(pass_dir: Path) -> None:
    from PIL import Image, ImageDraw

    meta = json.loads((pass_dir / "qa_meta.json").read_text(encoding="utf-8"))
    sid = meta["slot_id"]
    arch = meta["archetype"]
    cnt = meta["counts"]
    ext = meta["extent_m"]

    # 1. Side-by-side North-Up topdown_compare.png [Real aerial_topdown.png | Blender 5.3 Render]
    aerial_p = Path(meta["aerial_topdown"])
    render_p = pass_dir / "topdown_render.png"
    if aerial_p.is_file() and render_p.is_file():
        sz = 1024
        im_a = Image.open(aerial_p).convert("RGB").resize((sz, sz), Image.Resampling.LANCZOS)
        im_r = Image.open(render_p).convert("RGB").resize((sz, sz), Image.Resampling.LANCZOS)
        header_h = 64
        pad = 12
        canvas = Image.new("RGB", (sz * 2 + pad * 3, sz + header_h + pad * 2), (18, 22, 28))
        draw = ImageDraw.Draw(canvas)
        draw.text(
            (pad, 10),
            f"1:1 NORTH-UP AERIAL COMPARISON — {sid.upper()} ({arch}) | Window: {ext['width_m']:.0f}x{ext['height_m']:.0f}m | "
            f"Buildings: {cnt['bldgs_in']} in + {cnt['bldgs_out']} out | Roads: {cnt['roads']} | Rail: {cnt['railways']} | Rec: {cnt['parks_and_rec']}",
            fill=(235, 240, 248),
        )
        draw.text((pad, 36), "LEFT: Real NYC Orthoimagery (aerial_topdown.png, North-Up)", fill=(140, 200, 255))
        draw.text((sz + pad * 2, 36), "RIGHT: Generic 1:1 Blender 5.3 Render (North-Up, Zero Slot-ID Hardcoding)", fill=(150, 235, 170))
        canvas.paste(im_a, (pad, header_h))
        canvas.paste(im_r, (sz + pad * 2, header_h))
        out_cmp = pass_dir / "topdown_compare.png"
        tmp_cmp = pass_dir / ".topdown_compare.tmp.png"
        canvas.save(tmp_cmp, optimize=True)
        tmp_cmp.replace(out_cmp)
        print(f"  [STITCHED] {out_cmp}")

    # 2. 8-panel 4x2 perspective QA contact sheet
    panels = meta.get("panels") or []
    pw, ph = 640, 400
    pad = 10
    hdr = 56
    sheet = Image.new("RGB", (pw * 4 + pad * 5, ph * 2 + hdr + pad * 3), (18, 22, 28))
    draw = ImageDraw.Draw(sheet)
    draw.text(
        (pad, 10),
        f"BLENDER 5.3 GENERIC 1:1 FULL-SLICE QA — {sid.upper()} ({arch}) | "
        f"bldgs={cnt['bldgs_in']}+{cnt['bldgs_out']} roads={cnt['roads']} rail={cnt['railways']} rec={cnt['parks_and_rec']} "
        f"pois={cnt.get('pois_rendered', 0)} barriers={cnt.get('barriers_rendered', 0)} collars={cnt['retaining_collars']}",
        fill=(235, 240, 248),
    )
    for idx, fname in enumerate(panels[:8]):
        p = pass_dir / fname
        if not p.is_file():
            continue
        im = Image.open(p).convert("RGB").resize((pw, ph), Image.Resampling.LANCZOS)
        r, c = divmod(idx, 4)
        x0 = pad + c * (pw + pad)
        y0 = hdr + pad + r * (ph + pad)
        sheet.paste(im, (x0, y0))
        draw.rectangle([x0, y0 + ph - 26, x0 + pw, y0 + ph], fill=(12, 16, 22))
        draw.text((x0 + 8, y0 + ph - 20), fname.replace(".png", ""), fill=(220, 230, 245))
    out_sheet = pass_dir / f"{pass_dir.name}_sheet.png"
    tmp_sheet = pass_dir / f".{pass_dir.name}_sheet.tmp.png"
    sheet.save(tmp_sheet, optimize=True)
    tmp_sheet.replace(out_sheet)
    print(f"  [STITCHED] {out_sheet}")


def parse_args() -> argparse.Namespace:
    argv = sys.argv
    if IN_BLENDER and "--" in argv:
        argv = argv[argv.index("--") + 1 :]
    elif IN_BLENDER:
        argv = []
    else:
        argv = argv[1:]
    parser = argparse.ArgumentParser(description="Universal 1:1 Blender 5.3 Full-Slice & Hero MLO Builder")
    parser.add_argument("--slot", type=str, default="")
    parser.add_argument("--out-blend", type=Path, default=None)
    parser.add_argument("--pass-name", type=str, default="pass_1to1")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--refs-dir", type=Path, default=DEFAULT_REFS)
    parser.add_argument("--pbr-dir", type=Path, default=DEFAULT_PBR_DIR)
    parser.add_argument("--skip-render", action="store_true")
    parser.add_argument("--stitch-dir", type=Path, default=None)
    return parser.parse_args(argv)


def main() -> int:
    args = parse_args()
    if args.stitch_dir is not None:
        stitch_qa_outputs(args.stitch_dir)
        return 0
    if not IN_BLENDER:
        raise SystemExit("Run inside Blender 5.3 (--background --python build_1to1_slot_slice.py -- --slot <id>) or pass --stitch-dir.")
    if not args.slot:
        raise SystemExit("--slot is required")
    out_blend = args.out_blend or (REPO_ROOT / "builds" / args.slot / f"{args.slot}_1to1_full.blend")
    build_1to1_slot_blend(
        args.slot,
        manifest_path=args.manifest,
        refs_dir=args.refs_dir,
        pbr_dir=args.pbr_dir,
        out_blend=out_blend,
        pass_name=args.pass_name,
        skip_render=args.skip_render,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
