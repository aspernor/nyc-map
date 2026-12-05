#!/usr/bin/env python3
"""Standalone FiveM Gen9 Custom NYC Prop Library Compiler (`[props]/nyc_custom_props`).

Generates clean-IP, 1:1 real-scale Layer 2 `.glb` meshes for the core
`NYC_PROPS_LIB` catalog (organic low-poly trees <= 180 tris, street lamps,
traffic signals, hydrants, bus shelters, muni-meters, benches, trash bins,
dumpsters, basketball hoops, court fences, bike racks, planters, keep-right
beacons, bike delineators, and interior lobby/apartment fixtures) and compiles
them into a FiveFury-validated FiveM Gen9 resource:

    builds/props/fivem_out/[props]/nyc_custom_props/
        fxmanifest.lua
        props_build_report.json
        stream_enhanced/
            nyc_custom_props.ytd     (BC7 mipmapped <= 14 MB)
            nyc_props.ytyp           (BaseArchetypeDefs for all custom props)
            nyc_prop_<name>.ydr      (<= 8 MB each)
            nyc_prop_<name>.ybn      (<= 4,000 collision tris each)

Zero real-world brands, zero server branding, zero vanilla GTA V asset copying.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import shutil
import sys
from typing import Any

import fivefury as ff
from fivefury import (
    ArchetypeAssetType,
    ArchetypeFlags,
    BaseArchetypeDef,
    GameTarget,
    Ytyp,
    coerce_game_target,
    register_names,
    save_ytyp,
)
import numpy as np
import trimesh

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from targets.fivem_gtav.compiler.compile_fivem import (  # noqa: E402
    DEFAULT_TEXCONV_PATH,
    MAX_YDR_BYTES,
    MAX_YTD_BYTES,
    _compile_glb_to_ybn,
    _compile_glb_to_ydr,
    _compile_pbr_ytd,
    _write_fxmanifest,
)

DEFAULT_PBR_DIR = REPO_ROOT / "preview" / "master_ir" / "bx_rpt_slice" / "base_world" / "pbr"
DEFAULT_MASTER_IR_DIR = REPO_ROOT / "builds" / "props" / "master_ir"
DEFAULT_FIVEM_OUT_DIR = REPO_ROOT / "builds" / "props" / "fivem_out" / "[props]" / "nyc_custom_props"
MAX_PROP_COLLISION_TRIS = 4000


# ---------------------------------------------------------------------------
# Lightweight Pure-Trimesh Clean-IP Prop Builders (Y-up glTF 2.0)
# ---------------------------------------------------------------------------

class PropMeshAssembler:
    """Builds multi-material Y-up glTF 2.0 trimesh.Scene from Z-up local meter primitives."""

    def __init__(self) -> None:
        self._by_mat: dict[str, list[trimesh.Trimesh]] = {}

    def _add_zup_mesh(self, mesh: trimesh.Trimesh, mat: str) -> None:
        # Convert Z-up (x, y, z) -> glTF Y-up (x, z, -y) so compile_fivem gltf_yup_to_gta_zup restores Z-up!
        v = np.asarray(mesh.vertices, dtype=np.float64)
        v_yup = np.column_stack([v[:, 0], v[:, 2], -v[:, 1]])
        # Auto box-projected UV coordinates for clean PBR binding
        uv = np.column_stack([v[:, 0] * 0.5 + v[:, 1] * 0.5, v[:, 2] * 0.5])
        m = trimesh.Trimesh(vertices=v_yup, faces=np.asarray(mesh.faces, dtype=np.int64), process=False)
        m.visual = trimesh.visual.TextureVisuals(
            uv=uv,
            material=trimesh.visual.material.PBRMaterial(name=mat),
        )
        self._by_mat.setdefault(mat, []).append(m)

    def add_box(self, x0: float, y0: float, z0: float, x1: float, y1: float, z1: float, mat: str) -> None:
        ext = (max(1e-3, x1 - x0), max(1e-3, y1 - y0), max(1e-3, z1 - z0))
        b = trimesh.creation.box(extents=ext)
        b.apply_translation((0.5 * (x0 + x1), 0.5 * (y0 + y1), 0.5 * (z0 + z1)))
        self._add_zup_mesh(b, mat)

    def add_cylinder(
        self,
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
        """Tapered N-sided cylinder from z0 to z1 (strictly low-poly)."""
        verts: list[tuple[float, float, float]] = []
        faces: list[tuple[int, int, int]] = []
        for i in range(sections):
            ang = 2.0 * math.pi * i / sections
            verts.append((cx + r_bot * math.cos(ang), cy + r_bot * math.sin(ang), z0))
        for i in range(sections):
            ang = 2.0 * math.pi * i / sections
            verts.append((cx + lean_xy[0] + r_top * math.cos(ang), cy + lean_xy[1] + r_top * math.sin(ang), z1))
        for i in range(sections):
            j = (i + 1) % sections
            faces.append((i, j, sections + j))
            faces.append((i, sections + j, sections + i))
        self._add_zup_mesh(trimesh.Trimesh(vertices=verts, faces=faces, process=False), mat)

    def add_icosphere(
        self,
        cx: float,
        cy: float,
        cz: float,
        rx: float,
        ry: float,
        rz: float,
        mat: str,
    ) -> None:
        """20-triangle organic deformed icosahedron lobe (super lean!)."""
        ico = trimesh.creation.icosphere(subdivisions=0, radius=1.0)
        v = np.asarray(ico.vertices, dtype=np.float64)
        v[:, 0] = v[:, 0] * rx + cx
        v[:, 1] = v[:, 1] * ry + cy
        v[:, 2] = v[:, 2] * rz + cz
        self._add_zup_mesh(trimesh.Trimesh(vertices=v, faces=ico.faces, process=False), mat)

    def to_scene(self) -> tuple[trimesh.Scene, int]:
        scene = trimesh.Scene()
        total_tris = 0
        for mat, parts in self._by_mat.items():
            merged = trimesh.util.concatenate(parts) if len(parts) > 1 else parts[0]
            merged.visual = trimesh.visual.TextureVisuals(
                uv=merged.visual.uv,
                material=trimesh.visual.material.PBRMaterial(name=mat),
            )
            scene.add_geometry(merged, geom_name=f"mesh_{mat.lower()}")
            total_tris += int(len(merged.faces))
        return scene, total_tris


def _build_organic_tree(scale: float = 1.0) -> PropMeshAssembler:
    """Organic low-poly NYC street/park tree (<= 180 tris: tapered trunk + 3 limbs + 4 icosahedron lobes)."""
    p = PropMeshAssembler()
    # 6-sided tapered bark trunk (12 tris)
    p.add_cylinder(0.0, 0.0, 0.0, 3.2 * scale, 0.24 * scale, 0.14 * scale, 6, "WallSurface_BrownBrick_Plain", lean_xy=(0.08 * scale, -0.05 * scale))
    # 3 angled 4-sided structural branches (24 tris)
    for ang_deg, dx, dy in ((20.0, 0.65, 0.30), (145.0, -0.58, 0.42), (265.0, -0.10, -0.68)):
        _ = ang_deg
        p.add_cylinder(0.05 * scale, 0.0, 2.55 * scale, 4.1 * scale, 0.10 * scale, 0.05 * scale, 4, "WallSurface_BrownBrick_Plain", lean_xy=(dx * scale, dy * scale))
    # 4 asymmetric multi-lobe 20-tri icosahedron leaf clusters (80 tris -> total = 116 tris <= 180!)
    p.add_icosphere(0.0, 0.0, 5.1 * scale, 1.85 * scale, 1.75 * scale, 1.35 * scale, "Ground_Grass")
    p.add_icosphere(0.95 * scale, 0.45 * scale, 4.55 * scale, 1.25 * scale, 1.15 * scale, 0.95 * scale, "RoofSurface_Green")
    p.add_icosphere(-0.88 * scale, 0.52 * scale, 4.65 * scale, 1.20 * scale, 1.25 * scale, 0.95 * scale, "Ground_Grass")
    p.add_icosphere(-0.15 * scale, -0.92 * scale, 4.45 * scale, 1.30 * scale, 1.15 * scale, 0.90 * scale, "RoofSurface_Green")
    return p


def _build_streetlight(arms: int = 1, cobra: bool = False) -> PropMeshAssembler:
    p = PropMeshAssembler()
    p.add_box(-0.15, -0.15, 0.0, 0.15, 0.15, 0.72, "Fence_Metal")
    p.add_cylinder(0.0, 0.0, 0.72, 6.85, 0.09, 0.06, 6, "Fence_Metal")
    for sgn in ((1.0,) if arms == 1 else (-1.0, 1.0)):
        arm_l = 2.2 if cobra else 1.5
        p.add_box(min(0.0, sgn * arm_l), -0.05, 6.60, max(0.0, sgn * arm_l), 0.05, 6.74, "Fence_Metal")
        hx = sgn * (arm_l - 0.15)
        p.add_box(hx - 0.30, -0.16, 6.46, hx + 0.30, 0.16, 6.64, "WallSurface_Concrete_Plain")
    return p


def _build_traffic_signal() -> PropMeshAssembler:
    p = PropMeshAssembler()
    p.add_box(-0.16, -0.16, 0.0, 0.16, 0.16, 0.80, "Fence_Metal")
    p.add_cylinder(0.0, 0.0, 0.80, 5.60, 0.10, 0.08, 6, "Fence_Metal")
    p.add_box(0.0, -0.06, 5.15, 3.2, 0.06, 5.30, "Fence_Metal")
    for sx in (1.4, 2.8):
        p.add_box(sx - 0.18, -0.16, 4.25, sx + 0.18, 0.16, 5.20, "Surface_Playground_Yellow")
    return p


def _build_fire_hydrant() -> PropMeshAssembler:
    p = PropMeshAssembler()
    p.add_cylinder(0.0, 0.0, 0.0, 0.74, 0.15, 0.14, 8, "Surface_Playground_Red")
    p.add_box(-0.20, -0.07, 0.42, 0.20, 0.07, 0.56, "Fence_Metal")
    p.add_cylinder(0.0, 0.0, 0.74, 0.88, 0.16, 0.10, 8, "Fence_Metal")
    return p


def _build_bus_shelter() -> PropMeshAssembler:
    p = PropMeshAssembler()
    for sx in (-1.65, 1.65):
        for sy in (-0.62, 0.62):
            p.add_box(sx - 0.06, sy - 0.06, 0.0, sx + 0.06, sy + 0.06, 2.55, "Fence_Metal")
    p.add_box(-1.60, -0.62, 0.28, 1.60, -0.54, 2.38, "WallSurface_Glass")
    p.add_box(-1.66, -0.58, 0.28, -1.58, 0.58, 2.38, "WallSurface_Glass")
    p.add_box(-1.95, -0.84, 2.52, 1.95, 1.00, 2.70, "Fence_Metal")
    p.add_box(-1.10, -0.45, 0.42, 1.10, 0.05, 0.50, "WallSurface_BrownBrick_Plain")
    return p


def _build_muni_meter() -> PropMeshAssembler:
    p = PropMeshAssembler()
    p.add_box(-0.16, -0.16, 0.0, 0.16, 0.16, 0.35, "WallSurface_Concrete_Plain")
    p.add_box(-0.19, -0.14, 0.35, 0.19, 0.14, 1.52, "Fence_Metal")
    p.add_box(-0.15, -0.11, 1.52, 0.15, 0.11, 1.60, "Surface_BikeLane_Green")
    return p


def _build_bench(with_back: bool = True) -> PropMeshAssembler:
    p = PropMeshAssembler()
    p.add_box(-0.95, -0.28, 0.42, 0.95, 0.28, 0.50, "WallSurface_BrownBrick_Plain")
    if with_back:
        p.add_box(-0.95, -0.28, 0.50, 0.95, -0.20, 0.92, "WallSurface_BrownBrick_Plain")
    for sx in (-0.78, 0.78):
        p.add_box(sx - 0.06, -0.26, 0.0, sx + 0.06, 0.26, 0.44, "Fence_Metal")
    return p


def _build_trash_bin() -> PropMeshAssembler:
    p = PropMeshAssembler()
    p.add_cylinder(0.0, 0.0, 0.0, 0.88, 0.28, 0.30, 8, "Fence_Metal")
    return p


def _build_trash_dumpster() -> PropMeshAssembler:
    p = PropMeshAssembler()
    p.add_box(-0.95, -0.65, 0.08, 0.95, 0.65, 1.35, "RoofSurface_Green")
    p.add_box(-0.98, -0.68, 1.35, 0.98, 0.68, 1.44, "Fence_Metal")
    return p


def _build_basketball_hoop() -> PropMeshAssembler:
    p = PropMeshAssembler()
    # Concrete footing & round galvanized NYC Parks gooseneck pole
    p.add_cylinder(0.0, 0.0, 0.0, 0.14, 0.14, 0.12, 10, "WallSurface_Concrete_Plain")
    p.add_cylinder(0.0, 0.0, 0.12, 3.06, 0.075, 0.070, 12, "Fence_Metal")
    p.add_cylinder(0.0, 0.0, 3.03, 3.24, 0.070, 0.068, 10, "Fence_Metal", lean_xy=(0.20, 0.0))
    p.add_cylinder(0.20, 0.0, 3.22, 3.36, 0.068, 0.064, 10, "Fence_Metal", lean_xy=(0.30, 0.0))
    p.add_cylinder(0.50, 0.0, 3.34, 3.42, 0.064, 0.060, 10, "Fence_Metal", lean_xy=(0.38, 0.0))
    p.add_box(0.84, -0.20, 3.16, 0.90, 0.20, 3.54, "Fence_Metal")

    # Regulation backboard (1.82 m x 1.07 m) + steel frame + red shooter's square
    p.add_box(0.88, -0.91, 2.90, 0.94, 0.91, 3.97, "WallSurface_Concrete_Plain")
    p.add_box(0.93, -0.92, 2.89, 0.96, 0.92, 2.94, "Fence_Metal")
    p.add_box(0.93, -0.92, 3.93, 0.96, 0.92, 3.98, "Fence_Metal")
    p.add_box(0.93, -0.92, 2.89, 0.96, -0.87, 3.98, "Fence_Metal")
    p.add_box(0.93, 0.87, 2.89, 0.96, 0.92, 3.98, "Fence_Metal")
    p.add_box(0.935, -0.30, 3.05, 0.955, 0.30, 3.09, "Surface_Playground_Red")
    p.add_box(0.935, -0.30, 3.47, 0.955, 0.30, 3.51, "Surface_Playground_Red")
    p.add_box(0.935, -0.30, 3.05, 0.955, -0.26, 3.51, "Surface_Playground_Red")
    p.add_box(0.935, 0.26, 3.05, 0.955, 0.30, 3.51, "Surface_Playground_Red")

    # Rim mounting bracket + 16-segment circular regulation orange rim (r=0.228 m at z=3.05 m)
    p.add_box(0.94, -0.055, 3.00, 1.02, 0.055, 3.07, "Surface_Playground_Red")
    rim_cx, rim_r, rim_z, segs = 1.22, 0.228, 3.05, 16
    chord = 2.0 * rim_r * math.sin(math.pi / segs) + 0.012
    for k in range(segs):
        am = 2.0 * math.pi * (k + 0.5) / segs
        seg = trimesh.creation.box(extents=(0.026, chord, 0.026))
        rot = trimesh.transformations.rotation_matrix(am, [0.0, 0.0, 1.0])
        seg.apply_transform(rot)
        seg.apply_translation((rim_cx + rim_r * math.cos(am), rim_r * math.sin(am), rim_z))
        p._add_zup_mesh(seg, "Surface_Playground_Red")

    # Hanging 24-strand tapered diamond chain net (z=3.03 down to z=2.60)
    n_net = 12
    for k in range(n_net):
        a0 = 2.0 * math.pi * k / n_net
        a_cw = 2.0 * math.pi * ((k + 1) % n_net) / n_net
        a_ccw = 2.0 * math.pi * ((k - 1) % n_net) / n_net
        tx, ty = rim_cx + 0.215 * math.cos(a0), 0.215 * math.sin(a0)
        for ab in (a_cw, a_ccw):
            bx, by = rim_cx + 0.135 * math.cos(ab), 0.135 * math.sin(ab)
            p.add_cylinder(bx, by, 2.60, 3.03, 0.006, 0.006, 4, "WallSurface_Concrete_Plain", lean_xy=(tx - bx, ty - by))
    return p


def _build_court_fence() -> PropMeshAssembler:
    p = PropMeshAssembler()
    p.add_box(-1.5, -0.10, 0.0, 1.5, 0.10, 0.16, "WallSurface_Concrete_Plain")
    for sx in (-1.45, 0.0, 1.45):
        p.add_box(sx - 0.04, -0.04, 0.16, sx + 0.04, 0.04, 3.40, "Fence_Metal")
    for sz in (0.25, 1.80, 3.34):
        p.add_box(-1.5, -0.03, sz, 1.5, 0.03, sz + 0.06, "Fence_Metal")
    return p


def _build_bike_rack() -> PropMeshAssembler:
    p = PropMeshAssembler()
    for off in (-0.75, 0.0, 0.75):
        p.add_box(off - 0.035, -0.34, 0.0, off + 0.035, -0.27, 0.82, "Fence_Metal")
        p.add_box(off - 0.035, 0.27, 0.0, off + 0.035, 0.34, 0.82, "Fence_Metal")
        p.add_box(off - 0.04, -0.34, 0.76, off + 0.04, 0.34, 0.84, "Fence_Metal")
    return p


def _build_planter() -> PropMeshAssembler:
    p = PropMeshAssembler()
    p.add_box(-0.85, -0.85, 0.0, 0.85, 0.85, 0.65, "WallSurface_Concrete_Plain")
    p.add_box(-0.72, -0.72, 0.65, 0.72, 0.72, 1.05, "Ground_Grass")
    return p


def _build_keep_right() -> PropMeshAssembler:
    p = PropMeshAssembler()
    p.add_box(-0.14, -0.14, 0.0, 0.14, 0.14, 0.92, "Surface_Playground_Yellow")
    p.add_box(-0.05, -0.05, 0.92, 0.05, 0.05, 2.15, "Fence_Metal")
    p.add_box(-0.24, -0.04, 1.55, 0.24, 0.04, 2.12, "Road_Markings")
    return p


def _build_delineator() -> PropMeshAssembler:
    p = PropMeshAssembler()
    p.add_box(-0.09, -0.09, 0.0, 0.09, 0.09, 0.06, "Fence_Metal")
    p.add_box(-0.045, -0.045, 0.06, 0.045, 0.045, 0.86, "Road_Markings")
    p.add_box(-0.05, -0.05, 0.62, 0.05, 0.05, 0.72, "Surface_BikeLane_Green")
    return p


def _build_mailbox_bank() -> PropMeshAssembler:
    p = PropMeshAssembler()
    p.add_box(-0.85, -0.22, 0.85, 0.85, 0.22, 1.85, "Fence_Metal")
    p.add_box(-0.78, 0.20, 0.92, 0.78, 0.24, 1.78, "WallSurface_Concrete_Plain")
    return p


def _build_unit_table() -> PropMeshAssembler:
    p = PropMeshAssembler()
    p.add_box(-0.65, -0.45, 0.72, 0.65, 0.45, 0.78, "WallSurface_BrownBrick_Plain")
    for sx in (-0.58, 0.58):
        for sy in (-0.38, 0.38):
            p.add_box(sx - 0.03, sy - 0.03, 0.0, sx + 0.03, sy + 0.03, 0.72, "Fence_Metal")
    return p


NYC_CUSTOM_PROP_CATALOG: dict[str, Any] = {
    "nyc_prop_tree_street": lambda: _build_organic_tree(0.92),
    "nyc_prop_tree_park": lambda: _build_organic_tree(1.12),
    "nyc_prop_streetlight_single": lambda: _build_streetlight(arms=1, cobra=False),
    "nyc_prop_streetlight_double": lambda: _build_streetlight(arms=2, cobra=False),
    "nyc_prop_streetlight_cobra": lambda: _build_streetlight(arms=1, cobra=True),
    "nyc_prop_traffic_signal": _build_traffic_signal,
    "nyc_prop_fire_hydrant": _build_fire_hydrant,
    "nyc_prop_bus_shelter": _build_bus_shelter,
    "nyc_prop_muni_meter": _build_muni_meter,
    "nyc_prop_bench_park": lambda: _build_bench(with_back=True),
    "nyc_prop_bench_courtyard": lambda: _build_bench(with_back=False),
    "nyc_prop_trash_bin": _build_trash_bin,
    "nyc_prop_trash_dumpster": _build_trash_dumpster,
    "nyc_prop_basketball_hoop": _build_basketball_hoop,
    "nyc_prop_court_fence": _build_court_fence,
    "nyc_prop_bike_rack": _build_bike_rack,
    "nyc_prop_planter": _build_planter,
    "nyc_prop_keep_right": _build_keep_right,
    "nyc_prop_delineator": _build_delineator,
    "nyc_prop_lobby_bench": lambda: _build_bench(with_back=False),
    "nyc_prop_mailbox_bank": _build_mailbox_bank,
    "nyc_prop_unit_table": _build_unit_table,
}


def compile_nyc_custom_props(
    *,
    pbr_dir: Path = DEFAULT_PBR_DIR,
    master_ir_dir: Path = DEFAULT_MASTER_IR_DIR,
    out_resource_dir: Path = DEFAULT_FIVEM_OUT_DIR,
    game: str | GameTarget = "gta5_enhanced",
    texconv_path: Path = DEFAULT_TEXCONV_PATH,
) -> dict[str, Any]:
    """Export all core NYC_PROPS_LIB GLBs and compile into FiveM Gen9 `[props]/nyc_custom_props`."""
    game_target = coerce_game_target(game)
    stream_folder = "stream_enhanced" if game_target is GameTarget.GTA5_ENHANCED else "stream"
    stream_dir = out_resource_dir / stream_folder
    meshes_dir = master_ir_dir / "meshes"
    meshes_dir.mkdir(parents=True, exist_ok=True)
    stream_dir.mkdir(parents=True, exist_ok=True)

    # 1. Compile shared BC7 mipmapped PBR texture dictionary `nyc_custom_props.ytd`
    txd_name = "nyc_custom_props"
    ytd_path = stream_dir / f"{txd_name}.ytd"
    ytd_tex_names, ytd_bytes = _compile_pbr_ytd(
        pbr_dir,
        ytd_path,
        out_resource_dir / ".tmp_texconv",
        game_target=game_target,
        texconv_path=texconv_path,
    )
    if ytd_bytes > MAX_YTD_BYTES:
        raise ValueError(f"nyc_custom_props.ytd exceeded 14 MB cap ({ytd_bytes} bytes)")

    archetypes: list[BaseArchetypeDef] = []
    used_names: list[str] = [txd_name, "nyc_props", *ytd_tex_names]
    props_meta: dict[str, dict[str, Any]] = {}

    # 2. Export GLB + compile `.ydr` & `.ybn` + FiveFury validate each prop
    for prop_name, builder_fn in sorted(NYC_CUSTOM_PROP_CATALOG.items()):
        asm = builder_fn()
        scene, tri_count = asm.to_scene()
        if prop_name.startswith("nyc_prop_tree_") and tri_count > 180:
            raise ValueError(f"Organic tree {prop_name} exceeded 180 tri cap ({tri_count} tris)")
        if tri_count > MAX_PROP_COLLISION_TRIS:
            raise ValueError(f"Prop {prop_name} exceeded {MAX_PROP_COLLISION_TRIS} collision tri cap ({tri_count} tris)")

        glb_path = meshes_dir / f"{prop_name}.glb"
        scene.export(glb_path)

        ydr_path = stream_dir / f"{prop_name}.ydr"
        ydr_bytes, (bb_min, bb_max, bs_centre, bs_radius) = _compile_glb_to_ydr(
            glb_path,
            ydr_path,
            archetype_name=prop_name,
            available_textures=ytd_tex_names,
            game_target=game_target,
        )
        if ydr_bytes > MAX_YDR_BYTES:
            raise ValueError(f"{prop_name}.ydr exceeded 8 MB cap ({ydr_bytes} bytes)")
        ff.read_ydr(ydr_path.read_bytes()).validate().raise_for_errors()

        ybn_path = stream_dir / f"{prop_name}.ybn"
        ybn_bytes = _compile_glb_to_ybn(
            glb_path,
            ybn_path,
            hd_meta={},
            game_target=game_target,
            world_offset=(0.0, 0.0, 0.0),
        )
        ff.read_ybn(ybn_path.read_bytes())

        used_names.append(prop_name)
        archetypes.append(
            BaseArchetypeDef(
                name=prop_name,
                asset_name=prop_name,
                asset_type=ArchetypeAssetType.DRAWABLE,
                texture_dictionary=txd_name,
                physics_dictionary=prop_name,
                lod_dist=95.0,
                hd_texture_dist=60.0,
                flags=int(ArchetypeFlags.IS_FIXED),
                bb_min=bb_min,
                bb_max=bb_max,
                bs_centre=bs_centre,
                bs_radius=max(0.25, float(bs_radius)),
            )
        )
        props_meta[prop_name] = {
            "tris": tri_count,
            "ydr_bytes": ydr_bytes,
            "ybn_bytes": ybn_bytes,
        }

    # 3. Write & validate `nyc_props.ytyp` + `fxmanifest.lua`
    register_names(used_names)
    ytyp_obj = Ytyp(name="nyc_props", archetypes=archetypes)
    ytyp_path = stream_dir / "nyc_props.ytyp"
    save_ytyp(ytyp_obj, ytyp_path)
    ff.read_ytyp(ytyp_path.read_bytes())
    ff.read_ytd(ytd_path.read_bytes())

    _write_fxmanifest(out_resource_dir, stream_folder=stream_folder, ytyp_name="nyc_props")

    # Clean scratch dir
    tmp_dir = out_resource_dir / ".tmp_texconv"
    if tmp_dir.is_dir():
        shutil.rmtree(tmp_dir, ignore_errors=True)

    max_ydr = max((m["ydr_bytes"] for m in props_meta.values()), default=0)
    report = {
        "resource": "nyc_custom_props",
        "game": game_target.value,
        "stream_folder": stream_folder,
        "prop_count": len(props_meta),
        "ytd_bytes": ytd_bytes,
        "max_ydr_bytes": max_ydr,
        "max_prop_tris": max((m["tris"] for m in props_meta.values()), default=0),
        "fivefury_valid": True,
        "within_budget": ytd_bytes <= MAX_YTD_BYTES and max_ydr <= MAX_YDR_BYTES,
        "props": props_meta,
    }
    (out_resource_dir / "props_build_report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(
        f"[PROPS OK] nyc_custom_props | count={len(props_meta)} | ytd={ytd_bytes/1048576:.2f}MB | "
        f"max_ydr={max_ydr/1024:.1f}KB | max_tris={report['max_prop_tris']} | FiveFury=PASS"
    )
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compile standalone FiveM Gen9 [props]/nyc_custom_props resource.")
    parser.add_argument("--pbr-dir", type=Path, default=DEFAULT_PBR_DIR)
    parser.add_argument("--master-ir-dir", type=Path, default=DEFAULT_MASTER_IR_DIR)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_FIVEM_OUT_DIR)
    parser.add_argument("--game", type=str, default="gta5_enhanced")
    args = parser.parse_args(argv)
    compile_nyc_custom_props(
        pbr_dir=args.pbr_dir,
        master_ir_dir=args.master_ir_dir,
        out_resource_dir=args.out_dir,
        game=args.game,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
