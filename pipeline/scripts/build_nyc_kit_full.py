#!/usr/bin/env python3
"""
Full 24-Piece NYC Map Architectural & Streetscape Kit Builder (Photogrammetry PBR)
- Extends pipeline/scripts/build_nyc_kit.py (12 core modules -> 24 full-city modules).
- Automatically fixes the v3 blue-metal cast, brownstone linear tone, curved-bay sill
  closure, and studio bounce fill light.
- Reuses your cached Poly Haven CC0 photogrammetry maps in assets/textures_pbr/.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import json
import math
import shutil
import socketserver
import sys
import webbrowser
from pathlib import Path
from typing import Dict, List, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_nyc_kit as base_kit  # noqa: E402

MeshBuilder = base_kit.MeshBuilder
Vec3 = Tuple[float, float, float]


# ---------------------------------------------------------------------------
# Material Upgrades (Fixes v3 Metal/Brownstone Tints + Adds 14 NYC Materials)
# ---------------------------------------------------------------------------

def build_full_material_catalog(ph_tex: Dict[str, Dict[str, bytes]], cache_dir: Path) -> Dict[str, dict]:
    mats = base_kit.build_material_catalog(ph_tex, cache_dir)

    def tinted_scanned(tex_id: str, tint: List[float], rough: float, metal: float, nscale: float = 0.6, keep_albedo: bool = False) -> dict:
        t = ph_tex[tex_id]
        out: dict = {
            "normal": t["normal"],
            "orm": t["orm"],
            "mime": t["mime"],
            "baseColorFactor": tint,
            "roughnessFactor": rough,
            "metallicFactor": metal,
            "normal_scale": nscale,
            "ao_strength": 0.85,
        }
        if keep_albedo:
            out["albedo"] = t["albedo"]
        return out

    # Fix v3 brownstone linear depth & strip blue paint from neutral structural metals
    mats["brownstone"] = tinted_scanned("plastered_wall", [0.29, 0.165, 0.125, 1.0], 0.95, 0.0, 0.70, keep_albedo=True)
    mats["brownstone_dark"] = tinted_scanned("plastered_wall", [0.19, 0.105, 0.080, 1.0], 0.98, 0.0, 0.80, keep_albedo=True)
    mats["galvanized_steel"] = tinted_scanned("blue_metal_plate", [0.58, 0.60, 0.62, 1.0], 0.50, 0.88, 0.55)
    mats["aluminum"] = tinted_scanned("blue_metal_plate", [0.76, 0.78, 0.80, 1.0], 0.34, 0.92, 0.35)
    mats["window_frame"] = tinted_scanned("blue_metal_plate", [0.06, 0.065, 0.07, 1.0], 0.58, 0.40, 0.40)
    mats["hoop_orange"] = tinted_scanned("blue_metal_plate", [0.85, 0.16, 0.02, 1.0], 0.42, 0.35, 0.45)
    mats["backboard_white"] = tinted_scanned("blue_metal_plate", [0.82, 0.82, 0.79, 1.0], 0.50, 0.15, 0.40)
    mats["ac_beige"] = tinted_scanned("blue_metal_plate", [0.64, 0.61, 0.54, 1.0], 0.64, 0.15, 0.45)

    # New authentic NYC streetscape & transit PBR materials
    mats["subway_green"] = tinted_scanned("rusty_metal_04", [0.055, 0.175, 0.115, 1.0], 0.52, 0.65, 0.60)
    mats["shed_green"] = tinted_scanned("wood_plank_wall", [0.055, 0.165, 0.085, 1.0], 0.86, 0.05, 0.55)
    mats["el_steel"] = tinted_scanned("rusty_metal_04", [0.16, 0.19, 0.18, 1.0], 0.68, 0.78, 0.85, keep_albedo=True)
    mats["signal_yellow"] = tinted_scanned("blue_metal_plate", [0.92, 0.56, 0.02, 1.0], 0.38, 0.35, 0.40)
    mats["sign_green"] = tinted_scanned("blue_metal_plate", [0.03, 0.28, 0.11, 1.0], 0.42, 0.25, 0.25)
    mats["usps_blue"] = tinted_scanned("blue_metal_plate", [0.035, 0.095, 0.26, 1.0], 0.42, 0.55, 0.45)
    mats["hydrant_black"] = tinted_scanned("rusty_metal_04", [0.045, 0.048, 0.052, 1.0], 0.46, 0.75, 0.70)
    mats["hydrant_silver"] = tinted_scanned("blue_metal_plate", [0.80, 0.82, 0.84, 1.0], 0.32, 0.90, 0.45)
    mats["white_railing"] = tinted_scanned("blue_metal_plate", [0.84, 0.84, 0.82, 1.0], 0.45, 0.45, 0.30)
    mats["roof_shingle"] = tinted_scanned("asphalt_07", [0.18, 0.18, 0.19, 1.0], 0.92, 0.0, 1.15, keep_albedo=True)
    mats["bench_wood"] = tinted_scanned("wood_plank_wall", [0.58, 0.38, 0.22, 1.0], 0.82, 0.0, 0.85, keep_albedo=True)
    mats["bus_blue"] = tinted_scanned("blue_metal_plate", [0.04, 0.17, 0.46, 1.0], 0.36, 0.30, 0.25)
    mats["ad_panel"] = {
        "baseColorFactor": [0.92, 0.86, 0.74, 1.0],
        "metallicFactor": 0.05,
        "roughnessFactor": 0.25,
        "emissiveFactor": [0.22, 0.20, 0.17],
    }
    mats["globe_green"] = {
        "baseColorFactor": [0.10, 0.62, 0.32, 1.0],
        "metallicFactor": 0.0,
        "roughnessFactor": 0.18,
        "emissiveFactor": [0.12, 0.75, 0.36],
    }
    mats["signal_red"] = {
        "baseColorFactor": [0.95, 0.08, 0.05, 1.0],
        "metallicFactor": 0.0,
        "roughnessFactor": 0.20,
        "emissiveFactor": [1.0, 0.08, 0.04],
    }
    mats["signal_amber"] = {
        "baseColorFactor": [0.95, 0.55, 0.04, 1.0],
        "metallicFactor": 0.0,
        "roughnessFactor": 0.20,
        "emissiveFactor": [0.45, 0.25, 0.02],
    }
    mats["signal_green"] = {
        "baseColorFactor": [0.06, 0.88, 0.35, 1.0],
        "metallicFactor": 0.0,
        "roughnessFactor": 0.20,
        "emissiveFactor": [0.06, 0.72, 0.28],
    }
    return mats


# ---------------------------------------------------------------------------
# 12 New Full-City NYC Architectural & Streetscape Modules
# ---------------------------------------------------------------------------

def build_nyc_subway_entrance() -> MeshBuilder:
    m = MeshBuilder("nyc_subway_entrance")
    # Classic NYC green iron subway stair enclosure (2.3m wide x 4.6m long, entry at +Z)
    W, L = 2.30, 4.60
    curb_h, rail_h = 0.18, 1.12
    # Concrete perimeter curb (left, right, back) + dark stairwell pit floor
    m.add_box(-W / 2, 0.0, -L / 2, -W / 2 + 0.18, curb_h, L / 2, "concrete")
    m.add_box(W / 2 - 0.18, 0.0, -L / 2, W / 2, curb_h, L / 2, "concrete")
    m.add_box(-W / 2, 0.0, -L / 2, W / 2, curb_h, -L / 2 + 0.18, "concrete")
    # Recessed descending subway stairs inside the frame (readable street-level drop)
    for s in range(7):
        z0 = L / 2 - 0.45 - s * 0.46
        z1 = z0 - 0.46
        y_step = max(0.02, 0.14 - s * 0.02)
        m.add_box(-W / 2 + 0.18, 0.0, z1, W / 2 - 0.18, y_step, z0, "concrete_dark", ao=0.65)
        m.add_box(-W / 2 + 0.18, y_step, z0 - 0.04, W / 2 - 0.18, y_step + 0.015, z0, "signal_yellow")
    # Yellow tactile ADA warning strip at top of stairs
    m.add_box(-W / 2 + 0.20, 0.0, L / 2 - 0.42, W / 2 - 0.20, 0.03, L / 2, "signal_yellow")

    # Dark MTA information totem pylon on left side
    m.add_box(-W / 2 - 0.02, 0.0, -0.35, -W / 2 + 0.20, 2.55, 0.25, "window_frame")
    m.add_box(-W / 2 + 0.01, 2.28, -0.33, -W / 2 + 0.17, 2.48, 0.23, "sign_green")

    # Green cast-iron railings (3 sides) + balusters + brushed steel inner handrail
    for side in (-1, 1):
        rx = side * (W / 2 - 0.09)
        m.add_box(rx - 0.045, rail_h - 0.05, -L / 2 + 0.06, rx + 0.045, rail_h, L / 2 - 0.06, "subway_green")
        m.add_box(rx - 0.035, curb_h + 0.08, -L / 2 + 0.06, rx + 0.035, curb_h + 0.13, L / 2 - 0.06, "subway_green")
        m.add_box(rx - 0.035, rail_h - 0.22, -L / 2 + 0.06, rx + 0.035, rail_h - 0.18, L / 2 - 0.06, "subway_green")
        for i in range(20):
            bz = -L / 2 + 0.18 + i * ((L - 0.36) / 19.0)
            m.add_box(rx - 0.014, curb_h + 0.10, bz - 0.014, rx + 0.014, rail_h - 0.04, bz + 0.014, "subway_green")
        # Heavy corner posts
        for pz in (-L / 2 + 0.09, L / 2 - 0.09):
            m.add_box(rx - 0.08, curb_h, pz - 0.08, rx + 0.08, rail_h + 0.12, pz + 0.08, "subway_green")
        # Inner stainless steel grab rail
        ix = side * (W / 2 - 0.22)
        m.add_strut((ix, 0.90, L / 2 - 0.10), (ix, 0.45, -L / 2 + 0.50), 0.022, 8, "aluminum")

    # Back railing closing the rear (-Z)
    bz = -L / 2 + 0.09
    m.add_box(-W / 2 + 0.09, rail_h - 0.05, bz - 0.045, W / 2 - 0.09, rail_h, bz + 0.045, "subway_green")
    m.add_box(-W / 2 + 0.09, curb_h + 0.08, bz - 0.035, W / 2 - 0.09, curb_h + 0.13, bz + 0.035, "subway_green")
    for i in range(9):
        bx = -W / 2 + 0.22 + i * ((W - 0.44) / 8.0)
        m.add_box(bx - 0.014, curb_h + 0.10, bz - 0.014, bx + 0.014, rail_h - 0.04, bz + 0.014, "subway_green")

    # Twin iconic NYC green-over-white subway globe lampposts flanking the entrance
    for gx, gz in ((-W / 2 + 0.09, L / 2 - 0.09), (W / 2 - 0.09, -L / 2 + 0.09)):
        m.add_prism(gx, gz, rail_h, 3.05, 0.095, 0.068, 8, "subway_green")
        m.add_prism(gx, gz, 3.05, 3.16, 0.115, 0.09, 10, "subway_green")
        # Glowing bottom white half + top green half globe
        m.add_prism(gx, gz, 3.16, 3.31, 0.10, 0.19, 12, "led_emissive", smooth=True)
        m.add_prism(gx, gz, 3.31, 3.46, 0.19, 0.11, 12, "globe_green", smooth=True)
        m.add_prism(gx, gz, 3.46, 3.54, 0.11, 0.02, 12, "subway_green")
    return m


def build_nyc_sidewalk_shed() -> MeshBuilder:
    m = MeshBuilder("nyc_sidewalk_shed")
    # Modular 4.8m long x 2.7m wide x 3.8m tall NYC green sidewalk scaffolding tunnel
    L, W, clear_h = 4.80, 2.70, 2.78
    xs = (-L / 2 + 0.18, 0.0, L / 2 - 0.18)
    zs = (-W / 2 + 0.16, W / 2 - 0.16)

    # Timber mudsill pads + vertical galvanized steel scaffold legs
    for x in xs:
        for z in zs:
            m.add_box(x - 0.14, 0.0, z - 0.14, x + 0.14, 0.06, z + 0.14, "cedar_wood")
            m.add_prism(x, z, 0.06, clear_h, 0.055, 0.055, 8, "galvanized_steel", smooth=True)
            # High-visibility yellow/green safety sleeve on lower leg
            m.add_prism(x, z, 0.06, 1.25, 0.064, 0.064, 8, "shed_green", smooth=True)
        # Cross I-beam header spanning width
        m.add_box(x - 0.07, clear_h, -W / 2, x + 0.07, clear_h + 0.18, W / 2, "galvanized_steel")

    # Longitudinal steel stringers + street-side diagonal X-braces
    for z in zs:
        m.add_box(-L / 2, clear_h - 0.10, z - 0.05, L / 2, clear_h + 0.04, z + 0.05, "galvanized_steel")
    for seg_x0, seg_x1 in ((xs[0], xs[1]), (xs[1], xs[2])):
        m.add_strut((seg_x0, 1.55, zs[1]), (seg_x1, clear_h - 0.12, zs[1]), 0.022, 6, "galvanized_steel")
        m.add_strut((seg_x1, 1.55, zs[1]), (seg_x0, clear_h - 0.12, zs[1]), 0.022, 6, "galvanized_steel")

    # Corrugated overhead deck + classic hunter-green NYC DOB plywood parapet apron
    m.add_box(-L / 2, clear_h + 0.18, -W / 2, L / 2, clear_h + 0.28, W / 2, "corrugated_steel")
    m.add_box(-L / 2, clear_h + 0.16, W / 2 - 0.05, L / 2, clear_h + 1.18, W / 2 + 0.04, "shed_green")
    m.add_box(-L / 2, clear_h + 1.14, W / 2 - 0.08, L / 2, clear_h + 1.22, W / 2 + 0.07, "cedar_wood")
    # Side parapet end cap frame
    for x in (-L / 2, L / 2 - 0.06):
        m.add_box(x, clear_h + 0.18, -W / 2, x + 0.06, clear_h + 1.18, W / 2, "shed_green")

    # Twin recessed underside pedestrian work lights
    for lx in (-1.20, 1.20):
        m.add_box(lx - 0.28, clear_h + 0.10, -0.10, lx + 0.28, clear_h + 0.18, 0.10, "window_frame")
        m.add_box(lx - 0.24, clear_h + 0.07, -0.07, lx + 0.24, clear_h + 0.11, 0.07, "led_emissive")
    return m


def build_elevated_subway_bent() -> MeshBuilder:
    m = MeshBuilder("elevated_subway_bent")
    # Modular 8.0m long x 7.4m wide NYC riveted steel elevated train viaduct (Bronx/BK/QNS)
    span_z = 8.00
    col_x = 3.20
    clear_y = 4.95

    # Two massive steel H-columns with beveled concrete vehicle-crash plinths
    for sx in (-col_x, col_x):
        m.add_prism(sx, 0.0, 0.0, 0.65, 0.52, 0.42, 8, "concrete", rot_offset=math.pi / 8)
        # H-beam flanges & web
        m.add_box(sx - 0.24, 0.65, -0.24, sx + 0.24, clear_y + 0.95, -0.15, "el_steel")
        m.add_box(sx - 0.24, 0.65, 0.15, sx + 0.24, clear_y + 0.95, 0.24, "el_steel")
        m.add_box(sx - 0.06, 0.65, -0.15, sx + 0.06, clear_y + 0.95, 0.15, "el_steel")
        # Diagonal riveted knee braces beneath transverse girder
        m.add_strut((sx, clear_y - 1.15, 0.0), (sx - (1.15 if sx > 0 else -1.15), clear_y, 0.0), 0.11, 6, "el_steel")
        m.add_strut((sx, clear_y - 0.95, 0.0), (sx, clear_y, 1.05), 0.09, 6, "el_steel")
        m.add_strut((sx, clear_y - 0.95, 0.0), (sx, clear_y, -1.05), 0.09, 6, "el_steel")

    # Heavy transverse plate cross-girder spanning the avenue
    m.add_box(-col_x - 0.55, clear_y, -0.22, col_x + 0.55, clear_y + 0.98, 0.22, "el_steel")
    m.add_box(-col_x - 0.58, clear_y - 0.06, -0.28, col_x + 0.58, clear_y + 0.04, 0.28, "el_steel")
    m.add_box(-col_x - 0.58, clear_y + 0.94, -0.28, col_x + 0.58, clear_y + 1.04, 0.28, "el_steel")

    # 4 Longitudinal steel track stringer girders running the full 8m bay
    for gx in (-2.55, -0.85, 0.85, 2.55):
        m.add_box(gx - 0.12, clear_y + 0.12, -span_z / 2, gx + 0.12, clear_y + 0.92, span_z / 2, "el_steel")

    # Wooden railroad crossties + dual subway running rails + catwalk handrails
    deck_y = clear_y + 1.04
    for i in range(16):
        tz = -span_z / 2 + 0.25 + i * (span_z / 16.0)
        m.add_box(-3.65, deck_y, tz - 0.10, 3.65, deck_y + 0.15, tz + 0.10, "cedar_wood")
    # 2 sets of steel subway rails (standard 1.435m gauge)
    for track_cx in (-1.70, 1.70):
        for dr in (-0.72, 0.72):
            m.add_box(track_cx + dr - 0.04, deck_y + 0.15, -span_z / 2, track_cx + dr + 0.04, deck_y + 0.28, span_z / 2, "galvanized_steel")
    # Outer maintenance catwalk safety railings
    for side in (-3.65, 3.65):
        m.add_box(side - 0.03, deck_y + 1.02, -span_z / 2, side + 0.03, deck_y + 1.08, span_z / 2, "el_steel")
        m.add_box(side - 0.025, deck_y + 0.55, -span_z / 2, side + 0.025, deck_y + 0.60, span_z / 2, "el_steel")
        for pi in range(5):
            pz = -span_z / 2 + 0.20 + pi * ((span_z - 0.40) / 4.0)
            m.add_box(side - 0.03, deck_y + 0.15, pz - 0.03, side + 0.03, deck_y + 1.08, pz + 0.03, "el_steel")
    return m


def build_nyc_traffic_signal_pole() -> MeshBuilder:
    m = MeshBuilder("nyc_traffic_signal_pole")
    # Authentic NYC DOT corner traffic signal pole with mast arm, yellow heads & street blades
    rot8 = math.pi / 8.0
    m.add_prism(0.0, 0.0, 0.0, 0.10, 0.28, 0.26, 8, "dot_bronze_steel", rot_offset=rot8)
    m.add_prism(0.0, 0.0, 0.10, 1.15, 0.22, 0.15, 8, "dot_bronze_steel", rot_offset=rot8)
    m.add_prism(0.0, 0.0, 1.15, 6.20, 0.135, 0.088, 8, "dot_bronze_steel", rot_offset=rot8)
    m.add_prism(0.0, 0.0, 6.20, 6.32, 0.10, 0.02, 8, "dot_bronze_steel", rot_offset=rot8)

    # Sloped mast arm reaching over travel lanes (+X to 4.2m)
    arm_pts = [(0.08, 4.15, 0.0), (1.80, 4.95, 0.0), (4.20, 5.75, 0.0)]
    m.add_tube(arm_pts, 0.075, 0.048, 8, "dot_bronze_steel")
    # Signal controller cabinet mounted on lower pole
    m.add_box(-0.24, 1.35, -0.18, 0.24, 2.15, 0.18, "subway_green")

    def add_yellow_signal_head(cx: float, cy: float, cz: float) -> None:
        m.add_box(cx - 0.16, cy - 0.48, cz - 0.14, cx + 0.16, cy + 0.48, cz + 0.14, "signal_yellow")
        for ly, mat in ((cy + 0.28, "signal_red"), (cy, "signal_amber"), (cy - 0.28, "signal_green")):
            # Dark visor hood + glowing lens
            m.add_box(cx - 0.12, ly + 0.07, cz + 0.14, cx + 0.12, ly + 0.12, cz + 0.29, "window_frame")
            m.add_box(cx - 0.10, ly - 0.09, cz + 0.13, cx + 0.10, ly + 0.09, cz + 0.16, mat)

    # Overhead mast-arm yellow signal head + secondary pole-mounted signal head
    add_yellow_signal_head(4.05, 5.15, 0.0)
    add_yellow_signal_head(-0.34, 4.15, 0.0)
    m.add_box(-0.20, 4.10, -0.04, 0.0, 4.20, 0.04, "dot_bronze_steel")
    m.add_box(4.00, 5.60, -0.04, 4.10, 5.78, 0.04, "dot_bronze_steel")

    # Pedestrian Walk/Don't Walk signal box at 2.65m height
    m.add_box(0.14, 2.52, -0.16, 0.56, 2.94, 0.16, "signal_yellow")
    m.add_box(0.18, 2.58, 0.15, 0.52, 2.88, 0.18, "window_frame")
    m.add_box(0.24, 2.64, 0.17, 0.46, 2.82, 0.19, "hoop_orange")

    # Classic NYC green street-name sign blades mounted at top of pole
    m.add_box(-0.65, 5.12, -0.02, 0.65, 5.34, 0.02, "sign_green")
    m.add_box(-0.02, 5.36, -0.60, 0.02, 5.58, 0.60, "sign_green")
    return m


def build_nyc_bus_shelter() -> MeshBuilder:
    m = MeshBuilder("nyc_bus_shelter")
    # Classic NYC Cemusa glass & charcoal-steel bus stop shelter (4.2m wide x 2.6m tall)
    W, D, H = 4.20, 1.58, 2.58
    # Stainless steel floor anchor plinths + dark structural columns
    m.add_box(-W / 2, 0.0, -D / 2, -W / 2 + 0.24, H, D / 2 - 0.18, "dot_bronze_steel")
    m.add_box(W / 2 - 0.24, 0.0, -D / 2, W / 2, H, -D / 2 + 0.26, "dot_bronze_steel")
    m.add_box(W / 2 - 0.24, 0.0, D / 2 - 0.24, W / 2, H, D / 2, "dot_bronze_steel")
    # Signature vertical NYC MTA blue street-name pylon strip on right front column
    m.add_box(W / 2 - 0.20, 0.35, D / 2 - 0.01, W / 2 - 0.04, H - 0.18, D / 2 + 0.03, "bus_blue")

    # Left backlit NYC advertising lightbox panel
    m.add_box(-W / 2 + 0.02, 0.32, -D / 2 + 0.12, -W / 2 + 0.22, H - 0.22, D / 2 - 0.24, "window_frame")
    m.add_quad((-W / 2 + 0.23, 0.40, -D / 2 + 0.20), (-W / 2 + 0.23, 0.40, D / 2 - 0.32), (-W / 2 + 0.23, H - 0.30, D / 2 - 0.32), (-W / 2 + 0.23, H - 0.30, -D / 2 + 0.20), "ad_panel")
    m.add_quad((-W / 2 + 0.01, 0.40, D / 2 - 0.32), (-W / 2 + 0.01, 0.40, -D / 2 + 0.20), (-W / 2 + 0.01, H - 0.30, -D / 2 + 0.20), (-W / 2 + 0.01, H - 0.30, D / 2 - 0.32), "ad_panel")

    # Back framed glass windscreens (3 panels)
    m.add_box(-W / 2 + 0.24, 0.24, -D / 2 + 0.06, W / 2 - 0.24, 0.32, -D / 2 + 0.16, "aluminum")
    m.add_box(-W / 2 + 0.24, H - 0.18, -D / 2 + 0.06, W / 2 - 0.24, H - 0.10, -D / 2 + 0.16, "aluminum")
    for gx0, gx1 in ((-1.78, -0.64), (-0.56, 0.56), (0.64, 1.78)):
        m.add_quad((gx0, 0.32, -D / 2 + 0.12), (gx1, 0.32, -D / 2 + 0.12), (gx1, H - 0.18, -D / 2 + 0.12), (gx0, H - 0.18, -D / 2 + 0.12), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
        m.add_quad((gx1, 0.32, -D / 2 + 0.10), (gx0, 0.32, -D / 2 + 0.10), (gx0, H - 0.18, -D / 2 + 0.10), (gx1, H - 0.18, -D / 2 + 0.10), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
    for mx in (-0.60, 0.60):
        m.add_box(mx - 0.04, 0.24, -D / 2 + 0.06, mx + 0.04, H - 0.10, -D / 2 + 0.16, "aluminum")

    # Cantilevered sloped canopy roof + white diffuser ceiling
    m.add_sloped_prism(-W / 2 - 0.14, W / 2 + 0.14, -D / 2 - 0.10, D / 2 + 0.36, H - 0.06, H + 0.06, H + 0.04, H + 0.16, "aluminum")
    m.add_box(-1.55, H - 0.08, -0.25, 1.55, H - 0.04, 0.25, "led_emissive")

    # Brushed stainless steel passenger bench
    m.add_box(-1.20, 0.44, -D / 2 + 0.22, 1.25, 0.50, -D / 2 + 0.72, "aluminum")
    for lx in (-0.95, 0.0, 0.95):
        m.add_box(lx - 0.04, 0.0, -D / 2 + 0.30, lx + 0.04, 0.44, -D / 2 + 0.62, "dot_bronze_steel")
    return m


def build_nyc_fire_hydrant() -> MeshBuilder:
    m = MeshBuilder("nyc_fire_hydrant")
    # Classic NYC DEP cast-iron black barrel + metallic silver dome bonnet (0.88m tall)
    m.add_prism(0.0, 0.0, 0.0, 0.06, 0.20, 0.18, 12, "hydrant_black", smooth=True)
    m.add_prism(0.0, 0.0, 0.06, 0.56, 0.155, 0.148, 14, "hydrant_black", smooth=True)
    # Bolted mid collar flange
    m.add_prism(0.0, 0.0, 0.56, 0.61, 0.182, 0.182, 14, "hydrant_silver", smooth=True)
    # Iconic silver ribbed dome bonnet + pentagonal operating nut on top
    m.add_prism(0.0, 0.0, 0.61, 0.74, 0.172, 0.120, 14, "hydrant_silver", smooth=True)
    m.add_prism(0.0, 0.0, 0.74, 0.81, 0.120, 0.055, 14, "hydrant_silver", smooth=True)
    m.add_prism(0.0, 0.0, 0.81, 0.88, 0.036, 0.032, 5, "hydrant_silver")
    # Main front 4.5-inch pumper nozzle (+Z) & two side 2.5-inch hose nozzles (+/-X)
    m.add_tube([(0.0, 0.38, 0.12), (0.0, 0.38, 0.23)], 0.072, 0.078, 10, "hydrant_black")
    m.add_box(-0.04, 0.34, 0.22, 0.04, 0.42, 0.26, "hydrant_silver")
    for sx in (-1, 1):
        m.add_tube([(sx * 0.12, 0.40, 0.0), (sx * 0.22, 0.40, 0.0)], 0.052, 0.058, 10, "hydrant_black")
        m.add_box(sx * 0.21, 0.37, -0.03, sx * 0.24, 0.43, 0.03, "hydrant_silver")
    return m


def build_nyc_park_bench() -> MeshBuilder:
    m = MeshBuilder("nyc_park_bench")
    # 1939 World's Fair NYC Parks / NYCHA courtyard wood-slat & loop cast-iron bench (2.2m wide)
    W = 2.20
    # 3 Cast-iron leg assemblies with curved semicircular loop armrests
    for lx in (-W / 2 + 0.16, 0.0, W / 2 - 0.16):
        # Front & rear curved legs
        m.add_tube([(lx, 0.0, 0.28), (lx, 0.26, 0.22), (lx, 0.44, 0.14)], 0.024, 0.022, 8, "wrought_iron")
        m.add_tube([(lx, 0.0, -0.28), (lx, 0.26, -0.22), (lx, 0.44, -0.14)], 0.024, 0.022, 8, "wrought_iron")
        m.add_box(lx - 0.045, 0.0, 0.24, lx + 0.045, 0.03, 0.32, "wrought_iron")
        m.add_box(lx - 0.045, 0.0, -0.32, lx + 0.045, 0.03, -0.24, "wrought_iron")
        # Seat cradle + angled backrest spine
        m.add_strut((lx, 0.43, 0.26), (lx, 0.40, -0.22), 0.022, 6, "wrought_iron")
        m.add_strut((lx, 0.40, -0.22), (lx, 0.84, -0.36), 0.022, 6, "wrought_iron")
        # Signature circular loop armrest
        loop_pts = [
            (lx, 0.44 + 0.21 * math.sin(math.pi * (k / 10.0)), 0.24 - 0.44 * (k / 10.0))
            for k in range(11)
        ]
        m.add_tube(loop_pts, 0.018, 0.018, 6, "wrought_iron")

    # 5 Warm hardwood seat slats + 3 angled backrest slats
    for i in range(5):
        t = i / 4.0
        sz = 0.24 - t * 0.42
        sy = 0.455 - t * 0.025
        m.add_box(-W / 2, sy, sz - 0.036, W / 2, sy + 0.028, sz + 0.036, "bench_wood")
    for j in range(3):
        t = j / 2.0
        by = 0.56 + t * 0.25
        bz = -0.26 - t * 0.09
        m.add_box(-W / 2, by - 0.042, bz - 0.016, W / 2, by + 0.042, bz + 0.016, "bench_wood")
    return m


def build_nyc_court_chainlink_fence() -> MeshBuilder:
    m = MeshBuilder("nyc_court_chainlink_fence")
    # Modular 3.0m wide x 3.65m tall NYC playground / basketball court chain-link fence
    W, H = 3.00, 3.65
    # Concrete curb footing + galvanized steel end posts + horizontal rails
    m.add_box(-W / 2, 0.0, -0.09, W / 2, 0.14, 0.09, "concrete")
    for sx in (-W / 2 + 0.04, W / 2 - 0.04):
        m.add_prism(sx, 0.0, 0.14, H, 0.044, 0.044, 10, "galvanized_steel", smooth=True)
        m.add_prism(sx, 0.0, H, H + 0.07, 0.052, 0.018, 10, "galvanized_steel", smooth=True)
    for ry in (0.20, H * 0.5, H - 0.06):
        m.add_strut((-W / 2 + 0.04, ry, 0.0), (W / 2 - 0.04, ry, 0.0), 0.026, 8, "galvanized_steel")

    # Clean low-poly 3D criss-cross galvanized diamond wire mesh (casts real sun shadows)
    wires = 11
    for i in range(wires):
        t = i / float(wires)
        x_bot = -W / 2 + 0.08 + t * (W - 0.16)
        # Diagonal up-right & up-left clipped neatly to fence bounds
        dx = 1.65
        y0 = 0.20
        x1 = min(W / 2 - 0.06, x_bot + dx)
        y1 = y0 + (H - 0.26) * ((x1 - x_bot) / dx)
        if x1 - x_bot > 0.15:
            m.add_strut((x_bot, y0, 0.0), (x1, y1, 0.0), 0.006, 4, "galvanized_steel")
        x2 = max(-W / 2 + 0.06, x_bot - dx)
        y2 = y0 + (H - 0.26) * ((x_bot - x2) / dx)
        if x_bot - x2 > 0.15:
            m.add_strut((x_bot, y0, 0.0), (x2, y2, 0.0), 0.006, 4, "galvanized_steel")
    # Upper diagonal fill wires starting from left/right posts
    for j in range(1, 7):
        ys = 0.20 + j * ((H - 0.26) / 7.0)
        rem_h = (H - 0.06) - ys
        span_x = min(W - 0.14, 1.65 * (rem_h / (H - 0.26)))
        if span_x > 0.15:
            m.add_strut((-W / 2 + 0.06, ys, 0.0), (-W / 2 + 0.06 + span_x, H - 0.06, 0.0), 0.006, 4, "galvanized_steel")
            m.add_strut((W / 2 - 0.06, ys, 0.0), (W / 2 - 0.06 - span_x, H - 0.06, 0.0), 0.006, 4, "galvanized_steel")
    return m


def build_nycha_campus_sign() -> MeshBuilder:
    m = MeshBuilder("nycha_campus_sign")
    # Freestanding NYCHA masonry plinth + development sign + twin sidewalk security bollards
    m.add_box(-1.28, 0.0, -0.32, 1.28, 0.52, 0.32, "brick_nycha", uv_scale=0.58)
    m.add_box(-1.34, 0.52, -0.36, 1.34, 0.62, 0.36, "concrete")
    # Twin steel sign posts + framed blue/white NYCHA campus signboard
    for sx in (-0.98, 0.98):
        m.add_box(sx - 0.045, 0.62, -0.045, sx + 0.045, 2.02, 0.045, "wrought_iron")
    m.add_box(-1.04, 1.06, -0.07, 1.04, 1.96, 0.07, "wrought_iron")
    m.add_box(-0.98, 1.12, -0.08, 0.98, 1.90, 0.08, "bus_blue")
    m.add_box(-0.92, 1.66, -0.085, 0.92, 1.84, 0.085, "backboard_white")
    m.add_box(-0.88, 1.22, -0.085, 0.88, 1.56, 0.085, "backboard_white")
    # Flanking NYC sidewalk steel-and-concrete bollards
    for bx in (-1.78, 1.78):
        m.add_prism(bx, 0.0, 0.0, 0.92, 0.11, 0.10, 10, "signal_yellow", smooth=True)
        m.add_prism(bx, 0.0, 0.92, 0.98, 0.10, 0.04, 10, "wrought_iron", smooth=True)
    return m


def build_canarsie_brick_porch() -> MeshBuilder:
    m = MeshBuilder("canarsie_brick_porch")
    # Canarsie / Queens 2-story brick residential porch with raised brick stairs, white aluminum rails & ground basement entry
    W, D, porch_h = 4.20, 2.25, 1.65
    # Ground-floor stucco/concrete basement wall + recessed side garage/basement door & AC window
    m.add_box(-W / 2, 0.0, -0.35, 0.25, porch_h, 0.10, "concrete")
    m.add_box(-1.72, 0.02, 0.06, -0.96, 1.48, 0.14, "white_railing")  # basement steel entry door
    m.add_box(-0.74, 0.56, 0.06, -0.10, 1.32, 0.14, "window_glass")
    m.add_box(-0.78, 0.52, 0.08, -0.06, 0.58, 0.16, "window_frame")
    # Raised porch slab & overhanging brick cornice fascia
    m.add_box(-W / 2, porch_h - 0.18, -0.35, W / 2, porch_h, D - 0.85, "brick_nycha", uv_scale=0.58)
    m.add_box(-W / 2 - 0.04, porch_h, -0.35, W / 2 + 0.04, porch_h + 0.07, D - 0.80, "concrete")

    # Right-side 8-step brick stairs descending cleanly to sidewalk (+Z)
    sx0, sx1 = 0.28, W / 2 - 0.18
    for i in range(8):
        y_top = porch_h - i * (porch_h / 8.0)
        za = (D - 0.82) + i * 0.27
        zb = za + 0.27
        m.add_box(sx0, 0.0, za, sx1, y_top, zb, "brick_nycha", uv_scale=0.58)
        m.add_box(sx0 - 0.02, y_top - 0.035, zb - 0.02, sx1 + 0.02, y_top + 0.008, zb + 0.02, "concrete")
    # Low flanking brick cheek walls beside steps
    z_end = (D - 0.82) + 8 * 0.27
    m.add_box(sx0 - 0.16, 0.0, D - 0.82, sx0, 0.72, z_end, "brick_nycha", uv_scale=0.58)
    m.add_box(sx1, 0.0, D - 0.82, sx1 + 0.16, 0.72, z_end, "brick_nycha", uv_scale=0.58)

    # Signature Canarsie white painted aluminum railings & pickets on porch deck and stairs
    rh = porch_h + 0.92
    m.add_box(-W / 2 + 0.06, rh - 0.03, D - 0.88, 0.30, rh, D - 0.82, "white_railing")
    m.add_box(-W / 2 + 0.06, porch_h + 0.10, D - 0.88, 0.30, porch_h + 0.13, D - 0.82, "white_railing")
    for p in range(13):
        px = -W / 2 + 0.12 + p * ((0.24 - (-W / 2 + 0.12)) / 12.0)
        m.add_box(px - 0.01, porch_h + 0.10, D - 0.86, px + 0.01, rh, D - 0.84, "white_railing")
    for rx in (sx0 - 0.06, sx1 + 0.06):
        m.add_strut((rx, rh, D - 0.82), (rx, 0.94, z_end), 0.02, 6, "white_railing")
        m.add_strut((rx, porch_h, D - 0.82), (rx, rh, D - 0.82), 0.022, 6, "white_railing")
        m.add_strut((rx, 0.0, z_end), (rx, 0.94, z_end), 0.022, 6, "white_railing")

    # Upper brick facade bay + front door + double window + pitched shingled porch canopy roof
    m.add_box(-W / 2, porch_h, -0.35, W / 2, 4.40, 0.02, "brick_nycha", uv_scale=0.58)
    m.add_box(0.42, porch_h + 0.04, -0.02, 1.34, porch_h + 2.15, 0.08, "white_railing")
    m.add_quad((0.54, porch_h + 1.05, 0.09), (1.22, porch_h + 1.05, 0.09), (1.22, porch_h + 1.98, 0.09), (0.54, porch_h + 1.98, 0.09), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
    m.add_quad((-1.58, porch_h + 0.72, 0.06), (-0.28, porch_h + 0.72, 0.06), (-0.28, porch_h + 2.02, 0.06), (-1.58, porch_h + 2.02, 0.06), "window_glass", uvs=((0, 1), (1, 1), (1, 0), (0, 0)))
    m.add_box(-1.62, porch_h + 0.66, 0.02, -0.24, porch_h + 0.74, 0.14, "white_railing")
    # Sloped shingled porch awning roof + twin white metal porch columns
    m.add_sloped_prism(-W / 2 - 0.10, W / 2 + 0.10, 0.0, D - 0.68, 4.35, 3.88, 4.52, 4.02, "roof_shingle")
    m.add_box(-W / 2 - 0.12, 3.82, D - 0.72, W / 2 + 0.12, 3.94, D - 0.64, "white_railing")
    for cx in (-W / 2 + 0.12, 0.24, W / 2 - 0.12):
        m.add_box(cx - 0.045, porch_h + 0.07, D - 0.88, cx + 0.045, 3.88, D - 0.80, "white_railing")
    return m


def build_rooftop_hvac_bulkhead() -> MeshBuilder:
    m = MeshBuilder("rooftop_hvac_bulkhead")
    # Classic NYC brick stair-tower roof bulkhead + steel roof door + galvanized rooftop HVAC chiller
    m.add_box(-2.10, 0.0, -1.55, 0.65, 3.05, 1.35, "brick_nycha", uv_scale=0.58)
    m.add_box(-2.18, 3.05, -1.62, 0.72, 3.22, 1.42, "concrete")
    # Heavy steel roof access door + frame + exterior caged light
    m.add_box(-1.18, 0.0, 1.33, -0.24, 2.12, 1.40, "window_frame")
    m.add_box(-1.12, 0.04, 1.35, -0.30, 2.06, 1.42, "dot_bronze_steel")
    m.add_box(-0.78, 2.24, 1.35, -0.64, 2.38, 1.46, "led_emissive")
    # Galvanized rooftop HVAC chiller cabinet + twin louvered fans + steel ducting
    m.add_box(0.95, 0.16, -1.10, 2.35, 1.62, 0.95, "galvanized_steel")
    m.add_box(0.92, 0.0, -1.15, 2.38, 0.16, 1.00, "concrete_dark")  # dunnage curb
    for fz in (-0.52, 0.36):
        m.add_prism(1.65, fz, 1.62, 1.76, 0.36, 0.34, 14, "wrought_iron", smooth=True)
    # Sheet-metal duct elbow connecting HVAC into bulkhead
    m.add_box(0.65, 0.72, -0.45, 0.98, 1.28, 0.15, "aluminum")
    # Classic NYC roof plumbing vent stacks
    for vx, vz in ((-1.60, -0.95), (-0.30, -0.95)):
        m.add_prism(vx, vz, 3.22, 3.88, 0.07, 0.07, 10, "wrought_iron", smooth=True)
    return m


def build_nyc_curb_cluster() -> MeshBuilder:
    m = MeshBuilder("nyc_curb_cluster")
    # Sidewalk corner prop pair: USPS dark-blue mailbox + classic NYC green steel corner litter basket
    # 1. USPS Blue Collection Mailbox (left, x = -0.65)
    mx = -0.65
    for lx in (mx - 0.24, mx + 0.24):
        for lz in (-0.22, 0.22):
            m.add_box(lx - 0.03, 0.0, lz - 0.03, lx + 0.03, 0.36, lz + 0.03, "usps_blue")
    m.add_box(mx - 0.28, 0.36, -0.26, mx + 0.28, 1.08, 0.26, "usps_blue")
    # Rounded mailbox barrel top + mail drop chute hood
    m.add_prism(mx, 0.0, 1.08, 1.26, 0.29, 0.22, 12, "usps_blue", smooth=True)
    m.add_box(mx - 0.22, 0.92, 0.25, mx + 0.22, 1.10, 0.35, "usps_blue")
    m.add_box(mx - 0.20, 0.86, 0.26, mx + 0.20, 0.91, 0.29, "backboard_white")  # USPS pickup schedule decal

    # 2. Classic NYC Green Perforated/Slatted Corner Trash Can (right, x = +0.65)
    tx = 0.65
    m.add_prism(tx, 0.0, 0.0, 0.06, 0.25, 0.25, 14, "subway_green", smooth=True)
    m.add_prism(tx, 0.0, 0.06, 0.86, 0.24, 0.30, 14, "subway_green", smooth=True)
    m.add_prism(tx, 0.0, 0.86, 0.91, 0.315, 0.315, 14, "wrought_iron", smooth=True)
    # Dark inner trash liner top
    m.add_prism(tx, 0.0, 0.85, 0.89, 0.27, 0.27, 14, "concrete_dark", smooth=True)
    return m


NEW_KIT_BUILDERS = [
    ("nyc_subway_entrance", "NYC Subway Entrance", "Harlem / Bronx / BK / QNS Corridors", build_nyc_subway_entrance),
    ("nyc_sidewalk_shed", "Sidewalk Scaffolding Shed", "Fordham / 125th / Flatbush / Midtown", build_nyc_sidewalk_shed),
    ("elevated_subway_bent", "Elevated Subway Viaduct", "Bronx / Brooklyn / Queens El Lines", build_elevated_subway_bent),
    ("nyc_traffic_signal_pole", "DOT Yellow Traffic Pole", "All Street Intersections", build_nyc_traffic_signal_pole),
    ("nyc_bus_shelter", "NYC Bus Stop Shelter", "Major Avenues & Commercial Strips", build_nyc_bus_shelter),
    ("nyc_fire_hydrant", "NYC Fire Hydrant", "Curb-Snapped via DEP Hydrant Data", build_nyc_fire_hydrant),
    ("nyc_park_bench", "1939 World's Fair Bench", "Parks & NYCHA Courtyard Plazas", build_nyc_park_bench),
    ("nyc_court_chainlink_fence", "Court Chain-Link Fence", "Rucker Park & NYCHA Ball Courts", build_nyc_court_chainlink_fence),
    ("nycha_campus_sign", "NYCHA Campus Sign & Bollards", "All 17 Wave 1 Housing Complexes", build_nycha_campus_sign),
    ("canarsie_brick_porch", "Canarsie Brick Porch", "Canarsie / South Jamaica 2-Story", build_canarsie_brick_porch),
    ("rooftop_hvac_bulkhead", "Rooftop Bulkhead & HVAC", "NYCHA Slabs & Pre-War Roofs", build_rooftop_hvac_bulkhead),
    ("nyc_curb_cluster", "USPS Mailbox & Trash Can", "Sidewalk Corner Furniture Pack", build_nyc_curb_cluster),
]


def patch_viewer_for_24_grid(html: str) -> str:
    html = html.replace(
        "NYC Architectural Kit v3 — Real Scanned CC0 PBR + Outdoor Sky HDRI",
        "Full 24-Piece NYC Map Kit — Photogrammetry PBR + Outdoor Sky HDRI",
    )
    html = html.replace("All 12 Grid", "All 24 Grid")
    html = html.replace("const cols = 4, spacingX = 7.4, spacingZ = 7.8;", "const cols = 6, spacingX = 8.4, spacingZ = 8.8;")
    html = html.replace("const gz = (row - 1) * spacingZ;", "const gz = (row - 1.5) * spacingZ;")
    html = html.replace("camera.position.set(0, 14.5, 25.5);", "camera.position.set(0, 22.0, 38.0);")
    html = html.replace("const d = 28;", "const d = 42;")
    html = html.replace(
        "const hemi = new THREE.HemisphereLight(0xdbeafe, 0x3f3830, 0.45);\nscene.add(hemi);",
        "const hemi = new THREE.HemisphereLight(0xdbeafe, 0x5c5349, 0.85);\nscene.add(hemi);\n"
        "const bounceFill = new THREE.DirectionalLight(0xcbdcf5, 0.72);\nbounceFill.position.set(-20, 14, -14);\nscene.add(bounceFill);",
    )
    return html


def main() -> None:
    parser = argparse.ArgumentParser(description="Build Full 24-Piece Photogrammetry PBR NYC Kit")
    parser.add_argument("--out", default="assets/kit_of_parts", help="Output directory")
    parser.add_argument("--tex-cache", default="assets/textures_pbr", help="Shared CC0 PBR texture cache")
    parser.add_argument("--res", default="1k", choices=["1k", "2k"], help="Poly Haven texture resolution")
    parser.add_argument("--serve", action="store_true", help="Launch local HTTP server & open 3D QA viewer")
    parser.add_argument("--port", type=int, default=8930, help="Local preview server port")
    args = parser.parse_args()

    out_dir = Path(args.out).resolve()
    cache_dir = Path(args.tex_cache).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    ph_tex, hdr_path = base_kit.ensure_polyhaven_assets(cache_dir, res=args.res)
    mat_catalog = build_full_material_catalog(ph_tex, cache_dir)

    if hdr_path and hdr_path.exists():
        shutil.copy2(hdr_path, out_dir / "studio_sky.hdr")
    asph_dir = cache_dir / "asphalt_07"
    shutil.copy2(asph_dir / f"diff_{args.res}.jpg", out_dir / "asphalt_diff.jpg")
    shutil.copy2(asph_dir / f"nor_gl_{args.res}.jpg", out_dir / "asphalt_nor.jpg")
    shutil.copy2(asph_dir / f"arm_{args.res}.jpg", out_dir / "asphalt_arm.jpg")

    all_builders = list(base_kit.KIT_BUILDERS) + NEW_KIT_BUILDERS
    manifest_assets = []
    print(f"Building Full 24-Piece NYC Map PBR Kit -> {out_dir}\n")
    print(f"{'ASSET ID':<28} {'TRIS':>6}  {'SIZE (W x H x D m)':<20}  {'KB':>6}  USE CASE")
    print("-" * 96)

    for asset_id, label, usage, builder_fn in all_builders:
        mesh = builder_fn()
        glb_name = f"{asset_id}.glb"
        glb_path = out_dir / glb_name
        mesh.export_glb(glb_path, mat_catalog)
        bmin, bmax = mesh.bounds()
        dims = [round(bmax[0] - bmin[0], 2), round(bmax[1] - bmin[1], 2), round(bmax[2] - bmin[2], 2)]
        tris = mesh.tri_count()
        kb = glb_path.stat().st_size / 1024.0
        print(f"{asset_id:<28} {tris:>6}  {dims[0]:.2f} x {dims[1]:.2f} x {dims[2]:.2f}      {kb:>5.0f}K  {usage}")
        manifest_assets.append({
            "id": asset_id,
            "label": label,
            "file": glb_name,
            "usage": usage,
            "triangles": tris,
            "dimensions_m": dims,
            "bounds_min": [round(v, 3) for v in bmin],
            "bounds_max": [round(v, 3) for v in bmax],
        })

    manifest = {
        "schema_version": 4,
        "coordinate_system": "glTF_Y_UP_METERS",
        "pbr_source": "PolyHaven_CC0_Photogrammetry",
        "asset_count": len(manifest_assets),
        "assets": manifest_assets,
    }
    (out_dir / "kit_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    (out_dir / "inspect_kit.html").write_text(patch_viewer_for_24_grid(base_kit.INSPECT_HTML), encoding="utf-8")

    total_tris = sum(a["triangles"] for a in manifest_assets)
    print("-" * 96)
    print(f"Done: {len(manifest_assets)} Photogrammetry PBR .glb modules ({total_tris:,} total tris)\n")

    if args.serve:
        handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(out_dir))
        url = f"http://127.0.0.1:{args.port}/inspect_kit.html"
        print(f"Opening Full 24-Piece NYC Kit QA studio at {url} (Ctrl+C to stop)...")
        socketserver.TCPServer.allow_reuse_address = True
        with socketserver.TCPServer(("127.0.0.1", args.port), handler) as httpd:
            webbrowser.open(url)
            try:
                httpd.serve_forever()
            except KeyboardInterrupt:
                print("\nStopped local preview server.")


if __name__ == "__main__":
    main()